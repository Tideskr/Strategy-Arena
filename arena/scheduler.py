import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
import fcntl
import json
import os
import platform
import sys
import urllib.request
from urllib.parse import urlsplit

from .engine import DEFAULT, config_of, rank, run
from .sandbox import EXAMPLES, Guest, preflight
from .store import Store, cutoff, day_at, digest, dump, now

def seed_job(path, m, idx, demo, deadline):
    with Store(path).tx() as db:
        row=db.execute('SELECT state,result FROM seeds WHERE day=? AND idx=?',(m['day'],idx)).fetchone()
        if row['result']:
            return json.loads(row['result'])
        state=json.loads(row['state']) if row['state'] else None
        guests={}
        for p,meta in m['players'].items():
            if 'example' in meta:
                src=EXAMPLES[meta['example']]
            else:
                row=db.execute('SELECT code FROM versions WHERE team=? AND id=?',(int(p),meta['version'])).fetchone()
                src=row[0] if row else None
            if src is None or digest(src)!=meta['sha256']:
                raise RuntimeError('frozen source integrity failure')
            guests[int(p)] = Guest(src,demo)
    def checkpoint(state):
        with Store(path).tx(True) as db:
            db.execute('UPDATE seeds SET state=? WHERE day=? AND idx=?',(dump(state),m['day'],idx))
    def call(i,a,seed):
        if deadline is not None and now()>=deadline:
            raise TimeoutError('lease window ended')
        return guests[i].call(a,seed)
    try:
        result=run(guests,call,m['seeds'][idx],m['config'],state,checkpoint)
    finally:
        for guest in guests.values():
            guest.close()
    with Store(path).tx(True) as db:
        db.execute('UPDATE seeds SET state=NULL,result=? WHERE day=? AND idx=?',(dump(result),m['day'],idx))
    return result

def evaluate(store,m,demo,parallel,deadline=None):
    day=m['day']
    with store.tx(True) as db:
        r=db.execute('SELECT status,result FROM runs WHERE day=?',(day,)).fetchone()
        if r['status'] in ('ready','empty','expired'):
            return json.loads(r['result']) if r['result'] else None
        db.execute("UPDATE runs SET status='running' WHERE day=?",(day,))
    if len(m['players'])<2:
        with store.tx(True) as db:
            db.execute("UPDATE runs SET status='empty' WHERE day=?",(day,))
        return None
    preflight(demo)
    args=[(store.path,m,i,demo,deadline) for i in range(len(m['seeds']))]
    if parallel==1:
        results=[seed_job(*a) for a in args]
    else:
        with ProcessPoolExecutor(max_workers=parallel) as pool:
            results=[f.result() for f in [pool.submit(seed_job,*a) for a in args]]
    students=[int(p) for p,v in m['players'].items() if 'version' in v]
    agg=sum if m['config']['aggregation']=='sum' else max
    # Aggregate only after all seeds have finished. No per-seed values go to the public service.
    scores={i:agg([r['scores'].get(str(i),r['scores'].get(i)) for r in results]) for i in students}
    errors={i:{} for i in students}
    for r in results:
        for p,counts in r['errors'].items():
            i=int(p)
            if i in errors:
                for k,n in counts.items():
                    errors[i][k]=errors[i].get(k,0)+n
    result=dict(rows=rank(scores),errors=errors,calls=sum(r['calls'] for r in results),
                matches=sum(r['matches'] for r in results))
    with store.tx(True) as db:
        db.execute("UPDATE runs SET status='ready',result=? WHERE day=?",(dump(result),day))
    return result

def publish_payload(m,r,at):
    released=at>=m['publish_at']
    status=r['status']
    result=json.loads(r['result']) if r['result'] else None
    pub=dict(day=m['day'],status='delayed' if released else 'running',groups=sum('version' in v for v in m['players'].values()),
             rounds=m['config']['rounds'],seed_count=len(m['seeds']),aggregation=m['config']['aggregation'])
    if status=='expired':
        pub['status']='expired'
    elif status=='empty':
        pub['status']='empty' if released else 'waiting'
    elif status=='ready':
        pub['status']='published' if released else 'waiting'
        if released and result is not None:
            pub.update(rows=result['rows'],seeds=m['seeds'])
    return pub

def sync(store,day,at,worker,token):
    with store.tx() as db:
        row=db.execute('SELECT * FROM runs WHERE day=?',(day,)).fetchone()
    if row['published']:
        return
    payload=publish_payload(json.loads(row['manifest']),row,at)
    if not worker:
        return
    u=urlsplit(worker)
    if (u.scheme!='https' and not (u.scheme=='http' and u.hostname in ('localhost','127.0.0.1') and os.environ.get('ARENA_DEMO')=='1')) or u.username or u.password or u.path not in ('','/') or u.query or u.fragment or not token:
        raise ValueError('set HTTPS Worker origin and publication token')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    req=urllib.request.Request(worker.rstrip('/')+'/api/import',data=dump(payload).encode(),method='POST',
                               headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urllib.request.build_opener(NoRedirect).open(req,timeout=10) as res:
        if res.status!=200:
            raise RuntimeError('public mirror refused result')
    if payload['status'] in ('published','empty','expired'):
        with store.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(day,))

def revision(demo):
    r=os.environ.get('ARENA_REVISION','')
    image=os.environ.get('ARENA_SANDBOX_IMAGE','')
    if not demo and not r:
        raise RuntimeError('ARENA_REVISION must identify this deployed evaluator')
    code=digest(b''.join(p.read_bytes() for p in sorted(__import__('pathlib').Path(__file__).parent.glob('*.py'))))
    return dict(code=code, release=r or 'demo', mode='demo' if demo else 'runsc',
                host_python=platform.python_version(),sandbox_image=image or None)

def tick(store,demo,at=None):
    ts=now() if at is None else at
    day=day_at(ts)
    release=revision(demo)
    m=store.freeze(day,DEFAULT,release,ts)
    with store.tx(True) as db:
        db.execute("UPDATE runs SET status='expired',result=NULL WHERE day<? AND status IN ('frozen','running')",
                   (date.fromordinal(date.fromisoformat(day).toordinal()-2).isoformat(),))
        db.execute("UPDATE seeds SET state=NULL,result=NULL WHERE day IN (SELECT day FROM runs WHERE status='expired')")
        backlog=db.execute('SELECT day,manifest,status FROM runs WHERE published=0 ORDER BY day DESC').fetchall()
    worker=os.environ.get('ARENA_WORKER_ORIGIN')
    token=os.environ.get('ARENA_PUBLISH_TOKEN')
    def send(d):
        try:
            sync(store,d,now() if at is None else ts,worker,token)
        except (OSError,ValueError,RuntimeError):
            print('public mirror sync failed; will retry',file=sys.stderr)
    for r in backlog:
        send(r['day'])
    # Process current work before older missed days. All publication retries go first.
    for r in backlog:
        manifest=json.loads(r['manifest'])
        if r['status'] in ('frozen','running') and ts>=cutoff(r['day'])+60*10**6:
            if manifest['revision']!=release:
                print('frozen evaluator revision differs; restore pinned evaluator',file=sys.stderr)
                continue
            try:
                parallel=max(1,min(5,int(os.environ.get('ARENA_PARALLEL','1'))))
                next_day=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
                # Older incomplete days are retried in short slices, behind today's run.
                lease=cutoff(next_day) if r['day']==day else ts+60*10**6
                evaluate(store,manifest,demo,parallel,None if at is not None else lease)
            except Exception as exc:
                print('retryable evaluation failure: '+type(exc).__name__,file=sys.stderr)
                continue
            send(r['day'])
    store.cleanup(ts)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--db',default=os.environ.get('ARENA_DB','private/arena.sqlite3'))
    sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('tick')
    sub.add_parser('status')
    inv=sub.add_parser('invite')
    inv.add_argument('group',type=int)
    cfg=sub.add_parser('configure')
    cfg.add_argument('json_file')
    opt=p.parse_args()
    os.umask(0o077)
    store=Store(opt.db)
    if opt.cmd=='invite':
        print(store.invite(opt.group))
    elif opt.cmd=='status':
        with store.tx() as db:
            for r in db.execute("SELECT day,status,published,(SELECT COUNT(*) FROM seeds WHERE seeds.day=runs.day AND seeds.result IS NOT NULL) AS finished_seeds FROM runs ORDER BY day DESC LIMIT 14"):
                print(dump(dict(r)))
    elif opt.cmd=='configure':
        with open(opt.json_file,encoding='utf-8') as f:
            store.set_config(config_of(json.load(f)))
    else:
        with open(str(store.path)+'.lock','a') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                return
            tick(store,os.environ.get('ARENA_DEMO')=='1')
if __name__=='__main__':
    main()

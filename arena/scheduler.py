import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
import fcntl
import json
import os
from pathlib import Path
import platform
import sys
import urllib.request
from urllib.parse import urlsplit

from .engine import DEFAULT, config_of, rank, run
from .pool import GuestPool
from .sandbox import EXAMPLES, Guest, SandboxUnavailable, preflight, verify_evaluator_clear
from .store import Store, cutoff, day_at, digest, dump, now

def _int_setting(name, default, low, high):
    try:
        val=int(os.environ.get(name,default))
    except ValueError:
        raise ValueError(f'{name} must be an integer') from None
    if not low <= val <= high:
        raise ValueError(f'{name} must be {low}..{high}')
    return val

def eval_scope(path):
    return digest(os.fsencode(Path(path).resolve()))[:24]

REF_ID = 20000

def seed_job(path, m, idx, demo, deadline):
    if deadline is not None and now()>=deadline:
        raise TimeoutError('lease window ended')
    store=Store(path)
    ref=m.get('reference')
    with store.tx() as db:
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
            guests[int(p)] = Guest(src,demo,scope=None if demo else eval_scope(path))
        if ref:
            ref_src=Path(ref['path']).read_bytes() if ref.get('path') else EXAMPLES[ref['example']]
            if digest(ref_src)!=ref['sha256']:
                raise RuntimeError('frozen reference integrity failure')
            guests[REF_ID] = Guest(ref_src,demo,scope=None if demo else eval_scope(path))
    live=_int_setting('ARENA_MAX_LIVE_GUESTS',52,2,64)
    batch=_int_setting('ARENA_CHECKPOINT_MATCHES',16,1,128)
    pool=GuestPool(guests,live)
    def snapshot(column, value):
        # Only this evaluator writes checkpoints. The control loop may
        # independently expire old days while a worker is unwinding.
        with store.tx(True) as db:
            field='state=?' if column=='state' else 'state=NULL,result=?'
            cur=db.execute(f"""UPDATE seeds SET {field} WHERE day=? AND idx=?
                AND EXISTS (SELECT 1 FROM runs WHERE day=? AND status='running')""",
                (dump(value),m['day'],idx,m['day']))
            if cur.rowcount != 1:
                raise TimeoutError('run no longer active')
    def call(i,a,seed):
        if deadline is not None and now()>=deadline:
            raise TimeoutError('lease window ended')
        return pool.call(i,a,seed)
    try:
        result=run(guests,call,m['seeds'][idx],m['config'],state,
                   lambda value: snapshot('state', value),batch,
                   ref_id=REF_ID if ref else None)
    finally:
        pool.close()
    snapshot('result', result)
    return result

def evaluate(store,m,demo,parallel,deadline=None):
    day=m['day']
    students=[int(p) for p,v in m['players'].items() if 'version' in v]
    with store.tx(True) as db:
        r=db.execute('SELECT status,result FROM runs WHERE day=?',(day,)).fetchone()
        if r['status'] in ('ready','empty','expired'):
            return json.loads(r['result']) if r['result'] else None
        if not students or len(m['players'])<2:
            db.execute("UPDATE runs SET status='empty' WHERE day=?",(day,))
            return None
        db.execute("UPDATE runs SET status='running' WHERE day=?",(day,))
    if not demo:
        try:
            verify_evaluator_clear(eval_scope(store.path))
        except SandboxUnavailable:
            print('evaluator container state requires trustee review before restart',file=sys.stderr)
            raise
    preflight(demo)
    args=[(store.path,m,i,demo,deadline) for i in range(len(m['seeds']))]
    if parallel==1:
        results=[seed_job(*a) for a in args]
    else:
        pool=ProcessPoolExecutor(max_workers=parallel)
        try:
            futures=[pool.submit(seed_job,*a) for a in args]
            results=[f.result() for f in futures]
        except BaseException:
            pool.shutdown(wait=True,cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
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
    rows=rank(scores)
    ref_errors_agg=None
    if m.get('reference'):
        ref_scores={i:sum(r['ref_scores'].get(str(i),r['ref_scores'].get(i)) for r in results) for i in students}
        ref_opp_scores={i:sum(r['ref_opp_scores'].get(str(i),r['ref_opp_scores'].get(i)) for r in results) for i in students}
        for row in rows:
            row['ref_score']=ref_scores[row['group']]
            row['ref_opp_score']=ref_opp_scores[row['group']]
        ref_errors_agg={i:{} for i in (*students,REF_ID)}
        for r in results:
            for p,counts in (r.get('ref_errors') or {}).items():
                i=int(p)
                if i in ref_errors_agg:
                    for k,n in counts.items():
                        ref_errors_agg[i][k]=ref_errors_agg[i].get(k,0)+n
        if ref_errors_agg.get(REF_ID):
            print(f'warning: strong reference errors on {day}: {ref_errors_agg[REF_ID]}',file=sys.stderr,flush=True)
    result=dict(rows=rows,errors=errors,calls=sum(r['calls'] for r in results),
                matches=sum(r['matches'] for r in results))
    if ref_errors_agg is not None:
        result['ref_errors']=ref_errors_agg
    with store.tx(True) as db:
        cur=db.execute("UPDATE runs SET status='ready',result=? WHERE day=? AND status='running'",(dump(result),day))
        if cur.rowcount != 1:
            raise TimeoutError('run no longer active')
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
        if not pub['groups']:
            pub['status']='empty' if released else 'waiting'
        elif result is not None:
            pub['status']='published' if released else 'waiting'
        if pub['status']=='published':
            pub.update(rows=result['rows'],seeds=m['seeds'])
    return pub

def sync(store,day,at,worker,token):
    with store.tx() as db:
        row=db.execute('SELECT * FROM runs WHERE day=?',(day,)).fetchone()
    if row['published']:
        return
    manifest=json.loads(row['manifest'])
    payload=publish_payload(manifest,row,at)
    if not worker:
        return
    status=payload['status']
    if status == 'published':
        from .signing import seal_publication
        try:
            payload=seal_publication(payload,manifest)
        except (OSError,ValueError,RuntimeError):
            print('public result signing failed; check the trusted host Ed25519 key and manifest',file=sys.stderr)
            raise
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
    if status in ('published','empty','expired'):
        with store.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(day,))

def revision(demo):
    r=os.environ.get('ARENA_REVISION','')
    image=os.environ.get('ARENA_SANDBOX_IMAGE','')
    if not demo and not r:
        raise RuntimeError('ARENA_REVISION must identify this deployed evaluator')
    code=digest(b''.join(p.read_bytes() for p in sorted(Path(__file__).parent.glob('*.py'))))
    return dict(code=code, release=r or 'demo', mode='demo' if demo else 'runsc',
                host_python=platform.python_version(),sandbox_image=image or None,
                rules_version='arena-rules-2')

def compatible_revision(frozen, current):
    """Compare evaluation-critical revision fields; allow host Python patch bumps."""
    keys=('code','release','mode','sandbox_image','rules_version')
    return isinstance(frozen,dict) and all(frozen.get(k)==current.get(k) for k in keys)

def tick(store,demo,at=None):
    """Short control-plane tick; never waits for or enters a seed worker."""
    ts=now() if at is None else at
    day=day_at(ts)
    try:
        store.freeze(day,DEFAULT,revision(demo),ts)
    except (OSError,ValueError,RuntimeError) as exc:
        # A failure freezing today must not block a previously ready release.
        print(f'daily freeze failed ({type(exc).__name__}); will retry',file=sys.stderr)
    with store.tx(True) as db:
        first_kept=(date.fromisoformat(day)-timedelta(days=2)).isoformat()
        db.execute("UPDATE runs SET status='expired',result=NULL WHERE day<? AND status IN ('frozen','running')",
                   (first_kept,))
        db.execute("""UPDATE seeds SET state=NULL,result=NULL WHERE day IN
            (SELECT day FROM runs WHERE status='expired') AND (state IS NOT NULL OR result IS NOT NULL)""")
        pending=[r['day'] for r in db.execute('SELECT day FROM runs WHERE published=0 ORDER BY day DESC')]
    worker=os.environ.get('ARENA_WORKER_ORIGIN')
    token=os.environ.get('ARENA_PUBLISH_TOKEN')
    if worker:
        # Prioritize today's result, then rotate older attempts so one
        # unreachable/corrupt row cannot monopolize this minute's budget.
        attempts=[]
        if day in pending:
            pending.remove(day)
            attempts.append(day)
        if pending:
            offset=(ts//60_000_000)%len(pending)
            attempts+=(pending[offset:]+pending[:offset])[:3-len(attempts)]
        for pending_day in attempts:
            try:
                sync(store,pending_day,now() if at is None else ts,worker,token)
            except (OSError,ValueError,RuntimeError) as exc:
                print(f'public mirror sync failed for {pending_day} ({type(exc).__name__}); will retry',file=sys.stderr)
    store.cleanup(ts)

def work(store,demo,at=None):
    """Consumes frozen runs only, with a separate CLI lock from the clock/publication."""
    ts=now() if at is None else at
    day=day_at(ts)
    release=revision(demo)
    parallel=_int_setting('ARENA_PARALLEL',1,1,5)
    first_kept=(date.fromisoformat(day)-timedelta(days=2)).isoformat()
    next_day=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
    with store.tx() as db:
        pending=db.execute("""SELECT day,manifest FROM runs WHERE day BETWEEN ? AND ?
                AND status IN ('frozen','running') ORDER BY day DESC""",(first_kept,day)).fetchall()
    for row in pending:
        candidate=row['day']
        current=now() if at is None else ts
        if current < cutoff(candidate)+60_000_000:
            continue
        manifest=json.loads(row['manifest'])
        if not compatible_revision(manifest.get('revision'),release):
            print(f'frozen evaluator revision differs for {candidate}; restore pinned evaluator',file=sys.stderr)
            continue
        # Old runs get bounded slices and can never carry past midnight.
        lease=cutoff(next_day)
        if candidate!=day:
            lease=min(lease,current+60_000_000)
        if current>=lease:
            break
        try:
            evaluate(store,manifest,demo,parallel,lease if at is None else None)
        except Exception as exc:
            print(f'retryable evaluation failure for {candidate}: {type(exc).__name__}',file=sys.stderr)

def _run_locked(store, action, demo):
    # Separate roles on the same database. A stuck evaluator cannot keep the
    # control loop from freezing the next date or publishing any ready day.
    with open(str(store.path)+'.'+action+'.lock','a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        (tick if action=='tick' else work)(store,demo)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--db',default=os.environ.get('ARENA_DB','private/arena.sqlite3'))
    sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('tick',help='short freeze, expiry and publication control loop')
    sub.add_parser('work',help='separate evaluator consuming frozen runs')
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
        _run_locked(store,opt.cmd,os.environ.get('ARENA_DEMO')=='1')
if __name__=='__main__':
    main()

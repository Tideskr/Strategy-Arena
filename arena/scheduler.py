import argparse
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from datetime import date, timedelta
import fcntl
from itertools import islice
import json
import multiprocessing
import os
from pathlib import Path
import platform
import sys
import urllib.request
from urllib.parse import urlsplit

from .course_policy import REFERENCE_ID as REF_ID
from .course_validation import MAX_COURSE_GROUP
from .engine import COURSE_RULES_VERSION, DEFAULT, config_of, course_league, derive, estimate_seed, rank, run
from .pool import GuestPool
from .sandbox import EXAMPLES, Guest, SandboxUnavailable, preflight, verify_evaluator_clear
from .store import ESTIMATE_EXACT_LIMIT, Store, cutoff, day_at, digest, dump, has_estimate_snapshots, now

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

_seed_stop = None
ESTIMATE_LEASE = 25 * 60_000_000  # 25 min cap per estimate (still bounded by 23:45 CST)


def _strategy_streams(seed, group, reference):
    states={'league':seed*1000+group}
    if reference:
        states['reference']=derive(seed,'reference_rng',group)
    return states

def _reference_source(db, ref):
    if 'example' in ref:
        source=EXAMPLES[ref['example']]
    elif 'path' in ref:
        source=Path(ref['path']).read_bytes()
    else:
        row=db.execute('SELECT code FROM reference_sources WHERE sha256=?',(ref['sha256'],)).fetchone()
        source=row[0] if row else None
    if source is None or digest(source)!=ref['sha256']:
        raise ValueError('frozen reference integrity failure')
    return source

def _init_seed_worker(stop):
    global _seed_stop
    _seed_stop=stop

def _check_seed_lease(deadline):
    if _seed_stop is not None and _seed_stop.is_set():
        raise TimeoutError('another seed failed')
    if deadline is not None and now()>=deadline:
        raise TimeoutError('lease window ended')

def seed_job(path, m, idx, demo, deadline):
    _check_seed_lease(deadline)
    store=Store(path)
    ref=m.get('reference')
    course=m['config'].get('course',False)
    seed=m['seeds'][idx]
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
            group=int(p)
            guests[group] = Guest(src,demo,scope=None if demo else eval_scope(path),course=course,
                                  random_states=_strategy_streams(seed,group,ref) if course else None)
        if ref:
            ref_src=_reference_source(db,ref)
            guests[REF_ID] = Guest(ref_src,demo,scope=None if demo else eval_scope(path),course=course,
                                   random_states=_strategy_streams(seed,REF_ID,ref) if course else None)
    if course and state:
        for group,streams in state['strategy_random'].items():
            guests[int(group)].random_states.update(streams)
    committed_random={group:guest.random_states.copy() for group,guest in guests.items()} if course else None
    def commit_random(a,b):
        for group in (a,b):
            committed_random[group]=guests[group].random_states.copy()
    live=_int_setting('ARENA_MAX_LIVE_GUESTS',52,2,64)
    batch=_int_setting('ARENA_CHECKPOINT_MATCHES',16,1,128)
    pool=GuestPool(guests,live)
    def snapshot(column, value):
        # Only this evaluator writes checkpoints. The control loop may
        # independently expire old days while a worker is unwinding.
        if course and column=='state':
            value['strategy_random']=committed_random
        with store.tx(True) as db:
            field='state=?' if column=='state' else 'state=NULL,result=?'
            cur=db.execute(f"""UPDATE seeds SET {field} WHERE day=? AND idx=?
                AND EXISTS (SELECT 1 FROM runs WHERE day=? AND status='running')""",
                (dump(value),m['day'],idx,m['day']))
            if cur.rowcount != 1:
                raise TimeoutError('run no longer active')
    def call(i,a,seed):
        _check_seed_lease(deadline)
        return pool.call(i,a,seed)
    try:
        result=run(guests,call,seed,m['config'],state,
                   lambda value: snapshot('state', value),batch,
                   ref_id=REF_ID if ref else None,record_snapshots=True,on_match=commit_random if course else None)
    finally:
        pool.close()
    snapshot('result', result)
    return result

def _run_seed_jobs(fn, args, parallel):
    if parallel<=1 or len(args)<=1:
        return [fn(*a) for a in args]
    context=multiprocessing.get_context()
    stop=context.Event()
    remaining=iter(enumerate(args))
    results=[None]*len(args)
    workers=min(parallel,len(args))
    with ProcessPoolExecutor(max_workers=workers,mp_context=context,
                             initializer=_init_seed_worker,initargs=(stop,)) as pool:
        pending={}
        try:
            for idx,arg in islice(remaining,workers):
                pending[pool.submit(fn,*arg)]=idx
            while pending:
                finished,_=wait(pending,return_when=FIRST_COMPLETED)
                for future in finished:
                    results[pending.pop(future)]=future.result()
                for idx,arg in islice(remaining,len(finished)):
                    pending[pool.submit(fn,*arg)]=idx
        except BaseException:
            stop.set()
            for future in pending:
                future.cancel()
            raise
    return results

def _estimate_seed_job(sources, team, mode, seed, cfg, demo, scope, course, live, ref, snap, deadline):
    _check_seed_lease(deadline)
    guests={pid: Guest(src,demo,scope=scope,course=course,
                       random_states=_strategy_streams(seed,pid,ref) if course else None)
            for pid,src in sources.items()}
    with GuestPool(guests,live) as pool:
        def call(i,a,seed):
            _check_seed_lease(deadline)
            return pool.call(i,a,seed)
        if mode=='exact':
            res=run(guests,call,seed,cfg,ref_id=REF_ID if ref else None)
            return dict(
                exact_scores=res['scores'],
                score=res['scores'].get(team,0),
                errors=res['errors'].get(team,{}),
                ref_score=res['ref_scores'].get(team,0) if ref else None,
                ref_opp_score=res['ref_opp_scores'].get(team,0) if ref else None,
            )
        res=estimate_seed(team,guests,call,seed,cfg,snap['round_snapshots'],
                          ref_id=REF_ID if ref else None,ref_snapshots=snap.get('ref_snapshots'),
                          match_error_counts=snap.get('match_error_counts'))
        return dict(
            score=res['score'],
            errors=res['errors'],
            ref_score=res['ref_score'] if ref else None,
            ref_opp_score=res['ref_opp_score'] if ref else None,
        )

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
    results=_run_seed_jobs(seed_job,args,parallel)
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
    if m['config'].get('course'):
        review={i:sum(sum(r['errors'].get(str(i),r['errors'].get(i,{})).values())>=m['error_limit']
                      for r in results) for i in students}
        result['needs_review']={i:count for i,count in review.items() if count}
    if ref_errors_agg is not None:
        result['ref_errors']=ref_errors_agg
    with store.tx(True) as db:
        cur=db.execute("UPDATE runs SET status='ready',result=? WHERE day=? AND status='running'",(dump(result),day))
        if cur.rowcount != 1:
            raise TimeoutError('run no longer active')
    return result

def run_estimate(store, day, team, demo, deadline=None, parallel=1):
    """Execute one queued once-per-day rank estimate for a team against day's frozen roster."""
    with store.tx(True) as db:
        est=db.execute('SELECT * FROM estimates WHERE day=? AND team=?',(day,team)).fetchone()
        if not est or est['status']!='queued':
            return None
        run_row=db.execute('SELECT manifest,status,result,published FROM runs WHERE day=?',(day,)).fetchone()
        if not run_row or run_row['status']!='ready' or not run_row['result'] or not run_row['published']:
            db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                       (now(),'今日正式榜单尚未公布，未消耗今日名额',day,team))
            return None
        manifest=json.loads(run_row['manifest'])
        run_result=json.loads(run_row['result'])
        ver=db.execute('SELECT code,hash FROM versions WHERE team=? AND id=?',(team,est['version'])).fetchone()
        if not ver or ver['code'] is None:
            db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                       (now(),'目标版本源码不可用，请重新提交后再试',day,team))
            return None
        version_seq=db.execute('SELECT COUNT(*) FROM versions WHERE team=? AND id<=?',(team,est['version'])).fetchone()[0]
        sources={team: ver['code']}
        for p,meta in manifest['players'].items():
            pid=int(p)
            if pid==team:
                continue
            if 'example' in meta:
                src=EXAMPLES[meta['example']]
            else:
                prow=db.execute('SELECT code FROM versions WHERE team=? AND id=?',(pid,meta['version'])).fetchone()
                src=prow[0] if prow else None
            if src is None or digest(src)!=meta['sha256']:
                db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                           (now(),'今日场次冻结源码不完整，暂无法估榜',day,team))
                return None
            sources[pid]=src
        ref=manifest.get('reference')
        roster_ids=sorted(sources)
        mode='exact' if len(roster_ids)<=ESTIMATE_EXACT_LIMIT else 'mean_field'
        seed_snaps=[]
        if mode=='mean_field':
            seed_rows=db.execute('SELECT idx,result FROM seeds WHERE day=? ORDER BY idx',(day,)).fetchall()
            if len(seed_rows)!=len(manifest['seeds']):
                db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                           (now(),'今日场次缺少估榜所需快照，明日 08:00 后可用',day,team))
                return None
            for sr in seed_rows:
                obj=json.loads(sr['result']) if sr['result'] else {}
                if not has_estimate_snapshots(obj):
                    db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                               (now(),'今日场次缺少估榜所需快照，明日 08:00 后可用',day,team))
                    return None
                seed_snaps.append(obj)
        db.execute("UPDATE estimates SET status='running',mode=?,error=NULL WHERE day=? AND team=?",(mode,day,team))

    try:
        if ref:
            try:
                with store.tx() as db:
                    sources[REF_ID]=_reference_source(db,ref)
            except (OSError,ValueError):
                with store.tx(True) as db:
                    db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND team=?",
                               (now(),'强基准源码不可读或校验失败，暂无法估榜',day,team))
                return None
        if not demo:
            verify_evaluator_clear(eval_scope(store.path))
        preflight(demo)
        scope=None if demo else eval_scope(store.path)
        live=_int_setting('ARENA_MAX_LIVE_GUESTS',52,2,64)
        course=manifest['config'].get('course',False)
        args=[
            (sources,team,mode,seed,manifest['config'],demo,scope,course,live,ref,
             seed_snaps[idx] if mode=='mean_field' else None,deadline)
            for idx,seed in enumerate(manifest['seeds'])
        ]
        seed_results=_run_seed_jobs(_estimate_seed_job,args,parallel)
        seed_scores=[r['score'] for r in seed_results]
        seed_errors=[r['errors'] for r in seed_results]
        seed_ref=[r['ref_score'] for r in seed_results] if ref else []
        seed_ref_opp=[r['ref_opp_score'] for r in seed_results] if ref else []
        exact_scores=[r['exact_scores'] for r in seed_results] if mode=='exact' else []

        cfg=manifest['config']
        n_seeds=len(manifest['seeds'])
        agg=sum if cfg['aggregation']=='sum' else max
        seed_factor=n_seeds if cfg['aggregation']=='sum' else 1
        raw_score=agg(seed_scores)
        errors={}
        for counts in seed_errors:
            for k,n in counts.items():
                errors[k]=errors.get(k,0)+n
        orig_students=sum('version' in v for v in manifest['players'].values())
        baseline_count=len(cfg['baselines'])
        base_games=((orig_students-1)+baseline_count)*cfg['rounds']*seed_factor
        est_students=sum(1 for pid in roster_ids if pid<10000)
        est_games=((est_students-1)+baseline_count)*cfg['rounds']*seed_factor
        avg=raw_score/est_games if est_games else 0.0
        comparable_score=raw_score if est_games==base_games else round(avg*base_games)
        rows=run_result.get('rows') or []
        old_row=next((r for r in rows if r['group']==team),None)
        if mode=='exact':
            # Only the display score is normalized to the old roster size.
            others=[agg(scores[pid] for scores in exact_scores) for pid in roster_ids if pid!=team and pid<10000]
            rank_score=raw_score
        else:
            others=[r['score'] for r in rows if r['group']!=team]
            rank_score=comparable_score
        est_rank=1+sum(1 for s in others if s>rank_score)
        total_groups=len(others)+1
        baseline_score=old_row['score'] if old_row else None
        baseline_rank=old_row['rank'] if old_row else None
        score_delta=(comparable_score-baseline_score) if baseline_score is not None else None
        out=dict(
            day=day, version=est['version'], version_seq=version_seq, mode=mode,
            score=comparable_score, avg=round(avg,4),
            rank=est_rank, total_groups=total_groups,
            baseline_score=baseline_score, baseline_rank=baseline_rank, score_delta=score_delta,
            errors=errors, games=est_games, seed_count=n_seeds, roster_size=len(roster_ids),
        )
        if ref:
            out['ref_name']=ref['name']
            out['ref_score']=sum(seed_ref)
            out['ref_opp_score']=sum(seed_ref_opp)
            out['ref_games']=cfg['rounds']*n_seeds
        with store.tx(True) as db:
            db.execute("UPDATE estimates SET status='ready',finished=?,result=?,error=NULL WHERE day=? AND team=?",
                       (now(),dump(out),day,team))
        return out
    except Exception as exc:
        print(f'estimate failed for {day} team {team}: {type(exc).__name__}',file=sys.stderr)
        if isinstance(exc,TimeoutError):
            msg='估榜总耗时超出队列上限（并非策略单步超时），未消耗今日名额，可稍后重试'
        else:
            msg=f'估榜执行中断（{type(exc).__name__}），未消耗今日名额，可稍后重试'
        with store.tx(True) as db:
            db.execute("""UPDATE estimates SET status='failed',finished=?,error=?
                WHERE day=? AND team=? AND status='running'""",
                (now(),msg,day,team))
        if isinstance(exc,SandboxUnavailable):
            raise
        return None

def publish_payload(m,r,at):
    if m.get('missed'):
        return dict(day=m['day'],status='expired',groups=0,rounds=DEFAULT['rounds'],
                    seed_count=DEFAULT['seed_count'],aggregation=DEFAULT['aggregation'])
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
                rules_version=COURSE_RULES_VERSION)

def compatible_revision(frozen, current):
    """Compare evaluation-critical revision fields; allow host Python patch bumps."""
    keys=('code','release','mode','sandbox_image','rules_version')
    if not isinstance(frozen,dict) or any(frozen.get(k)!=current.get(k) for k in keys):
        return False
    python=frozen.get('host_python')
    return isinstance(python,str) and python.split('.')[:2]==current['host_python'].split('.')[:2]

def tick(store,demo,at=None):
    """Short control-plane tick; never waits for or enters a seed worker."""
    ts=now() if at is None else at
    day=day_at(ts)
    try:
        store.freeze(day,course_league(DEFAULT),revision(demo),ts)
    except (OSError,ValueError,RuntimeError) as exc:
        # A failure freezing today must not block a previously ready release.
        print(f'daily freeze failed ({type(exc).__name__}); will retry',file=sys.stderr)
    with store.tx(True) as db:
        first_kept=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
        # Record elapsed days with no freeze after the league's first recorded day.
        db.execute("""WITH RECURSIVE calendar(day) AS (
            SELECT MIN(day) FROM runs WHERE day<?
            UNION ALL SELECT date(day,'+1 day') FROM calendar WHERE date(day,'+1 day')<?
        ) INSERT INTO runs(day,manifest,status)
            SELECT day,json_object('day',day,'missed',json('true')),'expired' FROM calendar
            WHERE day IS NOT NULL AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.day=calendar.day)""",
                   (first_kept,first_kept))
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
    first_kept=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
    next_day=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
    official_query="""SELECT day,manifest FROM runs WHERE day BETWEEN ? AND ?
        AND status IN ('frozen','running') ORDER BY day DESC"""

    def runnable_manifest(row, current, report_mismatch=False):
        candidate=row['day']
        if current < cutoff(candidate)+60_000_000:
            return None
        manifest=json.loads(row['manifest'])
        if not compatible_revision(manifest.get('revision'),release):
            if report_mismatch:
                print(f'frozen evaluator revision differs for {candidate}; restore pinned evaluator',file=sys.stderr)
            return None
        return manifest

    with store.tx() as db:
        pending=db.execute(official_query,(first_kept,day)).fetchall()
    attempted_official=False
    for row in pending:
        candidate=row['day']
        current=now() if at is None else ts
        manifest=runnable_manifest(row,current,report_mismatch=True)
        if manifest is None:
            continue
        # Old runs can use the remaining day once today's official work has finished.
        lease=cutoff(next_day)
        if candidate!=day:
            with store.tx() as db:
                today=db.execute('SELECT status FROM runs WHERE day=?',(day,)).fetchone()
            if not today or today['status'] in ('frozen','running'):
                lease=min(lease,current+60_000_000)
        if current>=lease:
            break
        attempted_official=True
        try:
            evaluate(store,manifest,demo,parallel,lease if at is None else None)
        except Exception as exc:
            print(f'retryable evaluation failure for {candidate}: {type(exc).__name__}',file=sys.stderr)
    # Runnable official work retains priority over daytime rank estimates.
    if attempted_official:
        return
    current=now() if at is None else ts
    with store.tx(True) as db:
        # Expire stale estimates from prior days and recover crashed running estimates under .work.lock.
        db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day<? AND status IN ('queued','running')",
                   (current,'已跨日，未完成估榜已自动取消',day))
        if current>=cutoff(day,23)+35*60_000_000:
            db.execute("UPDATE estimates SET status='failed',finished=?,error=? WHERE day=? AND status IN ('queued','running')",
                       (current,'接近 00:00 冻结窗口，估榜已自动停止，未消耗明日名额',day))
            return
        db.execute("UPDATE estimates SET status='queued' WHERE day=? AND status='running'",(day,))
    if current<cutoff(day,8):
        return
    for _ in range(5):
        current=now() if at is None else ts
        if current>=cutoff(day,23)+35*60_000_000:
            break
        with store.tx() as db:
            if any(runnable_manifest(row,current) is not None for row in db.execute(official_query,(first_kept,day))):
                break
            nxt=db.execute("SELECT team FROM estimates WHERE day=? AND status='queued' ORDER BY created ASC LIMIT 1",(day,)).fetchone()
        if not nxt:
            break
        est_lease=min(cutoff(day,23)+45*60_000_000, current+ESTIMATE_LEASE)
        try:
            run_estimate(store,day,nxt['team'],demo,est_lease if at is None else None,parallel=parallel)
        except SandboxUnavailable:
            break

def _run_locked(store, action, demo):
    # Separate roles on the same database. A stuck evaluator cannot keep the
    # control loop from freezing the next date or publishing any ready day.
    lock_path=str(store.path)+'.'+action+'.lock'
    with os.fdopen(os.open(lock_path,os.O_WRONLY|os.O_CREAT,0o600),'w') as lock:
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
    os.umask(0o007 if os.environ.get('ARENA_DB_GROUP') else 0o077)
    store=Store(opt.db)
    if opt.cmd=='invite':
        if not 1<=opt.group<=MAX_COURSE_GROUP:
            p.error('课程组号须在 01–99 之间')
        print(store.invite(opt.group))
    elif opt.cmd=='status':
        with store.tx() as db:
            for r in db.execute("SELECT day,status,published,(SELECT COUNT(*) FROM seeds WHERE seeds.day=runs.day AND seeds.result IS NOT NULL) AS finished_seeds FROM runs ORDER BY day DESC LIMIT 14"):
                print(dump(dict(r)))
    elif opt.cmd=='configure':
        with open(opt.json_file,encoding='utf-8') as f:
            settings=json.load(f)
        if not isinstance(settings,dict) or set(settings)-{'seed_count','fixed_seeds','aggregation','reference'}:
            p.error('只能配置种子数量、固定种子、汇总方式和不计分强基准')
        store.set_config(config_of(settings))
    else:
        _run_locked(store,opt.cmd,os.environ.get('ARENA_DEMO')=='1')
if __name__=='__main__':
    main()

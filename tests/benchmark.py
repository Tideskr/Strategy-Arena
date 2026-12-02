"""Synthetic full-volume run; local-wire does NOT claim production isolation."""
from concurrent.futures import ProcessPoolExecutor
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import threading
import time
import uuid

from arena.engine import config_of, run
from arena.guest import execute, load
from arena.pool import GuestPool
from arena.sandbox import EXAMPLES, Guest, preflight
from tests.bench_metrics import DockerMemory, duration_ms

FIXTURES = Path(__file__).with_name('fixtures')
MIXED = tuple((FIXTURES/f'{name}.py').read_bytes() for name in ('adaptive', 'randomized', 'rollouts'))
REFERENCE = tuple(EXAMPLES[name] for name in sorted(EXAMPLES))
COMPUTE_HEAVY = (FIXTURES/'compute_heavy.py').read_bytes()
PROFILES = {'reference': REFERENCE, 'mixed': REFERENCE + MIXED,
            'heavy': (REFERENCE[0], MIXED[0], MIXED[1], COMPUTE_HEAVY)}


class BenchmarkGuest(Guest):
    """CLI-only explicit fixture membership; the submission API uses Guest."""
    def __init__(self, source, demo=False, *, scope=None, cold=None):
        super().__init__(source,demo,scope=scope)
        self.cold=cold

    def open(self):
        begin=time.monotonic()
        super().open()
        if self.cold is not None:
            self.cold.append(time.monotonic()-begin)

    def _demo_source_allowed(self, source):
        return source in REFERENCE or source in MIXED or source == COMPUTE_HEAVY


def league(idx, groups, mode, rounds, limit, profile, scope=None):
    fixture_cycle = PROFILES[profile]
    players = {i: fixture_cycle[(i-1) % len(fixture_cycle)] for i in range(1, groups+1)}
    c = config_of(dict(rounds=rounds))
    stats = dict(starts=0, evictions=0, peak_live=0)
    cold=[]
    if mode == 'engine':
        compiled = {i:load(s.decode()) for i,s in players.items()}
        def call(i,args,seed):
            return execute(compiled[i],args,seed),None
        result = run(players,call,idx,c)
    else:
        guests={i:BenchmarkGuest(src,mode=='local-wire',scope=scope,cold=cold) for i,src in players.items()}
        with GuestPool(guests,limit) as pool:
            result = run(players,pool.call,idx,c)
            stats = {key:getattr(pool,key) for key in stats}
    errors = Counter()
    for counts in result['errors'].values():
        errors.update(counts)
    scores = hashlib.sha256(json.dumps(result['scores'],sort_keys=True).encode()).hexdigest()
    return dict(calls=result['calls'],matches=result['matches'],errors=dict(errors),scores=scores,cold=cold,**stats)


def rss(root):
    rows={}
    try:
        processes=list(Path('/proc').iterdir())
        page_size=os.sysconf('SC_PAGE_SIZE')
    except (AttributeError,OSError,ValueError):
        return None
    for p in processes:
        if not p.name.isdecimal():
            continue
        try:
            fields=(p/'stat').read_text().rsplit(')',1)[1].split()
            rows[int(p.name)]=int(fields[1]),int(fields[21])
        except (OSError,IndexError,ValueError):
            continue
    ids={root}
    for _ in range(8):
        new=ids|{pid for pid,(pp,_) in rows.items() if pp in ids}
        if new==ids: break
        ids=new
    return sum(rows[i][1] for i in ids if i in rows)*page_size


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--groups',type=int,default=47)
    p.add_argument('--rounds',type=int,default=8)
    p.add_argument('--seeds',type=int,default=5)
    p.add_argument('--parallel',type=int,default=2)
    p.add_argument('--cap',type=int,default=52,help='maximum live guests per active seed (wire modes)')
    p.add_argument('--mode',choices=('engine','local-wire','runsc'),default='local-wire')
    p.add_argument('--profile',choices=tuple(PROFILES),default='mixed')
    p.add_argument('--docker-stats-interval',type=float,default=3.0,
                   help='sampling interval in seconds for runsc (0 disables sampling)')
    p.add_argument('--require-docker-stats',action='store_true',
                   help='exit nonzero if runsc run yields no usable Docker memory sample')
    p.add_argument('--allow-fallback',action='store_true',help='return success even if decisions timed out or failed')
    o=p.parse_args()
    if not (2<=o.groups<=52 and 1<=o.rounds<=8 and 1<=o.seeds<=5 and 1<=o.parallel<=5 and 2<=o.cap<=52):
        p.error('require 2–52 groups, 1–8 rounds, 1–5 seeds/parallel and 2–52 per-seed cap')
    if not (o.docker_stats_interval==0 or .5<=o.docker_stats_interval<=60):
        p.error('Docker stats interval must be 0 (disabled) or 0.5–60 seconds')
    if o.require_docker_stats and (o.mode!='runsc' or o.docker_stats_interval==0):
        p.error('--require-docker-stats requires runsc and sampling enabled')
    workers=min(o.parallel,o.seeds)
    limit=workers*min(o.cap,o.groups) if o.mode!='engine' else 0
    scope='benchmark-'+uuid.uuid4().hex if o.mode=='runsc' else None
    docker=DockerMemory(scope,limit,o.docker_stats_interval) if scope and o.docker_stats_interval else None
    if o.mode!='engine':
        preflight(o.mode=='local-wire')
    stop=threading.Event()
    peak=[None]

    def monitor():
        while not stop.is_set():
            reading=rss(os.getpid())
            if reading is not None:
                peak[0]=max(peak[0] or 0,reading)
            stop.wait(.25)

    begin=time.monotonic()
    # Start the worker processes before starting the memory sampling thread.
    with ProcessPoolExecutor(max_workers=workers) as executor:
        jobs=[executor.submit(league,i,o.groups,o.mode,o.rounds,o.cap,o.profile,scope) for i in range(o.seeds)]
        threads=[threading.Thread(target=monitor)]
        if docker is not None:
            threads.append(threading.Thread(target=docker.monitor,args=(stop,)))
        for thread in threads:
            thread.start()
        try:
            results=[f.result() for f in jobs]
        finally:
            # Do not charge an in-flight stats subprocess to game runtime.
            sec=time.monotonic()-begin
            stop.set()
            for thread in threads:
                thread.join()
    calls = sum(r['calls'] for r in results)
    matches = sum(r['matches'] for r in results)
    errors=Counter()
    for r in results:
        errors.update(r['errors'])
    print(json.dumps(dict(mode=o.mode,profile=o.profile,groups=o.groups,rounds=o.rounds,seeds=o.seeds,parallel=workers,
                          cap_per_seed=o.cap,calls=calls,matches=matches,seconds=round(sec,3),calls_per_sec=round(calls/sec,1),
                          start_attempts=sum(r['starts'] for r in results),evictions=sum(r['evictions'] for r in results),
                          peak_slots_per_seed=[r['peak_live'] for r in results],
                          max_concurrent_slots=limit,
                          fallbacks=dict(errors),scores_digest=[r['scores'] for r in results],
                          cold_start_ms=duration_ms([t for r in results for t in r['cold']]),
                          timeout_count=errors['timeout'],exception_count=errors['exception'],
                          process_tree_peak_mib=round(peak[0]/2**20,1) if peak[0] is not None else None,
                          peak_excludes_external_docker_daemon=True,
                          docker_memory=docker.report() if docker else None)))
    if o.require_docker_stats and not docker.valid:
        raise SystemExit('runsc completed but no usable Docker memory sample was collected')
    if errors and not o.allow_fallback:
        raise SystemExit('unexpected strategy errors; metrics above include fallback')

if __name__=='__main__':
    main()

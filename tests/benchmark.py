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

from arena.engine import config_of, run
from arena.guest import execute, load
from arena.pool import GuestPool
from arena.sandbox import EXAMPLES, Guest, preflight

FIXTURES = Path(__file__).with_name('fixtures')
MIXED = tuple((FIXTURES/f'{name}.py').read_bytes() for name in ('adaptive', 'randomized', 'rollouts'))
REFERENCE = tuple(EXAMPLES[name] for name in sorted(EXAMPLES))
COMPUTE_HEAVY = (FIXTURES/'compute_heavy.py').read_bytes()
PROFILES = {'reference': REFERENCE, 'mixed': REFERENCE + MIXED,
            'heavy': (REFERENCE[0], MIXED[0], MIXED[1], COMPUTE_HEAVY)}


class BenchmarkGuest(Guest):
    """CLI-only explicit fixture membership; the submission API uses Guest."""
    def _demo_source_allowed(self, source):
        return source in REFERENCE or source in MIXED or source == COMPUTE_HEAVY


def league(idx, groups, mode, rounds, limit, profile):
    fixture_cycle = PROFILES[profile]
    players = {i: fixture_cycle[(i-1) % len(fixture_cycle)] for i in range(1, groups+1)}
    c = config_of(dict(rounds=rounds))
    stats = dict(starts=0, evictions=0, peak_live=0)
    if mode == 'engine':
        compiled = {i:load(s.decode()) for i,s in players.items()}
        def call(i,args,seed):
            return execute(compiled[i],args,seed),None
        result = run(players,call,idx,c)
    else:
        with GuestPool({i:BenchmarkGuest(src, mode=='local-wire') for i,src in players.items()}, limit) as pool:
            result = run(players,pool.call,idx,c)
            stats = {key:getattr(pool,key) for key in stats}
    errors = Counter()
    for counts in result['errors'].values():
        errors.update(counts)
    scores = hashlib.sha256(json.dumps(result['scores'],sort_keys=True).encode()).hexdigest()
    return dict(calls=result['calls'],matches=result['matches'],errors=dict(errors),scores=scores,**stats)


def rss(root):
    rows={}
    for p in Path('/proc').iterdir():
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
    return sum(rows[i][1] for i in ids if i in rows)*os.sysconf('SC_PAGE_SIZE')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--groups',type=int,default=47)
    p.add_argument('--rounds',type=int,default=8)
    p.add_argument('--seeds',type=int,default=5)
    p.add_argument('--parallel',type=int,default=2)
    p.add_argument('--cap',type=int,default=52,help='maximum live guests per active seed (wire modes)')
    p.add_argument('--mode',choices=('engine','local-wire','runsc'),default='local-wire')
    p.add_argument('--profile',choices=tuple(PROFILES),default='mixed')
    p.add_argument('--allow-fallback',action='store_true',help='return success even if decisions timed out or failed')
    o=p.parse_args()
    if not (2<=o.groups<=52 and 1<=o.rounds<=8 and 1<=o.seeds<=5 and 1<=o.parallel<=5 and 2<=o.cap<=52):
        p.error('require 2–52 groups, 1–8 rounds, 1–5 seeds/parallel and 2–52 per-seed cap')
    workers=min(o.parallel,o.seeds)
    if o.mode!='engine':
        preflight(o.mode=='local-wire')
    stop=threading.Event()
    peak=[0]

    def monitor():
        while not stop.is_set():
            peak[0]=max(peak[0],rss(os.getpid()))
            stop.wait(.25)

    begin=time.monotonic()
    # Start the worker processes before starting the memory sampling thread.
    with ProcessPoolExecutor(max_workers=workers) as executor:
        jobs=[executor.submit(league,i,o.groups,o.mode,o.rounds,o.cap,o.profile) for i in range(o.seeds)]
        thread=threading.Thread(target=monitor)
        thread.start()
        try:
            results=[f.result() for f in jobs]
        finally:
            stop.set()
            thread.join()
    sec=time.monotonic()-begin
    calls = sum(r['calls'] for r in results)
    matches = sum(r['matches'] for r in results)
    errors=Counter()
    for r in results:
        errors.update(r['errors'])
    print(json.dumps(dict(mode=o.mode,profile=o.profile,groups=o.groups,rounds=o.rounds,seeds=o.seeds,parallel=workers,
                          cap_per_seed=o.cap,calls=calls,matches=matches,seconds=round(sec,3),calls_per_sec=round(calls/sec,1),
                          start_attempts=sum(r['starts'] for r in results),evictions=sum(r['evictions'] for r in results),
                          peak_slots_per_seed=[r['peak_live'] for r in results],
                          max_concurrent_slots=workers*min(o.cap,o.groups) if o.mode!='engine' else 0,
                          fallbacks=dict(errors),scores_digest=[r['scores'] for r in results],
                          process_tree_peak_mib=round(peak[0]/2**20,1),peak_excludes_external_docker_daemon=True)))
    if errors and not o.allow_fallback:
        raise SystemExit('unexpected strategy errors; metrics above include fallback')

if __name__=='__main__':
    main()

"""Synthetic full-volume run; the default backend does NOT claim production isolation."""
from concurrent.futures import ProcessPoolExecutor
import argparse
import json
import os
from pathlib import Path
import threading
import time

from arena.engine import config_of, run
from arena.guest import execute, load
from arena.sandbox import EXAMPLES, Guest, preflight

def league(idx, groups, mode, rounds):
    demo=mode=='local-wire'
    players={i:list(EXAMPLES.values())[i%len(EXAMPLES)] for i in range(1,groups+1)}
    c=config_of(dict(rounds=rounds))
    guests={}
    if mode=='engine':
        compiled={i:load(s.decode()) for i,s in players.items()}
        def call(i,args,seed):
            return execute(compiled[i],args,seed),None
    else:
        guests={i:Guest(src,demo) for i,src in players.items()}
        def call(i,args,seed):
            return guests[i].call(args,seed)
    try:
        r=run(players,call,idx,c)
        if any(r['errors'].values()):
            raise RuntimeError('unexpected error in reference strategy')
        return r['calls'],r['matches']
    finally:
        for guest in guests.values(): guest.close()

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
    p=argparse.ArgumentParser()
    p.add_argument('--groups',type=int,default=47)
    p.add_argument('--rounds',type=int,default=8)
    p.add_argument('--seeds',type=int,default=5)
    p.add_argument('--parallel',type=int,default=2)
    p.add_argument('--mode',choices=('engine','local-wire','runsc'),default='local-wire')
    o=p.parse_args()
    if o.mode!='engine':
        preflight(o.mode=='local-wire')
    stop=threading.Event()
    peak=[0]
    def monitor():
        while not stop.is_set():
            peak[0]=max(peak[0],rss(os.getpid()))
            stop.wait(.5)
    begin=time.monotonic()
    # Start worker processes before starting the memory sampling thread.
    with ProcessPoolExecutor(max_workers=o.parallel) as pool:
        jobs=[pool.submit(league,i,o.groups,o.mode,o.rounds) for i in range(o.seeds)]
        thread=threading.Thread(target=monitor)
        thread.start()
        try:
            results=[f.result() for f in jobs]
        finally:
            stop.set()
            thread.join()
    sec=time.monotonic()-begin
    calls,matches=map(sum,zip(*results))
    print(json.dumps(dict(mode=o.mode,groups=o.groups,rounds=o.rounds,seeds=o.seeds,parallel=o.parallel,
                          calls=calls,matches=matches,seconds=round(sec,3),calls_per_sec=round(calls/sec,1),
                          process_tree_peak_mib=round(peak[0]/2**20,1),peak_excludes_external_docker_daemon=True)))
if __name__=='__main__':
    main()

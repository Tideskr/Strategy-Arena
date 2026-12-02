import json
import unittest
from arena.engine import config_of, run, rank, PAYOUT
from arena.guest import load, execute

class Engine(unittest.TestCase):
    def test_payoff_and_simultaneity(self):
        for a,b,expected in [('c','c',(70,70)),('b','b',(-45,-45)),('b','c',(120,-170))]:
            calls=[]
            def fn(i,args,seed):
                _,step,my,x,opp,y,*_=args
                self.assertEqual((len(x),len(y)),(step,step))
                self.assertEqual((my,opp),(i,3-i))
                calls.append((my,step))
                return (a if i==1 else b),None
            r=run([1,2],fn,0,config_of({'rounds':1}))
            self.assertEqual(tuple(r['scores'].values()),expected)
            self.assertEqual(calls,[(i,t) for t in range(25) for i in (1,2)])
    def test_pair_coverage(self):
        seen=set()
        def fn(i,a,s):
            self.assertNotEqual(a[2],a[4])
            if a[1]==0: seen.add((a[0],a[2],a[4]))
            return 'c',None
        res=run(range(1,5),fn,17,config_of({}))
        self.assertEqual(len(seen),8*4*3)
        self.assertEqual((res['matches'],res['calls']),(48,2400))
    def test_history_padding_alignment_and_rotation(self):
        checks=[]
        def fn(i,a,s):
            x,y=a[-2:]
            self.assertIsInstance(x,tuple)
            self.assertEqual((len(x),len(y)),(20,20))
            self.assertTrue(all(len(row)==25 for row in (*x,*y)))
            self.assertTrue(all((j=='m')==(k=='m') for r,t in zip(x,y) for j,k in zip(r,t)))
            self.assertTrue(all(j in ('b','m') for r in x for j in r))
            checks.append(any('b' in row for row in x))
            return 'b',None
        run(range(1,6),fn,7,config_of({'mask':.3,'history':'round'}))
        self.assertFalse(any(checks[:500]))
        self.assertTrue(any(checks[500:]))
    def test_resampling(self):
        for sampling in ('match','call'):
            views=set()
            def fn(i,a,s):
                if a[0]==1: views.add(a[-2:])
                return 'b',None
            run([1,2],fn,2,config_of({'rounds':2,'mask':.5,'sampling':sampling}))
            self.assertEqual(len(views)==2,sampling=='match')
    def test_error_fallback_limit(self):
        def fn(i,a,s):
            if i==2: return 'c',None
            return [('b','timeout'),('b','exception'),('oops',None)][a[1]]
        r=run([1,2],fn,11,config_of({'rounds':1}))
        self.assertEqual(r['calls'],28)
        self.assertEqual(r['scores'],{1:70,2:70})
        self.assertEqual(r['errors'][1],dict(timeout=1,exception=1,invalid=1))
    def test_replay_and_restore(self):
        saved=[]
        cfg=config_of({'rounds':3})
        def fn(i,a,s): return 'b' if s%4==0 else 'c',None
        first=run(range(1,5),fn,33,cfg,checkpoint=lambda x:saved.append(json.loads(json.dumps(x))))
        self.assertEqual(first,run(range(1,5),fn,33,cfg,saved[0]))
        self.assertEqual(first,run(range(1,5),fn,33,cfg))
    def test_rank_and_bad_config(self):
        self.assertEqual([r['rank'] for r in rank({2:7,3:8,4:7,1:-1})],[1,2,2,4])
        for c in [{'mask':float('nan')},{'fixed_seeds':[1]*5},{'secret':'oops'}]:
            with self.assertRaises(ValueError): config_of(c)
    def test_clean_globals_and_deterministic_rng(self):
        code=load("import random\nMOVES=('c','b')\ndef strategy(*args):\n return random.choice(MOVES)")
        self.assertEqual(execute(code,(0,)*9,384),execute(code,(0,)*9,384))
        for src in ["x=[]\ndef strategy(*args): pass","import os","def strategy(x=[]): pass","global x"]:
            with self.assertRaises(ValueError): load(src)

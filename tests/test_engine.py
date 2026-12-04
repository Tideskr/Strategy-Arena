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
        for src in ["import os","def strategy(x=[]): pass","global x"]:
            with self.assertRaises(ValueError): load(src)
    def test_reference_exhibition_is_isolated_and_resumable(self):
        cfg=config_of({'rounds':3,'baselines':{'bayes_lite':1},'reference':{'name':'tft'}})
        def fn(i,a,s):
            if i==20000:
                return ('b' if a[5] and a[5][-1]=='b' else 'c'),None
            if a[4]==20000 and i==1 and a[0]==0 and a[1]<3:
                return 'c','exception'
            return ('b' if (i+s)%3==0 else 'c'),None
        without_ref=run([1,2,10000],fn,99,cfg)
        saved=[]
        with_ref=run([1,2,10000,20000],fn,99,cfg,checkpoint=lambda x:saved.append(json.loads(json.dumps(x))),ref_id=20000)
        for key in ('scores','errors','calls','matches'):
            self.assertEqual(with_ref[key],without_ref[key])
        self.assertEqual(set(with_ref['ref_scores']),{1,2})
        self.assertEqual(set(with_ref['ref_opp_scores']),{1,2})
        resumed=run([1,2,10000,20000],fn,99,cfg,saved[0],ref_id=20000)
        self.assertEqual(with_ref,resumed)
    def test_bayes_lite_example_passes_policy(self):
        from pathlib import Path
        src=(Path(__file__).resolve().parents[1]/'examples'/'bayes_lite.py').read_text(encoding='utf-8')
        code=load(src)
        h=(('m',)*25,)*20
        self.assertIn(execute(code,(0,0,1,(),2,(),PAYOUT,h,h),7),('c','b'))
        self.assertEqual(execute(code,(0,24,1,('c',)*24,2,('c',)*24,PAYOUT,h,h),7),'b')

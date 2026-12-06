import hashlib
import json
import random
import unittest
from arena.engine import DEFAULT, config_of, course_league, estimate_seed, run, rank, PAYOUT
from arena.guest import load, execute

class Engine(unittest.TestCase):
    def test_course_schedule_and_observations_match_the_2026_package(self):
        seed=2024
        rng=random.Random(seed*1000+3)
        observed=[]
        def call(player,args,_):
            if player==1:
                move=args[5][-1] if args[5] else 'c'
            elif player==2:
                move='b'
            elif player==3:
                move=rng.choice(('c','b'))
            else:
                row=args[7][-1]
                move='b' if 0<row.count('m')<len(row) else 'c'
            observed.append((args,move))
            return move,None
        result=run((1,2,3,4),call,seed,course_league(DEFAULT))
        self.assertEqual(result['scores'],{1:88,2:974,3:-184,4:-1100})
        self.assertEqual(len(observed),2400)
        # Trace from the official package's run_tournament for the same four policies.
        self.assertEqual(hashlib.sha256(repr(observed).encode()).hexdigest(),
                         'e94ff0a1b01c187fc41ab37775cc1308035d0419ffc9fa6578385d20e94a5ec6')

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
        self.assertEqual(with_ref['ref_errors'],{1:{'exception':3},2:{},20000:{}})
        resumed=run([1,2,10000,20000],fn,99,cfg,saved[0],ref_id=20000)
        self.assertEqual(with_ref,resumed)
        legacy=next(frame for frame in saved if frame['next_round']==1 and frame['next_match']==0)
        self.assertNotIn('next_ref_match',legacy)
        self.assertEqual(with_ref,run([1,2,10000,20000],fn,99,cfg,legacy,ref_id=20000))
        # Reference-side errors are also captured under ref_id (capped at error_limit=3).
        ref_err=run([1,2,20000],lambda i,a,s: ('c','timeout') if i==20000 and a[0]==0 and a[1]<2 else ('c',None),7,cfg,ref_id=20000)
        self.assertEqual(ref_err['ref_errors'][20000],{'timeout':3})
    def test_reference_exhibition_has_no_group_order_bias(self):
        cfg=config_of({'rounds':3,'mask':0.0,'schedule':'shuffle','history':'immediate','reference':{'name':'tft'}})
        groups=list(range(1,31))
        seen_hist_counts={r:{} for r in range(3)}
        seen_orders={r:[] for r in range(3)}
        def fn_identical(i,a,s):
            rnd,step,my,_,opp,_,__,opp_self,opp_vs=a
            if opp==20000 and step==0:
                seen_orders[rnd].append(my)
                seen_hist_counts[rnd][my]=sum(1 for row in opp_self if row[0]!='m')
            if i==20000:
                return ('b' if a[5] and a[5][-1]=='b' else 'c'),None
            # History-sensitive strategy: defects only when opponent has visible history.
            has_hist=any(row[0]!='m' for row in opp_self)
            return ('b' if has_hist else 'c'),None
        res=run([*groups,20000],fn_identical,123,cfg,ref_id=20000)
        # Every student sees identical reference history length within each round (0 in r0, 20 in r1/r2).
        self.assertEqual(set(seen_hist_counts[0].values()),{0})
        self.assertEqual(set(seen_hist_counts[1].values()),{20})
        self.assertEqual(set(seen_hist_counts[2].values()),{20})
        # Execution order is shuffled per round rather than fixed ascending group order.
        self.assertNotEqual(seen_orders[0],groups)
        self.assertNotEqual(seen_orders[0],seen_orders[1])
        # Identical strategies receive identical scores regardless of group number.
        self.assertEqual(len(set(res['ref_scores'].values())),1)
        self.assertEqual(len(set(res['ref_opp_scores'].values())),1)
        # Heterogeneous groups (low=AllD, high=AllC): rolling 20-match ref_hist window in round 1
        # must sample both low and high groups instead of only the last 20 ascending group numbers.
        r1_ref_opp_defects=[]
        def fn_hetero(i,a,s):
            rnd,step,my,_,opp,_,__,opp_self,opp_vs=a
            if opp==20000 and rnd==1 and step==0 and my==1:
                r1_ref_opp_defects.extend(1 if row[0]=='b' else 0 for row in opp_vs if row[0]!='m')
            if i==20000:
                return 'c',None
            return ('b' if my<=15 else 'c'),None
        run([*groups,20000],fn_hetero,456,cfg,ref_id=20000)
        self.assertEqual(len(r1_ref_opp_defects),20)
        self.assertGreater(sum(r1_ref_opp_defects),0)
        self.assertLess(sum(r1_ref_opp_defects),20)
    def test_bayes_lite_example_passes_policy(self):
        from pathlib import Path
        src=(Path(__file__).resolve().parents[1]/'examples'/'bayes_lite.py').read_text(encoding='utf-8')
        code=load(src)
        h=(('m',)*25,)*20
        self.assertIn(execute(code,(0,0,1,(),2,(),PAYOUT,h,h),7),('c','b'))
        self.assertEqual(execute(code,(0,24,1,('c',)*24,2,('c',)*24,PAYOUT,h,h),7),'b')
    def test_round_snapshots_and_estimate_seed_identity_and_accuracy(self):
        # 1. Under history='round', estimate_seed on the unchanged target must match run() bit-for-bit,
        #    including across checkpoint resume and ref_id exhibition.
        cfg_round=config_of({'rounds':4,'mask':0.2,'history':'round','schedule':'shuffle','reference':{'name':'tft'}})
        roster=list(range(1,15))
        def mixed(i,a,s):
            if i==20000:
                return ('b' if a[5] and a[5][-1]=='b' else 'c'),None
            kind=i%4
            if kind==0: return 'c',None
            if kind==1: return 'b',None
            if kind==2: return ('b' if a[5] and a[5][-1]=='b' else 'c'),None
            # Reputation-sensitive: defects if opponent defected >30% in visible history.
            opp_self=a[7]
            seen=[m for row in opp_self for m in row if m!='m']
            if seen and seen.count('b')/len(seen)>0.3:
                return 'b',None
            return ('b' if a[5] and a[5][-1]=='b' else 'c'),None
        frames=[]
        full=run([*roster,20000],mixed,777,cfg_round,checkpoint=lambda f:frames.append(json.loads(json.dumps(f))),
                 checkpoint_matches=20,ref_id=20000,record_snapshots=True)
        resumed=run([*roster,20000],mixed,777,cfg_round,start=frames[1],ref_id=20000,record_snapshots=True)
        self.assertEqual(full['scores'],resumed['scores'])
        self.assertEqual(full['round_snapshots'],resumed['round_snapshots'])
        for target in (1,3,4,7):
            est=estimate_seed(target,[*roster,20000],mixed,777,cfg_round,full['round_snapshots'],
                              ref_id=20000,ref_snapshots=full['ref_snapshots'])
            self.assertEqual(est['score'],full['scores'][target])
            self.assertEqual(est['ref_score'],full['ref_scores'][target])
            self.assertEqual(est['ref_opp_score'],full['ref_opp_scores'][target])
        # 2. Under history='immediate' on a 24-player league, swapping target's strategy produces
        #    a mean-field estimate closely matching a true full re-run.
        cfg_imm=config_of({'rounds':4,'mask':0.2,'history':'immediate','schedule':'shuffle'})
        roster24=list(range(1,25))
        base=run(roster24,mixed,999,cfg_imm,record_snapshots=True)
        def swapped(i,a,s):
            if i==4:
                return 'b',None  # Switch group 4 from AllC to AllD
            return mixed(i,a,s)
        true_after=run(roster24,swapped,999,cfg_imm)
        est_after=estimate_seed(4,roster24,swapped,999,cfg_imm,base['round_snapshots'])
        rel_err=abs(est_after['score']-true_after['scores'][4])/max(1,abs(true_after['scores'][4]))
        self.assertLess(rel_err,0.08)

    def test_estimate_keeps_expired_matches_out_of_frozen_opponent_history(self):
        cfg=config_of({'rounds':2,'mask':0,'history':'round','schedule':'sorted'})
        roster=list(range(1,25))

        def decide(group,args,seed):
            if group!=1:
                return 'c',None
            betrayed=args[0]==0 or any('b' in row for row in args[8])
            return ('b' if betrayed else 'c'),None

        full=run(roster,decide,0,cfg,record_snapshots=True)
        snapshots=full['round_snapshots']
        for opponent in roster[1:]:
            self.assertFalse(any(entry[0]==1 for entry in snapshots['1'][str(opponent)]))
        estimate=estimate_seed(1,roster,decide,0,cfg,snapshots)
        self.assertEqual(estimate['score'],full['scores'][1])

    def test_estimate_applies_errors_observed_before_the_target_match(self):
        cfg=config_of({'rounds':1,'mask':0,'history':'round','schedule':'sorted','reference':{'name':'tft'}})
        target, reference = 11, 20000
        roster=[*range(1,12),reference]

        def decide(group,args,seed):
            if group in (1,reference):
                return ('c','exception') if args[4]==2 else ('b',None)
            return 'c',None

        frames=[]
        official=run(roster,decide,7,cfg,ref_id=reference,record_snapshots=True,checkpoint_matches=4,
                     checkpoint=lambda state:frames.append(json.loads(json.dumps(state))))
        resumed=run(roster,decide,7,cfg,start=frames[0],ref_id=reference,record_snapshots=True)
        self.assertEqual(official['match_error_counts'],resumed['match_error_counts'])
        estimate=estimate_seed(target,roster,decide,7,cfg,official['round_snapshots'],ref_id=reference,
                               ref_snapshots=official['ref_snapshots'],match_error_counts=resumed['match_error_counts'])
        self.assertEqual(estimate['score'],official['scores'][target])
        self.assertEqual(estimate['score'],700)
        self.assertEqual(estimate['ref_score'],official['ref_scores'][target])
        self.assertEqual(estimate['ref_score'],70)

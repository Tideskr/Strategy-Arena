import fcntl
import io
import json
import os
import threading
import unittest
from concurrent.futures import Future
from contextlib import redirect_stderr
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from arena.engine import config_of, run
from arena.sandbox import EXAMPLES, SandboxUnavailable
from arena.scheduler import _run_locked, compatible_revision, evaluate, publish_payload, revision, run_estimate, tick, work
from arena.store import EstimateConflict, Store, cutoff

DAY = '2026-11-29'
PREVIOUS = '2026-11-28'
CFG = config_of({'rounds':1,'seed_count':1,'fixed_seeds':[7]})
MINUTE = 60_000_000


class Checkpoints(unittest.TestCase):
    def test_midround_resume_preserves_future_inputs_and_scores(self):
        roster = range(1,9)
        def trace_into(trace):
            def decide(group,args,seed):
                trace.append((group,args,seed))
                # Depend on a held view and per-decision seed, so stale or
                # advanced frozen histories can change future decisions.
                h = sum(row.count('b') for row in args[-1][-3:])
                return ('b' if (h+seed)%7 < 3 else 'c'), ('exception' if group==3 and seed%47==0 else None)
            return decide

        for timing in ('immediate','round'):
            for mode in ('match','call'):
                with self.subTest(timing=timing,mode=mode):
                    cfg=config_of({'history':timing,'sampling':mode,'rounds':2})
                    frames, before=[], []
                    result=run(roster,trace_into(before),98,cfg,
                               checkpoint=lambda s:frames.append(json.loads(json.dumps(s))),
                               checkpoint_matches=5)
                    choice=next(s for s in frames if (s['next_round'],s['next_match'])==(1,10))
                    self.assertIsInstance(choice['history']['1'][0][0],str)
                    self.assertEqual('round_history' in choice,timing=='round')
                    after=[]
                    resumed=run(roster,trace_into(after),98,cfg,start=choice)
                    self.assertEqual(result,resumed)
                    self.assertEqual(after,before[choice['calls']:])

    def test_legacy_checkpoint_on_round_boundary(self):
        cfg=config_of({'rounds':3,'history':'round'})
        fn=lambda i,a,s: ('b' if s%3==0 else 'c',None)
        frames=[]
        roster=range(1,6)
        outcome=run(roster,fn,12,cfg,checkpoint=frames.append)
        old=frames[0]
        del old['next_match']
        old['history']={i:[[list(a),list(b)] for a,b in rows] for i,rows in old['history'].items()}
        self.assertEqual(run(roster,fn,12,cfg,old),outcome)

    def test_no_incomplete_match_is_recorded(self):
        roster=range(1,6)
        cfg=config_of({'rounds':2,'schedule':'sorted'})
        frames=[]
        seen=0
        class Interrupted(RuntimeError):
            pass
        def decide(*_args):
            nonlocal seen
            seen+=1
            if seen==171:
                raise Interrupted()
            return 'c',None
        with self.assertRaises(Interrupted):
            run(roster,decide,12,cfg,checkpoint=frames.append,checkpoint_matches=2)
        self.assertEqual((frames[-1]['next_round'],frames[-1]['next_match'],frames[-1]['calls']),(0,3,150))
        resumed=run(roster,lambda *args:('c',None),12,cfg,frames[-1])
        self.assertEqual(resumed['calls'],1000)
        self.assertEqual(set(resumed['scores'].values()),{560})

    def test_reference_resume_keeps_completed_bouts_and_round_start_view(self):
        reference=20000
        roster=[*range(1,8),reference]
        cfg=config_of({'rounds':2,'history':'round','sampling':'call','reference':{'name':'allc'}})
        frames=[]

        def trace_into(trace, interrupt=False):
            def decide(group,args,seed):
                if args[0]==1 and args[4]==reference:
                    if args[1]==0:
                        trace.append(group)
                    if interrupt and len(trace)==5 and args[1]==2:
                        raise TimeoutError('interrupted reference bout')
                seen=sum(row.count('b') for row in args[7])
                return ('b' if (seen+seed)%5<2 else 'c'),None
            return decide

        full_trace=[]
        full=run(roster,trace_into(full_trace),12,cfg,ref_id=reference,record_snapshots=True)
        with self.assertRaisesRegex(TimeoutError,'interrupted reference bout'):
            run(roster,trace_into([],interrupt=True),12,cfg,ref_id=reference,record_snapshots=True,
                checkpoint=lambda frame:frames.append(json.loads(json.dumps(frame))),checkpoint_matches=3)
        self.assertTrue(any(f['next_round']==1 and f.get('next_ref_match')==3 for f in frames))
        saved=frames[-1]
        self.assertEqual((saved['next_round'],saved['next_match'],saved['next_ref_match']),(1,21,4))
        resumed_trace=[]
        resumed=run(roster,trace_into(resumed_trace),12,cfg,saved,ref_id=reference,record_snapshots=True)
        self.assertEqual(resumed_trace,full_trace[4:])
        self.assertEqual(json.loads(json.dumps(resumed)),json.loads(json.dumps(full)))


class ControlAndWork(unittest.TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Store(Path(root.name)/'arena.sqlite')
        self.rev=revision(True)
        self.cfg=CFG
        at=cutoff(PREVIOUS)-1
        for team in (1,2):
            self.store.enroll(self.store.invite(team),at)
            self.store.submit(team,EXAMPLES['allc'],at)

    def test_control_freezes_and_releases_while_work_lock_is_held(self):
        previous=self.store.freeze(PREVIOUS,self.cfg,self.rev,cutoff(PREVIOUS))
        evaluate(self.store,previous,True,1)
        running, release=threading.Event(), threading.Event()
        failures=[]
        def hold(*_args):
            running.set()
            if not release.wait(4):
                failures.append('worker hold timed out')
        sent=[]
        def record(store, day, at, origin, token):
            with store.tx(True) as db:
                row=db.execute('SELECT * FROM runs WHERE day=?',(day,)).fetchone()
                payload=publish_payload(json.loads(row['manifest']),row,at)
                sent.append((day,payload['status']))
                if payload['status']=='published':
                    db.execute('UPDATE runs SET published=1 WHERE day=?',(day,))
        with patch('arena.scheduler.work',hold), patch('arena.scheduler.sync',record), \
                patch('arena.scheduler.now',return_value=cutoff(DAY,8)), \
                patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':'https://example.com','ARENA_PUBLISH_TOKEN':'test'}):
            t=threading.Thread(target=_run_locked,args=(self.store,'work',True),daemon=True)
            t.start()
            try:
                self.assertTrue(running.wait(2))
                _run_locked(self.store,'tick',True)
                self.assertTrue(t.is_alive())
                self.assertIn((DAY,'delayed'),sent)
                self.assertIn((PREVIOUS,'published'),sent)
                with self.store.tx() as db:
                    self.assertEqual(db.execute('SELECT status FROM runs WHERE day=?',(DAY,)).fetchone()[0],'frozen')
            finally:
                release.set()
                t.join(2)
        self.assertFalse(failures)

    def test_clock_attempts_ready_backlog_when_new_freeze_fails(self):
        self.store.freeze(PREVIOUS,self.cfg,self.rev,cutoff(PREVIOUS))
        with patch.object(self.store,'freeze',side_effect=RuntimeError('freeze failed')), \
                patch('arena.scheduler.sync') as sync, \
                patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':'https://example.com'}), redirect_stderr(io.StringIO()):
            tick(self.store,True,cutoff(DAY,8))
        self.assertEqual(sync.call_args.args[1],PREVIOUS)

    def test_clock_status_sync_is_bounded_and_rotates_old_attempts(self):
        days=[(date.fromisoformat(DAY)-timedelta(days=n)).isoformat() for n in range(1,11)]
        for d in days:
            self.store.freeze(d,self.cfg,self.rev,cutoff(d))
        all_attempts=set()
        with patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':'https://example.com'}), redirect_stderr(io.StringIO()):
            for minute in range(12):
                with patch('arena.scheduler.sync',side_effect=RuntimeError('delivery unavailable')) as sync:
                    tick(self.store,True,cutoff(DAY,8)+MINUTE*minute)
                    per_tick=[item.args[1] for item in sync.call_args_list]
                    self.assertEqual(per_tick[0],DAY)
                    self.assertLessEqual(len(per_tick),3)
                    all_attempts.update(per_tick)
        self.assertEqual(all_attempts,{DAY,*days})

    def test_expiry_wins_over_an_inflight_seed_checkpoint(self):
        m=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        observed=[]
        def expired(*_args):
            if not observed:
                observed.append(True)
                cut=(date.fromisoformat(DAY)+timedelta(days=2)).isoformat()
                tick(self.store,True,cutoff(cut)-1)
                with self.store.tx() as db:
                    self.assertEqual(db.execute('SELECT status FROM runs WHERE day=?',(DAY,)).fetchone()[0],'running')
                tick(self.store,True,cutoff(cut))
            return 'c',None
        with patch('arena.scheduler.GuestPool.call',side_effect=expired), \
                patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':''}):
            with self.assertRaisesRegex(TimeoutError,'run no longer active'):
                evaluate(self.store,m,True,1)
        with self.store.tx() as db:
            self.assertEqual(db.execute('SELECT status FROM runs WHERE day=?',(DAY,)).fetchone()[0],'expired')
            self.assertEqual(tuple(db.execute('SELECT state,result FROM seeds WHERE day=?',(DAY,)).fetchone()),
                             (None,None))

    def test_skipped_freeze_is_published_as_expired_after_48_hours(self):
        self.store.freeze(PREVIOUS,self.cfg,self.rev,cutoff(PREVIOUS))
        expiry=cutoff((date.fromisoformat(DAY)+timedelta(days=2)).isoformat())
        with patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':''}):
            tick(self.store,True,expiry-1)
        with self.store.tx(True) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM runs WHERE day=?',(DAY,)).fetchone())
            db.execute('UPDATE runs SET published=1')

        with patch.dict('os.environ',{'ARENA_WORKER_ORIGIN':'https://example.com','ARENA_PUBLISH_TOKEN':'test'}), \
                patch('arena.scheduler.urllib.request.build_opener') as opener:
            sent=opener.return_value.open
            sent.return_value.__enter__.return_value.status=200
            tick(self.store,True,expiry)
            uploads=[json.loads(args[0].data) for args,_ in sent.call_args_list]
            self.assertIn((DAY,'expired'),[(p['day'],p['status']) for p in uploads])
        with self.store.tx() as db:
            row=db.execute('SELECT * FROM runs WHERE day=?',(DAY,)).fetchone()
            self.assertEqual((row['status'],row['published']),('expired',1))
            self.assertEqual(json.loads(row['manifest']),{'day':DAY,'missed':True})
            self.assertIsNone(db.execute('SELECT 1 FROM seeds WHERE day=?',(DAY,)).fetchone())

    def test_worker_enforces_minute_gate_and_pinned_revision(self):
        m=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        with patch('arena.scheduler.evaluate') as ev:
            work(self.store,True,cutoff(DAY)+MINUTE-1)
            ev.assert_not_called()
            work(self.store,True,cutoff(DAY)+MINUTE)
            self.assertEqual(ev.call_args.args[1],m)
            ev.reset_mock()
            with patch('arena.scheduler.revision',return_value={'new':'revision'}), redirect_stderr(io.StringIO()):
                work(self.store,True,cutoff(DAY)+MINUTE)
            ev.assert_not_called()

    def test_same_role_is_not_reentered(self):
        with open(str(self.store.path)+'.work.lock','a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with patch('arena.scheduler.work') as task:
                _run_locked(self.store,'work',True)
                task.assert_not_called()

    def test_zero_student_with_two_baselines_is_not_a_league(self):
        cfg=config_of({'baselines':{'allc':1,'alld':1},'seed_count':1})
        day='2026-11-27'  # before the preconfigured test entrants arrived
        m=self.store.freeze(day,cfg,self.rev,cutoff(day))
        self.assertEqual(len(m['players']),2)
        with patch('arena.scheduler.preflight') as pf:
            self.assertIsNone(evaluate(self.store,m,True,1))
            pf.assert_not_called()
        with self.store.tx() as db:
            row=db.execute('SELECT * FROM runs WHERE day=?',(day,)).fetchone()
            self.assertEqual(publish_payload(m,row,cutoff(day,8))['status'],'empty')

    def test_compatible_revision_ignores_host_python_patch(self):
        base=revision(True) | {'host_python':'3.12.12'}
        patched={**base,'host_python':'3.12.99'}
        self.assertTrue(compatible_revision(base,patched))
        self.assertFalse(compatible_revision(base,{**base,'host_python':'3.13.5'}))
        self.assertFalse(compatible_revision(base,{**base,'code':'0'*64}))
        self.assertFalse(compatible_revision(base,{**base,'sandbox_image':'sha256:'+'1'*64}))
        self.assertFalse(compatible_revision(base,{'new':'revision'}))

    def test_evaluate_aggregates_ref_errors_and_warns_on_reference_failure(self):
        cfg=config_of({'rounds':1,'seed_count':1,'fixed_seeds':[7],'reference':{'name':'tft'}})
        m=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        def fail_ref(pid,args,seed):
            if pid==20000:
                return 'c','timeout'
            return 'c',None
        err_buf=io.StringIO()
        with patch('arena.scheduler.GuestPool.call',side_effect=fail_ref), redirect_stderr(err_buf):
            res=evaluate(self.store,m,True,1)
        self.assertIn('ref_errors',res)
        self.assertEqual(res['ref_errors'][20000],{'timeout':3})
        self.assertIn('warning: strong reference errors',err_buf.getvalue())
        with patch('arena.store.now',return_value=cutoff(DAY,9)):
            overview=self.store.admin_overview()
        self.assertEqual(overview['runs'][0]['ref_error_count'],3)

    def evaluate_published(self, manifest):
        result=evaluate(self.store,manifest,True,1)
        with self.store.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(manifest['day'],))
        return result

    def test_unrunnable_older_round_does_not_block_estimates(self):
        stale=self.rev | {'code':'0'*64}
        self.store.freeze(PREVIOUS,self.cfg,stale,cutoff(PREVIOUS))
        today=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        self.evaluate_published(today)
        when=cutoff(DAY,9)
        self.store.request_estimate(1,when)
        with redirect_stderr(io.StringIO()) as messages:
            work(self.store,True,when+1)
        self.assertIn(f'frozen evaluator revision differs for {PREVIOUS}',messages.getvalue())
        with self.store.tx() as db:
            self.assertEqual(db.execute('SELECT status FROM runs WHERE day=?',(PREVIOUS,)).fetchone()[0],'frozen')
            self.assertEqual(db.execute('SELECT status FROM estimates WHERE day=? AND team=1',(DAY,)).fetchone()[0],'ready')

    def test_exact_rank_uses_rescored_opponents_and_unscaled_newcomer_scores(self):
        self.store.submit(2,EXAMPLES['alld'],cutoff(DAY)-1)
        today=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        self.evaluate_published(today)
        when=cutoff(DAY,9)

        self.store.submit(1,EXAMPLES['alld'],when-1)
        self.store.request_estimate(1,when)
        revised=run_estimate(self.store,DAY,1,True)
        self.assertEqual((revised['mode'],revised['score'],revised['rank']),('exact',-45,1))
        self.assertEqual(revised['baseline_rank'],2)

        self.store.enroll(self.store.invite(3),when)
        self.store.submit(3,EXAMPLES['alld'],when+1)
        self.store.request_estimate(3,when+2)
        newcomer=run_estimate(self.store,DAY,3,True)
        self.assertEqual((newcomer['score'],newcomer['rank'],newcomer['total_groups']),(38,1,3))
        self.assertIsNone(newcomer['baseline_rank'])

    def test_estimate_match_average_counts_weighted_baseline_once(self):
        cfg=config_of({'rounds':1,'seed_count':1,'fixed_seeds':[7],'baselines':{'allc':2}})
        today=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        self.evaluate_published(today)
        when=cutoff(DAY,9)
        self.store.request_estimate(1,when)
        estimate=run_estimate(self.store,DAY,1,True)
        self.assertEqual((estimate['score'],estimate['avg'],estimate['games']),(210,105,2))

    def test_estimate_uses_fresh_guests_for_each_seed(self):
        cfg=config_of({'rounds':1,'seed_count':2,'fixed_seeds':[3,7]})
        manifest=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        official=evaluate(self.store,manifest,True,2)
        with self.store.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(DAY,))
        self.store.request_estimate(1,cutoff(DAY,9))
        guests_by_seed=[]
        def capture(guests,call,*args,**kwargs):
            self.assertTrue(all(guest.proc is None for roster in guests_by_seed for guest in roster.values()))
            guests_by_seed.append(guests)
            return run(guests,call,*args,**kwargs)
        with patch('arena.scheduler.run',side_effect=capture):
            result=run_estimate(self.store,DAY,1,True)
        self.assertEqual(len(guests_by_seed),2)
        self.assertIsNot(guests_by_seed[0][1],guests_by_seed[1][1])
        self.assertEqual(result['score'],next(row['score'] for row in official['rows'] if row['group']==1))

    def test_later_parallel_seed_failure_stops_unscheduled_seeds(self):
        cfg=config_of({'rounds':1,'seed_count':3,'fixed_seeds':[3,7,9]})
        manifest=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        running,failed=Future(),Future()
        running.set_running_or_notify_cancel()
        failed.set_exception(RuntimeError('seed failed'))
        with patch('arena.scheduler.ProcessPoolExecutor') as executor:
            submit=executor.return_value.__enter__.return_value.submit
            submit.side_effect=[running,failed]
            with self.assertRaisesRegex(RuntimeError,'seed failed'):
                evaluate(self.store,manifest,True,2)
        self.assertEqual([call.args[3] for call in submit.call_args_list],[0,1])
        self.assertTrue(executor.call_args.kwargs['initargs'][0].is_set())

    def test_custom_reference_uses_frozen_copy_for_official_run_and_estimate(self):
        source=self.store.path.parent/'reference.py'
        source.write_bytes(EXAMPLES['tft'])
        cfg=config_of({'rounds':1,'seed_count':1,'fixed_seeds':[3],'reference':{'name':'test','path':str(source)}})
        manifest=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        source.write_bytes(EXAMPLES['alld'])
        official=self.evaluate_published(manifest)
        source.unlink()
        self.store.request_estimate(1,cutoff(DAY,9))
        estimate=run_estimate(self.store,DAY,1,True)
        row=next(row for row in official['rows'] if row['group']==1)
        self.assertEqual(estimate['ref_score'],row['ref_score'])
        self.assertEqual(estimate['ref_score'],70)
        self.store.cleanup(cutoff(DAY,10))
        with self.store.tx() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM reference_sources').fetchone())
        tomorrow=(date.fromisoformat(DAY)+timedelta(days=1)).isoformat()
        self.store.cleanup(cutoff(tomorrow))
        with self.store.tx() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM reference_sources').fetchone())

    def test_estimate_missing_legacy_reference_does_not_keep_queue_head(self):
        source=self.store.path.parent/'reference.py'
        source.write_bytes(EXAMPLES['tft'])
        cfg=config_of({'rounds':1,'seed_count':1,'fixed_seeds':[3],'reference':{'name':'test','path':str(source)}})
        manifest=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        manifest['reference']['path']=str(source)
        with self.store.tx(True) as db:
            db.execute('UPDATE runs SET manifest=? WHERE day=?',(json.dumps(manifest),DAY))
        self.evaluate_published(manifest)
        self.store.request_estimate(1,cutoff(DAY,9))
        source.unlink()
        work(self.store,True,cutoff(DAY,9))
        with self.store.tx() as db:
            status,error=db.execute('SELECT status,error FROM estimates WHERE day=?',(DAY,)).fetchone()
        self.assertEqual(status,'failed')
        self.assertIn('强基准源码不可读',error)

    def test_estimate_sandbox_failure_keeps_the_next_team_queued(self):
        manifest=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        self.evaluate_published(manifest)
        when=cutoff(DAY,9)
        self.store.request_estimate(1,when)
        self.store.request_estimate(2,when+1)
        with patch('arena.scheduler.preflight',side_effect=SandboxUnavailable('sandbox offline')), redirect_stderr(io.StringIO()):
            work(self.store,True,when+2)
        with self.store.tx() as db:
            self.assertEqual([row[0] for row in db.execute('SELECT status FROM estimates ORDER BY team')],['failed','queued'])

    def test_worker_refuses_legacy_estimate_before_publication(self):
        today=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        self.evaluate_published(today)
        when=cutoff(DAY,9)
        self.store.request_estimate(1,when)
        with self.store.tx(True) as db:
            db.execute('UPDATE runs SET published=0 WHERE day=?',(DAY,))
        with patch('arena.scheduler.preflight') as preflight:
            self.assertIsNone(run_estimate(self.store,DAY,1,True))
            preflight.assert_not_called()
        with self.store.tx() as db:
            rec=db.execute('SELECT status,error FROM estimates WHERE day=? AND team=1',(DAY,)).fetchone()
            self.assertEqual(rec['status'],'failed')
            self.assertIn('尚未公布',rec['error'])

    def test_estimate_lifecycle_exact_mean_field_and_guardrails(self):
        cfg=config_of({'rounds':2,'seed_count':1,'fixed_seeds':[17],'reference':{'name':'tft'}})
        m=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        self.evaluate_published(m)
        # Before 08:00: cannot request estimate.
        with self.assertRaises(EstimateConflict):
            self.store.request_estimate(1,cutoff(DAY,7))
        # After 23:30: cannot request estimate.
        with self.assertRaises(EstimateConflict):
            self.store.request_estimate(1,cutoff(DAY,23)+31*MINUTE)
        # Submit a new strategy after freeze and request exact estimate at 09:00.
        self.store.submit(1,EXAMPLES['alld'],cutoff(DAY,9)-1)
        queued=self.store.request_estimate(1,cutoff(DAY,9))
        self.assertEqual(queued['record']['status'],'queued')
        self.assertEqual(queued['record']['mode'],'exact')
        # Duplicate request on same day must be rejected.
        with self.assertRaises(EstimateConflict):
            self.store.request_estimate(1,cutoff(DAY,9)+1)
        # Worker runs queued estimate during daytime window.
        work(self.store,True,cutoff(DAY,9)+2)
        with patch('arena.store.now',return_value=cutoff(DAY,9)+3):
            console=self.store.console(1)
        rec=console['estimate']['record']
        self.assertEqual(rec['status'],'ready')
        self.assertEqual(rec['mode'],'exact')
        self.assertGreater(rec['result']['score'],rec['result']['baseline_score'])
        self.assertEqual(rec['result']['rank'],1)
        self.assertIn('ref_score',rec['result'])
        self.assertFalse(console['estimate']['available'])

        # Failed estimate does not consume daily quota and allows retry.
        self.store.request_estimate(2,cutoff(DAY,10))
        with patch('arena.scheduler.preflight',side_effect=RuntimeError('transient')), redirect_stderr(io.StringIO()):
            run_estimate(self.store,DAY,2,True)
        with patch('arena.store.now',return_value=cutoff(DAY,10)+1):
            c2=self.store.console(2)
        self.assertEqual(c2['estimate']['record']['status'],'failed')
        self.assertTrue(c2['estimate']['available'])
        retried=self.store.request_estimate(2,cutoff(DAY,10)+2)
        self.assertEqual(retried['record']['status'],'queued')
        # Past 23:35 window, work() cancels queued estimates cleanly.
        work(self.store,True,cutoff(DAY,23)+36*MINUTE)
        with patch('arena.store.now',return_value=cutoff(DAY,23)+37*MINUTE):
            self.assertEqual(self.store.console(2)['estimate']['record']['status'],'failed')

        # Large rosters use private seed snapshots for mean-field estimates.
        day2=(date.fromisoformat(DAY)+timedelta(days=1)).isoformat()
        for team in range(3,12):
            self.store.enroll(self.store.invite(team),cutoff(day2)-2)
            self.store.submit(team,EXAMPLES['tft' if team%2 else 'allc'],cutoff(day2)-1)
        m2=self.store.freeze(day2,config_of({'rounds':2,'seed_count':1,'fixed_seeds':[23]}),self.rev,cutoff(day2))
        self.evaluate_published(m2)
        with self.store.tx(True) as db:
            run_row=db.execute('SELECT * FROM runs WHERE day=?',(day2,)).fetchone()
            self.assertNotIn('round_snapshots',json.loads(run_row['result']))
            pub=publish_payload(m2,run_row,cutoff(day2,8))
            self.assertNotIn('round_snapshots',pub)
            seed_obj=json.loads(db.execute('SELECT result FROM seeds WHERE day=? AND idx=0',(day2,)).fetchone()[0])
            self.assertIn('round_snapshots',seed_obj)
            self.assertIn('match_error_counts',seed_obj)
            self.assertNotIn('match_error_counts',json.loads(run_row['result']))
            self.assertNotIn('match_error_counts',pub)
            legacy=dict(seed_obj)
            del legacy['match_error_counts']
            legacy['errors']=seed_obj['errors'] | {'1':{'invalid':1}}
            db.execute('UPDATE seeds SET result=? WHERE day=? AND idx=0',(json.dumps(legacy),day2))
        self.store.submit(3,EXAMPLES['alld'],cutoff(day2,9)-1)
        with self.assertRaisesRegex(EstimateConflict,'缺少估榜所需快照'):
            self.store.request_estimate(3,cutoff(day2,9))
        with self.store.tx(True) as db:
            db.execute('UPDATE seeds SET result=? WHERE day=? AND idx=0',(json.dumps(seed_obj),day2))
        q3=self.store.request_estimate(3,cutoff(day2,9))
        self.assertEqual(q3['record']['mode'],'mean_field')
        work(self.store,True,cutoff(day2,9)+1)
        with patch('arena.store.now',return_value=cutoff(day2,9)+2):
            r3=self.store.console(3)['estimate']['record']
        self.assertEqual(r3['status'],'ready')
        self.assertEqual(r3['mode'],'mean_field')
        self.assertEqual(r3['result']['total_groups'],11)

    def test_estimate_parallel_seeds_and_mean_field_threshold(self):
        for team in range(3,6):
            self.store.enroll(self.store.invite(team),cutoff(DAY)-2)
            self.store.submit(team,EXAMPLES['tft' if team%2 else 'allc'],cutoff(DAY)-1)
        cfg=config_of({'rounds':2,'seed_count':3,'fixed_seeds':[3,7,11],'reference':{'name':'tft'}})
        manifest=self.store.freeze(DAY,cfg,self.rev,cutoff(DAY))
        self.evaluate_published(manifest)
        when=cutoff(DAY,9)
        self.store.submit(1,EXAMPLES['alld'],when-1)
        queued=self.store.request_estimate(1,when)
        self.assertEqual(queued['record']['mode'],'mean_field')
        serial=run_estimate(self.store,DAY,1,True,parallel=1)
        self.assertEqual(serial['mode'],'mean_field')
        # Re-queue team 2 with same new strategy to compare parallel=2 execution end-to-end.
        self.store.submit(2,EXAMPLES['alld'],when+1)
        self.store.request_estimate(2,when+2)
        with patch.dict(os.environ,{'ARENA_PARALLEL':'2'}):
            work(self.store,True,when+3)
        with patch('arena.store.now',return_value=when+4):
            rec2=self.store.console(2)['estimate']['record']
        self.assertEqual(rec2['status'],'ready')
        self.assertEqual(rec2['mode'],'mean_field')
        # Compare parallel=2 directly against serial=1 on team 3 with identical strategy.
        self.store.submit(3,EXAMPLES['alld'],when+5)
        self.store.request_estimate(3,when+6)
        par3=run_estimate(self.store,DAY,3,True,parallel=2)
        with self.store.tx(True) as db:
            db.execute("UPDATE estimates SET status='queued',finished=NULL,result=NULL WHERE day=? AND team=3",(DAY,))
        ser3=run_estimate(self.store,DAY,3,True,parallel=1)
        self.assertEqual(par3,ser3)

    def test_estimate_timeout_reports_queue_limit_without_consuming_quota(self):
        manifest=self.store.freeze(DAY,self.cfg,self.rev,cutoff(DAY))
        self.evaluate_published(manifest)
        when=cutoff(DAY,9)
        self.store.request_estimate(1,when)
        with redirect_stderr(io.StringIO()):
            res=run_estimate(self.store,DAY,1,True,deadline=0)
        self.assertIsNone(res)
        with patch('arena.store.now',return_value=when+1):
            c1=self.store.console(1)
        rec=c1['estimate']['record']
        self.assertEqual(rec['status'],'failed')
        self.assertIn('并非策略单步超时',rec['error'])
        self.assertTrue(c1['estimate']['available'])


if __name__ == '__main__':
    unittest.main()

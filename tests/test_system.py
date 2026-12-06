import json
import os
from pathlib import Path
import random
import socket
from subprocess import CompletedProcess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch
from uuid import UUID
from arena.api import Server
from arena.client import request
from arena.engine import config_of, course_league, run
from arena.sandbox import EXAMPLES, Guest, Rejected, SandboxUnavailable, command, preflight
from arena.scheduler import evaluate,publish_payload,revision
from arena.store import Store,cutoff,digest

class Integration(unittest.TestCase):
    def test_http_boundaries_and_course_source_encoding(self):
        with urllib.request.urlopen(urllib.request.Request(self.origin+'/',method='HEAD'),timeout=3) as response:
            self.assertEqual(response.status,200)
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertIn('frame-ancestors',response.headers['Content-Security-Policy'])
            self.assertGreater(int(response.headers['Content-Length']),0)
            self.assertEqual(response.read(),b'')
        token=self.enroll(1)
        error=self.api('strategy',b'',token,status=422,raw=True)
        self.assertIn('1–32768',error['error'])
        for value in (1,1.0):
            self.api('delete',{'confirm':value},token,status=400)
        source=b'\xef\xbb\xbf'+EXAMPLES['allc']
        with patch.object(Guest,'_demo_source_allowed',return_value=True):
            self.api('strategy',source,token,status=422,raw=True)
        result=self.api('strategy',EXAMPLES['allc'],token,raw=True)
        self.assertEqual(result['sha256'],digest(EXAMPLES['allc']))

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Store(Path(tmp.name)/'private.sqlite3')
        self.s=Server(('127.0.0.1',0),self.db,True)
        self.t=threading.Thread(target=self.s.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        self.t.start()
        self.addCleanup(self.close)
        self.origin='http://127.0.0.1:'+str(self.s.server_port)
        self.d='2026-11-21'
        self.ts=cutoff(self.d)
        self.cfg=config_of({'seed_count':1,'fixed_seeds':[42],'rounds':1})
    def close(self):
        self.s.shutdown()
        self.s.server_close()
        self.t.join()
    def api(self,p,data=None,token=None,status=None,raw=False):
        args=(self.origin,p,'GET' if data is None else 'POST',token,data,
              'application/octet-stream' if raw else 'application/json',True)
        if status:
            with self.assertRaises(urllib.error.HTTPError) as err:
                request(*args)
            self.assertEqual(err.exception.code,status)
            return json.load(err.exception)
        return request(*args)
    def enroll(self,i):
        invite=self.db.invite(i)
        tok=self.api('enroll',{'invite':invite})['token']
        self.api('enroll',{'invite':invite},status=401)
        return tok
    def test_entire_cycle(self):
        with patch('arena.store.now',return_value=self.ts-2):
            t1,t2=self.enroll(10),self.enroll(11)
            a=self.api('strategy',EXAMPLES['allc'],t1,raw=True)
            b=self.api('strategy',EXAMPLES['alld'],t2,raw=True)
            self.api('restore',{'version':b['id']},t1,status=404)
            self.api('strategy',b'def strategy(*x): return "b"\n',t1,status=422,raw=True)
            self.assertEqual(self.api('me',token=t1)['current'],a['id'])
        m=self.db.freeze(self.d,self.cfg,revision(True),self.ts)
        self.assertEqual(a['id'],m['players']['10']['version'])
        with patch('arena.store.now',return_value=self.ts+1):
            c=self.api('strategy',EXAMPLES['alld'],t1,raw=True)
        self.assertEqual(m,self.db.freeze(self.d,config_of({}),{},self.ts+2))
        r=evaluate(self.db,m,True,1)
        self.assertEqual([x['score'] for x in r['rows']],[120,-170])
        with self.db.tx() as db:
            row=db.execute('SELECT * FROM runs WHERE day=?',(self.d,)).fetchone()
        self.assertNotIn('rows',publish_payload(m,row,m['publish_at']-1))
        pub=publish_payload(m,row,m['publish_at'])
        self.assertEqual(set(pub),{'day','status','groups','rounds','seed_count','aggregation','rows','seeds'})
        d2='2026-11-22'
        m2=self.db.freeze(d2,self.cfg,revision(True),cutoff(d2))
        self.assertEqual(c['id'],m2['players']['10']['version'])
        self.assertEqual(b['id'],m2['players']['11']['version'])
        self.assertEqual([x['score'] for x in evaluate(self.db,m2,True,1)['rows']],[-45,-45])
    def test_team_names_are_authenticated_and_frozen_at_midnight(self):
        name='甲'*12
        with patch('arena.store.now',return_value=self.ts-1):
            t1,t2=self.enroll(101),self.enroll(102)
            self.db.submit(101,EXAMPLES['allc'])
            self.db.submit(102,EXAMPLES['alld'])
            self.api('name',{'name':name},status=401)
            self.api('name',{'name':name,'group':102},t1,status=400)
            self.assertEqual(self.api('name',{'name':' '+name+' '},t1),{'name':name})
            for invalid in ('甲'*13,'  ·-  ','<甲>','甲\n'):
                self.api('name',{'name':invalid},t1,status=400)
            self.assertEqual(self.api('me',token=t1)['name'],name)
            self.assertIsNone(self.api('me',token=t2)['name'])
        with patch('arena.store.now',return_value=self.ts):
            self.assertEqual(self.api('name',{'name':'晨星-2'},t1),{'name':'晨星-2'})
        frozen=self.db.freeze(self.d,self.cfg,revision(True),self.ts+1)
        self.assertEqual(frozen['team_names'],{'101':name})
        next_day='2026-11-22'
        self.assertEqual(self.db.freeze(next_day,self.cfg,revision(True),cutoff(next_day))['team_names'],
                         {'101':'晨星-2'})
        self.assertEqual(self.db.freeze(self.d,self.cfg,revision(True),self.ts+2),frozen)
    def test_no_source_or_unauthenticated_upload(self):
        self.api('strategy',EXAMPLES['allc'],status=401,raw=True)
        t=self.enroll(21)
        self.api('strategy',b'x'*32769,t,status=413,raw=True)
        self.api('strategy/../secret',EXAMPLES['allc'],t,status=404,raw=True)
        self.api('membership',{'active':True,'team':1},t,status=400)
        self.api('source',token=t,status=404)

    def test_course_freeze_accepts_current_single_file_versions(self):
        with patch('arena.store.now',return_value=self.ts-1):
            token=self.enroll(7)
            old=self.db.submit(7,EXAMPLES['allc'])
            self.enroll(9901)
            self.db.submit(9901,EXAMPLES['allc'])
            self.api('restore',{'version':old['id']},token)
        frozen=self.db.freeze(self.d,course_league(self.cfg),revision(True),self.ts)
        self.assertEqual(set(frozen['players']),{'7'})
        self.assertEqual(frozen['players']['7']['version'],old['id'])

    def test_review_uses_per_seed_errors_and_stays_private(self):
        with patch('arena.store.now',return_value=self.ts-1):
            tokens={group:self.enroll(group) for group in (1,2)}
            for group,token in tokens.items():
                self.api('strategy',EXAMPLES['allc'],token,raw=True)
        config=course_league(config_of({'seed_count':3,'fixed_seeds':[3,7,9]}))
        m=self.db.freeze(self.d,config,revision(True),self.ts)
        seeds=[dict(scores={1:100,2:100},errors={1:{'timeout':3 if i==0 else 0},2:{'invalid':1}},
                    calls=800,matches=8) for i in range(3)]
        with patch('arena.scheduler.seed_job',side_effect=seeds):
            result=evaluate(self.db,m,True,1)
        self.assertEqual(result['needs_review'],{1:1})
        with self.db.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(self.d,))
            row=db.execute('SELECT * FROM runs WHERE day=?',(self.d,)).fetchone()
        self.assertNotIn('needs_review',publish_payload(m,row,m['publish_at']))
        with patch('arena.store.now',return_value=m['publish_at']):
            self.assertEqual(self.api('me',token=tokens[1])['review_seeds'],1)
            self.assertEqual(self.api('me',token=tokens[2])['review_seeds'],0)
            self.assertEqual(self.db.admin_overview()['runs'][0]['review_teams'],[1])

    def test_course_random_stream_resumes_at_a_complete_match(self):
        seed=2024
        config=course_league(config_of({'seed_count':1,'fixed_seeds':[seed]}))
        with patch('arena.store.now',return_value=self.ts-1):
            for group,name in ((1,'random'),(2,'allc'),(3,'alld')):
                self.api('strategy',EXAMPLES[name],self.enroll(group),raw=True)
        m=self.db.freeze(self.d,config,revision(True),self.ts)
        original=Guest.call
        def interrupted(guest,args,step_seed):
            if args[0]==1 and args[1]==4:
                raise SandboxUnavailable('synthetic evaluator interruption')
            return original(guest,args,step_seed)
        with patch.dict(os.environ,{'ARENA_MAX_LIVE_GUESTS':'2'}):
            with patch.object(Guest,'call',interrupted):
                with self.assertRaises(SandboxUnavailable):
                    evaluate(self.db,m,True,1)
            with self.db.tx() as db:
                state=json.loads(db.execute('SELECT state FROM seeds').fetchone()[0])
            self.assertEqual(state['next_round'],1)
            self.assertIsInstance(state['strategy_random']['1']['league'],list)
            result=evaluate(self.db,m,True,1)
        rng=random.Random(seed*1000+1)
        expected=run((1,2,3),lambda p,a,s:(rng.choice(('c','b')) if p==1 else {2:'c',3:'b'}[p],None),
                     seed,config)
        self.assertEqual({row['group']:row['score'] for row in result['rows']},expected['scores'])

    def test_upload_rejection_requires_confirmed_auto_removal(self):
        token=self.enroll(22)
        self.s.demo=False
        guest_id=UUID(int=1)
        name='arena-'+guest_id.hex
        remove=['docker','rm','-f',name]
        check=['docker','ps','-aq','--filter',f'name=^/{name}$']
        conflict=f'Error response from daemon: removal of container {name} is already in progress\n'.encode()

        for remaining,status,error in [(b'',422,'策略语法或导入不符合当前课程规则'),
                                       (b'abcdef123456\n',503,'隔离评测环境暂不可用')]:
            with self.subTest(status=status):
                process=Mock()

                def docker(args, **kwargs):
                    if args==remove:
                        return CompletedProcess(args,1,b'',conflict)
                    self.assertEqual(args,check)
                    process.wait.assert_called_with(timeout=10)
                    return CompletedProcess(args,0,remaining,b'')

                with (patch.dict(os.environ,{'ARENA_SANDBOX_IMAGE':'sha256:'+'a'*64}),
                      patch('arena.sandbox.uuid.uuid4',return_value=guest_id),
                      patch('arena.sandbox.verify_runtime'),
                      patch('arena.sandbox.os.set_blocking'),
                      patch('arena.sandbox.subprocess.Popen',return_value=process),
                      patch('arena.sandbox.subprocess.run',side_effect=docker),
                      patch.object(Guest,'exchange',return_value=b'policy')):
                    response=self.api('strategy',b'def strategy(',token,status=status,raw=True)
                self.assertEqual(response['error'],error)
                if status==503:
                    self.assertRegex(response['request_id'],r'^[a-f0-9]{24}$')
                process.kill.assert_not_called()
        self.assertIsNone(self.api('me',token=token)['current'])
    def test_demo_cannot_run_student_code(self):
        with self.assertRaises(Rejected): Guest(b'not a bundled example',True)
        with patch.dict(os.environ,{'ARENA_SANDBOX_IMAGE':''}):
            with self.assertRaises(SandboxUnavailable): preflight(False)
        with patch.dict(os.environ,{'ARENA_SANDBOX_IMAGE':'sha256:'+'a'*64}):
            c=command('arena-test',False)
            for required in ('--runtime=runsc','--network=none','--read-only','--pids-limit=64','--memory=96m'):
                self.assertIn(required,c)
    def test_delete_does_not_change_frozen_run(self):
        with patch('arena.store.now',return_value=self.ts-1):
            t=self.enroll(13)
            self.api('strategy',EXAMPLES['tft'],t,raw=True)
        m=self.db.freeze(self.d,self.cfg,revision(True),self.ts)
        with patch('arena.store.now',return_value=self.ts+10):
            self.api('delete',{'confirm':True},t)
            self.api('me',token=t,status=401)
        self.assertIn('13',m['players'])
        with self.db.tx() as db:
            self.assertIsNotNone(db.execute('SELECT code FROM versions').fetchone()[0])
    def test_seed_resume_after_transient_failure(self):
        with patch('arena.store.now',return_value=self.ts-1):
            for group in range(1,3):
                self.api('strategy',EXAMPLES['allc'],self.enroll(group),raw=True)
        m=self.db.freeze(self.d,config_of({'rounds':2,'seed_count':1}),revision(True),self.ts)
        orig=Guest.call
        def interrupted(g,a,s):
            if a[0]==1: raise SandboxUnavailable('simulated outage')
            return orig(g,a,s)
        with patch.object(Guest,'call',interrupted):
            with self.assertRaises(SandboxUnavailable): evaluate(self.db,m,True,1)
        with self.db.tx() as db:
            state=json.loads(db.execute('SELECT state FROM seeds').fetchone()[0])
            self.assertEqual(state['next_round'],1)
        self.assertEqual(evaluate(self.db,m,True,1)['calls'],100)

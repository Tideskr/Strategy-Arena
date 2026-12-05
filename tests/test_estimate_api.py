import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from arena.api import Server
from arena.client import request
from arena.engine import config_of
from arena.sandbox import EXAMPLES, SandboxUnavailable
from arena.store import Store, cutoff, dump


class EstimateAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'private.sqlite3')
        self.day = '2026-11-21'
        midnight = cutoff(self.day)
        self.at = cutoff(self.day,8)+1
        clock = patch('arena.store.now',return_value=self.at)
        clock.start()
        self.addCleanup(clock.stop)
        self.token = self.store.enroll(self.store.invite(1),at=midnight-1)['token']
        self.store.enroll(self.store.invite(2),at=midnight-1)
        self.first = self.store.submit(1,EXAMPLES['allc'],at=midnight-1)
        self.store.submit(2,EXAMPLES['alld'],at=midnight-1)
        rules = config_of({'rounds':1,'seed_count':1,'fixed_seeds':[42]})
        self.store.freeze(self.day,rules,{},at=midnight)
        result = {'rows':[{'group':1,'score':10,'rank':1},
                          {'group':2,'score':3,'rank':2}],
                  'errors':{'1':{'timeout':1}}}
        with self.store.tx(True) as db:
            db.execute("UPDATE runs SET status='ready',result=? WHERE day=?",(dump(result),self.day))

        self.server = Server(('127.0.0.1',0),self.store,True)
        self.thread = threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01})
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.origin = 'http://127.0.0.1:'+str(self.server.server_port)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def publish(self):
        with self.store.tx(True) as db:
            db.execute('UPDATE runs SET published=1 WHERE day=?',(self.day,))

    def api(self,path,data=None,*,status=None,mime='application/json'):
        method = 'GET' if data is None else 'POST'
        args = (self.origin,path,method,self.token,data,mime,True)
        if status is None:
            return request(*args)
        with self.assertRaises(HTTPError) as err:
            request(*args)
        self.assertEqual(err.exception.code,status)
        return json.load(err.exception)

    def test_stale_confirmation_leaves_estimate_quota_available(self):
        self.publish()
        selected = self.api('me')['current']
        new = self.store.submit(1,EXAMPLES['tft'])

        self.api('estimate',{},status=400)
        self.api('estimate',{'version':True},status=400)
        stale = self.api('estimate',{'version':selected},status=409)
        self.assertIn('版本已更改',stale['error'])
        self.assertIsNone(self.api('me')['estimate']['record'])

        queued = self.api('estimate',{'version':new['id']})
        self.assertEqual(queued['record']['version'],new['id'])
        self.assertEqual(queued['record']['status'],'queued')

    def test_unpublished_run_hides_errors_and_legacy_estimate(self):
        with self.store.tx(True) as db:
            db.execute("""INSERT INTO estimates(day,team,version,status,mode,created,result)
                VALUES(?,1,?,'ready','exact',?,?)""",
                (self.day,self.first['id'],self.at,dump({'baseline_score':10})))
        profile = self.api('me')
        self.assertIsNone(profile['errors'])
        self.assertIsNone(profile['estimate']['record'])
        self.assertFalse(profile['estimate']['available'])
        unavailable = self.api('estimate',{'version':self.first['id']},status=409)
        self.assertIn('尚未公布',unavailable['error'])

        self.publish()
        profile = self.api('me')
        self.assertEqual(profile['errors'],{'timeout':1})
        self.assertEqual(profile['estimate']['record']['result'],{'baseline_score':10})

    def test_restored_current_version_stays_in_limited_history(self):
        for _ in range(100):
            newest = self.store.submit(1,EXAMPLES['tft'])
        self.store.restore(1,self.first['id'])

        profile = self.api('me')
        self.assertEqual(profile['current'],self.first['id'])
        self.assertEqual(profile['current_seq'],1)
        self.assertEqual(profile['current_sha256'],self.first['sha256'])
        self.assertEqual(len(profile['versions']),100)
        self.assertEqual(profile['versions'][0]['id'],newest['id'])
        self.assertEqual(profile['versions'][-1]['id'],self.first['id'])

    def test_sandbox_diagnostic_correlates_without_recording_source(self):
        source = b'private source never sent to the logger'
        guest = 'arena-'+'0'*32
        with patch('arena.api.validate',side_effect=SandboxUnavailable(
                source.decode(),phase='cleanup',guest_name=guest)), self.assertLogs('arena.api','WARNING') as logs:
            unavailable = self.api('strategy',source,status=503,mime='application/octet-stream')
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual(record,{'event':'sandbox_unavailable','request_id':unavailable['request_id'],
                                 'phase':'cleanup','guest':guest})

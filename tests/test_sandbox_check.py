from contextlib import redirect_stdout
from io import StringIO
import json
import os
import subprocess
import unittest
from unittest.mock import patch

from arena import sandbox_check as sc
from arena.sandbox import Rejected, SandboxUnavailable

GOOD = {'runsc':{'path':'/usr/bin/runsc'}}
ID = 'sha256:'+'f'*64

def result(out=b'',err=b'',rc=0):
    return subprocess.CompletedProcess([],rc,out,err)


class SandboxCheck(unittest.TestCase):
    def check(self, info=GOOD, inspected=None, *, image=ID, startup=None, decision=('c',None), cleanup=None):
        first = result(json.dumps(info).encode()) if isinstance(info,(dict,list)) else info
        replies = [first, inspected or result(ID.encode())]
        with patch.dict(os.environ,{'ARENA_SANDBOX_IMAGE':image,'ARENA_DEMO':'1'}), \
                patch.object(sc,'_docker',side_effect=replies) as docker, patch.object(sc,'Guest') as factory:
            guest = factory.return_value
            guest.open.side_effect = startup
            guest.call.return_value = decision
            guest.close.side_effect = cleanup
            response = sc.check()
            if response.stage in ('handshake','decision','cleanup','complete'):
                factory.assert_called_once_with(sc.EXAMPLES['allc'],demo=False)
                guest.close.assert_called_once()
            else:
                factory.assert_not_called()
            return response,docker.call_args_list

    def test_cli_and_daemon_errors_are_distinguished(self):
        for info,code in [(FileNotFoundError(),'docker_cli_missing'),
                          (PermissionError(),'docker_cli_permission'),
                          (subprocess.TimeoutExpired(['docker'],10),'docker_daemon_unavailable'),
                          (result(err=b'Cannot connect to the Docker daemon',rc=1),'docker_daemon_unavailable'),
                          (result(b'null\n',b'Cannot connect to the Docker daemon'),'docker_daemon_unavailable'),
                          (result(b'null\n',b'permission denied: private socket path'),'docker_permission_denied'),
                          (result(err=b'permission denied: private socket path',rc=1),'docker_permission_denied')]:
            with self.subTest(code=code):
                status,_ = self.check(info)
                self.assertEqual(status.code,code)
                self.assertNotIn('private socket path',status.message)
                self.assertNotEqual(status.exit_code,0)

    def test_runtime_absent_and_wrong_registered_binary(self):
        self.assertEqual(self.check({})[0].code,'runsc_unregistered')
        for wrong in [{'runsc':{'path':'/usr/bin/runc'}},{'runsc':None},[],result(b'not-json')]:
            with self.subTest(wrong=wrong):
                self.assertEqual(self.check(wrong)[0].code,'runsc_misconfigured')

    def test_local_immutable_image_only(self):
        self.assertEqual(self.check(image='strategy-arena:latest')[0].code,'image_not_immutable')
        self.assertEqual(self.check(inspected=result(err=b'Error: No such image: x',rc=1))[0].code,'image_missing')
        self.assertEqual(self.check(inspected=result(err=b'permission denied',rc=1))[0].code,'docker_permission_denied')
        good,calls = self.check({'runsc':{'runtimeType':'io.containerd.runsc.v1'}})
        self.assertEqual(good.code,'ok')
        self.assertEqual(calls[1].args,('image','inspect','--format','{{.Id}}',ID))

    def test_guest_start_version_decision_and_cleanup_failures(self):
        for options,code in [
            (dict(startup=SandboxUnavailable('sandbox protocol mismatch: rebuild')),'guest_version_mismatch'),
            (dict(startup=SandboxUnavailable('sandbox exited before handshake')),'container_startup_failed'),
            (dict(startup=Rejected('timeout')),'container_startup_failed'),
            (dict(decision=('c','timeout')),'decision_failed'),
            (dict(cleanup=SandboxUnavailable('teardown')),'container_cleanup_failed'),
        ]:
            with self.subTest(code=code):
                self.assertEqual(self.check(**options)[0].code,code)

    def test_json_output_and_exit_status(self):
        expected = sc.Result('image_missing','image','not present',31)
        out = StringIO()
        with patch.object(sc,'check',return_value=expected), redirect_stdout(out):
            self.assertEqual(sc.main(['--json']),31)
        self.assertEqual(json.loads(out.getvalue()),{'code':'image_missing','stage':'image','message':'not present','exit_code':31})

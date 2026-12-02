from subprocess import CalledProcessError, CompletedProcess
import unittest
from unittest.mock import patch

from arena.sandbox import SandboxUnavailable, verify_evaluator_clear

class OrphanGate(unittest.TestCase):
    def test_no_existing_containers_proceeds(self):
        with patch('arena.sandbox.subprocess.run',return_value=CompletedProcess([],0,b'',b'')) as run:
            verify_evaluator_clear('test')
        self.assertEqual(run.call_args.args[0],['docker','ps','-aq','--filter','label=io.strategy-arena.eval-scope=test'])
    def test_stale_or_unobservable_stops_without_deletion(self):
        with patch('arena.sandbox.subprocess.run',return_value=CompletedProcess([],0,b'abc123\n',b'')):
            with self.assertRaisesRegex(SandboxUnavailable,'stale evaluator guests'):
                verify_evaluator_clear('test')
        with patch('arena.sandbox.subprocess.run',side_effect=CalledProcessError(1,[])):
            with self.assertRaisesRegex(SandboxUnavailable,'could not check'):
                verify_evaluator_clear('test')

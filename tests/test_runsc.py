"""Opt-in production boundary probes; local test mode cannot stand in for runsc."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

from arena.engine import MASK, PAYOUT
from arena.sandbox import EXAMPLES, Guest, HOST_PIDS_CAP, command, preflight


def args(step=0):
    return (0,step,1,('c',)*step,2,('c',)*step,PAYOUT,(MASK,)*20,(MASK,)*20)


@unittest.skipUnless(os.environ.get('ARENA_RUNSC_TESTS')=='1','independent Docker/runsc host not selected')
class Runsc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Explicit opt-in should fail, not skip, if runtime or image is absent.
        preflight(False)

    def probe(self, script, *params):
        """Run a trusted synthetic probe with exactly the production runtime flags."""
        name = 'arena-probe-' + uuid.uuid4().hex
        cmd = command(name,False)
        try:
            return subprocess.run([*cmd[:-1],'--entrypoint','python',cmd[-1],
                                   '-I','-c',script,*params],capture_output=True,timeout=40)
        finally:
            subprocess.run(['docker','rm','-f',name],capture_output=True,timeout=10)

    def test_runtime_configuration(self):
        g=Guest(EXAMPLES['allc'])
        try:
            g.open()
            import json
            d=json.loads(subprocess.run(['docker','inspect',g.name],capture_output=True,
                                        check=True,timeout=10).stdout)[0]
            h=d['HostConfig']
            self.assertEqual(h['Runtime'],'runsc')
            self.assertEqual(h['NetworkMode'],'none')
            self.assertTrue(h['ReadonlyRootfs'])
            self.assertFalse(h['Privileged'])
            self.assertEqual(h['Memory'],96*1024*1024)
            self.assertEqual(h['MemorySwap'],h['Memory'])
            self.assertEqual(h['PidsLimit'],HOST_PIDS_CAP)
            self.assertEqual(h['NanoCpus'],1_000_000_000)
            self.assertIn('ALL',h['CapDrop'])
            self.assertIn('no-new-privileges',h['SecurityOpt'])
            self.assertEqual(h['LogConfig']['Type'],'none')
            self.assertEqual(d['Config']['User'],'65534:65534')
            self.assertEqual(d['Mounts'],[])
        finally:
            g.close()

    def test_effective_nonroot_readonly_and_no_nonloopback_interfaces(self):
        with tempfile.TemporaryDirectory(prefix='arena-probe-') as d:
            marker=Path(d)/'host-marker'
            marker.write_text('synthetic boundary probe')
            r=self.probe("""
import os, resource, socket, sys
assert os.getuid() == os.getgid() == 65534
assert not os.path.exists(sys.argv[1])
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert resource.getrlimit(resource.RLIMIT_NOFILE) == (64,64)
assert all(name == 'lo' for _, name in socket.if_nameindex())
status = dict(line.split(':',1) for line in open('/proc/self/status') if ':' in line)
assert int(status['CapEff'],16) == 0
assert int(status['NoNewPrivs']) == 1
print('boundary-ok')
""",str(marker))
            self.assertEqual(r.returncode,0,r.stderr.decode(errors='replace'))
            self.assertEqual(r.stdout,b'boundary-ok\n')

    def test_effective_one_guest_task_boundary(self):
        # Same application-side kernel filter used by the real production guest.
        r=self.probe("""
import errno, os, sys, threading
sys.path.insert(0,'/opt/arena')
from arena.task_guard import apply
apply()
try:
    pid=os.fork()
except OSError as exc:
    assert exc.errno==errno.EPERM
else:
    if pid==0: os._exit(0)
    os.waitpid(pid,0)
    raise SystemExit('guest fork was unexpectedly allowed')
try:
    t=threading.Thread(target=lambda: None)
    t.start()
except RuntimeError:
    pass
else:
    t.join()
    raise SystemExit('guest thread creation was unexpectedly allowed')
print('one-task-ok')
""")
        self.assertEqual(r.returncode,0,r.stderr.decode(errors='replace'))
        self.assertEqual(r.stdout,b'one-task-ok\n')

    def test_memory_budget_stops_bounded_overallocation(self):
        r=self.probe("""
blocks = []
try:
    for _ in range(40):
        blocks.append(bytearray(b'x') * (4 * 1024 * 1024))
except MemoryError:
    print('memory-capped',flush=True)
else:
    raise SystemExit('enforced allocation cap not reached')
""")
        self.assertTrue(r.returncode==137 or (r.returncode==0 and r.stdout==b'memory-capped\n'),
                        (r.returncode,r.stdout,r.stderr.decode(errors='replace')))

    def test_reference_container_determinism(self):
        g=Guest(EXAMPLES['random'])
        try:
            first=g.call(args(),42)
            self.assertIsNone(first[1])
            self.assertEqual(first,g.call(args(),42))
        finally:
            g.close()

    def test_timeout_closes_guest_and_next_call_recovers(self):
        g=Guest(b'def strategy(*args):\n if args[1] == 0: sum(range(10**9))\n return "b"\n')
        try:
            self.assertEqual(g.call(args(),42),('c','timeout'))
            old_name=g.name
            self.assertIsNone(g.proc)
            self.assertEqual(g.call(args(1),42),('b',None))
            self.assertNotEqual(old_name,g.name)
            old=subprocess.run(['docker','inspect',old_name],timeout=10,capture_output=True)
            self.assertNotEqual(old.returncode,0)
        finally:
            g.close()

    def test_ordinary_exception_recycles_guest_without_poisoning_next_call(self):
        g=Guest(b'def strategy(*args):\n if args[1] == 0: raise ValueError("synthetic")\n return "b"\n')
        try:
            self.assertEqual(g.call(args(),42),('c','exception'))
            self.assertIsNone(g.proc)
            self.assertEqual(g.call(args(1),42),('b',None))
        finally:
            g.close()

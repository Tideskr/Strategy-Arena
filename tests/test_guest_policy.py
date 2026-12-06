from unittest.mock import Mock, patch
import json
import subprocess
import unittest

from arena.course_policy import PolicyError, VERSION
from arena.engine import MASK, PAYOUT
from arena.guest import execute, load
from arena.sandbox import EXAMPLES, Guest, Rejected, SandboxUnavailable, validate, verify_runtime


def args(step=0):
    return (0,step,1,('c',)*step,2,('c',)*step,PAYOUT,(MASK,)*20,(MASK,)*20)


class Compatibility(unittest.TestCase):
    def test_normal_python_and_computational_stdlib(self):
        code = load("""
from __future__ import annotations
from dataclasses import dataclass
from collections import Counter, deque
from fractions import Fraction
from functools import lru_cache
from statistics import mean
from heapq import nsmallest
import math

WEIGHTS: tuple[int, ...] = tuple(i * i for i in range(5))

@dataclass(frozen=True)
class Box:
    value: int

    def __lt__(self, other: Box):
        return self.value < other.value

@lru_cache(maxsize=8)
def summary(x: int = 2):
    return Counter(WEIGHTS), Box(x)

def strategy(*moves):
    counts, box = summary()
    state = deque(enumerate(sorted(counts)))
    values = nsmallest(2, [Box(n) for _,n in state])
    assert all(isinstance(z,Box) for z in values)
    match values:
        case [Box(value=0), Box(value=1)]:
            return 'c' if math.isclose(mean([Fraction(1, 2), Fraction(3, 2)]), box.value / 2) else 'b'
    return 'b'
""")
        self.assertEqual(execute(code,args(),42),'c')

    def test_local_closure_context_manager_and_helpers(self):
        self.assertEqual(execute(load("""
from decimal import Decimal, localcontext

def strategy(*args):
    value = 1
    def count():
        return value
    with localcontext() as ctx:
        ctx.prec = 14
        val = Decimal(1) / Decimal(3)
    return 'c' if str(val) == '0.33333333333333' and count() == 1 else 'b'
"""),args(),42),'c')

    def test_fresh_globals_and_decimal_context(self):
        code = load("""
import decimal
from decimal import Decimal, getcontext

state = {}

def strategy(*args):
    if 'visited' in state or getcontext().prec != 28 or hasattr(decimal, 'marker'):
        return 'b'
    state['visited'] = True
    decimal.marker = True
    getcontext().prec = 10
    return 'c'
""")
        for _ in range(4):
            self.assertEqual(execute(code,args(),42),'c')

    def test_replay_with_random_import_styles_and_anonymous_instances(self):
        code = load("""
from random import *
import random as rng

def strategy(*args):
    seed(None)
    choices = rng.Random().getrandbits(20), Random(None).getrandbits(20), randbytes(3)
    return 'c' if (sum(choices[2]) + choices[0] + choices[1]) % 2 else 'b'
""")
        one = [execute(code,args(),seed) for seed in range(20)]
        two = [execute(code,args(),seed) for seed in range(20)]
        self.assertEqual(one,two)
        self.assertEqual(set(one),{'c','b'})

    def test_policy_rejects_explicit_unsupported_features(self):
        for source in ['from random import SystemRandom','from pathlib import Path','import collections.abc',
                       'from .math import sqrt','global x','def outer():\n x=1\n def inner():\n  nonlocal x',
                       'def strategy(x, *, acc={}): pass','helper = lambda cache=[]: None']:
            with self.subTest(source=source), self.assertRaises(PolicyError):
                load(source)


BROKEN = b'def strategy(*args):\n if args[1] == 0: raise ValueError("synthetic")\n return "b"\n'
INVALID = b'def strategy(*args):\n if args[1] == 0: return "bad value"\n return "b"\n'

SLOW = b'def strategy(*args):\n if args[1] == 0: sum(range(10**9))\n return "b"\n'


class FixtureGuest(Guest):
    def _demo_source_allowed(self, src):
        return src in (BROKEN,INVALID,SLOW)


class RuntimeProtocol(unittest.TestCase):
    def test_upload_probe_with_bom_and_masked_history(self):
        source = b'\xef\xbb\xbfdef strategy(*args):\n' \
                 b' if args[0] == 1:\n' \
                 b'  for rows in args[7:]:\n' \
                 b'   assert rows[:18] == (("m",)*25,)*18\n' \
                 b'   assert "m" in rows[-1] and len(set(rows[-1])) > 1\n' \
                 b' return "c"\n'
        with patch.object(Guest,'_demo_source_allowed',return_value=True):
            validate(source,True)

    def test_ordinary_demonstration_mode_cannot_execute_fixture_upload(self):
        with self.assertRaises(Rejected):
            Guest(BROKEN,True)

    def test_recovery_from_exception_or_invalid_result(self):
        for source,error in [(BROKEN,'exception'),(INVALID,'invalid')]:
            g = FixtureGuest(source,True)
            try:
                self.assertEqual(g.call(args(),42),('c',error))
                self.assertIsNone(g.proc)
                self.assertEqual(g.call(args(1),42),('b',None))
            finally:
                g.close()

    def test_local_wire_deadline_restarts_fixture_guest(self):
        # This exercises the real host deadline and recovery, not runsc isolation.
        g=FixtureGuest(SLOW,True)
        try:
            self.assertEqual(g.call(args(),42),('c','timeout'))
            self.assertIsNone(g.proc)
            self.assertEqual(g.call(args(1),42),('b',None))
        finally:
            g.close()

    def test_refuses_old_guest_protocol(self):
        g = Guest(EXAMPLES['allc'],True)
        try:
            with patch.object(g,'exchange',return_value=b'ready'), self.assertRaisesRegex(
                    SandboxUnavailable,'protocol mismatch'):
                g.open()
            self.assertIsNone(g.proc)
        finally:
            g.close()

    def test_runtime_must_be_runsc_not_alias_for_runc(self):
        for runtime in ({}, {'runsc':{'path':'/usr/bin/runc'}}, {'runsc':{'path':'/usr/bin/runsc'}}):
            result=subprocess.CompletedProcess([],0,json.dumps(runtime).encode(),b'')
            with self.subTest(runtime=runtime), patch('arena.sandbox.subprocess.run',return_value=result):
                if runtime.get('runsc',{}).get('path')=='/usr/bin/runsc':
                    verify_runtime()
                else:
                    with self.assertRaises(SandboxUnavailable):
                        verify_runtime()

    def test_teardown_requires_confirmation_before_slot_can_be_used(self):
        g = Guest(EXAMPLES['allc'])
        mock = Mock()
        g.proc, g.name = mock, 'arena-synthetic'
        bad = subprocess.CompletedProcess([],1,b'',b'daemon offline')
        absent = subprocess.CompletedProcess([],1,b'',b'Error: No such container: arena-synthetic')
        with patch('arena.sandbox.subprocess.run',side_effect=[bad,absent]):
            with self.assertRaisesRegex(SandboxUnavailable,'confirm guest teardown'):
                g.close()
            self.assertIs(g.proc,mock)
            with self.assertRaisesRegex(SandboxUnavailable,'teardown still unconfirmed'):
                g.call(args(),42)
            with self.assertRaises(SandboxUnavailable):
                g.open()
            g.close()
        self.assertIsNone(g.proc)
        mock.wait.assert_called_once()

    def test_missing_container_does_not_confirm_cleanup_while_client_is_pending(self):
        guest = Guest(EXAMPLES['allc'])
        client = Mock()
        client.poll.return_value = None
        client.wait.side_effect = subprocess.TimeoutExpired('docker',10)
        guest.proc, guest.name = client, 'arena-synthetic'
        absent = subprocess.CompletedProcess([],1,b'',b'Error: No such container: arena-synthetic')
        with patch('arena.sandbox.subprocess.run',return_value=absent):
            with self.assertRaises(SandboxUnavailable):
                guest.close()
        client.kill.assert_not_called()
        self.assertIs(guest.proc,client)
        self.assertTrue(guest.teardown_pending)

"""Opt-in smoke tests on the actual trusted Linux host."""
import os
import unittest
from arena.engine import MASK,PAYOUT
from arena.sandbox import EXAMPLES,Guest,preflight

@unittest.skipUnless(os.environ.get('ARENA_RUNSC_TESTS')=='1','independent Docker/runsc host not selected')
class Runsc(unittest.TestCase):
    def test_reference_container(self):
        preflight(False)
        with_case=Guest(EXAMPLES['random'],False)
        try:
            a=(0,0,1,(),2,(),PAYOUT,(MASK,)*20,(MASK,)*20)
            first=with_case.call(a,42)
            self.assertIsNone(first[1])
            self.assertEqual(first,with_case.call(a,42))
        finally:
            with_case.close()
    def test_slow_decision_stops_and_falls_back(self):
        g=Guest(b'def strategy(*args):\n sum(range(10**9))\n return "b"\n',False)
        try:
            a=(0,0,1,(),2,(),PAYOUT,(MASK,)*20,(MASK,)*20)
            self.assertEqual(g.call(a,42),('c','timeout'))
            self.assertIsNone(g.proc)
        finally:
            g.close()

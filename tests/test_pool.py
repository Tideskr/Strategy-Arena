import unittest

from arena.engine import config_of,run
from arena.pool import GuestPool
from arena.sandbox import EXAMPLES, Guest, Rejected
from tests.benchmark import COMPUTE_HEAVY, MIXED, PROFILES, BenchmarkGuest


class Dummy:
    def __init__(self, name):
        self.name = name
        self.proc = None
        self.fail_call = False
        self.fail_close = False
        self.closed = 0
        self.started = 0

    def call(self, args, seed):
        if self.proc is None:
            self.proc = object()
            self.started += 1
        if self.fail_call:
            self.close()
            return 'c', 'timeout'
        return ('c' if (self.name + seed) % 2 else 'b'), None

    def close(self):
        if self.fail_close:
            raise RuntimeError('cleanup failed')
        self.closed += 1
        self.proc = None


class PoolTests(unittest.TestCase):
    def test_reuse_and_eviction_before_open(self):
        guests = {i: Dummy(i) for i in range(4)}
        with GuestPool(guests,2) as pool:
            for i in [0, 1, 0, 2, 2, 0, 3]:
                pool.call(i, None, 5)
                self.assertLessEqual(sum(g.proc is not None for g in guests.values()),2)
            self.assertEqual(pool.starts, 4)
            self.assertEqual(pool.evictions, 2)
            self.assertEqual(pool.peak_live, 2)
            self.assertEqual([guests[i].closed for i in (0,1,2,3)], [0,1,1,0])
        self.assertEqual(pool.live,0)
        self.assertTrue(all(g.proc is None for g in guests.values()))
        with self.assertRaises(RuntimeError):
            pool.call(0,None,5)

    def test_timeout_restarts_without_extra_eviction(self):
        guests = {i: Dummy(i) for i in range(3)}
        with GuestPool(guests,2) as pool:
            guests[0].fail_call=True
            self.assertEqual(pool.call(0,None,5), ('c','timeout'))
            self.assertEqual(pool.live,0)
            guests[0].fail_call=False
            pool.call(1,None,5)
            pool.call(0,None,5)
            self.assertEqual(guests[0].started,2)
            self.assertEqual(pool.evictions,0)

    def test_failed_cleanup_cannot_overcommit(self):
        guests = {i: Dummy(i) for i in range(3)}
        pool = GuestPool(guests,2)
        for i in [0,1]:
            pool.call(i,None,5)
        guests[0].fail_close=True
        with self.assertRaisesRegex(RuntimeError,'cleanup failed'):
            pool.call(2,None,5)
        self.assertIsNone(guests[2].proc)
        self.assertEqual(pool.live,2)
        with self.assertRaisesRegex(RuntimeError,'cleanup failed'):
            pool.close()
        self.assertIsNone(guests[1].proc)
        self.assertEqual(pool.live,1)
        guests[0].fail_close=False
        pool.close()
        self.assertEqual(pool.live,0)

    def test_unconfirmed_cleanup_cannot_open_a_replacement(self):
        guests = {i: Dummy(i) for i in range(3)}
        with GuestPool(guests, 2) as pool:
            for i in [0, 1]:
                pool.call(i, None, 5)
            close = guests[0].close
            guests[0].close = lambda: None
            try:
                with self.assertRaisesRegex(RuntimeError, "cleanup did not release"):
                    pool.call(2, None, 5)
                self.assertIsNone(guests[2].proc)
            finally:
                guests[0].close = close

    def test_small_cap_cannot_change_successful_scores(self):
        def play(cap):
            guests = {i:Dummy(i) for i in range(6)}
            with GuestPool(guests,cap) as pool:
                result=run(guests,pool.call,4426,config_of({'rounds':2}))
                return result,pool.starts
        cached,warm_starts=play(6)
        bounded,cold_starts=play(2)
        self.assertEqual(cached,bounded)
        self.assertEqual(warm_starts,6)
        self.assertGreater(cold_starts,warm_starts)

    def test_only_benchmark_client_admits_fixed_mixed_fixtures(self):
        with self.assertRaises(Rejected):
            Guest(MIXED[0], True)
        tester=BenchmarkGuest(MIXED[0],True)
        self.assertIsNotNone(tester)
        with self.assertRaises(Rejected):
            BenchmarkGuest(b'def strategy(*args): return "c"\n',True)
        self.assertIsNotNone(Guest(EXAMPLES['allc'],True))
        self.assertIn(COMPUTE_HEAVY, PROFILES['heavy'][:4])
        self.assertNotIn(COMPUTE_HEAVY, PROFILES['mixed'])
        with self.assertRaises(Rejected):
            Guest(COMPUTE_HEAVY,True)

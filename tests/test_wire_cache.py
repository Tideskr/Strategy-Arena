import json
import unittest
from unittest.mock import patch

from arena.engine import MASK, PAYOUT
from arena.sandbox import EXAMPLES, Guest, _json_bytes


class WireCacheTests(unittest.TestCase):
    @staticmethod
    def args(first, second, turn=0, payout=PAYOUT):
        return (3,turn,1,('c',)*turn,2,('b',)*turn,payout,first,second)

    def test_binary_equivalence_and_match_hit(self):
        guest=Guest(EXAMPLES['allc'],True)
        before=(MASK,)*20
        observed=(('c',)*25,)*20
        with patch('arena.sandbox._json_bytes',wraps=_json_bytes) as encode:
            for turn in range(25):
                args=self.args(before,observed,turn)
                seed=2**64-1-turn
                self.assertEqual(guest._decision_wire(args,seed),_json_bytes((args,seed))+b'\n')
            self.assertEqual(encode.call_count,26)
        changed=tuple((('b',)*25,) + before[1:])
        args=self.args(changed,observed,0)
        self.assertEqual(guest._decision_wire(args,42),_json_bytes((args,42))+b'\n')
        self.assertEqual(guest._decision_wire(args,43),_json_bytes((args,43))+b'\n')
        self.assertIs(guest._cached_histories[0],changed)

    def test_mutable_inputs_use_original_json_each_time(self):
        guest=Guest(EXAMPLES['allc'],True)
        left=([*MASK],)*20
        right=(MASK,)*20
        args=self.args(left,right)
        self.assertEqual(guest._decision_wire(args,1),_json_bytes((args,1))+b'\n')
        left[0][0]='b'
        self.assertEqual(guest._decision_wire(args,1),_json_bytes((args,1))+b'\n')
        self.assertIsNone(guest._cached_histories)
        self.assertIsNone(guest._cached_tail)
        self.assertEqual(json.loads(guest._decision_wire(args,1))[0][7][0][0],'b')

    def test_reply_and_cache_clear_on_real_guest_close(self):
        guest=Guest(EXAMPLES['allc'],True)
        args=self.args((MASK,)*20, (('c',)*25,)*20)
        try:
            self.assertEqual(guest.call(args,9),('c',None))
            self.assertEqual(guest.call(args,10),('c',None))
            self.assertIsNotNone(guest._cached_tail)
        finally:
            guest.close()
        self.assertIsNone(guest._cached_histories)
        self.assertIsNone(guest._cached_tail)
        self.assertIsNone(guest.proc)
        self.assertIsNone(guest._seen_history_ids)

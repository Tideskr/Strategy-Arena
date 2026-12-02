import errno
import unittest
from unittest.mock import patch

from arena.task_guard import ABI, ALLOW, DENY, JEQ, JSET, READ_WORD, RET, apply, instructions

class TaskGuard(unittest.TestCase):
    @staticmethod
    def verdict(machine,arch,number):
        insns=instructions(machine)
        i=0
        while i<len(insns):
            op,jt,jf,k=insns[i]
            i+=1
            if op==RET:
                return k
            if op==READ_WORD:
                acc={0:number,4:arch}[k]
            elif op==JEQ:
                i+=jt if acc==k else jf
            elif op==JSET:
                i+=jt if acc & k else jf
            else:
                raise AssertionError(op)
        raise AssertionError('missing return')

    def test_process_and_thread_calls_denied_on_supported_abis(self):
        for machine,(arch,number) in ABI.items():
            with self.subTest(machine=machine):
                for nr in number:
                    self.assertEqual(self.verdict(machine,arch,nr),DENY)
                self.assertEqual(self.verdict(machine,arch,1),ALLOW)
                self.assertEqual(self.verdict(machine,0,1),DENY)
        self.assertEqual(self.verdict('x86_64',ABI['x86_64'][0],0x40000000|56),DENY)
        with self.assertRaises(KeyError):
            instructions('unrecognized')

    def test_kernel_install_error_is_propagated(self):
        with patch('arena.task_guard.ctypes.CDLL') as cdll, patch('arena.task_guard.ctypes.get_errno',return_value=errno.EINVAL):
            cdll.return_value.prctl.side_effect=[0,-1]
            with self.assertRaises(OSError):
                apply()
            self.assertEqual([a.args[0].value for a in cdll.return_value.prctl.call_args_list],[38,22])

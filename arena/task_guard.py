"""Restrict the actual (non-root) guest to its single existing Linux task.

Docker's host PID cgroup also charges runsc/Gofer threads. The guest cannot
share that resource budget: a supplementary in-sandbox filter denies new
guest tasks before any submitted Python is compiled.
"""
import ctypes
import errno
import os

VERSION = 'single-task-v1'
# Linux seccomp_data offsets and audit architecture/syscall numbers.
ABI = {'x86_64': (0xC000003E, (56,57,58,435)), 'aarch64': (0xC00000B7, (220,435))}
READ_WORD, JEQ, JSET, RET = 0x20, 0x15, 0x45, 0x06
ALLOW, DENY = 0x7fff0000, 0x00050000 | errno.EPERM


class Filter(ctypes.Structure):
    _fields_=[('code',ctypes.c_ushort),('jt',ctypes.c_ubyte),('jf',ctypes.c_ubyte),('k',ctypes.c_uint32)]


class Program(ctypes.Structure):
    _fields_=[('length',ctypes.c_ushort),('insns',ctypes.POINTER(Filter))]


def instructions(machine):
    arch, syscalls=ABI[machine]
    insns=[(READ_WORD,0,0,4),(JEQ,1,0,arch),(RET,0,0,DENY),(READ_WORD,0,0,0)]
    if machine=='x86_64':
        # Do not let an alternative x32 syscall ABI bypass the numeric checks.
        insns.extend(((JSET,0,1,0x40000000),(RET,0,0,DENY)))
    for nr in syscalls:
        insns.extend(((JEQ,0,1,nr),(RET,0,0,DENY)))
    return (*insns,(RET,0,0,ALLOW))


def apply():
    spec=instructions(os.uname().machine)
    filters=(Filter*len(spec))(*(Filter(*row) for row in spec))
    program=Program(len(spec),filters)
    libc=ctypes.CDLL(None,use_errno=True)
    # PR_SET_NO_NEW_PRIVS then PR_SET_SECCOMP / SECCOMP_MODE_FILTER.
    for option,arg,ptr in ((38,1,0),(22,2,ctypes.addressof(program))):
        if libc.prctl(ctypes.c_int(option),ctypes.c_ulong(arg),ctypes.c_ulong(ptr),
                      ctypes.c_ulong(0),ctypes.c_ulong(0))!=0:
            code=ctypes.get_errno()
            raise OSError(code,os.strerror(code))

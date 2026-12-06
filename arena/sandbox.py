"""Bounded line protocol. Only shipped sample sources may use the demo backend."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time
import uuid

from .course_policy import REFERENCE_ID, VERSION
from .course_config import DEFAULT_DECISION_TIMEOUT_SECONDS
from .course_validation import runtime_cases, test_arguments
from .engine import PAYOUT
from .task_guard import VERSION as TASK_GUARD_VERSION

HANDSHAKE = ('ready:' + VERSION).encode()
PRODUCTION_HANDSHAKE = HANDSHAKE + b':' + TASK_GUARD_VERSION.encode()
HOST_PIDS_CAP=64

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {p.stem:p.read_bytes() for p in (ROOT/'examples').glob('*.py')}
MAX_SOURCE=32768
TIMEOUT=DEFAULT_DECISION_TIMEOUT_SECONDS
class SandboxUnavailable(RuntimeError):
    def __init__(self, message, *, phase='sandbox', guest_name=None):
        super().__init__(message)
        self.phase=phase
        self.guest_name=guest_name
class Rejected(ValueError):
    pass


def _json_bytes(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode()


def _stable_history(history):
    # Exact standard engine shape; don't cache custom or mutable inputs.
    return (type(history) is tuple and len(history)==20
            and all(type(row) is tuple and len(row)==25
                    and all(type(action) is str and action in ('m','c','b') for action in row)
                    for row in history))

def command(name, demo, scope=None):
    if demo:
        return [sys.executable,'-P','-s','-u','-m','arena.guest']
    image=os.environ.get('ARENA_SANDBOX_IMAGE','')
    import re
    if not re.fullmatch(r'sha256:[a-f0-9]{64}|[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}',image):
        raise SandboxUnavailable('configure an immutable ARENA_SANDBOX_IMAGE',phase='image')
    clean_proxy=[a for key in ('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','FTP_PROXY',
                               'http_proxy','https_proxy','no_proxy','all_proxy','ftp_proxy')
                 for a in ('--env',key+'=')]
    scope_label=['--label','io.strategy-arena.eval-scope='+scope] if scope else []
    return ['docker','run','--pull=never','--rm','-i','--runtime=runsc','--name',name,'--network=none',
            '--label','io.strategy-arena.role=guest',*scope_label,
            '--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--user=65534:65534',
            '--memory=96m','--memory-swap=96m',f'--pids-limit={HOST_PIDS_CAP}','--cpus=1','--log-driver=none',
            '--ulimit','nofile=64:64','--ipc=none',*clean_proxy,image]

class Guest:
    def __init__(self, src, demo=False, *, scope=None, course=False, random_states=None):
        self.src,self.demo,self.proc=src,demo,None
        self.name=None
        self._seen_history_ids=None
        self._cached_histories=None
        self._cached_tail=None
        self.scope=scope
        self.course=course
        self.random_states={} if random_states is None else dict(random_states)
        self.teardown_pending=False
        if not 0<len(src)<=MAX_SOURCE:
            raise Rejected('策略文件必须为 1–32768 字节')
        try:
            self.code=src.decode('utf-8' if course else 'utf-8-sig')
        except UnicodeError:
            raise Rejected('策略文件必须使用 UTF-8') from None
        if demo and not self._demo_source_allowed(src):
            raise Rejected('演示环境仅运行仓库自带的示例')
    def _demo_source_allowed(self,src):
        return src in EXAMPLES.values()
    def _decision_wire(self,args,seed):
        # Cache at most one match's immutable histories per guest, not any
        # public upload/session state. The guest still receives the same JSON.
        if type(args) is tuple and len(args)==9 and args[6] is PAYOUT and type(seed) is int:
            first,second=args[7:]
            cached=self._cached_histories
            if cached is None or first is not cached[0] or second is not cached[1]:
                self._cached_histories=self._cached_tail=None
                ids=(id(first),id(second))
                if ids==self._seen_history_ids and _stable_history(first) and _stable_history(second):
                    # Keep strong references while the bytes are cached. The
                    # IDs alone are only a hotness hint, not a cache key.
                    self._cached_histories=(first,second)
                    self._cached_tail=_json_bytes(args[6:])[1:]
                self._seen_history_ids=ids
            if self._cached_tail is not None:
                return b'['+_json_bytes(args[:6])[:-1]+b','+self._cached_tail+b','+str(seed).encode('ascii')+b']\n'
        else:
            self._seen_history_ids=self._cached_histories=self._cached_tail=None
        return _json_bytes((args,seed))+b'\n'

    def exchange(self,payload,timeout):
        p=self.proc
        data=payload if type(payload) is bytes else _json_bytes(payload)+b'\n'
        deadline=time.monotonic()+timeout
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdin,selectors.EVENT_WRITE)
            while data:
                if not sel.select(max(0,deadline-time.monotonic())):
                    raise TimeoutError
                try:
                    n=os.write(p.stdin.fileno(),data)
                except BlockingIOError:
                    continue
                data=data[n:]
            sel.unregister(p.stdin)
            sel.register(p.stdout,selectors.EVENT_READ)
            res=b''
            limit=8192 if self.random_states else 64
            while len(res)<limit:
                if not sel.select(max(0,deadline-time.monotonic())):
                    raise TimeoutError
                try:
                    chunk=os.read(p.stdout.fileno(),min(4096,limit-len(res)))
                except BlockingIOError:
                    continue
                if not chunk:
                    raise EOFError
                res+=chunk
                if b'\n' in res:
                    answer,extra=res.split(b'\n',1)
                    return answer if not extra else b'invalid'
            return b'invalid'
    def open(self):
        if self.proc is not None:
            raise SandboxUnavailable('cannot open an already-running or unconfirmed guest',
                                     phase='startup',guest_name=self.name)
        self.name='arena-'+uuid.uuid4().hex
        try:
            demo_env={'PYTHONPATH': str(ROOT), 'PYTHONHASHSEED':'0', 'PYTHONDONTWRITEBYTECODE':'1'}
            self.proc=subprocess.Popen(command(self.name,self.demo,self.scope),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL,bufsize=0,env=demo_env if self.demo else None)
        except OSError:
            raise SandboxUnavailable('cannot start sandbox',phase='startup',guest_name=self.name) from None
        for f in [self.proc.stdin,self.proc.stdout]:
            os.set_blocking(f.fileno(),False)
        try:
            result=self.exchange({'source': self.code, 'random': self.random_states} if self.course else self.code,12)
        except TimeoutError:
            self.close()
            raise Rejected('策略加载超时') from None
        except (OSError,EOFError):
            self.close()
            raise SandboxUnavailable('sandbox exited before handshake',phase='handshake',guest_name=self.name) from None
        if result!=(HANDSHAKE if self.demo else PRODUCTION_HANDSHAKE):
            self.close()
            if result==b'guard_failed':
                raise SandboxUnavailable('production guest task guard could not be installed',
                                         phase='handshake',guest_name=self.name)
            if result==b'policy':
                raise Rejected('策略语法或导入不符合当前课程规则')
            if result==b'rejected':
                raise Rejected('策略初始化失败或接口不符合规则')
            raise SandboxUnavailable('sandbox protocol mismatch: rebuild the pinned guest image',
                                     phase='handshake',guest_name=self.name)
    def call(self,args,seed):
        if self.teardown_pending:
            raise SandboxUnavailable('guest teardown still unconfirmed',phase='cleanup',guest_name=self.name)
        if self.proc is None:
            try:
                self.open()
            except Rejected as exc:
                return 'c','timeout' if '超时' in str(exc) else 'exception'
        try:
            res=self.exchange(self._decision_wire(args,seed),TIMEOUT)
        except TimeoutError:
            self.close()
            return 'c','timeout'
        except (OSError,EOFError):
            self.close()
            return 'c','exception'
        if self.random_states and res.startswith(b'['):
            try:
                result,state=json.loads(res)
                if result not in ('c','b','exception','invalid') or len(state)!=3 or len(state[1])!=625:
                    raise ValueError()
                stream='reference' if REFERENCE_ID in (args[2],args[4]) else 'league'
                self.random_states[stream]=state
                res=result.encode()
            except (ValueError,TypeError,IndexError):
                res=b'invalid'
        if res in (b'c',b'b'):
            return res.decode(),None
        self.close()
        if res==b'exception':
            return 'c','exception'
        return 'c','invalid'
    def close(self):
        self._seen_history_ids=self._cached_histories=self._cached_tail=None
        if self.proc is None:
            return
        p=self.proc
        self.teardown_pending=True
        wait_for_removal=False
        if not self.demo:
            client_running=p.poll() is None
            # A lost daemon or failed removal is not proof that this slot is free.
            # Keep the process reference and refuse reuse; callers may retry cleanup.
            try:
                rm=subprocess.run(['docker','rm','-f',self.name],capture_output=True,timeout=10,check=False)
            except (OSError,subprocess.TimeoutExpired):
                raise SandboxUnavailable('could not confirm guest teardown',phase='cleanup',guest_name=self.name) from None
            if rm.returncode:
                conflict=f'removal of container {self.name} is already in progress'.encode()
                if b'No such container:' in rm.stderr:
                    # An attached client can still be waiting for Docker to create the container.
                    wait_for_removal=client_running
                elif conflict in rm.stderr:
                    wait_for_removal=True
                else:
                    raise SandboxUnavailable('could not confirm guest teardown',phase='cleanup',guest_name=self.name)
        try:
            if not wait_for_removal and p.poll() is None:
                p.kill()
            p.wait(timeout=10)
        except (OSError,subprocess.TimeoutExpired):
            raise SandboxUnavailable('could not reap guest client',phase='cleanup',guest_name=self.name) from None
        if wait_for_removal:
            try:
                remaining=subprocess.run(['docker','ps','-aq','--filter',f'name=^/{self.name}$'],
                                         capture_output=True,timeout=10,check=True)
            except (OSError,subprocess.SubprocessError):
                raise SandboxUnavailable('could not confirm guest teardown',phase='cleanup',guest_name=self.name) from None
            if remaining.stdout.strip():
                raise SandboxUnavailable('could not confirm guest teardown',phase='cleanup',guest_name=self.name)
        p.stdin.close()
        p.stdout.close()
        self.proc=None
        self.teardown_pending=False

def verify_evaluator_clear(scope):
    """Fail closed on stale evaluator containers; never stop them automatically.

    The evaluator role lock guarantees normally running workers for the same
    deployment are not overlapping. Upload validation is a different scope.
    """
    try:
        query=subprocess.run(['docker','ps','-aq','--filter','label=io.strategy-arena.eval-scope='+scope],
                             check=True,capture_output=True,timeout=10)
    except (OSError,subprocess.SubprocessError):
        raise SandboxUnavailable('could not check for stale evaluator guests',phase='orphan_check') from None
    if query.stdout.strip():
        raise SandboxUnavailable('stale evaluator guests must be reviewed by the trustee',phase='orphan_check')

def verify_runtime():
    """Check the registered runsc path/type as well as the live container handshake."""
    try:
        result=subprocess.run(['docker','info','--format','{{json .Runtimes}}'],check=True,
                              capture_output=True,timeout=10)
        spec=json.loads(result.stdout)['runsc']
        path=Path(spec.get('path',spec.get('Path',''))).name
        runtime=spec.get('runtimeType',spec.get('RuntimeType',''))
        if path!='runsc' and runtime!='io.containerd.runsc.v1':
            raise ValueError()
    except (OSError,ValueError,KeyError,AttributeError,TypeError,subprocess.SubprocessError):
        raise SandboxUnavailable('Docker runsc runtime is not configured',phase='runtime') from None

def preflight(demo):
    if not demo:
        command('arena-preflight',False)
        verify_runtime()
    g=Guest(EXAMPLES['allc'],demo)
    try:
        g.open()
    except Rejected:
        raise SandboxUnavailable('reference sandbox handshake failed',phase='handshake',guest_name=g.name) from None
    finally:
        g.close()

def validate(source,demo,*,course=False):
    if not demo:
        verify_runtime()
    from .engine import DEFAULT, MASK, _visible
    sample_a,sample_b=_visible([(('c',)*25,('b',)*25), (('b',)*25,('c',)*25)],42,DEFAULT['mask'])
    g=Guest(source,demo,course=course,random_states={'league':2024} if course else None)
    try:
        g.open()
        probes=[
            (0,0,1,(),2,(),PAYOUT,(MASK,)*20,(MASK,)*20),
            (0,1,1,('c',),2,('c',),PAYOUT,(MASK,)*20,(MASK,)*20),
            (0,24,1,('b',)*24,2,('b',)*24,PAYOUT,(MASK,)*20,(MASK,)*20),
            (1,2,1,('c','b'),2,('b','c'),PAYOUT,sample_a,sample_b),
        ]
        if course:
            probes = [test_arguments(*case) for case in runtime_cases()]
        for args in probes:
            if g.call(args,42)[1]:
                raise Rejected('策略未通过基础决策测试')
    finally:
        g.close()

"""Bounded line protocol. Only shipped sample sources may use the demo backend."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {p.stem:p.read_bytes() for p in (ROOT/'examples').glob('*.py')}
MAX_SOURCE=32768
TIMEOUT=.5
class SandboxUnavailable(RuntimeError):
    pass
class Rejected(ValueError):
    pass

def command(name, demo):
    if demo:
        return [sys.executable,'-I','-u',str(Path(__file__).with_name('guest.py'))]
    image=os.environ.get('ARENA_SANDBOX_IMAGE','')
    import re
    if not re.fullmatch(r'sha256:[a-f0-9]{64}|[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}',image):
        raise SandboxUnavailable('configure an immutable ARENA_SANDBOX_IMAGE')
    clean_proxy=[a for key in ('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','FTP_PROXY',
                               'http_proxy','https_proxy','no_proxy','all_proxy','ftp_proxy')
                 for a in ('--env',key+'=')]
    return ['docker','run' ,'--pull=never','--rm','-i','--runtime=runsc','--name',name,'--network=none',
            '--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--user=65534:65534',
            '--memory=96m','--memory-swap=96m','--pids-limit=16','--cpus=1','--log-driver=none',
            '--ulimit','nofile=64:64','--ipc=none',*clean_proxy,image]

class Guest:
    def __init__(self, src, demo=False):
        self.src,self.demo,self.proc=src,demo,None
        if not 0<len(src)<=MAX_SOURCE:
            raise Rejected('策略文件必须为 1–32768 字节')
        try:
            self.code=src.decode('utf-8')
        except UnicodeError:
            raise Rejected('策略文件必须使用 UTF-8') from None
        if demo and src not in EXAMPLES.values():
            raise Rejected('演示环境仅运行仓库自带的示例')
    def exchange(self,payload,timeout):
        p=self.proc
        data=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()+b'\n'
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
            while len(res)<64:
                if not sel.select(max(0,deadline-time.monotonic())):
                    raise TimeoutError
                try:
                    chunk=os.read(p.stdout.fileno(),64)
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
        self.name='arena-'+uuid.uuid4().hex
        try:
            self.proc=subprocess.Popen(command(self.name,self.demo),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL,bufsize=0)
        except OSError:
            raise SandboxUnavailable('cannot start sandbox') from None
        for f in [self.proc.stdin,self.proc.stdout]:
            os.set_blocking(f.fileno(),False)
        try:
            result=self.exchange(self.code,12)
        except TimeoutError:
            self.close()
            raise Rejected('策略加载超时') from None
        except (OSError,EOFError):
            self.close()
            raise SandboxUnavailable('sandbox exited before handshake') from None
        if result!=b'ready':
            self.close()
            raise Rejected('策略语法、导入或接口不符合规则')
    def call(self,args,seed):
        if self.proc is None:
            self.open()
        try:
            res=self.exchange((args,seed),TIMEOUT)
        except TimeoutError:
            self.close()
            return 'c','timeout'
        except (OSError,EOFError):
            self.close()
            return 'c','exception'
        if res in (b'c',b'b'):
            return res.decode(),None
        if res==b'exception':
            return 'c','exception'
        self.close()
        return 'c','invalid'
    def close(self):
        if self.proc is None:
            return
        p,self.proc=self.proc,None
        if not self.demo:
            try:
                subprocess.run(['docker','rm','-f',self.name],capture_output=True,timeout=10,check=False)
            except (OSError,subprocess.TimeoutExpired):
                pass
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stdin.close()
        p.stdout.close()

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
        raise SandboxUnavailable('Docker runsc runtime is not configured') from None

def preflight(demo):
    if not demo:
        command('arena-preflight',False)
        verify_runtime()
    g=Guest(EXAMPLES['allc'],demo)
    try:
        g.open()
    except Rejected:
        raise SandboxUnavailable('reference sandbox handshake failed') from None
    finally:
        g.close()

def validate(source,demo):
    if not demo:
        verify_runtime()
    from .engine import PAYOUT,MASK
    g=Guest(source,demo)
    try:
        g.open()
        for history in [(),('c',),('b',)*24]:
            if g.call((0,len(history),1,history,2,history,PAYOUT,(MASK,)*20,(MASK,)*20),42)[1]:
                raise Rejected('策略未通过三个基础决策测试')
    finally:
        g.close()

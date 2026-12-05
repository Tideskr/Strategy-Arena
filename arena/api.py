"""Private-host service. Bind to loopback; terminate TLS at the independent host."""
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit

from .sandbox import MAX_SOURCE, Rejected, SandboxUnavailable, preflight, validate
from .store import EstimateConflict, InviteConflict, Store, dump

STATIC=Path(__file__).with_name('static')
LOG=logging.getLogger(__name__)
class Limiter:
    def __init__(self):
        self.lock=threading.Lock()
        self.keys=defaultdict(deque)
        self.ops=0
    def allow(self,key,max_count,period=60):
        at=time.monotonic()
        with self.lock:
            self.ops+=1
            if self.ops%128==0:
                stale=[k for k,q in self.keys.items() if not q or q[-1]<=at-period]
                for k in stale:
                    del self.keys[k]
            xs=self.keys[key]
            while xs and xs[0]<=at-period:
                xs.popleft()
            if len(xs)>=max_count:
                return False
            xs.append(at)
            return True

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self, addr, store, demo, admin=None):
        super().__init__(addr,Handler)
        self.store,self.demo=store,demo
        self.admin=admin
        self.limiter=Limiter()
        self.validation=threading.BoundedSemaphore(2)

class HTTPError(Exception):
    def __init__(self,status,message):
        self.status,self.message=status,message

class Handler(BaseHTTPRequestHandler):
    server_version='StrategyArena'
    sys_version=''
    def log_message(self,*args):
        pass
    def setup(self):
        super().setup()
        self.connection.settimeout(12)
    def response(self,status,payload,mime='application/json; charset=utf-8'):
        if not isinstance(payload,bytes):
            payload=dump(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(payload)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        if self.path.startswith('/admin'):
            self.send_header('Content-Security-Policy',
                             "default-src 'self'; frame-ancestors 'none'; "
                             "base-uri 'none'; form-action 'self'")
        else:
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; script-src 'self'; style-src 'self'; "
                             "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                             "base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(payload)
    def body(self,limit,kind):
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length') or [])!=1:
            raise HTTPError(411,'需要固定请求长度')
        if self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!=kind:
            raise HTTPError(415,'请求类型不支持')
        size=self.headers['Content-Length']
        if not re.fullmatch(r'[0-9]{1,9}',size) or not 0<int(size)<=limit:
            raise HTTPError(413,'文件或请求过大')
        data=self.rfile.read(int(size))
        if len(data)!=int(size):
            raise HTTPError(400,'请求不完整')
        return data
    def dispatch_admin(self, post):
        admin=self.server.admin
        if admin is None:
            raise HTTPError(404,'页面不存在')
        path=urlsplit(self.path).path
        if not post and path=='/admin/':
            return self.response(200,(STATIC/'admin-login.html').read_bytes(),'text/html; charset=utf-8')
        if not path.startswith('/admin/workspace/'):
            raise HTTPError(404,'页面不存在')
        actor=admin.authenticate(self.headers.get('Cf-Access-Jwt-Assertion',''),
                                 self.headers.get('X-Arena-Admin-User',''))
        if not post:
            assets={'/admin/workspace/':('admin.html','text/html'),
                    '/admin/workspace/admin.js':('admin.js','text/javascript')}
            if path in assets:
                name,kind=assets[path]
                return self.response(200,(STATIC/name).read_bytes(),kind+'; charset=utf-8')
            if path=='/admin/workspace/api/overview':
                return self.response(200,self.server.store.admin_overview())
        elif path in ('/admin/workspace/api/invite','/admin/workspace/api/invite-batch'):
            if self.headers.get('Origin')!=admin.origin:
                raise HTTPError(403,'请求来源无效')
            body=json.loads(self.body(4096,'application/json'))
            if not isinstance(body,dict):
                raise ValueError()
            try:
                if path.endswith('/invite-batch'):
                    if set(body)!={'first','count'} or type(body['first']) is not int or type(body['count']) is not int:
                        raise ValueError('请填写有效的起始组号和数量')
                    invites=self.server.store.invite_batch(body['first'],body['count'],actor=actor)
                    return self.response(201,{'invites':invites})
                if set(body)!={'group','reissue'} or type(body['group']) is not int or type(body['reissue']) is not bool:
                    raise ValueError('请填写有效的组号')
                group=body['group']
                invite=self.server.store.invite(group,actor=actor,reissue=body['reissue'])
            except InviteConflict as error:
                raise HTTPError(409,str(error)) from None
            except ValueError as error:
                raise HTTPError(400,str(error)) from None
            return self.response(201,{'group':group,'invite':invite})
        raise HTTPError(404,'页面不存在')
    def dispatch(self,post):
        db=self.server.store
        path=urlsplit(self.path).path
        if path=='/admin' or path.startswith('/admin/'):
            return self.dispatch_admin(post)
        if not post and path in ('/','/console.js','/console.css'):
            names={'/':('console.html','text/html'),'/console.js':('console.js','text/javascript'),
                   '/console.css':('console.css','text/css')}
            name,kind=names[path]
            return self.response(200,(STATIC/name).read_bytes(),kind+'; charset=utf-8')
        if not path.startswith('/api/'):
            raise HTTPError(404,'接口不存在')
        client_ip=(self.headers.get('X-Real-IP') or self.client_address[0]).strip()[:64]
        if not self.server.limiter.allow(('ip',client_ip),120) or not self.server.limiter.allow('all',1200):
            raise HTTPError(429,'请求过于频繁')
        def doc():
            j=json.loads(self.body(4096,'application/json'))
            if not isinstance(j,dict):
                raise ValueError()
            return j
        if post and path=='/api/enroll':
            if not self.server.limiter.allow(('enroll',client_ip),15) or not self.server.limiter.allow('enroll_all',60):
                raise HTTPError(429,'激活请求过于频繁，请稍后再试')
            body=doc()
            if set(body)!={'invite'} or not isinstance(body['invite'],str):
                raise ValueError()
            return self.response(201,db.enroll(body['invite']))
        auth=self.headers.get('Authorization','')
        if not re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}',auth):
            raise PermissionError()
        team=db.authenticate(auth[7:])
        if not post and path=='/api/me':
            return self.response(200,db.console(team))
        if post and path=='/api/name':
            body=doc()
            if set(body)!={'name'} or not isinstance(body['name'],str):
                raise ValueError()
            try:
                name=db.rename(team,body['name'])
            except ValueError as error:
                raise HTTPError(400,str(error)) from None
            return self.response(200,{'name':name})
        if post and path=='/api/membership':
            body=doc()
            if set(body)!={'active'} or type(body['active']) is not bool:
                raise ValueError()
            db.member(team,body['active'])
            return self.response(200,{'ok':True})
        if post and path=='/api/restore':
            body=doc()
            if set(body)!={'version'} or type(body['version']) is not int or not 1<=body['version']<2**63:
                raise ValueError()
            db.restore(team,body['version'])
            return self.response(200,{'ok':True})
        if post and path=='/api/delete':
            if doc()!={'confirm':True}:
                raise ValueError()
            db.retire(team)
            db.cleanup()
            return self.response(200,{'ok':True})
        if post and path=='/api/estimate':
            body=doc()
            if set(body)!={'version'} or type(body['version']) is not int or not 1<=body['version']<2**63:
                raise ValueError()
            try:
                return self.response(202,db.request_estimate(team,expected_version=body['version']))
            except EstimateConflict as e:
                raise HTTPError(409,str(e)) from None
        if post and path=='/api/strategy':
            code=self.body(MAX_SOURCE,'application/octet-stream')
            if not self.server.validation.acquire(blocking=False):
                raise HTTPError(503,'验证队列繁忙，请稍后再试')
            try:
                if not self.server.limiter.allow(('upload',team),4):
                    raise HTTPError(429,'本组提交过于频繁')
                validate(code,self.server.demo)
            except Rejected as e:
                db.reject(team)
                raise HTTPError(422,str(e)) from None
            finally:
                self.server.validation.release()
            return self.response(201,db.submit(team,code))
        raise HTTPError(404,'接口不存在')
    def handle_safe(self,post):
        try:
            self.dispatch(post)
        except HTTPError as e:
            self.response(e.status,{'error':e.message})
        except PermissionError:
            self.response(401,{'error':'凭据无效'})
        except LookupError:
            self.response(404,{'error':'版本不存在'})
        except (ValueError,OverflowError):
            self.response(400,{'error':'请求格式错误'})
        except SandboxUnavailable as e:
            request_id=secrets.token_hex(12)
            LOG.warning('%s',dump(dict(event='sandbox_unavailable',request_id=request_id,
                                       phase=e.phase,guest=e.guest_name)))
            self.response(503,{'error':'隔离评测环境暂不可用','request_id':request_id})
        except (TimeoutError,BrokenPipeError,ConnectionResetError):
            return
        except Exception as exc:
            path=urlsplit(self.path).path
            print(f'arena.api unhandled {type(exc).__name__} on {"POST" if post else "GET"} {path}',file=sys.stderr,flush=True)
            self.response(500,{'error':'服务暂不可用'})
    def do_GET(self):
        self.handle_safe(False)
    def do_POST(self):
        self.handle_safe(True)

def main():
    os.umask(0o077)
    demo=os.environ.get('ARENA_DEMO')=='1'
    preflight(demo)
    store=Store(os.environ.get('ARENA_DB','private/arena.sqlite3'))
    admin=None
    if issuer:=os.environ.get('ARENA_ADMIN_ISSUER'):
        from .admin import AdminAccess
        admin=AdminAccess(issuer,os.environ['ARENA_ADMIN_AUDIENCE'],os.environ['ARENA_ADMIN_EMAIL'],
                          os.environ['ARENA_ADMIN_ORIGIN'],os.environ['ARENA_ADMIN_PASSWORD_USER'])
    with Server(('127.0.0.1',int(os.environ.get('ARENA_PORT','8788'))),store,demo,admin) as srv:
        srv.serve_forever()

if __name__=='__main__':
    main()

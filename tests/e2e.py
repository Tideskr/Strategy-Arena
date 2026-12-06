"""Actual HTTP round trip: private API -> scheduler -> local Worker/D1."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date,timedelta
import json

from arena.api import Server
from arena.client import request
from arena.engine import config_of, course_league
from arena.sandbox import EXAMPLES
from arena.scheduler import evaluate,revision,sync,tick
from arena.signing import public_bytes, public_document, sign, verify
from arena.store import Store,cutoff,day_at,now

WEB=Path(__file__).resolve().parents[1]/'web'
def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]
def main():
    if not (WEB/'node_modules/.bin/wrangler').exists():
        raise RuntimeError('run npm ci from web first')
    with tempfile.TemporaryDirectory() as base:
        env=os.environ|{'ARENA_PUBLISH_TOKEN':'synthetic-e2e-token-not-for-deployment-0000', 'ARENA_DEMO':'1',
                        'WRANGLER_SEND_METRICS':'false','XDG_CONFIG_HOME':base,'XDG_CACHE_HOME':base}
        env.pop('HTTP_PROXY',None)
        env.pop('HTTPS_PROXY',None)
        env.pop('ALL_PROXY',None)
        if env.get('ARENA_TEST_LOOPBACK_ONLY')=='1':
            env['NODE_OPTIONS']=(env.get('NODE_OPTIONS','')+' --import='+str(WEB.parent/'tests/loopback-only.mjs')).strip()
        home=Path(base)/'state'
        cli=str(WEB/'node_modules/.bin/wrangler')
        subprocess.run([cli,'d1','migrations','apply','DB','--local','--persist-to',str(home)],cwd=WEB,env=env,check=True)
        address='http://127.0.0.1:'+str(p:=port())
        token=env['ARENA_PUBLISH_TOKEN']
        key=Path(base)/'ed25519.pem'
        subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',str(key)],check=True)
        key.chmod(0o600)
        public_key=public_document(public_bytes(key))
        os.environ['ARENA_SIGNING_KEY']=str(key)
        worker=subprocess.Popen([cli,'dev','--local','--ip','127.0.0.1','--port',str(p),'--persist-to',str(home),
                                 '--var','ARENA_PUBLISH_TOKEN:'+token,'--var','ARENA_SIGNING_PUBLIC_KEYS:'+public_key['spki']],cwd=WEB,env=env,start_new_session=True)
        store=Store(Path(base)/'private.sqlite3')
        srv=Server(('127.0.0.1',0),store,True,public_origin=address)
        t=threading.Thread(target=srv.serve_forever,daemon=True); t.start()
        os.environ['ARENA_DEMO']='1'
        def public(p, data=None, token=None):
            h={} if data is None else {'Content-Type':'application/json'}
            if token: h['Authorization']='Bearer '+token
            req=urllib.request.Request(address+p,data=json.dumps(data).encode() if data is not None else None,headers=h)
            try:
                with urllib.request.urlopen(req,timeout=3) as r:
                    return r.status,r.read()
            except urllib.error.HTTPError as exc:
                return exc.code,exc.read()
        try:
            for _ in range(120):
                if worker.poll() is not None: raise RuntimeError('Worker exited before becoming ready')
                try:
                    if public('/')[0]==200: break
                except OSError: pass
                time.sleep(.25)
            else: raise RuntimeError('Worker startup timed out')
            assert '策略联赛' in public('/')[1].decode()
            status,help_body=public('/help/')
            assert status==200 and '向托管方核实小组控制台网址' in help_body.decode() and b'href="/submit/"' not in help_body
            assert public('/api/strategy')[0]==404
            assert public('/api/import',{})[0]==401
            assert public('/cdn-cgi/local/scheduled')[0]==200
            assert public('/cdn-cgi/local/scheduled')[0]==200
            origin='http://127.0.0.1:'+str(srv.server_port)
            def own(p,data=None,token=None,raw=False):
                return request(origin,p,'GET' if data is None else 'POST',token,data,
                               'application/octet-stream' if raw else 'application/json',True)
            today=date.fromisoformat(day_at(now()))
            day=(today-timedelta(days=4)).isoformat()
            next_day=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
            before=cutoff(day)-1
            cfg=course_league(config_of({'seed_count':1,'fixed_seeds':[71]}))
            from unittest.mock import patch
            with patch('arena.store.now',return_value=before):
                ta,tb=[own('enroll',{'invite':store.invite(n)})['token'] for n in [1,2]]
                assert own('name',{'name':'晨星'},ta)=={'name':'晨星'}
                v=own('strategy',EXAMPLES['allc'],ta,True)
                own('strategy',EXAMPLES['alld'],tb,True)
            freeze=store.freeze(day,cfg,revision(True),cutoff(day))
            with patch('arena.store.now',return_value=cutoff(day)+1):
                v_new=own('strategy',EXAMPLES['alld'],ta,True)
                own('name',{'name':'新晨星'},ta)
            assert freeze['players']['1']['version']==v['id']
            evaluate(store,freeze,True,1)
            sync(store,day,cutoff(day,8)-1,address,token)
            st,body=public('/api/league?day='+day)
            assert st==200 and 'rows' not in json.loads(body)
            sync(store,day,cutoff(day,8),address,token)
            st,body=public('/api/league?day='+day)
            result=json.loads(body)
            assert st==200 and [x['score'] for x in result['rows']]==[960,-1360] and result['seeds']==[71],result
            names={row['group']:row.get('name') for row in result['rows']}
            assert names=={1:'晨星',2:None},names
            assert 'sha256' not in result and 'errors' not in result
            st,body=public('/api/proof?day='+day)
            assert st==200
            proof=json.loads(body)
            assert result['verification']=='signed' and result['proof']==proof
            final=verify(proof,public_key,day)
            assert {row['group']:row.get('name') for row in final['rows']}==names
            assert final['manifest']['games_per_group']==8
            assert final['manifest']['rules_version']=='arena-rules-4'
            assert 'players' not in final['manifest'] and 'sha256' not in final['manifest']
            assert public('/api/import',proof,token)[0]==200
            unsigned={k:final[k] for k in ('day','status','groups','rounds','seed_count','aggregation','rows','seeds')}
            assert public('/api/import',unsigned,token)[0]==400
            assert public('/api/import',proof|{'signature':proof['signature'][::-1]},token)[0]==400
            final['rows'][0]['score']+=1
            assert public('/api/import',sign(final,key),token)[0]==409
            m=store.freeze(next_day,cfg,revision(True),cutoff(next_day))
            assert m['players']['1']['version']==v_new['id']
            evaluate(store,m,True,1)
            sync(store,next_day,cutoff(next_day,8),address,token)
            st,body=public('/api/league?day='+next_day)
            result=json.loads(body)
            assert st==200 and [(x['score'],x['rank']) for x in result['rows']]==[(-360,1),(-360,1)],result
            assert {row['group']:row.get('name') for row in result['rows']}=={1:'新晨星',2:None}
            assert json.loads(public('/api/proof?day='+day)[1])==proof

            missed=(today-timedelta(days=2)).isoformat()
            placeholder=dict(day=missed,status='delayed',groups=0,rounds=1,seed_count=1,aggregation='sum')
            assert public('/api/import',placeholder,token)[0]==200
            with patch.dict(os.environ,{'ARENA_WORKER_ORIGIN':address,'ARENA_PUBLISH_TOKEN':token}):
                tick(store,True,cutoff(today.isoformat()))
            st,body=public('/api/league?day='+missed)
            expired=json.loads(body)
            assert st==200 and expired['status']=='expired' and missed in expired['days'],expired
            assert 'seeds' not in expired and 'rows' not in expired
            assert public('/api/proof?day='+missed)[0]==404
            print('PASS: private API to two signed D1 rankings, embargo and proof verification, missed freeze expiration and archive')
        finally:
            srv.shutdown();srv.server_close();t.join()
            import signal
            try: os.killpg(worker.pid,signal.SIGTERM)
            except ProcessLookupError: pass
            try: worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try: os.killpg(worker.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                worker.wait()

if __name__=='__main__':
    main()

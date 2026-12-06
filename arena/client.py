"""CLI for the trusted console URL supplied by the user."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(origin,path,method,token=None,data=None,mime='application/json',local=False):
    u=urlsplit(origin)
    if (u.scheme!='https' and not (local and u.scheme=='http' and u.hostname in ('localhost','127.0.0.1'))) or not u.hostname or u.username or u.password or u.path not in ('','/','/submit','/submit/') or u.query or u.fragment:
        raise ValueError('must be the independently verified console URL')
    h = {'Content-Type':mime}
    if token:
        h['Authorization']='Bearer '+token
    body=json.dumps(data).encode() if data is not None and mime=='application/json' else data
    req=urllib.request.Request(origin.rstrip('/')+'/api/'+path,data=body,method=method,headers=h)
    with urllib.request.build_opener(NoRedirect).open(req,timeout=55) as r:
        return json.loads(r.read(128*1024))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('origin')
    p.add_argument('--local-demo',action='store_true')
    sub=p.add_subparsers(dest='cmd',required=True)
    for cmd in ['enroll','me','name','join','leave','submit','restore','estimate','delete']:
        a=sub.add_parser(cmd)
        if cmd=='name':
            a.add_argument('name',help='public team name (1-12 chars)')
        if cmd=='submit':
            a.add_argument('file')
        if cmd=='restore':
            a.add_argument('version',type=int,help='global version id returned by me/submit (not seq)')
    o=p.parse_args()
    try:
        path=o.cmd
        token=None if o.cmd=='enroll' else getpass.getpass('Team token: ').strip()
        data=None
        mime='application/json'
        if o.cmd=='enroll':
            data={'invite':getpass.getpass('One-time invite: ').strip()}
        if o.cmd=='name':
            data={'name':o.name}
        if o.cmd in ('join','leave'):
            path,data='membership',{'active':o.cmd=='join'}
        if o.cmd=='restore':
            data={'version':o.version}
        if o.cmd=='estimate':
            profile=request(o.origin,'me','GET',token,local=o.local_demo)
            if profile['current'] is None:
                raise ValueError('no strategy has passed validation')
            data={'version':profile['current']}
        if o.cmd=='delete':
            if input('Type DELETE to revoke access and request source deletion: ')!='DELETE':
                return
            data={'confirm':True}
        if o.cmd=='submit':
            path,mime='strategy','application/octet-stream'
            with Path(o.file).open('rb') as f:
                data=f.read(32769)
            if not 0<len(data)<=32768:
                raise ValueError('expected 1–32768 bytes')
        r=request(o.origin,path,'GET' if o.cmd=='me' else 'POST',token,data,mime,o.local_demo)
        if o.cmd=='submit' and r.get('sha256')!=hashlib.sha256(data).hexdigest():
            raise ValueError('server did not acknowledge the submitted digest')
        print(json.dumps(r,ensure_ascii=False,indent=2))
    except urllib.error.HTTPError as e:
        p.exit(1,'HTTP '+str(e.code)+': '+e.read(4096).decode(errors='replace')+'\n')
    except (OSError,ValueError) as e:
        p.exit(1,str(e)+'\n')

if __name__=='__main__':
    main()

"""Trustee-side Ed25519 signing and standalone verification (OpenSSL 3)."""
import argparse
import base64
from contextlib import nullcontext
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

from .store import dump

PROTOCOL = 'strategy-arena/v2'
MAX_PAYLOAD = 8192
SPKI_PREFIX = bytes.fromhex('302a300506032b6570032100')
HEX64 = re.compile(r'[a-f0-9]{64}')

def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')

def decode(value, max_bytes):
    if not isinstance(value, str) or len(value) > (max_bytes*4+2)//3 or not re.fullmatch(r'[A-Za-z0-9_-]+',value):
        raise ValueError('invalid base64url')
    raw=base64.urlsafe_b64decode(value+'='*(-len(value)%4))
    if encode(raw)!=value or len(raw)>max_bytes:
        raise ValueError('invalid base64url')
    return raw

def openssl(args, timeout=8):
    """Never echo OpenSSL stderr or paths in public responses."""
    try:
        return subprocess.run(['openssl',*args],stdin=subprocess.DEVNULL,capture_output=True,
                              timeout=timeout,check=True).stdout
    except (OSError,subprocess.SubprocessError):
        raise ValueError('OpenSSL Ed25519 operation failed') from None

def public_bytes(private_file):
    st=Path(private_file).stat()
    if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077:
        raise ValueError('signing key must be a regular file with no group or other permissions')
    der=openssl(['pkey','-in',str(private_file),'-passin','pass:','-pubout','-outform','DER'])
    if len(der)!=44 or not der.startswith(SPKI_PREFIX):
        raise ValueError('expected an Ed25519 key')
    return der

def public_document(public_der):
    return {'algorithm':'Ed25519','key_id':hashlib.sha256(public_der).hexdigest(),'spki':encode(public_der)}

def flags(field, options):
    if field not in options:
        raise ValueError('invalid signed rule')
    return field

def build_publication(publication, manifest):
    """Allowlist public fields; never serialize the original private manifest."""
    cfg=manifest['config']
    baselines=dict(cfg['baselines'])
    groups=publication['groups']
    player_count=groups+len(baselines)
    rounds=publication['rounds']
    seeds=publication['seeds']
    games=rounds*(player_count-1)*(len(seeds) if publication['aggregation']=='sum' else 1)
    rev=manifest['revision']
    sandbox_digest=rev.get('sandbox_image') or ''
    sandbox_digest=sandbox_digest.rsplit('sha256:',1)[-1]
    if not HEX64.fullmatch(sandbox_digest):
        sandbox_digest=None
    payload={k:publication[k] for k in ('day','status','groups','rounds','seed_count','aggregation','seeds')}
    ref=manifest.get('reference')
    payload['rows']=[
        {k:r[k] for k in ('group','score','rank') + tuple(f for f in ('ref_score','ref_opp_score') if f in r)}
        for r in publication['rows']
    ]
    names=manifest.get('team_names',{})
    for row in payload['rows']:
        name=names.get(str(row['group']))
        if name is not None:
            row['name']=name
    payload['protocol']=PROTOCOL
    rules_version=rev.get('rules_version','arena-rules-1')
    if ref and rules_version in ('arena-rules-1','arena-rules-2'):
        rules_version='arena-rules-3'
    payload['manifest']={
        'rules_version': rules_version,
        'evaluator_sha256':rev['code'],
        'sandbox_sha256':sandbox_digest,
        'execution_mode':rev['mode'],
        'baselines':baselines,
        'games_per_group':games,
        'total_matches':rounds*len(seeds)*player_count*(player_count-1)//2,
        'schedule':flags(cfg['schedule'],('sorted','shuffle')),
        'history':flags(cfg['history'],('round','immediate')),
        'sampling':flags(cfg['sampling'],('match','call')),
        # Decimal is transported as text to preserve Python's full configured precision.
        'mask_probability':repr(cfg['mask']),
        'timeout_ms':manifest['timeout_ms'],
        'error_limit':manifest['error_limit'],
    }
    if ref:
        ref_meta={
            'name':ref['name'],
            'sha256':ref['sha256'],
            'games_per_group':rounds*len(seeds),
        }
        if payload['rows'] and 'ref_opp_score' in payload['rows'][0]:
            ref_meta['total_score']=sum(r['ref_opp_score'] for r in payload['rows'])
        payload['manifest']['reference']=ref_meta
    return payload

def sign(payload, key_file):
    der=public_bytes(key_file)
    data=dump(payload).encode('utf-8')
    if not 0<len(data)<=MAX_PAYLOAD:
        raise ValueError('signed data too large')
    with tempfile.TemporaryDirectory(prefix='arena-sign-') as temp:
        p=Path(temp)/'payload'
        p.write_bytes(data)
        sig=openssl(['pkeyutl','-sign','-rawin','-inkey',str(key_file),'-passin','pass:','-in',str(p)])
    if len(sig)!=64:
        raise ValueError('invalid Ed25519 signature length')
    return {'algorithm':'Ed25519','key_id':hashlib.sha256(der).hexdigest(),
            'payload':encode(data),'signature':encode(sig)}

def seal_publication(publication, manifest):
    if publication['status']!='published':
        return publication
    key_file=os.environ.get('ARENA_SIGNING_KEY')
    if not key_file:
        raise ValueError('ARENA_SIGNING_KEY required to publish standings')
    return sign(build_publication(publication,manifest), key_file)

def verify(proof, public_key, expected_day=None):
    if not isinstance(proof,dict) or set(proof)!={'algorithm','key_id','payload','signature'} or proof['algorithm']!='Ed25519':
        raise ValueError('invalid proof envelope')
    if not isinstance(public_key,dict) or set(public_key)!={'algorithm','key_id','spki'} or public_key['algorithm']!='Ed25519':
        raise ValueError('invalid trusted public key document')
    pub=decode(public_key['spki'],44)
    key_id=hashlib.sha256(pub).hexdigest()
    if len(pub)!=44 or not pub.startswith(SPKI_PREFIX) or key_id!=public_key['key_id'] or key_id!=proof['key_id']:
        raise ValueError('signature is not from the pinned public key')
    data=decode(proof['payload'],MAX_PAYLOAD)
    signature=decode(proof['signature'],64)
    if len(signature)!=64:
        raise ValueError('invalid Ed25519 signature length')
    with tempfile.TemporaryDirectory(prefix='arena-verify-') as temp:
        p=Path(temp)
        (p/'key').write_bytes(pub)
        (p/'data').write_bytes(data)
        (p/'sig').write_bytes(signature)
        openssl(['pkeyutl','-verify','-pubin','-keyform','DER','-inkey',str(p/'key'),
                 '-rawin','-in',str(p/'data'),'-sigfile',str(p/'sig')])
    payload=json.loads(data)
    if dump(payload).encode('utf-8')!=data:
        raise ValueError('noncanonical signed payload')
    if (not isinstance(payload,dict) or payload.get('protocol')!=PROTOCOL
            or payload.get('status')!='published' or not isinstance(payload.get('manifest'),dict)):
        raise ValueError('unexpected signed publication format')
    day=payload.get('day')
    if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day or (expected_day is not None and day!=expected_day):
        raise ValueError('signed day mismatch')
    return payload

def read_json(path, limit=32768):
    with (Path(path).open('rb') if path!='-' else nullcontext(sys.stdin.buffer)) as f:
        data=f.read(limit+1)
    if len(data)>limit:
        raise ValueError('document too large')
    return json.loads(data)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    export=sub.add_parser('public-key',help='export only Ed25519 public information')
    export.add_argument('private_key')
    check=sub.add_parser('verify',help='check using the trustee public key obtained independently of the leaderboard')
    check.add_argument('--key',required=True,help='trusted public key JSON file')
    check.add_argument('--day',help='expected YYYY-MM-DD, recommended when checking a specific day')
    check.add_argument('proof',help='proof JSON file, or - for stdin')
    o=p.parse_args()
    try:
        result=public_document(public_bytes(o.private_key)) if o.command=='public-key' else verify(
            read_json(o.proof),read_json(o.key,1024),o.day)
    except (ValueError,OSError) as exc:
        p.exit(1,'verification/export failed: '+str(exc)+'\n')
    print(json.dumps(result,indent=2,ensure_ascii=False))

if __name__=='__main__':
    main()

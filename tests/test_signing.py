import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from arena.engine import config_of
from arena.signing import PROTOCOL, build_publication, decode, encode, public_bytes, public_document, seal_publication, sign, verify

class SignatureTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.key=self.generate('key')
        self.pub=public_document(public_bytes(self.key))
        self.pub_file=self.base/'public.json'
        self.pub_file.write_text(json.dumps(self.pub))
        self.p=dict(day='2026-12-01',status='published',groups=2,rounds=8,seed_count=5,aggregation='sum',
                    rows=[dict(group=1,score=10,rank=1),dict(group=2,score=-3,rank=2)],seeds=[1,2,3,4,5])
        self.m=dict(config=config_of({'baselines':{'tft':2}}),revision=dict(code='a'*64,mode='runsc',
                    sandbox_image='private.registry/internal/strategy@sha256:'+'b'*64,rules_version='arena-rules-2'),
                    players={'1':{'code':'private','sha256':'private-hash'}},timeout_ms=500,error_limit=3)
        self.payload=build_publication(self.p,self.m)
    def generate(self,name):
        key=self.base/name
        subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',str(key)],check=True)
        key.chmod(0o600)
        return key
    def test_allowlist_and_exact_denominator(self):
        p=self.payload
        self.assertEqual(p['manifest']['games_per_group'],80)
        self.assertEqual(p['manifest']['total_matches'],120)
        best=build_publication(self.p|dict(aggregation='best'),self.m)
        self.assertEqual(best['manifest']['games_per_group'],16)
        self.assertEqual(p['manifest']['baselines'],{'tft':2})
        self.assertNotIn('private',json.dumps(p))
        self.assertEqual(p['manifest']['sandbox_sha256'],'b'*64)
        self.assertEqual(p['protocol'],PROTOCOL)
    def test_sign_verify_and_exact_retry_reproduction(self):
        proof=sign(self.payload,self.key)
        self.assertEqual(proof,sign(self.payload,self.key))
        self.assertEqual(verify(proof,self.pub,'2026-12-01'),self.payload)
        for altered in [proof|{'key_id':'a'*64},proof|{'signature':encode(bytes(64))},
                        proof|{'payload':encode(decode(proof['payload'],8192)+b' ')},proof|{'extra':None}]:
            with self.assertRaises(ValueError): verify(altered,self.pub)
        with self.assertRaises(ValueError): verify(proof,self.pub,'2026-12-02')
        with self.assertRaises(ValueError): verify(proof,public_document(public_bytes(self.generate('other'))))
    def test_no_key_no_final_result(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(ValueError,'ARENA_SIGNING_KEY'): seal_publication(self.p,self.m)
            self.assertEqual(seal_publication({'status':'running'},self.m),{'status':'running'})
        self.key.chmod(0o640)
        with self.assertRaises(ValueError): sign(self.payload,self.key)
    def test_independent_cli(self):
        proof=sign(self.payload,self.key)
        args=[sys.executable,'-m','arena.signing','verify','--key',str(self.pub_file),'--day','2026-12-01','-']
        r=subprocess.run(args,input=json.dumps(proof),capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout),self.payload)
        r=subprocess.run(args,input=json.dumps(proof|{'signature':encode(bytes(64))}),capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(r.stdout,'')

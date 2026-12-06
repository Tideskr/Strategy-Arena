from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK, encode
from jwt.algorithms import RSAAlgorithm

from arena.admin import AdminAccess
from arena.api import Server
from arena.engine import DEFAULT, config_of
from arena.sandbox import EXAMPLES
from arena.store import Store, cutoff


class AdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = PyJWK.from_json(RSAAlgorithm.to_jwk(cls.key.public_key()), algorithm='RS256')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'private.sqlite3')
        self.issuer = 'https://example.cloudflareaccess.com'
        self.audience = 'arena-admin-app'
        self.email = 'trustee@example.org'
        self.origin = 'https://arena.example.org'
        self.user = 'arena-admin'
        self.admin = AdminAccess(self.issuer, self.audience, self.email, self.origin+'/', self.user)
        key = patch.object(self.admin.keys, 'get_signing_key_from_jwt', return_value=self.jwk)
        key.start()
        self.addCleanup(key.stop)
        address = ('127.0.0.1', 0)
        self.server = Server(address, self.store, True, self.admin)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01})
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def token(self, **change):
        at = int(time.time())
        claims = {'iss': self.issuer, 'aud': [self.audience], 'email': self.email, 'iat': at, 'exp': at + 300}
        return encode(claims | change, self.key, algorithm='RS256', headers={'kid': 'arena-tests'})

    def request(self, path, body=None, **headers):
        if body is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body).encode()
        url = 'http://127.0.0.1:' + str(self.server.server_port) + path
        request = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as response:
            with response:
                return response.code, response.read()

    def test_workspace_requires_either_verified_access_or_password_gateway(self):
        landing = self.request('/admin')[1]
        self.assertIn('选择登录方式'.encode(), landing)
        self.assertIn(b'href="/admin/console.css"', landing)
        self.assertEqual(self.request('/admin/console.css')[0], 200)
        self.assertEqual(self.request('/admin/favicon.svg')[0], 200)
        overview = '/admin/workspace/api/overview'
        self.assertEqual(self.request(overview)[0], 401)
        self.assertEqual(self.request(overview, **{'X-Arena-Admin-User': 'wrong'})[0], 401)
        self.assertEqual(self.request(overview, Authorization='Bearer ' + self.token())[0], 401)
        for token in (
            self.token(aud=['other-app']), self.token(email='another@example.org'),
            self.token(iss='https://other.cloudflareaccess.com'), self.token(exp=1),
            self.token() + 'invalid',
        ):
            self.assertEqual(self.request(overview, **{'Cf-Access-Jwt-Assertion': token})[0], 401)
        self.assertEqual(self.request(overview, **{'Cf-Access-Jwt-Assertion': self.token()})[0], 200)
        self.assertEqual(self.request(overview, **{'X-Arena-Admin-User': self.user})[0], 200)

    def test_reissue_can_immediately_revoke_a_paused_teams_token(self):
        token = self.store.enroll(self.store.invite(17))['token']
        self.store.member(17, False)
        payload = {'group':17, 'reissue':True, 'revoke':True}
        headers = {'Origin':self.origin, 'X-Arena-Admin-User':self.user}
        status, body = self.request('/admin/workspace/api/invite',payload,**headers)
        self.assertEqual(status,201)
        self.assertEqual(self.request('/api/me',Authorization='Bearer '+token)[0],401)
        new_token = self.store.enroll(json.loads(body)['invite'])['token']
        with self.assertRaises(PermissionError):
            self.store.submit(17, EXAMPLES['allc'], token=token)
        self.assertFalse(self.store.console(17,token=new_token)['active'])
        self.assertEqual(self.store.admin_overview()['audit'][0]['action'],'revoke')

    def test_invite_requires_same_origin_and_audits_issue_and_reissue(self):
        url = '/admin/workspace/api/invite'
        access = {'Cf-Access-Jwt-Assertion': self.token()}
        payload = {'group': 101, 'reissue': False}
        self.assertEqual(self.request(url, payload, **access)[0], 403)
        status, body = self.request(url, payload, Origin=self.origin, **access)
        self.assertEqual(status, 201)
        invite = json.loads(body)['invite']
        self.assertEqual(self.request(url, payload, Origin=self.origin, **access)[0], 409)
        status, body = self.request(url, {**payload, 'reissue': True}, Origin=self.origin,
                                    **{'X-Arena-Admin-User': self.user})
        self.assertEqual(status, 201)
        replacement = json.loads(body)['invite']
        with self.assertRaises(PermissionError):
            self.store.enroll(invite)
        self.assertEqual(self.store.enroll(replacement)['group'], 101)
        with self.assertRaises(PermissionError):
            self.store.enroll(replacement)
        status, body = self.request('/admin/workspace/api/overview', **access)
        self.assertEqual(status, 200)
        self.assertNotIn(replacement.encode(), body)
        overview = json.loads(body)
        self.assertEqual([(row['actor'], row['action']) for row in overview['audit']],
                         [(self.user, 'reissue'), (self.email, 'issue')])
        self.assertEqual(overview['teams'][0]['activated'], 1)
        self.assertEqual(overview['teams'][0]['pending_invite'], 0)

    def test_overview_reads_frozen_rules_and_next_configuration(self):
        day = '2026-11-21'
        boundary = cutoff(day)
        tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        self.store.enroll(self.store.invite(101), at=boundary - 2)
        with patch('arena.store.now', return_value=boundary - 1):
            self.store.rename(101, '晨星')
            self.store.submit(101, EXAMPLES['allc'])
        self.store.freeze(day, DEFAULT, {}, boundary)
        with patch('arena.store.now', return_value=boundary + 1):
            self.store.set_config(config_of({'rounds': 4, 'seed_count': 1, 'fixed_seeds': [123]}))
            view = self.store.admin_overview()
        self.assertEqual(view['next_day'], tomorrow)
        self.assertEqual(view['rules']['rounds'], 8)
        self.assertEqual(view['next_rules']['rounds'], 4)
        self.assertIs(view['next_rules']['fixed_seeds'], True)
        self.assertEqual(view['runs'][0]['finished'], 0)
        self.assertEqual(view['runs'][0]['seed_count'], 5)
        self.assertEqual(view['teams'][0]['name'], '晨星')

    def test_batch_new_invites_are_atomic_and_reserve_capacity(self):
        path = '/admin/workspace/api/invite-batch'
        headers = {'X-Arena-Admin-User': self.user, 'Origin': self.origin}
        original = self.store.invite(102)
        self.assertEqual(self.request(path, {'first': 101, 'count': 3})[0], 401)
        self.assertEqual(self.request(path, {'first': 101, 'count': 3}, **headers)[0], 409)
        self.assertEqual([row['team'] for row in self.store.admin_overview()['teams']], [102])
        self.assertEqual(self.store.admin_overview()['audit'], [])
        self.assertEqual(self.request(path, {'first': 9999, 'count': 2}, **headers)[0], 400)
        status, body = self.request(path, {'first': 1, 'count': 46}, **headers)
        self.assertEqual(status, 201)
        invites = json.loads(body)['invites']
        self.assertEqual([item['group'] for item in invites], list(range(1, 47)))
        self.assertEqual(len({item['invite'] for item in invites}), 46)
        self.assertEqual(self.store.admin_overview()['remaining'], 0)
        self.assertEqual(self.request(path, {'first': 101, 'count': 1}, **headers)[0], 409)
        self.assertEqual(self.store.enroll(original)['group'], 102)
        status, body = self.request('/admin/workspace/api/invite', {'group': 102, 'reissue': True}, **headers)
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body)['group'], 102)
        with self.store.tx() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM admin_invites WHERE action='issue'").fetchone()[0], 46)

    def test_paused_team_keeps_its_seat_until_its_credentials_are_released(self):
        for team in (9901, 9902):
            self.store.enroll(self.store.invite(team))
            self.store.member(team, False)
        self.assertEqual(self.store.admin_overview()['remaining'], 45)
        with self.store.tx(write=True) as db:
            db.execute('UPDATE teams SET token=NULL WHERE id=9901')
        overview = self.store.admin_overview()
        self.assertEqual(overview['remaining'], 46)
        self.assertEqual([row['team'] for row in overview['teams']], [9902])
        self.assertEqual(len(self.store.invite_batch(1, 46, actor=self.user)), 46)
        self.assertEqual(self.store.admin_overview()['remaining'], 0)

    def test_query_string_content_type_zero_error_visibility_and_per_ip_limits(self):
        # Query string on console root must serve HTML (not 404).
        status, body = self.request('/?from=wechat&share=1')
        self.assertEqual(status, 200)
        self.assertIn(b'<!doctype html>', body.lower())

        # Mixed-case Content-Type with charset must be accepted.
        day = '2026-11-25'
        boundary = cutoff(day)
        invite = self.store.invite(55)
        with patch('arena.store.now', return_value=boundary - 2):
            req = urllib.request.Request(
                'http://127.0.0.1:' + str(self.server.server_port) + '/api/enroll',
                data=json.dumps({'invite': invite}).encode(),
                headers={'Content-Type': 'Application/JSON; charset=utf-8', 'X-Real-IP': '198.51.100.10'},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 201)
                enrolled = json.loads(resp.read())
        self.assertEqual(enrolled['group'], 55)

        # Team without any submitted version has version_seq=None (not 0).
        team_row = next(t for t in self.store.admin_overview()['teams'] if t['team'] == 55)
        self.assertIsNone(team_row['version'])
        self.assertIsNone(team_row['version_seq'])

        # Zero-error participating teams see {} only after public acceptance and the release time.
        with patch('arena.store.now', return_value=boundary - 1):
            self.store.submit(55, EXAMPLES['allc'])
            self.store.enroll(self.store.invite(56))
            self.store.submit(56, EXAMPLES['alld'])
        self.store.freeze(day, config_of({'rounds': 1, 'seed_count': 1, 'fixed_seeds': [1]}), {}, boundary)
        with self.store.tx(True) as db:
            db.execute("UPDATE runs SET status='ready', result=? WHERE day=?",
                       (json.dumps({'rows': [], 'errors': {'55': {}, '56': {}}, 'ref_errors': {'20000': {'timeout': 2}}}), day))
        with patch('arena.store.now', return_value=cutoff(day, 7)):
            self.assertIsNone(self.store.console(55)['errors'])
        with patch('arena.store.now', return_value=cutoff(day, 8)):
            self.assertIsNone(self.store.console(55)['errors'])
            with self.store.tx(True) as db:
                db.execute('UPDATE runs SET published=1 WHERE day=?', (day,))
            self.assertEqual(self.store.console(55)['errors'], {})
            self.assertEqual(self.store.admin_overview()['runs'][0]['ref_error_count'], 2)

        # Exhausting per-IP enroll limit on one client IP does not block another IP.
        for _ in range(15):
            code, _ = self.request('/api/enroll', {'invite': 'invalid'}, **{'X-Real-IP': '198.51.100.1'})
            self.assertEqual(code, 401)
        self.assertEqual(self.request('/api/enroll', {'invite': 'invalid'}, **{'X-Real-IP': '198.51.100.1'})[0], 429)
        self.assertEqual(self.request('/api/enroll', {'invite': 'invalid'}, **{'X-Real-IP': '198.51.100.2'})[0], 401)

        # Estimate endpoint: 409 before 08:00, 202 after 08:00, 409 on duplicate request same day.
        tok55 = {'Authorization': 'Bearer ' + enrolled['token'], 'X-Real-IP': '198.51.100.20'}
        estimate_request = {'version': self.store.console(55)['current']}
        with self.store.tx(True) as db:
            db.execute("UPDATE runs SET result=? WHERE day=?",
                       (json.dumps({'rows': [{'group': 55, 'score': 10, 'rank': 1}, {'group': 56, 'score': 5, 'rank': 2}],
                                    'errors': {'55': {}, '56': {}}}), day))
        with patch('arena.store.now', return_value=cutoff(day, 7)):
            self.assertEqual(self.request('/api/estimate', estimate_request, **tok55)[0], 409)
        with patch('arena.store.now', return_value=cutoff(day, 9)):
            code, raw = self.request('/api/estimate', estimate_request, **tok55)
            self.assertEqual(code, 202)
            est = json.loads(raw)
            self.assertEqual(est['record']['status'], 'queued')
            self.assertEqual(est['record']['mode'], 'exact')
            self.assertEqual(self.request('/api/estimate', estimate_request, **tok55)[0], 409)
            code, me_raw = self.request('/api/me', **tok55)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(me_raw)['estimate']['record']['status'], 'queued')

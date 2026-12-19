"""A12 backend auth/tenancy/session hardening audit tests.

End-to-end HTTP and storage proofs for the existing pilot controls:
password hashing, session token hashing/expiry/revocation, cookie flags,
login rate limiting and lockout, tenant isolation on every pilot route,
and non-leaking error responses/logs. Synthetic local data only.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion, pilot_admin, tenant_auth
from corridor_lifeline.mining_server import MiningService, route_for_log

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
PASSWORD_C = 'correct-horse-C1'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
HEX64 = re.compile(r'^[0-9a-f]{64}$')
SESSION_TOKEN = re.compile(r'^[A-Za-z0-9_-]{43}$')


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def visible(payload):
    """Error body without the per-response request id."""
    return {key: value for key, value in payload.items() if key != 'request_id'}


class _PilotHardeningBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    # ---- helpers ----
    def request(self, path, body=None, extra=None, cookie=None, raw=None, method=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method=method or ('POST' if data is not None else 'GET'))
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            return resp.status, json.loads(raw_resp), resp.headers
        return resp.status, raw_resp, resp.headers

    def raw_login(self, email, password):
        return self.request('/api/pilot/login',
                            {'email': email, 'password': password}, cookie='')

    def login_as(self, email, password):
        status, payload, headers = self.raw_login(email, password)
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]
        return headers

    def shared_login(self):
        status, _, headers = self.request('/api/login', {'token': TOKEN}, cookie='')
        self.assertEqual(status, 200)
        return headers['Set-Cookie'].split(';', 1)[0]

    @staticmethod
    def reading_body(site_id='site-a', measured_at=None, fuel_level_l=185000, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or now_iso(),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level_l,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        return body

    @staticmethod
    def csv_text(rows):
        lines = [','.join(fuel_ingestion.TEMPLATE_HEADER)]
        lines.extend(','.join(str(value) for value in row) for row in rows)
        return ('\n'.join(lines) + '\n').encode('utf-8')

    def post_csv(self, raw, content_type='text/csv', extra=None, cookie=None):
        headers = {'Content-Type': content_type} if content_type else {}
        headers.update(extra or {})
        return self.request('/api/pilot/readings/import', raw=raw, extra=headers,
                            cookie=cookie)

    def delete_site(self, site_id, extra=None, cookie=None):
        path = '/api/pilot/sites/' + quote(site_id, safe='') + '/readings'
        return self.request(path, body={'confirm': site_id}, extra=extra,
                            cookie=cookie, method='DELETE')


class PilotCookieAndSessionTests(_PilotHardeningBase):
    def test_login_cookie_flags_secure_variant_and_no_secret_in_body(self):
        status, payload, headers = self.raw_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        set_cookie = headers['Set-Cookie']
        self.assertTrue(set_cookie.startswith('atlasiq_pilot_session='))
        token = set_cookie.split(';', 1)[0].split('=', 1)[1]
        self.assertRegex(token, SESSION_TOKEN)
        flags = [part.strip() for part in set_cookie.split(';')[1:]]
        for expected in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=43200'):
            self.assertIn(expected, flags)
        self.assertNotIn('Secure', flags)
        self.assertFalse(any(flag.lower().startswith('domain=') for flag in flags))
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(set(payload['principal']),
                         {'user_id', 'tenant_id', 'email', 'role'})
        blob = json.dumps(payload)
        self.assertNotIn(token, blob)
        self.assertNotIn(PASSWORD_A, blob)
        self.assertNotIn('pbkdf2', blob)

        # Missing, invalid, and shared-session cookies have identical 401 shape.
        shared = self.shared_login()
        errors = []
        for cookie in ('', 'atlasiq_pilot_session=bogus', shared):
            status, body, response_headers = self.request('/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 401)
            self.assertEqual(set(body), {'error', 'request_id'})
            self.assertNotIn('Set-Cookie', response_headers)
            errors.append(body['error'])
        self.assertEqual(len(set(errors)), 1)

        # HTTPS public origin adds Secure to both login and logout clearing cookies.
        self.service.public_origin = 'https://pilot.example.test'
        https = {'Host': 'pilot.example.test', 'Origin': 'https://pilot.example.test'}
        status, _, headers = self.request(
            '/api/pilot/login', {'email': 'a@example.com', 'password': PASSWORD_A},
            cookie='', extra=https)
        self.assertEqual(status, 200)
        secure_cookie = headers['Set-Cookie']
        secure_flags = [part.strip() for part in secure_cookie.split(';')[1:]]
        for expected in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=43200', 'Secure'):
            self.assertIn(expected, secure_flags)
        self.assertFalse(any(flag.lower().startswith('domain=') for flag in secure_flags))
        cookie = secure_cookie.split(';', 1)[0]
        status, _, headers = self.request('/api/pilot/logout', {}, cookie=cookie, extra=https)
        self.assertEqual(status, 200)
        clear = headers['Set-Cookie']
        self.assertTrue(clear.startswith('atlasiq_pilot_session=;'))
        clear_flags = [part.strip() for part in clear.split(';')[1:]]
        for expected in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=0', 'Secure'):
            self.assertIn(expected, clear_flags)
        self.assertFalse(any(flag.lower().startswith('domain=') for flag in clear_flags))
        self.assertEqual(self.request('/api/pilot/session', cookie=cookie, extra=https)[0], 401)

    def test_password_hashes_session_hashes_and_private_db_permissions(self):
        self.assertEqual(tenant_auth._DEFAULT_ITERATIONS, 600_000)
        tenant_c = self.service.auth.create_tenant('Operator C')
        self.service.auth.create_user(tenant_c, 'c@example.com', PASSWORD_A, 'member')
        rows = self.service.auth._db.execute(
            'SELECT email, password_hash FROM users ORDER BY email').fetchall()
        hashes = {}
        for row in rows:
            stored = row['password_hash']
            self.assertNotIn(PASSWORD_A, stored)
            parts = stored.split('$')
            self.assertEqual(len(parts), 4, row['email'])
            scheme, iterations, salt, digest = parts
            self.assertEqual(scheme, 'pbkdf2_sha256')
            self.assertEqual(iterations, '1000')
            self.assertRegex(salt, HEX32)
            self.assertRegex(digest, HEX64)
            hashes[row['email']] = (salt, digest)
        # Same password for two accounts gets distinct salts and digests.
        self.assertNotEqual(hashes['a@example.com'][0], hashes['c@example.com'][0])
        self.assertNotEqual(hashes['a@example.com'][1], hashes['c@example.com'][1])

        status, _, headers = self.raw_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        token = headers['Set-Cookie'].split(';', 1)[0].split('=', 1)[1]
        session_row = self.service.auth._db.execute(
            'SELECT token_hash, expires_at, revoked FROM sessions').fetchone()
        self.assertEqual(session_row['token_hash'],
                         hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(session_row['revoked'], 0)
        self.assertAlmostEqual(session_row['expires_at'] - time.time(), 43200, delta=5)
        raw_auth = Path(self.tmp.name, 'auth.sqlite3').read_bytes()
        self.assertNotIn(token.encode(), raw_auth)
        self.assertNotIn(PASSWORD_A.encode(), raw_auth)
        audit_blob = json.dumps(self.service.auth.audit_for_tenant(self.tenant_a))
        for secret in (token, PASSWORD_A, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, audit_blob)

        # Both private pilot databases are owner-only even under a permissive umask.
        old_umask = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as directory:
                other = MiningService(directory, TOKEN, auth_iterations=1000)
                try:
                    for name in ('auth.sqlite3', 'pilot.sqlite3'):
                        mode = stat.S_IMODE(os.stat(Path(directory) / name).st_mode)
                        self.assertEqual(mode, 0o600, (name, oct(mode)))
                finally:
                    other.close()
        finally:
            os.umask(old_umask)

    def test_session_expiry_exact_boundary_rejects_every_pilot_route(self):
        self.login_as('a@example.com', PASSWORD_A)
        status, created, _ = self.request(
            '/api/pilot/readings', self.reading_body(site_id='site-a'))
        self.assertEqual(status, 201)
        reading_id = created['reading']['id']
        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now',
                          return_value=original_now() + 43199):
            self.assertEqual(self.request('/api/pilot/session')[0], 200)
        csv_body = self.csv_text([
            ['site-a', '2026-12-18T06:00:00+08:00', 500000, 185000, 4200, 50000, '', '', '']])
        with patch.object(self.service.auth, '_now',
                          return_value=original_now() + 43200):
            for path in ('/api/pilot/session', '/api/pilot/sites',
                         '/api/pilot/readings', f'/api/pilot/readings/{reading_id}',
                         '/api/pilot/sites/site-a/runway',
                         '/api/pilot/sites/site-a/export.csv',
                         '/api/pilot/export.csv', '/api/pilot/audit'):
                status, payload, headers = self.request(path)
                self.assertEqual(status, 401, path)
                self.assertEqual(set(payload), {'error', 'request_id'}, path)
                self.assertNotIn('Set-Cookie', headers, path)
            for status, payload, headers in (
                    self.request('/api/pilot/readings',
                                 self.reading_body(site_id='site-expired')),
                    self.post_csv(csv_body),
                    self.delete_site('site-a')):
                self.assertEqual(status, 401)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
            # Expired pilot identity never downgrades into the shared demo.
            self.assertEqual(self.request('/api/mining/demo')[0], 401)
        # Expiry did not mutate stored data.
        self.login_as('a@example.com', PASSWORD_A)
        items = self.request('/api/pilot/readings')[1]
        self.assertEqual([item['id'] for item in items['items']], [reading_id])

    def test_logout_revokes_only_current_session_and_blocks_old_token_everywhere(self):
        status, _, first_headers = self.raw_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        first_cookie = first_headers['Set-Cookie'].split(';', 1)[0]
        status, _, second_headers = self.raw_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        second_cookie = second_headers['Set-Cookie'].split(';', 1)[0]
        self.assertNotEqual(first_cookie, second_cookie)
        first_token = first_cookie.split('=', 1)[1]
        second_token = second_cookie.split('=', 1)[1]
        status, created, _ = self.request(
            '/api/pilot/readings', self.reading_body(site_id='site-a'),
            cookie=first_cookie)
        self.assertEqual(status, 201)
        reading_id = created['reading']['id']

        status, payload, headers = self.request(
            '/api/pilot/logout', {}, cookie=first_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        def revoked(token):
            row = self.service.auth._db.execute(
                'SELECT revoked FROM sessions WHERE token_hash=?',
                (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            return row['revoked']
        self.assertEqual(revoked(first_token), 1)
        self.assertEqual(revoked(second_token), 0)

        for path in ('/api/pilot/session', '/api/pilot/sites', '/api/pilot/readings',
                     f'/api/pilot/readings/{reading_id}',
                     '/api/pilot/sites/site-a/runway',
                     '/api/pilot/sites/site-a/export.csv',
                     '/api/pilot/export.csv', '/api/pilot/audit'):
            self.assertEqual(self.request(path, cookie=first_cookie)[0], 401, path)
        self.assertEqual(self.request('/api/pilot/readings',
                                      self.reading_body(site_id='revoked-write'),
                                      cookie=first_cookie)[0], 401)
        self.assertEqual(self.post_csv(
            self.csv_text([['revoked-site', '2026-12-18T06:00:00+08:00',
                            500000, 185000, 4200, 50000, '', '', '']]),
            cookie=first_cookie)[0], 401)
        self.assertEqual(self.delete_site('site-a', cookie=first_cookie)[0], 401)

        # The second independent session remains valid and can read/write.
        self.assertEqual(self.request('/api/pilot/session', cookie=second_cookie)[0], 200)
        self.assertEqual(self.request('/api/pilot/readings',
                                      cookie=second_cookie)[1]['count'], 1)
        self.assertEqual(self.request('/api/pilot/readings',
                                      self.reading_body(site_id='second-session'),
                                      cookie=second_cookie)[0], 201)
        # Replaying logout with the already-revoked cookie is idempotent and
        # does not create a second revocation audit row.
        self.assertEqual(self.request('/api/pilot/logout', {}, cookie=first_cookie)[0], 200)
        self.assertEqual(self.request('/api/pilot/session', cookie=second_cookie)[0], 200)
        revoked_events = [row for row in self.service.auth.audit_for_tenant(self.tenant_a)
                          if row['event'] == 'session_revoked']
        self.assertEqual(len(revoked_events), 1)


class LoginProtectionTests(_PilotHardeningBase):
    def test_login_rate_limiter_returns_generic_429_and_recovers_after_window(self):
        for index in range(20):
            status, payload, headers = self.raw_login(
                f'nobody{index}@example.com', 'wrong-password-123')
            self.assertEqual(status, 401)
            self.assertEqual(visible(payload), {'error': 'Invalid email or password'})
            self.assertNotIn('Set-Cookie', headers)
        status, payload, headers = self.raw_login('b@example.com', PASSWORD_B)
        self.assertEqual(status, 429)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertIn('Too many sign-in attempts', payload['error'])
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn(PASSWORD_B, json.dumps(payload))
        sessions_b = self.service.auth._db.execute(
            'SELECT COUNT(*) FROM sessions WHERE user_id=?', (self.user_b,)).fetchone()[0]
        self.assertEqual(sessions_b, 0)
        with patch('corridor_lifeline.mining_server.time.monotonic',
                   return_value=time.monotonic() + 61):
            status, payload, headers = self.raw_login('b@example.com', PASSWORD_B)
        self.assertEqual(status, 200)
        self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])

    def test_account_lockout_is_generic_and_isolated_per_tenant(self):
        for _ in range(5):
            status, payload, headers = self.raw_login(
                'a@example.com', 'wrong-password-1')
            self.assertEqual(status, 401)
            self.assertEqual(visible(payload), {'error': 'Invalid email or password'})
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertNotIn('Set-Cookie', headers)
        # Locked account (correct or wrong password) is indistinguishable from
        # a normal failed login and never sets a cookie.
        for password in (PASSWORD_A, 'still-wrong-password'):
            status, payload, headers = self.raw_login('a@example.com', password)
            self.assertEqual(status, 401)
            self.assertEqual(visible(payload), {'error': 'Invalid email or password'})
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertNotIn('Set-Cookie', headers)
            self.assertNotIn('locked', json.dumps(payload).lower())
        # The other tenant's account is unaffected and cannot see A's auth events.
        status, payload, headers = self.raw_login('b@example.com', PASSWORD_B)
        self.assertEqual(status, 200)
        cookie_b = headers['Set-Cookie'].split(';', 1)[0]
        status, audit_b, _ = self.request('/api/pilot/audit', cookie=cookie_b)
        self.assertEqual(status, 200)
        blob_b = json.dumps(audit_b)
        for secret in (self.tenant_a, self.user_a, 'a@example.com', 'login_locked'):
            self.assertNotIn(secret, blob_b)
        for entry in audit_b['auth_entries']:
            self.assertEqual(entry['tenant_id'], self.tenant_b)
        a_events = [row['event'] for row in self.service.auth.audit_for_tenant(self.tenant_a)]
        self.assertIn('login_locked', a_events)
        # After the 15-minute lock window the real password works again.
        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now', return_value=original_now() + 901):
            status, _, headers = self.raw_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])


class TenantIsolationTests(_PilotHardeningBase):
    def test_every_pilot_route_denies_cross_tenant_reads_writes_and_audit(self):
        self.login_as('b@example.com', PASSWORD_B)
        status, b_shared, _ = self.request(
            '/api/pilot/readings',
            self.reading_body(site_id='site-shared', fuel_level_l=222000))
        self.assertEqual(status, 201)
        status, b_only, _ = self.request(
            '/api/pilot/readings',
            self.reading_body(site_id='site-b-only', fuel_level_l=211000))
        self.assertEqual(status, 201)
        b_shared_id = b_shared['reading']['id']
        b_only_id = b_only['reading']['id']
        b_cookie = self.cookie
        b_sites_before = self.request('/api/pilot/sites', cookie=b_cookie)[1]
        b_export_before = self.request('/api/pilot/export.csv', cookie=b_cookie)[1]
        b_audit_before = self.request('/api/pilot/audit', cookie=b_cookie)[1]

        self.login_as('a@example.com', PASSWORD_A)
        status, a_shared, _ = self.request(
            '/api/pilot/readings',
            self.reading_body(site_id='site-shared', fuel_level_l=150000,
                              tenant_id=self.tenant_b, actor='b@example.com'))
        self.assertEqual(status, 201)
        self.assertEqual(a_shared['reading']['tenant_id'], self.tenant_a)
        self.assertEqual(a_shared['reading']['actor'], 'a@example.com')
        status, a_only, _ = self.request(
            '/api/pilot/readings',
            self.reading_body(site_id='site-a-only', fuel_level_l=140000))
        self.assertEqual(status, 201)
        a_ids = {a_shared['reading']['id'], a_only['reading']['id']}

        session = self.request('/api/pilot/session')[1]['principal']
        self.assertEqual((session['tenant_id'], session['email']),
                         (self.tenant_a, 'a@example.com'))
        sites = self.request('/api/pilot/sites')[1]
        self.assertEqual([item['site_id'] for item in sites['items']],
                         ['site-a-only', 'site-shared'])
        readings = self.request('/api/pilot/readings')[1]
        self.assertEqual({item['id'] for item in readings['items']}, a_ids)
        filtered_own = self.request('/api/pilot/readings?site_id=site-shared')[1]
        self.assertEqual([item['id'] for item in filtered_own['items']],
                         [a_shared['reading']['id']])
        filtered_foreign = self.request('/api/pilot/readings?site_id=site-b-only')[1]
        self.assertEqual(filtered_foreign, {'items': [], 'count': 0})
        tampered_query = self.request(
            f'/api/pilot/readings?tenant_id={self.tenant_b}')[1]
        self.assertEqual({item['id'] for item in tampered_query['items']}, a_ids)

        # Foreign and missing reading ids are indistinguishable and leak nothing.
        foreign = self.request(f'/api/pilot/readings/{b_only_id}')
        missing = self.request('/api/pilot/readings/rd_' + '0' * 24)
        self.assertEqual(foreign[0], 404)
        self.assertEqual(missing[0], 404)
        self.assertEqual(visible(foreign[1]), visible(missing[1]))
        self.assertEqual(visible(foreign[1]), {'error': 'Reading not found'})
        for response, target in ((foreign, b_only_id), (missing, 'rd_' + '0' * 24)):
            blob = json.dumps(response[1])
            for secret in (self.tenant_b, 'b@example.com', b_shared_id, 'site-b-only'):
                self.assertNotIn(secret, blob)

        # Runway/export are own-tenant only; shared site id never crosses tenants.
        foreign_runway = self.request('/api/pilot/sites/site-b-only/runway')
        missing_runway = self.request('/api/pilot/sites/site-never-seen/runway')
        self.assertEqual(foreign_runway[0], 404)
        self.assertEqual(missing_runway[0], 404)
        self.assertEqual(visible(foreign_runway[1]), visible(missing_runway[1]))
        runway = self.request('/api/pilot/sites/site-shared/runway')[1]
        self.assertEqual(runway['tenant_id'], self.tenant_a)
        self.assertEqual(runway['reading_id'], a_shared['reading']['id'])
        self.assertEqual(runway['runway']['hours_to_reserve'], 23.81)
        foreign_export = self.request('/api/pilot/sites/site-b-only/export.csv')
        missing_export = self.request('/api/pilot/sites/site-never-seen/export.csv')
        self.assertEqual(foreign_export[0], 404)
        self.assertEqual(missing_export[0], 404)
        self.assertEqual(visible(foreign_export[1]), visible(missing_export[1]))
        shared_csv = self.request('/api/pilot/sites/site-shared/export.csv')[1].decode()
        self.assertIn('site-shared', shared_csv)
        self.assertIn('150000', shared_csv)
        self.assertNotIn('222000', shared_csv)
        self.assertNotIn(b_shared_id, shared_csv)
        all_csv = self.request('/api/pilot/export.csv')[1].decode()
        parsed, errors = fuel_ingestion.parse_csv(all_csv)
        self.assertEqual(errors, [])
        self.assertEqual({row['site_id'] for row in parsed}, {'site-shared', 'site-a-only'})
        self.assertEqual({row['fuel_level_l'] for row in parsed}, {150000.0, 140000.0})
        self.assertNotIn('site-b-only', all_csv)
        self.assertNotIn('211000', all_csv)

        # Audit sees only own tenant rows and generic denial detail.
        audit_a = self.request('/api/pilot/audit')[1]
        audit_blob = json.dumps(audit_a)
        for secret in (self.tenant_b, 'b@example.com', b_shared_id, b_only_id,
                       'site-b-only', '211000', '222000'):
            self.assertNotIn(secret, audit_blob)
        for item in audit_a['items']:
            self.assertEqual(item['tenant_id'], self.tenant_a)
        for entry in audit_a['auth_entries']:
            self.assertEqual(entry['tenant_id'], self.tenant_a)
        denials = [entry for entry in audit_a['auth_entries']
                   if entry['event'] == 'tenant_access_denied']
        self.assertTrue(denials)
        self.assertTrue(all(entry['detail'] == 'tenant_scope_mismatch'
                            for entry in denials))

        # Cross-tenant write attempts only touch A: CSV import into same-named
        # site adds A rows, and delete removes only A rows.
        status, imported, _ = self.post_csv(self.csv_text([
            ['site-shared', '2026-12-18T06:00:00+08:00',
             500000, 160000, 4200, 50000, '', '', '']]))
        self.assertEqual(status, 201)
        self.assertEqual(imported['readings'][0]['tenant_id'], self.tenant_a)
        self.assertEqual(self.request('/api/pilot/sites/site-shared/runway')[1]
                         ['reading_id'], a_shared['reading']['id'])
        foreign_delete = self.delete_site('site-b-only')
        missing_delete = self.delete_site('site-never-seen')
        self.assertEqual(foreign_delete[0], 404)
        self.assertEqual(missing_delete[0], 404)
        self.assertEqual(visible(foreign_delete[1]), visible(missing_delete[1]))
        status, deleted, _ = self.delete_site('site-shared')
        self.assertEqual(status, 200)
        self.assertEqual(deleted['deleted_count'], 2)
        self.assertEqual(self.request('/api/pilot/sites/site-shared/runway')[0], 404)
        remaining_csv = self.request('/api/pilot/export.csv')[1].decode()
        self.assertIn('site-a-only', remaining_csv)
        self.assertNotIn('site-shared', remaining_csv)

        # Tenant B is untouched by all of A's reads, writes, denials and deletes.
        self.assertEqual(self.request('/api/pilot/session', cookie=b_cookie)[0], 200)
        self.assertEqual(self.request('/api/pilot/sites', cookie=b_cookie)[1],
                         b_sites_before)
        b_readings = self.request('/api/pilot/readings', cookie=b_cookie)[1]
        self.assertEqual({item['id'] for item in b_readings['items']},
                         {b_shared_id, b_only_id})
        b_runway = self.request('/api/pilot/sites/site-shared/runway',
                                cookie=b_cookie)[1]
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], b_shared_id)
        self.assertEqual(b_runway['runway']['hours_to_reserve'], 40.95)
        # Audit is compared before the export, because an export appends its own row.
        self.assertEqual(self.request('/api/pilot/audit', cookie=b_cookie)[1],
                         b_audit_before)
        self.assertEqual(self.request('/api/pilot/export.csv', cookie=b_cookie)[1],
                         b_export_before)


class LeakageTests(_PilotHardeningBase):
    def test_error_bodies_and_logs_never_leak_account_or_tenant_secrets(self):
        secret_password = 'super-secret-password-123'
        secret_token = 'super-secret-token-value-0123456789abcdefghijk'
        output = io.StringIO()
        with redirect_stderr(output):
            wrong = self.raw_login('a@example.com', secret_password)
            malformed = self.request(
                '/api/pilot/login', raw=(
                    b'{"email":"a@example.com","password":"'
                    + secret_password.encode() + b'"'),
                extra={'Content-Type': 'application/json'}, cookie='')
            invalid = self.request('/api/pilot/session',
                                   cookie='atlasiq_pilot_session=' + secret_token)
            secret_site_delete = self.request(
                '/api/pilot/sites/SecretSiteName/readings',
                body={'confirm': 'SecretSiteName'}, cookie='', method='DELETE')
        self.assertEqual(wrong[0], 401)
        self.assertEqual(malformed[0], 400)
        self.assertEqual(invalid[0], 401)
        self.assertEqual(secret_site_delete[0], 401)
        for status, payload, headers in (wrong, malformed, invalid, secret_site_delete):
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertEqual(payload['request_id'], headers['X-Request-ID'])
            self.assertNotIn('Set-Cookie', headers)
            blob = json.dumps(payload)
            for secret in (secret_password, secret_token, 'a@example.com', 'pbkdf2',
                           'SecretSiteName'):
                self.assertNotIn(secret, blob)
        raw_log = output.getvalue()
        for secret in (secret_password, secret_token, 'a@example.com', 'pbkdf2',
                       'SecretSiteName'):
            self.assertNotIn(secret, raw_log)
        records = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(records), 4, raw_log)
        for record in records:
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
        self.assertIn('/api/pilot/sites/{site_id}/readings',
                      [record['route'] for record in records])
        self.assertEqual(route_for_log('/api/pilot/readings/import'),
                         '/api/pilot/readings/import')
        self.assertEqual(route_for_log('/api/pilot/sites/SecretSiteName/readings'),
                         '/api/pilot/sites/{site_id}/readings')

    def test_pilot_admin_cli_uses_hidden_prompt_and_never_prints_password(self):
        with tempfile.TemporaryDirectory() as directory:
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                pilot_admin.main(['--data-dir', directory, 'create-tenant',
                                  '--name', 'Operator Z'])
            tenant_id = json.loads(stdout.getvalue().strip())['tenant_id']
            prompts = []
            def hidden(prompt):
                prompts.append(prompt)
                return PASSWORD_C
            stdout = io.StringIO()
            with patch('corridor_lifeline.pilot_admin.getpass.getpass',
                       side_effect=hidden) as getpass_mock:
                with redirect_stdout(stdout):
                    pilot_admin.main([
                        '--data-dir', directory, 'create-user', '--tenant-id', tenant_id,
                        '--email', 'Z@Example.com', '--role', 'admin'])
            self.assertEqual(getpass_mock.call_count, 2)
            self.assertTrue(any('password' in prompt.lower() for prompt in prompts))
            printed = stdout.getvalue()
            self.assertNotIn(PASSWORD_C, printed)
            summary = json.loads(printed.strip())
            self.assertEqual(summary['email'], 'z@example.com')
            self.assertEqual(summary['tenant_id'], tenant_id)
            self.assertEqual(stat.S_IMODE(
                os.stat(Path(directory, 'auth.sqlite3')).st_mode), 0o600)
            raw = Path(directory, 'auth.sqlite3').read_bytes()
            self.assertNotIn(PASSWORD_C.encode(), raw)
            # Mismatched confirmation aborts without creating the user.
            with patch('corridor_lifeline.pilot_admin.getpass.getpass',
                       side_effect=[PASSWORD_C, PASSWORD_B]):
                with redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as caught:
                        pilot_admin.main([
                            '--data-dir', directory, 'create-user',
                            '--tenant-id', tenant_id, '--email', 'second@example.com'])
            self.assertEqual(caught.exception.code, 2)
            store = tenant_auth.TenantAuthStore(str(Path(directory, 'auth.sqlite3')),
                                                iterations=1000)
            try:
                count = store._db.execute(
                    "SELECT COUNT(*) FROM users WHERE email='second@example.com'"
                ).fetchone()[0]
            finally:
                store.close()
            self.assertEqual(count, 0)


if __name__ == '__main__':
    unittest.main()

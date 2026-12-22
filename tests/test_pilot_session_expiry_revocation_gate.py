"""A482 pilot session and token expiry/revocation gate proof.

Audit snapshot before adding this NEW tests-only file (2026-12-23):
- ``tenant_auth.py`` owns the per-user ``sessions`` table (SHA-256 token
  hashes, fixed 12-hour TTL, revoked flag, ``resolve_session``,
  ``revoke_session``, ``reset_password`` and ``disable_user`` session
  revocation, ``confirm_password_reset_code`` session revocation, idempotent
  ``enable_user`` that does not revive revoked sessions).
- ``mining_server.py`` owns the pilot login/logout/session/password-reset
  routes; ``pilot_principal`` returns None for malformed/unknown/expired/
  revoked/disabled sessions and protected routes return the fixed 401 body;
  ``pilot_password_resets.py`` and ``pilot_invites.py`` own short-lived
  hashed reset/invite tokens with expiry, consume/accept and revoke.
- Existing coverage audited read-only (not edited): ``tests/test_pilot_session
  _expiry.py``, ``tests/test_auth_hardening.py``,
  ``tests/test_tenant_auth.py``, ``tests/test_tenant_auth_registration.py``,
  ``tests/test_pilot_invite_reset_routes.py``,
  ``tests/test_pilot_password_resets.py``, ``tests/test_pilot_invites.py``,
  ``tests/test_pilot_cli_session_lifecycle.py``. No backend gap was found in
  the audited session/password-change flow: this file only adds fresh gate
  proof across store + HTTP + token families. All fixtures are synthetic,
  disposable temp SQLite / loopback only; no real people/contact details,
  email sending, provider/network calls, deployment, secrets in code/logs or
  external actions. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline import tenant_auth
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_invites import (
    PilotInviteRegistry,
    TenantInviteNotFoundError,
    TenantInviteTokenError,
)
from corridor_lifeline.pilot_password_resets import (
    PasswordResetNotFoundError,
    PasswordResetTokenError,
    PilotPasswordResetRegistry,
)
from corridor_lifeline.tenant_auth import AuthError, MailSender, TenantAuthStore

SESSION_TTL = tenant_auth._SESSION_TTL
BASE_EPOCH = 1_000_000.0
BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SESSION_COOKIE = 'atlasiq_pilot_session'
TENANT_A = 'ten_a482_alpha'
TENANT_B = 'ten_a482_bravo'
TENANT_C = 'ten_a482_charlie'
TENANT_D = 'ten_a482_delta'
TENANT_E = 'ten_a482_echo'
EMAIL_A1 = 'synthetic.a482.admin.a@example.invalid'
EMAIL_A2 = 'synthetic.a482.member.a@example.invalid'
EMAIL_B1 = 'synthetic.a482.admin.b@example.invalid'
PASSWORD_A1 = 'synthetic-A482-password-alpha-1'
PASSWORD_A2 = 'synthetic-A482-password-alpha-2'
PASSWORD_B1 = 'synthetic-A482-password-bravo-1'
NEW_PASSWORD_A1 = 'synthetic-A482-password-alpha-new-1'
NEW_PASSWORD_A2 = 'synthetic-A482-password-alpha-new-2'
FIXED_401 = 'Sign in with a pilot account to continue.'
FIXED_INVALID_LOGIN = 'Invalid email or password'
FIXED_RESET_TOKEN_ERROR = 'Invalid or expired reset token'
FIXED_INVITE_TOKEN_ERROR = 'Invalid or expired invite'
TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        index = self.counts.get(prefix, 0)
        self.counts[prefix] = index + 1
        return prefix + '%024x' % index


class DeterministicTokens:
    def __init__(self, prefix):
        self.prefix = prefix
        self.index = 0

    def __call__(self):
        value = self.prefix + '%024x' % self.index + '.' + 'A' * 42 + 'B'
        self.index += 1
        return value


class FakeMailSender(MailSender):
    """In-memory synthetic sender for the password-reset-code path only."""

    def __init__(self):
        self.messages = []

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.messages.append({
            'to_email': to_email, 'code': code, 'purpose': purpose,
            'expires_at': expires_at,
        })


class TenantSessionStoreGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a482-session-store-')
        self.addCleanup(self.tmp.cleanup)
        self.clock = [BASE_EPOCH]
        self.path = Path(self.tmp.name) / 'auth.sqlite3'
        self.store = TenantAuthStore(
            str(self.path), iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)
        self.tenant_a = self.store.create_tenant('A482 Synthetic Tenant A')
        self.tenant_b = self.store.create_tenant('A482 Synthetic Tenant B')
        self.a1 = self.store.create_user(
            self.tenant_a, EMAIL_A1, PASSWORD_A1, 'admin')
        self.a2 = self.store.create_user(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, 'member')
        self.b1 = self.store.create_user(
            self.tenant_b, EMAIL_B1, PASSWORD_B1, 'admin')

    def assert_expired_or_revoked(self, token, secrets=()):
        with self.assertRaises(AuthError) as caught:
            self.store.resolve_session(token)
        self.assertEqual(str(caught.exception), 'Session expired or revoked')
        for secret in (token,) + tuple(secrets):
            if secret:
                self.assertNotIn(str(secret), str(caught.exception))

    def test_store_exact_expiry_revocation_malformed_and_tenant_isolation(self):
        self.assertEqual(SESSION_TTL, 12 * 3600)
        start = self.clock[0]
        token_a1, principal_a1 = self.store.authenticate(EMAIL_A1, PASSWORD_A1)
        token_a2, _ = self.store.authenticate(EMAIL_A1, PASSWORD_A1)
        self.assertNotEqual(token_a1, token_a2)
        self.clock[0] += 60
        token_b, principal_b = self.store.authenticate(EMAIL_B1, PASSWORD_B1)
        self.assertEqual(self.store.resolve_session(token_a1), principal_a1)
        self.assertEqual(self.store.resolve_session(token_a2), principal_a1)
        self.assertEqual(self.store.resolve_session(token_b), principal_b)
        # At TTL-1 microsecond A tokens still work; other tenant still works.
        self.clock[0] = start + SESSION_TTL - 0.000001
        self.assertEqual(self.store.resolve_session(token_a1), principal_a1)
        self.assertEqual(self.store.resolve_session(token_a2), principal_a1)
        self.assertEqual(self.store.resolve_session(token_b), principal_b)
        # Exact 12-hour boundary: A sessions rejected; B session remains valid.
        self.clock[0] = start + SESSION_TTL
        rows_before = [tuple(row) for row in self.store._db.execute(
            'SELECT token_hash, expires_at, revoked FROM sessions'
            ' ORDER BY token_hash').fetchall()]
        for token in (token_a1, token_a2):
            for _ in range(3):
                self.assert_expired_or_revoked(token)
        rows_after = [tuple(row) for row in self.store._db.execute(
            'SELECT token_hash, expires_at, revoked FROM sessions'
            ' ORDER BY token_hash').fetchall()]
        self.assertEqual(rows_after, rows_before)
        self.assertEqual(self.store.resolve_session(token_b), principal_b)
        # Malformed vs unknown token fixed messages, no raw token echo.
        for bad in ('', 'short-token', 'x' * 42, 'x' * 44,
                    'SYNTHETIC-A482-TOKEN-MARKER', 42, None, ['x']):
            with self.assertRaises(AuthError) as caught:
                self.store.resolve_session(bad)
            self.assertEqual(str(caught.exception), 'Not signed in')
            self.assertNotIn('SYNTHETIC-A482-TOKEN-MARKER',
                             str(caught.exception))
        unknown = 'Z' * 43
        with self.assertRaises(AuthError) as caught:
            self.store.resolve_session(unknown)
        self.assertEqual(str(caught.exception), 'Session expired or revoked')
        self.assertNotIn(unknown, str(caught.exception))
        # Direct revocation is idempotent; B session is unaffected.
        self.clock[0] = start + SESSION_TTL
        fresh_a, fresh_principal = self.store.authenticate(
            EMAIL_A1, PASSWORD_A1)
        self.assertEqual(self.store.resolve_session(fresh_a), fresh_principal)
        self.store.revoke_session(fresh_a)
        self.store.revoke_session(fresh_a)
        self.assert_expired_or_revoked(fresh_a)
        self.assertEqual(self.store.resolve_session(token_b), principal_b)
        # A new login works while old expired/revoked tokens stay dead.
        later_a, later_principal = self.store.authenticate(
            EMAIL_A1, PASSWORD_A1)
        self.assertNotEqual(later_a, fresh_a)
        self.assertEqual(self.store.resolve_session(later_a), later_principal)
        self.assert_expired_or_revoked(token_a1)
        self.assert_expired_or_revoked(token_a2)
        self.assert_expired_or_revoked(fresh_a)
        self.assertEqual(self.store.resolve_session(token_b), principal_b)
        # Stored sessions are hashed; raw tokens are never stored/echoed.
        raw = self.path.read_bytes()
        stored_hashes = {
            row[0] for row in self.store._db.execute(
                'SELECT token_hash FROM sessions').fetchall()}
        for token in (token_a1, token_a2, token_b, fresh_a, later_a):
            self.assertNotIn(token.encode('utf-8'), raw)
            self.assertIn(hashlib.sha256(token.encode('utf-8')).hexdigest(),
                          stored_hashes)

    def test_store_password_change_disable_enable_and_tenant_isolation(self):
        start = self.clock[0]
        token_a1a, principal_a1 = self.store.authenticate(
            EMAIL_A1, PASSWORD_A1)
        token_a1b, principal_a1_b = self.store.authenticate(
            EMAIL_A1, PASSWORD_A1)
        token_a2a, principal_a2 = self.store.authenticate(
            EMAIL_A2, PASSWORD_A2)
        token_b1a, principal_b = self.store.authenticate(
            EMAIL_B1, PASSWORD_B1)
        self.assertEqual(principal_a1, principal_a1_b)
        # Revoke one session: sibling same-user session and other tenant work.
        self.store.revoke_session(token_a1a)
        self.assert_expired_or_revoked(token_a1a)
        self.assertEqual(self.store.resolve_session(token_a1b), principal_a1)
        self.assertEqual(self.store.resolve_session(token_a2a), principal_a2)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        # Password change invalidates every target-user session only.
        result = self.store.reset_password(
            self.tenant_a, EMAIL_A1, NEW_PASSWORD_A1)
        self.assertEqual(result['status'], 'password_reset')
        self.assertGreaterEqual(result['sessions_revoked'], 1)
        self.assert_expired_or_revoked(token_a1b)
        self.assertEqual(self.store.resolve_session(token_a2a), principal_a2)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate(EMAIL_A1, PASSWORD_A1)
        self.assertEqual(str(caught.exception), FIXED_INVALID_LOGIN)
        self.assertNotIn(PASSWORD_A1, str(caught.exception))
        token_a1c, principal_a1_new = self.store.authenticate(
            EMAIL_A1, NEW_PASSWORD_A1)
        self.assertEqual(self.store.resolve_session(token_a1c), principal_a1_new)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        # Cross-tenant operator password change is generic and changes nothing.
        with self.assertRaises(AuthError) as caught:
            self.store.reset_password(
                self.tenant_b, EMAIL_A1, 'synthetic-A482-irrelevant-password')
        self.assertEqual(str(caught.exception), 'User not found')
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        # Email-code password change revokes target user sessions, not B/A1.
        fake = FakeMailSender()
        issued = self.store.request_password_reset_code(
            EMAIL_A2, mail_sender=fake)
        self.assertEqual(issued['status'], 'code_sent')
        self.assertEqual(len(fake.messages), 1)
        code = fake.messages[-1]['code']
        self.assertRegex(code, r'^[0-9]{6}$')
        confirmed = self.store.confirm_password_reset_code(
            EMAIL_A2, code, NEW_PASSWORD_A2)
        self.assertEqual(confirmed['status'], 'password_reset')
        self.assertGreaterEqual(confirmed['sessions_revoked'], 1)
        self.assert_expired_or_revoked(token_a2a)
        self.assertEqual(self.store.resolve_session(token_a1c), principal_a1_new)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate(EMAIL_A2, PASSWORD_A2)
        self.assertEqual(str(caught.exception), FIXED_INVALID_LOGIN)
        token_a2b, principal_a2_new = self.store.authenticate(
            EMAIL_A2, NEW_PASSWORD_A2)
        self.assertNotIn(code, str(token_a2b))
        # Disable revokes only target user's sessions; enable never revives them.
        disabled = self.store.disable_user(self.tenant_a, EMAIL_A2)
        self.assertEqual(disabled['status'], 'disabled')
        self.assertGreaterEqual(disabled['sessions_revoked'], 1)
        self.assert_expired_or_revoked(token_a2b)
        self.assertEqual(self.store.resolve_session(token_a1c), principal_a1_new)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate(EMAIL_A2, NEW_PASSWORD_A2)
        self.assertEqual(str(caught.exception), FIXED_INVALID_LOGIN)
        enabled = self.store.enable_user(self.tenant_a, EMAIL_A2)
        self.assertEqual(enabled['status'], 'enabled')
        self.assert_expired_or_revoked(token_a2b)
        token_a2c, principal_a2_newer = self.store.authenticate(
            EMAIL_A2, NEW_PASSWORD_A2)
        self.assertEqual(self.store.resolve_session(token_a2c), principal_a2_newer)
        self.assertEqual(self.store.resolve_session(token_a1c), principal_a1_new)
        self.assertEqual(self.store.resolve_session(token_b1a), principal_b)
        # New sessions are independent; no old token was revived by any step.


class PilotSessionHTTPGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a482-session-http-')
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, 'x' * 32, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.clock = [time.time()]
        self.service.auth._now = lambda: self.clock[0]
        self.tenant_a = self.service.auth.create_tenant(
            'A482 Synthetic HTTP Tenant A')
        self.tenant_b = self.service.auth.create_tenant(
            'A482 Synthetic HTTP Tenant B')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A1, PASSWORD_A1, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, 'member')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B1, PASSWORD_B1, 'admin')
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.opener = build_opener(ProxyHandler({}))

    def request(self, method, path, *, body=None, cookie='', headers=None):
        hdrs = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            hdrs['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            hdrs['Content-Type'] = 'application/json'
        hdrs.update(headers or {})
        req = Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            resp = self.opener.open(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw.decode('utf-8')) if 'json' in ctype else raw
        return resp.status, payload, resp.headers, raw

    def login(self, email, password):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, 'synthetic login failed')
        header = headers.get('Set-Cookie') or ''
        self.assertTrue(header.startswith(SESSION_COOKIE + '='),
                        'session cookie missing')
        cookie = header.split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        self.assertRegex(token, TOKEN_RE)
        self.assertNotIn(token.encode('utf-8'), raw)
        self.assertNotIn(password, raw.decode('utf-8'))
        return cookie, token, payload

    def assert_401_fixed(self, result, secrets=()):
        status, payload, headers, raw = result
        self.assertEqual(status, 401)
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload.get('error'), FIXED_401)
        self.assertTrue(isinstance(payload.get('request_id'), str)
                        and payload['request_id'])
        self.assertNotIn('Set-Cookie', headers)
        raw_text = raw.decode('utf-8', 'replace')
        combined = raw_text + json.dumps(payload) + str(headers)
        for secret in secrets:
            if secret:
                self.assertNotIn(str(secret), combined)
        return payload

    def assert_login_rejected(self, result, secrets=()):
        status, payload, headers, raw = result
        self.assertEqual(status, 401)
        self.assertIsInstance(payload, dict)
        self.assertEqual(payload.get('error'), FIXED_INVALID_LOGIN)
        self.assertNotIn('Set-Cookie', headers)
        raw_text = raw.decode('utf-8', 'replace')
        combined = raw_text + json.dumps(payload) + str(headers)
        for secret in secrets:
            if secret:
                self.assertNotIn(str(secret), combined)
        return payload

    def reading_body(self, site_id='synthetic-a482-site'):
        return {
            'site_id': site_id,
            'measured_at': (
                datetime.now(timezone.utc) - timedelta(minutes=2)
            ).replace(microsecond=0).isoformat(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def test_http_expired_session_rejected_all_routes_other_tenant_and_new_login_work(self):
        start = self.clock[0]
        cookie_a, token_a, login_a = self.login(EMAIL_A1, PASSWORD_A1)
        self.assertEqual(login_a['principal']['tenant_id'], self.tenant_a)
        self.clock[0] = start + 60
        cookie_b, token_b, login_b = self.login(EMAIL_B1, PASSWORD_B1)
        self.assertEqual(login_b['principal']['tenant_id'], self.tenant_b)
        # A is still valid just before its exact 12-hour TTL boundary.
        self.clock[0] = start + SESSION_TTL - 0.5
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        # At exact TTL boundary every protected route rejects A's token,
        # while tenant B's session remains valid for its own lifetime.
        self.clock[0] = start + SESSION_TTL
        site = 'synthetic-a482-site'
        protected = (
            ('GET', '/api/pilot/session', None),
            ('GET', '/api/pilot/sites', None),
            ('GET', '/api/pilot/readings', None),
            ('POST', '/api/pilot/readings', self.reading_body(site)),
            ('GET', '/api/pilot/audit', None),
            ('GET', '/api/pilot/export.csv', None),
            ('DELETE', f'/api/pilot/sites/{site}/readings',
             {'confirm': site}),
            ('POST', '/api/pilot/password-resets',
             {'account_label': 'synthetic-a482-account'}),
        )
        logs = io.StringIO()
        secrets = (token_a, token_b, PASSWORD_A1, PASSWORD_B1,
                   self.service.csrf)
        with redirect_stderr(logs):
            for method, path, body in protected:
                with self.subTest(path=path, method=method):
                    self.assert_401_fixed(
                        self.request(method, path, body=body,
                                     cookie=cookie_a),
                        secrets=secrets)
            # Malformed/unknown cookie values use the same fixed response.
            for bad_cookie in (
                    SESSION_COOKIE + '=not-a-token',
                    SESSION_COOKIE + '=' + 'x' * 42,
                    SESSION_COOKIE + '=' + 'x' * 43,
                    SESSION_COOKIE + '='):
                with self.subTest(cookie_len=len(bad_cookie)):
                    self.assert_401_fixed(
                        self.request('GET', '/api/pilot/session',
                                     cookie=bad_cookie),
                        secrets=(token_a, token_b, PASSWORD_A1,
                                 PASSWORD_B1, self.service.csrf))
        for secret in (token_a, token_b, PASSWORD_A1, PASSWORD_B1):
            self.assertNotIn(secret, logs.getvalue())
        # Tenant B session is unaffected and still works.
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
        self.assertEqual(payload['principal']['email'], EMAIL_B1)
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/sites', cookie=cookie_b)
        self.assertEqual(status, 200, payload)
        self.assertEqual(set(payload), {'items', 'count'})
        # Fresh login for A succeeds; expired token stays rejected forever.
        cookie_a2, token_a2, login_a2 = self.login(EMAIL_A1, PASSWORD_A1)
        self.assertNotEqual(token_a2, token_a)
        self.assertEqual(login_a2['principal']['tenant_id'], self.tenant_a)
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['email'], EMAIL_A1)
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session', cookie=cookie_a),
            secrets=(token_a, PASSWORD_A1))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)

    def test_http_logout_revokes_only_current_token_and_logged_out_rejected(self):
        cookie_a1, token_a1, _ = self.login(EMAIL_A1, PASSWORD_A1)
        cookie_a2, token_a2, _ = self.login(EMAIL_A1, PASSWORD_A1)
        cookie_b, token_b, _ = self.login(EMAIL_B1, PASSWORD_B1)
        self.assertNotEqual(token_a1, token_a2)
        for cookie in (cookie_a1, cookie_a2, cookie_b):
            self.assertEqual(self.request(
                'GET', '/api/pilot/session', cookie=cookie)[0], 200)
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie_a1)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {'status': 'signed_out'})
        clear = headers.get('Set-Cookie') or ''
        self.assertTrue(clear.startswith(SESSION_COOKIE + '=;'))
        self.assertIn('Max-Age=0', clear)
        self.assertNotIn(token_a1, clear)
        self.assertNotIn(token_a2, clear)
        self.assertNotIn(token_a1.encode('utf-8'), raw)
        secrets = (token_a1, token_a2, token_b, PASSWORD_A1, PASSWORD_B1,
                   self.service.csrf)
        site = 'synthetic-a482-site'
        logs = io.StringIO()
        with redirect_stderr(logs):
            for method, path, body in (
                    ('GET', '/api/pilot/session', None),
                    ('GET', '/api/pilot/sites', None),
                    ('GET', '/api/pilot/readings', None),
                    ('POST', '/api/pilot/readings',
                     self.reading_body(site)),
                    ('GET', '/api/pilot/audit', None),
                    ('DELETE', f'/api/pilot/sites/{site}/readings',
                     {'confirm': site})):
                with self.subTest(path=path, method=method):
                    self.assert_401_fixed(
                        self.request(method, path, body=body,
                                     cookie=cookie_a1),
                        secrets=secrets)
        for secret in (token_a1, token_a2, token_b, PASSWORD_A1, PASSWORD_B1):
            self.assertNotIn(secret, logs.getvalue())
        # Same-user second session and other-tenant session still work.
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/sites', cookie=cookie_a2)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/sites', cookie=cookie_b)[0], 200)
        # Replaying logout with logged-out token is idempotent, no revival.
        status, payload, _h, raw = self.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie_a1)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session', cookie=cookie_a1),
            secrets=(token_a1,))
        # Direct revocation of A's remaining session leaves B untouched.
        self.service.auth.revoke_session(token_a2)
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session', cookie=cookie_a2),
            secrets=(token_a2, PASSWORD_A1))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/sites', cookie=cookie_b)[0], 200)
        # New A login works; previously revoked tokens stay rejected.
        cookie_a3, token_a3, _ = self.login(EMAIL_A1, PASSWORD_A1)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a3)[0], 200)
        for old in (cookie_a1, cookie_a2):
            self.assert_401_fixed(
                self.request('GET', '/api/pilot/session', cookie=old),
                secrets=(token_a1, token_a2, PASSWORD_A1))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)

    def test_http_password_change_and_disable_enable_only_revoke_target_user(self):
        cookie_a1a, token_a1a, _ = self.login(EMAIL_A1, PASSWORD_A1)
        cookie_a1b, token_a1b, _ = self.login(EMAIL_A1, PASSWORD_A1)
        cookie_a2, token_a2, _ = self.login(EMAIL_A2, PASSWORD_A2)
        cookie_b, token_b, _ = self.login(EMAIL_B1, PASSWORD_B1)
        for cookie in (cookie_a1a, cookie_a1b, cookie_a2, cookie_b):
            self.assertEqual(self.request(
                'GET', '/api/pilot/session', cookie=cookie)[0], 200)
        # Password change via TenantAuthStore.reset_password.
        result = self.service.auth.reset_password(
            self.tenant_a, EMAIL_A1, NEW_PASSWORD_A1)
        self.assertEqual(result['status'], 'password_reset')
        self.assertGreaterEqual(result['sessions_revoked'], 2)
        for cookie, token in ((cookie_a1a, token_a1a),
                              (cookie_a1b, token_a1b)):
            self.assert_401_fixed(
                self.request('GET', '/api/pilot/session', cookie=cookie),
                secrets=(token, token_a1a, token_a1b, PASSWORD_A1,
                         NEW_PASSWORD_A1))
            self.assert_401_fixed(
                self.request('GET', '/api/pilot/sites', cookie=cookie),
                secrets=(token, token_a1a, token_a1b, PASSWORD_A1))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assert_login_rejected(
            self.request('POST', '/api/pilot/login',
                         body={'email': EMAIL_A1, 'password': PASSWORD_A1}),
            secrets=(PASSWORD_A1, NEW_PASSWORD_A1))
        cookie_a1new, token_a1new, _ = self.login(
            EMAIL_A1, NEW_PASSWORD_A1)
        for cookie in (cookie_a1a, cookie_a1b):
            self.assert_401_fixed(
                self.request('GET', '/api/pilot/session', cookie=cookie),
                secrets=(token_a1a, token_a1b, NEW_PASSWORD_A1))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a1new)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        # Password change via emailed one-time code revokes target sessions.
        fake = FakeMailSender()
        code_result = self.service.auth.request_password_reset_code(
            EMAIL_A2, mail_sender=fake)
        self.assertEqual(code_result['status'], 'code_sent')
        self.assertEqual(len(fake.messages), 1)
        code = fake.messages[-1]['code']
        self.assertRegex(code, r'^[0-9]{6}$')
        confirmed = self.service.auth.confirm_password_reset_code(
            EMAIL_A2, code, NEW_PASSWORD_A2)
        self.assertEqual(confirmed['status'], 'password_reset')
        self.assertGreaterEqual(confirmed['sessions_revoked'], 1)
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session', cookie=cookie_a2),
            secrets=(token_a2, PASSWORD_A2, NEW_PASSWORD_A2))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a1new)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assert_login_rejected(
            self.request('POST', '/api/pilot/login',
                         body={'email': EMAIL_A2, 'password': PASSWORD_A2}),
            secrets=(PASSWORD_A2, NEW_PASSWORD_A2))
        cookie_a2new, token_a2new, _ = self.login(
            EMAIL_A2, NEW_PASSWORD_A2)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2new)[0], 200)
        # Disable revokes target sessions; enable never revives old tokens.
        disabled = self.service.auth.disable_user(self.tenant_a, EMAIL_A2)
        self.assertEqual(disabled['status'], 'disabled')
        self.assertGreaterEqual(disabled['sessions_revoked'], 1)
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session', cookie=cookie_a2new),
            secrets=(token_a2new, NEW_PASSWORD_A2))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a1new)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assert_login_rejected(
            self.request('POST', '/api/pilot/login',
                         body={'email': EMAIL_A2,
                               'password': NEW_PASSWORD_A2}),
            secrets=(NEW_PASSWORD_A2,))
        enabled = self.service.auth.enable_user(self.tenant_a, EMAIL_A2)
        self.assertEqual(enabled['status'], 'enabled')
        self.assert_401_fixed(
            self.request('GET', '/api/pilot/session',
                         cookie=cookie_a2new),
            secrets=(token_a2new, NEW_PASSWORD_A2))
        cookie_a2again, token_a2again, _ = self.login(
            EMAIL_A2, NEW_PASSWORD_A2)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a2again)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_a1new)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assertNotEqual(token_a2again, token_a2new)


class TokenFamilyExpiryRevocationGateTests(unittest.TestCase):
    def test_password_reset_token_expiry_revocation_consume_and_tenant_isolation(self):
        clock = FakeClock(BASE)
        resets = PilotPasswordResetRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens('atpr_'))
        self.addCleanup(resets.close)
        requests = {}
        for tenant, label in (
                (TENANT_A, 'synthetic-a482-reset-a'),
                (TENANT_B, 'synthetic-a482-reset-b'),
                (TENANT_C, 'synthetic-a482-reset-c')):
            result = resets.request_reset(
                tenant, account_label=label, at=BASE)
            requests[tenant] = (result['reset_token'],
                                result['reset']['reset_id'])
            self.assertEqual(result['reset']['expires_at'], (
                BASE + timedelta(seconds=900)).isoformat(
                    timespec='microseconds'))
            self.assertEqual(result['reset']['status'], 'active')
            self.assertIs(result['reset']['email_sent'], False)
            self.assertIs(result['reset']['account_lookup_performed'], False)
        raw_a, id_a = requests[TENANT_A]
        raw_b, id_b = requests[TENANT_B]
        raw_c, id_c = requests[TENANT_C]
        self.assertEqual(resets.verify_reset(raw_a)['status'], 'active')
        revoked = resets.revoke_reset(
            TENANT_A, id_a, actor='synthetic-a482-admin',
            actor_role='admin', at=BASE)
        self.assertEqual(revoked['status'], 'revoked')
        self.assertIs(revoked['is_revoked'], True)
        for call in (lambda: resets.verify_reset(raw_a),
                     lambda: resets.consume_reset(raw_a)):
            with self.assertRaises(PasswordResetTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_RESET_TOKEN_ERROR)
            self.assertNotIn(raw_a, str(caught.exception))
        # Other tenant token remains active and cross-tenant revoke is generic.
        self.assertEqual(resets.verify_reset(raw_b)['status'], 'active')
        self.assertEqual(resets.verify_reset(raw_c)['status'], 'active')
        with self.assertRaises(PasswordResetNotFoundError) as caught:
            resets.revoke_reset(
                TENANT_A, id_b, actor='synthetic-a482-admin',
                actor_role='admin', at=BASE)
        self.assertEqual(str(caught.exception), 'Reset request not found')
        self.assertEqual(resets.verify_reset(raw_b)['status'], 'active')
        # Single-use consume; replay is fixed generic; tenant B stays active.
        consumed = resets.consume_reset(raw_c)
        self.assertEqual(consumed['status'], 'consumed')
        self.assertIs(consumed['is_consumed'], True)
        for call in (lambda: resets.verify_reset(raw_c),
                     lambda: resets.consume_reset(raw_c)):
            with self.assertRaises(PasswordResetTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_RESET_TOKEN_ERROR)
            self.assertNotIn(raw_c, str(caught.exception))
        self.assertEqual(resets.verify_reset(raw_b)['status'], 'active')
        # Exact 15-minute boundary expires B; fresh tokens at boundary work.
        clock.value = BASE + timedelta(seconds=900)
        for call in (lambda: resets.verify_reset(raw_b),
                     lambda: resets.consume_reset(raw_b)):
            with self.assertRaises(PasswordResetTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_RESET_TOKEN_ERROR)
            self.assertNotIn(raw_b, str(caught.exception))
        expired = resets.get_reset(TENANT_B, id_b)
        self.assertEqual(expired['status'], 'expired')
        self.assertIs(expired['is_expired'], True)
        fresh_d = resets.request_reset(
            TENANT_D, account_label='synthetic-a482-reset-d',
            at=clock.value)
        fresh_e = resets.request_reset(
            TENANT_E, account_label='synthetic-a482-reset-e',
            at=clock.value)
        raw_d = fresh_d['reset_token']
        raw_e = fresh_e['reset_token']
        self.assertEqual(resets.verify_reset(raw_d)['status'], 'active')
        self.assertEqual(resets.verify_reset(raw_e)['status'], 'active')
        self.assertEqual(resets.consume_reset(raw_d)['status'], 'consumed')
        self.assertEqual(resets.verify_reset(raw_e)['status'], 'active')
        for call in (lambda: resets.verify_reset(raw_d),
                     lambda: resets.consume_reset(raw_d)):
            with self.assertRaises(PasswordResetTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_RESET_TOKEN_ERROR)
            self.assertNotIn(raw_d, str(caught.exception))

    def test_invite_token_expiry_revocation_accept_and_tenant_isolation(self):
        clock = FakeClock(BASE)
        invites = PilotInviteRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens('ati_'))
        self.addCleanup(invites.close)
        created = {}
        for tenant in (TENANT_A, TENANT_B, TENANT_C):
            result = invites.create_invite(
                tenant, role='member', actor='synthetic-a482-admin',
                actor_role='admin', at=BASE)
            created[tenant] = (result['invite_token'],
                               result['invite']['invite_id'])
            self.assertEqual(result['invite']['status'], 'active')
            self.assertEqual(result['invite']['expires_at'], (
                BASE + timedelta(days=7)).isoformat(timespec='microseconds'))
            self.assertIs(result['invite']['email_sent'], False)
            self.assertIs(result['invite']['token_plaintext_stored'], False)
        raw_a, id_a = created[TENANT_A]
        raw_b, id_b = created[TENANT_B]
        raw_c, id_c = created[TENANT_C]
        self.assertEqual(invites.verify_invite(raw_a)['status'], 'active')
        revoked = invites.revoke_invite(
            TENANT_A, id_a, actor='synthetic-a482-admin',
            actor_role='admin', at=BASE)
        self.assertEqual(revoked['status'], 'revoked')
        self.assertIs(revoked['is_revoked'], True)
        for call in (lambda: invites.verify_invite(raw_a),
                     lambda: invites.accept_invite(raw_a)):
            with self.assertRaises(TenantInviteTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_INVITE_TOKEN_ERROR)
            self.assertNotIn(raw_a, str(caught.exception))
        self.assertEqual(invites.verify_invite(raw_b)['status'], 'active')
        self.assertEqual(invites.verify_invite(raw_c)['status'], 'active')
        with self.assertRaises(TenantInviteNotFoundError) as caught:
            invites.revoke_invite(
                TENANT_A, id_b, actor='synthetic-a482-admin',
                actor_role='admin', at=BASE)
        self.assertEqual(str(caught.exception), 'Invite not found')
        self.assertEqual(invites.verify_invite(raw_b)['status'], 'active')
        accepted = invites.accept_invite(raw_c)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertIs(accepted['is_accepted'], True)
        for call in (lambda: invites.verify_invite(raw_c),
                     lambda: invites.accept_invite(raw_c)):
            with self.assertRaises(TenantInviteTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_INVITE_TOKEN_ERROR)
            self.assertNotIn(raw_c, str(caught.exception))
        self.assertEqual(invites.verify_invite(raw_b)['status'], 'active')
        clock.value = BASE + timedelta(days=7)
        for call in (lambda: invites.verify_invite(raw_b),
                     lambda: invites.accept_invite(raw_b)):
            with self.assertRaises(TenantInviteTokenError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             FIXED_INVITE_TOKEN_ERROR)
            self.assertNotIn(raw_b, str(caught.exception))
        expired = invites.get_invite(TENANT_B, id_b)
        self.assertEqual(expired['status'], 'expired')
        self.assertIs(expired['is_expired'], True)
        fresh = invites.create_invite(
            TENANT_D, role='member', actor='synthetic-a482-admin',
            actor_role='admin', at=clock.value)
        fresh_token = fresh['invite_token']
        self.assertEqual(invites.verify_invite(fresh_token)['status'],
                         'active')
        self.assertEqual(invites.accept_invite(fresh_token)['status'],
                         'accepted')
        with self.assertRaises(TenantInviteTokenError):
            invites.accept_invite(fresh_token)


if __name__ == '__main__':
    unittest.main()

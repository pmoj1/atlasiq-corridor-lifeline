"""A557 pilot session revocation gate proof (backend/HTTP synthetic only).

Audit read-only before adding this NEW gate:
- ``tenant_auth.py`` ``TenantAuthStore`` stores SHA-256 session token hashes
  with 12-hour TTL, ``resolve_session``/``require_tenant`` reject missing,
  malformed, unknown, expired, revoked, disabled-tenant/disabled-user rows,
  ``revoke_session`` marks one token revoked (idempotent) and
  ``reset_password`` revokes all sessions for the target user atomically.
- ``mining_server.py`` ``pilot_principal`` resolves only live unrevoked
  sessions; all ``/api/pilot/*`` protected routes (including newer
  ``/api/pilot/agents`` and ``/api/pilot/operator-summary`` summary routes)
  use that resolver before path-specific work; logout revokes the current
  token and clears the cookie; POST/DELETE keep Origin/CSRF/Host checks and
  fixed 401 body ``Sign in with a pilot account to continue.`` with
  request_id and no Set-Cookie/secret echo.
- Existing coverage audited to avoid duplication: A482
  ``test_pilot_session_expiry_revocation_gate.py`` (store/HTTP expiry, logout,
  password-change, token families), A498 credential-rotation gate, A12
  ``test_auth_hardening.py`` and A521 device-session registry tests. This gate
  extends proof across every current OpenAPI-declared protected pilot
  operation (including the newer read-only agent/operator summary routes) and
  checks zero denied-request mutation plus secret-free structured logs.

Static/loopback/temp-SQLite synthetic fixtures only; no real users, emails,
secrets, network/provider/LLM calls, deployment, spending or buyer contact.
**NOT YET READY FOR PILOTS** retained.
"""

from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline import tenant_auth
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
SESSION_TTL = tenant_auth._SESSION_TTL
SESSION_COOKIE = 'atlasiq_pilot_session'
FIXED_401 = 'Sign in with a pilot account to continue.'
FIXED_INVALID_LOGIN = 'Invalid email or password'
EMAIL_A_ADMIN = 'synthetic.a557.admin.a@example.invalid'
EMAIL_A_MEMBER = 'synthetic.a557.member.a@example.invalid'
EMAIL_B_ADMIN = 'synthetic.a557.admin.b@example.invalid'
PASSWORD_A_ADMIN = 'synthetic-A557-password-alpha-admin-1'
PASSWORD_A_MEMBER = 'synthetic-A557-password-alpha-member-1'
PASSWORD_B_ADMIN = 'synthetic-A557-password-bravo-admin-1'
NEW_PASSWORD_A_ADMIN = 'synthetic-A557-password-alpha-admin-new-1'
SECRET_MARKER = 'SYNTHETIC-A557-SECRET-MARKER-9c4e'
TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
LOG_PREFIX_SECRETS = (
    PASSWORD_A_ADMIN, PASSWORD_A_MEMBER, PASSWORD_B_ADMIN,
    NEW_PASSWORD_A_ADMIN, SECRET_MARKER,
)


def protected_operations():
    """All non-public pilot operations declared in the OpenAPI contract."""
    data = json.loads(OPENAPI_PATH.read_text(encoding='utf-8'))
    operations = []
    public = {
        ('/api/pilot/csrf', 'get'),
        ('/api/pilot/login', 'post'),
        ('/api/pilot/logout', 'post'),
    }
    for path, methods in sorted(data.get('paths', {}).items()):
        if not path.startswith('/api/pilot/'):
            continue
        for method in sorted(methods):
            if (path, method) in public:
                continue
            operations.append((method.upper(), path))
    return operations


def concrete_path(path):
    return (path
            .replace('{invite_id}', 'synthetic-invite-a557')
            .replace('{reading_id}', 'synthetic-reading-a557')
            .replace('{site_id}', 'synthetic-site-a557'))


def request_body(method, path):
    if method == 'GET':
        return None, None
    if method == 'DELETE':
        return {'confirm': 'synthetic-site-a557'}, 'application/json'
    if path == '/api/pilot/readings/import':
        return b'', 'text/csv'
    return {}, 'application/json'


def database_snapshot(directory):
    snapshot = {}
    for name in ('auth.sqlite3', 'pilot.sqlite3'):
        path = Path(directory) / name
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            tables = [
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            ]
            snapshot[name] = {
                table: connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
                for table in tables
            }
        finally:
            connection.close()
    return snapshot


class PilotSessionRevocationGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a557-session-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, 'x' * 32, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.clock = [time.time()]
        self.service.auth._now = lambda: self.clock[0]
        self.tenant_a = self.service.auth.create_tenant(
            'A557 Synthetic Tenant A')
        self.tenant_b = self.service.auth.create_tenant(
            'A557 Synthetic Tenant B')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A_ADMIN, PASSWORD_A_ADMIN, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A_MEMBER, PASSWORD_A_MEMBER, 'member')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B_ADMIN, PASSWORD_B_ADMIN, 'admin')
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

    def request(self, method, path, *, body=None, raw=None,
                content_type='application/json', cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = raw
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = content_type
        elif raw is not None and content_type:
            headers['Content-Type'] = content_type
        req = Request(self.base + path, data=data, headers=headers,
                      method=method)
        try:
            response = self.opener.open(req, timeout=10)
        except HTTPError as exc:
            response = exc
        response_raw = response.read()
        response_type = response.headers.get('Content-Type') or ''
        if 'json' in response_type:
            payload = json.loads(response_raw.decode('utf-8'))
        else:
            payload = response_raw
        return (response.status, payload, response.headers, response_raw)

    def login(self, email, password):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/login', body={'email': email,
                                              'password': password})
        self.assertEqual(status, 200, raw[:200])
        header = headers.get('Set-Cookie') or ''
        self.assertTrue(header.startswith(SESSION_COOKIE + '='))
        cookie = header.split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        self.assertRegex(token, TOKEN_RE)
        self.assertNotIn(token.encode('utf-8'), raw)
        return cookie, token, payload

    def assert_fixed_401(self, method, path, cookie, secrets):
        body, content_type = request_body(method, path)
        if isinstance(body, bytes):
            result = self.request(
                method, concrete_path(path), raw=body,
                content_type=content_type, cookie=cookie)
        else:
            result = self.request(
                method, concrete_path(path), body=body, cookie=cookie)
        status, payload, headers, raw = result
        self.assertEqual(status, 401, (method, path, payload))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], FIXED_401)
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        raw_text = raw.decode('utf-8', 'replace')
        combined = raw_text + json.dumps(payload) + str(headers)
        for secret in secrets:
            if secret:
                self.assertNotIn(str(secret), combined)
        self.assertNotIn('Traceback', combined)
        self.assertNotIn('File "', combined)
        return payload['request_id']

    def assert_all_routes_denied(self, cookie, secrets):
        operations = protected_operations()
        # Ensure the newer read-only summary routes and route families are
        # included in the gate matrix.
        self.assertIn(('GET', '/api/pilot/agents'), operations)
        self.assertIn(('GET', '/api/pilot/operator-summary'), operations)
        self.assertIn(('POST', '/api/pilot/feedback/status'), operations)
        self.assertIn(('POST', '/api/pilot/password-resets/consume'),
                      operations)
        logs = io.StringIO()
        request_ids = []
        with redirect_stderr(logs):
            for method, path in operations:
                with self.subTest(method=method, path=path):
                    request_ids.append(self.assert_fixed_401(
                        method, path, cookie, secrets))
        self.assertGreaterEqual(len(request_ids), 24)
        self.assertEqual(len(set(request_ids)), len(request_ids))
        log_text = logs.getvalue()
        for secret in secrets:
            if secret:
                self.assertNotIn(str(secret), log_text)
        self.assertNotIn('Traceback', log_text)
        for line in log_text.splitlines():
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], 401)
            self.assertEqual(record['error_class'], 'AuthenticationRequired')
            self.assertTrue(record['route'].startswith('/api/pilot/'))
            self.assertNotIn('synthetic-site-a557', record['route'])

    def test_revoked_logout_and_expired_sessions_denied_all_protected_routes(self):
        start = self.clock[0]
        # Session 1: revoked via real logout route.
        cookie_logout, token_logout, _ = self.login(
            EMAIL_A_ADMIN, PASSWORD_A_ADMIN)
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie_logout)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertIn(SESSION_COOKIE + '=;', headers.get('Set-Cookie') or '')
        self.assertNotIn(token_logout, headers.get('Set-Cookie') or '')
        # Session 2: live A admin token that will expire at exact 12h TTL.
        cookie_expire, token_expire, _ = self.login(
            EMAIL_A_ADMIN, PASSWORD_A_ADMIN)
        self.clock[0] = start + 60
        cookie_b, token_b, _ = self.login(
            EMAIL_B_ADMIN, PASSWORD_B_ADMIN)
        self.clock[0] = start + SESSION_TTL - 0.5
        self.assertEqual(self.request(
            'GET', '/api/pilot/agents', cookie=cookie_expire)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/operator-summary', cookie=cookie_b)[0], 200)
        self.clock[0] = start + SESSION_TTL

        snapshot_before = database_snapshot(self.tmp.name)
        secrets = (
            token_logout, token_expire, token_b,
            PASSWORD_A_ADMIN, PASSWORD_A_MEMBER, PASSWORD_B_ADMIN,
            self.service.csrf,
        )
        self.assert_all_routes_denied(cookie_logout, secrets)
        self.assert_all_routes_denied(cookie_expire, secrets)
        # Denied requests performed zero database mutation.
        self.assertEqual(database_snapshot(self.tmp.name), snapshot_before)

        # Other tenant B session is unaffected across protected routes.
        for path in ('/api/pilot/session', '/api/pilot/sites',
                     '/api/pilot/agents', '/api/pilot/operator-summary'):
            status, payload, _headers, _raw = self.request(
                'GET', path, cookie=cookie_b)
            self.assertEqual(status, 200, (path, payload))
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
        self.assertEqual(payload['principal']['email'], EMAIL_B_ADMIN)

        # New A login works; old revoked/expired tokens stay permanently dead.
        cookie_new, token_new, login_payload = self.login(
            EMAIL_A_ADMIN, PASSWORD_A_ADMIN)
        self.assertNotEqual(token_new, token_logout)
        self.assertNotEqual(token_new, token_expire)
        self.assertEqual(login_payload['principal']['tenant_id'],
                         self.tenant_a)
        self.assertEqual(self.request(
            'GET', '/api/pilot/agents', cookie=cookie_new)[0], 200)
        for old_cookie, old_token in (
                (cookie_logout, token_logout),
                (cookie_expire, token_expire)):
            self.assert_fixed_401(
                'GET', '/api/pilot/session', old_cookie,
                secrets + (old_token, token_new, PASSWORD_A_ADMIN))
            self.assert_fixed_401(
                'GET', '/api/pilot/agents', old_cookie,
                secrets + (old_token, token_new, PASSWORD_A_ADMIN))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        # Malformed/duplicate-ish cookie values also fixed secret-free 401.
        for bad_cookie in (
                SESSION_COOKIE + '=not-a-token',
                SESSION_COOKIE + '=' + 'z' * 43,
                SESSION_COOKIE + '=' + SECRET_MARKER):
            self.assert_fixed_401(
                'GET', '/api/pilot/agents', bad_cookie,
                secrets + (SECRET_MARKER,))

    def test_password_change_revokes_target_sessions_only_secret_free(self):
        cookie_a1, token_a1, _ = self.login(
            EMAIL_A_ADMIN, PASSWORD_A_ADMIN)
        cookie_a2, token_a2, _ = self.login(
            EMAIL_A_ADMIN, PASSWORD_A_ADMIN)
        cookie_member, token_member, _ = self.login(
            EMAIL_A_MEMBER, PASSWORD_A_MEMBER)
        cookie_b, token_b, _ = self.login(
            EMAIL_B_ADMIN, PASSWORD_B_ADMIN)
        self.assertNotEqual(token_a1, token_a2)
        for cookie in (cookie_a1, cookie_a2, cookie_member, cookie_b):
            self.assertEqual(self.request(
                'GET', '/api/pilot/session', cookie=cookie)[0], 200)

        result = self.service.auth.reset_password(
            self.tenant_a, EMAIL_A_ADMIN, NEW_PASSWORD_A_ADMIN)
        self.assertEqual(result['status'], 'password_reset')
        self.assertGreaterEqual(result['sessions_revoked'], 2)

        secrets = (
            token_a1, token_a2, token_member, token_b,
            PASSWORD_A_ADMIN, PASSWORD_A_MEMBER, PASSWORD_B_ADMIN,
            NEW_PASSWORD_A_ADMIN, self.service.csrf,
        )
        # Both old target-user sessions are denied on every protected route.
        self.assert_all_routes_denied(cookie_a1, secrets)
        self.assert_all_routes_denied(cookie_a2, secrets)

        # Same-tenant other user and other-tenant sessions are unaffected.
        for cookie, email, tenant in (
                (cookie_member, EMAIL_A_MEMBER, self.tenant_a),
                (cookie_b, EMAIL_B_ADMIN, self.tenant_b)):
            status, payload, _h, _r = self.request(
                'GET', '/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], tenant)
            self.assertEqual(payload['principal']['email'], email)
            for path in ('/api/pilot/agents', '/api/pilot/operator-summary',
                         '/api/pilot/sites'):
                self.assertEqual(self.request(
                    'GET', path, cookie=cookie)[0], 200, path)

        # Old password login rejected fixed secret-free; new login works and
        # old sessions remain dead.
        logs = io.StringIO()
        with redirect_stderr(logs):
            status, payload, headers, raw = self.request(
                'POST', '/api/pilot/login',
                body={'email': EMAIL_A_ADMIN,
                      'password': PASSWORD_A_ADMIN})
        self.assertEqual(status, 401)
        self.assertEqual(payload.get('error'), FIXED_INVALID_LOGIN)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertNotIn('Set-Cookie', headers)
        for secret in secrets:
            self.assertNotIn(str(secret), raw.decode('utf-8', 'replace'))
            self.assertNotIn(str(secret), logs.getvalue())
        self.assertNotIn('Traceback', logs.getvalue())

        cookie_new, token_new, _ = self.login(
            EMAIL_A_ADMIN, NEW_PASSWORD_A_ADMIN)
        self.assertNotIn(token_new, (token_a1, token_a2))
        self.assertEqual(self.request(
            'GET', '/api/pilot/agents', cookie=cookie_new)[0], 200)
        for old_cookie in (cookie_a1, cookie_a2):
            self.assert_fixed_401(
                'GET', '/api/pilot/session', old_cookie,
                secrets + (token_new,))
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_member)[0], 200)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        # Raw old/new credentials and tokens are not stored plaintext in DB.
        auth_bytes = (Path(self.tmp.name) / 'auth.sqlite3').read_bytes()
        for plaintext in (
                PASSWORD_A_ADMIN, NEW_PASSWORD_A_ADMIN,
                token_a1, token_a2, token_new):
            self.assertNotIn(plaintext.encode('utf-8'), auth_bytes)
        # Raw session tokens only appear as SHA-256 hashes in the store.
        stored = {
            row[0] for row in self.service.auth._db.execute(
                'SELECT token_hash FROM sessions').fetchall()}
        for token in (token_a1, token_a2, token_new,
                      token_member, token_b):
            self.assertIn(
                hashlib.sha256(token.encode('utf-8')).hexdigest(), stored)


if __name__ == '__main__':
    unittest.main()

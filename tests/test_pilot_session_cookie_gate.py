"""A567 pilot session-cookie attributes gate (synthetic HTTP proof only).

Audit read-only before adding this NEW tests-only file (no production, auth,
frontend, existing-test or sibling edits):

- ``mining_server.pilot_cookie`` emits
  ``atlasiq_pilot_session=<token>; HttpOnly; SameSite=Strict; Path=/;
  Max-Age=43200`` and appends ``; Secure`` iff ``service.public_origin`` starts
  with ``https://``. With ``clear=True`` the value is empty and ``Max-Age=0``.
  There is no ``Domain``, ``Expires``, ``Partitioned`` or ``__Host-`` prefix.
- ``PILOT_SESSION_SECONDS = 12 * 3600 = 43200`` matches
  ``tenant_auth._SESSION_TTL``; ``TenantAuthStore.authenticate`` stores only a
  SHA-256 token hash with ``expires_at = now + 43200``.
- ``POST /api/pilot/login`` success sets the cookie and returns
  ``{'status': 'authenticated', 'principal': {...}}``; failure paths emit no
  ``Set-Cookie``. ``POST /api/pilot/logout`` is early, idempotent and
  body-optional; it revokes only the token in the request Cookie (if any) and
  returns the cleared cookie. ``GET /api/pilot/session`` returns the principal
  and emits no ``Set-Cookie``; it neither rotates nor extends the session.
- Secure is keyed solely to configured ``service.public_origin`` starting
  with ``https://``, not to the request scheme or forwarded headers. Startup
  validators (``runtime_config.validate_public_origin`` / cloud/local config)
  require an exact public HTTPS origin; local loopback development with no
  public origin sends plain HTTP and omits Secure. Deployed HTTPS terminates
  TLS at the proxy in front of the server, so the proxy-to-app hop can be
  plain loopback while the service is configured with the public HTTPS origin.
- Existing coverage audited read-only to avoid duplication:
  ``tests/test_pilot_http.py`` (basic login attributes, logout Max-Age=0,
  direct ``pilot_cookie`` Secure toggle), ``tests/test_a50_csrf_bootstrap.py``
  and ``tests/test_pilot_only_gating.py`` (logout clear / session denied),
  ``tests/test_pilot_session_expiry.py``,
  ``tests/test_pilot_session_expiry_revocation_gate.py`` and
  ``tests/test_pilot_session_revocation_gate.py`` (expiry/revocation denial),
  ``tests/test_pilot_login_throttling_gate.py`` (login throttling no cookie).
  This gate adds exact local/HTTPS Set-Cookie attribute and expiry proofs,
  session-GET/re-login refresh-path behavior, logout token scoping, login
  error no-cookie proof and out-of-band revocation cookie behavior.

Honest gaps/facts asserted as actual behavior (auth code NOT edited):
1. There is no dedicated session-refresh/rotation route or sliding TTL:
   ``GET /api/pilot/session`` never sends ``Set-Cookie`` and leaves DB expiry
   unchanged; re-login issues a new token/cookie but does not revoke earlier
   session tokens (multi-session remains valid until own expiry/logout).
2. Out-of-band revocation (operator password reset / disable) revokes sessions
   in the auth store; old cookies then receive fixed 401 JSON with NO clearing
   ``Set-Cookie`` (client retains stale cookie until Max-Age=0 or logout).
   Logout with an already-revoked/expired/invalid/absent cookie still returns
   the cleared cookie (idempotent).
3. The cookie is host-only (no Domain) with ``Path=/`` and no ``__Host-``
   prefix; only ``Max-Age`` is sent (no ``Expires``). Secure is present only
   when a public HTTPS origin is configured; plain local HTTP has no Secure.
4. Login/logout errors (wrong password, malformed body, wrong Host/Origin/
   CSRF, and logout storage failure audited in existing
   ``test_pilot_http.py``) do not set or clear any cookie.

Synthetic loopback HTTP, disposable SSD temp SQLite and synthetic accounts
only; no real accounts/customers/emails/secrets, no live network, provider or
LLM calls, deployment, package installs, spending, email or buyer contact
(outreach PAUSED since Jaydeane 2026-12-21 02:08 AWST). **NOT YET READY FOR
PILOTS** retained.
"""
import hashlib
import json
import os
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

from corridor_lifeline import runtime_config, tenant_auth
from corridor_lifeline.mining_server import (
    HSTS_VALUE,
    PILOT_COOKIE,
    PILOT_COOKIE_PATH,
    PILOT_SESSION_SECONDS,
    MiningService,
)

REPO = Path(__file__).resolve().parents[1]
COOKIE_NAME = 'atlasiq_pilot_session'
HTTPS_ORIGIN = 'https://pilot.example.com'
HTTPS_HOST = 'pilot.example.com'
TENANT_A = 'A567 Synthetic Alpha'
TENANT_B = 'A567 Synthetic Bravo'
EMAIL_A = 'a567.synthetic.alpha@example.invalid'
EMAIL_B = 'a567.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-A567-password-alpha-1'
PASSWORD_A_NEW = 'synthetic-A567-password-alpha-new-1'
PASSWORD_B = 'synthetic-A567-password-bravo-1'
PASSWORD_WRONG = 'synthetic-A567-wrong-password-marker'
SECRET_MARKER = 'A567-SYNTHETIC-COOKIE-LEAK-MARKER'
TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
LOGIN_COOKIE_RE = re.compile(
    r'^atlasiq_pilot_session=([A-Za-z0-9_-]{43}); '
    r'HttpOnly; SameSite=Strict; Path=/; Max-Age=43200(; Secure)?$')
CLEAR_COOKIE_RE = re.compile(
    r'^atlasiq_pilot_session=; '
    r'HttpOnly; SameSite=Strict; Path=/; Max-Age=0(; Secure)?$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
T0 = 1_767_000_000.0


class CookieTestServer:
    def __init__(self, data_dir, public_origin=''):
        self.service = MiningService(
            data_dir, 'x' * 32, public_origin=public_origin,
            auth_iterations=1000)
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        if public_origin:
            self.host = public_origin.split('://', 1)[1]
            self.origin = public_origin
        else:
            self.host = f'127.0.0.1:{self.httpd.server_port}'
            self.origin = self.base_url
        self.opener = build_opener(ProxyHandler({}))

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.service.close()

    def request(self, method, path, *, body=None, cookie='', csrf=None,
                origin=None, host=None, content_type='application/json'):
        headers = {
            'Host': self.host if host is None else host,
            'Origin': self.origin if origin is None else origin,
            'X-AtlasIQ-Token': (
                self.service.csrf if csrf is None else csrf),
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = content_type
        request = Request(
            self.base_url + path, data=data, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        response_type = response.headers.get('Content-Type') or ''
        if 'json' in response_type:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return response.status, payload, response.headers

    def login(self, email=EMAIL_A, password=PASSWORD_A):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        return status, payload, headers


class PilotSessionCookieGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a567-cookie-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.server_count = 0
        self.clock = [T0]

    def start_server(self, public_origin=''):
        self.server_count += 1
        data_dir = Path(self.tmp.name) / f'data-{self.server_count}'
        data_dir.mkdir(mode=0o700)
        server = CookieTestServer(
            str(data_dir), public_origin=public_origin)
        self.addCleanup(server.close)
        server.service.auth._now = lambda: self.clock[0]
        self.tenant_a = server.service.auth.create_tenant(TENANT_A)
        self.tenant_b = server.service.auth.create_tenant(TENANT_B)
        server.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        server.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        return server

    @staticmethod
    def set_cookie_values(headers):
        return headers.get_all('Set-Cookie') or []

    def session_row(self, service, token):
        path = Path(service.data_dir) / 'auth.sqlite3'
        connection = sqlite3.connect(
            path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            return connection.execute(
                'SELECT token_hash, user_id, expires_at, revoked '
                'FROM sessions WHERE token_hash=?',
                (hashlib.sha256(token.encode('utf-8')).hexdigest(),)
            ).fetchone()
        finally:
            connection.close()

    def assert_login_cookie(self, header, *, secure):
        match = LOGIN_COOKIE_RE.fullmatch(header)
        self.assertIsNotNone(match, header)
        self.assertEqual(bool(match.group(2)), secure, header)
        token = match.group(1)
        self.assertRegex(token, TOKEN_RE)
        for marker in (
                'Domain=', 'Expires=', 'SameSite=None', 'SameSite=Lax',
                'Partitioned', '__Host-', self.tenant_a, self.tenant_b,
                EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                SECRET_MARKER):
            self.assertNotIn(marker, header)
        return token

    def assert_clear_cookie(self, header, *, secure):
        match = CLEAR_COOKIE_RE.fullmatch(header)
        self.assertIsNotNone(match, header)
        self.assertEqual(bool(match.group(1)), secure, header)
        for marker in (
                'Secure=' , 'Domain=', 'Expires=', 'SameSite=None',
                self.tenant_a, self.tenant_b, EMAIL_A, EMAIL_B,
                PASSWORD_A, PASSWORD_B, SECRET_MARKER):
            self.assertNotIn(marker, header)
        self.assertNotRegex(header, r'=([A-Za-z0-9_-]{20,})')

    def assert_no_cookie_response(self, headers):
        self.assertEqual(self.set_cookie_values(headers), [])

    def test_local_http_login_cookie_attributes_and_ttl_match_store_expiry(self):
        self.assertEqual(PILOT_SESSION_SECONDS, tenant_auth._SESSION_TTL)
        self.assertEqual(PILOT_SESSION_SECONDS, 12 * 3600)
        self.assertEqual(PILOT_COOKIE, COOKIE_NAME)
        self.assertEqual(PILOT_COOKIE_PATH, '/')
        server = self.start_server()

        status, payload, headers = server.login()
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(set(payload['principal']), {
            'user_id', 'tenant_id', 'email', 'role'})
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        cookies = self.set_cookie_values(headers)
        self.assertEqual(len(cookies), 1)
        header = cookies[0]
        token = self.assert_login_cookie(header, secure=False)
        self.assertEqual(header, (
            f'{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/; '
            'Max-Age=43200'))
        self.assertNotIn(token, json.dumps(payload))
        for key, value in headers.items():
            if key.lower() == 'set-cookie':
                continue
            self.assertNotIn(token, value)
            for marker in (
                    self.tenant_a, EMAIL_A, PASSWORD_A, SECRET_MARKER):
                self.assertNotIn(marker, value)
        self.assertNotIn('Strict-Transport-Security', headers)
        row = self.session_row(server.service, token)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(row[2], T0 + 43200)
        self.assertEqual(row[3], 0)
        raw_db = (Path(server.service.data_dir) / 'auth.sqlite3').read_bytes()
        self.assertNotIn(token.encode(), raw_db)

        cookie = header.split(';', 1)[0]
        # Session-check/refresh path: GET is read-only, no Set-Cookie refresh
        # and no TTL extension.
        for _ in range(2):
            status, payload, headers = server.request(
                'GET', '/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
            self.assert_no_cookie_response(headers)
            self.assertNotIn(token, json.dumps(payload))
            row = self.session_row(server.service, token)
            self.assertEqual(row[2], T0 + 43200)
            self.assertEqual(row[3], 0)

        # Exact expiry boundary matches Max-Age=43200; expiry denial does not
        # emit a clearing cookie (stale cookie is client-side max-age bound).
        self.clock[0] = T0 + 43200 - 1
        status, payload, headers = server.request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 200, payload)
        self.clock[0] = T0 + 43200
        status, payload, headers = server.request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assert_no_cookie_response(headers)
        self.assertNotIn(token, json.dumps(payload))
        row = self.session_row(server.service, token)
        self.assertEqual(row[3], 0)

        # Fresh login after expiry sets full Max-Age and new expiring row.
        self.clock[0] = T0 + 86400
        status, payload, headers = server.login()
        self.assertEqual(status, 200, payload)
        new_header = self.set_cookie_values(headers)[0]
        new_token = self.assert_login_cookie(new_header, secure=False)
        self.assertNotEqual(new_token, token)
        row = self.session_row(server.service, new_token)
        self.assertEqual(row[2], self.clock[0] + 43200)
        self.assertEqual(row[3], 0)
        new_cookie = new_header.split(';', 1)[0]
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=new_cookie)[0], 200)

    def test_local_http_logout_clears_cookie_and_revokes_only_presented_token(self):
        server = self.start_server()
        status, _payload, headers1 = server.login()
        self.assertEqual(status, 200)
        header1 = self.set_cookie_values(headers1)[0]
        token1 = self.assert_login_cookie(header1, secure=False)
        cookie1 = header1.split(';', 1)[0]
        status, _payload, headers2 = server.login()
        self.assertEqual(status, 200)
        header2 = self.set_cookie_values(headers2)[0]
        token2 = self.assert_login_cookie(header2, secure=False)
        cookie2 = header2.split(';', 1)[0]
        self.assertNotEqual(token1, token2)
        # Both issued sessions remain valid (no implicit logout on re-login).
        for cookie in (cookie1, cookie2):
            self.assertEqual(server.request(
                'GET', '/api/pilot/session', cookie=cookie)[0], 200)

        status, payload, headers = server.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie1)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {'status': 'signed_out'})
        cookies = self.set_cookie_values(headers)
        self.assertEqual(len(cookies), 1)
        self.assert_clear_cookie(cookies[0], secure=False)
        self.assertEqual(cookies[0], (
            f'{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'))
        self.assertNotIn(token1, cookies[0])
        self.assertNotIn(token1, json.dumps(payload))
        for key, value in headers.items():
            if key.lower() != 'set-cookie':
                self.assertNotIn(token1, value)
                self.assertNotIn(self.tenant_a, value)
        self.assertEqual(self.session_row(
            server.service, token1)[3], 1)
        self.assertEqual(self.session_row(
            server.service, token2)[3], 0)

        status, payload, headers = server.request(
            'GET', '/api/pilot/session', cookie=cookie1)
        self.assertEqual(status, 401)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assert_no_cookie_response(headers)
        status, payload, headers = server.request(
            'GET', '/api/pilot/session', cookie=cookie2)
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        self.assert_no_cookie_response(headers)

        # Revoked token logout is idempotent and still clears the cookie; the
        # other live session is untouched by logout of a different token.
        status, payload, headers = server.request(
            'POST', '/api/pilot/logout', cookie=cookie1)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {'status': 'signed_out'})
        clear = self.set_cookie_values(headers)
        self.assertEqual(len(clear), 1)
        self.assert_clear_cookie(clear[0], secure=False)
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=cookie2)[0], 200)

        # Logout without cookie, with invalid cookie, and with empty body are
        # all idempotent cleared-cookie responses with no token/tenant leak.
        for label, extra in (
                ('no-cookie', {'cookie': ''}),
                ('bogus-cookie', {'cookie': f'{COOKIE_NAME}=bogus'}),
                ('empty-cookie', {'cookie': f'{COOKIE_NAME}='})):
            with self.subTest(case=label):
                status, payload, headers = server.request(
                    'POST', '/api/pilot/logout', **extra)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload, {'status': 'signed_out'})
                clear = self.set_cookie_values(headers)
                self.assertEqual(len(clear), 1)
                self.assert_clear_cookie(clear[0], secure=False)
                self.assertEqual(clear[0], (
                    f'{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; '
                    'Max-Age=0'))
                self.assertNotIn(SECRET_MARKER, json.dumps(payload))
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=cookie2)[0], 200)
        status, payload, headers = server.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie2)
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(self.set_cookie_values(headers)), 1)
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=cookie2)[0], 401)

    def test_https_public_origin_sets_secure_cookie_and_local_http_does_not(self):
        self.assertEqual(
            runtime_config.validate_public_origin(HTTPS_ORIGIN), HTTPS_ORIGIN)
        with self.assertRaises(ValueError):
            runtime_config.validate_public_origin('http://pilot.example.com')
        with self.assertRaises(ValueError):
            runtime_config.validate_public_origin('http://127.0.0.1:8780')

        local = self.start_server(public_origin='')
        status, payload, headers = local.login()
        self.assertEqual(status, 200, payload)
        local_header = self.set_cookie_values(headers)[0]
        self.assert_login_cookie(local_header, secure=False)
        self.assertNotIn('; Secure', local_header)
        self.assertNotIn('Strict-Transport-Security', headers)
        status, _payload, headers = local.request(
            'POST', '/api/pilot/logout', body={},
            cookie=local_header.split(';', 1)[0])
        self.assertEqual(status, 200)
        local_clear = self.set_cookie_values(headers)[0]
        self.assert_clear_cookie(local_clear, secure=False)
        self.assertNotIn('; Secure', local_clear)

        deployed = self.start_server(public_origin=HTTPS_ORIGIN)
        status, payload, headers = deployed.login()
        self.assertEqual(status, 200, payload)
        secure_header = self.set_cookie_values(headers)[0]
        token = self.assert_login_cookie(secure_header, secure=True)
        self.assertTrue(secure_header.endswith('; Secure'))
        self.assertEqual(headers.get('Strict-Transport-Security'), HSTS_VALUE)
        self.assertEqual(deployed.request(
            'GET', '/api/pilot/session',
            cookie=secure_header.split(';', 1)[0])[0], 200)
        self.assertEqual(deployed.request(
            'GET', '/api/pilot/session',
            cookie=secure_header.split(';', 1)[0])[2].get('Set-Cookie'), None)
        # Secure also applies to the clearing cookie on HTTPS deployment.
        status, payload, headers = deployed.request(
            'POST', '/api/pilot/logout', body={},
            cookie=secure_header.split(';', 1)[0])
        self.assertEqual(status, 200, payload)
        secure_clear = self.set_cookie_values(headers)[0]
        self.assert_clear_cookie(secure_clear, secure=True)
        self.assertEqual(secure_clear, (
            f'{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; '
            'Max-Age=0; Secure'))
        self.assertEqual(self.session_row(
            deployed.service, token)[3], 1)

    def test_login_error_paths_emit_no_set_cookie_and_no_token_or_secret_leak(self):
        server = self.start_server()
        cases = (
            ('wrong-password', {'body': {
                'email': EMAIL_A, 'password': PASSWORD_WRONG}},
             401, 'Invalid email or password'),
            ('missing-password', {'body': {'email': EMAIL_A}},
             400, 'Invalid request. Check required fields and send one '
                  'bounded JSON object.'),
            ('wrong-origin', {'body': {
                'email': EMAIL_A, 'password': PASSWORD_A},
             'origin': 'https://evil.example.com'}, 403,
             'Same-origin authorization required. Reload the page.'),
            ('wrong-csrf', {'body': {
                'email': EMAIL_A, 'password': PASSWORD_A},
             'csrf': 'z' * len(server.service.csrf)}, 403,
             'Same-origin authorization required. Reload the page.'),
            ('wrong-host', {'body': {
                'email': EMAIL_A, 'password': PASSWORD_A},
             'host': 'evil.example.com'}, 403, 'Host not allowed'),
        )
        for label, kwargs, expected_status, expected_error in cases:
            with self.subTest(case=label):
                status, payload, headers = server.request(
                    'POST', '/api/pilot/login', **kwargs)
                self.assertEqual(status, expected_status, payload)
                self.assertEqual(payload['error'], expected_error)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assert_no_cookie_response(headers)
                blob = json.dumps(payload) + str(headers)
                for marker in (
                        PASSWORD_A, PASSWORD_WRONG, SECRET_MARKER,
                        self.tenant_a, EMAIL_A, *STACK_MARKERS):
                    self.assertNotIn(marker, blob)
                self.assertNotIn(COOKIE_NAME, blob)
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie='')[0], 401)

    def test_revocation_password_reset_and_disable_deny_old_cookie_without_clear_header(self):
        server = self.start_server()
        status, _payload, headers1 = server.login()
        self.assertEqual(status, 200)
        header1 = self.set_cookie_values(headers1)[0]
        token1 = self.assert_login_cookie(header1, secure=False)
        cookie1 = header1.split(';', 1)[0]
        status, _payload, headers2 = server.login()
        self.assertEqual(status, 200)
        header2 = self.set_cookie_values(headers2)[0]
        token2 = self.assert_login_cookie(header2, secure=False)
        cookie2 = header2.split(';', 1)[0]
        self.assertNotEqual(token1, token2)

        # Subsequent login is not rotation: both tokens stay valid.
        for cookie in (cookie1, cookie2):
            self.assertEqual(server.request(
                'GET', '/api/pilot/session', cookie=cookie)[0], 200)

        # Operator password reset revokes all target-user sessions. Old
        # cookies receive fixed 401 with NO clearing Set-Cookie (documented).
        result = server.service.auth.reset_password(
            self.tenant_a, EMAIL_A, PASSWORD_A_NEW)
        self.assertEqual(result['status'], 'password_reset')
        self.assertGreaterEqual(result['sessions_revoked'], 2)
        for cookie in (cookie1, cookie2):
            status, payload, headers = server.request(
                'GET', '/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 401)
            self.assertEqual(payload['error'],
                             'Sign in with a pilot account to continue.')
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assert_no_cookie_response(headers)
        for token in (token1, token2):
            self.assertEqual(self.session_row(
                server.service, token)[3], 1)
        # Other tenant session remains valid and unaffected.
        status, _payload, headers_b = server.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(status, 200)
        cookie_b = self.set_cookie_values(headers_b)[0].split(';', 1)[0]
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=cookie_b)[1]['principal']
            ['tenant_id'], self.tenant_b)

        # Logout with a revoked cookie still clears; fresh login with new
        # password works and issues a new distinct cookie.
        status, payload, headers = server.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie1)
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(self.set_cookie_values(headers)), 1)
        self.assert_clear_cookie(
            self.set_cookie_values(headers)[0], secure=False)

        status, _payload, headers = server.login(EMAIL_A, PASSWORD_A)
        self.assertEqual(status, 401)
        self.assert_no_cookie_response(headers)
        status, payload, headers = server.login(EMAIL_A, PASSWORD_A_NEW)
        self.assertEqual(status, 200, payload)
        header3 = self.set_cookie_values(headers)[0]
        token3 = self.assert_login_cookie(header3, secure=False)
        cookie3 = header3.split(';', 1)[0]
        self.assertNotIn(token3, (token1, token2))
        self.assertEqual(server.request(
            'GET', '/api/pilot/session', cookie=cookie3)[0], 200)

        # Disable revokes the fresh session too; old cookie is denied with
        # no clear header, and disabled login fails without Set-Cookie.
        disabled = server.service.auth.disable_user(
            self.tenant_a, EMAIL_A)
        self.assertEqual(disabled['status'], 'disabled')
        self.assertGreaterEqual(disabled['sessions_revoked'], 1)
        status, payload, headers = server.request(
            'GET', '/api/pilot/session', cookie=cookie3)
        self.assertEqual(status, 401)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assert_no_cookie_response(headers)
        self.assertEqual(self.session_row(
            server.service, token3)[3], 1)
        status, _payload, headers = server.login(EMAIL_A, PASSWORD_A_NEW)
        self.assertEqual(status, 401)
        self.assert_no_cookie_response(headers)
        status, payload, headers = server.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie3)
        self.assertEqual(status, 200, payload)
        self.assert_clear_cookie(
            self.set_cookie_values(headers)[0], secure=False)


if __name__ == '__main__':
    unittest.main()

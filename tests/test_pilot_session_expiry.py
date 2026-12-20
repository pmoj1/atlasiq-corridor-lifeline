"""A81 focused proof: pilot session expiry reuse and token/cookie attributes.

Existing tests already prove exact TTL rejection on every pilot route and
logout revocation. This file covers the previously unasserted parts only:
- an expired session cannot be revived by reuse or by issuing a new login
  (no sliding expiry / no row resurrection);
- the real issued session token is never echoed in error bodies, headers or
  structured error logs;
- logout clearing cookie attributes on plain HTTP (no Secure) and HTTPS
  (Secure) with HttpOnly/SameSite=Strict/Path=/Max-Age=0 and no Domain.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
"""
from contextlib import redirect_stderr
import hashlib
import io
import json
import pathlib
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

TOKEN = 'z' * 32
PASSWORD_A = 'correct-horse-A1'
SESSION_TTL = 12 * 3600


class SessionStoreExpiryReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = [1_000_000.0]
        self.store = TenantAuthStore(
            str(pathlib.Path(self.tmp.name) / 'auth.sqlite3'), iterations=1000,
            now=lambda: self.clock[0])
        self.tenant = self.store.create_tenant('Synthetic Operator')
        self.user = self.store.create_user(
            self.tenant, 'synthetic@example.invalid', PASSWORD_A, 'admin')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def session_rows(self):
        return [dict(row) for row in self.store._db.execute(
            'SELECT token_hash, user_id, expires_at, revoked FROM sessions '
            'ORDER BY token_hash').fetchall()]

    def test_expired_session_cannot_be_revived_by_reuse_or_new_login(self):
        token, principal = self.store.authenticate(
            'synthetic@example.invalid', PASSWORD_A)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        self.assertEqual(self.store.resolve_session(token), principal)
        before_rows = self.session_rows()
        self.assertEqual(len(before_rows), 1)
        self.assertEqual(before_rows[0]['token_hash'], token_hash)
        self.assertEqual(before_rows[0]['revoked'], 0)

        # At exact TTL and afterwards, repeated reuse never revives or slides it.
        self.clock[0] += SESSION_TTL
        for _ in range(4):
            with self.assertRaises(AuthError) as caught:
                self.store.resolve_session(token)
            self.assertEqual(str(caught.exception), 'Session expired or revoked')
        self.assertEqual(self.session_rows(), before_rows,
                         'rejected reuse must not extend expires_at, un-revoke or add rows')

        self.clock[0] += 3600
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        self.assertEqual(self.session_rows(), before_rows)

        # A fresh login creates a distinct session; the old expired token is
        # still rejected and its stored expiry/revocation is not resurrected.
        new_token, new_principal = self.store.authenticate(
            'synthetic@example.invalid', PASSWORD_A)
        self.assertNotEqual(new_token, token)
        self.assertEqual(new_principal, principal)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        self.assertEqual(self.store.resolve_session(new_token), principal)
        rows_after = self.session_rows()
        self.assertEqual(len(rows_after), 2)
        old_row = next(row for row in rows_after if row['token_hash'] == token_hash)
        self.assertEqual(old_row, before_rows[0])
        self.assertEqual(old_row['expires_at'],
                         before_rows[0]['expires_at'])

        # Replaying logout with the expired token is idempotent and never revives it.
        self.store.revoke_session(token)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        self.assertEqual(self.store.resolve_session(new_token), principal)


class PilotSessionHTTPExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic Operator')
        self.service.auth.create_user(
            self.tenant, 'synthetic@example.invalid', PASSWORD_A, 'admin')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie='', headers=None,
                method=None, base=None):
        hdrs = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            hdrs['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            hdrs.setdefault('Content-Type', 'application/json')
        elif body is not None:
            data = json.dumps(body).encode()
            hdrs['Content-Type'] = 'application/json'
        hdrs.update(headers or {})
        req = Request((base or self.base) + path, data=data, headers=hdrs,
                      method=method or ('POST' if data is not None else 'GET'))
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def login(self, *, base=None, headers=None):
        status, payload, response_headers, _raw = self.request(
            '/api/pilot/login',
            body={'email': 'synthetic@example.invalid', 'password': PASSWORD_A},
            base=base, headers=headers)
        self.assertEqual(status, 200, payload)
        cookie_header = response_headers['Set-Cookie']
        cookie = cookie_header.split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        return cookie, token, payload, cookie_header

    def test_expired_session_reuse_rejected_and_never_revived_by_new_login(self):
        cookie, token, _payload, _header = self.login()
        self.assertEqual(self.request('/api/pilot/session', cookie=cookie)[0], 200)
        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now',
                          return_value=original_now() + SESSION_TTL):
            for _ in range(3):
                status, payload, headers, raw = self.request(
                    '/api/pilot/session', cookie=cookie)
                self.assertEqual(status, 401)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assertNotIn(token.encode(), raw)
                self.assertNotIn(token, json.dumps(payload))
            # Fresh login at/after TTL succeeds with a new token; old cookie stays dead.
            new_cookie, new_token, payload, header = self.login()
            self.assertNotEqual(new_token, token)
            self.assertNotIn(token, json.dumps(payload))
            self.assertNotIn(token, header)
            self.assertEqual(self.request('/api/pilot/session', cookie=cookie)[0], 401)
            self.assertEqual(self.request('/api/pilot/session', cookie=new_cookie)[0], 200)

    def test_real_issued_session_token_never_echoed_in_error_bodies_or_logs(self):
        cookie, token, _payload, _header = self.login()
        password_marker = PASSWORD_A
        output = io.StringIO()
        responses = []
        with redirect_stderr(output):
            # Valid-session errors and malformed input with the real token.
            responses.append(self.request(
                '/api/pilot/sites/synthetic-secret-site/unknown?token=query-marker',
                cookie=cookie))
            responses.append(self.request(
                '/api/pilot/readings', raw=b'{not-json',
                cookie=cookie))
            # Logout clears the cookie without echoing the raw token.
            status, payload, headers, raw = self.request(
                '/api/pilot/logout', body={}, cookie=cookie)
            responses.append((status, payload, headers, raw))
            logout_clear = headers.get('Set-Cookie', '')
            # Revoked real token on session + unknown pilot route.
            responses.append(self.request('/api/pilot/session', cookie=cookie))
            responses.append(self.request('/api/pilot/unknown-route', cookie=cookie))
        raw_log = output.getvalue()
        self.assertNotIn(token, raw_log)
        self.assertNotIn(password_marker, raw_log)
        self.assertIn('"error_class"', raw_log)
        for line in raw_log.splitlines():
            if line.strip():
                record = json.loads(line)
                self.assertEqual(set(record),
                                 {'request_id', 'route', 'status', 'error_class'})
                self.assertNotIn(token, json.dumps(record))
        self.assertIn('Max-Age=0', logout_clear)
        self.assertNotIn(token, logout_clear)
        for status, payload, headers, raw in responses:
            self.assertNotIn(token.encode(), raw)
            self.assertNotIn(token, json.dumps(payload, default=str))
            for name, value in headers.items():
                self.assertNotIn(token, str(value), name)
        self.assertEqual(responses[0][0], 404)
        self.assertEqual(responses[1][0], 400)
        self.assertEqual(responses[2][0], 200)
        self.assertEqual(responses[3][0], 401)
        self.assertEqual(responses[4][0], 401)

    def test_logout_clearing_cookie_attributes_plain_and_secure_origin(self):
        cookie, token, _payload, _header = self.login()
        status, payload, headers, _raw = self.request(
            '/api/pilot/logout', body={}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'status': 'signed_out'})
        clear = headers['Set-Cookie']
        self.assertTrue(clear.startswith('atlasiq_pilot_session=;'))
        self.assertNotIn(token, clear)
        flags = [part.strip() for part in clear.split(';')[1:]]
        for expected in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=0'):
            self.assertIn(expected, flags)
        self.assertNotIn('Secure', flags)
        self.assertFalse(any(flag.lower().startswith('domain=') for flag in flags))

        self.service.public_origin = 'https://pilot.example.test'
        secure_base = 'https://pilot.example.test'
        # Use loopback socket with HTTPS public-origin headers as existing tests do.
        secure_headers = {'Host': 'pilot.example.test',
                          'Origin': 'https://pilot.example.test'}
        cookie, token, _payload, login_header = self.login(headers=secure_headers)
        self.assertIn('Secure', login_header)
        status, payload, headers, _raw = self.request(
            '/api/pilot/logout', body={}, cookie=cookie, headers=secure_headers)
        self.assertEqual(status, 200)
        clear = headers['Set-Cookie']
        self.assertTrue(clear.startswith('atlasiq_pilot_session=;'))
        self.assertNotIn(token, clear)
        flags = [part.strip() for part in clear.split(';')[1:]]
        for expected in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=0', 'Secure'):
            self.assertIn(expected, flags)
        self.assertFalse(any(flag.lower().startswith('domain=') for flag in flags))


if __name__ == '__main__':
    unittest.main()

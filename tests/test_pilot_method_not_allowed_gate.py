"""A608 (assignment A606 collided; claimed as A608) pilot 405 + Allow gate.

Backend dispatch change in ``corridor_lifeline/mining_server.py`` only:
- Known pilot route templates now map to their implemented methods
  (GET/POST/DELETE only; no implicit HEAD/OPTIONS) via
  ``PILOT_ROUTE_ALLOWED_METHODS``/``pilot_route_allowed_methods``.
- The custom ``send_error`` 501 branch for otherwise-unsupported methods on a
  known pilot route now returns 405 ``Method not allowed`` with an accurate
  ``Allow`` header, keeping the fixed JSON error shape/security headers and
  without entering auth/CSRF/route handlers or mutating state. Unknown routes
  still return the previous 501 fixed response (no Allow); CORS preflight and
  pilot-only blocked-path 404 branches are unchanged.

Synthetic temp SQLite + in-process loopback only; no production files beyond
``mining_server.py``; no real customers, secrets, external network, installs or
email/buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
import hashlib
import http.client
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import socket
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService, PILOT_COOKIE

EMAIL_A = 'synthetic.a606.alpha@example.invalid'
EMAIL_B = 'synthetic.a606.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A606-Password-Alpha-1'
PASSWORD_B = 'Synthetic-A606-Password-Bravo-1'
SITE_A = 'a606-synthetic-site-alpha'
SITE_B = 'a606-synthetic-site-bravo'
READING_ID = 'a606-reading-1'
INVITE_ID = 'a606-invite-1'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')

# Exact known pilot route matrix (docs/api/pilot-openapi.json + handler
# dispatch): route -> supported methods in canonical Allow header order.
ROUTES = (
    ('/api/health', ('GET',)),
    ('/api/ready', ('GET',)),
    ('/api/pilot/audit', ('GET',)),
    ('/api/pilot/corridors', ('GET',)),
    ('/api/pilot/csrf', ('GET',)),
    ('/api/pilot/export.csv', ('GET',)),
    ('/api/pilot/feedback', ('GET', 'POST')),
    ('/api/pilot/feedback/status', ('POST',)),
    ('/api/pilot/feedback/summary', ('GET',)),
    ('/api/pilot/hazards', ('GET',)),
    ('/api/pilot/login', ('POST',)),
    ('/api/pilot/logout', ('POST',)),
    ('/api/pilot/readings', ('GET', 'POST')),
    ('/api/pilot/readings/import', ('POST',)),
    (f'/api/pilot/readings/{READING_ID}', ('GET',)),
    ('/api/pilot/session', ('GET',)),
    ('/api/pilot/sites', ('GET',)),
    (f'/api/pilot/sites/{SITE_A}/export.csv', ('GET',)),
    (f'/api/pilot/sites/{SITE_A}/readings', ('DELETE',)),
    (f'/api/pilot/sites/{SITE_A}/runway', ('GET',)),
    ('/api/pilot/weather', ('GET',)),
    ('/api/pilot/invites', ('GET', 'POST')),
    (f'/api/pilot/invites/{INVITE_ID}/resend', ('POST',)),
    (f'/api/pilot/invites/{INVITE_ID}/revoke', ('POST',)),
    ('/api/pilot/password-resets', ('POST',)),
    ('/api/pilot/password-resets/consume', ('POST',)),
    ('/api/pilot/agents', ('GET',)),
    ('/api/pilot/operator-summary', ('GET',)),
)
ROUTE_ALLOW = {path: ', '.join(methods) for path, methods in ROUTES}


def reading(site_id=SITE_A, measured_at='2026-12-20T00:00:00+00:00'):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
        'next_delivery_at': None,
        'next_delivery_l': None,
        'delivery_confirmed': False,
    }


class PilotMethodNotAllowedGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a606-405-allow-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        self.service = MiningService(
            str(self.data), '', pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.csrf = self.service.csrf

        self.tenant_a = self.service.auth.create_tenant(
            'A606 Synthetic Tenant Alpha')
        self.tenant_b = self.service.auth.create_tenant(
            'A606 Synthetic Tenant Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, _ = self.service.auth.authenticate(EMAIL_A, PASSWORD_A)
        token_b, _ = self.service.auth.authenticate(EMAIL_B, PASSWORD_B)
        self.token_a = token_a
        self.token_b = token_b
        self.cookie_a = f'{PILOT_COOKIE}={token_a}'
        self.cookie_b = f'{PILOT_COOKIE}={token_b}'
        self.service.pilot_store.insert_readings(
            self.tenant_a, [reading(SITE_A)], actor=EMAIL_A, source='manual')
        self.service.pilot_store.insert_readings(
            self.tenant_b, [reading(SITE_B)], actor=EMAIL_B, source='manual')
        self.markers = (
            EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, token_a, token_b,
            self.tenant_a, self.tenant_b, SITE_A, SITE_B, self.csrf,
            str(self.root), 'Traceback', 'File "', 'sqlite3.')

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, method, path, *, cookie=None, csrf=None, origin=None,
                 body=None, host=None):
        connection = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=3)
        headers = {}
        if cookie:
            headers['Cookie'] = cookie
        if csrf:
            headers['X-AtlasIQ-Token'] = csrf
        if origin:
            headers['Origin'] = origin
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
            headers['Content-Length'] = str(len(payload))
        if host is not None:
            headers['Host'] = host
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            pairs = response.getheaders()
            raw = response.read()
            status = response.status
        finally:
            connection.close()
        return status, pairs, raw

    @staticmethod
    def _header(pairs, name):
        for key, value in pairs:
            if key.lower() == name.lower():
                return value
        return None

    def _assert_security_headers(self, pairs):
        self.assertEqual(self._header(pairs, 'Cache-Control'), 'no-store')
        self.assertEqual(
            self._header(pairs, 'X-Content-Type-Options'), 'nosniff')
        self.assertEqual(
            self._header(pairs, 'Referrer-Policy'), 'no-referrer')
        self.assertEqual(self._header(pairs, 'X-Frame-Options'), 'DENY')
        self.assertIn('default-src',
                      self._header(pairs, 'Content-Security-Policy') or '')
        self.assertIn('camera=()',
                      self._header(pairs, 'Permissions-Policy') or '')
        self.assertIsNone(self._header(pairs, 'Strict-Transport-Security'))

    def _assert_405(self, status, pairs, raw, expected_allow,
                    *, empty_body=False):
        self.assertEqual(status, 405)
        self.assertEqual(self._header(pairs, 'Allow'), expected_allow)
        self.assertEqual(
            self._header(pairs, 'Content-Type'), 'application/json')
        self.assertEqual(self._header(pairs, 'Content-Length'), '81')
        self.assertIsNone(self._header(pairs, 'Set-Cookie'))
        self.assertIsNone(self._header(pairs, 'Location'))
        for name in ('Access-Control-Allow-Origin',
                     'Access-Control-Allow-Credentials',
                     'Access-Control-Allow-Methods',
                     'Access-Control-Allow-Headers', 'Vary'):
            self.assertIsNone(self._header(pairs, name), name)
        self.assertRegex(self._header(pairs, 'X-Request-ID') or '',
                         REQUEST_ID_RE)
        self._assert_security_headers(pairs)
        if empty_body:
            self.assertEqual(raw, b'')
        else:
            payload = json.loads(raw.decode('utf-8'))
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertEqual(payload['error'], 'Method not allowed')
            self.assertEqual(payload['request_id'],
                             self._header(pairs, 'X-Request-ID'))
            self.assertRegex(payload['request_id'], REQUEST_ID_RE)
            self._assert_safe(raw.decode('utf-8'))
        self._assert_safe(repr(pairs))

    def _assert_safe(self, text):
        for marker in self.markers:
            self.assertNotIn(marker, text)

    def _assert_state_untouched(self, before):
        self.assertEqual(self._state(), before)

    def _state(self):
        auth_path = self.data / 'auth.sqlite3'
        pilot_path = self.data / 'pilot.sqlite3'
        with sqlite3.connect(
                auth_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            auth = {
                'auth_audit': db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                'sessions': db.execute(
                    'SELECT COUNT(*) FROM sessions').fetchone()[0],
                'sessions_active': db.execute(
                    'SELECT COUNT(*) FROM sessions WHERE revoked=0'
                ).fetchone()[0],
                'auth_head': db.execute(
                    'SELECT entry_hash FROM auth_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
            }
        with sqlite3.connect(
                pilot_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            pilot = {
                'readings': db.execute(
                    'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                'pilot_audit': db.execute(
                    'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                'pilot_head': db.execute(
                    'SELECT entry_hash FROM pilot_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
                'tenant_audit': db.execute(
                    'SELECT COUNT(*) FROM tenant_audit_log').fetchone()[0],
            }
        return auth, pilot

    def test_known_pilot_routes_unsupported_methods_return_405_with_allow(self):
        before = self._state()
        log = io.StringIO()
        with redirect_stderr(log):
            for path, _methods in ROUTES:
                expected_allow = ROUTE_ALLOW[path]
                with self.subTest(path=path, method='PUT'):
                    status, pairs, raw = self._request(
                        'PUT', path, cookie=self.cookie_a,
                        csrf=self.csrf, origin=self.base,
                        body={'marker': 'nope'})
                    self._assert_405(status, pairs, raw, expected_allow)
                with self.subTest(path=path, method='HEAD'):
                    status, pairs, raw = self._request(
                        'HEAD', path, cookie=self.cookie_b)
                    self._assert_405(status, pairs, raw, expected_allow,
                                     empty_body=True)

            # Other unsupported methods and case variants on representative
            # route shapes (GET-only, POST-only, GET+POST, DELETE dynamic).
            representative = (
                ('/api/pilot/session', 'GET'),
                ('/api/health', 'GET'),
                ('/api/pilot/login', 'POST'),
                ('/api/pilot/readings', 'GET, POST'),
                (f'/api/pilot/readings/{READING_ID}', 'GET'),
                (f'/api/pilot/sites/{SITE_A}/readings', 'DELETE'),
                (f'/api/pilot/sites/{SITE_A}/runway', 'GET'),
                (f'/api/pilot/invites/{INVITE_ID}/resend', 'POST'),
            )
            for path, allow in representative:
                for method in ('PATCH', 'OPTIONS', 'TRACE', 'get', 'Put',
                               'FOO'):
                    with self.subTest(path=path, method=method):
                        status, pairs, raw = self._request(method, path)
                        self._assert_405(status, pairs, raw, allow)

        self._assert_state_untouched(before)
        lines = [line for line in log.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), len(ROUTES) * 2
                         + len(representative) * 6)
        for line in lines:
            record = json.loads(line)
            self.assertEqual(
                set(record),
                {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], 405)
            self.assertEqual(record['error_class'], 'MethodNotAllowed')
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertNotIn('@', record['route'])
            self.assertNotIn('?', record['route'])
            self._assert_safe(line)

    def test_unknown_routes_and_blocked_legacy_paths_unchanged(self):
        before = self._state()
        unknown_paths = (
            '/api/pilot/does-not-exist', '/api/pilot/readings/extra/more',
            '/api/unknown', '/api/health/extra', '/api/pilot/session/',
            '/api/pilot/readings/import/',
        )
        log = io.StringIO()
        with redirect_stderr(log):
            for path in unknown_paths:
                for method in ('PUT', 'PATCH', 'HEAD', 'OPTIONS'):
                    with self.subTest(path=path, method=method):
                        status, pairs, raw = self._request(method, path)
                        self.assertEqual(status, 501)
                        self.assertIsNone(self._header(pairs, 'Allow'))
                        self.assertEqual(
                            self._header(pairs, 'Content-Type'),
                            'application/json')
                        self.assertEqual(
                            self._header(pairs, 'Content-Length'), '81')
                        if method == 'HEAD':
                            self.assertEqual(raw, b'')
                        else:
                            payload = json.loads(raw.decode('utf-8'))
                            self.assertEqual(
                                set(payload), {'error', 'request_id'})
                            self.assertEqual(payload['error'],
                                             'Method not allowed')
                            self.assertEqual(
                                payload['request_id'],
                                self._header(pairs, 'X-Request-ID'))
                            self._assert_safe(raw.decode('utf-8'))
                        self._assert_safe(repr(pairs))

            # Unknown GET remains auth-gated before 404; unknown unsupported
            # method is still 501 (unchanged).
            status, _pairs, _raw = self._request(
                'GET', '/api/pilot/does-not-exist')
            self.assertEqual(status, 401)
            status, pairs, raw = self._request(
                'GET', '/api/pilot/does-not-exist', cookie=self.cookie_a)
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(raw)['error'], 'Not found')
            self.assertIsNone(self._header(pairs, 'Allow'))

            # Pilot-only blocked legacy paths keep their 404 fixed response.
            for path in ('/api/mining/demo', '/api/v1/health/ready'):
                status, pairs, raw = self._request('PUT', path)
                self.assertEqual(status, 404)
                self.assertEqual(json.loads(raw)['error'], 'Not found')
                self.assertIsNone(self._header(pairs, 'Allow'))

        self._assert_state_untouched(before)
        self.assertTrue(log.getvalue().splitlines())
        for line in log.getvalue().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(
                set(record),
                {'request_id', 'route', 'status', 'error_class'})
            self._assert_safe(line)

    def test_405_has_no_auth_oracle_or_mutation_across_identities(self):
        before = self._state()
        cases = (
            ('/api/pilot/session', 'GET'),
            ('/api/pilot/login', 'POST'),
            ('/api/pilot/readings', 'GET, POST'),
            (f'/api/pilot/sites/{SITE_A}/readings', 'DELETE'),
            ('/api/health', 'GET'),
        )
        identities = (
            ('anon', None),
            ('bogus', f'{PILOT_COOKIE}=bogus'),
            ('tenant-a', self.cookie_a),
            ('tenant-b', self.cookie_b),
        )
        observed = {}
        log = io.StringIO()
        with redirect_stderr(log):
            for path, allow in cases:
                for label, cookie in identities:
                    for method in ('PUT', 'HEAD', 'OPTIONS'):
                        status, pairs, raw = self._request(
                            method, path, cookie=cookie)
                        self._assert_405(
                            status, pairs, raw, allow,
                            empty_body=(method == 'HEAD'))
                        observed[(path, label, method)] = (
                            status, self._header(pairs, 'Allow'),
                            self._header(pairs, 'Content-Length'))
        self._assert_state_untouched(before)
        # Every identity received identical status/Allow/length for each case;
        # no cookie/tenant/route data appeared in 405 responses or logs.
        for path, _allow in cases:
            for method in ('PUT', 'HEAD', 'OPTIONS'):
                values = {
                    observed[(path, label, method)]
                    for label, _cookie in identities}
                self.assertEqual(len(values), 1, (path, method, values))
        for line in log.getvalue().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(record['status'], 405)
            self.assertEqual(record['error_class'], 'MethodNotAllowed')
            self._assert_safe(line)
        # Sessions still work / no auth bypass or state change.
        for cookie, tenant in ((self.cookie_a, self.tenant_a),
                               (self.cookie_b, self.tenant_b)):
            status, _pairs, body = self._request(
                'GET', '/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['principal']['tenant_id'],
                             tenant)

    def test_supported_methods_still_work_and_wrong_method_auth_unchanged(self):
        # Health/readiness/CSRF/session/login GET/POST support is intact.
        status, pairs, body = self._request('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertIsNone(self._header(pairs, 'Allow'))
        self.assertEqual(json.loads(body)['status'], 'ok')
        status, pairs, body = self._request('GET', '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['status'], 'ready')
        status, pairs, body = self._request('GET', '/api/pilot/csrf')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['csrf_token'], self.csrf)
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        status, pairs, body = self._request(
            'POST', '/api/pilot/login', csrf=self.csrf, origin=self.base,
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['status'], 'authenticated')
        self.assertTrue(
            self._header(pairs, 'Set-Cookie').startswith(f'{PILOT_COOKIE}='))

        # Supported tenant read/write/delete routes still authenticate and work.
        status, pairs, body = self._request(
            'GET', '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertIn(SITE_A, body.decode('utf-8'))
        self.assertNotIn(SITE_B, body.decode('utf-8'))
        self.assertIsNone(self._header(pairs, 'Allow'))
        status, _pairs, body = self._request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            csrf=self.csrf, origin=self.base, body=reading(SITE_A))
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body)['reading']['site_id'], SITE_A)
        status, _pairs, body = self._request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['count'], 2)
        status, _pairs, body = self._request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            cookie=self.cookie_a, csrf=self.csrf, origin=self.base,
            body={'confirm': SITE_A})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['deleted_count'], 2)
        status, _pairs, body = self._request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['count'], 0)
        # Tenant B is untouched and still isolated.
        status, _pairs, body = self._request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['count'], 1)
        self.assertEqual(json.loads(body)['items'][0]['site_id'], SITE_B)

        # Supported-but-wrong methods keep existing auth/CSRF behavior (no new
        # route/auth oracle): POST GET-only route still 403/404 as before,
        # GET POST-only route still 401/404; no Allow header.
        status, pairs, _body = self._request(
            'POST', '/api/pilot/session', cookie=self.cookie_a,
            csrf=self.csrf, origin=self.base, body={})
        self.assertEqual(status, 404)
        self.assertIsNone(self._header(pairs, 'Allow'))
        status, _pairs, _body = self._request('POST', '/api/pilot/session')
        self.assertEqual(status, 403)
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/login', cookie=self.cookie_a)
        self.assertEqual(status, 404)
        status, _pairs, _body = self._request('GET', '/api/pilot/login')
        self.assertEqual(status, 401)

        # Supported logout works; subsequent session check is 401.
        status, pairs, body = self._request(
            'POST', '/api/pilot/logout', cookie=self.cookie_a,
            csrf=self.csrf, origin=self.base, body={})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['status'], 'signed_out')
        self.assertIsNone(self._header(pairs, 'Allow'))
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401)


if __name__ == '__main__':
    unittest.main()

"""A601 pilot unknown-route / method-not-allowed honesty gate.

A608 update: unsupported methods on known pilot routes now return 405 with an
accurate Allow header (fixed JSON error shape) instead of 501/no Allow; unknown
routes keep their fixed 501/no Allow and wrong supported methods keep their
existing auth/404 behavior.

Read-only audit first:
- ``mining_server.py`` implements only ``do_GET``/``do_POST``/``do_DELETE`` on
  the Handler; ``PUT``/``PATCH``/``HEAD``/``OPTIONS`` (when CORS is off) and
  case-variant/custom methods fall through to ``send_error``: known pilot
  routes return 405 with Allow listing implemented methods, while unknown/other
  routes preserve fixed 501 with no Allow and no auth/CSRF handling.
- Unknown ``/api/pilot/*`` GET routes authenticate first (401 without valid
  pilot session; ``pilot_get`` then returns fixed ``Not found`` 404); unknown
  POST requires Host/Origin/CSRF and JSON body before returning 404/401/403;
  unknown DELETE requires Host/Origin/CSRF then auth before 404; known
  read-only pilot routes reject unsupported POST/DELETE with fixed generic
  errors. Error responses include only ``error``/``request_id`` plus standard
  security headers, with no ``Allow``, stack, path/query, tenant or secret echo.

Synthetic temp SQLite + local in-process loopback only; no production edits.
Honest gaps/residuals are recorded in the DONE entry. **NOT YET READY FOR
PILOTS** retained.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD = 'Synthetic-A601-Password-1'
EMAIL_A = 'a601.alpha@example.invalid'
EMAIL_B = 'a601.bravo@example.invalid'
SITE_A = 'synthetic-a601-alpha-site'
SITE_B = 'synthetic-a601-bravo-site'
SENTINEL = 'SYNTHETIC-A601-UNKNOWN-ROUTE-SENTINEL@example.invalid'
STACK_MARKERS = ('Traceback', 'File "', 'OperationalError', 'RuntimeError')


def reading(site_id=SITE_A, measured_at='2024-01-01T00:00:00+00:00'):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def header_get(headers, name):
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def file_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir())
        if path.is_file()
    }


class PilotUnknownRouteGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a601-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.resources = []

    def tearDown(self):
        for server, thread, service in reversed(self.resources):
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            service.close()
        self.resources.clear()

    def make_service(self, name):
        directory = self.root / name
        service = MiningService(str(directory), TOKEN, pilot_only=True,
                                auth_iterations=1000)
        tenant_a = service.auth.create_tenant('Synthetic A601 Alpha')
        tenant_b = service.auth.create_tenant('Synthetic A601 Bravo')
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD, 'member')
        token_a, _principal_a = service.auth.authenticate(EMAIL_A, PASSWORD)
        service.pilot_store.insert_readings(
            tenant_a, [reading()], actor=EMAIL_A, source='manual')
        service.pilot_store.insert_readings(
            tenant_b, [reading(SITE_B)], actor=EMAIL_B, source='manual')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(
            target=server.serve_forever, daemon=True)
        thread.start()
        self.resources.append((server, thread, service))
        return (service, server.server_port,
                'atlasiq_pilot_session=' + token_a, directory, tenant_b, token_a)

    def request(self, port, method, path, *, cookie='', csrf='', origin=None,
                body=None, raw=None):
        headers = {}
        if cookie:
            headers['Cookie'] = cookie
        if csrf:
            headers['X-AtlasIQ-Token'] = csrf
        if origin:
            headers['Origin'] = origin
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            raw_bytes = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        raw_text = raw_bytes.decode('utf-8', 'replace')
        content_type = header_get(response_headers, 'Content-Type') or ''
        if raw_text and 'json' in content_type:
            parsed = json.loads(raw_text)
        else:
            parsed = raw_text
        return status, parsed, response_headers, raw_text

    def assert_security_headers(self, headers):
        self.assertEqual(header_get(headers, 'X-Content-Type-Options'),
                         'nosniff')
        self.assertEqual(header_get(headers, 'Referrer-Policy'),
                         'no-referrer')
        self.assertEqual(header_get(headers, 'Cache-Control'), 'no-store')
        self.assertEqual(header_get(headers, 'X-Frame-Options'), 'DENY')
        self.assertIn("default-src 'self'",
                      header_get(headers, 'Content-Security-Policy') or '')
        self.assertIn('camera=()',
                      header_get(headers, 'Permissions-Policy') or '')
        self.assertIsNone(header_get(headers, 'Strict-Transport-Security'))

    def assert_fixed_error(self, status, payload, headers, expected_status,
                           expected_error, *, extra_forbidden=(),
                           expected_allow=None):
        self.assertEqual(status, expected_status)
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_error)
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertEqual(payload['request_id'],
                         header_get(headers, 'X-Request-ID'))
        if expected_allow is None:
            self.assertIsNone(header_get(headers, 'Allow'))
        else:
            self.assertEqual(header_get(headers, 'Allow'), expected_allow)
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        for name in ('Access-Control-Allow-Origin',
                     'Access-Control-Allow-Credentials',
                     'Access-Control-Allow-Methods',
                     'Access-Control-Allow-Headers', 'Vary'):
            self.assertIsNone(header_get(headers, name), name)
        self.assert_security_headers(headers)
        for key in ('items', 'auth_entries', 'principal', 'checks',
                    'traceback', 'detail'):
            self.assertNotIn(key, payload)
        self.assertTrue(all(marker not in json.dumps(payload)
                            for marker in extra_forbidden))

    def assert_safe_text(self, text, *, tenant_b='', token_a=''):
        for marker in (SENTINEL, EMAIL_A, EMAIL_B, PASSWORD, TOKEN, SITE_A,
                       SITE_B, token_a, tenant_b, *STACK_MARKERS):
            if marker:
                self.assertNotIn(marker, text)

    def assert_structured_logs(self, log_text):
        lines = [line for line in log_text.splitlines() if line.strip()]
        self.assertTrue(lines)
        for line in lines:
            record = json.loads(line)
            self.assertEqual(set(record),
                             {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], r'^[0-9a-f]{32}$')
            self.assertTrue(record['route'].startswith('/api/'))
            self.assertNotIn('?', record['route'])
            self.assertIsInstance(record['status'], int)
        self.assertNotIn(SENTINEL, log_text)
        for marker in (EMAIL_A, EMAIL_B, PASSWORD, TOKEN, *STACK_MARKERS):
            self.assertNotIn(marker, log_text)

    def test_unknown_pilot_paths_auth_shape_no_leak_and_no_mutation(self):
        service, port, cookie, directory, tenant_b, token_a = \
            self.make_service('unknown')
        base = f'http://127.0.0.1:{port}'
        before = file_hashes(directory)
        forbidden = (SENTINEL, tenant_b, token_a, EMAIL_A, EMAIL_B, PASSWORD,
                     TOKEN, SITE_A, SITE_B)
        log_text = io.StringIO()
        with redirect_stderr(log_text):
            marker_path = (f'/api/pilot/{SENTINEL}?tenant_id={tenant_b}'
                           f'&token={SENTINEL}&site_id={SITE_B}')
            for path, authenticated_error in (
                    ('/api/pilot/does-not-exist', 'Not found'),
                    (marker_path, 'Not found'),
                    ('/api/pilot/readings/extra', 'Reading not found'),
                    ('/api/pilot/audit/extra', 'Not found')):
                for credentials, expected_status, expected_error in (
                        ('', 401, 'Sign in with a pilot account to continue.'),
                        ('atlasiq_pilot_session=invalid', 401,
                         'Sign in with a pilot account to continue.'),
                        (cookie, 404, authenticated_error)):
                    status, payload, headers, raw = self.request(
                        port, 'GET', path, cookie=credentials)
                    self.assert_fixed_error(
                        status, payload, headers, expected_status,
                        expected_error, extra_forbidden=forbidden)
                    self.assert_safe_text(raw, tenant_b=tenant_b,
                                          token_a=token_a)
                    self.assertNotIn('/api/pilot/does-not-exist', raw)
                    self.assertNotIn('?tenant_id', raw)

            unknown = '/api/pilot/does-not-exist'
            # Unknown POST: Origin/CSRF gate, then auth, then body/route 404.
            status, payload, headers, raw = self.request(
                port, 'POST', unknown, body={})
            self.assert_fixed_error(
                status, payload, headers, 403,
                'Same-origin authorization required. Reload the page.',
                extra_forbidden=forbidden)
            status, payload, headers, raw = self.request(
                port, 'POST', unknown, csrf=service.csrf, origin=base,
                body={})
            self.assert_fixed_error(
                status, payload, headers, 401,
                'Sign in with a pilot account to continue.',
                extra_forbidden=forbidden)
            status, payload, headers, raw = self.request(
                port, 'POST', unknown, cookie=cookie, origin=base, body={})
            self.assert_fixed_error(
                status, payload, headers, 403,
                'Same-origin authorization required. Reload the page.',
                extra_forbidden=forbidden)
            status, payload, headers, raw = self.request(
                port, 'POST', unknown, cookie=cookie, csrf=service.csrf,
                origin=base, body={})
            self.assert_fixed_error(
                status, payload, headers, 404, 'Not found',
                extra_forbidden=forbidden)
            self.assert_safe_text(raw, tenant_b=tenant_b, token_a=token_a)
            status, payload, headers, raw = self.request(
                port, 'POST', unknown, cookie=cookie, csrf=service.csrf,
                origin=base, body=None)
            self.assert_fixed_error(
                status, payload, headers, 400, 'Send a bounded JSON body',
                extra_forbidden=forbidden)
            path_marker = f'/api/pilot/{SENTINEL}?tenant_id={tenant_b}'
            status, payload, headers, raw = self.request(
                port, 'POST', path_marker, cookie=cookie,
                csrf=service.csrf, origin=base,
                body={'site_id': SITE_B, 'marker': SENTINEL})
            self.assert_fixed_error(
                status, payload, headers, 404, 'Not found',
                extra_forbidden=forbidden)
            self.assert_safe_text(raw, tenant_b=tenant_b, token_a=token_a)

            # Unknown DELETE and read-only known pilot routes: Origin/CSRF
            # gate first, then auth, then generic 404 with no mutation.
            delete_paths = (
                unknown, marker_path, '/api/pilot/audit',
                '/api/pilot/session', '/api/pilot/login',
                '/api/pilot/logout', '/api/pilot/readings',
                '/api/pilot/sites', '/api/pilot/sites/' + SITE_A,
            )
            for path in delete_paths:
                status, payload, headers, raw = self.request(
                    port, 'DELETE', path, cookie=cookie, csrf=service.csrf,
                    origin=base)
                self.assert_fixed_error(
                    status, payload, headers, 404, 'Not found',
                    extra_forbidden=forbidden)
                self.assert_safe_text(raw, tenant_b=tenant_b,
                                      token_a=token_a)
                status, payload, headers, raw = self.request(
                    port, 'DELETE', path, cookie=cookie)
                self.assert_fixed_error(
                    status, payload, headers, 403,
                    'Same-origin authorization required. Reload the page.',
                    extra_forbidden=forbidden)
                status, payload, headers, raw = self.request(
                    port, 'DELETE', path, csrf=service.csrf, origin=base)
                self.assert_fixed_error(
                    status, payload, headers, 401,
                    'Sign in with a pilot account to continue.',
                    extra_forbidden=forbidden)
                status, payload, headers, raw = self.request(
                    port, 'DELETE', path, cookie=cookie,
                    csrf=service.csrf, origin='https://evil.test')
                self.assert_fixed_error(
                    status, payload, headers, 403,
                    'Same-origin authorization required. Reload the page.',
                    extra_forbidden=forbidden)

        self.assertEqual(file_hashes(directory), before)
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(service.auth.verify_audit_chain()['ok'])
        self.assert_structured_logs(log_text.getvalue())

    def test_wrong_methods_on_known_routes_and_case_variants_405_allow(self):
        service, port, cookie, directory, tenant_b, token_a = \
            self.make_service('methods')
        base = f'http://127.0.0.1:{port}'
        before = file_hashes(directory)
        forbidden = (SENTINEL, tenant_b, token_a, EMAIL_A, EMAIL_B, PASSWORD,
                     TOKEN, SITE_A, SITE_B)
        log_text = io.StringIO()
        with redirect_stderr(log_text):
            # Known pilot routes now return 405 + accurate Allow; unknown
            # route keeps its previous fixed 501 with no Allow.
            known_paths = (
                ('/api/pilot/readings', 405, 'GET, POST'),
                ('/api/pilot/audit', 405, 'GET'),
                ('/api/pilot/session', 405, 'GET'),
                ('/api/pilot/login', 405, 'POST'),
                ('/api/pilot/export.csv', 405, 'GET'),
                ('/api/pilot/sites', 405, 'GET'),
                ('/api/pilot/does-not-exist', 501, None),
                ('/api/health', 405, 'GET'),
                ('/api/ready', 405, 'GET'),
            )
            for method in ('PUT', 'PATCH'):
                for path, expected_status, expected_allow in known_paths:
                    for authenticated in (False, True):
                        status, payload, headers, raw = self.request(
                            port, method, path,
                            cookie=cookie if authenticated else '',
                            csrf=service.csrf if authenticated else '',
                            origin=base if authenticated else None,
                            body={'marker': SENTINEL})
                        self.assert_fixed_error(
                            status, payload, headers, expected_status,
                            'Method not allowed',
                            extra_forbidden=forbidden,
                            expected_allow=expected_allow)
                        self.assert_safe_text(raw, tenant_b=tenant_b,
                                              token_a=token_a)

            # Wrong POST on known GET-only routes: valid auth+CSRF -> 404,
            # missing cookie -> 401, missing CSRF -> 403; all generic.
            for path in ('/api/pilot/audit', '/api/pilot/session',
                         '/api/pilot/sites', '/api/pilot/export.csv'):
                status, payload, headers, raw = self.request(
                    port, 'POST', path, cookie=cookie, csrf=service.csrf,
                    origin=base, body={})
                self.assert_fixed_error(
                    status, payload, headers, 404, 'Not found',
                    extra_forbidden=forbidden)
                status, payload, headers, raw = self.request(
                    port, 'POST', path, csrf=service.csrf, origin=base,
                    body={})
                self.assert_fixed_error(
                    status, payload, headers, 401,
                    'Sign in with a pilot account to continue.',
                    extra_forbidden=forbidden)
                status, payload, headers, raw = self.request(
                    port, 'POST', path, cookie=cookie, origin=base, body={})
                self.assert_fixed_error(
                    status, payload, headers, 403,
                    'Same-origin authorization required. Reload the page.',
                    extra_forbidden=forbidden)

            # Wrong GET on known POST/consume routes.
            for path, expected_error in (
                    ('/api/pilot/login', 'Not found'),
                    ('/api/pilot/logout', 'Not found'),
                    ('/api/pilot/password-resets/consume', 'Not found'),
                    ('/api/pilot/readings/import', 'Reading not found')):
                status, payload, headers, raw = self.request(
                    port, 'GET', path, cookie=cookie)
                self.assert_fixed_error(
                    status, payload, headers, 404, expected_error,
                    extra_forbidden=forbidden)
                status, payload, headers, raw = self.request(
                    port, 'GET', path)
                self.assert_fixed_error(
                    status, payload, headers, 401,
                    'Sign in with a pilot account to continue.',
                    extra_forbidden=forbidden)

            # Case-variant and custom methods on known routes return 405 with
            # accurate Allow; no auth/CSRF evaluation or data oracle.
            variants = ('get', 'Get', 'post', 'Post', 'put', 'Put',
                        'patch', 'Patch', 'delete', 'Delete', 'options',
                        'Options', 'head', 'Head', 'HEAD', 'trace', 'Trace',
                        'FOO', 'fOo')
            for method in variants:
                for path, expected_allow in (('/api/pilot/readings', 'GET, POST'),
                                             ('/api/pilot/audit', 'GET')):
                    for authenticated in (False, True):
                        status, payload, headers, raw = self.request(
                            port, method, path,
                            cookie=cookie if authenticated else '',
                            csrf=service.csrf if authenticated else '',
                            origin=base if authenticated else None,
                            body={'marker': SENTINEL})
                        if method == 'HEAD':
                            self.assertEqual(status, 405)
                            self.assertEqual(raw, '')
                            self.assertEqual(header_get(headers, 'Allow'),
                                             expected_allow)
                            self.assertIsNone(
                                header_get(headers, 'Set-Cookie'))
                            self.assertEqual(
                                header_get(headers, 'Content-Type'),
                                'application/json')
                            self.assertRegex(
                                header_get(headers, 'X-Request-ID') or '',
                                r'^[0-9a-f]{32}$')
                            self.assert_security_headers(headers)
                        else:
                            self.assert_fixed_error(
                                status, payload, headers, 405,
                                'Method not allowed',
                                extra_forbidden=forbidden,
                                expected_allow=expected_allow)
                            self.assert_safe_text(
                                raw, tenant_b=tenant_b, token_a=token_a)

        self.assertEqual(file_hashes(directory), before)
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(service.auth.verify_audit_chain()['ok'])
        self.assert_structured_logs(log_text.getvalue())

    def test_edge_paths_missing_slash_nonpilot_and_body_edges_actual_residuals(self):
        service, port, cookie, directory, tenant_b, token_a = \
            self.make_service('edges')
        base = f'http://127.0.0.1:{port}'
        before = file_hashes(directory)
        forbidden = (SENTINEL, tenant_b, token_a, EMAIL_A, EMAIL_B, PASSWORD,
                     TOKEN, SITE_A, SITE_B)
        log_text = io.StringIO()
        with redirect_stderr(log_text):
            # Missing trailing slash / non-pilot paths fall to the legacy demo
            # gate: 401 "Enter the demo access token" with or without pilot
            # credentials (actual residual, no Allow/leak/mutation).
            for path in ('/api/pilot', '/api/unknown'):
                for credentials in ('', cookie):
                    status, payload, headers, raw = self.request(
                        port, 'GET', path, cookie=credentials)
                    self.assert_fixed_error(
                        status, payload, headers, 401,
                        'Enter the demo access token',
                        extra_forbidden=forbidden)
                    self.assert_safe_text(raw, tenant_b=tenant_b,
                                          token_a=token_a)

            # DELETE non-pilot path returns 404 before auth when Origin/CSRF
            # pass; missing Origin/CSRF still yields 403.
            for credentials in ('', cookie):
                status, payload, headers, raw = self.request(
                    port, 'DELETE', '/api/health', cookie=credentials,
                    csrf=service.csrf, origin=base)
                self.assert_fixed_error(
                    status, payload, headers, 404, 'Not found',
                    extra_forbidden=forbidden)
            status, payload, headers, raw = self.request(
                port, 'DELETE', '/api/health', cookie=cookie)
            self.assert_fixed_error(
                status, payload, headers, 403,
                'Same-origin authorization required. Reload the page.',
                extra_forbidden=forbidden)

            # POST non-pilot path with a pilot cookie is rejected as a demo
            # boundary (not route execution), generic fixed body.
            status, payload, headers, raw = self.request(
                port, 'POST', '/api/health', cookie=cookie,
                csrf=service.csrf, origin=base, body={})
            self.assert_fixed_error(
                status, payload, headers, 401,
                'Pilot sessions cannot access demo APIs',
                extra_forbidden=forbidden)

            # Unknown POST with valid auth+headers but no JSON body returns
            # the bounded-body 400 before reaching route 404.
            status, payload, headers, raw = self.request(
                port, 'POST', '/api/pilot/does-not-exist', cookie=cookie,
                csrf=service.csrf, origin=base, body=None)
            self.assert_fixed_error(
                status, payload, headers, 400,
                'Send a bounded JSON body', extra_forbidden=forbidden)

            # GET /api/pilot/readings/import matches the reading-id path prefix
            # and reports "Reading not found" (actual residual wording).
            status, payload, headers, raw = self.request(
                port, 'GET', '/api/pilot/readings/import', cookie=cookie)
            self.assert_fixed_error(
                status, payload, headers, 404, 'Reading not found',
                extra_forbidden=forbidden)
            self.assert_safe_text(raw, tenant_b=tenant_b, token_a=token_a)

        self.assertEqual(file_hashes(directory), before)
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(service.auth.verify_audit_chain()['ok'])
        self.assert_structured_logs(log_text.getvalue())


if __name__ == '__main__':
    unittest.main()

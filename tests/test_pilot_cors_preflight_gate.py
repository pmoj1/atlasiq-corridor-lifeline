"""A596 (assignment A593) pilot CORS / OPTIONS preflight honesty gate.

Read-only audit first of the current backend implementation:
- ``mining_server.py`` has no ``do_OPTIONS`` handler. When no dev-origin
  allowlist is configured, ``OPTIONS`` on a known pilot route returns fixed
  JSON 405 ``{"error":"Method not allowed"}`` with the route's exact
  ``Allow`` header (A608) and no ``Access-Control-*`` headers.
- With ``cors_dev_origins`` configured (validated by ``parse_dev_origins``;
  loopback origins with explicit ports only; rejected with a public origin or
  cloud runtime), ``send_error`` routes ``OPTIONS`` to
  ``_handle_cors_preflight``: exact allowlisted origins get 204 with
  ``Access-Control-Allow-Origin``/``Allow-Credentials``/``Allow-Methods``/
  ``Allow-Headers``/``Max-Age``, ``Vary: Origin``, security headers and zero
  body; disallowed origins, methods or headers get 403 generic JSON;
  pilot-only blocked paths return 404 before CORS handling.
- ``reply()`` adds ``Vary: Origin`` on every ``/api/*`` response when an
  allowlist is configured, plus exact-origin ``Allow-Origin`` and
  ``Allow-Credentials: true`` only for allowlisted origins.

This gate asserts only actual behaviour with synthetic temp SQLite and local
in-process loopback; no server/doc/frontend edits are made. Honest gaps are
recorded in the DONE entry instead of changing backend code.
**NOT YET READY FOR PILOTS** retained.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

from corridor_lifeline.cloud_server import load_config
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.runtime_config import parse_dev_origins

TOKEN = 'x' * 32
PASSWORD = 'Synthetic-A596-Password-1'
DEV_ORIGIN = 'http://localhost:5173'
OTHER_DEV_ORIGIN = 'http://127.0.0.1:5173'
EMAIL = 'a596.operator@example.invalid'
EMAIL_B = 'a596.bravo@example.invalid'
SITE = 'synthetic-a596-site'
SITE_B = 'synthetic-a596-bravo-site'
SENTINEL = 'SYNTHETIC-A596-PREFLIGHT-SENTINEL@example.invalid'
ALLOWED_HEADERS = (
    'Accept, Content-Type, X-AtlasIQ-Token, '
    'X-AtlasIQ-Error-Envelope, X-Request-ID'
)
ALLOWED_METHODS = 'GET, POST, DELETE'
SECURITY_HEADER_CHECKS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Cache-Control': 'no-store',
    'X-Frame-Options': 'DENY',
}


def reading(site_id=SITE, measured_at='2024-01-01T00:00:00+00:00'):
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


def cors_subset(headers):
    return {key: value for key, value in headers.items()
            if key.lower().startswith('access-control-')
            or key.lower() == 'vary'}


def data_file_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir())
        if path.is_file()
    }


class PilotCorsPreflightGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a596-')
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

    def make_service(self, name, *, cors=(), pilot_only=False, second_tenant=False):
        directory = self.root / name
        service = MiningService(
            str(directory), TOKEN, pilot_only=pilot_only,
            cors_dev_origins=cors, auth_iterations=1000)
        tenant = service.auth.create_tenant('Synthetic A596 Tenant')
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        token, _principal = service.auth.authenticate(EMAIL, PASSWORD)
        service.pilot_store.insert_readings(
            tenant, [reading()], actor=EMAIL, source='manual')
        if second_tenant:
            tenant_b = service.auth.create_tenant('Synthetic A596 Bravo')
            service.auth.create_user(tenant_b, EMAIL_B, PASSWORD, 'member')
            service.pilot_store.insert_readings(
                tenant_b, [reading(SITE_B)], actor=EMAIL_B, source='manual')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(
            target=server.serve_forever, daemon=True)
        thread.start()
        self.resources.append((server, thread, service))
        return service, server.server_port, f'atlasiq_pilot_session={token}', directory

    def request(self, port, method, path, *, headers=None, body=None):
        headers = dict(headers or {})
        host = headers.pop('Host', f'127.0.0.1:{port}')
        payload = body
        if isinstance(body, dict):
            payload = json.dumps(body).encode('utf-8')
            headers.setdefault('Content-Type', 'application/json')
        if isinstance(payload, str):
            payload = payload.encode('utf-8')
        if payload is not None:
            headers['Content-Length'] = str(len(payload))
        connection = HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            connection.putrequest(
                method, path, skip_host=True, skip_accept_encoding=True)
            connection.putheader('Host', host)
            for key, value in headers.items():
                connection.putheader(key, str(value))
            connection.endheaders(payload)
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

    def assert_security_headers(self, headers, *, office=False):
        for name, expected in SECURITY_HEADER_CHECKS.items():
            if name == 'X-Frame-Options':
                expected = 'SAMEORIGIN' if office else 'DENY'
            self.assertEqual(header_get(headers, name), expected, name)
        self.assertRegex(header_get(headers, 'X-Request-ID') or '',
                         r'^[0-9a-f]{32}$')
        self.assertIn('default-src \'self\'',
                      header_get(headers, 'Content-Security-Policy') or '')
        self.assertIn('camera=()',
                      header_get(headers, 'Permissions-Policy') or '')
        self.assertIsNone(header_get(headers, 'Strict-Transport-Security'))

    def assert_error_only(self, payload, status, headers, expected_error=None):
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['request_id'],
                         header_get(headers, 'X-Request-ID'))
        if expected_error is not None:
            self.assertEqual(payload['error'], expected_error)
        self.assertNotIn('items', payload)
        self.assertNotIn('auth_entries', payload)

    def assert_no_extra_cors_headers(self, headers):
        for forbidden in ('Access-Control-Expose-Headers',
                          'Access-Control-Allow-Private-Network',
                          'Access-Control-Request-Method',
                          'Access-Control-Request-Headers', 'Allow'):
            self.assertIsNone(header_get(headers, forbidden), forbidden)

    def test_cors_disabled_default_and_config_rejections(self):
        service, port, cookie, directory = self.make_service('disabled', cors=())
        before = data_file_hashes(directory)
        for method, path, allow in (('GET', '/api/pilot/audit', 'GET'),
                                    ('POST', '/api/pilot/readings',
                                     'GET, POST'),
                                    ('GET', '/api/pilot/session', 'GET'),
                                    ('GET', '/api/health', 'GET'),
                                    ('GET', '/api/ready', 'GET')):
            for origin in (DEV_ORIGIN, 'https://evil.test', None):
                headers = {
                    'Access-Control-Request-Method': method,
                    'Access-Control-Request-Headers': 'content-type, x-atlasiq-token',
                }
                if origin:
                    headers['Origin'] = origin
                status, payload, response_headers, raw = self.request(
                    port, 'OPTIONS', path, headers=headers,
                    body={'marker': SENTINEL})
                self.assertEqual(status, 405, (path, origin))
                self.assertEqual(
                    header_get(response_headers, 'Allow'), allow)
                self.assert_error_only(payload, status, response_headers,
                                       'Method not allowed')
                self.assertEqual(cors_subset(response_headers), {})
                self.assertIsNone(header_get(response_headers, 'Vary'))
                self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
                self.assert_security_headers(response_headers)
                self.assert_not_in_markers(raw)
                self.assertNotIn(DEV_ORIGIN, raw)
        self.assertEqual(data_file_hashes(directory), before)

        # Config rejects wildcard/non-loopback/path/duplicate origins and
        # public-origin/cloud dev-CORS combinations before creating files.
        bad_values = (
            '*', 'http://localhost', 'http://localhost:5173/path',
            'https://user@localhost:5173', 'http://localhost:5173/',
            'http://localhost:5173,http://localhost:5173',
            'http://example.com:5173', 'ftp://localhost:5173',
            'http://localhost:0', 'http://localhost:65536',
            'http://localhost:5173,http://localhost:5174,'
            'http://localhost:5175,http://localhost:5176,'
            'http://localhost:5177,http://localhost:5178,'
            'http://localhost:5179,http://localhost:5180,'
            'http://localhost:5181',
        )
        for value in bad_values:
            with self.subTest(bad_origin=value):
                with self.assertRaises(ValueError):
                    parse_dev_origins(value)
        self.assertEqual(
            parse_dev_origins(
                'http://localhost:5173,http://127.0.0.1:5173,https://[::1]:8443'),
            (DEV_ORIGIN, OTHER_DEV_ORIGIN, 'https://[::1]:8443'))
        for index, kwargs in enumerate((
                {'public_origin': 'https://pilot.example.invalid',
                 'cors_dev_origins': (DEV_ORIGIN,)},
                {'cors_dev_origins': ('*',)},
                {'cors_dev_origins': ('https://evil.example:443',)},
                {'cors_dev_origins': ('http://localhost:5173/path',)})):
            bad_dir = self.root / f'rejected-{index}'
            with self.subTest(config=kwargs):
                with self.assertRaises(ValueError):
                    MiningService(str(bad_dir), TOKEN, auth_iterations=1000,
                                  **kwargs)
                self.assertFalse(bad_dir.exists() and list(bad_dir.iterdir()))
        with self.assertRaises(ValueError):
            load_config({
                'RENDER_EXTERNAL_URL': 'https://pilot.onrender.com',
                'ATLASIQ_ACCESS_TOKEN': TOKEN,
                'ATLASIQ_CORS_DEV_ORIGINS': DEV_ORIGIN,
            })
        self.assertTrue(cookie.startswith('atlasiq_pilot_session='))
        self.assertIsNotNone(service.data_dir)

    def assert_not_in_markers(self, text):
        for marker in (SENTINEL, PASSWORD, TOKEN):
            self.assertNotIn(marker, text)

    def test_allowlisted_preflight_success_rejections_and_no_mutation(self):
        service, port, cookie, directory = self.make_service(
            'enabled', cors=(DEV_ORIGIN, OTHER_DEV_ORIGIN))
        before = data_file_hashes(directory)
        success_cases = (
            ('GET', '/api/pilot/audit', DEV_ORIGIN, 'GET', None, None),
            ('POST', '/api/pilot/readings', DEV_ORIGIN, 'POST',
             'content-type, x-atlasiq-token', None),
            ('DELETE', '/api/pilot/sites/synthetic-a596-site/readings',
             DEV_ORIGIN, 'DELETE',
             'accept, x-request-id, x-atlasiq-error-envelope', None),
            ('GET', '/api/pilot/export.csv', OTHER_DEV_ORIGIN, 'GET', None,
             cookie),
            ('POST', '/api/health', DEV_ORIGIN, 'POST', None, None),
            ('DELETE', '/api/ready', DEV_ORIGIN, 'DELETE', None, None),
            ('OPTIONS', '/api/pilot/readings', DEV_ORIGIN, None, None, None),
            ('POST', '/api/pilot/readings', DEV_ORIGIN, 'post',
             ' Content-Type , X-AtlasIQ-Token ', None),
            ('GET', '/api/pilot/audit', DEV_ORIGIN, 'GET', '',
             'atlasiq_pilot_session=invalid-synthetic'),
        )
        for index, (method, path, origin, requested_method,
                    requested_headers, request_cookie) in enumerate(success_cases):
            headers = {'Origin': origin,
                       'Access-Control-Request-Method': requested_method}
            if requested_method is None:
                headers.pop('Access-Control-Request-Method')
            if requested_headers is not None:
                headers['Access-Control-Request-Headers'] = requested_headers
            if request_cookie:
                headers['Cookie'] = request_cookie
            if index == len(success_cases) - 1:
                body = {'marker': SENTINEL}
            else:
                body = None
            with self.subTest(success=index, path=path, method=method,
                              origin=origin):
                status, payload, response_headers, raw = self.request(
                    port, 'OPTIONS', path, headers=headers, body=body)
                self.assertEqual(status, 204, (path, origin, raw[:200]))
                self.assertEqual(raw, '')
                self.assertEqual(header_get(response_headers, 'Content-Length'), '0')
                self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
                self.assertEqual(cors_subset(response_headers), {
                    'Vary': 'Origin',
                    'Access-Control-Allow-Origin': origin,
                    'Access-Control-Allow-Credentials': 'true',
                    'Access-Control-Allow-Methods': ALLOWED_METHODS,
                    'Access-Control-Allow-Headers': ALLOWED_HEADERS,
                    'Access-Control-Max-Age': '600',
                })
                self.assert_security_headers(response_headers)
                self.assert_no_extra_cors_headers(response_headers)
                self.assertNotIn('*', json.dumps(cors_subset(response_headers)))
                self.assert_not_in_markers(raw)

        rejection_cases = (
            ('disallowed-origin', 'https://evil.test', 'POST', None, 403,
             'CORS origin not allowed',
             {'Vary': 'Origin'}),
            ('wrong-port-origin', 'http://localhost:5174', 'POST', None, 403,
             'CORS origin not allowed', {'Vary': 'Origin'}),
            ('trailing-slash-origin', DEV_ORIGIN + '/', 'POST', None, 403,
             'CORS origin not allowed', {'Vary': 'Origin'}),
            ('null-origin', 'null', 'POST', None, 403,
             'CORS origin not allowed', {'Vary': 'Origin'}),
            ('no-origin', None, 'POST', None, 403,
             'CORS origin not allowed', {'Vary': 'Origin'}),
            ('empty-method', DEV_ORIGIN, '', None, 403,
             'CORS method not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('put-method', DEV_ORIGIN, 'PUT', None, 403,
             'CORS method not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('patch-method', DEV_ORIGIN, 'PATCH', None, 403,
             'CORS method not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('options-method', DEV_ORIGIN, 'OPTIONS', None, 403,
             'CORS method not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('head-method', DEV_ORIGIN, 'HEAD', None, 403,
             'CORS method not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('bad-header-auth', DEV_ORIGIN, 'POST', 'authorization', 403,
             'CORS header not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('bad-header-custom', DEV_ORIGIN, 'POST', 'x-custom-header', 403,
             'CORS header not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('bad-header-trailing-comma', DEV_ORIGIN, 'POST',
             'content-type,', 403, 'CORS header not allowed',
             {'Vary': 'Origin',
              'Access-Control-Allow-Origin': DEV_ORIGIN,
              'Access-Control-Allow-Credentials': 'true'}),
            ('non-api-path', DEV_ORIGIN, 'GET', None, 403,
             'CORS origin not allowed', None),
        )
        for label, origin, requested_method, requested_headers, expected_status, expected_error, expected_cors in rejection_cases:
            path = '/pilot' if label == 'non-api-path' else '/api/pilot/readings'
            headers = {}
            if origin is not None:
                headers['Origin'] = origin
            if requested_method is not None:
                headers['Access-Control-Request-Method'] = requested_method
            if requested_headers is not None:
                headers['Access-Control-Request-Headers'] = requested_headers
            with self.subTest(rejection=label):
                status, payload, response_headers, raw = self.request(
                    port, 'OPTIONS', path, headers=headers,
                    body={'marker': SENTINEL})
                self.assertEqual(status, expected_status, (label, payload))
                self.assert_error_only(payload, status, response_headers,
                                       expected_error)
                self.assertEqual(cors_subset(response_headers),
                                 expected_cors or {},
                                 label)
                self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
                self.assert_security_headers(response_headers)
                self.assert_no_extra_cors_headers(response_headers)
                self.assert_not_in_markers(raw)
                for marker in (EMAIL, EMAIL_B, SITE, SITE_B):
                    self.assertNotIn(marker, raw)

        # Invalid Host is checked before CORS preflight handling; allowed
        # origin still gets Allow-Origin/Allow-Credentials on the generic 403.
        for origin, expected_cors in (
                (DEV_ORIGIN, {'Vary': 'Origin',
                              'Access-Control-Allow-Origin': DEV_ORIGIN,
                              'Access-Control-Allow-Credentials': 'true'}),
                ('https://evil.test', {'Vary': 'Origin'})):
            status, payload, response_headers, raw = self.request(
                port, 'OPTIONS', '/api/pilot/readings',
                headers={'Host': 'evil.example.com',
                         'Origin': origin,
                         'Access-Control-Request-Method': 'POST'},
                body={'marker': SENTINEL})
            self.assertEqual(status, 403)
            self.assert_error_only(payload, status, response_headers,
                                   'Host not allowed')
            self.assertEqual(cors_subset(response_headers), expected_cors)
            self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
            self.assert_security_headers(response_headers)
            self.assert_no_extra_cors_headers(response_headers)
            self.assert_not_in_markers(raw)

        # Preflight matrix (including bodies/query markers) never mutates any
        # data file and never leaks marker/tenant/secrets to the captured log.
        log_text = io.StringIO()
        with redirect_stderr(log_text):
            for path in ('/api/pilot/audit', '/api/pilot/readings',
                         '/api/pilot/export.csv', '/api/health', '/api/ready'):
                self.request(
                    port, 'OPTIONS', path,
                    headers={'Origin': DEV_ORIGIN,
                             'Access-Control-Request-Method': 'POST',
                             'Access-Control-Request-Headers':
                                 'content-type, x-atlasiq-token'},
                    body={'marker': SENTINEL})
            status, _payload, _headers, _raw = self.request(
                port, 'OPTIONS', '/api/pilot/readings',
                headers={'Origin': 'https://evil.test',
                         'Access-Control-Request-Method': 'POST'},
                body={'marker': SENTINEL})
            self.assertEqual(status, 403)
        self.assertEqual(data_file_hashes(directory), before)
        self.assert_not_in_markers(log_text.getvalue())
        self.assertNotIn(EMAIL, log_text.getvalue())
        self.assertIn('"error_class": "Forbidden"', log_text.getvalue())

    def test_actual_responses_keep_auth_csrf_and_origin_boundaries(self):
        service, port, cookie, directory = self.make_service(
            'responses', cors=(DEV_ORIGIN,), second_tenant=True)
        before = data_file_hashes(directory)
        allowed_cors = {
            'Vary': 'Origin',
            'Access-Control-Allow-Origin': DEV_ORIGIN,
            'Access-Control-Allow-Credentials': 'true',
        }
        # Unauthenticated allowed-origin GET: generic 401 with CORS headers,
        # no tenant rows, no Set-Cookie, no mutation.
        status, payload, headers, raw = self.request(
            port, 'GET', '/api/pilot/audit', headers={'Origin': DEV_ORIGIN})
        self.assertEqual(status, 401)
        self.assert_error_only(payload, status, headers,
                               'Sign in with a pilot account to continue.')
        self.assertEqual(cors_subset(headers), allowed_cors)
        self.assert_no_extra_cors_headers(headers)
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assert_security_headers(headers)
        for marker in (EMAIL, EMAIL_B, SITE, SITE_B, PASSWORD, TOKEN, SENTINEL):
            self.assertNotIn(marker, raw)
        self.assertEqual(data_file_hashes(directory), before)

        # Disallowed origin unauthenticated GET: same 401/data-free body but
        # only Vary: Origin (no Allow-Origin/Allow-Credentials).
        status, payload, headers, raw = self.request(
            port, 'GET', '/api/pilot/audit', headers={'Origin': 'https://evil.test'})
        self.assertEqual(status, 401)
        self.assert_error_only(payload, status, headers,
                               'Sign in with a pilot account to continue.')
        self.assertEqual(cors_subset(headers), {'Vary': 'Origin'})
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assert_security_headers(headers)

        # Authenticated allowed-origin GET returns own-tenant data only and
        # exact CORS headers; no foreign/tenant-other markers or secrets.
        status, payload, headers, raw = self.request(
            port, 'GET', '/api/pilot/audit?limit=500',
            headers={'Origin': DEV_ORIGIN, 'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertEqual(cors_subset(headers), allowed_cors)
        self.assert_no_extra_cors_headers(headers)
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assert_security_headers(headers)
        self.assertTrue(payload['items'])
        self.assertTrue(payload['auth_entries'])
        own_tenant = payload['items'][0]['tenant_id']
        self.assertTrue(all(item['tenant_id'] == own_tenant
                            for item in payload['items']))
        self.assertTrue(all(entry['tenant_id'] == own_tenant
                            for entry in payload['auth_entries']))
        for marker in (EMAIL_B, SITE_B, PASSWORD, TOKEN, SENTINEL):
            self.assertNotIn(marker, raw)

        # Actual raw HTTP GET with disallowed Origin is still 200 with own
        # data but no Allow-Origin/Allow-Credentials (browser-enforced CORS).
        status, payload, headers, raw = self.request(
            port, 'GET', '/api/pilot/audit?limit=500',
            headers={'Origin': 'https://evil.test', 'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertEqual(cors_subset(headers), {'Vary': 'Origin'})
        self.assert_no_extra_cors_headers(headers)
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        for marker in (EMAIL_B, SITE_B, PASSWORD, TOKEN, SENTINEL):
            self.assertNotIn(marker, raw)

        # Write boundary: disallowed origin, then missing CSRF on allowed
        # origin, both reject generically with no mutation; allowed origin
        # plus valid CSRF still requires the session cookie and commits.
        state_before = data_file_hashes(directory)
        for origin, csrf, expected_status, expected_cors in (
                ('https://evil.test', service.csrf, 403, {'Vary': 'Origin'}),
                (DEV_ORIGIN, '', 403, allowed_cors)):
            headers = {'Origin': origin, 'Cookie': cookie,
                       'Content-Type': 'application/json',
                       'X-AtlasIQ-Token': csrf}
            status, payload, response_headers, raw = self.request(
                port, 'POST', '/api/pilot/readings', headers=headers,
                body=reading('synthetic-a596-rejected-site'))
            self.assertEqual(status, expected_status, payload)
            self.assert_error_only(payload, status, response_headers)
            self.assertEqual(cors_subset(response_headers), expected_cors)
            self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
            self.assert_security_headers(response_headers)
            for marker in (EMAIL, EMAIL_B, SITE, SITE_B, PASSWORD, TOKEN,
                           SENTINEL):
                self.assertNotIn(marker, raw)
            self.assertEqual(data_file_hashes(directory), state_before)

        status, payload, headers, raw = self.request(
            port, 'POST', '/api/pilot/readings',
            headers={'Origin': DEV_ORIGIN, 'Cookie': cookie,
                     'Content-Type': 'application/json',
                     'X-AtlasIQ-Token': service.csrf},
            body=reading('synthetic-a596-allowed-site',
                         '2024-01-01T02:00:00+00:00'))
        self.assertEqual(status, 201, payload)
        self.assertEqual(cors_subset(headers), allowed_cors)
        self.assert_no_extra_cors_headers(headers)
        self.assertIn('reading', payload)
        self.assertIsNotNone(payload.get('audit'))
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(service.auth.verify_audit_chain()['ok'])
        self.assertNotIn(SENTINEL, raw)

        # OPTIONS preflight never requires auth: valid, invalid and absent
        # cookies all get identical 204 without Set-Cookie or state change.
        after_post = data_file_hashes(directory)
        for cookie_value in (None, cookie, 'atlasiq_pilot_session=invalid'):
            headers = {'Origin': DEV_ORIGIN,
                       'Access-Control-Request-Method': 'POST',
                       'Access-Control-Request-Headers':
                           'content-type, x-atlasiq-token'}
            if cookie_value:
                headers['Cookie'] = cookie_value
            status, payload, response_headers, raw = self.request(
                port, 'OPTIONS', '/api/pilot/readings', headers=headers)
            self.assertEqual(status, 204)
            self.assertEqual(raw, '')
            self.assertEqual(cors_subset(response_headers), {
                'Vary': 'Origin',
                'Access-Control-Allow-Origin': DEV_ORIGIN,
                'Access-Control-Allow-Credentials': 'true',
                'Access-Control-Allow-Methods': ALLOWED_METHODS,
                'Access-Control-Allow-Headers': ALLOWED_HEADERS,
                'Access-Control-Max-Age': '600',
            })
            self.assertIsNone(header_get(response_headers, 'Set-Cookie'))
        self.assertEqual(data_file_hashes(directory), after_post)

    def test_pilot_only_blocked_paths_precede_cors_and_no_wildcard(self):
        service, port, cookie, directory = self.make_service(
            'pilot-only', cors=(DEV_ORIGIN,), pilot_only=True)
        before = data_file_hashes(directory)
        allowed_cors = {
            'Vary': 'Origin',
            'Access-Control-Allow-Origin': DEV_ORIGIN,
            'Access-Control-Allow-Credentials': 'true',
        }
        for path in ('/api/v1/sites', '/api/mining/demo'):
            status, payload, headers, raw = self.request(
                port, 'OPTIONS', path,
                headers={'Origin': DEV_ORIGIN,
                         'Access-Control-Request-Method': 'GET'})
            self.assertEqual(status, 404, path)
            self.assert_error_only(payload, status, headers, 'Not found')
            self.assertEqual(cors_subset(headers), allowed_cors)
            self.assert_security_headers(headers)
            self.assert_no_extra_cors_headers(headers)
            self.assert_not_in_markers(raw)
        for path, expected_cors in (
                ('/api/v1/sites', {'Vary': 'Origin'}),
                ('/api/mining/demo', {'Vary': 'Origin'}),
                ('/api/login', {'Vary': 'Origin'}),
                ('/office/', {})):
            status, payload, headers, raw = self.request(
                port, 'OPTIONS', path,
                headers={'Origin': 'https://evil.test',
                         'Access-Control-Request-Method': 'GET'})
            self.assertEqual(status, 404, path)
            self.assert_error_only(payload, status, headers, 'Not found')
            self.assertEqual(cors_subset(headers), expected_cors, path)
            self.assertIsNone(header_get(headers, 'Set-Cookie'))
            self.assert_security_headers(headers, office=(path == '/office/'))
            self.assert_not_in_markers(raw)
        for path, expected_cors in (('/office/', {}),
                                    ('/api/login', allowed_cors)):
            status, payload, headers, raw = self.request(
                port, 'OPTIONS', path,
                headers={'Origin': DEV_ORIGIN,
                         'Access-Control-Request-Method': 'GET'})
            self.assertEqual(status, 404, path)
            self.assert_error_only(payload, status, headers, 'Not found')
            self.assertEqual(cors_subset(headers), expected_cors, path)
            self.assert_security_headers(headers, office=(path == '/office/'))
            self.assert_no_extra_cors_headers(headers)
        # Allowlisted pilot route still gets 204 preflight under pilot_only.
        status, payload, headers, raw = self.request(
            port, 'OPTIONS', '/api/pilot/session',
            headers={'Origin': DEV_ORIGIN,
                     'Access-Control-Request-Method': 'GET'})
        self.assertEqual(status, 204)
        self.assertEqual(raw, '')
        self.assertEqual(cors_subset(headers), {
            **allowed_cors,
            'Access-Control-Allow-Methods': ALLOWED_METHODS,
            'Access-Control-Allow-Headers': ALLOWED_HEADERS,
            'Access-Control-Max-Age': '600',
        })
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assert_security_headers(headers)
        self.assert_no_extra_cors_headers(headers)
        self.assertEqual(data_file_hashes(directory), before)
        self.assertTrue(cookie.startswith('atlasiq_pilot_session='))
        self.assertIsNotNone(service.pilot_only)


if __name__ == '__main__':
    unittest.main()

"""A546: pilot-gate HTTP security-header hardening proof.

Read-only audit first of ``corridor_lifeline/mining_server.py`` response
handling: ``Handler.security_headers`` / ``reply`` / ``send_error`` already
set exact Cache-Control no-store, X-Content-Type-Options nosniff,
Referrer-Policy no-referrer, Permissions-Policy, X-Frame-Options DENY,
Content-Security-Policy (frame-ancestors 'none'), X-Request-ID and Server
AtlasIQ for pilot API responses. HSTS is intentionally absent on plain-HTTP
local origin (``public_origin`` empty); this test asserts that honestly
rather than inventing it. No server fix is needed by this gate.

Synthetic local in-process pilot-only server with two synthetic tenants and
temp SQLite only; no real customers, roads, suppliers, contacts, secrets,
email, buyer contact, deployment, provider/LLM calls, package installs or live
network. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import io
import json
import re
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'k' * 32
EMAIL_A = 'synthetic.a546.alpha@example.invalid'
EMAIL_B = 'synthetic.a546.bravo@example.invalid'
PASSWORD_A = 'synthetic-a546-alpha-password-1'
PASSWORD_B = 'synthetic-a546-bravo-password-2'
SITE_A = 'synthetic-a546-alpha-site'
SITE_B = 'synthetic-a546-bravo-site'
SITE_A_POST = 'synthetic-a546-alpha-post-site'
SECRET_QUERY = 'SYNTHETIC-A546-QUERY-SECRET-MARKER'
SECRET_BODY = 'SYNTHETIC-A546-BODY-SECRET-MARKER'
SECRET_PATH = 'SYNTHETIC-A546PATHMARKER'
HEX32 = re.compile(r'^[0-9a-f]{32}$')

EXPECTED_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "connect-src 'self' https://tiles.openfreemap.org; worker-src 'self'; "
    "img-src 'self' data: https://tiles.openfreemap.org; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
EXPECTED_PERMISSIONS = (
    'accelerometer=(), autoplay=(), camera=(), geolocation=(), '
    'gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()'
)
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'SELECT * FROM',
)


class PilotHttpSecurityHeadersGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a546-')
        cls.service = MiningService(
            cls.tmp.name, TOKEN, pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant_a = cls.service.auth.create_tenant(
            'Synthetic A546 Alpha Operator')
        cls.tenant_b = cls.service.auth.create_tenant(
            'Synthetic A546 Bravo Operator')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.cookie_a = cls._login(EMAIL_A, PASSWORD_A)
        cls.cookie_b = cls._login(EMAIL_B, PASSWORD_B)
        measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).replace(microsecond=0).isoformat()
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [cls.reading_body(SITE_A, measured_at)],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [cls.reading_body(SITE_B, measured_at)],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
        cls.tenant_markers = (
            cls.tenant_a, cls.tenant_b,
            EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
            SITE_A, SITE_B, cls.reading_a, cls.reading_b,
            TOKEN, cls.service.csrf,
            cls.cookie_a, cls.cookie_b,
            SECRET_QUERY, SECRET_BODY, SECRET_PATH,
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def _login(cls, email, password):
        request = Request(
            cls.base + '/api/pilot/login',
            data=json.dumps({'email': email, 'password': password}).encode(),
            headers={
                'Origin': cls.base,
                'X-AtlasIQ-Token': cls.service.csrf,
                'Content-Type': 'application/json',
            },
            method='POST')
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            raise AssertionError(f'login failed for {email}: {exc.code}')
        payload = response.read()
        if response.status != 200:
            raise AssertionError(f'login failed for {email}: {payload!r}')
        return response.headers['Set-Cookie'].split(';', 1)[0]

    def setUp(self):
        self.log_chunks = []

    @staticmethod
    def reading_body(site_id, measured_at):
        return {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def raw_request(self, method, path, *, body=None, raw_body=None,
                    cookie='', headers=None, with_csrf=True,
                    content_type='application/json'):
        request_headers = {'Origin': self.base}
        if with_csrf:
            request_headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if raw_body is not None:
            data = raw_body
            if content_type:
                request_headers.setdefault('Content-Type', content_type)
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            if content_type:
                request_headers.setdefault('Content-Type', content_type)
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(
            self.base + path, data=data, headers=request_headers,
            method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content = response.headers.get('Content-Type') or ''
        if raw and 'json' in content:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return response.status, payload, response.headers, raw

    def call(self, method, path, **kwargs):
        log = io.StringIO()
        with redirect_stderr(log):
            result = self.raw_request(method, path, **kwargs)
        self.log_chunks.append(log.getvalue())
        return result

    def assert_security_headers(self, headers, *, content_type='application/json',
                                 allow_cookie=False):
        self.assertEqual(headers.get_all('Cache-Control'), ['no-store'])
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(headers.get('Content-Security-Policy'), EXPECTED_CSP)
        self.assertEqual(headers.get('Permissions-Policy'),
                         EXPECTED_PERMISSIONS)
        self.assertIsNone(headers.get('Strict-Transport-Security'))
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertRegex(headers.get('X-Request-ID') or '', HEX32)
        if content_type is not None:
            self.assertEqual(headers.get('Content-Type'), content_type)
        if allow_cookie:
            self.assertIn('Set-Cookie', headers)
        else:
            self.assertIsNone(headers.get('Set-Cookie'))

    def assert_no_markers(self, value, markers, *, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, ensure_ascii=False, default=str)
        for marker in (*markers, *extra, *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def assert_error_no_leak(self, response):
        status, payload, headers, raw = response
        self.assertIsInstance(payload, dict)
        self.assertIn('error', payload)
        self.assertIn('request_id', payload)
        self.assert_no_markers(payload, self.tenant_markers)
        self.assert_no_markers(raw.decode('utf-8', errors='replace'),
                               self.tenant_markers)
        self.assert_no_markers('\n'.join(
            f'{key}: {value}' for key, value in headers.items()),
            self.tenant_markers)
        self.assert_no_markers(self.log_chunks[-1], self.tenant_markers)

    def test_public_login_and_authenticated_success_headers_exact(self):
        self.assertTrue(self.base.startswith('http://127.0.0.1:'))
        self.assertEqual(self.service.public_origin, '')
        status, payload, headers, _raw = self.call('GET', '/api/health')
        self.assertEqual(status, 200, payload)
        self.assert_security_headers(headers)

        # Login sets a session cookie, but response itself is still no-store
        # with the same exact hardening headers and never leaks the password.
        status, payload, headers, raw = self.call(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A}, cookie='')
        self.assertEqual(status, 200, payload)
        self.assert_security_headers(headers, allow_cookie=True)
        self.assertIn('atlasiq_pilot_session=', headers.get('Set-Cookie', ''))
        self.assertNotIn(PASSWORD_A, raw.decode('utf-8'))
        self.assertNotIn(PASSWORD_B, raw.decode('utf-8'))

        # Authenticated own-tenant GETs, CSV export, POST create and DELETE
        # success surfaces all carry exact headers/no-store and no Set-Cookie.
        success_cases = (
            ('GET', '/api/pilot/session', self.cookie_a, None,
             'application/json', None, None),
            ('GET', '/api/pilot/sites', self.cookie_a, None,
             'application/json', SITE_A, SITE_B),
            ('GET', '/api/pilot/readings', self.cookie_a, None,
             'application/json', SITE_A, SITE_B),
            ('GET', f'/api/pilot/readings/{self.reading_a}', self.cookie_a,
             None, 'application/json', SITE_A, SITE_B),
            ('GET', '/api/pilot/audit', self.cookie_a, None,
             'application/json', EMAIL_A, EMAIL_B),
            ('GET', '/api/pilot/export.csv', self.cookie_a, None,
             'text/csv; charset=utf-8', SITE_A, SITE_B),
            ('GET', '/api/pilot/agents', self.cookie_a, None,
             'application/json', self.tenant_a, self.tenant_b),
            ('GET', '/api/pilot/operator-summary', self.cookie_a, None,
             'application/json', self.tenant_a, self.tenant_b),
        )
        for method, path, cookie, body, content_type, own, foreign in success_cases:
            with self.subTest(method=method, path=path):
                status, payload, headers, raw = self.call(
                    method, path, cookie=cookie, body=body)
                self.assertEqual(status, 200, payload)
                self.assert_security_headers(
                    headers, content_type=content_type)
                text = (raw.decode('utf-8') if isinstance(payload, bytes)
                        else json.dumps(payload, sort_keys=True))
                if own:
                    self.assertIn(own, text)
                if foreign:
                    self.assertNotIn(foreign, text)
                self.assert_no_markers(raw.decode('utf-8'), STACK_MARKERS)

        status, payload, headers, _raw = self.call(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(
                SITE_A_POST,
                datetime.now(timezone.utc).replace(microsecond=0).isoformat()))
        self.assertEqual(status, 201, payload)
        self.assert_security_headers(headers)
        self.assertIn(SITE_A_POST, json.dumps(payload))
        self.assertNotIn(SITE_B, json.dumps(payload))

        encoded_site = quote(SITE_A_POST, safe='')
        status, payload, headers, _raw = self.call(
            'DELETE', f'/api/pilot/sites/{encoded_site}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_A_POST})
        self.assertEqual(status, 200, payload)
        self.assert_security_headers(headers)
        self.assertEqual(payload.get('status'), 'deleted')
        self.assertNotIn(SITE_B, json.dumps(payload))

        # Plain HTTP has no invented HSTS header; security policy is still
        # exact and no-store on every response above.
        self.assertNotIn('Strict-Transport-Security', headers)
        self.assert_no_markers(
            '\n'.join(self.log_chunks),
            (TOKEN, PASSWORD_A, PASSWORD_B, EMAIL_A, EMAIL_B,
             SITE_A, SITE_B, SITE_A_POST))

    def test_authenticated_tenant_data_isolation_with_no_store_headers(self):
        foreign_markers_a = (self.tenant_b, EMAIL_B, SITE_B, self.reading_b)
        foreign_markers_b = (self.tenant_a, EMAIL_A, SITE_A, self.reading_a)
        for cookie, own_site, own_reading, own_tenant, foreign in (
                (self.cookie_a, SITE_A, self.reading_a, self.tenant_a,
                 foreign_markers_a),
                (self.cookie_b, SITE_B, self.reading_b, self.tenant_b,
                 foreign_markers_b)):
            with self.subTest(tenant=own_tenant):
                for path in (
                        '/api/pilot/session', '/api/pilot/sites',
                        '/api/pilot/readings',
                        f'/api/pilot/readings/{own_reading}',
                        '/api/pilot/export.csv', '/api/pilot/audit'):
                    status, payload, headers, raw = self.call(
                        'GET', path, cookie=cookie)
                    self.assertEqual(status, 200, (path, payload))
                    self.assert_security_headers(
                        headers,
                        content_type=('text/csv; charset=utf-8'
                                      if path.endswith('.csv')
                                      else 'application/json'))
                    text = raw.decode('utf-8')
                    if path.endswith('export.csv'):
                        self.assertIn(own_site, text)
                    elif path in (
                            '/api/pilot/sites', '/api/pilot/readings',
                            f'/api/pilot/readings/{own_reading}'):
                        self.assertIn(own_site, text)
                    if path == '/api/pilot/session':
                        self.assertIn(own_tenant, text)
                    for marker in foreign:
                        self.assertNotIn(marker, text, (path, marker))
                    self.assertEqual(headers.get('Cache-Control'), 'no-store')

    def test_error_responses_same_headers_and_no_tenant_or_secret_leak(self):
        error_cases = (
            ('401_unauthenticated', 'GET', '/api/pilot/readings',
             {'cookie': ''}, 401),
            ('403_host', 'GET', '/api/pilot/readings',
             {'cookie': self.cookie_a, 'headers': {'Host': 'evil.invalid'}},
             403),
            ('403_missing_csrf', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'body': self.reading_body(SITE_A_POST,
                                        datetime.now(timezone.utc).isoformat()),
              'with_csrf': False}, 403),
            ('404_foreign_reading', 'GET',
             f'/api/pilot/readings/{self.reading_b}',
             {'cookie': self.cookie_a}, 404),
            ('404_foreign_site_runway', 'GET',
             f'/api/pilot/sites/{SITE_B}/runway',
             {'cookie': self.cookie_a}, 404),
            ('404_unknown_route', 'GET', f'/api/pilot/{SECRET_PATH}',
             {'cookie': self.cookie_a}, 404),
            ('422_invalid_limit_with_query_secret', 'GET',
             f'/api/pilot/readings?limit=0&probe={SECRET_QUERY}',
             {'cookie': self.cookie_a}, 422),
            ('400_malformed_json_with_secret', 'POST',
             '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'raw_body': b'{"site_id": "' + SECRET_BODY.encode() + b'"',
              'content_type': 'application/json'}, 400),
            ('405_unsupported_method', 'PUT', '/api/pilot/readings',
             {'cookie': self.cookie_a}, 405),
        )
        for label, method, path, kwargs, expected_status in error_cases:
            with self.subTest(label=label):
                status, payload, headers, _raw = self.call(
                    method, path, **kwargs)
                self.assertEqual(status, expected_status, (label, payload))
                # A608: exact Allow only on the known-route 405 case.
                self.assertEqual(
                    headers.get('Allow'),
                    'GET, POST' if expected_status == 405 else None, label)
                self.assert_security_headers(headers)
                self.assert_error_no_leak(
                    (status, payload, headers, _raw))

        # Error headers are exactly the same policy/header set as success
        # responses, and no error body/log leaked any synthetic tenant secret.
        self.assertNotIn('Set-Cookie', self.call(
            'GET', '/api/pilot/readings')[2])

    def test_plain_http_hsts_absence_is_honest_and_policy_is_not_invented(self):
        status, payload, headers, raw = self.call(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assert_security_headers(headers)
        self.assertNotIn('Strict-Transport-Security', headers)
        self.assertIn('frame-ancestors \'none\'', headers['Content-Security-Policy'])
        self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-eval', headers['Content-Security-Policy'])
        # Do not claim HSTS or an HTTPS deployment from this plain-HTTP test.
        self.assertFalse(self.service.public_origin.startswith('https://'))
        self.assertIsNone(headers.get('Strict-Transport-Security'))
        self.assertNotIn('Strict-Transport-Security', raw.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()

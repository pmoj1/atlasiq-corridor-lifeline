"""A594 pilot conditional-request / ETag honesty gate.

Audit first (read-only): ``mining_server.Handler.pilot_get`` reads only the
Cookie header, request path and query string. No server branch reads
``If-None-Match`` or ``If-Modified-Since``, and ``Handler.reply`` emits neither
``ETag`` nor ``Last-Modified`` (its security headers emit
``Cache-Control: no-store``). There is therefore no validator to match and no
304 path today. This lane asserts that actual behaviour with synthetic temp
data and local in-process loopback requests only; any residual is documented
in DONE instead of editing backend code.

Synthetic data only; no real accounts, customers, secrets, provider/LLM calls,
deployment, package installs or live network. **NOT YET READY FOR PILOTS**
retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import http.client
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a594.alpha@example.invalid'
EMAIL_B = 'synthetic.a594.bravo@example.invalid'
PASSWORD_A = 'synthetic-a594-alpha-password-1'
PASSWORD_B = 'synthetic-a594-bravo-password-2'
SITE_A = 'synthetic-a594-alpha-site'
SITE_B = 'synthetic-a594-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A594-SECRET-MARKER'
SECRET_PATH = '/synthetic/a594/private-conditional.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
CONDITIONAL_MARKERS = (
    'SYNTHETIC-A594-CONDITIONAL-MARKER',
    'SYNTHETIC-A594-DATE-MARKER',
    'synthetic-a594-validator',
    'stale-a594',
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotConditionalRequestGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a594-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A594 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A594 Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
        cls.token_a, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.token_b, _ = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
        cls.cookie_b = 'atlasiq_pilot_session=' + cls.token_b
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        def stop():
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(timeout=5)

        cls.addClassCleanup(stop)
        cls.port = cls.server.server_port
        cls.base = f'http://127.0.0.1:{cls.port}'
        cls.universal_forbidden = (
            PASSWORD_A, PASSWORD_B, cls.token_a, cls.token_b,
            SECRET_MARKER, SECRET_PATH, SQL_MARKER,
        )
        cls.bravo_markers = (
            EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b,
        )
        cls.alpha_markers = (
            EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a,
        )

    def request(self, path, *, cookie=None, headers=None):
        request_headers = {
            'Origin': self.base,
            'Connection': 'close',
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        log = io.StringIO()
        conn = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request('GET', path, headers=request_headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def conditional_variants(self):
        now = format_datetime(datetime.now(UTC), usegmt=True)
        future = format_datetime(
            datetime.now(UTC) + timedelta(days=1), usegmt=True)
        return (
            ('inm_wildcard', {'If-None-Match': '*'}),
            ('inm_strong', {'If-None-Match': '"synthetic-a594-validator"'}),
            ('inm_weak', {
                'If-None-Match': 'W/"synthetic-a594-validator"'}),
            ('inm_list', {
                'If-None-Match':
                    '"stale-a594", W/"synthetic-a594-validator"'}),
            ('inm_malformed', {
                'If-None-Match': 'SYNTHETIC-A594-CONDITIONAL-MARKER'}),
            ('ims_now', {'If-Modified-Since': now}),
            ('ims_future', {'If-Modified-Since': future}),
            ('ims_past', {
                'If-Modified-Since': 'Mon, 01 Jan 2001 00:00:00 GMT'}),
            ('ims_malformed', {
                'If-Modified-Since': 'SYNTHETIC-A594-DATE-MARKER'}),
            ('both_wildcard_future', {
                'If-None-Match': '*', 'If-Modified-Since': future}),
        )

    def assert_conditional_response(self, status, headers, raw, log_text,
                                    expected_status, *, forbidden=()):
        self.assertEqual(status, expected_status, raw[:300])
        self.assertNotEqual(status, 304)
        # Exact validator/cache headers actually emitted by the server.
        self.assertIsNone(headers.get_all('ETag'))
        self.assertIsNone(headers.get('ETag'))
        self.assertIsNone(headers.get_all('Last-Modified'))
        self.assertIsNone(headers.get('Last-Modified'))
        self.assertEqual(headers.get_all('Cache-Control'), ['no-store'])
        header_names = {name.lower() for name, _ in headers.items()}
        self.assertNotIn('etag', header_names)
        self.assertNotIn('last-modified', header_names)
        combined = (
            raw.decode('utf-8', errors='replace') + '\n'
            + '\n'.join(f'{key}: {value}' for key, value in headers.items())
            + '\n' + log_text
        )
        for marker in (*CONDITIONAL_MARKERS, *self.universal_forbidden,
                       *forbidden, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)

    def test_authenticated_pilot_get_routes_ignore_conditionals_and_emit_no_validators(self):
        routes = (
            '/api/pilot/session',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/sites',
            '/api/pilot/audit',
            '/api/pilot/export.csv',
            f'/api/pilot/sites/{SITE_A}/runway',
            f'/api/pilot/sites/{SITE_A}/export.csv',
            '/api/pilot/agents',
            '/api/pilot/operator-summary',
            '/api/pilot/corridors',
            '/api/pilot/weather',
            '/api/pilot/hazards',
            '/api/pilot/invites',
            '/api/pilot/feedback',
            '/api/pilot/feedback/summary',
        )
        variants = self.conditional_variants()
        for path in routes:
            with self.subTest(route=path, case='unconditional'):
                status, headers, raw, log_text = self.request(
                    path, cookie=self.cookie_a)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                self.assertTrue(raw)
            for label, conditional in variants:
                with self.subTest(route=path, case=label):
                    status, headers, raw, log_text = self.request(
                        path, cookie=self.cookie_a, headers=conditional)
                    self.assert_conditional_response(
                        status, headers, raw, log_text, 200,
                        forbidden=self.bravo_markers)
                    self.assertIsNone(headers.get('Set-Cookie'))
                    self.assertTrue(raw)

    def test_conditional_headers_never_bypass_authentication(self):
        routes = (
            '/api/pilot/session',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/sites',
            '/api/pilot/audit',
            '/api/pilot/export.csv',
            '/api/pilot/agents',
            f'/api/pilot/sites/{SITE_A}/runway',
        )
        variants = self.conditional_variants()
        all_tenant_markers = (
            *self.alpha_markers, *self.bravo_markers,
        )
        for path in routes:
            for label, conditional in variants:
                with self.subTest(route=path, case=label):
                    status, headers, raw, log_text = self.request(
                        path, headers=conditional)
                    self.assert_conditional_response(
                        status, headers, raw, log_text, 401,
                        forbidden=all_tenant_markers)
                    payload = json.loads(raw.decode('utf-8'))
                    self.assertEqual(
                        payload.get('error'),
                        'Sign in with a pilot account to continue.')
                    self.assertEqual(
                        set(payload), {'error', 'request_id'})
                    self.assertIsNone(headers.get('Set-Cookie'))
        # A present but invalid pilot cookie still fails closed under
        # matching, wildcard and malformed conditional headers.
        invalid_cookie = (
            'atlasiq_pilot_session=synthetic-a594-invalid-session-token')
        probe_variants = (
            ('inm_wildcard', {'If-None-Match': '*'}),
            ('both', {
                'If-None-Match': '"synthetic-a594-validator"',
                'If-Modified-Since': 'Wed, 23 Dec 2026 00:00:00 GMT'}),
            ('ims_malformed', {
                'If-Modified-Since': 'SYNTHETIC-A594-DATE-MARKER'}),
        )
        for path in ('/api/pilot/session', '/api/pilot/readings'):
            for label, conditional in probe_variants:
                with self.subTest(
                        route=path, case=f'invalid_cookie_{label}'):
                    status, headers, raw, log_text = self.request(
                        path, cookie=invalid_cookie, headers=conditional)
                    self.assert_conditional_response(
                        status, headers, raw, log_text, 401,
                        forbidden=all_tenant_markers)
                    payload = json.loads(raw.decode('utf-8'))
                    self.assertEqual(
                        payload.get('error'),
                        'Sign in with a pilot account to continue.')

    def test_conditional_headers_never_cross_tenant_or_leak_data(self):
        variants = self.conditional_variants()
        # Tenant A asking for tenant B's reading: generic 404 for every
        # conditional form, never 304 and never B's synthetic data.
        for label, conditional in variants:
            with self.subTest(path='foreign_reading_b', case=label):
                status, headers, raw, log_text = self.request(
                    f'/api/pilot/readings/{self.reading_b}',
                    cookie=self.cookie_a, headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 404,
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), 'Reading not found')

        # Own reading remains available and tenant-scoped.
        for label, conditional in variants:
            with self.subTest(path='own_reading_a', case=label):
                status, headers, raw, log_text = self.request(
                    f'/api/pilot/readings/{self.reading_a}',
                    cookie=self.cookie_a, headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('tenant_id'), self.tenant_a)
                self.assertEqual(payload.get('site_id'), SITE_A)
                self.assertEqual(payload.get('id'), self.reading_a)

        # List endpoints never include the other tenant, including when a
        # foreign tenant_id query parameter rides along with conditionals.
        for label, conditional in variants:
            with self.subTest(path='list_readings', case=label):
                status, headers, raw, log_text = self.request(
                    '/api/pilot/readings', cookie=self.cookie_a,
                    headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(
                    {item['site_id'] for item in payload['items']},
                    {SITE_A})
                self.assertTrue(all(
                    item['tenant_id'] == self.tenant_a
                    for item in payload['items']))
        for conditional in (
                {'If-None-Match': '*'},
                {'If-None-Match': '*',
                 'If-Modified-Since': 'Wed, 23 Dec 2026 00:00:00 GMT'}):
            with self.subTest(path='list_readings_foreign_query'):
                status, headers, raw, log_text = self.request(
                    f'/api/pilot/readings?tenant_id={self.tenant_b}',
                    cookie=self.cookie_a, headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(
                    {item['site_id'] for item in payload['items']},
                    {SITE_A})

        for label, conditional in (
                ('inm_wildcard', {'If-None-Match': '*'}),
                ('inm_strong', {
                    'If-None-Match': '"synthetic-a594-validator"'})):
            with self.subTest(path='list_sites', case=label):
                status, headers, raw, log_text = self.request(
                    '/api/pilot/sites', cookie=self.cookie_a,
                    headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(
                    {item['site_id'] for item in payload['items']},
                    {SITE_A})

        # CSV export contains only tenant A's synthetic reading.
        for label, conditional in variants:
            with self.subTest(path='export_csv_a', case=label):
                status, headers, raw, log_text = self.request(
                    '/api/pilot/export.csv', cookie=self.cookie_a,
                    headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 200,
                    forbidden=self.bravo_markers)
                self.assertEqual(
                    headers.get('Content-Type'),
                    'text/csv; charset=utf-8')
                self.assertIn(
                    'attachment;', headers.get('Content-Disposition', ''))
                body = raw.decode('utf-8')
                self.assertIn(SITE_A, body)
                self.assertNotIn(SITE_B, body)

        # Foreign site runway/export stay generic 404 under conditionals.
        for path in (f'/api/pilot/sites/{SITE_B}/runway',
                     f'/api/pilot/sites/{SITE_B}/export.csv'):
            for label, conditional in (
                    ('inm_wildcard', {'If-None-Match': '*'}),
                    ('inm_weak', {
                        'If-None-Match': 'W/"synthetic-a594-validator"'}),
                    ('both', {
                        'If-None-Match': '*',
                        'If-Modified-Since':
                            'Wed, 23 Dec 2026 00:00:00 GMT'})):
                with self.subTest(path=path, case=label):
                    status, headers, raw, log_text = self.request(
                        path, cookie=self.cookie_a, headers=conditional)
                    self.assert_conditional_response(
                        status, headers, raw, log_text, 404,
                        forbidden=self.bravo_markers)
                    payload = json.loads(raw.decode('utf-8'))
                    self.assertIn('error', payload)

        # Symmetric checks with tenant B's own session.
        for label, conditional in (
                ('inm_wildcard', {'If-None-Match': '*'}),
                ('ims_future', {
                    'If-Modified-Since': 'Wed, 23 Dec 2026 00:00:00 GMT'})):
            with self.subTest(path='foreign_reading_a_as_b', case=label):
                status, headers, raw, log_text = self.request(
                    f'/api/pilot/readings/{self.reading_a}',
                    cookie=self.cookie_b, headers=conditional)
                self.assert_conditional_response(
                    status, headers, raw, log_text, 404,
                    forbidden=self.alpha_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), 'Reading not found')
        status, headers, raw, log_text = self.request(
            '/api/pilot/readings', cookie=self.cookie_b,
            headers={'If-None-Match': '*'})
        self.assert_conditional_response(
            status, headers, raw, log_text, 200,
            forbidden=self.alpha_markers)
        payload = json.loads(raw.decode('utf-8'))
        self.assertEqual(
            {item['site_id'] for item in payload['items']}, {SITE_B})

    def test_conditional_variants_do_not_change_deterministic_get_bodies(self):
        paths = (
            '/api/pilot/session',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/sites',
            '/api/pilot/export.csv',
            f'/api/pilot/sites/{SITE_A}/export.csv',
        )
        variants = self.conditional_variants()
        for path in paths:
            with self.subTest(route=path, case='baseline'):
                status, headers, baseline, log_text = self.request(
                    path, cookie=self.cookie_a)
                self.assert_conditional_response(
                    status, headers, baseline, log_text, 200,
                    forbidden=self.bravo_markers)
                self.assertTrue(baseline)
            for label, conditional in variants:
                with self.subTest(route=path, case=label):
                    status, headers, raw, log_text = self.request(
                        path, cookie=self.cookie_a, headers=conditional)
                    self.assert_conditional_response(
                        status, headers, raw, log_text, 200,
                        forbidden=self.bravo_markers)
                    self.assertEqual(raw, baseline, f'{path} {label}')


if __name__ == '__main__':
    unittest.main()

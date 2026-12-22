"""A600 pilot content-encoding / gzip honesty gate.

Audit first (read-only): the pilot HTTP server never reads the response-related
``Accept-Encoding`` header and never emits ``Content-Encoding`` or compressed
bodies; it always sends plain JSON/CSV bytes with an exact ``Content-Length``
(identity encoding by HTTP default, without an explicit
``Content-Encoding: identity`` header or ``Vary``). Request paths never inspect
``Content-Encoding`` either: bodies are parsed directly as UTF-8 JSON or CSV.
Consequently truly gzip-compressed request bodies fail closed at decode with
400 before mutation, while uncompressed bodies carrying a misleading
``Content-Encoding`` header are accepted as identity. This lane asserts that
actual behaviour with synthetic temp SQLite and local in-process loopback
requests only; residuals are documented in DONE instead of editing backend
code.

Synthetic data only; no real accounts, customers, secrets, provider/LLM calls,
deployment, package installs or live network. **NOT YET READY FOR PILOTS**
retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import gzip
import http.client
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a600.alpha@example.invalid'
EMAIL_B = 'synthetic.a600.bravo@example.invalid'
PASSWORD_A = 'synthetic-a600-alpha-password-1'
PASSWORD_B = 'synthetic-a600-bravo-password-2'
SITE_A = 'synthetic-a600-alpha-site'
SITE_B = 'synthetic-a600-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A600-SECRET-MARKER'
SECRET_PATH = '/synthetic/a600/private-encoding.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
REQUEST_ENCODING_MARKER = 'SYNTHETIC-A600-ENCODING-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
JSON_ERROR_TEXT = (
    'Invalid request. Check required fields and send one bounded JSON object.'
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotContentEncodingGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a600-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A600 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A600 Bravo')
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
        cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.token_a, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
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
            PASSWORD_A, PASSWORD_B, cls.token_a,
            SECRET_MARKER, SECRET_PATH, SQL_MARKER,
            REQUEST_ENCODING_MARKER,
        )
        cls.bravo_markers = (
            EMAIL_B, SITE_B, cls.tenant_b,
        )
        cls.alpha_markers = (
            EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a,
        )

    def request(self, method, path, *, json_body=None, body=None, cookie=None,
                headers=None):
        request_headers = {
            'Origin': self.base,
            'Connection': 'close',
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        if json_body is not None:
            body = json.dumps(json_body).encode('utf-8')
            request_headers.setdefault('Content-Type', 'application/json')
        request_headers.update(headers or {})
        log = io.StringIO()
        conn = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request(method, path, body=body,
                             headers=request_headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def reading_body(self, site_id):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=5)),
            'tank_capacity_l': 500000,
            'fuel_level_l': 181000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def csv_body(self, site_id):
        measured = iso(datetime.now(UTC) - timedelta(minutes=5))
        return (
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l\n'
            f'{site_id},{measured},500000,181000,4200,50000\n'
        ).encode('utf-8')

    def snapshot(self, tenant_id):
        readings = self.service.pilot_store.list_readings(
            tenant_id, limit=200)
        return {
            'readings': len(readings),
            'sites': sorted(item['site_id'] for item in readings),
            'pilot_audit': len(self.service.pilot_store.list_audit(
                tenant_id, limit=200)),
            'tenant_audit': len(self.service.tenant_audit.query(
                tenant_id, limit=200)),
            'auth_audit': len(self.service.auth.audit_for_tenant(
                tenant_id, 100)),
            'users': self.service.auth._db.execute(
                'SELECT COUNT(*) FROM users WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0],
            'sessions': self.service.auth._db.execute(
                'SELECT COUNT(*) FROM sessions').fetchone()[0],
            'usage': dict(self.service.usage_metering.get_usage(
                tenant_id)['counters']),
        }

    def assert_identity_response(self, status, headers, raw, log_text,
                                 expected_status, *, content_type=None,
                                 forbidden=()):
        self.assertEqual(status, expected_status, raw[:300])
        # The server sends no Content-Encoding/Transfer-Encoding/Vary; body is
        # plain identity bytes with exact Content-Length.
        self.assertIsNone(headers.get_all('Content-Encoding'))
        self.assertIsNone(headers.get('Content-Encoding'))
        self.assertIsNone(headers.get_all('Transfer-Encoding'))
        self.assertIsNone(headers.get_all('Vary'))
        content_length = headers.get('Content-Length')
        self.assertIsNotNone(content_length)
        self.assertEqual(int(content_length), len(raw))
        self.assertFalse(raw.startswith(b'\x1f\x8b'))
        if content_type is not None:
            self.assertTrue(
                headers.get('Content-Type', '').startswith(content_type),
                headers.get('Content-Type'))
        combined = (
            raw.decode('utf-8', errors='replace') + '\n'
            + '\n'.join(f'{key}: {value}' for key, value in headers.items())
            + '\n' + log_text
        )
        for marker in (*self.universal_forbidden, *forbidden,
                       *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)

    def test_accept_encoding_gets_plain_identity_with_exact_headers(self):
        surfaces = (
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
        accept_values = (
            'gzip',
            'br',
            'identity',
            'gzip, deflate, br',
            'gzip;q=0, br;q=1',
            '*',
        )
        deterministic = {
            '/api/pilot/session',
            '/api/pilot/readings',
            '/api/pilot/sites',
            '/api/pilot/export.csv',
            f'/api/pilot/sites/{SITE_A}/export.csv',
        }
        baselines = {}
        for path in surfaces:
            for accept_encoding in accept_values:
                with self.subTest(route=path, accept_encoding=accept_encoding):
                    status, headers, raw, log_text = self.request(
                        'GET', path, cookie=self.cookie_a,
                        headers={'Accept-Encoding': accept_encoding})
                    content_type = (
                        'text/csv; charset=utf-8'
                        if path.endswith('export.csv')
                        else 'application/json')
                    self.assert_identity_response(
                        status, headers, raw, log_text, 200,
                        content_type=content_type,
                        forbidden=self.bravo_markers)
                    if path.endswith('export.csv'):
                        text = raw.decode('utf-8')
                        self.assertTrue(text)
                        self.assertIn(',', text)
                    else:
                        json.loads(raw.decode('utf-8'))
                    if path in deterministic:
                        if path not in baselines:
                            baselines[path] = raw
                        else:
                            self.assertEqual(
                                raw, baselines[path],
                                f'{path} changed under {accept_encoding}')

    def test_unauthenticated_accept_encoding_never_compresses_or_leaks(self):
        routes = (
            '/api/pilot/session',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/audit',
            '/api/pilot/export.csv',
        )
        all_tenant_markers = (
            *self.alpha_markers, *self.bravo_markers,
        )
        for path in routes:
            for accept_encoding in ('gzip', 'br', 'identity'):
                with self.subTest(
                        route=path, accept_encoding=accept_encoding):
                    status, headers, raw, log_text = self.request(
                        'GET', path,
                        headers={'Accept-Encoding': accept_encoding})
                    self.assert_identity_response(
                        status, headers, raw, log_text, 401,
                        content_type='application/json',
                        forbidden=all_tenant_markers)
                    payload = json.loads(raw.decode('utf-8'))
                    self.assertEqual(
                        payload.get('error'),
                        'Sign in with a pilot account to continue.')
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assertIsNone(headers.get('Set-Cookie'))

    def test_compressed_login_and_reading_json_bodies_fail_closed_without_mutation(self):
        compressed_login = gzip.compress(json.dumps(
            {'email': EMAIL_A, 'password': PASSWORD_A}).encode('utf-8'))
        for content_encoding in (
                'gzip', 'br', 'identity', 'x-synthetic-unknown'):
            with self.subTest(case='login', content_encoding=content_encoding):
                before = self.snapshot(self.tenant_a)
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/login', body=compressed_login,
                    headers={'Content-Type': 'application/json',
                             'Content-Encoding': content_encoding})
                self.assert_identity_response(
                    status, headers, raw, log_text, 400,
                    content_type='application/json',
                    forbidden=(*self.alpha_markers, *self.bravo_markers))
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), JSON_ERROR_TEXT)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertEqual(self.snapshot(self.tenant_a), before)

        for index, content_encoding in enumerate((
                'gzip', 'br', 'identity', 'x-synthetic-unknown')):
            site_id = f'synthetic-a600-compressed-{index}'
            compressed_reading = gzip.compress(json.dumps(
                self.reading_body(site_id)).encode('utf-8'))
            with self.subTest(case='readings',
                              content_encoding=content_encoding):
                before = self.snapshot(self.tenant_a)
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/readings',
                    body=compressed_reading, cookie=self.cookie_a,
                    headers={'Content-Type': 'application/json',
                             'Content-Encoding': content_encoding})
                self.assert_identity_response(
                    status, headers, raw, log_text, 400,
                    content_type='application/json',
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), JSON_ERROR_TEXT)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertIsNone(headers.get('Set-Cookie'))
                after = self.snapshot(self.tenant_a)
                self.assertEqual(after, before)
                self.assertNotIn(site_id, after['sites'])

    def test_compressed_csv_import_fails_closed_without_partial_reading(self):
        for index, content_encoding in enumerate(
                ('gzip', 'br', 'x-synthetic-unknown')):
            site_id = f'synthetic-a600-compressed-csv-{index}'
            compressed_csv = gzip.compress(self.csv_body(site_id))
            with self.subTest(content_encoding=content_encoding):
                before = self.snapshot(self.tenant_a)
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/readings/import',
                    body=compressed_csv, cookie=self.cookie_a,
                    headers={'Content-Type': 'text/csv',
                             'Content-Encoding': content_encoding})
                self.assert_identity_response(
                    status, headers, raw, log_text, 400,
                    content_type='application/json',
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), 'CSV must be valid UTF-8')
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertIsNone(headers.get('Set-Cookie'))
                after = self.snapshot(self.tenant_a)
                for key in ('readings', 'sites', 'users', 'sessions',
                            'auth_audit', 'usage'):
                    self.assertEqual(after[key], before[key], key)
                self.assertEqual(
                    after['pilot_audit'], before['pilot_audit'] + 1)
                self.assertEqual(
                    after['tenant_audit'], before['tenant_audit'] + 1)
                self.assertNotIn(site_id, after['sites'])
                latest = self.service.pilot_store.list_audit(
                    self.tenant_a, limit=1)[0]
                self.assertEqual(latest['action'], 'csv_import_rejected')
                self.assertEqual(latest['detail'], {
                    'reason': 'invalid_encoding'})
                latest_tenant = self.service.tenant_audit.query(
                    self.tenant_a, limit=1)[0]
                self.assertEqual(
                    latest_tenant['action'], 'csv_import_rejected')
                self.assertEqual(
                    latest_tenant['detail'], {'reason': 'invalid_encoding'})

    def test_malformed_compressed_bodies_and_encoding_markers_are_not_reflected(self):
        malformed = b'\x1f\x8b' + REQUEST_ENCODING_MARKER.encode('utf-8')
        before = self.snapshot(self.tenant_a)
        for path, cookie in (
                ('/api/pilot/login', None),
                ('/api/pilot/readings', self.cookie_a)):
            with self.subTest(path=path):
                status, headers, raw, log_text = self.request(
                    'POST', path, body=malformed, cookie=cookie,
                    headers={'Content-Type': 'application/json',
                             'Content-Encoding': REQUEST_ENCODING_MARKER})
                self.assert_identity_response(
                    status, headers, raw, log_text, 400,
                    content_type='application/json',
                    forbidden=(*self.alpha_markers, *self.bravo_markers))
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('error'), JSON_ERROR_TEXT)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(self.snapshot(self.tenant_a), before)

    def test_mislabeled_plain_bodies_are_accepted_because_content_encoding_is_ignored(self):
        # Actual residual behaviour: Content-Encoding is never inspected, so
        # uncompressed plain identity bodies succeed regardless of that header.
        for content_encoding in ('gzip', 'x-synthetic-unknown'):
            with self.subTest(case='mislabeled_login',
                              content_encoding=content_encoding):
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/login',
                    json_body={'email': EMAIL_A, 'password': PASSWORD_A},
                    headers={'Content-Encoding': content_encoding})
                self.assert_identity_response(
                    status, headers, raw, log_text, 200,
                    content_type='application/json',
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(payload.get('status'), 'authenticated')
                self.assertEqual(
                    payload.get('principal', {}).get('tenant_id'),
                    self.tenant_a)
                self.assertTrue(headers.get('Set-Cookie'))

        for index, content_encoding in enumerate(('gzip', 'x-synthetic-unknown')):
            site_id = f'synthetic-a600-mislabeled-json-{index}'
            with self.subTest(case='mislabeled_readings',
                              content_encoding=content_encoding):
                before = self.snapshot(self.tenant_a)
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/readings',
                    json_body=self.reading_body(site_id),
                    cookie=self.cookie_a,
                    headers={'Content-Encoding': content_encoding})
                self.assert_identity_response(
                    status, headers, raw, log_text, 201,
                    content_type='application/json',
                    forbidden=self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertEqual(
                    payload.get('reading', {}).get('site_id'), site_id)
                after = self.snapshot(self.tenant_a)
                self.assertEqual(after['readings'], before['readings'] + 1)
                self.assertIn(site_id, after['sites'])

        csv_site = 'synthetic-a600-mislabeled-csv'
        before = self.snapshot(self.tenant_a)
        status, headers, raw, log_text = self.request(
            'POST', '/api/pilot/readings/import',
            body=self.csv_body(csv_site), cookie=self.cookie_a,
            headers={'Content-Type': 'text/csv',
                     'Content-Encoding': 'gzip'})
        self.assert_identity_response(
            status, headers, raw, log_text, 201,
            content_type='application/json',
            forbidden=self.bravo_markers)
        payload = json.loads(raw.decode('utf-8'))
        self.assertEqual(payload.get('imported'), 1)
        self.assertEqual(payload.get('sites'), [csv_site])
        after = self.snapshot(self.tenant_a)
        self.assertEqual(after['readings'], before['readings'] + 1)
        self.assertIn(csv_site, after['sites'])


if __name__ == '__main__':
    unittest.main()

"""A605 pilot JSON duplicate-key / non-finite number ingestion gate.

Synthetic temp SQLite and local in-process loopback requests only; no real
accounts, customers, secrets, provider/LLM calls, deployment, package installs
or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only): ``mining_server._handle_post`` uses
``object_pairs_hook`` rejecting duplicate JSON fields and ``parse_constant``
rejecting ``NaN``/``Infinity``/``-Infinity`` literals; top-level JSON must be an
object; ``RecursionError`` is caught for deeply nested bodies. Downstream
reading validation converts scalar values to text/float and rejects huge
integers/overflow with fixed 422 validation errors or 400 parse errors. This
lane asserts only actual behaviour on pilot login/ingestion routes and records
residuals in DONE instead of editing backend code.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a605.alpha@example.invalid'
EMAIL_B = 'synthetic.a605.bravo@example.invalid'
PASSWORD_A = 'synthetic-a605-alpha-password-1'
PASSWORD_B = 'synthetic-a605-bravo-password-2'
SITE_A = 'synthetic-a605-alpha-site'
SECRET_MARKER = 'SYNTHETIC-A605-SECRET-MARKER'
CONFLICT_MARKER = 'SYNTHETIC-A605-CONFLICT-MARKER'
REQUEST_MARKER = 'SYNTHETIC-A605-REQUEST-MARKER'
SECRET_PATH = '/synthetic/a605/private-json.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
PILOT_BAD_JSON = (
    'Invalid request. Check required fields and send one bounded JSON object.'
)
VALIDATION_ERROR = 'Reading validation failed'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'RecursionError', 'Exception occurred during processing of request',
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotJsonStrictnessGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a605-')
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A605 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A605 Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.measured_at = iso(
            datetime.now(UTC) - timedelta(minutes=10))
        stored = self.service.pilot_store.insert_readings(
            self.tenant_a,
            [{'site_id': SITE_A, 'measured_at': self.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        self.baseline_reading_id = stored[0]['reading']['id']
        self.token, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        self.cookie = 'atlasiq_pilot_session=' + self.token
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
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.secret_values = (
            PASSWORD_A, PASSWORD_B, self.token, self.service.csrf,
            SECRET_MARKER, SECRET_PATH, SQL_MARKER,
            CONFLICT_MARKER, REQUEST_MARKER,
        )

    def raw_request(self, path, raw, *, cookie=None, route=''):
        headers = {
            'Origin': self.base,
            'Connection': 'close',
            'X-AtlasIQ-Token': self.service.csrf,
            'Content-Type': 'application/json',
        }
        if cookie:
            headers['Cookie'] = cookie
        log = io.StringIO()
        conn = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=20)
        try:
            with redirect_stderr(log):
                conn.request('POST', path, body=raw, headers=headers)
                response = conn.getresponse()
                body = response.read()
                status = response.status
                response_headers = {
                    key.lower(): value
                    for key, value in response.getheaders()}
        finally:
            conn.close()
        return status, body, response_headers, log.getvalue()

    def snapshot(self):
        def count(connection, table):
            return connection.execute(
                f'SELECT COUNT(*) FROM {table}').fetchone()[0]

        readings = self.service.pilot_store.list_readings(
            self.tenant_a, limit=200)
        return {
            'users': count(self.service.auth._db, 'users'),
            'sessions': count(self.service.auth._db, 'sessions'),
            'auth_audit': count(self.service.auth._db, 'auth_audit'),
            'readings': count(self.service.pilot_store._db, 'pilot_readings'),
            'pilot_audit': count(self.service.pilot_store._db, 'pilot_audit'),
            'tenant_audit': count(
                self.service.tenant_audit._db, 'tenant_audit_log'),
            'sites': sorted(item['site_id'] for item in readings),
            'usage': dict(self.service.usage_metering.get_usage(
                self.tenant_a)['counters']),
        }

    def reading_fields(self):
        return (
            '"measured_at": ' + json.dumps(self.measured_at) + ', '
            '"tank_capacity_l": 500000, "fuel_level_l": 181000, '
            '"burn_lph": 4200, "reserve_l": 50000'
        )

    def reading_payload(self, *, fuel='181000', extra=''):
        fields = (
            '"site_id": ' + json.dumps(SITE_A) + ', '
            '"measured_at": ' + json.dumps(self.measured_at) + ', '
            '"tank_capacity_l": 500000, "fuel_level_l": ' + fuel + ', '
            '"burn_lph": 4200, "reserve_l": 50000'
        )
        if extra:
            fields += ', ' + extra
        return ('{' + fields + '}').encode('utf-8')

    def assert_no_leak(self, raw, headers, log_text, forbidden=()):
        combined = (
            raw.decode('utf-8', errors='replace') + '\n'
            + '\n'.join(f'{key}: {value}' for key, value in headers.items())
            + '\n' + log_text
        )
        for marker in (*self.secret_values, *forbidden, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)

    def assert_error_response(self, response, expected_status, error, *,
                              expected_route, expected_keys=(
                                  'error', 'request_id'), forbidden=()):
        status, raw, headers, log_text = response
        self.assertEqual(status, expected_status, raw[:400])
        payload = json.loads(raw.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), set(expected_keys))
        self.assertEqual(payload['error'], error)
        if 'errors' in expected_keys:
            self.assertIsInstance(payload['errors'], list)
            self.assertTrue(all(
                isinstance(item, str) for item in payload['errors']))
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertEqual(
            headers.get('content-type', '').split(';', 1)[0],
            'application/json')
        self.assertNotIn('set-cookie', headers)
        self.assertLess(len(raw), 4096)
        self.assert_no_leak(raw, headers, log_text, forbidden)
        lines = [line for line in log_text.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, log_text)
        record = json.loads(lines[0])
        self.assertEqual(set(record), {
            'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['request_id'], payload['request_id'])
        self.assertEqual(record['route'], expected_route)
        self.assertEqual(record['status'], expected_status)
        self.assertTrue(record['error_class'])
        for marker in (*self.secret_values, *forbidden, *STACK_MARKERS):
            self.assertNotIn(marker, lines[0], marker)
        return payload

    def assert_rejection_audit(self, before, after, *, reason, count):
        self.assertEqual(after['readings'], before['readings'])
        self.assertEqual(after['sites'], before['sites'])
        for key in ('users', 'sessions', 'auth_audit', 'usage'):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after['pilot_audit'], before['pilot_audit'] + 1)
        self.assertEqual(after['tenant_audit'], before['tenant_audit'] + 1)
        latest = self.service.pilot_store.list_audit(
            self.tenant_a, limit=1)[0]
        self.assertEqual(latest['action'], 'reading_rejected')
        self.assertEqual(latest['detail'], {
            'reason': reason, 'count': count})
        latest_tenant = self.service.tenant_audit.query(
            self.tenant_a, limit=1)[0]
        self.assertEqual(latest_tenant['action'], 'reading_rejected')
        self.assertEqual(latest_tenant['detail'], {
            'reason': reason, 'count': count})

    def test_duplicate_json_keys_fail_closed_on_login_and_readings_no_mutation(self):
        before = self.snapshot()
        login_cases = (
            ('conflicting_email',
             '{"email": ' + json.dumps(EMAIL_A) + ', "email": '
             + json.dumps('conflict-' + CONFLICT_MARKER + '@example.invalid')
             + ', "password": ' + json.dumps(PASSWORD_A) + '}'),
            ('conflicting_password',
             '{"email": ' + json.dumps(EMAIL_A) + ', "password": '
             + json.dumps(CONFLICT_MARKER) + ', "password": '
             + json.dumps(PASSWORD_A) + '}'),
            ('nested_duplicate_extra',
             '{"email": ' + json.dumps(EMAIL_A) + ', "password": '
             + json.dumps(PASSWORD_A) + ', "extra": {"key": 1, "key": '
             + json.dumps(CONFLICT_MARKER) + '}}'),
        )
        for label, raw in login_cases:
            with self.subTest(case=label):
                response = self.raw_request(
                    '/api/pilot/login', raw.encode('utf-8'))
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/login',
                    forbidden=(EMAIL_A, EMAIL_B))
                self.assertEqual(self.snapshot(), before)

        duplicate_site = (
            '{"site_id": ' + json.dumps('synthetic-a605-dup-one')
            + ', "site_id": ' + json.dumps(
                'synthetic-a605-dup-two-' + CONFLICT_MARKER)
            + ', ' + self.reading_fields() + '}'
        ).encode('utf-8')
        duplicate_fuel = self.reading_payload().replace(
            b'"fuel_level_l": 181000',
            b'"fuel_level_l": 181000, "fuel_level_l": 200000', 1)
        duplicate_tenant = self.reading_payload(
            extra='"tenant_id": ' + json.dumps(self.tenant_a)
            + ', "tenant_id": ' + json.dumps(self.tenant_b)
            + ', "note": ' + json.dumps(CONFLICT_MARKER)
            + ', "note": ' + json.dumps('second'))
        for label, raw in (
                ('conflicting_site_id', duplicate_site),
                ('conflicting_quantity', duplicate_fuel),
                ('conflicting_tenant_id', duplicate_tenant)):
            with self.subTest(case=label):
                response = self.raw_request(
                    '/api/pilot/readings', raw, cookie=self.cookie)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/readings')
                self.assertEqual(self.snapshot(), before)

    def test_non_finite_literals_rejected_and_exponent_overflow_fixed(self):
        before = self.snapshot()
        for literal in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(case='login_' + literal):
                raw = (
                    '{"email": ' + json.dumps(EMAIL_A)
                    + ', "password": ' + literal + '}'
                ).encode('utf-8')
                response = self.raw_request('/api/pilot/login', raw)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/login',
                    forbidden=(EMAIL_A,))
                self.assertEqual(self.snapshot(), before)
            with self.subTest(case='readings_' + literal):
                raw = self.reading_payload(fuel=literal)
                response = self.raw_request(
                    '/api/pilot/readings', raw, cookie=self.cookie)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/readings')
                self.assertEqual(self.snapshot(), before)

        # 1e400 is not a JSON constant: json.loads overflows it to inf, which
        # downstream validation rejects with a fixed 422 and rejection audit.
        with self.subTest(case='readings_1e400'):
            before = self.snapshot()
            response = self.raw_request(
                '/api/pilot/readings', self.reading_payload(fuel='1e400'),
                cookie=self.cookie)
            payload = self.assert_error_response(
                response, 422, VALIDATION_ERROR,
                expected_route='/api/pilot/readings',
                expected_keys=('error', 'errors', 'request_id'))
            self.assertEqual(
                payload['errors'], ['fuel_level_l must be zero or more'])
            after = self.snapshot()
            self.assert_rejection_audit(
                before, after, reason='validation_failed', count=1)
        with self.subTest(case='login_1e400'):
            before = self.snapshot()
            raw = (
                '{"email": ' + json.dumps(EMAIL_A)
                + ', "password": 1e400}'
            ).encode('utf-8')
            response = self.raw_request('/api/pilot/login', raw)
            self.assert_error_response(
                response, 400, PILOT_BAD_JSON,
                expected_route='/api/pilot/login',
                forbidden=(EMAIL_A,))
            self.assertEqual(self.snapshot(), before)

    def test_huge_integers_are_fixed_422_or_400_without_reading_mutation(self):
        for digits in (400, 5000):
            with self.subTest(case='login', digits=digits):
                before = self.snapshot()
                raw = (
                    '{"email": ' + json.dumps(EMAIL_A)
                    + ', "password": ' + ('9' * digits) + '}'
                ).encode('utf-8')
                response = self.raw_request('/api/pilot/login', raw)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/login',
                    forbidden=(EMAIL_A,))
                self.assertEqual(self.snapshot(), before)

        validation_cases = (
            (100, ['fuel_level_l cannot be more than tank_capacity_l']),
            (400, ['fuel_level_l must be zero or more']),
            (4300, [
                'fuel_level_l must be text of at most 4096 characters',
                'fuel_level_l is missing',
            ]),
        )
        for digits, expected_errors in validation_cases:
            with self.subTest(case='readings_validation', digits=digits):
                before = self.snapshot()
                response = self.raw_request(
                    '/api/pilot/readings',
                    self.reading_payload(fuel='9' * digits),
                    cookie=self.cookie)
                payload = self.assert_error_response(
                    response, 422, VALIDATION_ERROR,
                    expected_route='/api/pilot/readings',
                    expected_keys=('error', 'errors', 'request_id'))
                self.assertEqual(payload['errors'], expected_errors)
                after = self.snapshot()
                self.assert_rejection_audit(
                    before, after, reason='validation_failed',
                    count=len(expected_errors))

        with self.subTest(case='readings_parse_limit'):
            before = self.snapshot()
            response = self.raw_request(
                '/api/pilot/readings',
                self.reading_payload(fuel='9' * 5000),
                cookie=self.cookie)
            self.assert_error_response(
                response, 400, PILOT_BAD_JSON,
                expected_route='/api/pilot/readings')
            self.assertEqual(self.snapshot(), before)

    def test_deeply_nested_json_fail_closed_at_known_field_and_depth_limit(self):
        before = self.snapshot()
        nested_password = '[' * 100 + '0' + ']' * 100
        with self.subTest(case='login_nested_password'):
            raw = (
                '{"email": ' + json.dumps(EMAIL_A)
                + ', "password": ' + nested_password + '}'
            ).encode('utf-8')
            response = self.raw_request('/api/pilot/login', raw)
            self.assert_error_response(
                response, 400, PILOT_BAD_JSON,
                expected_route='/api/pilot/login',
                forbidden=(EMAIL_A,))
            self.assertEqual(self.snapshot(), before)

        with self.subTest(case='readings_nested_fuel_value'):
            nested_fuel = '[' * 20 + '0' + ']' * 20
            response = self.raw_request(
                '/api/pilot/readings',
                self.reading_payload(fuel=nested_fuel),
                cookie=self.cookie)
            payload = self.assert_error_response(
                response, 422, VALIDATION_ERROR,
                expected_route='/api/pilot/readings',
                expected_keys=('error', 'errors', 'request_id'))
            self.assertEqual(
                payload['errors'],
                ['fuel_level_l must be a scalar reading value'])
            after = self.snapshot()
            self.assert_rejection_audit(
                before, after, reason='scalar_value', count=1)

        # At depth 10000 JSON parsing raises RecursionError, caught as fixed
        # 400 without traceback, secrets or mutation.
        deep_10000 = '[' * 10000 + '0' + ']' * 10000
        for label, path, cookie in (
                ('login', '/api/pilot/login', None),
                ('readings', '/api/pilot/readings', self.cookie)):
            with self.subTest(case='depth_limit_' + label):
                before = self.snapshot()
                if label == 'login':
                    raw = (
                        '{"email": ' + json.dumps(EMAIL_A)
                        + ', "password": ' + json.dumps(PASSWORD_A)
                        + ', "extra": ' + deep_10000 + '}'
                    ).encode('utf-8')
                else:
                    raw = self.reading_payload(
                        extra='"extra": ' + deep_10000)
                response = self.raw_request(path, raw, cookie=cookie)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route=path,
                    forbidden=(EMAIL_A,) if label == 'login' else ())
                self.assertEqual(self.snapshot(), before)

        # Actual residual: below the parser depth limit, a deeply nested
        # unknown extra field is ignored and normal login/ingest succeeds.
        deep_2000 = '[' * 2000 + '0' + ']' * 2000
        with self.subTest(case='ignored_deep_extra_login_accepted'):
            raw = (
                '{"email": ' + json.dumps(EMAIL_A)
                + ', "password": ' + json.dumps(PASSWORD_A)
                + ', "extra": ' + deep_2000 + '}'
            ).encode('utf-8')
            status, body, headers, log_text = self.raw_request(
                '/api/pilot/login', raw)
            self.assertEqual(status, 200, body[:300])
            payload = json.loads(body.decode('utf-8'))
            self.assertEqual(payload.get('status'), 'authenticated')
            self.assertEqual(
                payload.get('principal', {}).get('tenant_id'), self.tenant_a)
            self.assertIn('set-cookie', headers)
            self.assert_no_leak(body, headers, log_text,
                                forbidden=(EMAIL_B,))

        with self.subTest(case='ignored_deep_extra_readings_accepted'):
            before = self.snapshot()
            raw = self.reading_payload(
                extra='"extra": ' + deep_2000)
            status, body, headers, log_text = self.raw_request(
                '/api/pilot/readings', raw, cookie=self.cookie)
            self.assertEqual(status, 201, body[:300])
            payload = json.loads(body.decode('utf-8'))
            self.assertEqual(
                payload.get('reading', {}).get('site_id'), SITE_A)
            self.assertEqual(
                payload.get('reading', {}).get('tenant_id'), self.tenant_a)
            self.assert_no_leak(body, headers, log_text)
            after = self.snapshot()
            self.assertEqual(after['readings'], before['readings'] + 1)
            self.assertEqual(
                after['pilot_audit'], before['pilot_audit'] + 1)
            self.assertEqual(
                after['tenant_audit'], before['tenant_audit'] + 1)

    def test_top_level_non_object_bodies_fail_closed_without_mutation(self):
        bodies = (
            b'[]',
            b'[{"email":"' + EMAIL_A.encode('utf-8') + b'"}]',
            b'"' + SECRET_MARKER.encode('utf-8') + b'"',
            b'123',
            b'12.5',
            b'true',
            b'false',
            b'null',
        )
        for raw in bodies:
            label = raw[:24].decode('utf-8', errors='replace')
            with self.subTest(case='login', body=label):
                before = self.snapshot()
                response = self.raw_request('/api/pilot/login', raw)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/login',
                    forbidden=(EMAIL_A, EMAIL_B))
                self.assertEqual(self.snapshot(), before)
            with self.subTest(case='readings', body=label):
                before = self.snapshot()
                response = self.raw_request(
                    '/api/pilot/readings', raw, cookie=self.cookie)
                self.assert_error_response(
                    response, 400, PILOT_BAD_JSON,
                    expected_route='/api/pilot/readings')
                self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()

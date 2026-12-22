"""A599: pilot trailing-slash / path-normalisation honesty gate.

Read-only audit of ``mining_server.Handler`` path handling
(``pilot_only_blocked``/``canonical_gate_path`` plus raw ``urlsplit`` route
matching). This gate proves actual behaviour with synthetic local loopback
requests against the pilot-only server:

* trailing-slash, doubled-slash, dot-segment and percent-encoded path variants
  on pilot GET/POST routes either match the canonical protected behaviour or
  fail closed with a fixed JSON error;
* no variant returns a 3xx redirect or leaks host/path internals, secrets,
  stack traces or cross-tenant data;
* auth/CSRF is enforced on every variant (no path-trick bypass).

It asserts observed behaviour only; fixed-representation/auth message
inconsistencies are documented honestly in DONE as residuals, with no backend
edits here. Synthetic temp SSD SQLite + loopback only; no real users,
customers, secrets, provider/LLM calls, deployment, package installs or live
network. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a599.alpha@example.invalid'
EMAIL_B = 'synthetic.a599.bravo@example.invalid'
PASSWORD_A = 'synthetic-a599-alpha-password-1'
PASSWORD_B = 'synthetic-a599-bravo-password-2'
SITE_A = 'synthetic-a599-alpha-site'
SITE_B = 'synthetic-a599-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A599-PATH-SECRET'
SECRET_PATH = '/synthetic/a599/private-path.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')
PILOT_SIGNIN = 'Sign in with a pilot account to continue.'
DEMO_TOKEN = 'Enter the demo access token'
MISSING = object()


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotPathNormalisationGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a599-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A599 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A599 Bravo')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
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
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
        cls.leak_markers = (
            SECRET_MARKER, SECRET_PATH, SQL_MARKER,
            PASSWORD_A, PASSWORD_B, EMAIL_B, SITE_B, cls.reading_b,
            cls.tenant_b, *STACK_MARKERS,
        )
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
        cls.auth_db = str(Path(cls.tmp.name) / 'auth.sqlite3')
        cls.pilot_db = str(Path(cls.tmp.name) / 'pilot.sqlite3')

    def request(self, method, path, *, body=MISSING, cookie=None,
                csrf=True):
        headers = {'Origin': self.base, 'Connection': 'close'}
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not MISSING:
            data = (body if isinstance(body, bytes)
                    else json.dumps(body).encode('utf-8'))
            headers.setdefault('Content-Type', 'application/json')
        log = io.StringIO()
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request(method, path, body=data, headers=headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def readings_count(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def session_count(self):
        conn = sqlite3.connect(self.auth_db)
        try:
            return conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
        finally:
            conn.close()

    def assert_no_redirect_and_no_leak(self, status, headers, raw, log_text):
        self.assertFalse(300 <= status < 400, status)
        self.assertIsNone(headers.get('Location'))
        header_text = '\n'.join(
            f'{key}: {value}' for key, value in headers.items())
        body_text = raw.decode('utf-8', errors='replace')
        for marker in self.leak_markers:
            self.assertNotIn(marker, body_text, marker)
            self.assertNotIn(marker, header_text, marker)
            self.assertNotIn(marker, log_text, marker)
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertRegex(record['request_id'], HEX32)
            self.assertTrue(record['route'].startswith('/'), record)
            for marker in self.leak_markers:
                self.assertNotIn(marker, line, marker)

    def assert_fixed_error(self, result, expected_status, expected_error):
        status, headers, raw, log_text = result
        self.assertEqual(status, expected_status, raw[:300])
        self.assert_no_redirect_and_no_leak(status, headers, raw, log_text)
        self.assertEqual(headers.get_all('Content-Type'),
                         ['application/json'])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertNotIn(b'<html', raw.lower())
        self.assertNotIn(b'<!doctype', raw.lower())
        payload = json.loads(raw.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        if isinstance(expected_error, (tuple, list, set)):
            self.assertIn(payload['error'], expected_error)
        else:
            self.assertEqual(payload['error'], expected_error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        return payload

    def assert_json_success(self, result, expected_status):
        status, headers, raw, log_text = result
        self.assertEqual(status, expected_status, raw[:300])
        self.assert_no_redirect_and_no_leak(status, headers, raw, log_text)
        self.assertEqual(headers.get_all('Content-Type'),
                         ['application/json'])
        payload = json.loads(raw.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        return payload

    def assert_own_readings_payload(self, payload):
        self.assertIn('items', payload)
        self.assertIn('count', payload)
        self.assertEqual(payload['count'], len(payload['items']))
        self.assertTrue(payload['items'])
        for item in payload['items']:
            self.assertEqual(item['site_id'], SITE_A)
            self.assertNotEqual(item['id'], self.reading_b)
            self.assertEqual(item['tenant_id'], self.tenant_a)

    def test_get_path_variants_route_canonically_or_fail_closed(self):
        baseline_result = self.request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        baseline = self.assert_json_success(baseline_result, 200)
        self.assert_own_readings_payload(baseline)
        self.assertEqual(self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)[0], 200)
        export = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(export[0], 200)
        self.assertEqual(export[1].get_all('Content-Type'),
                         ['text/csv; charset=utf-8'])
        self.assert_no_redirect_and_no_leak(
            export[0], export[1], export[2], export[3])

        # `//` at request-target start is collapsed to a single `/` by
        # stdlib http.server before routing; that variant must match canonical.
        canonical_variant = self.request(
            'GET', '//api/pilot/readings', cookie=self.cookie_a)
        canonical_payload = self.assert_json_success(canonical_variant, 200)
        self.assertEqual(canonical_payload, baseline)

        variants = (
            ('/api/pilot/readings/', 404, 'Reading not found'),
            ('/api/pilot/readings//', 404, 'Reading not found'),
            ('/api/pilot/readings/.', 404, 'Reading not found'),
            ('/api/pilot/readings/./', 404, 'Reading not found'),
            ('/api/pilot/readings/%2e%2e/readings', 404, 'Reading not found'),
            (f'/api/pilot/readings/{self.reading_a}/', 404,
             'Reading not found'),
            (f'/api/pilot/readings//{self.reading_a}', 404,
             'Reading not found'),
            (f'/api/pilot/readings/%2e%2e/{self.reading_a}', 404,
             'Reading not found'),
            (f'/api/pilot/readings/%2e%2e/{self.reading_b}', 404,
             'Reading not found'),
            (f'/api/pilot/readings/{SECRET_MARKER}', 404,
             'Reading not found'),
            ('/api/pilot/./readings', 404, 'Not found'),
            ('/api/pilot//readings', 404, 'Not found'),
            ('/api/pilot/../pilot/readings', 404, 'Not found'),
            ('/api/pilot/x/../readings', 404, 'Not found'),
            ('/api/pilot/%72eadings', 404, 'Not found'),
            ('/api/pilot/readings%2f', 404, 'Not found'),
            ('/api/pilot/readings%2F', 404, 'Not found'),
            ('/api/pilot/%2e%2e/pilot/readings', 404, 'Not found'),
            ('/api/pilot/session/', 404, 'Not found'),
            ('/api/pilot/export.csv/', 404, 'Not found'),
            ('/api/pilot/csrf/', 404, 'Not found'),
            ('/api//pilot/readings', 401, DEMO_TOKEN),
            ('/api/pilot%2freadings', 401, DEMO_TOKEN),
            ('/api/%70ilot/readings', 401, DEMO_TOKEN),
        )
        for path, expected_status, expected_error in variants:
            with self.subTest(method='GET', auth=True, path=path):
                self.assert_fixed_error(
                    self.request('GET', path, cookie=self.cookie_a),
                    expected_status, expected_error)

        # Unauthenticated calls to every pilot API variant still fail closed
        # 401 with fixed JSON; no path trick reaches data or bypasses auth.
        unauth_paths = ['//api/pilot/readings', '/api/pilot/readings'] + [
            path for path, _status, _error in variants]
        for path in unauth_paths:
            with self.subTest(method='GET', auth=False, path=path):
                self.assert_fixed_error(
                    self.request('GET', path),
                    401, (PILOT_SIGNIN, DEMO_TOKEN))

        # Pilot-only blocked legacy surfaces stay 404 under path tricks, with
        # or without auth, never leaking legacy content.
        blocked = (
            '/api/mining',
            '/api/mining/',
            '//api/mining',
            '/api//mining',
            '/api/./mining',
            '/api/mining%2f',
            '/api/mining%2F',
            '/api/mining/../mining',
            '/api/mining/%2e%2e/mining',
            '/pilot/extra',
            '/pilot/extra/',
            '/pilot%2Fextra',
            '/pilot%2F..%2Fpilot%2Fextra',
        )
        for path in blocked:
            for cookie in (None, self.cookie_a):
                with self.subTest(method='GET', blocked=path,
                                  auth=cookie is not None):
                    self.assert_fixed_error(
                        self.request('GET', path, cookie=cookie),
                        404, 'Not found')

        # /pilot page normalizes equivalently and stays the same HTML.
        page_baseline = self.request('GET', '/pilot')
        self.assertEqual(page_baseline[0], 200)
        self.assertEqual(page_baseline[1].get_all('Content-Type'),
                         ['text/html; charset=utf-8'])
        self.assert_no_redirect_and_no_leak(*page_baseline)
        self.assertIn(b'<html', page_baseline[2].lower())
        for path in ('/pilot/', '//pilot', '/pilot//', '/pilot/./',
                     '/pilot/../pilot'):
            for cookie in (None, self.cookie_a):
                with self.subTest(method='GET', page=path,
                                  auth=cookie is not None):
                    result = self.request('GET', path, cookie=cookie)
                    self.assertEqual(result[0], 200)
                    self.assertEqual(result[1].get_all('Content-Type'),
                                     ['text/html; charset=utf-8'])
                    self.assertEqual(result[2], page_baseline[2])
                    self.assert_no_redirect_and_no_leak(*result)

    def test_post_path_variants_never_bypass_auth_or_mutate_wrongly(self):
        measured = iso(datetime.now(UTC) - timedelta(minutes=3))
        valid_body = {
            'site_id': SITE_A, 'measured_at': measured,
            'tank_capacity_l': 500000, 'fuel_level_l': 180500,
            'burn_lph': 4200, 'reserve_l': 50000,
        }
        before_a = self.readings_count(self.tenant_a)
        before_b = self.readings_count(self.tenant_b)
        canonical = self.request(
            'POST', '/api/pilot/readings', body=valid_body,
            cookie=self.cookie_a)
        self.assert_json_success(canonical, 201)
        self.assertEqual(self.readings_count(self.tenant_a), before_a + 1)
        self.assertEqual(self.readings_count(self.tenant_b), before_b)

        variants = (
            ('/api/pilot/readings/', 404, 'Not found'),
            ('/api/pilot/readings//', 404, 'Not found'),
            ('/api/pilot/readings/.', 404, 'Not found'),
            ('/api/pilot/./readings', 404, 'Not found'),
            ('/api//pilot/readings', 401,
             'Pilot sessions cannot access demo APIs'),
            ('/api/pilot//readings', 404, 'Not found'),
            ('/api/pilot/../pilot/readings', 404, 'Not found'),
            ('/api/pilot/x/../readings', 404, 'Not found'),
            ('/api/pilot/%72eadings', 404, 'Not found'),
            ('/api/pilot/readings%2f', 404, 'Not found'),
            ('/api/pilot/readings%2F', 404, 'Not found'),
            ('/api/pilot%2freadings', 401,
             'Pilot sessions cannot access demo APIs'),
            ('/api/%70ilot/readings', 401,
             'Pilot sessions cannot access demo APIs'),
        )
        for path, expected_status, expected_error in variants:
            with self.subTest(method='POST', auth=True, path=path):
                a_before = self.readings_count(self.tenant_a)
                b_before = self.readings_count(self.tenant_b)
                self.assert_fixed_error(
                    self.request('POST', path, body=valid_body,
                                 cookie=self.cookie_a),
                    expected_status, expected_error)
                self.assertEqual(self.readings_count(self.tenant_a), a_before)
                self.assertEqual(self.readings_count(self.tenant_b), b_before)

        # `//api/...` collapses to `/api/...` in stdlib request parsing, so
        # that single variant must match canonical POST (201, one own row).
        a_before = self.readings_count(self.tenant_a)
        b_before = self.readings_count(self.tenant_b)
        self.assert_json_success(
            self.request('POST', '//api/pilot/readings', body=valid_body,
                         cookie=self.cookie_a), 201)
        self.assertEqual(self.readings_count(self.tenant_a), a_before + 1)
        self.assertEqual(self.readings_count(self.tenant_b), b_before)

        # Unauthenticated POST variants with CSRF still all fail 401 JSON.
        for path, _status, _error in variants + (
                ('//api/pilot/readings', 201, None),):
            with self.subTest(method='POST', auth=False, path=path):
                a_before = self.readings_count(self.tenant_a)
                b_before = self.readings_count(self.tenant_b)
                self.assert_fixed_error(
                    self.request('POST', path, body=valid_body),
                    401, (PILOT_SIGNIN, DEMO_TOKEN))
                self.assertEqual(self.readings_count(self.tenant_a), a_before)
                self.assertEqual(self.readings_count(self.tenant_b), b_before)

        # Missing CSRF still fails 403 on canonical and path-trick variants.
        for path in ('/api/pilot/readings', '/api/pilot/readings/',
                     '//api/pilot/readings', '/api/pilot/readings%2f',
                     '/api/pilot/%72eadings'):
            with self.subTest(method='POST', csrf=False, path=path):
                a_before = self.readings_count(self.tenant_a)
                self.assert_fixed_error(
                    self.request('POST', path, body=valid_body,
                                 cookie=self.cookie_a, csrf=False),
                    403, 'Same-origin authorization required. Reload the page.')
                self.assertEqual(self.readings_count(self.tenant_a), a_before)

    def test_login_logout_and_foreign_reading_path_tricks_fail_closed(self):
        creds = {'email': EMAIL_A, 'password': PASSWORD_A}
        # Leading `//` collapses to canonical login and succeeds with cookie.
        sessions_before = self.session_count()
        status, headers, raw, log_text = self.request(
            'POST', '//api/pilot/login', body=creds)
        payload = self.assert_json_success((status, headers, raw, log_text), 200)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        self.assertIsNotNone(headers.get('Set-Cookie'))
        self.assertEqual(self.session_count(), sessions_before + 1)
        issued = headers.get('Set-Cookie').split(';', 1)[0].split('=', 1)[1]
        self.assertEqual(
            self.service.auth.resolve_session(issued)['tenant_id'],
            self.tenant_a)

        # Non-canonical login variants never mint a session/cookie.
        for path in ('/api/pilot/login/', '/api/pilot/login//',
                     '/api/pilot/./login', '/api/pilot/%6cogin',
                     '/api/pilot//login'):
            with self.subTest(method='POST', login_variant=path):
                sessions_before = self.session_count()
                self.assert_fixed_error(
                    self.request('POST', path, body=creds),
                    401, PILOT_SIGNIN)
                self.assertEqual(self.session_count(), sessions_before)

        # Non-canonical logout variants fail 404 and keep the session active.
        for path in ('/api/pilot/logout/', '/api/pilot/logout//',
                     '/api/pilot/./logout', '/api/pilot/%6cogout',
                     '/api/pilot//logout'):
            with self.subTest(method='POST', logout_variant=path):
                token, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
                cookie = 'atlasiq_pilot_session=' + token
                self.assert_fixed_error(
                    self.request('POST', path, body={}, cookie=cookie),
                    404, 'Not found')
                self.assertEqual(
                    self.service.auth.resolve_session(token)['tenant_id'],
                    self.tenant_a)

        # Leading `//` collapses to canonical logout and revokes only its token.
        token, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        cookie = 'atlasiq_pilot_session=' + token
        status, headers, raw, log_text = self.request(
            'POST', '//api/pilot/logout', body={}, cookie=cookie)
        payload = self.assert_json_success((status, headers, raw, log_text), 200)
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertIn('Max-Age=0', headers.get('Set-Cookie', ''))
        with self.assertRaises(Exception):
            self.service.auth.resolve_session(token)

        # Foreign tenant reading stays hidden under canonical and path-trick
        # forms, including percent-encoded IDs.
        foreign_paths = (
            f'/api/pilot/readings/{self.reading_b}',
            f'/api/pilot/readings/{self.reading_b}/',
            f'/api/pilot/readings//{self.reading_b}',
            f'/api/pilot/readings/./{self.reading_b}',
            f'/api/pilot/readings/%2e%2e/{self.reading_b}',
            f'/api/pilot/%72eadings/{self.reading_b}',
            f'/api/pilot/readings/%72{self.reading_b[1:]}',
            f'//api/pilot/readings/{self.reading_b}',
        )
        for path in foreign_paths:
            with self.subTest(method='GET', foreign_path=path):
                self.assert_fixed_error(
                    self.request('GET', path, cookie=self.cookie_a),
                    404, ('Reading not found', 'Not found'))


if __name__ == '__main__':
    unittest.main()

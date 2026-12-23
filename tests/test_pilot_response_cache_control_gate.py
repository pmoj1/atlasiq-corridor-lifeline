"""A592: pilot authenticated-response Cache-Control gate.

Read-only audit of ``mining_server.Handler.security_headers`` and ``reply``:
every JSON/CSV/error response normally receives ``Cache-Control: no-store``;
the server never emits ``Pragma`` or ``Expires``. This gate proves that actual
behaviour with synthetic loopback pilot HTTP calls and asserts only observed
headers. If any authenticated/session/error response were cacheable or lacked
no-store it would be documented as a residual for a follow-up fix lane rather
than patched here.

Synthetic temp SSD SQLite + loopback only; no real users, customers, secrets,
provider/LLM calls, deployment, package installs or live network.
**NOT YET READY FOR PILOTS** retained.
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
from unittest.mock import patch

from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline.mining_server import (
    PILOT_ERROR_ENVELOPE_HEADER,
    PILOT_ERROR_ENVELOPE_MODE,
    MiningService,
)

UTC = timezone.utc
EMAIL_A = 'synthetic.a592.alpha@example.invalid'
EMAIL_B = 'synthetic.a592.bravo@example.invalid'
PASSWORD_A = 'synthetic-a592-alpha-password-1'
PASSWORD_B = 'synthetic-a592-bravo-password-2'
SITE_A = 'synthetic-a592-alpha-site'
SITE_B = 'synthetic-a592-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A592-SECRET-MARKER'
SECRET_PATH = '/synthetic/a592/private-cache.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
LEAK_MARKERS = (
    SECRET_MARKER, SECRET_PATH, SQL_MARKER, PASSWORD_A, PASSWORD_B,
    EMAIL_B, SITE_B,
)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')
STORE_ERROR = f'{SECRET_MARKER} {SECRET_PATH} {SQL_MARKER}'


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def reading_body(site_id):
    measured = iso(datetime.now(UTC) - timedelta(minutes=5))
    return {
        'site_id': site_id,
        'measured_at': measured,
        'tank_capacity_l': 500000,
        'fuel_level_l': 181000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotResponseCacheControlGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a592-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A592 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A592 Bravo')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A,
              'measured_at': iso(datetime.now(UTC) - timedelta(minutes=10)),
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B,
              'measured_at': iso(datetime.now(UTC) - timedelta(minutes=10)),
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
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

    def request(self, method, path, *, body=None, cookie=None, headers=None,
                csrf=True):
        request_headers = {'Origin': self.base, 'Connection': 'close'}
        if csrf:
            request_headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            request_headers['Cookie'] = cookie
        data = None
        if body is not None:
            if isinstance(body, bytes):
                data = body
            else:
                data = json.dumps(body).encode('utf-8')
            request_headers.setdefault('Content-Type', 'application/json')
        request_headers.update(headers or {})
        log = io.StringIO()
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request(method, path, body=data,
                             headers=request_headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def assert_cache_headers(self, status, headers, raw, log_text,
                             expected_status=None):
        if expected_status is not None:
            self.assertEqual(status, expected_status, raw[:300])
        # Assert actual multiplicity, not just first value.
        self.assertEqual(headers.get_all('Cache-Control'), ['no-store'])
        self.assertIsNone(headers.get('Pragma'))
        self.assertIsNone(headers.get('Expires'))
        self.assertIsNone(headers.get_all('Pragma'))
        self.assertIsNone(headers.get_all('Expires'))
        # Secondary integrity sanity: synthetic markers must not leak here.
        combined = raw.decode('utf-8', errors='replace') + '\n' + '\n'.join(
            f'{key}: {value}' for key, value in headers.items())
        for marker in (*LEAK_MARKERS, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)
            self.assertNotIn(marker, log_text, marker)

    def login(self, email=EMAIL_A, password=PASSWORD_A):
        status, headers, raw, log = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        return status, headers, raw, log

    def cookie_from_login(self, headers):
        set_cookie = headers.get('Set-Cookie')
        if not set_cookie:
            self.fail('login response did not set a pilot cookie')
        return set_cookie.split(';', 1)[0]

    def test_authenticated_pilot_api_responses_are_no_store_only(self):
        status, headers, raw, log = self.login()
        self.assert_cache_headers(status, headers, raw, log, 200)
        self.assertTrue(headers.get('Set-Cookie'))
        self.assertEqual(
            json.loads(raw.decode('utf-8'))['status'], 'authenticated')
        cookie = self.cookie_from_login(headers)

        # Authenticated pilot read/session API surfaces with synthetic data.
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
        for path in surfaces:
            with self.subTest(surface=path):
                status, hdrs, body, log = self.request(
                    'GET', path, cookie=cookie)
                self.assert_cache_headers(status, hdrs, body, log, 200)

        # Authenticated mutation success (201) also carries no-store only.
        status, hdrs, body, log = self.request(
            'POST', '/api/pilot/readings', cookie=cookie,
            body=reading_body(SITE_A))
        self.assert_cache_headers(status, hdrs, body, log, 201)

        # Authenticated logout (session termination) and post-logout 401.
        status, hdrs, body, log = self.request(
            'POST', '/api/pilot/logout', cookie=cookie)
        self.assert_cache_headers(status, hdrs, body, log, 200)
        self.assertEqual(json.loads(body.decode('utf-8')),
                         {'status': 'signed_out'})
        self.assertIn('Set-Cookie', hdrs)
        self.assertIn('Max-Age=0', hdrs.get('Set-Cookie', ''))
        status, hdrs, body, log = self.request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assert_cache_headers(status, hdrs, body, log, 401)

    def test_session_and_login_responses_header_audit(self):
        # Public CSRF bootstrap endpoint used with pilot sessions.
        status, headers, raw, log = self.request('GET', '/api/pilot/csrf')
        self.assert_cache_headers(status, headers, raw, log, 200)
        self.assertIn('csrf_token', json.loads(raw.decode('utf-8')))

        # Successful login response sets cookie; empty Pragma/Expires only.
        status, headers, raw, log = self.login()
        self.assert_cache_headers(status, headers, raw, log, 200)
        self.assertIsNotNone(headers.get('Set-Cookie'))
        cookie = self.cookie_from_login(headers)
        status, hdrs, body, log = self.request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assert_cache_headers(status, hdrs, body, log, 200)

        # Failed login (synthetic wrong password) is fixed 401 no-store.
        status, headers, raw, log = self.login(
            EMAIL_A, 'wrong-synthetic-a592-password')
        self.assert_cache_headers(status, headers, raw, log, 401)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(json.loads(raw.decode('utf-8'))['error'],
                         'Invalid email or password')

        # Logout clears cookie with no-store; no Pragma/Expires injected.
        status, headers, raw, log = self.request(
            'POST', '/api/pilot/logout', cookie=cookie)
        self.assert_cache_headers(status, headers, raw, log, 200)
        self.assertIn('Max-Age=0', headers.get('Set-Cookie', ''))

    def test_error_response_cache_headers_across_statuses(self):
        measured = iso(datetime.now(UTC) - timedelta(minutes=5))
        cases = (
            ('malformed_json', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a, 'body': b'{"site_id": "'},
             400),
            ('unauth_get', 'GET', '/api/pilot/readings', {}, 401),
            ('bad_host', 'GET', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'headers': {'Host': 'evil.invalid'}}, 403),
            ('missing_csrf', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a, 'csrf': False,
              'body': reading_body(SITE_A)}, 403),
            ('unknown_route', 'GET', '/api/pilot/a592-missing',
             {'cookie': self.cookie_a}, 404),
            ('foreign_reading', 'GET',
             f'/api/pilot/readings/{self.reading_b}',
             {'cookie': self.cookie_a}, 404),
            ('invalid_query', 'GET', '/api/pilot/readings?limit=0',
             {'cookie': self.cookie_a}, 422),
            ('validation_error', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'body': {'site_id': SITE_A, 'measured_at': measured,
                       'tank_capacity_l': 500000, 'fuel_level_l': -1,
                       'burn_lph': 0, 'reserve_l': 50000}}, 422),
            ('unsupported_method', 'PUT', '/api/pilot/readings', {}, 405),
        )
        for label, method, path, kwargs, expected in cases:
            with self.subTest(case=label):
                status, headers, raw, log = self.request(
                    method, path, **kwargs)
                self.assert_cache_headers(status, headers, raw, log, expected)
                self.assertIsNotNone(headers.get('X-Request-ID'))
                # A608: exact Allow only on the known-route 405 case.
                self.assertEqual(
                    headers.get('Allow'),
                    'GET, POST' if expected == 405 else None, label)
                if expected >= 400:
                    self.assertIn('request_id',
                                  json.loads(raw.decode('utf-8')))

        # Opt-in structured error envelope still has no-store only.
        status, headers, raw, log = self.request(
            'GET', '/api/pilot/readings?limit=0', cookie=self.cookie_a,
            headers={PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE})
        self.assert_cache_headers(status, headers, raw, log, 422)
        self.assertEqual(
            set(json.loads(raw.decode('utf-8'))),
            {'error_code', 'message', 'request_id', 'status'})

        # 429 rate-limited error through real read limiter (state restored).
        saved_limit = self.service.pilot_read_limit
        saved_limits = dict(self.service.limits)
        self.service.pilot_read_limit = 0
        try:
            status, headers, raw, log = self.request(
                'GET', '/api/pilot/readings', cookie=self.cookie_a)
            self.assert_cache_headers(status, headers, raw, log, 429)
        finally:
            self.service.pilot_read_limit = saved_limit
            self.service.limits = saved_limits

        # Injected 500 and 503 storage failures still carry no-store only.
        with patch.object(
                self.service.pilot_store, 'list_readings',
                side_effect=RuntimeError(STORE_ERROR)):
            status, headers, raw, log = self.request(
                'GET', '/api/pilot/readings', cookie=self.cookie_a)
            self.assert_cache_headers(status, headers, raw, log, 500)
            self.assertEqual(json.loads(raw.decode('utf-8'))['error'],
                             'Internal server error')
        with patch.object(
                self.service.agent_facade, 'tenant_summary',
                side_effect=facade.AgentFacadeStorageError(STORE_ERROR)):
            status, headers, raw, log = self.request(
                'GET', '/api/pilot/agents', cookie=self.cookie_a)
            self.assert_cache_headers(status, headers, raw, log, 503)
            self.assertEqual(json.loads(raw.decode('utf-8'))['error'],
                             'Storage unavailable')


if __name__ == '__main__':
    unittest.main()

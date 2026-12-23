"""A595: pilot content-negotiation / Accept-header honesty gate.

Read-only audit of ``mining_server.Handler.reply``/route handling: the server
ignores ``Accept`` and always uses the route's fixed representation (JSON for
pilot API routes, ``text/csv; charset=utf-8`` for export routes, HTML for
``/pilot``), with no ``406 Not Acceptable`` negotiation. This gate proves that
actual behaviour with synthetic loopback requests: varied/malformed/q-value
``Accept`` values never bypass auth, never turn API JSON/errors into HTML,
never turn HTML pages into JSON, and never leak tenant data, secrets or stack
traces.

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
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import (
    PILOT_ERROR_ENVELOPE_HEADER,
    PILOT_ERROR_ENVELOPE_MODE,
    MiningService,
)

UTC = timezone.utc
EMAIL_A = 'synthetic.a595.alpha@example.invalid'
EMAIL_B = 'synthetic.a595.bravo@example.invalid'
PASSWORD_A = 'synthetic-a595-alpha-password-1'
PASSWORD_B = 'synthetic-a595-bravo-password-2'
SITE_A = 'synthetic-a595-alpha-site'
SITE_B = 'synthetic-a595-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A595-ACCEPT-SECRET'
SECRET_PATH = '/synthetic/a595/private-accept.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
LEAK_MARKERS = (
    SECRET_MARKER, SECRET_PATH, SQL_MARKER, PASSWORD_A, PASSWORD_B,
    EMAIL_B, SITE_B,
)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')

# (label, raw Accept header value or None to omit the header).
ACCEPT_VARIANTS = (
    ('absent', None),
    ('empty', ''),
    ('json', 'application/json'),
    ('html', 'text/html'),
    ('any', '*/*'),
    ('json_q0', 'application/json;q=0'),
    ('html_preferred', 'text/html;q=0.9, application/json;q=0.1'),
    ('json_preferred', 'application/json;q=0.9, text/html;q=0.1'),
    ('wildcard_subtype', 'application/*'),
    ('text_plain', 'text/plain'),
    ('malformed_q', 'application/json;q=abc'),
    ('malformed_secret',
     f'text/html; q=;;;{SECRET_MARKER} {SECRET_PATH} {SQL_MARKER}'),
    ('html_wildcard_q', 'text/html, */*;q=0.8'),
)
MISSING = object()


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotContentNegotiationGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a595-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A595 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A595 Bravo')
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
            *LEAK_MARKERS, cls.tenant_b, cls.reading_b, *STACK_MARKERS,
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

    def request(self, method, path, *, accept=MISSING, cookie=None,
                headers=None):
        request_headers = {'Origin': self.base, 'Connection': 'close'}
        if accept is not MISSING and accept is not None:
            request_headers['Accept'] = accept
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        log = io.StringIO()
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request(method, path, headers=request_headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def assert_no_leak(self, headers, raw, log_text, status):
        combined_headers = '\n'.join(
            f'{key}: {value}' for key, value in headers.items())
        raw_text = raw.decode('utf-8', errors='replace')
        for marker in self.leak_markers:
            self.assertNotIn(marker, raw_text, marker)
            self.assertNotIn(marker, combined_headers, marker)
            self.assertNotIn(marker, log_text, marker)
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertTrue(record['route'].startswith('/api/'), record)
            self.assertRegex(record['request_id'], HEX32)

    def assert_json_message(self, status, headers, raw, log_text,
                            expected_status, *, exact_keys=None):
        self.assertEqual(status, expected_status, raw[:300])
        self.assertEqual(headers.get_all('Content-Type'),
                         ['application/json'])
        lowered = raw.lower()
        self.assertNotIn(b'<html', lowered)
        self.assertNotIn(b'<!doctype', lowered)
        payload = json.loads(raw.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        if exact_keys is not None:
            self.assertEqual(set(payload), set(exact_keys))
        self.assert_no_leak(headers, raw, log_text, status)
        return payload

    def assert_json_error(self, status, headers, raw, log_text,
                          expected_status):
        payload = self.assert_json_message(
            status, headers, raw, log_text, expected_status,
            exact_keys=('error', 'request_id'))
        self.assertIsInstance(payload['error'], str)
        self.assertTrue(payload['error'])
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'],
                         headers.get('X-Request-ID'))
        return payload

    def test_authenticated_pilot_api_responses_ignore_accept(self):
        for label, accept in ACCEPT_VARIANTS:
            with self.subTest(variant=label, surface='session'):
                status, hdrs, raw, log = self.request(
                    'GET', '/api/pilot/session', accept=accept,
                    cookie=self.cookie_a)
                payload = self.assert_json_message(
                    status, hdrs, raw, log, 200)
                self.assertEqual(payload['principal']['email'], EMAIL_A)
                self.assertEqual(
                    payload['principal']['tenant_id'], self.tenant_a)

            with self.subTest(variant=label, surface='readings'):
                status, hdrs, raw, log = self.request(
                    'GET', '/api/pilot/readings', accept=accept,
                    cookie=self.cookie_a)
                payload = self.assert_json_message(
                    status, hdrs, raw, log, 200)
                self.assertEqual(payload['count'], len(payload['items']))
                self.assertTrue(payload['items'])
                for item in payload['items']:
                    self.assertEqual(item['site_id'], SITE_A)
                    self.assertNotEqual(item['id'], self.reading_b)
                    self.assertEqual(item['id'], self.reading_a)

            with self.subTest(variant=label, surface='csv_export'):
                status, hdrs, raw, log = self.request(
                    'GET', '/api/pilot/export.csv', accept=accept,
                    cookie=self.cookie_a)
                self.assertEqual(status, 200, raw[:300])
                self.assertEqual(hdrs.get_all('Content-Type'),
                                 ['text/csv; charset=utf-8'])
                self.assertNotIn(b'<html', raw.lower())
                self.assertTrue(raw.strip())
                self.assert_no_leak(hdrs, raw, log, status)

            with self.subTest(variant=label, surface='invalid_query'):
                status, hdrs, raw, log = self.request(
                    'GET', '/api/pilot/readings?limit=0', accept=accept,
                    cookie=self.cookie_a)
                self.assert_json_error(status, hdrs, raw, log, 422)

            with self.subTest(variant=label, surface='foreign_reading'):
                status, hdrs, raw, log = self.request(
                    'GET', f'/api/pilot/readings/{self.reading_b}',
                    accept=accept, cookie=self.cookie_a)
                self.assert_json_error(status, hdrs, raw, log, 404)

            with self.subTest(variant=label, surface='unknown_route'):
                status, hdrs, raw, log = self.request(
                    'GET', f'/api/pilot/a595-{label}', accept=accept,
                    cookie=self.cookie_a)
                self.assert_json_error(status, hdrs, raw, log, 404)

    def test_unauthenticated_accept_never_returns_html_or_bypasses_auth(self):
        for label, accept in ACCEPT_VARIANTS:
            for path in (
                    '/api/pilot/readings',
                    '/api/pilot/session',
                    '/api/pilot/export.csv',
                    f'/api/pilot/readings/{self.reading_a}',
                    f'/api/pilot/a595-unauth-{label}'):
                with self.subTest(variant=label, path=path):
                    status, hdrs, raw, log = self.request(
                        'GET', path, accept=accept)
                    payload = self.assert_json_error(
                        status, hdrs, raw, log, 401)
                    self.assertIn('Sign in with a pilot account',
                                  payload['error'])
                    self.assertNotIn(self.reading_a,
                                     raw.decode('utf-8', errors='replace'))

    def test_error_paths_and_pilot_page_ignore_accept_honestly(self):
        # Bad Host remains fixed JSON 403 under HTML-preferring Accept.
        status, hdrs, raw, log = self.request(
            'GET', '/api/pilot/readings', accept='text/html',
            cookie=self.cookie_a, headers={'Host': 'evil.invalid'})
        payload = self.assert_json_error(status, hdrs, raw, log, 403)
        self.assertEqual(payload['error'], 'Host not allowed')

        # Unsupported method on a known route -> JSON 405 + Allow (A608),
        # not HTML, under an HTML-preferring Accept.
        status, hdrs, raw, log = self.request(
            'PUT', '/api/pilot/readings', accept='text/html',
            cookie=self.cookie_a)
        payload = self.assert_json_error(status, hdrs, raw, log, 405)
        self.assertEqual(payload['error'], 'Method not allowed')
        self.assertEqual(hdrs.get('Allow'), 'GET, POST')

        # Opt-in structured envelope still returns JSON under HTML Accept.
        status, hdrs, raw, log = self.request(
            'GET', '/api/pilot/readings?limit=0',
            accept='text/html;q=0.9, application/xml;q=0.8',
            cookie=self.cookie_a,
            headers={PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE})
        payload = self.assert_json_message(
            status, hdrs, raw, log, 422,
            exact_keys=('error_code', 'message', 'request_id', 'status'))
        self.assertEqual(payload['status'], 422)

        # Pilot HTML page ignores JSON Accept and stays HTML; malformed
        # Accept carrying secret markers is never echoed.
        for label, accept in (
                ('json', 'application/json'),
                ('html', 'text/html'),
                ('any', '*/*'),
                ('malformed_secret',
                 f'application/json; q=;;;{SECRET_MARKER} {SECRET_PATH}')):
            with self.subTest(page='pilot_html', variant=label):
                status, hdrs, raw, log = self.request(
                    'GET', '/pilot', accept=accept)
                self.assertEqual(status, 200, raw[:200])
                self.assertEqual(hdrs.get_all('Content-Type'),
                                 ['text/html; charset=utf-8'])
                self.assertIn(b'<html', raw.lower())
                self.assertNotIn(b'"error"', raw)
                self.assert_no_leak(hdrs, raw, log, status)


if __name__ == '__main__':
    unittest.main()

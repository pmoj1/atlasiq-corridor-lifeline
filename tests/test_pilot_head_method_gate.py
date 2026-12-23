"""A596 (assignment token A596 collided; claimed as A597) pilot HEAD-method honesty gate.

Read-only audit of ``mining_server.py``: the handler defines ``do_GET``,
``do_POST`` and ``do_DELETE`` but no ``do_HEAD``. A HEAD request therefore
reaches ``BaseHTTPRequestHandler.handle_one_request`` -> ``send_error(501)``
-> the custom ``send_error``/``reply`` path, which returns a fixed JSON error
body even though the request method is HEAD. It does not enter ``_handle_get``
or call service query methods, so it does not authenticate/read tenant data or
mutate stores. For pilot-only blocked legacy paths ``send_error`` returns the
fixed 404 Not found JSON instead. No production edits were made by this lane.

Actual behaviour proved here with synthetic temp data and an in-process
loopback server only: known health/pilot paths return 405 Method not allowed
with the route's exact ``Allow`` header (A608), JSON error body and fixed
security headers for anon/tenant A/tenant B/bogus cookies; unknown paths keep
generic 501 with no ``Allow``. HTTP clients see an empty HEAD body while the
raw wire response carries no body (A624 fix; Content-Length still 81,
HTTP/1.0 405 Method Not Allowed on known routes), so Content-Type/Content-Length differ from GET
and are not GET metadata. HEAD is uniformly unsupported (not an
auth/tenant/data oracle), never writes rows, sessions or audit entries
(including HEAD export/logout), and leaks no tenant data/secrets. Blocked
legacy paths return fixed 404 for HEAD; an invalid Host still returns generic
405 rather than GET's 403 Host gate (honest residual).

Honest residuals documented in DONE (not fixed here): HEAD is not implemented
and returns 405/501 instead of GET-equivalent metadata; custom ``reply``
no longer writes a body to the wire for HEAD (A624); status lines are HTTP/1.0; blocked legacy
paths branch to 404 instead of 405/501; Host/Origin/auth/rate-limit gates are
bypassed by the 405/501 branch (generic fixed error only, no data/state
effect). Synthetic local temp SQLite/loopback only; no
network, installs, secrets, real customers or email/buyer contact. **NOT YET
READY FOR PILOTS** retained.
"""
import hashlib
import http.client
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
import io
import json
import re
import socket
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService, PILOT_COOKIE

EMAIL_A = 'synthetic.a596.alpha@example.invalid'
EMAIL_B = 'synthetic.a596.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A596-Password-Alpha-1'
PASSWORD_B = 'Synthetic-A596-Password-Bravo-1'
SITE_A = 'a596-synthetic-site-alpha'
SITE_B = 'a596-synthetic-site-bravo'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')


class PilotHeadMethodGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a596-head-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.data = str(__import__('pathlib').Path(self.root) / 'data')
        self.service = MiningService(
            self.data, '', pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port

        self.tenant_a = self.service.auth.create_tenant(
            'A596 Synthetic Tenant Alpha')
        self.tenant_b = self.service.auth.create_tenant(
            'A596 Synthetic Tenant Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        token_b, _ = self.service.pilot_login(EMAIL_B, PASSWORD_B)
        self.cookie_a = f'{PILOT_COOKIE}={token_a}'
        self.cookie_b = f'{PILOT_COOKIE}={token_b}'
        self.token_a = token_a
        self.token_b = token_b
        self.service.pilot_store.insert_readings(self.tenant_a, [{
            'site_id': SITE_A,
            'measured_at': '2026-12-20T00:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': None,
            'next_delivery_l': None,
            'delivery_confirmed': False,
        }], actor=EMAIL_A, source='manual')
        self.service.pilot_store.insert_readings(self.tenant_b, [{
            'site_id': SITE_B,
            'measured_at': '2026-12-20T00:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 170000,
            'burn_lph': 3000,
            'reserve_l': 40000,
            'next_delivery_at': None,
            'next_delivery_l': None,
            'delivery_confirmed': False,
        }], actor=EMAIL_B, source='manual')
        self.markers = (
            EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
            self.tenant_a, self.tenant_b, SITE_A, SITE_B,
            token_a, token_b, self.service.csrf,
            '185000', '170000')

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, method, path, cookie=None, headers=None):
        connection = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=5)
        request_headers = dict(headers or {})
        if cookie is not None:
            request_headers['Cookie'] = cookie
        try:
            connection.request(method, path, headers=request_headers)
            response = connection.getresponse()
            pairs = response.getheaders()
            body = response.read()
            status = response.status
        finally:
            connection.close()
        return status, pairs, body

    @staticmethod
    def _header(pairs, name):
        for key, value in pairs:
            if key.lower() == name.lower():
                return value
        return None

    def _raw_request(self, method, path, cookie=None, host=None):
        connection = socket.create_connection(('127.0.0.1', self.port),
                                              timeout=5)
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: {host or f"127.0.0.1:{self.port}"}',
            'Connection: close',
        ]
        if cookie is not None:
            lines.append(f'Cookie: {cookie}')
        connection.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        chunks = []
        try:
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            connection.close()
        data = b''.join(chunks)
        head, _, body = data.partition(b'\r\n\r\n')
        raw_lines = head.decode('latin-1').split('\r\n')
        pairs = []
        for line in raw_lines[1:]:
            if ':' in line:
                key, value = line.split(':', 1)
                pairs.append((key.strip(), value.strip()))
        return raw_lines[0], pairs, body

    def _assert_no_markers(self, text):
        for marker in self.markers:
            self.assertNotIn(marker, text)

    def _db_snapshot(self):
        auth_path = __import__('pathlib').Path(self.data) / 'auth.sqlite3'
        pilot_path = __import__('pathlib').Path(self.data) / 'pilot.sqlite3'
        with sqlite3.connect(
                auth_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            auth_counts = {
                'tenants': db.execute('SELECT COUNT(*) FROM tenants').fetchone()[0],
                'users': db.execute('SELECT COUNT(*) FROM users').fetchone()[0],
                'sessions': db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
                'auth_audit': db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                'auth_head': db.execute(
                    'SELECT entry_hash FROM auth_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
            }
        with sqlite3.connect(
                pilot_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            pilot_counts = {
                'readings': db.execute(
                    'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                'pilot_audit': db.execute(
                    'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                'pilot_head': db.execute(
                    'SELECT entry_hash FROM pilot_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
            }
        return auth_counts, pilot_counts

    def test_head_uniform_405_known_501_unknown_all_identities(self):
        # (path, expected HEAD status, exact Allow or None) -- A608 known
        # routes 405 + Allow; the unknown route keeps generic 501, no Allow.
        routes = (
            ('/api/health', 405, 'GET'), ('/api/ready', 405, 'GET'),
            ('/api/pilot/session', 405, 'GET'),
            ('/api/pilot/sites', 405, 'GET'),
            ('/api/pilot/readings', 405, 'GET, POST'),
            ('/api/pilot/audit', 405, 'GET'),
            ('/api/pilot/export.csv', 405, 'GET'),
            ('/api/pilot/csrf', 405, 'GET'),
            (f'/api/pilot/sites/{SITE_A}/runway', 405, 'GET'),
            ('/api/pilot/unknown', 501, None),
        )
        paths = tuple(path for path, _status, _allow in routes)
        identities = (
            ('anon', None),
            ('tenant-a', self.cookie_a),
            ('tenant-b', self.cookie_b),
            ('bogus', f'{PILOT_COOKIE}=bogus'),
        )
        # GET statuses differ by auth/tenant/route, never 405/501 here.
        get_reference = {}
        for path in paths:
            for label, cookie in identities:
                status, _pairs, _body = self._request('GET', path, cookie)
                self.assertNotIn(status, (405, 501), (path, label))
                get_reference[(path, label)] = status
        self.assertEqual(get_reference[('/api/health', 'anon')], 200)
        self.assertEqual(get_reference[('/api/ready', 'anon')], 200)
        self.assertEqual(get_reference[('/api/pilot/session', 'anon')], 401)
        self.assertEqual(get_reference[('/api/pilot/session', 'tenant-a')], 200)
        self.assertEqual(get_reference[('/api/pilot/session', 'tenant-b')], 200)
        self.assertEqual(get_reference[('/api/pilot/sites', 'anon')], 401)
        self.assertEqual(get_reference[('/api/pilot/sites', 'tenant-a')], 200)
        self.assertEqual(get_reference[('/api/pilot/sites', 'tenant-b')], 200)
        self.assertEqual(get_reference[('/api/pilot/unknown', 'tenant-a')], 404)

        log = io.StringIO()
        with redirect_stderr(log):
            for path, expected_status, allow in routes:
                observed = []
                for label, cookie in identities:
                    status, pairs, body = self._request('HEAD', path, cookie)
                    observed.append(status)
                    self.assertEqual(status, expected_status, (path, label))
                    self.assertEqual(self._header(pairs, 'Allow'), allow,
                                     (path, label))
                    self.assertEqual(body, b'')
                    self.assertEqual(
                        self._header(pairs, 'Content-Type'),
                        'application/json')
                    self.assertEqual(
                        self._header(pairs, 'Content-Length'), '81')
                    self.assertEqual(
                        self._header(pairs, 'Cache-Control'), 'no-store')
                    self.assertEqual(
                        self._header(pairs, 'X-Content-Type-Options'),
                        'nosniff')
                    self.assertEqual(
                        self._header(pairs, 'Referrer-Policy'), 'no-referrer')
                    request_id = self._header(pairs, 'X-Request-ID')
                    self.assertRegex(request_id, REQUEST_ID_RE)
                    self.assertNotIn('Set-Cookie', [key for key, _ in pairs])
                    self.assertNotIn('Location', [key for key, _ in pairs])
                    self.assertNotIn(
                        'Content-Disposition', [key for key, _ in pairs])
                    self._assert_no_markers(repr(pairs))
                self.assertEqual(observed, [expected_status] * 4)

        log_lines = [line for line in log.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(log_lines), len(routes) * len(identities))
        expected_logs = [
            (expected_status,
             'MethodNotAllowed' if expected_status == 405
             else 'UnsupportedMethod')
            for _path, expected_status, _allow in routes
            for _identity in identities]
        for line, (expected_status, error_class) in zip(
                log_lines, expected_logs):
            record = json.loads(line)
            self.assertEqual(
                set(record),
                {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], expected_status)
            self.assertEqual(record['error_class'], error_class)
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertNotIn('@', record['route'])
            self._assert_no_markers(line)

    def test_head_wire_body_and_content_headers_differ_from_get(self):
        # Raw wire: HEAD carries no body (A624); Content-Length is GET-equivalent.
        raw_status, raw_headers, raw_body = self._raw_request(
            'HEAD', '/api/health')
        self.assertEqual(raw_status, 'HTTP/1.0 405 Method Not Allowed')
        self.assertEqual(self._header(raw_headers, 'Allow'), 'GET')
        self.assertEqual(self._header(raw_headers, 'Server'), 'AtlasIQ')
        self.assertEqual(
            self._header(raw_headers, 'Content-Type'), 'application/json')
        self.assertEqual(self._header(raw_headers, 'Content-Length'), '81')
        self.assertEqual(raw_body, b'')
        self.assertRegex(self._header(raw_headers, 'X-Request-ID'),
                         REQUEST_ID_RE)
        self._assert_no_markers(repr(raw_headers))

        # Standard HTTP client sees an empty HEAD body; GET health has its own
        # 200 metadata/body and different Content-Length (71 vs 81).
        status, pairs, body = self._request('HEAD', '/api/health')
        self.assertEqual(status, 405)
        self.assertEqual(self._header(pairs, 'Allow'), 'GET')
        self.assertEqual(body, b'')
        self.assertEqual(self._header(pairs, 'Content-Length'), '81')
        get_status, get_pairs, get_body = self._request('GET', '/api/health')
        self.assertEqual(get_status, 200)
        self.assertEqual(
            json.loads(get_body),
            {'service': 'AtlasIQ mining demo', 'status': 'ok',
             'mode': 'synthetic'})
        self.assertEqual(self._header(get_pairs, 'Content-Type'),
                         'application/json')
        self.assertEqual(self._header(get_pairs, 'Content-Length'),
                         str(len(get_body)))
        self.assertEqual(len(get_body), 71)
        self.assertNotEqual(self._header(pairs, 'Content-Length'),
                            self._header(get_pairs, 'Content-Length'))

        # GET export is tenant-A CSV (and mutates audit); HEAD export is a fixed
        # 405 JSON error, no CSV headers, no tenant rows, empty client body.
        get_export_status, get_export_headers, get_export_body = self._request(
            'GET', '/api/pilot/export.csv', self.cookie_a)
        self.assertEqual(get_export_status, 200)
        self.assertEqual(
            self._header(get_export_headers, 'Content-Type'),
            'text/csv; charset=utf-8')
        self.assertIn('attachment; filename=',
                      self._header(get_export_headers, 'Content-Disposition'))
        self.assertEqual(
            self._header(get_export_headers, 'Content-Length'),
            str(len(get_export_body)))
        self.assertIn(SITE_A.encode(), get_export_body)
        self.assertNotIn(SITE_B.encode(), get_export_body)
        self.assertNotEqual(len(get_export_body), 81)
        head_status, head_headers, head_body = self._request(
            'HEAD', '/api/pilot/export.csv', self.cookie_a)
        self.assertEqual(head_status, 405)
        self.assertEqual(self._header(head_headers, 'Allow'), 'GET')
        self.assertEqual(head_body, b'')
        self.assertEqual(
            self._header(head_headers, 'Content-Type'), 'application/json')
        self.assertEqual(
            self._header(head_headers, 'Content-Length'), '81')
        self.assertIsNone(self._header(head_headers, 'Content-Disposition'))
        self._assert_no_markers(repr(head_headers))
        raw_head_status, _raw_head_headers, raw_export_body = self._raw_request(
            'HEAD', '/api/pilot/export.csv', self.cookie_a)
        self.assertEqual(raw_head_status, 'HTTP/1.0 405 Method Not Allowed')
        self.assertEqual(raw_export_body, b'')

        # Public CSRF GET returns token; HEAD returns fixed error without it.
        csrf_get_status, _csrf_get_headers, csrf_get_body = self._request(
            'GET', '/api/pilot/csrf')
        self.assertEqual(csrf_get_status, 200)
        self.assertEqual(
            json.loads(csrf_get_body)['csrf_token'], self.service.csrf)
        csrf_head_status, csrf_head_headers, csrf_head_body = self._request(
            'HEAD', '/api/pilot/csrf', self.cookie_a)
        self.assertEqual(csrf_head_status, 405)
        self.assertEqual(self._header(csrf_head_headers, 'Allow'), 'GET')
        self.assertEqual(csrf_head_body, b'')
        self.assertEqual(
            self._header(csrf_head_headers, 'Content-Type'),
            'application/json')
        self.assertEqual(
            self._header(csrf_head_headers, 'Content-Length'), '81')
        self._assert_no_markers(repr(csrf_head_headers))

    def test_head_never_mutates_state_and_get_remains_tenant_isolated(self):
        before = self._db_snapshot()
        # Known routes 405 (logout is POST-only, still known); unknown 501.
        head_routes = (
            ('/api/health', 405), ('/api/ready', 405),
            ('/api/pilot/session', 405), ('/api/pilot/sites', 405),
            ('/api/pilot/readings', 405), ('/api/pilot/audit', 405),
            ('/api/pilot/export.csv', 405), ('/api/pilot/csrf', 405),
            ('/api/pilot/logout', 405), ('/api/pilot/unknown', 501),
            (f'/api/pilot/sites/{SITE_B}/export.csv', 405),
        )
        with redirect_stderr(io.StringIO()):
            for path, expected_status in head_routes:
                for cookie in (None, self.cookie_a, self.cookie_b,
                               f'{PILOT_COOKIE}=bogus'):
                    for _ in range(2):
                        status, _pairs, body = self._request(
                            'HEAD', path, cookie)
                        self.assertEqual(status, expected_status, path)
                        self.assertEqual(body, b'')
        self.assertEqual(self._db_snapshot(), before)

        # Sessions survived HEAD logout attempts; tenant GETs stay isolated.
        self.assertEqual(
            self._request('GET', '/api/pilot/session', self.cookie_a)[0], 200)
        self.assertEqual(
            self._request('GET', '/api/pilot/session', self.cookie_b)[0], 200)
        status, _pairs, body_a = self._request(
            'GET', '/api/pilot/export.csv', self.cookie_a)
        self.assertEqual(status, 200)
        self.assertIn(SITE_A.encode(), body_a)
        self.assertNotIn(SITE_B.encode(), body_a)
        self.assertNotIn(EMAIL_B.encode(), body_a)
        status, _pairs, body_b = self._request(
            'GET', '/api/pilot/export.csv', self.cookie_b)
        self.assertEqual(status, 200)
        self.assertIn(SITE_B.encode(), body_b)
        self.assertNotIn(SITE_A.encode(), body_b)
        self.assertNotIn(EMAIL_A.encode(), body_b)
        # Tenant A cannot GET tenant B site export; HEAD remains generic 405.
        status, _pairs, body = self._request(
            'GET', f'/api/pilot/sites/{SITE_B}/export.csv', self.cookie_a)
        self.assertEqual(status, 404)
        self.assertNotIn(SITE_B, body.decode('utf-8'))
        status, pairs, body = self._request(
            'HEAD', f'/api/pilot/sites/{SITE_B}/export.csv', self.cookie_a)
        self.assertEqual(status, 405)
        self.assertEqual(self._header(pairs, 'Allow'), 'GET')
        self.assertEqual(body, b'')
        # GET export appended audit rows; only A's GET was authorized above.
        after = self._db_snapshot()
        self.assertGreater(after[1]['pilot_audit'],
                           before[1]['pilot_audit'])

    def test_head_blocked_legacy_routes_and_invalid_host_residuals(self):
        # In pilot-only mode blocked legacy paths return fixed 404 JSON for
        # both GET and HEAD (not 405/501); raw wire carries no HEAD body (A624).
        for path in ('/api/v1/health/ready', '/api/mining/demo'):
            get_status, get_pairs, get_body = self._request('GET', path)
            self.assertEqual(get_status, 404)
            get_payload = json.loads(get_body)
            self.assertEqual(get_payload['error'], 'Not found')
            self.assertEqual(
                self._header(get_pairs, 'Content-Type'), 'application/json')
            head_status, head_pairs, head_body = self._request(
                'HEAD', path, self.cookie_a)
            self.assertEqual(head_status, 404)
            self.assertEqual(head_body, b'')
            self.assertEqual(
                self._header(head_pairs, 'Content-Type'), 'application/json')
            self.assertEqual(
                self._header(head_pairs, 'Content-Length'),
                str(len(get_body)))
            raw_status, _raw_pairs, raw_body = self._raw_request(
                'HEAD', path)
            self.assertEqual(raw_status, 'HTTP/1.0 404 Not Found')
            self.assertEqual(raw_body, b'')

        # Invalid Host: GET is stopped by the Host gate (403); HEAD on the
        # known health route reaches generic 405 without evaluating Host,
        # leaking nothing.
        raw_get_status, raw_get_headers, raw_get_body = self._raw_request(
            'GET', '/api/health', host='evil.example')
        self.assertEqual(raw_get_status, 'HTTP/1.0 403 Forbidden')
        self.assertEqual(
            json.loads(raw_get_body)['error'], 'Host not allowed')
        raw_head_status, raw_head_headers, raw_head_body = self._raw_request(
            'HEAD', '/api/health', host='evil.example')
        self.assertEqual(raw_head_status, 'HTTP/1.0 405 Method Not Allowed')
        self.assertEqual(self._header(raw_head_headers, 'Allow'), 'GET')
        self.assertEqual(
            self._header(raw_head_headers, 'Content-Type'), 'application/json')
        self.assertEqual(
            self._header(raw_head_headers, 'Content-Length'), '81')
        self.assertEqual(raw_head_body, b'')
        self._assert_no_markers(raw_get_body.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()

"""A602 pilot partial/slow request robustness gate.

Read-only audit of ``mining_server.py`` request handling:
- Handler setup sets the per-connection socket timeout to
  ``service.request_timeout`` (default 15s; this gate sets 0.6s on the local
  in-process test service for deterministic short waits).
- ``read_body`` enforces one total deadline per request and raises
  ``BodyReadTimeout`` or ``ValueError('Incomplete body')``; JSON/CSV handlers
  validate the full bounded body before calling service mutations. Truncated
  bodies on login/readings return fixed 400 errors without writing rows;
  authenticated truncated import/delete paths record their bounded rejection
  audit rows (``pilot_audit``/``tenant_audit_log``) without changing readings.
- ``BaseHTTPRequestHandler`` parses headers until blank line OR EOF. Honest
  residual found and asserted below: a request whose complete required headers
  arrive without the final blank line, followed by client half-close EOF, is
  treated as a complete request; ``POST /api/pilot/logout`` with
  ``Content-Length: 0`` and all required headers therefore returns 200 and
  revokes the session. This is a real framing gap, documented in DONE rather
  than fixed in backend code here.
- Existing coverage audited without reference to edits: no current test file
  targets partial/slow raw request framing end-to-end.

All sockets are loopback/local synthetic temp SQLite on SSD; no external
network, installs, secrets, real customers or email/buyer contact. **NOT YET
READY FOR PILOTS** retained.
"""
import hashlib
import http.client
from contextlib import redirect_stderr
import io
import json
import re
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from corridor_lifeline.mining_server import MiningService, PILOT_COOKIE

EMAIL = 'synthetic.a602.alpha@example.invalid'
PASSWORD = 'Synthetic-A602-Password-Alpha-1'
SITE = 'a602-synthetic-site'
OTHER_SITE = 'a602-other-site'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
SAFE_LOG_KEYS = {'request_id', 'route', 'status', 'error_class'}


class PilotPartialRequestGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a602-partial-req-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        self.service = MiningService(
            str(self.data), '', pilot_only=True, auth_iterations=1000)
        self.service.request_timeout = 0.6
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.csrf = self.service.csrf

        self.tenant = self.service.auth.create_tenant('A602 Synthetic Tenant')
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        self.token, self.principal = self.service.pilot_login(EMAIL, PASSWORD)
        self.cookie = f'{PILOT_COOKIE}={self.token}'
        self.service.pilot_store.insert_readings(self.tenant, [{
            'site_id': SITE,
            'measured_at': '2026-12-20T00:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': None,
            'next_delivery_l': None,
            'delivery_confirmed': False,
        }], actor=EMAIL, source='manual')
        self.markers = (
            EMAIL, PASSWORD, self.token, self.csrf, SITE, OTHER_SITE,
            str(self.root), 'Traceback (most recent', 'sqlite3.',
            'File "', '185000')

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, method, path, *, body=None, cookie=None,
                 content_type='application/json', include_origin=False):
        connection = http.client.HTTPConnection(
            '127.0.0.1', self.port, timeout=3)
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = content_type
            headers['Content-Length'] = str(len(data))
        if include_origin:
            headers['Origin'] = self.base
            headers['X-AtlasIQ-Token'] = self.csrf
        if cookie:
            headers['Cookie'] = cookie
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            pairs = response.getheaders()
            raw = response.read()
            status = response.status
        finally:
            connection.close()
        return status, pairs, raw

    @staticmethod
    def _header(pairs, name):
        for key, value in pairs:
            if key.lower() == name.lower():
                return value
        return None

    def _state(self):
        auth_path = self.data / 'auth.sqlite3'
        pilot_path = self.data / 'pilot.sqlite3'
        with sqlite3.connect(
                auth_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            auth = {
                'auth_audit': db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                'sessions': db.execute(
                    'SELECT COUNT(*) FROM sessions').fetchone()[0],
                'sessions_active': db.execute(
                    'SELECT COUNT(*) FROM sessions WHERE revoked=0'
                ).fetchone()[0],
                'auth_head': db.execute(
                    'SELECT entry_hash FROM auth_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
            }
        with sqlite3.connect(
                pilot_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            pilot = {
                'readings': db.execute(
                    'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                'reading_rows': sorted(tuple(row) for row in db.execute(
                    'SELECT tenant_id, site_id FROM pilot_readings').fetchall()),
                'pilot_audit': db.execute(
                    'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                'pilot_head': db.execute(
                    'SELECT entry_hash FROM pilot_audit ORDER BY id DESC LIMIT 1'
                ).fetchone(),
                'tenant_audit': db.execute(
                    'SELECT COUNT(*) FROM tenant_audit_log').fetchone()[0],
            }
        return auth, pilot

    def _raw(self, chunks, *, half_close=True, read_timeout=3.0):
        connection = socket.create_connection(
            ('127.0.0.1', self.port), timeout=1.0)
        connection.settimeout(read_timeout)
        started = time.monotonic()
        chunks = list(chunks)
        try:
            for chunk in chunks:
                connection.sendall(chunk)
            if half_close:
                try:
                    connection.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            data = b''
            while True:
                part = connection.recv(65536)
                if not part:
                    break
                data += part
        finally:
            connection.close()
        return data, time.monotonic() - started

    def _parse_response(self, data):
        head, _, body = data.partition(b'\r\n\r\n')
        lines = head.decode('latin-1').split('\r\n')
        status = int(lines[0].split(' ')[1])
        pairs = []
        for line in lines[1:]:
            if ':' in line:
                key, value = line.split(':', 1)
                pairs.append((key.strip(), value.strip()))
        return status, pairs, body

    def _assert_safe_error(self, response_data, *, expected_status,
                           expected_error):
        status, pairs, body = self._parse_response(response_data)
        self.assertEqual(status, expected_status)
        self.assertEqual(self._header(pairs, 'Content-Type'),
                         'application/json')
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(payload.get('error'), expected_error)
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        for marker in self.markers:
            self.assertNotIn(marker, body.decode('utf-8', 'replace'))
            self.assertNotIn(marker, repr(pairs))
        return pairs, payload

    def _assert_logs_safe(self, log_text, expected_statuses):
        lines = [line for line in log_text.splitlines() if line.strip()]
        self.assertTrue(lines)
        for line in lines:
            record = json.loads(line)
            self.assertEqual(set(record), SAFE_LOG_KEYS)
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertIn(record['status'], expected_statuses)
            self.assertNotIn('@', record['route'])
            for marker in self.markers:
                self.assertNotIn(marker, line)

    def _well_formed_health(self):
        status, pairs, body = self._request('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body),
            {'service': 'AtlasIQ mining demo', 'status': 'ok',
             'mode': 'synthetic'})
        return status

    def _well_formed_login(self):
        status, pairs, body = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL, 'password': PASSWORD},
            include_origin=True)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload['status'], 'authenticated')
        set_cookie = self._header(pairs, 'Set-Cookie')
        self.assertTrue(set_cookie.startswith(f'{PILOT_COOKIE}='))
        return set_cookie.split(';', 1)[0], payload

    def test_truncated_request_line_and_headers_fail_closed_and_responsive(self):
        before = self._state()
        log = io.StringIO()
        with redirect_stderr(log):
            # Partial request line cut off before HTTP version; half-close so
            # the server can finish its fixed error response.
            data, elapsed = self._raw([b'POST /api/pilot/log'])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400, expected_error='Bad request')

            # Truncated headers (missing Origin/CSRF/terminating blank line)
            # on login; server sees EOF at header boundary and fails closed.
            host = f'Host: 127.0.0.1:{self.port}\r\n'
            partial = (
                f'POST /api/pilot/login HTTP/1.1\r\n{host}'
                'Content-Type: application/json\r\n').encode()
            data, elapsed = self._raw([partial])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=403,
                expected_error='Same-origin authorization required. Reload the page.')

            # Truncated headers on authenticated ingestion route also fail
            # closed before any reading/audit mutation.
            ingestion_partial = (
                f'POST /api/pilot/readings HTTP/1.1\r\n{host}'
                'Content-Type: application/json\r\n').encode()
            data, elapsed = self._raw([ingestion_partial])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=403,
                expected_error='Same-origin authorization required. Reload the page.')

            # Complete required headers but body still truncated and no final
            # header blank line; handler rejects incomplete JSON body.
            login_body = json.dumps(
                {'email': EMAIL, 'password': PASSWORD}).encode()
            truncated_login = (
                f'POST /api/pilot/login HTTP/1.1\r\n{host}'
                f'Origin: {self.base}\r\n'
                f'X-AtlasIQ-Token: {self.csrf}\r\n'
                'Content-Type: application/json\r\n'
                f'Content-Length: {len(login_body) + 50}\r\n').encode()
            data, elapsed = self._raw([truncated_login + login_body])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400,
                expected_error=('Invalid request. Check required fields and '
                                'send one bounded JSON object.'))
        self._assert_logs_safe(log.getvalue(), {400, 403})
        self.assertEqual(self._state(), before)
        # Existing session still valid and a subsequent request works.
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self._well_formed_health(), 200)

    def test_truncated_headers_without_blank_line_logout_is_processed_residual(self):
        before_auth, before_pilot = self._state()
        self.assertEqual(before_auth['sessions_active'], 1)
        host = f'Host: 127.0.0.1:{self.port}\r\n'
        # Every required header is present and Content-Length is 0, but the
        # terminating CRLFCRLF is absent; BaseHTTPRequestHandler treats EOF as
        # end-of-headers and the handler processes logout (honest residual).
        truncated_logout = (
            f'POST /api/pilot/logout HTTP/1.1\r\n{host}'
            f'Origin: {self.base}\r\n'
            f'X-AtlasIQ-Token: {self.csrf}\r\n'
            f'Cookie: {self.cookie}\r\n'
            'Content-Type: application/json\r\n'
            'Content-Length: 0\r\n').encode()
        log = io.StringIO()
        with redirect_stderr(log):
            data, elapsed = self._raw([truncated_logout])
        self.assertLess(elapsed, 2.0)
        status, pairs, body = self._parse_response(data)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'status': 'signed_out'})
        set_cookie = self._header(pairs, 'Set-Cookie') or ''
        self.assertIn(f'{PILOT_COOKIE}=;', set_cookie)
        self.assertNotIn(self.token, data.decode('latin-1'))
        for marker in (EMAIL, PASSWORD, str(self.root), 'Traceback'):
            self.assertNotIn(marker, data.decode('latin-1'))
        self.assertEqual(log.getvalue(), '')
        after_auth, after_pilot = self._state()
        self.assertEqual(after_auth['sessions_active'], 0)
        self.assertEqual(after_auth['auth_audit'],
                         before_auth['auth_audit'] + 1)
        self.assertEqual(after_pilot, before_pilot)
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie)
        self.assertEqual(status, 401)
        # Server remains responsive: fresh well-formed login and health work.
        new_cookie, _payload = self._well_formed_login()
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=new_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self._well_formed_health(), 200)

    def test_truncated_bodies_close_mid_body_without_partial_readings(self):
        before_auth, before_pilot = self._state()
        baseline = self._state()
        host = f'Host: 127.0.0.1:{self.port}\r\n'
        common = (
            f'Origin: {self.base}\r\n'
            f'X-AtlasIQ-Token: {self.csrf}\r\n'
            f'Cookie: {self.cookie}\r\n')
        log = io.StringIO()
        with redirect_stderr(log):
            # Truncated JSON login body: no session/auth audit mutation.
            login_data = (
                f'POST /api/pilot/login HTTP/1.1\r\n{host}{common}'
                'Content-Type: application/json\r\n'
                'Content-Length: 200\r\n\r\n'
                '{"email":"' + EMAIL[:10]).encode()
            data, elapsed = self._raw([login_data])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400,
                expected_error=('Invalid request. Check required fields and '
                                'send one bounded JSON object.'))
            self.assertEqual(self._state(), baseline)

            # Truncated JSON reading body: no reading/audit mutation.
            readings_data = (
                f'POST /api/pilot/readings HTTP/1.1\r\n{host}{common}'
                'Content-Type: application/json\r\n'
                'Content-Length: 300\r\n\r\n'
                f'{{"site_id":"{OTHER_SITE}","measured_at":"2026-12-20').encode()
            data, elapsed = self._raw([readings_data])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400,
                expected_error=('Invalid request. Check required fields and '
                                'send one bounded JSON object.'))
            self.assertEqual(self._state(), baseline)

            # Truncated CSV import: no reading created, but bounded rejection
            # audit rows are recorded (actual residual; no partial rows).
            import_data = (
                f'POST /api/pilot/readings/import HTTP/1.1\r\n{host}{common}'
                'Content-Type: text/csv\r\n'
                'Content-Length: 200\r\n\r\n'
                'site_id,measured_at\n' + OTHER_SITE).encode()
            data, elapsed = self._raw([import_data])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400,
                expected_error='Invalid CSV request')
            mid_auth, mid_pilot = self._state()
            self.assertEqual(mid_auth, before_auth)
            self.assertEqual(mid_pilot['readings'],
                             before_pilot['readings'])
            self.assertEqual(mid_pilot['reading_rows'],
                             before_pilot['reading_rows'])
            self.assertEqual(mid_pilot['pilot_audit'],
                             before_pilot['pilot_audit'] + 1)
            self.assertEqual(mid_pilot['tenant_audit'],
                             before_pilot['tenant_audit'] + 1)

            # Truncated DELETE body: reading survives; bounded rejection audit
            # rows recorded, no partial deletion.
            delete_data = (
                f'DELETE /api/pilot/sites/{SITE}/readings HTTP/1.1\r\n'
                f'{host}{common}'
                'Content-Type: application/json\r\n'
                'Content-Length: 100\r\n\r\n'
                f'{{"confirm":"{SITE[:6]}').encode()
            data, elapsed = self._raw([delete_data])
            self.assertLess(elapsed, 2.0)
            self._assert_safe_error(
                data, expected_status=400, expected_error='Invalid request')
            final_auth, final_pilot = self._state()
            self.assertEqual(final_auth, before_auth)
            self.assertEqual(final_pilot['readings'],
                             before_pilot['readings'])
            self.assertEqual(final_pilot['reading_rows'],
                             before_pilot['reading_rows'])
            self.assertEqual(final_pilot['pilot_audit'],
                             before_pilot['pilot_audit'] + 2)
            self.assertEqual(final_pilot['tenant_audit'],
                             before_pilot['tenant_audit'] + 2)
        self._assert_logs_safe(log.getvalue(), {400})
        for text in [log.getvalue()]:
            for marker in (EMAIL, PASSWORD, self.token, self.csrf,
                           str(self.root), SITE, OTHER_SITE, '185000'):
                self.assertNotIn(marker, text)
        # Subsequent well-formed request works and original reading intact.
        self.assertEqual(self._well_formed_health(), 200)
        status, _pairs, body = self._request(
            'GET', '/api/pilot/readings', cookie=self.cookie)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['items'][0]['site_id'], SITE)
        self.assertEqual(payload['items'][0]['fuel_level_l'], 185000)

    def test_fragmented_valid_headers_succeed_on_auth_and_ingestion_routes(self):
        host = f'Host: 127.0.0.1:{self.port}\r\n'
        # Fragmented valid login headers + body in small writes.
        login_body = json.dumps(
            {'email': EMAIL, 'password': PASSWORD}).encode()
        login_headers = (
            f'POST /api/pilot/login HTTP/1.1\r\n{host}'
            f'Origin: {self.base}\r\n'
            f'X-AtlasIQ-Token: {self.csrf}\r\n'
            'Content-Type: application/json\r\n'
            f'Content-Length: {len(login_body)}\r\n'
            'Connection: close\r\n\r\n').encode()
        connection = socket.create_connection(
            ('127.0.0.1', self.port), timeout=1.0)
        connection.settimeout(3.0)
        started = time.monotonic()
        try:
            for index in range(0, len(login_headers), 5):
                connection.sendall(login_headers[index:index + 5])
                time.sleep(0.002)
            connection.sendall(login_body)
            data = b''
            while True:
                part = connection.recv(65536)
                if not part:
                    break
                data += part
        finally:
            connection.close()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        status, pairs, body = self._parse_response(data)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['principal']['tenant_id'], self.tenant)
        set_cookie = self._header(pairs, 'Set-Cookie')
        self.assertTrue(set_cookie.startswith(f'{PILOT_COOKIE}='))
        new_cookie = set_cookie.split(';', 1)[0]

        before_auth, before_pilot = self._state()
        reading_body = json.dumps({
            'site_id': OTHER_SITE,
            'measured_at': '2026-12-20T01:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 184000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': None,
            'next_delivery_l': None,
            'delivery_confirmed': False,
        }).encode()
        reading_headers = (
            f'POST /api/pilot/readings HTTP/1.1\r\n{host}'
            f'Origin: {self.base}\r\n'
            f'X-AtlasIQ-Token: {self.csrf}\r\n'
            f'Cookie: {new_cookie}\r\n'
            'Content-Type: application/json\r\n'
            f'Content-Length: {len(reading_body)}\r\n'
            'Connection: close\r\n\r\n').encode()
        connection = socket.create_connection(
            ('127.0.0.1', self.port), timeout=1.0)
        connection.settimeout(3.0)
        started = time.monotonic()
        try:
            for index in range(0, len(reading_headers), 7):
                connection.sendall(reading_headers[index:index + 7])
                time.sleep(0.002)
            connection.sendall(reading_body)
            data = b''
            while True:
                part = connection.recv(65536)
                if not part:
                    break
                data += part
        finally:
            connection.close()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        status, _pairs, body = self._parse_response(data)
        self.assertEqual(status, 201)
        payload = json.loads(body)
        self.assertEqual(payload['reading']['site_id'], OTHER_SITE)
        after_auth, after_pilot = self._state()
        self.assertEqual(after_pilot['readings'],
                         before_pilot['readings'] + 1)
        self.assertEqual(after_pilot['pilot_audit'],
                         before_pilot['pilot_audit'] + 1)
        self.assertEqual(
            after_pilot['reading_rows'].count((self.tenant, OTHER_SITE)), 1)
        self.assertGreaterEqual(after_pilot['tenant_audit'],
                                before_pilot['tenant_audit'] + 1)
        self.assertGreaterEqual(after_auth['auth_audit'],
                                before_auth['auth_audit'])
        # Server remains responsive after fragmented requests.
        self.assertEqual(self._well_formed_health(), 200)
        status, _pairs, body = self._request(
            'GET', '/api/pilot/readings', cookie=new_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['count'], 2)

    def test_slow_fragmented_headers_timeout_cleanly_without_mutation(self):
        before = self._state()
        host = f'Host: 127.0.0.1:{self.port}\r\n'
        login_body = json.dumps(
            {'email': EMAIL, 'password': PASSWORD}).encode()
        headers = (
            f'POST /api/pilot/login HTTP/1.1\r\n{host}'
            f'Origin: {self.base}\r\n'
            f'X-AtlasIQ-Token: {self.csrf}\r\n'
            'Content-Type: application/json\r\n'
            f'Content-Length: {len(login_body)}\r\n'
            'Connection: close\r\n\r\n').encode()
        log = io.StringIO()
        with redirect_stderr(log):
            connection = socket.create_connection(
                ('127.0.0.1', self.port), timeout=1.0)
            connection.settimeout(2.0)
            started = time.monotonic()
            try:
                connection.sendall(headers[:30])
                # Wait longer than service.request_timeout (0.6s) before the
                # rest of the fragmented headers; server must close cleanly.
                time.sleep(1.05)
                try:
                    connection.sendall(headers[30:] + login_body)
                except OSError:
                    pass
                data = b''
                while True:
                    try:
                        part = connection.recv(65536)
                    except (socket.timeout, ConnectionResetError):
                        break
                    if not part:
                        break
                    data += part
            finally:
                connection.close()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.8)
        self.assertEqual(data, b'')
        self.assertEqual(log.getvalue(), '')
        self.assertEqual(self._state(), before)
        # Still responsive for a fresh well-formed request and tenant session.
        status, _pairs, _body = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self._well_formed_health(), 200)


if __name__ == '__main__':
    unittest.main()

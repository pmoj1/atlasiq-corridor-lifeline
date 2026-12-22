"""A604: pilot HTTP keep-alive / connection-reuse gate.

Read-only audit of ``mining_server.Handler``: it inherits
BaseHTTPRequestHandler's HTTP/1.0 ``protocol_version`` and does not set
keep-alive state, so every response is one HTTP/1.0 response followed by
socket close; no ``Connection`` response header is sent and a client
``Connection: keep-alive`` request is not reused.

This gate proves actual behaviour with synthetic raw loopback HTTP requests:
single-connection authenticated reads and errors are exactly Content-Length
framed and close cleanly; a sequential second request on the closed socket and
pipelined second requests receive no response (no smuggling/desync); fresh
connections do not bleed tenant sessions; ``Connection: close`` is honoured.
The absence of keep-alive reuse/explicit Connection headers is documented
honestly in DONE as a residual for a possible follow-up lane (no backend edit
here). Synthetic temp SSD SQLite + loopback only; no real users, secrets,
provider/LLM calls, deployment, package installs or live network.
**NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import re
import socket
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a604.alpha@example.invalid'
EMAIL_B = 'synthetic.a604.bravo@example.invalid'
PASSWORD_A = 'synthetic-a604-alpha-password-1'
PASSWORD_B = 'synthetic-a604-bravo-password-2'
SITE_A = 'synthetic-a604-alpha-site'
SITE_B = 'synthetic-a604-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A604-SECRET-MARKER'
SECRET_PATH = '/synthetic/a604/private-keepalive.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotKeepAliveGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a604-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A604 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A604 Bravo')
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
        cls.token_b, _ = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_b = 'atlasiq_pilot_session=' + cls.token_b
        common = (SECRET_MARKER, SECRET_PATH, SQL_MARKER,
                  PASSWORD_A, PASSWORD_B, *STACK_MARKERS)
        cls.leak_markers = common + (
            EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b)
        cls.b_leak_markers = common + (
            EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a)
        cls.auth_db = str(Path(cls.tmp.name) / 'auth.sqlite3')
        cls.pilot_db = str(Path(cls.tmp.name) / 'pilot.sqlite3')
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

    def readings_count(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def http_request(self, method, path, *, cookie=None, connection=None,
                     version='HTTP/1.1', body=None, csrf=False):
        lines = [
            f'{method} {path} {version}',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
        ]
        if cookie is not None:
            lines.append(f'Cookie: {cookie}')
        if connection is not None:
            lines.append(f'Connection: {connection}')
        if csrf:
            lines.append(f'X-AtlasIQ-Token: {self.service.csrf}')
        data = b''
        if body is not None:
            data = (body if isinstance(body, bytes)
                    else json.dumps(body).encode('utf-8'))
            lines.append('Content-Type: application/json')
            lines.append(f'Content-Length: {len(data)}')
        return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin1') + data

    def connect(self):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        sock.settimeout(10)
        return sock

    def read_to_eof(self, sock):
        chunks = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                self.fail('server kept connection open instead of closing')
            if not chunk:
                break
            chunks.append(chunk)
        return b''.join(chunks)

    def exchange(self, payload):
        sock = self.connect()
        log = io.StringIO()
        try:
            with redirect_stderr(log):
                sock.sendall(payload)
                raw = self.read_to_eof(sock)
        finally:
            sock.close()
        return raw, log.getvalue()

    def assert_second_request_not_served(self, sock, payload):
        try:
            sock.sendall(payload)
        except socket.timeout:
            self.fail('sending second request timed out')
        except OSError:
            return  # peer already closed (RST/BrokenPipe) -> no response
        try:
            data = sock.recv(65536)
        except socket.timeout:
            self.fail('server held socket open instead of closing after EOF')
        except OSError:
            return  # reset on write-after-close -> no response
        self.assertEqual(
            data, b'',
            'server returned bytes for a second request on closed socket')

    def assert_framed(self, raw, log_text, expected_status,
                      expected_content_type, markers=None):
        markers = self.leak_markers if markers is None else markers
        self.assertTrue(
            raw.startswith(f'HTTP/1.0 {expected_status} '.encode('ascii')),
            raw[:120])
        head, separator, body = raw.partition(b'\r\n\r\n')
        self.assertEqual(separator, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        headers = {}
        header_order = []
        for line in lines[1:]:
            name, colon, value = line.partition(b':')
            self.assertEqual(colon, b':', line)
            key = name.decode('latin1').lower()
            header_order.append(key)
            headers.setdefault(key, []).append(
                value.strip().decode('latin1'))
        self.assertEqual(headers.get('content-type'), [expected_content_type])
        self.assertEqual(len(headers.get('content-length', [])), 1)
        content_length = int(headers['content-length'][0])
        self.assertEqual(content_length, len(body))
        # Exactly one response framed by Content-Length and EOF, no trailing
        # bytes/chunk framing/second response smuggled after the body.
        self.assertEqual(len(raw), len(head) + 4 + content_length)
        self.assertNotIn('transfer-encoding', headers)
        self.assertEqual(headers.get('server'), ['AtlasIQ'])
        # Actual server behaviour: HTTP/1.0 close default, no Connection header.
        self.assertNotIn('connection', headers)
        self.assertNotIn('keep-alive', headers)
        self.assertNotIn(b'HTTP/1.0 ', body)
        self.assertNotIn(b'HTTP/1.1 ', body)
        header_text = head.decode('latin1')
        body_text = body.decode('utf-8', errors='replace')
        for marker in markers:
            self.assertNotIn(marker, body_text, marker)
            self.assertNotIn(marker, header_text, marker)
            self.assertNotIn(marker, log_text, marker)
        log_lines = [line for line in log_text.splitlines() if line.strip()]
        if expected_status < 400:
            self.assertEqual(log_lines, [])
        else:
            self.assertEqual(len(log_lines), 1, log_text)
            record = json.loads(log_lines[0])
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], expected_status)
            self.assertRegex(record['request_id'], HEX32)
            self.assertTrue(record['route'].startswith('/'))
        return headers, body

    def test_single_connection_framing_keepalive_close_and_no_second_response(self):
        # Authenticated read with Connection: keep-alive closes after response.
        sock = self.connect()
        log = io.StringIO()
        try:
            with redirect_stderr(log):
                sock.sendall(self.http_request(
                    'GET', '/api/pilot/readings', cookie=self.cookie_a,
                    connection='keep-alive'))
                raw = self.read_to_eof(sock)
            headers, body = self.assert_framed(
                raw, log.getvalue(), 200, 'application/json')
            payload = json.loads(body.decode('utf-8'))
            self.assertTrue(payload['items'])
            for item in payload['items']:
                self.assertEqual(item['site_id'], SITE_A)
                self.assertEqual(item['tenant_id'], self.tenant_a)
                self.assertNotEqual(item['id'], self.reading_b)
            # Sequential second request on the same (now EOF) connection is
            # not served: closed socket returns no bytes/answer.
            self.assert_second_request_not_served(
                sock, self.http_request(
                    'GET', '/api/pilot/session', cookie=self.cookie_b,
                    connection='keep-alive'))
        finally:
            sock.close()

        # Connection: close honoured on a fresh connection (same framing).
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            connection='close'))
        headers, body = self.assert_framed(
            raw, log_text, 200, 'application/json')
        self.assertEqual(json.loads(body.decode('utf-8'))['principal']['email'],
                         EMAIL_A)

        # HTTP/1.0 keep-alive and HTTP/1.1 with no Connection header both
        # still close after one framed response (actual behaviour).
        for label, kwargs in (
                ('http10_keepalive',
                 {'version': 'HTTP/1.0', 'connection': 'keep-alive'}),
                ('http11_no_connection', {})):
            with self.subTest(case=label):
                raw, log_text = self.exchange(self.http_request(
                    'GET', '/api/pilot/session', cookie=self.cookie_a,
                    **kwargs))
                self.assert_framed(raw, log_text, 200, 'application/json')

        # Framing applies to CSV export, HTML page and error responses too.
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a,
            connection='keep-alive'))
        headers, body = self.assert_framed(
            raw, log_text, 200, 'text/csv; charset=utf-8')
        self.assertTrue(body.strip())

        raw, log_text = self.exchange(self.http_request(
            'GET', '/pilot', connection='keep-alive'))
        headers, body = self.assert_framed(
            raw, log_text, 200, 'text/html; charset=utf-8')
        self.assertIn(b'<html', body.lower())

        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/readings?limit=0', cookie=self.cookie_a,
            connection='keep-alive'))
        headers, body = self.assert_framed(
            raw, log_text, 422, 'application/json')
        error_payload = json.loads(body.decode('utf-8'))
        self.assertEqual(set(error_payload), {'error', 'request_id'})
        self.assertRegex(error_payload['request_id'], HEX32)
        self.assertEqual(error_payload['request_id'],
                         headers['x-request-id'][0])

    def test_pipelined_requests_no_smuggling_desync_or_bleed(self):
        # Authenticated read then a different-tenant request pipelined in one
        # write: only the first response exists, with exact one-body framing.
        first = self.http_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a,
            connection='keep-alive')
        second = self.http_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b,
            connection='keep-alive')
        raw, log_text = self.exchange(first + second)
        headers, body = self.assert_framed(
            raw, log_text, 200, 'application/json')
        payload = json.loads(body.decode('utf-8'))
        self.assertTrue(payload['items'])
        for item in payload['items']:
            self.assertEqual(item['site_id'], SITE_A)
            self.assertEqual(item['tenant_id'], self.tenant_a)
        self.assertEqual(raw.count(b'HTTP/1.0 '), 1)

        # Error then valid request pipelined: only fixed 422 error response,
        # valid second request is not served/desynced.
        error_req = self.http_request(
            'GET', '/api/pilot/readings?limit=0', cookie=self.cookie_a,
            connection='keep-alive')
        valid_req = self.http_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            connection='keep-alive')
        raw, log_text = self.exchange(error_req + valid_req)
        headers, body = self.assert_framed(
            raw, log_text, 422, 'application/json')
        error_payload = json.loads(body.decode('utf-8'))
        self.assertEqual(set(error_payload), {'error', 'request_id'})
        self.assertEqual(raw.count(b'HTTP/1.0 '), 1)
        self.assertNotIn(b'"principal"', body)

        # POST reading with a pipelined GET after its exact body: only the
        # POST response is produced and the row mutates exactly once.
        measured = iso(datetime.now(UTC) - timedelta(minutes=4))
        post_body = {
            'site_id': SITE_A, 'measured_at': measured,
            'tank_capacity_l': 500000, 'fuel_level_l': 180777,
            'burn_lph': 4200, 'reserve_l': 50000,
        }
        before_a = self.readings_count(self.tenant_a)
        before_b = self.readings_count(self.tenant_b)
        post_req = self.http_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            connection='keep-alive', body=post_body, csrf=True)
        pipelined_get = self.http_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            connection='keep-alive')
        raw, log_text = self.exchange(post_req + pipelined_get)
        headers, body = self.assert_framed(
            raw, log_text, 201, 'application/json')
        self.assertEqual(self.readings_count(self.tenant_a), before_a + 1)
        self.assertEqual(self.readings_count(self.tenant_b), before_b)
        self.assertEqual(raw.count(b'HTTP/1.0 '), 1)
        self.assertNotIn(b'"principal"', body)

    def test_fresh_connections_isolate_sessions_and_close_cleanly(self):
        # Fresh authenticated A read -> only A data.
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a,
            connection='keep-alive'))
        headers, body = self.assert_framed(
            raw, log_text, 200, 'application/json')
        payload = json.loads(body.decode('utf-8'))
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in payload['items']))

        # Fresh unauthenticated connection after A read -> fixed 401 JSON,
        # no session bleed from the earlier connection.
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/readings', connection='close'))
        headers, body = self.assert_framed(
            raw, log_text, 401, 'application/json')
        error_payload = json.loads(body.decode('utf-8'))
        self.assertEqual(set(error_payload), {'error', 'request_id'})
        self.assertIn('Sign in with a pilot account', error_payload['error'])
        self.assertNotIn(SITE_A, body.decode('utf-8', errors='replace'))

        # Fresh B connection -> only B data; no A/session bleed or marker leak.
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b,
            connection='close'))
        headers, body = self.assert_framed(
            raw, log_text, 200, 'application/json',
            markers=self.b_leak_markers)
        payload = json.loads(body.decode('utf-8'))
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload['items']))
        self.assertTrue(any(item['id'] == self.reading_b
                            for item in payload['items']))

        # Unknown/malformed path error on fresh connection still frames and
        # closes cleanly with no redirected/leaked location.
        raw, log_text = self.exchange(self.http_request(
            'GET', '/api/pilot/readings/', cookie=self.cookie_a,
            connection='keep-alive'))
        headers, body = self.assert_framed(
            raw, log_text, 404, 'application/json')
        error_payload = json.loads(body.decode('utf-8'))
        self.assertEqual(set(error_payload), {'error', 'request_id'})


if __name__ == '__main__':
    unittest.main()

"""A612 pilot Expect-header / 100-continue honesty gate.

Synthetic temp SQLite and raw local in-process loopback sockets only; no real
accounts, customers, secrets, provider/LLM calls, deployment, package installs
or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only): ``MiningService.handler()`` subclasses
``BaseHTTPRequestHandler`` without overriding ``protocol_version`` or
``handle_expect_100``. The handler therefore advertises/uses HTTP/1.0:
``Expect: 100-continue`` is not answered with an interim 100 (the handler waits
for the declared body before reading/auth checking it), and unknown Expect
values such as ``banana`` are ignored (no 417). This lane records that actual
behaviour with raw sockets and delayed-write/per-connection checks; residuals
are documented in DONE rather than editing backend code.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import re
import select
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a612.alpha@example.invalid'
PASSWORD_A = 'synthetic-a612-alpha-password-1'
PASSWORD_B = 'synthetic-a612-bravo-password-2'
SITE_A = 'synthetic-a612-alpha-site'
SECRET_MARKER = 'SYNTHETIC-A612-SECRET-MARKER'
SECRET_PATH = '/synthetic/a612/private-expect.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'Exception occurred during processing of request',
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotExpectContinueGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a612-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A612 Alpha')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.measured_at = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A, 'measured_at': cls.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        cls.baseline_reading_id = stored[0]['reading']['id']
        cls.token, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.cookie = 'atlasiq_pilot_session=' + cls.token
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
        cls.secret_values = (
            PASSWORD_A, PASSWORD_B, cls.token, cls.service.csrf,
            SECRET_MARKER, SECRET_PATH, SQL_MARKER,
        )

    def reading_body(self, site_id):
        return json.dumps({
            'site_id': site_id,
            'measured_at': self.measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': 181000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }).encode('utf-8')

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

    def assert_snapshot_equal(self, before, after):
        self.assertEqual(after, before)

    def assert_no_leak(self, body, headers, log_text, forbidden=()):
        combined = (
            body.decode('utf-8', errors='replace') + '\n'
            + '\n'.join(f'{key}: {value}' for key, value in headers.items())
            + '\n' + log_text
        )
        for marker in (*self.secret_values, *forbidden, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)

    def assert_logs_clean(self, log_text, allowed_routes,
                          allowed_statuses=(400, 401, 408)):
        for marker in (*self.secret_values, *STACK_MARKERS):
            self.assertNotIn(marker, log_text, marker)
        records = []
        for line in [line for line in log_text.splitlines() if line.strip()]:
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertIn(record['route'], allowed_routes)
            self.assertIn(record['status'], allowed_statuses)
            self.assertTrue(record['error_class'])
            records.append(record)
        return records

    def parse_response(self, data):
        self.assertIn(b'\r\n\r\n', data)
        head, _, body = data.partition(b'\r\n\r\n')
        lines = head.split(b'\r\n')
        status = int(lines[0].split(b' ')[1])
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(b': ')
            headers[name.decode('ascii').lower()] = value.decode('ascii')
        return lines[0].decode('ascii'), status, headers, body

    def raw_exchange(self, method, path, *, body=None, cookie=None,
                     expect=None, wait_before_body=0.25):
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
            f'X-AtlasIQ-Token: {self.service.csrf}',
            'Connection: close',
        ]
        if cookie:
            lines.append('Cookie: ' + cookie)
        if body is not None:
            lines.append('Content-Type: application/json')
            lines.append(f'Content-Length: {len(body)}')
        if expect is not None:
            lines.append('Expect: ' + expect)
        request_bytes = (
            '\r\n'.join(lines) + '\r\n\r\n').encode('ascii')
        sock = socket.create_connection(
            ('127.0.0.1', self.port), timeout=5)
        try:
            sock.sendall(request_bytes)
            sock.settimeout(0.25)
            initial = b''
            if select.select([sock], [], [], wait_before_body)[0]:
                try:
                    initial = sock.recv(65536)
                except socket.timeout:
                    initial = b''
            if body is not None:
                sock.sendall(body)
            sock.settimeout(5)
            chunks = [initial] if initial else []
            while True:
                try:
                    piece = sock.recv(65536)
                except socket.timeout:
                    break
                if not piece:
                    break
                chunks.append(piece)
            return initial, b''.join(chunks)
        finally:
            sock.close()

    def test_authenticated_expect_100_continue_sends_no_interim_and_one_mutation(self):
        site_id = 'synthetic-a612-expect-auth'
        body = self.reading_body(site_id)
        before = self.snapshot()
        calls = []
        original = self.service.pilot_add_reading

        def counted(principal, body_value, *, request_id=None):
            calls.append((principal.get('tenant_id'),
                          body_value.get('site_id')))
            return original(principal, body_value, request_id=request_id)

        log = io.StringIO()
        with redirect_stderr(log), patch.object(
                self.service, 'pilot_add_reading', side_effect=counted):
            initial, full = self.raw_exchange(
                'POST', '/api/pilot/readings', body=body,
                cookie=self.cookie, expect='100-continue')
        self.assertEqual(initial, b'')
        self.assertNotIn(b'100 Continue', full)
        first_line, status, headers, response_body = self.parse_response(full)
        self.assertEqual(first_line, 'HTTP/1.0 201 Created')
        self.assertEqual(status, 201)
        self.assertEqual(
            headers.get('content-type'), 'application/json')
        self.assertNotIn('set-cookie', headers)
        payload = json.loads(response_body.decode('utf-8'))
        self.assertEqual(payload.get('reading', {}).get('site_id'), site_id)
        self.assertEqual(
            payload.get('reading', {}).get('tenant_id'), self.tenant_a)
        self.assertEqual(calls, [(self.tenant_a, site_id)])
        self.assert_no_leak(response_body, headers, log.getvalue())
        self.assertEqual(log.getvalue().strip(), '')
        after = self.snapshot()
        self.assertEqual(after['readings'], before['readings'] + 1)
        self.assertEqual(after['sites'].count(site_id), 1)
        self.assertEqual(after['pilot_audit'], before['pilot_audit'] + 1)
        self.assertEqual(after['tenant_audit'], before['tenant_audit'] + 1)
        self.assertEqual(after['usage']['api_calls'],
                         before['usage']['api_calls'] + 1)
        self.assertEqual(after['usage']['exports'],
                         before['usage']['exports'])
        self.assertEqual(after['usage']['documents'],
                         before['usage']['documents'])
        for key in ('users', 'sessions', 'auth_audit'):
            self.assertEqual(after[key], before[key], key)

    def test_unauthenticated_expect_100_continue_waits_then_401_no_mutation(self):
        site_id = 'synthetic-a612-expect-unauth'
        body = self.reading_body(site_id)
        before = self.snapshot()
        log = io.StringIO()
        with redirect_stderr(log):
            initial, full = self.raw_exchange(
                'POST', '/api/pilot/readings', body=body,
                cookie=None, expect='100-continue')
        self.assertEqual(initial, b'')
        self.assertNotIn(b'100 Continue', full)
        first_line, status, headers, response_body = self.parse_response(full)
        self.assertEqual(first_line, 'HTTP/1.0 401 Unauthorized')
        self.assertEqual(status, 401)
        self.assertEqual(
            headers.get('content-type'), 'application/json')
        self.assertNotIn('set-cookie', headers)
        payload = json.loads(response_body.decode('utf-8'))
        self.assertEqual(
            payload.get('error'),
            'Sign in with a pilot account to continue.')
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assert_no_leak(response_body, headers, log.getvalue(),
                            forbidden=(EMAIL_A,))
        records = self.assert_logs_clean(
            log.getvalue(), {'/api/pilot/readings'}, allowed_statuses=(401,))
        self.assertEqual(len(records), 1)
        self.assert_snapshot_equal(before, self.snapshot())

    def test_unknown_expect_banana_on_read_and_mutating_routes(self):
        log = io.StringIO()
        with redirect_stderr(log):
            initial, full = self.raw_exchange(
                'GET', '/api/pilot/readings', cookie=self.cookie,
                expect='banana')
        self.assertTrue(initial)
        self.assertNotIn(b' 417 ', full)
        first_line, status, headers, body = self.parse_response(full)
        self.assertEqual(first_line, 'HTTP/1.0 200 OK')
        self.assertEqual(status, 200)
        payload = json.loads(body.decode('utf-8'))
        self.assertTrue(payload.get('items'))
        self.assertNotIn('set-cookie', headers)
        self.assert_no_leak(body, headers, log.getvalue())
        self.assertEqual(log.getvalue().strip(), '')
        before = self.snapshot()
        self.assertEqual(before['sites'].count(SITE_A), 1)

        site_id = 'synthetic-a612-banana-auth'
        request_body = self.reading_body(site_id)
        log = io.StringIO()
        with redirect_stderr(log):
            initial, full = self.raw_exchange(
                'POST', '/api/pilot/readings', body=request_body,
                cookie=self.cookie, expect='banana')
        self.assertEqual(initial, b'')
        self.assertNotIn(b' 417 ', full)
        first_line, status, headers, body = self.parse_response(full)
        self.assertEqual(first_line, 'HTTP/1.0 201 Created')
        self.assertEqual(status, 201)
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(payload.get('reading', {}).get('site_id'), site_id)
        self.assertNotIn('set-cookie', headers)
        self.assert_no_leak(body, headers, log.getvalue())
        self.assertEqual(log.getvalue().strip(), '')
        after = self.snapshot()
        self.assertEqual(after['readings'], before['readings'] + 1)
        self.assertEqual(after['sites'].count(site_id), 1)
        self.assertEqual(after['pilot_audit'], before['pilot_audit'] + 1)
        self.assertEqual(after['tenant_audit'], before['tenant_audit'] + 1)
        self.assertEqual(after['usage']['api_calls'],
                         before['usage']['api_calls'] + 1)

        unauth_site = 'synthetic-a612-banana-unauth'
        before = self.snapshot()
        log = io.StringIO()
        with redirect_stderr(log):
            initial, full = self.raw_exchange(
                'POST', '/api/pilot/readings',
                body=self.reading_body(unauth_site), cookie=None,
                expect='banana')
        self.assertEqual(initial, b'')
        self.assertNotIn(b' 417 ', full)
        first_line, status, headers, body = self.parse_response(full)
        self.assertEqual(first_line, 'HTTP/1.0 401 Unauthorized')
        self.assertEqual(status, 401)
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(
            payload.get('error'),
            'Sign in with a pilot account to continue.')
        self.assert_no_leak(body, headers, log.getvalue(),
                            forbidden=(EMAIL_A,))
        records = self.assert_logs_clean(
            log.getvalue(), {'/api/pilot/readings'}, allowed_statuses=(401,))
        self.assertEqual(len(records), 1)
        self.assert_snapshot_equal(before, self.snapshot())

    def test_expect_100_continue_no_body_close_does_not_block_server_or_mutate(self):
        before = self.snapshot()
        log = io.StringIO()
        with redirect_stderr(log):
            held = socket.create_connection(
                ('127.0.0.1', self.port), timeout=5)
            held_lines = [
                'POST /api/pilot/readings HTTP/1.1',
                f'Host: 127.0.0.1:{self.port}',
                f'Origin: {self.base}',
                f'X-AtlasIQ-Token: {self.service.csrf}',
                'Cookie: ' + self.cookie,
                'Content-Type: application/json',
                'Content-Length: 200',
                'Expect: 100-continue',
                'Connection: close',
            ]
            held.sendall(
                ('\r\n'.join(held_lines) + '\r\n\r\n').encode('ascii'))
            held.settimeout(0.25)
            self.assertFalse(select.select([held], [], [], 0.25)[0])
            self.assert_snapshot_equal(before, self.snapshot())

            started = time.monotonic()
            normal_initial, normal_full = self.raw_exchange(
                'GET', '/api/pilot/session', cookie=self.cookie)
            elapsed = time.monotonic() - started
            first_line, status, headers, body = self.parse_response(
                normal_full)
            self.assertEqual(first_line, 'HTTP/1.0 200 OK')
            self.assertEqual(status, 200)
            self.assertLess(elapsed, 2.0)
            self.assertIn('principal', json.loads(body.decode('utf-8')))
            self.assert_snapshot_equal(before, self.snapshot())

            held.close()
            time.sleep(0.4)
            self.assert_snapshot_equal(before, self.snapshot())
            after_close_initial, after_close_full = self.raw_exchange(
                'GET', '/api/pilot/readings', cookie=self.cookie)
            first_line, status, headers, body = self.parse_response(
                after_close_full)
            self.assertEqual(first_line, 'HTTP/1.0 200 OK')
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body.decode('utf-8')).get('items'))
            self.assert_snapshot_equal(before, self.snapshot())

        self.assert_no_leak(b'', {}, log.getvalue())
        records = self.assert_logs_clean(
            log.getvalue(), {'/api/pilot/readings'},
            allowed_statuses=(400, 408))
        self.assertLessEqual(len(records), 1)
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()

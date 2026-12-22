"""A585: pilot request-body size / Content-Length gate.

Synthetic temp SQLite + raw loopback HTTP requests only; no real users,
secrets, customers, provider/LLM calls, network, deployment or package installs.
**NOT YET READY FOR PILOTS** retained.

Read-only audit of ``mining_server.Handler.read_body``/``discard_body`` and
pilot JSON/CSV route body gates. Proves raw oversized bodies, missing/lying
Content-Length, chunked bodies, empty bodies and malformed JSON on pilot
ingestion/auth routes fail closed with fixed secret-free errors, no partial
tenant data mutation, no stack traces/paths, and documented body-optional
logout behavior is recorded honestly rather than claimed as an error.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import socket
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import (
    MAX_BODY,
    MAX_CSV_BODY,
    MiningService,
)

UTC = timezone.utc
EMAIL_A = 'synthetic.a585.alpha@example.invalid'
EMAIL_B = 'synthetic.a585.bravo@example.invalid'
PASSWORD_A = 'synthetic-a585-alpha-password-1'
PASSWORD_B = 'synthetic-a585-bravo-password-2'
SITE_A = 'synthetic-a585-alpha-site'
SITE_B = 'synthetic-a585-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A585-SECRET-MARKER'
SECRET_PATH = '/synthetic/a585/private-body.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
LEAK_MARKERS = (
    SECRET_MARKER, SECRET_PATH, SQL_MARKER, PASSWORD_A, PASSWORD_B,
    EMAIL_A, EMAIL_B, SITE_B,
)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
PILOT_BAD_JSON = (
    'Invalid request. Check required fields and send one bounded JSON object.')
BOUNDED_BODY_ERROR = 'Send a bounded JSON body'
CSV_BODY_ERROR = 'Send a UTF-8 CSV body (Content-Type: text/csv)'
CSV_SIZE_ERROR = 'CSV must be 1–1000000 bytes'
CSV_INVALID_ERROR = 'Invalid CSV request'
HEX32 = re.compile(r'^[0-9a-f]{32}$')


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def json_body(secret=SECRET_MARKER):
    measured = iso(datetime.now(UTC) - timedelta(minutes=5))
    return json.dumps({
        'site_id': SITE_A,
        'measured_at': measured,
        'tank_capacity_l': 500000,
        'fuel_level_l': 181000,
        'burn_lph': 4200,
        'reserve_l': 50000,
        'note': secret,
    }).encode('utf-8')


class PilotRequestBodySizeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a585-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A585 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A585 Bravo')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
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

    def setUp(self):
        self.token, self.principal = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        self.cookie = 'atlasiq_pilot_session=' + self.token
        self.snapshot_before = self.data_snapshot()

    def data_snapshot(self):
        auth = sqlite3.connect(str(Path(self.tmp.name) / 'auth.sqlite3'))
        pilot = sqlite3.connect(str(Path(self.tmp.name) / 'pilot.sqlite3'))
        try:
            return {
                'users': auth.execute(
                    'SELECT id, email, tenant_id, disabled FROM users '
                    'ORDER BY id').fetchall(),
                'sessions': auth.execute(
                    'SELECT token_hash, user_id, revoked FROM sessions '
                    'ORDER BY token_hash').fetchall(),
                'readings': pilot.execute(
                    'SELECT id, tenant_id, site_id, measured_at, payload '
                    'FROM pilot_readings ORDER BY id').fetchall(),
            }
        finally:
            auth.close()
            pilot.close()

    def raw_http(self, method, path, *, headers=None, body=b'',
                 half_close=False):
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
            f'X-AtlasIQ-Token: {self.service.csrf}',
            'Connection: close',
        ]
        for key, value in (headers or {}).items():
            lines.append(f'{key}: {value}')
        payload = ('\r\n'.join(lines) + '\r\n\r\n').encode('utf-8') + body
        connection = socket.create_connection(('127.0.0.1', self.port),
                                              timeout=10)
        try:
            connection.sendall(payload)
            if half_close:
                connection.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            connection.close()
        raw = b''.join(chunks)
        head, separator, raw_body = raw.partition(b'\r\n\r\n')
        if not separator:
            raise AssertionError(f'malformed HTTP response: {raw!r}')
        status = int(head.split(b'\r\n', 1)[0].split()[1])
        response_headers = {}
        for line in head.split(b'\r\n')[1:]:
            key, sep, value = line.partition(b':')
            if sep:
                response_headers[key.decode().lower()] = value.decode().strip()
        content_type = response_headers.get('content-type', '')
        if 'json' in content_type and raw_body:
            parsed = json.loads(raw_body.decode('utf-8'))
        else:
            parsed = raw_body
        return status, parsed, response_headers, raw_body

    def call(self, method, path, *, headers=None, body=b'', half_close=False):
        log = io.StringIO()
        with redirect_stderr(log):
            result = self.raw_http(
                method, path, headers=headers, body=body,
                half_close=half_close)
        return result, log.getvalue()

    def assert_fixed_error(self, result, log_text, *, status, message):
        actual, payload, headers, raw = result
        self.assertEqual(actual, status, payload)
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertIsNone(headers.get('set-cookie'))
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertLess(len(raw), 2048)
        combined = raw.decode('utf-8', errors='replace') + '\n' + '\n'.join(
            f'{key}: {value}' for key, value in headers.items())
        for marker in (*LEAK_MARKERS, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertEqual(record['request_id'], payload['request_id'])
            self.assertRegex(record['request_id'], HEX32)
            for marker in (*LEAK_MARKERS, *STACK_MARKERS):
                self.assertNotIn(marker, line, marker)
        return payload

    def assert_data_unchanged(self):
        self.assertEqual(self.data_snapshot(), self.snapshot_before)

    def assert_session_active(self):
        self.assertEqual(
            self.service.auth.resolve_session(self.token)['tenant_id'],
            self.tenant_a)

    def test_oversized_actual_and_declared_bodies_rejected_without_mutation(self):
        # Actual oversized JSON on login/readings (>32,768 bytes).
        oversized_json = b'{"pad":"' + SECRET_MARKER.encode() * 2100 + b'"}'
        self.assertGreater(len(oversized_json), MAX_BODY)
        for path, headers in (
                ('/api/pilot/login', {'Content-Type': 'application/json'}),
                ('/api/pilot/readings', {
                    'Content-Type': 'application/json',
                    'Cookie': self.cookie})):
            with self.subTest(path=path, kind='oversized_actual_json'):
                result, log = self.call(
                    'POST', path, headers={
                        **headers,
                        'Content-Length': str(len(oversized_json)),
                    }, body=oversized_json)
                self.assert_fixed_error(
                    result, log, status=400, message=PILOT_BAD_JSON)
                self.assert_data_unchanged()
                self.assert_session_active()

        # Actual oversized CSV import (>1,000,000 bytes); only own-tenant data
        # remains unchanged (rejected import may record a rejection audit row).
        oversized_csv = b'x' * (MAX_CSV_BODY + 1)
        result, log = self.call(
            'POST', '/api/pilot/readings/import',
            headers={
                'Content-Type': 'text/csv',
                'Cookie': self.cookie,
                'Content-Length': str(len(oversized_csv)),
            }, body=oversized_csv)
        self.assert_fixed_error(
            result, log, status=400, message=CSV_SIZE_ERROR)
        self.assert_data_unchanged()
        self.assert_session_active()

        # Declared huge Content-Length with short actual body + EOF (lying
        # larger): application JSON routes return bounded 400, not 500/stack.
        for path, headers, message in (
                ('/api/pilot/login',
                 {'Content-Type': 'application/json'}, PILOT_BAD_JSON),
                ('/api/pilot/readings',
                 {'Content-Type': 'application/json', 'Cookie': self.cookie},
                 PILOT_BAD_JSON),
                ('/api/pilot/readings/import',
                 {'Content-Type': 'text/csv', 'Cookie': self.cookie},
                 CSV_INVALID_ERROR)):
            with self.subTest(path=path, kind='lying_larger_cl'):
                result, log = self.call(
                    'POST', path,
                    headers={**headers, 'Content-Length': '100000'},
                    body=b'{}' if path != '/api/pilot/readings/import' else b'x',
                    half_close=True)
                self.assert_fixed_error(
                    result, log, status=400, message=message)
                self.assert_data_unchanged()
                self.assert_session_active()

    def test_missing_lying_and_chunked_content_length_fail_closed(self):
        # Missing or zero Content-Length with non-empty JSON body on required
        # JSON routes fails closed before JSON parsing/state.
        for path, headers in (
                ('/api/pilot/login', {'Content-Type': 'application/json'}),
                ('/api/pilot/readings', {
                    'Content-Type': 'application/json',
                    'Cookie': self.cookie})):
            for extra in ({}, {'Content-Length': '0'}):
                with self.subTest(path=path, extra=extra):
                    result, log = self.call(
                        'POST', path, headers={**headers, **extra},
                        body=json_body())
                    self.assert_fixed_error(
                        result, log, status=400, message=PILOT_BAD_JSON)
                    self.assert_data_unchanged()
                    self.assert_session_active()

        # Missing/zero Content-Length with actual CSV body on import.
        for extra in ({}, {'Content-Length': '0'}):
            with self.subTest(path='/api/pilot/readings/import', extra=extra):
                result, log = self.call(
                    'POST', '/api/pilot/readings/import',
                    headers={
                        'Content-Type': 'text/csv',
                        'Cookie': self.cookie,
                        **extra,
                    }, body=b'site_id,measured_at\nx,2026-01-01T00:00:00Z\n')
                self.assert_fixed_error(
                    result, log, status=400, message=CSV_SIZE_ERROR)
                self.assert_data_unchanged()
                self.assert_session_active()

        # Lying smaller Content-Length (declares 2 bytes of a JSON body):
        # body is truncated/malformed, reject before any state change.
        for path, headers in (
                ('/api/pilot/login', {'Content-Type': 'application/json'}),
                ('/api/pilot/readings', {
                    'Content-Type': 'application/json',
                    'Cookie': self.cookie})):
            with self.subTest(path=path, kind='lying_smaller_cl'):
                result, log = self.call(
                    'POST', path,
                    headers={**headers, 'Content-Length': '2'},
                    body=json_body())
                self.assert_fixed_error(
                    result, log, status=400, message=PILOT_BAD_JSON)
                self.assert_data_unchanged()
                self.assert_session_active()

        # Chunked Transfer-Encoding is rejected with fixed errors on all four
        # routes (valid cookie on protected routes); no chunk body processed.
        chunked = b'4\r\ntest\r\n0\r\n\r\n'
        for path, headers, message in (
                ('/api/pilot/login',
                 {'Content-Type': 'application/json',
                  'Transfer-Encoding': 'chunked'}, BOUNDED_BODY_ERROR),
                ('/api/pilot/readings',
                 {'Content-Type': 'application/json',
                  'Transfer-Encoding': 'chunked',
                  'Cookie': self.cookie}, BOUNDED_BODY_ERROR),
                ('/api/pilot/readings/import',
                 {'Content-Type': 'text/csv',
                  'Transfer-Encoding': 'chunked',
                  'Cookie': self.cookie}, CSV_BODY_ERROR),
                ('/api/pilot/logout',
                 {'Content-Type': 'application/json',
                  'Transfer-Encoding': 'chunked',
                  'Cookie': self.cookie}, BOUNDED_BODY_ERROR)):
            with self.subTest(path=path, kind='chunked'):
                result, log = self.call(
                    'POST', path, headers=headers, body=chunked)
                self.assert_fixed_error(
                    result, log, status=400, message=message)
                self.assert_data_unchanged()
                self.assert_session_active()

        # Lying Content-Length larger on logout is also bounded 400 and does
        # not revoke the active session when body is incomplete.
        result, log = self.call(
            'POST', '/api/pilot/logout',
            headers={
                'Content-Type': 'application/json',
                'Cookie': self.cookie,
                'Content-Length': '1000',
            }, body=b'{}', half_close=True)
        self.assert_fixed_error(
            result, log, status=400, message=PILOT_BAD_JSON)
        self.assert_data_unchanged()
        self.assert_session_active()

    def test_empty_and_malformed_json_bodies_rejected_and_logout_exception(self):
        # Empty bodies on login/readings/import fail closed 400.
        for path, headers, message in (
                ('/api/pilot/login',
                 {'Content-Type': 'application/json'}, PILOT_BAD_JSON),
                ('/api/pilot/readings',
                 {'Content-Type': 'application/json',
                  'Cookie': self.cookie}, PILOT_BAD_JSON),
                ('/api/pilot/readings/import',
                 {'Content-Type': 'text/csv',
                  'Cookie': self.cookie}, CSV_SIZE_ERROR)):
            with self.subTest(path=path, kind='empty_body'):
                result, log = self.call(
                    'POST', path,
                    headers={**headers, 'Content-Length': '0'}, body=b'')
                self.assert_fixed_error(
                    result, log, status=400, message=message)
                self.assert_data_unchanged()
                self.assert_session_active()

        malformed = (
            b'{',
            b'{"site_id":"' + SECRET_MARKER.encode() + b'","site_id":"dup"}',
            b'{"pad":NaN}',
            b'\xff\xfe',
            b'[]',
        )
        for path, headers in (
                ('/api/pilot/login', {'Content-Type': 'application/json'}),
                ('/api/pilot/readings', {
                    'Content-Type': 'application/json',
                    'Cookie': self.cookie}),
                ('/api/pilot/logout', {
                    'Content-Type': 'application/json',
                    'Cookie': self.cookie})):
            for raw_body in malformed:
                with self.subTest(path=path, raw=raw_body[:12]):
                    result, log = self.call(
                        'POST', path,
                        headers={
                            **headers,
                            'Content-Length': str(len(raw_body)),
                        }, body=raw_body)
                    self.assert_fixed_error(
                        result, log, status=400, message=PILOT_BAD_JSON)
                    self.assert_data_unchanged()
                    self.assert_session_active()

        # HONEST ACTUAL-BEHAVIOUR EXCEPTION (documented in DONE): logout is
        # intentionally body-optional (A28). Empty Content-Length / missing
        # Content-Length / CL=0 with unparsed extra bytes signs out with 200
        # and clears cookie; it does not parse or echo the supplied bytes.
        for extra in ({}, {'Content-Length': '0'}):
            token, _principal = self.service.pilot_login(EMAIL_A, PASSWORD_A)
            cookie = 'atlasiq_pilot_session=' + token
            with self.subTest(path='/api/pilot/logout', extra=extra):
                result, log = self.call(
                    'POST', '/api/pilot/logout',
                    headers={
                        'Content-Type': 'application/json',
                        'Cookie': cookie,
                        **extra,
                    }, body=b'{"ignored":"' + SECRET_MARKER.encode() + b'"}')
                status, payload, headers, raw = result
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload, {'status': 'signed_out'})
                self.assertIn('Max-Age=0', headers.get('set-cookie', ''))
                for marker in LEAK_MARKERS:
                    self.assertNotIn(marker, raw.decode('utf-8', 'replace'))
                self.assertEqual(log, '')
                with self.assertRaises(Exception):
                    self.service.auth.resolve_session(token)


if __name__ == '__main__':
    unittest.main()

"""A618 pilot TE / Trailer header honesty gate.

Synthetic temp SQLite and raw local in-process loopback sockets only; no real
accounts, customers, secrets, provider/LLM calls, deployment, package installs
or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only): the pilot handler subclasses BaseHTTPRequestHandler
without reading the ``TE`` or ``Trailer`` request headers (and without chunked
transfer decoding). ``_handle_post`` does reject any truthy ``Transfer-Encoding``
header on JSON routes with the fixed ``Send a bounded JSON body`` 400 before
body parsing/auth; GET routes ignore Transfer-Encoding/TE/Trailer and any
attempted chunk/trailer body, and HTTP/1.0 connection-close prevents a second
request on the connection. This lane asserts the observed behaviour and records
residuals in DONE instead of editing backend code.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import re
import socket
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a618.alpha@example.invalid'
EMAIL_B = 'synthetic.a618.bravo@example.invalid'
PASSWORD_A = 'synthetic-a618-alpha-password-1'
PASSWORD_B = 'synthetic-a618-bravo-password-2'
SITE_A = 'synthetic-a618-alpha-site'
SITE_B = 'synthetic-a618-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A618-SECRET-MARKER'
TRAILER_MARKER = 'SYNTHETIC-A618-TRAILER-MARKER'
SMUGGLE_MARKER = 'SYNTHETIC-A618-SMUGGLE-MARKER'
SECRET_PATH = '/synthetic/a618/private-te-trailer.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
PILOT_BAD_BODY = 'Send a bounded JSON body'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'Exception occurred during processing of request',
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotTeTrailerHeaderGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a618-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A618 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A618 Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.measured_at = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A, 'measured_at': cls.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': cls.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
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
        cls.b_markers = (
            EMAIL_B, PASSWORD_B, SITE_B, cls.reading_b, cls.tenant_b,
        )
        cls.secret_values = (
            PASSWORD_A, PASSWORD_B, cls.token, cls.service.csrf,
            SECRET_MARKER, TRAILER_MARKER, SMUGGLE_MARKER,
            SECRET_PATH, SQL_MARKER,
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

    def build_request(self, method, path, *, body=b'', cookie=None,
                      include_cl=False, content_type='application/json',
                      extra_headers=(), after=b''):
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
            f'X-AtlasIQ-Token: {self.service.csrf}',
            'Connection: close',
        ]
        if cookie:
            lines.append('Cookie: ' + cookie)
        if include_cl:
            if content_type is not None:
                lines.append('Content-Type: ' + content_type)
            lines.append(f'Content-Length: {len(body)}')
        lines.extend(extra_headers)
        return (
            ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii')
            + body + after
        )

    def chunked_body(self, payload, trailer_lines):
        chunk = f'{len(payload):x}\r\n'.encode('ascii') + payload + b'\r\n'
        trailers = b''.join(
            f'{name}: {value}\r\n'.encode('ascii')
            for name, value in trailer_lines)
        return chunk + b'0\r\n' + trailers + b'\r\n'

    def raw_send(self, request_bytes, *, timeout=5.0):
        sock = socket.create_connection(
            ('127.0.0.1', self.port), timeout=timeout)
        sock.settimeout(timeout)
        chunks = []
        timed_out = False
        try:
            try:
                sock.sendall(request_bytes)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            while True:
                try:
                    piece = sock.recv(65536)
                except socket.timeout:
                    timed_out = True
                    break
                except ConnectionResetError:
                    break
                if not piece:
                    break
                chunks.append(piece)
        finally:
            sock.close()
        return b''.join(chunks), timed_out

    def parse_responses(self, data):
        responses = []
        pos = 0
        while pos < len(data):
            if not data[pos:].startswith(b'HTTP/'):
                raise AssertionError(
                    f'trailing non-response bytes: {data[pos:pos+100]!r}')
            head_end = data.find(b'\r\n\r\n', pos)
            self.assertNotEqual(head_end, -1)
            lines = data[pos:head_end].split(b'\r\n')
            status_line = lines[0].decode('ascii')
            status = int(status_line.split(' ', 2)[1])
            headers = {}
            for line in lines[1:]:
                name, sep, value = line.partition(b': ')
                self.assertTrue(sep, line)
                headers[name.decode('ascii').lower()] = value.decode('ascii')
            content_length = int(headers.get('content-length', '0'))
            body_start = head_end + 4
            body_end = body_start + content_length
            self.assertLessEqual(body_end, len(data))
            body = data[body_start:body_end]
            self.assertEqual(len(body), content_length)
            responses.append((status_line, status, headers, body))
            pos = body_end
        return responses

    def exchange(self, request_bytes):
        log = io.StringIO()
        with redirect_stderr(log):
            data, timed_out = self.raw_send(request_bytes)
        self.assertFalse(timed_out, 'response did not terminate/close')
        responses = self.parse_responses(data)
        self.assertEqual(len(responses), 1, responses)
        status_line, status, headers, body = responses[0]
        self.assertIsNone(headers.get('trailer'))
        self.assertIsNone(headers.get('transfer-encoding'))
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertEqual(
            int(headers.get('content-length', '-1')), len(body))
        return (status_line, status, headers, body), log.getvalue()

    def assert_no_leak(self, body, headers, log_text, forbidden=()):
        combined = (
            body.decode('utf-8', errors='replace') + '\n'
            + '\n'.join(f'{key}: {value}' for key, value in headers.items())
            + '\n' + log_text
        )
        for marker in (*self.secret_values, *forbidden, *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)

    def assert_logs_clean(self, log_text, allowed_routes,
                          allowed_statuses):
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

    def assert_error_envelope(self, response, expected_status, error, *,
                              route, expected_keys=('error', 'request_id'),
                              forbidden=(), expected_error_class=None):
        status_line, status, headers, body = response
        self.assertEqual(status, expected_status, body[:300])
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(set(payload), set(expected_keys))
        self.assertEqual(payload.get('error'), error)
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertNotIn('set-cookie', headers)
        return payload, headers, body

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

    def test_te_and_trailer_headers_ignored_on_reads_and_content_length_mutation(self):
        get_variants = (
            ('te_trailers', (
                'TE: trailers', 'Trailer: X-Synthetic-Trailer')),
            ('te_duplicate_and_content_length_trailer', (
                'TE: gzip, trailers', 'TE: deflate',
                'Trailer: Content-Length')),
            ('te_unknown_and_auth_trailer_name', (
                'TE: unknown-encoding',
                'Trailer: Cookie, X-AtlasIQ-Token')),
        )
        for label, headers in get_variants:
            with self.subTest(case=label):
                before = self.snapshot()
                request = self.build_request(
                    'GET', '/api/pilot/readings', cookie=self.cookie,
                    extra_headers=headers)
                (status_line, status, response_headers, body), log = (
                    self.exchange(request))
                self.assertEqual(status_line, 'HTTP/1.0 200 OK')
                self.assertEqual(status, 200)
                self.assertNotIn(b' 417 ', body)
                payload = json.loads(body.decode('utf-8'))
                self.assertEqual(
                    {item['site_id'] for item in payload['items']},
                    {SITE_A})
                self.assert_no_leak(body, response_headers, log)
                self.assertEqual(log.strip(), '')
                self.assertEqual(self.snapshot(), before)

        # GET ignores a chunked transfer body, trailer section and a smuggled
        # second request; only the first 200 is emitted and nothing mutates.
        before = self.snapshot()
        smuggled_post = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body('synthetic-a618-smuggled-get'),
            cookie=self.cookie, include_cl=True)
        chunk = self.chunked_body(
            b'', [('X-Synthetic-Trailer', TRAILER_MARKER)])
        request = self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie,
            extra_headers=(
                'Transfer-Encoding: chunked',
                'Trailer: X-Synthetic-Trailer'),
            body=chunk, after=smuggled_post)
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 200 OK')
        self.assertEqual(status, 200)
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(
            {item['site_id'] for item in payload['items']}, {SITE_A})
        self.assert_no_leak(body, headers, log)
        self.assertEqual(log.strip(), '')
        self.assertEqual(self.snapshot(), before)

        # Content-Length POST ignores TE/Trailer, trailing trailer bytes and a
        # smuggled second POST; exactly one intended reading is created.
        before = self.snapshot()
        site_id = 'synthetic-a618-cl-te'
        smuggled_site = 'synthetic-a618-cl-smuggled'
        smuggled_post = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(smuggled_site), cookie=self.cookie,
            include_cl=True)
        request = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(site_id), cookie=self.cookie,
            include_cl=True, extra_headers=(
                'TE: trailers', 'Trailer: X-Synthetic-Trailer'),
            after=(
                b'0\r\nX-Synthetic-Trailer: '
                + TRAILER_MARKER.encode('ascii') + b'\r\n\r\n'
                + smuggled_post))
        log = io.StringIO()
        with redirect_stderr(log):
            data, timed_out = self.raw_send(request)
        self.assertFalse(timed_out)
        responses = self.parse_responses(data)
        self.assertEqual(len(responses), 1, responses)
        status_line, status, headers, body = responses[0]
        self.assertEqual(status_line, 'HTTP/1.0 201 Created')
        self.assertEqual(status, 201)
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(payload.get('reading', {}).get('site_id'), site_id)
        self.assert_no_leak(body, headers, log.getvalue())
        self.assertEqual(log.getvalue().strip(), '')
        after = self.snapshot()
        self.assertEqual(after['readings'], before['readings'] + 1)
        self.assertEqual(after['sites'].count(site_id), 1)
        self.assertNotIn(smuggled_site, after['sites'])
        self.assertEqual(after['pilot_audit'], before['pilot_audit'] + 1)
        self.assertEqual(after['tenant_audit'], before['tenant_audit'] + 1)
        self.assertEqual(after['usage']['api_calls'],
                         before['usage']['api_calls'] + 1)

        # Valid login with TE/Trailer and trailing trailer bytes/smuggled POST:
        # login succeeds once and the smuggled reading stays absent.
        before = self.snapshot()
        login_body = json.dumps({
            'email': EMAIL_A, 'password': PASSWORD_A}).encode('utf-8')
        smuggled_site = 'synthetic-a618-login-smuggled'
        smuggled_post = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(smuggled_site), cookie=self.cookie,
            include_cl=True)
        request = self.build_request(
            'POST', '/api/pilot/login', body=login_body, include_cl=True,
            extra_headers=(
                'TE: trailers', 'Trailer: X-Synthetic-Trailer'),
            after=(
                b'0\r\nX-Synthetic-Trailer: '
                + TRAILER_MARKER.encode('ascii') + b'\r\n\r\n'
                + smuggled_post))
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 200 OK')
        self.assertEqual(status, 200)
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(payload.get('status'), 'authenticated')
        self.assertEqual(
            payload.get('principal', {}).get('tenant_id'), self.tenant_a)
        self.assertTrue(headers.get('set-cookie'))
        self.assert_no_leak(body, headers, log, forbidden=self.b_markers)
        self.assertEqual(log.strip(), '')
        after = self.snapshot()
        self.assertEqual(after['readings'], before['readings'])
        self.assertEqual(after['sites'], before['sites'])
        self.assertNotIn(smuggled_site, after['sites'])

    def test_transfer_encoding_chunked_with_trailers_rejected_without_mutation(self):
        before = self.snapshot()
        chunked_site = 'synthetic-a618-chunked'
        chunk = self.chunked_body(
            self.reading_body(chunked_site),
            [('X-Synthetic-Trailer', TRAILER_MARKER)])
        smuggled_post = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body('synthetic-a618-chunked-smuggled'),
            cookie=self.cookie, include_cl=True)
        request = self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie,
            include_cl=False, content_type=None,
            extra_headers=(
                'Content-Type: application/json',
                'Transfer-Encoding: chunked',
                'Trailer: X-Synthetic-Trailer'),
            body=chunk, after=smuggled_post)
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 400 Bad Request')
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 400, PILOT_BAD_BODY,
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log)
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (400,))), 1)
        after = self.snapshot()
        self.assertEqual(after, before)
        self.assertNotIn(chunked_site, after['sites'])

        # Conflicting Transfer-Encoding + Content-Length still fails closed
        # before reading, with the same fixed error and no mutation.
        request = self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie,
            include_cl=False, content_type=None,
            extra_headers=(
                'Content-Type: application/json',
                'Transfer-Encoding: chunked',
                'Content-Length: 32',
                'Trailer: X-Synthetic-Trailer'),
            body=chunk, after=smuggled_post)
        (status_line, status, headers, body), log = self.exchange(request)
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 400, PILOT_BAD_BODY,
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log)
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (400,))), 1)
        self.assertEqual(self.snapshot(), before)

        # Chunked login with trailers is rejected before JSON decode/login;
        # no session/audit/usage mutation.
        login_body = json.dumps({
            'email': EMAIL_A, 'password': PASSWORD_A}).encode('utf-8')
        chunk = self.chunked_body(
            login_body, [('X-Synthetic-Trailer', TRAILER_MARKER)])
        request = self.build_request(
            'POST', '/api/pilot/login',
            include_cl=False, content_type=None,
            extra_headers=(
                'Content-Type: application/json',
                'Transfer-Encoding: chunked',
                'Trailer: X-Synthetic-Trailer'),
            body=chunk)
        (status_line, status, headers, body), log = self.exchange(request)
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 400, PILOT_BAD_BODY,
            route='/api/pilot/login')
        self.assert_no_leak(body, headers, log,
                            forbidden=(EMAIL_A,))
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/login'}, (400,))), 1)
        self.assertEqual(self.snapshot(), before)

        # Trailer-injected Cookie/X-AtlasIQ-Token fields are never parsed as
        # headers/auth: fixed 400 before auth, zero mutation.
        chunk = self.chunked_body(
            self.reading_body('synthetic-a618-trailer-auth'),
            [('Cookie', self.cookie),
             ('X-AtlasIQ-Token', self.service.csrf),
             ('X-Synthetic-Trailer', TRAILER_MARKER)])
        request = self.build_request(
            'POST', '/api/pilot/readings',
            include_cl=False, content_type=None,
            extra_headers=(
                'Content-Type: application/json',
                'Transfer-Encoding: chunked',
                'Trailer: Cookie, X-AtlasIQ-Token'),
            body=chunk, after=smuggled_post)
        (status_line, status, headers, body), log = self.exchange(request)
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 400, PILOT_BAD_BODY,
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log)
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (400,))), 1)
        self.assertEqual(self.snapshot(), before)

    def test_unauthenticated_te_trailer_headers_never_bypass_auth(self):
        before = self.snapshot()
        unauth_site = 'synthetic-a618-unauth-te'
        request = self.build_request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(unauth_site), include_cl=True,
            extra_headers=(
                'TE: trailers', 'Trailer: X-Synthetic-Trailer'),
            after=(
                b'0\r\nX-Synthetic-Trailer: '
                + TRAILER_MARKER.encode('ascii') + b'\r\n\r\n'))
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 401 Unauthorized')
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 401,
            'Sign in with a pilot account to continue.',
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log, forbidden=(EMAIL_A,))
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (401,))), 1)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn(unauth_site, self.snapshot()['sites'])

        unauth_get = self.build_request(
            'GET', '/api/pilot/readings',
            extra_headers=(
                'TE: trailers', 'Trailer: Cookie, X-AtlasIQ-Token'))
        (status_line, status, headers, body), log = self.exchange(unauth_get)
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 401,
            'Sign in with a pilot account to continue.',
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log, forbidden=(EMAIL_A,))
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (401,))), 1)
        self.assertEqual(self.snapshot(), before)

        # Trailer fields naming Cookie and X-AtlasIQ-Token on a no-Cookie
        # request still never authenticate or mutate.
        before = self.snapshot()
        chunk = self.chunked_body(
            b'', [('Cookie', self.cookie),
                  ('X-AtlasIQ-Token', self.service.csrf),
                  ('X-Synthetic-Trailer', TRAILER_MARKER)])
        request = self.build_request(
            'POST', '/api/pilot/readings',
            include_cl=False, content_type=None,
            extra_headers=(
                'Content-Type: application/json',
                'Transfer-Encoding: chunked',
                'Trailer: Cookie, X-AtlasIQ-Token'),
            body=chunk)
        (status_line, status, headers, body), log = self.exchange(request)
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 400, PILOT_BAD_BODY,
            route='/api/pilot/readings')
        self.assert_no_leak(body, headers, log, forbidden=(EMAIL_A,))
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings'}, (400,))), 1)
        self.assertEqual(self.snapshot(), before)

    def test_cross_tenant_te_trailer_headers_never_bypass_tenant_isolation(self):
        before = self.snapshot()
        request = self.build_request(
            'GET', f'/api/pilot/readings/{self.reading_b}',
            cookie=self.cookie,
            extra_headers=(
                'TE: trailers', 'Trailer: X-Synthetic-Trailer'))
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 404 Not Found')
        payload, headers, body = self.assert_error_envelope(
            (status_line, status, headers, body), 404, 'Reading not found',
            route='/api/pilot/readings/{reading_id}')
        self.assert_no_leak(body, headers, log, forbidden=self.b_markers)
        self.assertEqual(
            len(self.assert_logs_clean(
                log, {'/api/pilot/readings/{reading_id}'}, (404,))), 1)
        after = self.snapshot()
        self.assertEqual(after['readings'], before['readings'])
        self.assertEqual(after['sites'], before['sites'])
        self.assertEqual(after['pilot_audit'], before['pilot_audit'])
        self.assertEqual(after['tenant_audit'], before['tenant_audit'])
        self.assertEqual(after['usage'], before['usage'])
        self.assertEqual(after['users'], before['users'])
        self.assertEqual(after['sessions'], before['sessions'])
        # Existing foreign-lookup denial evidence adds one auth audit row.
        self.assertEqual(after['auth_audit'], before['auth_audit'] + 1)

        before = self.snapshot()
        request = self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie,
            extra_headers=(
                'TE: trailers', 'Trailer: X-Synthetic-Trailer'))
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 200 OK')
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(
            {item['site_id'] for item in payload['items']}, {SITE_A})
        self.assert_no_leak(body, headers, log, forbidden=self.b_markers)
        self.assertEqual(log.strip(), '')
        self.assertEqual(self.snapshot(), before)

        before = self.snapshot()
        request = self.build_request(
            'GET', f'/api/pilot/readings/{self.reading_a}',
            cookie=self.cookie,
            extra_headers=(
                'TE: trailers', 'Trailer: Content-Length'))
        (status_line, status, headers, body), log = self.exchange(request)
        self.assertEqual(status_line, 'HTTP/1.0 200 OK')
        payload = json.loads(body.decode('utf-8'))
        self.assertEqual(payload.get('site_id'), SITE_A)
        self.assert_no_leak(body, headers, log, forbidden=self.b_markers)
        self.assertEqual(log.strip(), '')
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()

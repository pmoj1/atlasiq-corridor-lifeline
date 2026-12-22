"""A611 pilot HTTP-version / request-line honesty gate.

Read-only audit first:
- ``mining_server.py`` uses ``BaseHTTPRequestHandler`` with the custom
  ``send_error``/``reply`` fixed JSON + security headers. Python's request-line
  parser accepts HTTP/1.x versions (including 1.2/1.9) and flexible whitespace,
  treats a request line without a version as HTTP/0.9 (body only, no status
  line/headers), rejects malformed version tokens with 400 and HTTP/2.0 with
  505; unknown/case-variant methods fall to 501 ``Method not allowed``.
- Every route still enforces Host, session cookie, Origin/CSRF and route
  parsing after parsing; malformed/unsupported requests never bypass those.

This gate sends raw bytes over synthetic local loopback sockets to a
``pilot_only=True`` server and records only actual status/body/headers/logs,
auth reachability, DB/audit immutability and secret-free error behaviour.
No production/backend edits; residuals are documented in the DONE entry.
**NOT YET READY FOR PILOTS** retained.
"""
import hashlib
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD = 'Synthetic-A611-Password-1'
EMAIL_A = 'a611.alpha@example.invalid'
EMAIL_B = 'a611.bravo@example.invalid'
SITE_A = 'synthetic-a611-alpha-site'
SITE_B = 'synthetic-a611-bravo-site'
MARKER = 'SYNTHETIC-A611-REQUEST-LINE-MARKER@example.invalid'
STACK_MARKERS = ('Traceback', 'File "', 'OperationalError', 'RuntimeError')


def reading(site_id=SITE_A, measured_at='2024-01-01T00:00:00+00:00'):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def header_get(headers, name):
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def file_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.iterdir())
        if path.is_file()
    }


class PilotHttpVersionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a611-')
        self.root_path = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            str(self.root_path), TOKEN, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A611 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A611 Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD, 'member')
        token_a, _principal_a = self.service.auth.authenticate(EMAIL_A, PASSWORD)
        self.token_a = token_a
        self.cookie_a = 'atlasiq_pilot_session=' + token_a
        self.service.pilot_store.insert_readings(
            self.tenant_a, [reading(SITE_A)], actor=EMAIL_A, source='manual')
        self.service.pilot_store.insert_readings(
            self.tenant_b, [reading(SITE_B)], actor=EMAIL_B, source='manual')
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.host_header = f'Host: 127.0.0.1:{self.port}\r\n'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def raw_request(self, request_bytes, timeout=0.4):
        log_text = io.StringIO()
        with redirect_stderr(log_text):
            connection = socket.create_connection(
                ('127.0.0.1', self.port), timeout=3)
            try:
                connection.sendall(request_bytes)
                time.sleep(0.01)
                connection.settimeout(timeout)
                chunks = []
                try:
                    while True:
                        chunk = connection.recv(4096)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        if sum(len(part) for part in chunks) > 16384:
                            break
                except (socket.timeout, ConnectionError, OSError):
                    pass
            finally:
                connection.close()
            time.sleep(0.01)
        raw_text = b''.join(chunks).decode('latin-1')
        logs = []
        for line in log_text.getvalue().splitlines():
            if line.strip():
                logs.append(json.loads(line))
        return raw_text, logs

    def parse_response(self, raw_text):
        if raw_text == '':
            return {'kind': 'empty'}
        if not raw_text.startswith('HTTP/'):
            payload = json.loads(raw_text)
            return {'kind': 'body_only', 'payload': payload, 'raw': raw_text}
        head, body = raw_text.split('\r\n\r\n', 1)
        lines = head.split('\r\n')
        version, status_text, *_reason = lines[0].split(' ', 2)
        status = int(status_text)
        headers = {}
        for line in lines[1:]:
            key, value = line.split(':', 1)
            headers[key.strip()] = value.strip()
        payload = json.loads(body) if body else None
        return {
            'kind': 'http', 'version': version, 'status': status,
            'headers': headers, 'body': body, 'payload': payload,
            'raw': raw_text,
        }

    def assert_logs(self, logs, *, expected=None):
        for record in logs:
            self.assertEqual(set(record),
                             {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], r'^[0-9a-f]{32}$')
            self.assertNotIn('?', record['route'])
            self.assertNotIn('#', record['route'])
            self.assertNotIn(MARKER, json.dumps(record))
            self.assert_no_credentials(json.dumps(record), include_email=True)
        if expected is not None:
            self.assertEqual(len(logs), 1, logs)
            self.assertEqual(logs[0]['request_id'], expected['request_id'])
            self.assertEqual(logs[0]['status'], expected['status'])
            if expected.get('route') is not None:
                self.assertEqual(logs[0]['route'], expected['route'])
            if expected.get('error_class') is not None:
                self.assertEqual(logs[0]['error_class'],
                                 expected['error_class'])

    def assert_no_credentials(self, text, *, include_email=False):
        markers = (self.token_a, self.cookie_a, self.service.csrf,
                   PASSWORD, TOKEN, MARKER, SITE_B, EMAIL_B, *STACK_MARKERS)
        if include_email:
            markers = markers + (EMAIL_A,)
        for marker in markers:
            self.assertNotIn(marker, text)

    def assert_security_headers(self, headers):
        self.assertEqual(header_get(headers, 'X-Content-Type-Options'),
                         'nosniff')
        self.assertEqual(header_get(headers, 'Referrer-Policy'),
                         'no-referrer')
        self.assertEqual(header_get(headers, 'Cache-Control'), 'no-store')
        self.assertEqual(header_get(headers, 'X-Frame-Options'), 'DENY')
        self.assertIn("default-src 'self'",
                      header_get(headers, 'Content-Security-Policy') or '')
        self.assertIn('camera=()',
                      header_get(headers, 'Permissions-Policy') or '')
        self.assertIsNone(header_get(headers, 'Strict-Transport-Security'))

    def assert_fixed_http_error(self, parsed, logs, *, status, error,
                                error_class=None, route=None, allow=None):
        self.assertEqual(parsed['kind'], 'http', parsed)
        self.assertEqual(parsed['version'], 'HTTP/1.0')
        self.assertEqual(parsed['status'], status)
        headers = parsed['headers']
        payload = parsed['payload']
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertEqual(payload['request_id'],
                         header_get(headers, 'X-Request-ID'))
        self.assertEqual(header_get(headers, 'Content-Type'),
                         'application/json')
        self.assertEqual(int(header_get(headers, 'Content-Length')),
                         len(parsed['body'].encode('latin-1')))
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        # A608: known pilot routes return 405 + exact Allow methods; unknown
        # route/other errors keep no Allow header.
        if allow is None:
            self.assertIsNone(header_get(headers, 'Allow'))
        else:
            self.assertEqual(header_get(headers, 'Allow'), allow)
        self.assert_security_headers(headers)
        for key in ('items', 'auth_entries', 'principal', 'checks',
                    'detail', 'traceback'):
            self.assertNotIn(key, payload)
        self.assert_no_credentials(parsed['raw'], include_email=True)
        self.assert_logs(logs, expected={
            'request_id': payload['request_id'], 'status': status,
            'route': route, 'error_class': error_class,
        })

    def assert_principal(self, parsed, logs):
        payload = parsed['payload']
        self.assertEqual(set(payload), {'principal'})
        principal = payload['principal']
        self.assertEqual(principal['tenant_id'], self.tenant_a)
        self.assertEqual(principal['email'], EMAIL_A)
        self.assertEqual(principal['role'], 'admin')
        self.assert_no_credentials(parsed['raw'])
        self.assertEqual(logs, [])

    def assert_http_200_principal(self, parsed, logs):
        self.assertEqual(parsed['kind'], 'http')
        self.assertEqual(parsed['version'], 'HTTP/1.0')
        self.assertEqual(parsed['status'], 200)
        self.assertEqual(header_get(parsed['headers'], 'Content-Type'),
                         'application/json')
        self.assertEqual(int(header_get(parsed['headers'], 'Content-Length')),
                         len(parsed['body'].encode('latin-1')))
        self.assertIsNone(header_get(parsed['headers'], 'Set-Cookie'))
        self.assert_security_headers(parsed['headers'])
        self.assert_principal(parsed, logs)

    def test_http09_style_simple_requests(self):
        before = file_hashes(self.root_path)
        # No version and no Host: body-only JSON, no status line/headers;
        # Host validation still rejects (403) and no data reaches caller.
        raw, logs = self.raw_request(b'GET /api/pilot/session\r\n\r\n')
        parsed = self.parse_response(raw)
        self.assertEqual(parsed['kind'], 'body_only')
        self.assertEqual(set(parsed['payload']), {'error', 'request_id'})
        self.assertEqual(parsed['payload']['error'], 'Host not allowed')
        self.assert_no_credentials(raw, include_email=True)
        self.assert_logs(logs, expected={
            'request_id': parsed['payload']['request_id'], 'status': 403,
            'route': '/api/pilot/session', 'error_class': 'Forbidden'})
        self.assertEqual(file_hashes(self.root_path), before)

        # Simple no-version request with Host but no cookie: body-only 401,
        # no pilot data, fixed error and structured log only.
        raw, logs = self.raw_request(
            f'GET /api/pilot/session\r\n{self.host_header}\r\n'.encode())
        parsed = self.parse_response(raw)
        self.assertEqual(parsed['kind'], 'body_only')
        self.assertEqual(set(parsed['payload']), {'error', 'request_id'})
        self.assertEqual(parsed['payload']['error'],
                         'Sign in with a pilot account to continue.')
        self.assert_no_credentials(raw, include_email=True)
        self.assert_logs(logs, expected={
            'request_id': parsed['payload']['request_id'], 'status': 401,
            'route': '/api/pilot/session',
            'error_class': 'AuthenticationRequired'})

        # With Host and valid pilot cookie, HTTP/0.9 treats headers as headers
        # and returns the own principal body-only (no status line/headers).
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session\r\n{self.host_header}'
             f'Cookie: {self.cookie_a}\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assertEqual(parsed['kind'], 'body_only')
        self.assert_principal(parsed, logs)

        # Explicit HTTP/0.9 version follows the same body-only behaviour.
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session HTTP/0.9\r\n{self.host_header}\r\n')
            .encode())
        parsed = self.parse_response(raw)
        self.assertEqual(parsed['kind'], 'body_only')
        self.assertEqual(parsed['payload']['error'],
                         'Sign in with a pilot account to continue.')
        self.assert_no_credentials(raw, include_email=True)
        self.assert_logs(logs, expected={
            'request_id': parsed['payload']['request_id'], 'status': 401,
            'route': '/api/pilot/session',
            'error_class': 'AuthenticationRequired'})

        # LF-only simple request receives an empty response (no data);
        # the server still logs a fixed Forbidden 403 without credentials.
        raw, logs = self.raw_request(b'GET /api/pilot/session\n')
        self.assertEqual(raw, '')
        self.assert_logs(logs, expected={
            'request_id': logs[0]['request_id'], 'status': 403,
            'route': '/api/pilot/session', 'error_class': 'Forbidden'})
        self.assertEqual(file_hashes(self.root_path), before)

    def test_http12_and_http20_request_lines(self):
        before = file_hashes(self.root_path)
        # HTTP/1.2 is accepted by the stdlib parser and reaches the pilot route:
        # unauthenticated gets fixed 401 (no data); valid cookie gets own 200.
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session HTTP/1.2\r\n{self.host_header}'
             'Connection: close\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assert_fixed_http_error(
            parsed, logs, status=401,
            error='Sign in with a pilot account to continue.',
            error_class='AuthenticationRequired',
            route='/api/pilot/session')
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session HTTP/1.2\r\n{self.host_header}'
             f'Cookie: {self.cookie_a}\r\nConnection: close\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assert_http_200_principal(parsed, logs)

        # HTTP/1.9 also routes (actual stdlib HTTP/1.x leniency), while
        # HTTP/2.0 is refused with fixed 505 JSON and no data even with cookie.
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session HTTP/1.9\r\n{self.host_header}'
             'Connection: close\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assert_fixed_http_error(
            parsed, logs, status=401,
            error='Sign in with a pilot account to continue.',
            error_class='AuthenticationRequired',
            route='/api/pilot/session')
        for cookie_line in ('', f'Cookie: {self.cookie_a}\r\n'):
            raw, logs = self.raw_request(
                (f'GET /api/pilot/session HTTP/2.0\r\n{self.host_header}'
                 f'{cookie_line}Connection: close\r\n\r\n').encode())
            parsed = self.parse_response(raw)
            self.assert_fixed_http_error(
                parsed, logs, status=505,
                error='HTTP version not supported', error_class='HTTPError',
                route='/')
        # Bare HTTP/2 token without minor version is a fixed 400.
        raw, logs = self.raw_request(
            (f'GET /api/pilot/session HTTP/2\r\n{self.host_header}'
             'Connection: close\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assert_fixed_http_error(
            parsed, logs, status=400, error='Bad request',
            error_class='BadRequest', route='/')
        self.assertEqual(file_hashes(self.root_path), before)

    def test_lowercase_garbled_methods_and_version_tokens(self):
        before = file_hashes(self.root_path)
        credential_headers = (
            f'Origin: http://127.0.0.1:{self.port}\r\n'
            f'X-AtlasIQ-Token: {self.service.csrf}\r\n'
            f'Cookie: {self.cookie_a}\r\n')
        # A608 current contract: case-variant/garbled methods on known pilot
        # routes reach no handler and return 405 Method not allowed with the
        # exact supported Allow method list (not 501, not a silent 404), no
        # auth/data/mutation and no credential echo even with a valid cookie.
        for method in ('get', 'GeT', 'get ', 'G@T', 'GETT', 'gett', 'G(T'):
            method = method.strip()
            raw, logs = self.raw_request(
                (f'{method} /api/pilot/session HTTP/1.1\r\n{self.host_header}'
                 f'{credential_headers}Connection: close\r\n\r\n').encode())
            parsed = self.parse_response(raw)
            self.assert_fixed_http_error(
                parsed, logs, status=405, error='Method not allowed',
                error_class='MethodNotAllowed', route='/api/pilot/session',
                allow='GET')
            self.assertEqual(file_hashes(self.root_path), before)

        # Allow reflects each known route's actual handler methods, not just a
        # generic status: GET+POST readings, POST-only login/readings import,
        # DELETE-only site readings. None reach a handler or mutate state.
        for method, path, route, allow in (
                ('get', '/api/pilot/readings', '/api/pilot/readings',
                 'GET, POST'),
                ('get', '/api/pilot/login', '/api/pilot/login', 'POST'),
                ('get', '/api/pilot/readings/import',
                 '/api/pilot/readings/import', 'POST'),
                ('get', '/api/pilot/sites/synthetic-site/readings',
                 '/api/pilot/sites/{site_id}/readings', 'DELETE')):
            with self.subTest(method=method, path=path):
                raw, logs = self.raw_request(
                    (f'{method} {path} HTTP/1.1\r\n{self.host_header}'
                     f'{credential_headers}Connection: close\r\n\r\n')
                    .encode())
                parsed = self.parse_response(raw)
                self.assert_fixed_http_error(
                    parsed, logs, status=405, error='Method not allowed',
                    error_class='MethodNotAllowed', route=route, allow=allow)
                self.assertEqual(file_hashes(self.root_path), before)

        # Unknown-route behaviour is unchanged: garbled/unsupported method on
        # an unrecognised path remains 501 Method not allowed with no Allow
        # header (A608 only maps known pilot routes to 405+Allow).
        raw, logs = self.raw_request(
            (f'get /api/pilot/not-a-known-route HTTP/1.1\r\n'
             f'{self.host_header}{credential_headers}'
             'Connection: close\r\n\r\n').encode())
        parsed = self.parse_response(raw)
        self.assert_fixed_http_error(
            parsed, logs, status=501, error='Method not allowed',
            error_class='UnsupportedMethod', route='/api/pilot/{unmatched}')
        self.assertEqual(file_hashes(self.root_path), before)

        # Lowercase/garbled version tokens are fixed 400 Bad request JSON
        # before any handler/auth/route logic, with no credential echo/data.
        for version in ('http/1.1', 'http/1.0', 'HTTP/1.x', 'HTP/1.1',
                        'HTTP/11', 'HTTP/1.1x'):
            raw, logs = self.raw_request(
                (f'GET /api/pilot/session {version}\r\n{self.host_header}'
                 f'{credential_headers}Connection: close\r\n\r\n').encode())
            parsed = self.parse_response(raw)
            self.assert_fixed_http_error(
                parsed, logs, status=400, error='Bad request',
                error_class='BadRequest', route='/')
            self.assertEqual(file_hashes(self.root_path), before)

    def test_extra_whitespace_tabs_fragment_and_valid_http10_http11_controls(self):
        before = file_hashes(self.root_path)
        # Extra whitespace/tabs/leading spaces are accepted by the parser and
        # reach the normal auth gate (401 without cookie; 200 own principal
        # with valid cookie). Auth is never bypassed and no credential echoes.
        for target_line in (
                'GET  /api/pilot/session HTTP/1.1',
                'GET\t/api/pilot/session\tHTTP/1.1',
                '  GET /api/pilot/session HTTP/1.1'):
            raw, logs = self.raw_request(
                (f'{target_line}\r\n{self.host_header}'
                 'Connection: close\r\n\r\n').encode())
            parsed = self.parse_response(raw)
            self.assert_fixed_http_error(
                parsed, logs, status=401,
                error='Sign in with a pilot account to continue.',
                error_class='AuthenticationRequired',
                route='/api/pilot/session')
            raw, logs = self.raw_request(
                (f'{target_line}\r\n{self.host_header}'
                 f'Cookie: {self.cookie_a}\r\nConnection: close\r\n\r\n')
                .encode())
            parsed = self.parse_response(raw)
            self.assert_http_200_principal(parsed, logs)

        # Fragment in request target is stripped by route path handling: no
        # cookie is 401; valid cookie returns own principal; fragment never
        # appears in body/log, and nothing is mutated.
        fragment = '/api/pilot/session#' + MARKER
        for cookie_line, expected_status in (
                ('', 401),
                (f'Cookie: {self.cookie_a}\r\n', 200)):
            raw, logs = self.raw_request(
                (f'GET {fragment} HTTP/1.1\r\n{self.host_header}'
                 f'{cookie_line}Connection: close\r\n\r\n').encode())
            parsed = self.parse_response(raw)
            if expected_status == 401:
                self.assert_fixed_http_error(
                    parsed, logs, status=401,
                    error='Sign in with a pilot account to continue.',
                    error_class='AuthenticationRequired',
                    route='/api/pilot/session')
            else:
                self.assert_http_200_principal(parsed, logs)
            self.assertNotIn(MARKER, raw)
            self.assertNotIn('#', json.dumps(logs))

        # Valid HTTP/1.0 and HTTP/1.1 controls still work: unauthenticated
        # 401 fixed error; valid cookie 200 own principal; Host required.
        for version, connection_header, cookie_line, expected in (
                ('HTTP/1.1', 'Connection: close\r\n', '', 401),
                ('HTTP/1.1', 'Connection: close\r\n',
                 f'Cookie: {self.cookie_a}\r\n', 200),
                ('HTTP/1.0', '', '', 401),
                ('HTTP/1.0', '', f'Cookie: {self.cookie_a}\r\n', 200)):
            raw, logs = self.raw_request(
                (f'GET /api/pilot/session {version}\r\n{self.host_header}'
                 f'{connection_header}{cookie_line}\r\n').encode())
            parsed = self.parse_response(raw)
            if expected == 401:
                self.assert_fixed_http_error(
                    parsed, logs, status=401,
                    error='Sign in with a pilot account to continue.',
                    error_class='AuthenticationRequired',
                    route='/api/pilot/session')
            else:
                self.assert_http_200_principal(parsed, logs)
        raw, logs = self.raw_request(
            b'GET /api/pilot/session HTTP/1.1\r\nConnection: close\r\n\r\n')
        parsed = self.parse_response(raw)
        self.assert_fixed_http_error(
            parsed, logs, status=403, error='Host not allowed',
            error_class='Forbidden', route='/api/pilot/session')
        self.assertEqual(file_hashes(self.root_path), before)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

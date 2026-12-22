"""A609 pilot Transfer-Encoding / Content-Length request-smuggling honesty gate.

Audit read-only before adding this NEW tests-only file (no production,
``mining_server.py``, auth, CLI, OpenAPI, existing-test or sibling edits;
``tests/test_pilot_csrf_origin_gate.py`` untouched from A489):

- ``Handler`` keeps stdlib ``BaseHTTPRequestHandler.protocol_version =
  'HTTP/1.0'``. Every response is ``HTTP/1.0`` with one ``Content-Length``
  body and the connection closes after one request, even when the request
  asks for ``Connection: keep-alive``. Pipelined bytes after the first
  request are therefore never parsed as a second request.
- Headers are parsed by stdlib ``http.client.parse_headers``. It does not
  reject a request carrying both ``Content-Length`` and ``Transfer-Encoding``
  and does not reject duplicate ``Content-Length`` headers; the route code
  uses ``self.headers.get('Content-Length', '0')`` (first value) and checks
  ``self.headers.get('Transfer-Encoding')`` truthiness.
- Actual route order/protection found by audit:
  - ``POST /api/pilot/readings`` (generic JSON routes), ``POST
    /api/pilot/login`` and early ``POST /api/pilot/logout`` reject any
    non-empty ``Transfer-Encoding`` with fixed 400
    ``Send a bounded JSON body`` before body parsing; for generic JSON routes
    this check precedes pilot authentication. No chunks are decoded.
  - ``POST /api/pilot/readings/import`` authenticates first, then rejects
    ``Transfer-Encoding``/non-CSV content type with fixed 400 ``Send a UTF-8
    CSV body (Content-Type: text/csv)`` and records a bounded
    ``csv_import_rejected`` rejection audit row.
  - ``DELETE /api/pilot/sites/{site_id}/readings`` authenticates and checks
    the site path first, then rejects ``Transfer-Encoding`` with fixed 400
    ``Send a bounded JSON body`` and records a bounded
    ``data_deletion_rejected`` rejection audit row; no reading is deleted.
  - ``read_body(size)`` reads exactly the first ``Content-Length`` value or
    raises ``Incomplete body`` on EOF; JSON decode failures/incomplete bodies
    return fixed 400 ``Invalid request. Check required fields and send one
    bounded JSON object.``. Error replies carry ``error`` + ``request_id``
    and four-field structured logs with no token/body/path/stack echo.
- Existing coverage audited without duplication: A585
  ``test_pilot_request_body_size_gate.py`` (oversized/missing/lying single
  Content-Length and chunked routes), A604 ``test_pilot_keepalive_gate.py``
  (HTTP/1.0 close and pipelined GET/POST), A602 partial-request gate, A497
  method/content-type contract, A70 JSON guards and A50 CSRF bootstrap. This
  gate adds raw-socket smuggling-specific proofs: CL+TE on mutating routes
  auth/unauth, duplicate differing Content-Length headers, chunked bodies
  without Content-Length plus pipelined mutation, short/long Content-Length
  with a pipelined second authenticated mutation, and DELETE/import exact
  rejection-audit facts.

Honest residuals asserted as actual behavior (not fixed here):
1. A request with duplicate differing ``Content-Length`` headers is not
   rejected. When the first value matches the actual body, the server accepts
   it and performs the single requested mutation (201); when the first value
   is shorter/longer than the body, it returns fixed 400 and does not mutate.
   This is a downstream-proxy ambiguity residual even though the server
   closes after one response.
2. ``Content-Length`` + ``Transfer-Encoding: chunked`` is rejected by route
   checks rather than by RFC CL/TE precedence or chunk parsing; unauth JSON
   routes return 400 (framing check before auth), while unauth DELETE/import
   return 401 (auth before framing check). No rejected request mutates
   readings/sessions.
3. A pipelined second authenticated mutation on the same connection is never
   executed because HTTP/1.0 closes after the first response; a valid first
   body with an exact/under-declared CL performs exactly its one authorized
   mutation and ignores trailing bytes/second request. Short CL cutting JSON
   or long CL consuming/awaiting bytes return fixed 400 with no mutation.
4. DELETE/import framing rejections append one bounded rejection audit row in
   each of ``pilot_audit``/``tenant_audit_log`` (expected documented audit),
   while readings/sessions/auth rows stay unchanged.

Synthetic loopback raw sockets + disposable SSD temp SQLite only; no real
accounts/customers/emails/secrets, no external network, provider/LLM calls,
deployment, DNS, spending, signups, package installs, email or buyer contact
(outreach PAUSED since Jaydeane 2026-12-21 02:08 AWST). **NOT YET READY FOR
PILOTS** retained.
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

from corridor_lifeline.mining_server import PILOT_COOKIE, MiningService

UTC = timezone.utc
TOKEN = 'x' * 32
SITE_SEED = 'a609-synthetic-seed-site'
SMUGGLE_SITE = 'a609-smuggled-first-site'
SMUGGLED_SITE = 'a609-smuggled-second-site'
DUPE_SITE = 'a609-duplicate-cl-site'
PIPE_SITE_1 = 'a609-pipelined-first-site'
PIPE_SITE_2 = 'a609-pipelined-second-site'
PIPE_SITE_3 = 'a609-pipelined-third-site'
SECRET_BODY = 'SYNTHETIC-A609-SECRET-BODY-MARKER'
BOUNDED_JSON = 'Send a bounded JSON body'
PILOT_BAD_JSON = (
    'Invalid request. Check required fields and send one bounded JSON object.')
AUTH_REQUIRED = 'Sign in with a pilot account to continue.'
CSV_BODY = 'Send a UTF-8 CSV body (Content-Type: text/csv)'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='seconds')


def chunked(body):
    return (format(len(body), 'x').encode('ascii') + b'\r\n' +
            body + b'\r\n0\r\n\r\n')


class PilotRequestSmugglingGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a609-smuggle-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.data_dir.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, pilot_only=True,
            auth_iterations=1000)
        cls.service.request_timeout = 1.0
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.counter = 0

        def cleanup():
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(timeout=5)
            cls.service.close()
            cls.tmp.cleanup()

        cls.addClassCleanup(cleanup)

    def setUp(self):
        type(self).counter += 1
        self.service = type(self).service
        self.root = type(self).root
        self.data_dir = type(self).data_dir
        self.port = type(self).server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.email = f'synthetic.a609.alpha{type(self).counter}@example.invalid'
        self.password = f'synthetic-A609-password-{type(self).counter}-alpha'
        self.tenant = self.service.auth.create_tenant(
            f'A609 Synthetic Smuggling Tenant {type(self).counter}')
        self.service.auth.create_user(
            self.tenant, self.email, self.password, 'admin')
        self.service.pilot_store.insert_readings(
            self.tenant,
            [self.reading_body(SITE_SEED, 185000, offset_minutes=10)],
            actor=self.email, source='manual')
        self.token, self.principal = self.service.pilot_login(
            self.email, self.password)
        self.cookie = f'{PILOT_COOKIE}={self.token}'
        self.csrf = self.service.csrf
        self.markers = (
            self.token, self.csrf, self.email, self.password, SITE_SEED,
            SMUGGLE_SITE, SMUGGLED_SITE, DUPE_SITE, PIPE_SITE_1,
            PIPE_SITE_2, PIPE_SITE_3, SECRET_BODY, str(self.root),
            *STACK_MARKERS)

    @staticmethod
    def reading_body(site_id, level, *, offset_minutes=5, note=None):
        payload = {
            'site_id': site_id,
            'measured_at': iso(
                datetime.now(UTC) - timedelta(minutes=offset_minutes)),
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        if note is not None:
            payload['note'] = note
        return payload

    def body_bytes(self, site_id, level=190000, *, note=None):
        return json.dumps(
            self.reading_body(site_id, level, note=note)).encode('utf-8')

    def raw_request(self, method, path, headers=(), body=b'', *,
                    cookie=True):
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
            f'X-AtlasIQ-Token: {self.csrf}',
            'Connection: keep-alive',
        ]
        if cookie:
            lines.append(f'Cookie: {self.cookie}')
        lines.extend(headers)
        return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin1') + body

    def exchange(self, payload):
        log = io.StringIO()
        chunks = []
        with redirect_stderr(log):
            connection = socket.create_connection(
                ('127.0.0.1', self.port), timeout=10)
            connection.settimeout(10)
            try:
                connection.sendall(payload)
                try:
                    connection.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                while True:
                    try:
                        chunk = connection.recv(65536)
                    except socket.timeout:
                        self.fail('server did not close after one response')
                    if not chunk:
                        break
                    chunks.append(chunk)
            finally:
                connection.close()
        raw = b''.join(chunks)
        response = self.parse_response(raw)
        response['log_text'] = log.getvalue()
        return response

    def parse_response(self, raw):
        self.assertTrue(raw.startswith(b'HTTP/1.0 '), raw[:120])
        self.assertEqual(raw.count(b'HTTP/1.0 '), 1, raw[:200])
        head, separator, rest = raw.partition(b'\r\n\r\n')
        self.assertEqual(separator, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        status = int(lines[0].split(b' ', 2)[1])
        headers = {}
        for line in lines[1:]:
            name, colon, value = line.partition(b':')
            self.assertEqual(colon, b':', line)
            key = name.decode('latin1').lower()
            headers.setdefault(key, []).append(
                value.strip().decode('latin1'))
        self.assertNotIn('transfer-encoding', headers)
        content_lengths = headers.get('content-length', [])
        self.assertEqual(len(content_lengths), 1, headers)
        content_length = int(content_lengths[0])
        body = rest[:content_length]
        trailing = rest[content_length:]
        self.assertEqual(trailing, b'', trailing[:120])
        content_type = headers.get('content-type', [''])[0]
        if 'json' in content_type and body:
            payload = json.loads(body.decode('utf-8'))
        else:
            payload = body
        return {
            'status': status,
            'headers': headers,
            'body': body,
            'payload': payload,
            'raw': raw,
        }

    def assert_fixed_error(self, response, *, status, message, route,
                           error_class):
        self.assertEqual(response['status'], status, response['payload'])
        self.assertEqual(
            response['headers'].get('content-type'),
            ['application/json'])
        self.assertNotIn('set-cookie', response['headers'])
        self.assertEqual(
            response['headers'].get('cache-control'), ['no-store'])
        self.assertEqual(
            response['headers'].get('x-content-type-options'), ['nosniff'])
        payload = response['payload']
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(
            response['headers'].get('x-request-id'),
            [payload['request_id']])
        combined = (
            response['raw'].decode('utf-8', 'replace') + '\n' +
            json.dumps(response['headers'], sort_keys=True) + '\n' +
            response['log_text'])
        for marker in self.markers:
            self.assertNotIn(marker, combined, marker)
        lines = [line for line in response['log_text'].splitlines()
                 if line.strip()]
        self.assertEqual(len(lines), 1, response['log_text'])
        record = json.loads(lines[0])
        self.assertEqual(set(record), {
            'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['request_id'], payload['request_id'])
        self.assertEqual(record['route'], route)
        self.assertEqual(record['status'], status)
        self.assertEqual(record['error_class'], error_class)
        for marker in self.markers:
            self.assertNotIn(marker, lines[0], marker)

    def assert_success_reading(self, response, site_id):
        self.assertEqual(response['status'], 201, response['payload'])
        self.assertEqual(
            response['headers'].get('content-type'),
            ['application/json'])
        self.assertNotIn('set-cookie', response['headers'])
        payload = response['payload']
        self.assertEqual(payload['reading']['site_id'], site_id)
        self.assertEqual(payload['reading']['tenant_id'], self.tenant)
        self.assertEqual(response['log_text'], '')
        report = response['raw'].decode('utf-8', 'replace')
        for marker in (self.token, self.csrf, self.password, SECRET_BODY,
                       *STACK_MARKERS):
            self.assertNotIn(marker, report, marker)

    def db_snapshot(self):
        snapshot = {}
        for path in sorted(self.data_dir.glob('*.sqlite3')):
            connection = sqlite3.connect(
                path.resolve().as_uri() + '?mode=ro', uri=True)
            try:
                tables = [
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    ).fetchall()]
                snapshot[path.name] = {
                    table: [tuple(row) for row in connection.execute(
                        f'SELECT * FROM "{table}" ORDER BY 1').fetchall()]
                    for table in tables
                }
            finally:
                connection.close()
        return snapshot

    @staticmethod
    def db_diff(before, after):
        diff = {}
        for database in sorted(set(before) | set(after)):
            old_tables = before.get(database, {})
            new_tables = after.get(database, {})
            for table in sorted(set(old_tables) | set(new_tables)):
                old_rows = old_tables.get(table, [])
                new_rows = new_tables.get(table, [])
                if old_rows != new_rows:
                    diff[f'{database}:{table}'] = (
                        len(old_rows), len(new_rows))
        return diff

    def reading_rows(self):
        path = self.data_dir / 'pilot.sqlite3'
        connection = sqlite3.connect(
            path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            return connection.execute(
                'SELECT id, tenant_id, site_id FROM pilot_readings '
                'WHERE tenant_id=? ORDER BY id', (self.tenant,)).fetchall()
        finally:
            connection.close()

    def reading_sites(self):
        return sorted(row[2] for row in self.reading_rows())

    def latest_pilot_audit(self):
        path = self.data_dir / 'pilot.sqlite3'
        connection = sqlite3.connect(
            path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            return connection.execute(
                'SELECT action, entity_id, detail FROM pilot_audit '
                'WHERE tenant_id=? ORDER BY id DESC LIMIT 1',
                (self.tenant,)).fetchone()
        finally:
            connection.close()

    def assert_session_active(self):
        self.assertEqual(
            self.service.auth.resolve_session(self.token)['tenant_id'],
            self.tenant)

    def test_cl_te_rejected_fixed_auth_and_unauth_no_mutation(self):
        before = self.db_snapshot()
        first_body = self.body_bytes(SMUGGLE_SITE, note=SECRET_BODY)
        second_body = self.body_bytes(SMUGGLED_SITE, note=SECRET_BODY)
        cases = (
            ('auth-json-body',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(first_body)}',
                  'Transfer-Encoding: chunked'], first_body),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('auth-chunked-pipelined-second',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(chunked(first_body))}',
                  'Transfer-Encoding: chunked'], chunked(first_body)) +
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(second_body)}'], second_body),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('unauth-readings',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(first_body)}',
                  'Transfer-Encoding: chunked'], first_body,
                 cookie=False),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('auth-logout',
             self.raw_request(
                 'POST', '/api/pilot/logout',
                 ['Content-Type: application/json',
                  'Content-Length: 2',
                  'Transfer-Encoding: chunked'], b'{}'),
             400, BOUNDED_JSON, '/api/pilot/logout', 'BadRequest'),
            ('unauth-login',
             self.raw_request(
                 'POST', '/api/pilot/login',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(first_body)}',
                  'Transfer-Encoding: chunked'], first_body,
                 cookie=False),
             400, BOUNDED_JSON, '/api/pilot/login', 'BadRequest'),
        )
        for label, payload, status, message, route, error_class in cases:
            with self.subTest(case=label):
                response = self.exchange(payload)
                self.assert_fixed_error(
                    response, status=status, message=message,
                    route=route, error_class=error_class)
                self.assert_session_active()
                self.assertEqual(self.reading_sites(), [SITE_SEED])
        self.assertEqual(self.db_snapshot(), before)
        self.assertEqual(self.reading_sites(), [SITE_SEED])

    def test_duplicate_differing_content_length_actual_residual(self):
        before = self.db_snapshot()
        body = self.body_bytes(DUPE_SITE, note=SECRET_BODY)
        length = len(body)
        failure_cases = (
            ('auth-first-larger',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {length + 10}',
                  f'Content-Length: {length}'], body),
             400, PILOT_BAD_JSON, 'BadRequest'),
            ('auth-first-smaller',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  'Content-Length: 1',
                  f'Content-Length: {length}'], body),
             400, PILOT_BAD_JSON, 'BadRequest'),
            ('unauth-first-actual',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {length}',
                  f'Content-Length: {length + 10}'], body,
                 cookie=False),
             401, AUTH_REQUIRED, 'AuthenticationRequired'),
            ('unauth-first-smaller',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  'Content-Length: 1',
                  f'Content-Length: {length}'], body,
                 cookie=False),
             400, PILOT_BAD_JSON, 'BadRequest'),
        )
        for label, payload, status, message, error_class in failure_cases:
            with self.subTest(case=label):
                response = self.exchange(payload)
                self.assert_fixed_error(
                    response, status=status, message=message,
                    route='/api/pilot/readings',
                    error_class=error_class)
                self.assertEqual(self.db_snapshot(), before)
                self.assertEqual(self.reading_sites(), [SITE_SEED])

        # Actual residual: first Content-Length matches body, second differs;
        # stdlib headers.get uses the first value and the single mutation runs.
        accepted = self.exchange(self.raw_request(
            'POST', '/api/pilot/readings',
            ['Content-Type: application/json',
             f'Content-Length: {length}',
             f'Content-Length: {length + 10}'], body))
        self.assert_success_reading(accepted, DUPE_SITE)
        rows = self.reading_rows()
        dupe_rows = [row for row in rows if row[2] == DUPE_SITE]
        self.assertEqual(len(dupe_rows), 1)
        self.assertEqual(self.reading_sites(),
                         sorted([SITE_SEED, DUPE_SITE]))
        self.assertNotIn(SMUGGLED_SITE, self.reading_sites())
        self.assert_session_active()

    def test_chunked_without_content_length_rejected_fixed_no_mutation(self):
        before = self.db_snapshot()
        body = self.body_bytes(SMUGGLE_SITE, note=SECRET_BODY)
        second = self.body_bytes(SMUGGLED_SITE, note=SECRET_BODY)
        cases = (
            ('auth-readings',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  'Transfer-Encoding: chunked'], chunked(body)),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('unauth-readings',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  'Transfer-Encoding: chunked'], chunked(body),
                 cookie=False),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('auth-readings-pipelined',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  'Transfer-Encoding: chunked'], chunked(body)) +
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {len(second)}'], second),
             400, BOUNDED_JSON, '/api/pilot/readings', 'BadRequest'),
            ('auth-logout',
             self.raw_request(
                 'POST', '/api/pilot/logout',
                 ['Content-Type: application/json',
                  'Transfer-Encoding: chunked'], chunked(b'{}')),
             400, BOUNDED_JSON, '/api/pilot/logout', 'BadRequest'),
            ('unauth-login',
             self.raw_request(
                 'POST', '/api/pilot/login',
                 ['Content-Type: application/json',
                  'Transfer-Encoding: chunked'], chunked(body),
                 cookie=False),
             400, BOUNDED_JSON, '/api/pilot/login', 'BadRequest'),
        )
        for label, payload, status, message, route, error_class in cases:
            with self.subTest(case=label):
                response = self.exchange(payload)
                self.assert_fixed_error(
                    response, status=status, message=message,
                    route=route, error_class=error_class)
                self.assert_session_active()
                self.assertEqual(self.reading_sites(), [SITE_SEED])
        self.assertEqual(self.db_snapshot(), before)

    def test_short_long_content_length_with_pipelined_mutation_no_smuggle(self):
        before = self.db_snapshot()
        second_body = self.body_bytes(PIPE_SITE_2, note=SECRET_BODY)
        second_request = self.raw_request(
            'POST', '/api/pilot/readings',
            ['Content-Type: application/json',
             f'Content-Length: {len(second_body)}'], second_body)
        first_body = self.body_bytes(PIPE_SITE_1, note=SECRET_BODY)
        first_length = len(first_body)

        # Exact first CL + pipelined second authenticated POST: only first runs.
        exact = self.raw_request(
            'POST', '/api/pilot/readings',
            ['Content-Type: application/json',
             f'Content-Length: {first_length}'], first_body)
        response = self.exchange(exact + second_request)
        self.assert_success_reading(response, PIPE_SITE_1)
        self.assertEqual(self.reading_sites(),
                         sorted([SITE_SEED, PIPE_SITE_1]))
        self.assertNotIn(PIPE_SITE_2, self.reading_sites())
        self.assert_session_active()
        after_first = self.db_snapshot()

        failure_cases = (
            ('short-cl-cuts-json',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {first_length - 5}'], first_body) +
             second_request),
            ('long-cl-eats-second-request',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: {first_length + 8}'], first_body) +
             second_request),
            ('long-cl-past-combined-bytes',
             self.raw_request(
                 'POST', '/api/pilot/readings',
                 ['Content-Type: application/json',
                  f'Content-Length: '
                  f'{first_length + len(second_request) + 20}'],
                 first_body) + second_request),
        )
        for label, payload in failure_cases:
            with self.subTest(case=label):
                response = self.exchange(payload)
                self.assert_fixed_error(
                    response, status=400, message=PILOT_BAD_JSON,
                    route='/api/pilot/readings', error_class='BadRequest')
                self.assertEqual(self.db_snapshot(), after_first)
                self.assertEqual(self.reading_sites(),
                                 sorted([SITE_SEED, PIPE_SITE_1]))

        # Under-declared CL matching a complete valid JSON prefix executes only
        # that one mutation; trailing spaces/second request bytes are ignored.
        padded = self.body_bytes(PIPE_SITE_3, note=SECRET_BODY)
        padded_request = self.raw_request(
            'POST', '/api/pilot/readings',
            ['Content-Type: application/json',
             f'Content-Length: {len(padded)}'],
            padded + b' ' * 40)
        response = self.exchange(padded_request + second_request)
        self.assert_success_reading(response, PIPE_SITE_3)
        self.assertEqual(self.reading_sites(),
                         sorted([SITE_SEED, PIPE_SITE_1, PIPE_SITE_3]))
        self.assertNotIn(PIPE_SITE_2, self.reading_sites())
        self.assertEqual(len(self.reading_rows()), 3)
        self.assertNotEqual(self.db_snapshot(), before)

    def test_delete_import_cl_te_fixed_and_exact_rejection_audit(self):
        before = self.db_snapshot()
        delete_body = b'{"confirm":"' + SITE_SEED.encode('ascii') + b'"}'
        delete_path = f'/api/pilot/sites/{SITE_SEED}/readings'
        delete_route = '/api/pilot/sites/{site_id}/readings'
        delete_headers = [
            'Content-Type: application/json',
            f'Content-Length: {len(delete_body)}',
            'Transfer-Encoding: chunked',
        ]
        import_body = b'site_id,measured_at\n'
        import_headers = [
            'Content-Type: text/csv',
            'Transfer-Encoding: chunked',
        ]

        # Unauthenticated DELETE/import authenticate before the TE check: fixed
        # 401, no rejection audit or data mutation.
        for label, method, path, headers, body in (
                ('unauth-delete', 'DELETE', delete_path, delete_headers,
                 delete_body),
                ('unauth-import', 'POST', '/api/pilot/readings/import',
                 import_headers, chunked(import_body))):
            with self.subTest(case=label):
                response = self.exchange(self.raw_request(
                    method, path, headers, body, cookie=False))
                route = (delete_route if method == 'DELETE'
                         else '/api/pilot/readings/import')
                self.assert_fixed_error(
                    response, status=401, message=AUTH_REQUIRED,
                    route=route, error_class='AuthenticationRequired')
                self.assertEqual(self.db_snapshot(), before)
                self.assertEqual(self.reading_sites(), [SITE_SEED])

        # Authenticated DELETE CL+TE: fixed 400, site reading survives, and the
        # only DB change is one bounded rejection audit row in each audit log.
        response = self.exchange(self.raw_request(
            'DELETE', delete_path, delete_headers, delete_body))
        self.assert_fixed_error(
            response, status=400, message=BOUNDED_JSON,
            route=delete_route, error_class='BadRequest')
        after_delete = self.db_snapshot()
        diff = self.db_diff(before, after_delete)
        self.assertEqual(set(diff), {
            'pilot.sqlite3:pilot_audit',
            'pilot.sqlite3:tenant_audit_log',
        }, diff)
        for key, (old_count, new_count) in diff.items():
            self.assertEqual(new_count, old_count + 1, key)
        self.assertEqual(self.reading_sites(), [SITE_SEED])
        action, entity_id, detail = self.latest_pilot_audit()
        self.assertEqual(action, 'data_deletion_rejected')
        self.assertIsNone(entity_id)
        detail_json = json.dumps(json.loads(detail), sort_keys=True)
        self.assertIn('"reason": "invalid_body"', detail_json)
        for marker in self.markers:
            self.assertNotIn(marker, detail_json, marker)
        self.assert_session_active()

        # Authenticated CSV import chunked without CL: fixed 400 CSV body,
        # no readings imported, one bounded rejection audit row per audit log.
        response = self.exchange(self.raw_request(
            'POST', '/api/pilot/readings/import', import_headers,
            chunked(import_body)))
        self.assert_fixed_error(
            response, status=400, message=CSV_BODY,
            route='/api/pilot/readings/import', error_class='BadRequest')
        after_import = self.db_snapshot()
        diff = self.db_diff(after_delete, after_import)
        self.assertEqual(set(diff), {
            'pilot.sqlite3:pilot_audit',
            'pilot.sqlite3:tenant_audit_log',
        }, diff)
        for key, (old_count, new_count) in diff.items():
            self.assertEqual(new_count, old_count + 1, key)
        self.assertEqual(self.reading_sites(), [SITE_SEED])
        action, entity_id, detail = self.latest_pilot_audit()
        self.assertEqual(action, 'csv_import_rejected')
        self.assertIsNone(entity_id)
        detail_json = json.dumps(json.loads(detail), sort_keys=True)
        self.assertIn('"reason": "invalid_content_type"', detail_json)
        for marker in self.markers:
            self.assertNotIn(marker, detail_json, marker)
        self.assert_session_active()


if __name__ == '__main__':
    unittest.main()

"""A620 pilot request Content-Type / charset honesty gate.

PILOT-GATE contract proof, not another registry. Tests-only lane: no
production, ``mining_server.py``, auth, CLI, OpenAPI, existing-test or sibling
edits. Synthetic loopback raw sockets + disposable SSD temp SQLite only; no
real accounts/customers/emails/secrets, no external network, provider/LLM
calls, deployment, DNS, spending, signups, package installs, email or buyer
contact (outreach PAUSED since Jaydeane 2026-12-21 02:08 AWST).
**NOT YET READY FOR PILOTS** retained.

Read-only audit before adding this file (existing coverage composed, not
duplicated blindly):
- ``tests/test_pilot_http_method_contract_gate.py`` (A497) proves non-JSON
  ``Content-Type`` on every pilot JSON POST route returns fixed 400 ``Send a
  bounded JSON body`` with no mutation and that ``application/json;
  charset=utf-8`` is accepted. A70 ``test_pilot_json_request_guards.py``
  covers missing/wrong JSON content type on four mutation routes.
- ``tests/test_pilot_content_encoding_gate.py`` (A600) covers request
  ``Content-Encoding``/gzip, not ``Content-Type``.
- ``tests/test_pilot_content_negotiation_gate.py`` (A595) covers the response
  ``Accept`` header, not request ``Content-Type``.
- ``tests/test_pilot_json_strictness_gate.py`` (A605) covers duplicate JSON
  keys/non-finite numbers under an accepted ``application/json`` header.
- ``tests/test_pilot_request_body_size_gate.py`` (A585),
  ``test_pilot_request_smuggling_gate.py`` (A609) and
  ``test_pilot_te_trailer_header_gate.py`` (A618) cover body bounds,
  Content-Length/Transfer-Encoding framing and TE/Trailer headers.

Actual handler behaviour proven here (``Handler._handle_post`` uses
``self.headers.get_content_type()``, the stdlib ``email.message``
media-type parser):
- JSON mutation routes (login, readings create, logout with a non-empty body,
  and other generic pilot JSON POST routes) require base media type
  ``application/json``. The media type comparison is case-insensitive and all
  parameters (including ``charset=``) are ignored by the gate. Missing or
  empty ``Content-Type`` and wrong types (text/plain, form-urlencoded,
  multipart, xml, text/json, jsonp, ld+json, vendor ``+json``, a comma list)
  return fixed 400 ``Send a bounded JSON body`` before JSON parsing, before
  login/session creation and (for generic routes) before pilot authentication.
- The declared charset is **not** validated or used to decode. Bodies are
  handed as raw bytes to ``json.loads``, whose byte auto-detection accepts
  UTF-8 and UTF-16/32 with BOM regardless of the declared ``charset``; a
  non-UTF-8/16/32 byte body fails as fixed 400 ``Invalid request. Check
  required fields and send one bounded JSON object.`` even with
  ``charset=iso-8859-1``.
- Duplicate ``Content-Type`` headers are not rejected: stdlib header parsing
  keeps both, but ``get_content_type()`` reads the **first** header. First
  ``application/json`` + second ``text/plain`` is therefore accepted and
  first ``text/plain`` + second ``application/json`` is rejected. Same
  first-wins behaviour is observed on logout and CSV import.
- Logout is documented body-optional: with ``Content-Length: 0`` no
  ``Content-Type`` is required and an empty body signs out (200, session
  revoked, clearing cookie); a non-empty body requires
  ``application/json`` and otherwise fails fixed 400 without revoking.
- ``POST /api/pilot/readings/import`` is a separate CSV path: it authenticates
  first, then accepts base media type ``text/csv`` or ``application/csv``
  (case-insensitive, parameters/charset ignored) and rejects missing/wrong
  types with fixed 400 ``Send a UTF-8 CSV body (Content-Type: text/csv)`` plus
  one bounded ``csv_import_rejected`` reason ``invalid_content_type`` audit
  row in each of pilot/tenant audit. Body decoding is UTF-8 (``utf-8-sig``)
  only; declared charset is ignored.
- ``GET /api/pilot/csrf`` ignores ``Content-Type`` entirely and returns the
  same CSRF token with no cookie. Rejected requests echo no token, password,
  email, site, body/header marker, filesystem path, SQL or stack trace; error
  replies carry exactly ``error`` + ``request_id`` and one four-field
  structured log line.

Residuals are asserted as actual behaviour and documented in DONE rather than
fixed in backend code here (no production edit was needed or made).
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

from corridor_lifeline.mining_server import MiningService, PILOT_COOKIE
from corridor_lifeline.tenant_auth import AuthError

UTC = timezone.utc
TOKEN = 'x' * 32
EMAIL_A = 'synthetic.a620.alpha@example.invalid'
EMAIL_B = 'synthetic.a620.bravo@example.invalid'
PASSWORD_A = 'synthetic-a620-alpha-password-1'
PASSWORD_B = 'synthetic-a620-bravo-password-2'
SITE_A = 'synthetic-a620-alpha-site'
SITE_B = 'synthetic-a620-bravo-site'
BOUNDED_JSON = 'Send a bounded JSON body'
PILOT_BAD_JSON = (
    'Invalid request. Check required fields and send one bounded JSON object.')
AUTH_REQUIRED = 'Sign in with a pilot account to continue.'
CSV_TYPE_ERROR = 'Send a UTF-8 CSV body (Content-Type: text/csv)'
CSV_ENCODING_ERROR = 'CSV must be valid UTF-8'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'Exception occurred during processing of request')
SECRET_MARKER = 'SYNTHETIC-A620-SECRET-MARKER'
HEADER_MARKER = 'SYNTHETIC-A620-CONTENT-TYPE-MARKER'
BODY_MARKER = 'SYNTHETIC-A620-BODY-MARKER'
CSV_MARKER = 'SYNTHETIC-A620-CSV-MARKER'
SECRET_PATH = '/synthetic/a620/private-content-type.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l\n')


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='seconds')


class PilotContentTypeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a620-')
        cls.root = cls.tmp.name
        cls.service = MiningService(
            cls.root, TOKEN, pilot_only=True, auth_iterations=1000)
        cls.service.request_timeout = 2.0
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A620 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A620 Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.service.pilot_store.insert_readings(
            cls.tenant_a, [cls._reading_body(SITE_A, 181000)],
            actor=EMAIL_A, source='manual')
        cls.service.pilot_store.insert_readings(
            cls.tenant_b, [cls._reading_body(SITE_B, 219000)],
            actor=EMAIL_B, source='manual')
        cls.token_a, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.token_b, _ = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_a = f'{PILOT_COOKIE}={cls.token_a}'
        cls.cookie_b = f'{PILOT_COOKIE}={cls.token_b}'
        cls.csrf = cls.service.csrf
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        def cleanup():
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(timeout=5)
            cls.service.close()
            cls.tmp.cleanup()

        cls.addClassCleanup(cleanup)
        cls.port = cls.server.server_port
        cls.base = f'http://127.0.0.1:{cls.port}'
        cls.markers = (
            EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, cls.token_a,
            cls.token_b, cls.csrf, SITE_A, SITE_B, SECRET_MARKER,
            HEADER_MARKER, BODY_MARKER, CSV_MARKER, SECRET_PATH, SQL_MARKER,
            cls.root, *STACK_MARKERS)

    def setUp(self):
        # Keep HTTP login cases deterministic and independent of earlier
        # tests' peer/account rate counters (each test stays below 20).
        type(self).service.limits = {}

    @staticmethod
    def _reading_body(site_id, level=185000):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=10)),
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    @staticmethod
    def _csv_bytes(site_id):
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        return (
            CSV_HEADER +
            f'{site_id},{measured},500000,185000,4200,50000\n'
        ).encode('utf-8')

    @staticmethod
    def _json_bytes(payload):
        return json.dumps(payload).encode('utf-8')

    def exchange(self, method, path, header_lines=(), body=b'', *,
                 cookie=None):
        """Send one raw HTTP/1.1 request on loopback and capture stderr."""
        lines = [
            f'{method} {path} HTTP/1.1',
            f'Host: 127.0.0.1:{self.port}',
            f'Origin: {self.base}',
            f'X-AtlasIQ-Token: {self.csrf}',
            'Connection: close',
        ]
        if cookie:
            lines.append(f'Cookie: {cookie}')
        lines.extend(header_lines)
        lines.append(f'Content-Length: {len(body)}')
        payload = ('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1') + body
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
                    chunk = connection.recv(65536)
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
        self.assertEqual(rest[content_length:], b'')
        content_type = headers.get('content-type', [''])[0]
        if content_type.startswith('application/json') and body:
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

    def table_count(self, connection, table, tenant_id=None):
        if tenant_id is None:
            return connection.execute(
                f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        return connection.execute(
            f'SELECT COUNT(*) FROM {table} WHERE tenant_id=?',
            (tenant_id,)).fetchone()[0]

    def snapshot(self, tenant_id):
        readings = self.service.pilot_store.list_readings(
            tenant_id, limit=500)
        return {
            'readings': self.table_count(
                self.service.pilot_store._db, 'pilot_readings', tenant_id),
            'sites': sorted(item['site_id'] for item in readings),
            'pilot_audit': self.table_count(
                self.service.pilot_store._db, 'pilot_audit', tenant_id),
            'tenant_audit': self.table_count(
                self.service.tenant_audit._db, 'tenant_audit_log', tenant_id),
            'auth_audit': self.table_count(
                self.service.auth._db, 'auth_audit', tenant_id),
            'usage': dict(self.service.usage_metering.get_usage(
                tenant_id)['counters']),
        }

    def session_count(self):
        return self.table_count(self.service.auth._db, 'sessions')

    def session_active(self, token):
        try:
            self.service.auth.resolve_session(token)
            return True
        except AuthError:
            return False

    def fresh_cookie_a(self):
        token, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        return token, f'{PILOT_COOKIE}={token}'

    def assert_error_response(self, response, *, status, error, route,
                              error_class, forbidden=()):
        self.assertEqual(response['status'], status, response['payload'])
        self.assertEqual(
            response['headers'].get('content-type'), ['application/json'])
        self.assertNotIn('set-cookie', response['headers'])
        self.assertEqual(
            response['headers'].get('cache-control'), ['no-store'])
        self.assertEqual(
            response['headers'].get('x-content-type-options'), ['nosniff'])
        payload = response['payload']
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(
            response['headers'].get('x-request-id'), [payload['request_id']])
        self.assertLess(len(response['body']), 4096)
        combined = (
            response['raw'].decode('utf-8', 'replace') + '\n' +
            json.dumps(response['headers'], sort_keys=True) + '\n' +
            response['log_text'])
        for marker in (*self.markers, *forbidden):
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
        return payload

    def assert_fixed_400(self, response, error, route, forbidden=()):
        return self.assert_error_response(
            response, status=400, error=error, route=route,
            error_class='BadRequest', forbidden=forbidden)

    def assert_login_success(self, response):
        self.assertEqual(response['status'], 200, response['payload'])
        self.assertEqual(set(response['payload']), {'status', 'principal'})
        self.assertEqual(response['payload']['status'], 'authenticated')
        principal = response['payload']['principal']
        self.assertEqual(principal['tenant_id'], self.tenant_a)
        self.assertEqual(principal['email'], EMAIL_A)
        self.assertEqual(
            response['headers'].get('content-type'), ['application/json'])
        cookies = response['headers'].get('set-cookie', [])
        self.assertEqual(len(cookies), 1, cookies)
        cookie = cookies[0]
        self.assertTrue(
            cookie.startswith(f'{PILOT_COOKIE}='), cookie)
        for attribute in ('HttpOnly', 'SameSite=Strict', 'Path=/',
                          'Max-Age=43200'):
            self.assertIn(attribute, cookie)
        token = cookie.split(';', 1)[0].split('=', 1)[1]
        self.assertTrue(self.session_active(token))

    # ---- rejected Content-Type matrix ----------------------------------
    def test_missing_empty_and_wrong_content_type_rejected_fixed_no_mutation(
            self):
        wrong_types = (
            ('missing_header', ()),
            ('empty_header', ('Content-Type: ',)),
            ('text_plain', ('Content-Type: text/plain',)),
            ('text_plain_charset', (
                f'Content-Type: text/plain; charset={HEADER_MARKER}',)),
            ('form_urlencoded', (
                'Content-Type: application/x-www-form-urlencoded',)),
            ('multipart', (
                'Content-Type: multipart/form-data; boundary=----a620',)),
            ('application_xml', ('Content-Type: application/xml',)),
            ('text_xml', ('Content-Type: text/xml; charset=utf-8',)),
            ('text_json', ('Content-Type: text/json',)),
            ('application_jsonp', ('Content-Type: application/jsonp',)),
            ('ld_json', ('Content-Type: application/ld+json',)),
            ('vendor_json', (
                f'Content-Type: application/vnd.a620+json; x={HEADER_MARKER}',
            )),
            ('json_comma_list', (
                'Content-Type: application/json, text/plain',)),
        )
        login_body = self._json_bytes(
            {'email': EMAIL_A, 'password': PASSWORD_A})
        for label, headers in wrong_types:
            with self.subTest(route='login', case=label):
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                before_sessions = self.session_count()
                response = self.exchange(
                    'POST', '/api/pilot/login', headers, login_body)
                self.assert_fixed_400(
                    response, BOUNDED_JSON, '/api/pilot/login')
                self.assertEqual(self.session_count(), before_sessions)
                self.assertEqual(self.snapshot(self.tenant_a), before_a)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        for index, (label, headers) in enumerate(wrong_types):
            with self.subTest(route='readings', case=label):
                site = f'synthetic-a620-wrong-{index}'
                body = self._json_bytes(
                    {**self._reading_body(site), 'note': BODY_MARKER})
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                before_sessions = self.session_count()
                response = self.exchange(
                    'POST', '/api/pilot/readings', headers, body,
                    cookie=self.cookie_a)
                self.assert_fixed_400(
                    response, BOUNDED_JSON, '/api/pilot/readings',
                    forbidden=(site,))
                self.assertEqual(self.snapshot(self.tenant_a), before_a)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)
                self.assertEqual(self.session_count(), before_sessions)
                self.assertNotIn(
                    site, self.snapshot(self.tenant_a)['sites'])

    def test_content_type_gate_precedes_auth_on_generic_json_routes(self):
        # Generic JSON routes return the fixed content-type 400 before pilot
        # authentication; with the correct type the same request is 401.
        body = self._json_bytes(
            {**self._reading_body('synthetic-a620-unauth'), 'note': BODY_MARKER})
        before_a = self.snapshot(self.tenant_a)
        before_b = self.snapshot(self.tenant_b)
        before_sessions = self.session_count()
        for label, headers in (
                ('missing', ()),
                ('text_plain', ('Content-Type: text/plain',)),
                ('xml', ('Content-Type: application/xml',))):
            with self.subTest(case=label):
                response = self.exchange(
                    'POST', '/api/pilot/readings', headers, body)
                self.assert_fixed_400(
                    response, BOUNDED_JSON, '/api/pilot/readings',
                    forbidden=('synthetic-a620-unauth',))
        response = self.exchange(
            'POST', '/api/pilot/readings',
            ('Content-Type: application/json',), body)
        self.assert_error_response(
            response, status=401, error=AUTH_REQUIRED,
            route='/api/pilot/readings',
            error_class='AuthenticationRequired',
            forbidden=('synthetic-a620-unauth',))
        self.assertEqual(self.snapshot(self.tenant_a), before_a)
        self.assertEqual(self.snapshot(self.tenant_b), before_b)
        self.assertEqual(self.session_count(), before_sessions)

        # A malformed body behind a wrong type reports the content-type error,
        # not the JSON parse error (gate order proof).
        response = self.exchange(
            'POST', '/api/pilot/readings',
            ('Content-Type: text/plain',), b'{not-json')
        self.assert_fixed_400(
            response, BOUNDED_JSON, '/api/pilot/readings')
        response = self.exchange(
            'POST', '/api/pilot/readings',
            ('Content-Type: application/json',), b'{not-json',
            cookie=self.cookie_a)
        self.assert_fixed_400(
            response, PILOT_BAD_JSON, '/api/pilot/readings')
        self.assertEqual(self.snapshot(self.tenant_a), before_a)

    # ---- accepted JSON media-type variants ------------------------------
    def test_json_media_type_parameters_and_case_are_ignored_readings(self):
        accepted = (
            ('plain', 'application/json'),
            ('charset_utf8', 'application/json; charset=utf-8'),
            ('charset_utf8_no_space', 'application/json;charset=utf-8'),
            ('charset_upper', 'application/json; charset=UTF-8'),
            ('charset_quoted', 'application/json; charset="utf-8"'),
            ('charset_quoted_bogus', 'application/json; charset="bogus"'),
            ('charset_utf16', 'application/json; charset=utf-16'),
            ('charset_bogus', 'application/json; charset=bogus'),
            ('charset_empty', 'application/json; charset='),
            ('space_before_semicolon', 'application/json ; charset=utf-8'),
            ('extra_parameter', 'application/json; charset=utf-8; x=1'),
            ('boundary_parameter', 'application/json; boundary=x'),
            ('trailing_semicolon', 'application/json;'),
            ('padded_spaces', '  application/json  '),
            ('case_application_JSON', 'Application/JSON'),
            ('case_APPLICATION_JSON',
             'APPLICATION/JSON; Charset=UTF-8'),
            ('case_mixed', 'application/Json; charset=Utf-8'),
        )
        for index, (label, content_type) in enumerate(accepted):
            with self.subTest(accepted=label):
                site = f'synthetic-a620-accepted-{index}'
                body = self._json_bytes(self._reading_body(site))
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings',
                    (f'Content-Type: {content_type}',), body,
                    cookie=self.cookie_a)
                self.assertEqual(
                    response['status'], 201, response['payload'])
                payload = response['payload']
                self.assertEqual(
                    payload.get('reading', {}).get('site_id'), site)
                self.assertEqual(
                    payload.get('reading', {}).get('tenant_id'),
                    self.tenant_a)
                after_a = self.snapshot(self.tenant_a)
                self.assertEqual(
                    after_a['readings'], before_a['readings'] + 1)
                self.assertIn(site, after_a['sites'])
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        rejected = (
            ('text_plain', 'text/plain'),
            ('xml', 'application/xml'),
            ('text_xml', 'text/xml; charset=utf-8'),
            ('form', 'application/x-www-form-urlencoded'),
            ('multipart', 'multipart/form-data; boundary=----a620'),
            ('text_json', 'text/json'),
            ('jsonp', 'application/jsonp'),
            ('ld_json', 'application/ld+json'),
            ('vendor_json', 'application/vnd.a620+json'),
            ('comma_list', 'application/json, text/plain'),
        )
        for index, (label, content_type) in enumerate(rejected):
            with self.subTest(rejected=label):
                site = f'synthetic-a620-rejected-{index}'
                body = self._json_bytes(self._reading_body(site))
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings',
                    (f'Content-Type: {content_type}',), body,
                    cookie=self.cookie_a)
                self.assert_fixed_400(
                    response, BOUNDED_JSON, '/api/pilot/readings',
                    forbidden=(site,))
                self.assertEqual(self.snapshot(self.tenant_a), before_a)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

    def test_login_accepts_json_media_type_with_ignored_charset_variants(self):
        # 11 accepted HTTP logins: stays below the 20/min local peer bucket
        # (reset in setUp); rejected types do not consume that bucket because
        # the content-type check precedes login throttling.
        cases = (
            ('plain', 'application/json'),
            ('charset_utf8', 'application/json; charset=utf-8'),
            ('charset_utf8_no_space', 'application/json;charset=utf-8'),
            ('charset_quoted', 'application/json; charset="utf-8"'),
            ('charset_utf16_declared',
             'application/json; charset=utf-16'),
            ('charset_bogus', 'application/json; charset=bogus'),
            ('charset_empty', 'application/json; charset='),
            ('extra_parameter', 'application/json; charset=utf-8; x=1'),
            ('case_application_JSON', 'Application/JSON'),
            ('case_APPLICATION_JSON',
             'APPLICATION/JSON; Charset=UTF-8'),
            ('case_mixed', 'application/Json; charset=Utf-8'),
        )
        body = self._json_bytes(
            {'email': EMAIL_A, 'password': PASSWORD_A})
        for label, content_type in cases:
            with self.subTest(case=label):
                before_b = self.snapshot(self.tenant_b)
                before_sessions = self.session_count()
                response = self.exchange(
                    'POST', '/api/pilot/login',
                    (f'Content-Type: {content_type}',), body)
                self.assert_login_success(response)
                self.assertEqual(
                    self.session_count(), before_sessions + 1)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

    # ---- charset vs actual body encoding --------------------------------
    def test_declared_charset_is_ignored_and_json_bytes_are_auto_detected(self):
        creds = {'email': EMAIL_A, 'password': PASSWORD_A}
        utf8_body = self._json_bytes(creds)
        utf16_body = json.dumps(creds).encode('utf-16')
        login_cases = (
            ('utf8_body_utf8_header', 'application/json; charset=utf-8',
             utf8_body),
            ('utf8_body_utf16_header', 'application/json; charset=utf-16',
             utf8_body),
            ('utf16_body_utf8_header', 'application/json; charset=utf-8',
             utf16_body),
            ('utf16_body_utf16_header', 'application/json; charset=utf-16',
             utf16_body),
            ('utf16_body_bogus_header', 'application/json; charset=bogus',
             utf16_body),
        )
        for label, content_type, body in login_cases:
            with self.subTest(route='login', case=label):
                before_sessions = self.session_count()
                response = self.exchange(
                    'POST', '/api/pilot/login',
                    (f'Content-Type: {content_type}',), body)
                self.assert_login_success(response)
                self.assertEqual(
                    self.session_count(), before_sessions + 1)

        invalid_cred_body = (
            b'{"email": "' + bytes([0xff]) + b'@example.invalid", '
            b'"password": "' + PASSWORD_A.encode('ascii') + b'"}')
        response = self.exchange(
            'POST', '/api/pilot/login',
            ('Content-Type: application/json; charset=iso-8859-1',),
            invalid_cred_body)
        self.assert_fixed_400(
            response, PILOT_BAD_JSON, '/api/pilot/login')
        # Declared iso-8859-1 above still fails: body decoder is UTF-8 only.

        reading_utf8 = self._json_bytes(
            self._reading_body('synthetic-a620-enc-utf8'))
        reading_utf16 = json.dumps(
            self._reading_body('synthetic-a620-enc-utf16')).encode('utf-16')
        reading_cases = (
            ('utf8_body_utf8_header', 'application/json; charset=utf-8',
             reading_utf8, 'synthetic-a620-enc-utf8'),
            ('utf8_body_utf16_header', 'application/json; charset=utf-16',
             reading_utf8, 'synthetic-a620-enc-utf8'),
            ('utf16_body_utf8_header', 'application/json; charset=utf-8',
             reading_utf16, 'synthetic-a620-enc-utf16'),
            ('utf16_body_utf16_header', 'application/json; charset=utf-16',
             reading_utf16, 'synthetic-a620-enc-utf16'),
        )
        seen_sites = set()
        for label, content_type, body, expected_site in reading_cases:
            with self.subTest(route='readings', case=label):
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings',
                    (f'Content-Type: {content_type}',), body,
                    cookie=self.cookie_a)
                # The utf-16 body cases are replayed for both header variants;
                # reusing the same site is accepted and appends one reading
                # each time under the deterministic measurement timestamp.
                self.assertIn(response['status'], (201,))
                payload = response['payload']
                self.assertEqual(
                    payload.get('reading', {}).get('site_id'),
                    expected_site)
                self.assertEqual(
                    payload.get('reading', {}).get('tenant_id'),
                    self.tenant_a)
                after_a = self.snapshot(self.tenant_a)
                self.assertEqual(
                    after_a['readings'], before_a['readings'] + 1)
                self.assertIn(expected_site, after_a['sites'])
                self.assertEqual(self.snapshot(self.tenant_b), before_b)
                seen_sites.add(expected_site)
        self.assertEqual(
            seen_sites,
            {'synthetic-a620-enc-utf8', 'synthetic-a620-enc-utf16'})

        before_a = self.snapshot(self.tenant_a)
        bad_site_body = (
            b'{"site_id": "synthetic-a620-bad-' + bytes([0xff]) + b'", '
            b'"measured_at": "2026-12-23T00:00:00+00:00", '
            b'"tank_capacity_l": 500000, "fuel_level_l": 185000, '
            b'"burn_lph": 4200, "reserve_l": 50000}')
        response = self.exchange(
            'POST', '/api/pilot/readings',
            ('Content-Type: application/json; charset=iso-8859-1',),
            bad_site_body, cookie=self.cookie_a)
        self.assert_fixed_400(
            response, PILOT_BAD_JSON, '/api/pilot/readings')
        self.assertEqual(self.snapshot(self.tenant_a), before_a)

    # ---- duplicate Content-Type headers (raw socket) ---------------------
    def test_duplicate_content_type_headers_first_header_wins_raw_socket(self):
        login_body = self._json_bytes(
            {'email': EMAIL_A, 'password': PASSWORD_A})
        for label, headers, expected in (
                ('json_first_text_plain_second', (
                    'Content-Type: application/json',
                    'Content-Type: text/plain'), 200),
                ('text_plain_first_json_second', (
                    'Content-Type: text/plain',
                    'Content-Type: application/json'), 400),
                ('json_first_json_utf16_second', (
                    'Content-Type: application/json',
                    'Content-Type: application/json; charset=utf-16'), 200),
                ('json_utf8_first_json_bogus_second', (
                    'Content-Type: application/json; charset=utf-8',
                    'Content-Type: application/json; charset=bogus'), 200)):
            with self.subTest(route='login', case=label):
                before_b = self.snapshot(self.tenant_b)
                before_sessions = self.session_count()
                response = self.exchange(
                    'POST', '/api/pilot/login', headers, login_body)
                if expected == 200:
                    self.assert_login_success(response)
                    self.assertEqual(
                        self.session_count(), before_sessions + 1)
                else:
                    self.assert_fixed_400(
                        response, BOUNDED_JSON, '/api/pilot/login')
                    self.assertEqual(
                        self.session_count(), before_sessions)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        for index, (label, headers, expected) in enumerate((
                ('json_first_text_plain_second', (
                    'Content-Type: application/json',
                    'Content-Type: text/plain'), 201),
                ('text_plain_first_json_second', (
                    'Content-Type: text/plain',
                    'Content-Type: application/json'), 400),
                ('json_first_xml_marker_second', (
                    'Content-Type: application/json',
                    f'Content-Type: application/xml; x={HEADER_MARKER}'), 201),
                ('form_marker_first_json_second', (
                    f'Content-Type: application/x-www-form-urlencoded; '
                    f'x={HEADER_MARKER}',
                    'Content-Type: application/json'), 400))):
            site = f'synthetic-a620-dup-{index}'
            body = self._json_bytes(self._reading_body(site))
            with self.subTest(route='readings', case=label):
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings', headers, body,
                    cookie=self.cookie_a)
                if expected == 201:
                    self.assertEqual(
                        response['status'], 201, response['payload'])
                    self.assertEqual(
                        response['payload'].get('reading', {}).get(
                            'site_id'), site)
                    self.assertEqual(
                        self.snapshot(self.tenant_a)['readings'],
                        before_a['readings'] + 1)
                else:
                    self.assert_fixed_400(
                        response, BOUNDED_JSON, '/api/pilot/readings',
                        forbidden=(site,))
                    self.assertEqual(self.snapshot(self.tenant_a), before_a)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        # Duplicate headers on logout (non-empty body) follow the same first-
        # header rule; the rejected request must not revoke the session.
        token_ok, cookie_ok = self.fresh_cookie_a()
        response = self.exchange(
            'POST', '/api/pilot/logout', (
                'Content-Type: application/json',
                'Content-Type: text/plain'), b'{}', cookie=cookie_ok)
        self.assertEqual(response['status'], 200, response['payload'])
        self.assertEqual(response['payload'], {'status': 'signed_out'})
        self.assertFalse(self.session_active(token_ok))

        token_bad, cookie_bad = self.fresh_cookie_a()
        response = self.exchange(
            'POST', '/api/pilot/logout', (
                'Content-Type: text/plain',
                'Content-Type: application/json'), b'{}', cookie=cookie_bad)
        self.assert_fixed_400(
            response, BOUNDED_JSON, '/api/pilot/logout')
        self.assertTrue(self.session_active(token_bad))

        # Duplicate headers on CSV import: first text/csv wins; first
        # application/json wins and records the bounded rejection audit.
        site_csv = 'synthetic-a620-dup-csv-ok'
        csv_body = self._csv_bytes(site_csv)
        before_a = self.snapshot(self.tenant_a)
        response = self.exchange(
            'POST', '/api/pilot/readings/import', (
                'Content-Type: text/csv',
                'Content-Type: application/json'), csv_body,
            cookie=self.cookie_a)
        self.assertEqual(response['status'], 201, response['payload'])
        self.assertEqual(response['payload'].get('imported'), 1)
        self.assertEqual(response['payload'].get('sites'), [site_csv])
        self.assertEqual(
            self.snapshot(self.tenant_a)['readings'],
            before_a['readings'] + 1)

        site_bad = 'synthetic-a620-dup-csv-bad'
        before_a = self.snapshot(self.tenant_a)
        before_b = self.snapshot(self.tenant_b)
        response = self.exchange(
            'POST', '/api/pilot/readings/import', (
                f'Content-Type: application/json; x={HEADER_MARKER}',
                'Content-Type: text/csv'), self._csv_bytes(site_bad),
            cookie=self.cookie_a)
        self.assert_fixed_400(
            response, CSV_TYPE_ERROR, '/api/pilot/readings/import',
            forbidden=(site_bad,))
        after_a = self.snapshot(self.tenant_a)
        self.assertEqual(after_a['readings'], before_a['readings'])
        self.assertEqual(after_a['sites'], before_a['sites'])
        self.assertEqual(
            after_a['pilot_audit'], before_a['pilot_audit'] + 1)
        self.assertEqual(
            after_a['tenant_audit'], before_a['tenant_audit'] + 1)
        self.assertEqual(self.snapshot(self.tenant_b), before_b)
        for store in (self.service.pilot_store.list_audit(
                self.tenant_a, limit=1),
                self.service.tenant_audit.query(self.tenant_a, limit=1)):
            self.assertEqual(store[0]['action'], 'csv_import_rejected')
            self.assertEqual(
                store[0]['detail'], {'reason': 'invalid_content_type'})

    # ---- logout content-type and body-optional rules ---------------------
    def test_logout_content_type_rules_and_body_optional_empty_body(self):
        revoked_cases = (
            ('json_empty_object', ('Content-Type: application/json',),
             b'{}'),
            ('json_utf8_charset',
             ('Content-Type: application/json; charset=utf-8',), b'{}'),
            ('json_utf16_charset',
             ('Content-Type: application/json; charset=utf-16',), b'{}'),
            ('json_bogus_charset',
             ('Content-Type: application/json; charset=bogus',), b'{}'),
            ('json_quoted_charset',
             ('Content-Type: application/json; charset="utf-8"',), b'{}'),
            ('json_case_variant', ('Content-Type: Application/JSON',),
             b'{}'),
            ('body_optional_missing_ct_empty', (), b''),
            ('body_optional_text_plain_empty',
             ('Content-Type: text/plain',), b''),
            ('body_optional_empty_ct_empty', ('Content-Type: ',), b''),
        )
        for label, headers, body in revoked_cases:
            with self.subTest(case=label):
                token, cookie = self.fresh_cookie_a()
                response = self.exchange(
                    'POST', '/api/pilot/logout', headers, body, cookie=cookie)
                self.assertEqual(response['status'], 200, response['payload'])
                self.assertEqual(
                    response['payload'], {'status': 'signed_out'})
                cookies = response['headers'].get('set-cookie', [])
                self.assertEqual(len(cookies), 1, cookies)
                self.assertIn(f'{PILOT_COOKIE}=;', cookies[0])
                self.assertIn('Max-Age=0', cookies[0])
                self.assertFalse(self.session_active(token))

        rejected_cases = (
            ('missing_ct_object_body', (), b'{}', BOUNDED_JSON),
            ('empty_ct_object_body', ('Content-Type: ',), b'{}',
             BOUNDED_JSON),
            ('text_plain_object_body',
             (f'Content-Type: text/plain; charset={HEADER_MARKER}',),
             b'{}', BOUNDED_JSON),
            ('form_object_body',
             ('Content-Type: application/x-www-form-urlencoded',),
             b'{}', BOUNDED_JSON),
            ('multipart_object_body',
             ('Content-Type: multipart/form-data; boundary=----a620',),
             b'{}', BOUNDED_JSON),
            ('json_array_body', ('Content-Type: application/json',),
             b'[]', PILOT_BAD_JSON),
            ('json_malformed_body', ('Content-Type: application/json',),
             b'{bad', PILOT_BAD_JSON),
            ('text_plain_array_body', ('Content-Type: text/plain',),
             b'[]', BOUNDED_JSON),
        )
        for label, headers, body, error in rejected_cases:
            with self.subTest(case=label):
                token, cookie = self.fresh_cookie_a()
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/logout', headers, body, cookie=cookie)
                self.assert_fixed_400(response, error, '/api/pilot/logout')
                self.assertTrue(self.session_active(token))
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        # A rejected logout leaves the session usable end-to-end.
        token, cookie = self.fresh_cookie_a()
        response = self.exchange(
            'POST', '/api/pilot/logout',
            ('Content-Type: text/plain',), b'{}', cookie=cookie)
        self.assert_fixed_400(
            response, BOUNDED_JSON, '/api/pilot/logout')
        self.assertTrue(self.session_active(token))
        response = self.exchange(
            'GET', '/api/pilot/session', (), b'', cookie=cookie)
        self.assertEqual(response['status'], 200, response['payload'])
        self.assertEqual(
            response['payload']['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(response['payload']['principal']['email'], EMAIL_A)

    # ---- CSV import content-type rules ----------------------------------
    def test_csv_import_content_type_and_charset_behaviour(self):
        accepted = (
            ('text_csv', 'text/csv'),
            ('text_csv_charset_utf8', 'text/csv; charset=utf-8'),
            ('text_csv_charset_utf16_declared', 'text/csv; charset=utf-16'),
            ('text_csv_charset_bogus', 'text/csv; charset=bogus'),
            ('text_csv_upper', 'TEXT/CSV'),
            ('application_csv', 'application/csv'),
            ('application_csv_charset_bogus',
             'application/csv; charset=bogus'),
        )
        for index, (label, content_type) in enumerate(accepted):
            with self.subTest(accepted=label):
                site = f'synthetic-a620-csv-accepted-{index}'
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings/import',
                    (f'Content-Type: {content_type}',),
                    self._csv_bytes(site), cookie=self.cookie_a)
                self.assertEqual(
                    response['status'], 201, response['payload'])
                self.assertEqual(response['payload'].get('imported'), 1)
                self.assertEqual(response['payload'].get('sites'), [site])
                after_a = self.snapshot(self.tenant_a)
                self.assertEqual(
                    after_a['readings'], before_a['readings'] + 1)
                self.assertIn(site, after_a['sites'])
                self.assertEqual(self.snapshot(self.tenant_b), before_b)

        rejected = (
            ('missing_header', ()),
            ('empty_header', ('Content-Type: ',)),
            ('text_plain', ('Content-Type: text/plain',)),
            ('text_plain_charset', (
                f'Content-Type: text/plain; charset={HEADER_MARKER}',)),
            ('application_json', ('Content-Type: application/json',)),
            ('xml', ('Content-Type: application/xml',)),
            ('multipart', (
                'Content-Type: multipart/form-data; boundary=----a620',)),
            ('comma_list', ('Content-Type: text/csv, text/plain',)),
        )
        for index, (label, headers) in enumerate(rejected):
            with self.subTest(rejected=label):
                site = f'synthetic-a620-csv-rejected-{index}'
                before_a = self.snapshot(self.tenant_a)
                before_b = self.snapshot(self.tenant_b)
                response = self.exchange(
                    'POST', '/api/pilot/readings/import', headers,
                    self._csv_bytes(site), cookie=self.cookie_a)
                self.assert_fixed_400(
                    response, CSV_TYPE_ERROR, '/api/pilot/readings/import',
                    forbidden=(site,))
                after_a = self.snapshot(self.tenant_a)
                self.assertEqual(after_a['readings'], before_a['readings'])
                self.assertEqual(after_a['sites'], before_a['sites'])
                self.assertEqual(
                    after_a['pilot_audit'], before_a['pilot_audit'] + 1)
                self.assertEqual(
                    after_a['tenant_audit'],
                    before_a['tenant_audit'] + 1)
                self.assertEqual(self.snapshot(self.tenant_b), before_b)
                latest = self.service.pilot_store.list_audit(
                    self.tenant_a, limit=1)[0]
                self.assertEqual(latest['action'], 'csv_import_rejected')
                self.assertEqual(
                    latest['detail'], {'reason': 'invalid_content_type'})
                latest_tenant = self.service.tenant_audit.query(
                    self.tenant_a, limit=1)[0]
                self.assertEqual(
                    latest_tenant['action'], 'csv_import_rejected')
                self.assertEqual(
                    latest_tenant['detail'],
                    {'reason': 'invalid_content_type'})

        # Import authenticates before its content-type gate: anonymous wrong
        # or right type both return 401 with no audit/row side effect.
        site_unauth = 'synthetic-a620-csv-unauth'
        before_a = self.snapshot(self.tenant_a)
        before_b = self.snapshot(self.tenant_b)
        for label, headers in (
                ('missing', ()),
                ('application_json', ('Content-Type: application/json',)),
                ('text_plain', ('Content-Type: text/plain',)),
                ('text_csv', ('Content-Type: text/csv',))):
            with self.subTest(unauth=label):
                response = self.exchange(
                    'POST', '/api/pilot/readings/import', headers,
                    self._csv_bytes(site_unauth))
                self.assert_error_response(
                    response, status=401, error=AUTH_REQUIRED,
                    route='/api/pilot/readings/import',
                    error_class='AuthenticationRequired',
                    forbidden=(site_unauth,))
        self.assertEqual(self.snapshot(self.tenant_a), before_a)
        self.assertEqual(self.snapshot(self.tenant_b), before_b)

        # Declared charset does not decode the CSV body: UTF-8 only, a
        # non-UTF-8 byte fails even with charset=iso-8859-1 and writes the
        # bounded invalid_encoding rejection audit only.
        site_bad_encoding = 'synthetic-a620-csv-bad-encoding'
        bad_csv = CSV_HEADER.encode('ascii') + (
            b'synthetic-a620-\xff,2026-12-23T00:00:00+00:00,'
            b'500000,185000,4200,50000\n')
        before_a = self.snapshot(self.tenant_a)
        before_b = self.snapshot(self.tenant_b)
        response = self.exchange(
            'POST', '/api/pilot/readings/import',
            ('Content-Type: text/csv; charset=iso-8859-1',), bad_csv,
            cookie=self.cookie_a)
        self.assert_fixed_400(
            response, CSV_ENCODING_ERROR, '/api/pilot/readings/import',
            forbidden=(site_bad_encoding,))
        after_a = self.snapshot(self.tenant_a)
        self.assertEqual(after_a['readings'], before_a['readings'])
        self.assertEqual(after_a['sites'], before_a['sites'])
        self.assertEqual(
            after_a['pilot_audit'], before_a['pilot_audit'] + 1)
        self.assertEqual(
            after_a['tenant_audit'], before_a['tenant_audit'] + 1)
        self.assertEqual(self.snapshot(self.tenant_b), before_b)
        latest = self.service.pilot_store.list_audit(
            self.tenant_a, limit=1)[0]
        self.assertEqual(latest['action'], 'csv_import_rejected')
        self.assertEqual(latest['detail'], {'reason': 'invalid_encoding'})

    # ---- CSRF GET ignores Content-Type ----------------------------------
    def test_csrf_get_ignores_content_type_and_returns_same_token(self):
        before_a = self.snapshot(self.tenant_a)
        before_b = self.snapshot(self.tenant_b)
        before_sessions = self.session_count()
        for label, headers in (
                ('missing', ()),
                ('text_plain',
                 (f'Content-Type: text/plain; charset={HEADER_MARKER}',)),
                ('json_bogus_charset',
                 ('Content-Type: application/json; charset=utf-16',)),
                ('duplicate', (
                    'Content-Type: text/plain',
                    'Content-Type: application/json'))):
            with self.subTest(case=label):
                response = self.exchange(
                    'GET', '/api/pilot/csrf', headers, b'')
                self.assertEqual(
                    response['status'], 200, response['payload'])
                self.assertEqual(
                    response['payload'], {'csrf_token': self.csrf})
                self.assertEqual(
                    response['headers'].get('content-type'),
                    ['application/json'])
                self.assertNotIn('set-cookie', response['headers'])
                self.assertEqual(response['log_text'], '')
        self.assertEqual(self.snapshot(self.tenant_a), before_a)
        self.assertEqual(self.snapshot(self.tenant_b), before_b)
        self.assertEqual(self.session_count(), before_sessions)


if __name__ == '__main__':
    unittest.main()

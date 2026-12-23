"""A623 pilot Authorization-header confusion honesty gate.

Synthetic temp private SQLite and raw local loopback sockets only; no real
accounts, customers, secrets, provider/LLM calls, deployment, package installs
or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only):
- ``mining_server.Handler`` never reads the ``Authorization`` request header.
  Pilot authentication is exclusively the HttpOnly pilot session cookie
  (``pilot_principal`` / ``pilot_token``), and login is exclusively the JSON
  body ``email``/``password`` behind Host + Origin + CSRF checks.
- Existing tests audited to avoid duplication: ``test_pilot_auth_oracle_closure_gate.py``
  covers password-reset/invite oracle throttles; ``test_pilot_api_keys.py``
  covers the hashed tenant API-key management backend (no HTTP Authorization
  parsing); ``test_security_headers_logging.py`` includes an Authorization
  header only in a security-header/logging check. No existing gate proves the
  Authorization-header confusion matrix below.
- No production/backend edits were needed: Authorization grants no access,
  never overrides/downgrades a valid session cookie, never switches tenant,
  and is never echoed in response bodies/headers/structured logs. Honest
  residuals are recorded in DONE instead of adding new auth behavior here.

Coverage: Basic/Bearer/Digest/Negotiate synthetic credentials, malformed and
duplicated Authorization headers, Authorization with valid/invalid/malformed
session cookies, on unauthenticated and authenticated own/foreign-tenant
pilot routes (readings list/detail/create, export, session, login).
"""
import base64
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

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a623.alpha@example.invalid'
EMAIL_B = 'synthetic.a623.bravo@example.invalid'
EMAIL_UNKNOWN = 'synthetic.a623.unknown@example.invalid'
PASSWORD_A = 'synthetic-a623-alpha-password-1'
PASSWORD_B = 'synthetic-a623-bravo-password-2'
PASSWORD_WRONG = 'synthetic-a623-wrong-password'
SITE_A = 'synthetic-a623-alpha-site'
SITE_B = 'synthetic-a623-bravo-site'
AUTH_SENTINEL = 'SYNTHETIC-A623-AUTH-SENTINEL'
DIGEST_RESPONSE = 'SYNTHETIC-A623-DIGEST-RESPONSE-8f2c'
NEGOTIATE_BLOB = 'SYNTHETIC-A623-NEGOTIATE-BLOB-7d1a'
SECRET_MARKER = 'SYNTHETIC-A623-SECRET-MARKER'
SECRET_PATH = '/synthetic/a623/private-auth.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'Exception occurred during processing of request',
)
HEX32 = re.compile(r'^[0-9a-f]{32}$')
TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
MISSING = object()


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotAuthorizationHeaderGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a623-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A623 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A623 Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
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
        cls.basic_a = 'Basic ' + base64.b64encode(
            f'{EMAIL_A}:{PASSWORD_A}'.encode('utf-8')).decode('ascii')
        cls.basic_b = 'Basic ' + base64.b64encode(
            f'{EMAIL_B}:{PASSWORD_B}'.encode('utf-8')).decode('ascii')
        cls.bearer_a = 'Bearer ' + cls.token_a
        cls.bearer_b = 'Bearer ' + cls.token_b
        cls.digest_a = (
            f'Digest username="{EMAIL_A}", realm="synthetic-a623", '
            f'nonce="synthetic-nonce", uri="/api/pilot/session", '
            f'response="{DIGEST_RESPONSE}"')
        cls.digest_b = (
            f'Digest username="{EMAIL_B}", realm="synthetic-a623", '
            f'nonce="synthetic-nonce", uri="/api/pilot/session", '
            f'response="{DIGEST_RESPONSE}"')
        cls.negotiate = 'Negotiate ' + NEGOTIATE_BLOB
        cls.schemes = (
            ('bearer_session_token', 'Authorization: ' + cls.bearer_a),
            ('basic_password', 'Authorization: ' + cls.basic_a),
            ('digest_synthetic', 'Authorization: ' + cls.digest_a),
            ('negotiate_synthetic', 'Authorization: ' + cls.negotiate),
        )
        cls.common_markers = (
            PASSWORD_A, PASSWORD_B, PASSWORD_WRONG, cls.token_a, cls.token_b,
            cls.basic_a, cls.basic_b, cls.bearer_a, cls.bearer_b,
            DIGEST_RESPONSE, NEGOTIATE_BLOB, AUTH_SENTINEL, SECRET_MARKER,
            SECRET_PATH, SQL_MARKER, *STACK_MARKERS)
        # Markers that must never appear for tenant A's authenticated views
        # (foreign tenant B data plus every secret/credential/diagnostic).
        cls.leak_from_a = cls.common_markers + (
            EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b)
        cls.leak_from_b = cls.common_markers + (
            EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a)
        cls.all_creds = cls.common_markers + (EMAIL_A, EMAIL_B)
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
        cls.valid_host = f'Host: 127.0.0.1:{cls.port}'

    def db_snapshot(self):
        auth = sqlite3.connect(self.auth_db)
        pilot = sqlite3.connect(self.pilot_db)
        try:
            return {
                'readings': tuple(pilot.execute(
                    'SELECT * FROM pilot_readings ORDER BY id').fetchall()),
                'pilot_audit': tuple(pilot.execute(
                    'SELECT * FROM pilot_audit ORDER BY id').fetchall()),
                'usage_events': tuple(pilot.execute(
                    'SELECT * FROM pilot_usage_events '
                    'ORDER BY tenant_id, event_id').fetchall()),
                'usage_counters': tuple(pilot.execute(
                    'SELECT * FROM pilot_usage_counters '
                    'ORDER BY tenant_id, metric, period_kind, period_key'
                ).fetchall()),
                'auth_audit': tuple(auth.execute(
                    'SELECT * FROM auth_audit ORDER BY id').fetchall()),
                'sessions': tuple(auth.execute(
                    'SELECT * FROM sessions '
                    'ORDER BY token_hash').fetchall()),
                'users': tuple(auth.execute(
                    'SELECT * FROM users ORDER BY id').fetchall()),
            }
        finally:
            auth.close()
            pilot.close()

    def readings_count(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def tenant_readings(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return tuple(conn.execute(
                'SELECT * FROM pilot_readings WHERE tenant_id=? ORDER BY id',
                (tenant_id,)).fetchall())
        finally:
            conn.close()

    def audit_count_for_tenant(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_audit WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def last_auth_audit(self):
        conn = sqlite3.connect(self.auth_db)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT event, user_id, tenant_id, detail FROM auth_audit '
                'ORDER BY id DESC LIMIT 1').fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def reading_body(self, site_id, fuel_level):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=4)),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def build_request(self, method, target, *, cookie=None, body=None,
                      csrf=False, extra_headers=(), host_headers=MISSING):
        if host_headers is MISSING:
            host_headers = [self.valid_host]
        lines = [f'{method} {target} HTTP/1.1']
        lines.extend(host_headers)
        lines.append(f'Origin: {self.base}')
        lines.append('Connection: close')
        if cookie is not None:
            lines.append(f'Cookie: {cookie}')
        if csrf:
            lines.append(f'X-AtlasIQ-Token: {self.service.csrf}')
        data = b''
        if body is not None:
            data = (body if isinstance(body, bytes)
                    else json.dumps(body).encode('utf-8'))
            lines.append('Content-Type: application/json')
            lines.append(f'Content-Length: {len(data)}')
        lines.extend(extra_headers)
        return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin1') + data

    def exchange_raw(self, payload):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        sock.settimeout(10)
        log = io.StringIO()
        try:
            with redirect_stderr(log):
                sock.sendall(payload)
                chunks = []
                while True:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        self.fail('response timed out / server did not close')
                    if not chunk:
                        break
                    chunks.append(chunk)
        finally:
            sock.close()
        return b''.join(chunks), log.getvalue()

    def parse_response(self, raw, log_text):
        self.assertTrue(raw.startswith(b'HTTP/1.0 '), raw[:120])
        head, sep, body = raw.partition(b'\r\n\r\n')
        self.assertEqual(sep, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        status_line = lines[0].decode('latin1')
        status = int(status_line.split()[1])
        headers = {}
        for line in lines[1:]:
            key, colon, value = line.partition(b':')
            self.assertEqual(colon, b':')
            headers.setdefault(key.decode('latin1').lower(), []).append(
                value.strip().decode('latin1'))
        self.assertEqual(headers.get('content-type'), ['application/json'])
        self.assertEqual(len(headers.get('content-length', [])), 1)
        self.assertEqual(int(headers['content-length'][0]), len(body))
        self.assertEqual(len(raw), len(head) + 4 + len(body))
        self.assertIsNone(headers.get('location'))
        self.assertIsNone(headers.get('www-authenticate'))
        self.assertIsNone(headers.get('proxy-authenticate'))
        self.assertNotIn(b'<html', raw.lower())
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertRegex(record['request_id'], HEX32)
            self.assertTrue(record['route'].startswith('/'))
        return status, headers, body

    def assert_no_markers(self, raw, log_text, markers):
        raw_text = raw.decode('utf-8', errors='replace')
        for marker in markers:
            self.assertNotIn(marker, raw_text, marker)
            self.assertNotIn(marker, log_text, marker)

    def assert_fixed_error(self, raw, log_text, *, status, error,
                           markers=None):
        markers = self.all_creds if markers is None else markers
        parsed_status, headers, body = self.parse_response(raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertIsNone(headers.get('set-cookie'))
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['x-request-id'][0])
        self.assertEqual(len(log_text.strip().splitlines()), 1, log_text)
        self.assert_no_markers(raw, log_text, markers)
        return payload

    def assert_json_success(self, raw, log_text, *, status, markers=()):
        parsed_status, headers, body = self.parse_response(raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertEqual(log_text, '')
        self.assert_no_markers(raw, log_text, markers)
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        return payload

    def test_authorization_schemes_never_authenticate_unauthenticated_routes(self):
        before = self.db_snapshot()
        read_routes = (
            '/api/pilot/readings',
            '/api/pilot/export.csv',
            '/api/pilot/session',
            '/api/pilot/readings/' + self.reading_a,
        )
        for label, auth_header in self.schemes:
            for path in read_routes:
                with self.subTest(case=label, route=path):
                    raw, log_text = self.exchange_raw(self.build_request(
                        'GET', path, extra_headers=[auth_header]))
                    self.assert_fixed_error(
                        raw, log_text, status=401,
                        error='Sign in with a pilot account to continue.')

        malformed = (
            ('malformed_basic', 'Authorization: Basic !!!not-base64!!!'),
            ('empty_bearer', 'Authorization: Bearer'),
            ('scheme_only', 'Authorization: Digest'),
            ('comma_conflict',
             'Authorization: ' + self.basic_a + ', ' + self.bearer_b),
            ('long_sentinel',
             'Authorization: Bearer ' + AUTH_SENTINEL + ('x' * 160)),
        )
        for label, auth_header in malformed:
            for path in ('/api/pilot/readings', '/api/pilot/session',
                         '/api/pilot/export.csv'):
                with self.subTest(case=label, route=path):
                    raw, log_text = self.exchange_raw(self.build_request(
                        'GET', path, extra_headers=[auth_header]))
                    self.assert_fixed_error(
                        raw, log_text, status=401,
                        error='Sign in with a pilot account to continue.')

        # Unauthenticated pilot POST create with Authorization only.
        for label, auth_header in self.schemes:
            with self.subTest(case='post_reading_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/readings', csrf=True,
                    body=self.reading_body(SITE_A, 181111),
                    extra_headers=[auth_header]))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # Login route: Authorization credentials alone never satisfy the
        # required JSON body credentials and never create a session.
        for label, auth_header in self.schemes:
            with self.subTest(case='login_auth_only_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/login', csrf=True, body={},
                    extra_headers=[auth_header]))
                self.assert_fixed_error(
                    raw, log_text, status=400,
                    error=('Invalid request. Check required fields and '
                           'send one bounded JSON object.'))
        self.assertEqual(self.db_snapshot(), before)

    def test_malformed_and_duplicated_authorization_headers_ignored_secret_free(self):
        before = self.db_snapshot()
        duplicate_variants = (
            ('duplicate_bearer_basic',
             ['Authorization: ' + self.bearer_a,
              'Authorization: ' + self.basic_b]),
            ('duplicate_bad_then_bearer',
             ['Authorization: Basic !!!not-base64!!!',
              'Authorization: ' + self.bearer_b]),
            ('duplicate_same_bearer',
             ['Authorization: ' + self.bearer_a,
              'Authorization: ' + self.bearer_a]),
            ('duplicate_digest_negotiate',
             ['Authorization: ' + self.digest_a,
              'Authorization: ' + self.negotiate]),
            ('duplicate_basic_bearer_sentinel',
             ['Authorization: ' + self.basic_a,
              'Authorization: Bearer ' + AUTH_SENTINEL + ('y' * 120)]),
        )
        for label, headers in duplicate_variants:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', extra_headers=headers))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), before)

        # Duplicated/malformed Authorization never downgrades a valid cookie:
        # session still resolves to own tenant A.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            extra_headers=[
                'Authorization: Basic !!!not-base64!!!',
                'Authorization: ' + self.bearer_b]))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertEqual(payload['principal']['email'], EMAIL_A)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)

        # Valid cookie A + duplicated Authorization B on POST create writes
        # only own tenant A from the session; B data and counts untouched.
        a_before = self.tenant_readings(self.tenant_a)
        b_before = self.tenant_readings(self.tenant_b)
        audit_a_before = self.audit_count_for_tenant(self.tenant_a)
        audit_b_before = self.audit_count_for_tenant(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a, csrf=True,
            body=self.reading_body(SITE_A, 183333),
            extra_headers=[
                'Authorization: ' + self.bearer_b,
                'Authorization: ' + self.basic_b]))
        post_payload = self.assert_json_success(
            raw, log_text, status=201, markers=self.leak_from_a)
        self.assertIn('reading', post_payload)
        self.assertEqual(post_payload['reading']['site_id'], SITE_A)
        self.assertNotEqual(post_payload['reading']['id'], self.reading_b)
        self.assertEqual(len(self.tenant_readings(self.tenant_a)),
                         len(a_before) + 1)
        self.assertEqual(self.tenant_readings(self.tenant_b), b_before)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_a),
                         audit_a_before + 1)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_b),
                         audit_b_before)

    def test_invalid_or_malformed_session_cookie_with_authorization_never_grants_access(self):
        before = self.db_snapshot()
        invalid_token_cookie = 'atlasiq_pilot_session=' + 'z' * 43
        for label, auth_header in self.schemes:
            for path in ('/api/pilot/session', '/api/pilot/readings',
                         '/api/pilot/export.csv',
                         '/api/pilot/readings/' + self.reading_a):
                with self.subTest(cookie='invalid_token', case=label,
                                  route=path):
                    raw, log_text = self.exchange_raw(self.build_request(
                        'GET', path, cookie=invalid_token_cookie,
                        extra_headers=[auth_header]))
                    self.assert_fixed_error(
                        raw, log_text, status=401,
                        error='Sign in with a pilot account to continue.')

        malformed_cookies = (
            ('short_token', 'atlasiq_pilot_session=short'),
            ('duplicate_pilot_cookie',
             f'atlasiq_pilot_session={self.token_a}; '
             f'atlasiq_pilot_session={self.token_b}'),
            ('duplicate_pilot_cookie_same',
             f'atlasiq_pilot_session={self.token_a}; '
             f'atlasiq_pilot_session={self.token_a}'),
            ('missing_equals', 'atlasiq_pilot_session'),
            ('shared_demo_cookie', 'atlasiq_session=' + 'q' * 43),
            ('malformed_cookie_control',
             'atlasiq_pilot_session=' + self.token_a + '; bad name=1'),
        )
        for label, cookie in malformed_cookies:
            with self.subTest(cookie=label, route='session'):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=cookie,
                    extra_headers=['Authorization: ' + self.bearer_a]))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')
            with self.subTest(cookie=label, route='readings'):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings', cookie=cookie,
                    extra_headers=['Authorization: ' + self.basic_a]))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # Invalid cookie + valid Authorization on POST create: 401, no write.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=invalid_token_cookie,
            csrf=True, body=self.reading_body(SITE_A, 184444),
            extra_headers=['Authorization: ' + self.bearer_a]))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), before)

    def test_login_route_uses_body_account_not_authorization(self):
        # Missing body fields + Authorization credentials: fixed 400, no session.
        before = self.db_snapshot()
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/login', csrf=True, body={},
            extra_headers=['Authorization: ' + self.basic_a,
                           'Authorization: ' + self.bearer_a]))
        self.assert_fixed_error(
            raw, log_text, status=400,
            error=('Invalid request. Check required fields and send one '
                   'bounded JSON object.'))
        self.assertEqual(self.db_snapshot(), before)

        # Wrong body credentials + valid Authorization Basic/Bearer A:
        # Authorization never rescues login. Only expected auth_audit failure
        # row is appended (existing login_failed/unknown_email evidence).
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/login', csrf=True,
            body={'email': EMAIL_UNKNOWN, 'password': PASSWORD_WRONG},
            extra_headers=['Authorization: ' + self.basic_a,
                           'Authorization: ' + self.bearer_a]))
        self.assert_fixed_error(
            raw, log_text, status=401, error='Invalid email or password')
        after_fail = self.db_snapshot()
        self.assertEqual(len(after_fail['auth_audit']),
                         len(before['auth_audit']) + 1)
        self.assertEqual(after_fail['auth_audit'][:-1],
                         before['auth_audit'])
        for key in ('readings', 'pilot_audit', 'usage_events',
                    'usage_counters', 'sessions', 'users'):
            self.assertEqual(after_fail[key], before[key], key)
        self.assertEqual(self.last_auth_audit()['event'], 'login_failed')
        self.assertEqual(self.last_auth_audit()['detail'], 'unknown_email')

        # Valid body B + Authorization A (Basic + Bearer): login authenticates
        # the body account B only; Authorization A never switches tenant.
        a_readings_before = self.tenant_readings(self.tenant_a)
        b_readings_before = self.tenant_readings(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/login', csrf=True,
            body={'email': EMAIL_B, 'password': PASSWORD_B},
            extra_headers=['Authorization: ' + self.basic_a,
                           'Authorization: ' + self.bearer_a]))
        login_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['email'], EMAIL_B)
        self.assertEqual(login_payload['principal']['tenant_id'], self.tenant_b)
        _, headers, _ = self.parse_response(raw, log_text)
        set_cookie = headers.get('set-cookie')
        self.assertEqual(len(set_cookie or []), 1)
        cookie_header = set_cookie[0]
        self.assertTrue(cookie_header.startswith('atlasiq_pilot_session='))
        self.assertIn('HttpOnly', cookie_header)
        self.assertIn('SameSite=Strict', cookie_header)
        new_token = cookie_header.split(';', 1)[0].split('=', 1)[1]
        self.assertRegex(new_token, TOKEN_RE)
        self.assertNotIn(new_token, (self.token_a, self.token_b))
        session_cookie_b = 'atlasiq_pilot_session=' + new_token

        # Returned session belongs to B, still ignoring Authorization A.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session',
            cookie=session_cookie_b,
            extra_headers=['Authorization: ' + self.basic_a]))
        session_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(session_payload['principal']['email'], EMAIL_B)
        self.assertEqual(session_payload['principal']['tenant_id'],
                         self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings',
            cookie=session_cookie_b,
            extra_headers=['Authorization: ' + self.bearer_a]))
        readings_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertTrue(readings_payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in readings_payload['items']))
        self.assertEqual(self.tenant_readings(self.tenant_a),
                         a_readings_before)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         b_readings_before)

        # Reverse: valid body A + Authorization B still authenticates A only.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/login', csrf=True,
            body={'email': EMAIL_A, 'password': PASSWORD_A},
            extra_headers=['Authorization: ' + self.basic_b,
                           'Authorization: ' + self.bearer_b]))
        login_a_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertEqual(login_a_payload['principal']['email'], EMAIL_A)
        self.assertEqual(login_a_payload['principal']['tenant_id'],
                         self.tenant_a)
        self.assertEqual(self.tenant_readings(self.tenant_a),
                         a_readings_before)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         b_readings_before)

    def test_valid_cookie_session_and_tenant_win_over_authorization(self):
        # Authorization schemes never override valid session A on session.
        for label, auth_header in (
                ('bearer_b', 'Authorization: ' + self.bearer_b),
                ('basic_b', 'Authorization: ' + self.basic_b),
                ('digest_b', 'Authorization: ' + self.digest_b),
                ('negotiate', 'Authorization: ' + self.negotiate),
                ('malformed', 'Authorization: Basic !!!not-base64!!!')):
            with self.subTest(case=label, route='session'):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=self.cookie_a,
                    extra_headers=[auth_header]))
                payload = self.assert_json_success(
                    raw, log_text, status=200, markers=self.leak_from_a)
                self.assertEqual(payload['principal']['email'], EMAIL_A)
                self.assertEqual(payload['principal']['tenant_id'],
                                 self.tenant_a)

        # Own readings list with Authorization B returns A rows only.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a,
            extra_headers=['Authorization: ' + self.bearer_b]))
        readings_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertTrue(readings_payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in readings_payload['items']))
        self.assertFalse(any(item['id'] == self.reading_b
                            for item in readings_payload['items']))

        # Own detail with Authorization B returns A reading only.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings/' + self.reading_a,
            cookie=self.cookie_a,
            extra_headers=['Authorization: ' + self.basic_b]))
        detail_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertEqual(detail_payload['id'], self.reading_a)
        self.assertEqual(detail_payload['site_id'], SITE_A)

        # Foreign detail with valid cookie A + Authorization B stays 404;
        # B rows untouched; existing auth_audit denial recorded for A.
        b_rows_before = self.tenant_readings(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings/' + self.reading_b,
            cookie=self.cookie_a,
            extra_headers=['Authorization: ' + self.bearer_b]))
        self.assert_fixed_error(
            raw, log_text, status=404, error='Reading not found',
            markers=self.leak_from_a)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         b_rows_before)
        self.assertEqual(self.last_auth_audit()['event'],
                         'tenant_access_denied')
        self.assertEqual(self.last_auth_audit()['tenant_id'],
                         self.tenant_a)

        # Export with valid cookie A + Authorization B returns only A CSV;
        # Content-Disposition/security headers carry no Authorization echo.
        tenant_a_readings_before = self.tenant_readings(self.tenant_a)
        tenant_b_readings_before = self.tenant_readings(self.tenant_b)
        audit_b_before = self.audit_count_for_tenant(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a,
            extra_headers=['Authorization: ' + self.bearer_b]))
        self.assertEqual(log_text, '')
        head, sep, body = raw.partition(b'\r\n\r\n')
        self.assertEqual(sep, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        status = int(lines[0].decode('latin1').split()[1])
        self.assertEqual(status, 200)
        headers = {}
        for line in lines[1:]:
            key, colon, value = line.partition(b':')
            self.assertEqual(colon, b':')
            headers.setdefault(key.decode('latin1').lower(), []).append(
                value.strip().decode('latin1'))
        self.assertEqual(headers.get('content-type'),
                         ['text/csv; charset=utf-8'])
        self.assertEqual(len(headers.get('content-disposition', [])), 1)
        self.assertIn('atlasiq-', headers['content-disposition'][0])
        self.assertTrue(headers.get('cache-control'))
        self.assertEqual(headers.get('x-content-type-options'), ['nosniff'])
        self.assertIsNone(headers.get('www-authenticate'))
        self.assert_no_markers(raw, log_text, self.leak_from_a)
        csv_text = body.decode('utf-8')
        self.assertIn(SITE_A, csv_text)
        self.assertNotIn(SITE_B, csv_text)
        self.assertNotIn(self.reading_b, csv_text)
        self.assertEqual(self.tenant_readings(self.tenant_a),
                         tenant_a_readings_before)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         tenant_b_readings_before)
        # Export writes audit/usage only for authenticated own tenant A.
        self.assertEqual(self.audit_count_for_tenant(self.tenant_b),
                         audit_b_before)

        # Symmetric check: valid cookie B + Authorization A is B only.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b,
            extra_headers=['Authorization: ' + self.bearer_a]))
        payload_b = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertTrue(payload_b['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload_b['items']))
        self.assertTrue(any(item['id'] == self.reading_b
                            for item in payload_b['items']))
        self.assertFalse(any(item['id'] == self.reading_a
                            for item in payload_b['items']))


if __name__ == '__main__':
    unittest.main()

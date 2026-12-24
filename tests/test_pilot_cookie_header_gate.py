"""A627 pilot Cookie-header confusion honesty gate.

Synthetic temp private SQLite and raw local 127.0.0.1 loopback sockets only; no
real accounts, customers, secrets, provider/LLM calls, deployment, package
installs or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only):
- ``parse_unique_cookies`` in ``mining_server.py`` parses one Cookie header
  value strictly: it trims optional whitespace around names/values, skips empty
  ``;`` segments, requires ``=`` in every non-empty segment, rejects invalid
  names or names over 128 chars, rejects values over 4096 chars, rejects
  quoted values, rejects control characters (including tab) in values, and
  rejects duplicate cookie names. On any malformed/ambiguous input it returns
  ``None``; ``pilot_token``/``pilot_principal`` then resolve no principal and
  protected pilot routes return fixed 401 JSON instead of authenticating.
- ``Handler`` reads ``self.headers.get('Cookie', '')``. The stdlib
  ``HTTPMessage.get`` returns only the first Cookie header line; additional
  Cookie header lines on the same request are ignored (documented residual),
  unlike duplicate cookie names in one line which fail closed. Values over
  4096 chars are rejected by ``parse_unique_cookies`` as fixed 401 JSON. A
  header line over the stdlib 65536-char line limit is rejected by
  ``parse_request`` with 431 but its fallback body is stdlib HTML (with a
  duplicated status prefix), not fixed JSON; this gate asserts the actual
  secret-free 431 behaviour and documents the non-JSON gap honestly.
- ``pilot_token`` passes the parsed ``atlasiq_pilot_session`` value to
  ``auth.resolve_session`` which requires an exact 43-char base64url token.
  Foreign/other-tenant tokens resolve only their own tenant; unrelated cookie
  names (including shared ``atlasiq_session``) and smuggled attributes are
  never consulted for pilot identity. Writes enforce Host + Origin + CSRF
  before route handling; GET session/readings/detail are read-only.
- No production/backend edit is needed: no auth/tenant bypass was reproduced.
  Honest residuals are documented in the DONE entry rather than inventing
  cookie/attribute enforcement by proxies or browsers.

Coverage: malformed, duplicate, oversized and quoted Cookie values; duplicate
`atlasiq_pilot_session` cookies in both orders; foreign-tenant session cookie
on own/foreign readings; attributes and unrelated cookies smuggled alongside
the pilot cookie; empty/whitespace/quoted values; duplicate Cookie header
lines; cookie + Authorization confusion; rejected writes; logout-cleared
cookie reuse; fixed secret-free JSON errors and expected audit-only DB deltas.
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

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a627.alpha@example.invalid'
EMAIL_B = 'synthetic.a627.bravo@example.invalid'
PASSWORD_A = 'synthetic-a627-alpha-password-1'
PASSWORD_B = 'synthetic-a627-bravo-password-2'
SITE_A = 'synthetic-a627-alpha-site'
SITE_B = 'synthetic-a627-bravo-site'
COOKIE_SECRET = 'SYNTHETIC-A627-COOKIE-SECRET'
SECRET_PATH = '/synthetic/a627/private-cookie.sqlite3'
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


class PilotCookieHeaderGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a627-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A627 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A627 Bravo')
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
        cls.token_a, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
        cls.token_b, _ = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_b = 'atlasiq_pilot_session=' + cls.token_b
        cls.common_markers = (
            PASSWORD_A, PASSWORD_B, cls.token_a, cls.token_b,
            COOKIE_SECRET, SECRET_PATH, SQL_MARKER, *STACK_MARKERS)
        cls.markers_against_a = cls.common_markers + (
            EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b)
        cls.markers_against_b = cls.common_markers + (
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
                    'SELECT * FROM sessions ORDER BY token_hash').fetchall()),
                'users': tuple(auth.execute(
                    'SELECT * FROM users ORDER BY id').fetchall()),
            }
        finally:
            auth.close()
            pilot.close()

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

    def reading_body(self, site_id, fuel_level):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=4)),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def build_request(self, method, target, *, cookie=MISSING, body=None,
                      csrf=None, origin=MISSING, extra_headers=(),
                      host_headers=MISSING):
        if host_headers is MISSING:
            host_headers = [self.valid_host]
        if origin is MISSING:
            origin = self.base
        lines = [f'{method} {target} HTTP/1.1']
        lines.extend(host_headers)
        if origin is not None:
            lines.append(f'Origin: {origin}')
        lines.append('Connection: close')
        if cookie is not MISSING and cookie is not None:
            values = cookie if isinstance(cookie, (list, tuple)) else [cookie]
            for value in values:
                lines.append(f'Cookie: {value}')
        if csrf is True:
            lines.append(f'X-AtlasIQ-Token: {self.service.csrf}')
        elif isinstance(csrf, str):
            lines.append(f'X-AtlasIQ-Token: {csrf}')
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
        self.assertEqual(headers.get('cache-control'), ['no-store'])
        self.assertEqual(headers.get('x-content-type-options'), ['nosniff'])
        self.assertEqual(headers.get('referrer-policy'), ['no-referrer'])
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

    def assert_own_principal(self, cookie, *, email, tenant_id, markers):
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=cookie))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=markers)
        self.assertEqual(payload['principal']['email'], email)
        self.assertEqual(payload['principal']['tenant_id'], tenant_id)
        return payload

    def test_malformed_oversized_cookie_headers_fail_fixed_and_own_cookie_works(self):
        before = self.db_snapshot()
        malformed = (
            ('missing_equals', 'atlasiq_pilot_session'),
            ('empty_name', '=' + self.token_a),
            ('empty_value', 'atlasiq_pilot_session='),
            ('whitespace_value', 'atlasiq_pilot_session=   '),
            ('quoted_a', 'atlasiq_pilot_session="' + self.token_a + '"'),
            ('quoted_b', 'atlasiq_pilot_session="' + self.token_b + '"'),
            ('oversized_value',
             'atlasiq_pilot_session=' + 'A' * 4100 + COOKIE_SECRET),
            ('invalid_name',
             'bad name=1; atlasiq_pilot_session=' + self.token_a),
            ('attr_flag',
             'atlasiq_pilot_session=' + self.token_a + '; HttpOnly'),
            ('attr_flags',
             'atlasiq_pilot_session=' + self.token_a
             + '; Secure; SameSite=Strict'),
            ('comma_dup',
             'atlasiq_pilot_session=' + self.token_a
             + ', atlasiq_pilot_session=' + self.token_b),
            ('comma_other', 'foo=1, atlasiq_pilot_session=' + self.token_a),
            ('wrong_cookie_name', 'atlasiq_session=' + self.token_b),
            ('other_tenant_name',
             'atlasiq_pilot_session_bravo=' + self.token_b),
            ('control_value',
             'atlasiq_pilot_session=' + self.token_a + '\t' + COOKIE_SECRET),
            ('short_token', 'atlasiq_pilot_session=short'),
        )
        for label, cookie in malformed:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        for path in ('/api/pilot/readings',
                     '/api/pilot/readings/' + self.reading_a):
            with self.subTest(case='quoted_protected', route=path):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', path,
                    cookie='atlasiq_pilot_session="' + self.token_a + '"'))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # A single Cookie header line over the stdlib 65536-char limit fails
        # in parse_request with 431. Honest residual: the stdlib fallback body
        # is HTML with a duplicated status prefix, not fixed JSON; assert the
        # actual secret-free 431 shape without inventing a JSON error.
        huge = ('atlasiq_pilot_session=' + ('A' * 70000) + COOKIE_SECRET)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=huge))
        self.assertTrue(
            raw.startswith(
                b'HTTP/1.0 431 Request Header Fields Too Large\r\n'),
            raw[:120])
        self.assertIn(b'HTTP/1.0 431 Request error\r\n', raw)
        self.assertIn(b'Error code: 431', raw)
        self.assertNotIn(b' 500 ', raw.split(b'\r\n', 1)[0])
        self.assertNotIn(b'Set-Cookie', raw)
        self.assertNotIn(b'WWW-Authenticate', raw)
        self.assertEqual(log_text, '')
        self.assert_no_markers(
            raw, log_text,
            self.all_creds + (SITE_A, SITE_B, self.reading_a,
                              self.reading_b, self.tenant_a, self.tenant_b))

        # Valid own cookies still work for their own tenant only.
        self.assert_own_principal(
            self.cookie_a, email=EMAIL_A, tenant_id=self.tenant_a,
            markers=self.markers_against_a)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.markers_against_a)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in payload['items']))
        self.assertFalse(any(item['id'] == self.reading_b
                            for item in payload['items']))
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings/' + self.reading_a,
            cookie=self.cookie_a))
        detail = self.assert_json_success(
            raw, log_text, status=200, markers=self.markers_against_a)
        self.assertEqual(detail['id'], self.reading_a)
        self.assertEqual(detail['site_id'], SITE_A)

        self.assert_own_principal(
            self.cookie_b, email=EMAIL_B, tenant_id=self.tenant_b,
            markers=self.markers_against_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.markers_against_b)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload['items']))
        self.assertFalse(any(item['id'] == self.reading_a
                            for item in payload['items']))

        # Authorization header never substitutes for a Cookie.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session',
            extra_headers=['Authorization: Bearer ' + self.token_b]))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), before)

    def test_duplicate_session_cookies_both_orders_fail_closed(self):
        before = self.db_snapshot()
        duplicates = (
            ('valid_a_valid_b',
             f'{self.cookie_a}; {self.cookie_b}'),
            ('valid_b_valid_a',
             f'{self.cookie_b}; {self.cookie_a}'),
            ('valid_a_invalid',
             f'{self.cookie_a}; atlasiq_pilot_session=short'),
            ('invalid_valid_a',
             f'atlasiq_pilot_session=short; {self.cookie_a}'),
            ('valid_b_invalid',
             f'{self.cookie_b}; atlasiq_pilot_session=short'),
            ('invalid_valid_b',
             f'atlasiq_pilot_session=short; {self.cookie_b}'),
            ('valid_a_twice', f'{self.cookie_a}; {self.cookie_a}'),
            ('empty_then_a',
             f'atlasiq_pilot_session=; {self.cookie_a}'),
            ('a_then_empty',
             f'{self.cookie_a}; atlasiq_pilot_session='),
        )
        for label, cookie in duplicates:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')
        for label, cookie in duplicates[:4]:
            with self.subTest(case='detail_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings/' + self.reading_a,
                    cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # Distinct cookie names: shared session cookie never overrides pilot.
        for label, cookie in (
                ('pilot_first_shared_second',
                 f'{self.cookie_a}; atlasiq_session={self.token_b}'),
                ('shared_first_pilot_second',
                 f'atlasiq_session={self.token_b}; {self.cookie_a}')):
            with self.subTest(case=label):
                self.assert_own_principal(
                    cookie, email=EMAIL_A, tenant_id=self.tenant_a,
                    markers=self.markers_against_a)

        # Duplicate Cookie header lines: stdlib HTTPMessage.get returns the
        # first line only; later lines are ignored (residual), never trusted.
        line_cases = (
            ('first_a_second_b', [self.cookie_a, self.cookie_b],
             EMAIL_A, self.tenant_a, self.markers_against_a),
            ('first_b_second_a', [self.cookie_b, self.cookie_a],
             EMAIL_B, self.tenant_b, self.markers_against_b),
            ('first_a_second_invalid',
             [self.cookie_a, 'atlasiq_pilot_session=short'],
             EMAIL_A, self.tenant_a, self.markers_against_a),
        )
        for label, lines, email, tenant_id, markers in line_cases:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session',
                    extra_headers=[f'Cookie: {line}' for line in lines]))
                payload = self.assert_json_success(
                    raw, log_text, status=200, markers=markers)
                self.assertEqual(payload['principal']['email'], email)
                self.assertEqual(payload['principal']['tenant_id'], tenant_id)
        forbidden = (
            ('first_invalid_second_a',
             ['atlasiq_pilot_session=short', self.cookie_a],
             self.markers_against_a),
            ('first_invalid_second_b',
             ['atlasiq_pilot_session=short', self.cookie_b],
             self.markers_against_b),
            ('first_malformed_second_b',
             ['atlasiq_pilot_session="broken', self.cookie_b],
             self.markers_against_b),
            ('first_quoted_second_a',
             ['atlasiq_pilot_session="' + self.token_a + '"',
              self.cookie_a],
             self.markers_against_a),
        )
        for label, lines, markers in forbidden:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session',
                    extra_headers=[f'Cookie: {line}' for line in lines]))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.',
                    markers=markers)
        self.assertEqual(self.db_snapshot(), before)

    def test_smuggled_attributes_whitespace_quoted_and_auth_confusion(self):
        before = self.db_snapshot()
        own_a_variants = (
            ('attrs_with_equals',
             f'{self.cookie_a}; Path=/; Domain=evil.example; '
             'Secure=true; SameSite=None'),
            ('pilot_then_shared_b',
             f'{self.cookie_a}; atlasiq_session={self.token_b}'),
            ('shared_b_then_pilot',
             f'atlasiq_session={self.token_b}; {self.cookie_a}'),
            ('whitespace_around_value',
             f'atlasiq_pilot_session=  {self.token_a}  '),
            ('spaces_around_name',
             f' atlasiq_pilot_session = {self.token_a} '),
            ('empty_segments', f'{self.cookie_a};;'),
        )
        for label, cookie in own_a_variants:
            with self.subTest(case=label):
                self.assert_own_principal(
                    cookie, email=EMAIL_A, tenant_id=self.tenant_a,
                    markers=self.markers_against_a)
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings', cookie=cookie))
                payload = self.assert_json_success(
                    raw, log_text, status=200,
                    markers=self.markers_against_a)
                self.assertTrue(payload['items'])
                self.assertTrue(all(item['site_id'] == SITE_A
                                    for item in payload['items']))
                self.assertFalse(any(item['id'] == self.reading_b
                                    for item in payload['items']))

        rejected = (
            ('quoted_a', f'atlasiq_pilot_session="{self.token_a}"'),
            ('quoted_b_with_attr',
             f'atlasiq_pilot_session="{self.token_b}"; Path=/'),
            ('flag_attrs',
             f'{self.cookie_a}; HttpOnly; Secure'),
            ('dup_with_attr',
             f'{self.cookie_a}; Path=/; {self.cookie_b}'),
            ('foreign_tenant_id',
             f'atlasiq_pilot_session={self.tenant_b}'),
            ('foreign_email', f'atlasiq_pilot_session={EMAIL_B}'),
            ('foreign_site', f'atlasiq_pilot_session={SITE_B}'),
        )
        for label, cookie in rejected:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # Token B with smuggled attributes still resolves only tenant B.
        for label, cookie in (
                ('b_path_attr',
                 f'{self.cookie_b}; Path=/api/pilot/readings'),
                ('b_domain_attr',
                 f'{self.cookie_b}; Domain=127.0.0.1')):
            with self.subTest(case=label):
                self.assert_own_principal(
                    cookie, email=EMAIL_B, tenant_id=self.tenant_b,
                    markers=self.markers_against_b)
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings', cookie=cookie))
                payload = self.assert_json_success(
                    raw, log_text, status=200,
                    markers=self.markers_against_b)
                self.assertTrue(payload['items'])
                self.assertTrue(all(item['site_id'] == SITE_B
                                    for item in payload['items']))
                self.assertFalse(any(item['id'] == self.reading_a
                                    for item in payload['items']))

        # Authorization spoof never overrides a valid own cookie or rescues
        # malformed/duplicate cookies.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            extra_headers=['Authorization: Bearer ' + self.token_b]))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.markers_against_a)
        self.assertEqual(payload['principal']['email'], EMAIL_A)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session',
            cookie=f'{self.cookie_a}; {self.cookie_b}',
            extra_headers=['Authorization: Bearer ' + self.token_a]))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), before)

    def test_foreign_tenant_cookie_is_fixed_404_and_only_audit_rows_change(self):
        before = self.db_snapshot()
        cases = (
            ('b_reads_a_detail', self.cookie_b,
             '/api/pilot/readings/' + self.reading_a,
             self.markers_against_b, self.tenant_b),
            ('a_reads_b_detail', self.cookie_a,
             '/api/pilot/readings/' + self.reading_b,
             self.markers_against_a, self.tenant_a),
        )
        for label, cookie, path, markers, _tenant in cases:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', path, cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=404, error='Reading not found',
                    markers=markers)

        # Own-tenant lists still contain only their own rows.
        for cookie, expected_site, foreign_id, markers in (
                (self.cookie_a, SITE_A, self.reading_b,
                 self.markers_against_a),
                (self.cookie_b, SITE_B, self.reading_a,
                 self.markers_against_b)):
            raw, log_text = self.exchange_raw(self.build_request(
                'GET', '/api/pilot/readings', cookie=cookie))
            payload = self.assert_json_success(
                raw, log_text, status=200, markers=markers)
            self.assertTrue(payload['items'])
            self.assertTrue(all(item['site_id'] == expected_site
                                for item in payload['items']))
            self.assertFalse(any(item['id'] == foreign_id
                                for item in payload['items']))

        # Invalid/foreign-looking cookie values stay fixed 401 with no audit.
        for cookie in (
                'atlasiq_pilot_session=' + self.tenant_a,
                'atlasiq_pilot_session=' + self.token_b + 'x',
                'atlasiq_session=' + self.token_b):
            with self.subTest(cookie=cookie[:24]):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/session', cookie=cookie))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        after = self.db_snapshot()
        new_audit = after['auth_audit'][len(before['auth_audit']):]
        self.assertEqual(len(new_audit), 2)
        self.assertEqual(
            [(row[2], row[4]) for row in new_audit],
            [('tenant_access_denied', self.tenant_b),
             ('tenant_access_denied', self.tenant_a)])
        for key in ('readings', 'pilot_audit', 'usage_events',
                    'usage_counters', 'sessions', 'users'):
            self.assertEqual(after[key], before[key], key)

    def test_rejected_writes_and_logout_cleared_cookie_reuse(self):
        before = self.db_snapshot()
        body = self.reading_body(SITE_A, 186600)
        duplicate_cookie = f'{self.cookie_a}; {self.cookie_b}'
        rejected = (
            ('duplicate_cookie_valid_origin',
             duplicate_cookie, True, self.base, 401,
             'Sign in with a pilot account to continue.'),
            ('quoted_cookie_valid_origin',
             'atlasiq_pilot_session="' + self.token_a + '"', True,
             self.base, 401,
             'Sign in with a pilot account to continue.'),
            ('valid_cookie_evil_origin',
             self.cookie_a, True, 'https://evil.example', 403,
             'Same-origin authorization required. Reload the page.'),
            ('valid_cookie_missing_csrf',
             self.cookie_a, None, self.base, 403,
             'Same-origin authorization required. Reload the page.'),
            ('valid_cookie_wrong_csrf',
             self.cookie_a, 'synthetic-a627-wrong-csrf', self.base, 403,
             'Same-origin authorization required. Reload the page.'),
        )
        for label, cookie, csrf, origin, status, error in rejected:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/readings', cookie=cookie, body=body,
                    csrf=csrf, origin=origin))
                self.assert_fixed_error(
                    raw, log_text, status=status, error=error)
        self.assertEqual(self.db_snapshot(), before)

        # Valid own cookie + Origin/CSRF works and mutates only own tenant.
        a_rows_before = self.tenant_readings(self.tenant_a)
        b_rows_before = self.tenant_readings(self.tenant_b)
        audit_a_before = self.audit_count_for_tenant(self.tenant_a)
        audit_b_before = self.audit_count_for_tenant(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 186601), csrf=True))
        post_payload = self.assert_json_success(
            raw, log_text, status=201, markers=self.markers_against_a)
        self.assertEqual(post_payload['reading']['site_id'], SITE_A)
        self.assertNotEqual(post_payload['reading']['id'], self.reading_b)
        self.assertEqual(len(self.tenant_readings(self.tenant_a)),
                         len(a_rows_before) + 1)
        self.assertEqual(self.tenant_readings(self.tenant_b), b_rows_before)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_a),
                         audit_a_before + 1)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_b),
                         audit_b_before)

        # Disposable session logout clears cookie and revokes that session;
        # reuse of the cleared/old cookie is fixed 401 with no extra mutation.
        disposable_token, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        self.assertRegex(disposable_token, TOKEN_RE)
        self.assertNotIn(disposable_token, (self.token_a, self.token_b))
        disposable_cookie = 'atlasiq_pilot_session=' + disposable_token
        before_logout = self.db_snapshot()
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/logout', cookie=disposable_cookie,
            csrf=True))
        logout_payload = self.assert_json_success(
            raw, log_text, status=200,
            markers=self.all_creds + (disposable_token,))
        self.assertEqual(logout_payload['status'], 'signed_out')
        _, headers, _ = self.parse_response(raw, log_text)
        set_cookie = headers.get('set-cookie')
        self.assertEqual(len(set_cookie or []), 1)
        self.assertIn('atlasiq_pilot_session=;', set_cookie[0])
        self.assertIn('Max-Age=0', set_cookie[0])
        self.assertIn('HttpOnly', set_cookie[0])
        self.assertIn('SameSite=Strict', set_cookie[0])
        self.assertNotIn(disposable_token, set_cookie[0])

        for cookie in (disposable_cookie, 'atlasiq_pilot_session='):
            raw, log_text = self.exchange_raw(self.build_request(
                'GET', '/api/pilot/session', cookie=cookie))
            self.assert_fixed_error(
                raw, log_text, status=401,
                error='Sign in with a pilot account to continue.',
                markers=self.all_creds + (disposable_token,))

        after_logout = self.db_snapshot()
        new_audit = after_logout['auth_audit'][len(before_logout['auth_audit']):]
        self.assertEqual(len(new_audit), 1)
        self.assertEqual((new_audit[0][2], new_audit[0][4]),
                         ('session_revoked', self.tenant_a))
        for key in ('readings', 'pilot_audit', 'usage_events',
                    'usage_counters', 'users'):
            self.assertEqual(after_logout[key], before_logout[key], key)
        changed_sessions = [
            (before_row, after_row)
            for before_row, after_row in zip(
                before_logout['sessions'], after_logout['sessions'])
            if before_row != after_row]
        self.assertEqual(len(changed_sessions), 1)


if __name__ == '__main__':
    unittest.main()

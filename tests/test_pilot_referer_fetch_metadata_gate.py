"""A626 pilot Referer / Sec-Fetch-* fetch-metadata honesty gate.

Synthetic temp private SQLite and raw local loopback sockets only; no real
accounts, customers, secrets, provider/LLM calls, deployment, package installs
or live network. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only):
- ``mining_server.py`` never reads incoming ``Referer``/``Referrer`` or
  ``Sec-Fetch-Site``/``Mode``/``Dest``/``User`` headers. The only matching
  occurrence is the outgoing response header ``Referrer-Policy: no-referrer``
  in ``security_headers``.
- Reads rely on Host validation + the HttpOnly pilot session cookie; writes
  (POST/DELETE) enforce Host + exact ``Origin`` allowlist + exact
  ``X-AtlasIQ-Token`` CSRF comparison. Fetch-metadata headers are ignored: not
  required, not consulted, and not rejected based on value.
- Existing gates audited: ``test_pilot_csrf_origin_gate.py`` proves Origin/CSRF
  enforcement and that a spoofed Referer cannot rescue a bad Origin;
  ``test_pilot_http_security_headers_gate.py`` covers response security headers
  including ``Referrer-Policy: no-referrer``; header gates for Host,
  X-Forwarded-*, Authorization and TE/Trailer cover other request headers.
  No existing gate covers Sec-Fetch-* / duplicate Referer/Sec-Fetch values
  across pilot read/write/login/export routes.
- No production/backend edit is needed: no bypass was reproduced. Honest
  residuals are documented below instead of inventing header enforcement.

Coverage: absent/spoofed/malformed/cross-site/same-origin/none/navigate/
no-cors/duplicated Referer, Referrer and Sec-Fetch-* values on unauth and
authenticated pilot routes (readings list/detail/create, sites, audit, export,
session, login, logout, DELETE disposable site).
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
EMAIL_A = 'synthetic.a626.alpha@example.invalid'
EMAIL_B = 'synthetic.a626.bravo@example.invalid'
PASSWORD_A = 'synthetic-a626-alpha-password-1'
PASSWORD_B = 'synthetic-a626-bravo-password-2'
SITE_A = 'synthetic-a626-alpha-site'
SITE_B = 'synthetic-a626-bravo-site'
SITE_DISPOSABLE = 'synthetic-a626-disposable-site'
REFERER_SECRET = 'SYNTHETIC-A626-REFERER-SECRET'
FETCH_SECRET = 'SYNTHETIC-A626-FETCH-SECRET'
SECRET_PATH = '/synthetic/a626/private-referer.sqlite3'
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


class PilotRefererFetchMetadataGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a626-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A626 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A626 Bravo')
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
            REFERER_SECRET, FETCH_SECRET, SECRET_PATH, SQL_MARKER,
            *STACK_MARKERS)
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

    def reading_ids(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return {row[0] for row in conn.execute(
                'SELECT id FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchall()}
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

    def metadata_headers(self, *, site='same-origin', mode='navigate',
                         dest='document', user='?1', referer=None):
        if referer is None:
            referer = self.base + '/pilot'
        return [
            f'Referer: {referer}',
            f'Sec-Fetch-Site: {site}',
            f'Sec-Fetch-Mode: {mode}',
            f'Sec-Fetch-Dest: {dest}',
            f'Sec-Fetch-User: {user}',
        ]

    def build_request(self, method, target, *, cookie=None, body=None,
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
        if cookie is not None:
            lines.append(f'Cookie: {cookie}')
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

    def test_spoofed_absent_referer_sec_fetch_never_changes_auth_or_reads(self):
        before = self.db_snapshot()
        good = self.metadata_headers()
        cross = self.metadata_headers(
            site='cross-site', mode='no-cors', dest='image', user='?0',
            referer='https://evil.example/' + SITE_B + '?k=' + REFERER_SECRET)
        none_nav = self.metadata_headers(
            site='none', mode='navigate', dest='document', user='?1',
            referer='')
        malformed = [
            'Referer: not a url',
            'Referer: ' + SECRET_PATH,
            'Referrer: ' + self.base + '/pilot?spoof=' + REFERER_SECRET,
            'Sec-Fetch-Site: same_origin',
            'Sec-Fetch-Mode: no cors',
            'Sec-Fetch-Dest: ' + FETCH_SECRET,
            'Sec-Fetch-User: ?1 ' + FETCH_SECRET,
        ]
        variants = (
            ('good_same_origin', good),
            ('cross_site_nocors', cross),
            ('none_navigate', none_nav),
            ('malformed', malformed),
            ('absent', []),
        )
        # Unauthenticated reads: fixed 401 secret-free, no state or tenant.
        for label, headers in variants:
            for path in (
                    '/api/pilot/readings',
                    '/api/pilot/session',
                    '/api/pilot/export.csv',
                    '/api/pilot/readings/' + self.reading_a):
                with self.subTest(case=label, route=path):
                    raw, log_text = self.exchange_raw(self.build_request(
                        'GET', path, extra_headers=headers))
                    self.assert_fixed_error(
                        raw, log_text, status=401,
                        error='Sign in with a pilot account to continue.')

        # Invalid/malformed cookies: fetch metadata never rescues auth.
        invalid_cookies = (
            ('short_token', 'atlasiq_pilot_session=short'),
            ('duplicate_cookie',
             f'atlasiq_pilot_session={self.token_a}; '
             f'atlasiq_pilot_session={self.token_b}'),
            ('shared_cookie', 'atlasiq_session=' + 'q' * 43),
        )
        for label, cookie in invalid_cookies:
            with self.subTest(cookie=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings', cookie=cookie,
                    extra_headers=good + cross))
                self.assert_fixed_error(
                    raw, log_text, status=401,
                    error='Sign in with a pilot account to continue.')

        # Authenticated read-only GETs with spoofed metadata stay own-tenant
        # and leave the DB unchanged (including no pilot audit/usage writes).
        for label, headers in variants:
            for path in (
                    '/api/pilot/session',
                    '/api/pilot/readings',
                    '/api/pilot/readings/' + self.reading_a,
                    '/api/pilot/sites',
                    '/api/pilot/audit'):
                with self.subTest(case='auth_a_' + label, route=path):
                    raw, log_text = self.exchange_raw(self.build_request(
                        'GET', path, cookie=self.cookie_a,
                        extra_headers=headers))
                    payload = self.assert_json_success(
                        raw, log_text, status=200,
                        markers=self.leak_from_a)
                    if path == '/api/pilot/session':
                        self.assertEqual(payload['principal']['email'],
                                         EMAIL_A)
                        self.assertEqual(payload['principal']['tenant_id'],
                                         self.tenant_a)
                    elif path == '/api/pilot/readings':
                        self.assertTrue(payload['items'])
                        self.assertTrue(all(item['site_id'] == SITE_A
                                            for item in payload['items']))
                    elif path == '/api/pilot/readings/' + self.reading_a:
                        self.assertEqual(payload['id'], self.reading_a)
                        self.assertEqual(payload['site_id'], SITE_A)

        # Symmetric: B cookie with A-looking / cross-site metadata stays B.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=self.cookie_b,
            extra_headers=good + cross))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(payload['principal']['email'], EMAIL_B)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b,
            extra_headers=good))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload['items']))
        self.assertFalse(any(item['id'] == self.reading_a
                            for item in payload['items']))

        # Unknown route resolves to fixed 404 JSON, not metadata-dependent.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/not-a-real-route', cookie=self.cookie_a,
            extra_headers=cross))
        self.assert_fixed_error(
            raw, log_text, status=404, error='Not found')
        self.assertEqual(self.db_snapshot(), before)

    def test_csrf_and_origin_enforcement_unaffected_by_referer_sec_fetch(self):
        before = self.db_snapshot()
        good = self.metadata_headers()
        body = self.reading_body(SITE_A, 186100)
        missing_origin_meta = (
            ['Referer: ' + self.base + '/pilot?spoof=1']
            + self.metadata_headers(
                site='same-origin', mode='navigate', dest='document',
                user='?1'))
        evil_origin_meta = self.metadata_headers(
            site='same-origin', mode='navigate', dest='document', user='?1',
            referer=self.base + '/pilot?spoof=2') + [
                'Referrer: ' + self.base + '/pilot',
                'Sec-Fetch-Site: same-origin',
            ]

        # Missing Origin + convincing same-origin Referer/Sec-Fetch: rejected.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a, body=body,
            csrf=True, origin=None, extra_headers=missing_origin_meta))
        self.assert_fixed_error(
            raw, log_text, status=403,
            error='Same-origin authorization required. Reload the page.')

        # Evil Origin + same-origin Referer/Sec-Fetch: rejected.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a, body=body,
            csrf=True, origin='https://evil.example', extra_headers=evil_origin_meta))
        self.assert_fixed_error(
            raw, log_text, status=403,
            error='Same-origin authorization required. Reload the page.')

        # Valid Origin + missing/wrong CSRF + good metadata: rejected.
        for label, csrf in (('missing', None),
                            ('wrong', 'synthetic-a626-wrong-csrf')):
            with self.subTest(case='csrf_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/readings', cookie=self.cookie_a,
                    body=body, csrf=csrf, extra_headers=good))
                self.assert_fixed_error(
                    raw, log_text, status=403,
                    error='Same-origin authorization required. Reload the page.')

        # Login write with valid body/CSRF but missing/evil Origin: rejected,
        # no session created even with same-origin fetch metadata.
        for label, origin in (('missing', None),
                              ('evil', 'https://evil.example')):
            with self.subTest(case='login_origin_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/login',
                    body={'email': EMAIL_B, 'password': PASSWORD_B},
                    csrf=True, origin=origin, extra_headers=good))
                self.assert_fixed_error(
                    raw, log_text, status=403,
                    error='Same-origin authorization required. Reload the page.')

        # DELETE write: invalid Origin or missing CSRF with good metadata is
        # rejected fixed 403; tenant A readings remain intact.
        for label, csrf, origin in (
                ('evil_origin', True, 'https://evil.example'),
                ('missing_csrf', None, self.base)):
            with self.subTest(case='delete_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
                    cookie=self.cookie_a, body={'confirm': SITE_A},
                    csrf=csrf, origin=origin, extra_headers=good))
                self.assert_fixed_error(
                    raw, log_text, status=403,
                    error='Same-origin authorization required. Reload the page.')

        # Unauthenticated POST write with valid Origin/CSRF + good metadata is
        # still 401 fixed and mutates nothing.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', body=body, csrf=True,
            extra_headers=good))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), before)

    def test_valid_same_origin_writes_ignore_spoofed_metadata_safely(self):
        cross = self.metadata_headers(
            site='cross-site', mode='no-cors', dest='image', user='?0',
            referer='https://evil.example/' + SITE_B + '?marker=' + REFERER_SECRET)

        # Valid Origin/CSRF/cookie A + cross-site metadata: server ignores
        # fetch metadata and writes own tenant A only (documented residual).
        a_rows_before = self.tenant_readings(self.tenant_a)
        b_rows_before = self.tenant_readings(self.tenant_b)
        audit_a_before = self.audit_count_for_tenant(self.tenant_a)
        audit_b_before = self.audit_count_for_tenant(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 186200), csrf=True,
            extra_headers=cross))
        post_payload = self.assert_json_success(
            raw, log_text, status=201, markers=self.leak_from_a)
        self.assertEqual(post_payload['reading']['site_id'], SITE_A)
        self.assertNotEqual(post_payload['reading']['id'], self.reading_b)
        self.assertEqual(len(self.tenant_readings(self.tenant_a)),
                         len(a_rows_before) + 1)
        self.assertEqual(self.tenant_readings(self.tenant_b), b_rows_before)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_a),
                         audit_a_before + 1)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_b),
                         audit_b_before)

        # Login body B + valid Origin/CSRF + cross-site metadata authenticates
        # B only; returned disposable session remains B-only.
        a_rows_after_post = self.tenant_readings(self.tenant_a)
        b_rows_after_post = self.tenant_readings(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_B, 'password': PASSWORD_B}, csrf=True,
            extra_headers=cross))
        login_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(login_payload['principal']['email'], EMAIL_B)
        self.assertEqual(login_payload['principal']['tenant_id'],
                         self.tenant_b)
        _, headers, _ = self.parse_response(raw, log_text)
        set_cookie = headers.get('set-cookie')
        self.assertEqual(len(set_cookie or []), 1)
        self.assertIn('HttpOnly', set_cookie[0])
        self.assertIn('SameSite=Strict', set_cookie[0])
        new_token = set_cookie[0].split(';', 1)[0].split('=', 1)[1]
        self.assertRegex(new_token, TOKEN_RE)
        self.assertNotIn(new_token, (self.token_a, self.token_b))
        new_cookie = 'atlasiq_pilot_session=' + new_token

        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=new_cookie,
            extra_headers=cross))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(payload['principal']['email'], EMAIL_B)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=new_cookie,
            extra_headers=cross))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload['items']))
        self.assertEqual(self.tenant_readings(self.tenant_a),
                         a_rows_after_post)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         b_rows_after_post)

        # Logout with cross-site metadata clears only the disposable session;
        # the class fixture B session remains valid.
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/logout', cookie=new_cookie, csrf=True,
            extra_headers=cross))
        logout_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(logout_payload['status'], 'signed_out')
        _, headers, _ = self.parse_response(raw, log_text)
        clear_cookie = headers.get('set-cookie')
        self.assertEqual(len(clear_cookie or []), 1)
        self.assertIn('atlasiq_pilot_session=;', clear_cookie[0])
        self.assertIn('Max-Age=0', clear_cookie[0])
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=new_cookie,
            extra_headers=cross))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=self.cookie_b,
            extra_headers=cross))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_b)
        self.assertEqual(payload['principal']['email'], EMAIL_B)

        # DELETE own disposable site with cross-site metadata deletes only
        # that own-tenant site's reading; tenant B untouched.
        disposable_stored = self.service.pilot_store.insert_readings(
            self.tenant_a,
            [{'site_id': SITE_DISPOSABLE, 'measured_at': self.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 175000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        disposable_id = disposable_stored[0]['reading']['id']
        a_rows_before_delete = self.tenant_readings(self.tenant_a)
        b_rows_before_delete = self.tenant_readings(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'DELETE', f'/api/pilot/sites/{SITE_DISPOSABLE}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_DISPOSABLE},
            csrf=True, extra_headers=cross))
        delete_payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertEqual(delete_payload['status'], 'deleted')
        self.assertEqual(delete_payload['site_id'], SITE_DISPOSABLE)
        self.assertEqual(delete_payload['deleted_count'], 1)
        a_ids_after_delete = self.reading_ids(self.tenant_a)
        self.assertNotIn(disposable_id, a_ids_after_delete)
        self.assertIn(self.reading_a, a_ids_after_delete)
        self.assertEqual(len(self.tenant_readings(self.tenant_a)),
                         len(a_rows_before_delete) - 1)
        self.assertEqual(self.tenant_readings(self.tenant_b),
                         b_rows_before_delete)

        # Export GET with cross-site metadata remains A-only CSV. Existing
        # pilot_audit/usage append behaviour belongs to export itself and is
        # not attributed to fetch-metadata headers (read-only GET zero-mutation
        # checks live in the other tests).
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a,
            extra_headers=cross))
        self.assertEqual(log_text, '')
        head, sep, body = raw.partition(b'\r\n\r\n')
        self.assertEqual(sep, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        self.assertEqual(
            int(lines[0].decode('latin1').split()[1]), 200)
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
        self.assertEqual(headers.get('cache-control'), ['no-store'])
        self.assertEqual(headers.get('referrer-policy'), ['no-referrer'])
        self.assertIsNone(headers.get('www-authenticate'))
        self.assert_no_markers(raw, log_text, self.leak_from_a)
        csv_text = body.decode('utf-8')
        self.assertIn(SITE_A, csv_text)
        self.assertNotIn(SITE_B, csv_text)
        self.assertNotIn(self.reading_b, csv_text)

    def test_foreign_tenant_detail_is_fixed_404_under_spoofed_fetch_metadata(self):
        before = self.db_snapshot()
        good = self.metadata_headers()
        cross = self.metadata_headers(
            site='cross-site', mode='no-cors', dest='image', user='?0',
            referer='https://evil.example/' + SITE_A + '?k=' + REFERER_SECRET)
        malformed = [
            'Referer: ' + SECRET_PATH,
            'Sec-Fetch-Site: same_origin',
            'Sec-Fetch-Mode: ' + FETCH_SECRET,
            'Sec-Fetch-Dest: document ' + FETCH_SECRET,
        ]
        # Tenant A authenticated attempts against tenant B reading id stay
        # fixed 404 with no B data for good/cross/malformed/absent metadata.
        for label, headers in (
                ('good', good), ('cross', cross),
                ('malformed', malformed), ('absent', [])):
            with self.subTest(case='a_foreign_' + label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings/' + self.reading_b,
                    cookie=self.cookie_a, extra_headers=headers))
                self.assert_fixed_error(
                    raw, log_text, status=404,
                    error='Reading not found', markers=self.all_creds)

        # Raw duplicate Referer/Sec-Fetch headers on foreign detail: same 404.
        duplicate_headers = [
            'Referer: ' + self.base + '/pilot',
            'Referer: https://evil.example/' + SITE_A + '?k=' + REFERER_SECRET,
            'Sec-Fetch-Site: same-origin',
            'Sec-Fetch-Site: cross-site',
            'Sec-Fetch-Mode: navigate',
            'Sec-Fetch-Dest: document',
            'Sec-Fetch-User: ?1',
        ]
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings/' + self.reading_b,
            cookie=self.cookie_a, extra_headers=duplicate_headers))
        self.assert_fixed_error(
            raw, log_text, status=404, error='Reading not found',
            markers=self.all_creds)

        # Symmetric B authenticated attempt against A reading id: fixed 404.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings/' + self.reading_a,
            cookie=self.cookie_b, extra_headers=good + cross))
        self.assert_fixed_error(
            raw, log_text, status=404, error='Reading not found',
            markers=self.all_creds)

        # Only the expected auth_audit tenant_access_denied rows are appended;
        # readings/pilot audit/usage/sessions/users are untouched.
        after = self.db_snapshot()
        a_attempts, b_attempts = 5, 1
        expected_new = a_attempts + b_attempts
        self.assertEqual(len(after['auth_audit']),
                         len(before['auth_audit']) + expected_new)
        new_audit = after['auth_audit'][len(before['auth_audit']):]
        self.assertEqual(
            [(row[2], row[4]) for row in new_audit],
            [('tenant_access_denied', self.tenant_a)] * a_attempts
            + [('tenant_access_denied', self.tenant_b)] * b_attempts)
        for key in ('readings', 'pilot_audit', 'usage_events',
                    'usage_counters', 'sessions', 'users'):
            self.assertEqual(after[key], before[key], key)

    def test_malformed_and_duplicated_referer_sec_fetch_headers_ignored(self):
        before = self.db_snapshot()
        hostile = [
            'Referer: ' + SECRET_PATH + '?marker=' + REFERER_SECRET,
            'Referer: https://evil.example/' + SITE_B
            + '?token=' + self.token_b + '&password=' + PASSWORD_B,
            'Referer: not a url ' + REFERER_SECRET,
            'Referrer: ' + self.base + '/pilot?duplicate=' + REFERER_SECRET,
            'Sec-Fetch-Site: same-origin ' + FETCH_SECRET,
            'Sec-Fetch-Site: cross-site',
            'Sec-Fetch-Mode: navigate',
            'Sec-Fetch-Mode: no cors ' + FETCH_SECRET,
            'Sec-Fetch-Dest: document',
            'Sec-Fetch-Dest: ' + FETCH_SECRET,
            'Sec-Fetch-User: ?1',
            'Sec-Fetch-User: ' + FETCH_SECRET,
        ]

        # Duplicate/malformed headers on unauthenticated read: fixed 401,
        # zero DB mutation, no credential/secret echo.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', extra_headers=hostile))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')

        # Same hostile headers with valid cookie A: still own tenant A and
        # zero DB mutation (GET session is read-only).
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            extra_headers=hostile))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_from_a)
        self.assertEqual(payload['principal']['email'], EMAIL_A)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(self.db_snapshot(), before)

        # Raw POST with evil Origin/CSRF mismatch + duplicated good metadata:
        # rejected fixed 403 with zero DB mutation.
        duplicated_good = [
            'Referer: ' + self.base + '/pilot',
            'Referer: ' + self.base + '/pilot?dup=1',
            'Sec-Fetch-Site: same-origin',
            'Sec-Fetch-Site: same-origin',
            'Sec-Fetch-Mode: navigate',
            'Sec-Fetch-Dest: document',
            'Sec-Fetch-User: ?1',
        ]
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 186300), csrf=True,
            origin='https://evil.example/' + FETCH_SECRET,
            extra_headers=duplicated_good))
        self.assert_fixed_error(
            raw, log_text, status=403,
            error='Same-origin authorization required. Reload the page.')
        self.assertEqual(self.db_snapshot(), before)

        # Raw POST with valid Origin/CSRF/cookie A + duplicated hostile
        # metadata still creates own-tenant A row only, no B mutation/echo.
        a_rows_before = self.tenant_readings(self.tenant_a)
        b_rows_before = self.tenant_readings(self.tenant_b)
        audit_a_before = self.audit_count_for_tenant(self.tenant_a)
        audit_b_before = self.audit_count_for_tenant(self.tenant_b)
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 186301), csrf=True,
            extra_headers=hostile))
        post_payload = self.assert_json_success(
            raw, log_text, status=201, markers=self.leak_from_a)
        self.assertEqual(post_payload['reading']['site_id'], SITE_A)
        self.assertNotEqual(post_payload['reading']['id'], self.reading_b)
        self.assertEqual(len(self.tenant_readings(self.tenant_a)),
                         len(a_rows_before) + 1)
        self.assertEqual(self.tenant_readings(self.tenant_b), b_rows_before)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_a),
                         audit_a_before + 1)
        self.assertEqual(self.audit_count_for_tenant(self.tenant_b),
                         audit_b_before)


if __name__ == '__main__':
    unittest.main()

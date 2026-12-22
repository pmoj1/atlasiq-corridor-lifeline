"""A610: pilot Host-header / absolute-form request-target honesty gate.

Read-only audit of ``mining_server.Handler.valid_host`` and request-target
routing (``urlsplit(self.path).path``). This gate proves actual behaviour with
raw synthetic loopback sockets against the pilot HTTP server:

* missing Host on HTTP/1.1 pilot read/mutating routes;
* duplicate Host headers;
* Host with unexpected port / foreign hostname / whitespace, control-ish or
  credential-like material;
* absolute-form request-target (full URL), including mismatch with Host.

It asserts observed status/body, proves auth/tenant resolution comes from the
session cookie (not Host/authority), no cross-tenant data/secret/stack leaks
in bodies/headers/structured logs, and zero unintended DB/audit mutation for
rejected requests. Duplicate-Host acceptance of a valid first value and
absolute-form authority handling are documented honestly in DONE as
residuals; no backend edits here. Synthetic temp SSD SQLite + loopback only;
no real users, customers, secrets, provider/LLM calls, deployment, package
installs or live network. **NOT YET READY FOR PILOTS** retained.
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
EMAIL_A = 'synthetic.a610.alpha@example.invalid'
EMAIL_B = 'synthetic.a610.bravo@example.invalid'
PASSWORD_A = 'synthetic-a610-alpha-password-1'
PASSWORD_B = 'synthetic-a610-bravo-password-2'
SITE_A = 'synthetic-a610-alpha-site'
SITE_B = 'synthetic-a610-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A610-SECRET-MARKER'
HOST_SECRET = 'SYNTHETIC-A610-HOSTSECRET'
SECRET_PATH = '/synthetic/a610/private-host.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')
MISSING = object()


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotHostHeaderGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a610-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A610 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A610 Bravo')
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
        common = (SECRET_MARKER, HOST_SECRET, SECRET_PATH, SQL_MARKER,
                  PASSWORD_A, PASSWORD_B, *STACK_MARKERS)
        cls.leak_a = common + (EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b)
        cls.leak_b = common + (EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a)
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

    def readings_count(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def audit_count(self):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_audit').fetchone()[0]
        finally:
            conn.close()

    def latest_audit_tenant(self):
        conn = sqlite3.connect(self.pilot_db)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT tenant_id, action FROM pilot_audit '
                'ORDER BY id DESC LIMIT 1').fetchone()
            return row['tenant_id'] if row is not None else None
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

    def build_request(self, method, target, *, host_headers=MISSING,
                      cookie=None, body=None, csrf=False,
                      version='HTTP/1.1', extra_headers=()):
        if host_headers is MISSING:
            host_headers = [self.valid_host]
        lines = [f'{method} {target} {version}']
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

    def assert_no_markers(self, raw, log_text, markers, header_text=''):
        raw_text = raw.decode('utf-8', errors='replace')
        for marker in markers:
            self.assertNotIn(marker, raw_text, marker)
            self.assertNotIn(marker, header_text, marker)
            self.assertNotIn(marker, log_text, marker)

    def assert_fixed_error(self, raw, log_text, *, status, error,
                           markers=None):
        markers = self.leak_a if markers is None else markers
        parsed_status, headers, body = self.parse_response(raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertIsNone(headers.get('set-cookie'))
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['x-request-id'][0])
        self.assert_no_markers(raw, log_text, markers,
                               '\n'.join(headers.get('x-request-id', [])))
        self.assertEqual(len(log_text.strip().splitlines()), 1, log_text)
        return payload

    def assert_json_success(self, raw, log_text, *, status, markers=None):
        markers = self.leak_a if markers is None else markers
        parsed_status, headers, body = self.parse_response(raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertEqual(log_text, '')
        self.assert_no_markers(raw, log_text, markers)
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        return payload

    def test_missing_host_http11_read_and_mutations_fail_closed(self):
        before = self.db_snapshot()
        body = self.reading_body(SITE_A, 180111)
        cases = (
            ('read_auth', 'GET', '/api/pilot/readings', self.cookie_a, None,
             False, 403, 'Host not allowed'),
            ('session_auth', 'GET', '/api/pilot/session', self.cookie_a, None,
             False, 403, 'Host not allowed'),
            ('read_unauth', 'GET', '/api/pilot/readings', None, None,
             False, 403, 'Host not allowed'),
            ('post_reading', 'POST', '/api/pilot/readings', self.cookie_a,
             body, True, 403, 'Host not allowed'),
            ('post_login', 'POST', '/api/pilot/login', None,
             {'email': EMAIL_A, 'password': PASSWORD_A}, True,
             403, 'Host not allowed'),
            ('delete_site_readings', 'DELETE',
             f'/api/pilot/sites/{SITE_A}/readings', self.cookie_a, {}, True,
             403, 'Same-origin authorization required. Reload the page.'),
            ('delete_unauth', 'DELETE',
             f'/api/pilot/sites/{SITE_A}/readings', None, {}, True,
             403, 'Same-origin authorization required. Reload the page.'),
        )
        for label, method, path, cookie, req_body, csrf, expected, message in cases:
            with self.subTest(case=label):
                payload = self.build_request(
                    method, path, host_headers=[], cookie=cookie,
                    body=req_body, csrf=csrf)
                raw, log_text = self.exchange_raw(payload)
                self.assert_fixed_error(
                    raw, log_text, status=expected, error=message)
                self.assertEqual(self.db_snapshot(), before)

    def test_duplicate_host_headers_actual_first_value_behaviour(self):
        before = self.db_snapshot()
        evil = 'Host: evil.example'
        # First Host invalid, second valid: parser get() sees first -> 403.
        for label, method, path, cookie, body, csrf in (
                ('dup_evil_valid_get', 'GET', '/api/pilot/session',
                 self.cookie_a, None, False),
                ('dup_evil_valid_read', 'GET', '/api/pilot/readings',
                 self.cookie_a, None, False),
                ('dup_evil_valid_post', 'POST', '/api/pilot/readings',
                 self.cookie_a, self.reading_body(SITE_A, 180222), True),
        ):
            with self.subTest(case=label):
                payload = self.build_request(
                    method, path, host_headers=[evil, self.valid_host],
                    cookie=cookie, body=body, csrf=csrf)
                raw, log_text = self.exchange_raw(payload)
                self.assert_fixed_error(
                    raw, log_text, status=403, error='Host not allowed')
                self.assertNotIn(b'evil.example', raw)
                self.assertNotIn('evil.example', log_text)
                self.assertEqual(self.db_snapshot(), before)

        # First Host valid, second foreign: actual parser returns first valid,
        # so GET succeeds as own tenant; no foreign host echoed/leaked.
        payload = self.build_request(
            'GET', '/api/pilot/session',
            host_headers=[self.valid_host, evil], cookie=self.cookie_a)
        raw, log_text = self.exchange_raw(payload)
        session_payload = self.assert_json_success(
            raw, log_text, status=200)
        self.assertEqual(session_payload['principal']['email'], EMAIL_A)
        self.assertEqual(
            session_payload['principal']['tenant_id'], self.tenant_a)
        self.assertNotIn(b'evil.example', raw)
        self.assertNotIn('evil.example', log_text)

        # Duplicate first-valid POST is accepted by actual server and mutates
        # only own tenant A (+1 reading, +1 audit); B unchanged; no host echo.
        a_before = self.readings_count(self.tenant_a)
        b_before = self.readings_count(self.tenant_b)
        audit_before = self.audit_count()
        payload = self.build_request(
            'POST', '/api/pilot/readings',
            host_headers=[self.valid_host, evil], cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 180333), csrf=True)
        raw, log_text = self.exchange_raw(payload)
        post_payload = self.assert_json_success(
            raw, log_text, status=201)
        self.assertIn('reading', post_payload)
        self.assertEqual(self.readings_count(self.tenant_a), a_before + 1)
        self.assertEqual(self.readings_count(self.tenant_b), b_before)
        self.assertEqual(self.audit_count(), audit_before + 1)
        self.assertEqual(self.latest_audit_tenant(), self.tenant_a)
        self.assertNotIn(b'evil.example', raw)
        self.assertNotIn('evil.example', log_text)

        # Duplicate valid+valid also succeeds as own tenant A, not B.
        payload = self.build_request(
            'GET', '/api/pilot/readings',
            host_headers=[self.valid_host, self.valid_host],
            cookie=self.cookie_a)
        raw, log_text = self.exchange_raw(payload)
        readings = self.assert_json_success(raw, log_text, status=200)
        self.assertTrue(readings['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in readings['items']))

    def test_host_port_hostname_material_never_leaks_or_grants_tenant(self):
        before = self.db_snapshot()
        valid_localhost = f'Host: localhost:{self.port}'
        # Same tenant A cookie under accepted alternate localhost Host -> A only.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', host_headers=[valid_localhost],
            cookie=self.cookie_a))
        payload = self.assert_json_success(raw, log_text, status=200)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in payload['items']))

        # Same B cookie under valid 127 Host -> B only (no A markers).
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b))
        payload = self.assert_json_success(
            raw, log_text, status=200, markers=self.leak_b)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_B
                            for item in payload['items']))
        self.assertTrue(any(item['id'] == self.reading_b
                            for item in payload['items']))

        # Valid Host but no cookie -> 401 fixed, no tenant data from Host.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', '/api/pilot/readings'))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')

        invalid_hosts = (
            ('valid_no_port', 'Host: 127.0.0.1'),
            ('wrong_port', f'Host: 127.0.0.1:{self.port + 1}'),
            ('foreign_hostname', 'Host: evil.example'),
            ('suffix_evil', f'Host: 127.0.0.1:{self.port}.evil.example'),
            ('trailing_colon', f'Host: 127.0.0.1:{self.port}:80'),
            ('space_inside', f'Host: 127.0.0.1 : {self.port}'),
            ('whitespace_secret',
             f'Host:  evil host {HOST_SECRET} {self.port}'),
            ('credential_like',
             f'Host: user:{HOST_SECRET}@127.0.0.1:{self.port}'),
            ('tab_control', f'Host: evil\t{HOST_SECRET}'),
            ('ctrl_char', f'Host: evil\x01{HOST_SECRET}'),
        )
        for label, host_line in invalid_hosts:
            with self.subTest(case=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'GET', '/api/pilot/readings',
                    host_headers=[host_line], cookie=self.cookie_a))
                self.assert_fixed_error(
                    raw, log_text, status=403, error='Host not allowed')
                self.assertNotIn(HOST_SECRET.encode(), raw)
                self.assertNotIn(HOST_SECRET, log_text)
                self.assertEqual(self.db_snapshot(), before)

        # Invalid Host on mutating routes also fails closed with zero DB/audit
        # mutation and no secret echo (POST/DELETE/login).
        mutation_hosts = (
            ('wrong_port', f'Host: 127.0.0.1:{self.port + 1}'),
            ('foreign', 'Host: evil.example'),
            ('credential',
             f'Host: user:{HOST_SECRET}@127.0.0.1:{self.port}'),
            ('control', f'Host: evil\x01{HOST_SECRET}'),
        )
        for label, host_line in mutation_hosts:
            with self.subTest(mutation='post_reading', host=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/readings', host_headers=[host_line],
                    cookie=self.cookie_a,
                    body=self.reading_body(SITE_A, 180444), csrf=True))
                self.assert_fixed_error(
                    raw, log_text, status=403, error='Host not allowed')
                self.assertNotIn(HOST_SECRET.encode(), raw)
                self.assertNotIn(HOST_SECRET, log_text)
                self.assertEqual(self.db_snapshot(), before)

            with self.subTest(mutation='delete_site', host=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
                    host_headers=[host_line], cookie=self.cookie_a, body={},
                    csrf=True))
                self.assert_fixed_error(
                    raw, log_text, status=403,
                    error='Same-origin authorization required. Reload the page.')
                self.assertNotIn(HOST_SECRET.encode(), raw)
                self.assertNotIn(HOST_SECRET, log_text)
                self.assertEqual(self.db_snapshot(), before)

        for label, host_line in (
                ('wrong_port', f'Host: 127.0.0.1:{self.port + 1}'),
                ('foreign', 'Host: evil.example'),
                ('whitespace_secret', f'Host:  {HOST_SECRET} '),
        ):
            with self.subTest(mutation='post_login', host=label):
                raw, log_text = self.exchange_raw(self.build_request(
                    'POST', '/api/pilot/login', host_headers=[host_line],
                    body={'email': EMAIL_A, 'password': PASSWORD_A},
                    csrf=True))
                self.assert_fixed_error(
                    raw, log_text, status=403, error='Host not allowed')
                self.assertNotIn(HOST_SECRET.encode(), raw)
                self.assertNotIn(HOST_SECRET, log_text)
                self.assertEqual(self.db_snapshot(), before)

    def test_absolute_form_request_target_checks_host_and_session_only(self):
        before = self.db_snapshot()
        # Absolute-form valid authority + valid Host -> own tenant A data.
        abs_valid = f'http://127.0.0.1:{self.port}/api/pilot/readings'
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', abs_valid, cookie=self.cookie_a))
        payload = self.assert_json_success(raw, log_text, status=200)
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in payload['items']))

        # Absolute-form foreign authority with valid Host: actual server routes
        # path and ignores authority; auth/tenant still from session cookie A.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', 'http://evil.example/api/pilot/readings',
            cookie=self.cookie_a))
        payload = self.assert_json_success(raw, log_text, status=200)
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            for item in payload['items']))

        # Absolute-form foreign authority with foreign Host -> 403 fixed.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', 'http://evil.example/api/pilot/readings',
            host_headers=['Host: evil.example'], cookie=self.cookie_a))
        self.assert_fixed_error(
            raw, log_text, status=403, error='Host not allowed')
        self.assertEqual(self.db_snapshot(), before)

        # Absolute-form valid authority but missing Host -> 403 Host required,
        # absolute authority is NOT used as Host.
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', f'http://127.0.0.1:{self.port}/api/pilot/session',
            host_headers=[], cookie=self.cookie_a))
        self.assert_fixed_error(
            raw, log_text, status=403, error='Host not allowed')
        self.assertEqual(self.db_snapshot(), before)

        # Absolute-form with credential-like userinfo in authority: session is
        # own A only; secret material never appears in body/headers/logs.
        secret_abs = (f'http://user:{HOST_SECRET}@127.0.0.1:{self.port}'
                      '/api/pilot/session')
        raw, log_text = self.exchange_raw(self.build_request(
            'GET', secret_abs, cookie=self.cookie_a))
        payload = self.assert_json_success(raw, log_text, status=200)
        self.assertEqual(payload['principal']['email'], EMAIL_A)
        self.assertNotIn(HOST_SECRET.encode(), raw)
        self.assertNotIn(HOST_SECRET, log_text)

        # Absolute-form POST with foreign authority + valid Host + cookie A
        # mutates only own tenant A (+1 reading/audit), B unchanged; auth still
        # required (no cookie -> 401 fixed with zero mutation).
        a_before = self.readings_count(self.tenant_a)
        b_before = self.readings_count(self.tenant_b)
        audit_before = self.audit_count()
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', 'http://evil.example/api/pilot/readings',
            cookie=self.cookie_a,
            body=self.reading_body(SITE_A, 180555), csrf=True))
        post_payload = self.assert_json_success(raw, log_text, status=201)
        self.assertIn('reading', post_payload)
        self.assertEqual(self.readings_count(self.tenant_a), a_before + 1)
        self.assertEqual(self.readings_count(self.tenant_b), b_before)
        self.assertEqual(self.audit_count(), audit_before + 1)
        self.assertEqual(self.latest_audit_tenant(), self.tenant_a)

        # No-cookie absolute-form POST fails 401 fixed, zero mutation.
        after_mutation = self.db_snapshot()
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', 'http://evil.example/api/pilot/readings',
            body=self.reading_body(SITE_A, 180666), csrf=True))
        self.assert_fixed_error(
            raw, log_text, status=401,
            error='Sign in with a pilot account to continue.')
        self.assertEqual(self.db_snapshot(), after_mutation)

        # Absolute-form POST with cookie B mutates only own tenant B, not A.
        a_before = self.readings_count(self.tenant_a)
        b_before = self.readings_count(self.tenant_b)
        audit_before = self.audit_count()
        raw, log_text = self.exchange_raw(self.build_request(
            'POST', 'http://127.0.0.1/api/pilot/readings',
            cookie=self.cookie_b,
            body=self.reading_body(SITE_B, 190777), csrf=True))
        self.assert_json_success(
            raw, log_text, status=201, markers=self.leak_b)
        self.assertEqual(self.readings_count(self.tenant_a), a_before)
        self.assertEqual(self.readings_count(self.tenant_b), b_before + 1)
        self.assertEqual(self.audit_count(), audit_before + 1)
        self.assertEqual(self.latest_audit_tenant(), self.tenant_b)


if __name__ == '__main__':
    unittest.main()

"""A141 focused proof: pilot API abuse/rate boundary honesty.

Existing coverage already proves login per-peer/per-account limits and account
lockout generic 429/401 recovery (tests/test_auth_hardening.py:350-395;
tests/test_backend_contract.py:453-495; tests/test_a27_security_p2_hardening.py:
485-530), oversized/malformed payload generic 400/422 shapes with no echo
(tests/test_pilot_http_error_contract.py; test_a14_server_operability.py;
test_security_headers_logging.py), and per-tenant write/row/export/lookup
limits with 429s (tests/test_a27_security_p2_hardening.py:268-445). This file
covers only the unasserted mixed-abuse integration boundaries:
- interleaved malformed/oversized login requests + repeated failed logins
  reach generic 401/lockout/429 with no stack/secret leaks, no sessions and
  intact audit chains; malformed login requests are rejected before the login
  rate limiter (documented limit, not hidden);
- authenticated oversized/malformed writes near the per-tenant write limit
  return stable generic shapes, add no partial readings, keep bounded
  rejection audits and leave other tenants unaffected;
- rapid repeated read requests hit no read-endpoint rate limiter (existing
  policy limit documented honestly), return stable payloads and change no state.

Synthetic local loopback/temp SQLite only; no real data, secrets, deployment,
provider calls or package installs.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import math
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'b' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
EMAIL_A = 'synthetic-a141-a@example.invalid'
EMAIL_B = 'synthetic-a141-b@example.invalid'
MARKER = 'synthetic-secret-marker-14183'


class PilotAbuseBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie_a = ''
        self.cookie_b = ''
        self.tenant_a = self.service.auth.create_tenant('Synthetic Abuse A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Abuse B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie=None,
                content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie_a
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            headers['Content-Type'] = content_type or 'application/json'
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password},
            cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def counts(self):
        pilot_db = self.service.pilot_store._db
        auth_db = self.service.auth._db
        return {
            'readings': pilot_db.execute(
                'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
            'pilot_audit': pilot_db.execute(
                'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
            'sessions': auth_db.execute(
                'SELECT COUNT(*) FROM sessions').fetchone()[0],
            'active_sessions': auth_db.execute(
                'SELECT COUNT(*) FROM sessions WHERE revoked=0').fetchone()[0],
        }

    def assert_generic_error(self, response, allowed_statuses):
        status, payload, headers, raw = response
        self.assertIn(status, allowed_statuses, payload)
        self.assertIsInstance(payload, dict)
        self.assertIn('error', payload)
        self.assertEqual(payload.get('request_id'), headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', headers)
        self.assertRegex(payload['error'], r'^[A-Za-z0-9 ,;:._–\-]+$')
        text = json.dumps(payload)
        for leak in ('Traceback', 'File "', 'sqlite', MARKER, PASSWORD_A,
                     PASSWORD_B, self.cookie_a, self.cookie_b):
            if leak:
                self.assertNotIn(leak, text)
        json.loads(raw.decode('utf-8'),
                   parse_constant=lambda value: (_ for _ in ()).throw(
                       AssertionError(f'non-finite JSON constant {value}')))
        return payload

    def assert_log_records(self, raw_log, expected_count, *, allow_empty=False):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        if allow_empty:
            self.assertEqual(lines, [])
            return []
        self.assertEqual(len(lines), expected_count)
        records = [json.loads(line) for line in lines]
        for record in records:
            self.assertEqual(set(record),
                             {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], r'^[0-9a-f]{32}$')
            self.assertIsInstance(record['status'], int)
            self.assertTrue(record['route'].startswith('/api/pilot/'))
            self.assertTrue(record['error_class'])
        for secret in (MARKER, PASSWORD_A, PASSWORD_B, self.cookie_a,
                       self.cookie_b, 'Traceback', 'File "', 'sqlite'):
            if secret:
                self.assertNotIn(secret, raw_log)
        return records

    def test_repeated_failed_login_and_malformed_oversized_requests_honest(self):
        before = self.counts()
        output = io.StringIO()
        responses = []
        with redirect_stderr(output):
            # Malformed / oversized / non-finite login requests: generic 400,
            # no state mutation, no stack/secret echo.
            malformed = [
                (b'{', 'application/json'),
                (b'{"email":"' + EMAIL_A.encode() + b'","password":NaN}',
                 'application/json'),
                (b'x' * 40000, 'application/json'),
                (json.dumps({'email': EMAIL_A, 'password': PASSWORD_A}).encode(),
                 'text/plain'),
            ]
            for raw, content_type in malformed:
                response = self.request(
                    '/api/pilot/login', raw=raw, content_type=content_type,
                    cookie='')
                payload = self.assert_generic_error(response, {400})
                responses.append(response)
                self.assertNotIn(MARKER, json.dumps(payload))

            # Five wrong attempts lock account A generically; correct password
            # remains indistinguishable generic 401. Continue with unknown
            # accounts to exhaust the 20/min local peer login bucket.
            for _ in range(5):
                response = self.request(
                    '/api/pilot/login',
                    body={'email': EMAIL_A, 'password': 'wrong-password-1'},
                    cookie='')
                payload = self.assert_generic_error(response, {401})
                self.assertEqual(payload['error'], 'Invalid email or password')
                responses.append(response)
            for password in (PASSWORD_A, 'still-wrong-password'):
                payload = self.assert_generic_error(self.request(
                    '/api/pilot/login',
                    body={'email': EMAIL_A, 'password': password}, cookie=''),
                    {401})
                self.assertEqual(payload['error'], 'Invalid email or password')
                self.assertNotIn('locked', json.dumps(payload).lower())
            for index in range(12):
                response = self.request(
                    '/api/pilot/login',
                    body={'email': f'unknown{index}@example.invalid',
                          'password': 'wrong-password-1'}, cookie='')
                payload = self.assert_generic_error(response, {401})
                self.assertEqual(payload['error'], 'Invalid email or password')
                responses.append(response)
            # 5 + 2 + 12 = 19 counted peer login attempts; 20th is allowed 401.
            self.assert_generic_error(self.request(
                '/api/pilot/login',
                body={'email': 'unknown-last@example.invalid',
                      'password': 'wrong-password-1'}, cookie=''), {401})
            # 21st peer login attempt -> generic 429, no Set-Cookie.
            limited = self.request(
                '/api/pilot/login',
                body={'email': EMAIL_B, 'password': PASSWORD_B}, cookie='')
            payload = self.assert_generic_error(limited, {429})
            self.assertEqual(payload['error'],
                             'Too many sign-in attempts; wait one minute')
            # Documented honest limit: malformed login payloads are rejected
            # before the login limiter and return generic 400, not 429.
            malformed_after_limit = self.request(
                '/api/pilot/login', raw=b'{', content_type='application/json',
                cookie='')
            self.assert_generic_error(malformed_after_limit, {400})

        # 4 malformed + 21 counted login failures/attempts + 1 limited + 1 malformed-after.
        self.assert_log_records(output.getvalue(), 26)
        # No sessions created, no pilot data, tenant B account unaffected by A lockout.
        after = self.counts()
        self.assertEqual(after['sessions'], before['sessions'])
        self.assertEqual(after['active_sessions'], 0)
        self.assertEqual(after['readings'], 0)
        self.assertEqual(after['pilot_audit'], 0)
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])
        audit_a = self.service.auth.audit_for_tenant(self.tenant_a)
        self.assertIn('login_locked', [row['event'] for row in audit_a])
        audit_blob = json.dumps(audit_a)
        for secret in (PASSWORD_A, PASSWORD_B, 'correct-horse'):
            self.assertNotIn(secret, audit_blob)
        tenant_b_session_count = self.service.auth._db.execute(
            'SELECT COUNT(*) FROM sessions WHERE user_id=(SELECT id FROM users WHERE email=?)',
            (EMAIL_B,)).fetchone()[0]
        self.assertEqual(tenant_b_session_count, 0)

    def test_oversized_malformed_writes_at_limit_and_rapid_reads_no_corruption(self):
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)
        measured = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.service.pilot_write_limit = 3
        before = self.counts()
        output = io.StringIO()
        created_ids = []
        with redirect_stderr(output):
            for index in range(3):
                response = self.request(
                    '/api/pilot/readings',
                    body={'site_id': f'site-{index}', 'measured_at': measured,
                          'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                          'burn_lph': 4200, 'reserve_l': 50000},
                    cookie=self.cookie_a)
                self.assertEqual(response[0], 201, response[1])
                created_ids.append(response[1]['reading']['id'])
            # 4th valid write in the one-minute tenant bucket -> generic 429.
            limited = self.request(
                '/api/pilot/readings',
                body={'site_id': 'site-over-limit', 'measured_at': measured,
                      'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                      'burn_lph': 4200, 'reserve_l': 50000},
                cookie=self.cookie_a)
            payload = self.assert_generic_error(limited, {429})
            self.assertEqual(payload['error'],
                             'Too many pilot write requests; wait one minute')

            # Malformed/oversized authenticated writes: stable generic shapes,
            # no partial readings, no stack/secret echo.
            malformed_cases = [
                (b'{', 'application/json', 400),
                ((b'{"site_id":"big","measured_at":"' + measured.encode()
                  + b'","tank_capacity_l":500000,"fuel_level_l":185000,'
                    b'"burn_lph":4200,"reserve_l":50000,"pad":"'
                  + b'x' * 40000 + b'"}'), 'application/json', 400),
                (b'{"site_id":"nf","fuel_level_l":NaN}', 'application/json', 400),
                (b'{"site_id":"dup","site_id":"dup2"}', 'application/json', 400),
            ]
            for raw, content_type, expected in malformed_cases:
                response = self.request(
                    '/api/pilot/readings', raw=raw,
                    content_type=content_type, cookie=self.cookie_a)
                payload = self.assert_generic_error(response, {expected})
                json.dumps(payload, allow_nan=False)

            # Malformed CSV rejection (after resetting the write bucket so
            # the parser policy is exercised) is generic, bounded and atomic.
            self.service.limits.clear()
            status, payload, _headers, _raw = self.request(
                '/api/pilot/readings/import',
                raw=(f'site-a,{measured},500000,185000,4200,50000,,,\n'
                     f'{MARKER},{measured},500000,185000,4200,50000,,,\n').encode(),
                content_type='text/csv', cookie=self.cookie_a)
            self.assertEqual(status, 422, payload)
            self.assertEqual(payload['error'],
                             'CSV contains row errors; no rows imported')
            self.assertEqual(payload['imported'], 0)
            self.assertIn('request_id', payload)
            self.assertNotIn(MARKER, json.dumps(payload.get('row_errors')))
            # Tenant B bucket is separate and unaffected by tenant A limit.
            response_b = self.request(
                '/api/pilot/readings',
                body={'site_id': 'site-b', 'measured_at': measured,
                      'tank_capacity_l': 500000, 'fuel_level_l': 100000,
                      'burn_lph': 4200, 'reserve_l': 50000},
                cookie=self.cookie_b)
            self.assertEqual(response_b[0], 201, response_b[1])
        # 1 limited write + 4 malformed JSON writes + 1 CSV rejection 422 = 6 error logs.
        records = self.assert_log_records(output.getvalue(), 6)
        routes = [record['route'] for record in records]
        self.assertEqual(routes.count('/api/pilot/readings'), 5)
        self.assertEqual(routes.count('/api/pilot/readings/import'), 1)
        statuses = [record['status'] for record in records]
        self.assertEqual(statuses.count(429), 1)
        self.assertEqual(statuses.count(400), 4)
        self.assertEqual(statuses.count(422), 1)
        # Only the 3 valid A writes and 1 B write exist: no partial/corrupt rows.
        pilot_db = self.service.pilot_store._db
        counts_after_writes = self.counts()
        self.assertEqual(counts_after_writes['readings'],
                         before['readings'] + 4)
        self.assertEqual(counts_after_writes['sessions'], before['sessions'])
        self.assertEqual(
            pilot_db.execute('SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                             (self.tenant_a,)).fetchone()[0], 3)
        self.assertEqual(
            pilot_db.execute('SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                             (self.tenant_b,)).fetchone()[0], 1)
        stored_a = self.service.pilot_store.list_readings(
            self.tenant_a, limit=500)
        self.assertEqual(len(stored_a), 3)
        self.assertEqual({row['id'] for row in stored_a}, set(created_ids))
        # Rejection audit rows are bounded (no marker/raw payload).
        for row in self.service.pilot_store.list_audit(self.tenant_a, limit=500):
            if row['action'].endswith('_rejected'):
                self.assertLessEqual(set(row['detail']), {'reason', 'count'})
                self.assertTrue(row['detail']['reason'])
                self.assertNotIn(MARKER, json.dumps(row))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

        # Rapid repeated read requests: no read-endpoint rate limiter exists
        # (documented honestly); all 50 succeed with stable payloads and no
        # cookie/state/audit mutation and no error logs.
        read_paths = (
            '/api/pilot/session',
            '/api/pilot/sites',
            '/api/pilot/readings',
            '/api/pilot/sites/site-0/runway',
            '/api/pilot/audit',
        )
        reference = {}
        for path in read_paths:
            status, payload, headers, raw = self.request(path, cookie=self.cookie_a)
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('Set-Cookie'))
            reference[path] = payload
        state_before_reads = self.counts()
        read_output = io.StringIO()
        with redirect_stderr(read_output):
            for _round in range(10):
                for path in read_paths:
                    status, payload, headers, _raw = self.request(
                        path, cookie=self.cookie_a)
                    self.assertEqual(status, 200, (path, payload))
                    self.assertIsNone(headers.get('Set-Cookie'))
                    if path.endswith('/runway'):
                        self.assertEqual(
                            {k: v for k, v in payload.items() if k != 'as_of'},
                            {k: v for k, v in reference[path].items()
                             if k != 'as_of'})
                    else:
                        self.assertEqual(payload, reference[path], path)
        self.assert_log_records(read_output.getvalue(), 0, allow_empty=True)
        self.assertEqual(self.counts(), state_before_reads)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

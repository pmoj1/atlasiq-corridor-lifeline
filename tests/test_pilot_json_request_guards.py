"""A70 focused guard proof for pilot JSON request handling.

Audit first: existing A15/A21/A27/A28/A61 tests already proved much of the JSON
mutation matrix (`tests/test_backend_contract.py` malformed/oversized matrices,
`tests/test_pilot_http.py` malformed bodies, `tests/test_pilot_http_error_contract.py`
oversized generic error proof). Real gaps found by that audit:

1. No existing test sends a JSON mutation **without any Content-Type header**
   (urllib/http.client helpers either set application/json or set text/plain).
2. Existing non-object JSON matrices cover `[]`, `null`, `"text"` but not JSON
   numbers (`123`, `0`, `-1`, `1.5`).
3. Logout malformed/oversized body rejection was not paired with a proof that
   the valid session remains active (no accidental revocation); login guard
   rejection was not paired with explicit auth user/session count evidence.

This file covers those missing cases across all four pilot JSON mutation
routes: POST `/api/pilot/login`, POST `/api/pilot/logout`, POST
`/api/pilot/readings`, and DELETE `/api/pilot/sites/{site_id}/readings`.
`POST /api/pilot/readings/import` is CSV (not JSON) and is covered by existing
A15/A21/A28 CSV tests.

Each rejected request must return one bounded generic JSON error (`error` +
matching `request_id`, HTTP 400, no stack trace, no secret/session/body echo,
no Set-Cookie, no unstructured stderr log) and leave users, sessions, and
readings unchanged. Synthetic temp SQLite + loopback only; no real data,
network, deployment, DNS, secrets, spend, sign-up, provider calls or buyer
contact.
"""
from contextlib import redirect_stderr
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import re
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MAX_BODY, MiningService

TOKEN = 'x' * 32
PASSWORD = 'correct-horse-A70'
EMAIL = 'guard@example.invalid'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
PILOT_BAD_JSON = 'Invalid request. Check required fields and send one bounded JSON object.'
BOUNDED_BODY_ERROR = 'Send a bounded JSON body'
DELETE_INVALID_ERROR = 'Invalid request'
SECRET_EMAIL = 'guard-secret-email@example.invalid'
SECRET_PASSWORD = 'guard-secret-password-123'
SECRET_SITE = 'SECRET-GUARD-SITE-4217'
SECRET_PAYLOAD = 'SECRET-GUARD-PAYLOAD-4217'
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class PilotJsonRequestGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.tenant = self.service.auth.create_tenant('Guard Operator')
        self.user_id = self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    # ---- loopback HTTP helpers (HTTPConnection lets us truly omit Content-Type) ----
    def raw_request(self, method, path, *, raw=None, headers=None, cookie=''):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            merged['Cookie'] = cookie
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=raw, headers=merged)
            response = connection.getresponse()
            body = response.read()
            status = response.status
            response_headers = {key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        ctype = response_headers.get('content-type', '')
        if 'json' in ctype and body:
            payload = json.loads(body.decode('utf-8'))
        else:
            payload = body
        return status, payload, response_headers, body

    def login(self):
        status, payload, headers, _body = self.raw_request(
            'POST', '/api/pilot/login',
            raw=json.dumps({'email': EMAIL, 'password': PASSWORD}).encode('utf-8'),
            headers={'Content-Type': 'application/json'})
        self.assertEqual(status, 200, payload)
        self.assertIn('atlasiq_pilot_session=', headers.get('set-cookie', ''))
        return headers['set-cookie'].split(';', 1)[0]

    def seed_reading(self, cookie, site_id=SECRET_SITE):
        status, payload, _headers, _body = self.raw_request(
            'POST', '/api/pilot/readings',
            raw=json.dumps({
                'site_id': site_id,
                'measured_at': now_iso(),
                'tank_capacity_l': 500000,
                'fuel_level_l': 185000,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }).encode('utf-8'),
            headers={'Content-Type': 'application/json'}, cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload

    def snapshot(self):
        auth = self.service.auth._db
        pilot = self.service.pilot_store._db
        return {
            'users': auth.execute('SELECT COUNT(*) FROM users').fetchone()[0],
            'sessions': auth.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
            'active_sessions': auth.execute(
                'SELECT COUNT(*) FROM sessions WHERE revoked=0').fetchone()[0],
            'readings': pilot.execute('SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
        }

    def assert_bounded_rejection(self, response, expected_error, secrets=()):
        status, payload, headers, raw_body = response
        self.assertEqual(status, 400, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertEqual(set(payload), {'error', 'request_id'}, payload)
        self.assertEqual(payload['error'], expected_error)
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertNotIn('set-cookie', headers)
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertLess(len(raw_body), 1024, 'error body must stay bounded/generic')
        body_text = json.dumps(payload)
        for secret in secrets:
            self.assertNotIn(secret, body_text)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, body_text)
        return payload, headers

    def assert_clean_logs(self, raw_log, request_count, expected_routes):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), request_count, raw_log)
        for line in lines:
            record = json.loads(line)
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertEqual(record['status'], 400)
            self.assertEqual(record['error_class'], 'BadRequest')
            self.assertIn(record['route'], expected_routes)
            blob = json.dumps(record)
            for secret in (SECRET_EMAIL, SECRET_PASSWORD, SECRET_SITE, SECRET_PAYLOAD):
                self.assertNotIn(secret, blob)
            for marker in LEAK_MARKERS:
                self.assertNotIn(marker, blob)

    def routes(self, cookie):
        return [
            ('login', 'POST', '/api/pilot/login', '', PILOT_BAD_JSON,
             '/api/pilot/login'),
            ('logout', 'POST', '/api/pilot/logout', cookie, PILOT_BAD_JSON,
             '/api/pilot/logout'),
            ('manual-reading', 'POST', '/api/pilot/readings', cookie, PILOT_BAD_JSON,
             '/api/pilot/readings'),
            ('delete', 'DELETE', f'/api/pilot/sites/{SECRET_SITE}/readings', cookie,
             DELETE_INVALID_ERROR, '/api/pilot/sites/{site_id}/readings'),
        ]

    def test_missing_and_wrong_content_type_generic_bounded_no_side_effects(self):
        cookie = self.login()
        self.seed_reading(cookie)
        before = self.snapshot()
        secret_bodies = {
            'login': json.dumps({'email': SECRET_EMAIL, 'password': SECRET_PASSWORD}).encode(),
            'logout': json.dumps({'pad': SECRET_PAYLOAD}).encode(),
            'manual-reading': json.dumps({'site_id': SECRET_SITE, 'pad': SECRET_PAYLOAD}).encode(),
            'delete': json.dumps({'confirm': SECRET_SITE, 'pad': SECRET_PAYLOAD}).encode(),
        }
        expected_logs = 0
        output = io.StringIO()
        with redirect_stderr(output):
            for name, method, path, call_cookie, _error, _route in self.routes(cookie):
                raw = secret_bodies[name]
                # Truly missing Content-Type (no header sent).
                response = self.raw_request(method, path, raw=raw, cookie=call_cookie)
                self.assert_bounded_rejection(
                    response, BOUNDED_BODY_ERROR,
                    secrets=(SECRET_EMAIL, SECRET_PASSWORD, SECRET_SITE, SECRET_PAYLOAD))
                expected_logs += 1
                # Wrong Content-Type.
                response = self.raw_request(
                    method, path, raw=raw,
                    headers={'Content-Type': 'text/plain'}, cookie=call_cookie)
                self.assert_bounded_rejection(
                    response, BOUNDED_BODY_ERROR,
                    secrets=(SECRET_EMAIL, SECRET_PASSWORD, SECRET_SITE, SECRET_PAYLOAD))
                expected_logs += 1
        self.assert_clean_logs(output.getvalue(), expected_logs, {
            '/api/pilot/login', '/api/pilot/logout', '/api/pilot/readings',
            '/api/pilot/sites/{site_id}/readings',
        })
        self.assertEqual(self.snapshot(), before)
        # Session cookie still valid after rejected logout bodies; reading still present.
        status, payload, _headers, _body = self.raw_request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['user_id'], self.user_id)
        status, payload, _headers, _body = self.raw_request(
            'GET', f'/api/pilot/sites/{SECRET_SITE}/runway', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['site_id'], SECRET_SITE)

    def test_non_object_json_numbers_and_other_primitives_generic_no_side_effects(self):
        cookie = self.login()
        self.seed_reading(cookie)
        before = self.snapshot()
        raw_bodies = [
            b'123',
            b'0',
            b'-1',
            b'1.5',
            b'[]',
            b'"' + SECRET_PAYLOAD.encode('utf-8') + b'"',
            b'null',
        ]
        expected_logs = 0
        output = io.StringIO()
        with redirect_stderr(output):
            for name, method, path, call_cookie, error, _route in self.routes(cookie):
                for raw in raw_bodies:
                    with self.subTest(route=name, raw=raw):
                        response = self.raw_request(
                            method, path, raw=raw,
                            headers={'Content-Type': 'application/json'},
                            cookie=call_cookie)
                        self.assert_bounded_rejection(
                            response, error,
                            secrets=(SECRET_EMAIL, SECRET_PASSWORD, SECRET_SITE, SECRET_PAYLOAD))
                        expected_logs += 1
        self.assert_clean_logs(output.getvalue(), expected_logs, {
            '/api/pilot/login', '/api/pilot/logout', '/api/pilot/readings',
            '/api/pilot/sites/{site_id}/readings',
        })
        self.assertEqual(self.snapshot(), before)
        status, payload, _headers, _body = self.raw_request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['user_id'], self.user_id)
        status, payload, _headers, _body = self.raw_request(
            'GET', f'/api/pilot/readings?site_id={SECRET_SITE}', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 1)

    def test_malformed_and_oversized_json_generic_bounded_no_secret_echo_no_side_effects(self):
        cookie = self.login()
        self.seed_reading(cookie)
        before = self.snapshot()
        big_json = (b'{"pad":"' + SECRET_PAYLOAD.encode('utf-8') * 1800 + b'"}')
        self.assertGreater(len(big_json), MAX_BODY)
        malformed_bodies = [
            b'{',
            b'{"email":"' + SECRET_EMAIL.encode('utf-8') + b'","email":"second"}',
            b'{"pad":NaN}',
            b'\xff\xfe',
            big_json,
        ]
        expected_logs = 0
        output = io.StringIO()
        with redirect_stderr(output):
            for name, method, path, call_cookie, error, _route in self.routes(cookie):
                for raw in malformed_bodies:
                    with self.subTest(route=name, size=len(raw)):
                        response = self.raw_request(
                            method, path, raw=raw,
                            headers={'Content-Type': 'application/json'},
                            cookie=call_cookie)
                        self.assert_bounded_rejection(
                            response, error,
                            secrets=(SECRET_EMAIL, SECRET_PASSWORD, SECRET_SITE, SECRET_PAYLOAD))
                        expected_logs += 1
        self.assert_clean_logs(output.getvalue(), expected_logs, {
            '/api/pilot/login', '/api/pilot/logout', '/api/pilot/readings',
            '/api/pilot/sites/{site_id}/readings',
        })
        self.assertEqual(self.snapshot(), before)
        # No user/session was created by invalid login; logout did not revoke the
        # active session; reading survived malformed delete attempts.
        self.assertEqual(self.snapshot()['users'], before['users'])
        self.assertEqual(self.snapshot()['sessions'], before['sessions'])
        status, payload, _headers, _body = self.raw_request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['user_id'], self.user_id)
        status, payload, _headers, _body = self.raw_request(
            'GET', f'/api/pilot/sites/{SECRET_SITE}/runway', cookie=cookie)
        self.assertEqual(status, 200)


if __name__ == '__main__':
    unittest.main()

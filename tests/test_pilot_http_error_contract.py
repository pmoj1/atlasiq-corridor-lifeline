"""A61: pilot HTTP error-contract and security-header proof.

Synthetic loopback server + disposable temp SQLite only. Proves existing
policy: generic 404 (unauthenticated 401 before route matching), safe
unsupported-method 405 + Allow on known routes (501 on unknown routes, A608),
and bounded oversized-body 400
(413-equivalent) errors carry the required security headers, matching
X-Request-ID/body request_id, generic messages with no stack/path/secret
leakage in bodies or structured logs, and no cross-tenant data in error
bodies.
"""
from contextlib import redirect_stderr
from datetime import datetime, timezone
import io
import json
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import (
    MAX_BODY, MAX_CSV_BODY, MiningService,
)

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')
SECRET_SITE = 'SECRET-SITE-ID-6193'
SECRET_READING = 'rd_SECRET_READING_6193'
SECRET_QUERY = 'SECRET-QUERY-VALUE-6193'
SECRET_PAYLOAD = 'SECRET-PAYLOAD-6193'
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class PilotHTTPErrorContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, method=None, cookie='', extra=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            headers['Content-Type'] = 'application/json'
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method=method or ('POST' if data is not None else 'GET'))
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw_resp) if 'json' in ctype else raw_resp
        return resp.status, payload, resp.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login', body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_security_headers(self, headers, *, hsts=False):
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        policy = headers.get('Permissions-Policy') or ''
        for feature in ('camera=()', 'microphone=()', 'geolocation=()', 'payment=()', 'usb=()'):
            self.assertIn(feature, policy)
        csp = headers.get('Content-Security-Policy') or ''
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertRegex(headers.get('X-Request-ID') or '', REQUEST_ID)
        server = headers.get('Server') or ''
        self.assertEqual(server, 'AtlasIQ')
        self.assertNotIn('Python', server)
        self.assertNotIn('BaseHTTP', server)
        if hsts:
            parts = [part.strip() for part in (headers.get('Strict-Transport-Security') or '').split(';')]
            self.assertIn('max-age=31536000', parts)
            self.assertIn('includeSubDomains', parts)
            self.assertNotIn('preload', parts)
        else:
            self.assertIsNone(headers.get('Strict-Transport-Security'))

    def assert_generic_error(self, response, expected_status, expected_error, *, secrets=(), hsts=False):
        status, payload, headers = response
        self.assertEqual(status, expected_status)
        self.assert_security_headers(headers, hsts=hsts)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_error)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        body_text = json.dumps(payload)
        self.assertNotIn('/api/pilot', body_text)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, body_text)
        for secret in secrets:
            self.assertNotIn(secret, body_text)
        return payload, headers

    def assert_safe_logs(self, raw_log, expected):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(expected), raw_log)
        records = [json.loads(line) for line in lines]
        for record, (route, status, error_class, request_id, secrets) in zip(records, expected):
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['route'], route)
            self.assertEqual(record['status'], status)
            self.assertEqual(record['error_class'], error_class)
            if request_id is not None:
                self.assertEqual(record['request_id'], request_id)
            self.assertRegex(record['request_id'], REQUEST_ID)
            blob = json.dumps(record)
            for secret in (SECRET_SITE, SECRET_READING, SECRET_QUERY, SECRET_PAYLOAD) + tuple(secrets):
                self.assertNotIn(secret, blob)
            for marker in LEAK_MARKERS:
                self.assertNotIn(marker, blob)

    def test_unknown_pilot_paths_401_vs_404_generic_headers_and_no_leak(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        path = f'/api/pilot/sites/{SECRET_SITE}/unknown?token={SECRET_QUERY}'
        output = io.StringIO()
        with redirect_stderr(output):
            anonymous = self.request(path, cookie='')
            authenticated = self.request(path, cookie=cookie_a)
        payload_a, headers_a = self.assert_generic_error(
            anonymous, 401, 'Sign in with a pilot account to continue.',
            secrets=(SECRET_SITE, SECRET_QUERY))
        payload_b, headers_b = self.assert_generic_error(
            authenticated, 404, 'Not found', secrets=(SECRET_SITE, SECRET_QUERY))
        self.assertNotEqual(payload_a['request_id'], payload_b['request_id'])
        self.assert_safe_logs(output.getvalue(), [
            ('/api/pilot/sites/{site_id}/{unmatched}', 401, 'AuthenticationRequired',
             headers_a['X-Request-ID'], (SECRET_SITE, SECRET_QUERY)),
            ('/api/pilot/sites/{site_id}/{unmatched}', 404, 'NotFound',
             headers_b['X-Request-ID'], (SECRET_SITE, SECRET_QUERY)),
        ])

        # HTTPS public-origin deployment adds HSTS to pilot error responses too.
        self.service.public_origin = 'https://pilot.example.test'
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, headers = self.request(
                path, cookie='', extra={'Host': 'pilot.example.test'})
        self.assert_generic_error(
            (status, payload, headers), 401, 'Sign in with a pilot account to continue.',
            secrets=(SECRET_SITE, SECRET_QUERY), hsts=True)

    def test_unsupported_methods_on_pilot_api_are_generic_405_known_501_unknown(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        path = f'/api/pilot/sites/{SECRET_SITE}/unknown?token={SECRET_QUERY}'
        # No do_PUT/PATCH/OPTIONS handlers: on this unknown path the same
        # generic 501 (no Allow) is returned for anon/authenticated callers.
        requests = [
            ('PUT', '', 501),
            ('PATCH', '', 501),
            ('OPTIONS', '', 501),
            ('PUT', cookie_a, 501),
            ('PATCH', cookie_a, 501),
        ]
        output = io.StringIO()
        responses = []
        with redirect_stderr(output):
            for method, cookie, _status in requests:
                responses.append(self.request(path, method=method, cookie=cookie))
        expected_logs = []
        for (method, cookie, expected_status), response in zip(requests, responses):
            payload, headers = self.assert_generic_error(
                response, 501, 'Method not allowed',
                secrets=(SECRET_SITE, SECRET_QUERY))
            self.assertIsNone(headers.get('Allow'))
            expected_logs.append((
                '/api/pilot/sites/{site_id}/{unmatched}', 501, 'UnsupportedMethod',
                headers['X-Request-ID'], (SECRET_SITE, SECRET_QUERY)))
        self.assert_safe_logs(output.getvalue(), expected_logs)

        # Known pilot API path unsupported method is safe JSON 405 + Allow.
        output = io.StringIO()
        with redirect_stderr(output):
            response = self.request('/api/pilot/readings?token=' + SECRET_QUERY,
                                    method='PUT', cookie=cookie_a)
        payload, headers = self.assert_generic_error(
            response, 405, 'Method not allowed', secrets=(SECRET_QUERY,))
        self.assertEqual(headers.get('Allow'), 'GET, POST')
        self.assert_safe_logs(output.getvalue(), [
            ('/api/pilot/readings', 405, 'MethodNotAllowed',
             headers['X-Request-ID'], (SECRET_QUERY,))])

    def test_oversized_pilot_requests_413_equivalent_generic_no_echo_headers_and_log(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        oversized_json = (
            b'{"site_id":"' + SECRET_SITE.encode() + b'","pad":"'
            + (SECRET_PAYLOAD.encode() * 3000) + b'"}')
        self.assertGreater(len(oversized_json), MAX_BODY)
        output = io.StringIO()
        with redirect_stderr(output):
            anonymous_json = self.request(
                '/api/pilot/readings', raw=oversized_json, cookie='')
            authenticated_json = self.request(
                '/api/pilot/readings', raw=oversized_json, cookie=cookie_a)
        expected_json = 'Invalid request. Check required fields and send one bounded JSON object.'
        _, headers_anon = self.assert_generic_error(
            anonymous_json, 400, expected_json,
            secrets=(SECRET_SITE, SECRET_PAYLOAD))
        _, headers_auth = self.assert_generic_error(
            authenticated_json, 400, expected_json,
            secrets=(SECRET_SITE, SECRET_PAYLOAD))
        self.assert_safe_logs(output.getvalue(), [
            ('/api/pilot/readings', 400, 'BadRequest',
             headers_anon['X-Request-ID'], (SECRET_SITE, SECRET_PAYLOAD)),
            ('/api/pilot/readings', 400, 'BadRequest',
             headers_auth['X-Request-ID'], (SECRET_SITE, SECRET_PAYLOAD)),
        ])

        # Oversized CSV (>1,000,000 bytes) is bounded and rejected before import.
        oversized_csv = (SECRET_PAYLOAD.encode() + b'x' * MAX_CSV_BODY)[:MAX_CSV_BODY + 1]
        self.assertEqual(len(oversized_csv), MAX_CSV_BODY + 1)
        output = io.StringIO()
        with redirect_stderr(output):
            authenticated_csv = self.request(
                '/api/pilot/readings/import', raw=oversized_csv, cookie=cookie_a,
                extra={'Content-Type': 'text/csv'})
        _, headers_csv = self.assert_generic_error(
            authenticated_csv, 400, 'CSV must be 1–1000000 bytes',
            secrets=(SECRET_PAYLOAD,))
        self.assert_safe_logs(output.getvalue(), [
            ('/api/pilot/readings/import', 400, 'BadRequest',
             headers_csv['X-Request-ID'], (SECRET_PAYLOAD,)),
        ])
        status, payload, _ = self.request('/api/pilot/readings', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 0)

    def test_cross_tenant_error_bodies_are_generic_and_contain_no_foreign_data(self):
        cookie_b = self.login('b@example.com', PASSWORD_B)
        b_site = SECRET_SITE
        status, created, _ = self.request('/api/pilot/readings', body={
            'site_id': b_site,
            'measured_at': now_iso(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }, cookie=cookie_b)
        self.assertEqual(status, 201, created)
        b_reading_id = created['reading']['id']
        b_secrets = (b_reading_id, b_site, 'b@example.com', self.tenant_b, SECRET_PAYLOAD)

        cookie_a = self.login('a@example.com', PASSWORD_A)
        output = io.StringIO()
        with redirect_stderr(output):
            reading = self.request(
                f'/api/pilot/readings/{b_reading_id}?token={SECRET_QUERY}', cookie=cookie_a)
            runway = self.request(
                f'/api/pilot/sites/{b_site}/runway?token={SECRET_QUERY}', cookie=cookie_a)
            export = self.request(
                f'/api/pilot/sites/{b_site}/export.csv?token={SECRET_QUERY}', cookie=cookie_a)
            delete = self.request(
                f'/api/pilot/sites/{b_site}/readings?token={SECRET_QUERY}',
                body={'confirm': b_site}, method='DELETE', cookie=cookie_a)
        print_reading, h_reading = self.assert_generic_error(
            reading, 404, 'Reading not found', secrets=b_secrets + (SECRET_QUERY,))
        print_runway, h_runway = self.assert_generic_error(
            runway, 404, 'No ingested readings for this site',
            secrets=b_secrets + (SECRET_QUERY,))
        print_export, h_export = self.assert_generic_error(
            export, 404, 'No ingested readings found for export',
            secrets=b_secrets + (SECRET_QUERY,))
        delete_payload, h_delete = self.assert_generic_error(
            delete, 404, 'No ingested readings for this site',
            secrets=b_secrets + (SECRET_QUERY,))
        self.assertNotIn(SECRET_SITE, json.dumps(delete_payload))
        self.assert_safe_logs(output.getvalue(), [
            ('/api/pilot/readings/{reading_id}', 404, 'NotFound',
             h_reading['X-Request-ID'], b_secrets + (SECRET_QUERY,)),
            ('/api/pilot/sites/{site_id}/runway', 404, 'NotFound',
             h_runway['X-Request-ID'], b_secrets + (SECRET_QUERY,)),
            ('/api/pilot/sites/{site_id}/export.csv', 404, 'NotFound',
             h_export['X-Request-ID'], b_secrets + (SECRET_QUERY,)),
            ('/api/pilot/sites/{site_id}/readings', 404, 'NotFound',
             h_delete['X-Request-ID'], b_secrets + (SECRET_QUERY,)),
        ])

        # Foreign and never-existing targets are indistinguishable to tenant A.
        with redirect_stderr(io.StringIO()):
            status, missing, headers_missing = self.request(
                '/api/pilot/sites/never-seen-site-6193/runway', cookie=cookie_a)
        self.assertEqual(status, 404)
        self.assert_security_headers(headers_missing)
        self.assertEqual(
            {k: v for k, v in missing.items() if k != 'request_id'},
            {k: v for k, v in print_runway.items() if k != 'request_id'})
        self.assertNotEqual(missing['request_id'], h_runway['X-Request-ID'])

        # Tenant B's data is untouched by A's denied error paths.
        status, b_readings, _ = self.request('/api/pilot/readings', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(b_readings['count'], 1)
        self.assertEqual(b_readings['items'][0]['id'], b_reading_id)
        self.assertEqual(
            {k: v for k, v in print_reading.items()},
            {'error': 'Reading not found', 'request_id': h_reading['X-Request-ID']})


if __name__ == '__main__':
    unittest.main()

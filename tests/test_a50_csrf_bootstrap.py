"""A50 focused tests for the JSON CSRF bootstrap endpoint (backend/API).

Synthetic/local loopback and temp SQLite only. Covers token issuance and
security posture (same token as /pilot HTML, no cookie, public Host-validated
GET), mutations using a JSON-bootstrapped token, missing/wrong token
rejection, token-is-not-auth and cross-tenant/session isolation, no token in
structured error logs/generic errors, pilot-only mode, and OpenAPI parity.
"""
from contextlib import redirect_stderr
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A50-a'
PASSWORD_B = 'correct-horse-A50-b'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')


class A50CSRFBase(unittest.TestCase):
    def start(self, *, pilot_only=False):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, pilot_only=pilot_only, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.service.auth.create_user(self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def request(self, method, path, *, body=None, headers=None, cookie='',
                origin=True, csrf_token=None):
        merged = {}
        if origin:
            merged['Origin'] = self.base
        if csrf_token is not None:
            merged['X-AtlasIQ-Token'] = csrf_token
        if cookie:
            merged['Cookie'] = cookie
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            merged['Content-Type'] = 'application/json'
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=merged)
            response = connection.getresponse()
            data = response.read()
            response_headers = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        ctype = response_headers.get('Content-Type', '')
        if 'json' in ctype and data:
            parsed = json.loads(data.decode('utf-8'))
        else:
            parsed = data.decode('utf-8', 'replace') if 'text' in ctype else data
        return status, parsed, response_headers

    def bootstrap_token(self):
        status, payload, headers = self.request('GET', '/api/pilot/csrf', origin=False)
        self.assertEqual(status, 200, payload)
        return payload['csrf_token']

    def login(self, email, password, token=None):
        token = self.bootstrap_token() if token is None else token
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password},
            csrf_token=token, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    @staticmethod
    def reading_body(site_id='site-a', level=185000):
        return {
            'site_id': site_id, 'measured_at': '2024-01-01T00:00:00+00:00',
            'tank_capacity_l': 500000, 'fuel_level_l': level,
            'burn_lph': 4200, 'reserve_l': 50000,
        }


class A50CSRFBootstrapTests(A50CSRFBase):
    def test_csrf_endpoint_public_json_security_headers_and_same_token_as_html(self):
        self.start()
        status, payload, headers = self.request('GET', '/api/pilot/csrf', origin=False)
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {'csrf_token'})
        token = payload['csrf_token']
        self.assertIsInstance(token, str)
        self.assertRegex(token, r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(token, self.service.csrf)
        # Same CSRF bootstrap token still embedded in the /pilot HTML page.
        status_html, html, html_headers = self.request('GET', '/pilot', origin=False)
        self.assertEqual(status_html, 200)
        self.assertIn('text/html', html_headers['Content-Type'])
        self.assertIn(f'name="atlasiq-token" content="{token}"', html)
        self.assertEqual(html.replace(token, '<redacted>').count('<redacted>'), 1)
        # Public GET sets no cookie, has no auth requirement, and carries the
        # existing JSON security headers/no-store posture.
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        self.assertIn('camera=()', headers['Permissions-Policy'])
        self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Frame-Options'], 'DENY')
        self.assertRegex(headers['X-Request-ID'], REQUEST_ID)
        self.assertNotIn('Strict-Transport-Security', headers)
        self.assertEqual(headers['Server'], 'AtlasIQ')
        # Query strings are ignored for the token GET and do not alter the token.
        status_q, payload_q, _ = self.request('GET', '/api/pilot/csrf?foo=bar', origin=False)
        self.assertEqual((status_q, payload_q['csrf_token']), (200, token))
        # No error/access log line for successful CSRF bootstrap (and no token logged).
        output = io.StringIO()
        with redirect_stderr(output):
            self.request('GET', '/api/pilot/csrf', origin=False)
            status_bad, payload_bad, bad_headers = self.request(
                'GET', '/api/pilot/csrf', origin=False, headers={'Host': 'evil.test'})
        self.assertEqual(status_bad, 403)
        self.assertEqual({k: v for k, v in payload_bad.items() if k != 'request_id'},
                         {'error': 'Host not allowed'})
        self.assertEqual(payload_bad['request_id'], bad_headers['X-Request-ID'])
        lines = [line for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, lines)
        record = json.loads(lines[0])
        self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record, {'request_id': bad_headers['X-Request-ID'],
                                  'route': '/api/pilot/csrf', 'status': 403,
                                  'error_class': 'Forbidden'})
        self.assertNotIn(token, output.getvalue())
        self.assertNotIn(token, json.dumps(payload_bad))

    def test_json_bootstrapped_token_works_for_login_and_mutation_but_is_not_auth(self):
        self.start()
        token = self.bootstrap_token()
        # Token alone is not a session credential.
        status, payload, _ = self.request(
            'GET', '/api/pilot/session', origin=False, headers={'X-AtlasIQ-Token': token})
        self.assertEqual(status, 401)
        self.assertNotIn('principal', payload)
        status, payload, _ = self.request(
            'GET', '/api/pilot/readings', origin=False, headers={'X-AtlasIQ-Token': token})
        self.assertEqual(status, 401)
        # Login using the JSON-bootstrapped token.
        status, payload, headers = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'a@example.com', 'password': PASSWORD_A},
            csrf_token=token, cookie='')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        status, session, _ = self.request('GET', '/api/pilot/session', cookie=cookie, origin=False)
        self.assertEqual(status, 200)
        self.assertEqual(session['principal']['tenant_id'], self.tenant_a)
        # Mutation (manual reading) with the same JSON-bootstrapped token works.
        status, created, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body(site_id='site-a'),
            cookie=cookie, csrf_token=token)
        self.assertEqual(status, 201, created)
        self.assertEqual(created['reading']['tenant_id'], self.tenant_a)
        status, runway, _ = self.request(
            'GET', '/api/pilot/sites/site-a/runway', cookie=cookie, origin=False)
        self.assertEqual(status, 200, runway)
        self.assertEqual(runway['reading_id'], created['reading']['id'])
        # Logout also accepts the token and revokes the session.
        status, payload, headers = self.request(
            'POST', '/api/pilot/logout', body={}, cookie=cookie, csrf_token=token)
        self.assertEqual(status, 200, payload)
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie, origin=False)[0], 401)

    def test_missing_wrong_token_or_origin_still_rejected_with_generic_errors(self):
        self.start()
        token = self.bootstrap_token()
        cookie = self.login('a@example.com', PASSWORD_A, token)
        wrong = 'z' * 43
        output = io.StringIO()
        with redirect_stderr(output):
            # Reading mutation rejects missing, wrong, empty tokens and wrong/missing Origin.
            for kwargs in (
                {'csrf_token': None},
                {'csrf_token': wrong},
                {'csrf_token': ''},
                {'csrf_token': wrong, 'headers': {'Origin': 'https://evil.test'}},
                {'csrf_token': token, 'headers': {'Origin': 'https://evil.test'}},
                {'csrf_token': token, 'origin': False},
            ):
                status, payload, headers = self.request(
                    'POST', '/api/pilot/readings', body=self.reading_body(), cookie=cookie,
                    **{'origin': True, **kwargs})
                self.assertEqual(status, 403, (kwargs, payload))
                self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                                 {'error': 'Same-origin authorization required. Reload the page.'})
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
            # Login without/wrong token never sets a cookie or verifies credentials.
            for bad_token in (None, wrong, ''):
                status, payload, headers = self.request(
                    'POST', '/api/pilot/login',
                    body={'email': 'a@example.com', 'password': PASSWORD_A},
                    csrf_token=bad_token, cookie='')
                self.assertEqual(status, 403)
                self.assertEqual(payload['error'],
                                 'Same-origin authorization required. Reload the page.')
                self.assertNotIn('Set-Cookie', headers)
            # Logout without/wrong token must not revoke the valid session.
            for bad_token in (None, wrong):
                status, payload, _ = self.request(
                    'POST', '/api/pilot/logout', body={}, cookie=cookie, csrf_token=bad_token)
                self.assertEqual(status, 403)
            self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie, origin=False)[0], 200)
            # Nothing was stored by the rejected reading attempts.
            status, readings, _ = self.request(
                'GET', '/api/pilot/readings', cookie=cookie, origin=False)
            self.assertEqual(status, 200)
            self.assertEqual(readings['count'], 0)
        logs = output.getvalue()
        for secret in (token, wrong, PASSWORD_A):
            self.assertNotIn(secret, logs)
        for line in logs.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], 403)
            self.assertNotIn(token, json.dumps(record))

    def test_cross_tenant_and_session_isolation_unchanged_with_json_bootstrap(self):
        self.start()
        token = self.bootstrap_token()
        # Same public token bootstraps both tenants; authorization remains cookie-bound.
        cookie_a = self.login('a@example.com', PASSWORD_A, token)
        cookie_b = self.login('b@example.com', PASSWORD_B, token)
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie_a,
                                      origin=False)[1]['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie_b,
                                      origin=False)[1]['principal']['tenant_id'], self.tenant_b)
        status, created_b, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body(site_id='site-b-only'),
            cookie=cookie_b, csrf_token=token)
        self.assertEqual(status, 201, created_b)
        # Valid CSRF token does not let tenant A see or touch tenant B data.
        status, a_readings, _ = self.request('GET', '/api/pilot/readings', cookie=cookie_a,
                                             origin=False)
        self.assertEqual((status, a_readings), (200, {'items': [], 'count': 0}))
        status, payload, headers = self.request(
            'GET', '/api/pilot/readings/' + created_b['reading']['id'],
            cookie=cookie_a, origin=False)
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                         {'error': 'Reading not found'})
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        status, foreign_site, _ = self.request(
            'GET', '/api/pilot/readings?site_id=site-b-only', cookie=cookie_a, origin=False)
        self.assertEqual((status, foreign_site), (200, {'items': [], 'count': 0}))
        # B still reads its own row; A's audit contains no B actor/reading id.
        status, b_readings, _ = self.request('GET', '/api/pilot/readings', cookie=cookie_b,
                                             origin=False)
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in b_readings['items']],
                         [created_b['reading']['id']])
        status, audit_a, _ = self.request('GET', '/api/pilot/audit', cookie=cookie_a,
                                          origin=False)
        blob = json.dumps(audit_a)
        self.assertNotIn('b@example.com', blob)
        self.assertNotIn(created_b['reading']['id'], blob)
        for item in audit_a['items']:
            self.assertEqual(item['tenant_id'], self.tenant_a)
        # A session cookie paired with a tampered cookie header/missing token still fails closed.
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body(),
            cookie='bogus', csrf_token=token)
        self.assertEqual(status, 401)
        self.assertNotIn('reading', payload)

    def test_csrf_bootstrap_works_in_pilot_only_mode_and_keeps_legacy_gate(self):
        self.start(pilot_only=True)
        status, payload, headers = self.request('GET', '/api/pilot/csrf', origin=False)
        self.assertEqual(status, 200)
        token = payload['csrf_token']
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.request('GET', '/office/', origin=False)[0], 404)
        self.assertEqual(self.request('GET', '/api/v1/sites', origin=False)[0], 404)
        self.assertEqual(self.request('GET', '/pilot', origin=False)[0], 200)
        cookie = self.login('a@example.com', PASSWORD_A, token)
        status, created, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body(),
            cookie=cookie, csrf_token=token)
        self.assertEqual(status, 201, created)
        self.assertEqual(created['reading']['tenant_id'], self.tenant_a)
        # Legacy login stays blocked in pilot-only mode even with the valid CSRF token.
        status, payload, headers = self.request(
            'POST', '/api/login', body={'token': TOKEN}, csrf_token=token, cookie='')
        self.assertEqual(status, 404)
        self.assertNotIn('Set-Cookie', headers)

    def test_openapi_csrf_contract_matches_endpoint(self):
        spec = json.loads((Path(__file__).resolve().parents[1] / 'docs' / 'api' /
                           'pilot-openapi.json').read_text())
        operation = spec['paths']['/api/pilot/csrf']['get']
        self.assertEqual(operation['security'], [])
        self.assertEqual(set(operation['responses']), {'200', '403'})
        schema = operation['responses']['200']['content']['application/json']['schema']
        self.assertEqual(schema, {'$ref': '#/components/schemas/CsrfResponse'})
        csrf_schema = spec['components']['schemas']['CsrfResponse']
        self.assertEqual(csrf_schema['required'], ['csrf_token'])
        self.assertEqual(csrf_schema['properties']['csrf_token']['type'], 'string')
        self.assertEqual(
            operation['responses']['403']['content']['application/json']['schema'],
            {'$ref': '#/components/schemas/Error'})
        self.assertIn('/api/pilot/csrf',
                      spec['components']['securitySchemes']['csrfHeader']['description'])


if __name__ == '__main__':
    unittest.main()

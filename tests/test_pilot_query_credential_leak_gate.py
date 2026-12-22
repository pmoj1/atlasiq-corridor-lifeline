"""A573 pilot query-string credential-confusion / secret-leak gate.

Synthetic local in-process HTTP + temp private SQLite only. Proves credentials,
session tokens, tenant ids, passwords, CSRF values or sentinel secrets supplied
ONLY in the query string never authenticate a pilot request, never switch the
authenticated tenant, and never echo back in response bodies, response headers,
fixed error payloads or structured stderr logs. Valid cookie authentication and
valid cookie + header CSRF write paths still work. No production/frontend/
OpenAPI/CLI edits; no real data, secrets, network or provider calls.
**NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from collections import namedtuple
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

EMAIL_A = 'a573.synthetic.alpha@example.invalid'
EMAIL_B = 'a573.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-a573-alpha-password-1'
PASSWORD_B = 'synthetic-a573-bravo-password-2'
SITE_A = 'a573-site-alpha'
SITE_B = 'a573-site-bravo'
QUERY_SITE = 'a573-query-write-site'
SENTINEL = 'A573-SYNTHETIC-QUERY-SECRET-MARKER-4f2c'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError',
                 'RuntimeError', 'SELECT ', 'INSERT ')
Response = namedtuple(
    'Response', 'status payload headers header_items raw text log')


def _reading(site_id, measured_at, level):
    reading, errors = fuel_ingestion.validate_reading({
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    })
    if errors:
        raise AssertionError(errors)
    return reading


class PilotQueryCredentialLeakGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a573-')
        cls.root = Path(cls.tmp.name)
        data_dir = cls.root / 'data'
        data_dir.mkdir(mode=0o700)
        cls.service = MiningService(
            str(data_dir), 'k' * 32, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A573 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A573 Synthetic Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        cls.token_a, cls.principal_a = cls.service.pilot_login(
            EMAIL_A, PASSWORD_A)
        cls.token_b, cls.principal_b = cls.service.pilot_login(
            EMAIL_B, PASSWORD_B)
        cls.csrf = cls.service.csrf

        cls.reading_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [_reading(SITE_A, '2024-02-01T00:00:00+00:00', 180000)],
            actor=EMAIL_A, source='manual')[0]['reading']
        cls.reading_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [_reading(SITE_B, '2024-02-01T00:00:00+00:00', 190000)],
            actor=EMAIL_B, source='manual')[0]['reading']

        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    def credential_params(self, *, seek_tenant='b'):
        """Synthetic credential/tenant-confusion query parameters."""
        if seek_tenant == 'b':
            token, tenant, email, password = (
                self.token_b, self.tenant_b, EMAIL_B, PASSWORD_B)
        else:
            token, tenant, email, password = (
                self.token_a, self.tenant_a, EMAIL_A, PASSWORD_A)
        return [
            ('token', token),
            ('access_token', token),
            ('session', token),
            ('session_cookie', token),
            ('cookie', 'atlasiq_pilot_session=' + token),
            ('atlasiq_pilot_session', token),
            ('tenant_id', tenant),
            ('tenant', tenant),
            ('email', email),
            ('password', password),
            ('passwd', password),
            ('secret', SENTINEL),
            ('api_key', SENTINEL),
            ('authorization', 'Bearer ' + token),
            ('bearer', token),
            ('csrf', self.csrf),
            ('X-AtlasIQ-Token', self.csrf),
            ('X-Pilot-Session', token),
            ('sentinel', SENTINEL),
        ]

    def request(self, method, path, *, cookie=None, headers=None, body=None):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=15)
        request_headers = {'Accept': 'application/json'}
        if cookie is not None:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            request_headers.setdefault('Content-Type', 'application/json')
        log = io.StringIO()
        try:
            with redirect_stderr(log):
                connection.request(
                    method, path, body=payload, headers=request_headers)
                response = connection.getresponse()
                raw = response.read()
                header_items = list(response.getheaders())
                header_map = dict(header_items)
                status = response.status
        finally:
            connection.close()
        text = raw.decode('utf-8')
        try:
            parsed = json.loads(text) if text else None
        except ValueError:
            parsed = None
        return Response(
            status, parsed, header_map, header_items, raw, text, log.getvalue())

    def assert_not_echoed(self, response, values, *, allow=()):
        header_blob = '\n'.join(
            f'{key}: {value}' for key, value in response.header_items)
        haystacks = {
            'body': response.text,
            'headers': header_blob,
            'log': response.log,
        }
        for value in values:
            if not value or value in allow:
                continue
            for name, blob in haystacks.items():
                self.assertNotIn(
                    value, blob,
                    f'query credential leaked in {name}: {value!r}')
        for marker in (*STACK_MARKERS, 'SELECT ', 'INSERT '):
            for name, blob in haystacks.items():
                self.assertNotIn(marker, blob, f'{marker!r} leaked in {name}')

    def assert_fixed_error(self, response, status, expected_error, query_values):
        self.assertEqual(response.status, status, response.text[:300])
        self.assertEqual(set(response.payload), {'error', 'request_id'})
        self.assertEqual(response.payload['error'], expected_error)
        request_id = response.headers.get('X-Request-ID')
        self.assertRegex(request_id or '', r'^[0-9a-f]{32}$')
        self.assertEqual(response.payload['request_id'], request_id)
        self.assertNotIn('Set-Cookie', response.headers)
        self.assert_not_echoed(response, query_values)
        # Structured error log is exactly four fixed fields, route without
        # query and no caller query values/credentials.
        self.assertTrue(response.log.strip())
        lines = response.log.strip().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(
            set(record), {'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['request_id'], request_id)
        self.assertEqual(record['status'], status)
        self.assertNotIn('?', record['route'])
        self.assert_not_echoed(
            Response(status, None, {}, [], b'', '', response.log),
            query_values)
        for marker in ('password', 'passwd', 'token=', 'secret=',
                       'authorization=', 'cookie='):
            self.assertNotIn(marker, response.log.lower())

    def test_query_credentials_never_authenticate_reads_and_valid_cookie_still_works(self):
        query = urlencode(self.credential_params(seek_tenant='b'))
        query_values = (
            self.token_b, self.tenant_b, EMAIL_B, PASSWORD_B, self.csrf,
            SENTINEL, 'atlasiq_pilot_session=' + self.token_b)

        # No Cookie header: every protected read returns fixed generic 401 and
        # never treats query token/tenant/email/password/cookie/CSRF as auth.
        protected_paths = (
            '/api/pilot/session',
            '/api/pilot/sites',
            '/api/pilot/readings',
            '/api/pilot/audit',
            '/api/pilot/agent-summary',
            '/api/pilot/operator-summary',
            '/api/pilot/export.csv',
            f'/api/pilot/sites/{SITE_A}/runway',
            f'/api/pilot/readings/{self.reading_a["id"]}',
            '/api/pilot/invites',
            '/api/pilot/feedback',
        )
        for path in protected_paths:
            with self.subTest(query_not_auth=path):
                response = self.request('GET', f'{path}?{query}')
                self.assert_fixed_error(
                    response, 401,
                    'Sign in with a pilot account to continue.',
                    query_values)
                self.assertNotIn(self.reading_b['id'], response.text)
                self.assertNotIn(self.reading_a['id'], response.text)

        # Malformed/ambiguous Cookie still fails closed even with valid query
        # token; the query value is not a fallback credential.
        malformed = self.request(
            'GET', f'/api/pilot/sites?{query}',
            cookie=('atlasiq_pilot_session=bad; atlasiq_pilot_session='
                    + self.token_a))
        self.assert_fixed_error(
            malformed, 401, 'Sign in with a pilot account to continue.',
            query_values + (self.token_a, self.tenant_a, EMAIL_A, PASSWORD_A))
        self.assertEqual(
            self.request('GET', f'/api/pilot/session?{query}',
                         cookie='CookieBroken').status, 401)

        # Valid cookie A + query attempting tenant B tokens/tenant_id still
        # returns ONLY tenant A data and never echoes query credentials.
        cookie_a = 'atlasiq_pilot_session=' + self.token_a
        session_a = self.request(
            'GET', f'/api/pilot/session?{query}', cookie=cookie_a)
        self.assertEqual(session_a.status, 200)
        self.assertEqual(session_a.payload['principal']['tenant_id'],
                         self.tenant_a)
        self.assertEqual(session_a.payload['principal']['email'], EMAIL_A)
        self.assert_not_echoed(session_a, query_values)

        sites_a = self.request(
            'GET', f'/api/pilot/sites?{query}', cookie=cookie_a)
        self.assertEqual(sites_a.status, 200)
        site_ids = [item['site_id'] for item in sites_a.payload['items']]
        self.assertIn(SITE_A, site_ids)
        self.assertNotIn(SITE_B, site_ids)
        self.assert_not_echoed(sites_a, query_values)

        readings_a = self.request(
            'GET', f'/api/pilot/readings?limit=500&{query}', cookie=cookie_a)
        self.assertEqual(readings_a.status, 200)
        ids_a = {item['id'] for item in readings_a.payload['items']}
        self.assertIn(self.reading_a['id'], ids_a)
        self.assertNotIn(self.reading_b['id'], ids_a)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in readings_a.payload['items']))
        self.assert_not_echoed(readings_a, query_values)

        # Valid cookie B + query credentials for tenant A stays tenant B only.
        query_a = urlencode(self.credential_params(seek_tenant='a'))
        query_a_values = (
            self.token_a, self.tenant_a, EMAIL_A, PASSWORD_A, self.csrf,
            SENTINEL, 'atlasiq_pilot_session=' + self.token_a)
        cookie_b = 'atlasiq_pilot_session=' + self.token_b
        session_b = self.request(
            'GET', f'/api/pilot/session?{query_a}', cookie=cookie_b)
        self.assertEqual(session_b.status, 200)
        self.assertEqual(session_b.payload['principal']['tenant_id'],
                         self.tenant_b)
        self.assertEqual(session_b.payload['principal']['email'], EMAIL_B)
        self.assert_not_echoed(session_b, query_a_values)
        readings_b = self.request(
            'GET', f'/api/pilot/readings?limit=500&{query_a}', cookie=cookie_b)
        self.assertEqual(readings_b.status, 200)
        ids_b = {item['id'] for item in readings_b.payload['items']}
        self.assertIn(self.reading_b['id'], ids_b)
        self.assertNotIn(self.reading_a['id'], ids_b)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in readings_b.payload['items']))
        self.assert_not_echoed(readings_b, query_a_values)

        # Public read endpoints do not reflect query credential values either.
        health = self.request(
            'GET', f'/api/health?{query}')
        self.assertEqual(health.status, 200)
        self.assertEqual(health.payload, {
            'service': 'AtlasIQ mining demo', 'status': 'ok',
            'mode': 'synthetic'})
        self.assert_not_echoed(health, query_values)
        fake_csrf = urlencode([
            ('token', self.token_b), ('tenant_id', self.tenant_b),
            ('password', PASSWORD_B), ('email', EMAIL_B),
            ('csrf', SENTINEL), ('sentinel', SENTINEL)])
        csrf_response = self.request(
            'GET', f'/api/pilot/csrf?{fake_csrf}')
        self.assertEqual(csrf_response.status, 200)
        self.assertEqual(csrf_response.payload, {'csrf_token': self.csrf})
        self.assert_not_echoed(
            csrf_response,
            (self.token_b, self.tenant_b, EMAIL_B, PASSWORD_B, SENTINEL))

    def test_query_credentials_never_authenticate_or_authorize_writes(self):
        query = urlencode(self.credential_params(seek_tenant='b'))
        query_values = (
            self.token_b, self.tenant_b, EMAIL_B, PASSWORD_B, self.csrf,
            SENTINEL, 'atlasiq_pilot_session=' + self.token_b)
        body = _reading(QUERY_SITE, '2024-02-02T00:00:00+00:00', 175000)
        origin = f'http://127.0.0.1:{self.port}'
        cookie_a = 'atlasiq_pilot_session=' + self.token_a

        # Query csrf / query cookie never satisfy write gate: no header CSRF
        # => fixed 403 even though query has real csrf and token values.
        no_header_csrf = self.request(
            'POST', f'/api/pilot/readings?{query}', body=body,
            headers={'Origin': origin})
        self.assert_fixed_error(
            no_header_csrf, 403,
            'Same-origin authorization required. Reload the page.',
            query_values)

        # Valid header CSRF + Origin but no cookie: query token is not auth.
        no_cookie = self.request(
            'POST', f'/api/pilot/readings?{query}', body=body,
            headers={'Origin': origin, 'X-AtlasIQ-Token': self.csrf})
        self.assert_fixed_error(
            no_cookie, 401, 'Sign in with a pilot account to continue.',
            query_values)

        # Valid cookie but no header CSRF while query carries real csrf value:
        # query CSRF is not accepted.
        query_csrf_only = self.request(
            'POST', f'/api/pilot/readings?{query}', body=body,
            cookie=cookie_a, headers={'Origin': origin})
        self.assert_fixed_error(
            query_csrf_only, 403,
            'Same-origin authorization required. Reload the page.',
            query_values)

        # Neither rejected write created anything for either tenant.
        self.assertEqual(
            [item['site_id'] for item in self.service.pilot_store.list_sites(
                self.tenant_a)].count(QUERY_SITE), 0)
        self.assertEqual(
            [item['site_id'] for item in self.service.pilot_store.list_sites(
                self.tenant_b)].count(QUERY_SITE), 0)

        # Valid cookie A + valid header CSRF still works; query asks for tenant
        # B token/tenant_id but write lands in tenant A only and query values
        # are never echoed in body/headers/logs.
        created = self.request(
            'POST', f'/api/pilot/readings?{query}', body=body,
            cookie=cookie_a,
            headers={'Origin': origin, 'X-AtlasIQ-Token': self.csrf})
        self.assertEqual(created.status, 201, created.text[:400])
        self.assertEqual(created.payload['reading']['site_id'], QUERY_SITE)
        tenant_value = created.payload['reading'].get('tenant_id')
        self.assertEqual(tenant_value, self.tenant_a)
        self.assertEqual(created.log, '')
        self.assert_not_echoed(created, query_values)

        a_sites = self.service.pilot_store.list_sites(self.tenant_a)
        b_sites = self.service.pilot_store.list_sites(self.tenant_b)
        self.assertIn(QUERY_SITE, [item['site_id'] for item in a_sites])
        self.assertNotIn(QUERY_SITE, [item['site_id'] for item in b_sites])
        b_after = self.service.pilot_store.list_readings(
            self.tenant_b, limit=500)
        self.assertEqual({item['id'] for item in b_after},
                         {self.reading_b['id']})
        a_site_readings = self.service.pilot_store.list_readings(
            self.tenant_a, QUERY_SITE, limit=500)
        self.assertEqual(len(a_site_readings), 1)
        self.assertEqual(a_site_readings[0]['tenant_id'], self.tenant_a)

        # Logout with query token only (no Cookie header) does not revoke the
        # session named in query; valid cookie session remains valid.
        logout = self.request(
            'POST', f'/api/pilot/logout?{query}', body={},
            headers={'Origin': origin, 'X-AtlasIQ-Token': self.csrf})
        self.assertEqual(logout.status, 200, logout.text[:300])
        self.assertEqual(logout.payload, {'status': 'signed_out'})
        self.assert_not_echoed(logout, query_values)
        still_valid = self.request(
            'GET', '/api/pilot/session', cookie=cookie_a)
        self.assertEqual(still_valid.status, 200)
        self.assertEqual(still_valid.payload['principal']['tenant_id'],
                         self.tenant_a)

    def test_query_only_login_and_error_paths_are_secret_free(self):
        # Login credentials in query string are ignored: body still required;
        # no session cookie is issued, query values never echoed.
        query = urlencode([
            ('email', EMAIL_A), ('password', PASSWORD_A),
            ('token', self.token_a), ('tenant_id', self.tenant_a),
            ('sentinel', SENTINEL)])
        query_values = (
            EMAIL_A, PASSWORD_A, self.token_a, self.tenant_a, SENTINEL)
        origin = f'http://127.0.0.1:{self.port}'
        login_query_only = self.request(
            'POST', f'/api/pilot/login?{query}', body={},
            headers={'Origin': origin, 'X-AtlasIQ-Token': self.csrf})
        self.assertEqual(login_query_only.status, 400,
                         login_query_only.text[:300])
        self.assertNotIn('Set-Cookie', login_query_only.headers)
        self.assert_not_echoed(login_query_only, query_values)
        self.assertEqual(set(login_query_only.payload),
                         {'error', 'request_id'})

        # Query csrf/token on a protected GET with an invalid query-only
        # credential returns fixed 401 and one sanitized structured log line.
        response = self.request(
            'GET', f'/api/pilot/audit?{query}&csrf={self.csrf}&limit=0')
        self.assertEqual(response.status, 401)
        self.assertEqual(set(response.payload), {'error', 'request_id'})
        self.assertEqual(response.payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assert_not_echoed(response, query_values + (self.csrf,))
        record = json.loads(response.log.strip())
        self.assertEqual(record['route'], '/api/pilot/audit')
        self.assertEqual(record['status'], 401)
        self.assertNotIn('?', response.log)


if __name__ == '__main__':
    unittest.main()

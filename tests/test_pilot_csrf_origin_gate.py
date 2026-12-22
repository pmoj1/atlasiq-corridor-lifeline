"""A489 CSRF token and Origin/Host gate proof for pilot state-changing routes.

Deterministic synthetic/local tests only: disposable private SQLite in a temp
directory, real in-process MiningService + loopback HTTP server, explicit
HTTPConnection requests with controlled Host/Origin/CSRF/Cookie headers. No
real customer data, secrets, email/SMTP, network beyond loopback, deployment,
DNS, provider calls, spending, signups or package installs.

Audited behavior (A489, no production edit unless a real gap is proven):
- State-changing pilot requests (POST/DELETE) pass both a same-origin exact
  Origin allowlist check and a constant-time comparison against the service
  CSRF token from public ``GET /api/pilot/csrf`` / ``/pilot`` HTML; missing,
  empty, wrong-length, wrong-content and non-ASCII tokens are rejected 403
  with the fixed secret-free same-origin error and no state change.
- Cross-origin/missing/malformed Origin values are rejected with the same
  fixed 403 body; invalid Host is rejected fixed 403 before Origin/CSRF on
  POST (pilot-only blocked legacy paths keep their generic 404 handling).
  The runtime checks Origin (not Referer); no per-tenant CSRF secret exists:
  the CSRF token is per-service and not an authentication credential, while
  tenant identity and resource scoping remain cookie/tenant-bound.
- Same-origin valid token+cookie writes succeed (manual reading POST 201,
  site readings DELETE 200) while read-only GET routes ignore missing/
  cross-origin CSRF/Origin and still return own-tenant data.
- Reuse across tenants fails closed: a valid token with tenant A's cookie
  cannot delete tenant B's site readings (fixed 404, B untouched), and a CSRF
  token from a separate MiningService instance is rejected 403 even with a
  valid session cookie.
- Rejections return fixed JSON ``error`` + ``request_id`` bodies and fixed
  structured four-field stderr logs; synthetic data/tokens/paths never leak.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from contextlib import redirect_stderr

from corridor_lifeline.mining_server import MiningService

ACCESS_TOKEN = 'synthetic-a489-access-token-UNUSED-FOR-PILOT-AUTH-DO-NOT-LEAK'
EMAIL_A = 'synthetic.a489.alpha@example.invalid'
EMAIL_B = 'synthetic.a489.bravo@example.invalid'
PASSWORD_A = 'synthetic-a489-alpha-password-DO-NOT-LEAK'
PASSWORD_B = 'synthetic-a489-bravo-password-DO-NOT-LEAK'
TENANT_A_NAME = 'Synthetic A489 Tenant Alpha DO-NOT-LEAK'
TENANT_B_NAME = 'Synthetic A489 Tenant Bravo DO-NOT-LEAK'
SITE_A = 'synthetic-a489-site-alpha-DO-NOT-LEAK'
SITE_B = 'synthetic-a489-site-bravo-DO-NOT-LEAK'
NEW_SITE = 'synthetic-a489-site-created-DO-NOT-LEAK'
LEVEL_A = 185444
LEVEL_B = 221777
BURN = 4219
SAME_ORIGIN_MESSAGE = 'Same-origin authorization required. Reload the page.'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')


def reading_body(site_id, level):
    return {
        'site_id': site_id,
        'measured_at': '2024-01-01T00:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': BURN,
        'reserve_l': 50000,
    }


class PilotCSRFOriginGateTests(unittest.TestCase):
    def start_service(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name)
        service = MiningService(str(data_dir), ACCESS_TOKEN, pilot_only=True,
                                auth_iterations=1000)
        self.addCleanup(service.close)
        tenant_a = service.auth.create_tenant(TENANT_A_NAME)
        tenant_b = service.auth.create_tenant(TENANT_B_NAME)
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'member')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        service.pilot_store.insert_readings(
            tenant_a, [reading_body(SITE_A, LEVEL_A)], actor=EMAIL_A,
            source='manual')
        service.pilot_store.insert_readings(
            tenant_b, [reading_body(SITE_B, LEVEL_B)], actor=EMAIL_B,
            source='manual')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        port = server.server_port
        base = f'http://127.0.0.1:{port}'
        return data_dir, service, port, base, tenant_a, tenant_b

    def request(self, port, method, path, *, body=None, headers=None):
        """Return status, parsed body, headers, raw bytes and captured logs."""
        merged = dict(headers or {})
        raw_body = None
        if body is not None:
            raw_body = json.dumps(body).encode('utf-8')
            merged.setdefault('Content-Type', 'application/json')
        stderr = io.StringIO()
        connection = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            with redirect_stderr(stderr):
                connection.request(method, path, body=raw_body, headers=merged)
                response = connection.getresponse()
                raw = response.read()
                response_headers = {key: value for key, value in
                                    response.getheaders()}
                status = response.status
        finally:
            connection.close()
        ctype = response_headers.get('Content-Type', '')
        if 'json' in ctype and raw:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw.decode('utf-8', 'replace') if raw else ''
        logs = [json.loads(line) for line in stderr.getvalue().splitlines()
                if line.strip()]
        return status, payload, response_headers, raw, logs

    def csrf(self, port):
        status, payload, _, _, logs = self.request(
            port, 'GET', '/api/pilot/csrf', headers={'Origin': 'https://evil.example'})
        self.assertEqual(status, 200, payload)
        self.assertEqual(logs, [])
        self.assertRegex(payload['csrf_token'], r'^[A-Za-z0-9_-]{43}$')
        return payload['csrf_token']

    def login(self, port, base, token, email, password):
        status, payload, headers, raw, logs = self.request(
            port, 'POST', '/api/pilot/login',
            body={'email': email, 'password': password},
            headers={'Origin': base, 'X-AtlasIQ-Token': token})
        self.assertEqual(status, 200, payload)
        self.assertEqual(logs, [])
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_safe_403(self, status, payload, headers, raw, logs, *,
                         expected_error=SAME_ORIGIN_MESSAGE):
        self.assertEqual(status, 403, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_error)
        request_id = payload['request_id']
        self.assertRegex(request_id, REQUEST_ID_RE)
        self.assertEqual(headers['X-Request-ID'], request_id)
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(headers['X-Frame-Options'], 'DENY')
        self.assertEqual(headers['Server'], 'AtlasIQ')
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertEqual(len(logs), 1, logs)
        record = logs[0]
        self.assertEqual(set(record), {'request_id', 'route', 'status',
                                       'error_class'})
        self.assertEqual(record['request_id'], request_id)
        self.assertEqual(record['status'], 403)
        self.assertEqual(record['error_class'], 'Forbidden')
        return record

    def assert_no_leak(self, raw, headers, logs, *extra_forbidden):
        text = raw.decode('utf-8', 'replace')
        header_text = json.dumps(headers, sort_keys=True)
        log_text = json.dumps(logs, sort_keys=True)
        for forbidden in (
                ACCESS_TOKEN, EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                TENANT_A_NAME, TENANT_B_NAME, SITE_A, SITE_B, NEW_SITE,
                str(LEVEL_A), str(LEVEL_B), 'pilot.sqlite3', 'auth.sqlite3',
                'mining.sqlite3', 'Traceback', 'File "', 'corridor_lifeline/',
                'sqlite3.', 'DatabaseError', 'OperationalError', *extra_forbidden):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)
                self.assertNotIn(forbidden, header_text)
                self.assertNotIn(forbidden, log_text)

    def put_reading(self, port, token, cookie, *, origin, csrf_header=True,
                    site_id=NEW_SITE, level=LEVEL_A):
        headers = {'Cookie': cookie}
        if origin is not None:
            headers['Origin'] = origin
        if csrf_header:
            headers['X-AtlasIQ-Token'] = token
        return self.request(port, 'POST', '/api/pilot/readings',
                            body=reading_body(site_id, level), headers=headers)

    def test_missing_wrong_and_non_ascii_csrf_tokens_rejected_fixed_secret_free(self):
        data_dir, service, port, base, tenant_a, tenant_b = self.start_service()
        token = self.csrf(port)
        cookie_a = self.login(port, base, token, EMAIL_A, PASSWORD_A)
        cookie_b = self.login(port, base, token, EMAIL_B, PASSWORD_B)
        wrong_same_len = 'z' * len(token)
        wrong_short = 'short'
        wrong_long = token + 'x'
        wrong_non_ascii = 'é' * len(token)
        secret_like_wrong = 'SYNTHETIC-A489-WRONG-TOKEN-DO-NOT-LEAK'
        # Confirm seeded baseline.
        status, sessions, _, _, _ = self.request(
            port, 'GET', '/api/pilot/session', headers={'Cookie': cookie_a})
        self.assertEqual(status, 200)
        self.assertEqual(sessions['principal']['tenant_id'], tenant_a)
        for label, csrf_value in (
                ('missing', None), ('empty', ''), ('short', wrong_short),
                ('long', wrong_long), ('same-length-wrong', wrong_same_len),
                ('non-ascii', wrong_non_ascii), ('secret-like', secret_like_wrong)):
            for endpoint in ('POST', 'DELETE'):
                with self.subTest(label=label, endpoint=endpoint):
                    if endpoint == 'POST':
                        status, payload, headers, raw, logs = self.put_reading(
                            port, csrf_value, cookie_a, origin=base,
                            csrf_header=csrf_value is not None)
                    else:
                        headers_in = {'Cookie': cookie_a, 'Origin': base}
                        if csrf_value is not None:
                            headers_in['X-AtlasIQ-Token'] = csrf_value
                        status, payload, headers, raw, logs = self.request(
                            port, 'DELETE',
                            f'/api/pilot/sites/{SITE_A}/readings',
                            headers=headers_in)
                    self.assert_safe_403(status, payload, headers, raw, logs)
                    self.assert_no_leak(raw, headers, logs, token,
                                         wrong_same_len, wrong_non_ascii,
                                         secret_like_wrong)
        # No rejected write/delete changed state for either tenant.
        for cookie, expected_site, expected_level in (
                (cookie_a, SITE_A, LEVEL_A),
                (cookie_b, SITE_B, LEVEL_B)):
            status, sites, _, _, _ = self.request(
                port, 'GET', '/api/pilot/sites', headers={'Cookie': cookie})
            self.assertEqual(status, 200)
            self.assertEqual(sites['count'], 1)
            self.assertEqual(sites['items'][0]['site_id'], expected_site)
            status, readings, _, _, _ = self.request(
                port, 'GET', '/api/pilot/readings',
                headers={'Cookie': cookie})
            self.assertEqual(status, 200)
            self.assertEqual(readings['count'], 1)
            self.assertEqual(readings['items'][0]['fuel_level_l'],
                             expected_level)
            self.assertEqual(readings['items'][0]['site_id'], expected_site)
        self.assertNotIn(SITE_A, json.dumps(service.pilot_store.list_sites(tenant_b)))

    def test_cross_origin_origin_and_untrusted_host_rejected_fixed(self):
        data_dir, service, port, base, tenant_a, tenant_b = self.start_service()
        token = self.csrf(port)
        cookie_a = self.login(port, base, token, EMAIL_A, PASSWORD_A)
        bad_origins = (
            None, '', 'null', 'https://evil.example',
            base + '.evil.example', 'http://127.0.0.1:1',
            'http://localhost',
            f'{base}/', f'https://127.0.0.1:{port}',
        )
        for origin in bad_origins:
            with self.subTest(kind='origin', origin=origin):
                status, payload, headers, raw, logs = self.put_reading(
                    port, token, cookie_a, origin=origin)
                self.assert_safe_403(status, payload, headers, raw, logs)
                self.assert_no_leak(raw, headers, logs, token)
                self.assertEqual(logs[0]['route'], '/api/pilot/readings')
        # Valid Origin+token but untrusted Host is rejected before any write.
        status, payload, headers, raw, logs = self.request(
            port, 'POST', '/api/pilot/readings',
            body=reading_body(NEW_SITE, LEVEL_A),
            headers={'Cookie': cookie_a, 'Origin': base,
                     'X-AtlasIQ-Token': token, 'Host': 'evil.example'})
        record = self.assert_safe_403(status, payload, headers, raw, logs,
                                      expected_error='Host not allowed')
        self.assertEqual(record['route'], '/api/pilot/readings')
        self.assert_no_leak(raw, headers, logs, token)
        # Invalid Host on a DELETE also fails the combined same-origin check
        # before reaching tenant data; nothing was deleted.
        status, payload, headers, raw, logs = self.request(
            port, 'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            headers={'Cookie': cookie_a, 'Origin': base,
                     'X-AtlasIQ-Token': token, 'Host': 'evil.example'})
        self.assert_safe_403(status, payload, headers, raw, logs)
        self.assert_no_leak(raw, headers, logs, token)
        # Origin is checked (not Referer): spoofed/cross-site Referer cannot
        # rescue a bad Origin, and Referer is not required for a valid one.
        for referer in ('https://evil.example/path', None):
            with self.subTest(kind='bad-origin-referer', referer=referer):
                headers_in = {'Cookie': cookie_a, 'Origin': 'https://evil.example',
                              'X-AtlasIQ-Token': token}
                if referer is not None:
                    headers_in['Referer'] = referer
                status, payload, headers, raw, logs = self.request(
                    port, 'POST', '/api/pilot/readings',
                    body=reading_body(NEW_SITE, LEVEL_A), headers=headers_in)
                self.assert_safe_403(status, payload, headers, raw, logs)
                self.assert_no_leak(raw, headers, logs, token)
        # No rejected request stored or removed any reading.
        status, readings, _, _, _ = self.request(
            port, 'GET', '/api/pilot/readings', headers={'Cookie': cookie_a})
        self.assertEqual(status, 200)
        self.assertEqual(readings['count'], 1)
        self.assertEqual(readings['items'][0]['site_id'], SITE_A)
        self.assertEqual(readings['items'][0]['fuel_level_l'], LEVEL_A)

    def test_same_origin_valid_writes_succeed_and_read_routes_unaffected(self):
        data_dir, service, port, base, tenant_a, tenant_b = self.start_service()
        token = self.csrf(port)
        cookie_a = self.login(port, base, token, EMAIL_A, PASSWORD_A)
        # GET/read routes work without Origin/CSRF, and ignore cross-origin
        # Origin + a wrong CSRF header (read-only; no state change).
        for path, checks in (
                ('/api/pilot/session', {'principal'}),
                ('/api/pilot/sites', {'items', 'count'}),
                ('/api/pilot/readings', {'items', 'count'}),
                ('/api/pilot/audit', {'items', 'auth_entries'})):
            for headers_in in (
                    {'Cookie': cookie_a},
                    {'Cookie': cookie_a, 'Origin': 'https://evil.example',
                     'X-AtlasIQ-Token': 'wrong-token'}):
                with self.subTest(path=path, headers=headers_in):
                    status, payload, headers, raw, logs = self.request(
                        port, 'GET', path, headers=headers_in)
                    self.assertEqual(status, 200, payload)
                    self.assertEqual(logs, [])
                    self.assertTrue(checks <= set(payload))
                    self.assertIsNone(headers.get('Set-Cookie'))
                    self.assertEqual(headers['Cache-Control'], 'no-store')
                    body_text = raw.decode('utf-8', 'replace')
                    for secret in (ACCESS_TOKEN, PASSWORD_A, PASSWORD_B):
                        self.assertNotIn(secret, body_text)
                    self.assertNotIn('Set-Cookie', headers)
        status, readings, _, _, _ = self.request(
            port, 'GET', '/api/pilot/readings', headers={'Cookie': cookie_a})
        self.assertEqual((status, readings['count']), (200, 1))
        self.assertEqual(readings['items'][0]['site_id'], SITE_A)
        # GET CSRF bootstrap is public and Host-validated, unaffected by no Origin.
        status, csrf_payload, _, _, logs = self.request(
            port, 'GET', '/api/pilot/csrf')
        self.assertEqual((status, csrf_payload, logs),
                         (200, {'csrf_token': service.csrf}, []))
        for secret in (ACCESS_TOKEN, PASSWORD_A, PASSWORD_B, SITE_A, SITE_B):
            self.assertNotIn(secret, json.dumps(csrf_payload))
        # Valid same-origin POST manual reading succeeds with explicit Host.
        status, created, headers, raw, logs = self.request(
            port, 'POST', '/api/pilot/readings',
            body=reading_body(NEW_SITE, LEVEL_B),
            headers={'Host': f'127.0.0.1:{port}', 'Origin': base,
                     'X-AtlasIQ-Token': token, 'Cookie': cookie_a})
        self.assertEqual(status, 201, created)
        self.assertEqual(logs, [])
        self.assertEqual(created['reading']['tenant_id'], tenant_a)
        self.assertEqual(created['reading']['site_id'], NEW_SITE)
        self.assertEqual(created['reading']['fuel_level_l'], LEVEL_B)
        status, sites, _, _, _ = self.request(
            port, 'GET', '/api/pilot/sites', headers={'Cookie': cookie_a})
        self.assertEqual((status, sites['count']), (200, 2))
        self.assertEqual(sorted(item['site_id'] for item in sites['items']),
                         sorted([SITE_A, NEW_SITE]))
        # Valid same-origin DELETE removes only the new own-tenant site.
        status, deleted, headers, raw, logs = self.request(
            port, 'DELETE', f'/api/pilot/sites/{NEW_SITE}/readings',
            body={'confirm': NEW_SITE},
            headers={'Origin': base, 'X-AtlasIQ-Token': token,
                     'Cookie': cookie_a})
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted, {'status': 'deleted', 'site_id': NEW_SITE,
                                   'deleted_count': 1})
        self.assertRegex(headers['X-Request-ID'], REQUEST_ID_RE)
        self.assertEqual(logs, [])
        status, readings, _, _, _ = self.request(
            port, 'GET', '/api/pilot/readings', headers={'Cookie': cookie_a})
        self.assertEqual((status, readings['count']), (200, 1))
        self.assertEqual(readings['items'][0]['site_id'], SITE_A)
        # Localhost loopback Origin also works with its matching Host.
        status, created_local, _, _, logs = self.request(
            port, 'POST', '/api/pilot/readings',
            body=reading_body(NEW_SITE, LEVEL_A),
            headers={'Host': f'localhost:{port}',
                     'Origin': f'http://localhost:{port}',
                     'X-AtlasIQ-Token': token, 'Cookie': cookie_a})
        self.assertEqual(status, 201, created_local)
        self.assertEqual(logs, [])

    def test_cross_tenant_token_and_cookie_reuse_cannot_mutate_other_tenant(self):
        data_dir, service, port, base, tenant_a, tenant_b = self.start_service()
        token = self.csrf(port)
        cookie_a = self.login(port, base, token, EMAIL_A, PASSWORD_A)
        cookie_b = self.login(port, base, token, EMAIL_B, PASSWORD_B)
        # A valid service CSRF token is per-service, not a tenant credential;
        # with tenant A's cookie it still cannot read or delete tenant B's data.
        status, payload, headers, raw, logs = self.request(
            port, 'DELETE', f'/api/pilot/sites/{SITE_B}/readings',
            body={'confirm': SITE_B},
            headers={'Origin': base, 'X-AtlasIQ-Token': token,
                     'Cookie': cookie_a})
        self.assertEqual(status, 404, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], 'No ingested readings for this site')
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_leak(raw, headers, logs, token)
        # Tenant B's own site/reading is untouched and readable only by B.
        status, b_readings, _, _, _ = self.request(
            port, 'GET', '/api/pilot/readings', headers={'Cookie': cookie_b})
        self.assertEqual(status, 200)
        self.assertEqual(b_readings['count'], 1)
        self.assertEqual(b_readings['items'][0]['site_id'], SITE_B)
        self.assertEqual(b_readings['items'][0]['fuel_level_l'], LEVEL_B)
        status, cross_read, _, _, _ = self.request(
            port, 'GET', f'/api/pilot/readings/{b_readings["items"][0]["id"]}',
            headers={'Cookie': cookie_a})
        self.assertEqual(status, 404, cross_read)
        self.assertEqual({k: v for k, v in cross_read.items()
                          if k != 'request_id'},
                         {'error': 'Reading not found'})
        # A token minted by a separate MiningService instance (another tenant
        # workspace) is rejected 403 even with tenant A's valid session/Origin.
        other_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(other_tmp.cleanup)
        other_service = MiningService(other_tmp.name, ACCESS_TOKEN,
                                      pilot_only=True, auth_iterations=1000)
        self.addCleanup(other_service.close)
        other_token = other_service.csrf
        self.assertNotEqual(other_token, token)
        status, payload, headers, raw, logs = self.put_reading(
            port, other_token, cookie_a, origin=base)
        self.assert_safe_403(status, payload, headers, raw, logs)
        self.assert_no_leak(raw, headers, logs, token, other_token)
        # Still no tenant A/B state change from cross-tenant token attempts.
        for cookie, expected_site, expected_level in (
                (cookie_a, SITE_A, LEVEL_A),
                (cookie_b, SITE_B, LEVEL_B)):
            status, readings, _, _, _ = self.request(
                port, 'GET', '/api/pilot/readings',
                headers={'Cookie': cookie})
            self.assertEqual(status, 200)
            self.assertEqual(readings['count'], 1)
            self.assertEqual(readings['items'][0]['site_id'], expected_site)
            self.assertEqual(readings['items'][0]['fuel_level_l'],
                             expected_level)
        # Sanity check the test's token/cookie model: same-service CSRF token
        # alone never authenticates a read and the two sessions stay distinct.
        status, payload, _, _, _ = self.request(
            port, 'GET', '/api/pilot/session',
            headers={'X-AtlasIQ-Token': token})
        self.assertEqual(status, 401)
        self.assertNotIn('principal', payload)
        status_a, session_a, _, _, _ = self.request(
            port, 'GET', '/api/pilot/session', headers={'Cookie': cookie_a})
        status_b, session_b, _, _, _ = self.request(
            port, 'GET', '/api/pilot/session', headers={'Cookie': cookie_b})
        self.assertEqual((status_a, status_b), (200, 200))
        self.assertEqual(session_a['principal']['tenant_id'], tenant_a)
        self.assertEqual(session_b['principal']['tenant_id'], tenant_b)
        self.assertNotEqual(session_a['principal']['tenant_id'],
                            session_b['principal']['tenant_id'])


if __name__ == '__main__':
    unittest.main()

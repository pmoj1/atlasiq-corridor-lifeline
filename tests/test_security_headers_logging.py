"""A8: security headers, per-request IDs and privacy-safe structured error logs."""
from contextlib import redirect_stderr
import io
import json
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService, route_for_log

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
SECRETS = (
    'super-secret-cookie-value', 'super-secret-auth-token', 'super-secret-csrf-token',
    'super-secret-query-value', 'customer.private@example.com', 'super-secret-password-123',
    'rd_secret_customer_identifier', 'SecretSiteName', 'super-secret-boom',
)
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')


class _ServerBase(unittest.TestCase):
    def start(self, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        service = MiningService(tmp.name, TOKEN, auth_iterations=1000, **kwargs)
        self.addCleanup(service.close)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(stop)
        return service, server, f'http://127.0.0.1:{server.server_port}'

    def request(self, base, service, path, body=None, extra=None, cookie='', method=None):
        headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        request = Request(base + path, data=data, headers=headers,
                          method=method or ('POST' if body is not None else 'GET'))
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in content_type else raw
        return response.status, payload, response.headers

    def assert_common_security_headers(self, headers, *, hsts=False, frame='DENY'):
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        policy = headers.get('Permissions-Policy') or ''
        for feature in ('camera=()', 'microphone=()', 'geolocation=()', 'payment=()', 'usb=()'):
            self.assertIn(feature, policy)
        self.assertIn("default-src 'self'", headers.get('Content-Security-Policy') or '')
        self.assertEqual(headers.get('X-Frame-Options'), frame)
        self.assertRegex(headers.get('X-Request-ID') or '', REQUEST_ID)
        if hsts:
            parts = [part.strip() for part in (headers.get('Strict-Transport-Security') or '').split(';')]
            self.assertIn('max-age=31536000', parts)
            self.assertIn('includeSubDomains', parts)
            self.assertNotIn('preload', parts)
        else:
            self.assertIsNone(headers.get('Strict-Transport-Security'))


class SecurityHeadersRequestIDTests(_ServerBase):
    def test_headers_and_request_ids_on_pilot_legacy_and_public_surfaces(self):
        service, _, base = self.start()
        tenant = service.auth.create_tenant('Operator A')
        service.auth.create_user(tenant, 'a@example.com', PASSWORD_A, 'admin')
        status, _, headers = self.request(base, service, '/api/health')
        self.assertEqual(status, 200)
        self.assert_common_security_headers(headers)
        # Error responses include the same request_id in header and JSON body.
        status, payload, headers = self.request(base, service, '/api/pilot/session')
        self.assertEqual(status, 401)
        self.assert_common_security_headers(headers)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertIn('error', payload)
        for path in ('/api/mining/demo', '/api/v1/sites', '/office/', '/api/pilot/readings'):
            status, payload, headers = self.request(base, service, path)
            self.assertEqual(status, 401, path)
            self.assert_common_security_headers(headers, frame='SAMEORIGIN' if path.startswith('/office') else 'DENY')
            self.assertEqual(payload['request_id'], headers['X-Request-ID'], path)
        status, _, headers = self.request(base, service, '/')
        self.assertEqual(status, 200)
        self.assert_common_security_headers(headers)
        status, _, headers = self.request(base, service, '/assets/mining.js')
        self.assertEqual(status, 200)
        self.assert_common_security_headers(headers)

    def test_request_ids_are_unique_and_error_body_matches_header(self):
        service, _, base = self.start()
        ids = set()
        paths = ['/api/health', '/api/pilot/session', '/api/mining/demo',
                 '/api/pilot/session', '/api/health', '/assets/mining.js',
                 '/api/pilot/readings?limit=2', '/api/unknown']
        for path in paths:
            status, payload, headers = self.request(base, service, path)
            rid = headers.get('X-Request-ID')
            self.assertRegex(rid, REQUEST_ID, path)
            self.assertNotIn(rid, ids, path)
            ids.add(rid)
            if status >= 400:
                self.assertEqual(payload.get('request_id'), rid, path)
            else:
                self.assertNotIn('request_id', payload if isinstance(payload, dict) else {}, path)
        self.assertEqual(len(ids), len(paths))
        status, payload, headers = self.request(
            base, service, '/api/pilot/login', {'email': 'nobody@example.com', 'password': 'wrong-password'})
        self.assertEqual(status, 401)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])

    def test_hsts_only_when_https_public_origin_configured_and_pilot_only_keeps_headers(self):
        service, _, base = self.start(public_origin='https://atlasiq-test.onrender.com',
                                      pilot_only=True)
        production = {'Host': 'atlasiq-test.onrender.com'}
        status, payload, headers = self.request(base, service, '/api/health', extra=production)
        self.assertEqual(status, 200)
        self.assert_common_security_headers(headers, hsts=True)
        status, _, headers = self.request(base, service, '/', extra=production)
        self.assertEqual(status, 200)
        self.assert_common_security_headers(headers, hsts=True)
        status, payload, headers = self.request(base, service, '/api/pilot/session', extra=production)
        self.assertEqual(status, 401)
        self.assert_common_security_headers(headers, hsts=True)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        # Gated legacy surfaces are still 404 and now carry the same headers.
        for path in ('/office/', '/office/index.html', '/api/mining/demo', '/api/v1/sites',
                     '/api/v1/health/ready', '/api/login', '/evidence-replays', '/reroute-demo'):
            status, payload, headers = self.request(base, service, path, extra=production)
            self.assertEqual(status, 404, path)
            self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Not found'})
            self.assert_common_security_headers(headers, hsts=True,
                                                frame='SAMEORIGIN' if path.startswith('/office') else 'DENY')
            self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        # A plain-HTTP configured origin never receives HSTS.
        service.public_origin = 'http://pilot.example.test'
        for path in ('/api/health', '/api/pilot/session'):
            status, _, headers = self.request(base, service, path)
            self.assertIn(status, (200, 401), path)
            self.assert_common_security_headers(headers, hsts=False)

    def test_structured_error_logs_are_private_and_scoped(self):
        service, _, base = self.start()
        output = io.StringIO()
        with redirect_stderr(output):
            _, p_session, h_session = self.request(
                base, service, '/api/pilot/session',
                extra={'Cookie': 'atlasiq_pilot_session=super-secret-cookie-value',
                       'Authorization': 'Bearer super-secret-auth-token',
                       'X-AtlasIQ-Token': 'super-secret-csrf-token'})
            _, p_reading, h_reading = self.request(
                base, service,
                '/api/pilot/readings/rd_secret_customer_identifier?site_id=SecretSiteName&token=super-secret-query-value')
            _, p_login, h_login = self.request(
                base, service, '/api/pilot/login',
                {'email': 'customer.private@example.com', 'password': 'super-secret-password-123'})
            _, p_site, h_site = self.request(
                base, service,
                '/api/pilot/sites/SecretSiteName/runway?token=super-secret-query-value')
            _, p_body, h_body = self.request(
                base, service, '/api/pilot/readings',
                {'site_id': 'SecretSiteName', 'measured_at': '2026-12-19T06:00:00+08:00',
                 'tank_capacity_l': 500000, 'fuel_level_l': 185000, 'burn_lph': 4200,
                 'reserve_l': 50000, 'note': 'super-secret-query-value'})
            _, p_mining, h_mining = self.request(base, service, '/api/mining/demo')
        raw_log = output.getvalue()
        for secret in SECRETS:
            self.assertNotIn(secret, raw_log)
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), 6, raw_log)
        records = [json.loads(line) for line in lines]
        for record in records:
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], REQUEST_ID)
            self.assertIsInstance(record['status'], int)
            self.assertIsInstance(record['error_class'], str)
            self.assertTrue(record['error_class'])
        expected = {
            h_session['X-Request-ID']: ('/api/pilot/session', 401, p_session),
            h_reading['X-Request-ID']: ('/api/pilot/readings/{reading_id}', 401, p_reading),
            h_login['X-Request-ID']: ('/api/pilot/login', 401, p_login),
            h_site['X-Request-ID']: ('/api/pilot/sites/{site_id}/runway', 401, p_site),
            h_body['X-Request-ID']: ('/api/pilot/readings', 401, p_body),
            h_mining['X-Request-ID']: ('/api/mining/demo', 401, p_mining),
        }
        for record in records:
            route, status, payload = expected[record['request_id']]
            self.assertEqual(record['route'], route)
            self.assertEqual(record['status'], status)
            self.assertEqual(record['error_class'], 'AuthenticationRequired')
            self.assertEqual(payload['request_id'], record['request_id'])
        self.assertEqual(route_for_log('/api/v1/workflows/executions/exec-secret-999/stream'),
                         '/api/v1/workflows/executions/{execution_id}/stream')
        self.assertEqual(route_for_log('/api/health'), '/api/health')

    def test_unsupported_method_error_has_headers_request_id_and_log(self):
        service, _, base = self.start()
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, headers = self.request(base, service, '/api/health', method='PUT')
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('Allow'), 'GET')
        self.assert_common_security_headers(headers)
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertEqual(payload, {'error': 'Method not allowed', 'request_id': headers['X-Request-ID']})
        record = json.loads(output.getvalue().strip())
        self.assertEqual(record, {'request_id': headers['X-Request-ID'], 'route': '/api/health',
                                  'status': 405, 'error_class': 'MethodNotAllowed'})

    def test_unexpected_exception_is_500_with_request_id_and_safe_class_log(self):
        service, _, base = self.start()
        output = io.StringIO()
        with patch.object(service, 'pilot_principal', side_effect=RuntimeError('super-secret-boom')):
            with redirect_stderr(output):
                status, payload, headers = self.request(
                    base, service, '/api/pilot/session', cookie='atlasiq_pilot_session=anything')
        self.assertEqual(status, 500)
        self.assert_common_security_headers(headers)
        self.assertEqual(payload, {'error': 'Internal server error', 'request_id': headers['X-Request-ID']})
        record = json.loads(output.getvalue().strip())
        self.assertEqual(record, {'request_id': headers['X-Request-ID'], 'route': '/api/pilot/session',
                                  'status': 500, 'error_class': 'RuntimeError'})
        self.assertNotIn('super-secret-boom', output.getvalue())


class PilotLogRedactionTests(_ServerBase):
    """A23: unrecognised pilot paths must never leak IDs or query strings to logs."""

    def test_route_for_log_keeps_templates_and_redacts_unrecognised_paths(self):
        recognised = {
            '/api/health': '/api/health',
            '/api/pilot/login': '/api/pilot/login',
            '/api/pilot/logout': '/api/pilot/logout',
            '/api/pilot/session': '/api/pilot/session',
            '/api/pilot/sites': '/api/pilot/sites',
            '/api/pilot/readings': '/api/pilot/readings',
            '/api/pilot/readings/import': '/api/pilot/readings/import',
            '/api/pilot/readings/rd_fake123': '/api/pilot/readings/{reading_id}',
            '/api/pilot/audit': '/api/pilot/audit',
            '/api/pilot/export.csv': '/api/pilot/export.csv',
            '/api/pilot/sites/site-a/runway': '/api/pilot/sites/{site_id}/runway',
            '/api/pilot/sites/site-a/export.csv': '/api/pilot/sites/{site_id}/export.csv',
            '/api/pilot/sites/site-a/readings': '/api/pilot/sites/{site_id}/readings',
            '/api/v1/workflows/executions/exec-secret-999/stream':
                '/api/v1/workflows/executions/{execution_id}/stream',
            '/api/mining/demo': '/api/mining/demo',
            '/api/mining/jobs/secret-job-id': '/api/mining/jobs/{job_id}',
            '/api/mining/incidents/secret-incident-id/transition':
                '/api/mining/incidents/{incident_id}/transition',
            '/api/pilot/session?token=secret-query-value': '/api/pilot/session',
        }
        for path, expected in recognised.items():
            with self.subTest(path=path):
                self.assertEqual(route_for_log(path), expected)

        redacted = {
            '/api/pilot/sites/SECRET-SITE-ID/unknown':
                '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/sites/SECRET-SITE-ID/runway/extra':
                '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/sites/SECRET-SITE-ID/unknown?token=SECRET-QUERY':
                '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/readings/SECRET-READING-ID/extra':
                '/api/pilot/readings/{unmatched}',
            '/api/pilot/readings/SECRET-READING-ID/extra?token=SECRET-QUERY':
                '/api/pilot/readings/{unmatched}',
            '/api/pilot/unknown/SECRET-ID': '/api/pilot/{unmatched}',
            '/api/pilot/': '/api/pilot/{unmatched}',
            '/api/pilot/sites/SECRET-SITE-ID': '/api/pilot/sites/{unmatched}',
            '/api/unknown/SECRET-ID': '/api/{unmatched}',
            '/api/v1/workflows/executions/SECRET-EXEC/unknown':
                '/api/v1/workflows/executions/{execution_id}/{unmatched}',
            '/office/SECRET-ASSET': '/office/{asset}',
            '/assets/SECRET-ASSET': '/assets/{asset}',
            '/totally-unrecognised-SECRET': '/{unmatched}',
        }
        for path, expected in redacted.items():
            with self.subTest(path=path):
                result = route_for_log(path)
                self.assertEqual(result, expected)
                for secret in ('SECRET-SITE-ID', 'SECRET-READING-ID', 'SECRET-ID',
                               'SECRET-QUERY', 'SECRET-EXEC', 'SECRET-ASSET'):
                    self.assertNotIn(secret, result)

    def test_unrecognised_pilot_paths_do_not_leak_ids_or_queries_to_logs_or_json(self):
        service, _, base = self.start()
        tenant = service.auth.create_tenant('Operator Log')
        service.auth.create_user(tenant, 'pilot@example.com', PASSWORD_A, 'member')
        status, _, headers = self.request(
            base, service, '/api/pilot/login',
            {'email': 'pilot@example.com', 'password': PASSWORD_A}, cookie='')
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        secret_site = 'SECRET-SITE-ID-8172'
        secret_reading = 'rd_SECRET_READING_8172'
        secret_query = 'SECRET-QUERY-VALUE-8172'
        calls = [
            ('GET', f'/api/pilot/sites/{secret_site}/unknown?token={secret_query}', None, '', 401),
            ('GET', f'/api/pilot/readings/{secret_reading}/extra?token={secret_query}', None, '', 401),
            ('GET', f'/api/pilot/sites/{secret_site}/runway/extra?token={secret_query}', None, cookie, 404),
            ('POST', f'/api/pilot/sites/{secret_site}/unknown?token={secret_query}', {}, cookie, 404),
            ('DELETE', f'/api/pilot/sites/{secret_site}/unknown?token={secret_query}', {}, cookie, 404),
            ('POST', f'/api/pilot/readings/{secret_reading}/extra?token={secret_query}', {}, cookie, 404),
        ]
        output = io.StringIO()
        responses = []
        with redirect_stderr(output):
            for method, path, body, call_cookie, expected_status in calls:
                response = self.request(base, service, path, body=body,
                                        cookie=call_cookie, method=method)
                responses.append((method, path, body, call_cookie, expected_status, response))
        raw_log = output.getvalue()
        for secret in (secret_site, secret_reading, secret_query):
            self.assertNotIn(secret, raw_log)
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(calls), raw_log)
        records = [json.loads(line) for line in lines]
        expected_routes = [
            '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/readings/{unmatched}',
            '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/sites/{site_id}/{unmatched}',
            '/api/pilot/readings/{unmatched}',
        ]
        for record, route, call in zip(records, expected_routes, calls):
            self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['route'], route)
            self.assertEqual(record['status'], call[4])
            self.assertEqual(record['error_class'],
                             {401: 'AuthenticationRequired', 404: 'NotFound'}[call[4]])
        for method, path, body, call_cookie, expected_status, (status, payload, _headers) in responses:
            with self.subTest(method=method, path=path.split('?', 1)[0]):
                self.assertEqual(status, expected_status)
                self.assertIsInstance(payload, dict)
                self.assertNotIn('SECRET', json.dumps(payload))
                self.assertNotIn(secret_site, json.dumps(payload))
                self.assertNotIn(secret_reading, json.dumps(payload))
                self.assertNotIn(secret_query, json.dumps(payload))


if __name__ == '__main__':
    unittest.main()

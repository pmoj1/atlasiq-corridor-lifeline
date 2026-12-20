"""A83/A158 synthetic proof: GET /api/pilot/readings pagination/filter edges.

A83 (existing class below) covers no-side-effect property: invalid and boundary
GET pagination/filter requests (limit/offset 0, negative, max, over-max,
non-numeric, duplicate, overlong/control site_id) leave both tenants' readings,
sites, pilot/auth audit rows and both audit chains unchanged, including
persisted SQLite bytes.

A158 (new class appended below) covers the remaining unasserted honesty gaps
only: deterministic same-instant tie-break ordering across pages/site filters
(ORDER BY utc_instant DESC, rowid DESC), repeated-read stability, empty/past-end
shape, cross-tenant same-site/same-instant isolation, unsupported date-filter
behaviour, and full generic 422/401 error honesty for pagination queries (exact
body/headers/security headers/no Set-Cookie/no query/secret/tenant/site/stack/
temp-path leak/structured log).

Synthetic local temp SQLite/loopback only; no production changes.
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
from urllib.parse import quote

from corridor_lifeline.mining_server import MiningService, PERMISSIONS_POLICY

PASSWORD_A = 'correct-horse-A83-a'
PASSWORD_B = 'correct-horse-A83-b'
EMAIL_A = 'a83-a@example.invalid'
EMAIL_B = 'a83-b@example.invalid'
SITE_A = 'a83-site-a'
SITE_B = 'a83-site-b'


class PilotReadingsPaginationSideEffectTests(unittest.TestCase):
    def test_invalid_and_boundary_pagination_filter_requests_are_generic_and_side_effect_free(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name) / 'data'
        service = MiningService(str(data_dir), '', auth_iterations=1000)
        self.addCleanup(service.close)
        tenant_a = service.auth.create_tenant('Synthetic A83 Tenant A')
        tenant_b = service.auth.create_tenant('Synthetic A83 Tenant B')
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, principal_a = service.pilot_login(EMAIL_A, PASSWORD_A)
        token_b, principal_b = service.pilot_login(EMAIL_B, PASSWORD_B)
        for site_id, measured_at, level in (
            (SITE_A, '2024-01-01T06:00:00+00:00', 185000),
            (SITE_A, '2024-01-02T06:00:00+00:00', 175000),
            (SITE_B, '2024-01-03T06:00:00+00:00', 165000),
        ):
            result, status = service.pilot_add_reading(principal_a, {
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': level,
                'burn_lph': 4200, 'reserve_l': 50000,
            })
            self.assertEqual(status, 201, result)
        result, status = service.pilot_add_reading(principal_b, {
            'site_id': SITE_A, 'measured_at': '2024-01-01T06:00:00+00:00',
            'tank_capacity_l': 500000, 'fuel_level_l': 200000,
            'burn_lph': 4200, 'reserve_l': 50000,
        })
        self.assertEqual(status, 201, result)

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

        def get(path, cookie):
            connection = HTTPConnection('127.0.0.1', port, timeout=10)
            try:
                connection.request('GET', path, headers={'Cookie': cookie})
                response = connection.getresponse()
                raw = response.read()
                headers = {key: value for key, value in response.getheaders()}
                status = response.status
            finally:
                connection.close()
            payload = json.loads(raw.decode('utf-8')) if raw else None
            return status, payload, headers, raw.decode('utf-8')

        def logical_snapshot():
            return {
                'readings_a': service.pilot_store.export_readings(tenant_a),
                'readings_b': service.pilot_store.export_readings(tenant_b),
                'sites_a': service.pilot_store.list_sites(tenant_a),
                'sites_b': service.pilot_store.list_sites(tenant_b),
                'audit_a': service.pilot_store.list_audit(tenant_a, limit=500),
                'audit_b': service.pilot_store.list_audit(tenant_b, limit=500),
                'pilot_chain': service.pilot_store.verify_audit_chain(),
                'auth_chain': service.auth.verify_audit_chain(),
                'auth_a': service.auth.audit_for_tenant(tenant_a, 500),
                'auth_b': service.auth.audit_for_tenant(tenant_b, 500),
            }

        # Committed writes only; snapshots now include all sessions/audit rows.
        service.pilot_store._db.commit()
        service.auth._db.commit()
        pilot_path = data_dir / 'pilot.sqlite3'
        auth_path = data_dir / 'auth.sqlite3'
        logical_before = logical_snapshot()
        pilot_bytes_before = pilot_path.read_bytes()
        auth_bytes_before = auth_path.read_bytes()
        cookie_a = 'atlasiq_pilot_session=' + token_a
        cookie_b = 'atlasiq_pilot_session=' + token_b

        invalid_queries = (
            ('/api/pilot/readings?limit=0',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=-1',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=501',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=1000000',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=abc',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=1.5',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=1&limit=2',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?limit=%3Cscript%3E',
             422, 'Invalid limit; use an integer from 1 to 500'),
            ('/api/pilot/readings?offset=-1',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?offset=100001',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?offset=1000000',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?offset=abc',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?offset=1.5',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?offset=0&offset=1',
             422, 'Invalid offset; use an integer from 0 to 100000'),
            ('/api/pilot/readings?site_id=' + 's' * 129,
             404, 'Site not found'),
            ('/api/pilot/readings?site_id=%01',
             404, 'Site not found'),
        )
        for path, expected_status, expected_error in invalid_queries:
            with self.subTest(path=path[:80]):
                status, payload, headers, raw_text = get(path, cookie_a)
                self.assertEqual(status, expected_status, (path, payload))
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertEqual(payload['error'], expected_error)
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                self.assertNotIn('Set-Cookie', headers)
                self.assertNotIn('<script', raw_text)
                self.assertNotIn('items', payload)

        # Valid boundary/filter reads are also side-effect free and tenant-scoped.
        for path, cookie, tenant, expected_ids_len in (
            ('/api/pilot/readings?limit=1&offset=0', cookie_a, tenant_a, 1),
            ('/api/pilot/readings?limit=500&offset=100000', cookie_a, tenant_a, 0),
            (f'/api/pilot/readings?site_id={SITE_A}&limit=2&offset=1',
             cookie_a, tenant_a, 1),
            ('/api/pilot/readings?site_id=&limit=500', cookie_a, tenant_a, 3),
            ('/api/pilot/readings?limit=500', cookie_b, tenant_b, 1),
        ):
            with self.subTest(path=path):
                status, payload, _headers, _raw = get(path, cookie)
                self.assertEqual(status, 200, (path, payload))
                self.assertEqual(set(payload), {'items', 'count'})
                self.assertEqual(payload['count'], expected_ids_len)
                self.assertTrue(all(item['tenant_id'] == tenant
                                    for item in payload['items']))
                if f'site_id={SITE_A}' in path:
                    self.assertTrue(all(item['site_id'] == SITE_A
                                        for item in payload['items']))

        self.assertEqual(logical_snapshot(), logical_before)
        self.assertEqual(pilot_path.read_bytes(), pilot_bytes_before)
        self.assertEqual(auth_path.read_bytes(), auth_bytes_before)
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(service.auth.verify_audit_chain()['ok'])


class PilotReadingsPaginationHonestyTests(unittest.TestCase):
    """A158: unasserted pagination ordering/tie-break and error honesty gaps."""

    PASSWORD_A = 'correct-horse-A158-a'
    PASSWORD_B = 'correct-horse-A158-b'
    EMAIL_A = 'synthetic-a158-a@example.invalid'
    EMAIL_B = 'synthetic-a158-b@example.invalid'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, '', auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A158 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A158 Tenant B')
        self.service.auth.create_user(
            self.tenant_a, self.EMAIL_A, self.PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, self.EMAIL_B, self.PASSWORD_B, 'member')
        self.token_a, self.principal_a = self.service.pilot_login(
            self.EMAIL_A, self.PASSWORD_A)
        self.token_b, self.principal_b = self.service.pilot_login(
            self.EMAIL_B, self.PASSWORD_B)
        self.cookie_a = 'atlasiq_pilot_session=' + self.token_a
        self.cookie_b = 'atlasiq_pilot_session=' + self.token_b

        # Insertion order is known; all past timestamps. Three tenant-A rows
        # share the exact same UTC instant across differently formatted offsets
        # (two sites) so tie-break ordering can be proven across page boundaries.
        self.ids = []
        for site_id, measured_at, level in (
                ('site-a', '2026-12-18T00:00:00+08:00', 180000),
                ('site-a', '2026-12-17T22:00:00Z', 181000),
                ('site-b', '2026-12-18T06:00:00+08:00', 182000),
                ('site-a', '2026-12-17T22:00:00.000000+00:00', 183000),
                ('site-b', '2026-12-18T07:00:00+08:00', 184000)):
            result, status = self.service.pilot_add_reading(self.principal_a, {
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': level,
                'burn_lph': 4200, 'reserve_l': 50000,
            })
            self.assertEqual(status, 201, result)
            self.ids.append(result['reading']['id'])
        result_b, status_b = self.service.pilot_add_reading(self.principal_b, {
            'site_id': 'site-a', 'measured_at': '2026-12-17T22:00:00Z',
            'tank_capacity_l': 500000, 'fuel_level_l': 199000,
            'burn_lph': 4200, 'reserve_l': 50000,
        })
        self.assertEqual(status_b, 201, result_b)
        self.id_b = result_b['reading']['id']

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.port = self.server.server_port

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def get(self, path, cookie=None):
        if cookie is None:
            cookie = self.cookie_a
        headers = {'Cookie': cookie} if cookie else {}
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request('GET', path, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            headers_out = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        text = raw.decode('utf-8')
        payload = json.loads(text) if text else None
        return status, payload, headers_out, raw, text

    def assert_generic_pagination_error(self, response, output, *, expected_status,
                                        expected_error, expected_error_class):
        status, payload, headers, raw, text = response
        self.assertEqual(status, expected_status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_error)
        request_id = payload['request_id']
        self.assertRegex(request_id, re.compile(r'^[0-9a-f]{32}$'))
        self.assertEqual(request_id, headers.get('X-Request-ID'))
        self.assertEqual(headers.get('Content-Type'), 'application/json')
        self.assertEqual(headers.get('Content-Length'), str(len(raw)))
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertLess(len(raw), 512)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsNone(headers.get('Location'))
        self.assertIsNone(headers.get('Strict-Transport-Security'))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(headers.get('Permissions-Policy'), PERMISSIONS_POLICY)
        csp = headers.get('Content-Security-Policy') or ''
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        header_blob = '\n'.join(f'{key}: {value}' for key, value in headers.items())
        query_marker = 'S158-secret-query-marker-7c4e'
        for marker in (query_marker, self.PASSWORD_A, self.PASSWORD_B,
                       self.token_a, self.token_b, self.EMAIL_A, self.EMAIL_B,
                       self.tenant_a, self.tenant_b, self.id_b, *self.ids,
                       'site-a', 'site-b', self.tmp.name, 'sqlite',
                       'Traceback', 'File "', 'Exception', '/api/pilot',
                       '127.0.0.1', '<script'):
            if marker:
                self.assertNotIn(marker, text)
                self.assertNotIn(marker, header_blob)
        lines = [line for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(set(record),
                         {'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record, {
            'request_id': request_id, 'route': '/api/pilot/readings',
            'status': expected_status, 'error_class': expected_error_class,
        })
        log_line = lines[0]
        self.assertNotIn('?', log_line)
        for marker in (query_marker, self.PASSWORD_A, self.PASSWORD_B,
                       self.token_a, self.token_b, self.EMAIL_A, self.EMAIL_B,
                       self.tenant_a, self.tenant_b, self.id_b, *self.ids,
                       'site-a', 'site-b', self.tmp.name, 'sqlite',
                       'Traceback', 'File "', '<script'):
            if marker:
                self.assertNotIn(marker, log_line)

    def test_same_instant_tiebreak_ordering_is_stable_across_pages_and_filters(self):
        # Newest UTC first: ids[4] (site-b newest); then the three same-instant
        # rows by rowid DESC: ids[3], ids[2], ids[1]; then oldest ids[0].
        expected_full = [self.ids[4], self.ids[3], self.ids[2],
                         self.ids[1], self.ids[0]]
        status, full, headers, _raw, _text = self.get(
            '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200, full)
        self.assertEqual(set(full), {'items', 'count'})
        self.assertEqual(full['count'], 5)
        self.assertEqual([item['id'] for item in full['items']], expected_full)
        self.assertEqual({item['tenant_id'] for item in full['items']},
                         {self.tenant_a})
        self.assertNotIn(self.id_b, [item['id'] for item in full['items']])
        self.assertIsNone(headers.get('Set-Cookie'))
        # Repeated identical read is byte-for-byte deterministic in ordering.
        status, repeated, _headers, _raw, _text = self.get(
            '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in repeated['items']],
                         expected_full)

        # Walking limit=2 pages partitions the full order with no duplicates or
        # gaps, including across tie-break pairs (page boundary between ids[2]
        # and ids[1]).
        pages = []
        for offset in (0, 2, 4):
            status, page, _headers, _raw, _text = self.get(
                f'/api/pilot/readings?limit=2&offset={offset}')
            self.assertEqual(status, 200, (offset, page))
            self.assertEqual(set(page), {'items', 'count'})
            self.assertEqual(page['count'], len(page['items']))
            pages.append(page['items'])
        self.assertEqual([[item['id'] for item in page] for page in pages],
                         [expected_full[:2], expected_full[2:4],
                          expected_full[4:]])
        self.assertEqual([item['id'] for page in pages for item in page],
                         expected_full)
        # Past-end page is the exact empty shape.
        status, beyond, _headers, _raw, _text = self.get(
            '/api/pilot/readings?limit=2&offset=5')
        self.assertEqual(status, 200)
        self.assertEqual(beyond, {'items': [], 'count': 0})

        # Site filter preserves the same deterministic UTC/tie ordering.
        expected_site_a = [self.ids[3], self.ids[1], self.ids[0]]
        site_pages = []
        for offset in (0, 1, 2):
            status, page, _headers, _raw, _text = self.get(
                f'/api/pilot/readings?site_id=site-a&limit=1&offset={offset}')
            self.assertEqual(status, 200, (offset, page))
            self.assertEqual(page['count'], 1)
            self.assertTrue(all(item['site_id'] == 'site-a'
                                and item['tenant_id'] == self.tenant_a
                                for item in page['items']))
            site_pages.extend(page['items'])
        self.assertEqual([item['id'] for item in site_pages], expected_site_a)
        status, site_beyond, _headers, _raw, _text = self.get(
            '/api/pilot/readings?site_id=site-a&limit=1&offset=3')
        self.assertEqual(status, 200)
        self.assertEqual(site_beyond, {'items': [], 'count': 0})

        expected_site_b = [self.ids[4], self.ids[2]]
        status, site_b, _headers, _raw, _text = self.get(
            '/api/pilot/readings?site_id=site-b&limit=500')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in site_b['items']],
                         expected_site_b)

        # Tenant B sees only its own same-site/same-instant row; tenant A never
        # sees B's row/count and unknown site yields the generic empty shape.
        status, b_full, _headers, _raw, _text = self.get(
            '/api/pilot/readings?limit=500', cookie=self.cookie_b)
        self.assertEqual(status, 200, b_full)
        self.assertEqual([item['id'] for item in b_full['items']], [self.id_b])
        self.assertEqual(b_full['count'], 1)
        self.assertEqual({item['tenant_id'] for item in b_full['items']},
                         {self.tenant_b})
        self.assertNotIn(self.id_b, [item['id'] for item in full['items']])
        self.assertFalse({item['id'] for item in full['items']}
                         & {item['id'] for item in b_full['items']})
        status, b_site_a, _headers, _raw, _text = self.get(
            '/api/pilot/readings?site_id=site-a&limit=500',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, b_site_a)
        self.assertEqual([item['id'] for item in b_site_a['items']],
                         [self.id_b])
        self.assertEqual({item['tenant_id'] for item in b_site_a['items']},
                         {self.tenant_b})
        status, unknown_site, _headers, _raw, _text = self.get(
            '/api/pilot/readings?site_id=site-not-owned-by-a', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(unknown_site, {'items': [], 'count': 0})

        # Date filters are not a supported pagination parameter (OpenAPI has
        # only limit/offset/site_id; A45 asserts exact parameter set), so
        # date-like unknown query keys do not filter or cross tenant scope.
        status, date_like, _headers, _raw, _text = self.get(
            '/api/pilot/readings?measured_from=2099-01-01T00:00:00Z'
            '&measured_to=2099-01-02T00:00:00Z&limit=500')
        self.assertEqual(status, 200, date_like)
        self.assertEqual([item['id'] for item in date_like['items']],
                         expected_full)

    def test_invalid_pagination_params_generic_422_401_headers_log_no_leak(self):
        query_marker = 'S158-secret-query-marker-7c4e'
        cases = (
            (f'/api/pilot/readings?limit=0&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit=501&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit=abc&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit=1.5&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit=&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit=1&limit=2&token={query_marker}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit={quote(self.PASSWORD_A, safe="")}',
             422, 'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?limit='
             f'{quote("<script>" + query_marker, safe="")}', 422,
             'Invalid limit; use an integer from 1 to 500', 'ValidationError'),
            (f'/api/pilot/readings?offset=-1&token={query_marker}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            (f'/api/pilot/readings?offset=100001&token={query_marker}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            (f'/api/pilot/readings?offset=abc&token={query_marker}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            (f'/api/pilot/readings?offset=1.5&token={query_marker}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            (f'/api/pilot/readings?offset=0&offset=1&token={query_marker}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            (f'/api/pilot/readings?offset={quote(self.token_a, safe="")}', 422,
             'Invalid offset; use an integer from 0 to 100000', 'ValidationError'),
            ('/api/pilot/readings?site_id='
             + quote(query_marker + 's' * 129, safe='')
             + f'&token={query_marker}', 404, 'Site not found', 'NotFound'),
            (f'/api/pilot/readings?site_id=%01&token={query_marker}', 404,
             'Site not found', 'NotFound'),
        )
        for path, expected_status, expected_error, error_class in cases:
            with self.subTest(path=path[:90]):
                output = io.StringIO()
                with redirect_stderr(output):
                    response = self.get(path, cookie=self.cookie_a)
                self.assert_generic_pagination_error(
                    response, output, expected_status=expected_status,
                    expected_error=expected_error,
                    expected_error_class=error_class)

        # Unauthenticated invalid pagination queries keep 401 precedence with the
        # same generic/header/log honesty (no query or secret echo, no data).
        output = io.StringIO()
        with redirect_stderr(output):
            response = self.get(
                f'/api/pilot/readings?limit={quote(query_marker, safe="")}'
                f'&token={query_marker}', cookie='')
        self.assert_generic_pagination_error(
            response, output, expected_status=401,
            expected_error='Sign in with a pilot account to continue.',
            expected_error_class='AuthenticationRequired')


if __name__ == '__main__':
    unittest.main()

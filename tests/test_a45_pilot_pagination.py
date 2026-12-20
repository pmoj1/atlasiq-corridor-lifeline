"""A45: configurable pilot audit limit + bounded limit/offset pagination tests.

Synthetic/local loopback/temp SQLite only. Covers default behavior unchanged,
limit/offset slices for readings and audit, strict generic 422 validation with
hard caps, cross-tenant isolation/denials unchanged, and OpenAPI parity.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import quote

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import MAX_LIST_LIMIT, MAX_LIST_OFFSET

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A45-a'
PASSWORD_B = 'correct-horse-A45-b'
BASE_TIME = datetime(2024, 1, 1, tzinfo=timezone.utc)


def reading(site_id, index, level=185000):
    return {
        'site_id': site_id,
        'measured_at': (BASE_TIME + timedelta(seconds=index)).isoformat(),
        'tank_capacity_l': 500000, 'fuel_level_l': level,
        'burn_lph': 4200, 'reserve_l': 50000,
    }


class PaginationHTTPBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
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
        self.cookie_a = self.login('a@example.com', PASSWORD_A)
        self.cookie_b = self.login('b@example.com', PASSWORD_B)

    def request(self, method, path, *, cookie='', body=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            data = response.read()
            response_headers = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        parsed = json.loads(data.decode('utf-8')) if data else None
        return status, parsed, response_headers

    def login(self, email, password):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def get(self, path, cookie=None):
        return self.request('GET', path, cookie=self.cookie_a if cookie is None else cookie)

    def seed(self, tenant, email, *, count=0, site='site-a', start=0):
        readings = [reading(site, start + index) for index in range(count)]
        stored = []
        if readings:
            stored = self.service.pilot_store.insert_readings(
                tenant, readings, actor=email, source='manual')
        return [item['reading']['id'] for item in stored]


class A45PaginationTests(PaginationHTTPBase):
    def test_readings_limit_offset_slices_and_blank_site_id_behavior(self):
        ids_a = self.seed(self.tenant_a, 'a@example.com', count=4, site='site-a', start=0)
        ids_b = self.seed(self.tenant_a, 'a@example.com', count=3, site='site-b', start=10)
        # Newest first by measured_at: site-b rows (10,11,12) then site-a rows (0,1,2,3).
        full_ids = list(reversed(ids_b)) + list(reversed(ids_a))

        status, payload, _ = self.get('/api/pilot/readings')
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {'items', 'count'})
        self.assertEqual([item['id'] for item in payload['items']], full_ids)
        self.assertEqual(payload['count'], 7)

        status, payload, _ = self.get('/api/pilot/readings?limit=3')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in payload['items']], full_ids[:3])
        self.assertEqual(payload['count'], 3)

        status, payload, _ = self.get('/api/pilot/readings?limit=3&offset=2')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in payload['items']], full_ids[2:5])
        self.assertEqual(payload['count'], 3)

        status, payload, _ = self.get('/api/pilot/readings?offset=6&limit=500')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in payload['items']], full_ids[6:])
        self.assertEqual(payload['count'], 1)

        status, payload, _ = self.get('/api/pilot/readings?limit=10&offset=100')
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'items': [], 'count': 0})

        # limit=500/offset=0 is a valid boundary; offset=MAX_LIST_OFFSET parses and returns empty.
        for path in ('/api/pilot/readings?limit=500',
                     f'/api/pilot/readings?offset={MAX_LIST_OFFSET}'):
            status, payload, _ = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(set(payload), {'items', 'count'})
        status, payload, _ = self.get(f'/api/pilot/readings?offset={MAX_LIST_OFFSET}')
        self.assertEqual(payload, {'items': [], 'count': 0})

        # Site filter is tenant-scoped and combines with offset; blank site_id preserves
        # legacy behavior (treated as omitted / all own-tenant sites).
        status, payload, _ = self.get('/api/pilot/readings?site_id=site-a&limit=2&offset=1')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in payload['items']], list(reversed(ids_a))[1:3])
        self.assertEqual({item['site_id'] for item in payload['items']}, {'site-a'})
        status, blank_payload, _ = self.get('/api/pilot/readings?site_id=&limit=2')
        status2, no_site_payload, _ = self.get('/api/pilot/readings?limit=2')
        self.assertEqual((status, status2), (200, 200))
        self.assertEqual(blank_payload, no_site_payload)
        self.assertEqual([item['id'] for item in blank_payload['items']], full_ids[:2])

    def test_default_readings_100_and_audit_200_are_unchanged(self):
        ids = self.seed(self.tenant_a, 'a@example.com', count=105, site='site-a')
        for index in range(100):
            self.service.pilot_store.add_audit(
                self.tenant_a, 'a@example.com', 'data_export',
                entity_id='all', detail={'format': 'csv', 'row_count': 1, 'index': index})
        # Default readings: newest 100 of 105, same shape and order as before pagination.
        status, default_readings, _ = self.get('/api/pilot/readings')
        self.assertEqual(status, 200)
        self.assertEqual(set(default_readings), {'items', 'count'})
        self.assertEqual(default_readings['count'], 100)
        self.assertEqual([item['id'] for item in default_readings['items']],
                         list(reversed(ids))[:100])
        status, explicit_readings, _ = self.get('/api/pilot/readings?limit=100&offset=0')
        self.assertEqual(status, 200)
        self.assertEqual(explicit_readings, default_readings)
        principal_a = self.service.auth.resolve_session(self.cookie_a.split('=', 1)[1])
        service_payload, service_status = self.service.pilot_list_readings(principal_a)
        self.assertEqual((service_status, service_payload), (200, default_readings))

        # Default audit: latest 200 pilot audit items, latest 100 auth entries (fixed).
        status, default_audit, _ = self.get('/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(set(default_audit), {'items', 'auth_entries'})
        self.assertEqual(len(default_audit['items']), 200)
        self.assertEqual([item['id'] for item in default_audit['items']],
                         list(range(205, 5, -1)))
        auth_entries = self.service.auth.audit_for_tenant(self.tenant_a, 100)
        self.assertEqual(default_audit['auth_entries'], auth_entries)
        status, explicit_audit, _ = self.get('/api/pilot/audit?limit=200&offset=0')
        self.assertEqual(status, 200)
        self.assertEqual(explicit_audit, default_audit)
        service_audit, service_status = self.service.pilot_audit(principal_a)
        self.assertEqual((service_status, service_audit), (200, default_audit))
        # limit=500 returns all 205 pilot audit rows; auth_entries stays fixed.
        status, capped_audit, _ = self.get('/api/pilot/audit?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(len(capped_audit['items']), 205)
        self.assertEqual(capped_audit['items'][0]['id'], 205)
        self.assertEqual(capped_audit['items'][-1]['id'], 1)
        self.assertEqual(capped_audit['auth_entries'], auth_entries)

    def test_audit_limit_offset_honoured_and_auth_entries_unpaginated(self):
        self.seed(self.tenant_a, 'a@example.com', count=5, site='site-a')
        status, baseline, _ = self.get('/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in baseline['items']], [5, 4, 3, 2, 1])
        baseline_auth = baseline['auth_entries']
        self.assertTrue(baseline_auth)

        status, page1, _ = self.get('/api/pilot/audit?limit=2')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in page1['items']], [5, 4])
        status, page2, _ = self.get('/api/pilot/audit?limit=2&offset=2')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in page2['items']], [3, 2])
        status, page3, _ = self.get('/api/pilot/audit?limit=2&offset=4')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in page3['items']], [1])
        status, beyond, _ = self.get('/api/pilot/audit?limit=10&offset=5')
        self.assertEqual(status, 200)
        self.assertEqual(beyond['items'], [])
        status, max_offset, _ = self.get(f'/api/pilot/audit?offset={MAX_LIST_OFFSET}')
        self.assertEqual(status, 200)
        self.assertEqual(max_offset['items'], [])
        for payload in (page1, page2, page3, beyond, max_offset):
            self.assertEqual(payload['auth_entries'], baseline_auth)
        # Slices are disjoint/complete and maintain newest-first id ordering.
        self.assertEqual([item['id'] for item in page1['items'] + page2['items'] + page3['items']],
                         [5, 4, 3, 2, 1])

    def test_invalid_query_values_are_rejected_generically_without_echo(self):
        self.seed(self.tenant_a, 'a@example.com', count=1, site='site-a')
        bad_limits = ['0', '-1', '501', '1000000', 'abc', '1.5', '+5', '5%20', '',
                      '9999999999999', quote('<script>alert(1)</script>'),
                      '1&limit=2']
        bad_offsets = ['-1', '100001', '1000000', 'abc', '1.5', '+1', '0.0', '1%20', '',
                       '9999999999999', quote('<script>alert(1)</script>'), '0&offset=1']
        for endpoint in ('/api/pilot/readings', '/api/pilot/audit'):
            for raw in bad_limits:
                with self.subTest(endpoint=endpoint, limit=raw):
                    status, payload, headers = self.get(f'{endpoint}?limit={raw}')
                    self.assertEqual(status, 422, (endpoint, raw, payload))
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assertEqual(payload['error'],
                                     'Invalid limit; use an integer from 1 to 500')
                    self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                    self.assertNotIn('<script', json.dumps(payload))
            for raw in bad_offsets:
                with self.subTest(endpoint=endpoint, offset=raw):
                    status, payload, headers = self.get(f'{endpoint}?offset={raw}')
                    self.assertEqual(status, 422, (endpoint, raw, payload))
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assertEqual(
                        payload['error'],
                        f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}')
                    self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                    self.assertNotIn('<script', json.dumps(payload))
            # Valid boundaries accepted.
            for query in ('limit=1', 'limit=500', 'offset=0', f'offset={MAX_LIST_OFFSET}'):
                status, payload, _ = self.get(f'{endpoint}?{query}')
                self.assertEqual(status, 200, (endpoint, query, payload))
        # Invalid values are rejected only after authentication (existing 401 precedence).
        for endpoint in ('/api/pilot/readings?limit=abc', '/api/pilot/audit?offset=-1'):
            status, payload, _ = self.get(endpoint, cookie='')
            self.assertEqual(status, 401)
            self.assertIn('Sign in', payload['error'])

    def test_cross_tenant_isolation_and_denials_unchanged_with_pagination(self):
        ids_a = self.seed(self.tenant_a, 'a@example.com', count=3, site='shared-site', start=0)
        ids_b = self.seed(self.tenant_b, 'b@example.com', count=4, site='shared-site', start=10)
        # A's default/paginated readings only contain A rows.
        status, a_all, _ = self.get('/api/pilot/readings?limit=500&offset=0')
        self.assertEqual(status, 200)
        self.assertEqual({item['tenant_id'] for item in a_all['items']}, {self.tenant_a})
        self.assertEqual({item['id'] for item in a_all['items']}, set(ids_a))
        self.assertEqual(a_all['count'], 3)
        status, a_page, _ = self.get('/api/pilot/readings?limit=1&offset=2')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in a_page['items']], [ids_a[0]])
        # A site filter with same named site returns only A rows; B site name returns empty.
        status, a_site, _ = self.get('/api/pilot/readings?site_id=shared-site&limit=1&offset=1')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in a_site['items']], [ids_a[1]])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a for item in a_site['items']))
        status, foreign_site, _ = self.get('/api/pilot/readings?site_id=only-b-site')
        self.assertEqual(status, 200)
        self.assertEqual(foreign_site, {'items': [], 'count': 0})
        # B's rows are visible only to B and its pagination is independent.
        status, b_all, _ = self.get('/api/pilot/readings?limit=500&offset=0', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual({item['tenant_id'] for item in b_all['items']}, {self.tenant_b})
        self.assertEqual({item['id'] for item in b_all['items']}, set(ids_b))
        self.assertEqual(b_all['count'], 4)
        # Cross-tenant audit pagination never leaks B rows/actors/ids to A (or vice versa).
        for cookie, tenant, own_ids, other_ids in (
                (self.cookie_a, self.tenant_a, set(ids_a), set(ids_b)),
                (self.cookie_b, self.tenant_b, set(ids_b), set(ids_a))):
            for query in ('', '?limit=1', '?limit=500&offset=1', '?limit=2&offset=2'):
                status, audit, _ = self.get('/api/pilot/audit' + query, cookie=cookie)
                self.assertEqual(status, 200, (tenant, query, audit))
                blob = json.dumps(audit)
                for foreign in other_ids:
                    self.assertNotIn(foreign, blob)
                for item in audit['items']:
                    self.assertEqual(item['tenant_id'], tenant)
                for entry in audit['auth_entries']:
                    self.assertEqual(entry['tenant_id'], tenant)
                self.assertNotIn('b@example.com' if tenant == self.tenant_a else 'a@example.com', blob)
        # Existing foreign reading-ID denial remains 404 and does not expose ownership.
        status, payload, headers = self.get('/api/pilot/readings/' + ids_b[0])
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                         {'error': 'Reading not found'})
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        # Unauthenticated paginated list requests remain 401.
        for path in ('/api/pilot/readings?limit=1&offset=1', '/api/pilot/audit?limit=1&offset=1'):
            status, payload, _ = self.get(path, cookie='')
            self.assertEqual(status, 401)
            self.assertNotIn('items', payload)

    def test_openapi_pagination_parameters_match_runtime_bounds(self):
        spec = json.loads((Path(__file__).resolve().parents[1] / 'docs' / 'api' /
                           'pilot-openapi.json').read_text())
        def params(path):
            return {p['name']: p for p in spec['paths'][path]['get']['parameters']
                    if p['in'] == 'query'}
        readings = params('/api/pilot/readings')
        self.assertEqual(set(readings), {'limit', 'offset', 'site_id'})
        self.assertEqual(readings['limit']['schema'],
                         {'type': 'integer', 'default': 100, 'minimum': 1, 'maximum': MAX_LIST_LIMIT})
        self.assertEqual(readings['offset']['schema'],
                         {'type': 'integer', 'default': 0, 'minimum': 0, 'maximum': MAX_LIST_OFFSET})
        self.assertEqual(readings['site_id']['schema'],
                         {'type': 'string', 'maxLength': 128})
        audit = params('/api/pilot/audit')
        self.assertEqual(set(audit), {'limit', 'offset'})
        self.assertEqual(audit['limit']['schema'],
                         {'type': 'integer', 'default': 200, 'minimum': 1, 'maximum': MAX_LIST_LIMIT})
        self.assertEqual(audit['offset']['schema'],
                         {'type': 'integer', 'default': 0, 'minimum': 0, 'maximum': MAX_LIST_OFFSET})
        self.assertIn('auth_entries', audit['limit']['description'])
        self.assertIn('not paginated', audit['offset']['description'])
        self.assertIn('422', spec['paths']['/api/pilot/audit']['get']['responses'])
        self.assertIn('422', spec['paths']['/api/pilot/readings']['get']['responses'])
        self.assertEqual(spec['paths']['/api/pilot/audit']['get']['responses']['422']
                         ['content']['application/json']['schema']['$ref'],
                         '#/components/schemas/Error')


if __name__ == '__main__':
    unittest.main()

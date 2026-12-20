"""A83 synthetic proof: GET /api/pilot/readings pagination/filter edge queries
are bounded/generic and side-effect free.

Existing A45/A52/A55 tests cover limit/offset boundary acceptance/rejection,
generic 422 messages without echo, site_id tenant isolation, stable UTC
ordering across pages and OpenAPI parity. This focused test proves the
remaining no-side-effect property: invalid and boundary GET pagination/filter
requests (limit/offset 0, negative, max, over-max, non-numeric, duplicate,
overlong/control site_id) leave both tenants' readings, sites, pilot/auth
audit rows and both audit chains unchanged, including persisted SQLite bytes.
Synthetic local temp SQLite/loopback only; no production changes.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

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


if __name__ == '__main__':
    unittest.main()

"""A91 synthetic proof: pilot site lifecycle boundary gaps.

Existing tests already cover duplicate same-tenant site aggregation/cross-tenant
same-name isolation, exact site-reading deletion cascade/confirmation/audit/
cross-tenant generic 404/no orphan readings, and post-deletion runway/readings
responses. This focused file covers the remaining uncovered boundaries only:
- site create/update/rename/archive endpoints do not exist (only implicit site
  creation via validated readings and DELETE /sites/{site}/readings); wrong
  methods/routes return bounded generic JSON errors and mutate nothing;
- invalid site_id values on the only site-writing paths (manual reading create
  and mixed CSV import) return controlled 422 envelopes atomically with no
  partial write/audit/DB side effects and no raw invalid value echo.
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

PASSWORD = 'correct-horse-A91-password'
EMAIL = 'a91-operator@example.invalid'
SITE = 'synthetic-a91-site'


class PilotSiteLifecycleBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'data'
        self.service = MiningService(str(self.data_dir), '', auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.tenant = self.service.auth.create_tenant('Synthetic A91 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        token, self.principal = self.service.pilot_login(EMAIL, PASSWORD)
        self.assertTrue(token)
        self.cookie = 'atlasiq_pilot_session=' + token
        result, status = self.service.pilot_add_reading(self.principal, {
            'site_id': SITE,
            'measured_at': '2024-01-01T06:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        })
        self.assertEqual(status, 201, result)
        self.stored_id = result['reading']['id']
        self.service.pilot_store._db.commit()
        self.service.auth._db.commit()

    def request(self, method, path, *, body=None, raw=None, content_type='application/json'):
        headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
            'Cookie': self.cookie,
        }
        payload = None
        if raw is not None:
            payload = raw
            headers['Content-Type'] = content_type
        elif body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = content_type
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            raw_response = response.read()
            response_headers = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        parsed = json.loads(raw_response.decode('utf-8')) if raw_response else None
        return status, parsed, response_headers, raw_response.decode('utf-8')

    def snapshot(self):
        return {
            'readings': self.service.pilot_store.export_readings(self.tenant),
            'sites': self.service.pilot_store.list_sites(self.tenant),
            'audit': self.service.pilot_store.list_audit(self.tenant, limit=500),
            'pilot_chain': self.service.pilot_store.verify_audit_chain(),
            'auth_chain': self.service.auth.verify_audit_chain(),
            'auth_audit': self.service.auth.audit_for_tenant(self.tenant, 500),
        }

    def raw_bytes(self):
        return (
            (self.data_dir / 'pilot.sqlite3').read_bytes(),
            (self.data_dir / 'auth.sqlite3').read_bytes(),
        )

    def test_site_create_update_rename_archive_endpoints_absent_generic_no_side_effects(self):
        before_logical = self.snapshot()
        before_bytes = self.raw_bytes()
        # No site create/update/rename/archive API exists (sites are implicit
        # from validated readings; only GET /sites and DELETE /sites/{id}/readings).
        cases = (
            ('POST', '/api/pilot/sites', {'site_id': 'synthetic-new-site'},
             404, 'Not found'),
            ('PUT', '/api/pilot/sites/' + SITE, {'site_id': 'synthetic-renamed'},
             501, 'Method not allowed'),
            ('PATCH', '/api/pilot/sites/' + SITE,
             {'site_id': '=SUM(1)', 'weather': 'bad'}, 501, 'Method not allowed'),
            ('DELETE', '/api/pilot/sites/' + SITE, {'confirm': SITE},
             404, 'Not found'),
            ('POST', f'/api/pilot/sites/{SITE}/rename', {'site_id': 'synthetic-renamed'},
             404, 'Not found'),
            ('POST', f'/api/pilot/sites/{SITE}/archive', {'archived': True},
             404, 'Not found'),
            ('DELETE', f'/api/pilot/sites/{SITE}/archive', {'confirm': SITE},
             404, 'Not found'),
            ('POST', f'/api/pilot/sites/{SITE}/readings',
             {'site_id': 'synthetic-new-site'}, 404, 'Not found'),
        )
        for method, path, body, expected_status, expected_error in cases:
            with self.subTest(method=method, path=path):
                status, payload, headers, raw_text = self.request(method, path, body=body)
                self.assertEqual(status, expected_status, (method, path, payload))
                self.assertIsInstance(payload, dict)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertEqual(payload['error'], expected_error)
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                self.assertNotIn('Set-Cookie', headers)
                self.assertNotIn(SITE, raw_text)
                self.assertNotIn('synthetic-new-site', raw_text)
                self.assertNotIn('synthetic-renamed', raw_text)
                self.assertNotIn('=SUM(1)', raw_text)
                self.assertNotIn('<', raw_text)
        self.assertEqual(self.snapshot(), before_logical)
        self.assertEqual(self.raw_bytes(), before_bytes)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_invalid_site_ids_reject_422_atomically_on_manual_and_mixed_csv(self):
        before_readings = self.service.pilot_store.export_readings(self.tenant)
        before_sites = self.service.pilot_store.list_sites(self.tenant)
        before_audit = self.service.pilot_store.list_audit(self.tenant, limit=500)
        before_auth_audit = self.service.auth.audit_for_tenant(self.tenant, 500)
        invalid_site_ids = (
            '',
            's' * 129,
            '=SUM(1)',
            ' +cmd',
            '@cmd',
            '-cmd',
            "=HYPERLINK(\"http://evil.invalid\")",
            'site\tcontrol',
            'site\x7fdelete',
        )
        base_body = {
            'measured_at': '2024-01-02T06:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 180000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        for bad_site in invalid_site_ids:
            with self.subTest(bad_site=bad_site):
                status, payload, headers, raw_text = self.request(
                    'POST', '/api/pilot/readings',
                    body={**base_body, 'site_id': bad_site})
                self.assertEqual(status, 422, payload)
                self.assertEqual(set(payload), {'error', 'errors', 'request_id'})
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                self.assertFalse(headers.get('Set-Cookie'))
                self.assertIsInstance(payload['errors'], list)
                self.assertTrue(payload['errors'])
                self.assertTrue(any('site_id' in message for message in payload['errors']))
                if bad_site and len(bad_site) <= 40:
                    self.assertNotIn(bad_site, raw_text)

        # Mixed valid + invalid-site CSV: atomic 422, valid row is not stored
        # and no raw formula/control site id is echoed.
        csv_header = 'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed'
        csv_text = '\n'.join([
            csv_header,
            f'synthetic-valid-row,2024-01-02T06:00:00+00:00,500000,180000,4200,50000,,,',
            f'=SUM(1),2024-01-02T07:00:00+00:00,500000,175000,4200,50000,,,',
            f'{"s" * 129},2024-01-02T08:00:00+00:00,500000,170000,4200,50000,,,',
        ]) + '\n'
        status, payload, headers, raw_text = self.request(
            'POST', '/api/pilot/readings/import', raw=csv_text.encode('utf-8'),
            content_type='text/csv')
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload), {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'], 'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertFalse(headers.get('Set-Cookie'))
        self.assertEqual([item['row'] for item in payload['row_errors']], [3, 4])
        self.assertTrue(all('site_id' in message
                            for item in payload['row_errors']
                            for message in item['errors']))
        self.assertNotIn('=SUM(1)', raw_text)
        self.assertNotIn('synthetic-valid-row', raw_text)

        # No partial site/reading write: original stored reading/site unchanged.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant),
                         before_readings)
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant), before_sites)
        self.assertEqual([site['site_id'] for site in
                          self.service.pilot_store.list_sites(self.tenant)], [SITE])
        self.assertEqual(self.service.pilot_store.list_readings(self.tenant, SITE)[0]['id'],
                         self.stored_id)
        self.assertEqual(self.service.auth.audit_for_tenant(self.tenant, 500),
                         before_auth_audit)
        # Rejected mutations are audited per existing A27 policy with bounded
        # non-sensitive detail (no raw site value/partial reading payload).
        audit_after = self.service.pilot_store.list_audit(self.tenant, limit=500)
        new_audit = audit_after[:len(audit_after) - len(before_audit)]
        self.assertEqual(len(new_audit), len(invalid_site_ids) + 1)
        self.assertEqual(
            [item['action'] for item in reversed(new_audit)],
            ['reading_rejected'] * len(invalid_site_ids) + ['csv_import_rejected'])
        for item in new_audit:
            self.assertEqual(item['tenant_id'], self.tenant)
            self.assertIsNone(item['entity_id'])
            self.assertLessEqual(set(item['detail']), {'reason', 'count'})
        self.assertEqual(new_audit[0]['detail'], {'reason': 'row_errors', 'count': 2})
        audit_blob = json.dumps(audit_after)
        for bad_site in ('=SUM(1)', 'synthetic-valid-row', 's' * 129):
            self.assertNotIn(bad_site, audit_blob)
        self.assertEqual(audit_after[len(new_audit):], before_audit)
        raw_pilot = (self.data_dir / 'pilot.sqlite3').read_bytes()
        self.assertNotIn(b'=SUM(1)', raw_pilot)
        self.assertNotIn(b'synthetic-valid-row', raw_pilot)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

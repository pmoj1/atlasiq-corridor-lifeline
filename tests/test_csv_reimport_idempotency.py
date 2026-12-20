"""A49 backend tests: duplicate CSV re-import idempotency for pilot readings.

Synthetic local temp SQLite only. Proves exact duplicate rows (same tenant,
site, instant and values) are skipped on re-import, genuinely different rows at
the same timestamp still follow existing import rules, cross-tenant isolation
is unchanged, runway is unchanged by duplicate re-import, and the audit trail
records the skipped duplicates honestly.
"""
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService


class CsvReimportIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, '', auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A49 Tenant A')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, 'operator-a@example.invalid', 'synthetic-pass-A1', 'member')
        self.principal_a = {
            'tenant_id': self.tenant_a, 'user_id': self.user_a,
            'email': 'operator-a@example.invalid', 'role': 'member',
        }
        self.tenant_b = self.service.auth.create_tenant('Synthetic A49 Tenant B')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, 'operator-b@example.invalid', 'synthetic-pass-B1', 'member')
        self.principal_b = {
            'tenant_id': self.tenant_b, 'user_id': self.user_b,
            'email': 'operator-b@example.invalid', 'role': 'member',
        }

    @staticmethod
    def row(site_id, measured_at, level=185000, capacity=500000, burn=4200,
            reserve=50000, next_at='', next_l='', confirmed=''):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            next_at, next_l, confirmed))

    @classmethod
    def csv_text(cls, rows):
        return '\n'.join([','.join(TEMPLATE_HEADER), *rows]) + '\n'

    def import_csv(self, principal, text):
        return self.service.pilot_import_csv(principal, text)

    def readings(self, tenant, site_id=None):
        return self.service.pilot_store.list_readings(tenant, site_id, limit=500)

    def audit(self, tenant):
        return self.service.pilot_store.list_audit(tenant, limit=500)

    def test_reimport_same_csv_skips_duplicates_and_reports_rows(self):
        text = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-b', '2026-12-18T07:00:00+08:00', level=100000,
                     burn=3000, reserve=40000),
        ])
        first, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, first)
        self.assertEqual(first['imported'], 2)
        self.assertEqual(first['duplicates'], [])
        self.assertEqual(len(first['readings']), 2)
        self.assertEqual(first['sites'], ['site-a', 'site-b'])
        first_by_site = {item['site_id']: item for item in first['readings']}
        first_ids = {site: item['id'] for site, item in first_by_site.items()}
        first_imported_at = {item['id']: item['imported_at'] for item in first['readings']}

        # A duplicate re-import is accepted as a processed CSV but inserts nothing.
        second, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(second['readings'], [])
        self.assertEqual(second['sites'], [])
        self.assertEqual(second['row_errors'], [])
        self.assertEqual(second['duplicates'], [
            {'row': 2, 'site_id': 'site-a',
             'measured_at': '2026-12-18T06:00:00+08:00',
             'existing_reading_id': first_ids['site-a']},
            {'row': 3, 'site_id': 'site-b',
             'measured_at': '2026-12-18T07:00:00+08:00',
             'existing_reading_id': first_ids['site-b']},
        ])
        stored = self.readings(self.tenant_a)
        self.assertEqual(len(stored), 2)
        self.assertEqual({item['id'] for item in stored}, set(first_ids.values()))
        self.assertEqual({item['id']: item['imported_at'] for item in stored},
                         first_imported_at)
        sites = self.service.pilot_store.list_sites(self.tenant_a)
        self.assertEqual([(item['site_id'], item['reading_count']) for item in sites],
                         [('site-a', 1), ('site-b', 1)])

        # Audit trail: original per-reading rows only once, plus one honest summary.
        audit_rows = self.audit(self.tenant_a)
        actions = [item['action'] for item in audit_rows]
        self.assertEqual(actions.count('reading_csv_import'), 2)
        self.assertEqual(actions.count('csv_import_duplicates_skipped'), 1)
        summary = next(item for item in audit_rows
                       if item['action'] == 'csv_import_duplicates_skipped')
        self.assertIsNone(summary['entity_id'])
        self.assertEqual(summary['tenant_id'], self.tenant_a)
        self.assertEqual(summary['actor'], 'operator-a@example.invalid')
        self.assertEqual(summary['detail'], {
            'imported': 0,
            'duplicates': 2,
            'duplicate_rows': second['duplicates'],
        })
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_duplicate_import_leaves_runway_reading_count_and_existing_ids_unchanged(self):
        text = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-a', '2026-12-18T07:00:00+08:00', level=175000),
        ])
        first, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, first)
        before_runway, status = self.service.pilot_runway(self.principal_a, 'site-a')
        self.assertEqual(status, 200, before_runway)
        before_sites = self.service.pilot_store.list_sites(self.tenant_a)
        before_audit_count = len(self.audit(self.tenant_a))
        before_readings = self.readings(self.tenant_a, 'site-a')

        second, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(len(second['duplicates']), 2)

        after_runway, status = self.service.pilot_runway(self.principal_a, 'site-a')
        self.assertEqual(status, 200, after_runway)
        before_runway.pop('as_of')  # wall-clock response timestamp, not reading state
        after_runway.pop('as_of')
        self.assertEqual(after_runway, before_runway)
        self.assertEqual(after_runway['runway']['hours_to_reserve'], 29.76)
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), before_sites)
        self.assertEqual(self.readings(self.tenant_a, 'site-a'), before_readings)
        audit_rows = self.audit(self.tenant_a)
        self.assertEqual(len(audit_rows), before_audit_count + 1)
        self.assertEqual(audit_rows[0]['action'], 'csv_import_duplicates_skipped')
        self.assertEqual(audit_rows[0]['detail']['imported'], 0)
        self.assertEqual(audit_rows[0]['detail']['duplicates'], 2)

    def test_partial_overlap_imports_new_rows_and_different_same_timestamp_row_imports(self):
        initial = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-b', '2026-12-18T07:00:00+08:00', level=100000),
        ])
        first, status = self.import_csv(self.principal_a, initial)
        self.assertEqual(status, 201, first)
        existing_site_a = next(item for item in first['readings']
                               if item['site_id'] == 'site-a')

        # One exact duplicate + one genuinely new row.
        partial = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-b', '2026-12-18T08:00:00+08:00', level=120000),
        ])
        second, status = self.import_csv(self.principal_a, partial)
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 1)
        self.assertEqual([item['site_id'] for item in second['readings']], ['site-b'])
        self.assertEqual(second['sites'], ['site-b'])
        self.assertEqual(second['duplicates'], [{
            'row': 2, 'site_id': 'site-a',
            'measured_at': '2026-12-18T06:00:00+08:00',
            'existing_reading_id': existing_site_a['id'],
        }])
        self.assertEqual(len(self.readings(self.tenant_a)), 3)
        summary = next(item for item in self.audit(self.tenant_a)
                       if item['action'] == 'csv_import_duplicates_skipped')
        self.assertEqual(summary['detail']['imported'], 1)
        self.assertEqual(summary['detail']['duplicates'], 1)
        self.assertEqual(summary['detail']['duplicate_rows'], second['duplicates'])

        # Same tenant/site/timestamp but different values is NOT an exact
        # duplicate: existing rules still import it (tie-break picks newer row).
        different = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=150000),
        ])
        third, status = self.import_csv(self.principal_a, different)
        self.assertEqual(status, 201, third)
        self.assertEqual(third['imported'], 1)
        self.assertEqual(third['duplicates'], [])
        self.assertEqual(len(third['readings']), 1)
        self.assertEqual(third['readings'][0]['fuel_level_l'], 150000.0)
        same_site = self.readings(self.tenant_a, 'site-a')
        self.assertEqual(len(same_site), 2)
        self.assertEqual({item['measured_at'] for item in same_site},
                         {'2026-12-18T06:00:00+08:00'})
        self.assertEqual({item['fuel_level_l'] for item in same_site},
                         {185000.0, 150000.0})
        self.assertEqual(same_site[0]['id'], third['readings'][0]['id'])

    def test_timezone_equivalent_exact_duplicate_is_skipped(self):
        first, status = self.import_csv(self.principal_a, self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
        ]))
        self.assertEqual(status, 201, first)
        second, status = self.import_csv(self.principal_a, self.csv_text([
            self.row('site-a', '2026-12-17T22:00:00+00:00', level='185000.0'),
        ]))
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(second['duplicates'], [{
            'row': 2, 'site_id': 'site-a',
            'measured_at': '2026-12-17T22:00:00+00:00',
            'existing_reading_id': first['readings'][0]['id'],
        }])
        self.assertEqual(len(self.readings(self.tenant_a)), 1)

    def test_cross_tenant_same_csv_rows_are_inserted_per_tenant_and_isolated(self):
        text = self.csv_text([
            self.row('shared-site', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('shared-site', '2026-12-18T07:00:00+08:00', level=175000),
        ])
        first_a, status_a = self.import_csv(self.principal_a, text)
        first_b, status_b = self.import_csv(self.principal_b, text)
        self.assertEqual((status_a, status_b), (201, 201))
        self.assertEqual(first_a['imported'], 2)
        self.assertEqual(first_b['imported'], 2)
        self.assertEqual(first_a['duplicates'], [])
        self.assertEqual(first_b['duplicates'], [])
        ids_a = {item['id'] for item in first_a['readings']}
        ids_b = {item['id'] for item in first_b['readings']}
        self.assertTrue(ids_a.isdisjoint(ids_b))
        self.assertEqual({item['tenant_id'] for item in first_a['readings']}, {self.tenant_a})
        self.assertEqual({item['tenant_id'] for item in first_b['readings']}, {self.tenant_b})

        # A's re-import only dedupes against A; B's rows do not cause A skips or leaks.
        second_a, status_a = self.import_csv(self.principal_a, text)
        second_b, status_b = self.import_csv(self.principal_b, text)
        self.assertEqual((status_a, status_b), (201, 201))
        self.assertEqual(second_a['imported'], 0)
        self.assertEqual(second_b['imported'], 0)
        self.assertEqual({item['existing_reading_id'] for item in second_a['duplicates']},
                         ids_a)
        self.assertEqual({item['existing_reading_id'] for item in second_b['duplicates']},
                         ids_b)
        self.assertEqual({item['tenant_id'] for item in self.readings(self.tenant_a)},
                         {self.tenant_a})
        self.assertEqual({item['tenant_id'] for item in self.readings(self.tenant_b)},
                         {self.tenant_b})
        self.assertEqual(len(self.readings(self.tenant_a)), 2)
        self.assertEqual(len(self.readings(self.tenant_b)), 2)
        for tenant, forbidden in ((self.tenant_a, ids_b), (self.tenant_b, ids_a)):
            audit_blob = repr(self.audit(tenant))
            for reading_id in forbidden:
                self.assertNotIn(reading_id, audit_blob)

    def test_duplicate_reimport_succeeds_at_reading_cap_without_extra_reading_rows(self):
        self.service.pilot_store.max_readings_per_tenant = 2
        text = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-b', '2026-12-18T07:00:00+08:00', level=100000),
        ])
        first, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, first)
        self.assertEqual(first['imported'], 2)
        second, status = self.import_csv(self.principal_a, text)
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(len(second['duplicates']), 2)
        self.assertEqual(len(self.readings(self.tenant_a)), 2)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_concurrent_identical_imports_insert_each_row_once(self):
        text = self.csv_text([
            self.row('site-a', '2026-12-18T06:00:00+08:00', level=185000),
            self.row('site-b', '2026-12-18T07:00:00+08:00', level=100000),
        ])

        def import_once(_index):
            return self.import_csv(self.principal_a, text)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(import_once, range(2)))
        for result, status in outcomes:
            self.assertEqual(status, 201, result)
        self.assertEqual(sorted(result['imported'] for result, _ in outcomes), [0, 2])
        self.assertEqual(sorted(len(result['duplicates']) for result, _ in outcomes), [0, 2])
        self.assertEqual(len(self.readings(self.tenant_a)), 2)
        audit_rows = self.audit(self.tenant_a)
        self.assertEqual([row['action'] for row in audit_rows].count('reading_csv_import'), 2)
        self.assertEqual([row['action'] for row in audit_rows].count(
            'csv_import_duplicates_skipped'), 1)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

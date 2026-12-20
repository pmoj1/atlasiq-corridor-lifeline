"""A63 synthetic proof: pilot DB schema migration and restart persistence.

Synthetic local temp SQLite only. Proves closing/reopening the real
``MiningService`` on the same data dir preserves all tenant/site/reading/audit
data, runway output and both audit hash chains exactly; repeated schema
init/migration on existing databases is idempotent with no data loss/duplicate
schema objects/errors; and a reopened current-schema DB still enforces
cross-tenant isolation.
"""
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import TenantAuthStore

EMAIL_A = 'a63-synthetic-a@example.invalid'
EMAIL_B = 'a63-synthetic-b@example.invalid'
PASSWORD_A = 'correct-horse-A63-a'
PASSWORD_B = 'correct-horse-A63-b'
SITE_A = 'synthetic-a63-site-a'
SITE_B = 'synthetic-a63-shared'
TABLES = ('pilot_readings', 'pilot_audit', 'tenants', 'users', 'sessions', 'auth_audit')


def reading_body(site_id, measured_at, fuel_level_l):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': fuel_level_l,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotRestartPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'synthetic-data'

    def new_service(self):
        return MiningService(str(self.data_dir), '', auth_iterations=1000)

    @staticmethod
    def create_identity(service, name, email, password, role='admin'):
        tenant = service.auth.create_tenant(name)
        user_id = service.auth.create_user(tenant, email, password, role)
        return tenant, user_id

    @staticmethod
    def database_snapshot(path):
        """Read-only exact snapshot of schema objects and all pilot/auth rows."""
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            objects = db.execute(
                'SELECT type, name, tbl_name, sql FROM sqlite_master'
                ' ORDER BY type, name').fetchall()
            tables = {}
            columns = {}
            for table in TABLES:
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,)).fetchone()
                if not exists:
                    continue
                tables[table] = db.execute(
                    f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                columns[table] = db.execute(f'PRAGMA table_info("{table}")').fetchall()
            return {'objects': objects, 'tables': tables, 'columns': columns}

    def test_server_restart_preserves_data_runway_and_both_audit_chains(self):
        service = self.new_service()
        try:
            tenant, user_id = self.create_identity(
                service, 'Synthetic A63 Tenant A', EMAIL_A, PASSWORD_A)
            token, principal = service.pilot_login(EMAIL_A, PASSWORD_A)
            self.assertTrue(token)
            self.assertEqual(principal, {
                'user_id': user_id, 'tenant_id': tenant,
                'email': EMAIL_A, 'role': 'admin'})
            stored_ids = []
            for site_id, measured_at, level in (
                (SITE_A, '2024-01-01T06:00:00+08:00', 185000),
                (SITE_A, '2024-01-02T07:00:00+08:00', 160000),
                ('synthetic-a63-site-b', '2024-01-01T08:00:00+08:00', 120000),
            ):
                result, status = service.pilot_add_reading(
                    principal, reading_body(site_id, measured_at, level))
                self.assertEqual(status, 201, result)
                stored_ids.append(result['reading']['id'])
            service.pilot_store.add_audit(
                tenant, EMAIL_A, 'data_export', entity_id=SITE_A,
                detail={'format': 'csv', 'row_count': 2, 'site_id': SITE_A})

            readings_before = service.pilot_store.export_readings(tenant)
            sites_before = service.pilot_store.list_sites(tenant)
            audit_before = service.pilot_store.list_audit(tenant, limit=500)
            pilot_chain_before = service.pilot_store.verify_audit_chain()
            auth_chain_before = service.auth.verify_audit_chain()
            self.assertEqual(pilot_chain_before, {
                'ok': True, 'checked': 4, 'broken_at': None, 'reason': None})
            self.assertEqual(auth_chain_before, {
                'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})
            # export_readings is oldest-first by UTC instant: site-a Dec31 22:00Z,
            # site-b Jan1 00:00Z, site-a Jan1 23:00Z.
            self.assertEqual([item['id'] for item in readings_before],
                             [stored_ids[0], stored_ids[2], stored_ids[1]])
            runway_before, status = service.pilot_runway(principal, SITE_A)
            self.assertEqual(status, 200, runway_before)
            runway_before.pop('as_of')  # response wall-clock timestamp, not stored data
            self.assertEqual(runway_before['reading_id'], stored_ids[1])
            self.assertEqual(runway_before['runway']['hours_to_reserve'], 26.19)
            pilot_db_before = self.database_snapshot(self.data_dir / 'pilot.sqlite3')
            auth_db_before = self.database_snapshot(self.data_dir / 'auth.sqlite3')
        finally:
            service.close()

        restarted = self.new_service()
        try:
            # Exact DB/schema/data preservation before any post-restart operation.
            self.assertEqual(
                self.database_snapshot(self.data_dir / 'pilot.sqlite3'), pilot_db_before)
            self.assertEqual(
                self.database_snapshot(self.data_dir / 'auth.sqlite3'), auth_db_before)
            self.assertEqual(restarted.pilot_store.export_readings(tenant), readings_before)
            self.assertEqual(restarted.pilot_store.list_sites(tenant), sites_before)
            self.assertEqual(
                restarted.pilot_store.list_audit(tenant, limit=500), audit_before)
            self.assertEqual(
                restarted.pilot_store.verify_audit_chain(), pilot_chain_before)
            self.assertEqual(restarted.auth.verify_audit_chain(), auth_chain_before)
            self.assertEqual(restarted.auth.resolve_session(token), principal)
            runway_after, status = restarted.pilot_runway(principal, SITE_A)
            self.assertEqual(status, 200, runway_after)
            runway_after.pop('as_of')
            self.assertEqual(runway_after, runway_before)
            # Read paths must not mutate stored data or either chain.
            self.assertEqual(
                self.database_snapshot(self.data_dir / 'pilot.sqlite3'), pilot_db_before)
            self.assertEqual(
                self.database_snapshot(self.data_dir / 'auth.sqlite3'), auth_db_before)
        finally:
            restarted.close()

    def test_repeated_schema_init_on_existing_databases_is_idempotent(self):
        service = self.new_service()
        try:
            tenant, _user_id = self.create_identity(
                service, 'Synthetic A63 Tenant A', EMAIL_A, PASSWORD_A)
            token, principal = service.pilot_login(EMAIL_A, PASSWORD_A)
            self.assertTrue(token)
            result, status = service.pilot_add_reading(
                principal, reading_body(SITE_A, '2024-01-01T06:00:00+08:00', 185000))
            self.assertEqual(status, 201, result)
            service.pilot_store.add_audit(
                tenant, EMAIL_A, 'data_export', entity_id=SITE_A,
                detail={'format': 'csv', 'row_count': 1, 'site_id': SITE_A})
            self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
            self.assertTrue(service.auth.verify_audit_chain()['ok'])
        finally:
            service.close()

        pilot_path = self.data_dir / 'pilot.sqlite3'
        auth_path = self.data_dir / 'auth.sqlite3'
        baseline_pilot = self.database_snapshot(pilot_path)
        baseline_auth = self.database_snapshot(auth_path)
        expected_objects = {
            'pilot': {'pilot_readings', 'pilot_audit',
                      'idx_pilot_readings_tenant_site', 'idx_pilot_audit_tenant'},
            'auth': {'tenants', 'users', 'sessions', 'auth_audit'},
        }
        for label, snapshot in (('pilot', baseline_pilot), ('auth', baseline_auth)):
            object_keys = [(row[0], row[1]) for row in snapshot['objects']]
            self.assertEqual(len(object_keys), len(set(object_keys)),
                             f'duplicate schema objects in {label}')
            names = {row[1] for row in snapshot['objects']}
            self.assertTrue(expected_objects[label] <= names,
                            f'missing schema objects in {label}: '
                            f'{expected_objects[label] - names}')

        # Re-run schema init/migration directly and through the full server
        # several times on the same existing databases.
        for iteration in range(3):
            store = PilotStore(pilot_path)
            try:
                self.assertEqual(store.verify_audit_chain(), {
                    'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})
            finally:
                store.close()
            self.assertEqual(self.database_snapshot(pilot_path), baseline_pilot)

            auth = TenantAuthStore(str(auth_path), iterations=1000)
            try:
                self.assertEqual(auth.resolve_session(token)['tenant_id'], tenant)
                self.assertTrue(auth.verify_audit_chain()['ok'])
            finally:
                auth.close()
            self.assertEqual(self.database_snapshot(auth_path), baseline_auth)

            if iteration == 1:
                reopened = self.new_service()
                try:
                    self.assertTrue(reopened.pilot_store.verify_audit_chain()['ok'])
                    self.assertTrue(reopened.auth.verify_audit_chain()['ok'])
                    self.assertEqual(reopened.auth.resolve_session(token)['tenant_id'], tenant)
                finally:
                    reopened.close()
                self.assertEqual(self.database_snapshot(pilot_path), baseline_pilot)
                self.assertEqual(self.database_snapshot(auth_path), baseline_auth)

    def test_restart_preserves_cross_tenant_isolation(self):
        service = self.new_service()
        try:
            tenant_a, _user_a = self.create_identity(
                service, 'Synthetic A63 Tenant A', EMAIL_A, PASSWORD_A)
            tenant_b, _user_b = self.create_identity(
                service, 'Synthetic A63 Tenant B', EMAIL_B, PASSWORD_B, 'member')
            _, principal_a = service.pilot_login(EMAIL_A, PASSWORD_A)
            _, principal_b = service.pilot_login(EMAIL_B, PASSWORD_B)
            reading, status = service.pilot_add_reading(
                principal_a, reading_body(SITE_A, '2024-01-01T06:00:00+08:00', 150000))
            self.assertEqual(status, 201, reading)
            a_only_id = reading['reading']['id']
            reading, status = service.pilot_add_reading(
                principal_a, reading_body(SITE_B, '2024-01-01T06:00:00+08:00', 160000))
            self.assertEqual(status, 201, reading)
            a_shared_id = reading['reading']['id']
            reading, status = service.pilot_add_reading(
                principal_b, reading_body(SITE_B, '2024-01-01T06:00:00+00:00', 200000))
            self.assertEqual(status, 201, reading)
            b_shared_id = reading['reading']['id']
            reading, status = service.pilot_add_reading(
                principal_b, reading_body('synthetic-a63-b-only',
                                          '2024-01-02T07:00:00+00:00', 210000))
            self.assertEqual(status, 201, reading)
            b_only_id = reading['reading']['id']
        finally:
            service.close()

        restarted = self.new_service()
        try:
            token_a, restarted_a = restarted.pilot_login(EMAIL_A, PASSWORD_A)
            token_b, restarted_b = restarted.pilot_login(EMAIL_B, PASSWORD_B)
            self.assertTrue(token_a)
            self.assertTrue(token_b)
            self.assertEqual(restarted_a['tenant_id'], tenant_a)
            self.assertEqual(restarted_b['tenant_id'], tenant_b)

            a_items, status = restarted.pilot_list_readings(restarted_a)
            self.assertEqual(status, 200)
            self.assertEqual({item['tenant_id'] for item in a_items['items']}, {tenant_a})
            self.assertEqual({item['id'] for item in a_items['items']},
                             {a_only_id, a_shared_id})
            b_items, status = restarted.pilot_list_readings(restarted_b)
            self.assertEqual(status, 200)
            self.assertEqual({item['tenant_id'] for item in b_items['items']}, {tenant_b})
            self.assertEqual({item['id'] for item in b_items['items']},
                             {b_shared_id, b_only_id})
            self.assertTrue({a_only_id, a_shared_id}.isdisjoint({b_shared_id, b_only_id}))

            a_shared, status = restarted.pilot_list_readings(restarted_a, SITE_B)
            self.assertEqual(status, 200)
            self.assertEqual([item['id'] for item in a_shared['items']], [a_shared_id])
            b_shared, status = restarted.pilot_list_readings(restarted_b, SITE_B)
            self.assertEqual(status, 200)
            self.assertEqual([item['id'] for item in b_shared['items']], [b_shared_id])

            a_sites, status = restarted.pilot_list_sites(restarted_a)
            self.assertEqual(status, 200)
            self.assertEqual({item['site_id'] for item in a_sites['items']},
                             {SITE_A, SITE_B})
            self.assertEqual({item['reading_count'] for item in a_sites['items']}, {1})
            b_sites, status = restarted.pilot_list_sites(restarted_b)
            self.assertEqual(status, 200)
            self.assertEqual({item['site_id'] for item in b_sites['items']},
                             {SITE_B, 'synthetic-a63-b-only'})

            a_runway, status = restarted.pilot_runway(restarted_a, SITE_B)
            self.assertEqual(status, 200, a_runway)
            self.assertEqual(a_runway['reading_id'], a_shared_id)
            self.assertEqual(a_runway['tenant_id'], tenant_a)
            b_runway, status = restarted.pilot_runway(restarted_b, SITE_B)
            self.assertEqual(status, 200, b_runway)
            self.assertEqual(b_runway['reading_id'], b_shared_id)
            self.assertEqual(b_runway['tenant_id'], tenant_b)
            foreign_runway, status = restarted.pilot_runway(
                restarted_a, 'synthetic-a63-b-only')
            self.assertEqual(status, 404)
            self.assertNotIn('b_only', str(foreign_runway))
            foreign_reading, status = restarted.pilot_get_reading(restarted_a, b_only_id)
            self.assertEqual(status, 404)
            self.assertEqual(foreign_reading.get('error'), 'Reading not found')
            own_reading, status = restarted.pilot_get_reading(restarted_a, a_only_id)
            self.assertEqual(status, 200)
            self.assertEqual(own_reading['fuel_level_l'], 150000.0)

            a_export, status = restarted.pilot_export(restarted_a)
            self.assertEqual(status, 200, a_export)
            self.assertNotIn('synthetic-a63-b-only', a_export['csv'])
            self.assertNotIn('200000', a_export['csv'])
            self.assertNotIn('210000', a_export['csv'])
            b_export, status = restarted.pilot_export(restarted_b)
            self.assertEqual(status, 200, b_export)
            self.assertNotIn(SITE_A, b_export['csv'])
            self.assertNotIn('150000', b_export['csv'])
            self.assertNotIn('160000', b_export['csv'])

            a_audit, status = restarted.pilot_audit(restarted_a, limit=500)
            self.assertEqual(status, 200)
            b_audit, status = restarted.pilot_audit(restarted_b, limit=500)
            self.assertEqual(status, 200)
            for tenant, own_items, other_ids, other_email in (
                (tenant_a, a_audit['items'], {b_shared_id, b_only_id}, EMAIL_B),
                (tenant_b, b_audit['items'], {a_only_id, a_shared_id}, EMAIL_A),
            ):
                self.assertTrue(all(item['tenant_id'] == tenant for item in own_items))
                blob = repr(own_items)
                self.assertNotIn(other_email, blob)
                for foreign_id in other_ids:
                    self.assertNotIn(foreign_id, blob)
        finally:
            restarted.close()


if __name__ == '__main__':
    unittest.main()

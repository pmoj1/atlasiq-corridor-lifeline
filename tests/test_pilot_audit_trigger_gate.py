"""A581 (claim A577) pilot audit append-only SQLite trigger gate.

A570 documented that ``pilot_audit`` and ``auth_audit`` relied only on
hash-chain tamper evidence while ``tenant_audit_log`` already had SQLite
no-update/no-delete triggers. This gate proves the A577/A581 backend follow-up:
``PilotStore`` (``pilot_data.py``) and ``TenantAuthStore`` (``tenant_auth.py``)
create ``trg_pilot_audit_no_update``/``trg_pilot_audit_no_delete`` and
``trg_auth_audit_no_update``/``trg_auth_audit_no_delete`` so UPDATE/DELETE are
rejected at the database level (including from a fresh raw connection), while
normal appends, hash-chain verification, legacy empty-chain backfill,
backup/restore and site-reading deletion/retention paths still work.

Synthetic temp SQLite only; no real data, network, secrets, deployment,
spending, signups, package installs, provider/LLM calls or buyer contact.
**NOT YET READY FOR PILOTS** retained.
"""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline.pilot_backup import (
    MANIFEST_NAME,
    backup_pilot_data,
    restore_pilot_data,
)
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

TENANT = 'synthetic-a581-tenant'
TENANT_NAME = 'Synthetic A581 Operator'
EMAIL = 'a581.operator@example.invalid'
PASSWORD = 'Synthetic-A581-Password-1'
NEW_PASSWORD = 'Synthetic-A581-New-Password-2'
SITE = 'synthetic-a581-site'


def reading(site_id=SITE, measured_at='2024-01-01T00:00:00+00:00'):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def trigger_map(connection):
    rows = connection.execute(
        "SELECT name, tbl_name, sql FROM sqlite_master"
        " WHERE type='trigger' AND tbl_name IN ('pilot_audit', 'auth_audit')"
        " ORDER BY name").fetchall()
    return {row[0]: (row[1], row[2]) for row in rows}


class PilotAuditTriggerGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a581-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def assert_audit_triggers(self, connection, table, update_name, delete_name,
                              message):
        triggers = trigger_map(connection)
        self.assertIn(update_name, triggers)
        self.assertIn(delete_name, triggers)
        for name, expected_table in ((update_name, table),
                                     (delete_name, table)):
            tbl, sql = triggers[name]
            self.assertEqual(tbl, expected_table)
            self.assertIsInstance(sql, str)
            lowered = sql.lower()
            self.assertIn('before', lowered)
            self.assertIn('on ' + table, lowered)
            self.assertIn('raise(abort', lowered)
            self.assertIn(message, sql)
        self.assertIn('update', triggers[update_name][1].lower())
        self.assertIn('delete', triggers[delete_name][1].lower())

    def assert_update_delete_rejected(self, connection, table, message,
                                      row_count):
        before = connection.execute(
            f'SELECT * FROM "{table}" ORDER BY id').fetchall()
        self.assertEqual(len(before), row_count)
        for sql, params in (
                (f'UPDATE "{table}" SET detail=detail WHERE id=?',
                 (before[0][0],)),
                (f'DELETE FROM "{table}" WHERE id=?', (before[0][0],))):
            with self.subTest(table=table, sql=sql.split()[0]):
                with self.assertRaises(sqlite3.DatabaseError) as caught:
                    connection.execute(sql, params)
                self.assertIn(message, str(caught.exception))
                connection.rollback()
                after = connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY id').fetchall()
                self.assertEqual(after, before)

    def test_triggers_exist_and_reject_update_delete_across_connections_and_memory(self):
        pilot_path = self.root / 'pilot.sqlite3'
        auth_path = self.root / 'auth.sqlite3'
        pilot = PilotStore(str(pilot_path))
        auth = TenantAuthStore(str(auth_path), iterations=1000)
        self.addCleanup(pilot.close)
        self.addCleanup(auth.close)
        pilot.insert_readings(TENANT, [reading()], actor=EMAIL,
                              source='manual')
        tenant = auth.create_tenant(TENANT_NAME)
        auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        auth.authenticate(EMAIL, PASSWORD)

        self.assert_audit_triggers(
            pilot._db, 'pilot_audit', 'trg_pilot_audit_no_update',
            'trg_pilot_audit_no_delete', 'pilot_audit is append-only')
        self.assert_audit_triggers(
            auth._db, 'auth_audit', 'trg_auth_audit_no_update',
            'trg_auth_audit_no_delete', 'auth_audit is append-only')
        self.assert_update_delete_rejected(
            pilot._db, 'pilot_audit', 'pilot_audit is append-only', 1)
        self.assert_update_delete_rejected(
            auth._db, 'auth_audit', 'auth_audit is append-only', 3)

        # A separate fresh SQLite connection sees the persisted triggers too.
        raw_pilot = sqlite3.connect(str(pilot_path))
        raw_auth = sqlite3.connect(str(auth_path))
        try:
            self.assert_audit_triggers(
                raw_pilot, 'pilot_audit', 'trg_pilot_audit_no_update',
                'trg_pilot_audit_no_delete', 'pilot_audit is append-only')
            self.assert_audit_triggers(
                raw_auth, 'auth_audit', 'trg_auth_audit_no_update',
                'trg_auth_audit_no_delete', 'auth_audit is append-only')
            self.assert_update_delete_rejected(
                raw_pilot, 'pilot_audit', 'pilot_audit is append-only', 1)
            self.assert_update_delete_rejected(
                raw_auth, 'auth_audit', 'auth_audit is append-only', 3)
        finally:
            raw_pilot.close()
            raw_auth.close()

        # In-memory stores create the same triggers.
        memory_pilot = PilotStore(':memory:')
        memory_auth = TenantAuthStore(':memory:', iterations=1000)
        self.addCleanup(memory_pilot.close)
        self.addCleanup(memory_auth.close)
        memory_pilot.add_audit(TENANT, EMAIL, 'synthetic_action',
                               detail={'safe': 'one'})
        memory_tenant = memory_auth.create_tenant('Synthetic A581 Memory')
        memory_auth.create_user(memory_tenant, 'a581.memory@example.invalid',
                                PASSWORD, 'member')
        self.assert_audit_triggers(
            memory_pilot._db, 'pilot_audit', 'trg_pilot_audit_no_update',
            'trg_pilot_audit_no_delete', 'pilot_audit is append-only')
        self.assert_audit_triggers(
            memory_auth._db, 'auth_audit', 'trg_auth_audit_no_update',
            'trg_auth_audit_no_delete', 'auth_audit is append-only')
        self.assert_update_delete_rejected(
            memory_pilot._db, 'pilot_audit', 'pilot_audit is append-only', 1)
        self.assert_update_delete_rejected(
            memory_auth._db, 'auth_audit', 'auth_audit is append-only', 2)

        # Original chains remain valid and reopening keeps triggers + rows.
        self.assertIs(pilot.verify_audit_chain()['ok'], True)
        self.assertIs(auth.verify_audit_chain()['ok'], True)
        pilot.close()
        auth.close()
        reopened_pilot = PilotStore(str(pilot_path))
        reopened_auth = TenantAuthStore(str(auth_path), iterations=1000)
        self.addCleanup(reopened_pilot.close)
        self.addCleanup(reopened_auth.close)
        self.assert_audit_triggers(
            reopened_pilot._db, 'pilot_audit', 'trg_pilot_audit_no_update',
            'trg_pilot_audit_no_delete', 'pilot_audit is append-only')
        self.assert_audit_triggers(
            reopened_auth._db, 'auth_audit', 'trg_auth_audit_no_update',
            'trg_auth_audit_no_delete', 'auth_audit is append-only')
        self.assert_update_delete_rejected(
            reopened_pilot._db, 'pilot_audit', 'pilot_audit is append-only', 1)
        self.assert_update_delete_rejected(
            reopened_auth._db, 'auth_audit', 'auth_audit is append-only', 3)
        self.assertEqual(reopened_pilot.verify_audit_chain()['checked'], 1)
        self.assertEqual(reopened_auth.verify_audit_chain()['checked'], 3)

    def test_normal_appends_hash_chain_and_site_deletion_still_work(self):
        pilot = PilotStore(str(self.root / 'pilot.sqlite3'))
        self.addCleanup(pilot.close)
        stored = pilot.insert_readings(
            TENANT, [reading()], actor=EMAIL, source='manual')
        self.assertEqual(len(stored), 1)
        pilot.add_audit(TENANT, EMAIL, 'data_export_all',
                        detail={'format': 'csv', 'row_count': 1})
        deleted = pilot.delete_site_readings(TENANT, SITE, actor=EMAIL)
        self.assertEqual(deleted, 1)
        self.assertEqual(pilot.verify_audit_chain(), {
            'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})
        actions = [row['action'] for row in pilot.list_audit(TENANT, limit=500)]
        self.assertEqual(actions, ['data_deletion', 'data_export_all',
                                   'reading_manual'])
        self.assert_update_delete_rejected(
            pilot._db, 'pilot_audit', 'pilot_audit is append-only', 3)

        auth = TenantAuthStore(str(self.root / 'auth.sqlite3'), iterations=1000)
        self.addCleanup(auth.close)
        tenant = auth.create_tenant(TENANT_NAME)
        user_id = auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        token, principal = auth.authenticate(EMAIL, PASSWORD)
        self.assertEqual(principal['tenant_id'], tenant)
        self.assertIsNotNone(token)
        with self.assertRaises(AuthError):
            auth.authenticate(EMAIL, 'wrong-synthetic-password')
        reset = auth.reset_password(tenant, EMAIL, NEW_PASSWORD)
        self.assertEqual(reset['status'], 'password_reset')
        disabled = auth.disable_user(tenant, EMAIL)
        self.assertEqual(disabled['status'], 'disabled')
        enabled = auth.enable_user(tenant, EMAIL)
        self.assertEqual(enabled['status'], 'enabled')
        new_token, _principal = auth.authenticate(EMAIL, NEW_PASSWORD)
        self.assertIsNotNone(new_token)
        self.assertEqual(user_id, principal['user_id'])
        chain = auth.verify_audit_chain()
        self.assertIs(chain['ok'], True)
        self.assertGreaterEqual(chain['checked'], 8)
        events = [row['event'] for row in auth.audit_for_tenant(tenant, 500)]
        self.assertEqual(events[0], 'login_succeeded')
        self.assertIn('user_disabled', events)
        self.assertIn('user_enabled', events)
        self.assertIn('password_reset', events)
        self.assertGreaterEqual(len(events), 7)
        self.assert_update_delete_rejected(
            auth._db, 'auth_audit', 'auth_audit is append-only',
            chain['checked'])

    def test_legacy_empty_chain_backfill_still_completes_and_installs_triggers(self):
        legacy_pilot = self.root / 'legacy-pilot.sqlite3'
        with sqlite3.connect(str(legacy_pilot)) as db:
            db.executescript(
                "CREATE TABLE pilot_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at TEXT NOT NULL, tenant_id TEXT NOT NULL, actor TEXT NOT NULL,"
                " action TEXT NOT NULL, entity_id TEXT, detail TEXT NOT NULL);"
                " INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail)"
                " VALUES('2020-01-01T00:00:00+00:00','ten_old','a581@example.invalid',"
                "'reading_manual','r1','{}');")
        legacy_pilot_store = PilotStore(str(legacy_pilot))
        self.addCleanup(legacy_pilot_store.close)
        self.assertEqual(legacy_pilot_store.verify_audit_chain(), {
            'ok': True, 'checked': 1, 'broken_at': None, 'reason': None})
        self.assert_audit_triggers(
            legacy_pilot_store._db, 'pilot_audit',
            'trg_pilot_audit_no_update', 'trg_pilot_audit_no_delete',
            'pilot_audit is append-only')
        self.assert_update_delete_rejected(
            legacy_pilot_store._db, 'pilot_audit',
            'pilot_audit is append-only', 1)

        legacy_auth = self.root / 'legacy-auth.sqlite3'
        with sqlite3.connect(str(legacy_auth)) as db:
            db.executescript(
                "CREATE TABLE auth_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at REAL NOT NULL, event TEXT NOT NULL, user_id TEXT,"
                " tenant_id TEXT, detail TEXT);"
                " INSERT INTO auth_audit(at,event,user_id,tenant_id,detail)"
                " VALUES(1000.0,'tenant_created',NULL,'ten_old','');")
        legacy_auth_store = TenantAuthStore(str(legacy_auth), iterations=1000)
        self.addCleanup(legacy_auth_store.close)
        self.assertEqual(legacy_auth_store.verify_audit_chain(), {
            'ok': True, 'checked': 1, 'broken_at': None, 'reason': None})
        self.assert_audit_triggers(
            legacy_auth_store._db, 'auth_audit',
            'trg_auth_audit_no_update', 'trg_auth_audit_no_delete',
            'auth_audit is append-only')
        self.assert_update_delete_rejected(
            legacy_auth_store._db, 'auth_audit',
            'auth_audit is append-only', 1)

        # Columns already present with empty hashes also backfill before
        # triggers are created, then reject raw edits/deletes.
        legacy_blank = self.root / 'legacy-blank-auth.sqlite3'
        with sqlite3.connect(str(legacy_blank)) as db:
            db.executescript(
                "CREATE TABLE auth_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at REAL NOT NULL, event TEXT NOT NULL, user_id TEXT,"
                " tenant_id TEXT, detail TEXT,"
                " prev_hash TEXT NOT NULL DEFAULT '', entry_hash TEXT NOT NULL DEFAULT '');"
                " INSERT INTO auth_audit(at,event,user_id,tenant_id,detail)"
                " VALUES(1000.0,'tenant_created',NULL,'ten_old','');")
        blank_store = TenantAuthStore(str(legacy_blank), iterations=1000)
        self.addCleanup(blank_store.close)
        self.assertIs(blank_store.verify_audit_chain()['ok'], True)
        self.assert_update_delete_rejected(
            blank_store._db, 'auth_audit', 'auth_audit is append-only', 1)

    def test_backup_and_restore_preserve_rows_chains_and_trigger_enforcement(self):
        live = self.root / 'live'
        live.mkdir(mode=0o700)
        pilot = PilotStore(str(live / 'pilot.sqlite3'))
        auth = TenantAuthStore(str(live / 'auth.sqlite3'), iterations=1000)
        try:
            pilot.insert_readings(TENANT, [reading()], actor=EMAIL,
                                  source='manual')
            pilot.add_audit(TENANT, EMAIL, 'data_export_all',
                            detail={'format': 'csv', 'row_count': 1})
            tenant = auth.create_tenant(TENANT_NAME)
            auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            auth.authenticate(EMAIL, PASSWORD)
            self.assertIs(pilot.verify_audit_chain()['ok'], True)
            self.assertIs(auth.verify_audit_chain()['ok'], True)
        finally:
            pilot.close()
            auth.close()

        backup = self.root / 'backup'
        restored = self.root / 'restored'
        receipt = backup_pilot_data(live, backup)
        self.assertEqual(receipt['manifest'], MANIFEST_NAME)
        self.assertEqual(set(receipt['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        restore_receipt = restore_pilot_data(backup, restored)
        self.assertEqual(restore_receipt['files'], receipt['files'])

        restored_pilot = PilotStore(str(restored / 'pilot.sqlite3'))
        restored_auth = TenantAuthStore(str(restored / 'auth.sqlite3'),
                                        iterations=1000)
        self.addCleanup(restored_pilot.close)
        self.addCleanup(restored_auth.close)
        self.assertEqual(restored_pilot.verify_audit_chain(), {
            'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})
        self.assertEqual(restored_auth.verify_audit_chain(), {
            'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})
        self.assert_audit_triggers(
            restored_pilot._db, 'pilot_audit', 'trg_pilot_audit_no_update',
            'trg_pilot_audit_no_delete', 'pilot_audit is append-only')
        self.assert_audit_triggers(
            restored_auth._db, 'auth_audit', 'trg_auth_audit_no_update',
            'trg_auth_audit_no_delete', 'auth_audit is append-only')
        self.assert_update_delete_rejected(
            restored_pilot._db, 'pilot_audit', 'pilot_audit is append-only', 2)
        self.assert_update_delete_rejected(
            restored_auth._db, 'auth_audit', 'auth_audit is append-only', 3)

        raw_restored_pilot = sqlite3.connect(
            str(restored / 'pilot.sqlite3'))
        try:
            self.assert_update_delete_rejected(
                raw_restored_pilot, 'pilot_audit',
                'pilot_audit is append-only', 2)
        finally:
            raw_restored_pilot.close()

        # Normal appends continue on the restored stores and chains remain valid.
        restored_pilot.delete_site_readings(TENANT, SITE, actor=EMAIL)
        restored_auth.audit_for_tenant(tenant, 500)
        self.assertEqual(restored_pilot.verify_audit_chain()['checked'], 3)
        self.assertIs(restored_auth.verify_audit_chain()['ok'], True)


if __name__ == '__main__':
    unittest.main()

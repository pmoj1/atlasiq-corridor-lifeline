"""A586 pilot/auth SQLite durability settings gate.

Synthetic temp private SQLite files and in-process threads only; no network,
real accounts, customers, secrets, provider/LLM calls or deployment.

Audit-first baseline of the actual connections (read-only):
- ``TenantAuthStore``: ``sqlite3.connect(path, check_same_thread=False)``
  (Python default 5s timeout), then ``PRAGMA foreign_keys=ON``; actual
  pragmas are ``journal_mode=delete``, ``synchronous=2`` (FULL),
  ``busy_timeout=5000`` ms, ``foreign_keys=1``.
- ``PilotStore``: ``sqlite3.connect(path, timeout=5,
  check_same_thread=False)``; actual pragmas are ``journal_mode=delete``,
  ``synchronous=2`` (FULL), ``busy_timeout=5000`` ms, ``foreign_keys=0``.
- Neither core store switches to WAL or overrides synchronous; busy_timeout is
  inherited from the connect timeout. That is the real default-rollback-journal
  design, not a hidden WAL/DELETE mismatch. Honest limits are documented in
  the A586 DONE entry rather than changing backend code.
- Durability proof uses real close/reopen of both stores; concurrent writers
  are two real connections to the same file: one waits through the 5000 ms
  busy timeout and commits, another holds the lock beyond timeout so SQLite
  raises ``database is locked`` with no partial rows/audit (retry then commits).
**NOT YET READY FOR PILOTS** retained.
"""
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import TenantAuthStore

T0 = 1_800_000_000.0
TENANT = 'synthetic-a586-tenant'
EMAIL = 'synthetic.a586.operator@example.invalid'
PASSWORD = 'synthetic-a586-password-DO-NOT-LEAK'
READING_ONE = {
    'site_id': 'synthetic-a586-site-one',
    'measured_at': '2026-12-23T00:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': 185000,
    'burn_lph': 4200,
    'reserve_l': 50000,
}
READING_TWO = {
    'site_id': 'synthetic-a586-site-two',
    'measured_at': '2026-12-23T01:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': 175000,
    'burn_lph': 4200,
    'reserve_l': 50000,
}


class PilotSqliteDurabilityGateTests(unittest.TestCase):
    @staticmethod
    def pragmas(connection):
        return {
            name: connection.execute(f'PRAGMA {name}').fetchone()[0]
            for name in ('journal_mode', 'synchronous', 'busy_timeout',
                         'foreign_keys', 'locking_mode')
        }

    def test_auth_connection_pragmas_and_committed_data_survive_close_reopen(self):
        with tempfile.TemporaryDirectory(prefix='a586-auth-') as tmp:
            path = Path(tmp) / 'auth.sqlite3'
            auth = TenantAuthStore(str(path), iterations=1000, now=lambda: T0)
            self.assertEqual(self.pragmas(auth._db), {
                'journal_mode': 'delete',
                'synchronous': 2,
                'busy_timeout': 5000,
                'foreign_keys': 1,
                'locking_mode': 'normal',
            })
            tenant = auth.create_tenant('Synthetic A586 Auth Tenant')
            user = auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            token, principal = auth.authenticate(EMAIL, PASSWORD)
            self.assertEqual(principal['user_id'], user)
            self.assertEqual(principal['tenant_id'], tenant)
            self.assertEqual(len(auth.audit_for_tenant(tenant)), 3)
            self.assertTrue(auth.verify_audit_chain()['ok'])
            raw_before = path.read_bytes()
            self.assertNotIn(PASSWORD.encode('utf-8'), raw_before)
            self.assertIn(b'pbkdf2_sha256$1000$', raw_before)
            auth.close()

            reopened = TenantAuthStore(
                str(path), iterations=1000, now=lambda: T0)
            self.addCleanup(reopened.close)
            self.assertEqual(self.pragmas(reopened._db), {
                'journal_mode': 'delete',
                'synchronous': 2,
                'busy_timeout': 5000,
                'foreign_keys': 1,
                'locking_mode': 'normal',
            })
            row = reopened._db.execute(
                'SELECT id, tenant_id, email FROM users WHERE id=?',
                (user,)).fetchone()
            self.assertEqual(tuple(row), (user, tenant, EMAIL))
            self.assertEqual(
                reopened.resolve_session(token)['user_id'], user)
            self.assertTrue(reopened.verify_audit_chain()['ok'])
            self.assertEqual(
                reopened._db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0], 3)
            # A committed second write after reopen persists and chain stays ok.
            second = reopened.create_user(
                tenant, 'synthetic.a586.second@example.invalid',
                'synthetic-a586-second-password', 'member')
            self.assertTrue(reopened.verify_audit_chain()['ok'])
            reopened.close()
            third = TenantAuthStore(
                str(path), iterations=1000, now=lambda: T0)
            self.addCleanup(third.close)
            self.assertEqual(
                third._db.execute(
                    'SELECT COUNT(*) FROM users WHERE tenant_id=?',
                    (tenant,)).fetchone()[0], 2)
            self.assertTrue(third._db.execute(
                'SELECT 1 FROM users WHERE id=?', (second,)).fetchone())

    def test_pilot_connection_pragmas_and_committed_data_survive_close_reopen(self):
        with tempfile.TemporaryDirectory(prefix='a586-pilot-') as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            store = PilotStore(path)
            self.assertEqual(self.pragmas(store._db), {
                'journal_mode': 'delete',
                'synchronous': 2,
                'busy_timeout': 5000,
                'foreign_keys': 0,
                'locking_mode': 'normal',
            })
            stored = store.insert_readings(
                TENANT, [READING_ONE], actor=EMAIL, source='manual')
            self.assertEqual(len(stored), 1)
            self.assertEqual(len(store.list_readings(TENANT)), 1)
            self.assertEqual(len(store.list_audit(TENANT)), 1)
            self.assertTrue(store.verify_audit_chain()['ok'])
            store.close()

            reopened = PilotStore(path)
            self.addCleanup(reopened.close)
            self.assertEqual(self.pragmas(reopened._db), {
                'journal_mode': 'delete',
                'synchronous': 2,
                'busy_timeout': 5000,
                'foreign_keys': 0,
                'locking_mode': 'normal',
            })
            rows = reopened.list_readings(TENANT)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['site_id'], READING_ONE['site_id'])
            self.assertEqual(rows[0]['fuel_level_l'], 185000.0)
            self.assertEqual(len(reopened.list_audit(TENANT)), 1)
            self.assertTrue(reopened.verify_audit_chain()['ok'])
            # New commit after reopen survives another close/reopen.
            reopened.insert_readings(
                TENANT, [READING_TWO], actor=EMAIL, source='manual')
            self.assertEqual(len(reopened.list_readings(TENANT)), 2)
            self.assertEqual(len(reopened.list_audit(TENANT)), 2)
            self.assertTrue(reopened.verify_audit_chain()['ok'])
            reopened.close()
            third = PilotStore(path)
            self.addCleanup(third.close)
            self.assertEqual(
                {row['site_id'] for row in third.list_readings(TENANT)},
                {READING_ONE['site_id'], READING_TWO['site_id']})
            self.assertTrue(third.verify_audit_chain()['ok'])

    @staticmethod
    def _holding_lock(connection, hold_seconds, ready, errors):
        try:
            connection.execute('BEGIN IMMEDIATE')
            ready.set()
            time.sleep(hold_seconds)
        except Exception as exc:  # noqa: BLE001 - record for main test thread
            errors.append(exc)
        finally:
            try:
                connection.rollback()
            except Exception:
                pass

    def test_auth_concurrent_writer_waits_then_fails_honestly_and_retries(self):
        with tempfile.TemporaryDirectory(prefix='a586-auth-conc-') as tmp:
            path = Path(tmp) / 'auth.sqlite3'
            first = TenantAuthStore(str(path), iterations=1000, now=lambda: T0)
            self.addCleanup(first.close)
            second = TenantAuthStore(str(path), iterations=1000, now=lambda: T0)
            self.addCleanup(second.close)
            tenant = first.create_tenant('Synthetic A586 Auth Concurrent')
            # 1) Lock released before the 5000ms busy timeout: second writer
            # waits on the real SQLite lock and then commits without loss.
            ready = threading.Event()
            errors = []
            holder = threading.Thread(
                target=self._holding_lock,
                args=(first._db, 0.25, ready, errors))
            holder.start()
            self.assertTrue(ready.wait(timeout=5))
            user = second.create_user(
                tenant, 'synthetic.a586.wait@example.invalid',
                'synthetic-a586-wait-password', 'member')
            holder.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertTrue(first.verify_audit_chain()['ok'])
            self.assertEqual(
                first._db.execute(
                    'SELECT COUNT(*) FROM users WHERE id=?', (user,)
                ).fetchone()[0], 1)

            # 2) Lock held beyond the real 5000ms busy timeout: second writer
            # fails honestly with database is locked and writes no partial row.
            before_users = second._db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0]
            before_audit = second._db.execute(
                'SELECT COUNT(*) FROM auth_audit').fetchone()[0]
            first._db.execute('BEGIN IMMEDIATE')
            started = time.monotonic()
            try:
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    second.create_user(
                        tenant, 'synthetic.a586.retry@example.invalid',
                        'synthetic-a586-retry-password', 'member')
            finally:
                first._db.rollback()
            elapsed = time.monotonic() - started
            self.assertIn('locked', str(caught.exception).lower())
            self.assertGreaterEqual(elapsed, 4.0)
            self.assertEqual(
                second._db.execute(
                    'SELECT COUNT(*) FROM users').fetchone()[0], before_users)
            self.assertEqual(
                second._db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                before_audit)
            self.assertEqual(
                second._db.execute(
                    'SELECT COUNT(*) FROM users WHERE email=?',
                    ('synthetic.a586.retry@example.invalid',)).fetchone()[0],
                0)
            # Retry after lock release succeeds once, with intact audit chain.
            retry = second.create_user(
                tenant, 'synthetic.a586.retry@example.invalid',
                'synthetic-a586-retry-password', 'member')
            self.assertTrue(retry)
            self.assertTrue(second.verify_audit_chain()['ok'])
            self.assertEqual(
                second._db.execute(
                    'SELECT COUNT(*) FROM users WHERE email=?',
                    ('synthetic.a586.retry@example.invalid',)).fetchone()[0],
                1)
            self.assertEqual(
                second._db.execute(
                    'SELECT COUNT(*) FROM users WHERE id=?', (user,)
                ).fetchone()[0], 1)

    def test_pilot_concurrent_writer_waits_then_fails_honestly_and_retries(self):
        with tempfile.TemporaryDirectory(prefix='a586-pilot-conc-') as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            first = PilotStore(path)
            self.addCleanup(first.close)
            second = PilotStore(path)
            self.addCleanup(second.close)

            # 1) Release before busy timeout: second store's real connection
            # waits on SQLite's write lock and commits both reading + audit.
            ready = threading.Event()
            errors = []
            holder = threading.Thread(
                target=self._holding_lock,
                args=(first._db, 0.25, ready, errors))
            holder.start()
            self.assertTrue(ready.wait(timeout=5))
            stored = second.insert_readings(
                TENANT, [READING_ONE], actor=EMAIL, source='manual')
            holder.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertEqual(len(stored), 1)
            self.assertEqual(len(second.list_readings(TENANT)), 1)
            self.assertEqual(len(second.list_audit(TENANT)), 1)
            self.assertTrue(second.verify_audit_chain()['ok'])

            # 2) Hold beyond the real busy timeout: second writer fails with
            # database is locked and leaves zero partial reading/audit rows.
            readings_before = second.list_readings(TENANT)
            audit_before = second.list_audit(TENANT)
            first._db.execute('BEGIN IMMEDIATE')
            started = time.monotonic()
            try:
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    second.insert_readings(
                        TENANT, [READING_TWO], actor=EMAIL, source='manual')
            finally:
                first._db.rollback()
            elapsed = time.monotonic() - started
            self.assertIn('locked', str(caught.exception).lower())
            self.assertGreaterEqual(elapsed, 4.0)
            self.assertEqual(second.list_readings(TENANT), readings_before)
            self.assertEqual(second.list_audit(TENANT), audit_before)
            self.assertTrue(second.verify_audit_chain()['ok'])

            # Retry after lock release commits once with both reading and audit.
            retried = second.insert_readings(
                TENANT, [READING_TWO], actor=EMAIL, source='manual')
            self.assertEqual(len(retried), 1)
            self.assertEqual(
                {row['site_id'] for row in second.list_readings(TENANT)},
                {READING_ONE['site_id'], READING_TWO['site_id']})
            self.assertEqual(len(second.list_audit(TENANT)), 2)
            self.assertTrue(second.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

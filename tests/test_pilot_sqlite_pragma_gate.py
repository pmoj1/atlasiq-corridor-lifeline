"""A589 explicit pilot/auth SQLite connection pragmas gate.

Synthetic temp SQLite and in-process connections only; no network, real
accounts, customers, secrets, provider/LLM calls or deployment.

A586 found the core ``TenantAuthStore``/``PilotStore`` connections relied on
Python/SQLite defaults for busy_timeout/synchronous and left PilotStore
``foreign_keys=0``. A589 makes the connection setup explicit in those two
modules: ``PRAGMA busy_timeout=5000``, ``PRAGMA synchronous=FULL`` and
``PRAGMA foreign_keys=ON`` are executed at connection creation. Journal mode is
deliberately left at SQLite's default DELETE rollback journal (not switched to
WAL in this lane). This gate proves the real connections report the explicit
settings, committed tenant data survives close/reopen, and no WAL sidecars are
introduced; the A586 durability gate continues to prove lock-wait/failure/
retry/commit durability with these settings.
**NOT YET READY FOR PILOTS** retained.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from corridor_lifeline import pilot_data, tenant_auth
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import TenantAuthStore

REPO = Path(__file__).resolve().parents[1]
T0 = 1_800_000_000.0
TENANT = 'synthetic-a589-tenant'
EMAIL = 'synthetic.a589.operator@example.invalid'
PASSWORD = 'synthetic-a589-password-DO-NOT-LEAK'
READING = {
    'site_id': 'synthetic-a589-site',
    'measured_at': '2026-12-23T00:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': 185000,
    'burn_lph': 4200,
    'reserve_l': 50000,
}
EXPECTED_PRAGMAS = {
    'journal_mode': 'delete',
    'synchronous': 2,
    'busy_timeout': 5000,
    'foreign_keys': 1,
    'locking_mode': 'normal',
}


class PilotSqlitePragmaGateTests(unittest.TestCase):
    @staticmethod
    def pragmas(connection):
        return {
            name: connection.execute(f'PRAGMA {name}').fetchone()[0]
            for name in ('journal_mode', 'synchronous', 'busy_timeout',
                         'foreign_keys', 'locking_mode')
        }

    def test_explicit_pragmas_are_present_in_both_connection_setup_modules(self):
        for relative in ('corridor_lifeline/tenant_auth.py',
                         'corridor_lifeline/pilot_data.py'):
            source = (REPO / relative).read_text(encoding='utf-8')
            self.assertIn('PRAGMA busy_timeout=5000', source, relative)
            self.assertIn('PRAGMA synchronous=FULL', source, relative)
            self.assertIn('PRAGMA foreign_keys=ON', source, relative)
            # Explicit non-goal: do not switch these connections to WAL here.
            self.assertNotIn('PRAGMA journal_mode', source, relative)
            self.assertNotIn('journal_mode=WAL', source, relative)

    def test_real_auth_and_pilot_connections_report_explicit_pragmas_and_no_wal(self):
        with tempfile.TemporaryDirectory(prefix='a589-pragmas-') as tmp:
            root = Path(tmp)
            auth_path = root / 'auth.sqlite3'
            pilot_path = root / 'pilot.sqlite3'
            auth = TenantAuthStore(str(auth_path), iterations=1000, now=lambda: T0)
            self.addCleanup(auth.close)
            pilot = PilotStore(pilot_path)
            self.addCleanup(pilot.close)
            self.assertEqual(self.pragmas(auth._db), EXPECTED_PRAGMAS)
            self.assertEqual(self.pragmas(pilot._db), EXPECTED_PRAGMAS)

            # Memory connections follow the same explicit setup path.
            memory_auth = TenantAuthStore(':memory:', iterations=1000)
            self.addCleanup(memory_auth.close)
            memory_pilot = PilotStore(':memory:')
            self.addCleanup(memory_pilot.close)
            memory_expected = {**EXPECTED_PRAGMAS, 'journal_mode': 'memory'}
            self.assertEqual(self.pragmas(memory_auth._db), memory_expected)
            self.assertEqual(self.pragmas(memory_pilot._db), memory_expected)

            # Explicit foreign_keys=ON is effective on auth's declared FK:
            # a session referencing a missing user is rejected atomically.
            with self.assertRaises(sqlite3.IntegrityError):
                auth._db.execute(
                    'INSERT INTO sessions VALUES(?,?,?,0)',
                    ('0' * 64, 'usr_missing', T0 + 3600))
            auth._db.rollback()
            self.assertEqual(
                auth._db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
                0)

    def test_committed_data_survives_close_reopen_with_explicit_pragmas(self):
        with tempfile.TemporaryDirectory(prefix='a589-reopen-') as tmp:
            root = Path(tmp)
            auth_path = root / 'auth.sqlite3'
            pilot_path = root / 'pilot.sqlite3'
            auth = TenantAuthStore(str(auth_path), iterations=1000, now=lambda: T0)
            tenant = auth.create_tenant('Synthetic A589 Reopen Tenant')
            user = auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            token, principal = auth.authenticate(EMAIL, PASSWORD)
            self.assertEqual(principal['user_id'], user)
            self.assertTrue(auth.verify_audit_chain()['ok'])
            auth.close()
            self.assertFalse(Path(str(auth_path) + '-wal').exists())
            self.assertFalse(Path(str(auth_path) + '-shm').exists())

            reopened_auth = TenantAuthStore(
                str(auth_path), iterations=1000, now=lambda: T0)
            self.addCleanup(reopened_auth.close)
            self.assertEqual(self.pragmas(reopened_auth._db), EXPECTED_PRAGMAS)
            self.assertEqual(
                reopened_auth.resolve_session(token)['user_id'], user)
            self.assertEqual(
                reopened_auth._db.execute(
                    'SELECT COUNT(*) FROM auth_audit WHERE tenant_id=?',
                    (tenant,)).fetchone()[0], 3)
            self.assertTrue(reopened_auth.verify_audit_chain()['ok'])

            pilot = PilotStore(pilot_path)
            stored = pilot.insert_readings(
                tenant, [READING], actor=EMAIL, source='manual')
            self.assertEqual(len(stored), 1)
            self.assertTrue(pilot.verify_audit_chain()['ok'])
            pilot.close()
            self.assertFalse(Path(str(pilot_path) + '-wal').exists())
            self.assertFalse(Path(str(pilot_path) + '-shm').exists())

            reopened_pilot = PilotStore(pilot_path)
            self.addCleanup(reopened_pilot.close)
            self.assertEqual(self.pragmas(reopened_pilot._db), EXPECTED_PRAGMAS)
            rows = reopened_pilot.list_readings(tenant)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['site_id'], READING['site_id'])
            self.assertEqual(
                len(reopened_pilot.list_audit(tenant)), 1)
            self.assertTrue(reopened_pilot.verify_audit_chain()['ok'])
            # A post-reopen write keeps the same explicit pragmas and persists.
            reopened_pilot.insert_readings(
                tenant, [dict(READING, site_id='synthetic-a589-site-two')],
                actor=EMAIL, source='manual')
            self.assertEqual(self.pragmas(reopened_pilot._db), EXPECTED_PRAGMAS)
            self.assertEqual(len(reopened_pilot.list_readings(tenant)), 2)
            reopened_pilot.close()
            third = PilotStore(pilot_path)
            self.addCleanup(third.close)
            self.assertEqual(self.pragmas(third._db), EXPECTED_PRAGMAS)
            self.assertEqual(len(third.list_readings(tenant)), 2)
            self.assertTrue(third.verify_audit_chain()['ok'])

    def test_mining_service_auth_and_pilot_connections_have_explicit_pragmas(self):
        with tempfile.TemporaryDirectory(prefix='a589-service-') as tmp:
            service = MiningService(tmp, 'p' * 32, auth_iterations=1000)
            self.addCleanup(service.close)
            self.assertEqual(self.pragmas(service.auth._db), EXPECTED_PRAGMAS)
            self.assertEqual(self.pragmas(service.pilot_store._db), EXPECTED_PRAGMAS)
            self.assertIs(service.credential_rotation._auth, service.auth)


if __name__ == '__main__':
    unittest.main()

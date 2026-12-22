"""A598 pilot CI controlled-demo-checks root-cause regression gate.

Root cause reproduced from workflow run on predecessor head: A581 added SQLite
append-only triggers (``trg_pilot_audit_no_update``/``no_delete`` and
``trg_auth_audit_no_update``/``no_delete``) to ``PilotStore``/``TenantAuthStore``;
older audit tamper-evidence tests performed raw UPDATE/DELETE on those audit
tables and hit ``sqlite3.IntegrityError: pilot_audit/auth_audit is append-only``
instead of exercising hash-chain detection. The intended behaviour is the
trigger blocking plain tamper; the tests now simulate a stronger raw writer
who drops the trigger first and still prove hash-chain detection. This gate
pins that trigger-block + trigger-bypass detection contract for both stores
and the CI workflow's behavioural-suite command. Synthetic temp SQLite only;
no production edits, network, secrets or real data. **NOT YET READY FOR PILOTS**
retained.
"""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'atlas-demo.yml'
EMAIL = 'a598.synthetic@example.invalid'
PASSWORD = 'Synthetic-A598-Password-1'
ACTOR = 'a598.synthetic.operator@example.invalid'


def _reading():
    return {
        'site_id': 'a598-site',
        'measured_at': '2024-03-01T06:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCIRootCauseGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a598-root-cause-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_pilot_and_auth_triggers_block_plain_tamper_and_chain_detects_bypass(self):
        pilot_path = self.root / 'pilot.sqlite3'
        auth_path = self.root / 'auth.sqlite3'
        pilot = PilotStore(pilot_path)
        auth = TenantAuthStore(str(auth_path), iterations=1000)
        self.addCleanup(pilot.close)
        self.addCleanup(auth.close)
        pilot.insert_readings('ten_a598', [_reading()], actor=ACTOR,
                              source='manual')
        tenant = auth.create_tenant('A598 Synthetic')
        auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        auth.authenticate(EMAIL, PASSWORD)

        for connection, table, update_trigger, delete_trigger, expected in (
                (pilot._db, 'pilot_audit',
                 'trg_pilot_audit_no_update',
                 'trg_pilot_audit_no_delete',
                 'pilot_audit is append-only'),
                (auth._db, 'auth_audit',
                 'trg_auth_audit_no_update',
                 'trg_auth_audit_no_delete',
                 'auth_audit is append-only')):
            names = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertIn(update_trigger, names)
            self.assertIn(delete_trigger, names)
            for statement in (
                    f'UPDATE {table} SET detail=detail WHERE id=1',
                    f'DELETE FROM {table} WHERE id=1'):
                with self.subTest(table=table, sql=statement.split()[0]):
                    before = connection.execute(
                        f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                    with self.assertRaises(sqlite3.IntegrityError) as caught:
                        connection.execute(statement)
                    self.assertEqual(str(caught.exception), expected)
                    connection.rollback()
                    after = connection.execute(
                        f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                    self.assertEqual(after, before)

        # Simulate a stronger raw writer dropping the update trigger, then
        # tampering: both hash chains must still detect the row change.
        with pilot._lock:
            pilot._db.execute('DROP TRIGGER trg_pilot_audit_no_update')
            pilot._db.execute(
                "UPDATE pilot_audit SET action='tampered' WHERE id=1")
            pilot._db.commit()
        pilot_result = pilot.verify_audit_chain()
        self.assertFalse(pilot_result['ok'])
        self.assertEqual(pilot_result['reason'], 'entry_hash_mismatch')
        with auth._lock:
            auth._db.execute('DROP TRIGGER trg_auth_audit_no_update')
            auth._db.execute(
                "UPDATE auth_audit SET detail='tampered' WHERE id=1")
            auth._db.commit()
        auth_result = auth.verify_audit_chain()
        self.assertFalse(auth_result['ok'])
        self.assertEqual(auth_result['reason'], 'entry_hash_mismatch')
        # Reopening restores A581 triggers (not self-healing the chain).
        raw = sqlite3.connect(str(pilot_path))
        try:
            self.assertEqual(raw.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_pilot_audit_no_update'").fetchone()[0], 0)
        finally:
            raw.close()
        pilot.close()
        auth.close()
        reopened_pilot = PilotStore(pilot_path)
        self.addCleanup(reopened_pilot.close)
        reopened_auth = TenantAuthStore(str(auth_path), iterations=1000)
        self.addCleanup(reopened_auth.close)
        self.assertFalse(reopened_pilot.verify_audit_chain()['ok'])
        self.assertFalse(reopened_auth.verify_audit_chain()['ok'])
        for connection, trigger in (
                (reopened_pilot._db, 'trg_pilot_audit_no_update'),
                (reopened_auth._db, 'trg_auth_audit_no_update')):
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' "
                "AND name=?", (trigger,)).fetchone()[0], 1)

    def test_workflow_still_runs_full_behavioral_suite_command_unchanged(self):
        text = WORKFLOW.read_text(encoding='utf-8')
        self.assertIn('run: python -m unittest discover -s tests -v', text)
        self.assertNotIn('continue-on-error', text)
        self.assertNotIn('unittest discover -s tests -v -k', text)
        # The root-cause fix is in test files only; triggers remain enforced.
        for source in (
                'corridor_lifeline/pilot_data.py',
                'corridor_lifeline/tenant_auth.py'):
            self.assertIn('is append-only', (ROOT / source).read_text(
                encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()

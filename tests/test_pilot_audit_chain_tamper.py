"""A56 synthetic tamper-evidence proof for the pilot audit hash chain.

Covers the existing ``PilotStore.verify_audit_chain()`` / ``verify_chain_rows``
verification path (no production behaviour changes): intact chain verifies,
tampered/deleted/reordered rows are detected, and detection output contains
only ``ok/checked/broken_at/reason`` (IDs/counts) with no secrets, tokens,
emails or reading values. Synthetic local temp SQLite only.
"""
import json
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import AUDIT_GENESIS, audit_entry_hash, verify_chain_rows

TENANT = 'ten_synthetic_a56'
ACTOR = 'operator-secret-a56@example.invalid'
SENSITIVE_MARKERS = (
    'SYNTHETIC_SECRET_TOKEN_A56',
    'synthetic-password-A56',
    ACTOR,
    '543219.25',
    'site-secret-a56',
)
DETAIL = {
    'note': 'SYNTHETIC_SECRET_TOKEN_A56',
    'password': 'synthetic-password-A56',
    'reading_value': '543219.25',
    'site_id': 'site-secret-a56',
}


class PilotAuditChainTamperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'pilot.sqlite3'

    def seed(self, store, count=3):
        entries = []
        for index in range(1, count + 1):
            entries.append(store.add_audit(
                TENANT, ACTOR,
                'reading_manual' if index % 2 else 'data_export',
                entity_id=f'rd_synthetic_a56_{index}',
                detail={**DETAIL, 'sequence': index},
            ))
        self.assertEqual([entry['id'] for entry in entries], list(range(1, count + 1)))
        return entries

    @staticmethod
    def bypass_pilot_audit_triggers(store):
        # Simulate a stronger raw writer who drops A581 append-only triggers
        # before tampering; the hash chain must still detect row changes.
        store._db.execute('DROP TRIGGER IF EXISTS trg_pilot_audit_no_update')
        store._db.execute('DROP TRIGGER IF EXISTS trg_pilot_audit_no_delete')

    def assert_safe_result(self, result, forbidden=SENSITIVE_MARKERS):
        self.assertEqual(set(result), {'ok', 'checked', 'broken_at', 'reason'})
        self.assertIs(type(result['ok']), bool)
        self.assertIs(type(result['checked']), int)
        self.assertTrue(result['broken_at'] is None or type(result['broken_at']) is int)
        self.assertIn(result['reason'],
                      {None, 'prev_hash_mismatch', 'entry_hash_mismatch', 'id_gap'})
        serialized = json.dumps(result, sort_keys=True, allow_nan=False)
        for marker in forbidden:
            self.assertNotIn(marker, serialized)

    def test_intact_chain_verifies_and_reopen_does_not_change_verification(self):
        store = PilotStore(self.path)
        try:
            self.seed(store)
            result = store.verify_audit_chain()
            self.assertEqual(result, {
                'ok': True, 'checked': 3, 'broken_at': None, 'reason': None,
            })
            self.assert_safe_result(result)
        finally:
            store.close()
        reopened = PilotStore(self.path)
        try:
            result = reopened.verify_audit_chain()
            self.assertEqual(result, {
                'ok': True, 'checked': 3, 'broken_at': None, 'reason': None,
            })
            self.assert_safe_result(result)
        finally:
            reopened.close()

    def test_tampered_pilot_audit_row_is_detected_without_leaking_values(self):
        store = PilotStore(self.path)
        try:
            self.seed(store)
            with store._lock:
                self.bypass_pilot_audit_triggers(store)
                store._db.execute(
                    'UPDATE pilot_audit SET detail=? WHERE id=?',
                    (json.dumps({'tampered': 'SYNTHETIC_SECRET_TOKEN_A56'}), 2))
                store._db.commit()
            result = store.verify_audit_chain()
            self.assertEqual(result, {
                'ok': False, 'checked': 1, 'broken_at': 2,
                'reason': 'entry_hash_mismatch',
            })
            self.assert_safe_result(result)
        finally:
            store.close()
        reopened = PilotStore(self.path)
        try:
            broken = reopened.verify_audit_chain()
            self.assertEqual(broken, {
                'ok': False, 'checked': 1, 'broken_at': 2,
                'reason': 'entry_hash_mismatch',
            })
            self.assert_safe_result(broken)
        finally:
            reopened.close()

    def test_deleted_middle_audit_row_is_detected(self):
        store = PilotStore(self.path)
        try:
            self.seed(store)
            with store._lock:
                self.bypass_pilot_audit_triggers(store)
                store._db.execute('DELETE FROM pilot_audit WHERE id=?', (2,))
                store._db.commit()
            result = store.verify_audit_chain()
            self.assertEqual(result, {
                'ok': False, 'checked': 1, 'broken_at': 3,
                'reason': 'prev_hash_mismatch',
            })
            self.assert_safe_result(result)
        finally:
            store.close()

    def test_deleted_row_with_repaired_prev_link_is_detected_as_id_gap(self):
        store = PilotStore(self.path)
        try:
            self.seed(store)
            with store._lock:
                row_one_hash = store._db.execute(
                    'SELECT entry_hash FROM pilot_audit WHERE id=?', (1,)).fetchone()[0]
                self.bypass_pilot_audit_triggers(store)
                store._db.execute('DELETE FROM pilot_audit WHERE id=?', (2,))
                store._db.execute(
                    'UPDATE pilot_audit SET prev_hash=? WHERE id=?',
                    (row_one_hash, 3))
                store._db.commit()
            result = store.verify_audit_chain()
            self.assertEqual(result, {
                'ok': False, 'checked': 1, 'broken_at': 3,
                'reason': 'id_gap',
            })
            self.assert_safe_result(result)
        finally:
            store.close()

    def test_reordered_pilot_audit_rows_are_detected(self):
        store = PilotStore(self.path)
        try:
            self.seed(store)
            with store._lock:
                # Swap the stored row IDs for rows 2 and 3 so ORDER BY id sees a
                # reordered chain without touching primary keys' uniqueness.
                self.bypass_pilot_audit_triggers(store)
                store._db.execute('UPDATE pilot_audit SET id=-2 WHERE id=2')
                store._db.execute('UPDATE pilot_audit SET id=2 WHERE id=3')
                store._db.execute('UPDATE pilot_audit SET id=3 WHERE id=-2')
                store._db.commit()
            result = store.verify_audit_chain()
            self.assertEqual(result, {
                'ok': False, 'checked': 1, 'broken_at': 2,
                'reason': 'prev_hash_mismatch',
            })
            self.assert_safe_result(result)
        finally:
            store.close()

    def test_verify_chain_rows_rejects_reordered_sequence_without_leaking(self):
        fields_one = [1, '2026-12-20T00:00:00+00:00', TENANT, ACTOR,
                      'reading_manual', 'rd_synthetic_a56_1',
                      json.dumps(DETAIL, sort_keys=True)]
        hash_one = audit_entry_hash(AUDIT_GENESIS, fields_one)
        fields_two = [2, '2026-12-20T00:00:01+00:00', TENANT, ACTOR,
                      'data_export', 'rd_synthetic_a56_2',
                      json.dumps(DETAIL, sort_keys=True)]
        hash_two = audit_entry_hash(hash_one, fields_two)
        ordered = [
            (1, AUDIT_GENESIS, hash_one, fields_one),
            (2, hash_one, hash_two, fields_two),
        ]
        intact = verify_chain_rows(ordered)
        self.assertEqual(intact, {
            'ok': True, 'checked': 2, 'broken_at': None, 'reason': None,
        })
        self.assert_safe_result(intact)
        reordered = verify_chain_rows([ordered[1], ordered[0]])
        self.assertEqual(reordered, {
            'ok': False, 'checked': 0, 'broken_at': 2,
            'reason': 'prev_hash_mismatch',
        })
        self.assert_safe_result(reordered)


if __name__ == '__main__':
    unittest.main()

"""A590 pilot audit-chain tamper-evidence gate.

Read-only audit first (no backend edits by this lane):
- ``pilot_data.PilotStore.verify_audit_chain`` and
  ``tenant_auth.TenantAuthStore.verify_audit_chain`` both call
  ``verify_chain_rows`` over rows ordered by ``id ASC``, checking genesis
  ``prev_hash`` -> stored ``entry_hash`` -> recomputed
  ``audit_entry_hash(prev, fields)`` and contiguous row ids. Return shape is
  only ``{ok, checked, broken_at, reason}`` with reasons ``prev_hash_mismatch``,
  ``entry_hash_mismatch`` or ``id_gap`` and fixed secret-free values.
- A581 added SQLite append-only triggers
  (``trg_pilot_audit_no_update``/``no_delete`` and
  ``trg_auth_audit_no_update``/``no_delete``) that reject raw connection
  UPDATE/DELETE with fixed ``<table> is append-only`` messages. A writable raw
  SQLite connection can still ``DROP TRIGGER`` and then change rows; this is
  what the hash chain is meant to detect.
- Existing tests audited without duplication: A56
  ``test_pilot_audit_chain_tamper.py`` (direct raw DML now hit A581 triggers
  and error rather than testing detection), A581
  ``test_pilot_audit_trigger_gate.py``, ``test_pilot_audit_immutability.py``
  and ``test_pilot_audit_trail_integrity_gate.py``.

Honest residuals documented in DONE (asserted as actual behaviour here, not
silently fixed): deleting/truncating the tail row leaves a shorter internally
valid chain and ``verify_audit_chain`` returns ``ok: True``; the local SHA-256
chain is unkeyed, so a raw writer who drops the update trigger and recomputes
every hash from the changed row onward also verifies ``ok: True``. There is no
external head anchor/WORM signature and no expected row-count/head argument.
Synthetic temp SQLite only; no network, installs, secrets, real customers or
email/buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import (
    AUDIT_GENESIS,
    TenantAuthStore,
    audit_entry_hash,
)

EMAIL_A = 'synthetic.a590.alpha@example.invalid'
EMAIL_B = 'synthetic.a590.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A590-Password-Alpha-1'
PASSWORD_B = 'Synthetic-A590-Password-Bravo-1'
ACTOR = 'synthetic-a590-operator@example.invalid'
MARKER = 'SYNTHETIC-A590-TAMPER-SECRET-9f2c'
SENSITIVE = (MARKER, EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, ACTOR)


class PilotAuditChainTamperGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a590-audit-tamper-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _seed_pilot(self, name):
        path = self.root / name / 'pilot.sqlite3'
        path.parent.mkdir()
        store = PilotStore(path)
        try:
            for index in range(1, 6):
                store.add_audit(
                    'ten_a590', ACTOR,
                    'reading_manual' if index % 2 else 'data_export',
                    f'rd_a590_{index}',
                    {'sequence': index, 'note': MARKER},
                )
        finally:
            store.close()
        return path

    def _seed_auth(self, name):
        path = self.root / name / 'auth.sqlite3'
        path.parent.mkdir()
        store = TenantAuthStore(str(path), iterations=1000)
        try:
            tenant = store.create_tenant('A590 Synthetic Tenant')
            store.create_user(tenant, EMAIL_A, PASSWORD_A, 'admin')
            store.authenticate(EMAIL_A, PASSWORD_A)
            store.create_user(tenant, EMAIL_B, PASSWORD_B, 'member')
            store.authenticate(EMAIL_B, PASSWORD_B)
        finally:
            store.close()
        return path

    def _verify_pilot(self, path):
        store = PilotStore(path)
        try:
            return store.verify_audit_chain()
        finally:
            store.close()

    def _verify_auth(self, path):
        store = TenantAuthStore(str(path), iterations=1000)
        try:
            return store.verify_audit_chain()
        finally:
            store.close()

    def _raw(self, path, statements, *, drop_trigger=None):
        connection = sqlite3.connect(str(path))
        try:
            if drop_trigger is not None:
                connection.execute(f'DROP TRIGGER {drop_trigger}')
            for sql, params in statements:
                connection.execute(sql, params)
            connection.commit()
        finally:
            connection.close()

    def _assert_safe_result(self, result):
        self.assertEqual(set(result), {'ok', 'checked', 'broken_at', 'reason'})
        serialized = json.dumps(result, sort_keys=True)
        for marker in SENSITIVE:
            self.assertNotIn(marker, serialized)
        self.assertNotIn(str(self.root), serialized)

    def test_untouched_chains_pass_and_triggers_block_raw_update_delete(self):
        pilot_path = self._seed_pilot('untouched-pilot')
        auth_path = self._seed_auth('untouched-auth')
        untouched = {
            'ok': True, 'checked': 5, 'broken_at': None, 'reason': None,
        }
        self.assertEqual(self._verify_pilot(pilot_path), untouched)
        self.assertEqual(self._verify_auth(auth_path), untouched)
        self._assert_safe_result(self._verify_pilot(pilot_path))
        self._assert_safe_result(self._verify_auth(auth_path))

        # Raw connection UPDATE/DELETE is blocked by the A581 triggers; chain
        # and rows remain untouched (proved; deletion is not possible without
        # dropping the trigger, covered in the detection tests).
        for path, table, update_trigger, delete_trigger in (
                (pilot_path, 'pilot_audit',
                 'trg_pilot_audit_no_update', 'trg_pilot_audit_no_delete'),
                (auth_path, 'auth_audit',
                 'trg_auth_audit_no_update', 'trg_auth_audit_no_delete')):
            for statement, parameters, message in (
                    (f'UPDATE {table} SET detail=? WHERE id=2',
                     ('tampered',), f'{table} is append-only'),
                    (f'DELETE FROM {table} WHERE id=2',
                     (), f'{table} is append-only')):
                with self.subTest(table=table, statement=statement):
                    connection = sqlite3.connect(str(path))
                    try:
                        with self.assertRaises(sqlite3.IntegrityError) as caught:
                            connection.execute(statement, parameters)
                        self.assertEqual(str(caught.exception), message)
                        connection.rollback()
                        count = connection.execute(
                            f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                        self.assertEqual(count, 5)
                    finally:
                        connection.close()
            for trigger in (update_trigger, delete_trigger):
                connection = sqlite3.connect(str(path))
                try:
                    found = connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='trigger' "
                        "AND name=?", (trigger,)).fetchone()
                finally:
                    connection.close()
                self.assertEqual(found, (trigger,))
        self.assertEqual(self._verify_pilot(pilot_path), untouched)
        self.assertEqual(self._verify_auth(auth_path), untouched)

    def test_pilot_audit_chain_detects_mutation_delete_and_tail_reorder(self):
        cases = (
            ('payload-mutation',
             'trg_pilot_audit_no_update',
             (('UPDATE pilot_audit SET detail=? WHERE id=?',
               (json.dumps({'tampered': MARKER}), 2)),),
             {'ok': False, 'checked': 1, 'broken_at': 2,
              'reason': 'entry_hash_mismatch'}),
            ('middle-row-delete',
             'trg_pilot_audit_no_delete',
             (('DELETE FROM pilot_audit WHERE id=?', (2,)),),
             {'ok': False, 'checked': 1, 'broken_at': 3,
              'reason': 'prev_hash_mismatch'}),
            ('tail-reorder',
             'trg_pilot_audit_no_update',
             (('UPDATE pilot_audit SET id=-4 WHERE id=4', ()),
              ('UPDATE pilot_audit SET id=4 WHERE id=5', ()),
              ('UPDATE pilot_audit SET id=5 WHERE id=-4', ())),
             {'ok': False, 'checked': 3, 'broken_at': 4,
              'reason': 'prev_hash_mismatch'}),
        )
        for label, trigger, statements, expected in cases:
            with self.subTest(case=label):
                path = self._seed_pilot('pilot-' + label)
                # Raw writer must first drop the relevant trigger; direct
                # UPDATE/DELETE is blocked while triggers remain installed.
                connection = sqlite3.connect(str(path))
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(
                            'UPDATE pilot_audit SET detail=? WHERE id=2',
                            ('x',))
                    connection.rollback()
                finally:
                    connection.close()
                self._raw(path, statements, drop_trigger=trigger)
                result = self._verify_pilot(path)
                self.assertEqual(result, expected)
                self._assert_safe_result(result)
                # Reopening preserves the detected broken state (no repair).
                self.assertEqual(self._verify_pilot(path), expected)

    def test_auth_audit_chain_detects_mutation_delete_and_tail_reorder(self):
        cases = (
            ('payload-mutation',
             'trg_auth_audit_no_update',
             (('UPDATE auth_audit SET detail=? WHERE id=?',
               (f'tampered {MARKER}', 2)),),
             {'ok': False, 'checked': 1, 'broken_at': 2,
              'reason': 'entry_hash_mismatch'}),
            ('middle-row-delete',
             'trg_auth_audit_no_delete',
             (('DELETE FROM auth_audit WHERE id=?', (2,)),),
             {'ok': False, 'checked': 1, 'broken_at': 3,
              'reason': 'prev_hash_mismatch'}),
            ('tail-reorder',
             'trg_auth_audit_no_update',
             (('UPDATE auth_audit SET id=-4 WHERE id=4', ()),
              ('UPDATE auth_audit SET id=4 WHERE id=5', ()),
              ('UPDATE auth_audit SET id=5 WHERE id=-4', ())),
             {'ok': False, 'checked': 3, 'broken_at': 4,
              'reason': 'prev_hash_mismatch'}),
        )
        for label, trigger, statements, expected in cases:
            with self.subTest(case=label):
                path = self._seed_auth('auth-' + label)
                connection = sqlite3.connect(str(path))
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(
                            'UPDATE auth_audit SET detail=? WHERE id=2',
                            ('x',))
                    connection.rollback()
                finally:
                    connection.close()
                self._raw(path, statements, drop_trigger=trigger)
                result = self._verify_auth(path)
                self.assertEqual(result, expected)
                self._assert_safe_result(result)
                self.assertEqual(self._verify_auth(path), expected)

    def test_tail_truncation_and_unkeyed_recompute_are_undetected_residuals(self):
        # Residual 1: truncating the tail leaves an internally valid prefix;
        # verification returns ok:True (no external head/count anchor).
        for label, seed, verify, table, trigger in (
                ('pilot', self._seed_pilot, self._verify_pilot,
                 'pilot_audit', 'trg_pilot_audit_no_delete'),
                ('auth', self._seed_auth, self._verify_auth,
                 'auth_audit', 'trg_auth_audit_no_delete')):
            with self.subTest(table=table):
                path = seed('truncate-' + label)
                self._raw(
                    path,
                    ((f'DELETE FROM {table} WHERE id=5', ()),),
                    drop_trigger=trigger)
                result = verify(path)
                self.assertEqual(result, {
                    'ok': True, 'checked': 4, 'broken_at': None,
                    'reason': None,
                })
                self._assert_safe_result(result)

        # Residual 2: local SHA-256 chain is unkeyed. A raw writer that drops
        # the update trigger, mutates a row, and recomputes every hash from
        # that row onward also gets ok:True (documented; not fixed here).
        pilot_path = self._seed_pilot('recompute-pilot')
        connection = sqlite3.connect(str(pilot_path))
        try:
            connection.execute('DROP TRIGGER trg_pilot_audit_no_update')
            connection.execute(
                'UPDATE pilot_audit SET detail=? WHERE id=2',
                (json.dumps({'tampered': MARKER}),))
            rows = connection.execute(
                'SELECT id, at, tenant_id, actor, action, entity_id, detail '
                'FROM pilot_audit ORDER BY id ASC').fetchall()
            prev = AUDIT_GENESIS
            for row_id, at, tenant_id, actor, action, entity_id, detail in rows:
                fields = [row_id, at, tenant_id, actor, action, entity_id, detail]
                entry_hash = audit_entry_hash(prev, fields)
                connection.execute(
                    'UPDATE pilot_audit SET prev_hash=?, entry_hash=? '
                    'WHERE id=?', (prev, entry_hash, row_id))
                prev = entry_hash
            connection.commit()
        finally:
            connection.close()
        self.assertEqual(self._verify_pilot(pilot_path), {
            'ok': True, 'checked': 5, 'broken_at': None, 'reason': None,
        })

        auth_path = self._seed_auth('recompute-auth')
        connection = sqlite3.connect(str(auth_path))
        try:
            connection.execute('DROP TRIGGER trg_auth_audit_no_update')
            connection.execute(
                'UPDATE auth_audit SET detail=? WHERE id=2',
                (f'tampered {MARKER}',))
            rows = connection.execute(
                'SELECT id, at, event, user_id, tenant_id, detail '
                'FROM auth_audit ORDER BY id ASC').fetchall()
            prev = AUDIT_GENESIS
            for row_id, at, event, user_id, tenant_id, detail in rows:
                fields = [row_id, at, event, user_id, tenant_id, detail]
                entry_hash = audit_entry_hash(prev, fields)
                connection.execute(
                    'UPDATE auth_audit SET prev_hash=?, entry_hash=? '
                    'WHERE id=?', (prev, entry_hash, row_id))
                prev = entry_hash
            connection.commit()
        finally:
            connection.close()
        self.assertEqual(self._verify_auth(auth_path), {
            'ok': True, 'checked': 5, 'broken_at': None, 'reason': None,
        })


if __name__ == '__main__':
    unittest.main()

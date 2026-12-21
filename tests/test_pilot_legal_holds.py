"""Synthetic tests for tenant-scoped legal-hold registry backend (A342).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant data, secrets, network, email, provider, deletion or
deployment calls. Proves:
- hold placement validation of allow-listed scope/reason code/role/action,
  resource_id rules, bounded ids/actors, secret-like rejection without echo,
  generated public hold ids, per-tenant duplicate conflicts, deterministic
  listing order/pagination and append-only audit rows/triggers;
- release requires a valid role plus a distinct confirmation field matching the
  hold id, generic missing/foreign errors, already-released state error, tenant
  isolation, release metadata/history preservation and append-only audit;
- hold-check matrix for deletion/export-request style actions across tenant,
  whole-scope and resource-specific holds/actions, sorted matched holds,
  read-only checks, `assert_action_allowed` blocked decision/exception, explicit
  `at`, cross-tenant isolation and invalid check inputs;
- injected clock (aware datetime/ISO/epoch, explicit overrides, invalid/raising
  clocks), file privacy/permissions, persistence over reopen, `:memory:` and
  closed-store behavior, AST pure-stdlib/SQLite import guard and no send/network/
  email hooks.
"""
import ast
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_legal_holds as legal_holds
from corridor_lifeline.pilot_legal_holds import (
    BLOCKED_ACTIONS,
    HOLD_REASON_CODES,
    HOLD_ROLES,
    HOLD_SCOPES,
    LegalHoldBlockedError,
    LegalHoldConflict,
    LegalHoldNotFound,
    LegalHoldStateError,
    LegalHoldStorageError,
    LegalHoldValidationError,
    PilotLegalHoldStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
HOLD_FIELDS = {
    'hold_id', 'tenant_id', 'scope', 'resource_id', 'reason_code', 'status',
    'placed_at', 'placed_by_role', 'placed_by_actor', 'released_at',
    'released_by_role', 'released_by_actor',
}
AUDIT_FIELDS = {
    'id', 'at', 'tenant_id', 'hold_id', 'action', 'scope', 'resource_id',
    'reason_code', 'role', 'actor',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


class PilotLegalHoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotLegalHoldStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _place(self, tenant_id='ten_a', hold_id='hold-1', *, scope='site',
               resource_id='site-01', reason_code='litigation',
               role='legal_admin', actor='counsel@example.invalid', at=None):
        return self.store.place_hold(
            tenant_id, scope=scope, resource_id=resource_id,
            reason_code=reason_code, role=role, actor=actor,
            hold_id=hold_id, at=at)

    def test_place_validation_listing_generated_ids_audit_and_isolation(self):
        placed_a = self._place(
            'ten_a', 'hold-a', scope='site', resource_id='site-1',
            reason_code='litigation', role='legal_admin',
            actor='counsel@example.invalid', at=_dt(T0 + 10))
        self.assertEqual(placed_a['hold'], {
            'hold_id': 'hold-a',
            'tenant_id': 'ten_a',
            'scope': 'site',
            'resource_id': 'site-1',
            'reason_code': 'litigation',
            'status': 'active',
            'placed_at': _iso(T0 + 10),
            'placed_by_role': 'legal_admin',
            'placed_by_actor': 'counsel@example.invalid',
            'released_at': None,
            'released_by_role': None,
            'released_by_actor': None,
        })
        self.assertEqual(set(placed_a['hold']), HOLD_FIELDS)
        self.assertEqual(placed_a['audit'], {
            'id': 1,
            'at': _iso(T0 + 10),
            'tenant_id': 'ten_a',
            'hold_id': 'hold-a',
            'action': 'hold_placed',
            'scope': 'site',
            'resource_id': 'site-1',
            'reason_code': 'litigation',
            'role': 'legal_admin',
            'actor': 'counsel@example.invalid',
        })
        self.assertEqual(set(placed_a['audit']), AUDIT_FIELDS)

        # Injected clock supplies default timestamps; actor None -> system.
        self.clock[0] = T0 + 20
        placed_c = self._place(
            'ten_a', 'hold-c', scope='documents', resource_id=None,
            reason_code='dispute', role='compliance_officer', actor=None)
        placed_b = self._place(
            'ten_a', 'hold-b', scope='feedback', resource_id='fb-1',
            reason_code='external_audit', role='tenant_admin',
            actor='admin@example.invalid')
        self.assertEqual(placed_c['hold']['placed_at'], _iso(T0 + 20))
        self.assertEqual(placed_c['hold']['placed_by_actor'], 'system')
        self.assertEqual(placed_c['audit']['actor'], 'system')
        self.assertEqual(placed_c['audit']['id'], 2)
        self.assertEqual(placed_b['audit']['id'], 3)

        # Generated public hold ids are deterministic-format and unique.
        self.clock[0] = T0 + 30
        generated_one = self._place(
            'ten_gen', hold_id=None, scope='readings', resource_id=None,
            reason_code='law_enforcement', role='tenant_admin')
        generated_two = self._place(
            'ten_gen', hold_id=None, scope='tenant', resource_id=None,
            reason_code='contractual_obligation', role='legal_admin')
        for generated in (generated_one['hold']['hold_id'],
                          generated_two['hold']['hold_id']):
            self.assertRegex(generated, r'^lgh_[0-9a-f]{16}$')
            self.assertEqual(len(generated), 20)
        self.assertNotEqual(generated_one['hold']['hold_id'],
                            generated_two['hold']['hold_id'])
        self.assertEqual(generated_two['hold']['resource_id'], None)

        # Listing order: placed_at DESC, hold_id ASC; filters/pagination clamp.
        ten_a_audit_before = self.store.list_audit('ten_a')
        self.assertEqual(len(ten_a_audit_before), 3)
        listed = self.store.list_holds('ten_a')
        self.assertEqual([row['hold_id'] for row in listed],
                         ['hold-b', 'hold-c', 'hold-a'])
        self.assertTrue(all(set(row) == HOLD_FIELDS for row in listed))
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', scope='documents')], ['hold-c'])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', limit=1, offset=1)], ['hold-c'])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', limit=0)], ['hold-b'])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', limit=10000, offset=-5)],
            ['hold-b', 'hold-c', 'hold-a'])
        self.assertEqual(
            self.store.list_holds('ten_a', offset=10**9), [])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', active_only=True)], ['hold-b', 'hold-c', 'hold-a'])
        with self.assertRaises(LegalHoldValidationError):
            self.store.list_holds('ten_a', active_only='yes')
        with self.assertRaises(LegalHoldValidationError):
            self.store.list_holds('ten_a', scope='unknown')
        self.assertEqual(self.store.get_hold('ten_a', 'hold-a'),
                         placed_a['hold'])
        self.assertIsNone(self.store.get_hold('ten_a', 'missing'))
        self.assertIsNone(self.store.get_hold('ten_c', 'hold-a'))
        self.assertEqual(self.store.list_holds('ten_other'), [])
        self.assertEqual(self.store.list_audit('ten_other'), [])

        # Duplicate id in same tenant conflicts without writes; other tenant
        # may reuse the same id independently.
        with self.assertRaises(LegalHoldConflict) as caught:
            self._place('ten_a', 'hold-a', at=_dt(T0 + 40))
        self.assertEqual(str(caught.exception), 'Legal hold already exists')
        self.assertEqual(self.store.list_audit('ten_a'), ten_a_audit_before)
        self.assertEqual(len(self.store.list_holds('ten_a')), 3)
        placed_other = self._place(
            'ten_b', 'hold-a', scope='readings', resource_id=None,
            reason_code='law_enforcement', role='tenant_admin',
            actor='other-counsel', at=_dt(T0 + 15))
        self.assertEqual(placed_other['hold']['tenant_id'], 'ten_b')
        self.assertEqual(placed_other['audit']['id'],
                         self.store.list_audit('ten_b')[0]['id'])
        self.assertGreater(placed_other['audit']['id'], 3)
        self.assertEqual(
            [row['tenant_id'] for row in self.store.list_audit('ten_b')],
            ['ten_b'])
        self.assertEqual(self.store.list_audit('ten_a'), ten_a_audit_before)

        # Audit history newest first, filter/pagination, tenant scoped.
        self.assertEqual([row['id'] for row in ten_a_audit_before],
                         [3, 2, 1])
        self.assertEqual([row['hold_id'] for row in ten_a_audit_before],
                         ['hold-b', 'hold-c', 'hold-a'])
        self.assertTrue(all(row['at'] == _iso(T0 + 10)
                            and row['action'] == 'hold_placed'
                            and row['tenant_id'] == 'ten_a'
                            for row in [ten_a_audit_before[2]]))
        self.assertEqual(
            [row['id'] for row in self.store.list_audit(
                'ten_a', hold_id='hold-a')], [1])
        self.assertEqual(
            [row['id'] for row in self.store.list_audit(
                'ten_a', limit=2, offset=1)], [2, 1])
        self.assertEqual(
            self.store.list_audit('ten_a', hold_id='hold-c',
                                  limit=0, offset=0)[0]['id'], 2)
        self.assertEqual(
            self.store.list_audit('ten_a', limit='bad', offset='bad'),
            ten_a_audit_before)

        # Validation/secret-like rejection: no writes, no echoes, no raw leak.
        secret_marker = 'SYNTHETIC-A342-PLACE-SECRET-MARKER-4b7e'
        bad_place_kwargs = [
            {'scope': 'unknown'}, {'scope': None}, {'scope': 12},
            {'scope': 'tenant', 'resource_id': 'site-01'},
            {'resource_id': 'bad id'}, {'resource_id': 'x' * 129},
            {'resource_id': 12}, {'resource_id': f'password={secret_marker}'},
            {'reason_code': 'because'}, {'reason_code': None},
            {'reason_code': secret_marker},
            {'role': 'owner'}, {'role': None}, {'role': secret_marker},
            {'actor': 'x' * 255}, {'actor': 'bad\nactor'},
            {'actor': 'bad\x7f'}, {'actor': 12}, {'actor': ''},
            {'actor': '   '}, {'actor': f'token={secret_marker}'},
            {'actor': f'password={secret_marker}'},
            {'actor': f'Bearer {secret_marker}'},
            {'actor': f'api_key={secret_marker}'},
            {'actor': f'atlasiq_pilot_session={secret_marker}'},
            {'hold_id': 'bad id'}, {'hold_id': '.bad'},
            {'hold_id': 'x' * 129}, {'hold_id': 12},
            {'hold_id': f'password={secret_marker}'},
        ]
        for bad_kwargs in bad_place_kwargs:
            with self.subTest(bad_kwargs=str(bad_kwargs)[:90]):
                call_kwargs = {'tenant_id': 'ten_bad', 'hold_id': 'valid-hold'}
                call_kwargs.update(bad_kwargs)
                with self.assertRaises(LegalHoldValidationError) as caught:
                    self._place(**call_kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, ' ten', 'ten ', 'bad id', 'bad\nid',
                           'bad\tid', 'x' * 201, 12):
            with self.assertRaises(LegalHoldValidationError):
                self._place(bad_tenant, 'valid-hold')
        for bad_at in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                       'bad-time', True, float('nan'), float('inf'),
                       object()):
            with self.assertRaises(LegalHoldValidationError) as caught:
                self._place('ten_bad', 'valid-hold', at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        for bad_hold_id in ('', '.bad', 'a b', 'x' * 129, None, 12):
            with self.assertRaises(LegalHoldValidationError):
                self.store.get_hold('ten_a', bad_hold_id)
        with self.assertRaises(LegalHoldValidationError):
            self.store.list_audit('ten_a', hold_id='bad id')
        with self.assertRaises(LegalHoldValidationError):
            self.store.list_audit('', limit=1)
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(LegalHoldValidationError):
                self.store.list_holds(bad_tenant)
            with self.assertRaises(LegalHoldValidationError):
                self.store.list_audit(bad_tenant)
        self.assertEqual(self.store.list_holds('ten_bad'), [])
        self.assertEqual(self.store.list_audit('ten_bad'), [])
        self.assertIsNone(self.store.get_hold('ten_bad', 'valid-hold'))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_release_confirmation_roles_isolation_history_and_triggers(self):
        placed_a = self._place(
            'ten_a', 'hold-a', scope='site', resource_id='site-1',
            reason_code='litigation', role='legal_admin', actor='placer-a',
            at=_dt(T0 + 10))
        self._place(
            'ten_a', 'hold-b', scope='documents', resource_id=None,
            reason_code='external_audit', role='compliance_officer',
            actor=None, at=_dt(T0 + 20))
        self._place(
            'ten_b', 'hold-a', scope='readings', resource_id='r-1',
            reason_code='law_enforcement', role='tenant_admin',
            actor='placer-b', at=_dt(T0 + 15))
        self._place(
            'ten_b', 'hold-only-b', scope='feedback', resource_id='fb-1',
            reason_code='dispute', role='legal_admin', actor='placer-b',
            at=_dt(T0 + 16))

        secret_marker = 'SYNTHETIC-A342-RELEASE-SECRET-MARKER-8c1d'
        audit_before = self.store.list_audit('ten_a')
        self.assertEqual(len(audit_before), 2)
        # Distinct confirmation field must exactly match the hold id.
        for bad_confirm in (None, '', 'hold-x', 'HOLD-A', ' hold-a',
                            'hold-a ', f'token={secret_marker}', 123):
            with self.subTest(confirm=str(bad_confirm)[:60]):
                with self.assertRaises(LegalHoldValidationError) as caught:
                    self.store.release_hold(
                        'ten_a', 'hold-a', role='legal_admin',
                        confirm=bad_confirm, at=_dt(T0 + 50))
                self.assertEqual(
                    str(caught.exception),
                    'Release confirmation must match the hold id')
                self.assertNotIn(secret_marker, str(caught.exception))
        # Missing, foreign and unknown-tenant releases are generic not-found.
        for tenant_id, hold_id in (('ten_a', 'missing'),
                                   ('ten_a', 'hold-only-b'),
                                   ('ten_unknown', 'hold-a')):
            with self.subTest(tenant=tenant_id, hold=hold_id):
                with self.assertRaises(LegalHoldNotFound) as caught:
                    self.store.release_hold(
                        tenant_id, hold_id, role='legal_admin',
                        confirm=hold_id, at=_dt(T0 + 50))
                self.assertEqual(str(caught.exception),
                                 'Legal hold not found')
        # Invalid role/actor/at fail before any mutation.
        for bad_role in ('owner', None, '', 'tenant_admin '):
            with self.assertRaises(LegalHoldValidationError) as caught:
                self.store.release_hold(
                    'ten_a', 'hold-a', role=bad_role, confirm='hold-a',
                    at=_dt(T0 + 50))
            self.assertEqual(
                str(caught.exception),
                'role must be one of: legal_admin, compliance_officer, '
                'tenant_admin')
        for bad_actor in (f'token={secret_marker}', 'bad\nactor', 12,
                          'x' * 255, ''):
            with self.assertRaises(LegalHoldValidationError) as caught:
                self.store.release_hold(
                    'ten_a', 'hold-a', role='legal_admin', confirm='hold-a',
                    actor=bad_actor, at=_dt(T0 + 50))
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_at in (datetime(2026, 1, 1), 'bad-time', True, float('nan')):
            with self.assertRaises(LegalHoldValidationError):
                self.store.release_hold(
                    'ten_a', 'hold-a', role='legal_admin', confirm='hold-a',
                    at=bad_at)
        self.assertEqual(self.store.get_hold('ten_a', 'hold-a'),
                         placed_a['hold'])
        self.assertEqual(self.store.list_audit('ten_a'), audit_before)
        self.assertEqual(
            self.store.get_hold('ten_b', 'hold-only-b')['status'], 'active')

        # Successful release preserves placement fields, records releaser and
        # appends one fixed audit row; repeated release is a state error.
        released = self.store.release_hold(
            'ten_a', 'hold-a', role='compliance_officer', confirm='hold-a',
            actor='releaser-a', at=_dt(T0 + 100))
        hold = released['hold']
        self.assertEqual(hold['status'], 'released')
        self.assertEqual(hold['released_at'], _iso(T0 + 100))
        self.assertEqual(hold['released_by_role'], 'compliance_officer')
        self.assertEqual(hold['released_by_actor'], 'releaser-a')
        self.assertEqual(hold['placed_at'], placed_a['hold']['placed_at'])
        self.assertEqual(hold['placed_by_role'], 'legal_admin')
        self.assertEqual(hold['placed_by_actor'], 'placer-a')
        self.assertEqual(hold['scope'], 'site')
        self.assertEqual(hold['resource_id'], 'site-1')
        self.assertEqual(hold['reason_code'], 'litigation')
        self.assertEqual(set(hold), HOLD_FIELDS)
        self.assertEqual(released['audit'], {
            'id': 5,
            'at': _iso(T0 + 100),
            'tenant_id': 'ten_a',
            'hold_id': 'hold-a',
            'action': 'hold_released',
            'scope': 'site',
            'resource_id': 'site-1',
            'reason_code': 'litigation',
            'role': 'compliance_officer',
            'actor': 'releaser-a',
        })
        state_after_release = self.store.get_hold('ten_a', 'hold-a')
        audit_after_release = self.store.list_audit('ten_a')
        self.assertEqual(len(audit_after_release), 3)
        with self.assertRaises(LegalHoldStateError) as caught:
            self.store.release_hold(
                'ten_a', 'hold-a', role='legal_admin', confirm='hold-a',
                actor='second-releaser', at=_dt(T0 + 110))
        self.assertEqual(str(caught.exception),
                         'Legal hold is already released')
        self.assertEqual(self.store.get_hold('ten_a', 'hold-a'),
                         state_after_release)
        self.assertEqual(self.store.list_audit('ten_a'),
                         audit_after_release)
        with self.assertRaises(LegalHoldValidationError):
            self.store.release_hold(
                'ten_a', 'hold-a', role='legal_admin', confirm='wrong',
                at=_dt(T0 + 110))
        self.assertEqual(self.store.list_audit('ten_a'),
                         audit_after_release)

        # History/listing keeps released records; active_only excludes them.
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds('ten_a')],
            ['hold-b', 'hold-a'])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', active_only=True)], ['hold-b'])
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', scope='site')], ['hold-a'])
        self.assertEqual(
            [row['action'] for row in self.store.list_audit(
                'ten_a', hold_id='hold-a')],
            ['hold_released', 'hold_placed'])
        self.assertEqual(
            [row['action'] for row in self.store.list_audit('ten_a')],
            ['hold_released', 'hold_placed', 'hold_placed'])
        self.assertEqual(
            [row['id'] for row in self.store.list_audit(
                'ten_a', limit=2, offset=1)], [2, 1])
        self.assertEqual(
            self.store.list_audit('ten_a', hold_id='other'), [])

        # Tenant B's same-id hold stays independent; release defaults actor to
        # system and writes only tenant B audit rows.
        self.assertEqual(self.store.get_hold('ten_b', 'hold-a')['status'],
                         'active')
        released_b = self.store.release_hold(
            'ten_b', 'hold-a', role='tenant_admin', confirm='hold-a',
            actor=None, at=_dt(T0 + 120))
        self.assertEqual(released_b['hold']['status'], 'released')
        self.assertEqual(released_b['hold']['released_by_actor'], 'system')
        self.assertEqual(released_b['audit']['tenant_id'], 'ten_b')
        self.assertEqual(released_b['audit']['action'], 'hold_released')
        self.assertEqual(self.store.get_hold('ten_a', 'hold-a'),
                         state_after_release)
        self.assertEqual(self.store.list_audit('ten_a'),
                         audit_after_release)
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_audit('ten_b')],
            ['hold-a', 'hold-only-b', 'hold-a'])
        self.assertTrue(all(row['tenant_id'] == 'ten_b'
                            for row in self.store.list_audit('ten_b')))

        # Audit table is append-only via SQLite triggers.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_legal_hold_audit SET actor=? WHERE id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_legal_hold_audit WHERE id=1')
            self.assertEqual(
                connection.execute(
                    'SELECT actor FROM pilot_legal_hold_audit WHERE id=1'
                ).fetchone()[0], 'placer-a')
        finally:
            connection.close()
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_hold_check_matrix_blocks_actions_readonly_and_cross_tenant(self):
        check_time = _dt(T0 + 50)
        clean = self.store.check_action_allowed(
            'ten_a', action='deletion', scope='site', resource_id='site-01',
            at=check_time)
        self.assertEqual(clean, {
            'tenant_id': 'ten_a',
            'checked_at': _iso(T0 + 50),
            'action': 'deletion',
            'scope': 'site',
            'resource_id': 'site-01',
            'allowed': True,
            'blocked': False,
            'reason': 'no_active_hold',
            'active_hold_ids': [],
            'active_holds': [],
        })
        allowed_assert = self.store.assert_action_allowed(
            'ten_a', action='export_request', scope='documents',
            resource_id='doc-01', at=check_time)
        self.assertEqual(allowed_assert['allowed'], True)
        self.assertEqual(allowed_assert['reason'], 'no_active_hold')
        self.assertEqual(self.store.list_audit('ten_a'), [])

        # Invalid check inputs reject fixed secret-free errors.
        secret_marker = 'SYNTHETIC-A342-CHECK-SECRET-MARKER-1e9f'
        for bad_action in ('delete', '', None, f'token={secret_marker}'):
            with self.subTest(action=str(bad_action)[:50]):
                with self.assertRaises(LegalHoldValidationError) as caught:
                    self.store.check_action_allowed('ten_a', action=bad_action)
                self.assertEqual(
                    str(caught.exception),
                    'action must be one of: ' + ', '.join(BLOCKED_ACTIONS))
                self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(LegalHoldValidationError) as caught:
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope='users')
        self.assertEqual(str(caught.exception),
                         'scope must be one of: ' + ', '.join(HOLD_SCOPES))
        with self.assertRaises(LegalHoldValidationError) as caught:
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope=None, resource_id='site-01')
        self.assertEqual(str(caught.exception), 'resource_id requires scope')
        with self.assertRaises(LegalHoldValidationError) as caught:
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope='tenant',
                resource_id='site-01')
        self.assertEqual(str(caught.exception),
                         'resource_id must be null for tenant scope')
        with self.assertRaises(LegalHoldValidationError) as caught:
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope='site',
                resource_id='bad id')
        self.assertEqual(str(caught.exception), 'resource_id is invalid')
        with self.assertRaises(LegalHoldValidationError):
            self.store.check_action_allowed(
                '', action='deletion', scope='site', at=check_time)
        with self.assertRaises(LegalHoldValidationError) as caught:
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope='site',
                at=datetime(2026, 1, 1))
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')
        with self.assertRaises(LegalHoldValidationError):
            self.store.check_action_allowed(
                'ten_a', action='deletion', scope='site', at='bad-time')

        # A tenant-wide hold blocks every action/target shape.
        self._place(
            'ten_a', 'tenant-hold', scope='tenant', resource_id=None,
            reason_code='regulatory_investigation', role='legal_admin',
            actor='legal-a', at=_dt(T0 + 10))
        action_targets = [
            ('deletion', None, None),
            ('deletion_request', 'site', 'site-01'),
            ('export', 'readings', None),
            ('export_request', 'documents', 'doc-01'),
            ('retention_deletion', 'feedback', None),
        ]
        for action, scope, resource in action_targets:
            decision = self.store.check_action_allowed(
                'ten_a', action=action, scope=scope, resource_id=resource,
                at=check_time)
            self.assertEqual(decision['tenant_id'], 'ten_a')
            self.assertEqual(decision['checked_at'], _iso(T0 + 50))
            self.assertEqual(decision['action'], action)
            self.assertEqual(decision['scope'], scope)
            self.assertEqual(decision['resource_id'], resource)
            self.assertIs(decision['allowed'], False)
            self.assertIs(decision['blocked'], True)
            self.assertEqual(decision['reason'], 'legal_hold')
            self.assertEqual(decision['active_hold_ids'], ['tenant-hold'])
            self.assertEqual(len(decision['active_holds']), 1)
            self.assertEqual(decision['active_holds'][0]['hold_id'],
                             'tenant-hold')
            self.assertEqual(decision['active_holds'][0]['status'], 'active')
            with self.assertRaises(LegalHoldBlockedError) as caught:
                self.store.assert_action_allowed(
                    'ten_a', action=action, scope=scope, resource_id=resource,
                    at=check_time)
            exc = caught.exception
            self.assertEqual(str(exc),
                             'Action is blocked by an active legal hold')
            self.assertEqual(exc.status, 409)
            self.assertEqual(exc.code, 'legal_hold_active')
            self.assertEqual(exc.decision, decision)

        # Overlapping tenant + resource holds are sorted by hold id.
        self._place(
            'ten_a', 'site-hold', scope='site', resource_id='site-01',
            reason_code='litigation', role='tenant_admin', actor='admin-a',
            at=_dt(T0 + 20))
        overlap = self.store.check_action_allowed(
            'ten_a', action='deletion_request', scope='site',
            resource_id='site-01', at=check_time)
        self.assertEqual(overlap['active_hold_ids'],
                         ['site-hold', 'tenant-hold'])
        self.assertEqual([hold['hold_id'] for hold in overlap['active_holds']],
                         ['site-hold', 'tenant-hold'])
        self.assertEqual(
            self.store.check_action_allowed(
                'ten_a', action='export',
                at=check_time)['active_hold_ids'],
            ['site-hold', 'tenant-hold'])

        # Release tenant-wide hold; site hold blocks only matching/site-wide/
        # tenant-wide targets, not other scopes.
        self.store.release_hold(
            'ten_a', 'tenant-hold', role='compliance_officer',
            confirm='tenant-hold', actor='release-a', at=_dt(T0 + 30))
        site_match = self.store.check_action_allowed(
            'ten_a', action='deletion', scope='site', resource_id='site-01',
            at=check_time)
        self.assertEqual(site_match['active_hold_ids'], ['site-hold'])
        self.assertIs(site_match['blocked'], True)
        for action, scope, resource in (
                ('deletion', 'site', 'site-02'),
                ('export', 'readings', 'r-1'),
                ('export_request', 'readings', None),
                ('deletion_request', 'documents', 'doc-01')):
            decision = self.store.check_action_allowed(
                'ten_a', action=action, scope=scope, resource_id=resource,
                at=check_time)
            self.assertIs(decision['allowed'], True)
            self.assertEqual(decision['reason'], 'no_active_hold')
            self.assertEqual(decision['active_hold_ids'], [])
        for scope, resource in (('site', None), (None, None)):
            decision = self.store.check_action_allowed(
                'ten_a', action='export', scope=scope, resource_id=resource,
                at=check_time)
            self.assertIs(decision['blocked'], True)
            self.assertEqual(decision['active_hold_ids'], ['site-hold'])

        # Whole-scope readings hold and resource-specific documents hold match
        # conservatively at whole-scope targets and exactly at resource targets.
        self._place(
            'ten_a', 'readings-hold', scope='readings', resource_id=None,
            reason_code='dispute', role='legal_admin', actor='legal-2',
            at=_dt(T0 + 40))
        self._place(
            'ten_a', 'doc-hold', scope='documents', resource_id='doc-9',
            reason_code='external_audit', role='compliance_officer',
            actor=None, at=_dt(T0 + 40))
        expectations = [
            ('deletion', 'readings', 'r-any', True, ['readings-hold']),
            ('retention_deletion', 'readings', None, True,
             ['readings-hold']),
            ('deletion', 'site', 'site-01', True, ['site-hold']),
            ('deletion', 'site', 'site-02', False, []),
            ('export_request', 'documents', 'doc-9', True, ['doc-hold']),
            ('export_request', 'documents', 'doc-10', False, []),
            ('export_request', 'documents', None, True, ['doc-hold']),
            ('deletion_request', 'feedback', 'fb-1', False, []),
            ('export', None, None, True,
             ['doc-hold', 'readings-hold', 'site-hold']),
        ]
        for action, scope, resource, blocked, hold_ids in expectations:
            with self.subTest(action=action, scope=scope, resource=resource):
                decision = self.store.check_action_allowed(
                    'ten_a', action=action, scope=scope, resource_id=resource,
                    at=check_time)
                self.assertIs(decision['blocked'], blocked)
                self.assertIs(decision['allowed'], not blocked)
                self.assertEqual(decision['active_hold_ids'], hold_ids)
                if blocked:
                    self.assertEqual(decision['reason'], 'legal_hold')
                    self.assertEqual(
                        [hold['hold_id'] for hold in decision['active_holds']],
                        hold_ids)
                else:
                    self.assertEqual(decision['reason'], 'no_active_hold')
                    self.assertEqual(decision['active_holds'], [])

        # Checks are read-only: no audit writes, no hold mutations.
        audit_before = self.store.list_audit('ten_a')
        holds_before = self.store.list_holds('ten_a')
        self.assertEqual(len(audit_before), 5)
        self.assertEqual(
            [row['hold_id'] for row in self.store.list_holds(
                'ten_a', active_only=True)],
            ['doc-hold', 'readings-hold', 'site-hold'])
        for _ in range(3):
            self.store.check_action_allowed(
                'ten_a', action='export', at=check_time)
            with self.assertRaises(LegalHoldBlockedError):
                self.store.assert_action_allowed(
                    'ten_a', action='deletion', scope='site',
                    resource_id='site-01', at=check_time)
        self.assertEqual(self.store.list_audit('ten_a'), audit_before)
        self.assertEqual(self.store.list_holds('ten_a'), holds_before)

        # Cross-tenant isolation: ten_b has its own same-resource site hold and
        # is unaffected by every ten_a hold; ten_a checks never see ten_b.
        self._place(
            'ten_b', 'hold-b', scope='site', resource_id='site-01',
            reason_code='dispute', role='tenant_admin', actor=None,
            at=_dt(T0 + 45))
        ten_b_site = self.store.check_action_allowed(
            'ten_b', action='deletion', scope='site', resource_id='site-01',
            at=check_time)
        self.assertEqual(ten_b_site['active_hold_ids'], ['hold-b'])
        self.assertIs(ten_b_site['blocked'], True)
        self.assertEqual(
            self.store.check_action_allowed(
                'ten_b', action='export', scope='documents',
                resource_id='doc-9', at=check_time)['allowed'], True)
        self.assertEqual(
            self.store.check_action_allowed(
                'ten_b', action='deletion', at=check_time)['active_hold_ids'],
            ['hold-b'])
        self.assertNotIn(
            'hold-b',
            self.store.check_action_allowed(
                'ten_a', action='deletion', at=check_time)['active_hold_ids'])

        # Releasing all ten_a holds unblocks target/action shapes while ten_b
        # remains blocked until its own hold is released.
        for hold_id in ('site-hold', 'readings-hold', 'doc-hold'):
            self.store.release_hold(
                'ten_a', hold_id, role='tenant_admin', confirm=hold_id,
                actor='release-final', at=_dt(T0 + 60))
        for action, scope, resource in (
                ('deletion', None, None),
                ('export_request', 'documents', 'doc-9'),
                ('retention_deletion', 'feedback', 'fb-1'),
                ('deletion_request', 'site', 'site-01')):
            decision = self.store.assert_action_allowed(
                'ten_a', action=action, scope=scope, resource_id=resource,
                at=check_time)
            self.assertIs(decision['allowed'], True)
            self.assertEqual(decision['reason'], 'no_active_hold')
            self.assertEqual(decision['active_holds'], [])
        self.assertIs(self.store.check_action_allowed(
            'ten_b', action='deletion', scope='site', resource_id='site-01',
            at=check_time)['blocked'], True)
        self.store.release_hold(
            'ten_b', 'hold-b', role='legal_admin', confirm='hold-b',
            actor=None, at=_dt(T0 + 70))
        self.assertIs(self.store.check_action_allowed(
            'ten_b', action='deletion', scope='site', resource_id='site-01',
            at=check_time)['allowed'], True)
        self.assertEqual(len(self.store.list_audit('ten_a')), 8)
        self.assertEqual(len(self.store.list_audit('ten_b')), 2)
        self.assertTrue(all(
            row['tenant_id'] == 'ten_a'
            and row['action'] in ('hold_placed', 'hold_released')
            for row in self.store.list_audit('ten_a')))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_clock_persistence_closed_memory_privacy_and_pure_imports(self):
        # Main store: default clock placement/release and persistence reopen.
        placed = self._place('ten_a', 'persist-hold', actor='placer-a')
        self.assertEqual(placed['hold']['placed_at'], _iso(T0))
        self.clock[0] = T0 + 60
        released = self.store.release_hold(
            'ten_a', 'persist-hold', role='legal_admin',
            confirm='persist-hold', actor='releaser-a')
        self.assertEqual(released['hold']['released_at'], _iso(T0 + 60))
        self.clock[0] = T0 + 70
        active = self._place('ten_a', 'active-hold', scope='documents',
                             resource_id='doc-1', actor='placer-a')
        self.assertEqual(active['hold']['status'], 'active')
        audit_before_close = self.store.list_audit('ten_a')
        self.assertEqual(len(audit_before_close), 3)
        self.store.close()
        self.store.close()  # idempotent

        reopened = PilotLegalHoldStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.get_hold('ten_a', 'persist-hold'),
                         released['hold'])
        self.assertEqual(reopened.get_hold('ten_a', 'active-hold'),
                         active['hold'])
        self.assertEqual(reopened.list_audit('ten_a'), audit_before_close)
        self.assertEqual(
            [row['hold_id'] for row in reopened.list_holds(
                'ten_a', active_only=True)], ['active-hold'])
        connection = sqlite3.connect(self.store_path)
        try:
            self.assertEqual(
                connection.execute(
                    'SELECT COUNT(*) FROM pilot_legal_hold_audit'
                ).fetchone()[0], 3)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_legal_hold_audit SET reason_code=? WHERE id=1',
                    ('dispute',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_legal_hold_audit WHERE id=1')
            self.assertEqual(
                connection.execute(
                    'SELECT reason_code FROM pilot_legal_hold_audit WHERE id=1'
                ).fetchone()[0], 'litigation')
        finally:
            connection.close()
        with self.assertRaises(LegalHoldConflict):
            reopened.place_hold(
                'ten_a', scope='site', reason_code='dispute',
                role='legal_admin', hold_id='persist-hold', at=_dt(T0 + 80))

        # Explicit `at` accepts aware datetime/ISO/epoch and works even when the
        # injected clock would raise; naive ISO/text still fails.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotLegalHoldStore(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        at_variants = [
            aware,
            '2026-01-02T03:04:05Z',
            '2026-01-02T11:04:05+08:00',
            '2026-01-02T03:04:05.000000+00:00',
            aware.timestamp(),
        ]
        for index, at_value in enumerate(at_variants):
            hold = clock_store.place_hold(
                'ten_times', scope='site', resource_id=f'site-{index}',
                reason_code='litigation', role='legal_admin',
                hold_id=f'time-{index}', at=at_value)
            self.assertEqual(hold['hold']['placed_at'], expected)
            self.assertEqual(hold['audit']['at'], expected)
        check = clock_store.check_action_allowed(
            'ten_times', action='deletion', scope='site',
            resource_id='other-site', at=aware)
        self.assertEqual(check['checked_at'], expected)
        self.assertEqual(check['allowed'], True)
        released_time = clock_store.release_hold(
            'ten_times', 'time-0', role='compliance_officer',
            confirm='time-0', at=aware.timestamp())
        self.assertEqual(released_time['hold']['released_at'], expected)
        for operation in (
                lambda: clock_store.place_hold(
                    'ten_times', scope='site', reason_code='litigation',
                    role='legal_admin', hold_id='no-clock'),
                lambda: clock_store.release_hold(
                    'ten_times', 'time-1', role='legal_admin',
                    confirm='time-1'),
                lambda: clock_store.check_action_allowed(
                    'ten_times', action='deletion')):
            with self.assertRaises(LegalHoldValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Legal hold clock is invalid')
        # Read operations do not need the clock.
        self.assertEqual(
            clock_store.get_hold('ten_times', 'time-1')['status'], 'active')
        self.assertEqual(
            len(clock_store.list_holds('ten_times')), len(at_variants))
        self.assertGreaterEqual(
            len(clock_store.list_audit('ten_times')), len(at_variants) + 1)

        # Invalid post-construction clocks fail safely on clock-using methods;
        # non-callable constructor clock is rejected up front.
        bad_clocks = (
            lambda: datetime(2026, 1, 1),
            lambda: '2026-01-01T00:00:00',
            lambda: 'bad-time',
            lambda: float('nan'),
            lambda: float('inf'),
            lambda: True,
            lambda: object(),
            _boom,
        )
        for index, bad_clock in enumerate(bad_clocks):
            bad_store = PilotLegalHoldStore(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            for operation in (
                    lambda: bad_store.place_hold(
                        'ten_bad_clock', scope='site',
                        reason_code='litigation', role='legal_admin'),
                    lambda: bad_store.check_action_allowed(
                        'ten_bad_clock', action='deletion')):
                with self.assertRaises(LegalHoldValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Legal hold clock is invalid')
            # Explicit at bypasses bad clock; reads remain functional.
            explicit = bad_store.place_hold(
                'ten_bad_clock', scope='site', reason_code='litigation',
                role='legal_admin', hold_id='explicit', at=aware)
            self.assertEqual(explicit['hold']['placed_at'], expected)
            self.assertEqual(
                bad_store.get_hold('ten_bad_clock', 'explicit')['hold_id'],
                'explicit')
            self.assertEqual(
                bad_store.check_action_allowed(
                    'ten_bad_clock', action='deletion', at=aware)['allowed'],
                False)
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotLegalHoldStore(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')

        # :memory: store lifecycle and closed-store safe storage errors.
        memory = PilotLegalHoldStore(':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        memory_hold = memory.place_hold(
            'ten_mem', scope='tenant', reason_code='external_audit',
            role='tenant_admin', hold_id='mem-hold', actor=None)
        self.assertEqual(memory_hold['hold']['placed_at'], _iso(T0))
        self.assertIs(memory.check_action_allowed(
            'ten_mem', action='export')['blocked'], True)
        self.assertEqual(memory.list_holds('ten_mem')[0]['hold_id'],
                         'mem-hold')
        with self.assertRaises(LegalHoldBlockedError):
            memory.assert_action_allowed('ten_mem', action='deletion')
        memory.release_hold(
            'ten_mem', 'mem-hold', role='tenant_admin', confirm='mem-hold')
        self.assertIs(memory.check_action_allowed(
            'ten_mem', action='export')['allowed'], True)
        self.assertEqual(len(memory.list_audit('ten_mem')), 2)
        with PilotLegalHoldStore(':memory:', now=lambda: T0) as scoped:
            scoped.place_hold(
                'ten_scoped', scope='site', reason_code='litigation',
                role='legal_admin', hold_id='scoped-hold')
        with self.assertRaises(LegalHoldStorageError):
            scoped.get_hold('ten_scoped', 'scoped-hold')
        memory.close()
        for operation in (
                lambda: memory.place_hold(
                    'ten_mem', scope='site', reason_code='litigation',
                    role='legal_admin'),
                lambda: memory.release_hold(
                    'ten_mem', 'mem-hold', role='tenant_admin',
                    confirm='mem-hold'),
                lambda: memory.get_hold('ten_mem', 'mem-hold'),
                lambda: memory.list_holds('ten_mem'),
                lambda: memory.list_audit('ten_mem'),
                lambda: memory.check_action_allowed(
                    'ten_mem', action='export'),
                lambda: memory.assert_action_allowed(
                    'ten_mem', action='export')):
            with self.assertRaises(LegalHoldStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Legal hold storage unavailable')

        # File/dir privacy and secret-free validation without raw marker leak.
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        secret_marker = 'SYNTHETIC-A342-PERSIST-SECRET-MARKER-2a6c'
        with self.assertRaises(LegalHoldValidationError) as caught:
            reopened.place_hold(
                'ten_a', scope='site', reason_code='litigation',
                role='legal_admin', actor=f'password={secret_marker}')
        self.assertEqual(str(caught.exception),
                         'actor must not contain secret values')
        self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(LegalHoldValidationError) as caught:
            reopened.place_hold(
                'ten_a', scope='site', reason_code='litigation',
                role='legal_admin', hold_id=f'token={secret_marker}')
        self.assertEqual(str(caught.exception), 'hold_id is invalid')
        self.assertNotIn(secret_marker, str(caught.exception))
        audit_final = reopened.list_audit('ten_a')
        self.assertEqual(len(audit_final), 3)
        with self.assertRaises(LegalHoldValidationError):
            reopened.release_hold(
                'ten_a', 'active-hold', role='legal_admin',
                confirm='active-hold', actor=f'token={secret_marker}')
        self.assertEqual(len(reopened.list_audit('ten_a')), 3)
        self.assertEqual(
            reopened.get_hold('ten_a', 'active-hold')['status'], 'active')
        with self.assertRaises(LegalHoldValidationError):
            reopened.get_hold('', 'active-hold')
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # Pure stdlib/SQLite imports only; no send/network/email hooks.
        self.assertEqual(HOLD_SCOPES, (
            'tenant', 'site', 'readings', 'feedback', 'documents',
            'export_requests', 'deletion_requests'))
        self.assertEqual(HOLD_REASON_CODES, (
            'litigation', 'regulatory_investigation', 'external_audit',
            'dispute', 'law_enforcement', 'contractual_obligation'))
        self.assertEqual(HOLD_ROLES, (
            'legal_admin', 'compliance_officer', 'tenant_admin'))
        self.assertEqual(BLOCKED_ACTIONS, (
            'deletion', 'deletion_request', 'export', 'export_request',
            'retention_deletion'))
        for name in ('LegalHoldError', 'LegalHoldValidationError',
                     'LegalHoldNotFound', 'LegalHoldConflict',
                     'LegalHoldStateError', 'LegalHoldBlockedError',
                     'LegalHoldStorageError', 'PilotLegalHoldStore'):
            self.assertTrue(hasattr(legal_holds, name), name)
        source = Path(legal_holds.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        })
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request'):
            self.assertFalse(hasattr(legal_holds, forbidden), forbidden)
        self.assertIsInstance(re.fullmatch(r'lgh_[0-9a-f]{16}',
                                           'lgh_0123456789abcdef'), re.Match)


if __name__ == '__main__':
    unittest.main()

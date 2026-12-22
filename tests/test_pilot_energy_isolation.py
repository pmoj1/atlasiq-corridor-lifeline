"""A413 deterministic synthetic tests for pilot energy isolation registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real lockout/
tagout devices, energy systems, safety systems, plant, authorities, customers,
prices, contacts, network, email, provider or external calls. Covers tenant
energy isolation records (isolation/equipment/isolation-point/method labels,
applied/verified/released/cancelled lifecycle, idempotent same-status no-op,
terminal states, deterministic equipment/status/method rollups, list/filter/
pagination, append-only history, strict tenant isolation, private persistence,
immutable/transition/terminal/event triggers, limits/id collisions, clock
formats, secret/PII-free non-echoing errors and honesty hygiene).
"""
import ast
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_energy_isolation as ei
from corridor_lifeline.pilot_energy_isolation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_RECORDS_PER_TENANT,
    ENERGY_ISOLATION_EVENTS_TABLE,
    ENERGY_ISOLATION_RECORDS_TABLE,
    EVENT_ACTIONS,
    EnergyIsolationConflictError,
    EnergyIsolationError,
    EnergyIsolationLimitError,
    EnergyIsolationNotFoundError,
    EnergyIsolationRegistry,
    EnergyIsolationStateError,
    EnergyIsolationStorageError,
    EnergyIsolationStore,
    EnergyIsolationValidationError,
    GROUP_BYS,
    HARD_MAX_RECORDS_PER_TENANT,
    ID_ALLOCATION_ATTEMPTS,
    LABEL_ONLY_NOTICE,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_REASON_CHARS,
    MAX_TENANT_ID_LENGTH,
    PilotEnergyIsolationRegistry,
    PilotEnergyIsolationStore,
    RECORD_ID_PATTERN,
    RECORD_ID_PREFIX,
    REDACTED,
    STATUSES,
    TERMINAL_STATUSES,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
SECRET_MARKER = 'SYNTHETIC_A413_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'tenant_id', 'isolation_record_id', 'isolation_label', 'equipment_label',
    'isolation_point_label', 'method_label', 'status', 'is_applied',
    'is_verified', 'is_released', 'is_cancelled', 'revision', 'created_by',
    'created_at', 'updated_by', 'updated_at', 'status_changed_by',
    'status_changed_at', 'labels_only', 'isolation_verified',
    'safety_system_integration', 'regulatory_compliance_claimed',
    'label_only_notice', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'isolation_record_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


class PilotEnergyIsolationRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('eir_%024x' % i for i in range(1, 100))
        self.store = PilotEnergyIsolationRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, isolation='Example Isolation One',
                equipment='Example Pump One', point='Point A',
                method='Lockout', actor='admin@example.invalid', at=None,
                **extra):
        return self.store.create_record(
            tenant, isolation_label=isolation, equipment_label=equipment,
            isolation_point_label=point, method_label=method, actor=actor,
            at=at, **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(ENERGY_ISOLATION_RECORDS_TABLE,
                         'pilot_energy_isolation_records')
        self.assertEqual(ENERGY_ISOLATION_EVENTS_TABLE,
                         'pilot_energy_isolation_events')
        self.assertEqual(RECORD_ID_PREFIX, 'eir_')
        self.assertEqual(RECORD_ID_PATTERN, r'^eir_[0-9a-f]{24}$')
        self.assertEqual(STATUSES, (
            'applied', 'verified', 'released', 'cancelled'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'applied': ('verified', 'released', 'cancelled'),
            'verified': ('released', 'cancelled'),
            'released': (),
            'cancelled': (),
        })
        self.assertEqual(TERMINAL_STATUSES, ('released', 'cancelled'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(GROUP_BYS, ('equipment', 'status', 'method'))
        self.assertEqual(DEFAULT_MAX_RECORDS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_RECORDS_PER_TENANT, 10000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not a real lockout/tagout', LABEL_ONLY_NOTICE)
        self.assertIn('not authority or compliance evidence', LABEL_ONLY_NOTICE)
        self.assertIs(EnergyIsolationRegistry, PilotEnergyIsolationRegistry)
        self.assertIs(PilotEnergyIsolationStore, PilotEnergyIsolationRegistry)
        self.assertIs(EnergyIsolationStore, PilotEnergyIsolationRegistry)
        self.assertEqual(EnergyIsolationValidationError.status, 422)
        self.assertEqual(EnergyIsolationStateError.status, 409)
        self.assertEqual(EnergyIsolationStorageError.status, 503)

        db_path = self.root / 'nested' / 'energy.sqlite3'
        store = PilotEnergyIsolationRegistry(
            db_path, now=lambda: T0, max_records_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_record(
                'ten_a', isolation_label='Example Isolation',
                equipment_label='Example Pump', isolation_point_label='Point A',
                method_label='Lockout', actor='synthetic@example.invalid')
            self.assertRegex(record['isolation_record_id'],
                             re.compile(RECORD_ID_PATTERN))
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({ENERGY_ISOLATION_RECORDS_TABLE,
                             ENERGY_ISOLATION_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_energy_isolation_no_delete',
                'trg_pilot_energy_isolation_immutable',
                'trg_pilot_energy_isolation_terminal',
                'trg_pilot_energy_isolation_status_transition',
                'trg_pilot_energy_isolation_same_status_block',
                'trg_pilot_energy_isolation_status_metadata',
                'trg_pilot_energy_isolation_events_no_update',
                'trg_pilot_energy_isolation_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(EnergyIsolationStorageError) as ctx:
            store.list_records('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'energy_isolation_storage_unavailable'))
        self.assertEqual(str(ctx.exception),
                         'Energy isolation registry storage unavailable')

        with PilotEnergyIsolationRegistry(':memory:', now=lambda: T0) as memory:
            memory.create_record(
                'ten_a', isolation_label='Example Isolation',
                equipment_label='Example Pump', isolation_point_label='Point A',
                method_label='Lockout', actor='synthetic@example.invalid')
        with self.assertRaises(EnergyIsolationStorageError):
            memory.list_records('ten_a')

        for bad_now in (1, 'now', True):
            with self.assertRaises(EnergyIsolationValidationError):
                PilotEnergyIsolationRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(EnergyIsolationValidationError):
                PilotEnergyIsolationRegistry(':memory:', id_generator=bad_gen)
        for bad_max in (0, -1, True, 10001, '5', None):
            with self.assertRaises(EnergyIsolationValidationError):
                PilotEnergyIsolationRegistry(
                    ':memory:', max_records_per_tenant=bad_max)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((EnergyIsolationStorageError,
                                    EnergyIsolationValidationError)):
                PilotEnergyIsolationRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(EnergyIsolationStorageError):
                PilotEnergyIsolationRegistry(link)

        limited = PilotEnergyIsolationRegistry(
            ':memory:', now=lambda: T0, max_records_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        first = limited.create_record(
            'ten_limit', isolation_label='Example Isolation',
            equipment_label='Example Pump', isolation_point_label='Point A',
            method_label='Lockout', actor='synthetic@example.invalid')
        self.assertRegex(first['isolation_record_id'],
                         re.compile(RECORD_ID_PATTERN))
        with self.assertRaises(EnergyIsolationLimitError) as ctx:
            limited.create_record(
                'ten_limit', isolation_label='Example Isolation Two',
                equipment_label='Example Pump', isolation_point_label='Point B',
                method_label='Lockout', actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'energy_isolation_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Energy isolation record limit reached for this tenant')
        other = limited.create_record(
            'ten_other', isolation_label='Example Isolation',
            equipment_label='Example Pump', isolation_point_label='Point A',
            method_label='Lockout', actor='synthetic@example.invalid')
        self.assertEqual(other['tenant_id'], 'ten_other')
        self.assertFalse(hasattr(limited, 'delete_record'))
        self.assertFalse(hasattr(limited, 'update_record'))

    def test_create_validation_exact_fields_events_and_honesty(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        record_id = created['isolation_record_id']
        self.assertRegex(record_id, re.compile(RECORD_ID_PATTERN))
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'isolation_record_id': record_id,
            'isolation_label': 'Example Isolation One',
            'equipment_label': 'Example Pump One',
            'isolation_point_label': 'Point A',
            'method_label': 'Lockout',
            'status': 'applied',
            'is_applied': True,
            'is_verified': False,
            'is_released': False,
            'is_cancelled': False,
            'revision': 1,
            'created_by': 'admin@example.invalid',
            'created_at': _iso(T0),
            'updated_by': 'admin@example.invalid',
            'updated_at': _iso(T0),
            'status_changed_by': None,
            'status_changed_at': None,
            'labels_only': True,
            'isolation_verified': False,
            'safety_system_integration': False,
            'regulatory_compliance_claimed': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'isolation_record_id': record_id,
            'action': 'created',
            'actor': 'admin@example.invalid',
            'at': _iso(T0),
            'detail': {
                'isolation_label': 'Example Isolation One',
                'equipment_label': 'Example Pump One',
                'isolation_point_label': 'Point A',
                'method_label': 'Lockout',
                'status': 'applied',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)

        for kwargs in (
            {'isolation': ''}, {'isolation': 'bad\x00isolation'},
            {'isolation': 'x' * (MAX_LABEL_CHARS + 1)},
            {'equipment': ''}, {'equipment': 'bad\nequipment'},
            {'equipment': 'y' * (MAX_LABEL_CHARS + 1)},
            {'point': ''}, {'point': 'bad\x7fpoint'},
            {'method': ''}, {'method': 'bad\nmethod'},
            {'method': 'm' * (MAX_LABEL_CHARS + 1)},
        ):
            with self.assertRaises(EnergyIsolationValidationError):
                self._create(**kwargs)
        for kwargs in (
            {'isolation': 'token=' + SECRET_MARKER},
            {'equipment': 'password=' + SECRET_MARKER},
            {'point': 'secret=' + SECRET_MARKER},
            {'method': 'api_key=' + SECRET_MARKER},
        ):
            with self.assertRaises(ei.EnergyIsolationSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'energy_isolation_secret_error'))
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        for kwargs in (
            {'isolation': 'contact synthetic@example.invalid'},
            {'equipment': 'call +61 400 123 456'},
            {'point': 'phone 0400 123 456'},
            {'method': '123456789'},
        ):
            with self.assertRaises(ei.EnergyIsolationPIIError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'energy_isolation_pii_error'))
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(EnergyIsolationValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor',
                          'a' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(EnergyIsolationValidationError):
                self._create(actor=bad_actor)
        with self.assertRaises(EnergyIsolationValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Secret-like actor is redacted, never echoed.
        redacted = self._create(
            tenant='ten_redacted', actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['created_by'], redacted['updated_by']),
                         (REDACTED, REDACTED))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_redacted')))

    def test_lifecycle_transitions_metadata_history_errors_and_atomicity(self):
        rec = self._create()
        rid = rec['isolation_record_id']
        same = self.store.set_status('ten_a', rid, 'applied')
        self.assertEqual(same, rec)
        verified = self.store.verify_isolation(
            'ten_a', rid, actor='verifier@example.invalid',
            reason='Synthetic verified isolation', at=T0 + 10)
        self.assertEqual(
            (verified['status'], verified['is_applied'],
             verified['is_verified'], verified['is_released'],
             verified['is_cancelled'], verified['revision'],
             verified['status_changed_by'], verified['status_changed_at'],
             verified['updated_by'], verified['updated_at'],
             verified['created_by'], verified['created_at'],
             verified['isolation_verified']),
            ('verified', False, True, False, False, 2,
             'verifier@example.invalid', _iso(T0 + 10),
             'verifier@example.invalid', _iso(T0 + 10),
             'admin@example.invalid', _iso(T0), False))
        verify_same = self.store.verify_isolation(
            'ten_a', rid, actor='other@example.invalid', at=T0 + 20)
        self.assertEqual(
            (verify_same['revision'], verify_same['updated_by'],
             verify_same['status_changed_at']),
            (2, 'verifier@example.invalid', _iso(T0 + 10)))
        released = self.store.release_isolation(
            'ten_a', rid, actor='releaser@example.invalid',
            reason='Synthetic released isolation', at=T0 + 30)
        self.assertEqual(
            (released['status'], released['is_released'],
             released['is_verified'], released['revision'],
             released['status_changed_by'], released['status_changed_at']),
            ('released', True, False, 3, 'releaser@example.invalid',
             _iso(T0 + 30)))
        release_same = self.store.release_isolation('ten_a', rid)
        self.assertEqual(release_same, released)
        for target, message in (
            ('applied', 'Released energy isolation record cannot change status'),
            ('verified', 'Released energy isolation record cannot change status'),
            ('cancelled', 'Released energy isolation record cannot change status'),
        ):
            with self.assertRaises(EnergyIsolationStateError) as ctx:
                self.store.set_status('ten_a', rid, target)
            self.assertEqual((ctx.exception.status, str(ctx.exception)),
                             (409, message))
        history = self.store.list_history('ten_a', rid)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed', 'status_changed'])
        self.assertEqual(history[1]['detail'], {
            'previous_status': 'applied', 'status': 'verified',
            'reason': 'Synthetic verified isolation', 'revision': 2})
        self.assertEqual(history[2]['detail'], {
            'previous_status': 'verified', 'status': 'released',
            'reason': 'Synthetic released isolation', 'revision': 3})

        # Direct applied->released and applied->cancelled legal; terminal.
        direct = self._create(tenant='ten_direct', isolation='Direct Release')
        direct_rel = self.store.release_isolation(
            'ten_direct', direct['isolation_record_id'])
        self.assertEqual((direct_rel['status'], direct_rel['revision']),
                         ('released', 2))
        cancelled_rec = self._create(
            tenant='ten_cancel', isolation='Cancelled Isolation')
        cancelled = self.store.cancel_isolation(
            'ten_cancel', cancelled_rec['isolation_record_id'],
            actor='canceller@example.invalid',
            reason='Synthetic cancelled isolation', at=T0 + 5)
        self.assertEqual(
            (cancelled['status'], cancelled['is_cancelled'],
             cancelled['is_released'], cancelled['revision']),
            ('cancelled', True, False, 2))
        with self.assertRaises(EnergyIsolationStateError) as ctx:
            self.store.verify_isolation(
                'ten_cancel', cancelled_rec['isolation_record_id'])
        self.assertEqual(str(ctx.exception),
                         'Cancelled energy isolation record cannot change status')
        # Verified->cancelled and verified->released legal.
        ver_cancel = self._create(tenant='ten_vc', isolation='Verified Cancel')
        self.store.verify_isolation('ten_vc', ver_cancel['isolation_record_id'])
        vc = self.store.cancel_isolation(
            'ten_vc', ver_cancel['isolation_record_id'])
        self.assertEqual((vc['status'], vc['revision']), ('cancelled', 3))
        # Verified->applied is not a legal transition.
        ver_bad = self._create(tenant='ten_bad', isolation='Verified Bad')
        self.store.verify_isolation('ten_bad', ver_bad['isolation_record_id'])
        with self.assertRaises(ei.EnergyIsolationTransitionError) as ctx:
            self.store.set_status(
                'ten_bad', ver_bad['isolation_record_id'], 'applied')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'energy_isolation_transition_error'))
        self.assertEqual(str(ctx.exception),
                         'Energy isolation status transition is not allowed')
        self.assertEqual(self.store.get_record(
            'ten_bad', ver_bad['isolation_record_id'])['revision'], 2)

        # Invalid status/actor/reason/extra/missing/foreign atomic errors.
        for bad_status in ('bad', '', None, 'closed'):
            with self.assertRaises(EnergyIsolationValidationError):
                self.store.set_status('ten_a', rid, bad_status)
        for bad_actor in ('', 'bad\x00actor',
                          'x' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(EnergyIsolationValidationError):
                self.store.set_status(
                    'ten_bad', ver_bad['isolation_record_id'], 'released',
                    actor=bad_actor)
        for bad_reason in ('token=' + SECRET_MARKER,
                           'contact synthetic@example.invalid',
                           'call 0400 123 456 reason',
                           'r' * (MAX_REASON_CHARS + 1),
                           'bad\x00reason'):
            with self.assertRaises(EnergyIsolationValidationError):
                self.store.set_status(
                    'ten_bad', ver_bad['isolation_record_id'], 'released',
                    reason=bad_reason)
        with self.assertRaises(EnergyIsolationValidationError):
            self.store.set_status(
                'ten_bad', ver_bad['isolation_record_id'], 'released',
                extra_field='x')
        with self.assertRaises(EnergyIsolationNotFoundError) as ctx:
            self.store.set_status('ten_b', rid, 'verified')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (404, 'energy_isolation_not_found'))
        self.assertEqual(str(ctx.exception),
                         'Energy isolation record not found')
        with self.assertRaises(EnergyIsolationNotFoundError):
            self.store.verify_isolation('ten_a', 'eir_' + '0' * 24)
        self.assertEqual(self.store.get_record(
            'ten_bad', ver_bad['isolation_record_id'])['status'], 'verified')
        self.assertEqual(len(self.store.list_history(
            'ten_bad', ver_bad['isolation_record_id'])), 2)
        # Actor secret-like stored redacted in status metadata/event.
        redacted = self.store.release_isolation(
            'ten_bad', ver_bad['isolation_record_id'],
            actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['status_changed_by'], redacted['updated_by']),
                         (REDACTED, REDACTED))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_bad', ver_bad['isolation_record_id'])))

    def test_rollups_equipment_status_method_filters_and_empty(self):
        r1 = self._create(
            tenant='ten_roll', isolation='Isolation One',
            equipment='Example Pump 1', point='Point A', method='Lockout',
            at=T0 + 1)
        r2 = self._create(
            tenant='ten_roll', isolation='Isolation Two',
            equipment='Example Pump 1', point='Point B', method='Lockout',
            at=T0 + 2)
        r3 = self._create(
            tenant='ten_roll', isolation='Isolation Three',
            equipment='Example Pump 2', point='Point A', method='Tagout',
            at=T0 + 3)
        r4 = self._create(
            tenant='ten_roll', isolation='Isolation Four',
            equipment='Example Pump 1', point='Point C', method='Tagout',
            at=T0 + 4)
        self.store.verify_isolation('ten_roll', r2['isolation_record_id'])
        self.store.release_isolation('ten_roll', r3['isolation_record_id'])
        self.store.cancel_isolation('ten_roll', r4['isolation_record_id'])
        equipment = self.store.equipment_rollup('ten_roll')
        self.assertEqual(
            (equipment['tenant_id'], equipment['group_by'],
             equipment['group_count'], equipment['total_records'],
             equipment['applied_count'], equipment['verified_count'],
             equipment['released_count'], equipment['cancelled_count']),
            ('ten_roll', 'equipment', 2, 4, 1, 1, 1, 1))
        self.assertEqual([row['group_key'] for row in equipment['groups']],
                         ['example pump 1', 'example pump 2'])
        self.assertEqual(equipment['groups'][0], {
            'group_key': 'example pump 1',
            'label': 'Example Pump 1',
            'record_count': 3,
            'applied_count': 1,
            'verified_count': 1,
            'released_count': 0,
            'cancelled_count': 1,
        })
        self.assertEqual(equipment['groups'][1], {
            'group_key': 'example pump 2',
            'label': 'Example Pump 2',
            'record_count': 1,
            'applied_count': 0,
            'verified_count': 0,
            'released_count': 1,
            'cancelled_count': 0,
        })
        statuses = self.store.status_rollup('ten_roll')
        self.assertEqual(
            [(row['group_key'], row['label'], row['record_count'],
              row['applied_count'], row['verified_count'],
              row['released_count'], row['cancelled_count'])
             for row in statuses['groups']],
            [('applied', 'applied', 1, 1, 0, 0, 0),
             ('cancelled', 'cancelled', 1, 0, 0, 0, 1),
             ('released', 'released', 1, 0, 0, 1, 0),
             ('verified', 'verified', 1, 0, 1, 0, 0)])
        methods = self.store.method_rollup('ten_roll')
        self.assertEqual(
            [(row['group_key'], row['label'], row['record_count'],
              row['applied_count'], row['verified_count'],
              row['released_count'], row['cancelled_count'])
             for row in methods['groups']],
            [('lockout', 'Lockout', 2, 1, 1, 0, 0),
             ('tagout', 'Tagout', 2, 0, 0, 1, 1)])
        verified_only = self.store.equipment_rollup(
            'ten_roll', status='verified')
        self.assertEqual(
            (verified_only['total_records'], verified_only['verified_count'],
             verified_only['groups'][0]['group_key']),
            (1, 1, 'example pump 1'))
        filtered = self.store.method_rollup(
            'ten_roll', equipment_label='example pump 1')
        self.assertEqual(
            (filtered['total_records'], filtered['applied_count'],
             filtered['verified_count'], filtered['cancelled_count'],
             len(filtered['groups'])),
            (3, 1, 1, 1, 2))
        released_only = self.store.status_rollup(
            'ten_roll', status='released')
        self.assertEqual(
            (released_only['total_records'], released_only['released_count'],
             released_only['groups'][0]['group_key']),
            (1, 1, 'released'))
        empty = self.store.status_rollup('ten_empty')
        self.assertEqual(
            (empty['groups'], empty['group_count'], empty['total_records'],
             empty['applied_count'], empty['verified_count'],
             empty['released_count'], empty['cancelled_count']),
            ([], 0, 0, 0, 0, 0, 0))
        for op in (
            lambda: self.store.rollup_records('ten_roll', group_by='bad'),
            lambda: self.store.rollup_records('ten_roll', status='bad'),
            lambda: self.store.rollup_records('ten_roll', equipment_label=''),
            lambda: self.store.list_records('ten_roll', status='bad'),
            lambda: self.store.list_records('ten_roll', status='verified',
                                            limit=0),
        ):
            with self.assertRaises(EnergyIsolationValidationError):
                op()
        # Rollups never mutate or add events: 4 created + 3 transitions = 7.
        self.assertEqual(len(self.store.list_history('ten_roll')), 7)

    def test_list_filters_pagination_tenant_isolation_and_history(self):
        a = self._create(tenant='ten_list', isolation='Alpha Isolation',
                         equipment='Example Pump A', point='Point A',
                         method='Lockout', at=T0 + 1)
        b = self._create(tenant='ten_list', isolation='Beta Isolation',
                         equipment='Example Pump B', point='Point B',
                         method='Tagout', at=T0 + 2)
        c = self._create(tenant='ten_list', isolation='Gamma Isolation',
                         equipment='Example Pump A', point='Point C',
                         method='Lockout', at=T0 + 3)
        self.store.verify_isolation('ten_list', b['isolation_record_id'])
        listed = self.store.list_records('ten_list')
        self.assertEqual(
            [row['isolation_record_id'] for row in listed['items']],
            [a['isolation_record_id'], b['isolation_record_id'],
             c['isolation_record_id']])
        self.assertEqual(listed['count'], 3)
        self.assertEqual(set(listed['items'][0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_records('ten_list', status='verified')['items'][0]
            ['isolation_record_id'], b['isolation_record_id'])
        self.assertEqual(
            self.store.list_records('ten_list', equipment_label='EXAMPLE PUMP A')
            ['count'], 2)
        self.assertEqual(
            self.store.list_records('ten_list', isolation_point_label=' point b')
            ['count'], 1)
        self.assertEqual(
            self.store.list_records('ten_list', method_label='lockout')['count'],
            2)
        self.assertEqual(
            self.store.list_records('ten_list', isolation_label='alpha isolation')
            ['count'], 1)
        paged = self.store.list_records('ten_list', limit=1, offset=1)
        self.assertEqual(paged['items'][0]['isolation_record_id'],
                         b['isolation_record_id'])
        self.assertEqual(paged['count'], 1)
        self.assertEqual(self.store.list_isolations('ten_list')['count'], 3)
        self.assertEqual(self.store.list_records('ten_other'), {
            'items': [], 'count': 0})

        # Tenant isolation for reads/mutations/history/rollups.
        self.assertIsNone(self.store.get_record(
            'ten_other', a['isolation_record_id']))
        self.assertEqual(self.store.list_history('ten_other'), [])
        self.assertEqual(self.store.list_history(
            'ten_other', a['isolation_record_id']), [])
        self.assertEqual(self.store.equipment_rollup('ten_other')[
            'total_records'], 0)
        for op in (
            lambda: self.store.verify_isolation(
                'ten_other', a['isolation_record_id']),
            lambda: self.store.set_status(
                'ten_other', a['isolation_record_id'], 'released'),
        ):
            with self.assertRaises(EnergyIsolationNotFoundError):
                op()
        same = self._create(
            tenant='ten_other', isolation='Alpha Isolation',
            equipment='Example Pump A', point='Point A', method='Lockout')
        self.assertEqual(same['tenant_id'], 'ten_other')
        self.assertNotEqual(same['isolation_record_id'],
                            a['isolation_record_id'])
        self.assertEqual(self.store.get_record(
            'ten_list', a['isolation_record_id'])['revision'], 1)

        # History aliases, filters, pagination and validation.
        history = self.store.list_history('ten_list')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'created', 'created', 'status_changed'])
        self.assertEqual(self.store.list_events(
            'ten_list', b['isolation_record_id'])[-1]['action'],
            'status_changed')
        self.assertEqual(self.store.list_audit(
            'ten_list', action='created')[0]['isolation_record_id'],
            a['isolation_record_id'])
        self.assertEqual(self.store.isolation_history(
            'ten_list', b['isolation_record_id'], limit=1, offset=1)[0]['action'],
            'status_changed')
        self.assertEqual(self.store.energy_isolation_history(
            'ten_list', b['isolation_record_id'])[0]['action'], 'created')
        for op in (
            lambda: self.store.list_history('ten_list', action='bad'),
            lambda: self.store.list_history('ten_list', 'bad-id'),
            lambda: self.store.list_history('ten_list', limit=0),
            lambda: self.store.list_history('ten_list', offset=-1),
            lambda: self.store.get_record('ten_list', 'bad-id'),
            lambda: self.store.get_record('ten_list', 'eir_' + '0' * 24 + 'x'),
        ):
            with self.assertRaises(EnergyIsolationValidationError):
                op()

        # Explicit duplicate id conflict same tenant; same id other tenant OK.
        explicit = self._create(
            tenant='ten_exp', record_id='eir_' + 'a' * 24)
        self.assertEqual(explicit['isolation_record_id'], 'eir_' + 'a' * 24)
        with self.assertRaises(EnergyIsolationConflictError) as ctx:
            self._create(tenant='ten_exp', record_id='eir_' + 'a' * 24)
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'energy_isolation_conflict'))
        self.assertEqual(str(ctx.exception),
                         'Energy isolation record already exists')

    def test_clock_persistence_triggers_ids_and_pure_import_hygiene(self):
        explicit_other = self._create(
            tenant='ten_exp_b', record_id='eir_' + 'a' * 24)
        self.assertEqual(explicit_other['isolation_record_id'],
                         'eir_' + 'a' * 24)

        # Clock formats: aware datetime, ISO string and epoch.
        for index, clock_value in enumerate((
                datetime.fromtimestamp(T0, UTC), _iso(T0), T0)):
            store = PilotEnergyIsolationRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_record(
                f'ten_clock_{index}', isolation_label='Clock Isolation',
                equipment_label='Clock Pump', isolation_point_label='Point A',
                method_label='Lockout', actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotEnergyIsolationRegistry(':memory:', now=bad_now)
            with self.assertRaises(EnergyIsolationValidationError):
                store.create_record(
                    'ten_badclock', isolation_label='Bad Clock',
                    equipment_label='Pump', isolation_point_label='Point A',
                    method_label='Lockout', actor='synthetic@example.invalid')
        bad_at_store = PilotEnergyIsolationRegistry(':memory:', now=lambda: T0)
        for bad_at in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(EnergyIsolationValidationError):
                bad_at_store.create_record(
                    'ten_badat', isolation_label='Bad At',
                    equipment_label='Pump', isolation_point_label='Point A',
                    method_label='Lockout', actor='synthetic@example.invalid',
                    at=bad_at)

        # Persistence/reopen, private permissions, schema privacy, triggers.
        raw_path = self.root / 'durable' / 'energy.sqlite3'
        durable = PilotEnergyIsolationRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = durable.create_record(
            'ten_dur', isolation_label='Durable Isolation',
            equipment_label='Durable Pump', isolation_point_label='Point A',
            method_label='Lockout', actor='synthetic@example.invalid')
        durable.verify_isolation(
            'ten_dur', created['isolation_record_id'],
            actor='verifier@example.invalid', at=T0 + 10)
        durable.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({ENERGY_ISOLATION_RECORDS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({ENERGY_ISOLATION_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'isolation_record_id', 'isolation_label', 'isolation_key',
            'equipment_label', 'equipment_key', 'isolation_point_label',
            'isolation_point_key', 'method_label', 'method_key', 'status',
            'revision', 'created_by', 'created_at', 'updated_by',
            'updated_at', 'status_changed_by', 'status_changed_at'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'person', 'name',
                         'customer', 'price', 'cost', 'currency', 'secret',
                         'token', 'password', 'device', 'lock_id', 'authority',
                         'url'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {ENERGY_ISOLATION_RECORDS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {ENERGY_ISOLATION_RECORDS_TABLE}'
                    ' SET isolation_label=? WHERE isolation_record_id=?',
                    ('Tampered', created['isolation_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {ENERGY_ISOLATION_RECORDS_TABLE} SET status=?,'
                    ' revision=revision+1, status_changed_by=?,'
                    ' status_changed_at=? WHERE isolation_record_id=?',
                    ('verified', 'x', _iso(T0), created['isolation_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {ENERGY_ISOLATION_RECORDS_TABLE} SET status=?,'
                    ' revision=revision+1, status_changed_by=NULL,'
                    ' status_changed_at=NULL WHERE isolation_record_id=?',
                    ('released', created['isolation_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {ENERGY_ISOLATION_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {ENERGY_ISOLATION_EVENTS_TABLE} SET actor=?',
                    ('x',))
        reopened = PilotEnergyIsolationRegistry(raw_path, now=lambda: T0)
        try:
            got = reopened.get_record('ten_dur',
                                      created['isolation_record_id'])
            self.assertEqual(
                (got['status'], got['revision'],
                 got['status_changed_by'], got['status_changed_at']),
                ('verified', 2, 'verifier@example.invalid', _iso(T0 + 10)))
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_dur')],
                ['created', 'status_changed'])
        finally:
            reopened.close()

        # Bad id generator and exhaustion fail closed with fixed errors.
        bad_gen = PilotEnergyIsolationRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(EnergyIsolationValidationError):
            bad_gen.create_record(
                'ten_gen', isolation_label='Bad Gen',
                equipment_label='Pump', isolation_point_label='Point A',
                method_label='Lockout', actor='synthetic@example.invalid')
        exhausted = PilotEnergyIsolationRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'eir_' + 'f' * 24)
        exhausted.create_record(
            'ten_ex', isolation_label='Exhausted One',
            equipment_label='Pump', isolation_point_label='Point A',
            method_label='Lockout', actor='synthetic@example.invalid')
        with self.assertRaises(EnergyIsolationStorageError):
            exhausted.create_record(
                'ten_ex', isolation_label='Exhausted Two',
                equipment_label='Pump', isolation_point_label='Point A',
                method_label='Lockout', actor='synthetic@example.invalid')

        # Pure-stdlib/SQLite imports only; no external hooks or real claims.
        source = Path(ei.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0]
                               for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(imports <= {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'}, imports)
        for forbidden in ('socket', 'urllib', 'http', 'smtplib', 'requests',
                          'email', 'subprocess'):
            self.assertNotIn(forbidden, imports)
        self.assertIn('never talks to a lockout/tagout device', source)
        self.assertIn('isolation_verified=False', source)


if __name__ == '__main__':
    unittest.main()

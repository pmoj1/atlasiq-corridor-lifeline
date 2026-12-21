"""Synthetic tests for tenant-scoped pilot asset inspection registry (A367).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant/asset/customer data, secrets, network, email, provider or
deployment calls. Proves:
- creation validation of caller-labelled assets (asset label, allowlisted
  asset kind tank/vehicle/site, inspection type label, canonical UTC due date,
  positive integer caller-supplied interval days, secret-free actor/labels),
  generated `insp_<24hex>` ids, optional already-completed creation, partial
  completion-trio/future-date refusals, no invented assets/results and
  append-only SQLite protection triggers;
- full pending->completed terminal lifecycle with result pass/fail/conditional
  and inspector label, revision/actor/timestamp metadata, next-due calculation
  from caller-supplied interval days including leap-day/month rollover, fixed
  repeated/missing/foreign/invalid completion errors with no mutation/audit;
- injected-clock/explcit-`at` overdue boundary (due date exact today not
  overdue, next UTCDate overdue with days count), completed never overdue,
  clock advance and override, deterministic due-date ordering and read-only
  queries/lists/history;
- strict tenant A/B isolation including same generated id via constant
  generator and generator exhaustion, persistence over reopen, `:memory:`/
  context-manager/closed-store errors, explicit aware datetime/ISO/epoch
  normalization with raising clock, invalid/raising clocks/generators, private
  0600/0700 permissions, filters/pagination/validation, exact public fields
  with no contact/coordinate/customer/price/vehicle fields, and pure
  stdlib/SQLite AST import guard with no maintenance-jobs/vehicle-registry/
  network/email hooks.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_inspections as inspection_mod
from corridor_lifeline.pilot_inspections import (
    ASSET_KINDS,
    DEFAULT_LIST_LIMIT,
    EVENT_ACTIONS,
    EVENTS_TABLE,
    INSPECTION_ID_PATTERN,
    INSPECTION_ID_PREFIX,
    INSPECTION_RESULTS,
    INSPECTION_STATUSES,
    INSPECTIONS_TABLE,
    MAX_ACTOR_CHARS,
    MAX_INSPECTION_ID_LENGTH,
    MAX_INTERVAL_DAYS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_TENANT_ID_LENGTH,
    InspectionNotFoundError,
    InspectionRegistry,
    InspectionRegistryError,
    InspectionStateError,
    InspectionStorageError,
    InspectionValidationError,
    PilotInspectionRegistry,
    PilotInspectionRegistryStore,
    calculate_next_due_date,
    compute_next_due_date,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
BASE_DATE = datetime.fromtimestamp(T0, UTC).date()
INSPECTION_FIELDS = {
    'tenant_id', 'inspection_id', 'asset_label', 'asset_kind',
    'inspection_type_label', 'due_date', 'interval_days', 'status',
    'is_completed', 'is_overdue', 'days_overdue', 'completed_date',
    'result', 'inspector_label', 'next_due_date', 'revision', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'completed_at', 'completed_by',
    'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'inspection_id', 'action', 'actor', 'at',
    'detail',
}
_MISSING = object()


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _conv(value):
    if type(value) in (int, float) and math.isfinite(value):
        return _dt(value)
    return value


class PilotInspectionRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotInspectionRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _create(self, tenant_id='ten_a', *, asset='Tank T-101', kind='tank',
                inspection_type='Annual pressure test',
                due_date=_MISSING, interval_days=365, completed_date=None,
                result=None, inspector=None,
                actor='planner@example.invalid', at=None, **extra):
        if due_date is _MISSING:
            due_date = BASE_DATE + timedelta(days=5)
        return self.store.create_inspection(
            tenant_id, asset_label=asset, asset_kind=kind,
            inspection_type_label=inspection_type, due_date=due_date,
            interval_days=interval_days, completed_date=completed_date,
            result=result, inspector_label=inspector, actor=actor,
            at=_conv(at), **extra)

    def _complete(self, tenant_id='ten_a', inspection_id='insp_1', *,
                  completed_date=None, result='pass',
                  inspector='Inspector One',
                  actor='completer@example.invalid', at=None, **extra):
        if completed_date is None:
            completed_date = BASE_DATE
        return self.store.complete_inspection(
            tenant_id, inspection_id, completed_date=completed_date,
            result=result, inspector_label=inspector, actor=actor,
            at=_conv(at), **extra)

    def test_create_validation_ids_kinds_history_pure_next_due_and_isolation(self):
        created = self._create(actor='planner@example.invalid')
        inspection_id = created['inspection_id']
        self.assertRegex(inspection_id, r'^insp_[0-9a-f]{24}$')
        self.assertEqual(len(inspection_id), 29)
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'inspection_id': inspection_id,
            'asset_label': 'Tank T-101',
            'asset_kind': 'tank',
            'inspection_type_label': 'Annual pressure test',
            'due_date': (BASE_DATE + timedelta(days=5)).isoformat(),
            'interval_days': 365,
            'status': 'pending',
            'is_completed': False,
            'is_overdue': False,
            'days_overdue': 0,
            'completed_date': None,
            'result': None,
            'inspector_label': None,
            'next_due_date': None,
            'revision': 1,
            'created_at': _iso(T0),
            'created_by': 'planner@example.invalid',
            'updated_at': _iso(T0),
            'updated_by': 'planner@example.invalid',
            'completed_at': None,
            'completed_by': None,
            'external_calls': 0,
        })
        self.assertEqual(set(created), INSPECTION_FIELDS)
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'inspection_id': inspection_id,
            'action': 'created',
            'actor': 'planner@example.invalid',
            'at': _iso(T0),
            'detail': {
                'asset_label': 'Tank T-101',
                'asset_kind': 'tank',
                'inspection_type_label': 'Annual pressure test',
                'due_date': (BASE_DATE + timedelta(days=5)).isoformat(),
                'interval_days': 365,
                'status': 'pending',
                'completed_date': None,
                'result': None,
                'inspector_label': None,
                'next_due_date': None,
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(self.store.get_inspection('ten_a', inspection_id),
                         created)
        self.assertIsNone(self.store.get_inspection(
            'ten_a', 'insp_' + '0' * 24))
        self.assertIsNone(self.store.get_inspection('ten_other',
                                                    inspection_id))
        self.assertEqual(self.store.list_inspections('ten_other'), [])
        self.assertEqual(self.store.list_history('ten_other'), [])

        # All allowlisted asset kinds and multiple inspections per same asset/
        # type are allowed; date objects are canonicalized; actor defaults.
        self.clock[0] = T0 + 10
        vehicle = self._create(
            kind='vehicle', asset='Truck 7', inspection_type='Brake check',
            due_date=BASE_DATE + timedelta(days=10), interval_days=1,
            actor=None)
        site = self._create(
            kind='site', asset='Site North', inspection_type='Spill drill',
            due_date=BASE_DATE + timedelta(days=20), interval_days=MAX_INTERVAL_DAYS,
            actor='site-planner')
        second_tank = self._create(
            kind='tank', asset='Tank T-101',
            inspection_type='Annual pressure test',
            due_date=BASE_DATE + timedelta(days=15), interval_days=180,
            actor='planner-2')
        self.assertEqual(vehicle['asset_kind'], 'vehicle')
        self.assertEqual(vehicle['created_by'], 'system')
        self.assertEqual(vehicle['created_at'], _iso(T0 + 10))
        self.assertEqual(vehicle['interval_days'], 1)
        self.assertEqual(site['asset_kind'], 'site')
        self.assertEqual(site['interval_days'], MAX_INTERVAL_DAYS)
        self.assertEqual(second_tank['asset_label'], 'Tank T-101')
        self.assertNotEqual(second_tank['inspection_id'], inspection_id)
        self.assertEqual(len(self.store.list_inspections('ten_a')), 4)

        # Direct already-completed creation requires all three fields together.
        completed_direct = self._create(
            asset='Tank Done', kind='tank', inspection_type='Leak check',
            due_date=BASE_DATE - timedelta(days=1), interval_days=30,
            completed_date=BASE_DATE - timedelta(days=2), result='pass',
            inspector='Inspector Direct', actor='creator', at=T0 + 20)
        self.assertEqual(completed_direct['status'], 'completed')
        self.assertIs(completed_direct['is_completed'], True)
        self.assertIs(completed_direct['is_overdue'], False)
        self.assertEqual(completed_direct['days_overdue'], 0)
        self.assertEqual(completed_direct['completed_date'],
                         (BASE_DATE - timedelta(days=2)).isoformat())
        self.assertEqual(completed_direct['result'], 'pass')
        self.assertEqual(completed_direct['inspector_label'],
                         'Inspector Direct')
        self.assertEqual(completed_direct['next_due_date'],
                         (BASE_DATE + timedelta(days=28)).isoformat())
        self.assertEqual(completed_direct['revision'], 1)
        self.assertEqual(completed_direct['created_at'], _iso(T0 + 20))
        self.assertEqual(completed_direct['completed_at'], _iso(T0 + 20))
        self.assertEqual(completed_direct['completed_by'], 'creator')
        self.assertEqual(completed_direct['updated_by'], 'creator')
        self.assertEqual(
            self.store.list_history('ten_a', completed_direct['inspection_id'])[0]
            ['detail'],
            {
                'asset_label': 'Tank Done',
                'asset_kind': 'tank',
                'inspection_type_label': 'Leak check',
                'due_date': (BASE_DATE - timedelta(days=1)).isoformat(),
                'interval_days': 30,
                'status': 'completed',
                'completed_date': (BASE_DATE - timedelta(days=2)).isoformat(),
                'result': 'pass',
                'inspector_label': 'Inspector Direct',
                'next_due_date': (BASE_DATE + timedelta(days=28)).isoformat(),
                'revision': 1,
            })
        # Completed on current UTC date is allowed; future completion is not.
        today_completed = self._create(
            asset='Truck Today', kind='vehicle', inspection_type='Service',
            due_date=BASE_DATE, interval_days=10,
            completed_date=BASE_DATE, result='conditional',
            inspector='Inspector Today', at=T0 + 30)
        self.assertEqual(today_completed['next_due_date'],
                         (BASE_DATE + timedelta(days=10)).isoformat())
        for partial in (
                {'completed_date': BASE_DATE},
                {'result': 'pass'},
                {'inspector': 'Inspector Only'},
                {'completed_date': BASE_DATE, 'result': 'pass'},
                {'completed_date': BASE_DATE, 'inspector': 'Inspector'}):
            with self.assertRaises(InspectionValidationError) as caught:
                self._create('ten_bad', **partial)
            self.assertEqual(
                str(caught.exception),
                'completed_date, result and inspector_label must be supplied '
                'together')
        with self.assertRaises(InspectionValidationError) as caught:
            self._create(
                'ten_bad', completed_date=BASE_DATE + timedelta(days=1),
                result='pass', inspector='Inspector')
        self.assertEqual(str(caught.exception),
                         'completed_date cannot be after the current UTC date')
        self.assertEqual(self.store.list_inspections('ten_bad'), [])
        self.assertEqual(self.store.list_history('ten_bad'), [])

        # Pure next-due calculation from caller-supplied interval days.
        self.assertEqual(compute_next_due_date('2028-02-28', 1), '2028-02-29')
        self.assertEqual(compute_next_due_date('2027-01-31', 30), '2027-03-02')
        self.assertEqual(compute_next_due_date(date(2026, 12, 31), 1),
                         '2027-01-01')
        self.assertEqual(compute_next_due_date('2027-01-01', 3650),
                         '2036-12-29')
        self.assertIs(calculate_next_due_date, compute_next_due_date)
        for bad_date in ('', '2026-1-1', '2026-02-30', 'bad-date',
                         datetime(2026, 1, 1), None, 12):
            with self.assertRaises(InspectionValidationError):
                compute_next_due_date(bad_date, 10)
        for bad_interval in (0, -1, True, False, 1.5, '7', None, 3651,
                             10**500):
            with self.assertRaises(InspectionValidationError) as caught:
                compute_next_due_date('2026-01-01', bad_interval)
            self.assertEqual(
                str(caught.exception),
                'interval_days must be an integer from 1 to 3650')

        # Validation/secret-like rejection: fixed errors, no writes/echo/raw leak.
        secret_marker = 'SYNTHETIC-A367-INSPECTION-SECRET-MARKER-7b2e'
        bad_kwargs = [
            {'asset': None}, {'asset': ''}, {'asset': '   '},
            {'asset': 'x' * (MAX_LABEL_CHARS + 1)},
            {'asset': 'bad\nlabel'}, {'asset': 'bad\x7flabel'},
            {'asset': 12}, {'asset': True},
            {'asset': f'password={secret_marker}'},
            {'asset': f'token={secret_marker}'},
            {'kind': None}, {'kind': ''}, {'kind': 'Tank'}, {'kind': 'pipeline'},
            {'kind': 12}, {'kind': True},
            {'inspection_type': None}, {'inspection_type': ''},
            {'inspection_type': '   '},
            {'inspection_type': 'x' * (MAX_LABEL_CHARS + 1)},
            {'inspection_type': 'bad\nlabel'}, {'inspection_type': 12},
            {'inspection_type': f'password={secret_marker}'},
            {'inspection_type': f'Bearer {secret_marker}'},
            {'due_date': None}, {'due_date': ''}, {'due_date': '2027-1-1'},
            {'due_date': '2027-02-30'}, {'due_date': 'bad-date'},
            {'due_date': datetime(2027, 1, 1)}, {'due_date': True},
            {'due_date': 12},
            {'interval_days': None}, {'interval_days': 0},
            {'interval_days': -1}, {'interval_days': True},
            {'interval_days': False}, {'interval_days': 1.5},
            {'interval_days': '7'}, {'interval_days': MAX_INTERVAL_DAYS + 1},
            {'interval_days': 10**500},
            {'completed_date': None, 'result': 'pass',
             'inspector': 'Inspector'},
            {'completed_date': 'bad-date', 'result': 'pass',
             'inspector': 'Inspector'},
            {'completed_date': datetime(2027, 1, 1), 'result': 'pass',
             'inspector': 'Inspector'},
            {'completed_date': BASE_DATE, 'result': None,
             'inspector': 'Inspector'},
            {'completed_date': BASE_DATE, 'result': 'ok',
             'inspector': 'Inspector'},
            {'completed_date': BASE_DATE, 'result': 'PASS',
             'inspector': 'Inspector'},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': None},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': ''},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': '   '},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'x' * (MAX_LABEL_CHARS + 1)},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'bad\ninspector'},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 12},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': f'password={secret_marker}'},
            {'actor': ''}, {'actor': '   '}, {'actor': 'x' * 255},
            {'actor': 'bad\nactor'}, {'actor': 'bad\x7factor'},
            {'actor': 12}, {'actor': f'token={secret_marker}'},
            {'actor': f'password={secret_marker}'},
            {'actor': f'Bearer {secret_marker}'},
            {'actor': f'api_key={secret_marker}'},
            {'actor': f'atlasiq_pilot_session={secret_marker}'},
            {'at': datetime(2026, 1, 1)},
            {'at': '2026-01-01T00:00:00'}, {'at': 'bad-time'},
            {'at': True}, {'at': float('nan')}, {'at': float('inf')},
            {'at': object()},
        ]
        for bad in bad_kwargs:
            with self.subTest(bad=str(bad)[:90]):
                kwargs = {
                    'asset': 'Asset Bad', 'kind': 'tank',
                    'inspection_type': 'Type Bad',
                    'due_date': BASE_DATE, 'interval_days': 30,
                    'actor': 'planner@example.invalid', 'at': T0,
                }
                kwargs.update(bad)
                with self.assertRaises(InspectionValidationError) as caught:
                    self._create('ten_bad', **kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, ' ten', 'ten ', 'bad id', 'bad\nid',
                           'bad\tid', 'x' * 201, 12,
                           f'token={secret_marker}'):
            with self.assertRaises(InspectionValidationError) as caught:
                self._create(bad_tenant)
            self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(InspectionValidationError) as caught:
            self._create('ten_bad', **{f'password_{secret_marker}': 1})
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn(secret_marker, str(caught.exception))
        for bad_id in ('', 'insp_bad', 'insp_' + 'g' * 24,
                       'insp_' + 'a' * 23, ' ' + inspection_id,
                       inspection_id + ' ', 12, None):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.get_inspection('ten_a', bad_id)
            self.assertEqual(str(caught.exception),
                             'inspection_id is invalid')
        with self.assertRaises(InspectionValidationError):
            self.store.get_inspection('', inspection_id)
        with self.assertRaises(InspectionValidationError):
            self.store.list_history('ten_a', inspection_id='bad id')
        self.assertEqual(self.store.list_inspections('ten_bad'), [])
        self.assertEqual(self.store.list_history('ten_bad'), [])
        self.assertIsNone(self.store.get_inspection(
            'ten_bad', 'insp_' + '0' * 24))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # SQLite retention/immutability/append-only triggers.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {EVENTS_TABLE} WHERE event_id=1')
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {INSPECTIONS_TABLE} WHERE inspection_id=?',
                    (inspection_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET asset_label=? '
                    'WHERE inspection_id=?', ('Tampered Label', inspection_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET due_date=? '
                    'WHERE inspection_id=?', ('2099-01-01', inspection_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET status=?, revision=? '
                    'WHERE inspection_id=?',
                    ('completed', 2, inspection_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET status=?, revision=? '
                    'WHERE inspection_id=?',
                    ('pending', 2, completed_direct['inspection_id']))
            self.assertEqual(
                connection.execute(
                    f'SELECT actor FROM {EVENTS_TABLE} WHERE event_id=1'
                ).fetchone()[0], 'planner@example.invalid')
        finally:
            connection.close()
        self.assertEqual(self.store.get_inspection('ten_a', inspection_id),
                         created)

    def test_complete_lifecycle_overdue_clock_boundaries_and_next_due(self):
        overdue_old = self._create(
            asset='Tank Old', kind='tank', inspection_type='Pressure check',
            due_date=BASE_DATE - timedelta(days=5), interval_days=60,
            actor='planner')
        overdue = self._create(
            asset='Tank Overdue', kind='tank', inspection_type='Pressure check',
            due_date=BASE_DATE - timedelta(days=3), interval_days=30,
            actor='planner')
        due_today = self._create(
            asset='Truck Today', kind='vehicle', inspection_type='Brake check',
            due_date=BASE_DATE, interval_days=365, actor='planner')
        future = self._create(
            asset='Site Future', kind='site', inspection_type='Spill drill',
            due_date=BASE_DATE + timedelta(days=5), interval_days=90,
            actor='planner')
        pending_far = self._create(
            asset='Tank Far', kind='tank', inspection_type='Leak check',
            due_date=BASE_DATE + timedelta(days=20), interval_days=30,
            actor='planner')
        completed_direct = self._create(
            asset='Tank Done', kind='tank', inspection_type='Annual check',
            due_date=BASE_DATE - timedelta(days=10), interval_days=30,
            completed_date=BASE_DATE - timedelta(days=12), result='pass',
            inspector='Inspector Direct', actor='creator')

        # Clock defaults make only strictly past-due pending inspections overdue.
        overdue_ids = [overdue_old['inspection_id'], overdue['inspection_id']]
        self.assertEqual(
            [row['inspection_id'] for row in
             self.store.overdue_inspections('ten_a')],
            overdue_ids)
        for row in self.store.overdue_inspections('ten_a'):
            self.assertEqual(row['status'], 'pending')
            self.assertIs(row['is_overdue'], True)
            self.assertEqual(
                row['days_overdue'],
                5 if row['inspection_id'] == overdue_old['inspection_id'] else 3)
            self.assertEqual(row['completed_date'], None)
            self.assertEqual(row['next_due_date'], None)
        self.assertEqual(
            self.store.get_inspection(
                'ten_a', overdue['inspection_id'])['days_overdue'], 3)
        self.assertIs(self.store.get_inspection(
            'ten_a', due_today['inspection_id'])['is_overdue'], False)
        self.assertEqual(self.store.get_inspection(
            'ten_a', due_today['inspection_id'])['days_overdue'], 0)
        self.assertIs(self.store.get_inspection(
            'ten_a', future['inspection_id'])['is_overdue'], False)
        self.assertEqual(self.store.get_inspection(
            'ten_a', pending_far['inspection_id'])['is_overdue'], False)
        self.assertEqual(self.store.get_inspection(
            'ten_a', completed_direct['inspection_id'])['is_completed'], True)
        self.assertIs(self.store.get_inspection(
            'ten_a', completed_direct['inspection_id'])['is_overdue'], False)
        self.assertEqual(self.store.get_inspection(
            'ten_a', completed_direct['inspection_id'])['next_due_date'],
            (BASE_DATE + timedelta(days=18)).isoformat())

        # Explicit at and clock advance: exact due date is not overdue, next
        # UTC date is overdue with day count; completed never becomes overdue.
        at_base_plus_six = T0 + 6 * 86400
        at_rows = self.store.overdue_inspections(
            'ten_a', at=_conv(at_base_plus_six))
        self.assertEqual(
            [row['inspection_id'] for row in at_rows],
            [overdue_old['inspection_id'], overdue['inspection_id'],
             due_today['inspection_id'], future['inspection_id']])
        self.assertEqual(
            [row['days_overdue'] for row in at_rows],
            [11, 9, 6, 1])
        self.assertEqual(
            [row['inspection_id'] for row in
             self.store.overdue_inspections(
                 'ten_a', at=_conv(T0 + 5 * 86400))],
            [overdue_old['inspection_id'], overdue['inspection_id'],
             due_today['inspection_id']])
        self.clock[0] = T0 + 5 * 86400
        self.assertIs(self.store.get_inspection(
            'ten_a', future['inspection_id'])['is_overdue'], False)
        self.assertEqual(self.store.get_inspection(
            'ten_a', due_today['inspection_id'])['days_overdue'], 5)
        self.clock[0] = T0 + 6 * 86400
        self.assertIs(self.store.get_inspection(
            'ten_a', future['inspection_id'])['is_overdue'], True)
        self.assertEqual(self.store.get_inspection(
            'ten_a', future['inspection_id'])['days_overdue'], 1)
        self.assertNotIn(
            completed_direct['inspection_id'],
            [row['inspection_id'] for row in
             self.store.overdue_inspections('ten_a')])
        self.clock[0] = T0

        # Fixed errors on unknown/foreign/already-completed/invalid completion
        # leave all state and history untouched.
        state_future = self.store.get_inspection(
            'ten_a', future['inspection_id'])
        events_future = self.store.list_history('ten_a',
                                                future['inspection_id'])
        state_completed = self.store.get_inspection(
            'ten_a', completed_direct['inspection_id'])
        events_completed = self.store.list_history(
            'ten_a', completed_direct['inspection_id'])
        for tenant_id, target in (
                ('ten_a', 'insp_' + '0' * 24),
                ('ten_b', overdue['inspection_id']),
                ('ten_x', overdue['inspection_id'])):
            with self.assertRaises(InspectionNotFoundError) as caught:
                self._complete(tenant_id, target, completed_date=BASE_DATE,
                               result='pass', inspector='Inspector')
            self.assertEqual(str(caught.exception), 'Inspection not found')
        with self.assertRaises(InspectionStateError) as caught:
            self._complete('ten_a', completed_direct['inspection_id'],
                           completed_date=BASE_DATE, result='pass',
                           inspector='Inspector Again')
        self.assertEqual(str(caught.exception),
                         'Inspection is already completed')
        self.assertEqual(self.store.get_inspection(
            'ten_a', completed_direct['inspection_id']), state_completed)
        self.assertEqual(self.store.list_history(
            'ten_a', completed_direct['inspection_id']), events_completed)
        secret_marker = 'SYNTHETIC-A367-COMPLETE-SECRET-MARKER-3f9a'
        bad_completions = [
            {'completed_date': '', 'result': 'pass', 'inspector': 'I'},
            {'completed_date': 'bad-date', 'result': 'pass', 'inspector': 'I'},
            {'completed_date': datetime(2026, 1, 1), 'result': 'pass',
             'inspector': 'I'},
            {'completed_date': BASE_DATE, 'result': None, 'inspector': 'I'},
            {'completed_date': BASE_DATE, 'result': 'ok', 'inspector': 'I'},
            {'completed_date': BASE_DATE, 'result': 'PASS', 'inspector': 'I'},
            {'completed_date': BASE_DATE, 'result': 'pass', 'inspector': ''},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'x' * (MAX_LABEL_CHARS + 1)},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'bad\ninspector'},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': f'password={secret_marker}'},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'Inspector', 'actor': f'token={secret_marker}'},
            {'completed_date': BASE_DATE + timedelta(days=1),
             'result': 'pass', 'inspector': 'Inspector'},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'Inspector', 'at': datetime(2026, 1, 1)},
            {'completed_date': BASE_DATE, 'result': 'pass',
             'inspector': 'Inspector', 'at': 'bad-time'},
        ]
        for bad in bad_completions:
            kwargs = {
                'completed_date': BASE_DATE, 'result': 'pass',
                'inspector': 'Inspector', 'actor': 'completer', 'at': T0,
            }
            kwargs.update(bad)
            with self.subTest(bad=str(bad)[:80]):
                with self.assertRaises(InspectionValidationError) as caught:
                    self._complete('ten_a', future['inspection_id'], **kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(InspectionValidationError) as caught:
            self._complete(
                'ten_a', future['inspection_id'], actor='completer',
                **{'unexpected_field': 'x'})
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.store.get_inspection(
            'ten_a', future['inspection_id']), state_future)
        self.assertEqual(self.store.list_history(
            'ten_a', future['inspection_id']), events_future)

        # Complete overdue inspection: terminal, revision 2, late completion
        # date allowed, next due from interval days, exact completed audit row.
        completed = self._complete(
            'ten_a', overdue['inspection_id'],
            completed_date=BASE_DATE - timedelta(days=1), result='conditional',
            inspector='Inspector One', actor='completer', at=T0 + 100)
        self.assertEqual(completed['status'], 'completed')
        self.assertIs(completed['is_completed'], True)
        self.assertIs(completed['is_overdue'], False)
        self.assertEqual(completed['days_overdue'], 0)
        self.assertEqual(completed['completed_date'],
                         (BASE_DATE - timedelta(days=1)).isoformat())
        self.assertEqual(completed['result'], 'conditional')
        self.assertEqual(completed['inspector_label'], 'Inspector One')
        self.assertEqual(completed['next_due_date'],
                         (BASE_DATE + timedelta(days=29)).isoformat())
        self.assertEqual(completed['revision'], 2)
        self.assertEqual(completed['completed_at'], _iso(T0 + 100))
        self.assertEqual(completed['completed_by'], 'completer')
        self.assertEqual(completed['updated_at'], _iso(T0 + 100))
        self.assertEqual(completed['updated_by'], 'completer')
        self.assertEqual(completed['created_at'], _iso(T0))
        self.assertEqual(completed['created_by'], 'planner')
        history = self.store.list_history('ten_a', overdue['inspection_id'])
        self.assertEqual([row['action'] for row in history],
                         ['created', 'completed'])
        self.assertEqual(history[1], {
            'event_id': history[1]['event_id'],
            'tenant_id': 'ten_a',
            'inspection_id': overdue['inspection_id'],
            'action': 'completed',
            'actor': 'completer',
            'at': _iso(T0 + 100),
            'detail': {
                'completed_date': (BASE_DATE - timedelta(days=1)).isoformat(),
                'result': 'conditional',
                'inspector_label': 'Inspector One',
                'interval_days': 30,
                'next_due_date': (BASE_DATE + timedelta(days=29)).isoformat(),
                'status': 'completed',
                'revision': 2,
            },
        })
        self.assertNotIn(overdue['inspection_id'],
                         [row['inspection_id'] for row in
                          self.store.overdue_inspections('ten_a')])
        state_after = self.store.get_inspection('ten_a',
                                                overdue['inspection_id'])
        history_after = self.store.list_history('ten_a',
                                                overdue['inspection_id'])
        with self.assertRaises(InspectionStateError) as caught:
            self._complete('ten_a', overdue['inspection_id'],
                           completed_date=BASE_DATE, result='pass',
                           inspector='Another')
        self.assertEqual(str(caught.exception),
                         'Inspection is already completed')
        self.assertEqual(self.store.get_inspection(
            'ten_a', overdue['inspection_id']), state_after)
        self.assertEqual(self.store.list_history(
            'ten_a', overdue['inspection_id']), history_after)

        # Complete due-today inspection on its due date with default system
        # actor and fail result; it was not overdue before or after completion.
        completed_today = self._complete(
            'ten_a', due_today['inspection_id'], completed_date=BASE_DATE,
            result='fail', inspector='Inspector Two', actor=None, at=T0 + 200)
        self.assertEqual(completed_today['status'], 'completed')
        self.assertEqual(completed_today['result'], 'fail')
        self.assertEqual(completed_today['completed_by'], 'system')
        self.assertEqual(completed_today['next_due_date'],
                         (BASE_DATE + timedelta(days=365)).isoformat())
        self.assertEqual(completed_today['revision'], 2)
        self.assertIs(completed_today['is_overdue'], False)
        self.assertEqual(self.store.list_history(
            'ten_a', due_today['inspection_id'])[-1]['detail']['result'],
            'fail')
        self.assertNotIn(due_today['inspection_id'],
                         [row['inspection_id'] for row in
                          self.store.overdue_inspections('ten_a')])
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_tenant_isolation_clock_persistence_memory_privacy_and_pure_imports(self):
        # Tenant A/B same labels/type/due date independent; foreign operations
        # generic not-found and no cross-tenant history/state changes.
        route_a = self._create(
            'ten_a', asset='Shared Tank', kind='tank',
            inspection_type='Annual check', due_date=BASE_DATE,
            interval_days=365, actor='a-planner')
        route_b = self._create(
            'ten_b', asset='Shared Tank', kind='tank',
            inspection_type='Annual check', due_date=BASE_DATE,
            interval_days=30, actor='b-planner')
        self.assertEqual(route_a['tenant_id'], 'ten_a')
        self.assertEqual(route_b['tenant_id'], 'ten_b')
        self.assertNotEqual(route_a['inspection_id'],
                            route_b['inspection_id'])
        self.assertIsNone(self.store.get_inspection(
            'ten_c', route_a['inspection_id']))
        self.assertEqual(
            [row['inspection_id'] for row in
             self.store.list_inspections('ten_a')], [route_a['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in
             self.store.list_inspections('ten_b')], [route_b['inspection_id']])
        events_b = self.store.list_history('ten_b')
        with self.assertRaises(InspectionNotFoundError) as caught:
            self._complete(
                'ten_b', route_a['inspection_id'], completed_date=BASE_DATE,
                result='pass', inspector='Cross Tenant', at=T0)
        self.assertEqual(str(caught.exception), 'Inspection not found')
        self.assertEqual(self.store.get_inspection(
            'ten_a', route_a['inspection_id']), route_a)
        self.assertEqual(self.store.list_history('ten_b'), events_b)
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_history('ten_a')))
        # Same generated inspection id may exist independently per tenant;
        # second own-tenant allocation from a constant generator fails cleanly.
        id_store = PilotInspectionRegistry(
            self.root / 'same-id.sqlite3', now=lambda: T0,
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(id_store.close)
        same_a = id_store.create_inspection(
            'ten_a', asset_label='Asset A', asset_kind='tank',
            inspection_type_label='Check A', due_date=BASE_DATE,
            interval_days=10, actor='a', at=T0)
        same_b = id_store.create_inspection(
            'ten_b', asset_label='Asset B', asset_kind='vehicle',
            inspection_type_label='Check B', due_date=BASE_DATE,
            interval_days=20, actor='b', at=T0)
        self.assertEqual(same_a['inspection_id'], 'insp_' + 'a' * 24)
        self.assertEqual(same_a['inspection_id'], same_b['inspection_id'])
        self.assertEqual(id_store.get_inspection(
            'ten_a', same_a['inspection_id'])['asset_kind'], 'tank')
        self.assertEqual(id_store.get_inspection(
            'ten_b', same_b['inspection_id'])['asset_kind'], 'vehicle')
        before_events = len(id_store.list_history('ten_a'))
        with self.assertRaises(InspectionStorageError) as caught:
            id_store.create_inspection(
                'ten_a', asset_label='Asset C', asset_kind='site',
                inspection_type_label='Check C', due_date=BASE_DATE,
                interval_days=30, actor='c', at=T0)
        self.assertEqual(str(caught.exception),
                         'Could not allocate inspection id')
        self.assertEqual(len(id_store.list_inspections('ten_a')), 1)
        self.assertEqual(len(id_store.list_history('ten_a')), before_events)

        # Explicit aware datetime/ISO/epoch timestamps work with raising clock.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotInspectionRegistry(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        created_time = clock_store.create_inspection(
            'ten_times', asset_label='Time Tank', asset_kind='tank',
            inspection_type_label='Time Check', due_date=date(2026, 1, 5),
            interval_days=10, at=aware.timestamp())
        self.assertEqual(created_time['created_at'], expected)
        self.assertEqual(created_time['updated_at'], expected)
        self.assertEqual(created_time['due_date'], '2026-01-05')
        tid = created_time['inspection_id']
        completed_time = clock_store.complete_inspection(
            'ten_times', tid, completed_date=date(2026, 1, 2), result='pass',
            inspector_label='Time Inspector', actor='time-completer',
            at='2026-01-02T03:04:05Z')
        self.assertEqual(completed_time['completed_at'], expected)
        self.assertEqual(completed_time['completed_by'], 'time-completer')
        self.assertEqual(completed_time['next_due_date'], '2026-01-12')
        self.assertEqual(completed_time['status'], 'completed')
        self.assertEqual(clock_store.get_inspection(
            'ten_times', tid, at='2026-01-06T11:04:05+08:00'),
            completed_time)
        # A pending overdue check with explicit/clock override.
        pending_time = clock_store.create_inspection(
            'ten_times', asset_label='Time Pending', asset_kind='site',
            inspection_type_label='Site Check', due_date=date(2026, 1, 2),
            interval_days=5, at='2026-01-02T11:04:05+08:00')
        self.assertEqual(pending_time['created_at'], expected)
        self.assertIs(pending_time['is_overdue'], False)
        later = clock_store.get_inspection(
            'ten_times', pending_time['inspection_id'], at=aware)
        self.assertIs(later['is_overdue'], False)
        later = clock_store.get_inspection(
            'ten_times', pending_time['inspection_id'],
            at=datetime(2026, 1, 3, tzinfo=UTC))
        self.assertIs(later['is_overdue'], True)
        self.assertEqual(later['days_overdue'], 1)
        self.assertEqual(
            [row['inspection_id'] for row in clock_store.overdue_inspections(
                'ten_times', at=datetime(2026, 1, 3, tzinfo=UTC))],
            [pending_time['inspection_id']])
        for operation in (
                lambda: clock_store.create_inspection(
                    'ten_times', asset_label='No Clock', asset_kind='tank',
                    inspection_type_label='No Clock Check',
                    due_date=date(2026, 1, 5), interval_days=10),
                lambda: clock_store.complete_inspection(
                    'ten_times', pending_time['inspection_id'],
                    completed_date=date(2026, 1, 2), result='pass',
                    inspector_label='Inspector'),
                lambda: clock_store.get_inspection(
                    'ten_times', pending_time['inspection_id']),
                lambda: clock_store.list_inspections('ten_times'),
                lambda: clock_store.overdue_inspections('ten_times')):
            with self.assertRaises(InspectionValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Inspection registry clock is invalid')
        self.assertEqual(len(clock_store.list_history('ten_times')), 3)
        bad_at_values = (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                         'bad-time', True, float('nan'), float('inf'),
                         object())
        for bad_at in bad_at_values:
            with self.assertRaises(InspectionValidationError) as caught:
                clock_store.create_inspection(
                    'ten_times', asset_label='Bad At', asset_kind='tank',
                    inspection_type_label='Bad At Check',
                    due_date=date(2026, 1, 5), interval_days=10, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            with self.assertRaises(InspectionValidationError) as caught:
                clock_store.get_inspection(
                    'ten_times', pending_time['inspection_id'], at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')

        # Invalid post-construction clocks/id generators fail safely; explicit
        # at still works.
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
            bad_store = PilotInspectionRegistry(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            for operation in (
                    lambda: bad_store.create_inspection(
                        'ten_bad_clock', asset_label='Asset', asset_kind='tank',
                        inspection_type_label='Check',
                        due_date=date(2026, 1, 5), interval_days=10),
                    lambda: bad_store.get_inspection(
                        'ten_bad_clock', 'insp_' + '0' * 24),
                    lambda: bad_store.list_inspections('ten_bad_clock'),
                    lambda: bad_store.overdue_inspections('ten_bad_clock')):
                with self.assertRaises(InspectionValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Inspection registry clock is invalid')
            explicit = bad_store.create_inspection(
                'ten_bad_clock', asset_label='Asset', asset_kind='tank',
                inspection_type_label='Check', due_date=date(2026, 1, 5),
                interval_days=10, at=aware)
            self.assertEqual(explicit['created_at'], expected)
            self.assertEqual(bad_store.get_inspection(
                'ten_bad_clock', explicit['inspection_id'], at=aware)['due_date'],
                '2026-01-05')
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotInspectionRegistry(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')
        for bad_generator in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotInspectionRegistry(
                    self.store_path, id_generator=bad_generator)
            self.assertEqual(str(caught.exception),
                             'id_generator must be callable')
        for bad_generator in (lambda prefix: 'bad-id',
                              lambda prefix: 123):
            gen_store = PilotInspectionRegistry(
                self.root / 'bad-gen.sqlite3', now=lambda: T0,
                id_generator=bad_generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(InspectionValidationError) as caught:
                gen_store.create_inspection(
                    'ten_gen', asset_label='Asset', asset_kind='tank',
                    inspection_type_label='Check', due_date=BASE_DATE,
                    interval_days=10, at=T0)
            self.assertEqual(str(caught.exception),
                             'Inspection id generator is invalid')
            self.assertEqual(gen_store.list_inspections('ten_gen'), [])
            self.assertEqual(gen_store.list_history('ten_gen'), [])
        # Completed date cannot be in the future relative to explicit earlier at.
        with self.assertRaises(InspectionValidationError) as caught:
            clock_store.create_inspection(
                'ten_times', asset_label='Future Completed', asset_kind='tank',
                inspection_type_label='Check', due_date=date(2026, 1, 1),
                interval_days=10, completed_date=date(2026, 1, 2),
                result='pass', inspector_label='Inspector',
                at=datetime(2026, 1, 1, tzinfo=UTC))
        self.assertEqual(str(caught.exception),
                         'completed_date cannot be after the current UTC date')

        # Persistence over reopen, privacy, SQLite triggers.
        persist_pending = self._create(
            'ten_persist', asset='Persist Tank', kind='tank',
            inspection_type='Persist Check',
            due_date=BASE_DATE - timedelta(days=2), interval_days=14,
            actor='persist-planner', at=T0)
        persist_completed = self._create(
            'ten_persist', asset='Persist Done', kind='site',
            inspection_type='Persist Completed',
            due_date=BASE_DATE - timedelta(days=1), interval_days=30,
            completed_date=BASE_DATE, result='pass',
            inspector='Persist Inspector', actor='persist-completer', at=T0)
        before_record = self.store.get_inspection(
            'ten_persist', persist_pending['inspection_id'])
        before_history = self.store.list_history('ten_persist')
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        self.store.close()  # idempotent
        reopened = PilotInspectionRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(
            reopened.get_inspection('ten_persist',
                                    persist_pending['inspection_id']),
            before_record)
        self.assertEqual(reopened.list_history('ten_persist'), before_history)
        self.assertEqual(
            [row['inspection_id'] for row in reopened.overdue_inspections(
                'ten_persist')], [persist_pending['inspection_id']])
        completed_after = reopened.complete_inspection(
            'ten_persist', persist_pending['inspection_id'],
            completed_date=BASE_DATE, result='conditional',
            inspector_label='Persist Inspector 2', actor='persist-ops',
            at=T0 + 10)
        self.assertEqual(completed_after['status'], 'completed')
        self.assertEqual(completed_after['revision'], 2)
        self.assertEqual(completed_after['next_due_date'],
                         (BASE_DATE + timedelta(days=14)).isoformat())
        self.assertEqual(reopened.get_inspection(
            'ten_persist', persist_completed['inspection_id']),
            persist_completed)
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {EVENTS_TABLE} WHERE event_id=1')
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {INSPECTIONS_TABLE} WHERE inspection_id=?',
                    (persist_completed['inspection_id'],))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET status=? WHERE inspection_id=?',
                    ('pending', persist_completed['inspection_id']))
        finally:
            connection.close()

        # :memory:, context manager, closed-store storage errors.
        memory = PilotInspectionRegistry(':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        mem_created = memory.create_inspection(
            'ten_mem', asset_label='Mem Tank', asset_kind='tank',
            inspection_type_label='Mem Check', due_date=BASE_DATE,
            interval_days=7, actor='mem-actor')
        self.assertEqual(mem_created['created_at'], _iso(T0))
        mem_completed = memory.complete_inspection(
            'ten_mem', mem_created['inspection_id'], completed_date=BASE_DATE,
            result='pass', inspector_label='Mem Inspector', actor=None,
            at=T0 + 10)
        self.assertEqual(mem_completed['completed_by'], 'system')
        self.assertEqual(mem_completed['next_due_date'],
                         (BASE_DATE + timedelta(days=7)).isoformat())
        with PilotInspectionRegistry(':memory:', now=lambda: T0) as scoped:
            scoped.create_inspection(
                'ten_scoped', asset_label='Scoped Tank', asset_kind='tank',
                inspection_type_label='Scoped Check', due_date=BASE_DATE,
                interval_days=7)
        with self.assertRaises(InspectionStorageError):
            scoped.get_inspection('ten_scoped', 'insp_' + 'a' * 24)
        memory.close()
        valid_mem_id = mem_created['inspection_id']
        for operation in (
                lambda: memory.create_inspection(
                    'ten_mem', asset_label='Other Tank', asset_kind='tank',
                    inspection_type_label='Other Check', due_date=BASE_DATE,
                    interval_days=7),
                lambda: memory.complete_inspection(
                    'ten_mem', valid_mem_id, completed_date=BASE_DATE,
                    result='pass', inspector_label='Inspector'),
                lambda: memory.get_inspection('ten_mem', valid_mem_id),
                lambda: memory.list_inspections('ten_mem'),
                lambda: memory.overdue_inspections('ten_mem'),
                lambda: memory.list_history('ten_mem'),
                lambda: memory.get_history('ten_mem', valid_mem_id)):
            with self.assertRaises(InspectionStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Inspection registry storage unavailable')

        # Public constants/exports and pure stdlib/SQLite AST import guard.
        self.assertEqual(INSPECTION_ID_PREFIX, 'insp_')
        self.assertEqual(INSPECTION_ID_PATTERN, r'^insp_[0-9a-f]{24}$')
        self.assertEqual(ASSET_KINDS, ('tank', 'vehicle', 'site'))
        self.assertEqual(INSPECTION_STATUSES, ('pending', 'completed'))
        self.assertEqual(INSPECTION_RESULTS,
                         ('pass', 'fail', 'conditional'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'completed'))
        self.assertEqual((DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT,
                          MAX_LIST_OFFSET), (200, 500, 100000))
        self.assertIs(PilotInspectionRegistryStore, PilotInspectionRegistry)
        self.assertIs(InspectionRegistry, PilotInspectionRegistry)
        for name in ('InspectionRegistryError', 'InspectionValidationError',
                     'InspectionNotFoundError', 'InspectionStateError',
                     'InspectionStorageError', 'PilotInspectionRegistry',
                     'PilotInspectionRegistryStore', 'InspectionRegistry',
                     'compute_next_due_date', 'calculate_next_due_date'):
            self.assertTrue(hasattr(inspection_mod, name), name)
        for constant in (MAX_TENANT_ID_LENGTH, MAX_INSPECTION_ID_LENGTH,
                         MAX_LABEL_CHARS, MAX_ACTOR_CHARS, MAX_INTERVAL_DAYS):
            self.assertIsInstance(constant, (int, float))
        source = Path(inspection_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        })
        self.assertNotIn('pilot_maintenance_jobs', imported)
        self.assertNotIn('pilot_vehicle_registry', imported)
        self.assertNotIn('fuel_ingestion', imported)
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request', 'email'):
            self.assertFalse(hasattr(inspection_mod, forbidden), forbidden)
        self.assertIsInstance(re.fullmatch(INSPECTION_ID_PATTERN,
                                           'insp_' + '0' * 24), re.Match)

    def test_filters_pagination_overdue_order_history_and_public_fields(self):
        overdue_a = self._create(
            'ten_f', asset='Tank Alpha', kind='tank',
            inspection_type='Annual Pressure Test',
            due_date=BASE_DATE - timedelta(days=5), interval_days=30,
            actor='planner', at=T0)
        future_b = self._create(
            'ten_f', asset='Tank Alpha', kind='tank',
            inspection_type='Annual Pressure Test',
            due_date=BASE_DATE + timedelta(days=5), interval_days=30,
            actor='planner', at=T0 + 1)
        overdue_c = self._create(
            'ten_f', asset='Truck   Seven', kind='vehicle',
            inspection_type='Brake Check',
            due_date=BASE_DATE - timedelta(days=2), interval_days=180,
            actor='planner', at=T0 + 2)
        completed_d = self._create(
            'ten_f', asset='Site North', kind='site',
            inspection_type='Spill Drill',
            due_date=BASE_DATE - timedelta(days=10), interval_days=365,
            completed_date=BASE_DATE - timedelta(days=11), result='pass',
            inspector='Site Inspector', actor='creator', at=T0 + 3)
        completed_e = self._create(
            'ten_f', asset='Tank Alpha', kind='tank',
            inspection_type='Leak Test',
            due_date=BASE_DATE + timedelta(days=10), interval_days=90,
            completed_date=BASE_DATE, result='conditional',
            inspector='Inspector E', actor='creator', at=T0 + 4)
        completed_f = self._create(
            'ten_f', asset='Café Rig', kind='vehicle',
            inspection_type='Tyre Check', due_date=BASE_DATE + timedelta(days=20),
            interval_days=60, completed_date=BASE_DATE - timedelta(days=1),
            result='fail', inspector='Inspector F', actor='creator', at=T0 + 5)

        all_rows = self.store.list_inspections('ten_f')
        self.assertEqual(
            [row['inspection_id'] for row in all_rows],
            [completed_d['inspection_id'], overdue_a['inspection_id'],
             overdue_c['inspection_id'], future_b['inspection_id'],
             completed_e['inspection_id'], completed_f['inspection_id']])
        self.assertEqual(all_rows, sorted(
            all_rows, key=lambda row: (row['due_date'], row['inspection_id'])))
        for row in all_rows:
            self.assertEqual(set(row), INSPECTION_FIELDS)
            self.assertIs(row['external_calls'], 0)
            for forbidden_field in (
                    'email', 'contact_email', 'customer_name', 'price',
                    'cost', 'registration_label', 'capacity_litres',
                    'home_site_label', 'latitude', 'longitude', 'coordinates',
                    'attachments', 'notes', 'invoice_id', 'supplier_name'):
                self.assertNotIn(forbidden_field, row)
        self.assertEqual(overdue_a['asset_label'], 'Tank Alpha')
        self.assertEqual(overdue_c['asset_label'], 'Truck   Seven')
        self.assertEqual(completed_e['inspection_type_label'], 'Leak Test')
        self.assertEqual(completed_e['inspector_label'], 'Inspector E')
        self.assertEqual(completed_e['result'], 'conditional')
        self.assertEqual(completed_e['next_due_date'],
                         (BASE_DATE + timedelta(days=90)).isoformat())
        self.assertEqual(completed_d['next_due_date'],
                         (BASE_DATE + timedelta(days=354)).isoformat())
        self.assertEqual(completed_f['next_due_date'],
                         (BASE_DATE + timedelta(days=59)).isoformat())

        # Status/kind/label/type/result/overdue filters and normalized labels.
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', status='pending')],
            [overdue_a['inspection_id'], overdue_c['inspection_id'],
             future_b['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', status='completed')],
            [completed_d['inspection_id'], completed_e['inspection_id'],
             completed_f['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_kind='tank')],
            [overdue_a['inspection_id'], future_b['inspection_id'],
             completed_e['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_kind='vehicle')],
            [overdue_c['inspection_id'], completed_f['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_kind='site')],
            [completed_d['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_label='  tank   alpha ',
                inspection_type_label='ANNUAL pressure test')],
            [overdue_a['inspection_id'], future_b['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_label='truck seven')],
            [overdue_c['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', asset_label='cafe\u0301 rig')],
            [completed_f['inspection_id']])
        for result_value in ('pass', 'fail', 'conditional'):
            rows = self.store.list_inspections('ten_f', result=result_value)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['result'], result_value)
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', overdue=True)],
            [overdue_a['inspection_id'], overdue_c['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', overdue=False)],
            [completed_d['inspection_id'], future_b['inspection_id'],
             completed_e['inspection_id'], completed_f['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', status='pending', overdue=True,
                asset_kind='vehicle')],
            [overdue_c['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.overdue_inspections(
                'ten_f')],
            [overdue_a['inspection_id'], overdue_c['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.overdue_inspections(
                'ten_f', limit=1, offset=1)],
            [overdue_c['inspection_id']])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_inspections(
                'ten_f', limit=2, offset=1)],
            [overdue_a['inspection_id'], overdue_c['inspection_id']])
        self.assertEqual(self.store.list_inspections('ten_f', offset=100), [])
        # Completed records remain non-overdue even when clock moves far ahead.
        future_clock = T0 + 10000 * 86400
        self.assertEqual(
            [row['inspection_id'] for row in self.store.overdue_inspections(
                'ten_f', at=_conv(future_clock))],
            [overdue_a['inspection_id'], overdue_c['inspection_id'],
             future_b['inspection_id']])
        self.assertTrue(all(
            row['is_completed'] is False
            for row in self.store.overdue_inspections(
                'ten_f', at=_conv(future_clock))))
        self.assertEqual(self.store.list_inspections('ten_other'), [])
        self.assertEqual(self.store.overdue_inspections('ten_other'), [])

        # Validation of list/overdue filters and strict pagination.
        secret_marker = 'SYNTHETIC-A367-FILTER-SECRET-MARKER-9d5c'
        for status in ('open', '', 'Completed', 'pending '):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', status=status)
            self.assertEqual(str(caught.exception),
                             'status must be one of: pending, completed')
        for kind in ('pipeline', 'Tank', '', ' vehicle'):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', asset_kind=kind)
            self.assertEqual(str(caught.exception),
                             'asset_kind must be one of: tank, vehicle, site')
        for result in ('ok', 'PASS', '', 'pass '):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', result=result)
            self.assertEqual(str(caught.exception),
                             'result must be one of: pass, fail, conditional')
        for bad_label in ('', '   ', 'x' * 161, 'bad\nlabel', 12,
                          f'password={secret_marker}'):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', asset_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections(
                    'ten_f', inspection_type_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_overdue in (1, 0, 'true', 'false', [], {}):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', overdue=bad_overdue)
            self.assertEqual(str(caught.exception),
                             'overdue must be a boolean')
        for bad_limit in (0, 501, True, '1', None, 1.5):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
            with self.assertRaises(InspectionValidationError):
                self.store.overdue_inspections('ten_f', limit=bad_limit)
        for bad_offset in (-1, 100001, True, '0', None, 1.5):
            with self.assertRaises(InspectionValidationError) as caught:
                self.store.list_inspections('ten_f', offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
            with self.assertRaises(InspectionValidationError):
                self.store.overdue_inspections('ten_f', offset=bad_offset)
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(InspectionValidationError):
                self.store.list_inspections(bad_tenant)
            with self.assertRaises(InspectionValidationError):
                self.store.overdue_inspections(bad_tenant)
            with self.assertRaises(InspectionValidationError):
                self.store.list_history(bad_tenant)

        # History validation, filters, aliases and chronological pagination.
        history_all = self.store.list_history('ten_f')
        self.assertEqual(self.store.list_events('ten_f'), history_all)
        self.assertEqual(self.store.list_audit('ten_f'), history_all)
        self.assertEqual(
            [row['action'] for row in history_all],
            ['created', 'created', 'created', 'created', 'created', 'created'])
        self.assertEqual([row['event_id'] for row in history_all],
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual(
            [row['inspection_id'] for row in self.store.list_history(
                'ten_f', inspection_id=overdue_c['inspection_id'])],
            [overdue_c['inspection_id']])
        self.assertEqual(
            [row['event_id'] for row in self.store.list_history(
                'ten_f', action='created', limit=2, offset=2)], [3, 4])
        self.assertEqual(
            self.store.get_history('ten_f', overdue_c['inspection_id']),
            self.store.list_history(
                'ten_f', inspection_id=overdue_c['inspection_id']))
        self.assertEqual(
            self.store.list_history('ten_f', inspection_id='insp_' + '0' * 24),
            [])
        self.assertEqual(self.store.list_history('ten_other'), [])
        with self.assertRaises(InspectionValidationError) as caught:
            self.store.list_history('ten_f', action='deleted')
        self.assertEqual(str(caught.exception),
                         'action must be one of: created, completed')
        with self.assertRaises(InspectionValidationError) as caught:
            self.store.list_history('ten_f', inspection_id='bad id')
        self.assertEqual(str(caught.exception), 'inspection_id is invalid')
        with self.assertRaises(InspectionValidationError) as caught:
            self.store.list_history('ten_f', limit=0)
        self.assertEqual(str(caught.exception),
                         'limit must be an integer from 1 to 500')
        with self.assertRaises(InspectionValidationError) as caught:
            self.store.list_history('ten_f', offset=100001)
        self.assertEqual(str(caught.exception),
                         'offset must be an integer from 0 to 100000')
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())


if __name__ == '__main__':
    unittest.main()

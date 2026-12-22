"""A407 deterministic synthetic tests for tenant excavation registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/depths/dates only. No real excavation,
real inspection, certification, safety approval, regulatory compliance
determination, GPS/telematics, provider/network/email/deployment calls,
customers, prices or secrets are used. Proves excavation records (labels,
caller-supplied depth + allowlisted unit, status, inspection-due date, warning
window), deterministic due/overdue flags, legal status transitions, list/
filter/pagination, due/history queries, site/status rollups, strict tenant
isolation, private persistence/triggers and secret/PII-free validation.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_excavations as ex

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a407_alpha'
TENANT_B = 'ten_a407_bravo'
TENANT_C = 'ten_a407_charlie'
ACTOR = 'synthetic-admin-a407'
ACTOR_TWO = 'synthetic-operator-a407'
ACTOR_THREE = 'synthetic-auditor-a407'
SECRET_SENTINEL = 'SYNTHETIC-A407-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
RECORD_KEYS = {
    'excavation_id', 'tenant_id', 'excavation_label', 'site_label',
    'depth_value', 'unit_label', 'status', 'is_planned', 'is_open',
    'is_backfilled', 'is_closed', 'inspection_due_date', 'warning_days',
    'evaluated_at', 'days_until_due', 'days_overdue', 'is_due_today',
    'is_due_soon', 'is_overdue', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'status_changed_at', 'revision', 'record_source',
    'caller_supplied_only', 'real_inspection_verified',
    'certification_claimed', 'regulatory_compliance_claimed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'excavation_id', 'action', 'actor', 'at',
    'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'excavation_id', 'excavation_label', 'excavation_key',
    'site_label', 'site_key', 'depth_value', 'unit_label', 'status',
    'inspection_due_date', 'warning_days', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'status_changed_at', 'revision',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'excavation_id', 'action', 'actor', 'at',
    'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'certification',
    'medical', 'price', 'pricing', 'cost', 'currency', 'notes',
    'description', 'title', 'secret', 'password', 'token', 'gps',
    'telematics', 'device_id', 'provider', 'url', 'tracking', 'asset_id',
    'free_text',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def base_record_kwargs(**overrides):
    kwargs = {
        'excavation_label': 'trench_alpha',
        'site_label': 'site_alpha',
        'depth_value': 2.0,
        'unit_label': 'm',
        'status': 'planned',
        'inspection_due_date': '2026-12-24',
        'warning_days': 3,
        'actor': ACTOR,
        'at': None,
        'excavation_id': None,
    }
    kwargs.update(overrides)
    return kwargs


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class ExcavationBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'excavations.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = ex.PilotExcavationRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_excavation(
            tenant, **base_record_kwargs(**overrides))


class ExcavationCreationTests(ExcavationBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        record = self.create()
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'excavation_id': 'exc_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'excavation_label': 'trench_alpha',
            'site_label': 'site_alpha',
            'depth_value': 2.0,
            'unit_label': 'm',
            'status': 'planned',
            'is_planned': True,
            'is_open': False,
            'is_backfilled': False,
            'is_closed': False,
            'inspection_due_date': '2026-12-24',
            'warning_days': 3,
            'evaluated_at': iso(BASE),
            'days_until_due': 2,
            'days_overdue': 0,
            'is_due_today': False,
            'is_due_soon': True,
            'is_overdue': False,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'revision': 1,
            'record_source': ex.EXCAVATION_SOURCE,
            'caller_supplied_only': True,
            'real_inspection_verified': False,
            'certification_claimed': False,
            'regulatory_compliance_claimed': False,
            'external_calls': 0,
        })
        self.assertIsInstance(record['depth_value'], float)
        self.assertNotIsInstance(record['depth_value'], bool)
        self.assertIs(record['caller_supplied_only'], True)
        self.assertIs(record['real_inspection_verified'], False)
        self.assertIs(record['certification_claimed'], False)
        self.assertIs(record['regulatory_compliance_claimed'], False)
        self.assertEqual(record['external_calls'], 0)
        eid = record['excavation_id']
        self.assertEqual(self.registry.get_excavation(TENANT_A, eid), record)
        self.assertIsNone(self.registry.get_excavation(
            TENANT_A, 'exc_' + 'f' * 24))
        listed = self.registry.list_excavations(TENANT_A)
        self.assertEqual(set(listed), {'items', 'count', 'evaluated_at'})
        self.assertEqual(listed['items'], [record])
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        due = self.registry.due_excavations(TENANT_A)
        self.assertEqual(set(due), {
            'items', 'count', 'evaluated_at', 'include_overdue'})
        self.assertEqual(due['items'], [record])
        self.assertEqual(due['count'], 1)
        self.assertEqual(due['evaluated_at'], iso(BASE))
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(self.registry.overdue_excavations(TENANT_A),
                         {'items': [], 'count': 0, 'evaluated_at': iso(BASE)})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['excavation_id'], eid)
        self.assertEqual(event['action'], 'excavation_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'excavation_label': 'trench_alpha',
            'site_label': 'site_alpha',
            'depth_value': 2.0,
            'unit_label': 'm',
            'status': 'planned',
            'inspection_due_date': '2026-12-24',
            'warning_days': 3,
            'revision': 1,
            'record_source': ex.EXCAVATION_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, excavation_id=eid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='excavation_created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        # Default actor/warning_days, normalized unit, explicit id, epoch/offset.
        self.advance(seconds=5)
        second = self.registry.create_excavation(
            TENANT_A, excavation_label='trench_bravo',
            site_label='site_bravo', depth_value=150, unit_label='CM',
            status='open', inspection_due_date=date(2026, 12, 30),
            actor=None, at=(BASE + timedelta(seconds=10)).timestamp(),
            excavation_id='exc_' + 'a' * 24)
        self.assertEqual(second['excavation_id'], 'exc_' + 'a' * 24)
        self.assertEqual(second['unit_label'], 'cm')
        self.assertEqual(second['depth_value'], 150.0)
        self.assertEqual(second['warning_days'], 30)
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['created_at'],
                         iso(BASE + timedelta(seconds=10)))
        self.assertEqual(second['inspection_due_date'], '2026-12-30')
        third = self.create(
            tenant=TENANT_C, excavation_label='trench_charlie',
            site_label='site_charlie', depth_value=1, unit_label='FT',
            status='backfilled', inspection_due_date='2026-12-25',
            warning_days=0,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(third['unit_label'], 'ft')
        self.assertEqual(third['created_at'], iso(BASE))
        self.assertEqual(third['warning_days'], 0)
        # Duplicate explicit id conflict leaves state/events unchanged.
        self.clock.now = BASE
        before_plans = self.registry.list_excavations(TENANT_C)
        before_events = self.registry.list_events(TENANT_C)
        with self.assertRaises(ex.ExcavationConflictError) as caught:
            self.create(tenant=TENANT_C,
                        excavation_id=third['excavation_id'])
        self.assertEqual(str(caught.exception),
                         'Excavation record already exists')
        self.assertEqual(self.registry.list_excavations(TENANT_C),
                         before_plans)
        self.assertEqual(self.registry.list_events(TENANT_C), before_events)
        # Extra fields rejected fixed before any mutation.
        before_a = self.registry.list_events(TENANT_A)
        with self.assertRaises(ex.ExcavationValidationError) as caught:
            self.registry.create_excavation(
                TENANT_A, **base_record_kwargs(), permit_number='x')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        with self.assertRaises(ex.ExcavationValidationError) as caught:
            self.registry.update_status(
                TENANT_A, eid, 'open', certificate='x')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        self.assertEqual(self.registry.get_excavation(TENANT_A, eid), record)
        # Constants, aliases, notice and doc honesty.
        self.assertEqual(ex.EXCAVATION_FORMAT, 'atlasiq-pilot-excavation')
        self.assertEqual(ex.EXCAVATION_VERSION, 1)
        self.assertEqual(ex.EXCAVATION_ID_PREFIX, 'exc_')
        self.assertEqual(ex.EXCAVATION_ID_PATTERN, r'^exc_[0-9a-f]{24}$')
        self.assertEqual(ex.EXCAVATION_STATUSES, (
            'planned', 'open', 'backfilled', 'closed'))
        self.assertEqual(ex.LEGAL_TRANSITIONS, {
            'planned': ('open', 'closed'),
            'open': ('backfilled', 'closed'),
            'backfilled': ('closed',),
            'closed': (),
        })
        self.assertEqual(ex.DEPTH_UNITS, ('mm', 'cm', 'm', 'in', 'ft'))
        self.assertEqual(ex.EVENT_ACTIONS, (
            'excavation_created', 'status_changed'))
        self.assertEqual(ex.ROLLUP_GROUP_BYS, (
            'site', 'status', 'site_status'))
        self.assertEqual(ex.EXCAVATION_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(ex.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(ex.MIN_WARNING_DAYS, 0)
        self.assertEqual(ex.MAX_WARNING_DAYS, 3650)
        self.assertEqual(ex.MAX_DEPTH_VALUE, 100000.0)
        self.assertEqual(ex.MAX_LABEL_LENGTH, 128)
        self.assertEqual(ex.DEFAULT_QUERY_LIMIT, 200)
        self.assertEqual(ex.MAX_QUERY_LIMIT, 500)
        self.assertEqual(ex.MAX_QUERY_OFFSET, 100000)
        self.assertIn('not a real inspection', ex.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIn('certification', ex.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', ex.__doc__)
        self.assertIn('certification', ex.__doc__)
        self.assertIn('regulatory compliance', ex.__doc__)
        self.assertIs(ex.ExcavationRegistry, ex.PilotExcavationRegistry)
        self.assertIs(ex.PilotExcavationStore, ex.PilotExcavationRegistry)
        self.assertIs(ex.ExcavationStore, ex.PilotExcavationRegistry)
        self.assertIs(ex.PilotExcavationRegistry.list_history,
                      ex.PilotExcavationRegistry.list_events)
        self.assertIs(ex.PilotExcavationRegistry.list_audit,
                      ex.PilotExcavationRegistry.list_events)
        for name in (
                'PilotExcavationRegistry', 'ExcavationRegistry',
                'PilotExcavationStore', 'ExcavationStore', 'ExcavationError',
                'ExcavationValidationError', 'ExcavationSecretError',
                'ExcavationNotFoundError', 'ExcavationConflictError',
                'ExcavationStateError', 'ExcavationStorageError',
                'evaluate_due_flags', 'CALLER_SUPPLIED_ONLY_NOTICE'):
            self.assertIn(name, ex.__all__)


class ExcavationValidationTests(ExcavationBase):
    def test_labels_pii_secret_depth_unit_status_date_warning_bounds(self):
        bad_labels = (
            None, '', ' leading', 'trailing ', 'bad label',
            'bad@email.test', 'http://example.test', 'bad/label',
            '+61400000000', 'a' * 129, 7, True, ['label'],
            {'label': 'x'}, 'bad\nlabel', SECRET_LABEL,
            'token=' + SECRET_SENTINEL)
        for field in ('excavation_label', 'site_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            ex.ExcavationValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(bad for bad in bad_labels if bad != 'a' * 129)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in short_bad + ('a' * 255,):
            if bad_actor is None:
                continue
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ex.ExcavationSecretError) as caught:
            self.create(TENANT_C, site_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        # Depth value strict finite positive bounded number.
        for bad_depth in (
                None, 0, -0.1, 100000.1, True, False, '2.5', [], float('nan'),
                float('inf'), -float('inf'), SECRET_SENTINEL):
            with self.subTest(depth=repr(bad_depth)):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.create(TENANT_C, depth_value=bad_depth)
                self.assertEqual(
                    str(caught.exception),
                    'depth_value must be a finite positive number in range')
        # Unit allowlist normalized lower; no conversion.
        for bad_unit in (None, '', 'meters', 'm ', 'yd', 'M@', 7, True, [],
                         SECRET_SENTINEL, SECRET_LABEL):
            with self.subTest(unit=repr(bad_unit)):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.create(TENANT_C, unit_label=bad_unit)
                self.assertEqual(
                    str(caught.exception),
                    'unit_label must be one of: mm, cm, m, in, ft')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Status allowlist.
        for bad_status in (None, '', 'closed-style', 'OPEN', 'cancelled',
                           'archived', 3, True, [], SECRET_SENTINEL):
            with self.subTest(status=repr(bad_status)):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.create(TENANT_C, status=bad_status)
                self.assertIn('status must be one of', str(caught.exception))
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Inspection-due date strict YYYY-MM-DD/date.
        for bad_date in (
                None, '', '2026-2-3', '2026-02-30', '2026-12-22T00:00:00Z',
                datetime(2026, 12, 22, 0, 0), 3, True, [], SECRET_SENTINEL):
            with self.subTest(date=repr(bad_date)):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.create(TENANT_C, inspection_due_date=bad_date)
                self.assertEqual(
                    str(caught.exception),
                    'inspection_due_date must be a valid UTC date in '
                    'YYYY-MM-DD format')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Warning window strict int bounds.
        for bad_warning in (None, -1, 3651, 1.0, True, False, '30', [],
                            float('nan'), SECRET_SENTINEL):
            with self.subTest(warning=repr(bad_warning)):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.create(TENANT_C, warning_days=bad_warning)
                self.assertEqual(
                    str(caught.exception),
                    'warning_days must be an integer from 0 to 3650')
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.create(TENANT_C, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' exc_x', 'exc_bad', 'exc_' + 'g' * 24,
                       'exc_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.create(TENANT_C, excavation_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_excavations(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Boundaries accepted: max labels/depth/actor/date/warning/unit.
        boundary = self.create(
            tenant=TENANT_C, excavation_label='E' * 128,
            site_label='S' * 128, depth_value=ex.MAX_DEPTH_VALUE,
            unit_label='FT', status='backfilled',
            inspection_due_date=date(2026, 12, 25),
            warning_days=ex.MAX_WARNING_DAYS, actor='a' * 254,
            excavation_id='exc_' + 'a' * 24, at=BASE.timestamp())
        self.assertEqual(boundary['excavation_label'], 'E' * 128)
        self.assertEqual(boundary['site_label'], 'S' * 128)
        self.assertEqual(boundary['depth_value'], 100000.0)
        self.assertEqual(boundary['unit_label'], 'ft')
        self.assertEqual(boundary['warning_days'], 3650)
        self.assertEqual(boundary['created_by'], 'a' * 254)
        self.assertEqual(boundary['created_at'], iso(BASE))
        tiny = self.create(
            tenant=TENANT_C, excavation_label='trench_tiny',
            site_label='site_tiny', depth_value=0.000001,
            unit_label='mm', status='planned',
            inspection_due_date='2026-12-22', warning_days=0)
        self.assertEqual(tiny['depth_value'], 0.000001)
        self.assertEqual(tiny['unit_label'], 'mm')
        self.assertEqual(tiny['warning_days'], 0)
        self.assertIs(tiny['is_due_today'], True)
        self.assertIs(tiny['is_due_soon'], True)
        self.assertEqual(self.registry.list_excavations(TENANT_C)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        # All valid statuses/units accepted.
        for status in ex.EXCAVATION_STATUSES:
            for unit in ex.DEPTH_UNITS:
                made = self.create(
                    tenant=TENANT_C, excavation_label='trench_' + status,
                    site_label='site_matrix', depth_value=1.25,
                    unit_label=unit, status=status,
                    inspection_due_date='2026-12-24', warning_days=1)
                self.assertEqual(made['status'], status)
                self.assertEqual(made['unit_label'], unit)
        # Unknown kwargs rejected with no mutation.
        before_events = self.registry.list_events(TENANT_C)
        with self.assertRaises(TypeError):
            self.registry.get_excavation(
                TENANT_C, boundary['excavation_id'], live_gps=True)
        self.assertEqual(self.registry.list_events(TENANT_C), before_events)


class ExcavationDueLifecycleTests(ExcavationBase):
    def test_due_flags_boundaries_clock_lifecycle_audit_and_denials(self):
        today = self.create(
            excavation_label='due_today', site_label='site_flags',
            status='open', inspection_due_date='2026-12-22', warning_days=0)
        self.assertIs(today['is_due_today'], True)
        self.assertIs(today['is_due_soon'], True)
        self.assertIs(today['is_overdue'], False)
        self.assertEqual(today['days_until_due'], 0)
        self.assertEqual(today['days_overdue'], 0)
        tomorrow = self.create(
            excavation_label='due_tomorrow', site_label='site_flags',
            status='planned', inspection_due_date='2026-12-23', warning_days=0)
        self.assertIs(tomorrow['is_due_today'], False)
        self.assertIs(tomorrow['is_due_soon'], False)
        self.assertEqual(tomorrow['days_until_due'], 1)
        in_three = self.create(
            excavation_label='in_three', site_label='site_flags',
            status='planned', inspection_due_date='2026-12-25', warning_days=3)
        self.assertIs(in_three['is_due_soon'], True)
        self.assertEqual(in_three['days_until_due'], 3)
        in_four = self.create(
            excavation_label='in_four', site_label='site_flags',
            status='planned', inspection_due_date='2026-12-26', warning_days=3)
        self.assertIs(in_four['is_due_soon'], False)
        yesterday = self.create(
            excavation_label='yesterday', site_label='site_flags',
            status='open', inspection_due_date='2026-12-21', warning_days=3)
        self.assertIs(yesterday['is_overdue'], True)
        self.assertIs(yesterday['is_due_soon'], False)
        self.assertEqual(yesterday['days_until_due'], -1)
        self.assertEqual(yesterday['days_overdue'], 1)
        closed = self.create(
            excavation_label='closed_past', site_label='site_flags',
            status='closed', inspection_due_date='2026-12-20', warning_days=5)
        self.assertIs(closed['is_closed'], True)
        self.assertIs(closed['is_overdue'], False)
        self.assertIs(closed['is_due_soon'], False)
        self.assertIs(closed['is_due_today'], False)
        self.assertEqual(closed['days_until_due'], -2)
        self.assertEqual(closed['days_overdue'], 0)
        backfilled = self.create(
            excavation_label='backfilled_past', site_label='site_flags',
            status='backfilled', inspection_due_date='2026-12-21',
            warning_days=0)
        self.assertIs(backfilled['is_overdue'], True)
        # Pure helper + explicit at overrides evaluation UTC date.
        self.assertEqual(ex.evaluate_due_flags(
            'open', '2026-12-22', 0, '2026-12-22'), {
                'inspection_due_date': '2026-12-22', 'warning_days': 0,
                'as_of_date': '2026-12-22', 'is_active': True,
                'days_until_due': 0, 'days_overdue': 0,
                'is_due_today': True, 'is_due_soon': True,
                'is_overdue': False})
        at_next_day = self.registry.get_excavation(
            TENANT_A, today['excavation_id'],
            at='2026-12-23T08:00:00+08:00')
        self.assertEqual(at_next_day['evaluated_at'],
                         iso(datetime(2026, 12, 23, tzinfo=timezone.utc)))
        self.assertIs(at_next_day['is_overdue'], True)
        self.assertIs(at_next_day['is_due_today'], False)
        self.assertEqual(at_next_day['days_until_due'], -1)
        self.clock.now = BASE + timedelta(days=2)
        later = self.registry.get_excavation(TENANT_A, today['excavation_id'])
        self.assertEqual(later['days_until_due'], -2)
        self.assertEqual(later['days_overdue'], 2)
        self.assertIs(later['is_overdue'], True)
        self.clock.now = BASE
        # Lifecycle: planned -> open -> backfilled -> closed.
        plan = self.create(
            excavation_label='lifecycle', site_label='site_lifecycle',
            status='planned', inspection_due_date='2026-12-25',
            warning_days=2)
        pid = plan['excavation_id']
        opened = self.registry.open_excavation(
            TENANT_A, pid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(opened['status'], 'open')
        self.assertEqual(opened['revision'], 2)
        self.assertIs(opened['is_open'], True)
        self.assertIs(opened['is_planned'], False)
        self.assertEqual(opened['updated_by'], ACTOR_TWO)
        self.assertEqual(opened['status_changed_at'], iso(BASE))
        self.assertEqual(opened['created_by'], ACTOR)
        self.assertEqual(opened['inspection_due_date'], '2026-12-25')
        self.assertEqual(opened['depth_value'], 2.0)
        before = self.registry.get_excavation(TENANT_A, pid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(ex.ExcavationStateError) as caught:
            self.registry.backfill_excavation(
                TENANT_A, pid, at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Excavation update time cannot precede the previous update')
        self.assertEqual(self.registry.get_excavation(TENANT_A, pid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.clock.now = BASE + timedelta(hours=1)
        filled = self.registry.backfill(
            TENANT_A, pid, actor=ACTOR_THREE)
        self.assertEqual(filled['status'], 'backfilled')
        self.assertEqual(filled['revision'], 3)
        self.assertEqual(filled['updated_at'], iso(BASE + timedelta(hours=1)))
        self.assertEqual(filled['status_changed_at'],
                         iso(BASE + timedelta(hours=1)))
        closed_now = self.registry.close_excavation(
            TENANT_A, pid, actor=ACTOR_TWO)
        self.assertEqual(closed_now['status'], 'closed')
        self.assertEqual(closed_now['revision'], 4)
        self.assertIs(closed_now['is_closed'], True)
        self.assertIs(closed_now['is_backfilled'], False)
        events = self.registry.list_events(TENANT_A, excavation_id=pid)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['action'] for item in events['items']], [
            'excavation_created', 'status_changed', 'status_changed',
            'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'planned', 'to_status': 'open', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'open', 'to_status': 'backfilled', 'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'backfilled', 'to_status': 'closed', 'revision': 4})
        # Terminal closed rejects all transitions.
        for target in ex.EXCAVATION_STATUSES:
            with self.assertRaises(ex.ExcavationStateError) as caught:
                self.registry.update_status(
                    TENANT_A, pid, target, at=BASE + timedelta(hours=2))
            self.assertEqual(
                str(caught.exception),
                'Invalid excavation status transition')
        # Direct planned->closed, open->closed legal.
        self.clock.now = BASE
        p2 = self.create(
            excavation_label='direct_closed', site_label='site_lifecycle')
        direct = self.registry.close_excavation(
            TENANT_A, p2['excavation_id'], at=BASE)
        self.assertEqual(direct['status'], 'closed')
        self.assertEqual(direct['revision'], 2)
        p3 = self.create(
            excavation_label='open_closed', site_label='site_lifecycle')
        self.registry.open_excavation(
            TENANT_A, p3['excavation_id'], at=BASE)
        self.registry.close_excavation(
            TENANT_A, p3['excavation_id'], at=BASE)
        # Illegal transitions from each state.
        p4 = self.create(
            excavation_label='illegal', site_label='site_lifecycle')
        fid = p4['excavation_id']
        for target in ('planned', 'backfilled'):
            with self.assertRaises(ex.ExcavationStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.open_excavation(TENANT_A, fid, at=BASE)
        for target in ('planned', 'open'):
            with self.assertRaises(ex.ExcavationStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.backfill_excavation(TENANT_A, fid, at=BASE)
        for target in ('planned', 'open', 'backfilled'):
            with self.assertRaises(ex.ExcavationStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        # Foreign/missing generic not-found no mutation/event leak.
        missing = 'exc_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(ex.ExcavationNotFoundError) as caught:
                self.registry.open_excavation(tenant, target, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Excavation record not found')
            with self.assertRaises(ex.ExcavationNotFoundError):
                self.registry.close_excavation(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Invalid status/actor/time validation fixed secret-free.
        for bad_status in (None, '', 'closed-style', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'bad actor', 'a' * 255, SECRET_LABEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.registry.close_excavation(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.registry.close_excavation(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_excavation(
            TENANT_A, fid)['status'], 'backfilled')


class ExcavationQueryRollupTests(ExcavationBase):
    def test_list_filters_due_history_rollups_pagination_validation(self):
        r1 = self.create(
            excavation_label='exc_b', site_label='site_alpha', depth_value=2.0,
            unit_label='m', status='planned', inspection_due_date='2026-12-20',
            warning_days=3, excavation_id='exc_' + '0' * 23 + '1')
        r2 = self.create(
            excavation_label='exc_a', site_label='site_alpha', depth_value=1.5,
            unit_label='m', status='planned', inspection_due_date='2026-12-23',
            warning_days=1, excavation_id='exc_' + '0' * 23 + '2')
        r3 = self.create(
            excavation_label='exc_c', site_label='site_bravo', depth_value=3.0,
            unit_label='ft', status='planned',
            inspection_due_date='2026-12-22', warning_days=0,
            excavation_id='exc_' + '0' * 23 + '3')
        r4 = self.create(
            excavation_label='exc_d', site_label='site_bravo', depth_value=4.0,
            unit_label='m', status='closed', inspection_due_date='2026-12-21',
            warning_days=5, excavation_id='exc_' + '0' * 23 + '4')
        r5 = self.create(
            excavation_label='exc_e', site_label='site_alpha', depth_value=5.0,
            unit_label='cm', status='backfilled',
            inspection_due_date='2026-12-24', warning_days=2,
            excavation_id='exc_' + '0' * 23 + '5')
        r6 = self.create(
            excavation_label='exc_f', site_label='site_bravo', depth_value=1.0,
            unit_label='m', status='planned', inspection_due_date='2026-12-22',
            warning_days=30, excavation_id='exc_' + '0' * 23 + '0')
        self.registry.open_excavation(
            TENANT_A, r1['excavation_id'], at=BASE)
        # Deterministic due-date/id ordering: r1(20), r4(21), r6(22 id 0),
        # r3(22 id 3), r2(23), r5(24).
        listed = self.registry.list_excavations(TENANT_A)
        self.assertEqual(set(listed), {'items', 'count', 'evaluated_at'})
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['count'], 6)
        self.assertEqual(
            [item['excavation_id'] for item in listed['items']],
            [r1['excavation_id'], r4['excavation_id'], r6['excavation_id'],
             r3['excavation_id'], r2['excavation_id'], r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, status='open')['items']],
            [r1['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, site_label='SITE_ALPHA')['items']],
            [r1['excavation_id'], r2['excavation_id'], r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, excavation_label='EXC_A')['items']],
            [r2['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, unit_label='FT')['items']],
            [r3['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, overdue=True)['items']],
            [r1['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, overdue=False)['items']],
            [r4['excavation_id'], r6['excavation_id'], r3['excavation_id'],
             r2['excavation_id'], r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, due_soon=True)['items']],
            [r6['excavation_id'], r3['excavation_id'], r2['excavation_id'],
             r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, due_soon=False)['items']],
            [r1['excavation_id'], r4['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, status='planned', site_label='site_bravo')['items']],
            [r6['excavation_id'], r3['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, limit=2, offset=0)['items']],
            [r1['excavation_id'], r4['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.list_excavations(
                TENANT_A, limit=2, offset=2)['items']],
            [r6['excavation_id'], r3['excavation_id']])
        self.assertEqual(self.registry.list_excavations(
            TENANT_A, limit=2, offset=10)['count'], 0)
        # Due query include_overdue true/false, filters, ordering, pagination.
        due = self.registry.due_excavations(TENANT_A)
        self.assertEqual(due['evaluated_at'], iso(BASE))
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(due['count'], 5)
        self.assertEqual(
            [item['excavation_id'] for item in due['items']],
            [r1['excavation_id'], r6['excavation_id'], r3['excavation_id'],
             r2['excavation_id'], r5['excavation_id']])
        upcoming = self.registry.due_excavations(
            TENANT_A, include_overdue=False)
        self.assertIs(upcoming['include_overdue'], False)
        self.assertEqual(
            [item['excavation_id'] for item in upcoming['items']],
            [r6['excavation_id'], r3['excavation_id'], r2['excavation_id'],
             r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.due_excavations(
                TENANT_A, site_label='site_alpha')['items']],
            [r1['excavation_id'], r2['excavation_id'], r5['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.due_excavations(
                TENANT_A, status='planned')['items']],
            [r6['excavation_id'], r3['excavation_id'], r2['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in self.registry.due_excavations(
                TENANT_A, limit=2, offset=1)['items']],
            [r6['excavation_id'], r3['excavation_id']])
        self.assertEqual(
            [item['excavation_id'] for item in
             self.registry.overdue_excavations(TENANT_A)['items']],
            [r1['excavation_id']])
        # Events chronological/filter/pagination.
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 7)
        event_ids = [item['event_id'] for item in all_events['items']]
        self.assertEqual(event_ids, list(range(1, 8)))
        self.assertEqual([item['action'] for item in all_events['items']], [
            'excavation_created', 'excavation_created',
            'excavation_created', 'excavation_created',
            'excavation_created', 'excavation_created', 'status_changed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, excavation_id=r1['excavation_id'])['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='excavation_created')['count'], 6)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 1)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']],
            [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, excavation_id='exc_' + 'f' * 24)['count'], 0)
        # Rollups: site, status, site_status.
        site_rollup = self.registry.site_rollup(TENANT_A)
        self.assertEqual(site_rollup['group_by'], 'site')
        self.assertEqual(site_rollup['evaluated_at'], iso(BASE))
        self.assertEqual(site_rollup['excavation_count'], 6)
        self.assertEqual(site_rollup['active_count'], 5)
        self.assertEqual(site_rollup['closed_count'], 1)
        self.assertEqual(site_rollup['overdue_count'], 1)
        self.assertEqual(site_rollup['due_soon_count'], 4)
        self.assertEqual(site_rollup['status_counts'], {
            'planned': 3, 'open': 1, 'backfilled': 1, 'closed': 1})
        self.assertEqual(site_rollup['group_count'], 2)
        alpha, bravo = site_rollup['groups']
        self.assertEqual(alpha, {
            'group_key': 'site_alpha', 'site_label': 'site_alpha',
            'excavation_count': 3, 'site_count': 1, 'active_count': 3,
            'closed_count': 0, 'overdue_count': 1, 'due_soon_count': 2,
            'status_counts': {
                'planned': 1, 'open': 1, 'backfilled': 1, 'closed': 0},
            'max_depth_by_unit': {'cm': 5.0, 'm': 2.0}})
        self.assertEqual(bravo, {
            'group_key': 'site_bravo', 'site_label': 'site_bravo',
            'excavation_count': 3, 'site_count': 1, 'active_count': 2,
            'closed_count': 1, 'overdue_count': 0, 'due_soon_count': 2,
            'status_counts': {
                'planned': 2, 'open': 0, 'backfilled': 0, 'closed': 1},
            'max_depth_by_unit': {'ft': 3.0, 'm': 4.0}})
        status_rollup = self.registry.status_rollup(TENANT_A)
        self.assertEqual(status_rollup['group_by'], 'status')
        self.assertEqual(status_rollup['group_count'], 4)
        self.assertEqual(
            [group['status'] for group in status_rollup['groups']],
            ['planned', 'open', 'backfilled', 'closed'])
        planned_group = status_rollup['groups'][0]
        self.assertEqual(planned_group, {
            'group_key': 'planned', 'status': 'planned',
            'excavation_count': 3, 'site_count': 2, 'active_count': 3,
            'closed_count': 0, 'overdue_count': 0, 'due_soon_count': 3,
            'status_counts': {
                'planned': 3, 'open': 0, 'backfilled': 0, 'closed': 0},
            'max_depth_by_unit': {'ft': 3.0, 'm': 1.5}})
        self.assertEqual(status_rollup['groups'][1]['overdue_count'], 1)
        self.assertEqual(status_rollup['groups'][1]['max_depth_by_unit'],
                         {'m': 2.0})
        self.assertEqual(status_rollup['groups'][2]['max_depth_by_unit'],
                         {'cm': 5.0})
        self.assertEqual(status_rollup['groups'][3]['closed_count'], 1)
        self.assertEqual(status_rollup['groups'][3]['max_depth_by_unit'],
                         {'m': 4.0})
        site_status = self.registry.site_status_rollup(TENANT_A)
        self.assertEqual(site_status['group_by'], 'site_status')
        self.assertEqual(site_status['group_count'], 5)
        self.assertEqual(
            [(group['site_label'], group['status'])
             for group in site_status['groups']],
            [('site_alpha', 'planned'), ('site_alpha', 'open'),
             ('site_alpha', 'backfilled'), ('site_bravo', 'planned'),
             ('site_bravo', 'closed')])
        self.assertEqual(site_status['groups'][3]['excavation_count'], 2)
        self.assertEqual(site_status['groups'][3]['max_depth_by_unit'],
                         {'ft': 3.0, 'm': 1.0})
        # Rollup filters + empty tenant.
        filtered = self.registry.rollup_excavations(
            TENANT_A, group_by='status', site_label='site_alpha',
            status='planned')
        self.assertEqual(filtered['excavation_count'], 1)
        self.assertEqual(filtered['status_counts']['planned'], 1)
        self.assertEqual(len(filtered['groups']), 1)
        self.assertEqual(filtered['groups'][0]['status'], 'planned')
        empty = self.registry.rollup_excavations(TENANT_C)
        self.assertEqual(empty['excavation_count'], 0)
        self.assertEqual(empty['groups'], [])
        self.assertEqual(empty['group_count'], 0)
        self.assertEqual(empty['status_counts'], {
            'planned': 0, 'open': 0, 'backfilled': 0, 'closed': 0})
        # Invalid filters/queries/rollups fixed secret-free.
        for kwargs in (
                {'status': 'closed-style'}, {'status': True},
                {'site_label': 'bad site'}, {'site_label': SECRET_LABEL},
                {'excavation_label': 'bad@email.test'},
                {'unit_label': 'yd'},
                {'due_soon': 1}, {'overdue': 'yes'},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.registry.list_excavations(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'include_overdue': 1}, {'site_label': 'bad site'},
                {'status': 'bad'}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(due=kwargs):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.registry.due_excavations(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'group_by': 'day'}, {'group_by': None}, {'group_by': 3},
                {'site_label': 'bad site'}, {'status': 'bad'},
                {'site_label': SECRET_LABEL}):
            with self.subTest(rollup=kwargs):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.registry.rollup_excavations(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'excavation_id': 'bad id'}, {'excavation_id': 'exc_bad'},
                {'excavation_id': 'exc_' + 'g' * 24},
                {'excavation_id': SECRET_SENTINEL},
                {'action': 'created'}, {'action': 'excavation_created '},
                {'action': 3}, {'action': True},
                {'limit': 0}, {'limit': 501}, {'offset': -1},
                {'offset': 100001}):
            with self.subTest(events=kwargs):
                with self.assertRaises(ex.ExcavationValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' exc_x', 'exc_bad', 'exc_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                self.registry.get_excavation(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)


class ExcavationIsolationAndPersistenceTests(ExcavationBase):
    def test_strict_tenant_isolation_same_ids_labels_events_rollups(self):
        fixed_id = 'exc_' + '1' * 24
        a = self.create(
            TENANT_A, excavation_id=fixed_id, actor=ACTOR,
            depth_value=2.0, unit_label='m', status='planned',
            inspection_due_date='2026-12-24', warning_days=3)
        b = self.create(
            TENANT_B, excavation_id=fixed_id, actor=ACTOR_TWO,
            depth_value=8.5, unit_label='ft', status='planned',
            inspection_due_date='2026-12-24', warning_days=3)
        self.assertEqual(a['excavation_id'], fixed_id)
        self.assertEqual(b['excavation_id'], fixed_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['depth_value'], 2.0)
        self.assertEqual(b['depth_value'], 8.5)
        self.assertEqual(a['unit_label'], 'm')
        self.assertEqual(b['unit_label'], 'ft')
        self.assertEqual(self.registry.get_excavation(TENANT_A, fixed_id), a)
        self.assertEqual(self.registry.get_excavation(TENANT_B, fixed_id), b)
        updated_a = self.registry.open_excavation(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'open')
        self.assertEqual(
            self.registry.get_excavation(TENANT_B, fixed_id)['status'],
            'planned')
        self.assertEqual(self.registry.list_excavations(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_excavations(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.due_excavations(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.due_excavations(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(
            self.registry.list_events(TENANT_B)['items'][0]['action'],
            'excavation_created')
        roll_a = self.registry.site_rollup(TENANT_A)
        roll_b = self.registry.site_rollup(TENANT_B)
        self.assertEqual(roll_a['groups'][0]['max_depth_by_unit'], {'m': 2.0})
        self.assertEqual(roll_b['groups'][0]['max_depth_by_unit'], {'ft': 8.5})
        self.assertEqual(roll_a['status_counts']['open'], 1)
        self.assertEqual(roll_b['status_counts']['planned'], 1)
        # Foreign tenant C sees nothing and cannot mutate A/B.
        self.assertIsNone(self.registry.get_excavation(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_excavations(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.due_excavations(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.site_rollup(TENANT_C)['groups'], [])
        for method in ('open_excavation', 'backfill_excavation',
                       'close_excavation'):
            with self.assertRaises(ex.ExcavationNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Excavation record not found')
        self.assertEqual(self.registry.get_excavation(TENANT_A, fixed_id),
                         updated_a)
        self.assertEqual(self.registry.get_excavation(TENANT_B, fixed_id), b)
        # Duplicate explicit id within same tenant conflict no mutation.
        before_b = self.registry.list_events(TENANT_B)
        with self.assertRaises(ex.ExcavationConflictError) as caught:
            self.create(TENANT_B, excavation_id=fixed_id)
        self.assertEqual(str(caught.exception),
                         'Excavation record already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_b)

    def test_private_persistence_triggers_schema_memory_clock_generator_ast(self):
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'excavations.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'exc_' + '2' * 24

        def fixed_generator(prefix):
            return fixed

        registry = ex.PilotExcavationRegistry(
            path, now=clock, id_generator=fixed_generator)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            record = registry.create_excavation(
                TENANT_A, **base_record_kwargs())
            self.assertEqual(record['excavation_id'], fixed)
            opened = registry.open_excavation(TENANT_A, fixed, at=BASE)
            self.assertEqual(opened['status'], 'open')
            before_records = registry.list_excavations(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            with self.assertRaises(ex.ExcavationStorageError) as caught:
                registry.create_excavation(
                    TENANT_A, **base_record_kwargs(
                        excavation_label='trench_second'))
            self.assertEqual(
                str(caught.exception), 'Could not allocate excavation id')
            self.assertEqual(registry.list_excavations(TENANT_A),
                             before_records)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with ex.PilotExcavationRegistry(path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, ex.ExcavationRegistry)
            self.assertIsInstance(reopened, ex.ExcavationStore)
            self.assertEqual(reopened.get_excavation(TENANT_A, fixed), opened)
            self.assertEqual(reopened.list_excavations(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_excavation(TENANT_A, fixed),
                    lambda: reopened.list_excavations(TENANT_A),
                    lambda: reopened.due_excavations(TENANT_A),
                    lambda: reopened.overdue_excavations(TENANT_A),
                    lambda: reopened.site_rollup(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.create_excavation(
                        TENANT_A, **base_record_kwargs()),
                    lambda: reopened.update_status(
                        TENANT_A, fixed, 'backfilled', at=BASE)):
                with self.assertRaises(ex.ExcavationStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Excavation registry storage unavailable')
        # Schema columns, no extra tables, raw bytes, triggers.
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                ex.RECORDS_TABLE, ex.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[ex.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[ex.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'compliance',
                'certification', 'medical', 'price', 'pricing', 'cost',
                'currency', 'gps', 'telematics', 'device', 'provider', 'url',
                'tracking', 'notes', 'description', 'title', 'free_text',
                'password', 'secret', 'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            update_base = 'UPDATE ' + ex.RECORDS_TABLE + ' SET '
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ex.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND excavation_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='backfilled', revision=revision+1,"
                " updated_at='2026-12-22T01:00:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T01:00:00.000000+00:00'")
            illegal_updates = (
                (update_base + "excavation_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "excavation_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + 'depth_value=99.0,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "unit_label='ft',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "inspection_due_date='2027-01-01',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + 'warning_days=99,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "status='planned', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "status='backfilled', revision=revision+2,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND excavation_id=?'),
                (update_base + "status='backfilled', revision=revision+1,"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND excavation_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ex.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ex.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT excavation_label, site_label, depth_value,'
                ' unit_label, status, inspection_due_date, warning_days,'
                ' revision FROM ' + ex.RECORDS_TABLE
                + ' WHERE tenant_id=? AND excavation_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row, (
                'trench_alpha', 'site_alpha', 2.0, 'm', 'open',
                '2026-12-24', 3, 2))
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + ex.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'phone', b'price', b'customer', b'telematics',
                       b'certification', b'compliance', b'medical',
                       b'free_text'):
            self.assertNotIn(marker, raw)
        # Memory context manager, aliases and closed-store refusals.
        with ex.PilotExcavationRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, ex.ExcavationStore)
            created = memory.create_excavation(
                TENANT_A, **base_record_kwargs())
            done = memory.close_excavation(
                TENANT_A, created['excavation_id'], at=BASE)
            self.assertEqual(done['status'], 'closed')
        for call in (
                lambda: memory.get_excavation(TENANT_A,
                                              created['excavation_id']),
                lambda: memory.list_excavations(TENANT_A),
                lambda: memory.due_excavations(TENANT_A),
                lambda: memory.site_rollup(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_excavation(
                    TENANT_A, **base_record_kwargs()),
                lambda: memory.update_status(
                    TENANT_A, created['excavation_id'], 'open', at=BASE)):
            with self.assertRaises(ex.ExcavationStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Excavation registry storage unavailable')
        # Init/runtime clock, generator and path failures.
        for bad_now in (42, 'clock', []):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                ex.PilotExcavationRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(ex.ExcavationValidationError) as caught:
                ex.PilotExcavationRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ex.ExcavationValidationError) as caught:
            ex.PilotExcavationRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(ex.ExcavationValidationError) as caught:
            ex.PilotExcavationRegistry(self.root / 'x' / 'y',
                                       now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(ex.ExcavationStorageError) as caught:
            ex.PilotExcavationRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Excavation registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(ex.ExcavationStorageError):
            ex.PilotExcavationRegistry(link)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = ex.PilotExcavationRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(ex.ExcavationError) as caught:
                    reg.create_excavation(
                        TENANT_A, **base_record_kwargs())
                self.assertEqual(str(caught.exception),
                                 'Excavation clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'exc_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            reg = ex.PilotExcavationRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(ex.ExcavationError) as caught:
                    reg.create_excavation(
                        TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Excavation id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        # AST import guard: stdlib + prepare_private_sqlite only.
        source_path = Path(ex.__file__)
        tree = ast.parse(source_path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden_module in (
                'weather', 'urllib', 'http', 'requests', 'socket',
                'subprocess', 'geospatial', 'mapped_route',
                'pilot_inspections', 'pilot_permits',
                'pilot_maintenance_jobs', 'pilot_water_usage',
                'pilot_tank_registry', 'pilot_fatigue_records',
                'pilot_fatigue_plans'):
            self.assertNotIn(forbidden_module, imported)
        # Error hierarchy/status/code and public honesty/forbidden scan.
        for error_type in (
                ex.ExcavationValidationError, ex.ExcavationSecretError,
                ex.ExcavationNotFoundError, ex.ExcavationConflictError,
                ex.ExcavationStateError, ex.ExcavationStorageError):
            self.assertTrue(issubclass(error_type, ex.ExcavationError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(ex.ExcavationSecretError,
                                   ex.ExcavationValidationError))
        public_record = self.create()
        rid = public_record['excavation_id']
        updated = self.registry.open_excavation(TENANT_A, rid, at=BASE)
        for payload in (public_record, updated,
                        self.registry.list_excavations(TENANT_A),
                        self.registry.due_excavations(TENANT_A),
                        self.registry.site_rollup(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(public_record['caller_supplied_only'], True)
        self.assertIs(public_record['real_inspection_verified'], False)
        self.assertIs(public_record['certification_claimed'], False)
        self.assertIs(public_record['regulatory_compliance_claimed'], False)
        self.assertEqual(public_record['external_calls'], 0)
        self.assertEqual(public_record['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', ex.__doc__)
        self.assertIn('certification', ex.__doc__)
        self.assertIn('regulatory compliance', ex.__doc__)


if __name__ == '__main__':
    unittest.main()

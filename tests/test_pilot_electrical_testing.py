"""A415 deterministic synthetic tests for pilot electrical test-and-tag backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/dates only. No real electrical tests,
test instruments/tags, certification, safety approval, regulatory compliance,
GPS/telematics, provider/network/email/deployment calls, customers, prices or
secrets are used. Proves record validation, labels_only honesty, deterministic
due/overdue flags, legal lifecycle with closed terminal, list/filter/pagination,
due/overdue/history queries, deterministic rollups, strict tenant isolation,
private persistence/triggers and secret/PII-free errors.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_electrical_testing as et

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a415_alpha'
TENANT_B = 'ten_a415_bravo'
TENANT_C = 'ten_a415_charlie'
ACTOR = 'synthetic-admin-a415'
ACTOR_TWO = 'synthetic-operator-a415'
ACTOR_THREE = 'synthetic-auditor-a415'
SECRET_SENTINEL = 'SYNTHETIC-A415-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
RECORD_KEYS = {
    'record_id', 'tenant_id', 'asset_label', 'equipment_type_label',
    'site_label', 'test_type_label', 'tag_label', 'inspection_due_date',
    'warning_window_days', 'status', 'is_recorded', 'is_tested', 'is_tagged',
    'is_closed', 'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due', 'is_overdue', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'revision', 'record_source', 'labels_only',
    'real_electrical_test_verified', 'test_performed', 'tag_verified',
    'certification_claimed', 'safety_approval_claimed',
    'regulatory_compliance_claimed', 'live_monitoring_feed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'record_id', 'action', 'actor', 'at', 'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'record_id', 'asset_label', 'asset_key',
    'equipment_type_label', 'equipment_type_key', 'site_label', 'site_key',
    'test_type_label', 'test_type_key', 'tag_label', 'tag_key',
    'inspection_due_date', 'warning_window_days', 'status', 'revision',
    'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_at',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'record_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'certification',
    'licence', 'medical', 'price', 'pricing', 'cost', 'currency', 'notes',
    'description', 'title', 'secret', 'password', 'token', 'gps',
    'telematics', 'device_id', 'provider', 'url', 'tracking', 'free_text',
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
        'asset_label': 'synthetic_pump_1',
        'equipment_type_label': 'pump_motor',
        'site_label': 'site_alpha',
        'test_type_label': 'visual_inspection',
        'tag_label': 'tag_alpha',
        'inspection_due_date': '2026-12-25',
        'warning_window_days': 3,
        'actor': ACTOR,
        'at': None,
        'record_id': None,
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


class ElectricalTestingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'electrical_testing.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = et.PilotElectricalTestingRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_record(
            tenant, **base_record_kwargs(**overrides))


class ElectricalTestingCreationTests(ElectricalTestingBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        record = self.create()
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'record_id': 'elt_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'asset_label': 'synthetic_pump_1',
            'equipment_type_label': 'pump_motor',
            'site_label': 'site_alpha',
            'test_type_label': 'visual_inspection',
            'tag_label': 'tag_alpha',
            'inspection_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'recorded',
            'is_recorded': True,
            'is_tested': False,
            'is_tagged': False,
            'is_closed': False,
            'evaluated_at': iso(BASE),
            'evaluated_date': '2026-12-22',
            'days_until_due': 3,
            'is_in_warning_window': True,
            'is_due': True,
            'is_overdue': False,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'revision': 1,
            'record_source': et.RECORD_SOURCE,
            'labels_only': True,
            'real_electrical_test_verified': False,
            'test_performed': False,
            'tag_verified': False,
            'certification_claimed': False,
            'safety_approval_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'external_calls': 0,
        })
        self.assertIs(record['labels_only'], True)
        for flag in ('real_electrical_test_verified', 'test_performed',
                     'tag_verified', 'certification_claimed',
                     'safety_approval_claimed',
                     'regulatory_compliance_claimed',
                     'live_monitoring_feed'):
            self.assertIs(record[flag], False)
        self.assertEqual(record['external_calls'], 0)
        rid = record['record_id']
        self.assertEqual(self.registry.get_record(TENANT_A, rid), record)
        self.assertIsNone(self.registry.get_record(
            TENANT_A, 'elt_' + 'f' * 24))
        listed = self.registry.list_records(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['items'], [record])
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        due = self.registry.due_records(TENANT_A)
        self.assertEqual(set(due), {
            'items', 'count', 'evaluated_at', 'evaluated_date',
            'include_overdue'})
        self.assertEqual(due['items'], [record])
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(self.registry.overdue_records(TENANT_A)['count'], 0)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['record_id'], rid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'asset_label': 'synthetic_pump_1',
            'equipment_type_label': 'pump_motor',
            'site_label': 'site_alpha',
            'test_type_label': 'visual_inspection',
            'tag_label': 'tag_alpha',
            'inspection_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'recorded',
            'revision': 1,
            'record_source': et.RECORD_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, record_id=rid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        # Defaults, trimmed labels, explicit id, epoch/offset at.
        self.advance(seconds=5)
        second = self.registry.create_record(
            TENANT_A, asset_label='  Synthetic Pump 2  ',
            equipment_type_label='  Pump Motor  ',
            site_label='  Site Bravo  ',
            test_type_label='  Insulation Test  ',
            tag_label='  Tag Bravo  ',
            inspection_due_date=date(2026, 12, 30), actor=None,
            at=(BASE + timedelta(seconds=10)).timestamp(),
            record_id='elt_' + 'a' * 24)
        self.assertEqual(second['record_id'], 'elt_' + 'a' * 24)
        self.assertEqual(second['asset_label'], 'Synthetic Pump 2')
        self.assertEqual(second['equipment_type_label'], 'Pump Motor')
        self.assertEqual(second['site_label'], 'Site Bravo')
        self.assertEqual(second['test_type_label'], 'Insulation Test')
        self.assertEqual(second['tag_label'], 'Tag Bravo')
        self.assertEqual(second['warning_window_days'], 30)
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['created_at'],
                         iso(BASE + timedelta(seconds=10)))
        self.assertEqual(second['evaluated_at'],
                         iso(BASE + timedelta(seconds=10)))
        third = self.create(
            tenant=TENANT_C, asset_label='asset_charlie',
            equipment_type_label='outlet_tester',
            site_label='site_charlie', test_type_label='earth_continuity',
            tag_label='tag_charlie', inspection_due_date='2026-12-25',
            warning_window_days=0,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(third['created_at'], iso(BASE))
        self.assertEqual(third['evaluated_at'], iso(BASE))
        # Explicit duplicate id conflict leaves state/events unchanged.
        self.clock.now = BASE
        before_plans = self.registry.list_records(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(et.ElectricalTestingConflictError) as caught:
            self.create(TENANT_A, record_id=second['record_id'])
        self.assertEqual(
            str(caught.exception), 'Electrical testing record already exists')
        self.assertEqual(self.registry.list_records(TENANT_A), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Extra fields rejected fixed before any state change.
        before_a = self.registry.list_events(TENANT_A)
        with self.assertRaises(et.ElectricalTestingValidationError) as caught:
            self.registry.create_record(
                TENANT_A, **base_record_kwargs(), certificate_number='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        with self.assertRaises(et.ElectricalTestingValidationError) as caught:
            self.registry.update_status(
                TENANT_A, rid, 'tested', safety_signoff='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        self.assertEqual(self.registry.get_record(TENANT_A, rid), record)
        # Constants, aliases, notice/doc honesty.
        self.assertEqual(et.RECORDS_TABLE,
                         'pilot_electrical_testing_records')
        self.assertEqual(et.EVENTS_TABLE,
                         'pilot_electrical_testing_events')
        self.assertEqual(et.RECORD_ID_PREFIX, 'elt_')
        self.assertEqual(et.RECORD_ID_PATTERN, r'^elt_[0-9a-f]{24}$')
        self.assertEqual(et.STATUSES, (
            'recorded', 'tested', 'tagged', 'closed'))
        self.assertEqual(et.ACTIVE_STATUSES, (
            'recorded', 'tested', 'tagged'))
        self.assertEqual(et.LEGAL_TRANSITIONS, {
            'recorded': ('tested', 'closed'),
            'tested': ('tagged', 'closed'),
            'tagged': ('closed',),
            'closed': (),
        })
        self.assertEqual(et.TERMINAL_STATUSES, ('closed',))
        self.assertEqual(et.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(et.GROUP_BYS, (
            'site', 'equipment_type', 'test_type', 'status'))
        self.assertEqual(et.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(et.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(et.MAX_WARNING_DAYS, 3650)
        self.assertEqual(et.DEFAULT_MAX_RECORDS_PER_TENANT, 5000)
        self.assertEqual(et.HARD_MAX_RECORDS_PER_TENANT, 10000)
        self.assertEqual(et.MAX_LABEL_CHARS, 160)
        self.assertEqual(et.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(et.MAX_LIST_LIMIT, 500)
        self.assertEqual(et.MAX_LIST_OFFSET, 100000)
        self.assertEqual(et.REDACTED, '[REDACTED]')
        self.assertIn('not a real electrical test', et.LABEL_ONLY_NOTICE)
        self.assertIn('certification', et.LABEL_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', et.__doc__)
        self.assertIn('certification', et.__doc__)
        self.assertIn('regulatory compliance', et.__doc__)
        self.assertIs(et.ElectricalTestingRegistry,
                      et.PilotElectricalTestingRegistry)
        self.assertIs(et.PilotElectricalTestingStore,
                      et.PilotElectricalTestingRegistry)
        self.assertIs(et.ElectricalTestingStore,
                      et.PilotElectricalTestingRegistry)
        self.assertIs(et.PilotElectricalTestingRegistry.list_history,
                      et.PilotElectricalTestingRegistry.list_events)
        self.assertIs(et.PilotElectricalTestingRegistry.list_audit,
                      et.PilotElectricalTestingRegistry.list_events)
        self.assertIs(et.PilotElectricalTestingRegistry.rollups,
                      et.PilotElectricalTestingRegistry.rollup_records)
        for name in (
                'PilotElectricalTestingRegistry', 'ElectricalTestingRegistry',
                'PilotElectricalTestingStore', 'ElectricalTestingStore',
                'ElectricalTestingError', 'ElectricalTestingValidationError',
                'ElectricalTestingSecretError', 'ElectricalTestingPIIError',
                'ElectricalTestingNotFoundError',
                'ElectricalTestingConflictError',
                'ElectricalTestingStateError',
                'ElectricalTestingLimitError',
                'ElectricalTestingStorageError', 'evaluate_due_flags',
                'LABEL_ONLY_NOTICE'):
            self.assertIn(name, et.__all__)


class ElectricalTestingValidationTests(ElectricalTestingBase):
    def test_labels_pii_secret_dates_warning_actor_bounds_no_mutation(self):
        bad_labels = (
            None, '', '   ', 'bad@email.test', 'http://example.test',
            '+61400000000', '1234567890', 'a' * 161, 7, True, ['label'],
            {'label': 'x'}, 'bad\nlabel', SECRET_LABEL,
            'token=' + SECRET_SENTINEL)
        for field in ('asset_label', 'equipment_type_label', 'site_label',
                      'test_type_label', 'tag_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            et.ElectricalTestingValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(
            bad for bad in bad_labels if bad != 'a' * 161)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(et.ElectricalTestingSecretError) as caught:
            self.create(TENANT_C, site_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        with self.assertRaises(et.ElectricalTestingPIIError) as caught:
            self.create(TENANT_C, tag_label='person@example.test')
        self.assertEqual(
            str(caught.exception),
            'tag_label must not contain personal or contact-like values')
        # Actor: invalid rejected; secret/PII-like actor redacted.
        for bad_actor in (3, [], '', '   ', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        redacted = self.create(
            TENANT_C, asset_label='asset_redacted', tag_label='tag_redacted',
            actor='operator ' + SECRET_LABEL)
        self.assertEqual(redacted['created_by'], et.REDACTED)
        self.assertEqual(redacted['updated_by'], et.REDACTED)
        redacted_pii = self.create(
            TENANT_C, asset_label='asset_redacted_pii',
            tag_label='tag_redacted_pii', actor='person@example.test')
        self.assertEqual(redacted_pii['created_by'], et.REDACTED)
        event_last = self.registry.list_events(
            TENANT_C, record_id=redacted_pii['record_id'])['items'][0]
        self.assertEqual(event_last['actor'], et.REDACTED)
        # Date strict YYYY-MM-DD/date.
        for bad_date in (
                None, '', '2026-2-3', '2026-02-30', '2026-12-22T00:00:00Z',
                datetime(2026, 12, 22, 0, 0), 3, True, [], SECRET_SENTINEL):
            with self.subTest(date=repr(bad_date)):
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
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
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
                    self.create(TENANT_C, warning_window_days=bad_warning)
                self.assertEqual(
                    str(caught.exception),
                    'warning_window_days must be an integer from 0 to 3650')
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.create(TENANT_C, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' elt_x', 'elt_bad', 'elt_' + 'g' * 24,
                       'elt_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.create(TENANT_C, record_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_records(TENANT_C)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        # Boundaries accepted.
        boundary = self.create(
            tenant=TENANT_C, asset_label='A' * 160,
            equipment_type_label='E' * 160, site_label='S' * 160,
            test_type_label='T' * 160, tag_label='G' * 160,
            inspection_due_date=date(2026, 12, 25),
            warning_window_days=3650, actor='a' * 254,
            record_id='elt_' + 'b' * 24, at=BASE.timestamp())
        self.assertEqual(boundary['asset_label'], 'A' * 160)
        self.assertEqual(boundary['equipment_type_label'], 'E' * 160)
        self.assertEqual(boundary['site_label'], 'S' * 160)
        self.assertEqual(boundary['test_type_label'], 'T' * 160)
        self.assertEqual(boundary['tag_label'], 'G' * 160)
        self.assertEqual(boundary['warning_window_days'], 3650)
        self.assertEqual(boundary['created_by'], 'a' * 254)
        self.assertEqual(boundary['created_at'], iso(BASE))
        tiny = self.create(
            tenant=TENANT_C, asset_label='asset_tiny', tag_label='tag_tiny',
            inspection_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(tiny['warning_window_days'], 0)
        self.assertIs(tiny['is_in_warning_window'], True)
        self.assertIs(tiny['is_due'], True)
        self.assertEqual(self.registry.list_records(TENANT_C)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 4)
        with self.assertRaises(TypeError):
            self.registry.get_record(
                TENANT_C, boundary['record_id'], live_gps=True)


class ElectricalTestingDueLifecycleTests(ElectricalTestingBase):
    def test_due_flags_boundaries_clock_lifecycle_audit_and_denials(self):
        today = self.create(
            asset_label='due_today', site_label='site_flags',
            inspection_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(today['days_until_due'], 0)
        self.assertIs(today['is_in_warning_window'], True)
        self.assertIs(today['is_due'], True)
        self.assertIs(today['is_overdue'], False)
        tomorrow = self.create(
            asset_label='due_tomorrow', site_label='site_flags',
            inspection_due_date='2026-12-23', warning_window_days=0)
        self.assertEqual(tomorrow['days_until_due'], 1)
        self.assertIs(tomorrow['is_in_warning_window'], False)
        self.assertIs(tomorrow['is_due'], False)
        self.assertIs(tomorrow['is_overdue'], False)
        in_three = self.create(
            asset_label='in_three', site_label='site_flags',
            inspection_due_date='2026-12-25', warning_window_days=3)
        self.assertIs(in_three['is_in_warning_window'], True)
        self.assertIs(in_three['is_due'], True)
        in_four = self.create(
            asset_label='in_four', site_label='site_flags',
            inspection_due_date='2026-12-26', warning_window_days=3)
        self.assertIs(in_four['is_in_warning_window'], False)
        self.assertIs(in_four['is_due'], False)
        yesterday = self.create(
            asset_label='yesterday', site_label='site_flags',
            inspection_due_date='2026-12-21', warning_window_days=3)
        self.assertEqual(yesterday['days_until_due'], -1)
        self.assertIs(yesterday['is_overdue'], True)
        self.assertIs(yesterday['is_in_warning_window'], False)
        self.assertIs(yesterday['is_due'], True)
        closed_record = self.create(
            asset_label='closed_past2', site_label='site_flags',
            inspection_due_date='2026-12-20', warning_window_days=5)
        closed = self.registry.close_record(
            TENANT_A, closed_record['record_id'], at=BASE)
        self.assertIs(closed['is_closed'], True)
        self.assertEqual(closed['days_until_due'], -2)
        self.assertIs(closed['is_overdue'], False)
        self.assertIs(closed['is_in_warning_window'], False)
        self.assertIs(closed['is_due'], False)
        tagged_due = self.create(
            asset_label='tagged_past', site_label='site_flags',
            inspection_due_date='2026-12-21', warning_window_days=0)
        self.registry.mark_tested(TENANT_A, tagged_due['record_id'], at=BASE)
        tagged = self.registry.mark_tagged(
            TENANT_A, tagged_due['record_id'], at=BASE)
        self.assertIs(tagged['is_tagged'], True)
        self.assertIs(tagged['is_overdue'], True)
        # Pure helper and explicit-at/injected-clock evaluation.
        self.assertEqual(et.evaluate_due_flags(
            'recorded', '2026-12-22', 0, '2026-12-22'), {
                'inspection_due_date': '2026-12-22',
                'warning_window_days': 0, 'as_of_date': '2026-12-22',
                'is_active': True, 'days_until_due': 0,
                'is_in_warning_window': True, 'is_due': True,
                'is_overdue': False})
        next_day = self.registry.get_record(
            TENANT_A, today['record_id'],
            at='2026-12-23T08:00:00+08:00')
        self.assertEqual(next_day['evaluated_at'],
                         iso(datetime(2026, 12, 23, tzinfo=timezone.utc)))
        self.assertEqual(next_day['evaluated_date'], '2026-12-23')
        self.assertEqual(next_day['days_until_due'], -1)
        self.assertIs(next_day['is_overdue'], True)
        self.clock.now = BASE + timedelta(days=2)
        later = self.registry.get_record(TENANT_A, today['record_id'])
        self.assertEqual(later['days_until_due'], -2)
        self.assertIs(later['is_overdue'], True)
        self.clock.now = BASE
        # Lifecycle: recorded -> tested -> tagged -> closed.
        plan = self.create(
            asset_label='lifecycle', site_label='site_lifecycle')
        rid = plan['record_id']
        tested = self.registry.mark_tested(
            TENANT_A, rid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(tested['status'], 'tested')
        self.assertEqual(tested['revision'], 2)
        self.assertIs(tested['is_tested'], True)
        self.assertIs(tested['is_recorded'], False)
        self.assertEqual(tested['updated_by'], ACTOR_TWO)
        self.assertEqual(tested['created_by'], ACTOR)
        self.assertEqual(tested['status_changed_at'], iso(BASE))
        before = self.registry.get_record(TENANT_A, rid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(et.ElectricalTestingStateError) as caught:
            self.registry.mark_tagged(
                TENANT_A, rid, at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Electrical testing update time cannot precede the previous update')
        self.assertEqual(self.registry.get_record(TENANT_A, rid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.clock.now = BASE + timedelta(hours=1)
        tagged = self.registry.mark_tagged(TENANT_A, rid, actor=ACTOR_THREE)
        self.assertEqual(tagged['status'], 'tagged')
        self.assertEqual(tagged['revision'], 3)
        self.assertEqual(tagged['updated_at'], iso(BASE + timedelta(hours=1)))
        self.clock.now = BASE + timedelta(hours=1)
        closed_now = self.registry.close_record(TENANT_A, rid, actor=ACTOR_TWO)
        self.assertEqual(closed_now['status'], 'closed')
        self.assertEqual(closed_now['revision'], 4)
        self.assertIs(closed_now['is_closed'], True)
        self.assertIs(closed_now['is_tagged'], False)
        events = self.registry.list_events(TENANT_A, record_id=rid)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['action'] for item in events['items']], [
            'created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'recorded', 'to_status': 'tested', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'tested', 'to_status': 'tagged', 'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'tagged', 'to_status': 'closed', 'revision': 4})
        for target in et.STATUSES:
            with self.assertRaises(et.ElectricalTestingStateError) as caught:
                self.registry.update_status(
                    TENANT_A, rid, target, at=BASE + timedelta(hours=2))
            self.assertEqual(
                str(caught.exception),
                'Invalid electrical testing record status transition')
        # Direct recorded->closed and tested->closed legal.
        self.clock.now = BASE
        p2 = self.create(asset_label='direct_closed')
        direct = self.registry.close_record(
            TENANT_A, p2['record_id'], at=BASE)
        self.assertEqual(direct['status'], 'closed')
        self.assertEqual(direct['revision'], 2)
        p3 = self.create(asset_label='tested_closed')
        self.registry.mark_tested(TENANT_A, p3['record_id'], at=BASE)
        self.registry.close_record(TENANT_A, p3['record_id'], at=BASE)
        # Illegal transitions from each state.
        p4 = self.create(asset_label='illegal')
        fid = p4['record_id']
        for target in ('recorded', 'tagged'):
            with self.assertRaises(et.ElectricalTestingStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.mark_tested(TENANT_A, fid, at=BASE)
        for target in ('recorded', 'tested'):
            with self.assertRaises(et.ElectricalTestingStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.mark_tagged(TENANT_A, fid, at=BASE)
        for target in ('recorded', 'tested', 'tagged'):
            with self.assertRaises(et.ElectricalTestingStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        # Foreign/missing generic not-found no mutation/event leak.
        missing = 'elt_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(et.ElectricalTestingNotFoundError) as caught:
                self.registry.mark_tested(tenant, target, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Electrical testing record not found')
            with self.assertRaises(et.ElectricalTestingNotFoundError):
                self.registry.close_record(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        for bad_status in (None, '', 'pass', 'tagged ', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.registry.close_record(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.registry.close_record(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_record(
            TENANT_A, fid)['status'], 'tagged')


class ElectricalTestingQueryRollupTests(ElectricalTestingBase):
    def test_list_filters_due_history_rollups_pagination_validation(self):
        r1 = self.create(
            asset_label='asset_b', equipment_type_label='pump_a',
            site_label='site_alpha', test_type_label='visual',
            tag_label='tag_1', inspection_due_date='2026-12-20',
            warning_window_days=3, record_id='elt_' + '0' * 23 + '1')
        r2 = self.create(
            asset_label='asset_a', equipment_type_label='pump_a',
            site_label='site_alpha', test_type_label='visual',
            tag_label='tag_2', inspection_due_date='2026-12-23',
            warning_window_days=1, record_id='elt_' + '0' * 23 + '2')
        r3 = self.create(
            asset_label='asset_c', equipment_type_label='pump_b',
            site_label='site_bravo', test_type_label='insulation',
            tag_label='tag_3', inspection_due_date='2026-12-22',
            warning_window_days=0, record_id='elt_' + '0' * 23 + '3')
        r4 = self.create(
            asset_label='asset_d', equipment_type_label='pump_b',
            site_label='site_bravo', test_type_label='insulation',
            tag_label='tag_4', inspection_due_date='2026-12-21',
            warning_window_days=5, record_id='elt_' + '0' * 23 + '4')
        r5 = self.create(
            asset_label='asset_e', equipment_type_label='fan_a',
            site_label='site_alpha', test_type_label='visual',
            tag_label='tag_5', inspection_due_date='2026-12-24',
            warning_window_days=2, record_id='elt_' + '0' * 23 + '5')
        r6 = self.create(
            asset_label='asset_f', equipment_type_label='pump_b',
            site_label='site_bravo', test_type_label='visual',
            tag_label='tag_6', inspection_due_date='2026-12-22',
            warning_window_days=30, record_id='elt_' + '0' * 23 + '0')
        self.registry.mark_tested(TENANT_A, r1['record_id'], at=BASE)
        self.registry.close_record(TENANT_A, r4['record_id'], at=BASE)
        self.registry.mark_tested(TENANT_A, r5['record_id'], at=BASE)
        self.registry.mark_tagged(TENANT_A, r5['record_id'], at=BASE)
        listed = self.registry.list_records(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        self.assertEqual(listed['count'], 6)
        self.assertEqual(
            [item['record_id'] for item in listed['items']],
            [r6['record_id'], r1['record_id'], r2['record_id'],
             r3['record_id'], r4['record_id'], r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, status='recorded')['items']],
            [r6['record_id'], r2['record_id'], r3['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, status='tested')['items']],
            [r1['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, status='tagged')['items']],
            [r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, status='closed')['items']],
            [r4['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, site_label='SITE_ALPHA')['items']],
            [r1['record_id'], r2['record_id'], r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, equipment_type_label='PUMP_A')['items']],
            [r1['record_id'], r2['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, test_type_label='INSULATION')['items']],
            [r3['record_id'], r4['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, tag_label='TAG_6')['items']],
            [r6['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, due=True)['items']],
            [r6['record_id'], r1['record_id'], r2['record_id'],
             r3['record_id'], r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, due=False)['items']],
            [r4['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, overdue=True)['items']],
            [r1['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, overdue=False)['items']],
            [r6['record_id'], r2['record_id'], r3['record_id'],
             r4['record_id'], r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, limit=2, offset=0)['items']],
            [r6['record_id'], r1['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.list_records(
                TENANT_A, limit=2, offset=2)['items']],
            [r2['record_id'], r3['record_id']])
        self.assertEqual(self.registry.list_records(
            TENANT_A, limit=2, offset=10)['count'], 0)
        # Due/overdue queries ordered due date then id.
        due = self.registry.due_records(TENANT_A)
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(due['count'], 5)
        self.assertEqual(
            [item['record_id'] for item in due['items']],
            [r1['record_id'], r6['record_id'], r3['record_id'],
             r2['record_id'], r5['record_id']])
        upcoming = self.registry.due_records(
            TENANT_A, include_overdue=False)
        self.assertIs(upcoming['include_overdue'], False)
        self.assertEqual(
            [item['record_id'] for item in upcoming['items']],
            [r6['record_id'], r3['record_id'], r2['record_id'],
             r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.due_records(
                TENANT_A, site_label='site_alpha')['items']],
            [r1['record_id'], r2['record_id'], r5['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.due_records(
                TENANT_A, status='recorded')['items']],
            [r6['record_id'], r3['record_id'], r2['record_id']])
        self.assertEqual(
            [item['record_id'] for item in self.registry.due_records(
                TENANT_A, limit=2, offset=1)['items']],
            [r6['record_id'], r3['record_id']])
        self.assertEqual(
            [item['record_id'] for item in
             self.registry.overdue_records(TENANT_A)['items']],
            [r1['record_id']])
        # Events chronological/filter/pagination.
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 10)
        event_ids = [item['event_id'] for item in all_events['items']]
        self.assertEqual(event_ids, list(range(1, 11)))
        self.assertEqual([item['action'] for item in all_events['items']], [
            'created', 'created', 'created', 'created', 'created', 'created',
            'status_changed', 'status_changed', 'status_changed',
            'status_changed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, record_id=r5['record_id'])['count'], 3)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created')['count'], 6)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 4)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']],
            [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, record_id='elt_' + 'f' * 24)['count'], 0)
        # Site/equipment/test-type/status rollups.
        site_rollup = self.registry.site_rollup(TENANT_A)
        self.assertEqual(site_rollup['group_by'], 'site')
        self.assertEqual(site_rollup['total_records'], 6)
        self.assertEqual(site_rollup['due_count'], 5)
        self.assertEqual(site_rollup['overdue_count'], 1)
        self.assertEqual(site_rollup['due_soon_count'], 4)
        self.assertEqual(site_rollup['status_counts'], {
            'recorded': 3, 'tested': 1, 'tagged': 1, 'closed': 1})
        alpha, bravo = site_rollup['groups']
        self.assertEqual(alpha, {
            'group_key': 'site_alpha', 'label': 'site_alpha',
            'record_count': 3, 'active_count': 3, 'recorded_count': 1,
            'tested_count': 1, 'tagged_count': 1, 'closed_count': 0,
            'due_count': 3, 'overdue_count': 1, 'due_soon_count': 2})
        self.assertEqual(bravo, {
            'group_key': 'site_bravo', 'label': 'site_bravo',
            'record_count': 3, 'active_count': 2, 'recorded_count': 2,
            'tested_count': 0, 'tagged_count': 0, 'closed_count': 1,
            'due_count': 2, 'overdue_count': 0, 'due_soon_count': 2})
        equip_rollup = self.registry.equipment_type_rollup(TENANT_A)
        self.assertEqual(equip_rollup['group_by'], 'equipment_type')
        self.assertEqual(
            [g['group_key'] for g in equip_rollup['groups']],
            ['fan_a', 'pump_a', 'pump_b'])
        self.assertEqual(equip_rollup['groups'][0], {
            'group_key': 'fan_a', 'label': 'fan_a', 'record_count': 1,
            'active_count': 1, 'recorded_count': 0, 'tested_count': 0,
            'tagged_count': 1, 'closed_count': 0, 'due_count': 1,
            'overdue_count': 0, 'due_soon_count': 1})
        self.assertEqual(equip_rollup['groups'][1]['overdue_count'], 1)
        self.assertEqual(equip_rollup['groups'][2]['closed_count'], 1)
        test_rollup = self.registry.test_type_rollup(TENANT_A)
        self.assertEqual(
            [g['group_key'] for g in test_rollup['groups']],
            ['insulation', 'visual'])
        self.assertEqual(test_rollup['groups'][0]['record_count'], 2)
        self.assertEqual(test_rollup['groups'][0]['closed_count'], 1)
        self.assertEqual(test_rollup['groups'][1]['record_count'], 4)
        self.assertEqual(test_rollup['groups'][1]['due_count'], 4)
        self.assertEqual(test_rollup['groups'][1]['overdue_count'], 1)
        status_rollup = self.registry.status_rollup(TENANT_A)
        self.assertEqual(
            [g['group_key'] for g in status_rollup['groups']],
            ['recorded', 'tested', 'tagged', 'closed'])
        self.assertEqual(status_rollup['groups'][0]['record_count'], 3)
        self.assertEqual(status_rollup['groups'][0]['due_soon_count'], 3)
        self.assertEqual(status_rollup['groups'][1]['overdue_count'], 1)
        self.assertEqual(status_rollup['groups'][2]['due_soon_count'], 1)
        self.assertEqual(status_rollup['groups'][3]['active_count'], 0)
        self.assertEqual(status_rollup['groups'][3]['due_count'], 0)
        self.assertEqual(self.registry.rollups(TENANT_A, group_by='site'),
                         site_rollup)
        filtered = self.registry.rollup_records(
            TENANT_A, group_by='site', status='recorded')
        self.assertEqual(filtered['total_records'], 3)
        self.assertEqual(filtered['status_counts']['recorded'], 3)
        self.assertEqual(
            [g['group_key'] for g in filtered['groups']],
            ['site_alpha', 'site_bravo'])
        self.assertEqual(filtered['groups'][1]['record_count'], 2)
        empty = self.registry.rollup_records(TENANT_C)
        self.assertEqual(empty['total_records'], 0)
        self.assertEqual(empty['groups'], [])
        self.assertEqual(empty['group_count'], 0)
        self.assertEqual(empty['status_counts'], {
            'recorded': 0, 'tested': 0, 'tagged': 0, 'closed': 0})
        # Invalid queries/events/rollups fixed secret-free.
        for kwargs in (
                {'status': 'pass'}, {'status': True},
                {'site_label': 'bad@email.test'}, {'site_label': SECRET_LABEL},
                {'equipment_type_label': 'bad@email.test'},
                {'test_type_label': ''}, {'tag_label': 'a' * 161},
                {'due': 1}, {'overdue': 'yes'},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
                    self.registry.list_records(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'include_overdue': 1}, {'site_label': 'bad@email.test'},
                {'equipment_type_label': SECRET_LABEL},
                {'status': 'bad'}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(due=kwargs):
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
                    self.registry.due_records(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'group_by': 'day'}, {'group_by': None}, {'group_by': 3},
                {'site_label': 'bad@email.test'}, {'status': 'bad'},
                {'equipment_type_label': SECRET_LABEL},
                {'test_type_label': 'a' * 161}):
            with self.subTest(rollup=kwargs):
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
                    self.registry.rollup_records(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'record_id': 'bad id'}, {'record_id': 'elt_bad'},
                {'record_id': 'elt_' + 'g' * 24},
                {'record_id': SECRET_SENTINEL},
                {'action': 'pass'}, {'action': 'created '}, {'action': 3},
                {'action': True}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(events=kwargs):
                with self.assertRaises(
                        et.ElectricalTestingValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' elt_x', 'elt_bad', 'elt_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(et.ElectricalTestingValidationError) as caught:
                self.registry.get_record(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)


class ElectricalTestingIsolationPersistenceTests(ElectricalTestingBase):
    def test_strict_tenant_isolation_same_ids_labels_events_rollups(self):
        fixed_id = 'elt_' + '1' * 24
        a = self.create(
            TENANT_A, record_id=fixed_id, actor=ACTOR,
            inspection_due_date='2026-12-24', warning_window_days=3)
        b = self.create(
            TENANT_B, record_id=fixed_id, actor=ACTOR_TWO,
            asset_label='synthetic_pump_1', equipment_type_label='pump_motor',
            site_label='site_alpha', test_type_label='visual_inspection',
            tag_label='tag_alpha', inspection_due_date='2026-12-24',
            warning_window_days=3)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.get_record(TENANT_A, fixed_id), a)
        self.assertEqual(self.registry.get_record(TENANT_B, fixed_id), b)
        updated_a = self.registry.mark_tested(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'tested')
        self.assertEqual(
            self.registry.get_record(TENANT_B, fixed_id)['status'],
            'recorded')
        self.assertEqual(self.registry.list_records(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_records(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.due_records(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.due_records(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        roll_a = self.registry.site_rollup(TENANT_A)
        roll_b = self.registry.site_rollup(TENANT_B)
        self.assertEqual(roll_a['status_counts']['tested'], 1)
        self.assertEqual(roll_b['status_counts']['recorded'], 1)
        self.assertIsNone(self.registry.get_record(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_records(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.due_records(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.site_rollup(TENANT_C)['groups'], [])
        for method in ('mark_tested', 'mark_tagged', 'close_record'):
            with self.assertRaises(et.ElectricalTestingNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Electrical testing record not found')
        before_b = self.registry.list_events(TENANT_B)
        with self.assertRaises(et.ElectricalTestingConflictError) as caught:
            self.create(TENANT_B, record_id=fixed_id)
        self.assertEqual(
            str(caught.exception), 'Electrical testing record already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_b)

    def test_private_persistence_triggers_schema_memory_clock_generator_ast(self):
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'electrical.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'elt_' + '2' * 24

        def fixed_generator(prefix):
            return fixed

        registry = et.PilotElectricalTestingRegistry(
            path, now=clock, id_generator=fixed_generator)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            record = registry.create_record(
                TENANT_A, **base_record_kwargs())
            self.assertEqual(record['record_id'], fixed)
            tested = registry.mark_tested(TENANT_A, fixed, at=BASE)
            self.assertEqual(tested['status'], 'tested')
            before_records = registry.list_records(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            # Exhausted fixed generator retries then fails without writes.
            with self.assertRaises(et.ElectricalTestingStorageError) as caught:
                registry.create_record(
                    TENANT_A, **base_record_kwargs(asset_label='asset_second'))
            self.assertEqual(
                str(caught.exception),
                'Could not allocate electrical testing id')
            self.assertEqual(registry.list_records(TENANT_A), before_records)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with et.PilotElectricalTestingRegistry(
                path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, et.ElectricalTestingRegistry)
            self.assertIsInstance(reopened, et.ElectricalTestingStore)
            self.assertEqual(reopened.get_record(TENANT_A, fixed), tested)
            self.assertEqual(reopened.list_records(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_record(TENANT_A, fixed),
                    lambda: reopened.list_records(TENANT_A),
                    lambda: reopened.due_records(TENANT_A),
                    lambda: reopened.overdue_records(TENANT_A),
                    lambda: reopened.site_rollup(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.create_record(
                        TENANT_A, **base_record_kwargs()),
                    lambda: reopened.update_status(
                        TENANT_A, fixed, 'tagged', at=BASE)):
                with self.assertRaises(
                        et.ElectricalTestingStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Electrical testing registry storage unavailable')
        # Schema columns, no extra tables, raw bytes, triggers.
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                et.RECORDS_TABLE, et.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[et.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[et.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'compliance',
                'certification', 'licence', 'medical', 'price', 'pricing',
                'cost', 'currency', 'gps', 'telematics', 'device', 'provider',
                'url', 'tracking', 'notes', 'description', 'title',
                'free_text', 'password', 'secret', 'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            update_base = 'UPDATE ' + et.RECORDS_TABLE + ' SET '
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + et.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND record_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='tagged', revision=revision+1,"
                " updated_at='2026-12-22T01:00:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T01:00:00.000000+00:00'")
            illegal_updates = (
                (update_base + "asset_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "asset_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "equipment_type_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "equipment_type_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "test_type_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "test_type_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "tag_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "inspection_due_date='2027-01-01',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + 'warning_window_days=99,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "status='recorded', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "status='tagged', revision=revision+2,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND record_id=?'),
                (update_base + "status='tagged', revision=revision+1,"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND record_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + et.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + et.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT asset_label, equipment_type_label, site_label,'
                ' test_type_label, tag_label, inspection_due_date,'
                ' warning_window_days, status, revision FROM '
                + et.RECORDS_TABLE
                + ' WHERE tenant_id=? AND record_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row, (
                'synthetic_pump_1', 'pump_motor', 'site_alpha',
                'visual_inspection', 'tag_alpha', '2026-12-25', 3,
                'tested', 2))
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + et.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'phone', b'price', b'customer', b'telematics',
                       b'certification', b'compliance', b'medical',
                       b'free_text'):
            self.assertNotIn(marker, raw)
        # Memory context manager, aliases and closed-store refusals.
        with et.PilotElectricalTestingRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, et.ElectricalTestingStore)
            created = memory.create_record(TENANT_A, **base_record_kwargs())
            done = memory.close_record(
                TENANT_A, created['record_id'], at=BASE)
            self.assertEqual(done['status'], 'closed')
        for call in (
                lambda: memory.get_record(TENANT_A, created['record_id']),
                lambda: memory.list_records(TENANT_A),
                lambda: memory.due_records(TENANT_A),
                lambda: memory.site_rollup(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_record(
                    TENANT_A, **base_record_kwargs()),
                lambda: memory.update_status(
                    TENANT_A, created['record_id'], 'tested', at=BASE)):
            with self.assertRaises(
                    et.ElectricalTestingStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Electrical testing registry storage unavailable')
        # Per-tenant cap enforced transactionally with no extra writes.
        with et.PilotElectricalTestingRegistry(
                ':memory:', now=MutableClock(BASE),
                max_records_per_tenant=1) as capped:
            first = capped.create_record(
                TENANT_A, **base_record_kwargs())
            with self.assertRaises(et.ElectricalTestingLimitError) as caught:
                capped.create_record(
                    TENANT_A, **base_record_kwargs(asset_label='asset_two'))
            self.assertEqual(
                str(caught.exception),
                'Electrical testing record limit reached for this tenant')
            self.assertEqual(capped.list_records(TENANT_A)['count'], 1)
            self.assertEqual(capped.list_events(TENANT_A)['count'], 1)
            self.assertEqual(capped.get_record(
                TENANT_A, first['record_id']), first)
            # Different tenant has independent cap.
            other = capped.create_record(
                TENANT_B, **base_record_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        # Init/runtime clock, generator, quota and path failures.
        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    et.ElectricalTestingValidationError) as caught:
                et.PilotElectricalTestingRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(
                    et.ElectricalTestingValidationError) as caught:
                et.PilotElectricalTestingRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_cap in (0, 10001, True, False, '5', 1.0):
            with self.assertRaises(
                    et.ElectricalTestingValidationError) as caught:
                et.PilotElectricalTestingRegistry(
                    ':memory:', now=lambda: BASE,
                    max_records_per_tenant=bad_cap)
            self.assertIn('max_records_per_tenant', str(caught.exception))
        with self.assertRaises(
                et.ElectricalTestingValidationError) as caught:
            et.PilotElectricalTestingRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(
                et.ElectricalTestingValidationError) as caught:
            et.PilotElectricalTestingRegistry(
                self.root / 'x' / 'y', now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(
                et.ElectricalTestingStorageError) as caught:
            et.PilotElectricalTestingRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Electrical testing registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(et.ElectricalTestingStorageError):
            et.PilotElectricalTestingRegistry(link)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = et.PilotElectricalTestingRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(et.ElectricalTestingError) as caught:
                    reg.create_record(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Electrical testing clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'elt_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            reg = et.PilotElectricalTestingRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(et.ElectricalTestingError) as caught:
                    reg.create_record(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Electrical testing id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        # AST import guard: stdlib + prepare_private_sqlite only.
        source_path = Path(et.__file__)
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
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden_module in (
                'weather', 'urllib', 'http', 'requests', 'socket',
                'subprocess', 'geospatial', 'mapped_route',
                'pilot_energy_isolation', 'pilot_rigging',
                'pilot_lifting_equipment', 'pilot_excavations',
                'pilot_hot_work_permits', 'pilot_confined_spaces',
                'pilot_scaffolding', 'pilot_cranes', 'pilot_inspections'):
            self.assertNotIn(forbidden_module, imported)
        # Error hierarchy/status/code and public honesty/forbidden scan.
        for error_type in (
                et.ElectricalTestingValidationError,
                et.ElectricalTestingSecretError,
                et.ElectricalTestingPIIError,
                et.ElectricalTestingNotFoundError,
                et.ElectricalTestingConflictError,
                et.ElectricalTestingStateError,
                et.ElectricalTestingLimitError,
                et.ElectricalTestingStorageError):
            self.assertTrue(issubclass(error_type, et.ElectricalTestingError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(
            et.ElectricalTestingSecretError,
            et.ElectricalTestingValidationError))
        self.assertTrue(issubclass(
            et.ElectricalTestingPIIError,
            et.ElectricalTestingValidationError))
        public_record = self.create()
        rid = public_record['record_id']
        updated = self.registry.mark_tested(TENANT_A, rid, at=BASE)
        for payload in (public_record, updated,
                        self.registry.list_records(TENANT_A),
                        self.registry.due_records(TENANT_A),
                        self.registry.site_rollup(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(public_record['labels_only'], True)
        self.assertIs(public_record['real_electrical_test_verified'], False)
        self.assertIs(public_record['test_performed'], False)
        self.assertIs(public_record['tag_verified'], False)
        self.assertIs(public_record['certification_claimed'], False)
        self.assertIs(public_record['safety_approval_claimed'], False)
        self.assertIs(public_record['regulatory_compliance_claimed'], False)
        self.assertIs(public_record['live_monitoring_feed'], False)
        self.assertEqual(public_record['external_calls'], 0)
        self.assertEqual(public_record['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', et.__doc__)
        self.assertIn('certification', et.__doc__)
        self.assertIn('regulatory compliance', et.__doc__)
        self.assertIn('electrical', et.__doc__)


if __name__ == '__main__':
    unittest.main()

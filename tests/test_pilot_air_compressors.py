"""A432 deterministic synthetic tests for pilot air compressor registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/dates only. No real air compressors, service/
inspection/fit-test/certification/safety/compliance claims, telemetry, GPS,
provider/network/email/deployment calls, customers, prices or secrets are used.
Proves compressor record validation, labels_only honesty, deterministic due/
overdue flags, legal lifecycle with retired terminal, caller-supplied run-hours
label history, list/filter/pagination, due/history queries, deterministic
rollups, strict tenant isolation, private persistence/triggers and secret/PII-
free errors.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_air_compressors as ac

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a432_alpha'
TENANT_B = 'ten_a432_bravo'
TENANT_C = 'ten_a432_charlie'
ACTOR = 'synthetic-admin-a432'
ACTOR_TWO = 'synthetic-operator-a432'
ACTOR_THREE = 'synthetic-auditor-a432'
SECRET_SENTINEL = 'SYNTHETIC-A432-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
RECORD_KEYS = {
    'compressor_id', 'tenant_id', 'compressor_label', 'site_label',
    'capacity_label', 'service_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_maintenance', 'is_retired', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window', 'is_due',
    'is_overdue', 'run_hours_count', 'latest_run_hours_label', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'maintenance_at', 'retired_at', 'revision', 'record_source',
    'labels_only', 'service_performed', 'real_service_verified',
    'certification_claimed', 'safety_compliance_claimed',
    'regulatory_compliance_claimed', 'live_monitoring_feed',
    'telemetry_connected', 'run_hours_verified', 'external_calls',
}
RUN_HOURS_KEYS = {
    'run_hours_id', 'tenant_id', 'compressor_id', 'run_hours_label',
    'recorded_at', 'recorded_by', 'record_source', 'labels_only',
    'run_hours_verified', 'telemetry_connected', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'compressor_id', 'action', 'actor', 'at',
    'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'compressor_id', 'compressor_label', 'compressor_key',
    'site_label', 'site_key', 'capacity_label', 'capacity_key',
    'service_due_date', 'warning_window_days', 'status', 'revision',
    'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_at', 'maintenance_at', 'retired_at',
}
RUN_HOURS_COLUMNS = {
    'run_hours_id', 'tenant_id', 'compressor_id', 'run_hours_label',
    'run_hours_key', 'recorded_at', 'recorded_by',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'compressor_id', 'action', 'actor', 'at',
    'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'certification',
    'medical', 'fit_test', 'price', 'pricing', 'cost', 'currency', 'notes',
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
        'compressor_label': 'synthetic_compressor_1',
        'site_label': 'site_alpha',
        'capacity_label': 'capacity_500cfm',
        'service_due_date': '2026-12-25',
        'warning_window_days': 3,
        'actor': ACTOR,
        'at': None,
        'compressor_id': None,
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


class AirCompressorBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'compressors.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = ac.PilotAirCompressorRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_compressor(
            tenant, **base_record_kwargs(**overrides))


class AirCompressorCreationTests(AirCompressorBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        record = self.create()
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'compressor_id': 'acp_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'compressor_label': 'synthetic_compressor_1',
            'site_label': 'site_alpha',
            'capacity_label': 'capacity_500cfm',
            'service_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'in_service',
            'is_in_service': True,
            'is_maintenance': False,
            'is_retired': False,
            'evaluated_at': iso(BASE),
            'evaluated_date': '2026-12-22',
            'days_until_due': 3,
            'is_in_warning_window': True,
            'is_due': True,
            'is_overdue': False,
            'run_hours_count': 0,
            'latest_run_hours_label': None,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'maintenance_at': None,
            'retired_at': None,
            'revision': 1,
            'record_source': ac.RECORD_SOURCE,
            'labels_only': True,
            'service_performed': False,
            'real_service_verified': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'telemetry_connected': False,
            'run_hours_verified': False,
            'external_calls': 0,
        })
        self.assertIs(record['labels_only'], True)
        for flag in (
                'service_performed', 'real_service_verified',
                'certification_claimed', 'safety_compliance_claimed',
                'regulatory_compliance_claimed', 'live_monitoring_feed',
                'telemetry_connected', 'run_hours_verified'):
            self.assertIs(record[flag], False)
        self.assertEqual(record['external_calls'], 0)
        gid = record['compressor_id']
        self.assertEqual(self.registry.get_compressor(TENANT_A, gid), record)
        self.assertIsNone(self.registry.get_compressor(
            TENANT_A, 'acp_' + 'f' * 24))
        listed = self.registry.list_compressors(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['items'], [record])
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        due = self.registry.due_compressors(TENANT_A)
        self.assertEqual(set(due), {
            'items', 'count', 'evaluated_at', 'evaluated_date',
            'include_overdue'})
        self.assertEqual(due['items'], [record])
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(self.registry.overdue_compressors(TENANT_A)['count'],
                         0)
        self.assertEqual(self.registry.list_run_hours(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.run_hours_history(TENANT_A),
                         {'items': [], 'count': 0})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['compressor_id'], gid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'compressor_label': 'synthetic_compressor_1',
            'site_label': 'site_alpha',
            'capacity_label': 'capacity_500cfm',
            'service_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'in_service',
            'revision': 1,
            'record_source': ac.RECORD_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, compressor_id=gid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        self.advance(seconds=5)
        second = self.registry.create_compressor(
            TENANT_A, compressor_label='  Synthetic Air compressor 2  ',
            site_label='  Site Bravo  ', capacity_label='  Capacity 1MVA  ',
            service_due_date=date(2026, 12, 30), actor=None,
            at=(BASE + timedelta(seconds=10)).timestamp(),
            compressor_id='acp_' + 'a' * 24)
        self.assertEqual(second['compressor_id'], 'acp_' + 'a' * 24)
        self.assertEqual(second['compressor_label'], 'Synthetic Air compressor 2')
        self.assertEqual(second['site_label'], 'Site Bravo')
        self.assertEqual(second['capacity_label'], 'Capacity 1MVA')
        self.assertEqual(second['warning_window_days'], 30)
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['created_at'],
                         iso(BASE + timedelta(seconds=10)))
        self.assertEqual(second['evaluated_at'],
                         iso(BASE + timedelta(seconds=10)))
        third = self.create(
            tenant=TENANT_C, compressor_label='air_compressor_charlie',
            site_label='site_charlie', capacity_label='capacity_100kva',
            service_due_date='2026-12-25', warning_window_days=0,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(third['created_at'], iso(BASE))
        self.assertEqual(third['evaluated_at'], iso(BASE))
        self.clock.now = BASE
        before_plans = self.registry.list_compressors(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(ac.AirCompressorConflictError) as caught:
            self.create(TENANT_A, compressor_id=second['compressor_id'])
        self.assertEqual(
            str(caught.exception), 'Air compressor record already exists')
        self.assertEqual(self.registry.list_compressors(TENANT_A), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        before_a = self.registry.list_events(TENANT_A)
        with self.assertRaises(ac.AirCompressorValidationError) as caught:
            self.registry.create_compressor(
                TENANT_A, **base_record_kwargs(), service_report='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        with self.assertRaises(ac.AirCompressorValidationError) as caught:
            self.registry.update_status(
                TENANT_A, gid, 'maintenance', telemetry_feed='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        self.assertEqual(self.registry.get_compressor(TENANT_A, gid), record)
        self.assertEqual(ac.RECORDS_TABLE, 'pilot_air_compressors')
        self.assertEqual(ac.RUN_HOURS_TABLE, 'pilot_air_compressor_run_hours')
        self.assertEqual(ac.EVENTS_TABLE, 'pilot_air_compressor_events')
        self.assertEqual(ac.COMPRESSOR_ID_PREFIX, 'acp_')
        self.assertEqual(ac.COMPRESSOR_ID_PATTERN, r'^acp_[0-9a-f]{24}$')
        self.assertEqual(ac.STATUSES, (
            'in_service', 'maintenance', 'retired'))
        self.assertEqual(ac.ACTIVE_STATUSES, ('in_service', 'maintenance'))
        self.assertEqual(ac.LEGAL_TRANSITIONS, {
            'in_service': ('maintenance', 'retired'),
            'maintenance': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(ac.EVENT_ACTIONS, (
            'created', 'status_changed', 'run_hours_recorded'))
        self.assertEqual(ac.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(ac.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(ac.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(ac.DEFAULT_MAX_COMPRESSORS_PER_TENANT, 5000)
        self.assertEqual(ac.HARD_MAX_COMPRESSORS_PER_TENANT, 20000)
        self.assertEqual(ac.MAX_LABEL_CHARS, 160)
        self.assertEqual(ac.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(ac.MAX_LIST_LIMIT, 500)
        self.assertEqual(ac.MAX_LIST_OFFSET, 100000)
        self.assertEqual(ac.REDACTED, '[REDACTED]')
        self.assertIn('not a real air compressor', ac.LABEL_ONLY_NOTICE)
        self.assertIn('certification', ac.LABEL_ONLY_NOTICE)
        self.assertIn('telemetry', ac.LABEL_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', ac.__doc__)
        self.assertIn('certification', ac.__doc__)
        self.assertIn('telemetry', ac.__doc__)
        self.assertIn('compliance', ac.__doc__)
        self.assertIs(ac.AirCompressorRegistry, ac.PilotAirCompressorRegistry)
        self.assertIs(ac.PilotAirCompressorStore, ac.PilotAirCompressorRegistry)
        self.assertIs(ac.AirCompressorStore, ac.PilotAirCompressorRegistry)
        self.assertIs(ac.PilotAirCompressorRegistry.list_history,
                      ac.PilotAirCompressorRegistry.list_events)
        self.assertIs(ac.PilotAirCompressorRegistry.list_audit,
                      ac.PilotAirCompressorRegistry.list_events)
        self.assertIs(ac.PilotAirCompressorRegistry.run_hours_history,
                      ac.PilotAirCompressorRegistry.list_run_hours)
        self.assertIs(
            ac.PilotAirCompressorRegistry.site_capacity_status_rollups,
            ac.PilotAirCompressorRegistry.rollups)
        for name in (
                'PilotAirCompressorRegistry', 'AirCompressorRegistry',
                'PilotAirCompressorStore', 'AirCompressorStore', 'AirCompressorError',
                'AirCompressorValidationError', 'AirCompressorSecretError',
                'AirCompressorPIIError', 'AirCompressorNotFoundError',
                'AirCompressorConflictError', 'AirCompressorStateError',
                'AirCompressorLimitError', 'AirCompressorStorageError',
                'evaluate_due_flags', 'LABEL_ONLY_NOTICE'):
            self.assertIn(name, ac.__all__)


class AirCompressorValidationTests(AirCompressorBase):
    def test_labels_pii_secret_dates_warning_run_hours_bounds_no_mutation(self):
        bad_labels = (
            None, '', '   ', 'bad@email.test', 'http://example.test',
            '+61400000000', '1234567890', 'a' * 161, 7, True, ['label'],
            {'label': 'x'}, 'bad\nlabel', SECRET_LABEL,
            'token=' + SECRET_SENTINEL)
        for field in ('compressor_label', 'site_label', 'capacity_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            ac.AirCompressorValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(bad for bad in bad_labels if bad != 'a' * 161)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ac.AirCompressorSecretError) as caught:
            self.create(TENANT_C, site_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        with self.assertRaises(ac.AirCompressorPIIError) as caught:
            self.create(TENANT_C, compressor_label='person@example.test')
        self.assertEqual(
            str(caught.exception),
            'compressor_label must not contain personal or contact-like values')
        for bad_actor in (3, [], '', '   ', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        redacted = self.create(
            TENANT_C, compressor_label='acp_redacted',
            site_label='site_redacted', capacity_label='capacity_redacted',
            actor='operator ' + SECRET_LABEL)
        self.assertEqual(redacted['created_by'], ac.REDACTED)
        self.assertEqual(redacted['updated_by'], ac.REDACTED)
        redacted_pii = self.create(
            TENANT_C, compressor_label='acp_redacted_pii',
            site_label='site_redacted_pii',
            capacity_label='capacity_redacted_pii',
            actor='operator@example.test')
        self.assertEqual(redacted_pii['created_by'], ac.REDACTED)
        self.assertEqual(self.registry.list_events(
            TENANT_C, compressor_id=redacted_pii['compressor_id']
        )['items'][0]['actor'], ac.REDACTED)
        for bad_date in (
                None, '', '2026-2-3', '2026-02-30', '2026-12-22T00:00:00Z',
                datetime(2026, 12, 22, 0, 0), 3, True, [], SECRET_SENTINEL):
            with self.subTest(date=repr(bad_date)):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.create(TENANT_C, service_due_date=bad_date)
                self.assertEqual(
                    str(caught.exception),
                    'service_due_date must be a valid UTC date in '
                    'YYYY-MM-DD format')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_warning in (None, -1, 3651, 1.0, True, False, '30', [],
                            float('nan'), SECRET_SENTINEL):
            with self.subTest(warning=repr(bad_warning)):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.create(TENANT_C, warning_window_days=bad_warning)
                self.assertEqual(
                    str(caught.exception),
                    'warning_window_days must be an integer from 0 to 3650')
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.create(TENANT_C, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' acp_x', 'acp_bad', 'acp_' + 'g' * 24,
                       'acp_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.create(TENANT_C, compressor_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_compressors(TENANT_C)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        boundary = self.create(
            tenant=TENANT_C, compressor_label='G' * 160,
            site_label='S' * 160, capacity_label='C' * 160,
            service_due_date=date(2026, 12, 25),
            warning_window_days=3650, actor='a' * 254,
            compressor_id='acp_' + 'b' * 24, at=BASE.timestamp())
        self.assertEqual(boundary['compressor_label'], 'G' * 160)
        self.assertEqual(boundary['site_label'], 'S' * 160)
        self.assertEqual(boundary['capacity_label'], 'C' * 160)
        self.assertEqual(boundary['warning_window_days'], 3650)
        self.assertEqual(boundary['created_by'], 'a' * 254)
        self.assertEqual(boundary['created_at'], iso(BASE))
        tiny = self.create(
            tenant=TENANT_C, compressor_label='acp_tiny',
            site_label='site_tiny', capacity_label='capacity_tiny',
            service_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(tiny['warning_window_days'], 0)
        self.assertIs(tiny['is_in_warning_window'], True)
        self.assertIs(tiny['is_due'], True)
        self.assertEqual(self.registry.list_compressors(TENANT_C)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 4)
        # Run-hours label validation against an existing own compressor.
        before_events = self.registry.list_events(TENANT_C)
        for bad_label in bad_labels:
            with self.subTest(run_hours=repr(bad_label)):
                with self.assertRaises(
                        ac.AirCompressorValidationError) as caught:
                    self.registry.record_run_hours(
                        TENANT_C, tiny['compressor_id'],
                        run_hours_label=bad_label, at=BASE)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.record_run_hours(
                    TENANT_C, tiny['compressor_id'], run_hours_label='rh_1',
                    actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ac.AirCompressorValidationError) as caught:
            self.registry.record_run_hours(
                TENANT_C, tiny['compressor_id'], run_hours_label='rh_1',
                hour_meter_reading='123', at=BASE)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_C), before_events)
        self.assertEqual(self.registry.list_run_hours(TENANT_C),
                         {'items': [], 'count': 0})
        with self.assertRaises(TypeError):
            self.registry.get_compressor(
                TENANT_C, boundary['compressor_id'], telemetry=True)


class AirCompressorDueLifecycleHistoryTests(AirCompressorBase):
    def test_due_flags_clock_lifecycle_audit_run_hours_and_denials(self):
        today = self.create(
            compressor_label='due_today', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(today['days_until_due'], 0)
        self.assertIs(today['is_in_warning_window'], True)
        self.assertIs(today['is_due'], True)
        self.assertIs(today['is_overdue'], False)
        tomorrow = self.create(
            compressor_label='due_tomorrow', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-23', warning_window_days=0)
        self.assertEqual(tomorrow['days_until_due'], 1)
        self.assertIs(tomorrow['is_in_warning_window'], False)
        self.assertIs(tomorrow['is_due'], False)
        in_three = self.create(
            compressor_label='in_three', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-25', warning_window_days=3)
        self.assertIs(in_three['is_in_warning_window'], True)
        self.assertIs(in_three['is_due'], True)
        in_four = self.create(
            compressor_label='in_four', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-26', warning_window_days=3)
        self.assertIs(in_four['is_in_warning_window'], False)
        self.assertIs(in_four['is_due'], False)
        yesterday = self.create(
            compressor_label='yesterday', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-21', warning_window_days=3)
        self.assertEqual(yesterday['days_until_due'], -1)
        self.assertIs(yesterday['is_overdue'], True)
        self.assertIs(yesterday['is_in_warning_window'], False)
        self.assertIs(yesterday['is_due'], True)
        retired_in = self.create(
            compressor_label='retired_past', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-20', warning_window_days=5)
        retired = self.registry.retire_compressor(
            TENANT_A, retired_in['compressor_id'], at=BASE)
        self.assertIs(retired['is_retired'], True)
        self.assertEqual(retired['days_until_due'], -2)
        self.assertIs(retired['is_overdue'], False)
        self.assertIs(retired['is_in_warning_window'], False)
        self.assertIs(retired['is_due'], False)
        maintenance_in = self.create(
            compressor_label='maintenance_past', site_label='site_flags',
            capacity_label='capacity_flags',
            service_due_date='2026-12-21', warning_window_days=0)
        maintenance = self.registry.start_maintenance(
            TENANT_A, maintenance_in['compressor_id'], at=BASE)
        self.assertIs(maintenance['is_maintenance'], True)
        self.assertIs(maintenance['is_overdue'], True)
        self.assertEqual(ac.evaluate_due_flags(
            'in_service', '2026-12-22', 0, '2026-12-22'), {
                'service_due_date': '2026-12-22', 'warning_window_days': 0,
                'as_of_date': '2026-12-22', 'is_active': True,
                'days_until_due': 0, 'is_in_warning_window': True,
                'is_due': True, 'is_overdue': False})
        next_day = self.registry.get_compressor(
            TENANT_A, today['compressor_id'],
            at='2026-12-23T08:00:00+08:00')
        self.assertEqual(next_day['evaluated_at'],
                         iso(datetime(2026, 12, 23, tzinfo=timezone.utc)))
        self.assertEqual(next_day['evaluated_date'], '2026-12-23')
        self.assertEqual(next_day['days_until_due'], -1)
        self.assertIs(next_day['is_overdue'], True)
        self.clock.now = BASE + timedelta(days=2)
        later = self.registry.get_compressor(
            TENANT_A, today['compressor_id'])
        self.assertEqual(later['days_until_due'], -2)
        self.assertIs(later['is_overdue'], True)
        self.clock.now = BASE
        plan = self.create(
            compressor_label='lifecycle', site_label='site_lifecycle',
            capacity_label='capacity_lifecycle')
        gid = plan['compressor_id']
        maint = self.registry.start_maintenance(
            TENANT_A, gid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(maint['status'], 'maintenance')
        self.assertEqual(maint['revision'], 2)
        self.assertIs(maint['is_maintenance'], True)
        self.assertEqual(maint['maintenance_at'], iso(BASE))
        self.assertEqual(maint['retired_at'], None)
        self.assertEqual(maint['updated_by'], ACTOR_TWO)
        self.assertEqual(maint['created_by'], ACTOR)
        before = self.registry.get_compressor(TENANT_A, gid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(ac.AirCompressorStateError) as caught:
            self.registry.return_to_service(
                TENANT_A, gid, at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Air compressor update time cannot precede the previous update')
        self.assertEqual(self.registry.get_compressor(TENANT_A, gid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.clock.now = BASE + timedelta(hours=1)
        returned = self.registry.return_to_service(
            TENANT_A, gid, actor=ACTOR_THREE)
        self.assertEqual(returned['status'], 'in_service')
        self.assertEqual(returned['revision'], 3)
        self.assertEqual(returned['maintenance_at'], iso(BASE))
        self.assertEqual(returned['updated_at'], iso(BASE + timedelta(hours=1)))
        self.clock.now = BASE + timedelta(hours=1)
        retired_now = self.registry.retire_compressor(
            TENANT_A, gid, actor=ACTOR_TWO)
        self.assertEqual(retired_now['status'], 'retired')
        self.assertEqual(retired_now['revision'], 4)
        self.assertEqual(retired_now['retired_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(retired_now['maintenance_at'], iso(BASE))
        events = self.registry.list_events(TENANT_A, compressor_id=gid)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['action'] for item in events['items']], [
            'created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'in_service', 'to_status': 'maintenance',
            'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'maintenance', 'to_status': 'in_service',
            'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 4})
        for target in ac.STATUSES:
            with self.assertRaises(ac.AirCompressorStateError) as caught:
                self.registry.update_status(
                    TENANT_A, gid, target, at=BASE + timedelta(hours=2))
            self.assertEqual(str(caught.exception),
                             'Invalid air compressor status transition')
        self.clock.now = BASE
        p2 = self.create(compressor_label='direct_retired')
        direct = self.registry.retire_compressor(
            TENANT_A, p2['compressor_id'], at=BASE)
        self.assertEqual(direct['status'], 'retired')
        self.assertEqual(direct['revision'], 2)
        self.assertEqual(direct['maintenance_at'], None)
        p3 = self.create(compressor_label='maintenance_retire')
        self.registry.start_maintenance(
            TENANT_A, p3['compressor_id'], at=BASE)
        self.registry.retire_compressor(
            TENANT_A, p3['compressor_id'], at=BASE)
        p4 = self.create(compressor_label='illegal')
        fid = p4['compressor_id']
        with self.assertRaises(ac.AirCompressorStateError):
            self.registry.update_status(TENANT_A, fid, 'in_service', at=BASE)
        self.registry.start_maintenance(TENANT_A, fid, at=BASE)
        with self.assertRaises(ac.AirCompressorStateError):
            self.registry.update_status(TENANT_A, fid, 'maintenance', at=BASE)
        self.registry.retire_compressor(TENANT_A, fid, at=BASE)
        for target in ac.STATUSES:
            with self.assertRaises(ac.AirCompressorStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        missing = 'acp_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(ac.AirCompressorNotFoundError) as caught:
                self.registry.start_maintenance(tenant, target, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Air compressor record not found')
            with self.assertRaises(ac.AirCompressorNotFoundError):
                self.registry.retire_compressor(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        for bad_status in (None, '', 'offline', 'retired ', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.retire_compressor(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.retire_compressor(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Caller-supplied run-hours label history.
        self.clock.now = BASE
        rh = self.create(
            compressor_label='rh_compressor', site_label='site_rh',
            capacity_label='capacity_rh')
        rid = rh['compressor_id']
        first_rh = self.registry.record_run_hours(
            TENANT_A, rid, run_hours_label='  run_hours_100  ',
            actor=ACTOR_TWO, at=BASE)
        self.assertEqual(set(first_rh), RUN_HOURS_KEYS)
        self.assertEqual(first_rh, {
            'run_hours_id': 1,
            'tenant_id': TENANT_A,
            'compressor_id': rid,
            'run_hours_label': 'run_hours_100',
            'recorded_at': iso(BASE),
            'recorded_by': ACTOR_TWO,
            'record_source': ac.RECORD_SOURCE,
            'labels_only': True,
            'run_hours_verified': False,
            'telemetry_connected': False,
            'external_calls': 0,
        })
        second_rh = self.registry.record_run_hours(
            TENANT_A, rid, run_hours_label='run_hours_250',
            actor=ACTOR_THREE, at=BASE + timedelta(hours=1))
        self.assertEqual(second_rh['run_hours_id'], 2)
        self.assertEqual(second_rh['recorded_by'], ACTOR_THREE)
        updated_rh = self.registry.get_compressor(TENANT_A, rid)
        self.assertEqual(updated_rh['run_hours_count'], 2)
        self.assertEqual(updated_rh['latest_run_hours_label'],
                         'run_hours_250')
        history = self.registry.list_run_hours(TENANT_A, compressor_id=rid)
        self.assertEqual(history['count'], 2)
        self.assertEqual([item['run_hours_label'] for item in history['items']],
                         ['run_hours_100', 'run_hours_250'])
        self.assertEqual(
            [item['run_hours_id'] for item in self.registry.list_run_hours(
                TENANT_A, limit=1, offset=1)['items']], [2])
        self.assertEqual(self.registry.list_run_hours(
            TENANT_A, compressor_id='acp_' + 'f' * 24)['count'], 0)
        rh_events = self.registry.list_events(
            TENANT_A, compressor_id=rid)
        self.assertEqual([item['action'] for item in rh_events['items']], [
            'created', 'run_hours_recorded', 'run_hours_recorded'])
        self.assertEqual(rh_events['items'][1]['detail'], {
            'run_hours_id': 1, 'run_hours_label': 'run_hours_100',
            'recorded_at': iso(BASE)})
        with self.assertRaises(ac.AirCompressorStateError) as caught:
            self.registry.record_run_hours(
                TENANT_A, rid, run_hours_label='too_early',
                at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Run hours time cannot precede air compressor creation')
        for tenant, target in ((TENANT_A, missing), (TENANT_B, rid)):
            with self.assertRaises(ac.AirCompressorNotFoundError) as caught:
                self.registry.record_run_hours(
                    tenant, target, run_hours_label='rh_missing', at=BASE)
            self.assertEqual(str(caught.exception),
                             'Air compressor record not found')
        self.assertEqual(self.registry.list_run_hours(TENANT_A, compressor_id=rid)
                         ['count'], 2)
        for bad_label in (None, '', '   ', 'a' * 161, 7, True,
                          'person@example.test', SECRET_LABEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.record_run_hours(
                    TENANT_A, rid, run_hours_label=bad_label, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_run_hours(TENANT_A, compressor_id=rid)
                         ['count'], 2)


class AirCompressorQueryRollupTests(AirCompressorBase):
    def test_list_filters_due_history_rollups_pagination_validation(self):
        r1 = self.create(
            compressor_label='acp_b', site_label='site_alpha',
            capacity_label='capacity_500cfm',
            service_due_date='2026-12-20', warning_window_days=3,
            compressor_id='acp_' + '0' * 23 + '1')
        r2 = self.create(
            compressor_label='acp_a', site_label='site_alpha',
            capacity_label='capacity_500cfm',
            service_due_date='2026-12-23', warning_window_days=1,
            compressor_id='acp_' + '0' * 23 + '2')
        r3 = self.create(
            compressor_label='acp_c', site_label='site_bravo',
            capacity_label='capacity_1000kva',
            service_due_date='2026-12-22', warning_window_days=0,
            compressor_id='acp_' + '0' * 23 + '3')
        r4 = self.create(
            compressor_label='acp_d', site_label='site_bravo',
            capacity_label='capacity_1000kva',
            service_due_date='2026-12-21', warning_window_days=5,
            compressor_id='acp_' + '0' * 23 + '4')
        r5 = self.create(
            compressor_label='acp_e', site_label='site_alpha',
            capacity_label='capacity_100kva',
            service_due_date='2026-12-24', warning_window_days=2,
            compressor_id='acp_' + '0' * 23 + '5')
        r6 = self.create(
            compressor_label='acp_f', site_label='site_bravo',
            capacity_label='capacity_500cfm',
            service_due_date='2026-12-22', warning_window_days=30,
            compressor_id='acp_' + '0' * 23 + '0')
        self.registry.start_maintenance(
            TENANT_A, r1['compressor_id'], at=BASE)
        self.registry.retire_compressor(
            TENANT_A, r4['compressor_id'], at=BASE)
        self.registry.record_run_hours(
            TENANT_A, r2['compressor_id'], run_hours_label='run_hours_50',
            at=BASE)
        self.registry.record_run_hours(
            TENANT_A, r2['compressor_id'], run_hours_label='run_hours_75',
            at=BASE + timedelta(hours=1))
        self.registry.record_run_hours(
            TENANT_A, r5['compressor_id'], run_hours_label='run_hours_10',
            at=BASE + timedelta(hours=2))
        listed = self.registry.list_compressors(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        self.assertEqual(listed['count'], 6)
        self.assertEqual(
            [item['compressor_id'] for item in listed['items']],
            [r6['compressor_id'], r1['compressor_id'], r2['compressor_id'],
             r3['compressor_id'], r4['compressor_id'], r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, status='in_service')['items']],
            [r6['compressor_id'], r2['compressor_id'], r3['compressor_id'],
             r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, status='maintenance')['items']],
            [r1['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, status='retired')['items']],
            [r4['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, site_label='SITE_ALPHA')['items']],
            [r1['compressor_id'], r2['compressor_id'], r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, capacity_label='CAPACITY_500CFM')['items']],
            [r6['compressor_id'], r1['compressor_id'], r2['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, compressor_label='ACP_C')['items']],
            [r3['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, due=True)['items']],
            [r6['compressor_id'], r1['compressor_id'], r2['compressor_id'],
             r3['compressor_id'], r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, due=False)['items']],
            [r4['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, overdue=True)['items']],
            [r1['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, overdue=False)['items']],
            [r6['compressor_id'], r2['compressor_id'], r3['compressor_id'],
             r4['compressor_id'], r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, limit=2, offset=0)['items']],
            [r6['compressor_id'], r1['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.list_compressors(
                TENANT_A, limit=2, offset=2)['items']],
            [r2['compressor_id'], r3['compressor_id']])
        self.assertEqual(self.registry.list_compressors(
            TENANT_A, limit=2, offset=10)['count'], 0)
        due = self.registry.due_compressors(TENANT_A)
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(due['count'], 5)
        self.assertEqual(
            [item['compressor_id'] for item in due['items']],
            [r1['compressor_id'], r6['compressor_id'], r3['compressor_id'],
             r2['compressor_id'], r5['compressor_id']])
        upcoming = self.registry.due_compressors(
            TENANT_A, include_overdue=False)
        self.assertIs(upcoming['include_overdue'], False)
        self.assertEqual(
            [item['compressor_id'] for item in upcoming['items']],
            [r6['compressor_id'], r3['compressor_id'], r2['compressor_id'],
             r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.due_compressors(
                TENANT_A, site_label='site_alpha')['items']],
            [r1['compressor_id'], r2['compressor_id'], r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.due_compressors(
                TENANT_A, capacity_label='capacity_1000kva')['items']],
            [r3['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.due_compressors(
                TENANT_A, status='in_service')['items']],
            [r6['compressor_id'], r3['compressor_id'], r2['compressor_id'],
             r5['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in self.registry.due_compressors(
                TENANT_A, limit=2, offset=1)['items']],
            [r6['compressor_id'], r3['compressor_id']])
        self.assertEqual(
            [item['compressor_id'] for item in
             self.registry.overdue_compressors(TENANT_A)['items']],
            [r1['compressor_id']])
        # Run-hours history query and compressor summary fields.
        all_rh = self.registry.list_run_hours(TENANT_A)
        self.assertEqual(all_rh['count'], 3)
        self.assertEqual([item['run_hours_id'] for item in all_rh['items']],
                         [1, 2, 3])
        self.assertEqual(
            [item['run_hours_label'] for item in all_rh['items']],
            ['run_hours_50', 'run_hours_75', 'run_hours_10'])
        self.assertEqual(
            self.registry.list_run_hours(
                TENANT_A, compressor_id=r2['compressor_id'])['count'], 2)
        self.assertEqual(
            self.registry.list_run_hours(
                TENANT_A, compressor_id=r5['compressor_id'])['count'], 1)
        self.assertEqual(
            self.registry.list_run_hours(
                TENANT_A, compressor_id=r1['compressor_id'])['count'], 0)
        self.assertEqual(
            [item['run_hours_id'] for item in self.registry.list_run_hours(
                TENANT_A, limit=2, offset=0)['items']], [1, 2])
        self.assertEqual(
            [item['run_hours_id'] for item in self.registry.list_run_hours(
                TENANT_A, limit=2, offset=2)['items']], [3])
        refreshed_r2 = self.registry.get_compressor(
            TENANT_A, r2['compressor_id'])
        self.assertEqual(refreshed_r2['run_hours_count'], 2)
        self.assertEqual(refreshed_r2['latest_run_hours_label'],
                         'run_hours_75')
        self.assertEqual(self.registry.get_compressor(
            TENANT_A, r5['compressor_id'])['latest_run_hours_label'],
            'run_hours_10')
        self.assertEqual(self.registry.get_compressor(
            TENANT_A, r1['compressor_id'])['run_hours_count'], 0)
        # Events chronological/filter/pagination.
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 11)
        self.assertEqual(
            [item['event_id'] for item in all_events['items']],
            list(range(1, 12)))
        self.assertEqual([item['action'] for item in all_events['items']], [
            'created', 'created', 'created', 'created', 'created', 'created',
            'status_changed', 'status_changed', 'run_hours_recorded',
            'run_hours_recorded', 'run_hours_recorded'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, compressor_id=r2['compressor_id'])['count'], 3)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created')['count'], 6)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='run_hours_recorded')['count'], 3)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']], [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, compressor_id='acp_' + 'f' * 24)['count'], 0)
        # Rollups site/capacity/status.
        roll = self.registry.rollups(TENANT_A)
        self.assertEqual(roll['tenant_id'], TENANT_A)
        self.assertEqual(roll['evaluated_at'], iso(BASE))
        self.assertEqual(roll['evaluated_date'], '2026-12-22')
        self.assertEqual(roll['total'], 6)
        self.assertEqual(roll['due'], 5)
        self.assertEqual(roll['overdue'], 1)
        self.assertEqual(roll['in_warning_window'], 4)
        self.assertEqual(roll['by_status'], {
            'in_service': 4, 'maintenance': 1, 'retired': 1})
        self.assertEqual(roll['by_site'], [
            {'group_key': 'site_alpha', 'site_label': 'site_alpha',
             'total': 3, 'in_service': 2, 'maintenance': 1, 'retired': 0,
             'due': 3, 'overdue': 1},
            {'group_key': 'site_bravo', 'site_label': 'site_bravo',
             'total': 3, 'in_service': 2, 'maintenance': 0, 'retired': 1,
             'due': 2, 'overdue': 0},
        ])
        self.assertEqual(roll['by_capacity'], [
            {'group_key': 'capacity_1000kva',
             'capacity_label': 'capacity_1000kva',
             'total': 2, 'in_service': 1, 'maintenance': 0, 'retired': 1,
             'due': 1, 'overdue': 0},
            {'group_key': 'capacity_100kva',
             'capacity_label': 'capacity_100kva',
             'total': 1, 'in_service': 1, 'maintenance': 0, 'retired': 0,
             'due': 1, 'overdue': 0},
            {'group_key': 'capacity_500cfm',
             'capacity_label': 'capacity_500cfm',
             'total': 3, 'in_service': 2, 'maintenance': 1, 'retired': 0,
             'due': 3, 'overdue': 1},
        ])
        self.assertEqual(self.registry.site_capacity_status_rollups(TENANT_A),
                         roll)
        self.assertEqual(self.registry.site_rollup(TENANT_A)['by_site'],
                         roll['by_site'])
        self.assertEqual(self.registry.capacity_rollup(TENANT_A)
                         ['by_capacity'], roll['by_capacity'])
        self.assertEqual(self.registry.status_rollup(TENANT_A)['by_status'],
                         roll['by_status'])
        empty = self.registry.rollups(TENANT_C)
        self.assertEqual(empty['total'], 0)
        self.assertEqual(empty['by_status'], {
            'in_service': 0, 'maintenance': 0, 'retired': 0})
        self.assertEqual(empty['by_site'], [])
        self.assertEqual(empty['by_capacity'], [])
        for kwargs in (
                {'status': 'offline'}, {'status': True},
                {'site_label': 'bad@email.test'},
                {'site_label': SECRET_LABEL},
                {'capacity_label': ''},
                {'capacity_label': 'a' * 161},
                {'compressor_label': 'bad@email.test'},
                {'due': 1}, {'overdue': 'yes'},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.registry.list_compressors(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'include_overdue': 1}, {'site_label': 'bad@email.test'},
                {'capacity_label': SECRET_LABEL}, {'status': 'bad'},
                {'limit': 0}, {'limit': 501}, {'offset': -1},
                {'offset': 100001}):
            with self.subTest(due=kwargs):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.registry.due_compressors(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'compressor_id': 'bad id'}, {'compressor_id': 'acp_bad'},
                {'compressor_id': 'acp_' + 'g' * 24},
                {'compressor_id': SECRET_SENTINEL},
                {'action': 'pass'}, {'action': 'created '}, {'action': 3},
                {'action': True}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(events=kwargs):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'compressor_id': 'bad id'}, {'compressor_id': 'acp_bad'},
                {'compressor_id': 'acp_' + 'g' * 24},
                {'compressor_id': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(run_hours=kwargs):
                with self.assertRaises(ac.AirCompressorValidationError) as caught:
                    self.registry.list_run_hours(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' acp_x', 'acp_bad', 'acp_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.get_compressor(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                self.registry.rollups(TENANT_A, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)


class AirCompressorIsolationPersistenceTests(AirCompressorBase):
    def test_strict_tenant_isolation_same_ids_labels_events_run_hours(self):
        fixed_id = 'acp_' + '1' * 24
        a = self.create(
            TENANT_A, compressor_id=fixed_id, actor=ACTOR,
            service_due_date='2026-12-24', warning_window_days=3)
        b = self.create(
            TENANT_B, compressor_id=fixed_id, actor=ACTOR_TWO,
            compressor_label='synthetic_compressor_1',
            site_label='site_alpha', capacity_label='capacity_500cfm',
            service_due_date='2026-12-24', warning_window_days=3)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.get_compressor(TENANT_A, fixed_id), a)
        self.assertEqual(self.registry.get_compressor(TENANT_B, fixed_id), b)
        updated_a = self.registry.start_maintenance(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'maintenance')
        self.assertEqual(
            self.registry.get_compressor(TENANT_B, fixed_id)['status'],
            'in_service')
        rh_a = self.registry.record_run_hours(
            TENANT_A, fixed_id, run_hours_label='rh_alpha', at=BASE)
        self.assertEqual(rh_a['tenant_id'], TENANT_A)
        self.assertEqual(self.registry.get_compressor(
            TENANT_A, fixed_id)['run_hours_count'], 1)
        self.assertEqual(self.registry.get_compressor(
            TENANT_B, fixed_id)['run_hours_count'], 0)
        self.assertEqual(self.registry.list_compressors(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_compressors(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.due_compressors(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.due_compressors(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_run_hours(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_run_hours(TENANT_B)['count'], 0)
        roll_a = self.registry.rollups(TENANT_A)
        roll_b = self.registry.rollups(TENANT_B)
        self.assertEqual(roll_a['by_status']['maintenance'], 1)
        self.assertEqual(roll_b['by_status']['in_service'], 1)
        self.assertIsNone(self.registry.get_compressor(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_compressors(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.due_compressors(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_run_hours(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.rollups(TENANT_C)['by_site'], [])
        for method in ('start_maintenance', 'return_to_service',
                       'retire_compressor'):
            with self.assertRaises(ac.AirCompressorNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Air compressor record not found')
        with self.assertRaises(ac.AirCompressorNotFoundError):
            self.registry.record_run_hours(
                TENANT_C, fixed_id, run_hours_label='rh_foreign', at=BASE)
        before_b = self.registry.list_events(TENANT_B)
        with self.assertRaises(ac.AirCompressorConflictError) as caught:
            self.create(TENANT_B, compressor_id=fixed_id)
        self.assertEqual(
            str(caught.exception), 'Air compressor record already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_b)

    def test_private_persistence_triggers_schema_memory_clock_compressor_ast(self):
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'compressors.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'acp_' + '2' * 24

        def fixed_compressor(prefix):
            return fixed

        registry = ac.PilotAirCompressorRegistry(
            path, now=clock, id_generator=fixed_compressor)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            record = registry.create_compressor(
                TENANT_A, **base_record_kwargs())
            self.assertEqual(record['compressor_id'], fixed)
            maintenance = registry.start_maintenance(
                TENANT_A, fixed, at=BASE)
            self.assertEqual(maintenance['status'], 'maintenance')
            rh = registry.record_run_hours(
                TENANT_A, fixed, run_hours_label='run_hours_1', at=BASE)
            self.assertEqual(rh['run_hours_id'], 1)
            before_records = registry.list_compressors(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            with self.assertRaises(ac.AirCompressorStorageError) as caught:
                registry.create_compressor(
                    TENANT_A, **base_record_kwargs(
                        compressor_label='air_compressor_second'))
            self.assertEqual(
                str(caught.exception), 'Could not allocate air compressor id')
            self.assertEqual(registry.list_compressors(TENANT_A),
                             before_records)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with ac.PilotAirCompressorRegistry(path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, ac.AirCompressorRegistry)
            self.assertIsInstance(reopened, ac.AirCompressorStore)
            expected = dict(maintenance)
            expected['run_hours_count'] = 1
            expected['latest_run_hours_label'] = 'run_hours_1'
            self.assertEqual(reopened.get_compressor(TENANT_A, fixed),
                             expected)
            self.assertEqual(reopened.list_compressors(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_run_hours(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_compressor(TENANT_A, fixed),
                    lambda: reopened.list_compressors(TENANT_A),
                    lambda: reopened.due_compressors(TENANT_A),
                    lambda: reopened.overdue_compressors(TENANT_A),
                    lambda: reopened.rollups(TENANT_A),
                    lambda: reopened.list_run_hours(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.record_run_hours(
                        TENANT_A, fixed, run_hours_label='rh_closed',
                        at=BASE),
                    lambda: reopened.create_compressor(
                        TENANT_A, **base_record_kwargs()),
                    lambda: reopened.update_status(
                        TENANT_A, fixed, 'retired', at=BASE)):
                with self.assertRaises(ac.AirCompressorStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Air compressor registry storage unavailable')
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                ac.RECORDS_TABLE, ac.RUN_HOURS_TABLE, ac.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[ac.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[ac.RUN_HOURS_TABLE], RUN_HOURS_COLUMNS)
            self.assertEqual(columns[ac.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'compliance',
                'certification', 'medical', 'fit_test', 'wearer', 'employee',
                'person', 'name', 'licence', 'price', 'pricing', 'cost',
                'currency', 'gps', 'telematics', 'device', 'provider', 'url',
                'tracking', 'notes', 'description', 'title', 'free_text',
                'password', 'secret', 'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            update_base = 'UPDATE ' + ac.RECORDS_TABLE + ' SET '
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ac.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND compressor_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='in_service', revision=revision+1,"
                " updated_at='2026-12-22T01:00:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T01:00:00.000000+00:00'")
            illegal_updates = (
                (update_base + "compressor_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "compressor_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "site_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "capacity_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "capacity_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "service_due_date='2027-01-01',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + 'warning_window_days=99,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "status='maintenance', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "status='in_service', revision=revision+2,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND compressor_id=?'),
                (update_base + "status='in_service', revision=revision+1,"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND compressor_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ac.RUN_HOURS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ac.RUN_HOURS_TABLE
                           + " SET run_hours_label='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ac.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ac.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT compressor_label, site_label, capacity_label,'
                ' service_due_date, warning_window_days, status, revision'
                ' FROM ' + ac.RECORDS_TABLE
                + ' WHERE tenant_id=? AND compressor_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row, (
                'synthetic_compressor_1', 'site_alpha', 'capacity_500cfm',
                '2026-12-25', 3, 'maintenance', 2))
            self.assertEqual(db.execute(
                'SELECT run_hours_label FROM ' + ac.RUN_HOURS_TABLE
                + ' WHERE tenant_id=? AND compressor_id=?',
                (TENANT_A, fixed)).fetchone()[0], 'run_hours_1')
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + ac.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'phone', b'price', b'customer', b'telematics',
                       b'certification', b'compliance', b'medical',
                       b'free_text'):
            self.assertNotIn(marker, raw)
        with ac.PilotAirCompressorRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, ac.AirCompressorStore)
            created = memory.create_compressor(
                TENANT_A, **base_record_kwargs())
            done = memory.retire_compressor(
                TENANT_A, created['compressor_id'], at=BASE)
            self.assertEqual(done['status'], 'retired')
            memory.record_run_hours(
                TENANT_A, created['compressor_id'],
                run_hours_label='memory_rh', at=BASE)
        for call in (
                lambda: memory.get_compressor(TENANT_A,
                                             created['compressor_id']),
                lambda: memory.list_compressors(TENANT_A),
                lambda: memory.due_compressors(TENANT_A),
                lambda: memory.rollups(TENANT_A),
                lambda: memory.list_run_hours(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_compressor(
                    TENANT_A, **base_record_kwargs()),
                lambda: memory.record_run_hours(
                    TENANT_A, created['compressor_id'],
                    run_hours_label='rh_closed', at=BASE),
                lambda: memory.update_status(
                    TENANT_A, created['compressor_id'], 'maintenance',
                    at=BASE)):
            with self.assertRaises(ac.AirCompressorStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Air compressor registry storage unavailable')
        with ac.PilotAirCompressorRegistry(
                ':memory:', now=MutableClock(BASE),
                max_compressors_per_tenant=1) as capped:
            first = capped.create_compressor(
                TENANT_A, **base_record_kwargs())
            with self.assertRaises(ac.AirCompressorLimitError) as caught:
                capped.create_compressor(
                    TENANT_A, **base_record_kwargs(
                        compressor_label='acp_two'))
            self.assertEqual(
                str(caught.exception),
                'Air compressor record limit reached for this tenant')
            self.assertEqual(capped.list_compressors(TENANT_A)['count'], 1)
            self.assertEqual(capped.list_events(TENANT_A)['count'], 1)
            self.assertEqual(capped.get_compressor(
                TENANT_A, first['compressor_id']), first)
            other = capped.create_compressor(
                TENANT_B, **base_record_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        for bad_now in (42, 'clock', []):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                ac.PilotAirCompressorRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                ac.PilotAirCompressorRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_cap in (0, 20001, True, False, '5', 1.0):
            with self.assertRaises(ac.AirCompressorValidationError) as caught:
                ac.PilotAirCompressorRegistry(
                    ':memory:', now=lambda: BASE,
                    max_compressors_per_tenant=bad_cap)
            self.assertIn('max_compressors_per_tenant',
                          str(caught.exception))
        with self.assertRaises(ac.AirCompressorValidationError) as caught:
            ac.PilotAirCompressorRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(ac.AirCompressorValidationError) as caught:
            ac.PilotAirCompressorRegistry(
                self.root / 'x' / 'y', now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(ac.AirCompressorStorageError) as caught:
            ac.PilotAirCompressorRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Air compressor registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(ac.AirCompressorStorageError):
            ac.PilotAirCompressorRegistry(link)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = ac.PilotAirCompressorRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(ac.AirCompressorError) as caught:
                    reg.create_compressor(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception), 'Air compressor clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        bad_compressors = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'acp_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_compressor in bad_compressors:
            reg = ac.PilotAirCompressorRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_compressor)
            try:
                with self.assertRaises(ac.AirCompressorError) as caught:
                    reg.create_compressor(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Air compressor id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        source_path = Path(ac.__file__)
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
                'pilot_ppe_issues', 'pilot_gas_detectors',
                'pilot_first_aid_kits', 'pilot_respirators',
                'pilot_inspections', 'pilot_lifting_equipment',
                'pilot_rigging'):
            self.assertNotIn(forbidden_module, imported)
        for error_type in (
                ac.AirCompressorValidationError, ac.AirCompressorSecretError,
                ac.AirCompressorPIIError, ac.AirCompressorNotFoundError,
                ac.AirCompressorConflictError, ac.AirCompressorStateError,
                ac.AirCompressorLimitError, ac.AirCompressorStorageError):
            self.assertTrue(issubclass(error_type, ac.AirCompressorError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(
            ac.AirCompressorSecretError, ac.AirCompressorValidationError))
        self.assertTrue(issubclass(
            ac.AirCompressorPIIError, ac.AirCompressorValidationError))
        public_record = self.create()
        gid = public_record['compressor_id']
        updated = self.registry.start_maintenance(
            TENANT_A, gid, at=BASE)
        rh_entry = self.registry.record_run_hours(
            TENANT_A, gid, run_hours_label='rh_public', at=BASE)
        for payload in (public_record, updated, rh_entry,
                        self.registry.list_compressors(TENANT_A),
                        self.registry.due_compressors(TENANT_A),
                        self.registry.rollups(TENANT_A),
                        self.registry.list_run_hours(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(public_record['labels_only'], True)
        self.assertIs(public_record['service_performed'], False)
        self.assertIs(public_record['real_service_verified'], False)
        self.assertIs(public_record['certification_claimed'], False)
        self.assertIs(public_record['safety_compliance_claimed'], False)
        self.assertIs(public_record['regulatory_compliance_claimed'], False)
        self.assertIs(public_record['live_monitoring_feed'], False)
        self.assertIs(public_record['telemetry_connected'], False)
        self.assertIs(public_record['run_hours_verified'], False)
        self.assertEqual(public_record['external_calls'], 0)
        self.assertEqual(public_record['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', ac.__doc__)
        self.assertIn('certification', ac.__doc__)
        self.assertIn('telemetry', ac.__doc__)
        self.assertIn('compliance', ac.__doc__)


if __name__ == '__main__':
    unittest.main()

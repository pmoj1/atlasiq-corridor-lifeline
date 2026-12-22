"""A428 deterministic synthetic tests for pilot respirator registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/dates only. No wearer names, people,
medical or fit-test records, real inspections/fit tests/certification/safety/
compliance claims, GPS/telematics, provider/network/email/deployment calls,
customers, prices or secrets are used. Proves record validation, honesty flags,
deterministic due/overdue flags, legal lifecycle with retired terminal,
list/filter/pagination, due/history queries, rollups, strict tenant isolation,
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

from corridor_lifeline import pilot_respirators as rp

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a428_alpha'
TENANT_B = 'ten_a428_bravo'
TENANT_C = 'ten_a428_charlie'
ACTOR = 'synthetic-admin-a428'
ACTOR_TWO = 'synthetic-operator-a428'
ACTOR_THREE = 'synthetic-auditor-a428'
SECRET_SENTINEL = 'SYNTHETIC-A428-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
RECORD_KEYS = {
    'respirator_id', 'tenant_id', 'respirator_label',
    'respirator_type_label', 'site_label', 'inspection_due_date',
    'warning_window_days', 'status', 'is_in_service', 'is_quarantined',
    'is_retired', 'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due', 'is_overdue', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'quarantined_at', 'retired_at', 'revision', 'record_source',
    'labels_only', 'inspection_performed', 'real_fit_test_performed',
    'certification_claimed', 'safety_compliance_claimed',
    'regulatory_compliance_claimed', 'live_monitoring_feed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'respirator_id', 'action', 'actor', 'at',
    'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'respirator_id', 'respirator_label', 'respirator_key',
    'respirator_type_label', 'respirator_type_key', 'site_label', 'site_key',
    'inspection_due_date', 'warning_window_days', 'status', 'revision',
    'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_at', 'quarantined_at', 'retired_at',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'respirator_id', 'action', 'actor', 'at',
    'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'certification',
    'medical', 'fit_test', 'wearer_name', 'employee_name', 'price', 'pricing',
    'cost', 'currency', 'notes', 'description', 'title', 'secret',
    'password', 'token', 'gps', 'telematics', 'device_id', 'provider', 'url',
    'tracking', 'free_text',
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
        'respirator_label': 'synthetic_respirator_1',
        'respirator_type_label': 'half_mask',
        'site_label': 'site_alpha',
        'inspection_due_date': '2026-12-25',
        'warning_window_days': 3,
        'actor': ACTOR,
        'at': None,
        'respirator_id': None,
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


class RespiratorBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'respirators.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = rp.PilotRespiratorRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_respirator(
            tenant, **base_record_kwargs(**overrides))


class RespiratorCreationTests(RespiratorBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        record = self.create()
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'respirator_id': 'resp_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'respirator_label': 'synthetic_respirator_1',
            'respirator_type_label': 'half_mask',
            'site_label': 'site_alpha',
            'inspection_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'in_service',
            'is_in_service': True,
            'is_quarantined': False,
            'is_retired': False,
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
            'quarantined_at': None,
            'retired_at': None,
            'revision': 1,
            'record_source': rp.RECORD_SOURCE,
            'labels_only': True,
            'inspection_performed': False,
            'real_fit_test_performed': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'external_calls': 0,
        })
        self.assertIs(record['labels_only'], True)
        for flag in (
                'inspection_performed', 'real_fit_test_performed',
                'certification_claimed', 'safety_compliance_claimed',
                'regulatory_compliance_claimed', 'live_monitoring_feed'):
            self.assertIs(record[flag], False)
        self.assertEqual(record['external_calls'], 0)
        rid = record['respirator_id']
        self.assertEqual(self.registry.get_respirator(TENANT_A, rid), record)
        self.assertIsNone(self.registry.get_respirator(
            TENANT_A, 'resp_' + 'f' * 24))
        listed = self.registry.list_respirators(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['items'], [record])
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        due = self.registry.due_respirators(TENANT_A)
        self.assertEqual(set(due), {
            'items', 'count', 'evaluated_at', 'evaluated_date',
            'include_overdue'})
        self.assertEqual(due['items'], [record])
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(self.registry.overdue_respirators(TENANT_A)['count'],
                         0)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['respirator_id'], rid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'respirator_label': 'synthetic_respirator_1',
            'respirator_type_label': 'half_mask',
            'site_label': 'site_alpha',
            'inspection_due_date': '2026-12-25',
            'warning_window_days': 3,
            'status': 'in_service',
            'revision': 1,
            'record_source': rp.RECORD_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, respirator_id=rid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        # Defaults, trimmed labels, explicit id, epoch/offset at.
        self.advance(seconds=5)
        second = self.registry.create_respirator(
            TENANT_A, respirator_label='  Synthetic Respirator 2  ',
            respirator_type_label='  Full Face Mask  ',
            site_label='  Site Bravo  ',
            inspection_due_date=date(2026, 12, 30), actor=None,
            at=(BASE + timedelta(seconds=10)).timestamp(),
            respirator_id='resp_' + 'a' * 24)
        self.assertEqual(second['respirator_id'], 'resp_' + 'a' * 24)
        self.assertEqual(second['respirator_label'], 'Synthetic Respirator 2')
        self.assertEqual(second['respirator_type_label'], 'Full Face Mask')
        self.assertEqual(second['site_label'], 'Site Bravo')
        self.assertEqual(second['warning_window_days'], 30)
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['created_at'],
                         iso(BASE + timedelta(seconds=10)))
        self.assertEqual(second['evaluated_at'],
                         iso(BASE + timedelta(seconds=10)))
        third = self.create(
            tenant=TENANT_C, respirator_label='respirator_charlie',
            respirator_type_label='papr', site_label='site_charlie',
            inspection_due_date='2026-12-25', warning_window_days=0,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(third['created_at'], iso(BASE))
        self.assertEqual(third['evaluated_at'], iso(BASE))
        # Explicit duplicate id conflict leaves state/events unchanged.
        self.clock.now = BASE
        before_plans = self.registry.list_respirators(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(rp.RespiratorConflictError) as caught:
            self.create(TENANT_A, respirator_id=second['respirator_id'])
        self.assertEqual(
            str(caught.exception), 'Respirator record already exists')
        self.assertEqual(self.registry.list_respirators(TENANT_A), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Extra fields rejected fixed before any state change.
        before_a = self.registry.list_events(TENANT_A)
        with self.assertRaises(rp.RespiratorValidationError) as caught:
            self.registry.create_respirator(
                TENANT_A, **base_record_kwargs(),
                fit_test_result='synthetic')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        with self.assertRaises(rp.RespiratorValidationError) as caught:
            self.registry.update_status(
                TENANT_A, rid, 'quarantined', fit_test_date='2026-12-22')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        self.assertEqual(self.registry.get_respirator(TENANT_A, rid), record)
        # Constants, aliases, notice and doc honesty.
        self.assertEqual(rp.RECORDS_TABLE, 'pilot_respirators')
        self.assertEqual(rp.EVENTS_TABLE, 'pilot_respirator_events')
        self.assertEqual(rp.RESPIRATOR_ID_PREFIX, 'resp_')
        self.assertEqual(rp.RESPIRATOR_ID_PATTERN,
                         r'^resp_[0-9a-f]{24}$')
        self.assertEqual(rp.STATUSES, (
            'in_service', 'quarantined', 'retired'))
        self.assertEqual(rp.ACTIVE_STATUSES, (
            'in_service', 'quarantined'))
        self.assertEqual(rp.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(rp.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(rp.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(rp.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(rp.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(rp.DEFAULT_MAX_RESPIRATORS_PER_TENANT, 5000)
        self.assertEqual(rp.HARD_MAX_RESPIRATORS_PER_TENANT, 20000)
        self.assertEqual(rp.MAX_LABEL_CHARS, 160)
        self.assertEqual(rp.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(rp.MAX_LIST_LIMIT, 500)
        self.assertEqual(rp.MAX_LIST_OFFSET, 100000)
        self.assertEqual(rp.REDACTED, '[REDACTED]')
        self.assertIn('not a real inspection', rp.LABEL_ONLY_NOTICE)
        self.assertIn('fit test', rp.LABEL_ONLY_NOTICE)
        self.assertIn('certification', rp.LABEL_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', rp.__doc__)
        self.assertIn('fit-test', rp.__doc__)
        self.assertIn('certification', rp.__doc__)
        self.assertIn('regulatory compliance', rp.__doc__)
        self.assertIs(rp.RespiratorRegistry, rp.PilotRespiratorRegistry)
        self.assertIs(rp.PilotRespiratorStore, rp.PilotRespiratorRegistry)
        self.assertIs(rp.RespiratorStore, rp.PilotRespiratorRegistry)
        self.assertIs(rp.PilotRespiratorRegistry.list_history,
                      rp.PilotRespiratorRegistry.list_events)
        self.assertIs(rp.PilotRespiratorRegistry.list_audit,
                      rp.PilotRespiratorRegistry.list_events)
        self.assertIs(rp.PilotRespiratorRegistry.site_type_status_rollups,
                      rp.PilotRespiratorRegistry.rollups)
        for name in (
                'PilotRespiratorRegistry', 'RespiratorRegistry',
                'PilotRespiratorStore', 'RespiratorStore', 'RespiratorError',
                'RespiratorValidationError', 'RespiratorSecretError',
                'RespiratorPIIError', 'RespiratorNotFoundError',
                'RespiratorConflictError', 'RespiratorStateError',
                'RespiratorLimitError', 'RespiratorStorageError',
                'evaluate_due_flags', 'LABEL_ONLY_NOTICE'):
            self.assertIn(name, rp.__all__)


class RespiratorValidationTests(RespiratorBase):
    def test_labels_pii_secret_dates_warning_actor_bounds_no_mutation(self):
        bad_labels = (
            None, '', '   ', 'bad@email.test', 'http://example.test',
            '+61400000000', '1234567890', 'a' * 161, 7, True, ['label'],
            {'label': 'x'}, 'bad\nlabel', SECRET_LABEL,
            'token=' + SECRET_SENTINEL)
        for field in ('respirator_label', 'respirator_type_label',
                      'site_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            rp.RespiratorValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(bad for bad in bad_labels if bad != 'a' * 161)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(rp.RespiratorSecretError) as caught:
            self.create(TENANT_C, site_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        with self.assertRaises(rp.RespiratorPIIError) as caught:
            self.create(TENANT_C, respirator_label='person@example.test')
        self.assertEqual(
            str(caught.exception),
            'respirator_label must not contain personal or contact-like values')
        for bad_actor in (3, [], '', '   ', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        redacted = self.create(
            TENANT_C, respirator_label='resp_redacted',
            respirator_type_label='half_mask', actor='operator ' + SECRET_LABEL)
        self.assertEqual(redacted['created_by'], rp.REDACTED)
        self.assertEqual(redacted['updated_by'], rp.REDACTED)
        redacted_pii = self.create(
            TENANT_C, respirator_label='resp_redacted_pii',
            respirator_type_label='half_mask', actor='wearer@example.test')
        self.assertEqual(redacted_pii['created_by'], rp.REDACTED)
        self.assertEqual(self.registry.list_events(
            TENANT_C, respirator_id=redacted_pii['respirator_id']
        )['items'][0]['actor'], rp.REDACTED)
        for bad_date in (
                None, '', '2026-2-3', '2026-02-30', '2026-12-22T00:00:00Z',
                datetime(2026, 12, 22, 0, 0), 3, True, [], SECRET_SENTINEL):
            with self.subTest(date=repr(bad_date)):
                with self.assertRaises(rp.RespiratorValidationError) as caught:
                    self.create(TENANT_C, inspection_due_date=bad_date)
                self.assertEqual(
                    str(caught.exception),
                    'inspection_due_date must be a valid UTC date in '
                    'YYYY-MM-DD format')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_warning in (None, -1, 3651, 1.0, True, False, '30', [],
                            float('nan'), SECRET_SENTINEL):
            with self.subTest(warning=repr(bad_warning)):
                with self.assertRaises(rp.RespiratorValidationError) as caught:
                    self.create(TENANT_C, warning_window_days=bad_warning)
                self.assertEqual(
                    str(caught.exception),
                    'warning_window_days must be an integer from 0 to 3650')
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.create(TENANT_C, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' resp_x', 'resp_bad', 'resp_' + 'g' * 24,
                       'resp_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.create(TENANT_C, respirator_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_respirators(TENANT_C)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        boundary = self.create(
            tenant=TENANT_C, respirator_label='R' * 160,
            respirator_type_label='T' * 160, site_label='S' * 160,
            inspection_due_date=date(2026, 12, 25),
            warning_window_days=3650, actor='a' * 254,
            respirator_id='resp_' + 'b' * 24, at=BASE.timestamp())
        self.assertEqual(boundary['respirator_label'], 'R' * 160)
        self.assertEqual(boundary['respirator_type_label'], 'T' * 160)
        self.assertEqual(boundary['site_label'], 'S' * 160)
        self.assertEqual(boundary['warning_window_days'], 3650)
        self.assertEqual(boundary['created_by'], 'a' * 254)
        self.assertEqual(boundary['created_at'], iso(BASE))
        tiny = self.create(
            tenant=TENANT_C, respirator_label='resp_tiny',
            respirator_type_label='half_mask', site_label='site_tiny',
            inspection_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(tiny['warning_window_days'], 0)
        self.assertIs(tiny['is_in_warning_window'], True)
        self.assertIs(tiny['is_due'], True)
        self.assertEqual(self.registry.list_respirators(TENANT_C)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 4)
        with self.assertRaises(TypeError):
            self.registry.get_respirator(
                TENANT_C, boundary['respirator_id'], wearer_name='x')


class RespiratorDueLifecycleTests(RespiratorBase):
    def test_due_flags_boundaries_clock_lifecycle_audit_and_denials(self):
        today = self.create(
            respirator_label='due_today', site_label='site_flags',
            inspection_due_date='2026-12-22', warning_window_days=0)
        self.assertEqual(today['days_until_due'], 0)
        self.assertIs(today['is_in_warning_window'], True)
        self.assertIs(today['is_due'], True)
        self.assertIs(today['is_overdue'], False)
        tomorrow = self.create(
            respirator_label='due_tomorrow', site_label='site_flags',
            inspection_due_date='2026-12-23', warning_window_days=0)
        self.assertEqual(tomorrow['days_until_due'], 1)
        self.assertIs(tomorrow['is_in_warning_window'], False)
        self.assertIs(tomorrow['is_due'], False)
        in_three = self.create(
            respirator_label='in_three', site_label='site_flags',
            inspection_due_date='2026-12-25', warning_window_days=3)
        self.assertIs(in_three['is_in_warning_window'], True)
        self.assertIs(in_three['is_due'], True)
        in_four = self.create(
            respirator_label='in_four', site_label='site_flags',
            inspection_due_date='2026-12-26', warning_window_days=3)
        self.assertIs(in_four['is_in_warning_window'], False)
        self.assertIs(in_four['is_due'], False)
        yesterday = self.create(
            respirator_label='yesterday', site_label='site_flags',
            inspection_due_date='2026-12-21', warning_window_days=3)
        self.assertEqual(yesterday['days_until_due'], -1)
        self.assertIs(yesterday['is_overdue'], True)
        self.assertIs(yesterday['is_in_warning_window'], False)
        self.assertIs(yesterday['is_due'], True)
        retired_in = self.create(
            respirator_label='retired_past', site_label='site_flags',
            inspection_due_date='2026-12-20', warning_window_days=5)
        retired = self.registry.retire_respirator(
            TENANT_A, retired_in['respirator_id'], at=BASE)
        self.assertIs(retired['is_retired'], True)
        self.assertEqual(retired['days_until_due'], -2)
        self.assertIs(retired['is_overdue'], False)
        self.assertIs(retired['is_in_warning_window'], False)
        self.assertIs(retired['is_due'], False)
        quarantined_in = self.create(
            respirator_label='quarantined_past', site_label='site_flags',
            inspection_due_date='2026-12-21', warning_window_days=0)
        quarantined = self.registry.quarantine_respirator(
            TENANT_A, quarantined_in['respirator_id'], at=BASE)
        self.assertIs(quarantined['is_quarantined'], True)
        self.assertIs(quarantined['is_overdue'], True)
        self.assertEqual(rp.evaluate_due_flags(
            'in_service', '2026-12-22', 0, '2026-12-22'), {
                'inspection_due_date': '2026-12-22',
                'warning_window_days': 0, 'as_of_date': '2026-12-22',
                'is_active': True, 'days_until_due': 0,
                'is_in_warning_window': True, 'is_due': True,
                'is_overdue': False})
        next_day = self.registry.get_respirator(
            TENANT_A, today['respirator_id'],
            at='2026-12-23T08:00:00+08:00')
        self.assertEqual(next_day['evaluated_at'],
                         iso(datetime(2026, 12, 23, tzinfo=timezone.utc)))
        self.assertEqual(next_day['evaluated_date'], '2026-12-23')
        self.assertEqual(next_day['days_until_due'], -1)
        self.assertIs(next_day['is_overdue'], True)
        self.clock.now = BASE + timedelta(days=2)
        later = self.registry.get_respirator(
            TENANT_A, today['respirator_id'])
        self.assertEqual(later['days_until_due'], -2)
        self.assertIs(later['is_overdue'], True)
        self.clock.now = BASE
        # Lifecycle: in_service -> quarantined -> in_service -> retired.
        plan = self.create(
            respirator_label='lifecycle', site_label='site_lifecycle')
        rid = plan['respirator_id']
        quarantined = self.registry.quarantine_respirator(
            TENANT_A, rid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertEqual(quarantined['revision'], 2)
        self.assertIs(quarantined['is_quarantined'], True)
        self.assertEqual(quarantined['quarantined_at'], iso(BASE))
        self.assertEqual(quarantined['retired_at'], None)
        self.assertEqual(quarantined['updated_by'], ACTOR_TWO)
        self.assertEqual(quarantined['created_by'], ACTOR)
        before = self.registry.get_respirator(TENANT_A, rid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(rp.RespiratorStateError) as caught:
            self.registry.return_to_service(
                TENANT_A, rid, at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Respirator update time cannot precede the previous update')
        self.assertEqual(self.registry.get_respirator(TENANT_A, rid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.clock.now = BASE + timedelta(hours=1)
        returned = self.registry.return_to_service(
            TENANT_A, rid, actor=ACTOR_THREE)
        self.assertEqual(returned['status'], 'in_service')
        self.assertEqual(returned['revision'], 3)
        self.assertEqual(returned['quarantined_at'], iso(BASE))
        self.assertEqual(returned['updated_at'], iso(BASE + timedelta(hours=1)))
        self.clock.now = BASE + timedelta(hours=1)
        retired_now = self.registry.retire_respirator(
            TENANT_A, rid, actor=ACTOR_TWO)
        self.assertEqual(retired_now['status'], 'retired')
        self.assertEqual(retired_now['revision'], 4)
        self.assertEqual(retired_now['retired_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(retired_now['quarantined_at'], iso(BASE))
        events = self.registry.list_events(TENANT_A, respirator_id=rid)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['action'] for item in events['items']], [
            'created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'in_service', 'to_status': 'quarantined',
            'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'quarantined', 'to_status': 'in_service',
            'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 4})
        for target in rp.STATUSES:
            with self.assertRaises(rp.RespiratorStateError) as caught:
                self.registry.update_status(
                    TENANT_A, rid, target, at=BASE + timedelta(hours=2))
            self.assertEqual(str(caught.exception),
                             'Invalid respirator status transition')
        # Direct in_service->retired; quarantined->retired legal.
        self.clock.now = BASE
        p2 = self.create(respirator_label='direct_retired')
        direct = self.registry.retire_respirator(
            TENANT_A, p2['respirator_id'], at=BASE)
        self.assertEqual(direct['status'], 'retired')
        self.assertEqual(direct['revision'], 2)
        self.assertEqual(direct['quarantined_at'], None)
        p3 = self.create(respirator_label='quarantine_retire')
        self.registry.quarantine_respirator(
            TENANT_A, p3['respirator_id'], at=BASE)
        self.registry.retire_respirator(
            TENANT_A, p3['respirator_id'], at=BASE)
        # Illegal transitions from each state.
        p4 = self.create(respirator_label='illegal')
        fid = p4['respirator_id']
        for target in ('in_service',):
            with self.assertRaises(rp.RespiratorStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.quarantine_respirator(TENANT_A, fid, at=BASE)
        for target in ('quarantined',):
            with self.assertRaises(rp.RespiratorStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.retire_respirator(TENANT_A, fid, at=BASE)
        for target in rp.STATUSES:
            with self.assertRaises(rp.RespiratorStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        missing = 'resp_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(rp.RespiratorNotFoundError) as caught:
                self.registry.quarantine_respirator(tenant, target, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Respirator record not found')
            with self.assertRaises(rp.RespiratorNotFoundError):
                self.registry.retire_respirator(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        for bad_status in (None, '', 'out_of_service', 'retired ', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.registry.retire_respirator(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.registry.retire_respirator(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_respirator(
            TENANT_A, fid)['status'], 'retired')


class RespiratorQueryRollupTests(RespiratorBase):
    def test_list_filters_due_history_rollups_pagination_validation(self):
        r1 = self.create(
            respirator_label='resp_b', respirator_type_label='half_mask',
            site_label='site_alpha', inspection_due_date='2026-12-20',
            warning_window_days=3, respirator_id='resp_' + '0' * 23 + '1')
        r2 = self.create(
            respirator_label='resp_a', respirator_type_label='half_mask',
            site_label='site_alpha', inspection_due_date='2026-12-23',
            warning_window_days=1, respirator_id='resp_' + '0' * 23 + '2')
        r3 = self.create(
            respirator_label='resp_c', respirator_type_label='full_mask',
            site_label='site_bravo', inspection_due_date='2026-12-22',
            warning_window_days=0, respirator_id='resp_' + '0' * 23 + '3')
        r4 = self.create(
            respirator_label='resp_d', respirator_type_label='full_mask',
            site_label='site_bravo', inspection_due_date='2026-12-21',
            warning_window_days=5, respirator_id='resp_' + '0' * 23 + '4')
        r5 = self.create(
            respirator_label='resp_e', respirator_type_label='papr',
            site_label='site_alpha', inspection_due_date='2026-12-24',
            warning_window_days=2, respirator_id='resp_' + '0' * 23 + '5')
        r6 = self.create(
            respirator_label='resp_f', respirator_type_label='half_mask',
            site_label='site_bravo', inspection_due_date='2026-12-22',
            warning_window_days=30, respirator_id='resp_' + '0' * 23 + '0')
        self.registry.quarantine_respirator(
            TENANT_A, r1['respirator_id'], at=BASE)
        self.registry.retire_respirator(
            TENANT_A, r4['respirator_id'], at=BASE)
        listed = self.registry.list_respirators(TENANT_A)
        self.assertEqual(set(listed), {
            'items', 'count', 'evaluated_at', 'evaluated_date'})
        self.assertEqual(listed['evaluated_at'], iso(BASE))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        self.assertEqual(listed['count'], 6)
        self.assertEqual(
            [item['respirator_id'] for item in listed['items']],
            [r6['respirator_id'], r1['respirator_id'], r2['respirator_id'],
             r3['respirator_id'], r4['respirator_id'], r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, status='in_service')['items']],
            [r6['respirator_id'], r2['respirator_id'], r3['respirator_id'],
             r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, status='quarantined')['items']],
            [r1['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, status='retired')['items']],
            [r4['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, site_label='SITE_ALPHA')['items']],
            [r1['respirator_id'], r2['respirator_id'], r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, respirator_type_label='HALF_MASK')['items']],
            [r6['respirator_id'], r1['respirator_id'], r2['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, due=True)['items']],
            [r6['respirator_id'], r1['respirator_id'], r2['respirator_id'],
             r3['respirator_id'], r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, due=False)['items']],
            [r4['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, overdue=True)['items']],
            [r1['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, overdue=False)['items']],
            [r6['respirator_id'], r2['respirator_id'], r3['respirator_id'],
             r4['respirator_id'], r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, limit=2, offset=0)['items']],
            [r6['respirator_id'], r1['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.list_respirators(
                TENANT_A, limit=2, offset=2)['items']],
            [r2['respirator_id'], r3['respirator_id']])
        self.assertEqual(self.registry.list_respirators(
            TENANT_A, limit=2, offset=10)['count'], 0)
        due = self.registry.due_respirators(TENANT_A)
        self.assertIs(due['include_overdue'], True)
        self.assertEqual(due['count'], 5)
        self.assertEqual(
            [item['respirator_id'] for item in due['items']],
            [r1['respirator_id'], r6['respirator_id'], r3['respirator_id'],
             r2['respirator_id'], r5['respirator_id']])
        upcoming = self.registry.due_respirators(
            TENANT_A, include_overdue=False)
        self.assertIs(upcoming['include_overdue'], False)
        self.assertEqual(
            [item['respirator_id'] for item in upcoming['items']],
            [r6['respirator_id'], r3['respirator_id'], r2['respirator_id'],
             r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.due_respirators(
                TENANT_A, site_label='site_alpha')['items']],
            [r1['respirator_id'], r2['respirator_id'], r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.due_respirators(
                TENANT_A, respirator_type_label='full_mask')['items']],
            [r3['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.due_respirators(
                TENANT_A, status='in_service')['items']],
            [r6['respirator_id'], r3['respirator_id'], r2['respirator_id'],
             r5['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in self.registry.due_respirators(
                TENANT_A, limit=2, offset=1)['items']],
            [r6['respirator_id'], r3['respirator_id']])
        self.assertEqual(
            [item['respirator_id'] for item in
             self.registry.overdue_respirators(TENANT_A)['items']],
            [r1['respirator_id']])
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 8)
        self.assertEqual(
            [item['event_id'] for item in all_events['items']],
            list(range(1, 9)))
        self.assertEqual([item['action'] for item in all_events['items']], [
            'created', 'created', 'created', 'created', 'created', 'created',
            'status_changed', 'status_changed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, respirator_id=r1['respirator_id'])['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created')['count'], 6)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 2)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']],
            [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, respirator_id='resp_' + 'f' * 24)['count'], 0)
        # Rollups: site/type/status at one instant.
        roll = self.registry.rollups(TENANT_A)
        self.assertEqual(roll['tenant_id'], TENANT_A)
        self.assertEqual(roll['evaluated_at'], iso(BASE))
        self.assertEqual(roll['evaluated_date'], '2026-12-22')
        self.assertEqual(roll['total'], 6)
        self.assertEqual(roll['due'], 5)
        self.assertEqual(roll['overdue'], 1)
        self.assertEqual(roll['in_warning_window'], 4)
        self.assertEqual(roll['by_status'], {
            'in_service': 4, 'quarantined': 1, 'retired': 1})
        self.assertEqual(roll['by_site'], [
            {'group_key': 'site_alpha', 'site_label': 'site_alpha',
             'total': 3, 'in_service': 2, 'quarantined': 1, 'retired': 0,
             'due': 3, 'overdue': 1},
            {'group_key': 'site_bravo', 'site_label': 'site_bravo',
             'total': 3, 'in_service': 2, 'quarantined': 0, 'retired': 1,
             'due': 2, 'overdue': 0},
        ])
        self.assertEqual(roll['by_type'], [
            {'group_key': 'full_mask', 'respirator_type_label': 'full_mask',
             'total': 2, 'in_service': 1, 'quarantined': 0, 'retired': 1,
             'due': 1, 'overdue': 0},
            {'group_key': 'half_mask', 'respirator_type_label': 'half_mask',
             'total': 3, 'in_service': 2, 'quarantined': 1, 'retired': 0,
             'due': 3, 'overdue': 1},
            {'group_key': 'papr', 'respirator_type_label': 'papr',
             'total': 1, 'in_service': 1, 'quarantined': 0, 'retired': 0,
             'due': 1, 'overdue': 0},
        ])
        self.assertEqual(self.registry.site_type_status_rollups(TENANT_A),
                         roll)
        self.assertEqual(self.registry.site_rollup(TENANT_A)['by_site'],
                         roll['by_site'])
        self.assertEqual(self.registry.type_rollup(TENANT_A)['by_type'],
                         roll['by_type'])
        self.assertEqual(self.registry.status_rollup(TENANT_A)['by_status'],
                         roll['by_status'])
        empty = self.registry.rollups(TENANT_C)
        self.assertEqual(empty['total'], 0)
        self.assertEqual(empty['by_status'], {
            'in_service': 0, 'quarantined': 0, 'retired': 0})
        self.assertEqual(empty['by_site'], [])
        self.assertEqual(empty['by_type'], [])
        # Invalid queries/events/rollups fixed secret-free.
        for kwargs in (
                {'status': 'out_of_service'}, {'status': True},
                {'site_label': 'bad@email.test'},
                {'site_label': SECRET_LABEL},
                {'respirator_type_label': ''},
                {'respirator_type_label': 'a' * 161},
                {'due': 1}, {'overdue': 'yes'},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(rp.RespiratorValidationError) as caught:
                    self.registry.list_respirators(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'include_overdue': 1}, {'site_label': 'bad@email.test'},
                {'respirator_type_label': SECRET_LABEL},
                {'status': 'bad'}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(due=kwargs):
                with self.assertRaises(rp.RespiratorValidationError) as caught:
                    self.registry.due_respirators(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'respirator_id': 'bad id'},
                {'respirator_id': 'resp_bad'},
                {'respirator_id': 'resp_' + 'g' * 24},
                {'respirator_id': SECRET_SENTINEL},
                {'action': 'pass'}, {'action': 'created '}, {'action': 3},
                {'action': True}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}):
            with self.subTest(events=kwargs):
                with self.assertRaises(rp.RespiratorValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' resp_x', 'resp_bad', 'resp_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.registry.get_respirator(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                self.registry.rollups(TENANT_A, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)


class RespiratorIsolationPersistenceTests(RespiratorBase):
    def test_strict_tenant_isolation_same_ids_labels_events_rollups(self):
        fixed_id = 'resp_' + '1' * 24
        a = self.create(
            TENANT_A, respirator_id=fixed_id, actor=ACTOR,
            inspection_due_date='2026-12-24', warning_window_days=3)
        b = self.create(
            TENANT_B, respirator_id=fixed_id, actor=ACTOR_TWO,
            respirator_label='synthetic_respirator_1',
            respirator_type_label='half_mask', site_label='site_alpha',
            inspection_due_date='2026-12-24', warning_window_days=3)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.get_respirator(TENANT_A, fixed_id), a)
        self.assertEqual(self.registry.get_respirator(TENANT_B, fixed_id), b)
        updated_a = self.registry.quarantine_respirator(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'quarantined')
        self.assertEqual(
            self.registry.get_respirator(TENANT_B, fixed_id)['status'],
            'in_service')
        self.assertEqual(self.registry.list_respirators(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_respirators(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.due_respirators(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.due_respirators(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        roll_a = self.registry.rollups(TENANT_A)
        roll_b = self.registry.rollups(TENANT_B)
        self.assertEqual(roll_a['by_status']['quarantined'], 1)
        self.assertEqual(roll_b['by_status']['in_service'], 1)
        self.assertIsNone(self.registry.get_respirator(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_respirators(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.due_respirators(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.rollups(TENANT_C)['by_site'], [])
        for method in ('quarantine_respirator', 'return_to_service',
                       'retire_respirator'):
            with self.assertRaises(rp.RespiratorNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception),
                             'Respirator record not found')
        before_b = self.registry.list_events(TENANT_B)
        with self.assertRaises(rp.RespiratorConflictError) as caught:
            self.create(TENANT_B, respirator_id=fixed_id)
        self.assertEqual(
            str(caught.exception), 'Respirator record already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_b)

    def test_private_persistence_triggers_schema_memory_clock_generator_ast(self):
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'respirators.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'resp_' + '2' * 24

        def fixed_generator(prefix):
            return fixed

        registry = rp.PilotRespiratorRegistry(
            path, now=clock, id_generator=fixed_generator)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            record = registry.create_respirator(
                TENANT_A, **base_record_kwargs())
            self.assertEqual(record['respirator_id'], fixed)
            quarantined = registry.quarantine_respirator(
                TENANT_A, fixed, at=BASE)
            self.assertEqual(quarantined['status'], 'quarantined')
            before_records = registry.list_respirators(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            with self.assertRaises(rp.RespiratorStorageError) as caught:
                registry.create_respirator(
                    TENANT_A, **base_record_kwargs(
                        respirator_label='resp_second'))
            self.assertEqual(
                str(caught.exception), 'Could not allocate respirator id')
            self.assertEqual(registry.list_respirators(TENANT_A),
                             before_records)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with rp.PilotRespiratorRegistry(
                path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, rp.RespiratorRegistry)
            self.assertIsInstance(reopened, rp.RespiratorStore)
            self.assertEqual(reopened.get_respirator(TENANT_A, fixed),
                             quarantined)
            self.assertEqual(reopened.list_respirators(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_respirator(TENANT_A, fixed),
                    lambda: reopened.list_respirators(TENANT_A),
                    lambda: reopened.due_respirators(TENANT_A),
                    lambda: reopened.overdue_respirators(TENANT_A),
                    lambda: reopened.rollups(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.create_respirator(
                        TENANT_A, **base_record_kwargs()),
                    lambda: reopened.update_status(
                        TENANT_A, fixed, 'retired', at=BASE)):
                with self.assertRaises(rp.RespiratorStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Respirator registry storage unavailable')
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {rp.RECORDS_TABLE, rp.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[rp.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[rp.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'compliance',
                'certification', 'medical', 'fit_test', 'fit-test',
                'wearer', 'employee', 'person', 'name', 'licence', 'price',
                'pricing', 'cost', 'currency', 'gps', 'telematics', 'device',
                'provider', 'url', 'tracking', 'notes', 'description',
                'title', 'free_text', 'password', 'secret', 'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            update_base = 'UPDATE ' + rp.RECORDS_TABLE + ' SET '
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + rp.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND respirator_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='in_service', revision=revision+1,"
                " updated_at='2026-12-22T01:00:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T01:00:00.000000+00:00'")
            illegal_updates = (
                (update_base + "respirator_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "respirator_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "respirator_type_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "respirator_type_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "inspection_due_date='2027-01-01',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + 'warning_window_days=99,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "status='quarantined', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "status='in_service', revision=revision+2,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND respirator_id=?'),
                (update_base + "status='in_service', revision=revision+1,"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND respirator_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + rp.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + rp.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT respirator_label, respirator_type_label, site_label,'
                ' inspection_due_date, warning_window_days, status, revision'
                ' FROM ' + rp.RECORDS_TABLE
                + ' WHERE tenant_id=? AND respirator_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row, (
                'synthetic_respirator_1', 'half_mask', 'site_alpha',
                '2026-12-25', 3, 'quarantined', 2))
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + rp.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'phone', b'price', b'customer', b'telematics',
                       b'certification', b'compliance', b'medical',
                       b'fit_test', b'wearer', b'employee', b'free_text'):
            self.assertNotIn(marker, raw)
        with rp.PilotRespiratorRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, rp.RespiratorStore)
            created = memory.create_respirator(
                TENANT_A, **base_record_kwargs())
            done = memory.retire_respirator(
                TENANT_A, created['respirator_id'], at=BASE)
            self.assertEqual(done['status'], 'retired')
        for call in (
                lambda: memory.get_respirator(TENANT_A,
                                              created['respirator_id']),
                lambda: memory.list_respirators(TENANT_A),
                lambda: memory.due_respirators(TENANT_A),
                lambda: memory.rollups(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_respirator(
                    TENANT_A, **base_record_kwargs()),
                lambda: memory.update_status(
                    TENANT_A, created['respirator_id'], 'quarantined',
                    at=BASE)):
            with self.assertRaises(rp.RespiratorStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Respirator registry storage unavailable')
        with rp.PilotRespiratorRegistry(
                ':memory:', now=MutableClock(BASE),
                max_respirators_per_tenant=1) as capped:
            first = capped.create_respirator(
                TENANT_A, **base_record_kwargs())
            with self.assertRaises(rp.RespiratorLimitError) as caught:
                capped.create_respirator(
                    TENANT_A, **base_record_kwargs(
                        respirator_label='resp_two'))
            self.assertEqual(
                str(caught.exception),
                'Respirator record limit reached for this tenant')
            self.assertEqual(capped.list_respirators(TENANT_A)['count'], 1)
            self.assertEqual(capped.list_events(TENANT_A)['count'], 1)
            self.assertEqual(capped.get_respirator(
                TENANT_A, first['respirator_id']), first)
            other = capped.create_respirator(
                TENANT_B, **base_record_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        for bad_now in (42, 'clock', []):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                rp.PilotRespiratorRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                rp.PilotRespiratorRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_cap in (0, 20001, True, False, '5', 1.0):
            with self.assertRaises(rp.RespiratorValidationError) as caught:
                rp.PilotRespiratorRegistry(
                    ':memory:', now=lambda: BASE,
                    max_respirators_per_tenant=bad_cap)
            self.assertIn('max_respirators_per_tenant',
                          str(caught.exception))
        with self.assertRaises(rp.RespiratorValidationError) as caught:
            rp.PilotRespiratorRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(rp.RespiratorValidationError) as caught:
            rp.PilotRespiratorRegistry(
                self.root / 'x' / 'y', now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(rp.RespiratorStorageError) as caught:
            rp.PilotRespiratorRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Respirator registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(rp.RespiratorStorageError):
            rp.PilotRespiratorRegistry(link)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = rp.PilotRespiratorRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(rp.RespiratorError) as caught:
                    reg.create_respirator(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception), 'Respirator clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'resp_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            reg = rp.PilotRespiratorRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(rp.RespiratorError) as caught:
                    reg.create_respirator(TENANT_A, **base_record_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Respirator id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        source_path = Path(rp.__file__)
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
                'pilot_first_aid_kits', 'pilot_inspections',
                'pilot_lifting_equipment', 'pilot_rigging'):
            self.assertNotIn(forbidden_module, imported)
        for error_type in (
                rp.RespiratorValidationError, rp.RespiratorSecretError,
                rp.RespiratorPIIError, rp.RespiratorNotFoundError,
                rp.RespiratorConflictError, rp.RespiratorStateError,
                rp.RespiratorLimitError, rp.RespiratorStorageError):
            self.assertTrue(issubclass(error_type, rp.RespiratorError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(
            rp.RespiratorSecretError, rp.RespiratorValidationError))
        self.assertTrue(issubclass(
            rp.RespiratorPIIError, rp.RespiratorValidationError))
        public_record = self.create()
        rid = public_record['respirator_id']
        updated = self.registry.quarantine_respirator(
            TENANT_A, rid, at=BASE)
        for payload in (public_record, updated,
                        self.registry.list_respirators(TENANT_A),
                        self.registry.due_respirators(TENANT_A),
                        self.registry.rollups(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(public_record['labels_only'], True)
        self.assertIs(public_record['inspection_performed'], False)
        self.assertIs(public_record['real_fit_test_performed'], False)
        self.assertIs(public_record['certification_claimed'], False)
        self.assertIs(public_record['safety_compliance_claimed'], False)
        self.assertIs(public_record['regulatory_compliance_claimed'], False)
        self.assertIs(public_record['live_monitoring_feed'], False)
        self.assertEqual(public_record['external_calls'], 0)
        self.assertEqual(public_record['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', rp.__doc__)
        self.assertIn('fit-test', rp.__doc__)
        self.assertIn('certification', rp.__doc__)
        self.assertIn('regulatory compliance', rp.__doc__)


if __name__ == '__main__':
    unittest.main()

"""A431 deterministic synthetic tests for tenant dewatering pump registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real dewatering pumpes,
inspections, certification, safety/compliance assessment,
regulatory advice, customer/contact personal data, secrets, network,
GPS/telematics, provider, deployment, email or external calls. Proves
caller-supplied labels/due date/warning window, deterministic due/overdue
flags, lifecycle, rollups, append-only audit, tenant isolation and private
storage/trigger protections.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_dewatering_pumps as sh

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
EVAL = T0 + timedelta(hours=12)
TMINUS = T0 - timedelta(days=1)
TENANT_A = 'ten_a431_alpha'
TENANT_B = 'ten_a431_beta'
SECRET_MARKER = 'SYNTHETIC-A431-SECRET-MARKER-6d2b'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'pmp_' + 'a' * 24
FIXED_ID_B = 'pmp_' + 'b' * 24
RECORD_KEYS = {
    'pump_id', 'tenant_id', 'pump_label', 'pump_type_label',
    'site_label', 'service_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_in_maintenance', 'is_retired', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window', 'is_due',
    'is_overdue', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'maintenance_at', 'retired_at', 'revision',
    'record_source', 'labels_only', 'inspection_performed',
    'real_inspection_certification_claimed', 'safety_compliance_claimed',
    'regulatory_advice', 'live_pump_feed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'pump_id', 'action', 'actor', 'at',
    'detail',
}
ENVELOPE_KEYS = {'items', 'count', 'evaluated_at', 'evaluated_date'}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, values):
        self.values = (
            list(values) if isinstance(values, (list, tuple)) else [values])
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._fallback = 0

    def __call__(self, prefix):
        if self._values is not None and self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        self._fallback += 1
        value = prefix + format(self._fallback, '024x')
        self._index += 1
        return value


def valid_args(**overrides):
    value = {
        'pump_label': '  Synthetic Pump 001  ',
        'pump_type_label': '  Synthetic Pump Type A  ',
        'site_label': '  Synthetic Site Alpha  ',
        'service_due_date': '2027-01-05',
        'warning_window_days': 10,
        'actor': '  synthetic-safety-coordinator  ',
    }
    value.update(overrides)
    return value


class DewateringPumpBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = sh.PilotDewateringPumpRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=sh.DewateringPumpError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        self.assertNotIn(EMAIL_FIXTURE, str(error))
        self.assertNotIn(PHONE_FIXTURE, str(error))
        self.assertNotIn(URL_FIXTURE, str(error))
        return error


class CreateValidationTests(DewateringPumpBase):
    def test_create_exact_keys_labels_dates_windows_honesty_redaction_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_pump(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['pump_id'],
             created['pump_label'], created['pump_type_label'],
             created['site_label'], created['service_due_date'],
             created['warning_window_days'], created['status'],
             created['is_in_service'], created['is_in_maintenance'],
             created['is_retired'], created['evaluated_at'],
             created['evaluated_date'], created['days_until_due'],
             created['is_in_warning_window'], created['is_due'],
             created['is_overdue'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['maintenance_at'], created['retired_at'],
             created['revision'], created['record_source'],
             created['labels_only'], created['inspection_performed'],
             created['real_inspection_certification_claimed'],
             created['safety_compliance_claimed'],
             created['regulatory_advice'], created['live_pump_feed'],
             created['external_calls']),
            (TENANT_A, 'pmp_' + '0' * 23 + '1', 'Synthetic Pump 001',
             'Synthetic Pump Type A', 'Synthetic Site Alpha',
             '2027-01-05', 10, 'in_service', True, False, False, iso(T0),
             '2026-12-22', 14, False, False, False, iso(T0),
             'synthetic-safety-coordinator', iso(T0),
             'synthetic-safety-coordinator', iso(T0), None, None, 1,
             'caller_supplied_synthetic', True, False, False, False, False,
             False, 0))
        self.assertEqual(
            store.get_pump(TENANT_A, created['pump_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['pump_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['pump_id'], 'created',
             'synthetic-safety-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'pump_label': 'Synthetic Pump 001',
            'pump_type_label': 'Synthetic Pump Type A',
            'site_label': 'Synthetic Site Alpha',
            'service_due_date': '2027-01-05',
            'warning_window_days': 10,
            'status': 'in_service',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'inspection_performed': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'live_pump_feed': False,
            'external_calls': 0,
        })

        # Date object accepted, warning window 0, secret actor redacted.
        second = store.create_pump(
            TENANT_A, **valid_args(
                pump_label='Synthetic Pump 002',
                service_due_date=date(2027, 2, 1),
                warning_window_days=0,
                actor=SECRET_ASSIGNMENT))
        self.assertEqual(second['service_due_date'], '2027-02-01')
        self.assertEqual(second['days_until_due'], 41)
        self.assertIs(second['is_due'], False)
        self.assertEqual(second['created_by'], sh.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, pump_id=second['pump_id'])[0]['actor'],
            sh.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_pumps(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (sh.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_pump(value, **base),
                sh.DewateringPumpValidationError, status=422)
        for key in ('pump_label', 'pump_type_label', 'site_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (sh.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_pump(
                        TENANT_A, **kwargs),
                    sh.DewateringPumpValidationError, status=422)
        for bad_date in (
                None, '', '2027-1-5', '2027-01-05T00:00:00', '20270105',
                '2027-02-30', datetime(2027, 1, 5), 20270105, True, [], {}):
            self.assert_safe_error(
                lambda value=bad_date: store.create_pump(
                    TENANT_A, **valid_args(service_due_date=value)),
                sh.DewateringPumpValidationError, status=422)
        for bad_window in (
                None, True, False, -1, sh.MAX_WARNING_WINDOW_DAYS + 1,
                1.0, '14', [], {}):
            self.assert_safe_error(
                lambda value=bad_window: store.create_pump(
                    TENANT_A, **valid_args(warning_window_days=value)),
                sh.DewateringPumpValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (sh.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_pump(
                    TENANT_A, **valid_args(actor=value)),
                sh.DewateringPumpValidationError, status=422)
        for bad_id in ('', 'pmp_1', 'PMP_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_pump(
                    TENANT_A, **base, pump_id=value),
                sh.DewateringPumpValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'licence': 'x'}, {'regulator': 'x'}, {'certification': True},
                {'safety': 'passed'}, {'compliance': 'ok'},
                {'inspection_result': 'pass'}, {'tracking_url': 'x'},
                {'gps': '1,2'}, {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.create_pump(
                    TENANT_A, **base, **values),
                sh.DewateringPumpValidationError, status=422)
        self.assertEqual(store.list_pumps(TENANT_A)['count'],
                         before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_pumps(TENANT_B)['items'], [])


class LifecycleTests(DewateringPumpBase):
    def test_lifecycle_legal_and_illegal_transitions_events_redaction_and_terminal(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_pump(TENANT_A, **valid_args())
        eid = first['pump_id']
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, eid, 'in_service'),
            sh.DewateringPumpStateError, status=409)
        self.assertEqual(store.get_pump(TENANT_A, eid), first)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        maintenance = store.start_maintenance(
            TENANT_A, eid, actor='maintenance-actor',
            at=T0 + timedelta(hours=1))
        self.assertEqual(
            (maintenance['status'], maintenance['is_in_service'],
             maintenance['is_in_maintenance'], maintenance['is_retired'],
             maintenance['maintenance_at'], maintenance['retired_at'],
             maintenance['revision'], maintenance['updated_by'],
             maintenance['updated_at'], maintenance['status_changed_at']),
            ('maintenance', False, True, False,
             iso(T0 + timedelta(hours=1)), None, 2, 'maintenance-actor',
             iso(T0 + timedelta(hours=1)), iso(T0 + timedelta(hours=1))))
        self.assert_safe_error(
            lambda: store.start_maintenance(TENANT_A, eid),
            sh.DewateringPumpStateError, status=409)
        returned = store.return_to_service(
            TENANT_A, eid, actor='return-actor',
            at=T0 + timedelta(hours=2))
        self.assertEqual(
            (returned['status'], returned['is_in_service'],
             returned['maintenance_at'], returned['retired_at'],
             returned['revision'], returned['updated_by']),
            ('in_service', True, iso(T0 + timedelta(hours=1)), None, 3,
             'return-actor'))
        self.assert_safe_error(
            lambda: store.return_to_service(TENANT_A, eid),
            sh.DewateringPumpStateError, status=409)
        retired = store.retire_pump(
            TENANT_A, eid, actor='retire-actor',
            at=T0 + timedelta(hours=3))
        self.assertEqual(
            (retired['status'], retired['is_retired'],
             retired['is_in_maintenance'], retired['maintenance_at'],
             retired['retired_at'], retired['revision'], retired['updated_by'],
             retired['updated_at'], retired['status_changed_at']),
            ('retired', True, False, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=3)), 4, 'retire-actor',
             iso(T0 + timedelta(hours=3)), iso(T0 + timedelta(hours=3))))
        before_terminal = store.get_pump(TENANT_A, eid)
        event_count = len(store.list_events(TENANT_A))
        for target in ('in_service', 'maintenance', 'retired'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, eid, value),
                sh.DewateringPumpStateError, status=409)
        self.assertEqual(store.get_pump(TENANT_A, eid), before_terminal)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        events = store.list_events(TENANT_A, pump_id=eid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_status': 'in_service', 'to_status': 'maintenance',
            'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_status': 'maintenance', 'to_status': 'in_service',
            'revision': 3})
        self.assertEqual(events[3]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 4})
        self.assertEqual(
            [(item['actor'], item['at']) for item in events[1:]],
            [('maintenance-actor', iso(T0 + timedelta(hours=1))),
             ('return-actor', iso(T0 + timedelta(hours=2))),
             ('retire-actor', iso(T0 + timedelta(hours=3)))])
        self.assertEqual(
            store.list_events(TENANT_A, action='status_changed')[0]['detail'],
            {'from_status': 'in_service', 'to_status': 'maintenance',
             'revision': 2})

        # Direct in_service -> retired is legal; sensitive actor redacted.
        second = store.create_pump(
            TENANT_A, **valid_args(pump_label='Synthetic Pump 002'))
        direct_retired = store.retire_pump(
            TENANT_A, second['pump_id'], actor=SECRET_ASSIGNMENT,
            at=T0 + timedelta(minutes=30))
        self.assertEqual(
            (direct_retired['status'], direct_retired['maintenance_at'],
             direct_retired['retired_at'], direct_retired['updated_by'],
             direct_retired['revision']),
            ('retired', None, iso(T0 + timedelta(minutes=30)), sh.REDACTED, 2))
        self.assertEqual(store.list_events(
            TENANT_A, pump_id=second['pump_id'])[-1]['actor'],
            sh.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_status in (None, '', 'In_Service', 'out_of_service', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second['pump_id'], value),
                sh.DewateringPumpValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'pmp_' + 'f' * 24, 'maintenance'),
            sh.DewateringPumpNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Dewatering pump not found')
        self.assert_safe_error(
            lambda: store.start_maintenance(TENANT_B, eid),
            sh.DewateringPumpNotFoundError, status=404)

    def test_flow_rate_label_history_events_filters_isolation_and_errors(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        pump = store.create_pump(TENANT_A, **valid_args())
        eid = pump['pump_id']
        first = store.record_flow_rate(
            TENANT_A, eid, flow_rate_label='  Synthetic Flow Label 50 L/s  ',
            actor='  ops  ', at=T0)
        self.assertEqual(set(first), EVENT_KEYS)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['pump_id'], eid)
        self.assertEqual(first['action'], 'flow_rate_recorded')
        self.assertEqual(first['actor'], 'ops')
        self.assertEqual(first['at'], iso(T0))
        self.assertEqual(first['detail'], {
            'pump_label': 'Synthetic Pump 001',
            'site_label': 'Synthetic Site Alpha',
            'flow_rate_label': 'Synthetic Flow Label 50 L/s',
        })
        second = store.record_flow_rate(
            TENANT_A, eid, flow_rate_label='Synthetic Flow Label 75 L/s',
            actor=SECRET_ASSIGNMENT, at=T0 + timedelta(hours=1))
        self.assertEqual(second['action'], 'flow_rate_recorded')
        self.assertEqual(second['actor'], sh.REDACTED)
        self.assertEqual(second['at'], iso(T0 + timedelta(hours=1)))
        third = store.log_flow_rate(
            TENANT_A, eid, flow_rate_label='Synthetic Flow Label 90 L/s',
            at=T0 + timedelta(hours=2))
        self.assertEqual(third['action'], 'flow_rate_recorded')
        self.assertEqual(third['actor'], 'system')
        history = store.list_flow_rate_history(TENANT_A)
        self.assertEqual(history, [first, second, third])
        self.assertEqual(store.flow_rate_history(TENANT_A), history)
        self.assertEqual(
            store.list_flow_rate_history(TENANT_A, eid), history)
        self.assertEqual(
            store.list_events(TENANT_A, action='flow_rate_recorded'), history)
        self.assertEqual(
            store.list_events(TENANT_A, pump_id=eid)[0]['action'], 'created')
        self.assertEqual(
            [row['action'] for row in store.list_events(TENANT_A)],
            ['created', 'flow_rate_recorded', 'flow_rate_recorded',
             'flow_rate_recorded'])
        # Flow-rate history events do not mutate pump metadata/revision.
        self.assertEqual(store.get_pump(TENANT_A, eid, at=T0), pump)
        for offset in range(len(history) + 2):
            page = store.list_flow_rate_history(
                TENANT_A, limit=1, offset=offset)
            self.assertEqual(page, history[offset:offset + 1])
        self.assertEqual(store.list_flow_rate_history(
            TENANT_A, limit=500, offset=100000), [])
        other = store.create_pump(
            TENANT_A, **valid_args(pump_label='Synthetic Pump Flow Other'))
        store.record_flow_rate(
            TENANT_A, other['pump_id'],
            flow_rate_label='Synthetic Flow Label Other')
        self.assertEqual(
            store.list_flow_rate_history(TENANT_A, eid), history)
        self.assertEqual(
            len(store.list_flow_rate_history(TENANT_A, other['pump_id'])), 1)
        self.assertEqual(store.list_flow_rate_history(TENANT_B), [])
        missing = self.assert_safe_error(
            lambda: store.record_flow_rate(
                TENANT_A, FIXED_ID_A, flow_rate_label='Synthetic Missing'),
            sh.DewateringPumpNotFoundError, status=404)
        self.assertEqual(str(missing), 'Dewatering pump not found')
        self.assert_safe_error(
            lambda: store.record_flow_rate(
                TENANT_B, eid, flow_rate_label='Synthetic Foreign'),
            sh.DewateringPumpNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.list_flow_rate_history(TENANT_A, 'bad'),
            sh.DewateringPumpValidationError, status=422)
        for bad_label in ('', '   ', 'bad\nlabel', 'bad\x00label',
                          'x' * 161, EMAIL_FIXTURE, PHONE_FIXTURE,
                          URL_FIXTURE, SECRET_ASSIGNMENT):
            self.assert_safe_error(
                lambda value=bad_label: store.record_flow_rate(
                    TENANT_A, eid, flow_rate_label=value))
        for bad_actor in ('', 'bad\x00actor', 123, 'a' * 255):
            self.assert_safe_error(
                lambda value=bad_actor: store.record_flow_rate(
                    TENANT_A, eid, flow_rate_label='Synthetic Flow Actor',
                    actor=value),
                sh.DewateringPumpValidationError, status=422)
        self.assert_safe_error(
            lambda: store.record_flow_rate(
                TENANT_A, eid, flow_rate_label='Synthetic Flow Bad At',
                at=datetime(2026, 12, 22)),
            sh.DewateringPumpValidationError, status=422)
        for bad_limit in (0, 501, True, '2'):
            self.assert_safe_error(
                lambda value=bad_limit: store.list_flow_rate_history(
                    TENANT_A, limit=value))
        for bad_offset in (-1, 100001, True, '0'):
            self.assert_safe_error(
                lambda value=bad_offset: store.list_flow_rate_history(
                    TENANT_A, offset=value))
        self.assertEqual(store.list_flow_rate_history(TENANT_A, eid), history)
        self.assertEqual(len(store.list_flow_rate_history(TENANT_A)), 4)


class DueFlagsAndQueryTests(DewateringPumpBase):
    def test_due_overdue_boundaries_filters_pagination_due_query_and_clock(self):
        clock = FakeClock([EVAL])
        ids = ['pmp_' + str(n) * 24 for n in range(1, 7)]
        store = self.make_store(now=clock, id_generator=DeterministicIds(ids))
        eq1 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 001',
            pump_type_label='Synthetic Pump Type A',
            site_label='Synthetic Site Alpha',
            service_due_date='2026-12-23', warning_window_days=1,
            at=T0 + timedelta(minutes=1)))
        eq2 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 002',
            pump_type_label='Synthetic Pump Type A',
            site_label='Synthetic Site Alpha',
            service_due_date='2026-12-22', warning_window_days=0,
            at=T0 + timedelta(minutes=2)))
        eq3 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 003',
            pump_type_label='Synthetic Pump Type B',
            site_label='Synthetic Site Beta',
            service_due_date='2026-12-21', warning_window_days=1,
            at=T0 + timedelta(minutes=3)))
        eq4 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 004',
            pump_type_label='Synthetic Pump Type B',
            site_label='Synthetic Site Beta',
            service_due_date='2026-12-24', warning_window_days=1,
            at=T0 + timedelta(minutes=4)))
        eq5 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 005',
            pump_type_label='Synthetic Pump Type A',
            site_label='Synthetic Site Alpha',
            service_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=5)))
        store.start_maintenance(TENANT_A, eq5['pump_id'],
                                   at=T0 + timedelta(minutes=7))
        eq6 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump 006',
            pump_type_label='Synthetic Pump Type A',
            site_label='Synthetic Site Alpha',
            service_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=6)))
        store.retire_pump(TENANT_A, eq6['pump_id'],
                               at=T0 + timedelta(minutes=8))
        self.assertEqual(
            (eq1['pump_id'], eq2['pump_id'], eq3['pump_id'],
             eq4['pump_id'], eq5['pump_id'], eq6['pump_id']),
            tuple(ids))

        listing = store.list_pumps(TENANT_A)
        self.assertEqual(set(listing), ENVELOPE_KEYS)
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['evaluated_at'], iso(EVAL))
        self.assertEqual(listing['evaluated_date'], '2026-12-22')
        self.assertEqual(
            [item['pump_id'] for item in listing['items']],
            [eq6['pump_id'], eq5['pump_id'], eq4['pump_id'],
             eq3['pump_id'], eq2['pump_id'], eq1['pump_id']])
        by_id = {item['pump_id']: item for item in listing['items']}
        self.assertEqual(
            [(by_id[ids[i]]['days_until_due'],
              by_id[ids[i]]['is_in_warning_window'],
              by_id[ids[i]]['is_due'], by_id[ids[i]]['is_overdue'])
             for i in range(6)],
            [(1, True, True, False), (0, True, True, False),
             (-1, False, True, True), (2, False, False, False),
             (-1, False, True, True), (-1, False, False, False)])
        self.assertIs(by_id[ids[5]]['is_retired'], True)
        self.assertIs(by_id[ids[4]]['is_in_maintenance'], True)

        self.assertEqual(
            store.list_pumps(TENANT_A, status='maintenance')['items'],
            [store.get_pump(TENANT_A, eq5['pump_id'])])
        self.assertEqual(
            store.list_pumps(TENANT_A, status='retired')['items'],
            [store.get_pump(TENANT_A, eq6['pump_id'])])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, site_label='  synthetic site beta  ')['items']],
            [eq4['pump_id'], eq3['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A,
                pump_type_label='synthetic pump type a')[
                    'items']],
            [eq6['pump_id'], eq5['pump_id'], eq2['pump_id'],
             eq1['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, status='in_service', site_label='Synthetic Site Beta'
            )['items']],
            [eq4['pump_id'], eq3['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, due=True)['items']],
            [eq5['pump_id'], eq3['pump_id'], eq2['pump_id'],
             eq1['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, overdue=True)['items']],
            [eq5['pump_id'], eq3['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, due=False)['items']],
            [eq6['pump_id'], eq4['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, overdue=False)['items']],
            [eq6['pump_id'], eq4['pump_id'], eq2['pump_id'],
             eq1['pump_id']])
        self.assertEqual(
            [item['pump_id'] for item in store.list_pumps(
                TENANT_A, status='in_service', overdue=True)['items']],
            [eq3['pump_id']])
        page = store.list_pumps(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['pump_id'] for item in page['items']],
            [eq5['pump_id'], eq4['pump_id']])
        self.assertEqual(page['count'], 2)
        self.assertEqual(
            store.list_pumps(TENANT_A, limit=1, offset=8),
            {'items': [], 'count': 0, 'evaluated_at': iso(EVAL),
             'evaluated_date': '2026-12-22'})

        due = store.due_pumps(TENANT_A)
        self.assertEqual(set(due), ENVELOPE_KEYS)
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            [item['pump_id'] for item in due['items']],
            [eq3['pump_id'], eq5['pump_id'], eq2['pump_id'],
             eq1['pump_id']])
        warning_only = store.due_pumps(TENANT_A, include_overdue=False)
        self.assertEqual(
            [item['pump_id'] for item in warning_only['items']],
            [eq2['pump_id'], eq1['pump_id']])
        due_page = store.due_pumps(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['pump_id'] for item in due_page['items']],
            [eq5['pump_id'], eq2['pump_id']])

        # Earlier evaluation date changes flags deterministically.
        early3 = store.get_pump(TENANT_A, eq3['pump_id'], at=TMINUS)
        self.assertEqual(
            (early3['evaluated_date'], early3['days_until_due'],
             early3['is_in_warning_window'], early3['is_due'],
             early3['is_overdue']),
            ('2026-12-21', 0, True, True, False))
        early2 = store.get_pump(TENANT_A, eq2['pump_id'], at=TMINUS)
        self.assertIs(early2['is_due'], False)
        self.assertIs(early2['is_overdue'], False)
        # Injected clock drives evaluation when explicit at omitted.
        clock.values = [TMINUS]
        self.assertEqual(
            store.get_pump(TENANT_A, eq3['pump_id'])[
                'evaluated_date'], '2026-12-21')
        clock_listing = store.list_pumps(TENANT_A)
        self.assertEqual(clock_listing['evaluated_at'], iso(TMINUS))
        self.assertEqual(clock_listing['evaluated_date'], '2026-12-21')
        self.assertEqual(
            {item['pump_id']: item for item in clock_listing['items']}[
                eq3['pump_id']]['is_overdue'], False)
        # Explicit at bypasses a failing clock and normalizes timezone to UTC.
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(
            store.get_pump(TENANT_A, eq3['pump_id'], at=EVAL)[
                'is_overdue'], True)
        at_plus8 = datetime(2026, 12, 23, 7, 30, tzinfo=timezone(
            timedelta(hours=8)))
        self.assertEqual(
            store.list_pumps(TENANT_A, at=at_plus8)['evaluated_at'],
            iso(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)))
        self.assertEqual(
            store.list_pumps(TENANT_A, at=at_plus8)['evaluated_date'],
            '2026-12-22')

        for kwargs in (
                {'status': 'out_of_service'}, {'due': 1}, {'due': 'yes'},
                {'overdue': 0}, {'overdue': 'no'}, {'limit': 0},
                {'limit': True}, {'offset': -1},
                {'offset': sh.MAX_LIST_OFFSET + 1},
                {'site_label': SECRET_ASSIGNMENT},
                {'pump_type_label': EMAIL_FIXTURE}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_pumps(
                    TENANT_A, at=EVAL, **values),
                sh.DewateringPumpValidationError, status=422)
        for kwargs in (
                {'include_overdue': 'yes'}, {'include_overdue': 1},
                {'limit': 0}, {'offset': -1}, {'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.due_pumps(
                    TENANT_A, **values),
                sh.DewateringPumpValidationError, status=422)


class RollupsHistoryIsolationTests(DewateringPumpBase):
    def test_rollups_history_aliases_filters_and_tenant_isolation(self):
        fixed_c = 'pmp_' + 'c' * 24
        fixed_d = 'pmp_' + 'd' * 24
        store = self.make_store(
            now=FakeClock([EVAL]),
            id_generator=DeterministicIds([
                FIXED_ID_A, FIXED_ID_B, fixed_c, fixed_d]))
        r1 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump A1',
            pump_type_label='Synthetic CO2 Type',
            site_label='Synthetic Site Beta',
            service_due_date='2026-12-23', warning_window_days=3,
            at=T0 + timedelta(minutes=1)))
        r2 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Pump A2',
            pump_type_label='Synthetic CO2 Type',
            site_label='Synthetic Site Beta',
            service_due_date='2026-12-20', warning_window_days=3,
            at=T0 + timedelta(minutes=2)))
        store.start_maintenance(TENANT_A, r2['pump_id'],
                                   at=T0 + timedelta(minutes=5))
        r3 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Hose Reel B1',
            pump_type_label='Synthetic Hose Reel Type',
            site_label='Synthetic Site Alpha',
            service_due_date='2027-01-10', warning_window_days=5,
            at=T0 + timedelta(minutes=3)))
        store.retire_pump(TENANT_A, r3['pump_id'],
                               at=T0 + timedelta(minutes=6))
        r4 = store.create_pump(TENANT_A, **valid_args(
            pump_label='Synthetic Hose Reel B2',
            pump_type_label='Synthetic Hose Reel Type',
            site_label='Synthetic Site Alpha',
            service_due_date='2026-12-24', warning_window_days=2,
            at=T0 + timedelta(minutes=4)))
        self.assertEqual(
            (r1['pump_id'], r2['pump_id'], r3['pump_id'],
             r4['pump_id']),
            (FIXED_ID_A, FIXED_ID_B, fixed_c, fixed_d))

        expected_rollups = {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(EVAL),
            'evaluated_date': '2026-12-22',
            'total': 4,
            'due': 3,
            'overdue': 1,
            'in_warning_window': 2,
            'by_status': {
                'in_service': 2, 'maintenance': 1, 'retired': 1},
            'by_site': [
                {'site_label': 'Synthetic Site Alpha', 'total': 2,
                 'in_service': 1, 'maintenance': 0, 'retired': 1,
                 'due': 1, 'overdue': 0},
                {'site_label': 'Synthetic Site Beta', 'total': 2,
                 'in_service': 1, 'maintenance': 1, 'retired': 0,
                 'due': 2, 'overdue': 1},
            ],
            'by_type': [
                {'pump_type_label': 'Synthetic CO2 Type', 'total': 2,
                 'in_service': 1, 'maintenance': 1, 'retired': 0,
                 'due': 2, 'overdue': 1},
                {'pump_type_label': 'Synthetic Hose Reel Type',
                 'total': 2, 'in_service': 1, 'maintenance': 0,
                 'retired': 1, 'due': 1, 'overdue': 0},
            ],
        }
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.site_type_status_rollups(TENANT_A),
                         expected_rollups)
        self.assertEqual(store.rollups('ten_a431_unknown'), {
            'tenant_id': 'ten_a431_unknown', 'evaluated_at': iso(EVAL),
            'evaluated_date': '2026-12-22', 'total': 0, 'due': 0,
            'overdue': 0, 'in_warning_window': 0,
            'by_status': {'in_service': 0, 'maintenance': 0, 'retired': 0},
            'by_site': [], 'by_type': []})

        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 6)
        self.assertEqual(
            [item['event_id'] for item in events], list(range(1, 7)))
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'created', 'status_changed', 'created',
             'status_changed', 'created'])
        self.assertEqual(
            [item['pump_id'] for item in events],
            [FIXED_ID_A, FIXED_ID_B, FIXED_ID_B, fixed_c, fixed_c, fixed_d])
        self.assertEqual(
            [item['action'] for item in store.list_events(
                TENANT_A, pump_id=FIXED_ID_B)],
            ['created', 'status_changed'])
        self.assertEqual(len(store.list_events(TENANT_A, action='created')), 4)
        self.assertEqual(
            [item['event_id'] for item in store.list_events(
                TENANT_A, limit=2, offset=2)],
            [3, 4])
        self.assertEqual(store.list_events(TENANT_A, action='created',
                                           limit=2, offset=1),
                         [events[1], events[3]])
        self.assertEqual(store.list_history(TENANT_A), events)
        self.assertEqual(store.list_audit(TENANT_A), events)

        # Strict tenant isolation with same explicit id/labels.
        other = store.create_pump(
            TENANT_B, **valid_args(
                pump_label='Synthetic Pump A1',
                pump_type_label='Synthetic CO2 Type',
                site_label='Synthetic Site Beta',
                service_due_date='2026-12-20', warning_window_days=3,
                at=T0 + timedelta(minutes=7)),
            pump_id=FIXED_ID_A)
        self.assertEqual(
            (other['tenant_id'], other['pump_id'], other['status'],
             other['is_overdue'], other['days_until_due']),
            (TENANT_B, FIXED_ID_A, 'in_service', True, -2))
        store.start_maintenance(TENANT_A, FIXED_ID_A,
                                   at=T0 + timedelta(minutes=8))
        self.assertEqual(store.get_pump(
            TENANT_A, FIXED_ID_A)['status'], 'maintenance')
        self.assertEqual(store.get_pump(
            TENANT_B, FIXED_ID_A, at=T0 + timedelta(minutes=7)), other)
        self.assertEqual(store.rollups(TENANT_B)['total'], 1)
        self.assertEqual(store.rollups(TENANT_B)['overdue'], 1)
        self.assertEqual(store.rollups(TENANT_B)['by_status'], {
            'in_service': 1, 'maintenance': 0, 'retired': 0})
        self.assertEqual(len(store.list_events(TENANT_A)), 7)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_pump(
            TENANT_A, 'pmp_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.retire_pump(TENANT_B, FIXED_ID_B),
            sh.DewateringPumpNotFoundError, status=404)
        self.assertEqual(store.list_events('ten_a431_unknown'), [])
        self.assertEqual(store.due_pumps('ten_a431_unknown')['count'], 0)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'pump_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                sh.DewateringPumpValidationError, status=422)


class PersistenceTriggersTests(DewateringPumpBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'safety-pump'
            path = private_dir / 'dewatering_pump.sqlite3'
            with sh.PilotDewateringPumpRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_pump(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], sh.REDACTED)
                store.start_maintenance(
                    TENANT_A, created['pump_id'],
                    actor='maintenance-actor', at=T0 + timedelta(minutes=10))
                final = store.retire_pump(
                    TENANT_A, created['pump_id'], actor='retire-actor',
                    at=T0 + timedelta(minutes=20))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            self.assertNotIn(EMAIL_FIXTURE.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    'pilot_dewatering_pumps', 'pilot_dewatering_pump_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_dewatering_pumps)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_dewatering_pump_events)')}
                self.assertTrue({
                    'tenant_id', 'pump_id', 'pump_label', 'pump_key',
                    'pump_type_label', 'pump_type_key',
                    'site_label', 'site_key', 'service_due_date',
                    'warning_window_days', 'status', 'created_at',
                    'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'maintenance_at', 'retired_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'pump_id', 'action',
                    'actor', 'at', 'detail'} <= event_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'address', 'licence', 'license',
                        'recipient', 'message', 'note', 'notes',
                        'inspection_result', 'certification', 'certificate',
                        'safety', 'compliance', 'regulatory', 'advice',
                        'regulator', 'tracking_url', 'gps', 'telematics',
                        'secret', 'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = sh.PilotDewateringPumpRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_pump(
                TENANT_A, created['pump_id'],
                at=T0 + timedelta(minutes=20)), final)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(history[0]['actor'], sh.REDACTED)
            self.assertEqual(history[1]['detail'], {
                'from_status': 'in_service', 'to_status': 'maintenance',
                'revision': 2})
            self.assertEqual(history[2]['detail'], {
                'from_status': 'maintenance', 'to_status': 'retired',
                'revision': 3})
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [final, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_dewatering_pumps WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_dewatering_pumps SET pump_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET pump_type_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET site_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET service_due_date=? '
                 'WHERE tenant_id=?', ('2027-12-31', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET warning_window_days=? '
                 'WHERE tenant_id=?', (99, TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('in_service', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('maintenance', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('retired', TENANT_A)),
                ('UPDATE pilot_dewatering_pumps SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_dewatering_pump_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_dewatering_pump_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_dewatering_pumps '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_dewatering_pump_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                row = db.execute(
                    'SELECT status, pump_label, service_due_date, '
                    'warning_window_days, revision FROM pilot_dewatering_pumps '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('retired', 'Synthetic Pump 001',
                                 '2027-01-05', 10, 3))
            self.assertEqual(reopened.get_pump(
                TENANT_A, created['pump_id'],
                at=T0 + timedelta(minutes=20)), final)

        source = Path(sh.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'})
        for forbidden in ('urllib', 'requests', 'socket', 'httpx', 'aiohttp'):
            self.assertNotIn(forbidden, source)
        self.assertEqual(sh.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(sh.STATUSES, ('in_service', 'maintenance', 'retired'))
        self.assertEqual(sh.ACTIVE_STATUSES, ('in_service', 'maintenance'))
        self.assertEqual(sh.LEGAL_TRANSITIONS, {
            'in_service': ('maintenance', 'retired'),
            'maintenance': ('in_service', 'retired'),
            'retired': ()})
        self.assertEqual(sh.EVENT_ACTIONS, ('created', 'status_changed', 'flow_rate_recorded'))
        self.assertEqual(sh.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertIs(sh.PilotDewateringPumpRegistry, sh.PilotDewateringPumpStore)
        self.assertIs(sh.PilotDewateringPumpRegistry, sh.DewateringPumpRegistry)
        self.assertIs(sh.PilotDewateringPumpRegistry, sh.DewateringPumpStore)


class ClockQuotaStorageTests(DewateringPumpBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = sh.PilotDewateringPumpRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_pump(TENANT_A, **valid_args())
            self.assertEqual(record['created_at'], iso(T0), label)
            self.assertEqual(record['updated_at'], iso(T0), label)
            self.assertEqual(record['status_changed_at'], iso(T0), label)
            self.assertEqual(record['evaluated_at'], iso(T0), label)
            self.assertEqual(store.list_events(TENANT_A)[0]['at'], iso(T0))
        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 22, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('bad clock')))
            record = store.create_pump(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['evaluated_at'], iso(T0))
            moved = store.start_maintenance(
                TENANT_A, record['pump_id'], at=at_value)
            self.assertEqual(moved['maintenance_at'], iso(T0))
            self.assertEqual(moved['revision'], 2)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = sh.PilotDewateringPumpRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_pump(TENANT_A, **valid_args()),
                sh.DewateringPumpValidationError, status=422)
            record = store.create_pump(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.start_maintenance(
                    TENANT_A, record['pump_id']),
                sh.DewateringPumpValidationError, status=422)
        raising = sh.PilotDewateringPumpRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_pump(TENANT_A, **valid_args()),
            sh.DewateringPumpValidationError, status=422)
        self.assertEqual(
            raising.list_pumps(TENANT_A, at=T0)['count'], 0)
        record = raising.create_pump(
            TENANT_A, **valid_args(at=T0))
        self.assertEqual(raising.rollups(TENANT_A, at=T0)['total'], 1)
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.start_maintenance(
                    TENANT_A, record['pump_id'], at=value),
                sh.DewateringPumpValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.list_pumps(
                    TENANT_A, at=value),
                sh.DewateringPumpValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.due_pumps(
                    TENANT_A, at=value),
                sh.DewateringPumpValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.rollups(
                    TENANT_A, at=value),
                sh.DewateringPumpValidationError, status=422)
        self.assertEqual(raising.get_pump(
            TENANT_A, record['pump_id'], at=T0), record)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_pumps_per_tenant=2)
        first = limited.create_pump(
            TENANT_A, **valid_args(pump_label='Synthetic One'))
        second = limited.create_pump(
            TENANT_A, **valid_args(pump_label='Synthetic Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_pump(
                TENANT_A, **valid_args(pump_label='Synthetic Three')),
            sh.DewateringPumpLimitError, status=409)
        self.assertEqual(limited.list_pumps(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_pump(
            TENANT_A, first['pump_id']), first)
        self.assertEqual(limited.get_pump(
            TENANT_A, second['pump_id']), second)
        b_first = limited.create_pump(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['status']), (TENANT_B, 'in_service'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_pump(
            TENANT_A, **valid_args(), pump_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_pump(
                TENANT_A, **valid_args(), pump_id=FIXED_ID_A),
            sh.DewateringPumpConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_pumps(TENANT_A)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_pump(TENANT_A, **valid_args()),
            sh.DewateringPumpValidationError, status=422)
        self.assertEqual(bad_gen.list_pumps(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_pump(TENANT_A, **valid_args()),
            sh.DewateringPumpValidationError, status=422)
        self.assertEqual(wrong_prefix.list_pumps(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_pump(
            TENANT_A, **valid_args())
        self.assertEqual(first_collision['pump_id'], FIXED_ID_A)
        second_collision = collision.create_pump(
            TENANT_A, **valid_args(pump_label='Synthetic Collision'))
        self.assertEqual(second_collision['pump_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_pump(
            TENANT_A, **valid_args())['pump_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_pump(
                TENANT_A, **valid_args(pump_label='Synthetic Duplicate')),
            sh.DewateringPumpStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_pumps(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_pump(TENANT_A, **valid_args()),
                lambda: closed.get_pump(TENANT_A, FIXED_ID_A),
                lambda: closed.list_pumps(TENANT_A),
                lambda: closed.due_pumps(TENANT_A),
                lambda: closed.rollups(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'maintenance'),
                lambda: closed.start_maintenance(TENANT_A, FIXED_ID_A),
                lambda: closed.return_to_service(TENANT_A, FIXED_ID_A),
                lambda: closed.retire_pump(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, sh.DewateringPumpStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_pumps_per_tenant': 0},
                       {'max_pumps_per_tenant': True},
                       {'max_pumps_per_tenant':
                        sh.HARD_MAX_PUMPS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: sh.PilotDewateringPumpRegistry(
                    ':memory:', **values), sh.DewateringPumpError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'fe-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'sh.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: sh.PilotDewateringPumpRegistry(
                        value, now=FakeClock([T0])),
                    sh.DewateringPumpStorageError, status=503)


if __name__ == '__main__':
    unittest.main()

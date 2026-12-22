"""A399 deterministic synthetic tests for tenant fire equipment registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real fire
equipment, inspections, certification, safety/compliance assessment,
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

from corridor_lifeline import pilot_fire_equipment as fe

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
EVAL = T0 + timedelta(hours=12)
TMINUS = T0 - timedelta(days=1)
TENANT_A = 'ten_a399_alpha'
TENANT_B = 'ten_a399_beta'
SECRET_MARKER = 'SYNTHETIC-A399-SECRET-MARKER-6d2b'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'feq_' + 'a' * 24
FIXED_ID_B = 'feq_' + 'b' * 24
RECORD_KEYS = {
    'equipment_id', 'tenant_id', 'asset_label', 'equipment_type_label',
    'site_label', 'inspection_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_quarantined', 'is_retired', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window', 'is_due',
    'is_overdue', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'quarantined_at', 'retired_at', 'revision',
    'record_source', 'labels_only', 'inspection_performed',
    'real_inspection_certification_claimed', 'safety_compliance_claimed',
    'regulatory_advice', 'live_equipment_feed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'equipment_id', 'action', 'actor', 'at',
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
        'asset_label': '  Synthetic Extinguisher 001  ',
        'equipment_type_label': '  Synthetic Extinguisher Type A  ',
        'site_label': '  Synthetic Site Alpha  ',
        'inspection_due_date': '2027-01-05',
        'warning_window_days': 10,
        'actor': '  synthetic-safety-coordinator  ',
    }
    value.update(overrides)
    return value


class FireEquipmentBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = fe.PilotFireEquipmentRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=fe.FireEquipmentError,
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


class CreateValidationTests(FireEquipmentBase):
    def test_create_exact_keys_labels_dates_windows_honesty_redaction_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_equipment(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['equipment_id'],
             created['asset_label'], created['equipment_type_label'],
             created['site_label'], created['inspection_due_date'],
             created['warning_window_days'], created['status'],
             created['is_in_service'], created['is_quarantined'],
             created['is_retired'], created['evaluated_at'],
             created['evaluated_date'], created['days_until_due'],
             created['is_in_warning_window'], created['is_due'],
             created['is_overdue'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['quarantined_at'], created['retired_at'],
             created['revision'], created['record_source'],
             created['labels_only'], created['inspection_performed'],
             created['real_inspection_certification_claimed'],
             created['safety_compliance_claimed'],
             created['regulatory_advice'], created['live_equipment_feed'],
             created['external_calls']),
            (TENANT_A, 'feq_' + '0' * 23 + '1', 'Synthetic Extinguisher 001',
             'Synthetic Extinguisher Type A', 'Synthetic Site Alpha',
             '2027-01-05', 10, 'in_service', True, False, False, iso(T0),
             '2026-12-22', 14, False, False, False, iso(T0),
             'synthetic-safety-coordinator', iso(T0),
             'synthetic-safety-coordinator', iso(T0), None, None, 1,
             'caller_supplied_synthetic', True, False, False, False, False,
             False, 0))
        self.assertEqual(
            store.get_equipment(TENANT_A, created['equipment_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['equipment_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['equipment_id'], 'created',
             'synthetic-safety-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'asset_label': 'Synthetic Extinguisher 001',
            'equipment_type_label': 'Synthetic Extinguisher Type A',
            'site_label': 'Synthetic Site Alpha',
            'inspection_due_date': '2027-01-05',
            'warning_window_days': 10,
            'status': 'in_service',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'inspection_performed': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'live_equipment_feed': False,
            'external_calls': 0,
        })

        # Date object accepted, warning window 0, secret actor redacted.
        second = store.create_equipment(
            TENANT_A, **valid_args(
                asset_label='Synthetic Extinguisher 002',
                inspection_due_date=date(2027, 2, 1),
                warning_window_days=0,
                actor=SECRET_ASSIGNMENT))
        self.assertEqual(second['inspection_due_date'], '2027-02-01')
        self.assertEqual(second['days_until_due'], 41)
        self.assertIs(second['is_due'], False)
        self.assertEqual(second['created_by'], fe.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, equipment_id=second['equipment_id'])[0]['actor'],
            fe.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_equipment(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (fe.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_equipment(value, **base),
                fe.FireEquipmentValidationError, status=422)
        for key in ('asset_label', 'equipment_type_label', 'site_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (fe.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_equipment(
                        TENANT_A, **kwargs),
                    fe.FireEquipmentValidationError, status=422)
        for bad_date in (
                None, '', '2027-1-5', '2027-01-05T00:00:00', '20270105',
                '2027-02-30', datetime(2027, 1, 5), 20270105, True, [], {}):
            self.assert_safe_error(
                lambda value=bad_date: store.create_equipment(
                    TENANT_A, **valid_args(inspection_due_date=value)),
                fe.FireEquipmentValidationError, status=422)
        for bad_window in (
                None, True, False, -1, fe.MAX_WARNING_WINDOW_DAYS + 1,
                1.0, '14', [], {}):
            self.assert_safe_error(
                lambda value=bad_window: store.create_equipment(
                    TENANT_A, **valid_args(warning_window_days=value)),
                fe.FireEquipmentValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (fe.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_equipment(
                    TENANT_A, **valid_args(actor=value)),
                fe.FireEquipmentValidationError, status=422)
        for bad_id in ('', 'feq_1', 'FEQ_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_equipment(
                    TENANT_A, **base, equipment_id=value),
                fe.FireEquipmentValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'licence': 'x'}, {'regulator': 'x'}, {'certification': True},
                {'safety': 'passed'}, {'compliance': 'ok'},
                {'inspection_result': 'pass'}, {'tracking_url': 'x'},
                {'gps': '1,2'}, {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.create_equipment(
                    TENANT_A, **base, **values),
                fe.FireEquipmentValidationError, status=422)
        self.assertEqual(store.list_equipment(TENANT_A)['count'],
                         before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_equipment(TENANT_B)['items'], [])


class LifecycleTests(FireEquipmentBase):
    def test_lifecycle_legal_and_illegal_transitions_events_redaction_and_terminal(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_equipment(TENANT_A, **valid_args())
        eid = first['equipment_id']
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, eid, 'in_service'),
            fe.FireEquipmentStateError, status=409)
        self.assertEqual(store.get_equipment(TENANT_A, eid), first)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        quarantined = store.quarantine_equipment(
            TENANT_A, eid, actor='quarantine-actor',
            at=T0 + timedelta(hours=1))
        self.assertEqual(
            (quarantined['status'], quarantined['is_in_service'],
             quarantined['is_quarantined'], quarantined['is_retired'],
             quarantined['quarantined_at'], quarantined['retired_at'],
             quarantined['revision'], quarantined['updated_by'],
             quarantined['updated_at'], quarantined['status_changed_at']),
            ('quarantined', False, True, False,
             iso(T0 + timedelta(hours=1)), None, 2, 'quarantine-actor',
             iso(T0 + timedelta(hours=1)), iso(T0 + timedelta(hours=1))))
        self.assert_safe_error(
            lambda: store.quarantine_equipment(TENANT_A, eid),
            fe.FireEquipmentStateError, status=409)
        returned = store.return_to_service(
            TENANT_A, eid, actor='return-actor',
            at=T0 + timedelta(hours=2))
        self.assertEqual(
            (returned['status'], returned['is_in_service'],
             returned['quarantined_at'], returned['retired_at'],
             returned['revision'], returned['updated_by']),
            ('in_service', True, iso(T0 + timedelta(hours=1)), None, 3,
             'return-actor'))
        self.assert_safe_error(
            lambda: store.return_to_service(TENANT_A, eid),
            fe.FireEquipmentStateError, status=409)
        retired = store.retire_equipment(
            TENANT_A, eid, actor='retire-actor',
            at=T0 + timedelta(hours=3))
        self.assertEqual(
            (retired['status'], retired['is_retired'],
             retired['is_quarantined'], retired['quarantined_at'],
             retired['retired_at'], retired['revision'], retired['updated_by'],
             retired['updated_at'], retired['status_changed_at']),
            ('retired', True, False, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=3)), 4, 'retire-actor',
             iso(T0 + timedelta(hours=3)), iso(T0 + timedelta(hours=3))))
        before_terminal = store.get_equipment(TENANT_A, eid)
        event_count = len(store.list_events(TENANT_A))
        for target in ('in_service', 'quarantined', 'retired'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, eid, value),
                fe.FireEquipmentStateError, status=409)
        self.assertEqual(store.get_equipment(TENANT_A, eid), before_terminal)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        events = store.list_events(TENANT_A, equipment_id=eid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_status': 'in_service', 'to_status': 'quarantined',
            'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_status': 'quarantined', 'to_status': 'in_service',
            'revision': 3})
        self.assertEqual(events[3]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 4})
        self.assertEqual(
            [(item['actor'], item['at']) for item in events[1:]],
            [('quarantine-actor', iso(T0 + timedelta(hours=1))),
             ('return-actor', iso(T0 + timedelta(hours=2))),
             ('retire-actor', iso(T0 + timedelta(hours=3)))])
        self.assertEqual(
            store.list_events(TENANT_A, action='status_changed')[0]['detail'],
            {'from_status': 'in_service', 'to_status': 'quarantined',
             'revision': 2})

        # Direct in_service -> retired is legal; sensitive actor redacted.
        second = store.create_equipment(
            TENANT_A, **valid_args(asset_label='Synthetic Extinguisher 002'))
        direct_retired = store.retire_equipment(
            TENANT_A, second['equipment_id'], actor=SECRET_ASSIGNMENT,
            at=T0 + timedelta(minutes=30))
        self.assertEqual(
            (direct_retired['status'], direct_retired['quarantined_at'],
             direct_retired['retired_at'], direct_retired['updated_by'],
             direct_retired['revision']),
            ('retired', None, iso(T0 + timedelta(minutes=30)), fe.REDACTED, 2))
        self.assertEqual(store.list_events(
            TENANT_A, equipment_id=second['equipment_id'])[-1]['actor'],
            fe.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_status in (None, '', 'In_Service', 'out_of_service', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second['equipment_id'], value),
                fe.FireEquipmentValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'feq_' + 'f' * 24, 'quarantined'),
            fe.FireEquipmentNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Fire equipment not found')
        self.assert_safe_error(
            lambda: store.quarantine_equipment(TENANT_B, eid),
            fe.FireEquipmentNotFoundError, status=404)


class DueFlagsAndQueryTests(FireEquipmentBase):
    def test_due_overdue_boundaries_filters_pagination_due_query_and_clock(self):
        clock = FakeClock([EVAL])
        ids = ['feq_' + str(n) * 24 for n in range(1, 7)]
        store = self.make_store(now=clock, id_generator=DeterministicIds(ids))
        eq1 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 001',
            equipment_type_label='Synthetic Extinguisher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-23', warning_window_days=1,
            at=T0 + timedelta(minutes=1)))
        eq2 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 002',
            equipment_type_label='Synthetic Extinguisher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-22', warning_window_days=0,
            at=T0 + timedelta(minutes=2)))
        eq3 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 003',
            equipment_type_label='Synthetic Extinguisher Type B',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-21', warning_window_days=1,
            at=T0 + timedelta(minutes=3)))
        eq4 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 004',
            equipment_type_label='Synthetic Extinguisher Type B',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-24', warning_window_days=1,
            at=T0 + timedelta(minutes=4)))
        eq5 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 005',
            equipment_type_label='Synthetic Extinguisher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=5)))
        store.quarantine_equipment(TENANT_A, eq5['equipment_id'],
                                   at=T0 + timedelta(minutes=7))
        eq6 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher 006',
            equipment_type_label='Synthetic Extinguisher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=6)))
        store.retire_equipment(TENANT_A, eq6['equipment_id'],
                               at=T0 + timedelta(minutes=8))
        self.assertEqual(
            (eq1['equipment_id'], eq2['equipment_id'], eq3['equipment_id'],
             eq4['equipment_id'], eq5['equipment_id'], eq6['equipment_id']),
            tuple(ids))

        listing = store.list_equipment(TENANT_A)
        self.assertEqual(set(listing), ENVELOPE_KEYS)
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['evaluated_at'], iso(EVAL))
        self.assertEqual(listing['evaluated_date'], '2026-12-22')
        self.assertEqual(
            [item['equipment_id'] for item in listing['items']],
            [eq6['equipment_id'], eq5['equipment_id'], eq4['equipment_id'],
             eq3['equipment_id'], eq2['equipment_id'], eq1['equipment_id']])
        by_id = {item['equipment_id']: item for item in listing['items']}
        self.assertEqual(
            [(by_id[ids[i]]['days_until_due'],
              by_id[ids[i]]['is_in_warning_window'],
              by_id[ids[i]]['is_due'], by_id[ids[i]]['is_overdue'])
             for i in range(6)],
            [(1, True, True, False), (0, True, True, False),
             (-1, False, True, True), (2, False, False, False),
             (-1, False, True, True), (-1, False, False, False)])
        self.assertIs(by_id[ids[5]]['is_retired'], True)
        self.assertIs(by_id[ids[4]]['is_quarantined'], True)

        self.assertEqual(
            store.list_equipment(TENANT_A, status='quarantined')['items'],
            [store.get_equipment(TENANT_A, eq5['equipment_id'])])
        self.assertEqual(
            store.list_equipment(TENANT_A, status='retired')['items'],
            [store.get_equipment(TENANT_A, eq6['equipment_id'])])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, site_label='  synthetic site beta  ')['items']],
            [eq4['equipment_id'], eq3['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A,
                equipment_type_label='synthetic extinguisher type a')[
                    'items']],
            [eq6['equipment_id'], eq5['equipment_id'], eq2['equipment_id'],
             eq1['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, status='in_service', site_label='Synthetic Site Beta'
            )['items']],
            [eq4['equipment_id'], eq3['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, due=True)['items']],
            [eq5['equipment_id'], eq3['equipment_id'], eq2['equipment_id'],
             eq1['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, overdue=True)['items']],
            [eq5['equipment_id'], eq3['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, due=False)['items']],
            [eq6['equipment_id'], eq4['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, overdue=False)['items']],
            [eq6['equipment_id'], eq4['equipment_id'], eq2['equipment_id'],
             eq1['equipment_id']])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, status='in_service', overdue=True)['items']],
            [eq3['equipment_id']])
        page = store.list_equipment(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['equipment_id'] for item in page['items']],
            [eq5['equipment_id'], eq4['equipment_id']])
        self.assertEqual(page['count'], 2)
        self.assertEqual(
            store.list_equipment(TENANT_A, limit=1, offset=8),
            {'items': [], 'count': 0, 'evaluated_at': iso(EVAL),
             'evaluated_date': '2026-12-22'})

        due = store.due_equipment(TENANT_A)
        self.assertEqual(set(due), ENVELOPE_KEYS)
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            [item['equipment_id'] for item in due['items']],
            [eq3['equipment_id'], eq5['equipment_id'], eq2['equipment_id'],
             eq1['equipment_id']])
        warning_only = store.due_equipment(TENANT_A, include_overdue=False)
        self.assertEqual(
            [item['equipment_id'] for item in warning_only['items']],
            [eq2['equipment_id'], eq1['equipment_id']])
        due_page = store.due_equipment(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['equipment_id'] for item in due_page['items']],
            [eq5['equipment_id'], eq2['equipment_id']])

        # Earlier evaluation date changes flags deterministically.
        early3 = store.get_equipment(TENANT_A, eq3['equipment_id'], at=TMINUS)
        self.assertEqual(
            (early3['evaluated_date'], early3['days_until_due'],
             early3['is_in_warning_window'], early3['is_due'],
             early3['is_overdue']),
            ('2026-12-21', 0, True, True, False))
        early2 = store.get_equipment(TENANT_A, eq2['equipment_id'], at=TMINUS)
        self.assertIs(early2['is_due'], False)
        self.assertIs(early2['is_overdue'], False)
        # Injected clock drives evaluation when explicit at omitted.
        clock.values = [TMINUS]
        self.assertEqual(
            store.get_equipment(TENANT_A, eq3['equipment_id'])[
                'evaluated_date'], '2026-12-21')
        clock_listing = store.list_equipment(TENANT_A)
        self.assertEqual(clock_listing['evaluated_at'], iso(TMINUS))
        self.assertEqual(clock_listing['evaluated_date'], '2026-12-21')
        self.assertEqual(
            {item['equipment_id']: item for item in clock_listing['items']}[
                eq3['equipment_id']]['is_overdue'], False)
        # Explicit at bypasses a failing clock and normalizes timezone to UTC.
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(
            store.get_equipment(TENANT_A, eq3['equipment_id'], at=EVAL)[
                'is_overdue'], True)
        at_plus8 = datetime(2026, 12, 23, 7, 30, tzinfo=timezone(
            timedelta(hours=8)))
        self.assertEqual(
            store.list_equipment(TENANT_A, at=at_plus8)['evaluated_at'],
            iso(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)))
        self.assertEqual(
            store.list_equipment(TENANT_A, at=at_plus8)['evaluated_date'],
            '2026-12-22')

        for kwargs in (
                {'status': 'out_of_service'}, {'due': 1}, {'due': 'yes'},
                {'overdue': 0}, {'overdue': 'no'}, {'limit': 0},
                {'limit': True}, {'offset': -1},
                {'offset': fe.MAX_LIST_OFFSET + 1},
                {'site_label': SECRET_ASSIGNMENT},
                {'equipment_type_label': EMAIL_FIXTURE}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_equipment(
                    TENANT_A, at=EVAL, **values),
                fe.FireEquipmentValidationError, status=422)
        for kwargs in (
                {'include_overdue': 'yes'}, {'include_overdue': 1},
                {'limit': 0}, {'offset': -1}, {'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.due_equipment(
                    TENANT_A, **values),
                fe.FireEquipmentValidationError, status=422)


class RollupsHistoryIsolationTests(FireEquipmentBase):
    def test_rollups_history_aliases_filters_and_tenant_isolation(self):
        fixed_c = 'feq_' + 'c' * 24
        fixed_d = 'feq_' + 'd' * 24
        store = self.make_store(
            now=FakeClock([EVAL]),
            id_generator=DeterministicIds([
                FIXED_ID_A, FIXED_ID_B, fixed_c, fixed_d]))
        r1 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher A1',
            equipment_type_label='Synthetic CO2 Type',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-23', warning_window_days=3,
            at=T0 + timedelta(minutes=1)))
        r2 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Extinguisher A2',
            equipment_type_label='Synthetic CO2 Type',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-20', warning_window_days=3,
            at=T0 + timedelta(minutes=2)))
        store.quarantine_equipment(TENANT_A, r2['equipment_id'],
                                   at=T0 + timedelta(minutes=5))
        r3 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Hose Reel B1',
            equipment_type_label='Synthetic Hose Reel Type',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2027-01-10', warning_window_days=5,
            at=T0 + timedelta(minutes=3)))
        store.retire_equipment(TENANT_A, r3['equipment_id'],
                               at=T0 + timedelta(minutes=6))
        r4 = store.create_equipment(TENANT_A, **valid_args(
            asset_label='Synthetic Hose Reel B2',
            equipment_type_label='Synthetic Hose Reel Type',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-24', warning_window_days=2,
            at=T0 + timedelta(minutes=4)))
        self.assertEqual(
            (r1['equipment_id'], r2['equipment_id'], r3['equipment_id'],
             r4['equipment_id']),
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
                'in_service': 2, 'quarantined': 1, 'retired': 1},
            'by_site': [
                {'site_label': 'Synthetic Site Alpha', 'total': 2,
                 'in_service': 1, 'quarantined': 0, 'retired': 1,
                 'due': 1, 'overdue': 0},
                {'site_label': 'Synthetic Site Beta', 'total': 2,
                 'in_service': 1, 'quarantined': 1, 'retired': 0,
                 'due': 2, 'overdue': 1},
            ],
            'by_type': [
                {'equipment_type_label': 'Synthetic CO2 Type', 'total': 2,
                 'in_service': 1, 'quarantined': 1, 'retired': 0,
                 'due': 2, 'overdue': 1},
                {'equipment_type_label': 'Synthetic Hose Reel Type',
                 'total': 2, 'in_service': 1, 'quarantined': 0,
                 'retired': 1, 'due': 1, 'overdue': 0},
            ],
        }
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.site_type_status_rollups(TENANT_A),
                         expected_rollups)
        self.assertEqual(store.rollups('ten_a399_unknown'), {
            'tenant_id': 'ten_a399_unknown', 'evaluated_at': iso(EVAL),
            'evaluated_date': '2026-12-22', 'total': 0, 'due': 0,
            'overdue': 0, 'in_warning_window': 0,
            'by_status': {'in_service': 0, 'quarantined': 0, 'retired': 0},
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
            [item['equipment_id'] for item in events],
            [FIXED_ID_A, FIXED_ID_B, FIXED_ID_B, fixed_c, fixed_c, fixed_d])
        self.assertEqual(
            [item['action'] for item in store.list_events(
                TENANT_A, equipment_id=FIXED_ID_B)],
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
        other = store.create_equipment(
            TENANT_B, **valid_args(
                asset_label='Synthetic Extinguisher A1',
                equipment_type_label='Synthetic CO2 Type',
                site_label='Synthetic Site Beta',
                inspection_due_date='2026-12-20', warning_window_days=3,
                at=T0 + timedelta(minutes=7)),
            equipment_id=FIXED_ID_A)
        self.assertEqual(
            (other['tenant_id'], other['equipment_id'], other['status'],
             other['is_overdue'], other['days_until_due']),
            (TENANT_B, FIXED_ID_A, 'in_service', True, -2))
        store.quarantine_equipment(TENANT_A, FIXED_ID_A,
                                   at=T0 + timedelta(minutes=8))
        self.assertEqual(store.get_equipment(
            TENANT_A, FIXED_ID_A)['status'], 'quarantined')
        self.assertEqual(store.get_equipment(
            TENANT_B, FIXED_ID_A, at=T0 + timedelta(minutes=7)), other)
        self.assertEqual(store.rollups(TENANT_B)['total'], 1)
        self.assertEqual(store.rollups(TENANT_B)['overdue'], 1)
        self.assertEqual(store.rollups(TENANT_B)['by_status'], {
            'in_service': 1, 'quarantined': 0, 'retired': 0})
        self.assertEqual(len(store.list_events(TENANT_A)), 7)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_equipment(
            TENANT_A, 'feq_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.retire_equipment(TENANT_B, FIXED_ID_B),
            fe.FireEquipmentNotFoundError, status=404)
        self.assertEqual(store.list_events('ten_a399_unknown'), [])
        self.assertEqual(store.due_equipment('ten_a399_unknown')['count'], 0)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'equipment_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                fe.FireEquipmentValidationError, status=422)


class PersistenceTriggersTests(FireEquipmentBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'fire-equipment'
            path = private_dir / 'fire_equipment.sqlite3'
            with fe.PilotFireEquipmentRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_equipment(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], fe.REDACTED)
                store.quarantine_equipment(
                    TENANT_A, created['equipment_id'],
                    actor='quarantine-actor', at=T0 + timedelta(minutes=10))
                final = store.retire_equipment(
                    TENANT_A, created['equipment_id'], actor='retire-actor',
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
                    'pilot_fire_equipment', 'pilot_fire_equipment_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_fire_equipment)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_fire_equipment_events)')}
                self.assertTrue({
                    'tenant_id', 'equipment_id', 'asset_label', 'asset_key',
                    'equipment_type_label', 'equipment_type_key',
                    'site_label', 'site_key', 'inspection_due_date',
                    'warning_window_days', 'status', 'created_at',
                    'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'quarantined_at', 'retired_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'equipment_id', 'action',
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
            reopened = fe.PilotFireEquipmentRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_equipment(
                TENANT_A, created['equipment_id'],
                at=T0 + timedelta(minutes=20)), final)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(history[0]['actor'], fe.REDACTED)
            self.assertEqual(history[1]['detail'], {
                'from_status': 'in_service', 'to_status': 'quarantined',
                'revision': 2})
            self.assertEqual(history[2]['detail'], {
                'from_status': 'quarantined', 'to_status': 'retired',
                'revision': 3})
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [final, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_fire_equipment WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_fire_equipment SET asset_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET equipment_type_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET site_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET inspection_due_date=? '
                 'WHERE tenant_id=?', ('2027-12-31', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET warning_window_days=? '
                 'WHERE tenant_id=?', (99, TENANT_A)),
                ('UPDATE pilot_fire_equipment SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('in_service', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('quarantined', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('retired', TENANT_A)),
                ('UPDATE pilot_fire_equipment SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_fire_equipment_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_fire_equipment_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_fire_equipment '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_fire_equipment_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                row = db.execute(
                    'SELECT status, asset_label, inspection_due_date, '
                    'warning_window_days, revision FROM pilot_fire_equipment '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('retired', 'Synthetic Extinguisher 001',
                                 '2027-01-05', 10, 3))
            self.assertEqual(reopened.get_equipment(
                TENANT_A, created['equipment_id'],
                at=T0 + timedelta(minutes=20)), final)

        source = Path(fe.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(fe.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(fe.STATUSES, ('in_service', 'quarantined', 'retired'))
        self.assertEqual(fe.ACTIVE_STATUSES, ('in_service', 'quarantined'))
        self.assertEqual(fe.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': ()})
        self.assertEqual(fe.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(fe.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertIs(fe.PilotFireEquipmentRegistry, fe.PilotFireEquipmentStore)
        self.assertIs(fe.PilotFireEquipmentRegistry, fe.FireEquipmentRegistry)
        self.assertIs(fe.PilotFireEquipmentRegistry, fe.FireEquipmentStore)


class ClockQuotaStorageTests(FireEquipmentBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = fe.PilotFireEquipmentRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_equipment(TENANT_A, **valid_args())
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
            record = store.create_equipment(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['evaluated_at'], iso(T0))
            moved = store.quarantine_equipment(
                TENANT_A, record['equipment_id'], at=at_value)
            self.assertEqual(moved['quarantined_at'], iso(T0))
            self.assertEqual(moved['revision'], 2)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = fe.PilotFireEquipmentRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_equipment(TENANT_A, **valid_args()),
                fe.FireEquipmentValidationError, status=422)
            record = store.create_equipment(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.quarantine_equipment(
                    TENANT_A, record['equipment_id']),
                fe.FireEquipmentValidationError, status=422)
        raising = fe.PilotFireEquipmentRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_equipment(TENANT_A, **valid_args()),
            fe.FireEquipmentValidationError, status=422)
        self.assertEqual(
            raising.list_equipment(TENANT_A, at=T0)['count'], 0)
        record = raising.create_equipment(
            TENANT_A, **valid_args(at=T0))
        self.assertEqual(raising.rollups(TENANT_A, at=T0)['total'], 1)
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.quarantine_equipment(
                    TENANT_A, record['equipment_id'], at=value),
                fe.FireEquipmentValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.list_equipment(
                    TENANT_A, at=value),
                fe.FireEquipmentValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.due_equipment(
                    TENANT_A, at=value),
                fe.FireEquipmentValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.rollups(
                    TENANT_A, at=value),
                fe.FireEquipmentValidationError, status=422)
        self.assertEqual(raising.get_equipment(
            TENANT_A, record['equipment_id'], at=T0), record)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_equipment_per_tenant=2)
        first = limited.create_equipment(
            TENANT_A, **valid_args(asset_label='Synthetic One'))
        second = limited.create_equipment(
            TENANT_A, **valid_args(asset_label='Synthetic Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_equipment(
                TENANT_A, **valid_args(asset_label='Synthetic Three')),
            fe.FireEquipmentLimitError, status=409)
        self.assertEqual(limited.list_equipment(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_equipment(
            TENANT_A, first['equipment_id']), first)
        self.assertEqual(limited.get_equipment(
            TENANT_A, second['equipment_id']), second)
        b_first = limited.create_equipment(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['status']), (TENANT_B, 'in_service'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_equipment(
            TENANT_A, **valid_args(), equipment_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_equipment(
                TENANT_A, **valid_args(), equipment_id=FIXED_ID_A),
            fe.FireEquipmentConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_equipment(TENANT_A)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_equipment(TENANT_A, **valid_args()),
            fe.FireEquipmentValidationError, status=422)
        self.assertEqual(bad_gen.list_equipment(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_equipment(TENANT_A, **valid_args()),
            fe.FireEquipmentValidationError, status=422)
        self.assertEqual(wrong_prefix.list_equipment(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_equipment(
            TENANT_A, **valid_args())
        self.assertEqual(first_collision['equipment_id'], FIXED_ID_A)
        second_collision = collision.create_equipment(
            TENANT_A, **valid_args(asset_label='Synthetic Collision'))
        self.assertEqual(second_collision['equipment_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_equipment(
            TENANT_A, **valid_args())['equipment_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_equipment(
                TENANT_A, **valid_args(asset_label='Synthetic Duplicate')),
            fe.FireEquipmentStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_equipment(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_equipment(TENANT_A, **valid_args()),
                lambda: closed.get_equipment(TENANT_A, FIXED_ID_A),
                lambda: closed.list_equipment(TENANT_A),
                lambda: closed.due_equipment(TENANT_A),
                lambda: closed.rollups(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'quarantined'),
                lambda: closed.quarantine_equipment(TENANT_A, FIXED_ID_A),
                lambda: closed.return_to_service(TENANT_A, FIXED_ID_A),
                lambda: closed.retire_equipment(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, fe.FireEquipmentStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_equipment_per_tenant': 0},
                       {'max_equipment_per_tenant': True},
                       {'max_equipment_per_tenant':
                        fe.HARD_MAX_EQUIPMENT_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: fe.PilotFireEquipmentRegistry(
                    ':memory:', **values), fe.FireEquipmentError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'fe-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'fe.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: fe.PilotFireEquipmentRegistry(
                        value, now=FakeClock([T0])),
                    fe.FireEquipmentStorageError, status=503)


if __name__ == '__main__':
    unittest.main()

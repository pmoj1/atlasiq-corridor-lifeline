"""A437 deterministic synthetic tests for tenant crusher registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real crusher
operation, inspection, certification, throughput verification, safety/
compliance assessment, regulatory advice, customer/contact personal data,
secrets, network, GPS/telematics, provider, deployment, email or external
calls. Proves caller-supplied labels, inspection due date/warning window,
deterministic due/overdue flags, throughput-label history, lifecycle, rollups,
append-only audit, tenant isolation and private storage/trigger protections.
"""




import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_crushers as cr

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
EVAL = T0 + timedelta(hours=12)
TMINUS = T0 - timedelta(days=1)
TENANT_A = 'ten_a437_alpha'
TENANT_B = 'ten_a437_beta'
SECRET_MARKER = 'SYNTHETIC-A437-SECRET-MARKER-3e9b'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'cru_' + 'a' * 24
FIXED_ID_B = 'cru_' + 'b' * 24
RECORD_KEYS = {
    'crusher_id', 'tenant_id', 'crusher_label', 'site_label',
    'crusher_type_label', 'inspection_due_date', 'warning_window_days',
    'status', 'is_in_service', 'is_maintenance', 'is_retired',
    'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due', 'is_overdue', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'maintenance_at', 'retired_at', 'revision', 'record_source',
    'labels_only', 'inspection_performed', 'certification_verified',
    'throughput_verified',
    'real_inspection_certification_claimed', 'safety_compliance_claimed',
    'regulatory_advice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'crusher_id', 'action', 'actor', 'at',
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
        'crusher_label': '  Synthetic Crusher 001  ',
        'site_label': '  Synthetic Site Alpha  ',
        'crusher_type_label': '  Synthetic Jaw Crusher Type A  ',
        'inspection_due_date': '2027-01-05',
        'warning_window_days': 10,
        'actor': '  synthetic-crusher-coordinator  ',
    }
    value.update(overrides)
    return value


class CrusherBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = cr.PilotCrusherRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=cr.CrusherError,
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


class CreateValidationTests(CrusherBase):
    def test_create_exact_keys_labels_dates_windows_honesty_redaction_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_crusher(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['crusher_id'],
             created['crusher_label'], created['site_label'],
             created['crusher_type_label'], created['inspection_due_date'],
             created['warning_window_days'], created['status'],
             created['is_in_service'], created['is_maintenance'],
             created['is_retired'], created['evaluated_at'],
             created['evaluated_date'], created['days_until_due'],
             created['is_in_warning_window'], created['is_due'],
             created['is_overdue'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['maintenance_at'], created['retired_at'],
             created['revision'], created['record_source'],
             created['labels_only'], created['inspection_performed'],
             created['certification_verified'],
             created['throughput_verified'],
             created['real_inspection_certification_claimed'],
             created['safety_compliance_claimed'],
             created['regulatory_advice'], created['external_calls']),
            (TENANT_A, 'cru_' + '0' * 23 + '1',
             'Synthetic Crusher 001', 'Synthetic Site Alpha',
             'Synthetic Jaw Crusher Type A', '2027-01-05', 10,
             'in_service', True, False, False, iso(T0), '2026-12-22', 14,
             False, False, False, iso(T0), 'synthetic-crusher-coordinator',
             iso(T0), 'synthetic-crusher-coordinator', iso(T0), None, None, 1,
             'caller_supplied_synthetic', True, False, False, False, False,
             False, False, 0))
        self.assertEqual(
            store.get_crusher(TENANT_A, created['crusher_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['crusher_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['crusher_id'], 'created',
             'synthetic-crusher-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'crusher_label': 'Synthetic Crusher 001',
            'site_label': 'Synthetic Site Alpha',
            'crusher_type_label': 'Synthetic Jaw Crusher Type A',
            'inspection_due_date': '2027-01-05',
            'warning_window_days': 10,
            'status': 'in_service',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'inspection_performed': False,
            'certification_verified': False,
            'throughput_verified': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'external_calls': 0,
        })

        second = store.create_crusher(
            TENANT_A, **valid_args(
                crusher_label='Synthetic Crusher 002',
                inspection_due_date=date(2027, 2, 1),
                warning_window_days=0, actor=SECRET_ASSIGNMENT))
        self.assertEqual(second['inspection_due_date'], '2027-02-01')
        self.assertEqual(second['days_until_due'], 41)
        self.assertIs(second['is_due'], False)
        self.assertEqual(second['created_by'], cr.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, crusher_id=second['crusher_id'])[0]['actor'],
            cr.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_crushers(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (cr.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_crusher(value, **base),
                cr.CrusherValidationError, status=422)
        for key in ('crusher_label', 'site_label', 'crusher_type_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (cr.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_crusher(
                        TENANT_A, **kwargs),
                    cr.CrusherValidationError, status=422)
        for bad_date in (
                None, '', '2027-1-5', '2027-01-05T00:00:00', '20270105',
                '2027-02-30', datetime(2027, 1, 5), 20270105, True, [], {}):
            self.assert_safe_error(
                lambda value=bad_date: store.create_crusher(
                    TENANT_A, **valid_args(inspection_due_date=value)),
                cr.CrusherValidationError, status=422)
        for bad_window in (
                None, True, False, -1, cr.MAX_WARNING_WINDOW_DAYS + 1,
                1.0, '14', [], {}):
            self.assert_safe_error(
                lambda value=bad_window: store.create_crusher(
                    TENANT_A, **valid_args(warning_window_days=value)),
                cr.CrusherValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (cr.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_crusher(
                    TENANT_A, **valid_args(actor=value)),
                cr.CrusherValidationError, status=422)
        for bad_id in ('', 'cru_1', 'CRU_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_crusher(
                    TENANT_A, **base, crusher_id=value),
                cr.CrusherValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'licence': 'x'}, {'regulator': 'x'},
                {'certificate': 'x'}, {'inspection_result': 'ok'},
                {'throughput_check': 'x'}, {'crusher_record': 'x'},
                {'safety_check': 'pass'},
                {'safety': 'passed'}, {'compliance': 'ok'},
                {'tracking_url': 'x'}, {'gps': '1,2'}, {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.create_crusher(
                    TENANT_A, **base, **values),
                cr.CrusherValidationError, status=422)
        self.assertEqual(
            store.list_crushers(TENANT_A)['count'], before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_crushers(TENANT_B)['items'], [])


class LifecycleTests(CrusherBase):
    def test_lifecycle_legal_illegal_transitions_events_and_terminal(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_crusher(TENANT_A, **valid_args())
        did = first['crusher_id']
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, did, 'in_service'),
            cr.CrusherStateError, status=409)
        self.assertEqual(store.get_crusher(TENANT_A, did), first)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        maintenance = store.put_in_maintenance(
            TENANT_A, did, actor='maintenance-actor',
            at=T0 + timedelta(hours=1))
        self.assertEqual(
            (maintenance['status'], maintenance['is_in_service'],
             maintenance['is_maintenance'], maintenance['is_retired'],
             maintenance['maintenance_at'], maintenance['retired_at'],
             maintenance['revision'], maintenance['updated_by'],
             maintenance['updated_at'], maintenance['status_changed_at']),
            ('maintenance', False, True, False,
             iso(T0 + timedelta(hours=1)), None, 2, 'maintenance-actor',
             iso(T0 + timedelta(hours=1)), iso(T0 + timedelta(hours=1))))
        self.assert_safe_error(
            lambda: store.put_in_maintenance(TENANT_A, did),
            cr.CrusherStateError, status=409)
        returned = store.return_to_service(
            TENANT_A, did, actor='return-actor',
            at=T0 + timedelta(hours=2))
        self.assertEqual(
            (returned['status'], returned['is_in_service'],
             returned['maintenance_at'], returned['retired_at'],
             returned['revision'], returned['updated_by']),
            ('in_service', True, iso(T0 + timedelta(hours=1)), None, 3,
             'return-actor'))
        self.assert_safe_error(
            lambda: store.return_to_service(TENANT_A, did),
            cr.CrusherStateError, status=409)
        retired = store.retire_crusher(
            TENANT_A, did, actor='retire-actor',
            at=T0 + timedelta(hours=3))
        self.assertEqual(
            (retired['status'], retired['is_retired'],
             retired['is_maintenance'], retired['maintenance_at'],
             retired['retired_at'], retired['revision'], retired['updated_by'],
             retired['updated_at'], retired['status_changed_at']),
            ('retired', True, False, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=3)), 4, 'retire-actor',
             iso(T0 + timedelta(hours=3)), iso(T0 + timedelta(hours=3))))
        before_terminal = store.get_crusher(TENANT_A, did)
        event_count = len(store.list_events(TENANT_A))
        for target in ('in_service', 'maintenance', 'retired'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, did, value),
                cr.CrusherStateError, status=409)
        self.assertEqual(store.get_crusher(TENANT_A, did), before_terminal)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        events = store.list_events(TENANT_A, crusher_id=did)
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

        second = store.create_crusher(
            TENANT_A, **valid_args(crusher_label='Synthetic Crusher 002'))
        direct_retired = store.retire_crusher(
            TENANT_A, second['crusher_id'], actor=SECRET_ASSIGNMENT,
            at=T0 + timedelta(minutes=30))
        self.assertEqual(
            (direct_retired['status'], direct_retired['maintenance_at'],
             direct_retired['retired_at'], direct_retired['updated_by'],
             direct_retired['revision']),
            ('retired', None, iso(T0 + timedelta(minutes=30)), cr.REDACTED, 2))
        self.assertEqual(store.list_events(
            TENANT_A, crusher_id=second['crusher_id'])[-1]['actor'],
            cr.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_status in (None, '', 'In_Service', 'out_of_service', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second['crusher_id'], value),
                cr.CrusherValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'cru_' + 'f' * 24, 'maintenance'),
            cr.CrusherNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Crusher not found')
        self.assert_safe_error(
            lambda: store.put_in_maintenance(TENANT_B, did),
            cr.CrusherNotFoundError, status=404)


class DueFlagsAndQueryTests(CrusherBase):
    def test_due_overdue_boundaries_filters_pagination_due_query_and_clock(self):
        clock = FakeClock([EVAL])
        ids = ['cru_' + str(n) * 24 for n in range(1, 7)]
        store = self.make_store(now=clock, id_generator=DeterministicIds(ids))
        d1 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 001',
            crusher_type_label='Synthetic Jaw Crusher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-23', warning_window_days=1,
            at=T0 + timedelta(minutes=1)))
        d2 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 002',
            crusher_type_label='Synthetic Jaw Crusher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-22', warning_window_days=0,
            at=T0 + timedelta(minutes=2)))
        d3 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 003',
            crusher_type_label='Synthetic Jaw Crusher Type B',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-21', warning_window_days=1,
            at=T0 + timedelta(minutes=3)))
        d4 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 004',
            crusher_type_label='Synthetic Jaw Crusher Type B',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-24', warning_window_days=1,
            at=T0 + timedelta(minutes=4)))
        d5 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 005',
            crusher_type_label='Synthetic Jaw Crusher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=5)))
        store.put_in_maintenance(TENANT_A, d5['crusher_id'],
                                  at=T0 + timedelta(minutes=7))
        d6 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher 006',
            crusher_type_label='Synthetic Jaw Crusher Type A',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=6)))
        store.put_in_maintenance(TENANT_A, d6['crusher_id'],
                                  at=T0 + timedelta(minutes=7))
        store.retire_crusher(TENANT_A, d6['crusher_id'],
                              at=T0 + timedelta(minutes=8))
        self.assertEqual(
            (d1['crusher_id'], d2['crusher_id'], d3['crusher_id'],
             d4['crusher_id'], d5['crusher_id'], d6['crusher_id']),
            tuple(ids))

        listing = store.list_crushers(TENANT_A)
        self.assertEqual(set(listing), ENVELOPE_KEYS)
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['evaluated_at'], iso(EVAL))
        self.assertEqual(listing['evaluated_date'], '2026-12-22')
        self.assertEqual(
            [item['crusher_id'] for item in listing['items']],
            [d6['crusher_id'], d5['crusher_id'], d4['crusher_id'],
             d3['crusher_id'], d2['crusher_id'], d1['crusher_id']])
        by_id = {item['crusher_id']: item for item in listing['items']}
        self.assertEqual(
            [(by_id[ids[i]]['days_until_due'],
              by_id[ids[i]]['is_in_warning_window'],
              by_id[ids[i]]['is_due'], by_id[ids[i]]['is_overdue'])
             for i in range(6)],
            [(1, True, True, False), (0, True, True, False),
             (-1, False, True, True), (2, False, False, False),
             (-1, False, True, True), (-1, False, False, False)])
        self.assertIs(by_id[ids[4]]['is_maintenance'], True)
        self.assertIs(by_id[ids[5]]['is_retired'], True)

        self.assertEqual(
            store.list_crushers(TENANT_A, status='maintenance')['items'],
            [store.get_crusher(TENANT_A, d5['crusher_id'])])
        self.assertEqual(
            store.list_crushers(TENANT_A, status='retired')['items'],
            [store.get_crusher(TENANT_A, d6['crusher_id'])])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, site_label='  synthetic site beta  ')['items']],
            [d4['crusher_id'], d3['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A,
                crusher_type_label='synthetic jaw crusher type a')['items']],
            [d6['crusher_id'], d5['crusher_id'], d2['crusher_id'],
             d1['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, status='in_service', site_label='Synthetic Site Beta'
            )['items']],
            [d4['crusher_id'], d3['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, due=True)['items']],
            [d5['crusher_id'], d3['crusher_id'], d2['crusher_id'],
             d1['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, overdue=True)['items']],
            [d5['crusher_id'], d3['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, due=False)['items']],
            [d6['crusher_id'], d4['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, overdue=False)['items']],
            [d6['crusher_id'], d4['crusher_id'], d2['crusher_id'],
             d1['crusher_id']])
        self.assertEqual(
            [item['crusher_id'] for item in store.list_crushers(
                TENANT_A, status='in_service', overdue=True)['items']],
            [d3['crusher_id']])
        page = store.list_crushers(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['crusher_id'] for item in page['items']],
            [d5['crusher_id'], d4['crusher_id']])
        self.assertEqual(page['count'], 2)
        self.assertEqual(
            store.list_crushers(TENANT_A, limit=1, offset=8),
            {'items': [], 'count': 0, 'evaluated_at': iso(EVAL),
             'evaluated_date': '2026-12-22'})

        due = store.due_crushers(TENANT_A)
        self.assertEqual(set(due), ENVELOPE_KEYS)
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            [item['crusher_id'] for item in due['items']],
            [d3['crusher_id'], d5['crusher_id'], d2['crusher_id'],
             d1['crusher_id']])
        warning_only = store.due_crushers(TENANT_A, include_overdue=False)
        self.assertEqual(
            [item['crusher_id'] for item in warning_only['items']],
            [d2['crusher_id'], d1['crusher_id']])
        due_page = store.due_crushers(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['crusher_id'] for item in due_page['items']],
            [d5['crusher_id'], d2['crusher_id']])

        early3 = store.get_crusher(TENANT_A, d3['crusher_id'], at=TMINUS)
        self.assertEqual(
            (early3['evaluated_date'], early3['days_until_due'],
             early3['is_in_warning_window'], early3['is_due'],
             early3['is_overdue']),
            ('2026-12-21', 0, True, True, False))
        early2 = store.get_crusher(TENANT_A, d2['crusher_id'], at=TMINUS)
        self.assertIs(early2['is_due'], False)
        self.assertIs(early2['is_overdue'], False)
        clock.values = [TMINUS]
        self.assertEqual(
            store.get_crusher(TENANT_A, d3['crusher_id'])['evaluated_date'],
            '2026-12-21')
        clock_listing = store.list_crushers(TENANT_A)
        self.assertEqual(clock_listing['evaluated_at'], iso(TMINUS))
        self.assertEqual(clock_listing['evaluated_date'], '2026-12-21')
        self.assertEqual(
            {item['crusher_id']: item for item in clock_listing['items']}[
                d3['crusher_id']]['is_overdue'], False)
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(
            store.get_crusher(TENANT_A, d3['crusher_id'], at=EVAL)[
                'is_overdue'], True)
        at_plus8 = datetime(2026, 12, 23, 7, 30, tzinfo=timezone(
            timedelta(hours=8)))
        self.assertEqual(
            store.list_crushers(TENANT_A, at=at_plus8)['evaluated_at'],
            iso(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)))
        self.assertEqual(
            store.list_crushers(TENANT_A, at=at_plus8)['evaluated_date'],
            '2026-12-22')

        for kwargs in (
                {'status': 'out_of_service'}, {'due': 1}, {'due': 'yes'},
                {'overdue': 0}, {'overdue': 'no'}, {'limit': 0},
                {'limit': True}, {'offset': -1},
                {'offset': cr.MAX_LIST_OFFSET + 1},
                {'site_label': SECRET_ASSIGNMENT},
                {'crusher_type_label': EMAIL_FIXTURE}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_crushers(
                    TENANT_A, at=EVAL, **values),
                cr.CrusherValidationError, status=422)
        for kwargs in (
                {'include_overdue': 'yes'}, {'include_overdue': 1},
                {'limit': 0}, {'offset': -1}, {'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.due_crushers(TENANT_A, **values),
                cr.CrusherValidationError, status=422)


class RollupsHistoryIsolationTests(CrusherBase):
    def test_rollups_history_aliases_filters_and_tenant_isolation(self):
        fixed_c = 'cru_' + 'c' * 24
        fixed_d = 'cru_' + 'd' * 24
        store = self.make_store(
            now=FakeClock([EVAL]),
            id_generator=DeterministicIds([
                FIXED_ID_A, FIXED_ID_B, fixed_c, fixed_d]))
        r1 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher A1',
            crusher_type_label='Synthetic Jaw Crusher Type',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-23', warning_window_days=3,
            at=T0 + timedelta(minutes=1)))
        r2 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Crusher A2',
            crusher_type_label='Synthetic Jaw Crusher Type',
            site_label='Synthetic Site Beta',
            inspection_due_date='2026-12-20', warning_window_days=3,
            at=T0 + timedelta(minutes=2)))
        store.put_in_maintenance(TENANT_A, r2['crusher_id'],
                                  at=T0 + timedelta(minutes=5))
        r3 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Cone Crusher B1',
            crusher_type_label='Synthetic Cone Crusher Type',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2027-01-10', warning_window_days=5,
            at=T0 + timedelta(minutes=3)))
        store.put_in_maintenance(TENANT_A, r3['crusher_id'],
                                  at=T0 + timedelta(minutes=5))
        store.retire_crusher(TENANT_A, r3['crusher_id'],
                              at=T0 + timedelta(minutes=6))
        r4 = store.create_crusher(TENANT_A, **valid_args(
            crusher_label='Synthetic Cone Crusher B2',
            crusher_type_label='Synthetic Cone Crusher Type',
            site_label='Synthetic Site Alpha',
            inspection_due_date='2026-12-24', warning_window_days=2,
            at=T0 + timedelta(minutes=4)))
        self.assertEqual(
            (r1['crusher_id'], r2['crusher_id'], r3['crusher_id'],
             r4['crusher_id']),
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
                {'crusher_type_label': 'Synthetic Cone Crusher Type',
                 'total': 2, 'in_service': 1, 'maintenance': 0,
                 'retired': 1, 'due': 1, 'overdue': 0},
                {'crusher_type_label': 'Synthetic Jaw Crusher Type',
                 'total': 2, 'in_service': 1, 'maintenance': 1,
                 'retired': 0, 'due': 2, 'overdue': 1},
            ],
        }
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.site_type_status_rollups(TENANT_A),
                         expected_rollups)
        self.assertEqual(store.rollups('ten_a437_unknown'), {
            'tenant_id': 'ten_a437_unknown', 'evaluated_at': iso(EVAL),
            'evaluated_date': '2026-12-22', 'total': 0, 'due': 0,
            'overdue': 0, 'in_warning_window': 0,
            'by_status': {'in_service': 0, 'maintenance': 0, 'retired': 0},
            'by_site': [], 'by_type': []})

        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 7)
        self.assertEqual(
            [item['event_id'] for item in events], list(range(1, 8)))
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'created', 'status_changed', 'created',
             'status_changed', 'status_changed', 'created'])
        self.assertEqual(
            [item['crusher_id'] for item in events],
            [FIXED_ID_A, FIXED_ID_B, FIXED_ID_B, fixed_c, fixed_c, fixed_c,
             fixed_d])
        self.assertEqual(
            [item['action'] for item in store.list_events(
                TENANT_A, crusher_id=FIXED_ID_B)],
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

        other = store.create_crusher(
            TENANT_B, **valid_args(
                crusher_label='Synthetic Crusher A1',
                crusher_type_label='Synthetic Jaw Crusher Type',
                site_label='Synthetic Site Beta',
                inspection_due_date='2026-12-20', warning_window_days=3,
                at=T0 + timedelta(minutes=7)),
            crusher_id=FIXED_ID_A)
        self.assertEqual(
            (other['tenant_id'], other['crusher_id'], other['status'],
             other['is_overdue'], other['days_until_due']),
            (TENANT_B, FIXED_ID_A, 'in_service', True, -2))
        store.put_in_maintenance(TENANT_A, FIXED_ID_A,
                                  at=T0 + timedelta(minutes=8))
        self.assertEqual(store.get_crusher(
            TENANT_A, FIXED_ID_A)['status'], 'maintenance')
        self.assertEqual(store.get_crusher(
            TENANT_B, FIXED_ID_A, at=T0 + timedelta(minutes=7)), other)
        self.assertEqual(store.rollups(TENANT_B)['total'], 1)
        self.assertEqual(store.rollups(TENANT_B)['overdue'], 1)
        self.assertEqual(store.rollups(TENANT_B)['by_status'], {
            'in_service': 1, 'maintenance': 0, 'retired': 0})
        self.assertEqual(len(store.list_events(TENANT_A)), 8)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_crusher(TENANT_A, 'cru_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.retire_crusher(TENANT_B, FIXED_ID_B),
            cr.CrusherNotFoundError, status=404)
        self.assertEqual(store.list_events('ten_a437_unknown'), [])
        self.assertEqual(store.due_crushers('ten_a437_unknown')['count'], 0)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'crusher_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                cr.CrusherValidationError, status=422)


class PersistenceTriggersTests(CrusherBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'crushers'
            path = private_dir / 'crushers.sqlite3'
            with cr.PilotCrusherRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_crusher(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], cr.REDACTED)
                store.put_in_maintenance(
                    TENANT_A, created['crusher_id'],
                    actor='maintenance-actor', at=T0 + timedelta(minutes=10))
                final = store.retire_crusher(
                    TENANT_A, created['crusher_id'], actor='retire-actor',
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
                    'pilot_crushers', 'pilot_crusher_events',
                    'pilot_crusher_throughput_history'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_crushers)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_crusher_events)')}
                throughput_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_crusher_throughput_history)')}
                self.assertTrue({
                    'tenant_id', 'crusher_id', 'crusher_label',
                    'crusher_key', 'site_label', 'site_key',
                    'crusher_type_label', 'crusher_type_key',
                    'inspection_due_date', 'warning_window_days', 'status',
                    'created_at', 'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'maintenance_at', 'retired_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'crusher_id', 'action',
                    'actor', 'at', 'detail'} <= event_columns)
                self.assertTrue({
                    'history_id', 'tenant_id', 'crusher_id',
                    'throughput_label', 'actor', 'recorded_at'}
                    <= throughput_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'address', 'licence', 'license',
                        'recipient', 'message', 'note', 'notes',
                        'certificate', 'throughput_check', 'inspection_result',
                        'crusher_record', 'certificate', 'serial',
                        'safety', 'compliance', 'regulatory', 'advice',
                        'regulator', 'tracking_url', 'gps', 'telematics',
                        'secret', 'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
                    self.assertNotIn(forbidden, throughput_columns)
            reopened = cr.PilotCrusherRegistry(path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_crusher(
                TENANT_A, created['crusher_id'],
                at=T0 + timedelta(minutes=20)), final)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(history[0]['actor'], cr.REDACTED)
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
                ('DELETE FROM pilot_crushers WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_crushers SET crusher_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_crushers SET site_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_crushers SET crusher_type_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_crushers SET inspection_due_date=? '
                 'WHERE tenant_id=?', ('2027-12-31', TENANT_A)),
                ('UPDATE pilot_crushers SET warning_window_days=? '
                 'WHERE tenant_id=?', (99, TENANT_A)),
                ('UPDATE pilot_crushers SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('in_service', TENANT_A)),
                ('UPDATE pilot_crushers SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('maintenance', TENANT_A)),
                ('UPDATE pilot_crushers SET status=? '
                 'WHERE tenant_id=?', ('in_service', TENANT_A)),
                ('UPDATE pilot_crushers SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('retired', TENANT_A)),
                ('UPDATE pilot_crushers SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_crusher_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_crusher_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_crushers '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_crusher_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                row = db.execute(
                    'SELECT status, crusher_label, inspection_due_date, '
                    'warning_window_days, revision FROM pilot_crushers '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('retired', 'Synthetic Crusher 001',
                                 '2027-01-05', 10, 3))
            self.assertEqual(reopened.get_crusher(
                TENANT_A, created['crusher_id'],
                at=T0 + timedelta(minutes=20)), final)

        source = Path(cr.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(cr.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(cr.STATUSES, ('in_service', 'maintenance', 'retired'))
        self.assertEqual(cr.ACTIVE_STATUSES, ('in_service', 'maintenance'))
        self.assertEqual(cr.LEGAL_TRANSITIONS, {
            'in_service': ('maintenance', 'retired'),
            'maintenance': ('in_service', 'retired'),
            'retired': ()})
        self.assertEqual(cr.EVENT_ACTIONS, (
            'created', 'status_changed', 'throughput_recorded'))
        self.assertEqual(cr.THROUGHPUT_TABLE,
                         'pilot_crusher_throughput_history')
        self.assertEqual(cr.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertIs(cr.PilotCrusherRegistry, cr.PilotCrusherStore)
        self.assertIs(cr.PilotCrusherRegistry, cr.CrusherRegistry)
        self.assertIs(cr.PilotCrusherRegistry, cr.CrusherStore)


class ClockQuotaStorageTests(CrusherBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = cr.PilotCrusherRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_crusher(TENANT_A, **valid_args())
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
            record = store.create_crusher(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['evaluated_at'], iso(T0))
            moved = store.put_in_maintenance(
                TENANT_A, record['crusher_id'], at=at_value)
            self.assertEqual(moved['maintenance_at'], iso(T0))
            self.assertEqual(moved['revision'], 2)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = cr.PilotCrusherRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_crusher(TENANT_A, **valid_args()),
                cr.CrusherValidationError, status=422)
            record = store.create_crusher(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.put_in_maintenance(
                    TENANT_A, record['crusher_id']),
                cr.CrusherValidationError, status=422)
        raising = cr.PilotCrusherRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_crusher(TENANT_A, **valid_args()),
            cr.CrusherValidationError, status=422)
        self.assertEqual(raising.list_crushers(TENANT_A, at=T0)['count'], 0)
        record = raising.create_crusher(TENANT_A, **valid_args(at=T0))
        self.assertEqual(raising.rollups(TENANT_A, at=T0)['total'], 1)
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.put_in_maintenance(
                    TENANT_A, record['crusher_id'], at=value),
                cr.CrusherValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.list_crushers(
                    TENANT_A, at=value),
                cr.CrusherValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.due_crushers(TENANT_A, at=value),
                cr.CrusherValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.rollups(TENANT_A, at=value),
                cr.CrusherValidationError, status=422)
        self.assertEqual(raising.get_crusher(
            TENANT_A, record['crusher_id'], at=T0), record)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_crushers_per_tenant=2)
        first = limited.create_crusher(
            TENANT_A, **valid_args(crusher_label='Synthetic One'))
        second = limited.create_crusher(
            TENANT_A, **valid_args(crusher_label='Synthetic Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_crusher(
                TENANT_A, **valid_args(crusher_label='Synthetic Three')),
            cr.CrusherLimitError, status=409)
        self.assertEqual(limited.list_crushers(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_crusher(
            TENANT_A, first['crusher_id']), first)
        self.assertEqual(limited.get_crusher(
            TENANT_A, second['crusher_id']), second)
        b_first = limited.create_crusher(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['status']),
            (TENANT_B, 'in_service'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_crusher(
            TENANT_A, **valid_args(), crusher_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_crusher(
                TENANT_A, **valid_args(), crusher_id=FIXED_ID_A),
            cr.CrusherConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_crushers(TENANT_A)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_crusher(TENANT_A, **valid_args()),
            cr.CrusherValidationError, status=422)
        self.assertEqual(bad_gen.list_crushers(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_crusher(TENANT_A, **valid_args()),
            cr.CrusherValidationError, status=422)
        self.assertEqual(wrong_prefix.list_crushers(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_crusher(TENANT_A, **valid_args())
        self.assertEqual(first_collision['crusher_id'], FIXED_ID_A)
        second_collision = collision.create_crusher(
            TENANT_A, **valid_args(crusher_label='Synthetic Collision'))
        self.assertEqual(second_collision['crusher_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_crusher(
            TENANT_A, **valid_args())['crusher_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_crusher(
                TENANT_A, **valid_args(crusher_label='Synthetic Duplicate')),
            cr.CrusherStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_crushers(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_crusher(TENANT_A, **valid_args()),
                lambda: closed.get_crusher(TENANT_A, FIXED_ID_A),
                lambda: closed.list_crushers(TENANT_A),
                lambda: closed.due_crushers(TENANT_A),
                lambda: closed.rollups(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'maintenance'),
                lambda: closed.put_in_maintenance(TENANT_A, FIXED_ID_A),
                lambda: closed.return_to_service(TENANT_A, FIXED_ID_A),
                lambda: closed.retire_crusher(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, cr.CrusherStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_crushers_per_tenant': 0},
                       {'max_crushers_per_tenant': True},
                       {'max_crushers_per_tenant':
                        cr.HARD_MAX_CRUSHERS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: cr.PilotCrusherRegistry(
                    ':memory:', **values), cr.CrusherError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'gd-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'cr.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: cr.PilotCrusherRegistry(
                        value, now=FakeClock([T0])),
                    cr.CrusherStorageError, status=503)


class ThroughputHistoryTests(CrusherBase):
    def test_throughput_history_events_validation_pagination_persistence_and_triggers(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_crusher(TENANT_A, **valid_args())
        cid = created['crusher_id']
        first = store.record_throughput(
            TENANT_A, cid, '  Synthetic 120 tph label  ',
            actor='plant-operator', at=T0 + timedelta(hours=1))
        self.assertEqual(set(first), {
            'history_id', 'tenant_id', 'crusher_id', 'throughput_label',
            'actor', 'recorded_at', 'record_source', 'labels_only',
            'throughput_verified', 'external_calls'})
        self.assertEqual(first, {
            'history_id': 1, 'tenant_id': TENANT_A, 'crusher_id': cid,
            'throughput_label': 'Synthetic 120 tph label',
            'actor': 'plant-operator',
            'recorded_at': iso(T0 + timedelta(hours=1)),
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True, 'throughput_verified': False,
            'external_calls': 0})
        second = store.record_throughput(
            TENANT_A, cid, 'Synthetic 150 tph label',
            actor=SECRET_ASSIGNMENT, at=T0 + timedelta(hours=2))
        self.assertEqual(
            (second['history_id'], second['throughput_label'],
             second['actor'], second['recorded_at']),
            (2, 'Synthetic 150 tph label', cr.REDACTED,
             iso(T0 + timedelta(hours=2))))

        history = store.list_throughput_history(TENANT_A, cid)
        self.assertEqual(history, [first, second])
        self.assertEqual(store.throughput_history(TENANT_A, cid), history)
        self.assertEqual(store.list_throughput_history(
            TENANT_A, cid, limit=1, offset=1), [second])
        self.assertEqual(store.list_throughput_history(
            TENANT_A, cid, limit=1, offset=5), [])
        events = store.list_events(TENANT_A)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'throughput_recorded', 'throughput_recorded'])
        self.assertEqual(events[1]['detail'], {
            'history_id': 1,
            'throughput_label': 'Synthetic 120 tph label',
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'throughput_verified': False,
            'external_calls': 0})
        self.assertEqual(events[2]['actor'], cr.REDACTED)
        self.assertEqual(
            len(store.list_events(TENANT_A, action='throughput_recorded')), 2)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [history, events], sort_keys=True))

        before_history = len(store.list_throughput_history(TENANT_A, cid))
        before_events = len(store.list_events(TENANT_A))
        for bad_label in (
                None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                'x' * (cr.MAX_LABEL_CHARS + 1), SECRET_ASSIGNMENT,
                EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE, '\ud800'):
            self.assert_safe_error(
                lambda value=bad_label: store.record_throughput(
                    TENANT_A, cid, value),
                cr.CrusherValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor',
                          'a' * (cr.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.record_throughput(
                    TENANT_A, cid, 'Synthetic 130 tph label', actor=value),
                cr.CrusherValidationError, status=422)
        missing_id = 'cru_' + 'f' * 24
        self.assert_safe_error(
            lambda: store.record_throughput(
                TENANT_A, missing_id, 'Synthetic 130 tph label'),
            cr.CrusherNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.record_throughput(
                TENANT_B, cid, 'Synthetic 130 tph label'),
            cr.CrusherNotFoundError, status=404)
        self.assertEqual(store.list_throughput_history(TENANT_A, missing_id), [])
        self.assertEqual(store.list_throughput_history(TENANT_B, cid), [])
        self.assertEqual(
            len(store.list_throughput_history(TENANT_A, cid)), before_history)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        for kwargs in (
                {'limit': 0}, {'limit': True}, {'offset': -1},
                {'offset': cr.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_throughput_history(
                    TENANT_A, cid, **values),
                cr.CrusherValidationError, status=422)
        self.assert_safe_error(
            lambda: store.list_throughput_history(TENANT_A, 'bad-id'),
            cr.CrusherValidationError, status=422)

        # Strict tenant isolation for throughput history.
        other = store.create_crusher(
            TENANT_B, **valid_args(crusher_label='Synthetic Crusher B'),
            crusher_id=cid)
        self.assertEqual(other['crusher_id'], cid)
        self.assertEqual(store.list_throughput_history(TENANT_B, cid), [])
        b_history = store.record_throughput(
            TENANT_B, cid, 'Synthetic 80 tph label',
            at=T0 + timedelta(hours=3))
        self.assertEqual(
            (b_history['history_id'], b_history['tenant_id'],
             b_history['throughput_label']),
            (3, TENANT_B, 'Synthetic 80 tph label'))
        self.assertEqual(store.list_throughput_history(TENANT_B, cid),
                         [b_history])
        self.assertEqual(store.list_throughput_history(TENANT_A, cid),
                         [first, second])

        # Persistence and append-only throughput-history triggers.
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'crushers'
            path = private_dir / 'crushers.sqlite3'
            with cr.PilotCrusherRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as pstore:
                pc = pstore.create_crusher(
                    TENANT_A, **valid_args(
                        crusher_label='Synthetic Persisted Crusher'))
                p_record = pstore.record_throughput(
                    TENANT_A, pc['crusher_id'], 'Synthetic 200 tph label',
                    actor=SECRET_ASSIGNMENT,
                    at=T0 + timedelta(minutes=5))
                self.assertEqual(p_record['actor'], cr.REDACTED)
            self.assertNotIn(SECRET_MARKER.encode('ascii'),
                             path.read_bytes())
            reopened = cr.PilotCrusherRegistry(path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.list_throughput_history(
                TENANT_A, pc['crusher_id']), [p_record])
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_crusher_throughput_history '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                for sql, params in (
                        ('UPDATE pilot_crusher_throughput_history '
                         'SET throughput_label=? WHERE tenant_id=?',
                         ('tamper', TENANT_A)),
                        ('DELETE FROM pilot_crusher_throughput_history '
                         'WHERE tenant_id=?', (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_crusher_throughput_history '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
            self.assertEqual(reopened.list_throughput_history(
                TENANT_A, pc['crusher_id']), [p_record])


if __name__ == '__main__':
    unittest.main()

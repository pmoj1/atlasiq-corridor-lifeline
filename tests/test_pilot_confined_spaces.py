"""A408 deterministic synthetic tests for tenant confined space registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real confined
space entry, entry permit, atmospheric/gas test, inspection, certification,
safety/compliance assessment, regulatory advice, customer/contact personal
data, secrets, network, GPS/telematics, provider, deployment, email or
external calls. Proves caller-supplied labels/review due date/warning window,
deterministic due/overdue flags, lifecycle, rollups, append-only audit, tenant
isolation and private storage/trigger protections.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_confined_spaces as cs

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
EVAL = T0 + timedelta(hours=12)
TMINUS = T0 - timedelta(days=1)
TENANT_A = 'ten_a408_alpha'
TENANT_B = 'ten_a408_beta'
SECRET_MARKER = 'SYNTHETIC-A408-SECRET-MARKER-7e4a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'csp_' + 'a' * 24
FIXED_ID_B = 'csp_' + 'b' * 24
RECORD_KEYS = {
    'space_id', 'tenant_id', 'space_label', 'site_label',
    'space_type_label', 'review_due_date', 'warning_window_days', 'status',
    'is_identified', 'is_assessed', 'is_closed', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window', 'is_due',
    'is_overdue', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'assessed_at', 'closed_at', 'revision',
    'record_source', 'labels_only', 'entry_permit_verified',
    'inspection_performed', 'real_inspection_certification_claimed',
    'safety_compliance_claimed', 'regulatory_advice', 'live_monitoring_feed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'space_id', 'action', 'actor', 'at', 'detail',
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
        'space_label': '  Synthetic Confined Space 001  ',
        'site_label': '  Synthetic Site Alpha  ',
        'space_type_label': '  Synthetic Vessel Type A  ',
        'review_due_date': '2027-01-05',
        'warning_window_days': 10,
        'actor': '  synthetic-safety-coordinator  ',
    }
    value.update(overrides)
    return value


class ConfinedSpaceBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = cs.PilotConfinedSpaceRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=cs.ConfinedSpaceError,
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


class CreateValidationTests(ConfinedSpaceBase):
    def test_create_exact_keys_labels_dates_windows_honesty_redaction_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_space(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['space_id'], created['space_label'],
             created['site_label'], created['space_type_label'],
             created['review_due_date'], created['warning_window_days'],
             created['status'], created['is_identified'],
             created['is_assessed'], created['is_closed'],
             created['evaluated_at'], created['evaluated_date'],
             created['days_until_due'], created['is_in_warning_window'],
             created['is_due'], created['is_overdue'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['assessed_at'], created['closed_at'],
             created['revision'], created['record_source'],
             created['labels_only'], created['entry_permit_verified'],
             created['inspection_performed'],
             created['real_inspection_certification_claimed'],
             created['safety_compliance_claimed'],
             created['regulatory_advice'], created['live_monitoring_feed'],
             created['external_calls']),
            (TENANT_A, 'csp_' + '0' * 23 + '1', 'Synthetic Confined Space 001',
             'Synthetic Site Alpha', 'Synthetic Vessel Type A', '2027-01-05',
             10, 'identified', True, False, False, iso(T0), '2026-12-22', 14,
             False, False, False, iso(T0), 'synthetic-safety-coordinator',
             iso(T0), 'synthetic-safety-coordinator', iso(T0), None, None, 1,
             'caller_supplied_synthetic', True, False, False, False, False,
             False, False, 0))
        self.assertEqual(
            store.get_space(TENANT_A, created['space_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['space_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['space_id'], 'created',
             'synthetic-safety-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'space_label': 'Synthetic Confined Space 001',
            'site_label': 'Synthetic Site Alpha',
            'space_type_label': 'Synthetic Vessel Type A',
            'review_due_date': '2027-01-05',
            'warning_window_days': 10,
            'status': 'identified',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'entry_permit_verified': False,
            'inspection_performed': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'live_monitoring_feed': False,
            'external_calls': 0,
        })

        # Date object accepted, warning window 0, secret actor redacted.
        second = store.create_space(
            TENANT_A, **valid_args(
                space_label='Synthetic Confined Space 002',
                review_due_date=date(2027, 2, 1), warning_window_days=0,
                actor=SECRET_ASSIGNMENT))
        self.assertEqual(second['review_due_date'], '2027-02-01')
        self.assertEqual(second['days_until_due'], 41)
        self.assertIs(second['is_due'], False)
        self.assertEqual(second['created_by'], cs.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, space_id=second['space_id'])[0]['actor'], cs.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_spaces(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (cs.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_space(value, **base),
                cs.ConfinedSpaceValidationError, status=422)
        for key in ('space_label', 'site_label', 'space_type_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (cs.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_space(
                        TENANT_A, **kwargs),
                    cs.ConfinedSpaceValidationError, status=422)
        for bad_date in (
                None, '', '2027-1-5', '2027-01-05T00:00:00', '20270105',
                '2027-02-30', datetime(2027, 1, 5), 20270105, True, [], {}):
            self.assert_safe_error(
                lambda value=bad_date: store.create_space(
                    TENANT_A, **valid_args(review_due_date=value)),
                cs.ConfinedSpaceValidationError, status=422)
        for bad_window in (
                None, True, False, -1, cs.MAX_WARNING_WINDOW_DAYS + 1,
                1.0, '14', [], {}):
            self.assert_safe_error(
                lambda value=bad_window: store.create_space(
                    TENANT_A, **valid_args(warning_window_days=value)),
                cs.ConfinedSpaceValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (cs.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_space(
                    TENANT_A, **valid_args(actor=value)),
                cs.ConfinedSpaceValidationError, status=422)
        for bad_id in ('', 'csp_1', 'CSP_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_space(
                    TENANT_A, **base, space_id=value),
                cs.ConfinedSpaceValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'licence': 'x'}, {'regulator': 'x'}, {'certification': True},
                {'entry_permit': 'x'}, {'atmospheric_test': 'pass'},
                {'gas_test': '20.9'}, {'classification': 'x'},
                {'safety': 'passed'}, {'compliance': 'ok'},
                {'tracking_url': 'x'}, {'gps': '1,2'}, {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.create_space(
                    TENANT_A, **base, **values),
                cs.ConfinedSpaceValidationError, status=422)
        self.assertEqual(store.list_spaces(TENANT_A)['count'], before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_spaces(TENANT_B)['items'], [])


class LifecycleTests(ConfinedSpaceBase):
    def test_linear_lifecycle_legal_illegal_transitions_events_and_terminal(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_space(TENANT_A, **valid_args())
        sid = first['space_id']
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, sid, 'identified'),
            cs.ConfinedSpaceStateError, status=409)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, sid, 'closed'),
            cs.ConfinedSpaceStateError, status=409)
        self.assertEqual(store.get_space(TENANT_A, sid), first)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        assessed = store.assess_space(
            TENANT_A, sid, actor='assessor', at=T0 + timedelta(hours=1))
        self.assertEqual(
            (assessed['status'], assessed['is_identified'],
             assessed['is_assessed'], assessed['is_closed'],
             assessed['assessed_at'], assessed['closed_at'],
             assessed['revision'], assessed['updated_by'],
             assessed['updated_at'], assessed['status_changed_at']),
            ('assessed', False, True, False, iso(T0 + timedelta(hours=1)),
             None, 2, 'assessor', iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=1))))
        self.assert_safe_error(
            lambda: store.assess_space(TENANT_A, sid),
            cs.ConfinedSpaceStateError, status=409)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, sid, 'identified'),
            cs.ConfinedSpaceStateError, status=409)
        closed = store.close_space(
            TENANT_A, sid, actor='closer', at=T0 + timedelta(hours=2))
        self.assertEqual(
            (closed['status'], closed['is_identified'],
             closed['is_assessed'], closed['is_closed'],
             closed['assessed_at'], closed['closed_at'],
             closed['revision'], closed['updated_by'],
             closed['updated_at'], closed['status_changed_at']),
            ('closed', False, False, True, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=2)), 3, 'closer',
             iso(T0 + timedelta(hours=2)), iso(T0 + timedelta(hours=2))))
        before_terminal = store.get_space(TENANT_A, sid)
        event_count = len(store.list_events(TENANT_A))
        for target in ('identified', 'assessed', 'closed'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, sid, value),
                cs.ConfinedSpaceStateError, status=409)
        self.assertEqual(store.get_space(TENANT_A, sid), before_terminal)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        events = store.list_events(TENANT_A, space_id=sid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'status_changed', 'status_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_status': 'identified', 'to_status': 'assessed',
            'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_status': 'assessed', 'to_status': 'closed', 'revision': 3})
        self.assertEqual(
            [(item['actor'], item['at']) for item in events[1:]],
            [('assessor', iso(T0 + timedelta(hours=1))),
             ('closer', iso(T0 + timedelta(hours=2)))])
        self.assertEqual(
            store.list_events(TENANT_A, action='status_changed')[0]['detail'],
            {'from_status': 'identified', 'to_status': 'assessed',
             'revision': 2})

        # Sensitive actor redaction on transition.
        second = store.create_space(
            TENANT_A, **valid_args(space_label='Synthetic Confined Space 002'))
        moved = store.assess_space(
            TENANT_A, second['space_id'], actor=SECRET_ASSIGNMENT)
        self.assertEqual(moved['updated_by'], cs.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, space_id=second['space_id'])[-1]['actor'], cs.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_status in (None, '', 'Identified', 'open', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second['space_id'], value),
                cs.ConfinedSpaceValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'csp_' + 'f' * 24, 'assessed'),
            cs.ConfinedSpaceNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Confined space not found')
        self.assert_safe_error(
            lambda: store.assess_space(TENANT_B, sid),
            cs.ConfinedSpaceNotFoundError, status=404)


class DueFlagsAndQueryTests(ConfinedSpaceBase):
    def test_due_overdue_boundaries_filters_pagination_due_query_and_clock(self):
        clock = FakeClock([EVAL])
        ids = ['csp_' + str(n) * 24 for n in range(1, 7)]
        store = self.make_store(now=clock, id_generator=DeterministicIds(ids))
        sp1 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 001',
            space_type_label='Synthetic Vessel Type A',
            site_label='Synthetic Site Alpha',
            review_due_date='2026-12-23', warning_window_days=1,
            at=T0 + timedelta(minutes=1)))
        sp2 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 002',
            space_type_label='Synthetic Vessel Type A',
            site_label='Synthetic Site Alpha',
            review_due_date='2026-12-22', warning_window_days=0,
            at=T0 + timedelta(minutes=2)))
        sp3 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 003',
            space_type_label='Synthetic Vessel Type B',
            site_label='Synthetic Site Beta',
            review_due_date='2026-12-21', warning_window_days=1,
            at=T0 + timedelta(minutes=3)))
        sp4 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 004',
            space_type_label='Synthetic Vessel Type B',
            site_label='Synthetic Site Beta',
            review_due_date='2026-12-24', warning_window_days=1,
            at=T0 + timedelta(minutes=4)))
        sp5 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 005',
            space_type_label='Synthetic Vessel Type A',
            site_label='Synthetic Site Alpha',
            review_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=5)))
        store.assess_space(TENANT_A, sp5['space_id'],
                           at=T0 + timedelta(minutes=7))
        sp6 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Confined Space 006',
            space_type_label='Synthetic Vessel Type A',
            site_label='Synthetic Site Alpha',
            review_due_date='2026-12-21', warning_window_days=5,
            at=T0 + timedelta(minutes=6)))
        store.assess_space(TENANT_A, sp6['space_id'],
                           at=T0 + timedelta(minutes=7))
        store.close_space(TENANT_A, sp6['space_id'],
                          at=T0 + timedelta(minutes=8))
        self.assertEqual(
            (sp1['space_id'], sp2['space_id'], sp3['space_id'],
             sp4['space_id'], sp5['space_id'], sp6['space_id']), tuple(ids))

        listing = store.list_spaces(TENANT_A)
        self.assertEqual(set(listing), ENVELOPE_KEYS)
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['evaluated_at'], iso(EVAL))
        self.assertEqual(listing['evaluated_date'], '2026-12-22')
        self.assertEqual(
            [item['space_id'] for item in listing['items']],
            [sp6['space_id'], sp5['space_id'], sp4['space_id'],
             sp3['space_id'], sp2['space_id'], sp1['space_id']])
        by_id = {item['space_id']: item for item in listing['items']}
        self.assertEqual(
            [(by_id[ids[i]]['days_until_due'],
              by_id[ids[i]]['is_in_warning_window'],
              by_id[ids[i]]['is_due'], by_id[ids[i]]['is_overdue'])
             for i in range(6)],
            [(1, True, True, False), (0, True, True, False),
             (-1, False, True, True), (2, False, False, False),
             (-1, False, True, True), (-1, False, False, False)])
        self.assertIs(by_id[ids[4]]['is_assessed'], True)
        self.assertIs(by_id[ids[5]]['is_closed'], True)

        self.assertEqual(
            store.list_spaces(TENANT_A, status='assessed')['items'],
            [store.get_space(TENANT_A, sp5['space_id'])])
        self.assertEqual(
            store.list_spaces(TENANT_A, status='closed')['items'],
            [store.get_space(TENANT_A, sp6['space_id'])])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, site_label='  synthetic site beta  ')['items']],
            [sp4['space_id'], sp3['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, space_type_label='synthetic vessel type a')[
                    'items']],
            [sp6['space_id'], sp5['space_id'], sp2['space_id'],
             sp1['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, status='identified', site_label='Synthetic Site Beta'
            )['items']],
            [sp4['space_id'], sp3['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, due=True)['items']],
            [sp5['space_id'], sp3['space_id'], sp2['space_id'],
             sp1['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, overdue=True)['items']],
            [sp5['space_id'], sp3['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, due=False)['items']],
            [sp6['space_id'], sp4['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, overdue=False)['items']],
            [sp6['space_id'], sp4['space_id'], sp2['space_id'],
             sp1['space_id']])
        self.assertEqual(
            [item['space_id'] for item in store.list_spaces(
                TENANT_A, status='identified', overdue=True)['items']],
            [sp3['space_id']])
        page = store.list_spaces(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['space_id'] for item in page['items']],
            [sp5['space_id'], sp4['space_id']])
        self.assertEqual(page['count'], 2)
        self.assertEqual(
            store.list_spaces(TENANT_A, limit=1, offset=8),
            {'items': [], 'count': 0, 'evaluated_at': iso(EVAL),
             'evaluated_date': '2026-12-22'})

        due = store.due_spaces(TENANT_A)
        self.assertEqual(set(due), ENVELOPE_KEYS)
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            [item['space_id'] for item in due['items']],
            [sp3['space_id'], sp5['space_id'], sp2['space_id'],
             sp1['space_id']])
        warning_only = store.due_spaces(TENANT_A, include_overdue=False)
        self.assertEqual(
            [item['space_id'] for item in warning_only['items']],
            [sp2['space_id'], sp1['space_id']])
        due_page = store.due_spaces(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['space_id'] for item in due_page['items']],
            [sp5['space_id'], sp2['space_id']])

        early3 = store.get_space(TENANT_A, sp3['space_id'], at=TMINUS)
        self.assertEqual(
            (early3['evaluated_date'], early3['days_until_due'],
             early3['is_in_warning_window'], early3['is_due'],
             early3['is_overdue']),
            ('2026-12-21', 0, True, True, False))
        early2 = store.get_space(TENANT_A, sp2['space_id'], at=TMINUS)
        self.assertIs(early2['is_due'], False)
        self.assertIs(early2['is_overdue'], False)
        clock.values = [TMINUS]
        self.assertEqual(
            store.get_space(TENANT_A, sp3['space_id'])['evaluated_date'],
            '2026-12-21')
        clock_listing = store.list_spaces(TENANT_A)
        self.assertEqual(clock_listing['evaluated_at'], iso(TMINUS))
        self.assertEqual(clock_listing['evaluated_date'], '2026-12-21')
        self.assertEqual(
            {item['space_id']: item for item in clock_listing['items']}[
                sp3['space_id']]['is_overdue'], False)
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(
            store.get_space(TENANT_A, sp3['space_id'], at=EVAL)[
                'is_overdue'], True)
        at_plus8 = datetime(2026, 12, 23, 7, 30, tzinfo=timezone(
            timedelta(hours=8)))
        self.assertEqual(
            store.list_spaces(TENANT_A, at=at_plus8)['evaluated_at'],
            iso(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)))
        self.assertEqual(
            store.list_spaces(TENANT_A, at=at_plus8)['evaluated_date'],
            '2026-12-22')

        for kwargs in (
                {'status': 'open'}, {'due': 1}, {'due': 'yes'},
                {'overdue': 0}, {'overdue': 'no'}, {'limit': 0},
                {'limit': True}, {'offset': -1},
                {'offset': cs.MAX_LIST_OFFSET + 1},
                {'site_label': SECRET_ASSIGNMENT},
                {'space_type_label': EMAIL_FIXTURE}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_spaces(
                    TENANT_A, at=EVAL, **values),
                cs.ConfinedSpaceValidationError, status=422)
        for kwargs in (
                {'include_overdue': 'yes'}, {'include_overdue': 1},
                {'limit': 0}, {'offset': -1}, {'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.due_spaces(TENANT_A, **values),
                cs.ConfinedSpaceValidationError, status=422)


class RollupsHistoryIsolationTests(ConfinedSpaceBase):
    def test_rollups_history_aliases_filters_and_tenant_isolation(self):
        fixed_c = 'csp_' + 'c' * 24
        fixed_d = 'csp_' + 'd' * 24
        store = self.make_store(
            now=FakeClock([EVAL]),
            id_generator=DeterministicIds([
                FIXED_ID_A, FIXED_ID_B, fixed_c, fixed_d]))
        r1 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Space A1',
            space_type_label='Synthetic Tank Entry Type',
            site_label='Synthetic Site Beta',
            review_due_date='2026-12-23', warning_window_days=3,
            at=T0 + timedelta(minutes=1)))
        r2 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Space A2',
            space_type_label='Synthetic Tank Entry Type',
            site_label='Synthetic Site Beta',
            review_due_date='2026-12-20', warning_window_days=3,
            at=T0 + timedelta(minutes=2)))
        store.assess_space(TENANT_A, r2['space_id'],
                           at=T0 + timedelta(minutes=5))
        r3 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Manhole B1',
            space_type_label='Synthetic Manhole Type',
            site_label='Synthetic Site Alpha',
            review_due_date='2027-01-10', warning_window_days=5,
            at=T0 + timedelta(minutes=3)))
        store.assess_space(TENANT_A, r3['space_id'],
                           at=T0 + timedelta(minutes=5))
        store.close_space(TENANT_A, r3['space_id'],
                          at=T0 + timedelta(minutes=6))
        r4 = store.create_space(TENANT_A, **valid_args(
            space_label='Synthetic Manhole B2',
            space_type_label='Synthetic Manhole Type',
            site_label='Synthetic Site Alpha',
            review_due_date='2026-12-24', warning_window_days=2,
            at=T0 + timedelta(minutes=4)))
        self.assertEqual(
            (r1['space_id'], r2['space_id'], r3['space_id'],
             r4['space_id']),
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
                'identified': 2, 'assessed': 1, 'closed': 1},
            'by_site': [
                {'site_label': 'Synthetic Site Alpha', 'total': 2,
                 'identified': 1, 'assessed': 0, 'closed': 1,
                 'due': 1, 'overdue': 0},
                {'site_label': 'Synthetic Site Beta', 'total': 2,
                 'identified': 1, 'assessed': 1, 'closed': 0,
                 'due': 2, 'overdue': 1},
            ],
            'by_type': [
                {'space_type_label': 'Synthetic Manhole Type', 'total': 2,
                 'identified': 1, 'assessed': 0, 'closed': 1,
                 'due': 1, 'overdue': 0},
                {'space_type_label': 'Synthetic Tank Entry Type',
                 'total': 2, 'identified': 1, 'assessed': 1, 'closed': 0,
                 'due': 2, 'overdue': 1},
            ],
        }
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.rollups(TENANT_A), expected_rollups)
        self.assertEqual(store.site_type_status_rollups(TENANT_A),
                         expected_rollups)
        self.assertEqual(store.rollups('ten_a408_unknown'), {
            'tenant_id': 'ten_a408_unknown', 'evaluated_at': iso(EVAL),
            'evaluated_date': '2026-12-22', 'total': 0, 'due': 0,
            'overdue': 0, 'in_warning_window': 0,
            'by_status': {'identified': 0, 'assessed': 0, 'closed': 0},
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
            [item['space_id'] for item in events],
            [FIXED_ID_A, FIXED_ID_B, FIXED_ID_B, fixed_c, fixed_c, fixed_c,
             fixed_d])
        self.assertEqual(
            [item['action'] for item in store.list_events(
                TENANT_A, space_id=FIXED_ID_B)],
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
        other = store.create_space(
            TENANT_B, **valid_args(
                space_label='Synthetic Space A1',
                space_type_label='Synthetic Tank Entry Type',
                site_label='Synthetic Site Beta',
                review_due_date='2026-12-20', warning_window_days=3,
                at=T0 + timedelta(minutes=7)),
            space_id=FIXED_ID_A)
        self.assertEqual(
            (other['tenant_id'], other['space_id'], other['status'],
             other['is_overdue'], other['days_until_due']),
            (TENANT_B, FIXED_ID_A, 'identified', True, -2))
        store.assess_space(TENANT_A, FIXED_ID_A,
                           at=T0 + timedelta(minutes=8))
        self.assertEqual(store.get_space(
            TENANT_A, FIXED_ID_A)['status'], 'assessed')
        self.assertEqual(store.get_space(
            TENANT_B, FIXED_ID_A, at=T0 + timedelta(minutes=7)), other)
        self.assertEqual(store.rollups(TENANT_B)['total'], 1)
        self.assertEqual(store.rollups(TENANT_B)['overdue'], 1)
        self.assertEqual(store.rollups(TENANT_B)['by_status'], {
            'identified': 1, 'assessed': 0, 'closed': 0})
        self.assertEqual(len(store.list_events(TENANT_A)), 8)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_space(TENANT_A, 'csp_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.assess_space(TENANT_B, FIXED_ID_B),
            cs.ConfinedSpaceNotFoundError, status=404)
        self.assertEqual(store.list_events('ten_a408_unknown'), [])
        self.assertEqual(store.due_spaces('ten_a408_unknown')['count'], 0)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'space_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                cs.ConfinedSpaceValidationError, status=422)


class PersistenceTriggersTests(ConfinedSpaceBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'confined-spaces'
            path = private_dir / 'confined_spaces.sqlite3'
            with cs.PilotConfinedSpaceRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_space(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], cs.REDACTED)
                store.assess_space(
                    TENANT_A, created['space_id'], actor='assessor',
                    at=T0 + timedelta(minutes=10))
                final = store.close_space(
                    TENANT_A, created['space_id'], actor='closer',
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
                    'pilot_confined_spaces', 'pilot_confined_space_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_confined_spaces)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_confined_space_events)')}
                self.assertTrue({
                    'tenant_id', 'space_id', 'space_label', 'space_key',
                    'site_label', 'site_key', 'space_type_label',
                    'space_type_key', 'review_due_date',
                    'warning_window_days', 'status', 'created_at',
                    'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'assessed_at', 'closed_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'space_id', 'action', 'actor',
                    'at', 'detail'} <= event_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'address', 'licence', 'license',
                        'recipient', 'message', 'note', 'notes',
                        'entry_permit', 'atmospheric_test', 'gas_test',
                        'inspection_result', 'certification', 'certificate',
                        'safety', 'compliance', 'regulatory', 'advice',
                        'regulator', 'tracking_url', 'gps', 'telematics',
                        'secret', 'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = cs.PilotConfinedSpaceRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_space(
                TENANT_A, created['space_id'],
                at=T0 + timedelta(minutes=20)), final)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(history[0]['actor'], cs.REDACTED)
            self.assertEqual(history[1]['detail'], {
                'from_status': 'identified', 'to_status': 'assessed',
                'revision': 2})
            self.assertEqual(history[2]['detail'], {
                'from_status': 'assessed', 'to_status': 'closed',
                'revision': 3})
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [final, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_confined_spaces WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_confined_spaces SET space_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET site_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET space_type_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET review_due_date=? '
                 'WHERE tenant_id=?', ('2027-12-31', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET warning_window_days=? '
                 'WHERE tenant_id=?', (99, TENANT_A)),
                ('UPDATE pilot_confined_spaces SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('identified', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('assessed', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET status=? '
                 'WHERE tenant_id=?', ('identified', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('closed', TENANT_A)),
                ('UPDATE pilot_confined_spaces SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_confined_space_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_confined_space_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_confined_spaces '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_confined_space_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                row = db.execute(
                    'SELECT status, space_label, review_due_date, '
                    'warning_window_days, revision FROM pilot_confined_spaces '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('closed', 'Synthetic Confined Space 001',
                                 '2027-01-05', 10, 3))
            self.assertEqual(reopened.get_space(
                TENANT_A, created['space_id'],
                at=T0 + timedelta(minutes=20)), final)

        source = Path(cs.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(cs.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(cs.STATUSES, ('identified', 'assessed', 'closed'))
        self.assertEqual(cs.ACTIVE_STATUSES, ('identified', 'assessed'))
        self.assertEqual(cs.LEGAL_TRANSITIONS, {
            'identified': ('assessed',), 'assessed': ('closed',),
            'closed': ()})
        self.assertEqual(cs.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(cs.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertIs(cs.PilotConfinedSpaceRegistry, cs.PilotConfinedSpaceStore)
        self.assertIs(cs.PilotConfinedSpaceRegistry, cs.ConfinedSpaceRegistry)
        self.assertIs(cs.PilotConfinedSpaceRegistry, cs.ConfinedSpaceStore)


class ClockQuotaStorageTests(ConfinedSpaceBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = cs.PilotConfinedSpaceRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_space(TENANT_A, **valid_args())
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
            record = store.create_space(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['evaluated_at'], iso(T0))
            moved = store.assess_space(
                TENANT_A, record['space_id'], at=at_value)
            self.assertEqual(moved['assessed_at'], iso(T0))
            self.assertEqual(moved['revision'], 2)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = cs.PilotConfinedSpaceRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_space(TENANT_A, **valid_args()),
                cs.ConfinedSpaceValidationError, status=422)
            record = store.create_space(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.assess_space(TENANT_A, record['space_id']),
                cs.ConfinedSpaceValidationError, status=422)
        raising = cs.PilotConfinedSpaceRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_space(TENANT_A, **valid_args()),
            cs.ConfinedSpaceValidationError, status=422)
        self.assertEqual(raising.list_spaces(TENANT_A, at=T0)['count'], 0)
        record = raising.create_space(TENANT_A, **valid_args(at=T0))
        self.assertEqual(raising.rollups(TENANT_A, at=T0)['total'], 1)
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.assess_space(
                    TENANT_A, record['space_id'], at=value),
                cs.ConfinedSpaceValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.list_spaces(
                    TENANT_A, at=value),
                cs.ConfinedSpaceValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.due_spaces(
                    TENANT_A, at=value),
                cs.ConfinedSpaceValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.rollups(TENANT_A, at=value),
                cs.ConfinedSpaceValidationError, status=422)
        self.assertEqual(raising.get_space(
            TENANT_A, record['space_id'], at=T0), record)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_spaces_per_tenant=2)
        first = limited.create_space(
            TENANT_A, **valid_args(space_label='Synthetic One'))
        second = limited.create_space(
            TENANT_A, **valid_args(space_label='Synthetic Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_space(
                TENANT_A, **valid_args(space_label='Synthetic Three')),
            cs.ConfinedSpaceLimitError, status=409)
        self.assertEqual(limited.list_spaces(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_space(
            TENANT_A, first['space_id']), first)
        self.assertEqual(limited.get_space(
            TENANT_A, second['space_id']), second)
        b_first = limited.create_space(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['status']),
            (TENANT_B, 'identified'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_space(
            TENANT_A, **valid_args(), space_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_space(
                TENANT_A, **valid_args(), space_id=FIXED_ID_A),
            cs.ConfinedSpaceConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_spaces(TENANT_A)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_space(TENANT_A, **valid_args()),
            cs.ConfinedSpaceValidationError, status=422)
        self.assertEqual(bad_gen.list_spaces(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_space(TENANT_A, **valid_args()),
            cs.ConfinedSpaceValidationError, status=422)
        self.assertEqual(wrong_prefix.list_spaces(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_space(TENANT_A, **valid_args())
        self.assertEqual(first_collision['space_id'], FIXED_ID_A)
        second_collision = collision.create_space(
            TENANT_A, **valid_args(space_label='Synthetic Collision'))
        self.assertEqual(second_collision['space_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_space(
            TENANT_A, **valid_args())['space_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_space(
                TENANT_A, **valid_args(space_label='Synthetic Duplicate')),
            cs.ConfinedSpaceStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_spaces(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_space(TENANT_A, **valid_args()),
                lambda: closed.get_space(TENANT_A, FIXED_ID_A),
                lambda: closed.list_spaces(TENANT_A),
                lambda: closed.due_spaces(TENANT_A),
                lambda: closed.rollups(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'assessed'),
                lambda: closed.assess_space(TENANT_A, FIXED_ID_A),
                lambda: closed.close_space(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, cs.ConfinedSpaceStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_spaces_per_tenant': 0},
                       {'max_spaces_per_tenant': True},
                       {'max_spaces_per_tenant':
                        cs.HARD_MAX_SPACES_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: cs.PilotConfinedSpaceRegistry(
                    ':memory:', **values), cs.ConfinedSpaceError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'cs-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'cs.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: cs.PilotConfinedSpaceRegistry(
                        value, now=FakeClock([T0])),
                    cs.ConfinedSpaceStorageError, status=503)


if __name__ == '__main__':
    unittest.main()

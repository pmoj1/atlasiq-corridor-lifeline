"""A449 deterministic synthetic tests for support-ticket SLA escalation backend.

Temp SQLite/in-memory fixtures and injected clocks/calendars only; no real
accounts/users/tickets/customers, no notifications, email, mail transport,
secrets, network, provider calls, deployment or package installs. Covers
tenant-scoped priority SLA policies, business-hours/holiday fixed-offset
calendars, exact breach/at-risk evaluation over caller-passed ticket-shaped
records without editing A446, append-only escalation events with caps/triggers,
private 0600/0700 storage, strict tenant isolation, fixed non-echoing errors
and no-notification honesty hygiene.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_support_sla as sla

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MICRO = timedelta(microseconds=1)
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
POLICY_A = 'sla_' + 'a' * 24
POLICY_B = 'sla_' + 'b' * 24
SECRET_MARKER = 'SYNTHETIC-A449-SECRET-MARKER-91'
EMAIL_FIXTURE = 'synthetic.person@example.invalid'
PHONE_FIXTURE = '+61 400 123 456'
URL_FIXTURE = 'https://example.invalid/synthetic-sla'
TICKET_1 = 'tkt_' + '1' * 24
TICKET_2 = 'tkt_' + '2' * 24
TICKET_3 = 'tkt_' + '3' * 24


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.value


class DeterministicIds:
    def __init__(self, values=None, *, prefix='sla_'):
        self._values = list(values) if values is not None else None
        self._prefix = prefix
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


POLICY_KEYS = {
    'policy_id', 'tenant_id', 'priority',
    'first_response_target_seconds', 'resolution_target_seconds',
    'at_risk_seconds', 'calendar', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'revision', 'record_source',
    'notification_sent', 'email_sent', 'external_calls',
}
TRACK_KEYS = {
    'target_seconds', 'at_risk_seconds', 'due_at', 'completed_at',
    'is_completed', 'elapsed_business_seconds', 'remaining_business_seconds',
    'state', 'is_on_track', 'is_at_risk', 'is_breached', 'is_met',
    'is_not_tracked', 'escalation_recommended',
}
EVAL_KEYS = {
    'tenant_id', 'ticket_id', 'priority', 'status', 'policy_id',
    'policy_revision', 'created_at', 'evaluated_at', 'first_response',
    'resolution', 'overall_state', 'is_breached', 'is_at_risk',
    'is_on_track', 'is_met', 'is_not_tracked', 'escalation_required',
    'escalation_tracks', 'record_source', 'notification_sent', 'email_sent',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'policy_id', 'ticket_id', 'priority', 'track',
    'state', 'evaluated_at', 'due_at', 'completed_at', 'policy_revision',
    'actor', 'detail', 'record_source', 'notification_sent', 'email_sent',
    'external_calls',
}
DEFAULT_CALENDAR = {
    'utc_offset_minutes': 0,
    'weekly_hours': {
        str(day): [{'start': '00:00', 'end': '24:00'}] for day in range(7)
    },
    'holidays': [],
}
WEEKDAY_CALENDAR = {
    'utc_offset_minutes': 0,
    'weekly_hours': {
        '0': [{'start': '09:00', 'end': '12:00'},
              {'start': '13:00', 'end': '17:00'}],
        '1': [{'start': '09:00', 'end': '12:00'},
              {'start': '13:00', 'end': '17:00'}],
        '2': [{'start': '09:00', 'end': '12:00'},
              {'start': '13:00', 'end': '17:00'}],
        '3': [{'start': '09:00', 'end': '12:00'},
              {'start': '13:00', 'end': '17:00'}],
        '4': [{'start': '09:00', 'end': '12:00'},
              {'start': '13:00', 'end': '17:00'}],
        '5': [],
        '6': [],
    },
    'holidays': ['2026-12-21'],
}


def ticket(ticket_id=TICKET_1, *, priority='normal', status='open',
           created_at=BASE, **extra):
    value = {
        'ticket_id': ticket_id,
        'tenant_id': TENANT_A,
        'priority': priority,
        'status': status,
        'created_at': created_at,
    }
    value.update(extra)
    return value


class BaseCase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock(BASE))
        kwargs.setdefault('id_generator', DeterministicIds())
        store = sla.PilotSupportSlaStore(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def set_normal(self, store, tenant=TENANT_A, **overrides):
        args = {
            'first_response_target_seconds': 1800,
            'resolution_target_seconds': 3600,
            'calendar': None,
            'at_risk_seconds': 360,
            'actor': 'admin-one',
            'at': BASE,
        }
        args.update(overrides)
        return store.set_policy(tenant, overrides.pop('priority', 'normal'), **{
            key: value for key, value in args.items() if key != 'priority'})


class ConstructorStorageTests(BaseCase):
    def test_constants_constructor_private_storage_aliases_and_closed(self):
        self.assertEqual(sla.POLICIES_TABLE, 'pilot_support_sla_policies')
        self.assertEqual(sla.ESCALATIONS_TABLE,
                         'pilot_support_sla_escalations')
        self.assertEqual(sla.POLICY_ID_PREFIX, 'sla_')
        self.assertEqual(sla.POLICY_ID_PATTERN, r'^sla_[0-9a-f]{24}$')
        self.assertEqual(sla.TICKET_PRIORITIES,
                         ('low', 'normal', 'high', 'urgent'))
        self.assertEqual(sla.TICKET_STATUSES,
                         ('open', 'triaged', 'in_progress', 'waiting',
                          'resolved', 'closed'))
        self.assertEqual(sla.TERMINAL_STATUSES, ('resolved', 'closed'))
        self.assertEqual(sla.TRACKS, ('first_response', 'resolution'))
        self.assertEqual(sla.ESCALATION_STATES, ('at_risk', 'breached'))
        self.assertEqual(sla.OVERALL_STATES,
                         ('on_track', 'at_risk', 'breached', 'met',
                          'not_tracked'))
        self.assertEqual(sla.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(sla.DEFAULT_MAX_EVENTS_PER_TENANT, 5000)
        self.assertEqual(sla.HARD_MAX_EVENTS_PER_TENANT, 20000)
        self.assertEqual(sla.MAX_TARGET_SECONDS, 31536000)
        self.assertEqual(sla.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(sla.MAX_LIST_LIMIT, 500)
        self.assertEqual(sla.MAX_LIST_OFFSET, 100000)
        self.assertEqual(sla.REDACTED, '[REDACTED]')
        self.assertIs(sla.PilotSupportSlaRegistry, sla.PilotSupportSlaStore)
        self.assertIs(sla.SupportSlaRegistry, sla.PilotSupportSlaStore)
        self.assertIs(sla.SupportSlaStore, sla.PilotSupportSlaStore)
        self.assertEqual(sla.SupportSlaValidationError.status, 422)
        self.assertEqual(sla.SupportSlaAuthorizationError.status, 403)
        self.assertEqual(sla.SupportSlaNotFoundError.status, 404)
        self.assertEqual(sla.SupportSlaConflictError.status, 409)
        self.assertEqual(sla.SupportSlaLimitError.status, 409)
        self.assertEqual(sla.SupportSlaStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(sla.SupportSlaValidationError):
                sla.PilotSupportSlaStore(':memory:', now=bad_now)
        for bad_gen in (42, 'ids', []):
            with self.assertRaises(sla.SupportSlaValidationError):
                sla.PilotSupportSlaStore(':memory:', id_generator=bad_gen)
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                sla.PilotSupportSlaStore(
                    ':memory:', max_events_per_tenant=bad_max)
            self.assertIn('max_events_per_tenant', str(caught.exception))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        sla.SupportSlaStorageError) as caught:
                    sla.PilotSupportSlaStore(bad_path)
                self.assertEqual(str(caught.exception),
                                 'SLA registry storage unavailable')

        with sla.PilotSupportSlaStore(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            policy = self.set_normal(store)
            self.assertEqual(policy['policy_id'], 'sla_' + '0' * 24)
            self.assertEqual(store.get_policy(TENANT_A, 'normal'), policy)
        store.close()
        store.close()
        calls = (
            lambda: self.set_normal(store),
            lambda: store.get_policy(TENANT_A, 'normal'),
            lambda: store.list_policies(TENANT_A),
            lambda: store.evaluate_ticket(TENANT_A, ticket()),
            lambda: store.evaluate_tickets(TENANT_A, [ticket()]),
            lambda: store.record_escalations(TENANT_A, [ticket()]),
            lambda: store.list_escalations(TENANT_A),
            lambda: store.list_events(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(sla.SupportSlaStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'SLA registry storage unavailable')

    def test_id_generator_collision_retry_invalid_and_exhaustion(self):
        def raising(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        bad = self.make_store(id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            self.set_normal(bad)
        self.assertEqual(str(caught.exception),
                         'SLA policy id generator is invalid')
        self.assertEqual(bad.list_policies(TENANT_A)['items'], [])

        raising_store = self.make_store(id_generator=raising)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            self.set_normal(raising_store)
        self.assertEqual(str(caught.exception),
                         'SLA policy id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising_store.list_policies(TENANT_A)['items'], [])

        tokens = [POLICY_A, POLICY_A, POLICY_B]
        retry = self.make_store(id_generator=DeterministicIds(tokens))
        low = self.set_normal(retry, priority='low')
        self.assertEqual(low['policy_id'], POLICY_A)
        normal = self.set_normal(retry, priority='normal', at=BASE + SECOND)
        self.assertEqual(normal['policy_id'], POLICY_B)
        self.assertEqual(len(retry.list_policies(TENANT_A)['items']), 2)

        exhausted = self.make_store(
            id_generator=lambda prefix: POLICY_A)
        self.set_normal(exhausted, priority='low')
        with self.assertRaises(sla.SupportSlaStorageError) as caught:
            self.set_normal(exhausted, priority='high')
        self.assertEqual(str(caught.exception),
                         'Could not allocate SLA policy id')
        self.assertEqual(
            len(exhausted.list_policies(TENANT_A)['items']), 1)


class CalendarTests(unittest.TestCase):
    def test_calendar_default_normalisation_validation_and_bounds(self):
        default = sla.BusinessCalendar()
        self.assertEqual(default.to_dict(), DEFAULT_CALENDAR)
        self.assertEqual(sla.BusinessCalendar().weekly_hours,
                         DEFAULT_CALENDAR['weekly_hours'])
        self.assertEqual(sla.BusinessCalendar().holidays, [])

        calendar = sla.BusinessCalendar(
            {'0': [['09:00', '12:00'], {'start': '13:00', 'end': '17:00'}],
             5: [('00:00', '24:00')]},
            utc_offset_minutes=480,
            holidays=['2026-12-25', '2026-12-25', '2026-01-01'])
        self.assertEqual(calendar.utc_offset_minutes, 480)
        self.assertEqual(calendar.holidays, ['2026-01-01', '2026-12-25'])
        self.assertEqual(calendar.to_dict(), {
            'utc_offset_minutes': 480,
            'weekly_hours': {
                '0': [{'start': '09:00', 'end': '12:00'},
                      {'start': '13:00', 'end': '17:00'}],
                '1': [],
                '2': [],
                '3': [],
                '4': [],
                '5': [{'start': '00:00', 'end': '24:00'}],
                '6': [],
            },
            'holidays': ['2026-01-01', '2026-12-25'],
        })
        self.assertEqual(sla.BusinessCalendar(None, holidays=None).to_dict(),
                         DEFAULT_CALENDAR)
        self.assertEqual(sla.BusinessCalendar(None, holidays=[]).to_dict(),
                         DEFAULT_CALENDAR)
        self.assertEqual(sla.BusinessCalendar(
            {'1': [['09:00', '10:00']]}).weekly_hours['1'],
            [{'start': '09:00', 'end': '10:00'}])

        for kwargs in (
                {'utc_offset_minutes': True},
                {'utc_offset_minutes': 1.5},
                {'utc_offset_minutes': -721},
                {'utc_offset_minutes': 841},
                {'utc_offset_minutes': '0'},
        ):
            with self.assertRaises(sla.SupportSlaValidationError) as caught:
                sla.BusinessCalendar(None, **kwargs)
            self.assertIn('utc_offset_minutes', str(caught.exception))

        for bad_weekly in (
                'weekdays', [], 42,
                {'7': [['09:00', '17:00']]},
                {'-1': [['09:00', '17:00']]},
                {'mon': [['09:00', '17:00']]},
                {True: [['09:00', '17:00']]},
                {0: 'not-a-list'},
                {0: [['09:00', '17:00'], ['16:00', '18:00']]},
                {0: [['09:00', '12:00'], ['11:00', '13:00']]},
                {0: [['17:00', '09:00']]},
                {0: [['09:00', '09:00']]},
                {0: [['24:00', '24:00']]},
                {0: [['9:00', '17:00']]},
                {0: [['09:60', '17:00']]},
                {0: [['09:00']]},
                {0: [['09:00', '17:00', '18:00']]},
                {0: [{'start': '09:00'}]},
                {0: [{'start': '09:00', 'end': '17:00', 'x': 1}]},
                {0: [['09:00', '10:00']] * 9},
                {0: []},
                {0: [], '1': []},
        ):
            with self.assertRaises(sla.SupportSlaValidationError):
                sla.BusinessCalendar(bad_weekly)

        for bad_holidays in (
                '2026-12-25', b'2026-12-25', 123,
                ['2026-1-1'], ['2026-02-30'], ['20261225'], [20261225],
                ['2026-12-25T00:00:00'], ['']):
            with self.assertRaises(sla.SupportSlaValidationError):
                sla.BusinessCalendar(None, holidays=bad_holidays)
        with self.assertRaises(sla.SupportSlaValidationError):
            sla.BusinessCalendar(
                None,
                holidays=[f'2026-{1 + i // 28:02d}-{1 + i % 28:02d}'
                          for i in range(1001)])

        for bad_cal in ('calendar', [], 42, {'unknown': 1},
                        {'weekly_hours': {'0': [['09:00', '17:00']]},
                         'extra': 1}):
            with self.assertRaises(sla.SupportSlaValidationError):
                sla._coerce_calendar(bad_cal)
        self.assertEqual(sla._coerce_calendar(None).to_dict(),
                         DEFAULT_CALENDAR)
        self.assertEqual(sla._coerce_calendar(calendar).to_dict(),
                         calendar.to_dict())
        self.assertEqual(sla._coerce_calendar(
            {'weekly_hours': {'0': [['09:00', '17:00']]}}).to_dict(),
            {'utc_offset_minutes': 0,
             'weekly_hours': {
                 '0': [{'start': '09:00', 'end': '17:00'}],
                 '1': [], '2': [], '3': [], '4': [], '5': [], '6': []},
             'holidays': []})


class PolicyTests(BaseCase):
    def test_policy_create_update_auth_validation_isolation_and_redaction(self):
        clock = FakeClock(BASE)
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        policy = store.set_policy(
            TENANT_A, 'urgent', first_response_target_seconds=3600,
            resolution_target_seconds=7200, actor='  ops-admin  ')
        self.assertEqual(set(policy), POLICY_KEYS)
        self.assertEqual(policy['policy_id'], 'sla_' + '0' * 24)
        self.assertEqual(policy['tenant_id'], TENANT_A)
        self.assertEqual(policy['priority'], 'urgent')
        self.assertEqual(policy['first_response_target_seconds'], 3600)
        self.assertEqual(policy['resolution_target_seconds'], 7200)
        self.assertEqual(policy['at_risk_seconds'], 720)
        self.assertEqual(policy['calendar'], DEFAULT_CALENDAR)
        self.assertEqual(policy['created_at'], iso(BASE))
        self.assertEqual(policy['created_by'], 'ops-admin')
        self.assertEqual(policy['updated_at'], iso(BASE))
        self.assertEqual(policy['updated_by'], 'ops-admin')
        self.assertEqual(policy['revision'], 1)
        self.assertEqual(policy['record_source'], 'caller_supplied_synthetic')
        self.assertIs(policy['notification_sent'], False)
        self.assertIs(policy['email_sent'], False)
        self.assertEqual(policy['external_calls'], 0)

        # Unchanged config is idempotent with no revision/metadata churn.
        clock.value = BASE + SECOND
        same = store.set_policy(
            TENANT_A, 'urgent', first_response_target_seconds=3600,
            resolution_target_seconds=7200, at_risk_seconds=720,
            calendar=sla.BusinessCalendar(), actor='other-admin')
        self.assertEqual(same, policy)

        # Changed config bumps revision, preserves created metadata.
        clock.value = BASE + 2 * SECOND
        updated = store.set_policy(
            TENANT_A, 'urgent', first_response_target_seconds=3600,
            resolution_target_seconds=10800, at_risk_seconds=300,
            calendar={'weekly_hours': {
                0: [['09:00', '17:00']],
                1: [['09:00', '17:00']],
                2: [['09:00', '17:00']],
                3: [['09:00', '17:00']],
                4: [['09:00', '17:00']]}},
            actor='ops-two')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['policy_id'], policy['policy_id'])
        self.assertEqual(updated['created_at'], iso(BASE))
        self.assertEqual(updated['created_by'], 'ops-admin')
        self.assertEqual(updated['updated_at'], iso(BASE + 2 * SECOND))
        self.assertEqual(updated['updated_by'], 'ops-two')
        self.assertEqual(updated['resolution_target_seconds'], 10800)
        self.assertEqual(updated['at_risk_seconds'], 300)
        self.assertEqual(updated['calendar']['weekly_hours']['5'], [])
        self.assertEqual(updated['calendar']['holidays'], [])
        self.assertEqual(store.get_policy(TENANT_A, 'urgent'), updated)

        # Explicit ids, tenant isolation and conflicts.
        explicit = store.set_policy(
            TENANT_A, 'high', first_response_target_seconds=600,
            resolution_target_seconds=1200, policy_id=POLICY_A,
            actor='ops')
        self.assertEqual(explicit['policy_id'], POLICY_A)
        with self.assertRaises(sla.SupportSlaConflictError) as caught:
            store.set_policy(
                TENANT_A, 'low', first_response_target_seconds=600,
                resolution_target_seconds=1200, policy_id=POLICY_A,
                actor='ops')
        self.assertEqual(str(caught.exception), 'Policy already exists')
        with self.assertRaises(sla.SupportSlaConflictError) as caught:
            store.set_policy(
                TENANT_A, 'high', first_response_target_seconds=600,
                resolution_target_seconds=1200, policy_id=POLICY_B,
                actor='ops')
        self.assertEqual(str(caught.exception), 'Policy already exists')
        same_id = store.set_policy(
            TENANT_A, 'high', first_response_target_seconds=600,
            resolution_target_seconds=1800, policy_id=POLICY_A, actor='ops')
        self.assertEqual(same_id['policy_id'], POLICY_A)
        self.assertEqual(same_id['revision'], 2)
        tenant_b = store.set_policy(
            TENANT_B, 'high', first_response_target_seconds=600,
            resolution_target_seconds=1200, policy_id=POLICY_A, actor='ops')
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['policy_id'], POLICY_A)
        self.assertIsNone(store.get_policy(TENANT_B, 'low'))
        self.assertIsNone(store.get_policy(TENANT_C, 'high'))
        self.assertEqual(store.list_policies(TENANT_C)['items'], [])
        self.assertEqual(store.list_policies(TENANT_B)['items'], [tenant_b])

        # Priority ordering, pagination and validation.
        store.set_policy(
            TENANT_A, 'low', first_response_target_seconds=60,
            resolution_target_seconds=120, actor='ops')
        store.set_policy(
            TENANT_A, 'normal', first_response_target_seconds=60,
            resolution_target_seconds=120, actor='ops')
        listed = store.list_policies(TENANT_A)
        self.assertEqual(listed['count'], 4)
        self.assertEqual([item['priority'] for item in listed['items']],
                         ['low', 'normal', 'high', 'urgent'])
        expected_pages = [['low'], ['normal'], ['high'], ['urgent'], [], []]
        for offset, expected in enumerate(expected_pages):
            page = store.list_policies(TENANT_A, limit=1, offset=offset)
            self.assertEqual([item['priority'] for item in page['items']],
                             expected)
        self.assertEqual(
            store.list_policies(TENANT_A, limit=500, offset=100000),
            {'items': [], 'count': 0})
        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.list_policies(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.list_policies(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')

        # Admin gate, role/actor validation and redaction.
        with self.assertRaises(sla.SupportSlaAuthorizationError) as caught:
            store.set_policy(
                TENANT_A, 'low', first_response_target_seconds=60,
                resolution_target_seconds=120, actor_role='member')
        self.assertEqual(str(caught.exception), 'Admin role is required')
        self.assertEqual(caught.exception.status, 403)
        for bad_role in ('owner', None, 123, ['admin']):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120, actor_role=bad_role)
            self.assertEqual(str(caught.exception),
                             'actor_role must be one of: admin, member')
        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120, actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.set_policy(
            TENANT_A, 'low', first_response_target_seconds=61,
            resolution_target_seconds=121, actor='token=' + SECRET_MARKER)
        self.assertEqual(redacted['updated_by'], sla.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        email_actor = store.set_policy(
            TENANT_A, 'low', first_response_target_seconds=62,
            resolution_target_seconds=122, actor=EMAIL_FIXTURE)
        self.assertEqual(email_actor['updated_by'], sla.REDACTED)
        url_actor = store.set_policy(
            TENANT_A, 'low', first_response_target_seconds=63,
            resolution_target_seconds=123, actor=URL_FIXTURE)
        self.assertEqual(url_actor['updated_by'], sla.REDACTED)
        self.assertNotIn(EMAIL_FIXTURE, json.dumps(url_actor))
        self.assertNotIn(URL_FIXTURE, json.dumps(url_actor))

        # Input validation and fixed errors.
        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 't' * 201, ['tenant'],
                           'token=' + SECRET_MARKER):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    bad_tenant, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_priority in (None, 123, '', 'critical', 'HIGH', []):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, bad_priority,
                    first_response_target_seconds=60,
                    resolution_target_seconds=120)
            self.assertEqual(str(caught.exception),
                             'priority must be one of: low, normal, high, urgent')
        for bad_target in (None, 0, -1, True, 1.5, '60', 31536001, []):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low',
                    first_response_target_seconds=bad_target,
                    resolution_target_seconds=120)
            self.assertEqual(
                str(caught.exception),
                'first_response_target_seconds must be an integer from 1 to '
                '31536000')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.set_policy(
                TENANT_A, 'low', first_response_target_seconds=121,
                resolution_target_seconds=120)
        self.assertEqual(
            str(caught.exception),
            'resolution_target_seconds must be greater than or equal to '
            'first_response_target_seconds')
        for bad_risk in (-1, True, 61, 1.5, '5', []):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120,
                    at_risk_seconds=bad_risk)
            self.assertEqual(str(caught.exception),
                             'at_risk_seconds must be an integer from 0 to 60')
        for bad_extra in (
                {'email': EMAIL_FIXTURE}, {'send_email': True},
                {'notification_transport': 'synthetic'},
                {'customer': SECRET_MARKER}, {'token': SECRET_MARKER},
                {'price': 10}, {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120, **bad_extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(EMAIL_FIXTURE, str(caught.exception))
        for bad_id in ('', 'sla_', 'sla_123', 'SLA_' + 'a' * 24,
                       'tkt_' + 'a' * 24, 'sla_' + 'G' * 24,
                       'sla_' + 'a' * 25, 123, []):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120, policy_id=bad_id)
            self.assertEqual(str(caught.exception), 'policy_id is invalid')
        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.set_policy(
                    TENANT_A, 'low', first_response_target_seconds=60,
                    resolution_target_seconds=120, at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))


class EvaluationTests(BaseCase):
    def setup_policies(self):
        store = self.make_store()
        store.set_policy(
            TENANT_A, 'normal', first_response_target_seconds=1800,
            resolution_target_seconds=3600, at_risk_seconds=360,
            actor='admin', at=BASE)
        return store

    def test_exactly_once_boundaries_states_completed_terminal_and_clock(self):
        clock = FakeClock(BASE)
        store = self.make_store(now=clock)
        store.set_policy(
            TENANT_A, 'normal', first_response_target_seconds=1800,
            resolution_target_seconds=3600, at_risk_seconds=360,
            actor='admin', at=BASE)
        active = ticket(
            subject_label=SECRET_MARKER, category_label=EMAIL_FIXTURE,
            assignment_label=PHONE_FIXTURE, comment_text=URL_FIXTURE,
            sla_due_at=iso(BASE + 4 * timedelta(hours=1)))

        # Exact boundaries in 24x7 calendar.
        at_1000 = store.evaluate_ticket(
            TENANT_A, active, at=BASE + 1000 * SECOND)
        self.assertEqual(set(at_1000), EVAL_KEYS)
        self.assertEqual(set(at_1000['first_response']), TRACK_KEYS)
        self.assertEqual(set(at_1000['resolution']), TRACK_KEYS)
        self.assertEqual(at_1000['overall_state'], 'on_track')
        self.assertEqual(at_1000['first_response']['state'], 'on_track')
        self.assertEqual(
            at_1000['first_response']['elapsed_business_seconds'], 1000)
        self.assertEqual(
            at_1000['first_response']['remaining_business_seconds'], 800)
        self.assertEqual(
            at_1000['first_response']['due_at'], iso(BASE + 1800 * SECOND))
        self.assertEqual(at_1000['resolution']['due_at'],
                         iso(BASE + 3600 * SECOND))
        self.assertFalse(at_1000['is_breached'])
        self.assertFalse(at_1000['is_at_risk'])
        self.assertTrue(at_1000['is_on_track'])
        self.assertFalse(at_1000['escalation_required'])

        at_risk = store.evaluate_ticket(
            TENANT_A, active, at=BASE + 1440 * SECOND)
        self.assertEqual(at_risk['first_response']['state'], 'at_risk')
        self.assertEqual(
            at_risk['first_response']['remaining_business_seconds'], 360)
        self.assertEqual(at_risk['resolution']['state'], 'on_track')
        self.assertEqual(at_risk['overall_state'], 'at_risk')
        self.assertTrue(at_risk['is_at_risk'])
        self.assertFalse(at_risk['is_breached'])
        self.assertTrue(at_risk['escalation_required'])
        self.assertEqual(at_risk['escalation_tracks'], [{
            'track': 'first_response',
            'state': 'at_risk',
            'due_at': iso(BASE + 1800 * SECOND),
            'completed_at': None,
        }])

        exact = store.evaluate_ticket(
            TENANT_A, active, at=BASE + 1800 * SECOND)
        self.assertEqual(exact['first_response']['state'], 'at_risk')
        self.assertEqual(
            exact['first_response']['remaining_business_seconds'], 0)
        self.assertFalse(exact['first_response']['is_breached'])
        just_after = store.evaluate_ticket(
            TENANT_A, active, at=BASE + 1800 * SECOND + MICRO)
        self.assertEqual(just_after['first_response']['state'], 'breached')
        self.assertEqual(just_after['overall_state'], 'breached')
        self.assertTrue(just_after['is_breached'])
        self.assertFalse(just_after['is_at_risk'])
        self.assertEqual(just_after['resolution']['state'], 'on_track')
        self.assertEqual(
            just_after['escalation_tracks'],
            [{'track': 'first_response', 'state': 'breached',
              'due_at': iso(BASE + 1800 * SECOND),
              'completed_at': None}])

        both_breached = store.evaluate_ticket(
            TENANT_A, active, at=BASE + 3601 * SECOND)
        self.assertEqual(both_breached['first_response']['state'], 'breached')
        self.assertEqual(both_breached['resolution']['state'], 'breached')
        self.assertEqual(
            [item['track'] for item in both_breached['escalation_tracks']],
            ['first_response', 'resolution'])

        # Completed tracks: equality met, strictly past due breached.
        resolved_met = ticket(
            TICKET_2, status='resolved', at_risk_seconds=100,
            first_response_at=BASE + 1000 * SECOND,
            resolved_at=BASE + 3600 * SECOND,
            closed_at=BASE + 3600 * SECOND)
        met_eval = store.evaluate_ticket(
            TENANT_A, resolved_met, at=BASE + 5000 * SECOND)
        self.assertEqual(met_eval['first_response']['state'], 'met')
        self.assertEqual(met_eval['resolution']['state'], 'met')
        self.assertEqual(met_eval['overall_state'], 'met')
        self.assertTrue(met_eval['is_met'])
        self.assertFalse(met_eval['escalation_required'])
        self.assertTrue(met_eval['first_response']['is_completed'])
        self.assertEqual(met_eval['resolution']['completed_at'],
                         iso(BASE + 3600 * SECOND))
        self.assertEqual(
            met_eval['resolution']['elapsed_business_seconds'], 3600)

        resolved_late = ticket(
            TICKET_3, status='resolved',
            first_response_at=BASE + 1801 * SECOND,
            resolved_at=BASE + 3601 * SECOND)
        late_eval = store.evaluate_ticket(
            TENANT_A, resolved_late, at=BASE + 5000 * SECOND)
        self.assertEqual(late_eval['first_response']['state'], 'breached')
        self.assertEqual(late_eval['resolution']['state'], 'breached')
        self.assertEqual(late_eval['overall_state'], 'breached')
        self.assertEqual(
            [item['track'] for item in late_eval['escalation_tracks']],
            ['first_response', 'resolution'])

        # Terminal tickets without timestamps are not_tracked, not invented.
        closed_unknown = ticket(
            'tkt_' + '4' * 24, status='closed')
        unknown_eval = store.evaluate_ticket(
            TENANT_A, closed_unknown, at=BASE + 5000 * SECOND)
        self.assertEqual(unknown_eval['first_response']['state'],
                         'not_tracked')
        self.assertEqual(unknown_eval['resolution']['state'], 'not_tracked')
        self.assertEqual(unknown_eval['overall_state'], 'not_tracked')
        self.assertFalse(unknown_eval['escalation_required'])
        closed_resolved = ticket(
            'tkt_' + '5' * 24, status='closed',
            resolved_at=BASE + 1000 * SECOND,
            closed_at=BASE + 1200 * SECOND)
        closed_eval = store.evaluate_ticket(
            TENANT_A, closed_resolved, at=BASE + 5000 * SECOND)
        self.assertEqual(closed_eval['first_response']['state'],
                         'not_tracked')
        self.assertEqual(closed_eval['resolution']['state'], 'met')
        self.assertEqual(closed_eval['overall_state'], 'met')

        # Alias responded_at and active responded state.
        alias = ticket(TICKET_1, responded_at=BASE + 1000 * SECOND)
        alias_eval = store.evaluate_ticket(
            TENANT_A, alias, at=BASE + 2000 * SECOND)
        self.assertEqual(alias_eval['first_response']['state'], 'met')
        self.assertEqual(alias_eval['resolution']['state'], 'on_track')

        # Injected clock, explicit aware +8 and ISO epoch formats.
        clock.value = BASE + 1000 * SECOND
        self.assertEqual(store.evaluate_ticket(TENANT_A, active),
                         at_1000)
        plus8 = timezone(timedelta(hours=8))
        self.assertEqual(store.evaluate_ticket(
            TENANT_A, active,
            at=(BASE + 1000 * SECOND).astimezone(plus8)), at_1000)
        self.assertEqual(store.evaluate_ticket(
            TENANT_A, active, at=iso(BASE + 1000 * SECOND)), at_1000)
        self.assertEqual(store.evaluate_ticket(
            TENANT_A, active, at='2026-12-22T08:16:40+08:00'), at_1000)
        self.assertEqual(store.evaluate_ticket(
            TENANT_A, active, at=(BASE + 1000 * SECOND).timestamp()),
            at_1000)

        # Clock/at errors and secret-free errors.
        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.evaluate_ticket(TENANT_A, active, at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_clock in (math.nan, math.inf, -math.inf, True, False,
                          'bad', None, [], datetime(2026, 12, 22)):
            bad_store = self.make_store(now=FakeClock(bad_clock))
            bad_store.set_policy(
                TENANT_B, 'normal', first_response_target_seconds=1800,
                resolution_target_seconds=3600, actor='admin', at=BASE)
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                bad_store.evaluate_ticket(
                    TENANT_B, ticket(TICKET_1, tenant_id=TENANT_B))
            self.assertEqual(str(caught.exception),
                             'SLA registry clock is invalid')

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = self.make_store(now=raising_clock)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            raising.evaluate_ticket(TENANT_A, active)
        self.assertEqual(str(caught.exception),
                         'SLA registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        serialized = json.dumps(
            [at_1000, at_risk, just_after, met_eval, late_eval, unknown_eval],
            sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assertNotIn(marker, serialized)

    def test_evaluation_validation_summary_missing_policy_and_isolation(self):
        store = self.setup_policies()
        store.set_policy(
            TENANT_A, 'urgent', first_response_target_seconds=300,
            resolution_target_seconds=600, actor='admin')
        store.set_policy(
            TENANT_B, 'normal', first_response_target_seconds=1800,
            resolution_target_seconds=3600, actor='admin')

        # Summary, sorting and same instant across records.
        active_on_track = ticket(TICKET_3, priority='normal')
        active_breach = ticket(TICKET_1, priority='urgent')
        completed = ticket(
            TICKET_2, priority='normal', status='resolved',
            first_response_at=BASE + 100 * SECOND,
            resolved_at=BASE + 200 * SECOND)
        result = store.evaluate_tickets(
            TENANT_A, [active_on_track, active_breach, completed],
            at=BASE + 301 * SECOND)
        self.assertEqual(set(result), {
            'items', 'count', 'evaluated_at', 'summary', 'record_source',
            'notification_sent', 'email_sent', 'external_calls'})
        self.assertEqual(result['count'], 3)
        self.assertEqual(result['evaluated_at'], iso(BASE + 301 * SECOND))
        self.assertEqual([item['ticket_id'] for item in result['items']],
                         [TICKET_1, TICKET_2, TICKET_3])
        self.assertEqual(result['summary'], {
            'total': 3,
            'by_state': {'on_track': 1, 'at_risk': 0, 'breached': 1,
                         'met': 1, 'not_tracked': 0},
            'breached': 1,
            'at_risk': 0,
            'escalation_required': 1,
        })
        self.assertIs(result['notification_sent'], False)
        self.assertIs(result['email_sent'], False)
        self.assertEqual(result['external_calls'], 0)
        self.assertEqual(
            store.evaluate_tickets(TENANT_A, [], at=BASE)['summary'], {
                'total': 0,
                'by_state': {'on_track': 0, 'at_risk': 0, 'breached': 0,
                             'met': 0, 'not_tracked': 0},
                'breached': 0, 'at_risk': 0, 'escalation_required': 0})

        # Tenant isolation: foreign/unknown priority policy not visible.
        foreign = ticket(TICKET_1, tenant_id=TENANT_B)
        self.assertEqual(
            store.evaluate_ticket(TENANT_B, foreign)['tenant_id'], TENANT_B)
        with self.assertRaises(sla.SupportSlaNotFoundError) as caught:
            store.evaluate_ticket(
                TENANT_A, ticket(TICKET_2, tenant_id=TENANT_A,
                                 priority='low'))
        self.assertEqual(str(caught.exception), 'SLA policy not found')
        self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(sla.SupportSlaNotFoundError):
            store.evaluate_ticket(
                TENANT_B, ticket(TICKET_2, tenant_id=TENANT_B,
                                 priority='urgent'))
        with self.assertRaises(sla.SupportSlaNotFoundError):
            store.evaluate_tickets(
                TENANT_C, [ticket(TICKET_2, tenant_id=TENANT_C)])
        with self.assertRaises(
                sla.SupportSlaValidationError) as caught:
            store.evaluate_ticket(
                TENANT_A, ticket(TICKET_2, tenant_id=TENANT_B))
        self.assertEqual(str(caught.exception),
                         'Ticket tenant does not match tenant_id')

        # Input validation and fixed non-echoing errors.
        for bad_ticket in (None, [], 'ticket', 42):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.evaluate_ticket(TENANT_A, bad_ticket)
            self.assertEqual(str(caught.exception),
                             'ticket must be a mapping')
        for field, bad_value, message in (
                ('ticket_id', None, 'ticket_id is invalid'),
                ('ticket_id', 'bad id', 'ticket_id is invalid'),
                ('ticket_id', 'token=' + SECRET_MARKER,
                 'ticket_id is invalid'),
                ('priority', 'critical',
                 'priority must be one of: low, normal, high, urgent'),
                ('status', 'pending',
                 'status must be one of: open, triaged, in_progress, '
                 'waiting, resolved, closed'),
                ('created_at', 'bad',
                 'created_at must be a timezone-aware timestamp'),
                ('created_at', datetime(2026, 12, 22),
                 'created_at must be a timezone-aware timestamp'),
        ):
            bad = ticket()
            bad[field] = bad_value
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.evaluate_ticket(TENANT_A, bad)
            self.assertEqual(str(caught.exception), message)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        missing_created = ticket()
        missing_created.pop('created_at')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_ticket(TENANT_A, missing_created)
        self.assertEqual(str(caught.exception),
                         'created_at must be a timezone-aware timestamp')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_ticket(
                TENANT_A, ticket(created_at=BASE + SECOND), at=BASE)
        self.assertEqual(str(caught.exception),
                         'created_at must not be after the evaluation time')
        for field, value, message in (
                ('first_response_at', BASE - SECOND,
                 'first_response_at must not be before created_at'),
                ('first_response_at', BASE + 100 * SECOND,
                 'first_response_at must not be after the evaluation time'),
                ('resolved_at', BASE - SECOND,
                 'resolved_at must not be before created_at'),
                ('resolved_at', BASE + 100 * SECOND,
                 'resolved_at must not be after the evaluation time'),
                ('closed_at', BASE - SECOND,
                 'closed_at must not be before created_at'),
                ('closed_at', BASE + 100 * SECOND,
                 'closed_at must not be after the evaluation time'),
        ):
            bad = ticket(**{field: value})
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.evaluate_ticket(
                    TENANT_A, bad, at=BASE + 50 * SECOND)
            self.assertEqual(str(caught.exception), message)
        conflicted = ticket(
            first_response_at=BASE + 10 * SECOND,
            responded_at=BASE + 20 * SECOND)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_ticket(TENANT_A, conflicted, at=BASE + 100 * SECOND)
        self.assertEqual(str(caught.exception),
                         'First response timestamps conflict')
        closed_before = ticket(
            resolved_at=BASE + 20 * SECOND,
            closed_at=BASE + 10 * SECOND)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_ticket(TENANT_A, closed_before, at=BASE + 100 * SECOND)
        self.assertEqual(str(caught.exception),
                         'closed_at must not be before resolved_at')
        for label, bad_value in (
                ('first_response_at', 'bad'),
                ('responded_at', SECRET_MARKER),
                ('resolved_at', 'bad'),
                ('closed_at', 'bad')):
            bad = ticket(**{label: bad_value})
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.evaluate_ticket(TENANT_A, bad, at=BASE + 100 * SECOND)
            if label == 'responded_at':
                self.assertEqual(str(caught.exception),
                                 'first_response_at must be a '
                                 'timezone-aware timestamp')
            else:
                self.assertEqual(str(caught.exception),
                                 label + ' must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_tickets(TENANT_A, 'not-a-list')
        self.assertEqual(str(caught.exception),
                         'tickets must be a list or tuple')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_tickets(
                TENANT_A, [ticket(TICKET_1), ticket(TICKET_1)])
        self.assertEqual(str(caught.exception),
                         'Duplicate ticket_id in tickets')
        too_many = [ticket('tkt_' + f'{i:024x}') for i in range(501)]
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.evaluate_tickets(TENANT_A, too_many)
        self.assertEqual(str(caught.exception),
                         'tickets must contain at most 500 records')
        for bad_tenant in (None, '', 'bad tenant', 123, []):
            with self.assertRaises(sla.SupportSlaValidationError):
                store.evaluate_ticket(bad_tenant, ticket())

    def test_business_hours_holidays_offsets_and_calendar_horizon(self):
        # 2026-12-18 is Friday; 2026-12-21 is holiday Monday.
        friday = datetime(2026, 12, 18, 16, 30, 0, tzinfo=timezone.utc)
        store = self.make_store()
        policy = store.set_policy(
            TENANT_A, 'normal', first_response_target_seconds=3600,
            resolution_target_seconds=14400, at_risk_seconds=720,
            calendar=WEEKDAY_CALENDAR, actor='admin')
        self.assertEqual(policy['calendar'], WEEKDAY_CALENDAR)
        self.assertEqual(policy['at_risk_seconds'], 720)
        ticket_friday = ticket(created_at=friday, status='open')

        tuesday_0930 = datetime(
            2026, 12, 22, 9, 30, 0, tzinfo=timezone.utc)
        eval_due = store.evaluate_ticket(
            TENANT_A, ticket_friday, at=tuesday_0930)
        self.assertEqual(eval_due['first_response']['due_at'],
                         iso(tuesday_0930))
        self.assertEqual(
            eval_due['first_response']['elapsed_business_seconds'], 3600)
        self.assertEqual(eval_due['first_response']['state'], 'at_risk')
        self.assertEqual(eval_due['first_response']['remaining_business_seconds'], 0)
        self.assertEqual(
            eval_due['resolution']['due_at'],
            iso(datetime(2026, 12, 22, 13, 30, 0, tzinfo=timezone.utc)))

        before_due = store.evaluate_ticket(
            TENANT_A, ticket_friday,
            at=datetime(2026, 12, 22, 9, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(before_due['first_response']['state'], 'on_track')
        self.assertEqual(
            before_due['first_response']['elapsed_business_seconds'], 1800)
        self.assertEqual(
            before_due['first_response']['remaining_business_seconds'], 1800)
        self.assertEqual(
            before_due['resolution']['elapsed_business_seconds'], 1800)

        breached = store.evaluate_ticket(
            TENANT_A, ticket_friday,
            at=tuesday_0930 + MICRO)
        self.assertEqual(breached['first_response']['state'], 'breached')
        self.assertEqual(breached['resolution']['state'], 'on_track')
        self.assertEqual(breached['overall_state'], 'breached')

        lunch_skip = store.evaluate_ticket(
            TENANT_A, ticket_friday,
            at=datetime(2026, 12, 22, 12, 30, 0, tzinfo=timezone.utc))
        # 30m Friday + 3h Tuesday morning = 3.5h elapsed; lunch closed.
        self.assertEqual(
            lunch_skip['resolution']['elapsed_business_seconds'], 12600)
        self.assertEqual(
            lunch_skip['resolution']['remaining_business_seconds'], 1800)
        self.assertEqual(lunch_skip['resolution']['state'], 'on_track')

        # Fixed +8 offset calendar: local Mon 09:00 is 01:00 UTC.
        offset_cal = sla.BusinessCalendar(
            {0: [['09:00', '17:00']]}, utc_offset_minutes=480,
            holidays=['2026-12-21'])
        offset_store = self.make_store()
        offset_store.set_policy(
            TENANT_A, 'high', first_response_target_seconds=3600,
            resolution_target_seconds=7200, at_risk_seconds=0,
            calendar=offset_cal, actor='admin')
        monday = datetime(2026, 12, 21, 1, 0, 0, tzinfo=timezone.utc)
        due = offset_store.evaluate_ticket(
            TENANT_A, ticket(priority='high', created_at=monday),
            at=monday)['first_response']
        # Holiday local Monday skipped -> next local Monday 10:00 = 02:00 UTC.
        self.assertEqual(due['due_at'],
                         iso(datetime(2026, 12, 28, 2, 0, 0,
                                      tzinfo=timezone.utc)))
        self.assertEqual(due['state'], 'on_track')
        exact_zero_risk = offset_store.evaluate_ticket(
            TENANT_A, ticket(priority='high', created_at=monday),
            at=datetime(2026, 12, 28, 2, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(exact_zero_risk['first_response']['state'],
                         'at_risk')
        self.assertEqual(exact_zero_risk['first_response']['remaining_business_seconds'], 0)

        # Completed across weekend respects business calendar.
        resolved_due = ticket(
            TICKET_2, status='resolved', created_at=friday,
            first_response_at=datetime(2026, 12, 22, 9, 30,
                                       tzinfo=timezone.utc),
            resolved_at=datetime(2026, 12, 22, 13, 30,
                                 tzinfo=timezone.utc))
        completed_eval = store.evaluate_ticket(
            TENANT_A, resolved_due,
            at=datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc))
        self.assertEqual(completed_eval['first_response']['state'], 'met')
        self.assertEqual(completed_eval['resolution']['state'], 'met')
        self.assertEqual(completed_eval['overall_state'], 'met')

        # Unreachable target and over-horizon range fail fixed, no echo.
        sparse = self.make_store()
        sparse.set_policy(
            TENANT_A, 'low', first_response_target_seconds=31536000,
            resolution_target_seconds=31536000,
            calendar={'weekly_hours': {0: [['09:00', '09:01']]}},
            actor='admin')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            sparse.evaluate_ticket(
                TENANT_A, ticket(priority='low'), at=BASE + SECOND)
        self.assertEqual(
            str(caught.exception),
            'Business calendar cannot satisfy target within supported horizon')
        old_store = self.make_store()
        old_store.set_policy(
            TENANT_A, 'low', first_response_target_seconds=60,
            resolution_target_seconds=120, actor='admin')
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            old_store.evaluate_ticket(
                TENANT_A,
                ticket(priority='low',
                       created_at=datetime(2000, 1, 1, tzinfo=timezone.utc)),
                at=BASE)
        self.assertEqual(str(caught.exception),
                         'Timestamp range exceeds supported calendar horizon')


class EscalationTests(BaseCase):
    def policy_setup(self, store, tenant=TENANT_A):
        return store.set_policy(
            tenant, 'normal', first_response_target_seconds=100,
            resolution_target_seconds=200, at_risk_seconds=20,
            actor='admin', at=BASE)

    def test_record_escalations_append_only_filters_isolation_and_actor(self):
        store = self.make_store()
        self.policy_setup(store)
        self.policy_setup(store, TENANT_B)
        store.set_policy(
            TENANT_A, 'urgent', first_response_target_seconds=50,
            resolution_target_seconds=100, at_risk_seconds=10,
            actor='admin')

        active = ticket(TICKET_1, priority='normal')
        on_track = store.record_escalations(
            TENANT_A, [active], at=BASE + 50 * SECOND, actor='ops')
        self.assertEqual(on_track['recorded_count'], 0)
        self.assertEqual(on_track['events'], [])
        self.assertEqual(store.list_escalations(TENANT_A), [])

        due_risk = store.record_escalations(
            TENANT_A, [active], at=BASE + 100 * SECOND, actor='ops')
        self.assertEqual(due_risk['recorded_count'], 1)
        self.assertEqual(len(due_risk['events']), 1)
        event = due_risk['events'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['policy_id'], 'sla_' + '0' * 24)
        self.assertEqual(event['ticket_id'], TICKET_1)
        self.assertEqual(event['priority'], 'normal')
        self.assertEqual(event['track'], 'first_response')
        self.assertEqual(event['state'], 'at_risk')
        self.assertEqual(event['evaluated_at'], iso(BASE + 100 * SECOND))
        self.assertEqual(event['due_at'], iso(BASE + 100 * SECOND))
        self.assertIsNone(event['completed_at'])
        self.assertEqual(event['policy_revision'], 1)
        self.assertEqual(event['actor'], 'ops')
        self.assertEqual(event['detail'], {
            'policy_revision': 1,
            'target_seconds': 100,
            'at_risk_seconds': 20,
            'state': 'at_risk',
            'notification_sent': False,
        })
        self.assertEqual(event['record_source'], 'caller_supplied_synthetic')
        self.assertIs(event['notification_sent'], False)
        self.assertIs(event['email_sent'], False)
        self.assertEqual(event['external_calls'], 0)
        self.assertIs(due_risk['notification_sent'], False)
        self.assertIs(due_risk['email_sent'], False)
        self.assertEqual(due_risk['external_calls'], 0)

        # Both tracks breached at once; actor secret redacted; completed breach.
        two_tracks = ticket(TICKET_2, priority='normal')
        resolved_late = ticket(
            TICKET_3, priority='urgent', status='resolved',
            first_response_at=BASE + 10 * SECOND,
            resolved_at=BASE + 101 * SECOND)
        recorded = store.record_escalations(
            TENANT_A, [two_tracks, resolved_late],
            at=BASE + 201 * SECOND, actor='token=' + SECRET_MARKER)
        self.assertEqual(recorded['recorded_count'], 3)
        self.assertEqual(
            [(row['ticket_id'], row['track'], row['state'])
             for row in recorded['events']],
            [(TICKET_2, 'first_response', 'breached'),
             (TICKET_2, 'resolution', 'breached'),
             (TICKET_3, 'resolution', 'breached')])
        self.assertTrue(all(row['actor'] == sla.REDACTED
                            for row in recorded['events']))
        self.assertEqual(recorded['events'][2]['completed_at'],
                         iso(BASE + 101 * SECOND))

        # Tenant B isolated; ticket tenant mismatch refuses.
        tenant_b_event = store.record_escalations(
            TENANT_B,
            [ticket('tkt_' + 'b' * 24, tenant_id=TENANT_B)],
            at=BASE + 201 * SECOND, actor='b-admin')
        self.assertEqual(tenant_b_event['recorded_count'], 2)
        self.assertEqual(
            tenant_b_event['events'][0]['tenant_id'], TENANT_B)
        with self.assertRaises(sla.SupportSlaValidationError) as caught:
            store.record_escalations(
                TENANT_A,
                [ticket(TICKET_1, tenant_id=TENANT_B)],
                at=BASE + 201 * SECOND)
        self.assertEqual(str(caught.exception),
                         'Ticket tenant does not match tenant_id')
        self.assertEqual(len(store.list_escalations(TENANT_A)), 4)
        self.assertEqual(len(store.list_escalations(TENANT_B)), 2)
        self.assertEqual(store.list_escalations(TENANT_C), [])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_A
            for item in store.list_escalations(TENANT_A)))

        # Filters and pagination aliases.
        all_events = store.list_escalations(TENANT_A, limit=500)
        self.assertEqual([row['event_id'] for row in all_events],
                         [1, 2, 3, 4])
        self.assertEqual(store.list_events(TENANT_A, limit=500), all_events)
        self.assertEqual(store.list_history(TENANT_A, limit=500), all_events)
        self.assertEqual(store.list_audit(TENANT_A, limit=500), all_events)
        self.assertEqual(store.escalation_history(TENANT_A, limit=500),
                         all_events)
        self.assertEqual(
            [row['event_id'] for row in store.list_escalations(
                TENANT_A, ticket_id=TICKET_2, limit=500)], [2, 3])
        self.assertEqual(
            [row['event_id'] for row in store.list_escalations(
                TENANT_A, track='resolution', limit=500)], [3, 4])
        self.assertEqual(
            [row['event_id'] for row in store.list_escalations(
                TENANT_A, state='at_risk', limit=500)], [1])
        self.assertEqual(
            [row['event_id'] for row in store.list_escalations(
                TENANT_A, priority='urgent', limit=500)], [4])
        self.assertEqual(
            [row['event_id'] for row in store.list_escalations(
                TENANT_A, priority='normal', state='breached',
                track='first_response', limit=500)], [2])
        for offset in range(len(all_events) + 2):
            page = store.list_escalations(TENANT_A, limit=1, offset=offset)
            self.assertEqual(page, all_events[offset:offset + 1])
        self.assertEqual(store.list_escalations(
            TENANT_A, limit=500, offset=100000), [])
        for kwargs, message in (
                ({'track': 'bad'},
                 'track must be one of: first_response, resolution'),
                ({'state': 'on_track'},
                 'state must be one of: at_risk, breached'),
                ({'priority': 'critical'},
                 'priority must be one of: low, normal, high, urgent'),
                ({'ticket_id': 'bad id'}, 'ticket_id is invalid'),
                ({'limit': 501},
                 'limit must be an integer from 1 to 500'),
                ({'offset': -1},
                 'offset must be an integer from 0 to 100000'),
        ):
            with self.assertRaises(
                    sla.SupportSlaValidationError) as caught:
                store.list_escalations(TENANT_A, **kwargs)
            self.assertEqual(str(caught.exception), message)

        # Events/history never carry ticket labels or secrets.
        serialized = json.dumps(
            all_events + tenant_b_event['events'], sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assertNotIn(marker, serialized)

        # Append-only triggers.
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_support_sla_escalations SET actor=? '
                'WHERE event_id=1', ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_support_sla_escalations WHERE event_id=1')
        store._db.rollback()
        self.assertEqual(store.list_escalations(TENANT_A, limit=500),
                         all_events)

    def test_event_cap_atomic_rollback(self):
        store = self.make_store(max_events_per_tenant=2)
        self.policy_setup(store)
        one = ticket(TICKET_1)
        first = store.record_escalations(
            TENANT_A, [one], at=BASE + 201 * SECOND, actor='ops')
        self.assertEqual(first['recorded_count'], 2)
        self.assertEqual(len(store.list_escalations(TENANT_A)), 2)
        with self.assertRaises(sla.SupportSlaLimitError) as caught:
            store.record_escalations(
                TENANT_A, [ticket(TICKET_2)], at=BASE + 202 * SECOND)
        self.assertEqual(str(caught.exception),
                         'SLA escalation limit reached for this tenant')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(len(store.list_escalations(TENANT_A)), 2)

        # Atomic rollback: existing 1 + planned 2 breaches > cap 2.
        atomic = self.make_store(max_events_per_tenant=2)
        self.policy_setup(atomic)
        atomic.record_escalations(
            TENANT_A, [ticket(TICKET_1)],
            at=BASE + 100 * SECOND, actor='ops')
        self.assertEqual(len(atomic.list_escalations(TENANT_A)), 1)
        with self.assertRaises(sla.SupportSlaLimitError) as caught:
            atomic.record_escalations(
                TENANT_A, [ticket(TICKET_2)],
                at=BASE + 201 * SECOND, actor='ops')
        self.assertEqual(str(caught.exception),
                         'SLA escalation limit reached for this tenant')
        events = atomic.list_escalations(TENANT_A, limit=500)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['ticket_id'], TICKET_1)
        # Tenant B has its own event cap and is unaffected.
        self.policy_setup(atomic, TENANT_B)
        b_result = atomic.record_escalations(
            TENANT_B, [ticket(TICKET_2, tenant_id=TENANT_B)],
            at=BASE + 201 * SECOND, actor='b-ops')
        self.assertEqual(b_result['recorded_count'], 2)
        self.assertEqual(len(atomic.list_escalations(TENANT_A)), 1)
        self.assertEqual(len(atomic.list_escalations(TENANT_B)), 2)

    def test_persistence_perms_schema_raw_bytes_triggers_reopen(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-sla' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = sla.PilotSupportSlaStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            policy = store.set_policy(
                TENANT_A, 'normal', first_response_target_seconds=100,
                resolution_target_seconds=200, at_risk_seconds=20,
                calendar=WEEKDAY_CALENDAR, actor='ops-admin')
            self.assertEqual(policy['revision'], 1)
            clock.value = BASE + SECOND
            updated = store.set_policy(
                TENANT_A, 'normal', first_response_target_seconds=101,
                resolution_target_seconds=201, at_risk_seconds=21,
                calendar=WEEKDAY_CALENDAR, actor='token=' + SECRET_MARKER)
            self.assertEqual(updated['revision'], 2)
            self.assertEqual(updated['updated_by'], sla.REDACTED)
            recorded = store.record_escalations(
                TENANT_A,
                [ticket(TICKET_1, subject_label=EMAIL_FIXTURE,
                        category_label=SECRET_MARKER,
                        assignment_label=PHONE_FIXTURE,
                        comment_text=URL_FIXTURE)],
                at=BASE + 36000 * SECOND, actor='ops-admin')
            self.assertEqual(recorded['recorded_count'], 2)
            event_ids = [row['event_id'] for row in recorded['events']]
            history = store.list_escalations(TENANT_A, limit=500)
            self.assertEqual(len(history), 2)

            # Schema bounded: no sensitive/notification-delivery columns.
            columns = set()
            for table in (sla.POLICIES_TABLE, sla.ESCALATIONS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            expected = {
                'tenant_id', 'priority', 'policy_id',
                'first_response_target_seconds', 'resolution_target_seconds',
                'at_risk_seconds', 'calendar_json', 'created_at',
                'created_by', 'updated_at', 'updated_by', 'revision',
                'event_id', 'ticket_id', 'track', 'state', 'evaluated_at',
                'due_at', 'completed_at', 'policy_revision', 'actor',
                'detail',
            }
            self.assertEqual(columns, expected)
            self.assertEqual(len(columns), 22)
            for forbidden in (
                    'email', 'phone', 'password', 'token', 'secret',
                    'subject', 'category', 'assignment', 'comment', 'customer',
                    'contact', 'price', 'cost', 'currency', 'notes',
                    'notification', 'mail'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            raw_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), raw_bytes)

            # Triggers: policy retained/immutable; events append-only.
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'DELETE FROM pilot_support_sla_policies '
                    'WHERE tenant_id=? AND priority=?', (TENANT_A, 'normal'))
            store._db.rollback()
            for column, value in (
                    ('tenant_id', TENANT_B),
                    ('priority', 'high'),
                    ('policy_id', POLICY_B),
                    ('created_at', iso(BASE + 1000 * SECOND)),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    store._db.execute(
                        'UPDATE pilot_support_sla_policies SET '
                        f'{column}=?, revision=revision+1 '
                        'WHERE tenant_id=? AND priority=?',
                        (value, TENANT_A, 'normal'))
                store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'UPDATE pilot_support_sla_policies SET revision=1 '
                    'WHERE tenant_id=? AND priority=?', (TENANT_A, 'normal'))
            store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'UPDATE pilot_support_sla_escalations SET detail=? '
                    'WHERE event_id=?', ('{}', event_ids[0]))
            store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'DELETE FROM pilot_support_sla_escalations '
                    'WHERE event_id=?', (event_ids[0],))
            store._db.rollback()
            self.assertEqual(store.get_policy(TENANT_A, 'normal'), updated)
            self.assertEqual(store.list_escalations(TENANT_A, limit=500),
                             history)

            # Close/reopen persistence and private perms; raw bytes clean.
            store.close()
            store.close()
            clock.value = BASE + 5000 * SECOND
            reopened = sla.PilotSupportSlaStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_policy(TENANT_A, 'normal'),
                             updated)
            self.assertEqual(reopened.list_escalations(TENANT_A, limit=500),
                             history)
            reopened.close()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            final_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), final_bytes)


class HygieneTests(BaseCase):
    def test_import_ast_no_network_notification_and_honesty_hygiene(self):
        source = Path(sla.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'collections', 'datetime', 'json', 'math',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes', 'pilot_support_tickets',
            'pilot_sla_policy',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec(',
                'send_email', 'send_notification', 'smtp'):
            self.assertNotIn(forbidden_call, source)
        self.assertIn('NOT YET READY FOR PILOTS', sla.__doc__)
        self.assertIn('notification_sent=False', sla.__doc__)
        self.assertIn('email_sent=False', sla.__doc__)
        self.assertIn("'notification_sent': False", source)
        self.assertIn("'email_sent': False", source)
        self.assertIn("'external_calls': 0", source)
        self.assertIn('pilot_support_tickets', sla.__doc__)
        self.assertIn('pilot_sla_policy', sla.__doc__)

        # Coupling-free ticket-shaped A446-like record works untouched.
        a446_like = {
            'ticket_id': 'tkt_' + 'f' * 24,
            'tenant_id': TENANT_A,
            'subject_label': 'Synthetic Printer Issue',
            'category_label': 'Synthetic Hardware',
            'priority': 'normal',
            'status': 'open',
            'is_open': True,
            'is_triaged': False,
            'is_in_progress': False,
            'is_waiting': False,
            'is_resolved': False,
            'is_closed': False,
            'assignment_label': 'Synthetic Agent',
            'is_assigned': True,
            'sla_due_at': iso(BASE + 3600 * SECOND),
            'evaluated_at': iso(BASE),
            'is_sla_due': False,
            'is_sla_overdue': False,
            'sla_state': 'on_track',
            'created_at': BASE,
            'created_by': 'synthetic-operator',
            'updated_at': BASE,
            'updated_by': 'synthetic-operator',
            'status_changed_at': BASE,
            'resolved_at': None,
            'closed_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'email_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        }
        store = self.make_store()
        self.set_normal(store)
        result = store.evaluate_ticket(TENANT_A, a446_like, at=BASE + SECOND)
        self.assertEqual(result['ticket_id'], 'tkt_' + 'f' * 24)
        self.assertEqual(result['overall_state'], 'on_track')
        self.assertIs(result['notification_sent'], False)
        self.assertIs(result['email_sent'], False)
        self.assertEqual(result['external_calls'], 0)
        self.assertNotIn('subject_label', json.dumps(result, sort_keys=True))
        self.assertNotIn('Synthetic Agent', json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    unittest.main()

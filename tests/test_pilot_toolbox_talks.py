"""A398 deterministic synthetic tests for tenant toolbox talk registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real people,
attendance, personal data, customer/contact details, prices, secrets, network,
email, provider, deployment or external calls. Proves caller-supplied labels,
bounded validation, scheduled/held/cancelled lifecycle, attendee count,
follow-up action labels, append-only audit, strict tenant isolation, private
storage/trigger protections, no-delete retention and fixed secret-free errors.
"""
import ast
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
import http.client
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import smtplib
import socket
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_toolbox_talks as tt

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TENANT_A = 'ten_a398_alpha'
TENANT_B = 'ten_a398_beta'
ACTOR = 'synthetic-coordinator'
ACTOR_B = 'synthetic-supervisor'
SECRET_MARKER = 'SYNTHETIC-A398-SECRET-MARKER-4c1e'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

TALK_KEYS = {
    'talk_id', 'tenant_id', 'site_label', 'topic_label',
    'presenter_role_label', 'scheduled_for', 'attendee_count',
    'follow_up_actions', 'follow_up_action_count', 'status', 'is_scheduled',
    'is_held', 'is_cancelled', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_by', 'status_changed_at', 'held_by',
    'held_at', 'cancelled_by', 'cancelled_at', 'revision', 'record_source',
    'labels_only', 'personal_data_stored', 'attendance_verified',
    'legal_safety_compliance_claimed', 'label_only_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'talk_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return tt.TALK_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotToolboxTalkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'toolbox-talks.sqlite3'
        self.clock = [T0]
        self.store = tt.PilotToolboxTalkRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'site_label': 'Site-North',
            'topic_label': 'Pre-start hazard check',
            'presenter_role_label': 'Toolbox facilitator',
            'scheduled_for': T0,
            'attendee_count': 8,
            'follow_up_actions': None,
            'actor': ACTOR,
            'at': None,
            'talk_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def schedule(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        kwargs = self.valid_kwargs(**overrides)
        return_target = target.schedule_talk(tenant, **kwargs)
        return return_target

    def expected_talk(self, **overrides):
        values = {
            'talk_id': generated_id(1),
            'tenant_id': TENANT_A,
            'site_label': 'Site-North',
            'topic_label': 'Pre-start hazard check',
            'presenter_role_label': 'Toolbox facilitator',
            'scheduled_for': iso(T0),
            'attendee_count': 8,
            'follow_up_actions': [],
            'follow_up_action_count': 0,
            'status': 'scheduled',
            'is_scheduled': True,
            'is_held': False,
            'is_cancelled': False,
            'created_by': ACTOR,
            'created_at': iso(T0),
            'updated_by': ACTOR,
            'updated_at': iso(T0),
            'status_changed_by': ACTOR,
            'status_changed_at': iso(T0),
            'held_by': None,
            'held_at': None,
            'cancelled_by': None,
            'cancelled_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'personal_data_stored': False,
            'attendance_verified': False,
            'legal_safety_compliance_claimed': False,
            'label_only_notice': tt.LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_schedule_exact_fields_validation_redaction_followups_and_errors(self):
        created = self.schedule(
            site_label='  Site-North  ',
            topic_label='  Pre-start hazard check  ',
            presenter_role_label='  Toolbox facilitator  ',
            scheduled_for='2026-12-22T08:00:00Z',
            attendee_count=8,
            follow_up_actions=[
                '  Update sign-in board  ',
                'Review barrier checklist',
            ],
            actor='  synthetic-coordinator  ',
        )
        self.assertEqual(set(created), TALK_KEYS)
        expected = self.expected_talk(
            follow_up_actions=['Update sign-in board',
                               'Review barrier checklist'],
            follow_up_action_count=2,
        )
        self.assertEqual(created, expected)
        self.assertEqual(self.store.get_talk(TENANT_A, created['talk_id']),
                         expected)
        self.assertEqual(self.store.list_talks(TENANT_A),
                         {'items': [expected], 'count': 1})
        self.assertEqual(self.store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A,
            'total': 1,
            'scheduled': 1,
            'held': 0,
            'cancelled': 0,
        })
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'talk_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'site_label': 'Site-North',
                'topic_label': 'Pre-start hazard check',
                'presenter_role_label': 'Toolbox facilitator',
                'scheduled_for': iso(T0),
                'attendee_count': 8,
                'follow_up_actions': [
                    'Update sign-in board', 'Review barrier checklist'],
                'status': 'scheduled',
                'revision': 1,
                'record_source': 'caller_supplied_synthetic',
                'labels_only': True,
                'personal_data_stored': False,
                'attendance_verified': False,
                'legal_safety_compliance_claimed': False,
                'external_calls': 0,
            },
        })
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)

        # Secret/PII-like actor and zero attendee count are accepted redacted.
        redacted = self.schedule(
            topic_label='Sensitive actor topic',
            scheduled_for=datetime(2026, 12, 22, 9, 0, tzinfo=UTC),
            attendee_count=0,
            actor=SECRET_TEXT,
        )
        self.assertEqual(redacted['created_by'], tt.REDACTED)
        self.assertEqual(redacted['updated_by'], tt.REDACTED)
        self.assertEqual(redacted['status_changed_by'], tt.REDACTED)
        self.assertEqual(redacted['talk_id'], generated_id(2))
        self.assertEqual(redacted['follow_up_actions'], [])
        self.assertEqual(redacted['scheduled_for'],
                         iso(datetime(2026, 12, 22, 9, 0, tzinfo=UTC)))
        self.assertEqual(self.store.list_events(TENANT_A)[-1]['actor'],
                         tt.REDACTED)
        pii_actor = self.schedule(
            topic_label='PII actor topic', scheduled_for=T0,
            attendee_count=1, actor=EMAIL_FIXTURE,
        )
        self.assertEqual(pii_actor['created_by'], tt.REDACTED)

        # Explicit deterministic talk id and same-tenant duplicate conflict.
        explicit_id = 'tbt_' + 'a' * 24
        explicit = self.schedule(
            topic_label='Explicit topic', scheduled_for=T0,
            attendee_count=4, talk_id=explicit_id,
        )
        self.assertEqual(explicit['talk_id'], explicit_id)
        before_records = self.store.list_talks(TENANT_A)
        before_events = self.store.list_events(TENANT_A)
        with self.assertRaises(tt.ToolboxTalkConflictError) as caught:
            self.schedule(topic_label='Duplicate explicit', scheduled_for=T0,
                          attendee_count=1, talk_id=explicit_id)
        self.assertEqual(str(caught.exception), 'Toolbox talk already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'toolbox_talk_conflict')
        self.assertEqual(self.store.list_talks(TENANT_A), before_records)
        self.assertEqual(self.store.list_events(TENANT_A), before_events)

        base_events = self.store.list_events(TENANT_A)
        base_count = len(self.store.list_talks(TENANT_A)['items'])
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                    self.store.schedule_talk(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'site_label': ''}, {'site_label': '   '},
            {'site_label': None}, {'site_label': 123},
            {'site_label': 'bad\nlabel'}, {'site_label': 's' * 161},
            {'site_label': SECRET_TEXT}, {'site_label': EMAIL_FIXTURE},
            {'site_label': PHONE_FIXTURE}, {'site_label': URL_FIXTURE},
            {'topic_label': ''}, {'topic_label': 'bad\tlabel'},
            {'topic_label': 't' * 161}, {'topic_label': SECRET_TEXT},
            {'topic_label': EMAIL_FIXTURE},
            {'presenter_role_label': ''}, {'presenter_role_label': 1},
            {'presenter_role_label': 'r' * 161},
            {'presenter_role_label': SECRET_TEXT},
            {'presenter_role_label': PHONE_FIXTURE},
            {'presenter_role_label': EMAIL_FIXTURE},
            {'scheduled_for': None}, {'scheduled_for': True},
            {'scheduled_for': '2026-12-22'},
            {'scheduled_for': '2026-12-22T08:00:00'},
            {'scheduled_for': datetime(2026, 12, 22, 8, 0)},
            {'scheduled_for': date(2026, 12, 22)},
            {'scheduled_for': float('nan')},
            {'scheduled_for': float('inf')},
            {'scheduled_for': 'bad\ntime'}, {'scheduled_for': SECRET_TEXT},
            {'attendee_count': -1}, {'attendee_count': 100001},
            {'attendee_count': True}, {'attendee_count': 1.5},
            {'attendee_count': '8'}, {'attendee_count': None},
            {'attendee_count': SECRET_TEXT},
            {'follow_up_actions': 'not-a-list'},
            {'follow_up_actions': ['']},
            {'follow_up_actions': ['ok', SECRET_TEXT]},
            {'follow_up_actions': [EMAIL_FIXTURE]},
            {'follow_up_actions': ['a'] * 21},
            {'follow_up_actions': [123]}, {'follow_up_actions': 123},
            {'actor': ''}, {'actor': '   '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': SECRET_TEXT}, {'at': date(2026, 12, 22)},
            {'talk_id': 'bad'}, {'talk_id': 'tbt_' + 'A' * 24},
            {'talk_id': 'tbt_short'}, {'talk_id': 123},
            {'talk_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                    self.schedule(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE),
            ('price', 10),
            ('presenter_name', 'Synthetic Name'),
            ('attendee_names', ['Synthetic Person']),
            ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                    self.store.schedule_talk(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(len(self.store.list_talks(TENANT_A)['items']),
                         base_count)
        self.assertEqual(self.store.list_events(TENANT_A), base_events)

    def test_lifecycle_scheduled_held_cancelled_errors_events_and_aliases(self):
        talk = self.schedule()
        before = self.store.list_talks(TENANT_A)['items']
        held_time = T0 + timedelta(hours=1)
        held = self.store.mark_held(
            TENANT_A, talk['talk_id'], actor=ACTOR_B, at=held_time)
        self.assertEqual(held, self.expected_talk(
            status='held', is_scheduled=False, is_held=True,
            updated_by=ACTOR_B, updated_at=iso(held_time),
            status_changed_by=ACTOR_B, status_changed_at=iso(held_time),
            held_by=ACTOR_B, held_at=iso(held_time), revision=2,
        ))
        self.assertEqual(held['created_by'], ACTOR)
        self.assertEqual(held['created_at'], iso(T0))
        self.assertEqual(self.store.get_talk(TENANT_A, talk['talk_id']), held)
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'talk_id': talk['talk_id'],
            'action': 'status_changed',
            'actor': ACTOR_B,
            'at': iso(held_time),
            'detail': {
                'from_status': 'scheduled',
                'to_status': 'held',
                'revision': 2,
            },
        })
        self.assertNotEqual(before[0], held)

        # Held is terminal: repeat/other transitions fail without mutation.
        snapshot = self.store.list_talks(TENANT_A)
        snapshot_events = self.store.list_events(TENANT_A)
        for action in (
            lambda: self.store.mark_held(
                TENANT_A, talk['talk_id'], actor=ACTOR_B,
                at=held_time + timedelta(minutes=1)),
            lambda: self.store.cancel_talk(
                TENANT_A, talk['talk_id'], actor=ACTOR_B,
                at=held_time + timedelta(minutes=1)),
            lambda: self.store.update_status(
                TENANT_A, talk['talk_id'], 'scheduled', actor=ACTOR_B,
                at=held_time + timedelta(minutes=1)),
        ):
            with self.assertRaises(tt.ToolboxTalkStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Invalid toolbox talk status transition')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'toolbox_talk_state_error')
        self.assertEqual(self.store.list_talks(TENANT_A), snapshot)
        self.assertEqual(self.store.list_events(TENANT_A), snapshot_events)

        # Cancel path, alias and equal timestamp boundary.
        cancel_created = self.store.create_talk(
            TENANT_A, **self.valid_kwargs(topic_label='Cancel topic'))
        cancelled = self.store.mark_cancelled(
            TENANT_A, cancel_created['talk_id'], actor=ACTOR_B, at=T0)
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['is_cancelled'], True)
        self.assertEqual(cancelled['is_scheduled'], False)
        self.assertEqual(cancelled['cancelled_by'], ACTOR_B)
        self.assertEqual(cancelled['cancelled_at'], iso(T0))
        self.assertIsNone(cancelled['held_by'])
        self.assertIsNone(cancelled['held_at'])
        self.assertEqual(cancelled['revision'], 2)
        self.assertEqual(cancelled['status_changed_at'], iso(T0))
        cancel_events = self.store.list_events(
            TENANT_A, talk_id=cancel_created['talk_id'])
        self.assertEqual([event['action'] for event in cancel_events],
                         ['created', 'status_changed'])
        self.assertEqual(cancel_events[1]['detail'], {
            'from_status': 'scheduled', 'to_status': 'cancelled',
            'revision': 2,
        })
        for action in (
            lambda: self.store.mark_held(
                TENANT_A, cancelled['talk_id'], at=T0 + timedelta(minutes=1)),
            lambda: self.store.cancel_talk(
                TENANT_A, cancelled['talk_id'], at=T0 + timedelta(minutes=1)),
        ):
            with self.assertRaises(tt.ToolboxTalkStateError):
                action()
        self.assertEqual(self.store.get_talk(TENANT_A, cancelled['talk_id']),
                         cancelled)

        # Backwards transition time is refused atomically.
        third = self.store.create_talk(
            TENANT_A, **self.valid_kwargs(topic_label='Backwards time'))
        events_before = self.store.list_events(TENANT_A)
        with self.assertRaises(tt.ToolboxTalkStateError) as caught:
            self.store.mark_held(
                TENANT_A, third['talk_id'], actor=ACTOR_B,
                at=T0 - timedelta(seconds=1))
        self.assertEqual(
            str(caught.exception),
            'Toolbox talk update time cannot precede the previous update')
        self.assertEqual(self.store.get_talk(TENANT_A, third['talk_id']),
                         third)
        self.assertEqual(self.store.list_events(TENANT_A), events_before)

        # Unknown target status, illegal initial target, missing/foreign ids.
        with self.assertRaises(tt.ToolboxTalkValidationError):
            self.store.update_status(TENANT_A, third['talk_id'], 'done')
        with self.assertRaises(tt.ToolboxTalkStateError):
            self.store.update_status(
                TENANT_A, third['talk_id'], 'scheduled', at=T0)
        missing = 'tbt_' + 'f' * 24
        self.assertIsNone(self.store.get_talk(TENANT_A, missing))
        for action in (
            lambda: self.store.mark_held(TENANT_A, missing, at=T0),
            lambda: self.store.cancel_talk(TENANT_A, missing, at=T0),
            lambda: self.store.update_status(
                TENANT_A, missing, 'held', at=T0),
        ):
            with self.assertRaises(tt.ToolboxTalkNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception), 'Toolbox talk not found')
            self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
            self.store.update_status(
                TENANT_A, third['talk_id'], 'held', at=T0,
                price=10)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')

    def test_list_filters_order_summary_history_pagination_and_validation(self):
        t1 = self.schedule(
            site_label='Site-B', topic_label='Topic-B',
            presenter_role_label='Role-B',
            scheduled_for='2026-12-22T10:00:00Z', attendee_count=5)
        t2 = self.schedule(
            site_label='Site-A', topic_label='Topic-A',
            presenter_role_label='Role-A',
            scheduled_for='2026-12-22T09:00:00Z', attendee_count=3)
        t3 = self.schedule(
            site_label='Site-A', topic_label='Topic-B',
            presenter_role_label='Role-B',
            scheduled_for='2026-12-22T09:00:00Z', attendee_count=4)
        t4 = self.schedule(
            site_label='Site-C', topic_label='Topic-C',
            presenter_role_label='Role-C',
            scheduled_for='2026-12-22T11:00:00Z', attendee_count=2)
        t2_held = self.store.mark_held(
            TENANT_A, t2['talk_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=1))
        t3_cancelled = self.store.cancel_talk(
            TENANT_A, t3['talk_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=2))

        def ids(result):
            return [item['talk_id'] for item in result['items']]

        all_talks = self.store.list_talks(TENANT_A)
        self.assertEqual(ids(all_talks),
                         [t2['talk_id'], t3['talk_id'], t1['talk_id'],
                          t4['talk_id']])
        self.assertEqual(all_talks['count'], 4)
        self.assertEqual(
            ids(self.store.list_talks(
                TENANT_A, site_label='  site-a  ')),
            [t2['talk_id'], t3['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(
                TENANT_A, site_label='site-a', topic_label=' topic-b ')),
            [t3['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(
                TENANT_A, topic_label='topic-b')),
            [t3['talk_id'], t1['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(
                TENANT_A, presenter_role_label=' role-a ')),
            [t2['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(TENANT_A, status='scheduled')),
            [t1['talk_id'], t4['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(TENANT_A, status='held')),
            [t2['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(TENANT_A, status='cancelled')),
            [t3['talk_id']])
        self.assertEqual(
            self.store.list_talks(
                TENANT_A, site_label='Site-A', status='scheduled'),
            {'items': [], 'count': 0})
        self.assertEqual(
            ids(self.store.list_talks(TENANT_A, limit=2)),
            [t2['talk_id'], t3['talk_id']])
        self.assertEqual(
            ids(self.store.list_talks(TENANT_A, limit=1, offset=2)),
            [t1['talk_id']])
        self.assertEqual(
            self.store.list_talks(TENANT_A, limit=2, offset=4),
            {'items': [], 'count': 0})
        self.assertEqual(self.store.get_talk(TENANT_A, t2['talk_id']),
                         t2_held)
        self.assertEqual(self.store.get_talk(TENANT_A, t3['talk_id']),
                         t3_cancelled)
        self.assertEqual(self.store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 4, 'scheduled': 2,
            'held': 1, 'cancelled': 1,
        })
        for kwargs in (
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'}, {'status': 'work'},
            {'status': SECRET_TEXT}, {'site_label': ''},
            {'site_label': SECRET_TEXT}, {'site_label': EMAIL_FIXTURE},
            {'topic_label': ''}, {'topic_label': SECRET_TEXT},
            {'presenter_role_label': ''},
            {'presenter_role_label': SECRET_TEXT},
            {'presenter_role_label': PHONE_FIXTURE},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                    self.store.list_talks(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 6)
        self.assertEqual([event['event_id'] for event in events],
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual([event['talk_id'] for event in events],
                         [t1['talk_id'], t2['talk_id'], t3['talk_id'],
                          t4['talk_id'], t2['talk_id'], t3['talk_id']])
        self.assertEqual(
            [event['action'] for event in self.store.list_events(
                TENANT_A, action='created')],
            ['created'] * 4)
        self.assertEqual(
            [event['talk_id'] for event in self.store.list_events(
                TENANT_A, action='status_changed')],
            [t2['talk_id'], t3['talk_id']])
        self.assertEqual(
            [event['action'] for event in self.store.list_events(
                TENANT_A, talk_id=t2['talk_id'])],
            ['created', 'status_changed'])
        self.assertEqual(
            [event['event_id'] for event in self.store.list_events(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=1, offset=6), [])
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        for kwargs in (
            {'talk_id': 'bad'}, {'talk_id': SECRET_TEXT},
            {'action': 'held'}, {'action': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'offset': -1},
            {'offset': 100001}, {'limit': True}, {'offset': True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                    self.store.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_and_events(self):
        store = tt.PilotToolboxTalkRegistry(
            Path(self.tmp.name) / 'tenant-isolation.sqlite3',
            now=lambda: T0)
        self.addCleanup(store.close)
        shared_id = 'tbt_' + 'a' * 24
        b_only_id = 'tbt_' + 'b' * 24
        a = store.schedule_talk(
            TENANT_A, site_label='Shared Site', topic_label='Shared Topic',
            presenter_role_label='Shared Role', scheduled_for=T0,
            attendee_count=7, actor=ACTOR, at=T0, talk_id=shared_id)
        b = store.schedule_talk(
            TENANT_B, site_label='Shared Site', topic_label='Shared Topic',
            presenter_role_label='Shared Role', scheduled_for=T0,
            attendee_count=2, actor=ACTOR_B, at=T0, talk_id=shared_id)
        a_held = store.mark_held(
            TENANT_A, shared_id, actor=ACTOR_B, at=T0 + timedelta(hours=1))
        b_cancelled = store.cancel_talk(
            TENANT_B, shared_id, actor=ACTOR, at=T0 + timedelta(minutes=20))
        b_only = store.schedule_talk(
            TENANT_B, site_label='B Only Site', topic_label='B Only Topic',
            presenter_role_label='B Only Role', scheduled_for=T0,
            attendee_count=1, actor=ACTOR_B, at=T0, talk_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['talk_id'], b['talk_id'])
        self.assertEqual(a_held['status'], 'held')
        self.assertEqual(b_cancelled['status'], 'cancelled')
        self.assertEqual(a_held['attendee_count'], 7)
        self.assertEqual(b_cancelled['attendee_count'], 2)
        self.assertEqual(store.get_talk(TENANT_A, shared_id), a_held)
        self.assertEqual(store.get_talk(TENANT_B, shared_id), b_cancelled)
        self.assertEqual(store.get_talk(TENANT_B, b_only_id), b_only)
        self.assertIsNone(store.get_talk(TENANT_A, b_only_id))
        self.assertIsNone(store.get_talk(
            TENANT_A, 'tbt_' + 'f' * 24))
        self.assertEqual(
            [item['talk_id'] for item in store.list_talks(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['talk_id'] for item in store.list_talks(
                TENANT_B)['items']],
            [shared_id, b_only_id])
        self.assertEqual(
            [item['status'] for item in store.list_talks(
                TENANT_B, status='cancelled')['items']], ['cancelled'])
        self.assertEqual(
            [item['talk_id'] for item in store.list_talks(
                TENANT_B, site_label='b only site')['items']], [b_only_id])
        self.assertEqual(store.list_talks(
            TENANT_A, site_label='B Only Site'), {'items': [], 'count': 0})
        self.assertEqual(store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 1, 'scheduled': 0,
            'held': 1, 'cancelled': 0,
        })
        self.assertEqual(store.status_summary(TENANT_B), {
            'tenant_id': TENANT_B, 'total': 2, 'scheduled': 1,
            'held': 0, 'cancelled': 1,
        })
        events_a = store.list_events(TENANT_A)
        events_b = store.list_events(TENANT_B)
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 3)
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B, TENANT_B])
        self.assertEqual(events_a[0]['detail']['attendee_count'], 7)
        self.assertEqual(events_b[0]['detail']['attendee_count'], 2)
        self.assertEqual(events_a[1]['detail']['to_status'], 'held')
        self.assertEqual(events_b[1]['detail']['to_status'], 'cancelled')
        self.assertEqual(events_b[2]['talk_id'], b_only_id)
        self.assertEqual(store.list_events(TENANT_A, talk_id=shared_id),
                         events_a)
        self.assertEqual(store.list_events(TENANT_B, talk_id=shared_id),
                         events_b[:2])
        self.assertEqual(store.list_events(TENANT_A, talk_id=b_only_id), [])
        self.assertEqual(
            store.list_events(TENANT_A, action='status_changed'),
            [events_a[1]])
        with self.assertRaises(tt.ToolboxTalkNotFoundError):
            store.mark_held(TENANT_A, b_only_id, at=T0)
        with self.assertRaises(tt.ToolboxTalkConflictError):
            store.schedule_talk(
                TENANT_A, site_label='Dup', topic_label='Dup',
                presenter_role_label='Dup', scheduled_for=T0,
                attendee_count=0, at=T0, talk_id=shared_id)
        self.assertEqual(store.get_talk(TENANT_B, shared_id), b_cancelled)
        self.assertEqual(store.get_talk(TENANT_B, b_only_id), b_only)

    def test_clock_forms_quota_id_generator_paths_and_closed(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_talks_per_tenant': 0},
            {'max_talks_per_tenant': 5001},
            {'max_talks_per_tenant': True},
            {'max_talks_per_tenant': '10'},
            {'max_talks_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(tt.ToolboxTalkValidationError):
                    tt.PilotToolboxTalkRegistry(':memory:', **kwargs)

        # Injected clock forms and explicit aware timestamp forms.
        clock_values = (
            T0,
            iso(T0),
            '2026-12-22T08:00:00Z',
            T0.timestamp(),
        )
        for clock_value in clock_values:
            with self.subTest(clock_value=clock_value):
                with tt.PilotToolboxTalkRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = clock_store.schedule_talk(
                        TENANT_A, **self.valid_kwargs())
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['updated_at'], iso(T0))
                    self.assertEqual(made['status_changed_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_events(TENANT_A)[0]['at'], iso(T0))
        with tt.PilotToolboxTalkRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware_datetime = self.schedule(
                store=at_store, topic_label='Datetime at',
                at=T0 + timedelta(hours=2))
            offset_iso = self.schedule(
                store=at_store, topic_label='Offset ISO at',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.schedule(
                store=at_store, topic_label='Epoch at',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware_datetime['created_at'],
                             iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            scheduled_forms = self.schedule(
                store=at_store, topic_label='Scheduled forms',
                scheduled_for='2026-12-22T12:00:00+02:00', at=T0)
            self.assertEqual(scheduled_forms['scheduled_for'],
                             iso(datetime(2026, 12, 22, 10, 0, tzinfo=UTC)))
        # Bad clocks/generators fail closed without echoing secret text.
        bad_clock = tt.PilotToolboxTalkRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
            self.schedule(store=bad_clock)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = tt.PilotToolboxTalkRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(tt.ToolboxTalkValidationError) as caught:
                self.schedule(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Deterministic id collision retries are bounded.
        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return 'tbt_' + 'a' * 24

        with tt.PilotToolboxTalkRegistry(
                ':memory:', now=lambda: T0, id_generator=same_id) as collision:
            first = self.schedule(store=collision)
            self.assertEqual(first['talk_id'], 'tbt_' + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(tt.ToolboxTalkStorageError) as caught:
                self.schedule(store=collision, topic_label='Collision two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate toolbox talk id')
            self.assertEqual(calls[0],
                             calls_before + tt.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(len(collision.list_talks(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_events(TENANT_A)), 1)

        # Per-tenant cap is transactional and isolated across tenants.
        with tt.PilotToolboxTalkRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_talks_per_tenant=2) as quota:
            q1 = self.schedule(store=quota, topic_label='Quota one')
            q2 = self.schedule(store=quota, topic_label='Quota two')
            with self.assertRaises(tt.ToolboxTalkLimitError) as caught:
                self.schedule(store=quota, topic_label='Quota three')
            self.assertEqual(str(caught.exception),
                             'Toolbox talk limit reached')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'toolbox_talk_limit_error')
            self.assertEqual(
                [item['talk_id'] for item in quota.list_talks(
                    TENANT_A)['items']],
                [q1['talk_id'], q2['talk_id']])
            self.assertEqual(len(quota.list_events(TENANT_A)), 2)
            other = self.schedule(
                tenant=TENANT_B, store=quota, topic_label='Quota tenant B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_talks(TENANT_B)['items']), 1)

        # Private path failures are fixed, non-echoing storage errors.
        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(tt.ToolboxTalkStorageError) as caught:
            tt.PilotToolboxTalkRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Toolbox talk registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(tt.ToolboxTalkStorageError) as caught:
            tt.PilotToolboxTalkRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(tt.ToolboxTalkStorageError):
            tt.PilotToolboxTalkRegistry('')

        # Closed/idempotent close/context-manager semantics.
        closed = tt.PilotToolboxTalkRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.schedule(store=closed),
            lambda: closed.get_talk(TENANT_A, generated_id(1)),
            lambda: closed.list_talks(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.list_events(TENANT_A),
            lambda: closed.mark_held(TENANT_A, generated_id(1), at=T0),
        ):
            with self.assertRaises(tt.ToolboxTalkStorageError):
                action()
        with tt.PilotToolboxTalkRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.schedule(store=ctx_store)['talk_id'],
                             generated_id(1))

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.schedule(
            follow_up_actions=['Action one', 'Action two'])
        cancelled = self.schedule(
            topic_label='Cancelled topic', scheduled_for=T0,
            attendee_count=2)
        cancelled = self.store.cancel_talk(
            TENANT_A, cancelled['talk_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        sensitive = self.schedule(
            topic_label='Sensitive actor', scheduled_for=T0,
            attendee_count=1, actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], tt.REDACTED)
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 4)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        self.assertNotIn(SECRET_MARKER.encode(), self.path.read_bytes())
        self.assertNotIn(EMAIL_FIXTURE.encode(), self.path.read_bytes())

        reopened = tt.PilotToolboxTalkRegistry(
            self.path, now=lambda: T0 + timedelta(days=1))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_talk(TENANT_A, first['talk_id']), first)
        self.assertEqual(reopened.get_talk(TENANT_A, cancelled['talk_id']),
                         cancelled)
        self.assertEqual(reopened.get_talk(TENANT_A, sensitive['talk_id']),
                         sensitive)
        self.assertEqual(reopened.list_events(TENANT_A), history)
        self.assertEqual(reopened.status_summary(TENANT_A)['total'], 3)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {tt.TALKS_TABLE, tt.EVENTS_TABLE})
            talk_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({tt.TALKS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({tt.EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label',
                'presenter_name', 'attendee_names', 'attendee_name',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'customer', 'attendee_personal_data',
            }
            self.assertFalse(
                (talk_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {tt.TALKS_TABLE}'
                 ' WHERE tenant_id=? AND talk_id=?',
                 (TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('Tampered', TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET topic_label=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('Tampered', TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET presenter_role_label=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('Tampered', TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET scheduled_for=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE}'
                 ' SET attendee_count=attendee_count+1'
                 ' WHERE tenant_id=? AND talk_id=?',
                 (TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET follow_up_actions=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('[]', TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET revision=revision+1'
                 ' WHERE tenant_id=? AND talk_id=?',
                 (TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('scheduled', TENANT_A, cancelled['talk_id'])),
                (f'UPDATE {tt.TALKS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND talk_id=?',
                 ('held', TENANT_A, first['talk_id'])),
                (f'UPDATE {tt.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {tt.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(reopened.get_talk(TENANT_A, first['talk_id']), first)
        self.assertEqual(reopened.get_talk(TENANT_A, cancelled['talk_id']),
                         cancelled)
        self.assertEqual(reopened.list_events(TENANT_A), history)

        source = Path(tt.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imports.add(node.module.split('.')[0])
                elif node.level == 1 and node.module:
                    imports.add('.' + node.module.split('.')[0])
        self.assertEqual(imports, {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time',
            'unicodedata', '.tenant_auth',
        })
        for forbidden_import in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_import, imports)
        self.assertEqual(tt.STATUSES,
                         ('scheduled', 'held', 'cancelled'))
        self.assertEqual(tt.LEGAL_TRANSITIONS, {
            'scheduled': ('held', 'cancelled'),
            'held': (),
            'cancelled': (),
        })
        self.assertEqual(tt.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(tt.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(tt.DEFAULT_MAX_TALKS_PER_TENANT, 1000)
        self.assertEqual(tt.HARD_MAX_TALKS_PER_TENANT, 5000)
        self.assertEqual(tt.MAX_ATTENDEE_COUNT, 100000)
        self.assertEqual(tt.MAX_FOLLOW_UP_ACTIONS, 20)
        self.assertEqual(tt.MAX_LABEL_CHARS, 160)
        self.assertEqual(tt.MAX_LIST_LIMIT, 500)
        self.assertEqual(tt.MAX_LIST_OFFSET, 100000)
        self.assertIs(tt.ToolboxTalkRegistry, tt.PilotToolboxTalkRegistry)
        self.assertIs(tt.PilotToolboxTalkStore, tt.PilotToolboxTalkRegistry)
        self.assertIs(tt.ToolboxTalkStore, tt.PilotToolboxTalkRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a398-target.txt'
        marker.write_text('SYNTHETIC-A398-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.schedule(store=store, site_label='  Site-Det  ',
                                  follow_up_actions=['Action One',
                                                     'Action Two'])
            held = store.mark_held(
                TENANT_A, first['talk_id'], actor=ACTOR_B,
                at=T0 + timedelta(hours=1))
            second = self.schedule(
                store=store, site_label='Site-Det',
                topic_label='Cancel topic',
                scheduled_for=datetime(2026, 12, 22, 9, 0, tzinfo=UTC),
                attendee_count=0)
            cancelled = store.cancel_talk(
                TENANT_A, second['talk_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=30))
            third = self.schedule(
                store=store, site_label='Site-Det',
                topic_label='Other topic', scheduled_for=T0.timestamp(),
                attendee_count=3, actor=SECRET_TEXT)
            return (
                first, held, second, cancelled, third,
                store.list_talks(TENANT_A),
                store.status_summary(TENANT_A),
                store.list_events(TENANT_A),
            )

        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch.object(socket, 'create_connection',
                          side_effect=AssertionError('no network')), \
             patch.object(http.client, 'HTTPConnection',
                          side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch.object(smtplib, 'SMTP',
                          side_effect=AssertionError('no smtp')), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            with tt.PilotToolboxTalkRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 tt.PilotToolboxTalkRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['talk_id'], generated_id(1))
            self.assertEqual(result_one[2]['talk_id'], generated_id(2))
            self.assertEqual(result_one[4]['talk_id'], generated_id(3))
            self.assertEqual(result_one[1]['status'], 'held')
            self.assertEqual(result_one[3]['status'], 'cancelled')
            self.assertEqual(result_one[4]['created_by'], tt.REDACTED)
            self.assertEqual(result_one[4]['attendee_count'], 3)
            self.assertEqual(result_one[4]['scheduled_for'], iso(T0))
            self.assertEqual(result_one[0]['follow_up_actions'],
                             ['Action One', 'Action Two'])
            for record in (result_one[0], result_one[1], result_one[2],
                           result_one[3], result_one[4]):
                self.assertTrue(record['labels_only'])
                self.assertFalse(record['personal_data_stored'])
                self.assertFalse(record['attendance_verified'])
                self.assertFalse(record['legal_safety_compliance_claimed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['label_only_notice'],
                                 tt.LABEL_ONLY_NOTICE)
            blob = json.dumps(
                result_one, allow_nan=False, ensure_ascii=False)
            self.assertNotIn(SECRET_MARKER, blob)
            self.assertNotIn(EMAIL_FIXTURE, blob)
            self.assertNotIn(PHONE_FIXTURE, blob)
            self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(
            marker.read_text(encoding='utf-8'),
            'SYNTHETIC-A398-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()

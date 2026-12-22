"""A461 deterministic synthetic tests for tenant incident postmortem registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real incidents,
customers, people, PII, credentials, secrets, network, email, deployment or
external calls. Covers tenant-scoped incident postmortem drafts with incident/
severity labels, draft/in-review/published lifecycle, caller-supplied timeline
entries and action items (action/owner labels, strict calendar due labels,
done flags), deterministic overdue-action evaluation/rollup from injected UTC
instants, strict tenant isolation, append-only audit events, private SQLite
0600/0700 via prepare_private_sqlite, fixed secret-free errors and honesty
flags.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
import http.client
import io
import json
from pathlib import Path
from unittest.mock import patch
import smtplib
import socket
import sqlite3
import stat
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_incident_postmortems as pm

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)
T3 = T0 + timedelta(hours=3)
T4 = T0 + timedelta(days=1)
T5 = T0 + timedelta(hours=5)
TENANT_A = 'ten_a461_alpha'
TENANT_B = 'ten_a461_beta'
ACTOR = 'synthetic-postmortem-author'
ACTOR_B = 'synthetic-postmortem-reviewer'
SECRET_MARKER = 'SYNTHETIC-A461-SECRET-MARKER-2a9e'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://incident.example.test/synthetic'

POSTMORTEM_KEYS = {
    'postmortem_id', 'tenant_id', 'incident_label', 'severity_label',
    'status', 'is_draft', 'is_in_review', 'is_published',
    'timeline_entries', 'timeline_entry_count', 'action_items',
    'action_item_count', 'done_action_count', 'overdue_action_count',
    'evaluated_at', 'evaluated_date', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'status_changed_at', 'in_review_at',
    'published_at', 'revision', 'record_source', 'caller_supplied_only',
    'real_incident_claimed', 'real_customer_claimed', 'pii_fields_stored',
    'external_calls', 'notice',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'postmortem_id', 'action', 'actor', 'at',
    'detail',
}
ACTION_KEYS = {
    'action_index', 'action_label', 'owner_label', 'due_label', 'done',
    'days_until_due', 'is_overdue',
}
TIMELINE_KEYS = {'entry_index', 'entry_label', 'occurred_at'}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return pm.POSTMORTEM_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotIncidentPostmortemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'incident-postmortems.sqlite3'
        self.clock = [T0]
        self.store = pm.PilotIncidentPostmortemRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_timeline(self):
        return [
            {'entry_label': '  Synthetic alert detected  ',
             'occurred_at': '2026-12-20T01:00:00+00:00'},
            'Synthetic mitigation applied',
            {'entry_label': 'Synthetic review drafted',
             'occurred_at': datetime(2026, 12, 21, 12, 30, tzinfo=UTC)},
        ]

    def valid_actions(self):
        return [
            {'action_label': '  Update synthetic runbook  ',
             'owner_label': '  Synthetic Ops Lead  ',
             'due_label': '2026-12-23', 'done': False},
            {'owner_label': 'Synthetic Ops Lead',
             'due_label': '2026-12-20', 'done': False},
            {'action_label': 'Verify synthetic fix',
             'owner_label': 'Synthetic Site Lead',
             'due_label': date(2026, 12, 21), 'done': True},
            {'owner_label': '  synthetic site lead  ',
             'due_label': '2026-12-22', 'done': False},
        ]

    def expected_timeline(self):
        return [
            {'entry_index': 1, 'entry_label': 'Synthetic alert detected',
             'occurred_at': iso(datetime(2026, 12, 20, 1, 0, tzinfo=UTC))},
            {'entry_index': 2, 'entry_label':
                'Synthetic mitigation applied', 'occurred_at': None},
            {'entry_index': 3, 'entry_label': 'Synthetic review drafted',
             'occurred_at': iso(datetime(2026, 12, 21, 12, 30, tzinfo=UTC))},
        ]

    def expected_actions(self):
        return [
            {'action_index': 1, 'action_label': 'Update synthetic runbook',
             'owner_label': 'Synthetic Ops Lead',
             'due_label': '2026-12-23', 'done': False,
             'days_until_due': 1, 'is_overdue': False},
            {'action_index': 2, 'action_label': None,
             'owner_label': 'Synthetic Ops Lead',
             'due_label': '2026-12-20', 'done': False,
             'days_until_due': -2, 'is_overdue': True},
            {'action_index': 3, 'action_label': 'Verify synthetic fix',
             'owner_label': 'Synthetic Site Lead',
             'due_label': '2026-12-21', 'done': True,
             'days_until_due': -1, 'is_overdue': False},
            {'action_index': 4, 'action_label': None,
             'owner_label': 'synthetic site lead',
             'due_label': '2026-12-22', 'done': False,
             'days_until_due': 0, 'is_overdue': False},
        ]

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        kwargs = {
            'incident_label': '  Synthetic Incident Alpha  ',
            'severity_label': '  High  ',
            'timeline_entries': self.valid_timeline(),
            'action_items': self.valid_actions(),
            'actor': '  synthetic-postmortem-author  ',
            'at': None,
            'postmortem_id': None,
        }
        kwargs.update(overrides)
        return target.create_postmortem(tenant, **kwargs)

    def expected_postmortem(self, **overrides):
        values = {
            'postmortem_id': generated_id(1),
            'tenant_id': TENANT_A,
            'incident_label': 'Synthetic Incident Alpha',
            'severity_label': 'High',
            'status': 'draft',
            'is_draft': True,
            'is_in_review': False,
            'is_published': False,
            'timeline_entries': self.expected_timeline(),
            'timeline_entry_count': 3,
            'action_items': self.expected_actions(),
            'action_item_count': 4,
            'done_action_count': 1,
            'overdue_action_count': 1,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'created_at': iso(T0),
            'created_by': ACTOR,
            'updated_at': iso(T0),
            'updated_by': ACTOR,
            'status_changed_at': iso(T0),
            'in_review_at': None,
            'published_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'real_incident_claimed': False,
            'real_customer_claimed': False,
            'pii_fields_stored': False,
            'external_calls': 0,
            'notice': pm.POSTMORTEM_NOTICE,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_timeline_actions_and_events(self):
        record = self.create()
        self.assertEqual(set(record), POSTMORTEM_KEYS)
        self.assertEqual(len(record), 31)
        self.assertEqual(record, self.expected_postmortem())
        self.assertEqual(
            self.store.get_postmortem(TENANT_A, record['postmortem_id']),
            record)
        self.assertEqual(
            self.store.get(TENANT_A, record['postmortem_id']), record)
        self.assertEqual(self.store.list_postmortems(TENANT_A), {
            'items': [record], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        self.assertEqual(self.store.list(TENANT_A),
                         self.store.list_postmortems(TENANT_A))
        self.assertEqual(set(record['timeline_entries'][0]), TIMELINE_KEYS)
        self.assertEqual(set(record['action_items'][0]), ACTION_KEYS)
        for key in (
            'email', 'phone', 'address', 'customer', 'contact', 'price',
            'description', 'notes', 'certificate', 'private_key',
        ):
            self.assertNotIn(key, record)

        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'postmortem_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'incident_label': 'Synthetic Incident Alpha',
                'severity_label': 'High',
                'status': 'draft',
                'timeline_entry_count': 3,
                'action_item_count': 4,
                'revision': 1,
            },
        })
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)

    def test_input_timeline_action_validation_and_no_pii_fields(self):
        minimal = self.create(
            incident_label='Minimal Incident', severity_label='sev-1',
            timeline_entries=None, action_items=None)
        self.assertEqual(minimal['timeline_entries'], [])
        self.assertEqual(minimal['timeline_entry_count'], 0)
        self.assertEqual(minimal['action_items'], [])
        self.assertEqual(minimal['action_item_count'], 0)
        self.assertEqual(minimal['done_action_count'], 0)
        self.assertEqual(minimal['overdue_action_count'], 0)
        self.assertEqual(minimal['severity_label'], 'sev-1')

        before = self.store.list_postmortems(TENANT_A, limit=500)
        before_events = self.store.list_events(TENANT_A, limit=500)

        def invalid(**overrides):
            kwargs = {
                'incident_label': 'Synthetic Valid Incident',
                'severity_label': 'High',
                'timeline_entries': [],
                'action_items': [],
                'actor': ACTOR,
                'at': None,
                'postmortem_id': None,
            }
            kwargs.update(overrides)
            with self.assertRaises(
                    pm.IncidentPostmortemValidationError) as caught:
                self.store.create_postmortem(TENANT_A, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        invalid_tenants = (
            '', '   ', ' bad', 'bad tenant', 'x' * 201, None, 123,
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, True,
        )
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.create(tenant=tenant, timeline_entries=[],
                                action_items=[])
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for field in ('incident_label', 'severity_label'):
            for value in (
                '', '   ', None, 123, 'x' * 161, 'bad\nlabel',
                SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE,
                '\ud800',
            ):
                with self.subTest(field=field, value=value):
                    invalid(**{field: value})

        for timeline in (
            'not-a-list', {}, 123,
            [123], [None], [True],
            [{'entry_label': ''}],
            [{'entry_label': SECRET_TEXT}],
            [{'entry_label': EMAIL_FIXTURE}],
            [{'entry_label': 'Valid', 'email': EMAIL_FIXTURE}],
            [{'entry_label': 'Valid', 'secret': SECRET_TEXT}],
            [{'entry_label': 'Valid', 'occurred_at': datetime(2026, 12, 20)}],
            [{'entry_label': 'Valid', 'occurred_at': 'bad'}],
            [{'entry_label': 'Valid', 'occurred_at': SECRET_TEXT}],
            ['Valid'] * (pm.MAX_TIMELINE_ENTRIES + 1),
        ):
            with self.subTest(timeline=timeline):
                invalid(timeline_entries=timeline)

        invalid_actions = [
            'not-a-list', {}, 123, [123], [None], [True],
            [{'owner_label': 'Owner', 'due_label': '2026-12-23'}],
            [{'owner_label': 'Owner', 'due_label': '2026-12-23',
              'done': 'false'}],
            [{'owner_label': 'Owner', 'due_label': '2026-12-23',
              'done': 1}],
            [{'owner_label': '', 'due_label': '2026-12-23', 'done': False}],
            [{'owner_label': SECRET_TEXT, 'due_label': '2026-12-23',
              'done': False}],
            [{'owner_label': EMAIL_FIXTURE, 'due_label': '2026-12-23',
              'done': False}],
            [{'owner_label': 'Owner', 'due_label': None, 'done': False}],
            [{'owner_label': 'Owner', 'due_label': '2026-13-01',
              'done': False}],
            [{'owner_label': 'Owner', 'due_label': '2026-1-1',
              'done': False}],
            [{'owner_label': 'Owner',
              'due_label': datetime(2026, 12, 23), 'done': False}],
            [{'owner_label': 'Owner', 'due_label': SECRET_TEXT,
              'done': False}],
            [{'action_label': '', 'owner_label': 'Owner',
              'due_label': '2026-12-23', 'done': False}],
            [{'action_label': SECRET_TEXT, 'owner_label': 'Owner',
              'due_label': '2026-12-23', 'done': False}],
            [{'action_label': 'Action', 'owner_label': 'Owner',
              'due_label': '2026-12-23', 'done': False,
              'email': EMAIL_FIXTURE}],
            [{'action_label': 'Action', 'owner_label': 'Owner',
              'due_label': '2026-12-23', 'done': False,
              'customer': 'Synthetic-Customer'}],
            [{'action_label': 'Action', 'owner_label': 'Owner',
              'due_label': '2026-12-23', 'done': False}] * (
                  pm.MAX_ACTION_ITEMS + 1),
        ]
        for actions in invalid_actions:
            with self.subTest(actions=actions):
                invalid(action_items=actions)

        for actor in (
            '', '   ', 123, 'a' * 255, 'bad\nactor', True,
        ):
            with self.subTest(actor=actor):
                invalid(actor=actor)
        for postmortem_id in (
            'bad', pm.POSTMORTEM_ID_PREFIX + 'A' * 24,
            pm.POSTMORTEM_ID_PREFIX + 'a' * 23, 123, SECRET_TEXT,
        ):
            with self.subTest(postmortem_id=postmortem_id):
                invalid(postmortem_id=postmortem_id)

        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('phone', PHONE_FIXTURE),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('price', 10), ('description', SECRET_TEXT),
            ('notes', SECRET_TEXT), ('certificate', SECRET_TEXT),
            ('private_key', SECRET_TEXT), ('raw_incident', SECRET_TEXT),
            ('pii', EMAIL_FIXTURE),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = {
                    'incident_label': 'Synthetic Valid Incident',
                    'severity_label': 'High',
                    'timeline_entries': [], 'action_items': [],
                    'actor': ACTOR, 'at': None, 'postmortem_id': None,
                }
                kwargs[extra_key] = extra_value
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.store.create_postmortem(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        self.assertEqual(
            self.store.list_postmortems(TENANT_A, limit=500), before)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events)

        redacted_secret = self.create(
            incident_label='Redacted Secret Actor', severity_label='Low',
            timeline_entries=[], action_items=[], actor=SECRET_TEXT)
        redacted_email = self.create(
            incident_label='Redacted Email Actor', severity_label='Low',
            timeline_entries=[], action_items=[], actor=EMAIL_FIXTURE)
        redacted_phone = self.create(
            incident_label='Redacted Phone Actor', severity_label='Low',
            timeline_entries=[], action_items=[], actor=PHONE_FIXTURE)
        for record in (redacted_secret, redacted_email, redacted_phone):
            self.assertEqual(record['created_by'], pm.REDACTED)
            self.assertEqual(record['updated_by'], pm.REDACTED)
            event = self.store.list_events(
                TENANT_A, record['postmortem_id'])[0]
            self.assertEqual(event['actor'], pm.REDACTED)
            blob = json.dumps(record)
            self.assertNotIn(SECRET_MARKER, blob)
            self.assertNotIn(EMAIL_FIXTURE, blob)
            self.assertNotIn(PHONE_FIXTURE, blob)

    def test_draft_in_review_published_lifecycle_idempotency_events(self):
        first = self.create()
        same_draft = self.store.set_status(
            TENANT_A, first['postmortem_id'], 'draft', actor=ACTOR_B, at=T1)
        self.assertEqual(same_draft['revision'], 1)
        self.assertEqual(same_draft['updated_by'], ACTOR)
        self.assertEqual(same_draft['updated_at'], iso(T0))
        self.assertEqual(same_draft['status_changed_at'], iso(T0))
        self.assertEqual(same_draft['evaluated_at'], iso(T1))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 1)

        review = self.store.submit_for_review(
            TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T1)
        self.assertEqual(review['status'], 'in_review')
        self.assertTrue(review['is_in_review'])
        self.assertFalse(review['is_draft'])
        self.assertFalse(review['is_published'])
        self.assertEqual(review['revision'], 2)
        self.assertEqual(review['in_review_at'], iso(T1))
        self.assertIsNone(review['published_at'])
        self.assertEqual(review['updated_at'], iso(T1))
        self.assertEqual(review['updated_by'], ACTOR_B)
        self.assertEqual(review['status_changed_at'], iso(T1))
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2, 'tenant_id': TENANT_A,
            'postmortem_id': first['postmortem_id'],
            'action': 'status_changed', 'actor': ACTOR_B, 'at': iso(T1),
            'detail': {
                'from_status': 'draft', 'to_status': 'in_review',
                'revision': 2,
            },
        })
        self.assertEqual(
            self.store.get_postmortem(
                TENANT_A, first['postmortem_id'], at=T1), review)

        draft_again = self.store.return_to_draft(
            TENANT_A, first['postmortem_id'], actor=ACTOR, at=T2)
        self.assertEqual(draft_again['status'], 'draft')
        self.assertEqual(draft_again['revision'], 3)
        self.assertEqual(draft_again['in_review_at'], iso(T1))
        self.assertIsNone(draft_again['published_at'])
        self.assertEqual(draft_again['updated_by'], ACTOR)
        self.assertEqual(draft_again['updated_at'], iso(T2))
        self.assertEqual(draft_again['status_changed_at'], iso(T2))

        review_again = self.store.submit_for_review(
            TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T3)
        self.assertEqual(review_again['revision'], 4)
        self.assertEqual(review_again['in_review_at'], iso(T3))
        self.assertEqual(review_again['updated_at'], iso(T3))

        published = self.store.publish_postmortem(
            TENANT_A, first['postmortem_id'], actor=ACTOR, at=T4)
        self.assertEqual(published['status'], 'published')
        self.assertTrue(published['is_published'])
        self.assertFalse(published['is_in_review'])
        self.assertFalse(published['is_draft'])
        self.assertEqual(published['revision'], 5)
        self.assertEqual(published['in_review_at'], iso(T3))
        self.assertEqual(published['published_at'], iso(T4))
        self.assertEqual(published['updated_at'], iso(T4))
        self.assertEqual(published['updated_by'], ACTOR)
        self.assertEqual(published['evaluated_at'], iso(T4))
        self.assertEqual(published['evaluated_date'], '2026-12-23')
        self.assertEqual(published['overdue_action_count'], 2)
        self.assertFalse(published['action_items'][0]['is_overdue'])
        self.assertTrue(published['action_items'][3]['is_overdue'])
        self.assertEqual(len(self.store.list_events(TENANT_A)), 5)

        same_published = self.store.set_status(
            TENANT_A, first['postmortem_id'], 'published',
            actor=ACTOR_B, at=T5)
        self.assertEqual(same_published['revision'], 5)
        self.assertEqual(same_published['updated_by'], ACTOR)
        self.assertEqual(same_published['updated_at'], iso(T4))
        self.assertEqual(same_published['status_changed_at'], iso(T4))
        self.assertEqual(same_published['published_at'], iso(T4))
        self.assertEqual(same_published['evaluated_at'], iso(T5))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 5)

        for target in ('draft', 'in_review'):
            with self.assertRaises(
                    pm.IncidentPostmortemStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['postmortem_id'], target, at=T5)
            self.assertEqual(
                str(caught.exception),
                'Invalid incident postmortem status transition')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code,
                             'incident_postmortem_state_error')
        for action in (
            lambda: self.store.return_to_draft(
                TENANT_A, first['postmortem_id']),
            lambda: self.store.submit_for_review(
                TENANT_A, first['postmortem_id']),
        ):
            with self.assertRaises(pm.IncidentPostmortemStateError):
                action()
        self.assertEqual(
            self.store.get_postmortem(
                TENANT_A, first['postmortem_id'], at=T5),
            same_published)

        missing = pm.POSTMORTEM_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(
                TENANT_A, missing, 'in_review'),
            lambda: self.store.submit_for_review(TENANT_A, missing),
            lambda: self.store.return_to_draft(TENANT_A, missing),
            lambda: self.store.publish_postmortem(TENANT_A, missing),
        ):
            with self.assertRaises(
                    pm.IncidentPostmortemNotFoundError) as caught:
                action()
            self.assertEqual(
                str(caught.exception), 'Incident postmortem not found')
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.code,
                             'incident_postmortem_not_found')
        self.assertIsNone(self.store.get_postmortem(TENANT_A, missing))
        self.assertIsNone(self.store.get(TENANT_A, missing))

        second = self.create(
            incident_label='Second Incident', severity_label='Low',
            timeline_entries=[], action_items=[], at=T1)
        draft_to_published = None
        try:
            self.store.set_status(
                TENANT_A, second['postmortem_id'], 'published', at=T2)
        except pm.IncidentPostmortemStateError as caught:
            draft_to_published = caught
        self.assertIsNotNone(draft_to_published)
        self.assertEqual(str(draft_to_published),
                         'Invalid incident postmortem status transition')
        second_review = self.store.update_status(
            TENANT_A, second['postmortem_id'], 'in_review',
            actor=ACTOR_B, at=T2)
        self.assertEqual(second_review['revision'], 2)
        self.assertEqual(second_review['in_review_at'], iso(T2))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 7)
        same_review = self.store.submit_for_review(
            TENANT_A, second['postmortem_id'], actor=ACTOR, at=T3)
        self.assertEqual(same_review['revision'], 2)
        self.assertEqual(same_review['updated_by'], ACTOR_B)
        self.assertEqual(same_review['updated_at'], iso(T2))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 7)

        for bad_status in ('approved', '', None, SECRET_TEXT, 123):
            with self.assertRaises(
                    pm.IncidentPostmortemValidationError) as caught:
                self.store.set_status(
                    TENANT_A, second['postmortem_id'], bad_status)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 7)
        self.assertEqual(
            len(self.store.list_events(TENANT_A, action='created')), 2)
        self.assertEqual(
            len(self.store.list_events(TENANT_A, action='status_changed')),
            5)
        self.assertEqual(
            len(self.store.list_events(
                TENANT_A, postmortem_id=first['postmortem_id'])), 5)
        self.assertEqual(
            len(self.store.list_events(
                TENANT_A, postmortem_id=second['postmortem_id'])), 2)
        self.assertEqual(
            self.store.list_events(
                TENANT_A, postmortem_id=first['postmortem_id'],
                limit=2, offset=1), history[1:3])
        self.assertEqual(self.store.list_events(TENANT_A, offset=7), [])

    def test_deterministic_overdue_queries_rollup_filters_and_validation(self):
        p1 = self.create(
            incident_label='Alpha Incident', severity_label='High',
            timeline_entries=[], action_items=[
                {'owner_label': 'Ops', 'due_label': '2026-12-23',
                 'done': False},
                {'owner_label': 'Ops', 'due_label': '2026-12-20',
                 'done': False},
                {'owner_label': 'Site', 'due_label': '2026-12-21',
                 'done': True},
            ], at=T0)
        p2 = self.create(
            incident_label='Beta Incident', severity_label='Low',
            timeline_entries=[], action_items=[
                {'owner_label': '  ops  ', 'due_label': '2026-12-22',
                 'done': False},
                {'owner_label': 'Site', 'due_label': '2026-12-19',
                 'done': False},
            ], at=T0 + timedelta(minutes=1))
        p3 = self.create(
            incident_label='Alpha Incident', severity_label='Low',
            timeline_entries=[], action_items=[],
            at=T0 + timedelta(minutes=2))
        p2_review = self.store.submit_for_review(
            TENANT_A, p2['postmortem_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=3))

        listed = self.store.list_postmortems(TENANT_A, at=T0)
        self.assertEqual(
            [item['postmortem_id'] for item in listed['items']],
            [p3['postmortem_id'], p2['postmortem_id'],
             p1['postmortem_id']])
        self.assertEqual(listed['count'], 3)
        self.assertEqual(listed['evaluated_at'], iso(T0))
        self.assertEqual(listed['evaluated_date'], '2026-12-22')
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, status='draft', at=T0)['items']],
            [p3['postmortem_id'], p1['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, status='in_review', at=T0)['items']],
            [p2['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, incident_label=' alpha incident ', at=T0)['items']],
            [p3['postmortem_id'], p1['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, severity_label='low', at=T0)['items']],
            [p3['postmortem_id'], p2['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, status='draft', incident_label='Alpha Incident',
                severity_label='Low', at=T0)['items']],
            [p3['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, limit=2, at=T0)['items']],
            [p3['postmortem_id'], p2['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, limit=1, offset=1, at=T0)['items']],
            [p2['postmortem_id']])
        self.assertEqual(
            self.store.list_postmortems(
                TENANT_A, limit=1, offset=3, at=T0),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_postmortem(
                TENANT_A, p2['postmortem_id'],
                at=T0 + timedelta(minutes=3)),
            p2_review)

        overdue = self.store.overdue_actions(TENANT_A, at=T0)
        self.assertEqual(overdue['count'], 2)
        self.assertEqual(overdue['evaluated_at'], iso(T0))
        self.assertEqual(overdue['evaluated_date'], '2026-12-22')
        self.assertEqual([item['postmortem_id'] for item in overdue['items']],
                         [p2['postmortem_id'], p1['postmortem_id']])
        self.assertEqual(overdue['items'][0], {
            'postmortem_id': p2['postmortem_id'],
            'incident_label': 'Beta Incident',
            'severity_label': 'Low',
            'status': 'in_review',
            'action_index': 2,
            'action_label': None,
            'owner_label': 'Site',
            'due_label': '2026-12-19',
            'done': False,
            'days_until_due': -3,
            'is_overdue': True,
        })
        self.assertEqual(overdue['items'][1]['action_index'], 2)
        self.assertEqual(overdue['items'][1]['owner_label'], 'Ops')
        self.assertEqual(overdue['items'][1]['due_label'], '2026-12-20')
        self.assertEqual(overdue['items'][1]['days_until_due'], -2)
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.overdue_actions(
                TENANT_A, owner_label='  OPS ', at=T0)['items']],
            [p1['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.overdue_actions(
                TENANT_A, status='in_review', at=T0)['items']],
            [p2['postmortem_id']])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.overdue_actions(
                TENANT_A, severity_label='High', at=T0)['items']],
            [p1['postmortem_id']])
        self.assertEqual(
            [item['due_label'] for item in self.store.overdue_actions(
                TENANT_A, at=T4)['items']],
            ['2026-12-19', '2026-12-20', '2026-12-22'])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.overdue_actions(
                TENANT_A, limit=1, offset=1, at=T0)['items']],
            [p1['postmortem_id']])
        self.assertEqual(
            self.store.overdue_actions(
                TENANT_A, limit=1, offset=2, at=T0),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.list_overdue_actions(TENANT_A, at=T0), overdue)

        rollup = self.store.action_rollup(TENANT_A, at=T0)
        self.assertEqual(rollup, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'postmortem_count': 3,
            'action_count': 5,
            'done_count': 1,
            'undone_count': 4,
            'overdue_count': 2,
            'by_owner': [
                {'group_key': 'ops', 'label': 'Ops', 'action_count': 3,
                 'done_count': 0, 'undone_count': 3, 'overdue_count': 1},
                {'group_key': 'site', 'label': 'Site', 'action_count': 2,
                 'done_count': 1, 'undone_count': 1, 'overdue_count': 1},
            ],
            'by_postmortem': [
                {'postmortem_id': p1['postmortem_id'],
                 'incident_label': 'Alpha Incident', 'status': 'draft',
                 'action_count': 3, 'done_count': 1, 'undone_count': 2,
                 'overdue_count': 1},
                {'postmortem_id': p2['postmortem_id'],
                 'incident_label': 'Beta Incident', 'status': 'in_review',
                 'action_count': 2, 'done_count': 0, 'undone_count': 2,
                 'overdue_count': 1},
                {'postmortem_id': p3['postmortem_id'],
                 'incident_label': 'Alpha Incident', 'status': 'draft',
                 'action_count': 0, 'done_count': 0, 'undone_count': 0,
                 'overdue_count': 0},
            ],
        })
        self.assertEqual(
            self.store.overdue_action_rollup(TENANT_A, at=T4), {
                'tenant_id': TENANT_A,
                'evaluated_at': iso(T4),
                'evaluated_date': '2026-12-23',
                'postmortem_count': 3,
                'action_count': 5,
                'done_count': 1,
                'undone_count': 4,
                'overdue_count': 3,
                'by_owner': [
                    {'group_key': 'ops', 'label': 'Ops',
                     'action_count': 3, 'done_count': 0,
                     'undone_count': 3, 'overdue_count': 2},
                    {'group_key': 'site', 'label': 'Site',
                     'action_count': 2, 'done_count': 1,
                     'undone_count': 1, 'overdue_count': 1},
                ],
                'by_postmortem': [
                    {'postmortem_id': p1['postmortem_id'],
                     'incident_label': 'Alpha Incident', 'status': 'draft',
                     'action_count': 3, 'done_count': 1,
                     'undone_count': 2, 'overdue_count': 1},
                    {'postmortem_id': p2['postmortem_id'],
                     'incident_label': 'Beta Incident',
                     'status': 'in_review', 'action_count': 2,
                     'done_count': 0, 'undone_count': 2,
                     'overdue_count': 2},
                    {'postmortem_id': p3['postmortem_id'],
                     'incident_label': 'Alpha Incident', 'status': 'draft',
                     'action_count': 0, 'done_count': 0,
                     'undone_count': 0, 'overdue_count': 0},
                ],
            })
        draft_rollup = self.store.action_rollup(
            TENANT_A, status='draft', at=T0)
        self.assertEqual(draft_rollup['postmortem_count'], 2)
        self.assertEqual(draft_rollup['action_count'], 3)
        self.assertEqual(draft_rollup['done_count'], 1)
        self.assertEqual(draft_rollup['undone_count'], 2)
        self.assertEqual(draft_rollup['overdue_count'], 1)
        self.assertEqual(
            [group['group_key'] for group in draft_rollup['by_owner']],
            ['ops', 'site'])
        self.assertEqual(
            [item['postmortem_id'] for item in
             draft_rollup['by_postmortem']],
            [p1['postmortem_id'], p3['postmortem_id']])
        self.assertEqual(
            self.store.overdue_rollup(
                TENANT_A, severity_label='low', at=T0)['postmortem_count'],
            2)
        self.assertEqual(
            self.store.action_rollup(
                TENANT_A, incident_label='Beta Incident', at=T0)[
                    'postmortem_count'], 1)

        for kwargs in (
            {'status': 'bad'},
            {'status': SECRET_TEXT}, {'incident_label': ''},
            {'incident_label': SECRET_TEXT},
            {'incident_label': EMAIL_FIXTURE},
            {'severity_label': ''}, {'severity_label': SECRET_TEXT},
            {'severity_label': PHONE_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(list_postmortems=kwargs):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.store.list_postmortems(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'bad'}, {'status': SECRET_TEXT},
            {'incident_label': SECRET_TEXT},
            {'severity_label': EMAIL_FIXTURE},
            {'owner_label': ''}, {'owner_label': SECRET_TEXT},
            {'owner_label': PHONE_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'offset': -1}, {'offset': 100001}, {'offset': True},
        ):
            with self.subTest(overdue_actions=kwargs):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.store.overdue_actions(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'bad'}, {'status': SECRET_TEXT},
            {'incident_label': ''}, {'incident_label': SECRET_TEXT},
            {'severity_label': ''}, {'severity_label': URL_FIXTURE},
            {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': 'bad'}, {'at': SECRET_TEXT},
        ):
            with self.subTest(rollup=kwargs):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.store.action_rollup(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': 'bad'}, {'at': SECRET_TEXT},
        ):
            with self.subTest(at_kwargs=kwargs):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError) as caught:
                    self.store.get_postmortem(
                        TENANT_A, p1['postmortem_id'], **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_status_events_and_rollups(self):
        shared_id = pm.POSTMORTEM_ID_PREFIX + 'a' * 24
        b_only_id = pm.POSTMORTEM_ID_PREFIX + 'b' * 24
        a = self.create(
            postmortem_id=shared_id, at=T0, actor=ACTOR,
            incident_label='Shared Incident', severity_label='High',
            timeline_entries=[{'entry_label': 'A timeline entry'}],
            action_items=[{'owner_label': 'A Owner',
                           'due_label': '2026-12-20', 'done': False}])
        b = self.create(
            tenant=TENANT_B, postmortem_id=shared_id, at=T0, actor=ACTOR_B,
            incident_label='Shared Incident', severity_label='Low',
            timeline_entries=[{'entry_label': 'B timeline entry'}],
            action_items=[{'owner_label': 'B Owner',
                           'due_label': '2026-12-20', 'done': True}])
        b_only = self.create(
            tenant=TENANT_B, postmortem_id=b_only_id, at=T1, actor=ACTOR_B,
            incident_label='B Only Incident', severity_label='High',
            timeline_entries=[], action_items=[
                {'owner_label': 'B Owner', 'due_label': '2026-12-20',
                 'done': False}])
        self.assertEqual(a['postmortem_id'], shared_id)
        self.assertEqual(b['postmortem_id'], shared_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(
            self.store.get_postmortem(TENANT_A, shared_id, at=T0), a)
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, shared_id, at=T0), b)
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, b_only_id, at=T1), b_only)
        self.assertIsNone(self.store.get_postmortem(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_postmortem(
            TENANT_B, generated_id(1)))
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, at=T0)['items']], [shared_id])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_B, at=T0)['items']],
            [b_only_id, shared_id])

        a_review = self.store.submit_for_review(
            TENANT_A, shared_id, actor=ACTOR_B, at=T2)
        a_published = self.store.publish_postmortem(
            TENANT_A, shared_id, actor=ACTOR_B, at=T3)
        self.assertEqual(a_review['status'], 'in_review')
        self.assertEqual(a_published['status'], 'published')
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, shared_id, at=T0), b)
        b_only_review = self.store.submit_for_review(
            TENANT_B, b_only_id, actor=ACTOR, at=T3)
        self.assertEqual(b_only_review['status'], 'in_review')
        self.assertEqual(
            self.store.get_postmortem(TENANT_A, shared_id, at=T3),
            a_published)
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, shared_id, at=T0), b)
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, b_only_id, at=T3),
            b_only_review)

        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, at=T3)['items']], [shared_id])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_B, at=T3)['items']], [b_only_id, shared_id])
        self.assertEqual(
            self.store.list_postmortems(
                TENANT_A, severity_label='Low', at=T3),
            {'items': [], 'count': 0, 'evaluated_at': iso(T3),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_B, severity_label='High', at=T3)['items']],
            [b_only_id])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_A, incident_label='Shared Incident', at=T3)[
                    'items']], [shared_id])
        self.assertEqual(
            [item['postmortem_id'] for item in self.store.list_postmortems(
                TENANT_B, incident_label='Shared Incident', at=T3)[
                    'items']], [shared_id])

        overdue_a = self.store.overdue_actions(TENANT_A, at=T3)
        overdue_b = self.store.overdue_actions(TENANT_B, at=T3)
        self.assertEqual(
            [item['postmortem_id'] for item in overdue_a['items']],
            [shared_id])
        self.assertEqual(overdue_a['items'][0]['owner_label'], 'A Owner')
        self.assertEqual(
            [item['postmortem_id'] for item in overdue_b['items']],
            [b_only_id])
        self.assertEqual(overdue_b['items'][0]['owner_label'], 'B Owner')
        rollup_a = self.store.action_rollup(TENANT_A, at=T3)
        rollup_b = self.store.action_rollup(TENANT_B, at=T3)
        self.assertEqual(rollup_a['postmortem_count'], 1)
        self.assertEqual(rollup_a['action_count'], 1)
        self.assertEqual(rollup_a['done_count'], 0)
        self.assertEqual(rollup_a['overdue_count'], 1)
        self.assertEqual(rollup_b['postmortem_count'], 2)
        self.assertEqual(rollup_b['action_count'], 2)
        self.assertEqual(rollup_b['done_count'], 1)
        self.assertEqual(rollup_b['undone_count'], 1)
        self.assertEqual(rollup_b['overdue_count'], 1)
        self.assertEqual(len(rollup_b['by_owner']), 1)
        self.assertEqual(rollup_b['by_owner'][0]['action_count'], 2)
        self.assertEqual(rollup_b['by_owner'][0]['done_count'], 1)

        events_a = self.store.list_events(TENANT_A)
        events_b = self.store.list_events(TENANT_B)
        self.assertEqual(len(events_a), 3)
        self.assertEqual(len(events_b), 3)
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B, TENANT_B])
        self.assertEqual(events_a[1]['detail'], {
            'from_status': 'draft', 'to_status': 'in_review',
            'revision': 2,
        })
        self.assertEqual(events_b[2]['detail'], {
            'from_status': 'draft', 'to_status': 'in_review',
            'revision': 2,
        })
        self.assertEqual(
            self.store.list_events(TENANT_A, shared_id), events_a)
        self.assertEqual(
            self.store.list_events(TENANT_B, shared_id),
            [events_b[0]])
        self.assertEqual(
            self.store.list_events(TENANT_A, b_only_id), [])

        with self.assertRaises(
                pm.IncidentPostmortemNotFoundError) as caught:
            self.store.set_status(TENANT_A, b_only_id, 'published', at=T3)
        self.assertEqual(str(caught.exception),
                         'Incident postmortem not found')
        self.assertEqual(self.store.get_postmortem(
            TENANT_B, b_only_id, at=T3), b_only_review)

        before_a = self.store.list_postmortems(TENANT_A, limit=500, at=T3)
        before_events_a = self.store.list_events(TENANT_A, limit=500)
        with self.assertRaises(
                pm.IncidentPostmortemConflictError) as caught:
            self.create(postmortem_id=shared_id, at=T3)
        self.assertEqual(str(caught.exception),
                         'Incident postmortem already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code,
                         'incident_postmortem_conflict')
        self.assertEqual(
            self.store.list_postmortems(TENANT_A, limit=500, at=T3),
            before_a)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events_a)
        self.assertEqual(
            self.store.get_postmortem(TENANT_A, shared_id, at=T3),
            a_published)
        self.assertEqual(
            self.store.get_postmortem(TENANT_B, shared_id, at=T0), b)

    def test_private_sqlite_perms_persistence_triggers_schema_ast_guard(self):
        first = self.create(at=T0, actor=ACTOR)
        second = self.create(
            incident_label='Second Incident', severity_label='Low',
            timeline_entries=[], action_items=[], at=T1, actor=SECRET_TEXT)
        third = self.create(
            incident_label='Third Incident', severity_label='Low',
            timeline_entries=[], action_items=[], at=T2, actor=EMAIL_FIXTURE)
        fourth = self.create(
            incident_label='Fourth Incident', severity_label='Low',
            timeline_entries=[], action_items=[], at=T3, actor=PHONE_FIXTURE)
        self.store.submit_for_review(
            TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T4)
        first_published = self.store.publish_postmortem(
            TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T5)
        self.assertEqual(second['created_by'], pm.REDACTED)
        self.assertEqual(third['created_by'], pm.REDACTED)
        self.assertEqual(fourth['created_by'], pm.REDACTED)
        self.assertEqual(first_published['status'], 'published')
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 6)
        self.assertEqual(
            [event['actor'] for event in history],
            [ACTOR, pm.REDACTED, pm.REDACTED, pm.REDACTED,
             ACTOR_B, ACTOR_B])
        listed = self.store.list_postmortems(TENANT_A, limit=500, at=T5)
        self.assertEqual(listed['count'], 4)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)
        self.assertNotIn(PHONE_FIXTURE.encode(), raw)

        reopened = pm.PilotIncidentPostmortemRegistry(
            self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_postmortem(
                TENANT_A, first['postmortem_id'], at=T5),
            first_published)
        self.assertEqual(
            reopened.get_postmortem(
                TENANT_A, second['postmortem_id'], at=T1), second)
        self.assertEqual(
            reopened.get_postmortem(
                TENANT_A, third['postmortem_id'], at=T2), third)
        self.assertEqual(
            reopened.get_postmortem(
                TENANT_A, fourth['postmortem_id'], at=T3), fourth)
        self.assertEqual(
            reopened.list_postmortems(TENANT_A, limit=500, at=T5), listed)
        self.assertEqual(reopened.list_events(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {
                pm.POSTMORTEMS_TABLE, pm.TIMELINE_TABLE,
                pm.ACTIONS_TABLE, pm.EVENTS_TABLE,
            })
            trigger_names = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertEqual(trigger_names, {
                'trg_pilot_incident_postmortems_no_delete',
                'trg_pilot_incident_postmortems_immutable',
                'trg_pilot_incident_postmortem_timeline_no_update',
                'trg_pilot_incident_postmortem_timeline_no_delete',
                'trg_pilot_incident_postmortem_actions_no_update',
                'trg_pilot_incident_postmortem_actions_no_delete',
                'trg_pilot_incident_postmortem_events_no_update',
                'trg_pilot_incident_postmortem_events_no_delete',
            })
            postmortem_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pm.POSTMORTEMS_TABLE})')}
            timeline_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pm.TIMELINE_TABLE})')}
            action_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pm.ACTIONS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pm.EVENTS_TABLE})')}
            self.assertEqual(postmortem_columns, {
                'tenant_id', 'postmortem_id', 'incident_label',
                'incident_key', 'severity_label', 'severity_key', 'status',
                'created_at', 'created_by', 'updated_at', 'updated_by',
                'status_changed_at', 'in_review_at', 'published_at',
                'revision',
            })
            self.assertEqual(timeline_columns, {
                'tenant_id', 'postmortem_id', 'entry_index', 'entry_label',
                'occurred_at', 'created_at',
            })
            self.assertEqual(action_columns, {
                'tenant_id', 'postmortem_id', 'action_index', 'action_label',
                'owner_label', 'owner_key', 'due_label', 'done',
                'created_at',
            })
            self.assertEqual(event_columns, {
                'event_id', 'tenant_id', 'postmortem_id', 'action', 'actor',
                'at', 'detail',
            })
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'certificate', 'cert', 'private_key',
                'metadata_url', 'raw_incident',
            }
            self.assertFalse(
                (postmortem_columns | timeline_columns | action_columns
                 | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {pm.POSTMORTEMS_TABLE}'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 (TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET incident_label=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('Tampered', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET incident_key=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('tampered', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET severity_label=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('Tampered', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET created_by=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('Tampered', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('in_review', TENANT_A, second['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET revision=revision+1'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 (TENANT_A, second['postmortem_id'])),
                (f'UPDATE {pm.POSTMORTEMS_TABLE} SET in_review_at=?'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  second['postmortem_id'])),
                (f'UPDATE {pm.TIMELINE_TABLE} SET entry_label=?'
                 ' WHERE tenant_id=? AND postmortem_id=? AND entry_index=1',
                 ('Tampered', TENANT_A, first['postmortem_id'])),
                (f'DELETE FROM {pm.TIMELINE_TABLE}'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 (TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.ACTIONS_TABLE} SET owner_label=?'
                 ' WHERE tenant_id=? AND postmortem_id=? AND action_index=1',
                 ('Tampered', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.ACTIONS_TABLE} SET due_label=?'
                 ' WHERE tenant_id=? AND postmortem_id=? AND action_index=1',
                 ('2030-01-01', TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.ACTIONS_TABLE} SET done=1-done'
                 ' WHERE tenant_id=? AND postmortem_id=? AND action_index=1',
                 (TENANT_A, first['postmortem_id'])),
                (f'DELETE FROM {pm.ACTIONS_TABLE}'
                 ' WHERE tenant_id=? AND postmortem_id=?',
                 (TENANT_A, first['postmortem_id'])),
                (f'UPDATE {pm.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'UPDATE {pm.EVENTS_TABLE} SET detail=? WHERE event_id=1',
                 ('{}',)),
                (f'DELETE FROM {pm.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.list_postmortems(TENANT_A, limit=500, at=T5), listed)
        self.assertEqual(reopened.list_events(TENANT_A), history)
        self.assertEqual(
            reopened.get_postmortem(
                TENANT_A, first['postmortem_id'], at=T5),
            first_published)

        source = Path(pm.__file__).read_text(encoding='utf-8')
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
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '.tenant_auth',
        })
        for forbidden_module in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_module, imports)
        self.assertEqual(pm.POSTMORTEMS_TABLE,
                         'pilot_incident_postmortems')
        self.assertEqual(pm.TIMELINE_TABLE,
                         'pilot_incident_postmortem_timeline')
        self.assertEqual(pm.ACTIONS_TABLE,
                         'pilot_incident_postmortem_actions')
        self.assertEqual(pm.EVENTS_TABLE,
                         'pilot_incident_postmortem_events')
        self.assertEqual(pm.POSTMORTEM_ID_PREFIX, 'ipm_')
        self.assertEqual(pm.POSTMORTEM_ID_PATTERN,
                         r'^ipm_[0-9a-f]{24}$')
        self.assertEqual(pm.STATUSES,
                         ('draft', 'in_review', 'published'))
        self.assertEqual(pm.LEGAL_TRANSITIONS, {
            'draft': ('in_review',),
            'in_review': ('draft', 'published'),
            'published': (),
        })
        self.assertEqual(pm.EVENT_ACTIONS,
                         ('created', 'status_changed'))
        self.assertEqual(pm.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(pm.DEFAULT_MAX_POSTMORTEMS_PER_TENANT, 1000)
        self.assertEqual(pm.HARD_MAX_POSTMORTEMS_PER_TENANT, 5000)
        self.assertEqual(pm.MAX_TENANT_ID_LENGTH, 200)
        self.assertEqual(pm.MAX_LABEL_CHARS, 160)
        self.assertEqual(pm.MAX_TIMELINE_ENTRIES, 200)
        self.assertEqual(pm.MAX_ACTION_ITEMS, 200)
        self.assertEqual(pm.MAX_ACTOR_CHARS, 254)
        self.assertEqual(pm.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(pm.MAX_LIST_LIMIT, 500)
        self.assertEqual(pm.MAX_LIST_OFFSET, 100000)
        self.assertEqual(pm.ID_ALLOCATION_ATTEMPTS, 8)
        self.assertEqual(pm.REDACTED, '[REDACTED]')
        self.assertIn('synthetic incident postmortem',
                      pm.POSTMORTEM_NOTICE.lower())
        self.assertIn('not a real incident',
                      pm.POSTMORTEM_NOTICE.lower())
        self.assertEqual(pm.IncidentPostmortemStorageError.status, 503)
        self.assertEqual(pm.IncidentPostmortemStorageError.code,
                         'incident_postmortem_storage_unavailable')
        self.assertEqual(pm.IncidentPostmortemLimitError.status, 409)
        self.assertEqual(pm.IncidentPostmortemLimitError.code,
                         'incident_postmortem_limit')
        self.assertEqual(pm.IncidentPostmortemConflictError.status, 409)
        self.assertEqual(pm.IncidentPostmortemConflictError.code,
                         'incident_postmortem_conflict')
        self.assertEqual(pm.IncidentPostmortemStateError.status, 409)
        self.assertEqual(pm.IncidentPostmortemStateError.code,
                         'incident_postmortem_state_error')
        self.assertEqual(pm.IncidentPostmortemNotFoundError.status, 404)
        self.assertEqual(pm.IncidentPostmortemNotFoundError.code,
                         'incident_postmortem_not_found')
        self.assertEqual(pm.IncidentPostmortemValidationError.status, 422)
        self.assertEqual(pm.IncidentPostmortemValidationError.code,
                         'incident_postmortem_validation_error')
        self.assertIs(pm.IncidentPostmortemRegistry,
                      pm.PilotIncidentPostmortemRegistry)
        self.assertIs(pm.PilotIncidentPostmortemStore,
                      pm.PilotIncidentPostmortemRegistry)
        self.assertIs(pm.IncidentPostmortemStore,
                      pm.PilotIncidentPostmortemRegistry)

    def test_clock_ids_quota_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_postmortems_per_tenant': 0},
            {'max_postmortems_per_tenant': 5001},
            {'max_postmortems_per_tenant': True},
            {'max_postmortems_per_tenant': '10'},
            {'max_postmortems_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(
                        pm.IncidentPostmortemValidationError):
                    pm.PilotIncidentPostmortemRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with pm.PilotIncidentPostmortemRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(
                        store=clock_store, incident_label='Clock Incident',
                        timeline_entries=[], action_items=[], actor=None)
                    self.assertEqual(made['postmortem_id'], generated_id(1))
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['updated_at'], iso(T0))
                    self.assertEqual(made['status_changed_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(made['created_by'], 'system')
                    self.assertEqual(
                        clock_store.list_events(TENANT_A)[0]['at'], iso(T0))

        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, incident_label='Aware Incident',
                timeline_entries=[], action_items=[],
                at=T0 + timedelta(hours=2))
            offset = self.create(
                store=at_store, incident_label='Offset Incident',
                timeline_entries=[], action_items=[],
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, incident_label='Epoch Incident',
                timeline_entries=[], action_items=[],
                at=datetime(2027, 1, 1, 0, 0, tzinfo=UTC).timestamp())
            offset_action = self.create(
                store=at_store, incident_label='Offset Action Incident',
                timeline_entries=[], action_items=[
                    {'owner_label': 'Owner', 'due_label': '2026-12-22',
                     'done': False}],
                at='2026-12-22T12:30:00+02:00')
            self.assertEqual(aware['created_at'],
                             iso(T0 + timedelta(hours=2)))
            self.assertEqual(aware['evaluated_at'],
                             iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30,
                                          tzinfo=UTC)))
            self.assertEqual(offset['evaluated_at'],
                             iso(datetime(2026, 12, 22, 10, 30,
                                          tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2027, 1, 1, 0, 0, tzinfo=UTC)))
            self.assertEqual(offset_action['evaluated_date'], '2026-12-22')
            self.assertEqual(
                offset_action['action_items'][0]['days_until_due'], 0)
            self.assertFalse(
                offset_action['action_items'][0]['is_overdue'])

        bad_clock = pm.PilotIncidentPostmortemRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(
                pm.IncidentPostmortemValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(
            str(caught.exception),
            'Incident postmortem registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(bad_clock.list_events(TENANT_A), [])

        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)),
        ):
            gen_store = pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(
                    pm.IncidentPostmortemValidationError) as caught:
                self.create(store=gen_store)
            self.assertEqual(
                str(caught.exception),
                'Incident postmortem id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(
                gen_store.list_postmortems(TENANT_A)['items'], [])
            self.assertEqual(gen_store.list_events(TENANT_A), [])

        seen_prefixes = []

        def prefix_generator(prefix):
            seen_prefixes.append(prefix)
            return prefix + 'b' * 24

        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=prefix_generator) as prefix_store:
            prefixed = self.create(store=prefix_store)
        self.assertEqual(seen_prefixes, [pm.POSTMORTEM_ID_PREFIX])
        self.assertEqual(
            prefixed['postmortem_id'], pm.POSTMORTEM_ID_PREFIX + 'b' * 24)

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return pm.POSTMORTEM_ID_PREFIX + 'a' * 24

        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first_collision = self.create(store=collision)
            self.assertEqual(
                first_collision['postmortem_id'],
                pm.POSTMORTEM_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(
                    pm.IncidentPostmortemStorageError) as caught:
                self.create(store=collision)
            self.assertEqual(
                str(caught.exception),
                'Could not allocate incident postmortem id')
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(caught.exception.code,
                             'incident_postmortem_storage_unavailable')
            self.assertEqual(
                calls[0], calls_before + pm.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                collision.list_postmortems(TENANT_A)['count'], 1)
            self.assertEqual(len(collision.list_events(TENANT_A)), 1)

        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_postmortems_per_tenant=2) as quota:
            q1 = self.create(store=quota, incident_label='Quota One')
            q2 = self.create(store=quota, incident_label='Quota Two')
            with self.assertRaises(
                    pm.IncidentPostmortemLimitError) as caught:
                self.create(store=quota, incident_label='Quota Three')
            self.assertEqual(
                str(caught.exception),
                'Incident postmortem limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code,
                             'incident_postmortem_limit')
            self.assertEqual(
                [item['postmortem_id'] for item in quota.list_postmortems(
                    TENANT_A)['items']],
                [q1['postmortem_id'], q2['postmortem_id']])
            self.assertEqual(len(quota.list_events(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota,
                incident_label='Quota Tenant B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(other['postmortem_id'], generated_id(3))
            self.assertEqual(
                quota.list_postmortems(TENANT_B)['count'], 1)
            self.assertEqual(len(quota.list_events(TENANT_B)), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        for bad_path in (bad_dir, None, ''):
            with self.subTest(bad_path=bad_path):
                with self.assertRaises(
                        pm.IncidentPostmortemStorageError) as caught:
                    pm.PilotIncidentPostmortemRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Incident postmortem registry storage unavailable')
                self.assertNotIn(self.tmp.name, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(
                pm.IncidentPostmortemStorageError) as caught:
            pm.PilotIncidentPostmortemRegistry(link_path)
        self.assertEqual(
            str(caught.exception),
            'Incident postmortem registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(real_path.read_bytes(), b'')

        closed = pm.PilotIncidentPostmortemRegistry(
            ':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_postmortem(TENANT_A, generated_id(1)),
            lambda: closed.list_postmortems(TENANT_A),
            lambda: closed.overdue_actions(TENANT_A),
            lambda: closed.action_rollup(TENANT_A),
            lambda: closed.list_events(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'in_review'),
            lambda: closed.submit_for_review(TENANT_A, generated_id(1)),
            lambda: closed.return_to_draft(TENANT_A, generated_id(1)),
            lambda: closed.publish_postmortem(
                TENANT_A, generated_id(1)),
        ):
            with self.assertRaises(
                    pm.IncidentPostmortemStorageError) as caught:
                action()
            self.assertEqual(
                str(caught.exception),
                'Incident postmortem registry storage unavailable')
        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            made_ctx = self.create(store=ctx_store)
            self.assertEqual(made_ctx['postmortem_id'], generated_id(1))
        with self.assertRaises(pm.IncidentPostmortemStorageError):
            ctx_store.list_postmortems(TENANT_A)

        lock = threading.Lock()
        counter = [0]

        def thread_safe_generator(prefix):
            with lock:
                counter[0] += 1
                return prefix + format(counter[0], '024x')

        with pm.PilotIncidentPostmortemRegistry(
                ':memory:', now=lambda: T0,
                id_generator=thread_safe_generator) as concurrent:
            def worker(index):
                return concurrent.create_postmortem(
                    TENANT_A,
                    incident_label=f'Synthetic Incident {index}',
                    severity_label='High',
                    timeline_entries=[],
                    action_items=[{'owner_label': f'Owner {index}',
                                   'due_label': '2026-12-20',
                                   'done': False}],
                    actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['postmortem_id'] for result in results}), 6)
            self.assertTrue(all(
                result['postmortem_id'].startswith(
                    pm.POSTMORTEM_ID_PREFIX)
                for result in results))
            self.assertEqual(
                concurrent.list_postmortems(TENANT_A, limit=500)['count'],
                6)
            self.assertEqual(
                len(concurrent.list_events(TENANT_A, limit=500)), 6)

    def test_determinism_no_external_calls_no_real_incident_or_pii(self):
        marker = Path(self.tmp.name) / 'synthetic-a461-target.txt'
        marker.write_text('SYNTHETIC-A461-NO-EXTERNAL-CALLS',
                          encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, incident_label='Deterministic Incident',
                severity_label='High', at=T0, actor=ACTOR)
            review = store.submit_for_review(
                TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T1)
            published = store.publish_postmortem(
                TENANT_A, first['postmortem_id'], actor=ACTOR_B, at=T2)
            second = self.create(
                store=store, incident_label='Second Deterministic Incident',
                severity_label='Low',
                timeline_entries=['Second timeline label'],
                action_items=[{'owner_label': 'Synthetic QA',
                               'due_label': '2026-12-20',
                               'done': False}],
                at=T2, actor=SECRET_TEXT)
            return (
                first, review, published, second,
                store.list_postmortems(TENANT_A, at=T2),
                store.overdue_actions(TENANT_A, at=T2),
                store.action_rollup(TENANT_A, at=T2),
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
            with pm.PilotIncidentPostmortemRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 pm.PilotIncidentPostmortemRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            (first, review, published, second, listed, overdue,
             rollup, events) = result_one
            self.assertEqual(first['postmortem_id'], generated_id(1))
            self.assertEqual(second['postmortem_id'], generated_id(2))
            self.assertEqual(first['status'], 'draft')
            self.assertEqual(review['status'], 'in_review')
            self.assertEqual(published['status'], 'published')
            self.assertEqual(published['revision'], 3)
            self.assertEqual(published['in_review_at'], iso(T1))
            self.assertEqual(published['published_at'], iso(T2))
            self.assertEqual(second['created_by'], pm.REDACTED)
            self.assertEqual(listed['items'], [second, published])
            self.assertEqual(overdue['count'], 2)
            self.assertEqual(
                [item['postmortem_id'] for item in overdue['items']],
                [generated_id(1), generated_id(2)])
            self.assertEqual(rollup['postmortem_count'], 2)
            self.assertEqual(rollup['action_count'], 5)
            self.assertEqual(rollup['done_count'], 1)
            self.assertEqual(rollup['undone_count'], 4)
            self.assertEqual(rollup['overdue_count'], 2)
            self.assertEqual(
                [group['group_key'] for group in rollup['by_owner']],
                ['synthetic ops lead', 'synthetic qa',
                 'synthetic site lead'])
            self.assertEqual(len(events), 4)
            self.assertEqual(
                [event['action'] for event in events],
                ['created', 'status_changed', 'status_changed', 'created'])
            self.assertEqual(events[3]['actor'], pm.REDACTED)
            for record in (first, review, published, second):
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['real_incident_claimed'])
                self.assertFalse(record['real_customer_claimed'])
                self.assertFalse(record['pii_fields_stored'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['record_source'],
                                 'caller_supplied_synthetic')
                self.assertEqual(record['notice'], pm.POSTMORTEM_NOTICE)
            blob = json.dumps(
                result_one, allow_nan=False, ensure_ascii=False)
            self.assertNotIn(SECRET_MARKER, blob)
            self.assertNotIn(EMAIL_FIXTURE, blob)
            self.assertNotIn(PHONE_FIXTURE, blob)
            self.assertNotIn(URL_FIXTURE, blob)
            self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(
            marker.read_text(encoding='utf-8'),
            'SYNTHETIC-A461-NO-EXTERNAL-CALLS')


if __name__ == '__main__':
    unittest.main()

"""A503 deterministic synthetic tests for tenant supplier ETA/docket chaser.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic labels only. No real suppliers, customers, contact details, email,
network, sending, provider, deployment or external calls. Proves ETA/docket
chase queue timers, due/overdue escalation evaluation, human-approved manual
draft metadata (never sent), response/ETA recording, exception states, strict
tenant isolation, append-only audit and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_supplier_chaser as ch

T0 = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a503_alpha'
TENANT_B = 'ten_a503_bravo'
SECRET_MARKER = 'SYNTHETIC-A503-SECRET-MARKER-4f9a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
SUPPLIER_A = 'sup_' + 'a' * 24
SUPPLIER_B = 'sup_' + 'b' * 24
CHASE_A = 'chs_' + 'a' * 24
CHASE_B = 'chs_' + 'b' * 24
DRAFT_A = 'drf_' + 'a' * 24
CHASE_KEYS = {
    'chase_id', 'tenant_id', 'supplier_id', 'supplier_label',
    'docket_reference', 'subject_label', 'initial_eta_at', 'latest_eta_at',
    'chase_due_at', 'escalation_due_at', 'status', 'is_open', 'is_escalated',
    'is_responded', 'is_exception', 'is_closed', 'is_cancelled',
    'exception_code', 'exception_note', 'last_response_status',
    'latest_response_id', 'has_response', 'response_recorded_at',
    'response_recorded_by', 'escalated_at', 'escalated_by', 'closed_at',
    'closed_by', 'cancelled_at', 'cancelled_by', 'revision', 'created_by',
    'created_at', 'updated_by', 'updated_at', 'evaluated_at', 'timer_state',
    'is_chase_due', 'is_escalation_overdue', 'minutes_until_chase_due',
    'minutes_until_escalation_due', 'draft_approval_only', 'sending_enabled',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'chase_id', 'action', 'actor', 'at', 'detail',
}
DRAFT_KEYS = {
    'draft_id', 'tenant_id', 'chase_id', 'status', 'body', 'human_approved',
    'rejected', 'created_by', 'created_at', 'reviewed_by', 'reviewed_at',
    'requires_human_approval', 'sent', 'external_calls',
}
RESPONSE_KEYS = {
    'response_id', 'tenant_id', 'chase_id', 'response_status', 'eta_at',
    'note', 'actor', 'at', 'idempotency_key',
}
FORBIDDEN_IMPORTS = {
    'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx', 'smtplib',
    'email', 'ftplib', 'telnetlib', 'subprocess', 'asyncio', 'xmlrpc',
    'websocket', 'aiohttp',
}


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


class DeterministicIds:
    def __init__(self, *, prefix_min=None):
        self.counters = {}
        self.prefix_min = prefix_min or {}

    def __call__(self, prefix):
        start = self.prefix_min.get(prefix, 1)
        value = self.counters.get(prefix, start)
        self.counters[prefix] = value + 1
        return prefix + format(value, '024x')


def valid_chase_args(**overrides):
    value = {
        'supplier_id': SUPPLIER_A,
        'supplier_label': '  Synthetic Supplier Alpha  ',
        'docket_reference': '  SYN-DOCKET-0001  ',
        'subject_label': '  Synthetic Load 0001  ',
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner',
    }
    value.update(overrides)
    return value


class SupplierChaserTests(unittest.TestCase):

    def test_chase_timers_queue_and_validation(self):
        clock = MutableClock(T0)
        with ch.PilotSupplierChaserStore(
                ':memory:', now=clock,
                id_generator=DeterministicIds()) as store:
            first = store.create_chase(
                TENANT_A, chase_due_at=T0 + timedelta(hours=2),
                escalation_due_at=T0 + timedelta(hours=6),
                **{key: value for key, value in valid_chase_args().items()
                   if key not in ('chase_due_at', 'escalation_due_at')})
            self.assertEqual(set(first['chase']), CHASE_KEYS)
            self.assertEqual(set(first['event']), EVENT_KEYS)
            chase_a = first['chase']
            self.assertEqual(first['event']['action'], 'chase_created')
            self.assertEqual(chase_a['status'], 'open')
            self.assertEqual(chase_a['supplier_label'],
                             'Synthetic Supplier Alpha')
            self.assertEqual(chase_a['docket_reference'], 'SYN-DOCKET-0001')
            self.assertEqual(chase_a['subject_label'], 'Synthetic Load 0001')
            self.assertEqual(chase_a['timer_state'], 'scheduled')
            self.assertFalse(chase_a['is_chase_due'])
            self.assertFalse(chase_a['is_escalation_overdue'])
            self.assertEqual(chase_a['minutes_until_chase_due'], 120)
            self.assertEqual(chase_a['minutes_until_escalation_due'], 360)
            self.assertEqual(chase_a['external_calls'], 0)
            self.assertFalse(chase_a['sending_enabled'])
            self.assertTrue(chase_a['draft_approval_only'])

            second = store.create_chase(
                TENANT_A, **valid_chase_args(
                    supplier_id=SUPPLIER_B,
                    supplier_label='Synthetic Supplier Beta',
                    docket_reference='SYN-DOCKET-0002',
                    subject_label='Synthetic Load 0002',
                    chase_due_at=T0 + timedelta(minutes=30),
                    escalation_due_at=T0 + timedelta(minutes=90),
                    eta_at=None))
            chase_b = second['chase']
            self.assertIsNone(chase_b['initial_eta_at'])

            queue = store.chase_queue(TENANT_A, at=T0 + timedelta(minutes=10))
            self.assertEqual(
                [item['chase_id'] for item in queue['items']],
                [chase_b['chase_id'], chase_a['chase_id']])
            self.assertEqual(queue['count'], 2)
            self.assertEqual(queue['evaluated_at'],
                             iso(T0 + timedelta(minutes=10)))
            self.assertEqual(
                store.due_chases(
                    TENANT_A, at=T0 + timedelta(minutes=10))['count'], 0)
            self.assertEqual(
                store.overdue_escalations(
                    TENANT_A, at=T0 + timedelta(minutes=10))['count'], 0)
            before_events = store.list_events(TENANT_A)['items']

            at_chase_due = T0 + timedelta(minutes=30)
            due = store.due_chases(TENANT_A, at=at_chase_due)
            self.assertEqual(due['count'], 1)
            self.assertEqual(due['items'][0]['chase_id'], chase_b['chase_id'])
            self.assertEqual(due['items'][0]['timer_state'], 'due')
            self.assertTrue(due['items'][0]['is_chase_due'])
            self.assertFalse(due['items'][0]['is_escalation_overdue'])
            self.assertEqual(due['items'][0]['minutes_until_chase_due'], 0)
            self.assertEqual(
                due['items'][0]['minutes_until_escalation_due'], 60)
            self.assertEqual(
                store.overdue_escalations(TENANT_A, at=at_chase_due)['count'],
                0)

            at_escalation = T0 + timedelta(minutes=90)
            overdue = store.overdue_escalations(TENANT_A, at=at_escalation)
            self.assertEqual(overdue['count'], 1)
            self.assertEqual(
                overdue['items'][0]['chase_id'], chase_b['chase_id'])
            self.assertEqual(overdue['items'][0]['timer_state'], 'overdue')
            self.assertTrue(overdue['items'][0]['is_chase_due'])
            self.assertTrue(overdue['items'][0]['is_escalation_overdue'])
            self.assertEqual(
                overdue['items'][0]['minutes_until_escalation_due'], 0)
            self.assertEqual(
                store.due_chases(TENANT_A, at=at_escalation)['count'], 1)
            self.assertEqual(
                store.list_events(TENANT_A)['items'], before_events)

            summary = store.status_summary(
                TENANT_A, at=T0 + timedelta(hours=5))
            self.assertEqual(summary['total'], 2)
            self.assertEqual(summary['open'], 2)
            self.assertEqual(summary['scheduled'], 0)
            self.assertEqual(summary['due'], 1)
            self.assertEqual(summary['overdue'], 1)
            filtered = store.list_chases(
                TENANT_A, timer_state='overdue',
                at=T0 + timedelta(hours=5))
            self.assertEqual(filtered['count'], 1)
            self.assertEqual(filtered['items'][0]['chase_id'],
                             chase_b['chase_id'])
            self.assertIsNone(store.get_chase(TENANT_A, 'chs_' + 'f' * 24))

            event_count = len(store.list_events(TENANT_A)['items'])
            bad_cases = [
                dict(chase_due_at='2026-12-23T02:00:00'),
                dict(chase_due_at='not-a-time'),
                dict(escalation_due_at=T0 + timedelta(hours=1)),
                dict(supplier_id='not-a-supplier-id'),
                dict(docket_reference='bad\x00docket'),
                dict(docket_reference=SECRET_ASSIGNMENT),
                dict(subject_label='   '),
                dict(eta_at=T0.replace(tzinfo=None)),
                dict(actor=123),
                dict(unexpected_email='x@example.invalid'),
            ]
            for overrides in bad_cases:
                args = valid_chase_args(**overrides)
                with self.assertRaises(ch.SupplierChaserError) as ctx:
                    store.create_chase(TENANT_A, **args)
                message = str(ctx.exception)
                self.assertNotIn(SECRET_MARKER, message)
                self.assertNotIn('x@example.invalid', message)
                self.assertNotIn('not-a-supplier-id', message)
            self.assertEqual(len(store.list_events(TENANT_A)['items']),
                             event_count)

            with self.assertRaises(ch.SupplierChaserConflictError):
                store.create_chase(
                    TENANT_A, chase_id=chase_a['chase_id'],
                    **valid_chase_args())
            self.assertEqual(len(store.list_events(TENANT_A)['items']),
                             event_count)

            with ch.PilotSupplierChaserStore(
                    ':memory:', now=lambda: T0,
                    max_chases_per_tenant=1) as limited:
                limited.create_chase(TENANT_A, **valid_chase_args())
                with self.assertRaises(ch.SupplierChaserLimitError):
                    limited.create_chase(TENANT_A, **valid_chase_args(
                        supplier_label='Synthetic Supplier Two'))
                self.assertEqual(
                    len(limited.list_events(TENANT_A)['items']), 1)

            with self.assertRaises(ch.SupplierChaserValidationError):
                store.list_chases(TENANT_A, status='bad')
            with self.assertRaises(ch.SupplierChaserValidationError):
                store.list_chases(TENANT_A, limit=0)
            with self.assertRaises(ch.SupplierChaserValidationError):
                store.list_chases(TENANT_A, offset=-1)
            with self.assertRaises(ch.SupplierChaserSecretError):
                store.list_chases('tenant-' + SECRET_ASSIGNMENT)

            store.close()
            with self.assertRaises(ch.SupplierChaserStorageError):
                store.chase_queue(TENANT_A)
            with self.assertRaises(ch.SupplierChaserStorageError):
                store.create_chase(TENANT_A, **valid_chase_args())

        with self.assertRaises(ch.SupplierChaserError):
            ch.PilotSupplierChaserStore(
                ':memory:', now=lambda: datetime(2026, 1, 1)).create_chase(
                    TENANT_A, **valid_chase_args())
        with self.assertRaises(ch.SupplierChaserValidationError):
            ch.PilotSupplierChaserStore(':memory:', max_chases_per_tenant=0)
        with self.assertRaises(ch.SupplierChaserValidationError):
            ch.PilotSupplierChaserStore(':memory:', max_chases_per_tenant=True)

    def test_drafts_require_human_approval_and_never_send(self):
        clock = MutableClock(T0)
        with ch.PilotSupplierChaserStore(
                ':memory:', now=clock,
                id_generator=DeterministicIds()) as store:
            chase = store.create_chase(
                TENANT_A, **valid_chase_args())['chase']
            chase_id = chase['chase_id']
            created = store.create_draft(
                TENANT_A, chase_id,
                body='  Synthetic chase line 1\n\tline 2  ',
                actor='synthetic-drafter')
            draft = created['draft']
            self.assertEqual(set(draft), DRAFT_KEYS)
            self.assertEqual(draft['status'], 'pending_approval')
            self.assertFalse(draft['human_approved'])
            self.assertFalse(draft['rejected'])
            self.assertTrue(draft['requires_human_approval'])
            self.assertFalse(draft['sent'])
            self.assertEqual(draft['external_calls'], 0)
            self.assertEqual(draft['body'],
                             'Synthetic chase line 1\n\tline 2')
            self.assertEqual(created['event']['action'], 'draft_created')
            self.assertFalse(hasattr(store, 'send_draft'))
            self.assertFalse(hasattr(store, 'send_message'))
            self.assertFalse(hasattr(store, 'deliver_message'))

            events_before = store.list_events(TENANT_A)['items']
            for bad_reviewer in (None, '', '   ', 'system', 'SYSTEM'):
                with self.assertRaises(ch.SupplierChaserValidationError):
                    store.approve_draft(
                        TENANT_A, draft['draft_id'],
                        approved_by=bad_reviewer)
            with self.assertRaises(ch.SupplierChaserSecretError):
                store.approve_draft(
                    TENANT_A, draft['draft_id'],
                    approved_by='human-' + SECRET_ASSIGNMENT)
            self.assertEqual(store.get_draft(
                TENANT_A, draft['draft_id'])['status'], 'pending_approval')
            self.assertEqual(store.list_events(TENANT_A)['items'],
                             events_before)

            approved = store.approve_draft(
                TENANT_A, draft['draft_id'],
                approved_by=' synthetic-reviewer@example.invalid ',
                at=T0 + timedelta(minutes=5))
            self.assertTrue(approved['changed'])
            self.assertEqual(approved['draft']['status'], 'approved')
            self.assertTrue(approved['draft']['human_approved'])
            self.assertEqual(approved['draft']['reviewed_by'],
                             'synthetic-reviewer@example.invalid')
            self.assertEqual(approved['draft']['reviewed_at'],
                             iso(T0 + timedelta(minutes=5)))
            self.assertFalse(approved['draft']['sent'])
            self.assertEqual(approved['draft']['external_calls'], 0)
            self.assertEqual(approved['event']['action'], 'draft_approved')
            self.assertEqual(approved['event']['actor'],
                             'synthetic-reviewer@example.invalid')
            with self.assertRaises(ch.SupplierChaserStateError):
                store.approve_draft(
                    TENANT_A, draft['draft_id'],
                    approved_by='other-reviewer')
            with self.assertRaises(ch.SupplierChaserStateError):
                store.reject_draft(
                    TENANT_A, draft['draft_id'],
                    rejected_by='other-reviewer')
            self.assertEqual(store.get_draft(
                TENANT_A, draft['draft_id'])['status'], 'approved')

            second = store.create_draft(
                TENANT_A, chase_id, body='Synthetic alternate draft')
            rejected = store.reject_draft(
                TENANT_A, second['draft']['draft_id'],
                rejected_by='synthetic-manager',
                at=T0 + timedelta(minutes=7))
            self.assertEqual(rejected['draft']['status'], 'rejected')
            self.assertTrue(rejected['draft']['rejected'])
            self.assertFalse(rejected['draft']['human_approved'])
            self.assertFalse(rejected['draft']['sent'])
            self.assertEqual(rejected['event']['action'], 'draft_rejected')

            drafts = store.list_drafts(TENANT_A, chase_id=chase_id)
            self.assertEqual(drafts['count'], 2)
            self.assertEqual(
                store.list_drafts(TENANT_A, status='approved')['count'], 1)

            event_count = len(store.list_events(TENANT_A)['items'])
            for bad_body in ('', '   ', 'token=' + SECRET_MARKER,
                             'bad\x00body', 'x' * 2001, 12):
                with self.assertRaises(ch.SupplierChaserError) as ctx:
                    store.create_draft(TENANT_A, chase_id, body=bad_body)
                self.assertNotIn(SECRET_MARKER, str(ctx.exception))
            self.assertEqual(len(store.list_events(TENANT_A)['items']),
                             event_count)

            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.create_draft(TENANT_A, 'chs_' + 'f' * 24,
                                   body='Synthetic missing chase')
            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.approve_draft(TENANT_A, DRAFT_A,
                                    approved_by='synthetic-reviewer')
            store.cancel_chase(TENANT_A, chase_id, at=T0 + timedelta(hours=1))
            with self.assertRaises(ch.SupplierChaserStateError):
                store.create_draft(TENANT_A, chase_id,
                                   body='Synthetic draft after cancel')

            with self.assertRaises(sqlite3.IntegrityError):
                store._db.execute(
                    'UPDATE ' + ch.DRAFTS_TABLE + ' SET body=?'
                    ' WHERE tenant_id=? AND draft_id=?',
                    ('changed', TENANT_A, draft['draft_id']))
            store._db.rollback()
            with self.assertRaises(sqlite3.IntegrityError):
                store._db.execute(
                    'DELETE FROM ' + ch.DRAFTS_TABLE +
                    ' WHERE tenant_id=? AND draft_id=?',
                    (TENANT_A, draft['draft_id']))
            store._db.rollback()

    def test_response_eta_recording_and_boundaries(self):
        clock = MutableClock(T0 + timedelta(hours=1))
        with ch.PilotSupplierChaserStore(
                ':memory:', now=clock,
                id_generator=DeterministicIds()) as store:
            chase_id = store.create_chase(
                TENANT_A, **valid_chase_args())['chase']['chase_id']

            with self.assertRaises(ch.SupplierChaserValidationError):
                store.record_response(
                    TENANT_A, chase_id, response_status='eta_confirmed')
            self.assertEqual(store.get_chase(TENANT_A, chase_id)['status'],
                             'open')
            self.assertEqual(
                store.list_responses(TENANT_A)['count'], 0)

            eta_one = T0 + timedelta(hours=8)
            recorded = store.record_response(
                TENANT_A, chase_id, response_status='eta_confirmed',
                eta_at=eta_one, note=' Synthetic confirmed ETA ',
                actor='synthetic-desk', idempotency_key='resp-key-1',
                at=T0 + timedelta(hours=1))
            self.assertTrue(recorded['changed'])
            self.assertEqual(set(recorded['response']), RESPONSE_KEYS)
            self.assertEqual(set(recorded['event']), EVENT_KEYS)
            self.assertEqual(recorded['chase']['status'], 'responded')
            self.assertEqual(recorded['chase']['latest_eta_at'], iso(eta_one))
            self.assertEqual(recorded['chase']['initial_eta_at'],
                             iso(T0 + timedelta(hours=10)))
            self.assertEqual(recorded['chase']['last_response_status'],
                             'eta_confirmed')
            self.assertTrue(recorded['chase']['has_response'])
            self.assertTrue(recorded['chase']['is_responded'])
            self.assertEqual(recorded['chase']['timer_state'], 'inactive')
            self.assertIsNone(
                recorded['chase']['minutes_until_chase_due'])
            self.assertEqual(recorded['response']['note'],
                             'Synthetic confirmed ETA')
            self.assertEqual(recorded['response']['eta_at'], iso(eta_one))
            self.assertEqual(recorded['event']['action'],
                             'response_recorded')
            self.assertEqual(recorded['event']['detail']['response_status'],
                             'eta_confirmed')
            self.assertNotIn('Synthetic confirmed ETA',
                             json.dumps(recorded['event']))

            events_after = store.list_events(TENANT_A)['items']
            replay = store.record_response(
                TENANT_A, chase_id, response_status='eta_confirmed',
                eta_at=eta_one, note=' Synthetic confirmed ETA ',
                actor='different-actor', idempotency_key='resp-key-1',
                at=T0 + timedelta(hours=2))
            self.assertFalse(replay['changed'])
            self.assertIsNone(replay['event'])
            self.assertEqual(replay['response']['response_id'],
                             recorded['response']['response_id'])
            self.assertEqual(store.list_responses(TENANT_A)['count'], 1)
            self.assertEqual(store.list_events(TENANT_A)['items'],
                             events_after)

            for changed_payload in (
                    dict(response_status='eta_revised', eta_at=eta_one),
                    dict(response_status='eta_confirmed',
                         eta_at=T0 + timedelta(hours=9)),
                    dict(response_status='eta_confirmed', eta_at=eta_one,
                         note='changed note')):
                with self.assertRaises(ch.SupplierChaserConflictError) as ctx:
                    store.record_response(
                        TENANT_A, chase_id,
                        idempotency_key='resp-key-1',
                        **changed_payload)
                self.assertNotIn('changed note', str(ctx.exception))
                self.assertNotIn(SECRET_MARKER, str(ctx.exception))
            self.assertEqual(store.list_responses(TENANT_A)['count'], 1)

            revised_eta = T0 + timedelta(hours=12)
            second = store.record_response(
                TENANT_A, chase_id, response_status='eta_revised',
                eta_at=revised_eta, at=T0 + timedelta(hours=2),
                idempotency_key='resp-key-2')
            self.assertTrue(second['changed'])
            self.assertEqual(second['chase']['latest_eta_at'],
                             iso(revised_eta))
            self.assertEqual(second['chase']['revision'], 3)
            docket = store.record_response(
                TENANT_A, chase_id, response_status='docket_provided',
                note='Synthetic docket PDF reference', at=T0 + timedelta(
                    hours=3), idempotency_key='resp-key-3')
            self.assertEqual(docket['chase']['status'], 'responded')
            self.assertEqual(docket['chase']['latest_eta_at'],
                             iso(revised_eta))
            responses = store.list_responses(TENANT_A, chase_id)
            self.assertEqual(responses['count'], 3)
            self.assertEqual(
                [item['response_status'] for item in responses['items']],
                ['eta_confirmed', 'eta_revised', 'docket_provided'])

            event_count = len(store.list_events(TENANT_A)['items'])
            for overrides in (
                    dict(response_status='invented'),
                    dict(response_status='eta_revised'),
                    dict(response_status='docket_provided',
                         eta_at=T0.replace(tzinfo=None)),
                    dict(response_status='docket_provided',
                         note=SECRET_ASSIGNMENT),
                    dict(response_status='docket_provided',
                         idempotency_key=SECRET_ASSIGNMENT),
                    dict(response_status='docket_provided', extra='x')):
                with self.assertRaises(ch.SupplierChaserError) as ctx:
                    store.record_response(TENANT_A, chase_id, **overrides)
                self.assertNotIn(SECRET_MARKER, str(ctx.exception))
            self.assertEqual(len(store.list_events(TENANT_A)['items']),
                             event_count)
            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.record_response(
                    TENANT_A, 'chs_' + 'f' * 24,
                    response_status='no_response')

            store.raise_exception(
                TENANT_A, chase_id, exception_code='eta_missing',
                at=T0 + timedelta(hours=4))
            with self.assertRaises(ch.SupplierChaserStateError):
                store.record_response(
                    TENANT_A, chase_id, response_status='no_response')
            store.resolve_exception(
                TENANT_A, chase_id, at=T0 + timedelta(hours=5))
            store.close_chase(TENANT_A, chase_id, at=T0 + timedelta(hours=6))
            with self.assertRaises(ch.SupplierChaserStateError):
                store.record_response(
                    TENANT_A, chase_id, response_status='no_response')
            self.assertEqual(store.list_responses(TENANT_A)['count'], 3)

    def test_escalation_exception_and_terminal_states(self):
        clock = MutableClock(T0)
        with ch.PilotSupplierChaserStore(
                ':memory:', now=clock,
                id_generator=DeterministicIds()) as store:
            first = store.create_chase(
                TENANT_A, **valid_chase_args())['chase']
            second = store.create_chase(
                TENANT_A, **valid_chase_args(
                    supplier_id=SUPPLIER_B,
                    supplier_label='Synthetic Supplier Beta',
                    docket_reference='SYN-DOCKET-0002',
                    subject_label='Synthetic Load 0002'))['chase']
            first_id = first['chase_id']
            second_id = second['chase_id']

            escalated = store.escalate_chase(
                TENANT_A, first_id, actor='synthetic-lead',
                at=T0 + timedelta(minutes=5))
            self.assertEqual(escalated['chase']['status'], 'escalated')
            self.assertTrue(escalated['chase']['is_escalated'])
            self.assertEqual(escalated['event']['action'], 'escalated')
            self.assertEqual(escalated['event']['detail']['from_status'],
                             'open')
            with self.assertRaises(ch.SupplierChaserStateError):
                store.escalate_chase(TENANT_A, first_id)

            responded = store.record_response(
                TENANT_A, first_id, response_status='delay_notified',
                at=T0 + timedelta(minutes=10))
            self.assertEqual(responded['chase']['status'], 'responded')
            with self.assertRaises(ch.SupplierChaserValidationError):
                store.raise_exception(
                    TENANT_A, first_id, exception_code='invented')
            raised = store.raise_exception(
                TENANT_A, first_id, exception_code='documentation_mismatch',
                note='Synthetic mismatch', actor='synthetic-desk',
                at=T0 + timedelta(minutes=15))
            self.assertEqual(raised['chase']['status'], 'exception')
            self.assertTrue(raised['chase']['is_exception'])
            self.assertEqual(raised['chase']['exception_code'],
                             'documentation_mismatch')
            self.assertEqual(raised['chase']['exception_note'],
                             'Synthetic mismatch')
            self.assertEqual(raised['event']['action'], 'exception_raised')
            exceptions = store.list_exceptions(TENANT_A)
            self.assertEqual(exceptions['count'], 1)
            self.assertEqual(exceptions['items'][0]['chase_id'], first_id)
            with self.assertRaises(ch.SupplierChaserStateError):
                store.raise_exception(
                    TENANT_A, first_id, exception_code='docket_missing')
            with self.assertRaises(ch.SupplierChaserStateError):
                store.record_response(
                    TENANT_A, first_id, response_status='no_response')
            resolved = store.resolve_exception(
                TENANT_A, first_id, actor='synthetic-lead',
                at=T0 + timedelta(minutes=20))
            self.assertEqual(resolved['chase']['status'], 'responded')
            self.assertIsNone(resolved['chase']['exception_code'])
            self.assertIsNone(resolved['chase']['exception_note'])
            self.assertEqual(resolved['event']['action'],
                             'exception_resolved')
            self.assertEqual(
                resolved['event']['detail']['resolved_exception_code'],
                'documentation_mismatch')
            self.assertEqual(store.list_exceptions(TENANT_A)['count'], 0)
            with self.assertRaises(ch.SupplierChaserStateError):
                store.resolve_exception(TENANT_A, first_id)

            raised_second = store.raise_exception(
                TENANT_A, second_id, exception_code='docket_missing',
                at=T0 + timedelta(minutes=10))
            self.assertEqual(raised_second['chase']['status'], 'exception')
            self.assertEqual(raised_second['chase']['exception_note'], None)
            resolved_second = store.resolve_exception(
                TENANT_A, second_id, at=T0 + timedelta(minutes=12))
            self.assertEqual(resolved_second['chase']['status'], 'open')
            self.assertTrue(resolved_second['chase']['is_open'])

            closed = store.close_chase(
                TENANT_A, first_id, actor='synthetic-lead',
                at=T0 + timedelta(minutes=30))
            self.assertEqual(closed['chase']['status'], 'closed')
            self.assertEqual(closed['event']['action'], 'closed')
            self.assertIsNotNone(closed['chase']['closed_at'])
            for operation in (
                    lambda: store.close_chase(TENANT_A, first_id),
                    lambda: store.cancel_chase(TENANT_A, first_id),
                    lambda: store.escalate_chase(TENANT_A, first_id),
                    lambda: store.raise_exception(
                        TENANT_A, first_id, exception_code='other'),
                    lambda: store.resolve_exception(TENANT_A, first_id),
                    lambda: store.record_response(
                        TENANT_A, first_id, response_status='no_response'),
                    lambda: store.create_draft(
                        TENANT_A, first_id, body='closed draft')):
                with self.assertRaises(ch.SupplierChaserStateError):
                    operation()

            cancelled = store.cancel_chase(
                TENANT_A, second_id, actor='synthetic-lead',
                at=T0 + timedelta(minutes=31))
            self.assertEqual(cancelled['chase']['status'], 'cancelled')
            self.assertEqual(cancelled['event']['action'], 'cancelled')
            self.assertIsNotNone(cancelled['chase']['cancelled_at'])
            with self.assertRaises(ch.SupplierChaserStateError):
                store.cancel_chase(TENANT_A, second_id)
            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.escalate_chase(TENANT_A, 'chs_' + 'f' * 24)
            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.raise_exception(
                    TENANT_A, 'chs_' + 'f' * 24, exception_code='other')
            with self.assertRaises(ch.SupplierChaserNotFoundError):
                store.resolve_exception(TENANT_A, 'chs_' + 'f' * 24)
            with self.assertRaises(ch.SupplierChaserValidationError):
                store.close_chase(TENANT_A, first_id, extra=True)

            with self.assertRaises(sqlite3.IntegrityError):
                store._db.execute(
                    'DELETE FROM ' + ch.ITEMS_TABLE +
                    ' WHERE tenant_id=? AND chase_id=?',
                    (TENANT_A, first_id))
            store._db.rollback()
            for bad_sql in (
                    'UPDATE ' + ch.ITEMS_TABLE +
                    ' SET supplier_label=?, revision=revision+1'
                    ' WHERE tenant_id=? AND chase_id=?',
                    'UPDATE ' + ch.ITEMS_TABLE +
                    " SET status='open', revision=revision+1"
                    ' WHERE tenant_id=? AND chase_id=?',
                    'UPDATE ' + ch.ITEMS_TABLE +
                    ' SET status=?, revision=revision-1'
                    ' WHERE tenant_id=? AND chase_id=?',
                    'DELETE FROM ' + ch.EVENTS_TABLE +
                    ' WHERE tenant_id=? AND chase_id=?',
                    'UPDATE ' + ch.EVENTS_TABLE +
                    " SET action='other'"
                    ' WHERE tenant_id=? AND chase_id=?',
                    'DELETE FROM ' + ch.RESPONSES_TABLE +
                    ' WHERE tenant_id=? AND chase_id=?',
                    'UPDATE ' + ch.RESPONSES_TABLE +
                    " SET response_status='no_response'"
                    ' WHERE tenant_id=? AND chase_id=?'):
                with self.assertRaises(sqlite3.IntegrityError):
                    if 'SET status=?' in bad_sql:
                        store._db.execute(bad_sql, (
                            'cancelled', TENANT_A, first_id))
                    elif 'SET supplier_label=?' in bad_sql:
                        store._db.execute(bad_sql, (
                            'Changed label', TENANT_A, first_id))
                    else:
                        store._db.execute(bad_sql, (
                            TENANT_A, first_id))
                store._db.rollback()

    def test_tenant_isolation_audit_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            clock = MutableClock(T0)
            ids = DeterministicIds()
            with ch.PilotSupplierChaserStore(
                    path, now=clock, id_generator=ids) as store:
                chase_a = store.create_chase(
                    TENANT_A, chase_id=CHASE_A, **valid_chase_args())['chase']
                chase_b = store.create_chase(
                    TENANT_B, chase_id=CHASE_A, **valid_chase_args(
                        supplier_id=SUPPLIER_B,
                        supplier_label='Synthetic Other Tenant Supplier',
                        docket_reference='SYN-OTHER-0001',
                        subject_label='Synthetic Other Load'))['chase']
                self.assertEqual(chase_a['chase_id'], chase_b['chase_id'])
                self.assertEqual(chase_a['supplier_label'],
                                 'Synthetic Supplier Alpha')
                self.assertEqual(chase_b['supplier_label'],
                                 'Synthetic Other Tenant Supplier')

                draft_a = store.create_draft(
                    TENANT_A, CHASE_A,
                    body='Synthetic tenant A draft')['draft']
                draft_b = store.create_draft(
                    TENANT_B, CHASE_A,
                    body='Synthetic tenant B draft')['draft']
                self.assertNotEqual(draft_a['draft_id'],
                                    draft_b['draft_id'])

                resp_a = store.record_response(
                    TENANT_A, CHASE_A, response_status='eta_confirmed',
                    eta_at=T0 + timedelta(hours=5),
                    idempotency_key='shared-key',
                    note='Tenant A note')['response']
                resp_b = store.record_response(
                    TENANT_B, CHASE_A, response_status='docket_provided',
                    idempotency_key='shared-key',
                    note='Tenant B note')['response']
                self.assertNotEqual(resp_a['response_id'],
                                    resp_b['response_id'])
                self.assertEqual(resp_a['note'], 'Tenant A note')
                self.assertEqual(resp_b['note'], 'Tenant B note')

                self.assertIsNone(store.get_chase(TENANT_A, 'chs_' + 'f' * 24))
                with self.assertRaises(ch.SupplierChaserNotFoundError) as ctx:
                    store.record_response(
                        TENANT_A, 'chs_' + 'f' * 24,
                        response_status='no_response')
                missing_message = str(ctx.exception)
                with self.assertRaises(ch.SupplierChaserNotFoundError) as ctx:
                    store.cancel_chase(TENANT_B, 'chs_' + 'f' * 24)
                self.assertEqual(str(ctx.exception), missing_message)
                self.assertNotIn('chs_' + 'f' * 24, missing_message)
                self.assertNotIn(TENANT_B, missing_message)

                b_before = store.get_chase(TENANT_B, CHASE_A, at=T0)
                b_events_before = store.list_events(TENANT_B)['items']
                b_responses_before = store.list_responses(TENANT_B)['items']
                b_drafts_before = store.list_drafts(TENANT_B)['items']
                with self.assertRaises(ch.SupplierChaserValidationError):
                    store.cancel_chase(TENANT_A, CHASE_A, extra_tenant=True)
                # A mutation on the shared id only touches A's own row.
                store.cancel_chase(TENANT_A, CHASE_A, at=T0 + timedelta(hours=1))
                self.assertEqual(store.get_chase(TENANT_B, CHASE_A, at=T0),
                                 b_before)
                self.assertEqual(store.list_events(TENANT_B)['items'],
                                 b_events_before)
                self.assertEqual(store.list_responses(TENANT_B)['items'],
                                 b_responses_before)
                self.assertEqual(store.list_drafts(TENANT_B)['items'],
                                 b_drafts_before)

                self.assertEqual(store.chase_queue(TENANT_A, at=T0)['count'], 0)
                self.assertEqual(store.chase_queue(TENANT_B, at=T0)['count'], 0)
                self.assertEqual(
                    store.get_chase(TENANT_B, CHASE_A, at=T0)['status'],
                    'responded')
                self.assertEqual(
                    [item['chase_id'] for item in
                     store.list_chases(TENANT_A)['items']], [CHASE_A])
                self.assertEqual(
                    [item['chase_id'] for item in
                     store.list_chases(TENANT_B)['items']], [CHASE_A])
                self.assertEqual(
                    store.list_responses(TENANT_A)['items'], [resp_a])
                self.assertEqual(
                    store.list_responses(TENANT_B)['items'], [resp_b])
                self.assertEqual(
                    [item['draft_id'] for item in
                     store.list_drafts(TENANT_A)['items']],
                    [draft_a['draft_id']])
                self.assertEqual(
                    [item['draft_id'] for item in
                     store.list_drafts(TENANT_B)['items']],
                    [draft_b['draft_id']])
                with self.assertRaises(ch.SupplierChaserNotFoundError):
                    store.approve_draft(
                        TENANT_A, draft_b['draft_id'],
                        approved_by='synthetic-reviewer')
                self.assertEqual(store.get_draft(
                    TENANT_B, draft_b['draft_id'])['status'],
                    'pending_approval')

                events_a = store.list_events(TENANT_A)['items']
                events_b = store.list_events(TENANT_B)['items']
                self.assertTrue(events_a)
                self.assertTrue(events_b)
                for event in events_a:
                    self.assertEqual(set(event), EVENT_KEYS)
                    self.assertEqual(event['tenant_id'], TENANT_A)
                    self.assertNotIn('Tenant A note', json.dumps(event))
                    self.assertNotIn('Synthetic tenant A draft',
                                     json.dumps(event))
                    if 'sending_enabled' in event['detail']:
                        self.assertIs(event['detail']['sending_enabled'],
                                      False)
                for event in events_b:
                    self.assertEqual(event['tenant_id'], TENANT_B)
                    self.assertNotIn('Tenant B note', json.dumps(event))
                    self.assertNotIn('Synthetic tenant B draft',
                                     json.dumps(event))
                action_filtered = store.list_events(
                    TENANT_A, action='response_recorded')
                self.assertEqual(action_filtered['count'], 1)
                with self.assertRaises(ch.SupplierChaserValidationError):
                    store.list_events(TENANT_A, action='bad')
                with self.assertRaises(ch.SupplierChaserValidationError):
                    store.list_responses(TENANT_A, limit=True)
                self.assertEqual(store.list_audit(TENANT_A)['items'],
                                 events_a)
                self.assertEqual(store.list_history(TENANT_A)['items'],
                                 events_a)

                redacted = store.create_chase(
                    TENANT_B, **valid_chase_args(
                        supplier_id=SUPPLIER_B,
                        supplier_label='Synthetic Supplier Beta 2',
                        docket_reference='SYN-OTHER-0002',
                        subject_label='Synthetic Other Load 2',
                        actor=SECRET_ASSIGNMENT))['chase']
                redacted_events = store.list_events(
                    TENANT_B, chase_id=redacted['chase_id'])['items']
                self.assertEqual(redacted_events[0]['actor'], ch.REDACTED)
                self.assertNotIn(SECRET_MARKER,
                                 json.dumps(redacted_events))
                self.assertEqual(redacted['created_by'], ch.REDACTED)
                with self.assertRaises(ch.SupplierChaserSecretError):
                    store.list_chases('tenant-' + SECRET_ASSIGNMENT)
                with self.assertRaises(ch.SupplierChaserValidationError):
                    store.list_chases(TENANT_A, status='unknown')

            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode),
                             0o700)
            reopened = ch.PilotSupplierChaserStore(path, now=lambda: T0)
            try:
                chase = reopened.get_chase(TENANT_B, CHASE_A, at=T0)
                self.assertEqual(chase['status'], 'responded')
                self.assertEqual(chase['supplier_label'],
                                 'Synthetic Other Tenant Supplier')
                self.assertEqual(reopened.list_responses(
                    TENANT_B, CHASE_A)['count'], 1)
                next_chase = reopened.create_chase(
                    TENANT_B, **valid_chase_args(
                        supplier_id=SUPPLIER_B,
                        supplier_label='Synthetic After Reopen',
                        docket_reference='SYN-OTHER-0003',
                        subject_label='Synthetic Other Load 3'))
                self.assertTrue(next_chase['event']['event_id'] > 1)
            finally:
                reopened.close()

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ch.SupplierChaserStorageError):
                ch.PilotSupplierChaserStore(Path(tmp))
            link = Path(tmp) / 'link.sqlite3'
            link.symlink_to(Path(tmp) / 'missing.sqlite3')
            with self.assertRaises(ch.SupplierChaserStorageError):
                ch.PilotSupplierChaserStore(link)

    def test_static_contract_no_network_and_public_surface(self):
        source = Path(ch.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split('.')[0])
        self.assertFalse(imported & FORBIDDEN_IMPORTS)
        self.assertIn('NOT YET READY FOR PILOTS',
                      ' '.join(ch.__doc__.split()))
        for constant in (
                'CHASE_STATUSES', 'ACTIVE_STATUSES', 'TIMER_STATES',
                'DRAFT_STATUSES', 'RESPONSE_STATUSES', 'EXCEPTION_CODES',
                'EVENT_ACTIONS'):
            self.assertTrue(hasattr(ch, constant))
        self.assertEqual(ch.CHASE_STATUSES, (
            'open', 'escalated', 'responded', 'exception', 'closed',
            'cancelled'))
        self.assertEqual(ch.ACTIVE_STATUSES, ('open', 'escalated'))
        self.assertEqual(ch.TIMER_STATES, (
            'scheduled', 'due', 'overdue', 'inactive'))
        self.assertEqual(ch.DRAFT_STATUSES, (
            'pending_approval', 'approved', 'rejected'))
        self.assertEqual(ch.RESPONSE_REQUIRES_ETA, (
            'eta_confirmed', 'eta_revised'))
        self.assertIs(ch.SupplierChaserStore, ch.PilotSupplierChaserStore)
        self.assertIs(ch.SupplierChaserRegistry,
                      ch.PilotSupplierChaserStore)
        self.assertIs(ch.PilotSupplierChaser, ch.PilotSupplierChaserStore)
        for forbidden_name in ('send_draft', 'send_message', 'send_email',
                               'deliver', 'send'):
            self.assertFalse(hasattr(ch.PilotSupplierChaserStore,
                                     forbidden_name))
        with ch.PilotSupplierChaserStore(':memory:', now=lambda: T0) as store:
            self.assertEqual(store.max_chases_per_tenant,
                             ch.DEFAULT_MAX_CHASES_PER_TENANT)


if __name__ == '__main__':
    unittest.main()

"""A326 focused synthetic tests: pilot data-deletion request workflow.

Disposable local SQLite + injected clock + synthetic actors/reasons only; no
actual data deletion, target stores, network, email or provider calls. Covers
submission, approve/deny, scheduled execution windows, legal-hold blocking,
tenant isolation, append-only audit-ready records and secret-free errors for
``corridor_lifeline/pilot_deletion_requests.py``.
"""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_deletion_requests as pdr

UTC = timezone.utc
TENANT_A = 'ten_a326'
TENANT_B = 'ten_b326'
ACTOR = 'synthetic-a326-requester@example.invalid'
ACTOR_2 = 'synthetic-a326-approver@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A326-SECRET-MARKER-9f3a'
SECRET_TEXT = f'password={SECRET_MARKER}'


class DeletionRequestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'deletion-requests.sqlite3'
        self.clock = [datetime(2026, 7, 1, 12, 0, tzinfo=UTC)]
        self.store = pdr.PilotDeletionRequestStore(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def submit(self, request_id='req-1', tenant=TENANT_A, *, categories=None,
               reason='Synthetic data deletion request', actor=ACTOR, now=None):
        if categories is None:
            categories = ['readings', 'feedback']
        return self.store.submit_request(
            tenant, categories=categories,
            reason=reason, actor=actor, request_id=request_id, now=now)

    def approved(self, request_id='req-1', tenant=TENANT_A):
        self.submit(request_id, tenant)
        return self.store.approve_request(
            tenant, request_id, actor=ACTOR_2, now='2026-07-01T12:05:00Z')

    def schedule_open_window(self, request_id='req-1', tenant=TENANT_A):
        self.approved(request_id, tenant)
        return self.store.schedule_execution_window(
            tenant, request_id, actor=ACTOR_2,
            window_start='2026-07-01T13:00:00Z',
            window_end='2026-07-01T15:00:00Z',
            now='2026-07-01T12:10:00Z')

    def test_submit_get_list_audit_records_and_tenant_isolation(self):
        record = self.submit(categories=['feedback', 'readings'])
        self.assertEqual(record['tenant_id'], TENANT_A)
        self.assertEqual(record['request_id'], 'req-1')
        self.assertEqual(record['status'], 'pending')
        self.assertEqual(record['categories'], ['readings', 'feedback'])
        self.assertEqual(record['reason'], 'Synthetic data deletion request')
        self.assertEqual(record['requested_by'], ACTOR)
        self.assertEqual(record['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(record['updated_at'], '2026-07-01T12:00:00+00:00')
        for field in (
                'approved_by', 'approved_at', 'denied_by', 'denied_at',
                'denial_reason', 'window_start', 'window_end',
                'window_scheduled_by', 'window_scheduled_at',
                'legal_hold_reason', 'legal_hold_placed_by',
                'legal_hold_placed_at', 'legal_hold_released_by',
                'legal_hold_released_at', 'legal_hold_release_reason'):
            self.assertIsNone(record[field], field)
        self.assertFalse(record['legal_hold'])
        self.assertEqual(len(record['audit_events']), 1)
        event = record['audit_events'][0]
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['request_id'], 'req-1')
        self.assertEqual(event['event_type'], 'submitted')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(event['detail'], {'categories': ['readings', 'feedback']})
        self.assertIsInstance(event['event_id'], int)
        self.assertEqual(self.store.get_request(TENANT_A, 'req-1'), record)
        self.assertIsNone(self.store.get_request(TENANT_A, 'missing'))
        self.assertIsNone(self.store.get_request(TENANT_B, 'req-1'))

        self.submit('req-2', categories=['documents'], actor=ACTOR_2,
                    reason='Synthetic document deletion')
        b_record = self.submit('req-1', tenant=TENANT_B, actor=ACTOR_2,
                               categories=['documents'], reason='Tenant B request')
        self.assertEqual(b_record['tenant_id'], TENANT_B)
        self.assertEqual(b_record['categories'], ['documents'])
        self.assertNotEqual(b_record['requested_by'], record['requested_by'])
        self.assertEqual(
            [item['request_id'] for item in self.store.list_requests(TENANT_A)],
            ['req-1', 'req-2'])
        self.assertEqual(len(self.store.list_requests(TENANT_B)), 1)
        self.assertEqual(self.store.list_requests(TENANT_B)[0]['request_id'],
                         'req-1')
        self.assertEqual(
            [item['request_id'] for item in
             self.store.list_requests(TENANT_A, limit=1, offset=1)],
            ['req-2'])
        self.assertEqual(
            [item['request_id'] for item in
             self.store.list_requests(TENANT_A, status='approved')], [])
        self.assertEqual(len(self.store.list_requests('ten-missing')), 0)
        self.assertEqual(
            [event['request_id'] for event in
             self.store.list_audit_events(TENANT_A)],
            ['req-1', 'req-2'])
        self.assertEqual(
            [event['request_id'] for event in
             self.store.list_audit_events(TENANT_A, request_id='req-1')],
            ['req-1'])
        self.assertEqual(len(self.store.list_audit_events(TENANT_B)), 1)

        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.submit('req-1')
        self.assertEqual(str(caught.exception), 'Deletion request already exists')

        # Injectable deterministic id generator and generator failure safety.
        generated_ids = iter(['gen-1', 'gen-2'])
        mem = pdr.PilotDeletionRequestStore(
            ':memory:', now=lambda: self.clock[0],
            id_generator=lambda: next(generated_ids))
        self.addCleanup(mem.close)
        first = mem.submit_request(
            TENANT_A, categories=['readings'], reason='Generated request',
            actor=ACTOR)
        second = mem.submit_request(
            TENANT_A, categories=['readings'], reason='Generated request 2',
            actor=ACTOR)
        self.assertEqual((first['request_id'], second['request_id']),
                         ('gen-1', 'gen-2'))
        bad = pdr.PilotDeletionRequestStore(
            ':memory:', id_generator=lambda: 123)
        self.addCleanup(bad.close)
        with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
            bad.submit_request(TENANT_A, categories=['readings'],
                               reason='Invalid generated id', actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Deletion request id is invalid')
        raising = pdr.PilotDeletionRequestStore(
            ':memory:', id_generator=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(raising.close)
        with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
            raising.submit_request(TENANT_A, categories=['readings'],
                                   reason='Generator error', actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Deletion request id is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_approve_deny_transitions_events_and_not_found_isolation(self):
        self.submit('req-a')
        approved = self.store.approve_request(
            TENANT_A, 'req-a', actor=ACTOR_2, now='2026-07-01T12:01:00Z')
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['approved_by'], ACTOR_2)
        self.assertEqual(approved['approved_at'], '2026-07-01T12:01:00+00:00')
        self.assertEqual(approved['updated_at'], '2026-07-01T12:01:00+00:00')
        self.assertEqual([event['event_type'] for event in approved['audit_events']],
                         ['submitted', 'approved'])
        self.assertEqual(approved['audit_events'][1]['actor'], ACTOR_2)
        self.assertEqual(approved['audit_events'][1]['detail'], {})
        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.approve_request(TENANT_A, 'req-a', actor=ACTOR_2)
        self.assertEqual(str(caught.exception), 'Deletion request is not pending')
        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.deny_request(TENANT_A, 'req-a', actor=ACTOR_2,
                                    reason='Attempt deny after approval')
        self.assertEqual(str(caught.exception), 'Deletion request is not pending')
        self.assertEqual(self.store.get_request(TENANT_A, 'req-a')['status'],
                         'approved')
        self.assertEqual(len(self.store.get_request(
            TENANT_A, 'req-a')['audit_events']), 2)

        self.submit('req-d', categories=['documents'])
        denied = self.store.deny_request(
            TENANT_A, 'req-d', actor=ACTOR_2,
            reason='Synthetic denial reason', now='2026-07-01T12:02:00Z')
        self.assertEqual(denied['status'], 'denied')
        self.assertEqual(denied['denied_by'], ACTOR_2)
        self.assertEqual(denied['denied_at'], '2026-07-01T12:02:00+00:00')
        self.assertEqual(denied['denial_reason'], 'Synthetic denial reason')
        self.assertEqual([event['event_type'] for event in denied['audit_events']],
                         ['submitted', 'denied'])
        self.assertEqual(denied['audit_events'][1]['detail'],
                         {'reason': 'Synthetic denial reason'})
        for action in (
            lambda: self.store.approve_request(TENANT_A, 'req-d', actor=ACTOR_2),
            lambda: self.store.deny_request(TENANT_A, 'req-d', actor=ACTOR_2,
                                            reason='Again'),
            lambda: self.store.schedule_execution_window(
                TENANT_A, 'req-d', actor=ACTOR_2,
                window_start='2026-07-02T00:00:00Z',
                window_end='2026-07-02T01:00:00Z', now='2026-07-01T12:00:00Z'),
        ):
            with self.assertRaises(pdr.DeletionRequestConflictError):
                action()
        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.place_legal_hold(
                TENANT_A, 'req-d', actor=ACTOR_2, reason='Late hold')
        self.assertEqual(str(caught.exception),
                         'Cannot place a legal hold on a denied request')

        # Missing and foreign ids are indistinguishable and never mutate A.
        for method, kwargs in [
            ('approve_request', {'actor': ACTOR_2}),
            ('deny_request', {'actor': ACTOR_2, 'reason': 'No such'}),
            ('schedule_execution_window', {
                'actor': ACTOR_2, 'window_start': '2026-07-02T00:00:00Z',
                'window_end': '2026-07-02T01:00:00Z'}),
            ('place_legal_hold', {'actor': ACTOR_2, 'reason': 'No such'}),
            ('release_legal_hold', {'actor': ACTOR_2, 'reason': 'No such'}),
        ]:
            for tenant, request_id in ((TENANT_B, 'req-a'),
                                       (TENANT_A, 'missing-req')):
                with self.subTest(method=method, tenant=tenant,
                                  request_id=request_id):
                    with self.assertRaises(pdr.DeletionRequestNotFoundError) as caught:
                        getattr(self.store, method)(
                            tenant, request_id, **kwargs)
                    self.assertEqual(str(caught.exception),
                                     'Deletion request not found')
                    self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(pdr.DeletionRequestNotFoundError):
            self.store.execution_status(TENANT_B, 'req-a')
        self.assertEqual(self.store.get_request(TENANT_A, 'req-a')['status'],
                         'approved')
        self.assertEqual(len(self.store.get_request(
            TENANT_A, 'req-a')['audit_events']), 2)
        self.assertEqual(len(self.store.list_requests(TENANT_B)), 0)

    def test_scheduled_execution_window_with_injected_clock_and_boundaries(self):
        self.submit('req-w')
        before_approval = self.store.execution_status(TENANT_A, 'req-w')
        self.assertFalse(before_approval['eligible'])
        self.assertEqual(before_approval['reason'], 'not_approved')
        self.assertEqual(before_approval['window_state'], 'unscheduled')
        self.assertTrue(before_approval['dry_run'])
        self.assertFalse(before_approval['deletion_performed'])
        self.assertEqual(before_approval['external_calls'], 0)
        self.assertEqual(before_approval['evaluated_at'],
                         '2026-07-01T12:00:00+00:00')

        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.schedule_execution_window(
                TENANT_A, 'req-w', actor=ACTOR_2,
                window_start='2026-07-01T13:00:00Z',
                window_end='2026-07-01T15:00:00Z')
        self.assertEqual(str(caught.exception),
                         'Deletion request is not approved')
        self.store.approve_request(TENANT_A, 'req-w', actor=ACTOR_2)
        unscheduled = self.store.execution_status(TENANT_A, 'req-w')
        self.assertEqual((unscheduled['eligible'], unscheduled['reason'],
                          unscheduled['window_state']),
                         (False, 'execution_window_not_scheduled', 'unscheduled'))

        for kwargs, error_text in [
            ({'window_start': '2026-07-01T15:00:00Z',
              'window_end': '2026-07-01T13:00:00Z'},
             'window_end must be after window_start'),
            ({'window_start': '2026-07-01T13:00:00Z',
              'window_end': '2026-07-01T13:00:00Z'},
             'window_end must be after window_start'),
            ({'window_start': '2026-07-01T11:00:00Z',
              'window_end': '2026-07-01T12:00:00Z'},
             'execution window has already ended'),
            ({'window_start': '2026-07-01T13:00:00Z',
              'window_end': '2026-07-01T12:00:00Z'},
             'window_end must be after window_start'),
            ({'window_start': datetime(2026, 7, 1, 13, 0),
              'window_end': '2026-07-01T15:00:00Z'},
             'window_start must be a valid ISO date or datetime'),
            ({'window_start': '2026-07-01T13:00:00Z',
              'window_end': f'2026-07-01T15:00:00Z {SECRET_TEXT}'},
             'window_end must be a valid ISO date or datetime'),
        ]:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                    self.store.schedule_execution_window(
                        TENANT_A, 'req-w', actor=ACTOR_2, **kwargs)
                self.assertEqual(str(caught.exception), error_text)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        scheduled = self.store.schedule_execution_window(
            TENANT_A, 'req-w', actor=ACTOR_2,
            window_start='2026-07-01T13:00:00Z',
            window_end='2026-07-01T15:00:00Z',
            now='2026-07-01T12:10:00Z')
        self.assertEqual(scheduled['window_start'],
                         '2026-07-01T13:00:00+00:00')
        self.assertEqual(scheduled['window_end'],
                         '2026-07-01T15:00:00+00:00')
        self.assertEqual(scheduled['window_scheduled_by'], ACTOR_2)
        self.assertEqual(scheduled['window_scheduled_at'],
                         '2026-07-01T12:10:00+00:00')
        self.assertEqual(
            [e['event_type'] for e in scheduled['audit_events']],
            ['submitted', 'approved', 'execution_window_scheduled'])
        self.assertEqual(
            scheduled['audit_events'][-1]['detail'],
            {'window_start': '2026-07-01T13:00:00+00:00',
             'window_end': '2026-07-01T15:00:00+00:00'})

        cases = [
            ('2026-07-01T12:59:59.999999Z', 'before_window', False,
             'before_execution_window'),
            ('2026-07-01T13:00:00Z', 'open', True, None),
            ('2026-07-01T14:00:00Z', 'open', True, None),
            ('2026-07-01T14:59:59.999999Z', 'open', True, None),
            ('2026-07-01T15:00:00Z', 'closed', False,
             'after_execution_window'),
            ('2026-07-01T16:00:00Z', 'closed', False,
             'after_execution_window'),
        ]
        for at, window_state, eligible, reason in cases:
            with self.subTest(at=at):
                status = self.store.execution_status(
                    TENANT_A, 'req-w', now=at)
                self.assertEqual(status['window_state'], window_state)
                self.assertEqual(status['eligible'], eligible)
                self.assertEqual(status['reason'], reason)
                self.assertEqual(status['categories'], ['readings', 'feedback'])
                self.assertTrue(status['dry_run'])
                self.assertFalse(status['deletion_performed'])
                self.assertEqual(status['external_calls'], 0)
                self.assertEqual(status['status'], 'approved')
                self.assertFalse(status['legal_hold'])
                self.assertEqual(
                    status['evaluated_at'],
                    datetime.fromisoformat(at.replace('Z', '+00:00'))
                    .astimezone(UTC).isoformat())
                json.dumps(status, allow_nan=False)

        # Injected clock is used when now is omitted and drives eligibility.
        self.clock[0] = datetime(2026, 7, 1, 14, 0, tzinfo=UTC)
        at_clock = self.store.execution_status(TENANT_A, 'req-w')
        self.assertTrue(at_clock['eligible'])
        self.assertEqual(at_clock['window_state'], 'open')
        self.assertEqual(at_clock['evaluated_at'],
                         '2026-07-01T14:00:00+00:00')
        self.clock[0] = datetime(2026, 7, 1, 15, 0, tzinfo=UTC)
        closed = self.store.execution_status(TENANT_A, 'req-w')
        self.assertFalse(closed['eligible'])
        self.assertEqual(closed['window_state'], 'closed')

        # Approved-but-denied request reports request_denied.
        self.submit('req-denied')
        self.store.deny_request(TENANT_A, 'req-denied', actor=ACTOR_2,
                                reason='Denied synthetic')
        denied_status = self.store.execution_status(TENANT_A, 'req-denied')
        self.assertEqual((denied_status['eligible'], denied_status['reason']),
                         (False, 'request_denied'))

    def test_legal_hold_blocks_approval_scheduling_and_execution(self):
        self.submit('req-hold')
        held = self.store.place_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2,
            reason='Synthetic legal hold', now='2026-07-01T12:01:00Z')
        self.assertTrue(held['legal_hold'])
        self.assertEqual(held['legal_hold_reason'], 'Synthetic legal hold')
        self.assertEqual(held['legal_hold_placed_by'], ACTOR_2)
        self.assertEqual(held['legal_hold_placed_at'],
                         '2026-07-01T12:01:00+00:00')
        self.assertIsNone(held['legal_hold_released_at'])
        self.assertEqual([e['event_type'] for e in held['audit_events']],
                         ['submitted', 'legal_hold_placed'])
        with self.assertRaises(pdr.DeletionRequestLegalHoldError) as caught:
            self.store.approve_request(TENANT_A, 'req-hold', actor=ACTOR_2)
        self.assertEqual(str(caught.exception),
                         'Deletion request is under legal hold')
        self.assertEqual(caught.exception.status, 409)
        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.place_legal_hold(
                TENANT_A, 'req-hold', actor=ACTOR_2, reason='Duplicate hold')
        self.assertEqual(str(caught.exception), 'Legal hold is already active')
        blocked_status = self.store.execution_status(TENANT_A, 'req-hold')
        self.assertEqual((blocked_status['eligible'], blocked_status['reason']),
                         (False, 'legal_hold'))
        self.assertEqual(len(self.store.get_request(
            TENANT_A, 'req-hold')['audit_events']), 2)

        released = self.store.release_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2,
            reason='Synthetic hold released', now='2026-07-01T12:02:00Z')
        self.assertFalse(released['legal_hold'])
        self.assertEqual(released['legal_hold_released_by'], ACTOR_2)
        self.assertEqual(released['legal_hold_released_at'],
                         '2026-07-01T12:02:00+00:00')
        self.assertEqual(released['legal_hold_release_reason'],
                         'Synthetic hold released')
        self.assertEqual(released['legal_hold_placed_by'], ACTOR_2)
        self.assertEqual([e['event_type'] for e in released['audit_events']],
                         ['submitted', 'legal_hold_placed', 'legal_hold_released'])
        with self.assertRaises(pdr.DeletionRequestConflictError) as caught:
            self.store.release_legal_hold(
                TENANT_A, 'req-hold', actor=ACTOR_2, reason='No longer held')
        self.assertEqual(str(caught.exception), 'No active legal hold')

        # Approval and scheduling succeed after release.
        approved = self.store.approve_request(TENANT_A, 'req-hold', actor=ACTOR_2)
        self.assertEqual(approved['status'], 'approved')
        # A hold placed after approval blocks scheduling until released.
        self.store.place_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2, reason='Second hold')
        with self.assertRaises(pdr.DeletionRequestLegalHoldError):
            self.store.schedule_execution_window(
                TENANT_A, 'req-hold', actor=ACTOR_2,
                window_start='2026-07-01T13:00:00Z',
                window_end='2026-07-01T15:00:00Z',
                now='2026-07-01T12:10:00Z')
        self.store.release_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2, reason='Second release')
        self.store.schedule_execution_window(
            TENANT_A, 'req-hold', actor=ACTOR_2,
            window_start='2026-07-01T13:00:00Z',
            window_end='2026-07-01T15:00:00Z',
            now='2026-07-01T12:10:00Z')
        # Hold placed after scheduling blocks eligibility inside the open window
        # (and blocks rescheduling) without changing the scheduled window.
        self.store.place_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2, reason='Third hold')
        inside = self.store.execution_status(
            TENANT_A, 'req-hold', now='2026-07-01T14:00:00Z')
        self.assertFalse(inside['eligible'])
        self.assertEqual(inside['reason'], 'legal_hold')
        self.assertEqual(inside['window_state'], 'open')
        self.assertTrue(inside['legal_hold'])
        with self.assertRaises(pdr.DeletionRequestLegalHoldError):
            self.store.schedule_execution_window(
                TENANT_A, 'req-hold', actor=ACTOR_2,
                window_start='2026-07-01T16:00:00Z',
                window_end='2026-07-01T17:00:00Z',
                now='2026-07-01T12:10:00Z')
        self.store.release_legal_hold(
            TENANT_A, 'req-hold', actor=ACTOR_2, reason='Third release')
        after_release = self.store.execution_status(
            TENANT_A, 'req-hold', now='2026-07-01T14:00:00Z')
        self.assertTrue(after_release['eligible'])
        self.assertIsNone(after_release['reason'])
        self.assertEqual(after_release['window_state'], 'open')
        event_types = [e['event_type'] for e in self.store.get_request(
            TENANT_A, 'req-hold')['audit_events']]
        self.assertEqual(event_types, [
            'submitted', 'legal_hold_placed', 'legal_hold_released',
            'approved', 'legal_hold_placed', 'legal_hold_released',
            'execution_window_scheduled', 'legal_hold_placed',
            'legal_hold_released',
        ])

        # Denial remains possible while held; release/hold errors are safe.
        self.submit('req-deny-held')
        self.store.place_legal_hold(
            TENANT_A, 'req-deny-held', actor=ACTOR_2, reason='Hold before deny')
        denied = self.store.deny_request(
            TENANT_A, 'req-deny-held', actor=ACTOR_2, reason='Deny while held')
        self.assertEqual(denied['status'], 'denied')
        self.assertTrue(denied['legal_hold'])

    def test_persistence_reopen_append_only_events_and_tenant_isolation(self):
        self.schedule_open_window('req-a')
        self.store.place_legal_hold(
            TENANT_A, 'req-a', actor=ACTOR_2, reason='Persist hold')
        self.store.submit_request(
            TENANT_B, categories=['documents'], reason='Tenant B request',
            actor=ACTOR, request_id='req-b')
        before_a = self.store.get_request(TENANT_A, 'req-a')
        before_b = self.store.get_request(TENANT_B, 'req-b')
        events_a = self.store.list_audit_events(TENANT_A, request_id='req-a')
        self.assertEqual(len(events_a), 4)
        self.store.close()
        self.store = pdr.PilotDeletionRequestStore(
            self.path, now=lambda: datetime(2026, 7, 1, 14, 0, tzinfo=UTC))
        self.addCleanup(self.store.close)
        reopened_a = self.store.get_request(TENANT_A, 'req-a')
        self.assertEqual(reopened_a, before_a)
        self.assertEqual(reopened_a['status'], 'approved')
        self.assertTrue(reopened_a['legal_hold'])
        self.assertEqual(reopened_a['window_start'],
                         '2026-07-01T13:00:00+00:00')
        self.assertEqual(reopened_a['window_end'],
                         '2026-07-01T15:00:00+00:00')
        self.assertEqual(self.store.list_audit_events(
            TENANT_A, request_id='req-a'), events_a)
        self.assertEqual(self.store.get_request(TENANT_B, 'req-b'), before_b)
        self.assertEqual(self.store.get_request(TENANT_B, 'req-b')['status'],
                         'pending')
        self.assertIsNone(self.store.get_request(TENANT_B, 'req-a'))
        self.assertIsNone(self.store.get_request(TENANT_B, 'missing'))
        with self.assertRaises(pdr.DeletionRequestNotFoundError):
            self.store.release_legal_hold(
                TENANT_B, 'req-a', actor=ACTOR_2, reason='Foreign release')
        self.assertEqual(self.store.get_request(TENANT_A, 'req-a'), before_a)
        status = self.store.execution_status(TENANT_A, 'req-a')
        self.assertFalse(status['eligible'])
        self.assertEqual(status['reason'], 'legal_hold')

        # Event records are append-only at the SQLite layer.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pdr.EVENTS_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdr.EVENTS_TABLE} SET actor=? WHERE id=1',
                    ('tampered',))
        self.assertEqual(self.store.list_audit_events(
            TENANT_A, request_id='req-a'), events_a)

    def test_no_actual_deletion_no_external_calls_and_secret_free_errors(self):
        marker_path = Path(self.tmp.name) / 'synthetic-customer-data.txt'
        marker_path.write_text('SYNTHETIC-A326-NO-DELETE-CONTENT', encoding='utf-8')
        before_files = sorted(p.name for p in Path(self.tmp.name).iterdir())
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')):
            self.schedule_open_window('req-offline')
            self.store.place_legal_hold(
                TENANT_A, 'req-offline', actor=ACTOR_2, reason='Offline hold')
            self.store.release_legal_hold(
                TENANT_A, 'req-offline', actor=ACTOR_2, reason='Offline release')
            status = self.store.execution_status(
                TENANT_A, 'req-offline', now='2026-07-01T14:00:00Z')
            self.assertTrue(status['eligible'])
            self.assertTrue(status['dry_run'])
            self.assertFalse(status['deletion_performed'])
            self.assertEqual(status['external_calls'], 0)
            record = self.store.get_request(TENANT_A, 'req-offline')
            json.dumps(record, allow_nan=False)
            json.dumps(status, allow_nan=False)
            self.assertNotIn(self.tmp.name, json.dumps(record) + json.dumps(status))
            self.assertNotIn(SECRET_MARKER, json.dumps(record) + json.dumps(status))
        self.assertTrue(marker_path.is_file())
        self.assertEqual(marker_path.read_text(encoding='utf-8'),
                         'SYNTHETIC-A326-NO-DELETE-CONTENT')
        after_files = sorted(p.name for p in Path(self.tmp.name).iterdir())
        # Only the request ledger file was created; target file untouched.
        self.assertEqual(set(before_files) | {self.path.name}, set(after_files))
        for _ in range(3):
            status = self.store.execution_status(
                TENANT_A, 'req-offline', now='2026-07-01T14:00:00Z')
            self.assertFalse(status['deletion_performed'])
            self.assertEqual(status['external_calls'], 0)

        # Secret markers in invalid inputs are never echoed by errors.
        bad_inputs = [
            lambda: self.submit('req-secret', reason=SECRET_TEXT),
            lambda: self.submit('req-secret2', actor=SECRET_TEXT),
            lambda: self.store.approve_request(
                TENANT_A, 'req-secret3', actor=SECRET_TEXT),
            lambda: self.store.deny_request(
                TENANT_A, 'req-secret4', actor=ACTOR, reason=SECRET_TEXT),
            lambda: self.store.place_legal_hold(
                TENANT_A, 'req-secret5', actor=ACTOR, reason=SECRET_TEXT),
            lambda: self.submit('req-secret6',
                                reason=f'Bearer {SECRET_MARKER}'),
            lambda: self.store.deny_request(
                TENANT_A, 'missing', actor=ACTOR, reason=SECRET_TEXT),
        ]
        for action in bad_inputs:
            with self.assertRaises(pdr.DeletionRequestError) as caught:
                action()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(SECRET_TEXT, str(caught.exception))

    def test_validation_categories_ids_clock_and_storage_errors(self):
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(pdr.DeletionRequestValidationError):
                    self.store.get_request(bad_tenant, 'req-1')
        category_cases = [
            (None, 'At least one deletion category is required'),
            ([], 'At least one deletion category is required'),
            ('readings', 'Deletion categories must be a non-empty list of allowed categories'),
            (b'readings', 'Deletion categories must be a non-empty list of allowed categories'),
            ({'readings': True},
             'Deletion categories must be a non-empty list of allowed categories'),
            (['unknown'], 'Unknown deletion category'),
            ([123], 'Unknown deletion category'),
            (['auth_audit'],
             'Protected data categories cannot be requested for deletion'),
            (['readings', 'pilot_audit'],
             'Protected data categories cannot be requested for deletion'),
            (['readings', 'readings'], 'Deletion categories must be unique'),
            (['readings', 'feedback', 'documents', 'readings'],
             'Deletion categories must be unique'),
        ]
        for categories, message in category_cases:
            with self.subTest(categories=categories):
                with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                    self.store.submit_request(
                        TENANT_A, categories=categories,
                        reason='Synthetic data deletion request', actor=ACTOR,
                        request_id='req-bad-cat')
                self.assertEqual(str(caught.exception), message)
        for bad_id in ('', ' req', 'req ', 'bad id', 'x' * 65, 'bad\nid',
                       'bad/id', 123, f'bad {SECRET_MARKER}'):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                    self.submit(bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '   ', 'a' * 255, 'bad\nactor', 'x\x00y',
                          'token=abc', 123):
            with self.subTest(bad_actor=bad_actor):
                with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                    self.submit('req-bad-actor', actor=bad_actor)
                self.assertNotIn('token=abc', str(caught.exception))
        for bad_reason in ('', '   ', 'r' * 501, 'bad\r\nreason', 'secret=abc',
                           123):
            with self.subTest(bad_reason=bad_reason):
                with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                    self.submit('req-bad-reason', reason=bad_reason)
                self.assertNotIn('secret=abc', str(caught.exception))

        with self.assertRaises(pdr.DeletionRequestValidationError):
            pdr.PilotDeletionRequestStore(self.path, now='not-callable')
        with self.assertRaises(pdr.DeletionRequestValidationError):
            pdr.PilotDeletionRequestStore(self.path, id_generator='not-callable')
        bad_clocks = [
            lambda: datetime(2026, 7, 1, 12, 0),
            lambda: 'not-a-date',
            lambda: True,
            lambda: float('nan'),
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ]
        for clock in bad_clocks:
            store = pdr.PilotDeletionRequestStore(':memory:', now=clock)
            self.addCleanup(store.close)
            with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
                store.submit_request(
                    TENANT_A, categories=['readings'], reason='Clock test',
                    actor=ACTOR, request_id='clock-1')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pdr.DeletionRequestValidationError) as caught:
            self.store.list_requests(TENANT_A, status='unknown')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_requests(TENANT_A), [])

        # Storage failures are safe/no path leak; close/context manager works.
        bad_path = Path(self.tmp.name) / 'not-a-db-file'
        bad_path.mkdir()
        with self.assertRaises(pdr.DeletionRequestStorageError) as caught:
            pdr.PilotDeletionRequestStore(bad_path).close()
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pdr.PilotDeletionRequestStore(
            ':memory:', now=lambda: date(2026, 7, 1))
        closed.close()
        with self.assertRaises(pdr.DeletionRequestStorageError):
            closed.list_requests(TENANT_A)
        with pdr.PilotDeletionRequestStore(
                ':memory:', now=lambda: date(2026, 7, 1)) as memory:
            record = memory.submit_request(
                TENANT_A, categories=['readings'], reason='Date clock check',
                actor=ACTOR, request_id='mem-1')
            self.assertEqual(record['created_at'],
                             '2026-07-01T00:00:00+00:00')
            self.assertEqual(memory.list_requests(TENANT_A)[0]['request_id'],
                             'mem-1')


if __name__ == '__main__':
    unittest.main()

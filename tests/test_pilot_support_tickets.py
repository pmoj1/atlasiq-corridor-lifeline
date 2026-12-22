"""A446 deterministic synthetic tests for tenant support ticket registry.

Temp SQLite/in-memory fixtures, injected clocks and loopback-free local only; no
email/notification sending, customer/contact personal data, secrets, network,
provider calls, deployment or external actions. Proves caller-supplied labels/
comments, priority/category/status lifecycle, append-only events/comments,
assignment, SLA due evaluation at explicit/injected UTC instants, deterministic
list/rollup queries, strict tenant isolation and private storage protections.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_support_tickets as st

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
EVAL_BEFORE = T0 + timedelta(hours=1)
EVAL_DUE = T0 + timedelta(hours=2)
EVAL_AFTER = T0 + timedelta(hours=3)
TENANT_A = 'ten_a446_alpha'
TENANT_B = 'ten_a446_beta'
SECRET_MARKER = 'SYNTHETIC-A446-SECRET-MARKER-7d1c'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'tkt_' + 'a' * 24
FIXED_ID_B = 'tkt_' + 'b' * 24
RECORD_KEYS = {
    'ticket_id', 'tenant_id', 'subject_label', 'category_label', 'priority',
    'status', 'is_open', 'is_triaged', 'is_in_progress', 'is_waiting',
    'is_resolved', 'is_closed', 'assignment_label', 'is_assigned',
    'sla_due_at', 'evaluated_at', 'is_sla_due', 'is_sla_overdue', 'sla_state',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'resolved_at', 'closed_at', 'revision',
    'record_source', 'labels_only', 'email_sent', 'notification_sent',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'ticket_id', 'action', 'actor', 'at', 'detail',
}
COMMENT_KEYS = {
    'comment_id', 'tenant_id', 'ticket_id', 'comment_label', 'comment_text',
    'actor', 'at', 'record_source', 'labels_only', 'email_sent',
    'notification_sent', 'external_calls',
}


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
        'subject_label': '  Synthetic Printer Issue 001  ',
        'category_label': '  Synthetic Hardware Category  ',
        'priority': 'normal',
        'assignment_label': '  Synthetic Agent Alpha  ',
        'sla_due_at': T0 + timedelta(hours=4),
        'actor': '  synthetic-support-coordinator  ',
    }
    value.update(overrides)
    return value


class SupportTicketBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = st.PilotSupportTicketRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=st.SupportTicketError,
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


class CreateValidationTests(SupportTicketBase):
    def test_create_exact_keys_labels_priority_sla_honesty_redaction_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_ticket(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['ticket_id'],
             created['subject_label'], created['category_label'],
             created['priority'], created['status'], created['is_open'],
             created['is_triaged'], created['is_in_progress'],
             created['is_waiting'], created['is_resolved'],
             created['is_closed'], created['assignment_label'],
             created['is_assigned'], created['sla_due_at'],
             created['evaluated_at'], created['is_sla_due'],
             created['is_sla_overdue'], created['sla_state'],
             created['created_at'], created['created_by'],
             created['updated_at'], created['updated_by'],
             created['status_changed_at'], created['resolved_at'],
             created['closed_at'], created['revision'], created['record_source'],
             created['labels_only'], created['email_sent'],
             created['notification_sent'], created['external_calls']),
            (TENANT_A, 'tkt_' + '0' * 23 + '1', 'Synthetic Printer Issue 001',
             'Synthetic Hardware Category', 'normal', 'open', True, False,
             False, False, False, False, 'Synthetic Agent Alpha', True,
             iso(T0 + timedelta(hours=4)), iso(T0), False, False, 'on_track',
             iso(T0), 'synthetic-support-coordinator', iso(T0),
             'synthetic-support-coordinator', iso(T0), None, None, 1,
             'caller_supplied_synthetic', True, False, False, 0))
        self.assertEqual(
            store.get_ticket(TENANT_A, created['ticket_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['ticket_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['ticket_id'], 'created',
             'synthetic-support-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'subject_label': 'Synthetic Printer Issue 001',
            'category_label': 'Synthetic Hardware Category',
            'priority': 'normal',
            'assignment_label': 'Synthetic Agent Alpha',
            'sla_due_at': iso(T0 + timedelta(hours=4)),
            'status': 'open',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'email_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        })

        # No assignment, timezone normalization and sensitive actor redaction.
        explicit_tz = timezone(timedelta(hours=8))
        due_plus8 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=explicit_tz)
        second = store.create_ticket(
            TENANT_A, **valid_args(
                subject_label='Synthetic Login Issue 002',
                category_label='Synthetic Access Category',
                priority='urgent', assignment_label=None,
                sla_due_at=due_plus8, actor=SECRET_ASSIGNMENT))
        self.assertEqual(
            (second['assignment_label'], second['is_assigned'],
             second['priority'], second['sla_due_at'],
             second['created_by'], second['sla_state']),
            (None, False, 'urgent', iso(T0 + timedelta(hours=4)),
             st.REDACTED, 'on_track'))
        self.assertEqual(store.list_events(
            TENANT_A, ticket_id=second['ticket_id'])[0]['actor'], st.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_tickets(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (st.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_ticket(value, **base),
                st.SupportTicketValidationError, status=422)
        for key, max_chars in (
                ('subject_label', st.MAX_SUBJECT_CHARS),
                ('category_label', st.MAX_CATEGORY_CHARS)):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (max_chars + 1), SECRET_ASSIGNMENT,
                        EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_ticket(
                        TENANT_A, **kwargs),
                    st.SupportTicketValidationError, status=422)
        for bad in (123, '', '   ', 'bad\nlabel',
                    'x' * (st.MAX_ASSIGNMENT_CHARS + 1),
                    SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                    URL_FIXTURE):
            self.assert_safe_error(
                lambda value=bad: store.create_ticket(
                    TENANT_A, **valid_args(assignment_label=value)),
                st.SupportTicketValidationError, status=422)
        for bad_priority in (
                None, '', 'LOW', 'urgent ', 'critical', 123, True):
            self.assert_safe_error(
                lambda value=bad_priority: store.create_ticket(
                    TENANT_A, **valid_args(priority=value)),
                st.SupportTicketValidationError, status=422)
        for bad_due in (
                None, '', 'not-a-time', T0.replace(tzinfo=None),
                '2026-12-22T00:00:00', True, math.nan, math.inf, [], {}):
            self.assert_safe_error(
                lambda value=bad_due: store.create_ticket(
                    TENANT_A, **valid_args(sla_due_at=value)),
                st.SupportTicketValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (st.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_ticket(
                    TENANT_A, **valid_args(actor=value)),
                st.SupportTicketValidationError, status=422)
        for bad_id in ('', 'tkt_1', 'TKT_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_ticket(
                    TENANT_A, **base, ticket_id=value),
                st.SupportTicketValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'recipient': 'x'}, {'sender': 'x'}, {'message': 'x'},
                {'notify_url': URL_FIXTURE}, {'webhook': URL_FIXTURE},
                {'tracking_url': 'x'}, {'gps': '1,2'}, {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.create_ticket(
                    TENANT_A, **base, **values),
                st.SupportTicketValidationError, status=422)
        self.assertEqual(store.list_tickets(TENANT_A)['count'], before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_tickets(TENANT_B)['items'], [])


class LifecycleAssignmentTests(SupportTicketBase):
    def test_status_lifecycle_graph_wrappers_events_and_terminal_closed(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_ticket(TENANT_A, **valid_args())
        tid = first['ticket_id']
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, tid, 'open'),
            st.SupportTicketStateError, status=409)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, tid, 'resolved'),
            st.SupportTicketStateError, status=409)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, tid, 'waiting'),
            st.SupportTicketStateError, status=409)
        triaged = store.triage_ticket(
            TENANT_A, tid, actor='triage-actor', at=T0 + timedelta(hours=1))
        self.assertEqual(
            (triaged['status'], triaged['is_triaged'], triaged['revision'],
             triaged['updated_by'], triaged['resolved_at'], triaged['closed_at']),
            ('triaged', True, 2, 'triage-actor', None, None))
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, tid, 'open'),
            st.SupportTicketStateError, status=409)
        started = store.start_ticket(
            TENANT_A, tid, actor='work-actor', at=T0 + timedelta(hours=2))
        self.assertEqual(started['status'], 'in_progress')
        waiting = store.wait_ticket(
            TENANT_A, tid, actor='wait-actor', at=T0 + timedelta(hours=3))
        self.assertEqual(waiting['status'], 'waiting')
        resumed = store.start_ticket(
            TENANT_A, tid, actor='work-actor', at=T0 + timedelta(hours=4))
        self.assertEqual(resumed['status'], 'in_progress')
        resolved = store.resolve_ticket(
            TENANT_A, tid, actor='resolver', at=T0 + timedelta(hours=5))
        self.assertEqual(
            (resolved['status'], resolved['is_resolved'],
             resolved['resolved_at'], resolved['closed_at'],
             resolved['revision']),
            ('resolved', True, iso(T0 + timedelta(hours=5)), None, 6))
        self.assert_safe_error(
            lambda: store.update_status(TENANT_A, tid, 'in_progress'),
            st.SupportTicketStateError, status=409)
        closed = store.close_ticket(
            TENANT_A, tid, actor='closer', at=T0 + timedelta(hours=6))
        self.assertEqual(
            (closed['status'], closed['is_closed'], closed['resolved_at'],
             closed['closed_at'], closed['revision']),
            ('closed', True, iso(T0 + timedelta(hours=5)),
             iso(T0 + timedelta(hours=6)), 7))
        before_closed = store.get_ticket(TENANT_A, tid)
        event_count = len(store.list_events(TENANT_A))
        for target in st.STATUSES:
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, tid, value),
                st.SupportTicketStateError, status=409)
        self.assertEqual(store.get_ticket(TENANT_A, tid), before_closed)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)
        events = store.list_events(TENANT_A, ticket_id=tid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created'] + ['status_changed'] * 6)
        self.assertEqual(
            [(item['detail']['from_status'], item['detail']['to_status'],
              item['detail']['revision']) for item in events[1:]],
            [('open', 'triaged', 2), ('triaged', 'in_progress', 3),
             ('in_progress', 'waiting', 4), ('waiting', 'in_progress', 5),
             ('in_progress', 'resolved', 6), ('resolved', 'closed', 7)])

        # Direct close from open and closed-ticket assignment refusal.
        direct = store.create_ticket(
            TENANT_A, **valid_args(subject_label='Synthetic Direct Close'))
        direct_closed = store.close_ticket(
            TENANT_A, direct['ticket_id'], at=T0 + timedelta(minutes=30))
        self.assertEqual(
            (direct_closed['status'], direct_closed['resolved_at'],
             direct_closed['closed_at']),
            ('closed', None, iso(T0 + timedelta(minutes=30))))
        self.assert_safe_error(
            lambda: store.assign_ticket(
                TENANT_A, direct['ticket_id'], 'Synthetic Agent Beta'),
            st.SupportTicketStateError, status=409)
        self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, direct['ticket_id'], 'open'),
            st.SupportTicketStateError, status=409)

        for bad_status in (None, '', 'Open', 'pending', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, first['ticket_id'], value),
                st.SupportTicketValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'tkt_' + 'f' * 24, 'closed'),
            st.SupportTicketNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Support ticket not found')

    def test_assignment_idempotence_reassignment_redaction_and_errors(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        ticket = store.create_ticket(TENANT_A, **valid_args())
        tid = ticket['ticket_id']
        same = store.assign_ticket(
            TENANT_A, tid, '  synthetic agent alpha  ', at=T0)
        self.assertEqual(same, ticket)
        self.assertEqual(same['revision'], 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)
        moved = store.assign_ticket(
            TENANT_A, tid, '  Synthetic Agent Beta  ',
            actor='lead', at=T0 + timedelta(minutes=2))
        self.assertEqual(
            (moved['assignment_label'], moved['updated_by'], moved['revision'],
             moved['updated_at'], moved['status']),
            ('Synthetic Agent Beta', 'lead', 2,
             iso(T0 + timedelta(minutes=2)), 'open'))
        self.assertEqual(store.list_events(
            TENANT_A, ticket_id=tid)[-1]['detail'], {
                'from_assignment_label': 'Synthetic Agent Alpha',
                'to_assignment_label': 'Synthetic Agent Beta',
                'revision': 2})
        redacted = store.assign_ticket(
            TENANT_A, tid, 'Synthetic Agent Gamma',
            actor=SECRET_ASSIGNMENT, at=T0 + timedelta(minutes=3))
        self.assertEqual(redacted['updated_by'], st.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, ticket_id=tid)[-1]['actor'], st.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_label in (None, 123, '', '   ', 'bad\nassign',
                          'x' * (st.MAX_ASSIGNMENT_CHARS + 1),
                          SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                          URL_FIXTURE):
            if bad_label is None:
                self.assert_safe_error(
                    lambda: store.assign_ticket(TENANT_A, tid, None),
                    st.SupportTicketValidationError, status=422)
            else:
                self.assert_safe_error(
                    lambda value=bad_label: store.assign_ticket(
                        TENANT_A, tid, value),
                    st.SupportTicketValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor',
                          'a' * (st.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.assign_ticket(
                    TENANT_A, tid, 'Synthetic Agent Delta', actor=value),
                st.SupportTicketValidationError, status=422)
        self.assert_safe_error(
            lambda: store.assign_ticket(
                TENANT_A, 'tkt_' + 'f' * 24, 'Synthetic Agent Beta'),
            st.SupportTicketNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.assign_ticket(
                TENANT_B, tid, 'Synthetic Agent Beta'),
            st.SupportTicketNotFoundError, status=404)


class CommentHistoryTests(SupportTicketBase):
    def test_comments_append_only_validation_events_and_tenant_scope(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        ticket = store.create_ticket(TENANT_A, **valid_args())
        tid = ticket['ticket_id']
        first = store.add_comment(
            TENANT_A, tid, '  Initial Triage Note  ',
            '  Synthetic printer queue idle\nSecond line\tchecked.  ',
            actor='support-agent', at=T0 + timedelta(minutes=5))
        self.assertEqual(set(first), COMMENT_KEYS)
        self.assertEqual(first, {
            'comment_id': 1, 'tenant_id': TENANT_A, 'ticket_id': tid,
            'comment_label': 'Initial Triage Note',
            'comment_text': 'Synthetic printer queue idle\nSecond line\tchecked.',
            'actor': 'support-agent',
            'at': iso(T0 + timedelta(minutes=5)),
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True, 'email_sent': False,
            'notification_sent': False, 'external_calls': 0})
        second = store.add_comment(
            TENANT_A, tid, 'Follow Up Note', 'Synthetic follow up label',
            actor=SECRET_ASSIGNMENT, at=T0 + timedelta(minutes=10))
        self.assertEqual(second['actor'], st.REDACTED)
        self.assertEqual(second['comment_id'], 2)
        comments = store.list_comments(TENANT_A, tid)
        self.assertEqual(comments, [first, second])
        self.assertEqual(store.list_ticket_comments(TENANT_A, tid), comments)
        self.assertEqual(store.list_comments(TENANT_A, tid, limit=1, offset=1),
                         [second])
        events = store.list_events(TENANT_A, ticket_id=tid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'comment_added', 'comment_added'])
        self.assertEqual(events[1]['detail'], {
            'comment_id': 1, 'comment_label': 'Initial Triage Note',
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True, 'email_sent': False,
            'notification_sent': False, 'external_calls': 0})
        self.assertNotIn('Synthetic printer queue idle',
                         json.dumps(events[1]['detail']))
        self.assertEqual(
            len(store.list_events(TENANT_A, action='comment_added')), 2)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [comments, events], sort_keys=True))

        before_comments = len(store.list_comments(TENANT_A, tid))
        before_events = len(store.list_events(TENANT_A))
        for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                          'x' * (st.MAX_COMMENT_LABEL_CHARS + 1),
                          SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                          URL_FIXTURE):
            self.assert_safe_error(
                lambda value=bad_label: store.add_comment(
                    TENANT_A, tid, value, 'Synthetic body'),
                st.SupportTicketValidationError, status=422)
        for bad_text in (
                None, 123, '', '   ', 'bad\x00text', 'bad\x0btext',
                'x' * (st.MAX_COMMENT_TEXT_CHARS + 1),
                SECRET_ASSIGNMENT, 'mail ' + EMAIL_FIXTURE,
                'call ' + PHONE_FIXTURE, URL_FIXTURE, '\ud800'):
            self.assert_safe_error(
                lambda value=bad_text: store.add_comment(
                    TENANT_A, tid, 'Synthetic Label', value),
                st.SupportTicketValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor',
                          'a' * (st.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.add_comment(
                    TENANT_A, tid, 'Synthetic Label', 'Synthetic body',
                    actor=value),
                st.SupportTicketValidationError, status=422)
        self.assert_safe_error(
            lambda: store.add_comment(
                TENANT_A, tid, 'Synthetic Label', 'Synthetic body',
                extra_field='x'),
            st.SupportTicketValidationError, status=422)
        self.assert_safe_error(
            lambda: store.add_comment(
                TENANT_A, 'tkt_' + 'f' * 24, 'Synthetic Label',
                'Synthetic body'),
            st.SupportTicketNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.add_comment(
                TENANT_B, tid, 'Synthetic Label', 'Synthetic body'),
            st.SupportTicketNotFoundError, status=404)
        self.assertEqual(len(store.list_comments(TENANT_A, tid)),
                         before_comments)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_comments(TENANT_B, tid), [])
        self.assertEqual(store.list_comments(TENANT_A, 'tkt_' + 'f' * 24), [])
        self.assertEqual(store.list_tickets(TENANT_B)['items'], [])
        for kwargs in (
                {'limit': 0}, {'limit': True}, {'offset': -1},
                {'offset': st.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_comments(
                    TENANT_A, tid, **values),
                st.SupportTicketValidationError, status=422)
        self.assert_safe_error(
            lambda: store.list_comments(TENANT_A, 'bad-id'),
            st.SupportTicketValidationError, status=422)


class SlaQueriesRollupsTests(SupportTicketBase):
    def _seed_six(self):
        clock = FakeClock([EVAL_AFTER])
        ids = ['tkt_' + str(n) * 24 for n in range(1, 7)]
        store = self.make_store(now=clock, id_generator=DeterministicIds(ids))
        specs = [
            ('low', 'Category Alpha', 'Agent One', 'open'),
            ('normal', 'Category Alpha', None, 'triaged'),
            ('high', 'Category Beta', 'Agent Two', 'in_progress'),
            ('urgent', 'Category Beta', 'Agent One', 'waiting'),
            ('normal', 'Category Alpha', 'Agent Two', 'resolved'),
            ('high', 'Category Gamma', None, 'closed'),
        ]
        created = []
        for idx, (priority, category, assignee, target) in enumerate(specs):
            ticket = store.create_ticket(
                TENANT_A, **valid_args(
                    subject_label=f'Synthetic Ticket {idx + 1:03d}',
                    category_label=category, priority=priority,
                    assignment_label=assignee,
                    sla_due_at=EVAL_DUE,
                    at=T0 + timedelta(minutes=idx + 1)))
            tid = ticket['ticket_id']
            if target == 'triaged':
                store.triage_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=7))
            elif target == 'in_progress':
                store.triage_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=7))
                store.start_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=8))
            elif target == 'waiting':
                store.triage_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=7))
                store.start_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=8))
                store.wait_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=9))
            elif target == 'resolved':
                store.triage_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=7))
                store.start_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=8))
                store.resolve_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=10))
            elif target == 'closed':
                store.close_ticket(
                    TENANT_A, tid, at=T0 + timedelta(minutes=11))
            created.append(store.get_ticket(
                TENANT_A, tid, at=T0 + timedelta(minutes=idx + 1)))
        return store, created

    def test_sla_boundaries_list_filters_pagination_overdue_rollups_and_clock(self):
        store, tickets = self._seed_six()
        ids = [item['ticket_id'] for item in tickets]
        clock = store._now
        # Explicit boundary evaluations.
        before = store.get_ticket(TENANT_A, ids[0], at=EVAL_BEFORE)
        self.assertEqual(
            (before['sla_state'], before['is_sla_due'],
             before['is_sla_overdue']),
            ('on_track', False, False))
        due = store.get_ticket(TENANT_A, ids[0], at=EVAL_DUE)
        self.assertEqual(
            (due['sla_state'], due['is_sla_due'], due['is_sla_overdue']),
            ('due', True, False))
        after = store.get_ticket(TENANT_A, ids[0], at=EVAL_AFTER)
        self.assertEqual(
            (after['sla_state'], after['is_sla_due'], after['is_sla_overdue']),
            ('overdue', True, True))
        for idx in (4, 5):
            inactive = store.get_ticket(TENANT_A, ids[idx], at=EVAL_AFTER)
            self.assertEqual(
                (inactive['sla_state'], inactive['is_sla_due'],
                 inactive['is_sla_overdue']),
                ('inactive', False, False))

        listing = store.list_tickets(TENANT_A, at=EVAL_AFTER)
        self.assertEqual(set(listing), {'items', 'count', 'evaluated_at'})
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['evaluated_at'], iso(EVAL_AFTER))
        self.assertEqual([item['ticket_id'] for item in listing['items']], ids[::-1])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, status='open', at=EVAL_AFTER)['items']], [ids[0]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, priority='high', at=EVAL_AFTER)['items']],
            [ids[5], ids[2]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, category_label='  category alpha  ',
                at=EVAL_AFTER)['items']],
            [ids[4], ids[1], ids[0]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, assignment_label='  agent one  ',
                at=EVAL_AFTER)['items']],
            [ids[3], ids[0]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, assigned=True, at=EVAL_AFTER)['items']],
            [ids[4], ids[3], ids[2], ids[0]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, assigned=False, at=EVAL_AFTER)['items']],
            [ids[5], ids[1]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, sla_overdue=True, at=EVAL_AFTER)['items']],
            [ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual(
            store.list_tickets(
                TENANT_A, sla_overdue=True, at=EVAL_DUE)['count'], 0)
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, status='waiting', at=EVAL_AFTER)['items']],
            [ids[3]])
        self.assertEqual(
            [item['ticket_id'] for item in store.list_tickets(
                TENANT_A, limit=2, offset=1, at=EVAL_AFTER)['items']],
            [ids[4], ids[3]])
        overdue = store.overdue_tickets(TENANT_A, at=EVAL_AFTER)
        self.assertEqual(overdue['count'], 4)
        self.assertEqual(
            [item['ticket_id'] for item in overdue['items']],
            [ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual(
            store.overdue_tickets(TENANT_A, at=EVAL_DUE)['count'], 0)
        # Clock drives default evaluation; explicit at bypasses a failing clock.
        clock.values = [EVAL_BEFORE]
        self.assertEqual(store.get_ticket(
            TENANT_A, ids[0])['sla_state'], 'on_track')
        clock.values = [EVAL_DUE]
        self.assertEqual(store.get_ticket(
            TENANT_A, ids[0])['sla_state'], 'due')
        clock.values = [EVAL_AFTER]
        self.assertEqual(store.get_ticket(
            TENANT_A, ids[0])['sla_state'], 'overdue')
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(store.get_ticket(
            TENANT_A, ids[0], at=EVAL_BEFORE)['sla_state'], 'on_track')
        self.assertEqual(store.rollups(
            TENANT_A, at=EVAL_BEFORE)['sla_overdue'], 0)
        plus8 = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone(
            timedelta(hours=8)))
        self.assertEqual(store.list_tickets(
            TENANT_A, at=plus8)['evaluated_at'], iso(EVAL_DUE))

        rollups = store.rollups(TENANT_A, at=EVAL_AFTER)
        self.assertEqual(rollups, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(EVAL_AFTER),
            'total': 6,
            'sla_due': 4,
            'sla_overdue': 4,
            'unassigned': 2,
            'by_status': {
                'open': 1, 'triaged': 1, 'in_progress': 1, 'waiting': 1,
                'resolved': 1, 'closed': 1},
            'by_priority': {
                'low': 1, 'normal': 2, 'high': 2, 'urgent': 1},
            'by_category': [
                {'category_label': 'Category Alpha', 'total': 3,
                 'sla_overdue': 2},
                {'category_label': 'Category Beta', 'total': 2,
                 'sla_overdue': 2},
                {'category_label': 'Category Gamma', 'total': 1,
                 'sla_overdue': 0},
            ],
            'by_assignee': [
                {'assignment_label': None, 'total': 2, 'sla_overdue': 1},
                {'assignment_label': 'Agent One', 'total': 2,
                 'sla_overdue': 2},
                {'assignment_label': 'Agent Two', 'total': 2,
                 'sla_overdue': 1},
            ],
        })
        self.assertEqual(store.rollups(TENANT_A, at=EVAL_DUE)['sla_overdue'], 0)
        self.assertEqual(store.rollups('ten_a446_unknown', at=EVAL_AFTER), {
            'tenant_id': 'ten_a446_unknown',
            'evaluated_at': iso(EVAL_AFTER), 'total': 0, 'sla_due': 0,
            'sla_overdue': 0, 'unassigned': 0,
            'by_status': {name: 0 for name in st.STATUSES},
            'by_priority': {name: 0 for name in st.PRIORITIES},
            'by_category': [], 'by_assignee': []})

        for kwargs in (
                {'status': 'pending'}, {'priority': 'critical'},
                {'category_label': SECRET_ASSIGNMENT},
                {'assignment_label': EMAIL_FIXTURE}, {'assigned': 1},
                {'sla_overdue': 'yes'}, {'limit': 0}, {'limit': True},
                {'offset': -1}, {'offset': st.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_tickets(
                    TENANT_A, at=EVAL_AFTER, **values),
                st.SupportTicketValidationError, status=422)
        for kwargs in ({'limit': 0}, {'offset': -1}, {'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.overdue_tickets(
                    TENANT_A, **values),
                st.SupportTicketValidationError, status=422)


class TenantIsolationTests(SupportTicketBase):
    def test_strict_tenant_isolation_same_ids_labels_status_and_history(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        a = store.create_ticket(
            TENANT_A, **valid_args(
                subject_label='Synthetic Shared Subject',
                category_label='Synthetic Shared Category',
                assignment_label='Synthetic Agent A', sla_due_at=EVAL_DUE),
            ticket_id=FIXED_ID_A)
        b = store.create_ticket(
            TENANT_B, **valid_args(
                subject_label='Synthetic Shared Subject',
                category_label='Synthetic Shared Category',
                assignment_label='Synthetic Agent B', sla_due_at=EVAL_DUE),
            ticket_id=FIXED_ID_A)
        self.assertEqual(
            (a['tenant_id'], b['tenant_id'], a['ticket_id'], b['ticket_id']),
            (TENANT_A, TENANT_B, FIXED_ID_A, FIXED_ID_A))
        store.triage_ticket(TENANT_A, FIXED_ID_A,
                            at=T0 + timedelta(minutes=1))
        store.add_comment(TENANT_A, FIXED_ID_A, 'A Note', 'Synthetic A body',
                          at=T0 + timedelta(minutes=2))
        self.assertEqual(store.get_ticket(
            TENANT_A, FIXED_ID_A, at=EVAL_AFTER)['status'], 'triaged')
        self.assertEqual(store.get_ticket(
            TENANT_B, FIXED_ID_A, at=EVAL_AFTER)['status'], 'open')
        self.assertEqual(store.get_ticket(
            TENANT_B, FIXED_ID_A, at=EVAL_AFTER)['assignment_label'],
            'Synthetic Agent B')
        self.assertEqual(len(store.list_comments(TENANT_A, FIXED_ID_A)), 1)
        self.assertEqual(store.list_comments(TENANT_B, FIXED_ID_A), [])
        self.assertEqual(len(store.list_events(TENANT_A)), 3)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_tickets(TENANT_A, at=EVAL_AFTER)['count'], 1)
        self.assertEqual(store.list_tickets(TENANT_B, at=EVAL_AFTER)['count'], 1)
        self.assertEqual(store.rollups(TENANT_A, at=EVAL_AFTER)['sla_overdue'], 1)
        self.assertEqual(store.rollups(TENANT_B, at=EVAL_AFTER)['sla_overdue'], 1)
        self.assert_safe_error(
            lambda: store.update_status(
                TENANT_B, FIXED_ID_B, 'triaged'),
            st.SupportTicketNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.assign_ticket(
                TENANT_B, FIXED_ID_B, 'Synthetic Agent X'),
            st.SupportTicketNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.add_comment(
                TENANT_B, FIXED_ID_B, 'Synthetic Label', 'Synthetic body'),
            st.SupportTicketNotFoundError, status=404)
        self.assertIsNone(store.get_ticket(TENANT_A, FIXED_ID_B))
        self.assertEqual(store.list_events(TENANT_A, ticket_id=FIXED_ID_B), [])
        self.assertEqual(store.list_comments(TENANT_A, FIXED_ID_B), [])
        self.assertEqual(store.list_tickets('ten_a446_unknown')['count'], 0)


class PersistenceTriggersTests(SupportTicketBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'support-tickets'
            path = private_dir / 'support_tickets.sqlite3'
            with st.PilotSupportTicketRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_ticket(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], st.REDACTED)
                store.triage_ticket(
                    TENANT_A, created['ticket_id'], at=T0 + timedelta(minutes=5))
                store.assign_ticket(
                    TENANT_A, created['ticket_id'], 'Synthetic Agent Beta',
                    actor='lead', at=T0 + timedelta(minutes=10))
                comment = store.add_comment(
                    TENANT_A, created['ticket_id'], 'Synthetic Note',
                    'Synthetic persisted comment body',
                    actor=SECRET_ASSIGNMENT,
                    at=T0 + timedelta(minutes=15))
                self.assertEqual(comment['actor'], st.REDACTED)
                final = store.close_ticket(
                    TENANT_A, created['ticket_id'], actor='closer',
                    at=T0 + timedelta(minutes=20))
                open_ticket = store.create_ticket(
                    TENANT_A, **valid_args(
                        subject_label='Synthetic Open Ticket'))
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
                    'pilot_support_tickets', 'pilot_support_ticket_events',
                    'pilot_support_ticket_comments'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_support_tickets)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_support_ticket_events)')}
                comment_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_support_ticket_comments)')}
                self.assertTrue({
                    'tenant_id', 'ticket_id', 'subject_label', 'subject_key',
                    'category_label', 'category_key', 'priority',
                    'assignment_label', 'assignment_key', 'sla_due_at',
                    'status', 'created_at', 'created_by', 'updated_at',
                    'updated_by', 'status_changed_at', 'resolved_at',
                    'closed_at', 'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'ticket_id', 'action', 'actor',
                    'at', 'detail'} <= event_columns)
                self.assertTrue({
                    'comment_id', 'tenant_id', 'ticket_id', 'comment_label',
                    'comment_text', 'actor', 'at'} <= comment_columns)
                for forbidden in (
                        'email', 'phone', 'contact', 'address', 'licence',
                        'license', 'customer', 'price', 'cost', 'currency',
                        'recipient', 'sender', 'message', 'webhook',
                        'tracking_url', 'gps', 'telematics', 'secret', 'token',
                        'password', 'notification'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
                    self.assertNotIn(forbidden, comment_columns)
            reopened = st.PilotSupportTicketRegistry(path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_ticket(
                TENANT_A, created['ticket_id'],
                at=T0 + timedelta(minutes=20)), final)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'assigned', 'comment_added',
                 'status_changed', 'created'])
            self.assertEqual(history[0]['actor'], st.REDACTED)
            self.assertEqual(history[1]['detail'], {
                'from_status': 'open', 'to_status': 'triaged', 'revision': 2})
            self.assertEqual(history[2]['detail'], {
                'from_assignment_label': 'Synthetic Agent Alpha',
                'to_assignment_label': 'Synthetic Agent Beta',
                'revision': 3})
            self.assertEqual(history[3]['detail']['comment_id'], 1)
            self.assertEqual(history[3]['actor'], st.REDACTED)
            self.assertEqual(reopened.list_comments(
                TENANT_A, created['ticket_id']), [comment])
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [final, comment, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_support_tickets WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_support_tickets SET subject_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_support_tickets SET category_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_support_tickets SET priority=? '
                 'WHERE tenant_id=?', ('low', TENANT_A)),
                ('UPDATE pilot_support_tickets SET sla_due_at=? '
                 'WHERE tenant_id=?', ('2027-01-01T00:00:00.000000+00:00',
                                       TENANT_A)),
                ('UPDATE pilot_support_tickets SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_support_tickets SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('open', TENANT_A)),
                ('UPDATE pilot_support_tickets SET assignment_label=?, '
                 'assignment_key=?, revision=revision+1 WHERE tenant_id=?',
                 ('tamper', 'tamper', TENANT_A)),
                ('UPDATE pilot_support_tickets SET status=?, '
                 'revision=revision+1 WHERE ticket_id=?',
                 ('resolved', open_ticket['ticket_id'])),
                ('UPDATE pilot_support_ticket_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_support_ticket_events WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_support_ticket_comments SET comment_text=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_support_ticket_comments WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_support_tickets '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_support_ticket_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 6)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_support_ticket_comments '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                row = db.execute(
                    'SELECT status, subject_label, assignment_label, '
                    'revision FROM pilot_support_tickets '
                    'WHERE tenant_id=? AND ticket_id=?',
                    (TENANT_A, created['ticket_id'])).fetchone()
                self.assertEqual(tuple(row), (
                    'closed', 'Synthetic Printer Issue 001',
                    'Synthetic Agent Beta', 4))
                open_row = db.execute(
                    'SELECT status, revision FROM pilot_support_tickets '
                    'WHERE ticket_id=?', (open_ticket['ticket_id'],)).fetchone()
                self.assertEqual(tuple(open_row), ('open', 1))
            self.assertEqual(reopened.get_ticket(
                TENANT_A, created['ticket_id'],
                at=T0 + timedelta(minutes=20)), final)

        source = Path(st.__file__).read_text(encoding='utf-8')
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
        self.assertNotIn('smtplib', source)
        self.assertEqual(st.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(st.STATUSES, (
            'open', 'triaged', 'in_progress', 'waiting', 'resolved', 'closed'))
        self.assertEqual(st.PRIORITIES, ('low', 'normal', 'high', 'urgent'))
        self.assertEqual(st.LEGAL_TRANSITIONS, {
            'open': ('triaged', 'in_progress', 'closed'),
            'triaged': ('in_progress', 'waiting', 'closed'),
            'in_progress': ('waiting', 'resolved', 'closed'),
            'waiting': ('in_progress', 'resolved', 'closed'),
            'resolved': ('closed',), 'closed': ()})
        self.assertEqual(st.EVENT_ACTIONS, (
            'created', 'status_changed', 'assigned', 'comment_added'))
        self.assertIs(st.PilotSupportTicketRegistry, st.PilotSupportTicketStore)
        self.assertIs(st.PilotSupportTicketRegistry, st.SupportTicketRegistry)
        self.assertIs(st.PilotSupportTicketRegistry, st.SupportTicketStore)


class ClockQuotaStorageTests(SupportTicketBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        due = T0 + timedelta(hours=4)
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = st.PilotSupportTicketRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            ticket = store.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due))
            self.assertEqual(ticket['created_at'], iso(T0), label)
            self.assertEqual(ticket['updated_at'], iso(T0), label)
            self.assertEqual(ticket['status_changed_at'], iso(T0), label)
            self.assertEqual(ticket['evaluated_at'], iso(T0), label)
            self.assertEqual(store.list_events(TENANT_A)[0]['at'], iso(T0))
        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 22, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('bad clock')))
            ticket = store.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due, at=at_value))
            self.assertEqual(ticket['created_at'], iso(T0))
            self.assertEqual(ticket['evaluated_at'], iso(T0))
            moved = store.triage_ticket(
                TENANT_A, ticket['ticket_id'], at=at_value)
            self.assertEqual(moved['status'], 'triaged')
            self.assertEqual(moved['updated_at'], iso(T0))
            assigned = store.assign_ticket(
                TENANT_A, ticket['ticket_id'], 'Synthetic Agent Beta',
                at=at_value)
            self.assertEqual(assigned['assignment_label'],
                             'Synthetic Agent Beta')
            comment = store.add_comment(
                TENANT_A, ticket['ticket_id'], 'Synthetic Label',
                'Synthetic body', at=at_value)
            self.assertEqual(comment['at'], iso(T0))
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = st.PilotSupportTicketRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_ticket(
                    TENANT_A, **valid_args(sla_due_at=due)),
                st.SupportTicketValidationError, status=422)
            ticket = store.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due, at=T0))
            self.assertEqual(ticket['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.triage_ticket(
                    TENANT_A, ticket['ticket_id']),
                st.SupportTicketValidationError, status=422)
        raising = st.PilotSupportTicketRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due)),
            st.SupportTicketValidationError, status=422)
        self.assertEqual(
            raising.list_tickets(TENANT_A, at=T0)['count'], 0)
        ticket = raising.create_ticket(
            TENANT_A, **valid_args(sla_due_at=due, at=T0))
        self.assertEqual(raising.rollups(TENANT_A, at=T0)['total'], 1)
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.triage_ticket(
                    TENANT_A, ticket['ticket_id'], at=value),
                st.SupportTicketValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.list_tickets(
                    TENANT_A, at=value),
                st.SupportTicketValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.rollups(TENANT_A, at=value),
                st.SupportTicketValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad_at: raising.get_ticket(
                    TENANT_A, ticket['ticket_id'], at=value),
                st.SupportTicketValidationError, status=422)
        self.assertEqual(
            raising.get_ticket(TENANT_A, ticket['ticket_id'], at=T0), ticket)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_tickets_per_tenant=2)
        first = limited.create_ticket(
            TENANT_A, **valid_args(subject_label='Synthetic One',
                                   sla_due_at=due))
        second = limited.create_ticket(
            TENANT_A, **valid_args(subject_label='Synthetic Two',
                                   sla_due_at=due))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_ticket(
                TENANT_A, **valid_args(subject_label='Synthetic Three',
                                       sla_due_at=due)),
            st.SupportTicketLimitError, status=409)
        self.assertEqual(limited.list_tickets(TENANT_A, at=T0)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        b_first = limited.create_ticket(
            TENANT_B, **valid_args(sla_due_at=due))
        self.assertEqual(b_first['tenant_id'], TENANT_B)

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_ticket(
            TENANT_A, **valid_args(sla_due_at=due), ticket_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due),
                ticket_id=FIXED_ID_A),
            st.SupportTicketConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_tickets(TENANT_A, at=T0)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due)),
            st.SupportTicketValidationError, status=422)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_ticket(
                TENANT_A, **valid_args(sla_due_at=due)),
            st.SupportTicketValidationError, status=422)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_ticket(
            TENANT_A, **valid_args(sla_due_at=due))
        self.assertEqual(first_collision['ticket_id'], FIXED_ID_A)
        second_collision = collision.create_ticket(
            TENANT_A, **valid_args(
                subject_label='Synthetic Collision', sla_due_at=due))
        self.assertEqual(second_collision['ticket_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_ticket(
            TENANT_A, **valid_args(sla_due_at=due))['ticket_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_ticket(
                TENANT_A, **valid_args(
                    subject_label='Synthetic Duplicate', sla_due_at=due)),
            st.SupportTicketStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_tickets(TENANT_A, at=T0)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_ticket(
                    TENANT_A, **valid_args(sla_due_at=due)),
                lambda: closed.get_ticket(TENANT_A, FIXED_ID_A),
                lambda: closed.list_tickets(TENANT_A),
                lambda: closed.overdue_tickets(TENANT_A),
                lambda: closed.rollups(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'triaged'),
                lambda: closed.assign_ticket(
                    TENANT_A, FIXED_ID_A, 'Synthetic Agent Beta'),
                lambda: closed.add_comment(
                    TENANT_A, FIXED_ID_A, 'Synthetic Label', 'Synthetic body'),
                lambda: closed.list_comments(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, st.SupportTicketStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_tickets_per_tenant': 0},
                       {'max_tickets_per_tenant': True},
                       {'max_tickets_per_tenant':
                        st.HARD_MAX_TICKETS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: st.PilotSupportTicketRegistry(
                    ':memory:', **values), st.SupportTicketError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'st-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'st.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: st.PilotSupportTicketRegistry(
                        value, now=FakeClock([T0])),
                    st.SupportTicketStorageError, status=503)


if __name__ == '__main__':
    unittest.main()

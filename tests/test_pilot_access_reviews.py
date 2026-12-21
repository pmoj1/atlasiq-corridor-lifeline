"""A348 deterministic synthetic tests for the pilot access-review registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/reviewer/actor/subject-snapshot fixtures only. No real users,
emails, credentials, network/provider/deployment/email calls are used.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_access_reviews import (
    CAMPAIGNS_TABLE,
    CAMPAIGN_ID_PATTERN,
    CAMPAIGN_STATUSES,
    DECISIONS,
    DECISION_STATES,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    ITEMS_TABLE,
    MAX_SUBJECTS_PER_CAMPAIGN,
    NAME_PATTERN,
    PilotAccessReviewRegistry,
    RAW_STATES,
    SUBJECT_ID_PATTERN,
    SUBJECT_ROLES,
    AccessReviewConflictError,
    AccessReviewError,
    AccessReviewNotFoundError,
    AccessReviewStateError,
    AccessReviewStorageError,
    AccessReviewValidationError,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a348_alpha'
TENANT_B = 'ten_a348_bravo'
TENANT_C = 'ten_a348_charlie'
CAMPAIGN_ID_ONE = 'acr_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A348-SECRET-5e77'
CAMPAIGN_RE = re.compile(CAMPAIGN_ID_PATTERN)
CAMPAIGN_KEYS = {
    'campaign_id', 'tenant_id', 'name', 'reviewer', 'status',
    'is_overdue', 'is_completed', 'completed_late', 'due_at', 'created_at',
    'created_by', 'completed_at', 'completed_by', 'subject_count',
}
SUBJECT_KEYS = {
    'tenant_id', 'campaign_id', 'subject_id', 'role', 'decision',
    'is_decided', 'decided_by', 'decided_at',
}
SUMMARY_KEYS = {
    'tenant_id', 'campaign_id', 'name', 'reviewer', 'status', 'is_overdue',
    'is_completed', 'completed_late', 'total_subjects', 'approved_count',
    'revoked_count', 'pending_count', 'decided_count', 'completion_percent',
    'role_counts', 'pending_role_counts', 'due_at', 'created_at',
    'completed_at', 'completed_by',
}
WRAPPER_KEYS = {'subject', 'campaign', 'changed', 'campaign_completed'}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'campaign_id', 'subject_id', 'action', 'actor',
    'at', 'detail',
}
DEFAULT_SUBJECTS = [
    {'subject_id': 'usr_charlie', 'role': 'member'},
    {'subject_id': 'usr_alpha', 'role': 'admin'},
    {'subject_id': 'usr_bravo', 'role': 'member'},
]


class AccessReviewBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'access_reviews.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'acr_%024x' % self._sequence

        self.registry = PilotAccessReviewRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, name='q4_2026_review', *, tenant=TENANT_A,
               reviewer='reviewer-admin', subjects=None, due_at=T0 + 3600,
               actor='tenant-admin-actor'):
        if subjects is None:
            subjects = DEFAULT_SUBJECTS
        return self.registry.create_campaign(
            tenant, name, reviewer=reviewer, subjects=subjects, due_at=due_at,
            actor=actor)

    def decide(self, campaign_id, subject_id='usr_alpha', decision='approve',
               *, tenant=TENANT_A, actor='reviewer-admin'):
        return self.registry.decide_subject(
            tenant, campaign_id, subject_id, decision=decision, actor=actor)

    def summary(self, campaign_id, *, tenant=TENANT_A):
        return self.registry.completion_summary(tenant, campaign_id)

    def db_dump(self):
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            rows = {}
            for table in tables:
                rows[table] = db.execute(
                    'SELECT * FROM ' + table).fetchall()
        return tables, json.dumps(rows).lower()


class AccessReviewLifecycleTests(AccessReviewBase):
    def test_create_campaign_snapshot_fields_events_duplicate_name_and_exact_keys(self):
        created = self.create()
        self.assertEqual(set(created), CAMPAIGN_KEYS)
        self.assertRegex(created['campaign_id'], CAMPAIGN_RE)
        self.assertEqual(created['campaign_id'], CAMPAIGN_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['name'], 'q4_2026_review')
        self.assertEqual(created['reviewer'], 'reviewer-admin')
        self.assertEqual(created['status'], 'open')
        self.assertIs(created['is_overdue'], False)
        self.assertIs(created['is_completed'], False)
        self.assertIs(created['completed_late'], False)
        self.assertEqual(created['due_at'], T0 + 3600)
        self.assertEqual(created['created_at'], T0)
        self.assertEqual(created['created_by'], 'tenant-admin-actor')
        self.assertIsNone(created['completed_at'])
        self.assertIsNone(created['completed_by'])
        self.assertEqual(created['subject_count'], 3)
        for forbidden in ('secret', 'password', 'token', 'cookie', 'email',
                          'price', 'customer'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_campaign(TENANT_A,
                                                     created['campaign_id']),
                         created)
        self.assertEqual(self.registry.list_campaigns(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_campaign(
            TENANT_A, 'acr_' + 'f' * 24))

        subjects = self.registry.list_subjects(TENANT_A,
                                               created['campaign_id'])
        self.assertEqual(subjects['count'], 3)
        self.assertEqual(
            [item['subject_id'] for item in subjects['items']],
            ['usr_alpha', 'usr_bravo', 'usr_charlie'])
        self.assertEqual(
            [item['role'] for item in subjects['items']],
            ['admin', 'member', 'member'])
        for item in subjects['items']:
            self.assertEqual(set(item), SUBJECT_KEYS)
            self.assertEqual(item['tenant_id'], TENANT_A)
            self.assertEqual(item['campaign_id'], CAMPAIGN_ID_ONE)
            self.assertEqual(item['decision'], 'pending')
            self.assertIs(item['is_decided'], False)
            self.assertIsNone(item['decided_by'])
            self.assertIsNone(item['decided_at'])
        self.assertEqual(
            self.registry.get_subject(TENANT_A, CAMPAIGN_ID_ONE, 'usr_bravo'),
            subjects['items'][1])
        self.assertIsNone(self.registry.get_subject(
            TENANT_A, CAMPAIGN_ID_ONE, 'usr_missing'))
        self.assertEqual(
            self.registry.list_subjects(TENANT_A, 'acr_' + 'e' * 24),
            {'items': [], 'count': 0})

        summary = self.summary(CAMPAIGN_ID_ONE)
        self.assertEqual(set(summary), SUMMARY_KEYS)
        self.assertEqual(summary['tenant_id'], TENANT_A)
        self.assertEqual(summary['campaign_id'], CAMPAIGN_ID_ONE)
        self.assertEqual(summary['name'], 'q4_2026_review')
        self.assertEqual(summary['reviewer'], 'reviewer-admin')
        self.assertEqual(summary['status'], 'open')
        self.assertIs(summary['is_overdue'], False)
        self.assertIs(summary['is_completed'], False)
        self.assertIs(summary['completed_late'], False)
        self.assertEqual(summary['total_subjects'], 3)
        self.assertEqual(summary['approved_count'], 0)
        self.assertEqual(summary['revoked_count'], 0)
        self.assertEqual(summary['pending_count'], 3)
        self.assertEqual(summary['decided_count'], 0)
        self.assertEqual(summary['completion_percent'], 0.0)
        self.assertEqual(summary['role_counts'], {'admin': 1, 'member': 2})
        self.assertEqual(summary['pending_role_counts'],
                         {'admin': 1, 'member': 2})
        self.assertEqual(summary['due_at'], T0 + 3600)
        self.assertEqual(summary['created_at'], T0)
        self.assertIsNone(summary['completed_at'])
        self.assertIsNone(summary['completed_by'])

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['campaign_id'], CAMPAIGN_ID_ONE)
        self.assertIsNone(event['subject_id'])
        self.assertEqual(event['action'], 'campaign_created')
        self.assertEqual(event['actor'], 'tenant-admin-actor')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {
            'subject_count': 3,
            'role_counts': {'admin': 1, 'member': 2},
            'due_at': T0 + 3600,
        })
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'access_reviews.sqlite3'})

        with self.assertRaises(AccessReviewConflictError) as caught:
            self.create()
        self.assertEqual(
            str(caught.exception),
            'access review campaign name already exists for this tenant')
        self.assertNotIn('q4_2026_review', str(caught.exception))
        self.assertEqual(self.registry.list_campaigns(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_campaigns(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(set(CAMPAIGN_STATUSES),
                         {'open', 'overdue', 'completed'})
        self.assertEqual(set(RAW_STATES), {'open', 'completed'})
        self.assertEqual(set(SUBJECT_ROLES), {'admin', 'member'})
        self.assertEqual(set(DECISIONS), {'approve', 'revoke'})
        self.assertEqual(set(DECISION_STATES),
                         {'pending', 'approve', 'revoke'})
        self.assertEqual(set(EVENT_ACTIONS), {
            'campaign_created', 'subject_approved', 'subject_revoked',
            'campaign_completed'})
        self.assertTrue(re.fullmatch(NAME_PATTERN, 'q4_2026_review'))
        self.assertTrue(re.fullmatch(SUBJECT_ID_PATTERN, 'usr_alpha'))

    def test_decisions_reviewer_only_final_idempotent_and_auto_completion(self):
        created = self.create(due_at=T0 + 1000)
        campaign_id = created['campaign_id']
        with self.assertRaises(AccessReviewStateError) as caught:
            self.decide(campaign_id, 'usr_alpha', 'approve',
                        actor='someone-else')
        self.assertEqual(
            str(caught.exception),
            'only the assigned reviewer may decide access reviews')
        self.assertNotIn('someone-else', str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        with self.assertRaises(AccessReviewNotFoundError) as caught:
            self.decide(campaign_id, 'usr_missing', 'approve')
        self.assertEqual(str(caught.exception),
                         'Access review subject not found')
        self.assertNotIn('usr_missing', str(caught.exception))
        with self.assertRaises(AccessReviewNotFoundError) as caught:
            self.decide('acr_' + 'f' * 24, 'usr_alpha', 'approve')
        self.assertEqual(str(caught.exception),
                         'Access review campaign not found')
        self.assertNotIn('acr_' + 'f' * 24, str(caught.exception))
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.decide(campaign_id, 'usr_alpha', 'approved')
        self.assertEqual(str(caught.exception),
                         'decision must be one of: approve, revoke')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        first = self.decide(campaign_id, 'usr_alpha', 'approve')
        self.assertEqual(set(first), WRAPPER_KEYS)
        self.assertIs(first['changed'], True)
        self.assertIs(first['campaign_completed'], False)
        self.assertEqual(set(first['subject']), SUBJECT_KEYS)
        self.assertEqual(set(first['campaign']), CAMPAIGN_KEYS)
        self.assertEqual(first['subject']['decision'], 'approve')
        self.assertIs(first['subject']['is_decided'], True)
        self.assertEqual(first['subject']['decided_by'], 'reviewer-admin')
        self.assertEqual(first['subject']['decided_at'], T0)
        self.assertEqual(first['campaign']['status'], 'open')
        self.assertIsNone(first['campaign']['completed_at'])
        summary = self.summary(campaign_id)
        self.assertEqual(summary['status'], 'open')
        self.assertEqual(summary['approved_count'], 1)
        self.assertEqual(summary['revoked_count'], 0)
        self.assertEqual(summary['pending_count'], 2)
        self.assertEqual(summary['decided_count'], 1)
        self.assertEqual(summary['completion_percent'], 33.33)
        self.assertEqual(summary['role_counts'], {'admin': 1, 'member': 2})
        self.assertEqual(summary['pending_role_counts'],
                         {'admin': 0, 'member': 2})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['campaign_created', 'subject_approved'])
        self.assertEqual(events['items'][1]['subject_id'], 'usr_alpha')
        self.assertEqual(events['items'][1]['actor'], 'reviewer-admin')
        self.assertEqual(events['items'][1]['at'], T0)
        self.assertEqual(events['items'][1]['detail'],
                         {'role': 'admin', 'decision': 'approve'})

        self.advance(10)
        second = self.decide(campaign_id, 'usr_bravo', 'revoke')
        self.assertIs(second['changed'], True)
        self.assertIs(second['campaign_completed'], False)
        self.assertEqual(second['subject']['decision'], 'revoke')
        self.assertEqual(second['subject']['decided_at'], T0 + 10)
        summary = self.summary(campaign_id)
        self.assertEqual(summary['approved_count'], 1)
        self.assertEqual(summary['revoked_count'], 1)
        self.assertEqual(summary['pending_count'], 1)
        self.assertEqual(summary['decided_count'], 2)
        self.assertEqual(summary['completion_percent'], 66.67)
        self.assertEqual(summary['pending_role_counts'],
                         {'admin': 0, 'member': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['campaign_created', 'subject_approved',
                          'subject_revoked'])
        self.assertEqual(events['items'][2]['detail'],
                         {'role': 'member', 'decision': 'revoke'})
        self.assertEqual(events['items'][2]['at'], T0 + 10)

        repeat = self.decide(campaign_id, 'usr_alpha', 'approve')
        self.assertIs(repeat['changed'], False)
        self.assertIs(repeat['campaign_completed'], False)
        self.assertEqual(repeat['subject'], first['subject'])
        self.assertEqual(repeat['campaign'], second['campaign'])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        for subject_id, decision in (('usr_alpha', 'revoke'),
                                     ('usr_bravo', 'approve')):
            with self.assertRaises(AccessReviewStateError) as caught:
                self.decide(campaign_id, subject_id, decision)
            self.assertEqual(str(caught.exception),
                             'access review decision is final')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)

        self.advance(5)
        last = self.decide(campaign_id, 'usr_charlie', 'approve')
        self.assertIs(last['changed'], True)
        self.assertIs(last['campaign_completed'], True)
        self.assertEqual(last['subject']['decision'], 'approve')
        self.assertEqual(last['subject']['decided_at'], T0 + 15)
        self.assertEqual(last['campaign']['status'], 'completed')
        self.assertIs(last['campaign']['is_completed'], True)
        self.assertIs(last['campaign']['is_overdue'], False)
        self.assertIs(last['campaign']['completed_late'], False)
        self.assertEqual(last['campaign']['completed_at'], T0 + 15)
        self.assertEqual(last['campaign']['completed_by'], 'reviewer-admin')
        summary = self.summary(campaign_id)
        self.assertEqual(summary['status'], 'completed')
        self.assertIs(summary['is_completed'], True)
        self.assertIs(summary['is_overdue'], False)
        self.assertIs(summary['completed_late'], False)
        self.assertEqual(summary['total_subjects'], 3)
        self.assertEqual(summary['approved_count'], 2)
        self.assertEqual(summary['revoked_count'], 1)
        self.assertEqual(summary['pending_count'], 0)
        self.assertEqual(summary['decided_count'], 3)
        self.assertEqual(summary['completion_percent'], 100.0)
        self.assertEqual(summary['pending_role_counts'],
                         {'admin': 0, 'member': 0})
        self.assertEqual(summary['completed_at'], T0 + 15)
        self.assertEqual(summary['completed_by'], 'reviewer-admin')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['action'] for item in events['items']],
                         ['campaign_created', 'subject_approved',
                          'subject_revoked', 'subject_approved',
                          'campaign_completed'])
        completed_event = events['items'][4]
        self.assertIsNone(completed_event['subject_id'])
        self.assertEqual(completed_event['at'], T0 + 15)
        self.assertEqual(completed_event['detail'], {
            'total_subjects': 3, 'approved_count': 2, 'revoked_count': 1})
        self.assertEqual(
            self.registry.get_campaign(TENANT_A, campaign_id)['status'],
            'completed')

        repeat_after = self.decide(campaign_id, 'usr_charlie', 'approve')
        self.assertIs(repeat_after['changed'], False)
        self.assertIs(repeat_after['campaign_completed'], False)
        self.assertEqual(repeat_after['subject'], last['subject'])
        self.assertEqual(repeat_after['campaign']['status'], 'completed')
        with self.assertRaises(AccessReviewStateError) as caught:
            self.decide(campaign_id, 'usr_charlie', 'approve',
                        actor='someone-else')
        self.assertEqual(
            str(caught.exception),
            'only the assigned reviewer may decide access reviews')
        with self.assertRaises(AccessReviewStateError) as caught:
            self.decide(campaign_id, 'usr_charlie', 'revoke')
        self.assertEqual(str(caught.exception),
                         'access review decision is final')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 5)

    def test_overdue_boundary_completed_late_and_injected_clock(self):
        created = self.create(name='overdue_one', due_at=T0 + 100,
                              subjects=[
                                  {'subject_id': 'usr_alpha', 'role': 'admin'},
                                  {'subject_id': 'usr_bravo', 'role': 'member'},
                              ])
        campaign_id = created['campaign_id']
        self.assertEqual(created['status'], 'open')
        self.assertIs(created['is_overdue'], False)
        self.advance(99)
        self.assertEqual(
            self.registry.get_campaign(TENANT_A, campaign_id)['status'],
            'open')
        self.assertIs(
            self.registry.get_campaign(TENANT_A, campaign_id)['is_overdue'],
            False)
        self.advance(1)
        exact = self.registry.get_campaign(TENANT_A, campaign_id)
        self.assertEqual(exact['due_at'], T0 + 100)
        self.assertEqual(self.clock[0], T0 + 100)
        self.assertEqual(exact['status'], 'open')
        self.assertIs(exact['is_overdue'], False)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, status='open')['count'], 1)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, status='overdue')['count'], 0)
        self.assertEqual(self.summary(campaign_id)['status'], 'open')

        self.advance(1)
        overdue = self.registry.get_campaign(TENANT_A, campaign_id)
        self.assertEqual(overdue['status'], 'overdue')
        self.assertIs(overdue['is_overdue'], True)
        self.assertIs(overdue['is_completed'], False)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, status='overdue')['count'], 1)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, status='open')['count'], 0)
        overdue_summary = self.summary(campaign_id)
        self.assertEqual(overdue_summary['status'], 'overdue')
        self.assertIs(overdue_summary['is_overdue'], True)
        self.assertEqual(overdue_summary['pending_count'], 2)
        self.assertEqual(overdue_summary['completion_percent'], 0.0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        decided = self.decide(campaign_id, 'usr_alpha', 'approve')
        self.assertIs(decided['campaign_completed'], False)
        self.assertEqual(decided['campaign']['status'], 'overdue')
        self.assertEqual(self.summary(campaign_id)['status'], 'overdue')
        self.advance(49)
        finished = self.decide(campaign_id, 'usr_bravo', 'revoke')
        self.assertIs(finished['campaign_completed'], True)
        self.assertEqual(finished['campaign']['status'], 'completed')
        self.assertIs(finished['campaign']['is_completed'], True)
        self.assertIs(finished['campaign']['is_overdue'], False)
        self.assertIs(finished['campaign']['completed_late'], True)
        self.assertEqual(finished['campaign']['completed_at'], T0 + 150)
        late_summary = self.summary(campaign_id)
        self.assertEqual(late_summary['status'], 'completed')
        self.assertIs(late_summary['completed_late'], True)
        self.assertIs(late_summary['is_overdue'], False)
        self.assertEqual(late_summary['approved_count'], 1)
        self.assertEqual(late_summary['revoked_count'], 1)
        self.assertEqual(late_summary['pending_count'], 0)
        self.assertEqual(late_summary['completion_percent'], 100.0)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, status='completed')['items'][0]
            ['completed_late'], True)

        fresh = self.create(
            name='on_time_boundary', due_at=self.clock[0] + 100,
            subjects=[
                {'subject_id': 'usr_delta', 'role': 'admin'},
                {'subject_id': 'usr_echo', 'role': 'member'},
            ])
        self.assertEqual(fresh['subject_count'], 2)
        self.advance(100)
        self.decide(fresh['campaign_id'], 'usr_delta', 'approve')
        on_time = self.decide(fresh['campaign_id'], 'usr_echo', 'revoke')
        self.assertIs(on_time['campaign_completed'], True)
        self.assertEqual(on_time['campaign']['status'], 'completed')
        self.assertIs(on_time['campaign']['completed_late'], False)
        self.assertEqual(on_time['campaign']['completed_at'],
                         on_time['campaign']['due_at'])
        self.assertIs(self.summary(fresh['campaign_id'])['completed_late'],
                      False)
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.create(name='past_due', due_at=self.clock[0])
        self.assertEqual(str(caught.exception),
                         'due_at must be after current time')
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.create(name='past_due_two', due_at=self.clock[0] - 1)
        self.assertEqual(str(caught.exception),
                         'due_at must be after current time')

    def test_list_filters_pagination_ordering_and_validation(self):
        beta = self.create(name='beta_review', due_at=T0 + 100,
                           subjects=[
                               {'subject_id': 'usr_alpha', 'role': 'admin'},
                               {'subject_id': 'usr_bravo', 'role': 'member'},
                               {'subject_id': 'usr_charlie', 'role': 'member'},
                           ])
        self.decide(beta['campaign_id'], 'usr_alpha', 'approve')
        self.decide(beta['campaign_id'], 'usr_bravo', 'revoke')
        completed_beta = self.decide(beta['campaign_id'], 'usr_charlie',
                                     'approve')
        self.assertIs(completed_beta['campaign_completed'], True)
        self.advance(1)
        alpha = self.create(name='alpha_review', due_at=T0 + 1 + 50,
                            subjects=[
                                {'subject_id': 'usr_alpha', 'role': 'admin'},
                                {'subject_id': 'usr_delta', 'role': 'member'},
                            ])
        self.advance(1)
        gamma = self.create(name='gamma_review', due_at=T0 + 2 + 1000,
                            subjects=[
                                {'subject_id': 'usr_bravo', 'role': 'admin'},
                                {'subject_id': 'usr_epsilon', 'role': 'member'},
                                {'subject_id': 'usr_foxtrot', 'role': 'member'},
                            ])
        self.decide(gamma['campaign_id'], 'usr_bravo', 'approve')
        self.advance(58)
        self.assertEqual(self.clock[0], T0 + 60)

        listing = self.registry.list_campaigns(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['name'] for item in listing['items']],
                         ['gamma_review', 'alpha_review', 'beta_review'])
        self.assertEqual(
            [item['status'] for item in listing['items']],
            ['open', 'overdue', 'completed'])
        open_page = self.registry.list_campaigns(TENANT_A, status='open')
        self.assertEqual(open_page['count'], 1)
        self.assertEqual(open_page['items'][0]['name'], 'gamma_review')
        overdue_page = self.registry.list_campaigns(TENANT_A,
                                                     status='overdue')
        self.assertEqual(overdue_page['count'], 1)
        self.assertEqual(overdue_page['items'][0]['name'], 'alpha_review')
        completed_page = self.registry.list_campaigns(TENANT_A,
                                                      status='completed')
        self.assertEqual(completed_page['count'], 1)
        self.assertEqual(completed_page['items'][0]['name'], 'beta_review')
        page = self.registry.list_campaigns(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['name'], 'alpha_review')
        tail = self.registry.list_campaigns(TENANT_A, limit=2, offset=2)
        self.assertEqual(tail['count'], 1)
        self.assertEqual(tail['items'][0]['name'], 'beta_review')
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_campaigns(TENANT_A, limit=500)['count'], 3)

        subjects = self.registry.list_subjects(TENANT_A,
                                               gamma['campaign_id'])
        self.assertEqual(subjects['count'], 3)
        self.assertEqual([item['subject_id'] for item in subjects['items']],
                         ['usr_bravo', 'usr_epsilon', 'usr_foxtrot'])
        self.assertEqual(
            [item['subject_id'] for item in self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], role='admin')['items']],
            ['usr_bravo'])
        self.assertEqual(
            [item['subject_id'] for item in self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], role='member')['items']],
            ['usr_epsilon', 'usr_foxtrot'])
        self.assertEqual(
            [item['subject_id'] for item in self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], decision='approve')['items']],
            ['usr_bravo'])
        self.assertEqual(
            [item['subject_id'] for item in self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], decision='pending')['items']],
            ['usr_epsilon', 'usr_foxtrot'])
        self.assertEqual(
            [item['subject_id'] for item in self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], decision='pending',
                role='member')['items']],
            ['usr_epsilon', 'usr_foxtrot'])
        self.assertEqual(
            self.registry.list_subjects(
                TENANT_A, gamma['campaign_id'], decision='revoke')['count'], 0)
        subject_page = self.registry.list_subjects(
            TENANT_A, gamma['campaign_id'], limit=1, offset=1)
        self.assertEqual(subject_page['count'], 1)
        self.assertEqual(subject_page['items'][0]['subject_id'], 'usr_epsilon')
        self.assertEqual(
            self.registry.list_subjects(TENANT_A, gamma['campaign_id'],
                                        offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_subjects(
                TENANT_A, 'acr_' + 'e' * 24)['count'], 0)

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 8)
        self.assertEqual([item['action'] for item in events['items']],
                         ['campaign_created', 'subject_approved',
                          'subject_revoked', 'subject_approved',
                          'campaign_completed', 'campaign_created',
                          'campaign_created', 'subject_approved'])
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, campaign_id=beta['campaign_id'])['count'], 5)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, campaign_id=gamma['campaign_id'])['count'], 2)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, campaign_id=alpha['campaign_id'])['count'], 1)
        event_page = self.registry.list_events(TENANT_A, limit=3, offset=2)
        self.assertEqual(event_page['count'], 3)
        self.assertEqual([item['action'] for item in event_page['items']],
                         ['subject_revoked', 'subject_approved',
                          'campaign_completed'])
        self.assertEqual({item['campaign_id'] for item in event_page['items']},
                         {beta['campaign_id']})
        event_tail = self.registry.list_events(TENANT_A, limit=2, offset=7)
        self.assertEqual(event_tail['count'], 1)
        self.assertEqual(event_tail['items'][0]['campaign_id'],
                         gamma['campaign_id'])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=100)['count'], 0)

        for bad in (
                {'status': 'unknown'}, {'status': SECRET_SENTINEL},
                {'status': True}, {'status': 123}, {'status': ''},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                {'offset': False}):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.list_campaigns(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (
                {'decision': 'approved'}, {'decision': SECRET_SENTINEL},
                {'decision': True}, {'decision': 1},
                {'role': 'owner'}, {'role': SECRET_SENTINEL},
                {'role': True}, {'role': 1},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                {'offset': False}):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.list_subjects(
                    TENANT_A, gamma['campaign_id'], **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('bad', 'ACR_' + '0' * 24, 'acr_' + 'g' * 24,
                       'acr_' + '0' * 23, SECRET_SENTINEL + ' '):
            for operation in (
                    lambda: self.registry.get_campaign(TENANT_A, bad_id),
                    lambda: self.registry.list_subjects(TENANT_A, bad_id),
                    lambda: self.registry.get_subject(
                        TENANT_A, bad_id, 'usr_alpha'),
                    lambda: self.registry.list_events(
                        TENANT_A, campaign_id=bad_id)):
                with self.assertRaises(AccessReviewValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'campaign_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class AccessReviewIsolationValidationAndDurabilityTests(AccessReviewBase):
    def test_tenant_isolation_campaigns_subjects_decisions_summary_events_same_ids(self):
        campaign_a = self.create(
            name='quarterly_review', tenant=TENANT_A, reviewer='a-reviewer',
            actor='a-actor', subjects=[
                {'subject_id': 'usr_alpha', 'role': 'admin'},
                {'subject_id': 'usr_bravo', 'role': 'member'},
            ], due_at=T0 + 1000)
        campaign_b = self.create(
            name='quarterly_review', tenant=TENANT_B, reviewer='b-reviewer',
            actor='b-actor', subjects=[
                {'subject_id': 'usr_alpha', 'role': 'member'},
                {'subject_id': 'usr_bravo', 'role': 'admin'},
            ], due_at=T0 + 2000)
        self.assertNotEqual(campaign_a['campaign_id'],
                            campaign_b['campaign_id'])
        self.assertEqual(
            self.registry.get_campaign(TENANT_A, campaign_a['campaign_id']),
            campaign_a)
        self.assertEqual(
            self.registry.get_campaign(TENANT_B, campaign_b['campaign_id']),
            campaign_b)
        self.assertIsNone(self.registry.get_campaign(
            TENANT_B, campaign_a['campaign_id']))
        self.assertIsNone(self.registry.get_campaign(
            TENANT_A, campaign_b['campaign_id']))
        self.assertEqual(
            [item['campaign_id'] for item in self.registry.list_campaigns(
                TENANT_A)['items']], [campaign_a['campaign_id']])
        self.assertEqual(
            [item['campaign_id'] for item in self.registry.list_campaigns(
                TENANT_B)['items']], [campaign_b['campaign_id']])
        subjects_a = self.registry.list_subjects(
            TENANT_A, campaign_a['campaign_id'])['items']
        subjects_b = self.registry.list_subjects(
            TENANT_B, campaign_b['campaign_id'])['items']
        self.assertEqual([(item['subject_id'], item['role'])
                          for item in subjects_a],
                         [('usr_alpha', 'admin'), ('usr_bravo', 'member')])
        self.assertEqual([(item['subject_id'], item['role'])
                          for item in subjects_b],
                         [('usr_alpha', 'member'), ('usr_bravo', 'admin')])
        self.assertIsNone(self.registry.get_subject(
            TENANT_B, campaign_a['campaign_id'], 'usr_alpha'))
        self.assertEqual(
            self.registry.list_subjects(
                TENANT_B, campaign_a['campaign_id']),
            {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        # Foreign-tenant decision/summary use generic not-found, no state leak.
        for operation in (
                lambda: self.registry.decide_subject(
                    TENANT_B, campaign_a['campaign_id'], 'usr_alpha',
                    decision='approve', actor='b-reviewer'),
                lambda: self.registry.completion_summary(
                    TENANT_B, campaign_a['campaign_id']),
                lambda: self.registry.completion_summary(
                    TENANT_A, campaign_b['campaign_id']),
                lambda: self.registry.decide_subject(
                    TENANT_A, 'acr_' + 'f' * 24, 'usr_alpha',
                    decision='approve', actor='a-reviewer')):
            with self.assertRaises(AccessReviewNotFoundError) as caught:
                operation()
            message = str(caught.exception)
            self.assertEqual(message,
                             'Access review campaign not found')
            for forbidden in (campaign_a['campaign_id'],
                              campaign_b['campaign_id'], 'acr_' + 'f' * 24,
                              TENANT_A, TENANT_B, 'usr_alpha', 'a-reviewer',
                              'b-reviewer'):
                self.assertNotIn(forbidden, message)
        self.assertEqual(
            self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(
            self.registry.list_events(TENANT_B)['count'], 1)
        # Own B campaign with wrong reviewer rejects without mutation.
        with self.assertRaises(AccessReviewStateError) as caught:
            self.registry.decide_subject(
                TENANT_B, campaign_b['campaign_id'], 'usr_alpha',
                decision='approve', actor='a-reviewer')
        self.assertEqual(
            str(caught.exception),
            'only the assigned reviewer may decide access reviews')
        self.assertEqual(
            self.registry.list_events(TENANT_B)['count'], 1)
        decided_a = self.registry.decide_subject(
            TENANT_A, campaign_a['campaign_id'], 'usr_alpha',
            decision='approve', actor='a-reviewer')
        self.assertIs(decided_a['changed'], True)
        self.assertEqual(
            self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(
            self.registry.list_events(TENANT_B)['count'], 1)
        b_summary = self.registry.completion_summary(
            TENANT_B, campaign_b['campaign_id'])
        self.assertEqual(b_summary['approved_count'], 0)
        self.assertEqual(b_summary['pending_count'], 2)
        a_summary = self.registry.completion_summary(
            TENANT_A, campaign_a['campaign_id'])
        self.assertEqual(a_summary['approved_count'], 1)
        self.assertEqual(a_summary['pending_count'], 1)

        # Same generated campaign_id may exist independently per tenant.
        fixed_id = 'acr_' + 'c' * 24
        shared = PilotAccessReviewRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.create_campaign(
            TENANT_A, 'shared_review', reviewer='a-reviewer',
            subjects=[{'subject_id': 'usr_delta', 'role': 'admin'}],
            due_at=T0 + 500, actor='a-actor')
        shared_b = shared.create_campaign(
            TENANT_B, 'shared_review', reviewer='b-reviewer',
            subjects=[{'subject_id': 'usr_epsilon', 'role': 'member'}],
            due_at=T0 + 500, actor='b-actor')
        self.assertEqual(shared_a['campaign_id'], fixed_id)
        self.assertEqual(shared_b['campaign_id'], fixed_id)
        shared.decide_subject(
            TENANT_A, fixed_id, 'usr_delta', decision='approve',
            actor='a-reviewer')
        self.assertEqual(shared.get_campaign(TENANT_A, fixed_id)['status'],
                         'completed')
        self.assertEqual(shared.get_campaign(TENANT_B, fixed_id)['status'],
                         'open')
        self.assertEqual(shared.get_subject(
            TENANT_A, fixed_id, 'usr_delta')['decision'], 'approve')
        self.assertEqual(shared.get_subject(
            TENANT_B, fixed_id, 'usr_epsilon')['decision'], 'pending')
        self.assertIsNone(shared.get_subject(
            TENANT_A, fixed_id, 'usr_epsilon'))
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_A, campaign_id=fixed_id)['items']],
            ['campaign_created', 'subject_approved', 'campaign_completed'])
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_B, campaign_id=fixed_id)['items']],
            ['campaign_created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared.list_events(
                                TENANT_A)['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared.list_events(
                                TENANT_B)['items']))
        self.assertEqual(shared.get_campaign(
            TENANT_A, campaign_a['campaign_id']),
            self.registry.get_campaign(TENANT_A, campaign_a['campaign_id']))
        self.assertEqual(shared.get_campaign(
            TENANT_B, campaign_b['campaign_id']),
            self.registry.get_campaign(TENANT_B, campaign_b['campaign_id']))
        b_after = shared.completion_summary(TENANT_B, fixed_id)
        self.assertEqual(b_after['pending_count'], 1)
        self.assertEqual(b_after['total_subjects'], 1)
        a_after = shared.completion_summary(TENANT_A, fixed_id)
        self.assertEqual(a_after['approved_count'], 1)
        self.assertEqual(a_after['pending_count'], 0)
        self.assertEqual(a_after['status'], 'completed')

    def test_validation_secret_free_no_secret_storage_and_unknown_kwargs(self):
        valid_args = dict(
            name='q4_2026_review', reviewer='reviewer-admin',
            subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
            actor='tenant-admin-actor')
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.create_campaign(bad, **valid_args)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_names = (
            None, '', 123, 'Q4 Review', 'q4 review', 'q4\n' + SECRET_SENTINEL,
            SECRET_SENTINEL, 'x' * 65, '1q4_review')
        for bad in bad_names:
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.create(name=bad)
            self.assertEqual(str(caught.exception), 'name is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (None, '', 123, 'bad\n' + SECRET_SENTINEL,
                    'y' * 255, SECRET_SENTINEL + ' '):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.create(reviewer=bad)
            self.assertEqual(str(caught.exception), 'reviewer is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.create(actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        bad_subjects_cases = [
            (None, 'subjects must be a non-empty list of subject objects'),
            ([], 'subjects must be a non-empty list of subject objects'),
            ((), 'subjects must be a non-empty list of subject objects'),
            ('subjects', 'subjects must be a non-empty list of subject objects'),
            (123, 'subjects must be a non-empty list of subject objects'),
            ([None], 'subjects entries must contain only subject_id and role'),
            ([{'subject_id': 'usr_alpha'}],
             'subjects entries must contain only subject_id and role'),
            ([{'subject_id': 'usr_alpha', 'role': 'member', 'extra': 'x'}],
             'subjects entries must contain only subject_id and role'),
            ([{'user_id': 'usr_alpha', 'role': 'member'}],
             'subjects entries must contain only subject_id and role'),
            ([{'subject_id': '', 'role': 'member'}],
             'subject_id is invalid'),
            ([{'subject_id': 'usr alpha', 'role': 'member'}],
             'subject_id is invalid'),
            ([{'subject_id': 'x' * 129, 'role': 'member'}],
             'subject_id is invalid'),
            ([{'subject_id': SECRET_SENTINEL + ' ', 'role': 'member'}],
             'subject_id is invalid'),
            ([{'subject_id': 123, 'role': 'member'}],
             'subject_id is invalid'),
            ([{'subject_id': 'usr_alpha', 'role': 'owner'}],
             'role must be one of: admin, member'),
            ([{'subject_id': 'usr_alpha', 'role': True}],
             'role must be one of: admin, member'),
            ([{'subject_id': 'usr_alpha', 'role': 'member'},
              {'subject_id': 'usr_alpha', 'role': 'admin'}],
             'subjects contains duplicate subject_id entries'),
        ]
        for subjects, expected in bad_subjects_cases:
            with self.assertRaises((AccessReviewValidationError,
                                    AccessReviewConflictError)) as caught:
                self.registry.create_campaign(
                    TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                    subjects=subjects, due_at=T0 + 3600,
                    actor='tenant-admin-actor')
            self.assertEqual(str(caught.exception), expected)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        too_many = [{'subject_id': 'usr_%05d' % index, 'role': 'member'}
                    for index in range(MAX_SUBJECTS_PER_CAMPAIGN + 1)]
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.create(subjects=too_many)
        self.assertEqual(str(caught.exception),
                         'subjects contains too many entries')
        for bad_due in (None, True, False, '1800000100', float('inf'),
                        float('nan'), [T0 + 10]):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.create(due_at=bad_due)
            self.assertEqual(str(caught.exception),
                             'due_at must be a finite number')
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.create(due_at=T0)
        self.assertEqual(str(caught.exception),
                         'due_at must be after current time')
        self.assertEqual(self.registry.list_campaigns(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.create()
        campaign_id = created['campaign_id']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_campaign(bad_tenant, campaign_id),
                    lambda: self.registry.list_campaigns(bad_tenant),
                    lambda: self.registry.list_subjects(bad_tenant, campaign_id),
                    lambda: self.registry.get_subject(
                        bad_tenant, campaign_id, 'usr_alpha'),
                    lambda: self.registry.decide_subject(
                        bad_tenant, campaign_id, 'usr_alpha',
                        decision='approve', actor='reviewer-admin'),
                    lambda: self.registry.completion_summary(
                        bad_tenant, campaign_id),
                    lambda: self.registry.list_events(bad_tenant)):
                with self.assertRaises(AccessReviewValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_campaign_ids = (
            'bad', 'ACR_' + '0' * 24, 'acr_' + 'g' * 24, 'acr_' + '0' * 23,
            'acr_' + '0' * 25, SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_campaign_ids:
            operations = [
                lambda: self.registry.get_campaign(TENANT_A, bad_id),
                lambda: self.registry.list_subjects(TENANT_A, bad_id),
                lambda: self.registry.get_subject(
                    TENANT_A, bad_id, 'usr_alpha'),
                lambda: self.registry.decide_subject(
                    TENANT_A, bad_id, 'usr_alpha', decision='approve',
                    actor='reviewer-admin'),
                lambda: self.registry.completion_summary(TENANT_A, bad_id),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, campaign_id=bad_id))
            for operation in operations:
                with self.assertRaises(AccessReviewValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'campaign_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_subject_ids = ('', 'bad subject', 'bad\n' + SECRET_SENTINEL,
                           SECRET_SENTINEL + ' ', 'x' * 129, 123, None)
        for bad_subject in bad_subject_ids:
            for operation in (
                    lambda: self.registry.get_subject(
                        TENANT_A, campaign_id, bad_subject),
                    lambda: self.registry.decide_subject(
                        TENANT_A, campaign_id, bad_subject,
                        decision='approve', actor='reviewer-admin')):
                with self.assertRaises(AccessReviewValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'subject_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_decision in ('approved', 'revoked', 'APPROVE', '', True, None,
                             SECRET_SENTINEL):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.decide_subject(
                    TENANT_A, campaign_id, 'usr_alpha',
                    decision=bad_decision, actor='reviewer-admin')
            self.assertEqual(str(caught.exception),
                             'decision must be one of: approve, revoke')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('pendingx', 'approved', SECRET_SENTINEL, True, 1):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.list_subjects(
                    TENANT_A, campaign_id, decision=bad)
            self.assertEqual(
                str(caught.exception),
                'decision filter must be one of: pending, approve, revoke')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('owner', SECRET_SENTINEL, True, 1):
            with self.assertRaises(AccessReviewValidationError) as caught:
                self.registry.list_subjects(TENANT_A, campaign_id, role=bad)
            self.assertEqual(str(caught.exception),
                             'role must be one of: admin, member')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(AccessReviewValidationError) as caught:
            self.registry.decide_subject(
                TENANT_A, campaign_id, 'usr_alpha', decision='approve',
                actor='bad\n' + SECRET_SENTINEL)
        self.assertEqual(str(caught.exception), 'actor is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.create_campaign(TENANT_A, secret=SECRET_SENTINEL,
                                          **valid_args)
        with self.assertRaises(TypeError):
            self.registry.get_campaign(TENANT_A, campaign_id,
                                       secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_campaigns(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_subjects(TENANT_A, campaign_id,
                                        secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.get_subject(TENANT_A, campaign_id, 'usr_alpha',
                                      secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.decide_subject(
                TENANT_A, campaign_id, 'usr_alpha', decision='approve',
                actor='reviewer-admin', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.completion_summary(TENANT_A, campaign_id,
                                             secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_events(TENANT_A, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_campaign(TENANT_A, campaign_id),
                         created)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(set(tables),
                         {CAMPAIGNS_TABLE, ITEMS_TABLE, EVENTS_TABLE})
        with sqlite3.connect(self.path) as db:
            columns = []
            for table in tables:
                columns.extend(row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')'))
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'customer',
            'tier', 'email', 'note', 'reason')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'price', 'currency', 'billing'):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_and_storage(self):
        with self.assertRaises(AccessReviewValidationError) as caught:
            PilotAccessReviewRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(AccessReviewValidationError) as caught:
            PilotAccessReviewRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotAccessReviewRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.create_campaign(
                        TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                        subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                        actor='tenant-admin-actor'),
                    lambda: store.get_campaign(TENANT_A, CAMPAIGN_ID_ONE),
                    lambda: store.list_campaigns(TENANT_A),
                    lambda: store.decide_subject(
                        TENANT_A, CAMPAIGN_ID_ONE, 'usr_alpha',
                        decision='approve', actor='reviewer-admin'),
                    lambda: store.completion_summary(
                        TENANT_A, CAMPAIGN_ID_ONE)):
                with self.assertRaises(AccessReviewError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'access review clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotAccessReviewRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(AccessReviewError) as caught:
            raising_store.create_campaign(
                TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                actor='tenant-admin-actor')
        self.assertEqual(str(caught.exception),
                         'access review clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_campaigns(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'acr_short',
            lambda: 'ACR_' + 'a' * 24,
            lambda: 'acr_' + 'g' * 24,
            lambda: 'acr_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotAccessReviewRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(AccessReviewError) as caught:
                store.create_campaign(
                    TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                    subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                    actor='tenant-admin-actor')
            self.assertEqual(str(caught.exception),
                             'access review id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotAccessReviewRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(AccessReviewError) as caught:
            raising_gen_store.create_campaign(
                TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                actor='tenant-admin-actor')
        self.assertEqual(str(caught.exception),
                         'access review id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotAccessReviewRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'acr_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.create_campaign(
            TENANT_A, 'first_review', reviewer='reviewer-admin',
            subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
            actor='tenant-admin-actor')
        self.assertEqual(first['campaign_id'], 'acr_' + 'a' * 24)
        with self.assertRaises(AccessReviewStorageError) as caught:
            duplicate.create_campaign(
                TENANT_A, 'second_review', reviewer='reviewer-admin',
                subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                actor='tenant-admin-actor')
        self.assertEqual(str(caught.exception),
                         'Could not allocate access review campaign id')
        self.assertEqual(duplicate.list_campaigns(TENANT_A)['count'], 1)
        self.assertEqual(
            duplicate.list_subjects(TENANT_A, 'acr_' + 'a' * 24)['count'], 3)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)
        self.assertIsNone(duplicate.get_campaign(
            TENANT_A, 'acr_' + 'b' * 24))

        closed = PilotAccessReviewRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.create_campaign(
                    TENANT_A, 'q4_2026_review', reviewer='reviewer-admin',
                    subjects=DEFAULT_SUBJECTS, due_at=T0 + 3600,
                    actor='tenant-admin-actor'),
                lambda: closed.get_campaign(TENANT_A, CAMPAIGN_ID_ONE),
                lambda: closed.list_campaigns(TENANT_A),
                lambda: closed.list_subjects(TENANT_A, CAMPAIGN_ID_ONE),
                lambda: closed.get_subject(
                    TENANT_A, CAMPAIGN_ID_ONE, 'usr_alpha'),
                lambda: closed.decide_subject(
                    TENANT_A, CAMPAIGN_ID_ONE, 'usr_alpha',
                    decision='approve', actor='reviewer-admin'),
                lambda: closed.completion_summary(
                    TENANT_A, CAMPAIGN_ID_ONE),
                lambda: closed.list_events(TENANT_A)):
            with self.assertRaises(AccessReviewStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'access review storage unavailable')

        with PilotAccessReviewRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'acr_' + 'b' * 24) as memory_store:
            stored = memory_store.create_campaign(
                TENANT_A, 'memory_review', reviewer='memory-reviewer',
                subjects=[{'subject_id': 'usr_memory', 'role': 'admin'}],
                due_at=T0 + 60, actor='memory-actor')
            self.assertEqual(stored['campaign_id'], 'acr_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_campaign(TENANT_A, stored['campaign_id']),
                stored)
            decided = memory_store.decide_subject(
                TENANT_A, stored['campaign_id'], 'usr_memory',
                decision='approve', actor='memory-reviewer')
            self.assertIs(decided['campaign_completed'], True)
            self.assertEqual(decided['campaign']['status'], 'completed')
            self.assertEqual(
                memory_store.completion_summary(
                    TENANT_A, stored['campaign_id'])['completion_percent'],
                100.0)
            self.assertEqual(memory_store.list_events(TENANT_A)['count'], 3)
        with self.assertRaises(AccessReviewStorageError):
            memory_store.list_campaigns(TENANT_A)

    def test_persistence_reopen_permissions_triggers_and_restart_isolation(self):
        campaign_a = self.create(
            name='quarterly_review', tenant=TENANT_A, reviewer='a-reviewer',
            actor='a-actor', due_at=T0 + 100, subjects=[
                {'subject_id': 'usr_alpha', 'role': 'admin'},
                {'subject_id': 'usr_bravo', 'role': 'member'},
            ])
        self.decide(campaign_a['campaign_id'], 'usr_alpha', 'approve',
                    actor='a-reviewer')
        campaign_b = self.create(
            name='quarterly_review', tenant=TENANT_B, reviewer='b-reviewer',
            actor='b-actor', due_at=T0 + 1000, subjects=[
                {'subject_id': 'usr_epsilon', 'role': 'admin'},
            ])
        subjects_a_before = self.registry.list_subjects(
            TENANT_A, campaign_a['campaign_id'])
        events_a_before = self.registry.list_events(TENANT_A)
        events_b_before = self.registry.list_events(TENANT_B)
        self.assertEqual(events_a_before['count'], 2)
        self.assertEqual(events_b_before['count'], 1)
        self.registry.close()

        self.advance(120)
        reopened = PilotAccessReviewRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'acr_' + 'b' * 24)
        self.addCleanup(reopened.close)
        persisted_a = reopened.get_campaign(TENANT_A, campaign_a['campaign_id'])
        self.assertEqual(persisted_a['status'], 'overdue')
        self.assertIs(persisted_a['is_overdue'], True)
        self.assertEqual(persisted_a['subject_count'], 2)
        self.assertEqual(
            reopened.get_campaign(TENANT_B, campaign_b['campaign_id']),
            campaign_b)
        self.assertIsNone(reopened.get_campaign(
            TENANT_A, campaign_b['campaign_id']))
        self.assertEqual(
            reopened.list_subjects(TENANT_A, campaign_a['campaign_id']),
            subjects_a_before)
        self.assertEqual(reopened.list_events(TENANT_A), events_a_before)
        self.assertEqual(reopened.list_events(TENANT_B), events_b_before)
        summary_before = reopened.completion_summary(
            TENANT_A, campaign_a['campaign_id'])
        self.assertEqual(summary_before['status'], 'overdue')
        self.assertEqual(summary_before['approved_count'], 1)
        self.assertEqual(summary_before['pending_count'], 1)
        self.assertEqual(summary_before['completion_percent'], 50.0)
        self.assertEqual(reopened.completion_summary(
            TENANT_B, campaign_b['campaign_id'])['pending_count'], 1)
        finished = reopened.decide_subject(
            TENANT_A, campaign_a['campaign_id'], 'usr_bravo',
            decision='revoke', actor='a-reviewer')
        self.assertIs(finished['campaign_completed'], True)
        self.assertEqual(finished['campaign']['status'], 'completed')
        self.assertIs(finished['campaign']['completed_late'], True)
        self.assertEqual(finished['campaign']['completed_at'], T0 + 120)
        summary_after = reopened.completion_summary(
            TENANT_A, campaign_a['campaign_id'])
        self.assertEqual(summary_after['status'], 'completed')
        self.assertEqual(summary_after['approved_count'], 1)
        self.assertEqual(summary_after['revoked_count'], 1)
        self.assertEqual(summary_after['pending_count'], 0)
        self.assertEqual(summary_after['completion_percent'], 100.0)
        self.assertIs(summary_after['completed_late'], True)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 4)
        self.assertEqual(reopened.list_events(TENANT_B)['count'], 1)

        fresh = reopened.create_campaign(
            TENANT_A, 'fresh_review', reviewer='a-reviewer',
            subjects=[{'subject_id': 'usr_fresh', 'role': 'member'}],
            due_at=T0 + 500, actor='a-actor')
        self.assertEqual(fresh['campaign_id'], 'acr_' + 'b' * 24)
        self.assertEqual(fresh['status'], 'open')
        self.assertEqual(reopened.list_campaigns(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_campaigns(TENANT_B)['count'], 1)
        self.assertEqual(reopened.get_campaign(
            TENANT_B, campaign_b['campaign_id']), campaign_b)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_a = reopened.get_campaign(TENANT_A, campaign_a['campaign_id'])
        before_fresh = reopened.get_campaign(TENANT_A, fresh['campaign_id'])
        before_b = reopened.get_campaign(TENANT_B, campaign_b['campaign_id'])
        before_events_a = reopened.list_events(TENANT_A)
        before_events_b = reopened.list_events(TENANT_B)
        with sqlite3.connect(self.path) as db:
            for statement in (
                    "UPDATE " + EVENTS_TABLE + " SET actor='tamper'",
                    'DELETE FROM ' + EVENTS_TABLE,
                    'DELETE FROM ' + CAMPAIGNS_TABLE,
                    'DELETE FROM ' + ITEMS_TABLE,
                    "UPDATE " + CAMPAIGNS_TABLE +
                    " SET reviewer='tamper' WHERE tenant_id=? AND name=?",
                    "UPDATE " + CAMPAIGNS_TABLE +
                    " SET state='open' WHERE tenant_id=? AND name=?",
                    "UPDATE " + ITEMS_TABLE +
                    " SET role='admin' WHERE tenant_id=? AND subject_id=?"):
                params = ()
                if 'tenant_id=?' in statement:
                    if 'subject_id=?' in statement:
                        params = (TENANT_A, 'usr_fresh')
                    elif "SET state='open'" in statement:
                        params = (TENANT_A, 'quarterly_review')
                    else:
                        params = (TENANT_B, 'quarterly_review')
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, params)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE " + ITEMS_TABLE +
                    " SET decision='revoke' WHERE tenant_id=? AND subject_id=?",
                    (TENANT_A, 'usr_alpha'))
        self.assertEqual(
            reopened.get_campaign(TENANT_A, campaign_a['campaign_id']),
            before_a)
        self.assertEqual(
            reopened.get_campaign(TENANT_A, fresh['campaign_id']),
            before_fresh)
        self.assertEqual(
            reopened.get_campaign(TENANT_B, campaign_b['campaign_id']),
            before_b)
        self.assertEqual(reopened.list_events(TENANT_A), before_events_a)
        self.assertEqual(reopened.list_events(TENANT_B), before_events_b)
        self.assertEqual(
            reopened.completion_summary(
                TENANT_A, campaign_a['campaign_id'])['pending_count'], 0)
        self.assertEqual(
            reopened.get_subject(
                TENANT_A, campaign_a['campaign_id'], 'usr_alpha')['decision'],
            'approve')

        tables, raw = self.db_dump()
        self.assertEqual(set(tables),
                         {CAMPAIGNS_TABLE, ITEMS_TABLE, EVENTS_TABLE})
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'access_reviews.sqlite3'})
        reopened.close()
        with self.assertRaises(AccessReviewStorageError):
            reopened.list_campaigns(TENANT_A)
        self.assertEqual(campaign_b['subject_count'], 1)


if __name__ == '__main__':
    unittest.main()

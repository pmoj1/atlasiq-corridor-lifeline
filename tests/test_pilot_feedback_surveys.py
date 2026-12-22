"""A459 deterministic synthetic tests for pilot feedback survey registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic survey labels/anonymous bounded scores only. No real respondents,
customers, PII, emails, secrets, network or providers are used. Proves survey
lifecycle, bounded response scores, deterministic count/mean/distribution
rollups, strict tenant isolation, append-only events, private persistence/
triggers and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_feedback_surveys as fs

BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a459_alpha'
TENANT_B = 'ten_a459_bravo'
TENANT_C = 'ten_a459_charlie'
ACTOR = 'synthetic-admin-a459'
ACTOR_TWO = 'synthetic-operator-a459'
SECRET_SENTINEL = 'SYNTHETIC-A459-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
PII_LABEL = 'respondent.a459@example.invalid'
SURVEY_KEYS = {
    'survey_id', 'tenant_id', 'survey_label', 'status', 'is_draft',
    'is_open', 'is_closed', 'response_count', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'status_changed_at', 'opened_at',
    'opened_by', 'closed_at', 'closed_by', 'revision', 'record_source',
    'synthetic_only', 'real_respondents_claimed', 'real_customer_data',
    'pii_collected', 'external_calls',
}
RESPONSE_KEYS = {
    'response_id', 'tenant_id', 'survey_id', 'score', 'submitted_at',
    'record_source', 'synthetic_only', 'real_respondent_claimed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'survey_id', 'action', 'actor', 'at', 'detail',
}
SURVEY_COLUMNS = {
    'tenant_id', 'survey_id', 'survey_label', 'survey_key', 'status',
    'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_at', 'opened_by', 'opened_at', 'closed_by', 'closed_at',
    'revision',
}
RESPONSE_COLUMNS = {
    'tenant_id', 'response_id', 'survey_id', 'score', 'submitted_at',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'survey_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_COLUMNS = {
    'email', 'phone', 'contact', 'customer', 'respondent', 'respondent_id',
    'address', 'password', 'token', 'secret', 'price', 'cost', 'currency',
    'licence', 'license', 'gps', 'provider', 'url', 'free_text', 'message',
    'notes', 'title', 'name',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def base_kwargs(**overrides):
    kwargs = {
        'survey_label': 'Synthetic feedback survey one',
        'actor': ACTOR,
        'at': None,
        'survey_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class SurveyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'surveys.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0
        self._response_sequence = 0

        def next_id(prefix):
            if prefix == fs.SURVEY_ID_PREFIX:
                self._sequence += 1
                return prefix + '%024x' % self._sequence
            self._response_sequence += 1
            return prefix + '%024x' % self._response_sequence

        self.registry = fs.PilotFeedbackSurveyRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_survey(
            tenant, **base_kwargs(**overrides))

    def open_and_record(self, tenant=TENANT_A, *, survey_id=None, scores=()):
        survey = self.create(tenant, survey_id=survey_id)
        self.advance(1)
        opened = self.registry.open_survey(tenant, survey['survey_id'])
        responses = []
        for score in scores:
            self.advance(1)
            responses.append(self.registry.record_response(
                tenant, survey['survey_id'], score=score))
        return opened, responses


class SurveyCreationTests(SurveyBase):
    def test_create_fields_events_defaults_conflicts_constants(self):
        survey = self.create()
        self.assertEqual(set(survey), SURVEY_KEYS)
        self.assertEqual(survey, {
            'survey_id': 'srv_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'survey_label': 'Synthetic feedback survey one',
            'status': 'draft',
            'is_draft': True,
            'is_open': False,
            'is_closed': False,
            'response_count': 0,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'opened_at': None,
            'opened_by': None,
            'closed_at': None,
            'closed_by': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'synthetic_only': True,
            'real_respondents_claimed': False,
            'real_customer_data': False,
            'pii_collected': False,
            'external_calls': 0,
        })
        sid = survey['survey_id']
        self.assertEqual(self.registry.get_survey(TENANT_A, sid), survey)
        self.assertIsNone(self.registry.get_survey(TENANT_B, sid))
        self.assertEqual(self.registry.list_surveys(TENANT_A),
                         {'items': [survey], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'survey_label': 'Synthetic feedback survey one',
            'status': 'draft',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
        })
        # Explicit id, trimmed/unicode label and explicit ISO timestamp.
        second = self.create(
            survey_label='  Synthetic   Survey   Two  ',
            survey_id='srv_' + 'a' * 24, at='2026-12-22T12:00:00Z')
        self.assertEqual(second['survey_label'], 'Synthetic   Survey   Two')
        self.assertEqual(second['created_at'], iso(BASE))
        listed = self.registry.list_surveys(TENANT_A)
        self.assertEqual(listed['count'], 2)
        self.assertEqual({item['survey_id'] for item in listed['items']},
                         {sid, second['survey_id']})
        # Duplicate explicit id rejected without mutation.
        before = self.registry.list_surveys(TENANT_A)
        with self.assertRaises(fs.FeedbackSurveyConflictError) as caught:
            self.create(survey_id=second['survey_id'],
                        survey_label='different probe')
        self.assertEqual(str(caught.exception), 'Survey record already exists')
        self.assertEqual(self.registry.list_surveys(TENANT_A), before)
        # Extra fields rejected.
        with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
            self.create(survey_label='extra probe', pii_collected=True)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        # Constants and aliases.
        self.assertEqual(fs.SURVEYS_TABLE, 'pilot_feedback_surveys')
        self.assertEqual(fs.RESPONSES_TABLE,
                         'pilot_feedback_survey_responses')
        self.assertEqual(fs.EVENTS_TABLE, 'pilot_feedback_survey_events')
        self.assertEqual(fs.SURVEY_ID_PREFIX, 'srv_')
        self.assertEqual(fs.SURVEY_ID_PATTERN, r'^srv_[0-9a-f]{24}$')
        self.assertEqual(fs.RESPONSE_ID_PREFIX, 'rsp_')
        self.assertEqual(fs.RESPONSE_ID_PATTERN, r'^rsp_[0-9a-f]{24}$')
        self.assertEqual(fs.STATUSES, ('draft', 'open', 'closed'))
        self.assertEqual(fs.LEGAL_TRANSITIONS, {
            'draft': ('open',), 'open': ('closed',), 'closed': ()})
        self.assertEqual(fs.EVENT_ACTIONS, (
            'created', 'opened', 'closed', 'response_recorded'))
        self.assertEqual(fs.MIN_SCORE, 1)
        self.assertEqual(fs.MAX_SCORE, 5)
        self.assertEqual(fs.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(fs.DEFAULT_MAX_SURVEYS_PER_TENANT, 5000)
        self.assertEqual(fs.HARD_MAX_SURVEYS_PER_TENANT, 20000)
        self.assertEqual(fs.DEFAULT_MAX_RESPONSES_PER_SURVEY, 5000)
        self.assertEqual(fs.HARD_MAX_RESPONSES_PER_SURVEY, 20000)
        self.assertIn('no real respondents', fs.LABEL_ONLY_NOTICE.lower())
        self.assertIn('NOT YET READY FOR PILOTS', fs.__doc__)
        self.assertIs(fs.FeedbackSurveyRegistry, fs.PilotFeedbackSurveyRegistry)
        self.assertIs(fs.PilotFeedbackSurveyStore,
                      fs.PilotFeedbackSurveyRegistry)
        self.assertIs(fs.FeedbackSurveyStore, fs.PilotFeedbackSurveyRegistry)
        self.assertIs(fs.PilotFeedbackSurveyRegistry.list_history,
                      fs.PilotFeedbackSurveyRegistry.list_events)
        self.assertIs(fs.PilotFeedbackSurveyRegistry.list_audit,
                      fs.PilotFeedbackSurveyRegistry.list_events)
        self.assertIs(fs.PilotFeedbackSurveyRegistry.aggregate,
                      fs.PilotFeedbackSurveyRegistry.survey_rollup)
        for name in (
                'PilotFeedbackSurveyRegistry', 'FeedbackSurveyRegistry',
                'PilotFeedbackSurveyStore', 'FeedbackSurveyStore',
                'FeedbackSurveyError', 'FeedbackSurveyValidationError',
                'FeedbackSurveySecretError', 'FeedbackSurveyPIIError',
                'FeedbackSurveyNotFoundError', 'FeedbackSurveyConflictError',
                'FeedbackSurveyStateError', 'FeedbackSurveyLimitError',
                'FeedbackSurveyStorageError', 'LABEL_ONLY_NOTICE'):
            self.assertIn(name, fs.__all__)


class SurveyValidationTests(SurveyBase):
    def test_labels_actors_scores_clock_ids_bounds_no_mutation(self):
        created = self.create()
        before_surveys = self.registry.list_surveys(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        for bad in (None, '', '   ', 123, 'bad\nlabel', '\ud800',
                    'x' * 161):
            with self.subTest(label=bad):
                with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                    self.create(survey_label=bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (SECRET_LABEL, PII_LABEL, 'https://example.invalid/survey',
                    'token=abc123456'):
            with self.subTest(label=bad):
                with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                    self.create(survey_label=bad)
                self.assertNotIn(bad, str(caught.exception))
        # Actor PII/secret is stored redacted in record and audit event.
        redacted = self.create(survey_label='redacted actor survey',
                               actor=PII_LABEL)
        self.assertEqual(redacted['created_by'], '[REDACTED]')
        self.assertEqual(redacted['updated_by'], '[REDACTED]')
        self.assertEqual(self.create(
            survey_label='default actor survey', actor=None)['created_by'],
            'system')
        for bad in ('', 'srv_bad', 'srv_' + 'g' * 24, 'srv_' + '0' * 23,
                    3, True, SECRET_LABEL):
            with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                self.create(survey_label='bad id probe', survey_id=bad)
            self.assertNotIn(SECRET_LABEL, str(caught.exception))
        for bad in (datetime(2026, 12, 22, 12, 0, 0), 'not-a-time',
                    float('nan'), float('inf'), True, object()):
            with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                self.create(survey_label='bad clock probe', at=bad)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        for bad_limit, bad_offset in ((0, 0), (501, 0), (True, 0),
                                      (1, -1), (1, 100001), (1.0, 0),
                                      ('1', 0), (1, True)):
            with self.assertRaises(fs.FeedbackSurveyValidationError):
                self.registry.list_surveys(
                    TENANT_A, limit=bad_limit, offset=bad_offset)
            with self.assertRaises(fs.FeedbackSurveyValidationError):
                self.registry.list_responses(
                    TENANT_A, created['survey_id'],
                    limit=bad_limit, offset=bad_offset)
        with self.assertRaises(fs.FeedbackSurveyValidationError):
            self.registry.list_surveys(TENANT_A, status='live')
        with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
            self.registry.list_surveys(TENANT_A, survey_label=PII_LABEL)
        self.assertNotIn(PII_LABEL, str(caught.exception))
        with self.assertRaises(fs.FeedbackSurveyValidationError):
            self.registry.list_events(TENANT_A, action='deleted')
        self.assertEqual(self.registry.get_survey(
            TENANT_A, created['survey_id']), created)
        self.assertGreaterEqual(
            self.registry.list_surveys(TENANT_A)['count'],
            before_surveys['count'])
        self.assertGreaterEqual(
            self.registry.list_events(TENANT_A)['count'],
            before_events['count'])

    def test_score_bounds_draft_and_closed_rejection_cap_id_and_paths(self):
        survey = self.create()
        before_surveys = self.registry.list_surveys(TENANT_A)
        before_responses = self.registry.list_responses(
            TENANT_A, survey['survey_id'])
        before_events = self.registry.list_events(TENANT_A)
        # Draft survey refuses responses; invalid scores refused even if open.
        for score in (1, 2, 3, 4, 5):
            with self.assertRaises(fs.FeedbackSurveyStateError) as caught:
                self.registry.record_response(
                    TENANT_A, survey['survey_id'], score=score)
            self.assertEqual(str(caught.exception),
                             'Survey is not open for responses')
        self.advance(1)
        opened = self.registry.open_survey(TENANT_A, survey['survey_id'])
        self.assertEqual(opened['opened_at'], iso(self.clock.now))
        for bad in (None, 0, 6, -1, 1.0, 2.5, '3', True, False,
                    [3], {'score': 3}, SECRET_SENTINEL):
            with self.subTest(score=bad):
                with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                    self.registry.record_response(
                        TENANT_A, survey['survey_id'], score=bad)
                self.assertEqual(
                    str(caught.exception),
                    'score must be an integer from 1 to 5')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', 'rsp_bad', 'rsp_' + 'g' * 24, 'rsp_' + '0' * 23,
                       3, True, SECRET_LABEL):
            with self.assertRaises(fs.FeedbackSurveyValidationError):
                self.registry.record_response(
                    TENANT_A, survey['survey_id'], score=3,
                    response_id=bad_id)
        # Opening at earlier time is rejected; responses before opening rejected.
        with self.assertRaises(fs.FeedbackSurveyStateError) as caught:
            self.registry.record_response(
                TENANT_A, survey['survey_id'], score=3, at=BASE)
        self.assertEqual(str(caught.exception),
                         'Response time cannot precede survey opening')
        self.assertEqual(self.registry.list_responses(
            TENANT_A, survey['survey_id']), before_responses)
        # Extra fields rejected and no mutation.
        with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
            self.registry.record_response(
                TENANT_A, survey['survey_id'], score=3,
                respondent_email='x@example.invalid')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        # Valid boundary scores.
        self.advance(1)
        r1 = self.registry.record_response(
            TENANT_A, survey['survey_id'], score=1,
            response_id='rsp_' + 'a' * 24)
        self.advance(1)
        r5 = self.registry.record_response(
            TENANT_A, survey['survey_id'], score=5,
            response_id='rsp_' + 'b' * 24)
        self.assertEqual(r1['score'], 1)
        self.assertEqual(r5['score'], 5)
        self.assertEqual(set(r1), RESPONSE_KEYS)
        self.assertTrue(r1['synthetic_only'])
        self.assertFalse(r1['real_respondent_claimed'])
        self.assertEqual(r1['external_calls'], 0)
        # Duplicate response id conflict.
        with self.assertRaises(fs.FeedbackSurveyConflictError) as caught:
            self.registry.record_response(
                TENANT_A, survey['survey_id'], score=3,
                response_id='rsp_' + 'a' * 24)
        self.assertEqual(str(caught.exception),
                         'Survey response already exists')
        # Close and verify responses no longer accepted.
        self.advance(1)
        closed = self.registry.close_survey(TENANT_A, survey['survey_id'])
        self.assertEqual(closed['status'], 'closed')
        with self.assertRaises(fs.FeedbackSurveyStateError) as caught:
            self.registry.record_response(
                TENANT_A, survey['survey_id'], score=3)
        self.assertEqual(str(caught.exception),
                         'Survey is not open for responses')
        self.assertEqual(self.registry.list_responses(
            TENANT_A, survey['survey_id'])['count'], 2)
        self.assertGreaterEqual(
            self.registry.list_surveys(TENANT_A)['count'],
            before_surveys['count'])
        self.assertGreaterEqual(
            self.registry.list_events(TENANT_A)['count'],
            before_events['count'])

        # Invalid constructor inputs/paths/id generators/caps/closed store.
        for kwargs in (
                {'max_surveys_per_tenant': 0},
                {'max_surveys_per_tenant': 20001},
                {'max_responses_per_survey': 0},
                {'max_responses_per_survey': 20001},
                {'now': 3}, {'id_generator': 3}):
            with self.assertRaises(fs.FeedbackSurveyValidationError):
                fs.PilotFeedbackSurveyRegistry(self.path, **kwargs)
        with self.assertRaises(fs.FeedbackSurveyValidationError):
            fs.PilotFeedbackSurveyRegistry(123)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(fs.FeedbackSurveyStorageError):
                fs.PilotFeedbackSurveyRegistry(root)
            symlink = root / 'survey-link.sqlite3'
            symlink.symlink_to(root / 'target.sqlite3')
            with self.assertRaises(fs.FeedbackSurveyStorageError):
                fs.PilotFeedbackSurveyRegistry(symlink)
            with self.assertRaises(fs.FeedbackSurveyStorageError):
                fs.PilotFeedbackSurveyRegistry('')
        for bad_gen in (
                lambda prefix: 'bad',
                lambda prefix: 'srv_' + 'g' * 24,
                lambda prefix: 123,
                lambda prefix: (_ for _ in ()).throw(
                    RuntimeError(SECRET_SENTINEL))):
            registry = fs.PilotFeedbackSurveyRegistry(
                ':memory:', now=lambda: BASE.timestamp(),
                id_generator=bad_gen)
            try:
                with self.assertRaises(fs.FeedbackSurveyError) as caught:
                    registry.create_survey(TENANT_A, **base_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Feedback survey id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Per-tenant survey cap and per-survey response cap.
        capped = fs.PilotFeedbackSurveyRegistry(
            self.root / 'capped.sqlite3', now=self.clock,
            max_surveys_per_tenant=1, max_responses_per_survey=1)
        try:
            cap_survey = capped.create_survey(TENANT_A, **base_kwargs())
            with self.assertRaises(fs.FeedbackSurveyLimitError) as caught:
                capped.create_survey(TENANT_A, **base_kwargs(
                    survey_label='second survey'))
            self.assertEqual(str(caught.exception),
                             'Survey record limit reached for this tenant')
            self.assertEqual(capped.list_surveys(TENANT_A)['count'], 1)
            self.advance(1)
            capped.open_survey(TENANT_A, cap_survey['survey_id'])
            self.advance(1)
            capped.record_response(TENANT_A, cap_survey['survey_id'], score=4)
            with self.assertRaises(fs.FeedbackSurveyLimitError) as caught:
                capped.record_response(
                    TENANT_A, cap_survey['survey_id'], score=5)
            self.assertEqual(str(caught.exception),
                             'Survey response limit reached')
            self.assertEqual(capped.list_responses(
                TENANT_A, cap_survey['survey_id'])['count'], 1)
            # Another tenant has independent survey quota/id space.
            other = capped.create_survey(TENANT_B, **base_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertTrue(other['survey_id'].startswith('srv_'))
        finally:
            capped.close()
        # Memory context manager/idempotent close/closed-store refusal.
        with fs.PilotFeedbackSurveyRegistry(
                ':memory:', now=lambda: BASE.timestamp()) as memory:
            created = memory.create_survey(TENANT_A, **base_kwargs())
            memory.close()
            memory.close()
            for action in (
                    lambda: memory.get_survey(TENANT_A, created['survey_id']),
                    lambda: memory.list_surveys(TENANT_A),
                    lambda: memory.list_responses(TENANT_A, created['survey_id']),
                    lambda: memory.rollups(TENANT_A),
                    lambda: memory.list_events(TENANT_A),
                    lambda: memory.create_survey(TENANT_A, **base_kwargs())):
                with self.assertRaises(fs.FeedbackSurveyStorageError):
                    action()


class SurveyLifecycleRollupTests(SurveyBase):
    def test_lifecycle_events_clock_and_errors(self):
        survey = self.create()
        sid = survey['survey_id']
        self.advance(10)
        opened = self.registry.open_survey(
            TENANT_A, sid, actor=ACTOR_TWO, at=self.clock.now)
        self.assertEqual(opened['status'], 'open')
        self.assertTrue(opened['is_open'])
        self.assertFalse(opened['is_draft'])
        self.assertEqual(opened['revision'], 2)
        self.assertEqual(opened['opened_at'], iso(self.clock.now))
        self.assertEqual(opened['opened_by'], ACTOR_TWO)
        self.assertEqual(opened['created_at'], iso(BASE))
        self.assertEqual(opened['closed_at'], None)
        # Same/illegal transitions fail without mutation.
        with self.assertRaises(fs.FeedbackSurveyStateError) as caught:
            self.registry.open_survey(TENANT_A, sid)
        self.assertEqual(str(caught.exception),
                         'Invalid survey status transition')
        self.assertEqual(self.registry.get_survey(TENANT_A, sid), opened)
        # Backwards timestamp rejected.
        with self.assertRaises(fs.FeedbackSurveyStateError) as caught:
            self.registry.close_survey(TENANT_A, sid, at=BASE)
        self.assertEqual(str(caught.exception),
                         'Survey update time cannot precede the previous update')
        self.advance(10)
        response = self.registry.record_response(
            TENANT_A, sid, score=4, actor=ACTOR_TWO)
        self.assertEqual(response['submitted_at'], iso(self.clock.now))
        self.assertEqual(response['score'], 4)
        self.advance(10)
        closed = self.registry.close_survey(TENANT_A, sid, actor=ACTOR_TWO)
        self.assertEqual(closed['status'], 'closed')
        self.assertTrue(closed['is_closed'])
        self.assertFalse(closed['is_open'])
        self.assertEqual(closed['revision'], 3)
        self.assertEqual(closed['closed_at'], iso(self.clock.now))
        self.assertEqual(closed['closed_by'], ACTOR_TWO)
        self.assertEqual(closed['opened_at'], opened['opened_at'])
        self.assertEqual(closed['opened_by'], opened['opened_by'])
        # Closed terminal.
        with self.assertRaises(fs.FeedbackSurveyStateError):
            self.registry.close_survey(TENANT_A, sid)
        with self.assertRaises(fs.FeedbackSurveyStateError):
            self.registry.open_survey(TENANT_A, sid)
        self.assertEqual(self.registry.get_survey(TENANT_A, sid), closed)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual([e['action'] for e in events['items']],
                         ['created', 'opened', 'response_recorded', 'closed'])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'draft', 'to_status': 'open', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'response_id': response['response_id'], 'score': 4})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'open', 'to_status': 'closed', 'revision': 3})
        self.assertEqual(events['items'][3]['actor'], ACTOR_TWO)
        self.assertEqual(self.registry.list_events(
            TENANT_A, survey_id=sid, action='response_recorded')['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=2, offset=1)['items'][0]['action'], 'opened')
        # Missing/foreign targets generic not-found; get/list/rollup empty/None.
        missing = 'srv_' + 'f' * 24
        for action in (
                lambda: self.registry.open_survey(TENANT_A, missing),
                lambda: self.registry.close_survey(TENANT_A, missing),
                lambda: self.registry.record_response(
                    TENANT_A, missing, score=3)):
            with self.assertRaises(fs.FeedbackSurveyNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Survey record not found')
        self.assertIsNone(self.registry.get_survey(TENANT_A, missing))
        self.assertIsNone(self.registry.survey_rollup(TENANT_A, missing))
        self.assertEqual(self.registry.list_responses(TENANT_A, missing),
                         {'items': [], 'count': 0})

    def test_rollups_counts_mean_distribution_and_list_filters(self):
        s1 = self.create(
            survey_label='Alpha survey', survey_id='srv_' + '0' * 23 + '1')
        self.advance(1)
        s2 = self.create(
            survey_label='Beta survey', survey_id='srv_' + '0' * 23 + '2')
        self.advance(1)
        s3 = self.create(
            survey_label='Gamma survey', survey_id='srv_' + '0' * 23 + '3')
        self.advance(1)
        self.registry.open_survey(TENANT_A, s1['survey_id'])
        self.advance(1)
        r_scores = [5, 4, 3, 4, 1]
        r_ids = []
        for idx, score in enumerate(r_scores, 1):
            self.advance(1)
            response = self.registry.record_response(
                TENANT_A, s1['survey_id'], score=score,
                response_id='rsp_' + '0' * 23 + str(idx))
            r_ids.append(response['response_id'])
        self.advance(1)
        self.registry.open_survey(TENANT_A, s2['survey_id'])
        self.advance(1)
        self.registry.record_response(TENANT_A, s2['survey_id'], score=5)
        self.advance(1)
        self.registry.close_survey(TENANT_A, s2['survey_id'])
        # s3 remains draft with zero responses; mean must be unavailable/None.
        roll1 = self.registry.survey_rollup(TENANT_A, s1['survey_id'])
        self.assertEqual(set(roll1), {
            'tenant_id', 'survey_id', 'survey_label', 'status',
            'response_count', 'score_sum', 'mean_score', 'mean_available',
            'distribution', 'synthetic_only', 'real_respondents_claimed',
            'external_calls'})
        self.assertEqual(roll1['response_count'], 5)
        self.assertEqual(roll1['score_sum'], 17)
        self.assertEqual(roll1['mean_score'], 3.4)
        self.assertTrue(roll1['mean_available'])
        self.assertEqual(roll1['distribution'], {
            '1': 1, '2': 0, '3': 1, '4': 2, '5': 1})
        self.assertEqual(self.registry.aggregate(TENANT_A, s1['survey_id']),
                         roll1)
        roll3 = self.registry.survey_rollup(TENANT_A, s3['survey_id'])
        self.assertEqual(roll3['response_count'], 0)
        self.assertEqual(roll3['score_sum'], 0)
        self.assertIsNone(roll3['mean_score'])
        self.assertFalse(roll3['mean_available'])
        self.assertEqual(roll3['distribution'], {
            '1': 0, '2': 0, '3': 0, '4': 0, '5': 0})
        tenant = self.registry.rollups(TENANT_A)
        self.assertEqual(tenant['tenant_id'], TENANT_A)
        self.assertEqual(tenant['survey_count'], 3)
        self.assertEqual(tenant['surveys_by_status'],
                         {'draft': 1, 'open': 1, 'closed': 1})
        self.assertEqual(tenant['response_count'], 6)
        self.assertEqual(tenant['score_sum'], 22)
        self.assertEqual(tenant['mean_score'], 3.666667)
        self.assertTrue(tenant['mean_available'])
        self.assertEqual(tenant['distribution'], {
            '1': 1, '2': 0, '3': 1, '4': 2, '5': 2})
        self.assertEqual([item['survey_id'] for item in tenant['by_survey']],
                         [s1['survey_id'], s2['survey_id'], s3['survey_id']])
        self.assertEqual(tenant['by_survey'][1]['score_sum'], 5)
        empty = self.registry.rollups(TENANT_C)
        self.assertEqual(empty['survey_count'], 0)
        self.assertEqual(empty['response_count'], 0)
        self.assertIsNone(empty['mean_score'])
        self.assertFalse(empty['mean_available'])
        self.assertEqual(empty['by_survey'], [])
        # Survey list filters/order/pagination.
        listed = self.registry.list_surveys(TENANT_A)
        self.assertEqual([item['survey_id'] for item in listed['items']],
                         [s3['survey_id'], s2['survey_id'], s1['survey_id']])
        self.assertEqual(self.registry.list_surveys(
            TENANT_A, status='draft')['count'], 1)
        self.assertEqual(self.registry.list_surveys(
            TENANT_A, status='open')['items'][0]['survey_id'], s1['survey_id'])
        self.assertEqual(self.registry.list_surveys(
            TENANT_A, status='closed')['items'][0]['survey_id'], s2['survey_id'])
        self.assertEqual(self.registry.list_surveys(
            TENANT_A, survey_label='  ALPHA   SURVEY  ')['items'][0]['survey_id'],
            s1['survey_id'])
        self.assertEqual([item['survey_id'] for item in self.registry.list_surveys(
            TENANT_A, limit=2, offset=1)['items']],
            [s2['survey_id'], s1['survey_id']])
        # Response list score filter/pagination chronological.
        responses = self.registry.list_responses(TENANT_A, s1['survey_id'])
        self.assertEqual(responses['count'], 5)
        self.assertEqual([r['score'] for r in responses['items']], r_scores)
        self.assertEqual([r['response_id'] for r in responses['items']], r_ids)
        self.assertEqual(self.registry.list_responses(
            TENANT_A, s1['survey_id'], score=4)['count'], 2)
        self.assertEqual(self.registry.list_responses(
            TENANT_A, s1['survey_id'], limit=2, offset=2)['count'], 2)
        for bad in (0, 6, 1.0, '3', True):
            with self.assertRaises(fs.FeedbackSurveyValidationError):
                self.registry.list_responses(TENANT_A, s1['survey_id'], score=bad)
        # Response count reflected on survey public records.
        refreshed = self.registry.get_survey(TENANT_A, s1['survey_id'])
        self.assertEqual(refreshed['response_count'], 5)

    def test_strict_tenant_isolation_same_ids_labels_responses_events(self):
        shared_id = 'srv_' + '1' * 24
        shared_response_id = 'rsp_' + '1' * 24
        a = self.create(TENANT_A, survey_label='shared label',
                        survey_id=shared_id)
        b = self.create(TENANT_B, survey_label='shared label',
                        survey_id=shared_id, actor='bravo-actor')
        self.advance(1)
        self.registry.open_survey(TENANT_A, shared_id)
        self.registry.open_survey(TENANT_B, shared_id)
        self.advance(1)
        self.registry.record_response(
            TENANT_A, shared_id, score=5, response_id=shared_response_id)
        self.registry.record_response(
            TENANT_B, shared_id, score=1, response_id=shared_response_id)
        self.assertIsNotNone(self.registry.get_survey(TENANT_A, shared_id))
        self.assertIsNotNone(self.registry.get_survey(TENANT_B, shared_id))
        # A cannot mutate/see B's survey/response/events/rollups.
        with self.assertRaises(fs.FeedbackSurveyNotFoundError):
            self.registry.close_survey(TENANT_A, 'srv_' + '2' * 24)
        with self.assertRaises(fs.FeedbackSurveyNotFoundError):
            self.registry.record_response(
                TENANT_A, 'srv_' + '2' * 24, score=3)
        self.assertEqual(self.registry.list_surveys(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_surveys(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_responses(
            TENANT_A, shared_id)['items'][0]['score'], 5)
        self.assertEqual(self.registry.list_responses(
            TENANT_B, shared_id)['items'][0]['score'], 1)
        self.assertEqual(self.registry.survey_rollup(
            TENANT_A, shared_id)['score_sum'], 5)
        self.assertEqual(self.registry.survey_rollup(
            TENANT_B, shared_id)['score_sum'], 1)
        self.assertEqual(self.registry.rollups(TENANT_A)['response_count'], 1)
        self.assertEqual(self.registry.rollups(TENANT_A)['mean_score'], 5.0)
        self.assertEqual(self.registry.rollups(TENANT_B)['mean_score'], 1.0)
        self.assertNotIn('bravo-actor',
                         json.dumps(self.registry.list_events(TENANT_A)))
        self.assertNotIn('bravo-actor',
                         json.dumps(self.registry.list_surveys(TENANT_A)))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 3)
        # Missing tenant returns empty/None and fixed validation errors.
        missing_tenant = 'ten_missing_a459'
        self.assertIsNone(self.registry.get_survey(missing_tenant, shared_id))
        self.assertEqual(
            self.registry.list_surveys(missing_tenant), {'items': [], 'count': 0})
        for bad_tenant in (None, '', ' ', 'bad tenant', 'bad\nid',
                           'x' * 201, 3, True):
            with self.assertRaises(fs.FeedbackSurveyValidationError) as caught:
                self.registry.list_surveys(bad_tenant)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertTrue(a['synthetic_only'])
        self.assertTrue(b['synthetic_only'])


class SurveyPersistenceGuardTests(SurveyBase):
    def test_private_persistence_schema_triggers_memory_and_ast(self):
        survey = self.create()
        self.advance(1)
        self.registry.open_survey(TENANT_A, survey['survey_id'])
        self.advance(1)
        self.registry.record_response(TENANT_A, survey['survey_id'], score=5)
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), '0o600')
        self.assertEqual(oct(self.path.parent.stat().st_mode & 0o777), '0o700')
        with sqlite3.connect(str(self.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],
                             'ok')
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({fs.SURVEYS_TABLE, fs.RESPONSES_TABLE,
                             fs.EVENTS_TABLE} <= tables)
            survey_cols = {row[1] for row in db.execute(
                'PRAGMA table_info(' + fs.SURVEYS_TABLE + ')')}
            response_cols = {row[1] for row in db.execute(
                'PRAGMA table_info(' + fs.RESPONSES_TABLE + ')')}
            event_cols = {row[1] for row in db.execute(
                'PRAGMA table_info(' + fs.EVENTS_TABLE + ')')}
            self.assertEqual(survey_cols, SURVEY_COLUMNS)
            self.assertEqual(response_cols, RESPONSE_COLUMNS)
            self.assertEqual(event_cols, EVENT_COLUMNS)
            for columns in (survey_cols, response_cols, event_cols):
                self.assertFalse(columns & FORBIDDEN_COLUMNS)
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({
                'trg_pilot_feedback_surveys_no_delete',
                'trg_pilot_feedback_surveys_lifecycle_only',
                'trg_pilot_feedback_survey_responses_no_update',
                'trg_pilot_feedback_survey_responses_no_delete',
                'trg_pilot_feedback_survey_responses_open_only',
                'trg_pilot_feedback_survey_events_no_update',
                'trg_pilot_feedback_survey_events_no_delete'} <= triggers)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + fs.SURVEYS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + fs.SURVEYS_TABLE
                           + " SET survey_label='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + fs.SURVEYS_TABLE
                           + " SET status='closed'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + fs.RESPONSES_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + fs.RESPONSES_TABLE + ' SET score=1')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + fs.EVENTS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + fs.EVENTS_TABLE + " SET actor='tamper'")
        # Reopen persisted db and verify state; draft survey rejects direct
        # trigger insert if response table cannot accept on draft.
        reopened = fs.PilotFeedbackSurveyRegistry(
            self.path, now=lambda: (BASE + timedelta(minutes=5)).timestamp())
        try:
            fixed = reopened.get_survey(TENANT_A, survey['survey_id'])
            self.assertEqual(fixed['status'], 'open')
            self.assertEqual(fixed['response_count'], 1)
            self.assertEqual(reopened.rollups(TENANT_A)['score_sum'], 5)
            self.advance(60)
            closed = reopened.close_survey(TENANT_A, survey['survey_id'])
            self.assertEqual(closed['status'], 'closed')
            self.assertEqual(closed['closed_at'],
                             iso(BASE + timedelta(minutes=5)))
            with self.assertRaises(fs.FeedbackSurveyStateError):
                reopened.record_response(
                    TENANT_A, survey['survey_id'], score=3)
        finally:
            reopened.close()
        self.clock.now = BASE + timedelta(seconds=30)
        later = self.create(survey_label='clock later survey',
                            survey_id='srv_' + 'd' * 24)
        self.assertEqual(later['created_at'],
                         iso(BASE + timedelta(seconds=30)))
        self.assertTrue(self.clock.calls >= 1)
        source = Path(fs.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'datetime', 'json', 'math', 'os',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'unicodedata', 'tenant_auth'}
        self.assertTrue(imported <= allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden in ('socket', 'http', 'urllib', 'requests', 'subprocess',
                          'smtplib', 'openai', 'fastapi', 'deploy'):
            self.assertNotIn(forbidden, imported)


if __name__ == '__main__':
    unittest.main()

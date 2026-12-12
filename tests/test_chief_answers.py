"""Durable answer submission and bounded resumption: offline, no provider calls."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_inputs import projection
from corridor_lifeline.chief_view import public_case
from corridor_lifeline.chief_ai import _context


class ChiefAnswersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = ChiefOfStaff(Path(self.tmp.name) / 'test.db', executor=self.execute)
        self.executed = []

    def tearDown(self):
        self.engine.close()
        self.tmp.cleanup()

    def execute(self, role, task, execution):
        self.executed.append((role, copy.deepcopy(execution['context'])))
        return {'status': 'completed', 'summary': 'Offline fixture checked user statements, not verified facts.',
                'issues': [], 'evidence_ids': ['fixture:one'],
                'answers': [{'requirement_id': r['id'], 'status': 'answered', 'answer': 'Offline fixture answer',
                             'evidence_ids': ['fixture:one']} for r in execution['requirements'] if r['role'] == role]}

    def blocked(self, **kwargs):
        case = self.engine.create('Review this shipment', roles=['navigator', 'vanguard'],
                                  context={'evidence_ids': ['fixture:one']}, **kwargs)
        with self.engine._db(True) as db:
            case = self.engine._load(db, case['id'])
            case['state'] = 'needs_human_input'
            for task in case['tasks']:
                task['state'] = 'completed'; task['output'] = self.execute(task['role'], task, {'context': {}, 'requirements': case['requirements']})
            case['reviews'] = [{'id': 'review-fixture', 'issues': [
                {'role': 'navigator', 'requirement_id': 'navigator', 'defect': 'No shipment route, loaded axle weights or dispatch date are supplied.', 'expected_output': 'A bounded route assessment.'},
                {'role': 'sentinel', 'requirement_id': 'source', 'defect': 'Acceptance requires source evidence identifiers; none were returned.'}]}]
            self.engine._save(db, case)
        self.executed.clear()
        return self.engine.get(case['id'])

    def payload(self, case, **extra):
        q = projection(case)['questions'][0]
        return {'answers': [{'question_id': q['id'], 'answer': 'Route A, leaving 15 December; axle weights unknown.'}],
                'expected_revision': 0, 'submission_id': 'submission-one', **extra}

    def test_questions_separate_system_failures(self):
        case = self.blocked()
        for defect in ('Source URLs are not provided', 'Source citations are missing', 'Observation timestamps are not supplied', 'No explicit answer was returned'):
            case['reviews'][-1]['issues'].append({'role': 'sentinel', 'defect': defect})
        view = projection(case)
        self.assertEqual(len(view['questions']), 1)
        self.assertEqual(len(view['system_gaps']), 5)
        self.assertIn('route', view['questions'][0]['question'])

    def test_save_reload_retry_and_unverified_provenance(self):
        case = self.blocked(); payload = self.payload(case)
        saved = self.engine.provide_answers(case['id'], **payload)
        self.assertEqual(saved['state'], 'paused')
        self.assertEqual(saved['input_revision'], 1)
        self.assertEqual(saved['context']['evidence_ids'], ['fixture:one'])
        answer = saved['human_answers'][0]
        self.assertFalse(answer['verified']); self.assertEqual(answer['source'], 'user_statement')
        self.assertEqual(answer['actor'], 'workspace_user')
        restarted = ChiefOfStaff(self.engine.path)
        try:
            again = restarted.provide_answers(case['id'], **payload)
            self.assertEqual(len(again['tasks']), len(saved['tasks']))
            self.assertEqual(again['input_revision'], 1)
            self.assertEqual(public_case(again)['human_input']['questions'][0]['answer'], answer['answer'])
        finally:
            restarted.close()
        with self.assertRaisesRegex(ValueError, 'different answers'):
            self.engine.provide_answers(case['id'], **{**payload, 'resume': True})

    def test_resume_only_affected_role_and_auditor_preserves_history(self):
        case = self.blocked(); original = copy.deepcopy(case['tasks'])
        saved = self.engine.provide_answers(case['id'], **self.payload(case, resume=True))
        self.assertEqual(saved['state'], 'queued')
        self.assertEqual(saved['tasks'][:len(original)], original)
        self.assertEqual(saved['metrics'], case['metrics'])
        for _ in range(12):
            self.engine.step(case['id'])
            current = self.engine.get(case['id'])
            if current['state'] not in ('queued', 'running', 'revision_requested', 'under_review'):
                break
        self.assertEqual([r for r, _ in self.executed], ['navigator', 'auditor'])
        self.assertEqual(self.executed[0][1]['user_statements'][0]['answer'], saved['human_answers'][0]['answer'])
        self.assertEqual(current['state'], 'completed')

    def test_unknown_persists_without_becoming_evidence(self):
        case = self.blocked(); payload = self.payload(case)
        payload['answers'][0].update(answer='', unknown=True)
        result = self.engine.provide_answers(case['id'], **payload)
        self.assertTrue(result['human_answers'][0]['unknown'])
        self.assertEqual(result['context']['evidence_ids'], ['fixture:one'])

    def test_stale_revision_cross_case_and_invalid_unknown_rejected(self):
        case = self.blocked(); other = self.engine.create('An unrelated case', roles=['sentinel'])
        payload = self.payload(case)
        with self.assertRaises(ValueError):
            self.engine.provide_answers(other['id'], **payload)
        self.engine.provide_answers(case['id'], **payload)
        with self.assertRaisesRegex(ValueError, 'changed elsewhere'):
            self.engine.provide_answers(case['id'], **{**payload, 'submission_id': 'submission-two'})
        payload['answers'][0]['unknown'] = True
        with self.assertRaisesRegex(ValueError, 'not both'):
            self.engine.provide_answers(case['id'], **payload)

    def test_limits_save_without_reset_or_replay(self):
        case = self.blocked(limits={'max_cycles': 1})
        saved = self.engine.provide_answers(case['id'], **self.payload(case, resume=True))
        self.assertEqual(saved['state'], 'paused')
        self.assertIn('review-cycle', saved['input_resume_blocker'])
        self.assertEqual(saved['metrics'], case['metrics'])
        self.assertEqual(len(saved['tasks']), len(case['tasks']))
        with self.assertRaisesRegex(ValueError, 'review-cycle'):
            self.engine.control(case['id'], 'resume')

    def test_paid_old_result_cannot_be_replayed_for_new_answers(self):
        case = self.blocked(allow_paid=True)
        with self.engine._db(True) as db:
            case = self.engine._load(db, case['id'])
            case['tasks'].append(self.engine._task(case, 'sentinel'))
            case['tasks'][-1].update(state='completed', output={'summary': 'Historical model', 'model_calls': [{'response_id': 'offline-receipt'}]})
            case['metrics']['model_requests'] = 4
            self.engine._save(db, case)
        saved = self.engine.provide_answers(case['id'], **self.payload(case, resume=True))
        self.assertEqual(saved['metrics']['model_requests'], 4)
        self.assertIn('cannot start another model pair', saved['input_resume_blocker'])
        self.assertEqual(saved['state'], 'paused')

    def test_failed_save_rolls_back_submission_and_answers(self):
        case = self.blocked(); payload = self.payload(case)
        with self.engine._db(True) as db:
            db.execute("CREATE TRIGGER fail_input BEFORE INSERT ON chief_input_requests BEGIN SELECT RAISE(ABORT,'offline storage failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.engine.provide_answers(case['id'], **payload)
        after = self.engine.get(case['id'])
        self.assertNotIn('human_answers', after)
        self.assertEqual(after['tasks'], case['tasks'])

    def test_model_projection_labels_answers_separately_from_source_ids(self):
        context = _context({'as_of': '2026-12-12T00:00:00Z', 'investigation_brief': 'Review shipment source evidence',
                            'chief_case': {'accepted_ids': ['source:one'], 'user_statements': [{'answer': 'A user statement', 'source': 'user_statement', 'verified': False}]},
                            'feed_context': {'records': [{'id': 'source:one', 'layer': 'roads'}]}})
        self.assertEqual(context['accepted_ids'], ['source:one'])
        self.assertFalse(context['user_statements'][0]['verified'])

    def test_save_then_unchanged_save_resume_reuses_tasks_and_revision(self):
        case = self.blocked()
        saved = self.engine.provide_answers(case['id'], **self.payload(case))
        again = self.engine.provide_answers(case['id'], **self.payload(case, expected_revision=1, submission_id='submission-two', resume=True))
        self.assertEqual(again['state'], 'queued')
        self.assertEqual(again['input_revision'], 1)
        self.assertEqual(again['cycle'], saved['cycle'])
        self.assertEqual(again['tasks'], saved['tasks'])
        self.assertEqual(len(again['human_answer_history']), 1)

    def test_followup_is_explicit_new_case_preserves_context_history_and_limits(self):
        case = self.blocked(limits={'max_cycles': 1})
        saved = self.engine.provide_answers(case['id'], **self.payload(case))
        first = self.engine.followup(case['id'], 1, 'followup-one')
        retry = self.engine.followup(case['id'], 1, 'followup-one')
        self.assertEqual(first['id'], retry['id'])
        self.assertNotEqual(first['id'], case['id'])
        self.assertEqual(first['context']['origin_case_id'], case['id'])
        self.assertEqual(first['context']['evidence_ids'], saved['context']['evidence_ids'])
        self.assertEqual(first['context']['user_statements'], saved['human_answers'])
        self.assertEqual(first['limits'], saved['limits'])
        self.assertEqual(self.engine.get(case['id'])['metrics'], saved['metrics'])
        self.assertEqual(self.executed, [])

    def test_sources_projection_keeps_original_timestamps_and_safe_urls(self):
        case = self.blocked()
        case['context']['snapshot'] = {'feed_context': {'records': [{'id': 'source:one', 'title': 'Offline source', 'observed_at': 'old', 'retrieved_at': 'retrieved', 'source_url': 'javascript:alert(1)', 'private': 'never copied'}]}}
        sources = public_case(case)['source_records']
        self.assertEqual(sources[0]['observed_at'], 'old')
        self.assertEqual(sources[0]['retrieved_at'], 'retrieved')
        self.assertFalse(sources[0]['source_url'])
        self.assertNotIn('private', sources[0])

    def test_bounded_user_statements_declare_omission_and_truncation(self):
        context = _context({'investigation_brief': 'Review bounded answer context',
                            'chief_case': {'user_statements': [{'answer': 'a' * 600}] * 10},
                            'feed_context': {'records': []}})
        self.assertEqual(context['omissions']['user_statements'], 2)
        self.assertTrue(context['omissions']['user_statement_text_truncated'])


class ChiefAnswerAPITests(unittest.TestCase):
    def setUp(self):
        from corridor_lifeline.mining_server import MiningService
        from corridor_lifeline.api_v1 import create_app
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name)
        self.engine = self.service.chief
        self.start = patch.object(self.engine, 'start')
        self.start_mock = self.start.start()
        self.app = create_app(self.service)
        self.case = self.engine.create('Review shipment and route facts', roles=['navigator'], context={'scope': 'global', 'captured_at': 'old-capture', 'evidence_ids': []})
        with self.engine._db(True) as db:
            case = self.engine._load(db, self.case['id'])
            case['state'] = 'needs_human_input'
            case['reviews'] = [{'id': 'fixture-review', 'issues': [{'role': 'navigator', 'defect': 'No shipment route or dispatch date are supplied.'}]}]
            self.engine._save(db, case)
        self.case = self.engine.get(self.case['id'])
        self.path = '/api/v1/chief/investigations/' + self.case['id']
        self.payload = {'answers': [{'question_id': projection(self.case)['questions'][0]['id'], 'answer': 'Offline user route A'}],
                        'expected_revision': 0, 'submission_id': 'api-submission-one', 'resume': False}

    def tearDown(self):
        self.start.stop()
        self.service.close()
        self.tmp.cleanup()

    def post(self, path, body):
        from corridor_lifeline.api_v1 import dispatch
        return dispatch(self.app, 'POST', path, {'content-type': 'application/json'}, json.dumps(body).encode())

    def test_api_answers_do_not_refresh_sources_strict_auth_and_reload(self):
        from fastapi.testclient import TestClient
        self.assertEqual(TestClient(self.app).post(self.path + '/input', json=self.payload).status_code, 403)
        with patch('corridor_lifeline.chief_tools.capture_context', side_effect=AssertionError('Answer save must not fetch/capture sources')):
            result, code = self.post(self.path + '/input', self.payload)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['human_input']['revision'], 1)
        self.assertEqual(result['human_input']['questions'][0]['answer'], 'Offline user route A')
        self.assertEqual(result['state'], 'paused')
        self.assertEqual(self.post(self.path + '/input', self.payload)[1], 200)
        stale = {**self.payload, 'submission_id': 'api-submission-two'}
        self.assertEqual(self.post(self.path + '/input', stale)[1], 409)
        self.assertEqual(self.post(self.path + '/input', {**stale, 'resume': 'yes'})[1], 422)
        self.assertEqual(self.post(self.path + '/input', {**stale, 'answers': [{'question_id': 'not-a-case-question', 'answer': 'unsafe'}]})[1], 409)

    def test_explicit_followup_returns_linked_case_and_unchanged_capture(self):
        saved, code = self.post(self.path + '/input', self.payload)
        self.assertEqual(code, 200)
        follow, code = self.post(self.path + '/followup', {'expected_revision': 1, 'submission_id': 'api-followup-one'})
        self.assertEqual(code, 202, follow)
        self.assertEqual(follow['context']['origin_case_id'], self.case['id'])
        self.assertEqual(follow['context']['captured_at'], 'old-capture')
        self.assertEqual(follow['human_input']['questions'][0]['answer'], 'Offline user route A')
        self.assertEqual(self.post(self.path + '/followup', {'expected_revision': 0, 'submission_id': 'api-followup-two'})[1], 409)
        self.assertTrue(self.start_mock.called)

    def test_old_semantic_coverage_is_not_current_after_changed_answers(self):
        case = self.engine.get(self.case['id'])
        case['context'].update(review_origin='human_answers', input_revision=1)
        case['tasks'].append({'role': 'sentinel', 'output': {'artifacts': {'chief_review': {'brief_answer': {'question': case['brief'], 'status': 'answered'}}}}})
        self.assertEqual(public_case(case)['brief_coverage']['mode'], 'bounded_source_and_scenario_review')

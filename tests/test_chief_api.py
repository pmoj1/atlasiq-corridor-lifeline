"""End-to-end API/tool regression without network or paid provider requests."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.chief_tools import QUESTIONS


def fixture():
    return {'as_of': '2026-12-12T00:00:00+00:00', 'feed_context': {'records': [
        {'id': 'fixture:' + layer, 'layer': layer, 'status': 'current', 'name': 'Offline ' + layer,
         'source': 'Explicit offline fixture', 'source_url': 'https://example.test/' + layer,
         'retrieved_at': '2026-12-12T00:00:00+00:00', 'observed_at': None,
         'geometry': {'type': 'Point', 'coordinates': [120, -25]}}
        for layer in ('floods', 'news', 'roads', 'weather')], 'sources': [], 'selection': {'record_id': None}},
        'source_context': {'evidence': []}, 'weather_context': {}}


class ChiefAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name)
        self.live = self.service.live_agents
        self.snapshot = patch.object(self.live, 'snapshot', return_value=fixture())
        self.snapshot.start()
        self.no_paid = patch.object(self.live, 'request_investigation', side_effect=AssertionError('No paid request'))
        self.no_paid.start()
        self.app = create_app(self.service)
        self.start = patch.object(self.service.chief, 'start')
        self.start.start()

    def tearDown(self):
        self.start.stop()
        self.no_paid.stop()
        self.snapshot.stop()
        self.service.close()
        self.tmp.cleanup()

    def post(self, path, body):
        return dispatch(self.app, 'POST', path, {'content-type': 'application/json'}, json.dumps(body).encode())

    def create(self, **extra):
        result, code = self.post('/api/v1/chief/investigations', {'brief': 'Review the selected evidence and scenario assumptions', 'scope': 'mine', **extra})
        self.assertEqual(code, 202, result)
        return result

    def drain(self, identity):
        for _ in range(50):
            self.service.chief.step(identity)
            result = self.service.chief.get(identity)
            if result['state'] not in ('queued', 'running', 'revision_requested', 'under_review'):
                return result
        self.fail('Chief case did not settle within its bounded work')

    def test_complete_synthetic_tools_shared_api_and_redacted_provenance(self):
        created = self.create(idempotency_key='fixture-create-request')
        self.assertNotIn('snapshot', created['context'])
        duplicate = self.create(idempotency_key='fixture-create-request')
        self.assertEqual(created['id'], duplicate['id'])
        case = self.drain(created['id'])
        self.assertEqual(case['state'], 'completed_with_limitations')
        result, code = dispatch(self.app, 'GET', '/api/v1/chief/investigations/' + case['id'], {})
        self.assertEqual(code, 200)
        self.assertTrue(result['briefing']['human_review_required'])
        quant = result['briefing']['specialists']['quant']
        self.assertEqual(quant['artifacts']['baseline']['exposure_aud'], 240000)
        self.assertEqual(result['metrics']['model_requests'], 0)
        self.assertEqual(self.live.request_investigation.call_count, 0)
        events, code = dispatch(self.app, 'GET', '/api/v1/chief/investigations/' + case['id'] + '/events?after=0', {})
        self.assertEqual(code, 200)
        self.assertTrue(any(e['actor'] == 'chief-of-staff' for e in events['items']))
        self.assertTrue(all(q['status'] == 'answered' for q in result['requirements']))

    def test_auth_strict_inputs_and_reserved_monitor_namespace(self):
        client = TestClient(self.app)
        self.assertEqual(client.get('/api/v1/chief/investigations').status_code, 403)
        self.assertEqual(client.post('/api/v1/chief/investigations', json={}).status_code, 403)
        for body in ({'brief': 'short'}, {'brief': 'Readable investigation', 'allow_paid': 'yes'},
                     {'brief': 'Readable investigation', 'url': 'https://example.test'},
                     {'brief': 'Readable investigation', 'idempotency_key': 'live-review:reserved'},
                     {'brief': 'Readable investigation', 'roles': ['shell']},
                     {'brief': 'Readable investigation', 'limits': {'max_cycles': True}}):
            self.assertEqual(self.post('/api/v1/chief/investigations', body)[1], 422)
        self.assertEqual(self.post('/api/v1/chief/investigations/missing/control', {'action': 'dispatch'})[1], 422)
        self.assertEqual(dispatch(self.app, 'GET', '/api/v1/chief/investigations/missing', {})[1], 404)

    def test_pause_resume_cancel_and_no_late_completion(self):
        case = self.create()
        for action, expected in (('pause', 'paused'), ('resume', 'queued'), ('cancel', 'cancelled')):
            result, code = self.post('/api/v1/chief/investigations/' + case['id'] + '/control', {'action': action})
            self.assertEqual(code, 200)
            self.assertEqual(result['state'], expected)
        self.assertIsNone(self.service.chief.step(case['id']))
        self.assertEqual(self.post('/api/v1/chief/investigations/' + case['id'] + '/control', {'action': 'resume'})[1], 409)

    def test_custom_question_cannot_inherit_generic_role_completion(self):
        case = self.create(roles=['navigator'], requirements=[{'id': 'custom', 'role': 'navigator',
            'question': 'Which operating route is guaranteed safe?', 'requires_evidence': True}])
        result = self.drain(case['id'])
        self.assertNotEqual(result['requirements'][0]['status'], 'answered')
        self.assertIsNotNone(result['briefing'])
        self.assertEqual(self.live.request_investigation.call_count, 0)

    def test_missing_evidence_revision_and_explicit_input_versions(self):
        with patch.object(self.live, 'snapshot', return_value={'feed_context': {'records': []}, 'source_context': {}}):
            case = self.create(scope='global', roles=['sentinel'])
            initial = self.drain(case['id'])
        self.assertEqual(initial['state'], 'waiting_for_evidence')
        self.assertEqual(initial['cycle'], 2)
        result, code = self.post('/api/v1/chief/investigations/' + case['id'] + '/input', {'refresh_cached_evidence': True})
        self.assertEqual(code, 200)
        self.assertEqual(result['state'], 'paused')
        self.assertTrue(result['context_history'])
        self.assertNotIn('context', result['context_history'][0])
        self.assertEqual(self.post('/api/v1/chief/investigations/' + case['id'] + '/control', {'action': 'resume'})[1], 200)
        final = self.drain(case['id'])
        self.assertEqual(final['state'], 'completed_with_limitations')
        self.assertEqual(self.live.request_investigation.call_count, 0)

    def test_false_refresh_does_not_silently_recapture(self):
        case = self.create(scope='global')
        before = self.live.snapshot.call_count
        result, code = self.post('/api/v1/chief/investigations/' + case['id'] + '/input', {'refresh_cached_evidence': False})
        self.assertEqual(code, 409)
        self.assertEqual(self.live.snapshot.call_count, before)
    def test_paid_custom_requirements_cannot_omit_original_founder_question(self):
        brief = 'What does the selected transport source establish and what remains missing?'
        case = self.create(brief=brief, scope='global', allow_paid=True, roles=['navigator'],
                           requirements=[{'id': 'custom-source', 'role': 'navigator',
                                          'question': QUESTIONS['navigator'], 'requires_evidence': True}])
        original = next(row for row in case['requirements'] if row['id'] == 'original-brief')
        self.assertEqual(original['question'], brief)
        self.assertEqual(original['role'], 'sentinel')
        self.assertTrue(original['requires_evidence'])
        self.assertIn('sentinel', [task['role'] for task in case['tasks']])
        self.assertEqual(self.live.request_investigation.call_count, 0)

    def test_paid_reserved_original_requirement_cannot_replace_founder_question(self):
        _, code = self.post('/api/v1/chief/investigations', {
            'brief': 'What does the selected evidence establish?', 'scope': 'global', 'allow_paid': True,
            'requirements': [{'id': 'original-brief', 'role': 'navigator',
                              'question': QUESTIONS['navigator'], 'requires_evidence': True}]})
        self.assertEqual(code, 422)
        self.assertEqual(self.live.request_investigation.call_count, 0)

    def test_paid_default_sentinel_owns_original_question_not_an_unrelated_template(self):
        case = self.create(scope='global', roles=['navigator'], allow_paid=True)
        sentinel_questions = [r['question'] for r in case['requirements'] if r['role'] == 'sentinel']
        self.assertEqual(sentinel_questions, [case['brief']])
        self.assertEqual(self.live.request_investigation.call_count, 0)

    def test_model_answer_cannot_complete_an_unasked_generic_template(self):
        from corridor_lifeline.chief_tools import ChiefExecutor
        result = {'status': 'completed', 'summary': 'The selected transport source was reviewed.',
                  'evidence_ids': ['fixture:roads'], 'artifacts': {'chief_review': {
                      'brief_answer': {'question': 'What does the selected road source report?',
                                       'status': 'answered', 'answer': 'Recorded road metadata.',
                                       'evidence_ids': ['fixture:roads']}, 'subquestions': []}}}
        answer = ChiefExecutor._answer({'id': 'unasked', 'question': QUESTIONS['sentinel']}, 'sentinel', result)
        self.assertNotEqual(answer['status'], 'answered')

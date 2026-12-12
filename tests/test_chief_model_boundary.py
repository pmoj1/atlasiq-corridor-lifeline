"""Independent model-budget and Chief handoff regressions, entirely offline.

The injected transport is never an OpenAI/network request. Assertions distinguish
provider attempts, returned receipts and current task lifecycle.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_tools import ChiefExecutor, plan_requirements
from corridor_lifeline.mining_ai import analyze_live_feed, _live_feed_context
from corridor_lifeline.mining_live_agents import LiveAgents
from corridor_lifeline.mining_server import Store


def source_snapshot(budget=32000):
    return {'investigation_brief': 'Inspect source:test source facts', 'model_token_budget': budget,
            'feed_context': {'records': [{'id': 'source:test', 'layer': 'weather', 'status': 'forecast',
                                         'name': 'Offline weather fixture', 'rain_mm': 3}],
                             'sources': [], 'selection': {}, 'usable_current': True},
            'source_context': {'evidence': []}, 'weather_context': {}}


def injected_transport(calls, total_tokens=100):
    def execute(payload):
        calls.append(copy.deepcopy(payload))
        choice = payload.get('tool_choice')
        response = {'id': 'offline-response-' + str(len(calls)), 'model': 'offline-model',
                    'status': 'completed', 'usage': {'total_tokens': total_tokens}}
        if isinstance(choice, dict):
            response['output'] = [{'type': 'function_call', 'name': choice['name'], 'arguments': '{}',
                                   'call_id': 'offline-call-' + str(len(calls))}]
        else:
            finding = {'summary': 'Source record reports a value of 3. Human assessment remains required.',
                       'findings': [{'source_id': 'source:test', 'finding': 'Source record value: 3.'}],
                       'gaps': [], 'requires_human_review': True}
            response['output'] = [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(finding)}]}]
        return response
    return execute


class ChiefModelBudgetBoundaryTests(unittest.TestCase):
    def analyze(self, snapshot, calls, tokens=100):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'offline-fake-not-transmitted', 'OPENAI_MODEL': 'offline-model'}):
            return analyze_live_feed(snapshot, request_fn=injected_transport(calls, tokens))

    def test_tiny_allowance_prevents_provider_entry(self):
        calls = []
        result = self.analyze(source_snapshot(1), calls)
        self.assertEqual(calls, [])
        self.assertEqual(result['model_calls'], [])

    def test_observed_overrun_keeps_actual_paid_response_receipt(self):
        calls = []
        result = self.analyze(source_snapshot(12000), calls, 20000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result['model_calls']), 1)
        self.assertEqual(result['model_calls'][0]['response_id'], 'offline-response-1')
        self.assertEqual(result['model_calls'][0]['usage']['total_tokens'], 20000)

    def test_successful_pair_retains_exactly_four_transport_receipts(self):
        calls = []
        result = self.analyze(source_snapshot(), calls)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(result['model_calls']), 4)
        self.assertEqual(len({receipt['response_id'] for receipt in result['model_calls']}), 4)

    def test_chief_context_is_bounded_without_losing_selected_first_record(self):
        raw = source_snapshot()
        raw['feed_context']['records'] = [
            {'id': 'source:' + str(i), 'layer': 'news', 'title': 'Large offline metadata ' * 100,
             'notice': 'Description ' * 300} for i in range(100)]
        raw['weather_context'] = {'weather': {'sites': [
            {'name': 'Offline point', 'hours': [{'time': '2030-01-01T00:00:00+00:00', 'rain_mm': i}
                                               for i in range(400)]} for _ in range(30)]}}
        result = _live_feed_context(raw)
        self.assertLessEqual(len(json.dumps(result, allow_nan=False).encode()), 8000)
        self.assertLessEqual(len(result['feed_context']['records']), 8)
        self.assertEqual(result['feed_context']['records'][0]['id'], 'source:0')


class ChiefSharedModelHandoffTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.service = SimpleNamespace(store=Store(Path(self.directory.name) / 'ledger.sqlite3'), lock=threading.Lock())
        self.calls, self.entered, self.release = [], threading.Event(), threading.Event()
        self.snapshot = source_snapshot()
        transport = injected_transport(self.calls)

        def provider(payload):
            if not self.calls:
                self.entered.set()
                self.release.wait(3)
            return transport(payload)

        def analyze(snapshot, on_event=None):
            return analyze_live_feed(snapshot, on_event=on_event, request_fn=provider)

        self.live = LiveAgents(self.service, ai_fn=analyze,
                               configuration_fn=lambda: {'configured': True, 'model': 'offline-model'})
        self.service.live_agents = self.live
        self.live._snapshot = lambda record_id=None: copy.deepcopy(self.snapshot)
        self.engine = ChiefOfStaff(self.service, executor=ChiefExecutor(self.service))
        self.service._chief = self.engine
        self.environment = patch.dict(os.environ, {'OPENAI_API_KEY': 'offline-fake-not-transmitted',
                                                 'OPENAI_MODEL': 'offline-model'})
        self.environment.start()

    def tearDown(self):
        self.release.set()
        self.engine.close()
        self.live.stop()
        self.environment.stop()
        self.directory.cleanup()

    def case(self):
        roles, requirements = plan_requirements('global', ['sentinel'])
        return self.engine.create('Inspect the recorded source:test source facts', roles=roles,
                                  requirements=requirements, allow_paid=True,
                                  context={'snapshot': self.snapshot, 'evidence_ids': ['source:test'],
                                           'scope': 'global', 'captured_at': '2026-12-12T00:00:00+00:00',
                                           'record_id': None})

    def test_pause_after_first_response_stops_later_calls_and_keeps_receipt(self):
        case = self.case()
        self.engine.step(case['id'])
        self.assertTrue(self.entered.wait(1))
        self.engine.control(case['id'], 'pause')
        self.release.set()
        deadline = time.monotonic() + 2
        run_id = hashlib.sha256(('atlasiq-chief:' + case['id']).encode()).hexdigest()[:32]
        while time.monotonic() < deadline:
            run = self.live.get_run(run_id)
            if run['status'] != 'running':
                break
            time.sleep(.01)
        self.assertEqual(run['status'], 'error')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(run['result']['model_calls']), 1)
        self.assertEqual(self.live._used_today(), 1)
        self.assertEqual(self.engine.get(case['id'])['state'], 'paused')

    def test_cancel_queued_handoff_prevents_provider_entry_and_attempt_count(self):
        case = self.case()
        with patch.object(self.live, 'start', return_value={}):
            self.engine.step(case['id'])
        queued = copy.copy(self.live._manual_request)
        self.engine.control(case['id'], 'cancel')
        self.live._check(manual=True, record_id=queued['record_id'], request_id=queued['id'],
                         investigation_brief=queued.get('investigation_brief'), token_budget=queued.get('token_budget'),
                         request_guard=queued.get('request_guard'))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.live._used_today(), 0)
        self.assertEqual(self.engine.get(case['id'])['state'], 'cancelled')


class ChiefSemanticCalculationBoundaryTests(unittest.TestCase):
    """A number appearing somewhere in inputs does not establish its unit."""

    def semantic_result(self, answer):
        from corridor_lifeline.chief_ai import analyze_chief_case
        snapshot = source_snapshot()
        snapshot['chief_case'] = {
            'scope': 'mine', 'case_id': 'offline-semantic-case',
            'accepted_ids': ['assessment:offline'], 'model_token_budget': 32000,
            'deterministic_summary': {
                'mode': 'synthetic', 'assessment_id': 'assessment:offline',
                'inputs': {'fuel_l': 96000, 'consumption_lph': 2500},
                'baseline': {'exposure_aud': 240000, 'interruption_hours': 9.6},
                'options': [{'cost_aud': 35000}]}}
        question = snapshot['investigation_brief']
        review = {'summary': 'The synthetic scenario calculation is recorded.',
                  'brief_answer': {'question': question, 'status': 'answered',
                                   'answer': answer, 'evidence_ids': ['assessment:offline']},
                  'subquestions': [{'question': 'What calculation was provided?', 'role': 'quant',
                                    'status': 'answered', 'answer': answer,
                                    'evidence_ids': ['assessment:offline']}],
                  'issues': [], 'requires_human_review': True}
        calls = []
        base = injected_transport(calls)

        def transport(payload):
            response = base(payload)
            if payload.get('tool_choice') == 'none':
                response['output'][0]['content'][0]['text'] = json.dumps(review)
            return response

        with patch('corridor_lifeline.chief_ai.configuration',
                   return_value={'configured': True, 'model': 'offline-model'}):
            result = analyze_chief_case(snapshot, request_fn=transport)
        return result, calls

    def test_fuel_inventory_cannot_be_quoted_as_financial_exposure(self):
        result, calls = self.semantic_result('The synthetic scenario modelled exposure is A$96,000.')
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['narrative'], '')
        self.assertEqual(len(result['model_calls']), len(calls))

    def test_consumption_rate_cannot_be_quoted_as_duration(self):
        result, _ = self.semantic_result('The synthetic scenario duration is 2500 hours.')
        self.assertEqual(result['status'], 'error')

    def test_currency_multiplier_cannot_change_a_recorded_calculation(self):
        result, _ = self.semantic_result('The synthetic scenario exposure is AUD 240000 million.')
        self.assertEqual(result['status'], 'error')

    def test_qualitative_model_answer_links_authoritative_calculation(self):
        result, calls = self.semantic_result('The synthetic baseline indicates exposure and interruption; inspect the authoritative calculation for exact quantities.')
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(len(calls), 4)


    def test_even_correct_model_quantities_are_rejected_in_favour_of_typed_tools(self):
        result, _ = self.semantic_result('The synthetic scenario exposure is A$240,000 and interruption is 9.6 hours.')
        self.assertEqual(result['status'], 'error')

    def test_trailing_currency_cannot_bypass_typed_calculation_validation(self):
        for answer in ('The synthetic scenario exposure is 96000 AUD.',
                       'The synthetic scenario exposure is 96000 dollars.'):
            with self.subTest(answer=answer):
                result, _ = self.semantic_result(answer)
                self.assertEqual(result['status'], 'error')

    def test_worded_negative_cannot_reverse_a_positive_calculation(self):
        result, _ = self.semantic_result('The synthetic scenario exposure is negative A$240,000.')
        self.assertEqual(result['status'], 'error')


class ChiefHistoricalAssessmentBoundaryTests(unittest.TestCase):
    def test_changed_assessment_never_reuses_the_previous_paid_answer(self):
        calls = []
        run = {'id': 'prior', 'status': 'completed',
               'snapshot': {'chief_case': {'scope': 'mine',
                                         'deterministic_summary': {'assessment_id': 'assessment:old'}}},
               'result': {'model_calls': [{'response_id': 'already-recorded'}]}}
        live = SimpleNamespace(get_run=lambda _: copy.deepcopy(run),
                               request_investigation=lambda *a, **k: calls.append((a, k)))
        execution = {'case_id': 'same-case', 'context': {
            'scope': 'mine', 'assessment': {'assessment_id': 'new'},
            'evidence_ids': ['assessment:old', 'assessment:new']}}
        result = ChiefExecutor(SimpleNamespace(live_agents=live))._model_pair({}, execution)
        self.assertEqual(result['status'], 'needs_human_input')
        self.assertNotIn('chief_review', result['artifacts'])
        self.assertEqual(calls, [])
        self.assertEqual(result['linked_model_receipts'], run['result']['model_calls'])

    def test_changed_selected_source_never_reuses_previous_selected_source_answer(self):
        question = 'What does the selected road notice report?'
        answer = {'question': question, 'status': 'answered',
                  'answer': 'The captured source reports Road open.', 'evidence_ids': ['road:old']}
        run = {'status': 'completed',
               'snapshot': {'chief_case': {'scope': 'global', 'deterministic_summary': None},
                            'feed_context': {'selection': {'record_id': 'road:old'}}},
               'result': {'narrative': answer['answer'], 'agents': [], 'model_calls': [],
                          'chief_review': {'brief_answer': answer, 'subquestions': [], 'issues': []}}}
        live = SimpleNamespace(get_run=lambda _: run)
        execution = {'case_id': 'stable-case', 'brief': question, 'context': {
            'scope': 'global', 'record_id': 'road:new', 'evidence_ids': ['road:old', 'road:new']}}
        result = ChiefExecutor(SimpleNamespace(live_agents=live))._model_pair({'revision': 1}, execution)
        self.assertEqual(result['status'], 'needs_human_input')
        self.assertNotIn('chief_review', result['artifacts'])

    def test_explicit_input_refresh_never_relabels_historical_model_as_current(self):
        run = {'status': 'completed', 'snapshot': {
            'chief_case': {'scope': 'global', 'deterministic_summary': None},
            'feed_context': {'selection': {'record_id': None}}},
            'result': {'model_calls': [{'response_id': 'recorded-response'}]}}
        live = SimpleNamespace(get_run=lambda _: run)
        execution = {'case_id': 'stable-case', 'context': {
            'scope': 'global', 'record_id': None, 'review_origin': 'human_requested_followup',
            'evidence_ids': ['source:old', 'source:new']}}
        result = ChiefExecutor(SimpleNamespace(live_agents=live))._model_pair({'revision': 1}, execution)
        self.assertEqual(result['status'], 'needs_human_input')
        self.assertEqual(result['linked_model_receipts'], run['result']['model_calls'])

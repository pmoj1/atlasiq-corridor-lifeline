"""Offline behavior tests for the durable Chief supervisor, never paid calls."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from corridor_lifeline.chief_of_staff import ChiefOfStaff, TERMINAL


class ChiefTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'ledger.sqlite3'
        self.engines = []

    def tearDown(self):
        for engine in self.engines:
            engine.close()
        self.directory.cleanup()

    def engine(self, executor=None, **kwargs):
        engine = ChiefOfStaff(self.path, executor=executor or self.good, **kwargs)
        self.engines.append(engine)
        return engine

    @staticmethod
    def good(role, task, context):
        return {'status': 'completed', 'summary': f'{role} checked the captured record.',
                'evidence_ids': ['source:one'], 'issues': [],
                'answers': [{'requirement_id': r['id'], 'status': 'answered',
                             'answer': f'{role} answered: {r["question"]}', 'evidence_ids': ['source:one']}
                            for r in context['requirements'] if r['role'] == role]}

    def create(self, engine, **kwargs):
        return engine.create('Check the available environmental evidence.', roles=['sentinel'],
                             context={'evidence_ids': ['source:one']}, **kwargs)

    def drain(self, engine, identity, count=40):
        for _ in range(count):
            result = engine.get(identity)
            if result['state'] not in ('queued', 'running', 'revision_requested', 'under_review'):
                return result
            engine.step(identity)
        return engine.get(identity)

    def mutate(self, engine, identity, change):
        with engine._db(True) as db:
            case = engine._load(db, identity)
            change(case)
            engine._save(db, case)

    def test_complete_persisted_requirements_and_events_no_external_action(self):
        engine = self.engine()
        case = self.create(engine)
        result = self.drain(engine, case['id'])
        self.assertEqual(result['state'], 'completed')
        self.assertTrue(all(r['status'] == 'answered' for r in result['requirements']))
        self.assertTrue(result['briefing']['human_review_required'])
        self.assertEqual([t['role'] for t in result['tasks']], ['sentinel', 'auditor'])
        events = result['events']
        self.assertTrue(any(e['event'] == 'review_started' for e in events))
        self.assertEqual([e['id'] for e in events], sorted(e['id'] for e in events))
        self.assertEqual(self.engine().get(case['id'])['briefing'], result['briefing'])
        self.assertTrue(all(e['id'] > events[0]['id'] for e in engine.events(case['id'], after=events[0]['id'])))

    def test_targeted_auditor_revision_reassigns_relevant_role_then_rechecks(self):
        calls = []
        def execute(role, task, context):
            calls.append((role, task['revision']))
            output = self.good(role, task, context)
            if role == 'auditor' and task['revision'] == 0:
                output['issues'] = [{'role': 'sentinel', 'defect': 'Observation time is not explained.',
                                     'expected_output': 'Explain the captured observation time and unknown timezone.'}]
            return output
        engine = self.engine(execute)
        result = self.drain(engine, self.create(engine)['id'])
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(result['cycle'], 2)
        self.assertEqual(calls, [('sentinel', 0), ('auditor', 0), ('sentinel', 1), ('auditor', 1)])
        revision = next(t for t in result['tasks'] if t['revision'] == 1 and t['role'] == 'sentinel')
        self.assertIn('Observation time', revision['objective'])
        self.assertIsNotNone(revision['parent_review_id'])
        self.assertEqual(len(result['reviews']), 2)

    def test_custom_questions_require_explicit_answers_not_generic_summary(self):
        engine = self.engine(lambda *_: {'status': 'completed', 'summary': 'Everything is fine.', 'evidence_ids': ['source:one']})
        requirements = [{'id': 'specific', 'role': 'sentinel', 'question': 'What is the exact observation time?', 'requires_evidence': True}]
        result = self.drain(engine, self.create(engine, requirements=requirements)['id'])
        self.assertEqual(result['state'], 'waiting_for_evidence')
        self.assertEqual(result['requirements'][0]['status'], 'blocked')
        self.assertIn('explicit answer', result['requirements'][0]['reason'])
        self.assertIsNotNone(result['briefing'])
        self.assertTrue(result['briefing']['unresolved_gaps'])

    def test_foreign_citations_cannot_pass_even_when_summary_claims_complete(self):
        def execute(role, task, context):
            result = self.good(role, task, context)
            if role == 'sentinel':
                result['findings'] = [{'finding': 'Unsupported finding', 'evidence_ids': ['invented:one']}]
            return result
        engine = self.engine(execute)
        result = self.drain(engine, self.create(engine, limits={'max_cycles': 2})['id'])
        self.assertEqual(result['state'], 'waiting_for_evidence')
        self.assertEqual(result['cycle'], 2)
        self.assertTrue(any('outside' in i['defect'] for r in result['reviews'] for i in r['issues']))

    def test_known_scope_limitations_do_not_reinvestigate_forever(self):
        def execute(role, task, context):
            result = self.good(role, task, context)
            result['limitations'] = ['Public records do not establish mine operating status.']
            return result
        engine = self.engine(execute)
        result = self.drain(engine, self.create(engine)['id'])
        self.assertEqual(result['state'], 'completed_with_limitations')
        self.assertEqual(result['cycle'], 1)
        self.assertTrue(result['briefing']['limitations'])

    def test_missing_evidence_blocks_without_fabrication(self):
        def execute(role, task, context):
            result = self.good(role, task, context)
            if role == 'sentinel':
                result.update(gaps=['No current observation time.'], answers=[])
            return result
        engine = self.engine(execute)
        result = self.drain(engine, self.create(engine)['id'])
        self.assertEqual(result['state'], 'waiting_for_evidence')
        self.assertEqual(result['requirements'][0]['status'], 'partially_answered')
        self.assertEqual(len(result['tasks']), 2)

    def test_async_pending_polls_same_task_once_and_counts_unique_receipts(self):
        calls = []
        receipts = [{'response_id': 'actual-test-receipt', 'usage': {'total_tokens': 12}}]
        def execute(role, task, context):
            calls.append((role, task['polling']))
            if role == 'sentinel' and not task['polling']:
                return {'status': 'waiting_for_evidence', 'pending': True, 'external_run_id': 'recorded-run',
                        'summary': 'Existing model investigation is running.', 'next_poll_seconds': 1}
            output = self.good(role, task, context)
            output['model_calls'] = receipts
            return output
        engine = self.engine(execute)
        case = self.create(engine, allow_paid=True)
        engine.step(case['id'])
        pending = engine.get(case['id'])['tasks'][0]
        self.assertEqual(pending['attempt'], 1)
        self.assertTrue(pending['pending'])
        self.mutate(engine, case['id'], lambda c: c['tasks'][0].update(next_poll_at='2000-01-01T00:00:00+00:00'))
        result = self.drain(engine, case['id'])
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(result['tasks'][0]['attempt'], 1)
        self.assertEqual(result['metrics']['model_requests'], 1)
        self.assertEqual(result['metrics']['reported_tokens'], 12)
        self.assertEqual(calls, [('sentinel', False), ('sentinel', True), ('auditor', False)])

    def test_paid_budget_block_keeps_other_deterministic_roles_working(self):
        calls = []
        def execute(role, task, context):
            calls.append(role)
            if role == 'sentinel':
                return {'status': 'budget_blocked', 'summary': 'Existing daily model limit reached.'}
            return self.good(role, task, context)
        engine = self.engine(execute)
        case = engine.create('Review current evidence and calculations', roles=['sentinel', 'quant'], context={'evidence_ids': ['source:one']})
        result = self.drain(engine, case['id'])
        self.assertEqual(calls, ['sentinel', 'quant', 'auditor'])
        self.assertEqual(result['state'], 'budget_blocked')
        self.assertIsNotNone(result['briefing'])

    def test_pause_and_cancel_do_not_reopen_from_late_results(self):
        started, finish = threading.Event(), threading.Event()
        def execute(role, task, context):
            started.set(); finish.wait(3)
            return self.good(role, task, context)
        engine = self.engine(execute)
        case = self.create(engine)
        thread = threading.Thread(target=engine.step, args=(case['id'],))
        thread.start(); self.assertTrue(started.wait(1))
        engine.control(case['id'], 'pause')
        self.assertEqual(engine.get(case['id'])['state'], 'paused')
        finish.set(); thread.join(2)
        self.assertEqual(engine.get(case['id'])['state'], 'paused')
        engine.control(case['id'], 'resume')
        self.assertEqual(self.drain(engine, case['id'])['state'], 'completed')
        started.clear(); finish.clear()
        second = self.create(engine)
        thread = threading.Thread(target=engine.step, args=(second['id'],))
        thread.start(); self.assertTrue(started.wait(1))
        engine.control(second['id'], 'cancel')
        finish.set(); thread.join(2)
        result = engine.get(second['id'])
        self.assertEqual(result['state'], 'cancelled')
        self.assertEqual(result['tasks'][0]['state'], 'cancelled')
        self.assertEqual(len([e for e in result['events'] if e['event'] == 'task_completed']), 0)

    def test_multiple_engine_instances_cannot_claim_same_live_task(self):
        started, finish = threading.Event(), threading.Event()
        def execute(role, task, context):
            started.set(); finish.wait(3)
            return self.good(role, task, context)
        first, second = self.engine(execute), self.engine(execute)
        case = self.create(first)
        thread = threading.Thread(target=first.step, args=(case['id'],))
        thread.start(); self.assertTrue(started.wait(1))
        self.assertIsNone(second.step(case['id']))
        finish.set(); thread.join(2)
        self.assertEqual(first.get(case['id'])['metrics']['task_attempts'], 1)

    def test_restart_expired_claim_blocks_replay_of_indeterminate_execution(self):
        engine = self.engine()
        case = self.create(engine)
        claimed = engine._claim(case['id'])
        self.assertTrue(claimed)
        self.mutate(engine, case['id'], lambda c: c['tasks'][0].update(lease_until='2000-01-01T00:00:00+00:00'))
        restarted = self.engine(lambda *_: self.fail('Interrupted execution must never replay'))
        restarted.step(case['id'])
        result = restarted.get(case['id'])
        self.assertEqual(result['state'], 'waiting_for_evidence')
        self.assertTrue(result['tasks'][0]['indeterminate'])
        with self.assertRaises(ValueError):
            restarted.control(case['id'], 'resume')

    def test_execution_deadline_stops_hung_worker_and_no_replay(self):
        finish = threading.Event()
        def execute(*_):
            finish.wait(5)
            return {'status': 'completed', 'summary': 'Late output'}
        engine = self.engine(execute, lease_seconds=1)
        case = self.create(engine, limits={'max_elapsed_seconds': 1})
        result = engine.step(case['id'])
        self.assertEqual(result['state'], 'failed')
        self.assertTrue(result['tasks'][0]['indeterminate'])
        finish.set()
        self.assertIsNone(engine.step(case['id']))

    def test_background_selection_not_starved_by_old_terminal_cases(self):
        engine = self.engine()
        for _ in range(101):
            case = self.create(engine)
            engine.control(case['id'], 'cancel')
        newest = self.create(engine)
        result = engine.step()
        self.assertEqual(result['id'], newest['id'])
        self.assertEqual(result['metrics']['task_attempts'], 1)

    def test_missing_independent_audit_cannot_complete_custom_questions(self):
        def execute(role, task, context):
            output = self.good(role, task, context)
            if role == 'auditor':
                output.pop('issues')
            return output
        engine = self.engine(execute)
        requirements = [{'id': 'specific', 'role': 'sentinel', 'question': 'State the recorded source fact.'}]
        result = self.drain(engine, self.create(engine, requirements=requirements)['id'])
        self.assertEqual(result['state'], 'waiting_for_evidence')
        self.assertTrue(any(i['role'] == 'auditor' for i in result['reviews'][-1]['issues']))

    def test_malformed_evidence_or_output_fails_closed_without_worker_exception(self):
        engine = self.engine()
        for malformed in ('source:one', 2, [{}]):
            with self.assertRaises(ValueError):
                engine.create('Brief', roles=['sentinel'], context={'evidence_ids': malformed})
        for malformed in ({'evidence_ids': 1}, {'findings': ['bad']}, {'issues': [{'role': 'fictional'}]}, {'gaps': [{}]}):
            def execute(role, task, context):
                return {'status': 'completed', 'summary': 'Malformed result', **malformed}
            current = self.engine(execute)
            result = self.drain(current, self.create(current)['id'])
            self.assertEqual(result['state'], 'waiting_for_evidence')
            self.assertTrue(any(t['output'].get('error_code') == 'executor_error' for t in result['tasks']))

    def test_idempotency_is_durable_and_binds_intent_not_snapshot_transport(self):
        engine = self.engine()
        first = engine.create('Brief', roles=['sentinel'], context={'scope': 'global', 'evidence_ids': ['a'], 'captured_at': 'old'}, idempotency_key='request-one')
        second = self.engine().create('Brief', roles=['sentinel'], context={'scope': 'global', 'evidence_ids': ['b'], 'captured_at': 'new'}, idempotency_key='request-one')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(second['context']['captured_at'], 'old')
        self.assertEqual(len(engine.list()['items']), 1)
        with self.assertRaises(ValueError):
            engine.create('Different brief', roles=['sentinel'], idempotency_key='request-one')
        with self.assertRaises(ValueError):
            engine.create('Brief', roles=['sentinel'], context={'scope': 'mine'}, idempotency_key='request-one')

    def test_additional_input_preserves_original_and_assigns_bounded_paused_revision(self):
        def execute(role, task, context):
            output = self.good(role, task, context)
            if role == 'sentinel' and not context['context'].get('observation_time'):
                output.update(gaps=['Observation time missing.'], answers=[])
            return output
        engine = self.engine(execute)
        case = self.create(engine)
        blocked = self.drain(engine, case['id'])
        self.assertEqual(blocked['state'], 'waiting_for_evidence')
        supplied = engine.provide_input(case['id'], {'observation_time': '2026-12-12T00:00:00Z', 'evidence_ids': ['source:two']})
        self.assertEqual(supplied['state'], 'paused')
        self.assertEqual(supplied['cycle'], 2)
        self.assertNotIn('observation_time', supplied['context_history'][0]['context'])
        self.assertEqual(supplied['context']['evidence_ids'], ['source:one', 'source:two'])
        engine.control(case['id'], 'resume')
        result = self.drain(engine, case['id'])
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(result['tasks'][-2]['role'], 'sentinel')

    def test_default_mine_idempotency_binds_selected_id_not_generated_assessment(self):
        engine = self.engine()
        first = engine.create('Review the default mining scenario', roles=['quant'],
                              context={'scope': 'mine', 'requested_assessment_id': None,
                                       'assessment': {'assessment_id': 'generated-first', 'as_of': 'first'}},
                              idempotency_key='default-mine-request')
        repeated = engine.create('Review the default mining scenario', roles=['quant'],
                                 context={'scope': 'mine', 'requested_assessment_id': None,
                                          'assessment': {'assessment_id': 'generated-second', 'as_of': 'second'}},
                                 idempotency_key='default-mine-request')
        self.assertEqual(first['id'], repeated['id'])
        self.assertEqual(repeated['context']['assessment']['assessment_id'], 'generated-first')
        with self.assertRaises(ValueError):
            engine.create('Review the default mining scenario', roles=['quant'],
                          context={'scope': 'mine', 'requested_assessment_id': 'explicit-saved-id',
                                   'assessment': {'assessment_id': 'explicit-saved-id'}},
                          idempotency_key='default-mine-request')
        selected = engine.create('Review a selected scenario', roles=['quant'],
                                 context={'scope': 'mine', 'requested_assessment_id': 'saved-one',
                                          'assessment': {'assessment_id': 'saved-one'}},
                                 idempotency_key='selected-mine-request')
        with self.assertRaises(ValueError):
            engine.create('Review a selected scenario', roles=['quant'],
                          context={'scope': 'mine', 'requested_assessment_id': 'saved-two',
                                   'assessment': {'assessment_id': 'saved-two'}},
                          idempotency_key='selected-mine-request')

    def test_model_usage_overrun_blocks_only_future_model_work_then_reports_budget(self):
        calls = []
        def execute(role, task, context):
            calls.append((role, context['model_budget_blocked']))
            output = self.good(role, task, context)
            if role == 'sentinel':
                output['model_calls'] = [{'response_id': 'receipt-a', 'usage': {'total_tokens': 2}}]
            return output
        engine = self.engine(execute)
        case = engine.create('Brief', roles=['sentinel', 'quant'], context={'evidence_ids': ['source:one']}, limits={'max_tokens': 1})
        result = self.drain(engine, case['id'])
        self.assertEqual(result['state'], 'budget_blocked')
        self.assertEqual(calls, [('sentinel', False), ('quant', True), ('auditor', True)])
        self.assertTrue(result['briefing']['audit_issues'])

    def test_waiting_retryable_source_gap_triggers_targeted_second_pass(self):
        def execute(role, task, context):
            if role == 'sentinel' and task['revision'] == 0:
                return {'status': 'waiting_for_evidence', 'summary': 'Cache record needs recheck.', 'retryable': True}
            return self.good(role, task, context)
        engine = self.engine(execute)
        result = self.drain(engine, self.create(engine)['id'])
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(result['cycle'], 2)
        self.assertEqual([t['role'] for t in result['tasks']], ['sentinel', 'auditor', 'sentinel', 'auditor'])

    def test_active_capacity_is_atomic_and_idempotent_retry_works_when_full(self):
        engine = self.engine()
        first = engine.create('First case', roles=['sentinel'], idempotency_key='first-request')
        for index in range(7):
            engine.create(f'Existing case {index}', roles=['sentinel'])
        same = engine.create('First case', roles=['sentinel'], idempotency_key='first-request')
        self.assertEqual(same['id'], first['id'])
        with self.assertRaises(ValueError):
            engine.create('Ninth active case', roles=['sentinel'])
        engine.control(first['id'], 'pause')
        engine.create('Replacement active case', roles=['sentinel'])
        with self.assertRaises(ValueError):
            engine.control(first['id'], 'resume')

    def test_competing_creation_cannot_exceed_eight_active_cases(self):
        first, second = self.engine(), self.engine()
        for index in range(7):
            first.create(f'Existing case {index}', roles=['sentinel'])
        barrier = threading.Barrier(2)
        outcomes = []
        def create(engine, name):
            barrier.wait()
            try:
                engine.create(name, roles=['sentinel'])
                outcomes.append('created')
            except ValueError:
                outcomes.append('capacity')
        threads = [threading.Thread(target=create, args=(first, 'Race one')), threading.Thread(target=create, args=(second, 'Race two'))]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(sorted(outcomes), ['capacity', 'created'])
        self.assertEqual(len(first.list()['items']), 8)

    def test_input_and_limits_validation(self):
        engine = self.engine()
        for kwargs in ({'roles': ['unknown']}, {'roles': ['sentinel', 'sentinel']}, {'limits': {'max_cycles': True}},
                       {'limits': {'max_model_requests': 5}}, {'allow_paid': 'yes'}):
            with self.assertRaises(ValueError):
                engine.create('Valid brief', **kwargs)
        with self.assertRaises(ValueError):
            engine.create(' ')
        with self.assertRaises(ValueError):
            engine.create('Valid brief', requirements=[{'id': 'r', 'role': 'quant', 'question': 'q', 'requires_evidence': 'yes'}])

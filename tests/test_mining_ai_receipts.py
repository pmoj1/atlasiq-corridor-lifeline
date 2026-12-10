"""Provider-returned receipt evidence survives manual tools, failure and jobs."""
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from corridor_lifeline.mining_ai import investigate_with_ai
from corridor_lifeline.mining_jobs import JobManager
from corridor_lifeline.mining import demo_scenario
from test_mining_jobs import FakeService


class ManualReceiptTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'OPENAI_API_KEY': 'offline-fake', 'OPENAI_MODEL': 'configured-model'})
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline test'))
        self.env.start(); self.network.start()
    def tearDown(self):
        self.network.stop(); self.env.stop()
    def provider(self, fail=False, text='Synthetic scenario only; human review required.', metadata=True):
        calls = []
        def request(payload):
            calls.append(payload)
            if fail and len(calls) == 2:
                raise TimeoutError('private provider detail')
            result = {'output': [{'type': 'function_call', 'name': name, 'arguments': '{}', 'call_id': name}
                                 for name in ('get_continuity_assessment', 'get_source_evidence')]} if len(calls) == 1 else {
                                 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}
            if metadata:
                result.update(id='mock-response-'+str(len(calls)), model='returned-model',
                              usage={'input_tokens': 12, 'output_tokens': 3, 'total_tokens': 15,
                                     'input_tokens_details': {'cached_tokens': 7, 'private': 'never disclose'},
                                     'private': 'never disclose', 'bad_tokens': 123})
            return result
        return request, calls
    def test_success_preserves_actual_ids_model_and_numeric_usage(self):
        provider, _ = self.provider()
        result = investigate_with_ai({}, [], request_fn=provider)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual([r['response_id'] for r in result['model_calls']], ['mock-response-1', 'mock-response-2'])
        self.assertEqual(result['model_calls'][0]['model'], 'returned-model')
        self.assertEqual(result['model_calls'][0]['usage']['total_tokens'], 15)
        self.assertEqual(result['model_calls'][0]['usage']['input_tokens_details'], {'cached_tokens': 7})
        self.assertNotIn('never disclose', json.dumps(result))
        self.assertNotIn('bad_tokens', json.dumps(result))
    def test_partial_timeout_preserves_only_received_receipt(self):
        provider, calls = self.provider(fail=True)
        result = investigate_with_ai({}, [], request_fn=provider)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['narrative'], '')
        self.assertEqual(len(result['model_calls']), 1)
        self.assertEqual(result['model_calls'][0]['response_id'], 'mock-response-1')
        self.assertNotIn('private provider detail', json.dumps(result))
    def test_missing_provider_metadata_is_not_filled_from_configuration_or_counts(self):
        provider, _ = self.provider(metadata=False)
        result = investigate_with_ai({}, [], request_fn=provider)
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(all(r == {'response_id': None, 'model': None, 'usage': {}} for r in result['model_calls']))
    def test_claim_rejection_retains_both_actual_response_receipts(self):
        provider, _ = self.provider(text='Verified road closure has halted the mine.')
        result = investigate_with_ai({}, [], request_fn=provider)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['narrative'], '')
        self.assertEqual(len(result['model_calls']), 2)
    def test_unsafe_usage_values_are_omitted(self):
        provider, _ = self.provider()
        def altered(payload):
            result = provider(payload)
            result['usage'] = {'total_tokens': True, 'input_tokens': -1, 'output_tokens': 'secret',
                               'output_tokens_details': {'reasoning_tokens': 4, 'other': 'private'}}
            return result
        result = investigate_with_ai({}, [], request_fn=altered)
        self.assertEqual(result['model_calls'][0]['usage'], {'output_tokens_details': {'reasoning_tokens': 4}})
    def test_receipts_persist_through_job_restart_and_investigation_json_export(self):
        for fail in (False, True):
            with self.subTest(partial_failure=fail), tempfile.TemporaryDirectory() as tmp:
                service = FakeService(Path(tmp)/'state.db')
                saved = service.store.save(demo_scenario())
                provider, _ = self.provider(fail=fail)
                def ai(assessment, evidence, on_event=None):
                    return investigate_with_ai(assessment, evidence, request_fn=provider, on_event=on_event)
                manager = JobManager(service, ai_fn=ai, configuration_fn=lambda: {'configured': True, 'model': 'configured-model'})
                try:
                    job = manager.submit(saved['assessment_id'], use_ai=True)
                    manager.executor.submit(lambda: None).result(timeout=3)
                    record = manager.get(job['id'])
                    self.assertEqual(record['status'], 'completed')  # Deterministic brief survives AI failure.
                    receipts = record['result']['ai']['model_calls']
                    self.assertEqual(len(receipts), 1 if fail else 2)
                    manager.shutdown()
                    manager = JobManager(service)
                    self.assertEqual(manager.get(job['id'])['result']['ai']['model_calls'], receipts)
                    with service.store.connect() as db:
                        persisted = [json.loads(row[0]) for row in db.execute('SELECT payload FROM investigations')]
                    self.assertEqual(persisted[0]['ai']['model_calls'], receipts)
                    exported = json.loads(json.dumps(manager.get(job['id']), allow_nan=False))
                    self.assertEqual(exported['result']['ai']['model_calls'], receipts)
                finally:
                    manager.shutdown()

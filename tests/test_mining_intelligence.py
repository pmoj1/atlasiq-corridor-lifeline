import copy
from datetime import datetime, timezone, timedelta
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining_live_agents import LiveAgents
from corridor_lifeline.mining_intelligence import Intelligence


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name)
        self.agents = LiveAgents(self.service, configuration_fn=lambda: {'configured': True})
        self.service._live_agents = self.agents
        self.intelligence = Intelligence(self.service)
        now = datetime.now(timezone.utc).isoformat()
        self.snapshot = {'as_of': now, 'weather_context': {'status': 'partial', 'weather': {
            'status': 'partial', 'model_run_at': None, 'source_url': 'https://example.org/weather', 'fetched_at': now,
            'sites': [{'name': 'Forecast point', 'lat': 7.2, 'lon': -5.6, 'hours': [{'time': now, 'rain_mm': 2}]}]}},
            'source_context': {'status': 'ok', 'gaps': [], 'evidence': [
                {'id': 'event-a', 'url': 'https://example.org/event', 'observed_at': now, 'retrieved_at': now, 'max_age_hours': 1, 'health': 'current'}]},
            'limitations': ['No verified mine impact.']}
        with self.service.monitor.condition:
            self.service.monitor.weather = copy.deepcopy(self.snapshot['weather_context']['weather'])
        self.service.source_state = copy.deepcopy(self.snapshot['source_context'])
    def tearDown(self):
        self.service.close()
        self.tmp.cleanup()
    def save_run(self, key, status):
        result = {'status': status, 'artifact': {'summary': 'Stored interpretation'}, 'narrative': 'Stored interpretation',
                  'agents': [], 'model_calls': [{'response_id': 'resp_'+key, 'model': 'test', 'usage': {}}]}
        self.agents._save_run({'id': key, 'status': status, 'fingerprint': key, 'started_at': self.snapshot['as_of'],
            'finished_at': self.snapshot['as_of'], 'snapshot': copy.deepcopy(self.snapshot), 'result': result})
    def test_latest_success_distinct_failed_attempt_and_historical_sources_immutable(self):
        self.save_run('success', 'completed')
        self.save_run('failure', 'error')
        original = self.agents.get_run('success')['snapshot']
        with self.service.monitor.condition:
            self.service.monitor.weather['fetched_at'] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self.service.source_state['evidence'][0]['observed_at'] = '2020-01-01T00:00:00Z'
        with patch.object(self.service, 'refresh_sources', side_effect=AssertionError('GET must not fetch')), patch('corridor_lifeline.mining_monitor.fetch_weather', side_effect=AssertionError('GET must not fetch')):
            brief = self.intelligence.briefing()
            provenance = self.intelligence.provenance('success')
        self.assertEqual(brief['latest_successful_run']['id'], 'success')
        self.assertEqual(brief['latest_attempt']['id'], 'failure')
        self.assertEqual(brief['current_freshness']['weather']['status'], 'stale')
        self.assertEqual(brief['current_freshness']['context']['evidence'][0]['health'], 'stale')
        self.assertEqual(provenance['recorded_snapshot'], original)
        self.assertEqual(self.agents.get_run('success')['snapshot'], original)
        weather = next(record for record in provenance['sources'] if record['kind'] == 'forecast')
        self.assertEqual(weather['id'], 'weather:Forecast point')
        self.assertEqual(weather['forecast_valid_at'], self.snapshot['as_of'])
        self.assertIsNone(weather['observed_at'])
        self.assertIsNone(weather['model_run_at'])
        self.assertTrue(weather['gaps'])
        provenance['recorded_snapshot']['source_context']['evidence'].clear()
        self.assertTrue(self.agents.get_run('success')['snapshot']['source_context']['evidence'])
    def test_missing_run_and_empty_brief_are_explicit(self):
        with self.assertRaises(ValueError): self.intelligence.provenance('missing')
        brief = self.intelligence.briefing()
        self.assertIsNone(brief['latest_successful_run'])
        self.assertIsNone(brief['latest_attempt'])
        self.assertEqual(brief['sources'], [])
    def test_credential_proof_current_process_exact_key_model_receipts_and_failure(self):
        def success(snapshot, on_event=None):
            return {'status': 'completed', 'model_calls': [{'response_id': 'resp_actual', 'model': 'model-a', 'usage': {}}]}
        self.agents.ai_fn = success
        self.agents.enabled = True
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'unit-secret-a', 'OPENAI_MODEL': 'model-a'}):
            self.assertFalse(self.agents.connection_status()['verified'])
            self.agents._check()
            connection = self.agents.connection_status()
            self.assertTrue(connection['verified'])
            self.assertNotIn('unit-secret', json.dumps(connection))
            with patch.dict(os.environ, {'OPENAI_API_KEY': 'unit-secret-b'}):
                self.assertFalse(self.agents.connection_status()['verified'])
                self.assertEqual(self.agents.connection_status()['verification_status'], 'credentials_changed')
            with patch.dict(os.environ, {'OPENAI_API_KEY': ' unit-secret-a '}):
                self.assertFalse(self.agents.connection_status()['verified'])
            with patch.dict(os.environ, {'OPENAI_MODEL': 'model-b'}):
                self.assertFalse(self.agents.connection_status()['verified'])
            self.agents.ai_fn = lambda *args, **kwargs: {'status': 'error', 'model_calls': []}
            self.service.monitor.weather['sites'][0]['hours'][0]['rain_mm'] = 4
            self.agents._check()
            self.assertFalse(self.agents.connection_status()['verified'])
            self.assertEqual(self.agents.connection_status()['verification_status'], 'latest_attempt_failed')
            self.agents.invalidate_connection()
            self.assertEqual(self.agents.connection_status()['verification_status'], 'unverified_current_process')
    def test_old_persisted_receipts_do_not_verify_restarted_process(self):
        self.save_run('historical', 'completed')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'new-secret', 'OPENAI_MODEL': 'test'}):
            self.assertFalse(self.intelligence.briefing()['connection']['verified'])
            self.assertIsNotNone(self.intelligence.briefing()['latest_successful_run'])

import copy
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_server import Store
from corridor_lifeline.mining_live_agents import LiveAgents


class Monitor:
    def __init__(self):
        self.calls = 0
        self.value = {'status': 'ok', 'weather': {'status': 'ok', 'model': 'ECMWF AIFS', 'model_run_at': None,
            'source_url': 'https://open-meteo.com/en/docs/ecmwf-api', 'fetched_at': '2026-12-10T00:00:00Z',
            'sites': [{'name': 'Illustrative point', 'lat': 7.2, 'lon': -5.6,
                       'hours': [{'time': '2026-12-10T01:00:00Z', 'rain_mm': 3, 'wind_kmh': 10}]}]}}
    def status(self):
        self.calls += 1
        return copy.deepcopy(self.value)


class Service:
    def __init__(self, path):
        self.store = Store(path)
        self.lock = threading.Lock()
        self.monitor = Monitor()
        self.source_state = {'status': 'ok', 'evidence': [{'id': 'earthquake1', 'url': 'https://earthquake.usgs.gov/example',
            'observed_at': '2026-12-10T00:00:00Z', 'retrieved_at': '2026-12-10T00:02:00Z', 'magnitude': 3}]}


class LiveAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = Service(Path(self.tmp.name) / 'state.db')
        self.agents = []
        self.calls = []
    def tearDown(self):
        for agent in self.agents:
            agent.stop()
        self.tmp.cleanup()
    def model(self, snapshot, on_event=None):
        self.calls.append(snapshot)
        on_event({'stage': 'tool_started', 'actor': 'Sentinel', 'tool': 'model_request', 'status': 'running', 'message': 'Actual injected callback'})
        return {'status': 'completed', 'narrative': 'Injected analyst artifact', 'roles': ['Sentinel', 'Auditor']}
    def agent(self, configured=True, fn=None):
        agent = LiveAgents(self.service, ai_fn=fn or self.model,
                           configuration_fn=lambda: {'configured': configured, 'model': 'injected'})
        self.agents.append(agent)
        # Deterministic tests explicitly enable memory state, then invoke one poll.
        return agent
    def test_disabled_and_missing_key_never_call_model(self):
        agent = self.agent(configured=False)
        agent._check()
        self.assertEqual(agent.status()['status'], 'disabled')
        agent.enabled = True
        agent._check()
        self.assertEqual(agent.status()['status'], 'blocked')
        self.assertEqual(self.calls, [])
        self.assertEqual(agent.status()['used_today'], 0)
    def test_stale_error_missing_weather_blocked(self):
        agent = self.agent()
        agent.enabled = True
        for state in ('stale', 'error', 'not_checked'):
            self.service.monitor.value['status'] = state
            agent._check()
            self.assertEqual(agent.status()['status'], 'blocked')
        self.assertEqual(self.calls, [])
    def test_real_callback_provenance_and_dedupe_transport_times(self):
        agent = self.agent()
        agent.enabled = True
        agent._check()
        result = agent.status()
        self.assertEqual(result['used_today'], 1)
        self.assertEqual(result['last_run']['status'], 'completed')
        self.assertEqual(result['last_run']['result']['narrative'], 'Injected analyst artifact')
        self.assertEqual(self.calls[0]['weather_context']['weather']['model_run_at'], None)
        self.assertNotIn('scenario', self.calls[0])
        self.assertTrue(any(event['actor'] == 'Sentinel' for event in result['events']))
        self.service.monitor.value['weather']['fetched_at'] = '2026-12-10T00:30:00Z'
        self.service.monitor.value['last_check_at'] = '2026-12-10T00:30:00Z'
        self.service.source_state['evidence'][0]['retrieved_at'] = '2026-12-10T00:30:00Z'
        agent._check()
        self.assertEqual(len(self.calls), 1)
        self.service.monitor.value['weather']['sites'][0]['hours'][0]['rain_mm'] = 4
        agent._check()
        self.assertEqual(len(self.calls), 2)
    def test_success_dedupe_survives_restart_disabled(self):
        agent = self.agent()
        agent.enabled = True
        agent._check()
        agent.stop()
        restarted = self.agent()
        self.assertFalse(restarted.status()['enabled'])
        restarted.enabled = True
        restarted._check()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(restarted.status()['status'], 'waiting_for_change')
    def test_daily_cap_counts_failed_attempts_and_backoff(self):
        def failed(snapshot, on_event=None):
            self.calls.append(snapshot)
            raise OSError('private provider detail')
        agent = self.agent(fn=failed)
        agent.enabled = True
        agent.max_runs_per_day = 2
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now):
            agent._check()
            agent._check()
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(agent.status()['status'], 'backoff')
            self.assertNotIn('private provider detail', str(agent.status()))
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now + timedelta(seconds=61)):
            agent._check()
            agent._check()
            self.assertEqual(len(self.calls), 2)
            self.assertEqual(agent.status()['status'], 'budget_blocked')
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now + timedelta(days=1)):
            agent._check()
            self.assertEqual(len(self.calls), 3)
            self.assertEqual(agent.status()['used_today'], 1)
    def test_single_flight(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(snapshot, on_event=None):
            entered.set()
            release.wait(3)
            return self.model(snapshot, on_event)
        agent = self.agent(fn=blocked)
        agent.enabled = True
        thread = threading.Thread(target=agent._check)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            agent._check()
        finally:
            release.set()
            thread.join(3)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(agent.status()['used_today'], 1)
    def test_configuration_validation_status_does_not_read_monitor(self):
        agent = self.agent()
        for value in (0, 25, True, 1.5, '4'):
            with self.assertRaises(ValueError): agent.configure(True, value)
        with self.assertRaises(ValueError): agent.configure('true', 1)
        before = self.service.monitor.calls
        agent.status()
        self.assertEqual(before, self.service.monitor.calls)

    def test_configured_background_worker_runs_without_browser_and_stops(self):
        completed = threading.Event()
        def model(snapshot, on_event=None):
            result = self.model(snapshot, on_event)
            completed.set()
            return result
        agent = self.agent(fn=model)
        agent.configure(True, 1)
        self.assertTrue(completed.wait(3))
        agent.configure(False, 1)
        agent.stop()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(agent.status()['enabled'])
        self.assertEqual(agent.status()['used_today'], 1)

    def test_restart_interrupts_unfinished_run_and_enforces_backoff(self):
        agent = self.agent()
        agent.enabled = True
        agent._check()
        key = agent.status()['last_run']['id']
        agent.stop()
        import json
        with self.service.store.connect() as db:
            raw = db.execute('SELECT payload FROM live_agent_runs WHERE id=?', (key,)).fetchone()[0]
            run = json.loads(raw)
            run['status'] = 'running'
            db.execute('UPDATE live_agent_runs SET status=?,payload=? WHERE id=?', ('running', json.dumps(run), key))
        restarted = self.agent()
        self.assertEqual(restarted.status()['last_run']['status'], 'indeterminate')
        restarted.enabled = True
        restarted._check()
        self.assertEqual(restarted.status()['status'], 'indeterminate')
        self.assertEqual(len(self.calls), 1)

    def test_failed_model_result_keeps_actual_receipts(self):
        def failed(snapshot, on_event=None):
            return {'status': 'error', 'error': 'Rate limit reached',
                    'model_calls': [{'response_id': 'resp_actual', 'model': 'test-model', 'usage': {'input_tokens': 12}}]}
        agent = self.agent(fn=failed)
        agent.enabled = True
        agent._check()
        result = agent.status()['last_run']
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['result']['model_calls'][0]['response_id'], 'resp_actual')
        self.assertIn('as_of', result['snapshot'])

    def test_cached_source_freshness_reaged_without_changing_timestamps(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        original = self.service.source_state['evidence'][0]
        original.update(observed_at=now.isoformat(), retrieved_at=now.isoformat(), max_age_hours=1, health='current')
        agent = self.agent()
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now):
            current = agent._snapshot()
        self.assertEqual(current['source_context']['evidence'][0]['health'], 'current')
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now + timedelta(hours=2)):
            aged = agent._snapshot()
        self.assertEqual(aged['weather_context']['status'], 'ok')
        self.assertEqual(aged['source_context']['status'], 'stale')
        entry = aged['source_context']['evidence'][0]
        self.assertEqual(entry['health'], 'stale')
        self.assertEqual(entry['observed_at'], original['observed_at'])
        self.assertEqual(entry['retrieved_at'], original['retrieved_at'])
        self.assertTrue(aged['source_context']['gaps'])
        self.assertEqual(original['health'], 'current')
        from corridor_lifeline.mining_live_agents import content_fingerprint
        # Ageing remains visible in snapshots but does not fund a duplicate model run.
        self.assertEqual(content_fingerprint(current), content_fingerprint(aged))

    def test_invalid_and_mixed_source_freshness_visible_to_model(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.service.source_state['evidence'] = [
            {'id': 'fresh', 'observed_at': now.isoformat(), 'max_age_hours': 1},
            {'id': 'missing'},
            {'id': 'naive', 'observed_at': '2026-12-10T00:00:00', 'max_age_hours': 1},
            {'id': 'future', 'observed_at': (now + timedelta(hours=1)).isoformat(), 'max_age_hours': 1}]
        agent = self.agent()
        agent.enabled = True
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now):
            agent._check()
        context = self.calls[0]['source_context']
        self.assertEqual(context['status'], 'partial')
        self.assertEqual([entry['health'] for entry in context['evidence']], ['current', 'invalid', 'invalid', 'invalid'])
        self.assertEqual(len(context['gaps']), 3)

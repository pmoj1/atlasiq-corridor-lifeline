"""Real headless worker recovery with isolated SQLite and injected providers."""
import json
import socket
import sqlite3
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from test_mining_live_agents import Service
from corridor_lifeline.mining_live_agents import LiveAgents, utcnow


class WorkerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = Service(Path(self.tmp.name) / 'state.db')
        self.calls = []
        self.agents = []
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline test'))
        self.network.start()
    def tearDown(self):
        for agent in self.agents:
            agent.stop()
        self.network.stop()
        self.tmp.cleanup()
    def model(self, snapshot, on_event=None):
        self.calls.append(snapshot)
        return {'status': 'completed', 'narrative': 'Injected fixture',
                'model_calls': [{'response_id': 'mock-response', 'model': 'mock', 'usage': {'total_tokens': 2}}]}
    def agent(self, **kwargs):
        agent = LiveAgents(self.service, interval_seconds=.01, ai_fn=kwargs.get('ai_fn', self.model),
                           configuration_fn=lambda: {'configured': True, 'model': 'mock'})
        self.agents.append(agent)
        return agent
    def wait(self, agent, predicate):
        with agent.condition:
            self.assertTrue(agent.condition.wait_for(predicate, timeout=3))

    def test_preprovider_run_write_failure_keeps_thread_alive_and_recovers(self):
        agent = self.agent()
        # Anchor to midday UTC so the 61-second retry cannot cross the UTC day
        # boundary counted by the daily attempt cap when tests run near midnight.
        base = utcnow().replace(hour=12, minute=0, second=0, microsecond=0)
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=base):
            with patch.object(agent, '_save_run', side_effect=sqlite3.OperationalError('private outage')):
                agent.configure(True)
                self.wait(agent, lambda: agent.state == 'storage_error' and not agent.checking)
                self.assertTrue(agent.status()['worker_alive'])
                self.assertTrue(agent.status()['persistence_pending'])
                self.assertEqual(self.calls, [])
                agent.configure(False)
        now = base + timedelta(seconds=61)
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=now):
            agent.configure(True)
            self.wait(agent, lambda: len(self.calls) == 1 and not agent.checking)
            agent.configure(False)
            state = agent.status()
        self.assertFalse(state['persistence_pending'])
        self.assertEqual(state['used_today'], 2)  # Failed durable attempt remains accounted.
        self.assertNotIn('private outage', json.dumps(state))

    def test_postprovider_final_save_failure_flushes_result_without_replay(self):
        agent = self.agent()
        save = agent._save_run
        def failed_final(run):
            if run['status'] == 'completed':
                raise sqlite3.OperationalError('private outage')
            return save(run)
        with patch.object(agent, '_save_run', side_effect=failed_final):
            agent.configure(True)
            self.wait(agent, lambda: agent.state == 'storage_error' and not agent.checking)
            self.assertEqual(len(self.calls), 1)
            self.assertTrue(agent.status()['worker_alive'])
            agent.configure(False)
        agent.configure(True)
        self.wait(agent, lambda: agent.state == 'waiting_for_change' and not agent.checking)
        agent.configure(False)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(agent.status()['used_today'], 1)
        self.assertEqual(agent.status()['last_run']['result']['model_calls'][0]['response_id'], 'mock-response')
        agent.stop()
        restarted = self.agent()
        self.assertFalse(restarted.status()['enabled'])
        restarted.enabled = True
        restarted._check()
        self.assertEqual(len(self.calls), 1)

    def test_crash_after_durable_provider_marker_is_never_automatically_replayed(self):
        agent = self.agent()
        agent.enabled = True
        agent._check()
        run = agent.status()['last_run']
        agent.stop()
        run.update(status='running', result=None)
        with self.service.store.connect() as db:
            db.execute('UPDATE live_agent_runs SET status=?,payload=? WHERE id=?', ('running', json.dumps(run), run['id']))
        restarted = self.agent()
        self.assertEqual(restarted.status()['last_run']['status'], 'indeterminate')
        with patch('corridor_lifeline.mining_live_agents.utcnow', return_value=utcnow() + timedelta(seconds=120)):
            restarted.enabled = True
            restarted._check()
        self.assertEqual(restarted.status()['status'], 'indeterminate')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(restarted.status()['used_today'], 1)

    def test_legacy_unmarked_interrupted_attempt_retains_backoff(self):
        agent = self.agent()
        agent.enabled = True
        agent._check()
        run = agent.status()['last_run']
        agent.stop()
        run.pop('provider_attempted', None)
        run['status'] = 'running'
        with self.service.store.connect() as db:
            db.execute('UPDATE live_agent_runs SET status=?,payload=? WHERE id=?', ('running', json.dumps(run), run['id']))
        restarted = self.agent()
        self.assertEqual(restarted.status()['last_run']['status'], 'interrupted')
        restarted.enabled = True
        restarted._check()
        self.assertEqual(restarted.status()['status'], 'backoff')
        self.assertEqual(len(self.calls), 1)

    def test_storage_read_outage_reports_unknown_count_not_zero_and_stop_works(self):
        agent = self.agent()
        agent.start()
        with patch.object(self.service.store, 'connect', side_effect=sqlite3.OperationalError('private')):
            state = agent.status()
            self.assertEqual(state['status'], 'storage_error')
            self.assertIsNone(state['used_today'])
            agent.stop()
        self.assertFalse(agent.thread.is_alive())

    def test_dead_scheduler_is_visible_and_explicit_start_replaces_it(self):
        agent = self.agent()
        dead = threading.Thread(target=lambda: None)
        dead.start(); dead.join()
        agent.thread, agent.enabled = dead, True
        self.assertEqual(agent.status()['status'], 'worker_error')
        agent.configure(False)
        self.assertTrue(agent.status()['worker_alive'])
        agent.stop()
        self.assertFalse(agent.thread.is_alive())

import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from corridor_lifeline import mining
from corridor_lifeline.mining_server import MiningService, Store
from corridor_lifeline.mining_ai import investigate_with_ai


class MiningPersistenceTests(unittest.TestCase):
    def test_decision_bound_to_immutable_assessment_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'db.sqlite3'
            store = Store(path)
            result = store.save(mining.demo_scenario())
            scenario = mining.demo_scenario()
            scenario['inputs']['fuel_l'] = 1000
            changed = store.save(scenario)
            self.assertNotEqual(result['assessment_id'], changed['assessment_id'])
            body = {'assessment_id': result['assessment_id'], 'option_id': 'alternative',
                    'decision': 'approved', 'reviewer': 'Demo reviewer', 'reason': 'Review only'}
            record = store.approve(body)
            self.assertEqual(record['execution_status'], 'not_executed')
            self.assertEqual(Store(path).load(result['assessment_id'])['scenario']['inputs']['fuel_l'], 96000)
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM approvals').fetchone()[0], 1)
            for update in ({'option_id': 'nonexistent'}, {'reviewer': ''}, {'decision': 'dispatch'}):
                with self.assertRaises(ValueError):
                    store.approve(dict(body, **update))

    def test_ai_tools_use_snapshot_and_evidence_no_external_action(self):
        calls = []
        def fake(payload):
            calls.append(copy.deepcopy(payload))
            if len(calls) == 1:
                return {'output': [{'type': 'function_call', 'name': name, 'arguments': '{}', 'call_id': name}
                                   for name in ('get_continuity_assessment', 'get_source_evidence')]}
            return {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'Synthetic scenario; verify evidence.'}]}]}
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-secret', 'OPENAI_MODEL': 'test-model'}):
            result = investigate_with_ai(mining.demo(), [], fake)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(result['tool_trace']), 2)
        self.assertFalse(calls[0]['store'])
        self.assertEqual({t['name'] for t in calls[0]['tools']}, {'get_continuity_assessment', 'get_source_evidence'})
        self.assertNotIn('test-secret', json.dumps(calls))

    def test_ai_failure_and_missing_key_never_fabricate_narrative(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(investigate_with_ai({}, [])['status'], 'unconfigured')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'secret', 'OPENAI_MODEL': 'test'}):
            result = investigate_with_ai({}, [], lambda _: {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'Unsupported claims'}]}]})
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['narrative'], '')


class MiningHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, 'x' * 32)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, extra=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf, 'Cookie': self.cookie}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        return response.status, json.loads(raw), response.headers

    def login(self):
        status, _, headers = self.request('/api/login', {'token': 'x' * 32})
        self.assertEqual(status, 200)
        self.cookie = headers['Set-Cookie'].split(';')[0]
        self.assertIn('HttpOnly', headers['Set-Cookie'])

    def test_complete_flow_auth_and_csrf(self):
        self.assertEqual(self.request('/api/mining/demo')[0], 401)
        self.assertEqual(self.request('/api/login', {'token': 'x' * 32}, {'Origin': 'https://attacker.invalid'})[0], 403)
        self.assertEqual(self.request('/api/login', {'token': 'x' * 32}, {'X-AtlasIQ-Token': ''})[0], 403)
        self.login()
        status, result, _ = self.request('/api/mining/demo')
        self.assertEqual(status, 200)
        self.assertAlmostEqual(result['comparison']['baseline']['exposure_aud'], 240000)
        status, review, _ = self.request('/api/mining/investigate', {'assessment_id': result['assessment_id'], 'use_ai': False})
        self.assertEqual(status, 200)
        self.assertTrue(review['investigation']['gaps'])
        self.assertTrue(review['investigation_id'])
        with self.service.store.connect() as db:
            saved = json.loads(db.execute('SELECT payload FROM investigations WHERE id=?', (review['investigation_id'],)).fetchone()[0])
        self.assertEqual(saved['assessment_id'], result['assessment_id'])
        self.assertEqual(saved['evidence'], review['evidence'])
        status, record, _ = self.request('/api/mining/approval', {'assessment_id': result['assessment_id'],
            'option_id': 'alternative', 'decision': 'approved', 'reviewer': 'Tester', 'reason': 'Synthetic demo only'})
        self.assertEqual(status, 201)
        self.assertEqual(record['execution_status'], 'not_executed')
        self.assertEqual(self.request('/api/mining/calculate', {'inputs': []})[0], 400)
        self.assertEqual(self.request('/api/mining/demo', extra={'Host': 'attacker.invalid'})[0], 403)

    def test_failed_source_refresh_is_explicit_gap(self):
        self.login()
        context = {'sources': [{'name': 'USGS', 'url': 'https://earthquake.usgs.gov/test', 'generated_at': None,
                               'fetched_at': '2026-12-10T00:00:00Z', 'status': 'error', 'error': 'Source unavailable'}],
                   'events': [], 'limitations': ['Earthquakes only']}
        with patch('corridor_lifeline.context.fetch_context', return_value=context):
            status, result, _ = self.request('/api/mining/sources', {})
        self.assertEqual(status, 200)
        self.assertEqual(result['status'], 'error')
        self.assertIsNone(result['evidence'][0]['observed_at'])
        _, demo, _ = self.request('/api/mining/demo')
        _, review, _ = self.request('/api/mining/investigate', {'assessment_id': demo['assessment_id']})
        self.assertEqual(review['evidence'][0]['health'], 'invalid')

    def test_background_job_api_and_monitor_read_does_not_fetch(self):
        import time
        self.assertEqual(self.request('/api/mining/jobs')[0], 401)
        self.login()
        _, demo, _ = self.request('/api/mining/demo')
        status, job, _ = self.request('/api/mining/jobs', {'assessment_id': demo['assessment_id'], 'use_ai': True, 'refresh_sources': False})
        self.assertEqual(status, 202)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, record, _ = self.request('/api/mining/jobs/' + job['id'])
            if record['status'] not in ('queued', 'running'):
                break
            time.sleep(.01)
        self.assertEqual(record['status'], 'completed')
        self.assertGreater(len(record['events']), 5)
        self.assertEqual(record['result']['ai']['status'], 'unconfigured')
        self.assertEqual(self.request('/api/mining/jobs/missing')[0], 404)
        _, listing, _ = self.request('/api/mining/jobs')
        self.assertTrue(any(row['id'] == job['id'] for row in listing['jobs']))
        with patch('corridor_lifeline.mining_monitor.fetch_weather') as fetch:
            _, monitor, _ = self.request('/api/mining/monitor')
            self.assertFalse(monitor['enabled'])
            fetch.assert_not_called()
        self.assertEqual(self.request('/api/mining/monitor', {'enabled': 'true'})[0], 400)

    @unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Typed API requires the documented project environment')
    def test_typed_intelligence_auth_and_key_replacement_verification(self):
        self.assertEqual(self.request('/api/v1/intelligence/briefing')[0], 401)
        self.assertEqual(self.request('/api/v1/ai/connection')[0], 401)
        self.login()
        agents = self.service.live_agents
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'unit-old-key', 'OPENAI_MODEL': 'unit-model'}):
            identity = agents._credential_identity()
            agents._record_verification(identity, {'id': 'run-local'},
                {'model_calls': [{'response_id': 'resp_local', 'model': 'unit-model'}]}, True)
            status, connection, _ = self.request('/api/mining/ai/connection')
            self.assertEqual(status, 200)
            self.assertTrue(connection['verified'])
            self.assertNotIn('unit-old-key', json.dumps(connection))
            with patch('corridor_lifeline.mining_credentials.save_credentials', return_value={'configured': True, 'model': 'unit-model'}):
                status, saved, _ = self.request('/api/mining/ai/connection', {'key': 'unit-new-key', 'model': 'unit-model'})
            self.assertEqual(status, 200)
            self.assertFalse(saved['verified'])
            status, connection, _ = self.request('/api/v1/ai/connection')
            self.assertEqual(status, 200)
            self.assertFalse(connection['verified'])
            self.assertNotIn('unit-new-key', json.dumps(connection))
            incident = self.service.domain.network()['incidents'][0]
            path = '/api/v1/incidents/' + incident['id'] + '/transitions'
            body = {'state': 'acknowledged', 'expected_version': 1, 'actor': 'Tester', 'reason': 'Demo only'}
            self.assertEqual(self.request(path, body, {'X-AtlasIQ-Token': ''})[0], 403)
            self.assertEqual(self.request(path, body)[0], 200)
            self.assertEqual(self.request(path, body)[0], 409)


if __name__ == '__main__':
    unittest.main()

import json
from pathlib import Path
import tempfile
import threading
import unittest
from corridor_lifeline.mining import demo_scenario
from corridor_lifeline.mining_server import Store
from corridor_lifeline.mining_jobs import JobManager


class FakeService:
    def __init__(self, path):
        self.store = Store(path)
        self.fetches = 0
        self.source_error = False

    def refresh_sources(self):
        self.fetches += 1
        if self.source_error:
            raise OSError('sensitive upstream diagnostic')
        return {'status': 'ok', 'evidence': []}


class MiningJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = FakeService(Path(self.tmp.name) / 'jobs.sqlite3')
        self.managers = []
        self.assessment = self.service.store.save(demo_scenario())

    def tearDown(self):
        for manager in self.managers:
            manager.shutdown()
        self.tmp.cleanup()

    def manager(self, **kwargs):
        manager = JobManager(self.service, **kwargs)
        self.managers.append(manager)
        return manager

    def finish(self, manager, job):
        manager.executor.submit(lambda: None).result(timeout=5)
        return manager.get(job['id'])

    def test_offline_success_persisted_ordered_events_and_brief(self):
        manager = self.manager()
        job = self.finish(manager, manager.submit(self.assessment['assessment_id']))
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(self.service.fetches, 0)
        self.assertEqual(job['result']['ai']['status'], 'not_requested')
        self.assertEqual(job['result']['brief']['execution_status'], 'not_executed')
        events = job['events']
        self.assertEqual(events[0]['stage'], 'queued')
        self.assertEqual(events[-1]['stage'], 'completed')
        self.assertEqual([e['id'] for e in events], list(range(1, len(events) + 1)))
        self.assertEqual([e['at'] for e in events], sorted(e['at'] for e in events))
        tools = [e['tool'] for e in events if e['stage'] == 'tool_completed']
        self.assertIn('calculate_continuity', tools)
        self.assertIn('write_brief', tools)
        json.dumps(job, allow_nan=False)
        self.assertEqual(manager.list()[0]['id'], job['id'])
        manager.shutdown()
        reopened = self.manager()
        self.assertEqual(reopened.get(job['id']), job)

    def test_missing_ai_credentials_honest_not_called(self):
        def forbidden(*args):
            raise AssertionError('No model request allowed')
        manager = self.manager(ai_fn=forbidden, configuration_fn=lambda: {'configured': False, 'model': None})
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], use_ai=True))
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['result']['ai']['status'], 'unconfigured')
        self.assertTrue(any(e['stage'] == 'blocked' and e['actor'] == 'ai_model' for e in job['events']))

    def test_real_callback_receives_current_evidence_and_emits_activity(self):
        seen = []
        def ai(assessment, evidence, on_event=None):
            seen.append(assessment)
            on_event({'stage': 'tool_started', 'actor': 'ai_model', 'tool': 'model_request',
                      'status': 'running', 'message': 'Requesting model interpretation.'})
            return {'status': 'completed', 'narrative': 'Test model response', 'tool_trace': []}
        manager = self.manager(ai_fn=ai, configuration_fn=lambda: {'configured': True, 'model': 'test'})
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], use_ai=True, refresh_sources=True))
        self.assertEqual(self.service.fetches, 1)
        self.assertEqual(job['result']['ai']['narrative'], 'Test model response')
        self.assertTrue(any(e['tool'] == 'model_request' for e in job['events']))
        self.assertTrue(seen[0]['gaps'])

    def test_source_error_remains_gap_but_brief_completes(self):
        self.service.source_error = True
        manager = self.manager()
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], refresh_sources=True))
        self.assertEqual(job['status'], 'completed')
        self.assertTrue(any('Source refresh failed' in gap for gap in job['result']['investigation']['gaps']))
        self.assertNotIn('sensitive upstream diagnostic', json.dumps(job))

    def test_invalid_assessment_and_tool_error(self):
        manager = self.manager()
        with self.assertRaises(ValueError):
            manager.submit('missing')
        original = self.service.store.load
        def broken(_key):
            raise ValueError('internal detail')
        # Hold the worker until submit has validated the assessment.
        gate = threading.Event()
        manager.executor.submit(lambda: gate.wait(5))
        job = manager.submit(self.assessment['assessment_id'])
        self.service.store.load = broken
        gate.set()
        result = self.finish(manager, job)
        self.service.store.load = original
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['events'][-1]['stage'], 'error')
        self.assertNotIn('internal detail', json.dumps(result))

    def test_queue_bound_and_duplicate_rejection(self):
        manager = self.manager()
        gate = threading.Event()
        manager.executor.submit(lambda: gate.wait(5))
        try:
            first = manager.submit(self.assessment['assessment_id'])
            with self.assertRaisesRegex(ValueError, 'active'):
                manager.submit(self.assessment['assessment_id'])
            for number in range(4):
                scenario = demo_scenario()
                scenario['id'] = f'queued-{number}'
                assessment = self.service.store.save(scenario)
                manager.submit(assessment['assessment_id'])
            scenario = demo_scenario()
            scenario['id'] = 'overflow'
            assessment = self.service.store.save(scenario)
            with self.assertRaisesRegex(ValueError, 'full'):
                manager.submit(assessment['assessment_id'])
        finally:
            gate.set()

    def test_restart_marks_unfinished_job_interrupted(self):
        manager = self.manager()
        gate = threading.Event()
        manager.executor.submit(lambda: gate.wait(5))
        job = manager.submit(self.assessment['assessment_id'])
        # Simulate persisted process-crash state without starting a second live worker.
        gate.set()
        job = self.finish(manager, job)
        manager.shutdown()
        with self.service.store.connect() as db:
            payload = json.loads(db.execute('SELECT payload FROM mining_jobs WHERE id=?', (job['id'],)).fetchone()[0])
            payload['status'] = 'running'
            db.execute('UPDATE mining_jobs SET payload=? WHERE id=?', (json.dumps(payload), job['id']))
        reopened = self.manager()
        result = reopened.get(job['id'])
        self.assertEqual(result['status'], 'interrupted')
        self.assertEqual(result['events'][-1]['stage'], 'interrupted')

    def test_model_exception_retains_deterministic_brief(self):
        def broken_ai(*args):
            raise OSError('private provider message')
        manager = self.manager(ai_fn=broken_ai, configuration_fn=lambda: {'configured': True, 'model': 'test'})
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], use_ai=True))
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['result']['ai']['status'], 'error')
        self.assertAlmostEqual(job['result']['investigation']['comparison']['baseline']['exposure_aud'], 240000)
        self.assertNotIn('private provider message', json.dumps(job))

    def test_weather_snapshot_reaches_ai_and_saved_brief_without_refresh(self):
        snapshot = {'status': 'partial', 'weather': {'status': 'partial', 'source_url': 'https://example.org/forecast',
            'fetched_at': '2026-12-10T00:00:00Z', 'model_run_at': None,
            'sites': [{'lat': 7.2, 'lon': -5.6, 'hours': [{'time': '2026-12-10T01:00:00Z', 'rain_mm': 3}]}]}}
        class FakeMonitor:
            reads = 0
            def status(self):
                self.reads += 1
                return snapshot
        self.service.monitor = FakeMonitor()
        seen = []
        def ai(assessment, evidence):
            seen.append(assessment['weather_context'])
            return {'status': 'completed', 'narrative': 'Fixture response', 'tool_trace': []}
        manager = self.manager(ai_fn=ai, configuration_fn=lambda: {'configured': True})
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], use_ai=True))
        self.assertEqual(seen, [snapshot])
        self.assertEqual(job['result']['brief']['weather_context'], snapshot)
        self.assertTrue(any('Model initialization' in gap for gap in job['result']['investigation']['gaps']))
        self.assertEqual(self.service.fetches, 0)
        self.assertEqual(self.service.monitor.reads, 1)

    def test_shutdown_cancels_queued_jobs_without_tools(self):
        manager = self.manager()
        gate = threading.Event()
        manager.executor.submit(lambda: gate.wait(5))
        job = manager.submit(self.assessment['assessment_id'], use_ai=True, refresh_sources=True)
        manager.shutdown(wait=False)
        gate.set()
        result = manager.get(job['id'])
        self.assertEqual(result['status'], 'interrupted')
        self.assertFalse(any(event['stage'] == 'tool_started' for event in result['events']))
        self.assertEqual(self.service.fetches, 0)

    def test_cached_source_snapshot_used_without_refresh_and_keeps_provenance(self):
        self.service.lock = threading.Lock()
        original = {'id': 'usgs-cached', 'title': 'Previously fetched USGS context',
                    'url': 'https://earthquake.usgs.gov/earthquakes/eventpage/example',
                    'observed_at': '2026-12-01T00:00:00Z', 'retrieved_at': '2026-12-02T00:00:00Z',
                    'max_age_hours': 1, 'summary': 'Context only; mine impact unverified.'}
        self.service.source_state = {'status': 'ok', 'evidence': [original]}
        seen = []
        def ai(assessment, evidence):
            seen.extend(evidence)
            return {'status': 'completed', 'narrative': 'Fixture interpretation', 'tool_trace': []}
        manager = self.manager(ai_fn=ai, configuration_fn=lambda: {'configured': True})
        job = self.finish(manager, manager.submit(self.assessment['assessment_id'], use_ai=True, refresh_sources=False))
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(self.service.fetches, 0)
        for key in ('id', 'url', 'observed_at', 'retrieved_at'):
            self.assertEqual(seen[0][key], original[key])
        self.assertEqual(seen[0]['health'], 'stale')
        self.assertNotIn('health', original)
        self.assertEqual(job['result']['evidence'], seen)
        self.assertTrue(any(e['tool'] == 'read_source_snapshot' and e['status'] == 'completed' for e in job['events']))

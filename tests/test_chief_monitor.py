"""Offline observer tests: durable original history, never fresh provider work."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_server import Store
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_monitor import ChiefMonitor


class RecordedManager:
    def __init__(self, store):
        self.store = store
        self.reads = []
    def get_run(self, identity):
        self.reads.append(identity)
        with self.store.connect() as db:
            row = db.execute('SELECT payload FROM live_agent_runs WHERE id=?', (identity,)).fetchone()
        if not row:
            raise ValueError('Run not found')
        return json.loads(row[0])
    def snapshot(self, *_):
        raise AssertionError('Observer must never refresh/rebuild captured evidence')
    def request_investigation(self, *_):
        raise AssertionError('Observer must never request a model')
    def start(self):
        raise AssertionError('Observer must not start a model manager')


class ChiefMonitorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'ledger.sqlite3')
        with self.store.connect() as db:
            db.execute('CREATE TABLE live_agent_runs(id TEXT PRIMARY KEY,fingerprint TEXT,status TEXT,started_at TEXT,payload TEXT)')
        self.engine = ChiefOfStaff(self.store.path, executor=lambda *_: self.fail('Observer queues work but must not execute it'))
        self.service = SimpleNamespace(store=self.store, _chief=self.engine, _live_agents=RecordedManager(self.store))
        self.monitors = []

    def tearDown(self):
        for monitor in self.monitors:
            monitor.close()
        self.engine.close()
        self.directory.cleanup()

    def monitor(self, **kwargs):
        monitor = ChiefMonitor(self.service, **kwargs)
        self.monitors.append(monitor)
        return monitor

    def add(self, identity, index=1, status='completed', snapshot=None):
        snapshot = copy.deepcopy(snapshot) if snapshot is not None else {
            'as_of': '2026-12-11T12:00:00+00:00',
            'feed_context': {'records': [{'id': 'road:original', 'layer': 'roads', 'observed_at': None,
                                          'retrieved_at': '2026-12-11T11:59:00+00:00'}]},
            'source_context': {'evidence': [{'id': 'quake:original'}]}}
        run = {'id': identity, 'status': status, 'started_at': f'2026-12-11T12:{index:02d}:00+00:00',
               'snapshot': snapshot, 'result': {'model_calls': [{'response_id': 'historical-receipt'}]}}
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO live_agent_runs VALUES (?,?,?,?,?)',
                       (identity, identity, status, run['started_at'], json.dumps(run)))
        return run

    def seen(self):
        with self.store.connect() as db:
            return db.execute('SELECT run_id,disposition,case_id FROM chief_monitor_seen ORDER BY run_id').fetchall()

    def test_first_start_reviews_only_latest_and_explicitly_marks_older_history(self):
        self.add('older', 1)
        original = self.add('latest', 2)
        monitor = self.monitor()
        state = monitor.check_once()
        self.assertEqual(state['reviewed_count'], 1)
        self.assertEqual(state['baseline_older_marked_seen'], 1)
        cases = self.engine.list()['items']
        self.assertEqual(len(cases), 1)
        case = self.engine.get(cases[0]['id'])
        self.assertEqual(case['context']['linked_model_run_id'], 'latest')
        self.assertEqual(case['context']['snapshot'], original['snapshot'])
        self.assertEqual(case['context']['captured_at'], original['snapshot']['as_of'])
        self.assertEqual(case['context']['evidence_ids'], ['quake:original', 'road:original'])
        self.assertFalse(case['allow_paid'])
        self.assertTrue(case['context']['historical_review'])
        self.assertEqual(case['context']['review_origin'], 'historical_startup_review')
        self.assertIn('not a fresh model execution', case['brief'])
        self.assertEqual(self.service._live_agents.reads, ['latest'])
        self.assertEqual(self.seen()[1][1], 'baseline_older')

    def test_new_terminal_run_creates_posthoc_case_and_restart_does_not_duplicate(self):
        monitor = self.monitor()
        monitor.check_once()
        self.add('new-one', 1)
        monitor.check_once()
        self.assertEqual(len(self.engine.list()['items']), 1)
        restarted = self.monitor()
        restarted.check_once()
        self.assertEqual(len(self.engine.list()['items']), 1)
        case = self.engine.get(self.engine.list()['items'][0]['id'])
        self.assertEqual(case['context']['review_origin'], 'automatic_post_run_review')
        self.assertEqual(restarted.status()['reviewed_count'], 1)
        self.assertEqual(restarted.status()['backlog_count'], 0)

    def test_running_at_baseline_is_reviewed_when_it_later_finishes(self):
        self.add('earlier-running', 1, 'running')
        self.add('latest-terminal', 2)
        monitor = self.monitor()
        monitor.check_once()
        self.add('earlier-running', 1, 'completed')
        monitor.check_once()
        linked = {self.engine.get(c['id'])['context']['linked_model_run_id'] for c in self.engine.list()['items']}
        self.assertEqual(linked, {'earlier-running', 'latest-terminal'})

    def test_capacity_retains_unseen_backlog_until_room_is_available(self):
        monitor = self.monitor()
        monitor.check_once()
        for i in range(8):
            self.engine.create(f'Existing active case {i}', roles=['sentinel'])
        self.add('pending-run')
        status = monitor.check_once()
        self.assertEqual(status['status'], 'waiting_for_capacity')
        self.assertEqual(status['backlog_count'], 1)
        self.assertEqual(self.seen(), [])
        self.engine.control(self.engine.list()['items'][0]['id'], 'pause')
        monitor.check_once()
        self.assertEqual(monitor.status()['backlog_count'], 0)
        self.assertEqual(monitor.status()['reviewed_count'], 1)

    def test_one_check_is_bounded_and_more_than_status_window_is_not_lost(self):
        monitor = self.monitor()
        monitor.check_once()
        for i in range(30):
            self.add('run-' + str(i), i)
        monitor.check_once()
        self.assertEqual(monitor.status()['reviewed_count'], 4)
        self.assertEqual(monitor.status()['backlog_count'], 26)
        for _ in range(10):
            for case in self.engine.list(100)['items']:
                if case['state'] == 'queued':
                    self.engine.control(case['id'], 'cancel')
            monitor.check_once()
        self.assertEqual(monitor.status()['reviewed_count'], 30)
        self.assertEqual(monitor.status()['backlog_count'], 0)

    def test_crash_after_case_commit_recovers_mapping_even_at_full_capacity(self):
        monitor = self.monitor()
        monitor.check_once()
        self.add('crash-gap')
        original_created = monitor._created
        with patch.object(monitor, '_created', side_effect=sqlite3.OperationalError('Injected observer commit failure')):
            monitor.check_once()
        self.assertEqual(len(self.engine.list()['items']), 1)
        self.assertEqual(self.seen(), [])
        for i in range(7):
            self.engine.create(f'Other active case {i}', roles=['sentinel'])
        restarted = self.monitor()
        restarted.check_once()
        self.assertEqual(len(self.engine.list()['items']), 8)
        self.assertEqual(restarted.status()['reviewed_count'], 1)
        self.assertEqual(restarted.status()['backlog_count'], 0)

    def test_error_and_interrupted_runs_are_reviewed_without_assuming_success(self):
        monitor = self.monitor()
        monitor.check_once()
        for i, state in enumerate(('error', 'indeterminate', 'interrupted', 'cancelled')):
            self.add('failed-' + state, i, state)
        monitor.check_once()
        self.assertEqual(monitor.status()['reviewed_count'], 4)
        for summary in self.engine.list()['items']:
            self.assertIn('recorded live-feed', summary['brief'])
            self.assertFalse(summary['allow_paid'])

    def test_uninitialized_services_are_never_lazily_constructed(self):
        class LazyService:
            def __init__(self, store):
                self.store, self._live_agents, self._chief = store, None, None
            @property
            def live_agents(self):
                raise AssertionError('Must not initialize live service')
            @property
            def chief(self):
                raise AssertionError('Must not initialize Chief service')
        monitor = ChiefMonitor(LazyService(self.store))
        self.monitors.append(monitor)
        self.assertEqual(monitor.check_once()['status'], 'waiting_for_live_service')
        monitor.service._live_agents = self.service._live_agents
        self.assertEqual(monitor.check_once()['status'], 'waiting_for_chief_service')

    def test_competing_observers_do_not_duplicate_case_or_acknowledgement(self):
        self.add('same-run')
        first, second = self.monitor(), self.monitor()
        threads = [threading.Thread(target=m.check_once) for m in (first, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
        self.assertEqual(len(self.engine.list()['items']), 1)
        self.assertEqual(len(self.seen()), 1)

    def test_reserved_identity_collision_never_acknowledges_an_unrelated_case(self):
        monitor = self.monitor()
        monitor.check_once()
        self.engine.create('Unrelated manual investigation', roles=['sentinel'], idempotency_key='live-review:collision')
        self.add('collision')
        state = monitor.check_once()
        self.assertEqual(state['status'], 'error')
        self.assertEqual(state['backlog_count'], 1)
        self.assertEqual(state['reviewed_count'], 0)
        self.assertEqual(self.seen(), [])

    def test_invalid_interval_and_closed_restart(self):
        for value in (True, 0, -1, 301):
            with self.assertRaises(ValueError):
                self.monitor(interval_seconds=value)
        monitor = self.monitor()
        monitor.close()
        with self.assertRaises(ValueError):
            monitor.start()
        self.assertFalse(monitor.status()['worker_alive'])
        self.add('after-close')
        monitor.check_once()
        self.assertFalse(monitor.status()['initialized'])
        self.assertEqual(self.seen(), [])

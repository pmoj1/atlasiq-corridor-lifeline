"""Forecast validity is distinct from retrieval age and model initialization."""
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_monitor import Monitor


class ForecastFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.monitor = Monitor(Path(self.directory.name) / 'weather.json')
        self.addCleanup(self.monitor.stop)
        self.now = datetime(2026, 12, 10, 0, 1, tzinfo=timezone.utc)
        self.monitor.weather = {
            'status': 'ok', 'fetched_at': (self.now - timedelta(minutes=1)).isoformat(),
            'model_run_at': None,
            'sites': [{'name': 'Synthetic timestamp fixture', 'hours': [
                {'time': (self.now - timedelta(hours=2) + timedelta(hours=i)).isoformat(),
                 'rain_mm': 0} for i in range(48)]}],
        }

    def status(self):
        with patch('corridor_lifeline.mining_monitor.utcnow', return_value=self.now):
            return self.monitor.status()

    def test_old_first_hour_does_not_expire_current_forecast(self):
        result = self.status()
        self.assertEqual(result['status'], 'ok')
        self.assertIsNone(result['weather']['model_run_at'])
        self.assertIn('not observation', result['freshness_basis'])

    def test_old_retrieval_stays_stale_despite_future_coverage(self):
        self.monitor.weather['fetched_at'] = (self.now - timedelta(hours=2)).isoformat()
        self.assertEqual(self.status()['status'], 'stale')

    def test_failed_latest_check_retains_original_source_times(self):
        self.monitor.error = 'Latest weather check failed'
        original = copy.deepcopy(self.monitor.weather)
        result = self.status()
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['weather']['fetched_at'], original['fetched_at'])
        self.assertEqual(self.monitor.weather, original)

    def test_future_retrieval_is_not_current(self):
        self.monitor.weather['fetched_at'] = (self.now + timedelta(minutes=6)).isoformat()
        self.assertEqual(self.status()['status'], 'stale')

    def test_no_current_frames_is_a_gap_even_if_endpoints_span_now(self):
        self.monitor.weather['sites'][0]['hours'] = [
            {'time': (self.now - timedelta(hours=2)).isoformat()},
            {'time': (self.now + timedelta(hours=2)).isoformat()}]
        self.assertEqual(self.status()['status'], 'stale')

    def test_expired_or_future_only_window_stays_stale(self):
        for delta in (-2, 2):
            with self.subTest(delta=delta):
                self.monitor.weather['sites'][0]['hours'] = [
                    {'time': (self.now + timedelta(hours=delta)).isoformat()}]
                self.assertEqual(self.status()['status'], 'stale')

    def test_each_point_requires_current_coverage(self):
        self.monitor.weather['sites'].append({'name': 'Missing point', 'hours': []})
        self.assertEqual(self.status()['status'], 'stale')

    def test_partial_measurements_remain_partial_and_snapshot_is_immutable(self):
        self.monitor.weather['status'] = 'partial'
        self.monitor.weather['sites'][0]['hours'][2]['rain_mm'] = None
        original = copy.deepcopy(self.monitor.weather)
        result = self.status()
        self.assertEqual(result['status'], 'partial')
        self.assertIsNone(result['weather']['sites'][0]['hours'][2]['rain_mm'])
        self.assertEqual(self.monitor.weather, original)

    def test_malformed_time_does_not_become_current(self):
        self.monitor.weather['sites'][0]['hours'][0]['time'] = 'missing'
        self.assertEqual(self.status()['status'], 'stale')

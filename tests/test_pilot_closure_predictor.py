"""Synthetic deterministic tests for the A502 closure predictor backend."""
import os
import shutil
import sqlite3
import stat
import tempfile
import unittest
from datetime import datetime, timezone

from corridor_lifeline import pilot_closure_predictor as predictor


FIXED_NOW = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)


def _reading():
    return {
        'site_id': 'site-a',
        'measured_at': '2026-12-19T06:00:00+08:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class ClosureDurationEstimatorTests(unittest.TestCase):
    def test_p50_p80_type7_quantiles_uncertainty_and_sparse_flags(self):
        result = predictor.estimate_closure_duration([2, 4, 6, 8, 10])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['sample_count'], 5)
        self.assertEqual(result['p25_hours'], 4.0)
        self.assertEqual(result['p50_hours'], 6.0)
        self.assertEqual(result['p75_hours'], 8.0)
        self.assertEqual(result['p80_hours'], 8.4)
        self.assertEqual(result['mean_hours'], 6.0)
        self.assertEqual(result['min_hours'], 2.0)
        self.assertEqual(result['max_hours'], 10.0)
        self.assertEqual(result['iqr_hours'], 4.0)
        self.assertEqual(result['p50_p80_gap_hours'], 2.4)
        self.assertEqual(result['estimator'],
                         'empirical_linear_interpolation_type7')
        self.assertTrue(result['sparse_data'])
        self.assertIn('sparse_sample', result['honesty_flags'])
        self.assertNotIn('very_sparse_sample', result['honesty_flags'])
        self.assertIn('p50_p80_collapsed', predictor.estimate_closure_duration(
            [5, 5, 5])['honesty_flags'])
        self.assertEqual(result['uncertainty']['sample_min_hours'], 2.0)
        self.assertEqual(result['uncertainty']['sample_max_hours'], 10.0)
        self.assertEqual(result['uncertainty']['sample_iqr_hours'], 4.0)
        self.assertEqual(result['uncertainty']['p50_to_p80_gap_hours'], 2.4)
        self.assertFalse(result['uncertainty']['confidence_interval_claimed'])
        self.assertFalse(result['calibrated_probability'])
        self.assertFalse(result['accuracy_claimed'])
        self.assertEqual(result['external_calls'], 0)
        self.assertTrue(result['modelled_only'])
        self.assertTrue(result['synthetic_only'])
        self.assertIn('not a calibrated closure probability',
                      result['notice'])

    def test_event_record_variants_empty_single_and_twenty_sample_non_sparse(self):
        interval_result = predictor.estimate_closure_duration([
            {
                'started_at': '2026-01-01T00:00:00+08:00',
                'ended_at': '2026-01-01T04:00:00+08:00',
            },
            {
                'started_at': '2026-01-02T00:00:00Z',
                'ended_at': '2026-01-02T08:00:00Z',
                'duration_hours': 8,
            },
        ])
        self.assertEqual(interval_result['sample_count'], 2)
        self.assertEqual(interval_result['p50_hours'], 6.0)
        self.assertEqual(interval_result['p80_hours'], 7.2)

        empty = predictor.estimate_closure_duration([])
        self.assertEqual(empty['status'], 'insufficient_data')
        self.assertEqual(empty['reason'], 'no_historical_event_records')
        self.assertIsNone(empty['p50_hours'])
        self.assertIsNone(empty['p80_hours'])
        self.assertTrue(empty['sparse_data'])
        self.assertIn('insufficient_data', empty['honesty_flags'])
        self.assertFalse(empty['calibrated_probability'])
        self.assertFalse(empty['accuracy_claimed'])

        single = predictor.estimate_closure_duration([12])
        self.assertEqual(single['p50_hours'], 12.0)
        self.assertEqual(single['p80_hours'], 12.0)
        for flag in ('sparse_sample', 'very_sparse_sample',
                     'single_event_only', 'p50_p80_collapsed',
                     'zero_sample_spread'):
            self.assertIn(flag, single['honesty_flags'])
        self.assertEqual(single['iqr_hours'], 0.0)

        twenty = predictor.estimate_closure_duration(list(range(1, 21)))
        self.assertEqual(twenty['sample_count'], 20)
        self.assertFalse(twenty['sparse_data'])
        self.assertNotIn('sparse_sample', twenty['honesty_flags'])
        self.assertEqual(twenty['p50_hours'], 10.5)
        self.assertEqual(twenty['p80_hours'], 16.2)

    def test_invalid_event_records_raise_fixed_validation_errors(self):
        bad_values = [0, -1, float('nan'), float('inf'),
                      predictor.MAX_DURATION_HOURS + 1]
        for value in bad_values:
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError) as ctx:
                predictor.estimate_closure_duration([value])
            self.assertIn('duration_hours must be a positive finite number',
                          str(ctx.exception))
        with self.assertRaises(
                predictor.ClosurePredictorValidationError):
            predictor.estimate_closure_duration([True])
        for records in ('not-a-list', {'duration_hours': 3}, 3):
            with self.assertRaisesRegex(
                    predictor.ClosurePredictorValidationError,
                    'Historical event records must be a list'):
                predictor.estimate_closure_duration(records)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'started_at and ended_at must be supplied together'):
            predictor.estimate_closure_duration([
                {'duration_hours': 3, 'started_at': '2026-01-01T00:00:00Z'}])
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'must be a timezone-aware timestamp'):
            predictor.estimate_closure_duration([
                {'started_at': '2026-01-01T00:00:00',
                 'ended_at': '2026-01-01T03:00:00'}])
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'ended_at must be after started_at'):
            predictor.estimate_closure_duration([
                {'started_at': '2026-01-01T04:00:00Z',
                 'ended_at': '2026-01-01T03:00:00Z'}])
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'duration_hours must match ended_at minus started_at'):
            predictor.estimate_closure_duration([{
                'duration_hours': 5,
                'started_at': '2026-01-01T00:00:00Z',
                'ended_at': '2026-01-01T03:00:00Z',
            }])
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'Historical event record needs duration_hours'):
            predictor.estimate_closure_duration([{'corridor_label': 'x'}])


class BreachProbabilityTests(unittest.TestCase):
    def test_empirical_frequency_strict_breach_and_empty_sample(self):
        durations = [2, 4, 6, 8, 10]
        result = predictor.empirical_breach_probability(durations, 5)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['probability'], 0.6)
        self.assertEqual(result['breach_count'], 3)
        self.assertEqual(result['not_breach_count'], 2)
        self.assertEqual(result['sample_count'], 5)
        self.assertEqual(result['empirical_quantum'], 0.2)
        self.assertIn('historical_duration_hours_strictly_greater_than_runway_hours',
                      result['breach_definition'])
        self.assertIn('empirical_frequency_only', result['honesty_flags'])
        self.assertIn('sparse_sample', result['honesty_flags'])
        self.assertFalse(result['calibrated_probability'])
        self.assertFalse(result['accuracy_claimed'])
        self.assertFalse(result['distribution_assumption_claimed'])
        self.assertEqual(predictor.empirical_breach_probability(
            [5, 10], 5)['probability'], 0.5)
        self.assertEqual(predictor.empirical_breach_probability(
            [2, 4], 10)['probability'], 0.0)
        self.assertIn('zero_or_full_empirical_frequency',
                      predictor.empirical_breach_probability(
                          [2, 4], 10)['honesty_flags'])
        empty = predictor.empirical_breach_probability([], 5)
        self.assertEqual(empty['status'], 'insufficient_data')
        self.assertIsNone(empty['probability'])
        self.assertTrue(empty['sparse_data'])
        for value in (-1, float('nan'), True, '5'):
            with self.assertRaisesRegex(
                    predictor.ClosurePredictorValidationError,
                    'runway_hours must be a finite number zero or more'):
                predictor.empirical_breach_probability([2, 4], value)

    def test_breach_vs_reserve_empty_and_reserve_buffer(self):
        durations = [2, 4, 6, 8, 10]
        result = predictor.breach_probability_vs_runway(
            durations, hours_to_reserve=10, hours_to_empty=20,
            reserve_hours=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['hours_to_reserve'], 10.0)
        self.assertEqual(result['hours_to_empty'], 20.0)
        self.assertEqual(result['reserve_hours'], 2.0)
        self.assertEqual(result['usable_hours_to_reserve'], 8.0)
        self.assertEqual(result['usable_hours_to_empty'], 18.0)
        self.assertEqual(result['breach_probability_vs_reserve'], 0.2)
        self.assertEqual(result['breach_probability_vs_empty'], 0.0)
        self.assertEqual(
            result['details']['vs_reserve']['probability'], 0.2)
        self.assertEqual(result['details']['vs_empty']['probability'], 0.0)
        self.assertEqual(result['sample_count'], 5)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'hours_to_empty must be greater than or equal to hours_to_reserve'):
            predictor.breach_probability_vs_runway(
                durations, hours_to_reserve=10, hours_to_empty=9)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'reserve_hours must be a finite number zero or more'):
            predictor.breach_probability_vs_runway(
                durations, hours_to_reserve=10, reserve_hours=-1)

    def test_reading_composition_uses_existing_fuel_runway_arithmetic(self):
        durations = [10, 30, 40, 50]
        result = predictor.breach_probability_for_reading(
            durations, _reading())
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['runway_source'],
                         'fuel_ingestion.runway(reading)')
        self.assertEqual(result['hours_to_reserve'], 32.14)
        self.assertEqual(result['hours_to_empty'], 44.05)
        self.assertEqual(result['breach_probability_vs_reserve'], 0.5)
        self.assertEqual(result['breach_probability_vs_empty'], 0.25)
        self.assertEqual(result['reading_measured_at'],
                         '2026-12-19T06:00:00+08:00')
        buffered = predictor.breach_probability_for_reading(
            durations, _reading(), reserve_hours=12)
        self.assertEqual(buffered['usable_hours_to_reserve'], 20.14)
        self.assertEqual(buffered['breach_probability_vs_reserve'], 0.75)
        unknown_reading = dict(_reading())
        unknown_reading['burn_lph'] = 0
        unknown = predictor.breach_probability_for_reading(
            durations, unknown_reading)
        self.assertEqual(unknown['status'], 'runway_unknown')
        self.assertIsNone(unknown['breach_probability_vs_reserve'])
        self.assertIsNone(unknown['breach_probability_vs_empty'])
        self.assertIn('runway_unknown', unknown['honesty_flags'])
        self.assertFalse(unknown['calibrated_probability'])
        self.assertFalse(unknown['accuracy_claimed'])
        empty_records = predictor.breach_probability_for_reading([], _reading())
        self.assertEqual(empty_records['status'], 'insufficient_data')
        self.assertIsNone(empty_records['breach_probability_vs_reserve'])


class BacktestHarnessTests(unittest.TestCase):
    def test_probability_and_duration_metrics_are_descriptive_only(self):
        cases = [
            {'predicted_probability': 0.1, 'actual_breach': 0,
             'predicted_p50_hours': 10, 'predicted_p80_hours': 15,
             'actual_duration_hours': 12},
            {'predicted_probability': 0.4, 'actual_breach': False,
             'predicted_p50_hours': 20, 'predicted_p80_hours': 30,
             'actual_duration_hours': 25},
            {'predicted_probability': 0.6, 'actual_breach': True,
             'predicted_p50_hours': 30, 'predicted_p80_hours': 40,
             'actual_duration_hours': 35},
            {'predicted_probability': 0.9, 'actual_breach': 1},
        ]
        result = predictor.run_backtest(cases)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['case_count'], 4)
        self.assertEqual(result['mean_predicted_probability'], 0.5)
        self.assertEqual(result['observed_breach_rate'], 0.5)
        self.assertEqual(result['mean_signed_calibration_gap'], 0.0)
        self.assertEqual(result['brier_score'], 0.085)
        self.assertEqual(result['brier_reference_base_rate'], 0.25)
        self.assertEqual(result['brier_skill_vs_base_rate'], 0.66)
        self.assertEqual(result['expected_calibration_error'], 0.25)
        self.assertEqual(result['max_calibration_gap'], 0.4)
        self.assertEqual(len(result['calibration_bins']), 4)
        self.assertTrue(result['sparse_data'])
        self.assertIn('sparse_sample', result['honesty_flags'])
        self.assertIn('very_sparse_sample', result['honesty_flags'])
        self.assertFalse(result['calibration_claimed'])
        self.assertFalse(result['calibrated_probability'])
        self.assertFalse(result['accuracy_claimed'])
        self.assertEqual(result['external_calls'], 0)
        self.assertIn('not an accuracy claim', result['notice'])
        duration = result['duration_backtest']
        self.assertEqual(duration['duration_case_count'], 3)
        self.assertEqual(duration['median_absolute_error_p50_hours'], 5.0)
        self.assertEqual(duration['mean_absolute_error_p50_hours'], 4.0)
        self.assertEqual(duration['p80_empirical_coverage'], 1.0)
        self.assertEqual(duration['p80_covered_count'], 3)
        self.assertEqual(duration['p80_miss_count'], 0)
        self.assertIn('sparse_duration_backtest', result['honesty_flags'])

    def test_empty_cases_zero_reference_and_validation(self):
        empty = predictor.run_backtest([])
        self.assertEqual(empty['status'], 'insufficient_data')
        self.assertEqual(empty['case_count'], 0)
        self.assertIsNone(empty['brier_score'])
        self.assertEqual(empty['calibration_bins'], [])
        self.assertIn('insufficient_data', empty['honesty_flags'])
        self.assertIn('no_backtest_cases', empty['honesty_flags'])

        all_breach = predictor.run_backtest([
            {'predicted_probability': 0.7, 'actual_breach': True},
            {'predicted_probability': 0.8, 'actual_breach': 1},
        ])
        self.assertEqual(all_breach['observed_breach_rate'], 1.0)
        self.assertEqual(all_breach['brier_reference_base_rate'], 0.0)
        self.assertIsNone(all_breach['brier_skill_vs_base_rate'])
        self.assertIn('zero_brier_reference', all_breach['honesty_flags'])
        self.assertIn('no_duration_backtest_cases',
                      all_breach['honesty_flags'])

        invalid_cases = [
            [{'predicted_probability': -0.1, 'actual_breach': 0}],
            [{'predicted_probability': 1.1, 'actual_breach': 0}],
            [{'predicted_probability': True, 'actual_breach': 0}],
            [{'predicted_probability': 0.5, 'actual_breach': 2}],
            [{'predicted_probability': 0.5, 'actual_breach': '0'}],
            [{'predicted_probability': 0.5, 'actual_breach': 0,
              'predicted_p50_hours': 10}],
            [{'predicted_probability': 0.5, 'actual_breach': 0,
              'predicted_p50_hours': 10, 'predicted_p80_hours': 9,
              'actual_duration_hours': 10}],
            [{'predicted_probability': 0.5, 'actual_breach': 0,
              'predicted_p50_hours': 10, 'predicted_p80_hours': 12,
              'actual_duration_hours': 0}],
            [{'predicted_probability': 0.5, 'actual_breach': 0,
              'unexpected': 'x'}],
            [{'case_id': 'password: secret', 'predicted_probability': 0.5,
              'actual_breach': 0}],
        ]
        for cases in invalid_cases:
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError):
                predictor.run_backtest(cases)
        for bad_bins in (0, 21, True, '10'):
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError):
                predictor.run_backtest(
                    [{'predicted_probability': 0.5,
                      'actual_breach': 0}], bin_count=bad_bins)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'Backtest cases must be a list'):
            predictor.run_backtest({'predicted_probability': 0.5,
                                    'actual_breach': 0})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='a502-predictor-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db_path = os.path.join(self.tmp, 'predictor.sqlite3')

    def test_events_tenant_isolation_audit_and_immutability_triggers(self):
        store = predictor.PilotClosurePredictorStore(
            self.db_path, now=lambda: FIXED_NOW)
        self.addCleanup(store.close)
        event_one = store.create_historical_event(
            'tenant-a', corridor_label='Corridor Alpha', duration_hours=4,
            actor='operator-1', event_id='cle_' + 'a' * 24)
        self.assertEqual(event_one['tenant_id'], 'tenant-a')
        self.assertEqual(event_one['duration_hours'], 4.0)
        self.assertTrue(event_one['caller_supplied_only'])
        self.assertFalse(event_one['real_event_verified'])
        self.assertEqual(event_one['external_calls'], 0)
        store.create_historical_event(
            'tenant-a', corridor_label='  corridor   alpha  ',
            duration_hours=8, source_label='synthetic-sample',
            actor='operator-2')
        interval_event = store.create_historical_event(
            'tenant-a', corridor_label='Corridor Alpha',
            started_at='2026-12-20T00:00:00+08:00',
            ended_at='2026-12-20T12:00:00+08:00')
        self.assertEqual(interval_event['duration_hours'], 12.0)
        self.assertEqual(interval_event['started_at'],
                         '2026-12-19T16:00:00.000000+00:00')

        store.create_historical_event(
            'tenant-b', corridor_label='Corridor Alpha', duration_hours=20)
        self.assertIsNone(store.get_historical_event(
            'tenant-b', event_one['event_id']))
        self.assertEqual(store.list_historical_events('tenant-a')['count'], 3)
        self.assertEqual(store.list_historical_events('tenant-b')['count'], 1)
        self.assertEqual(store.list_historical_events(
            'tenant-a', corridor_label='CORRIDOR ALPHA')['count'], 3)
        self.assertEqual(store.list_historical_events(
            'tenant-a', corridor_label='other')['count'], 0)

        estimate_a = store.estimate_duration_for_tenant(
            'tenant-a', corridor_label='Corridor Alpha')
        self.assertEqual(estimate_a['sample_count'], 3)
        self.assertEqual(estimate_a['p50_hours'], 8.0)
        self.assertEqual(estimate_a['p80_hours'], 10.4)
        self.assertEqual(estimate_a['tenant_id'], 'tenant-a')
        self.assertTrue(estimate_a['sparse_data'])
        self.assertIn('sparse_sample', estimate_a['honesty_flags'])
        estimate_b = store.estimate_duration_for_tenant(
            'tenant-b', corridor_label='Corridor Alpha')
        self.assertEqual(estimate_b['sample_count'], 1)
        self.assertEqual(estimate_b['p50_hours'], 20.0)
        self.assertIn('single_event_only',
                      estimate_b['honesty_flags'])
        empty_scope = store.estimate_duration_for_tenant(
            'tenant-b', corridor_label='missing')
        self.assertEqual(empty_scope['status'], 'insufficient_data')

        audit_a = store.list_events('tenant-a')
        self.assertEqual(audit_a['count'], 3)
        self.assertTrue(all(item['action'] == 'event_recorded'
                            for item in audit_a['items']))
        self.assertTrue(all(item['tenant_id'] == 'tenant-a'
                            for item in audit_a['items']))
        self.assertEqual(audit_a['items'][0]['detail']['event_id'],
                         event_one['event_id'])
        self.assertNotIn('token', str(audit_a['items'][0]['detail']).lower())
        self.assertEqual(store.list_events('tenant-b')['count'], 1)
        self.assertEqual(store.list_events(
            'tenant-a', action='prediction_recorded')['count'], 0)

        with self.assertRaises(
                predictor.ClosurePredictorConflictError) as ctx:
            store.create_historical_event(
                'tenant-a', corridor_label='Corridor Alpha',
                duration_hours=5, event_id=event_one['event_id'])
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn('already exists', str(ctx.exception))
        store.create_historical_event(
            'tenant-b', corridor_label='Corridor Alpha', duration_hours=5,
            event_id=event_one['event_id'])

        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                'UPDATE pilot_closure_events SET duration_hours=99'
                " WHERE tenant_id='tenant-a'")
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute('DELETE FROM pilot_closure_events')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                'UPDATE pilot_closure_predictor_events SET actor=:a',
                {'a': 'x'})
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute('DELETE FROM pilot_closure_predictor_events')
        store._db.rollback()

        for kwargs in (
            {'corridor_label': 'password: supersecret', 'duration_hours': 3},
            {'corridor_label': 'ok', 'duration_hours': 3,
             'extra_field': 'x'},
            {'corridor_label': 'ok', 'duration_hours': 0},
            {'corridor_label': 'ok', 'started_at': '2026-01-01T00:00:00',
             'ended_at': '2026-01-01T03:00:00'},
            {'corridor_label': 'ok', 'duration_hours': 3,
             'started_at': '2026-12-24T00:00:00Z',
             'ended_at': '2026-12-24T03:00:00Z'},
        ):
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError) as ctx:
                store.create_historical_event('tenant-a', **kwargs)
            self.assertNotIn('supersecret', str(ctx.exception))

        redacted = store.create_historical_event(
            'tenant-a', corridor_label='Corridor Alpha', duration_hours=1,
            actor='password: hidden-value')
        self.assertEqual(redacted['recorded_by'], '[REDACTED]')
        listed_redacted = store.get_historical_event(
            'tenant-a', redacted['event_id'])
        self.assertEqual(listed_redacted['recorded_by'], '[REDACTED]')

        with self.assertRaises(
                predictor.ClosurePredictorValidationError):
            predictor.PilotClosurePredictorStore(
                os.path.join(self.tmp, 'nope'), max_events_per_tenant=0)

    def test_prediction_outcomes_calibration_persistence_and_caps(self):
        store = predictor.PilotClosurePredictorStore(
            self.db_path, now=lambda: FIXED_NOW)
        self.addCleanup(store.close)
        for hours in (4, 8, 12, 16, 20):
            store.create_historical_event(
                'tenant-a', corridor_label='alpha', duration_hours=hours)
        estimate = store.estimate_duration_for_tenant(
            'tenant-a', corridor_label='alpha')
        self.assertEqual(estimate['p50_hours'], 12.0)
        self.assertEqual(estimate['p80_hours'], 16.8)
        breach = store.estimate_breach_probability_for_tenant(
            'tenant-a', corridor_label='alpha', runway_hours=10)
        self.assertEqual(breach['probability'], 0.6)
        self.assertEqual(breach['sample_count'], 5)
        vs_runway = store.breach_probability_vs_runway_for_tenant(
            'tenant-a', corridor_label='alpha', hours_to_reserve=10,
            hours_to_empty=18)
        self.assertEqual(vs_runway['breach_probability_vs_reserve'], 0.6)
        self.assertEqual(vs_runway['breach_probability_vs_empty'], 0.2)

        first = store.create_prediction_snapshot(
            'tenant-a', corridor_label='alpha', hours_to_reserve=10,
            hours_to_empty=18, actor='operator-1')
        self.assertRegex(first['prediction_id'],
                         r'^clp_[0-9a-f]{24}$')
        self.assertEqual(first['sample_count'], 5)
        self.assertEqual(first['p50_hours'], 12.0)
        self.assertEqual(first['p80_hours'], 16.8)
        self.assertEqual(first['breach_probability_vs_reserve'], 0.6)
        self.assertEqual(first['breach_probability_vs_empty'], 0.2)
        self.assertIsNone(first['breach_probability_vs_runway'])
        self.assertTrue(first['recorded'])
        self.assertTrue(first['sparse_data'])
        self.assertFalse(first['calibrated_probability'])
        self.assertFalse(first['accuracy_claimed'])
        self.assertEqual(first['external_calls'], 0)
        self.assertIn('not a calibrated closure probability',
                      first['notice'])
        self.assertIn('empirical_frequency_only', first['honesty_flags'])
        self.assertEqual(store.get_prediction(
            'tenant-b', first['prediction_id']), None)
        self.assertEqual(store.list_predictions('tenant-b')['count'], 0)
        self.assertEqual(store.list_predictions(
            'tenant-a', corridor_label='alpha')['count'], 1)

        second = store.create_prediction_snapshot(
            'tenant-a', corridor_label='alpha', runway_hours=14,
            prediction_id='clp_' + 'b' * 24)
        self.assertEqual(second['breach_probability_vs_runway'], 0.4)
        self.assertIsNone(second['breach_probability_vs_reserve'])
        with self.assertRaises(
                predictor.ClosurePredictorConflictError):
            store.create_prediction_snapshot(
                'tenant-a', corridor_label='alpha', runway_hours=14,
                prediction_id='clp_' + 'b' * 24)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'Provide either runway_hours or hours_to_reserve'):
            store.create_prediction_snapshot(
                'tenant-a', corridor_label='alpha', hours_to_reserve=10,
                runway_hours=14)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'No historical event records available for this corridor'):
            store.create_prediction_snapshot(
                'tenant-a', corridor_label='missing',
                hours_to_reserve=10)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'Provide hours_to_reserve or runway_hours'):
            store.create_prediction_snapshot(
                'tenant-a', corridor_label='alpha')

        outcome_one = store.record_prediction_outcome(
            'tenant-a', first['prediction_id'], actual_breach=True,
            actual_duration_hours=14)
        self.assertEqual(outcome_one['breach_basis'], 'reserve')
        self.assertTrue(outcome_one['actual_breach'])
        self.assertTrue(outcome_one['caller_supplied_only'])
        self.assertFalse(outcome_one['real_outcome_verified'])
        with self.assertRaises(
                predictor.ClosurePredictorConflictError) as ctx:
            store.record_prediction_outcome(
                'tenant-a', first['prediction_id'], actual_breach=False)
        self.assertEqual(ctx.exception.status, 409)
        with self.assertRaises(
                predictor.ClosurePredictorNotFoundError):
            store.record_prediction_outcome(
                'tenant-b', first['prediction_id'], actual_breach=False)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'breach_basis is not available'):
            store.record_prediction_outcome(
                'tenant-a', second['prediction_id'], actual_breach=False,
                breach_basis='reserve')

        outcome_two = store.record_prediction_outcome(
            'tenant-a', second['prediction_id'], actual_breach=False,
            actual_duration_hours=10)
        self.assertEqual(outcome_two['breach_basis'], 'runway')
        calibration = store.run_calibration(
            'tenant-a', corridor_label='alpha')
        self.assertEqual(calibration['status'], 'ok')
        self.assertEqual(calibration['case_count'], 2)
        self.assertEqual(calibration['predictions_considered'], 2)
        self.assertEqual(calibration['outcomes_matched'], 2)
        self.assertEqual(calibration['brier_score'], 0.16)
        self.assertEqual(calibration['expected_calibration_error'], 0.4)
        self.assertEqual(calibration['duration_backtest']['duration_case_count'], 2)
        self.assertEqual(
            calibration['duration_backtest']['median_absolute_error_p50_hours'],
            2.0)
        self.assertEqual(
            calibration['duration_backtest']['p80_empirical_coverage'], 1.0)
        self.assertFalse(calibration['calibrated_probability'])
        self.assertFalse(calibration['accuracy_claimed'])
        self.assertIn('sparse_sample', calibration['honesty_flags'])
        self.assertEqual(calibration['tenant_id'], 'tenant-a')
        empty_calibration = store.run_calibration('tenant-b')
        self.assertEqual(empty_calibration['status'], 'insufficient_data')
        self.assertEqual(empty_calibration['case_count'], 0)

        audit = store.list_events('tenant-a')
        self.assertEqual(audit['count'], 9)
        self.assertEqual(
            [item['action'] for item in audit['items']],
            ['event_recorded'] * 5
            + ['prediction_recorded'] * 2
            + ['outcome_recorded'] * 2)
        projected = [item['detail'] for item in audit['items']
                     if item['action'] == 'prediction_recorded']
        self.assertNotIn('estimate', projected[0])
        self.assertNotIn('breach', projected[0])

        mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        self.assertEqual(mode, 0o600)

        store.close()
        store.close()
        with self.assertRaises(
                predictor.ClosurePredictorStorageError):
            store.estimate_duration_for_tenant('tenant-a')
        reopened = predictor.PilotClosurePredictorStore(
            self.db_path, now=lambda: FIXED_NOW)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.list_events('tenant-a')['count'], 9)
        self.assertEqual(reopened.get_prediction(
            'tenant-a', first['prediction_id'])['prediction_id'],
            first['prediction_id'])
        reopened_calibration = reopened.run_calibration('tenant-a')
        self.assertEqual(reopened_calibration['case_count'], 2)

    def test_prediction_cap_in_memory_generator_and_closed_store(self):
        counter = {'n': 0}

        def generator(prefix):
            counter['n'] += 1
            return prefix + ('%024x' % counter['n'])

        with predictor.PilotClosurePredictorStore(
                ':memory:', now=lambda: FIXED_NOW,
                id_generator=generator,
                max_predictions_per_tenant=1) as store:
            for hours in (4, 8):
                store.create_historical_event(
                    'tenant-a', corridor_label='alpha',
                    duration_hours=hours)
            first = store.create_prediction_snapshot(
                'tenant-a', corridor_label='alpha', runway_hours=5)
            self.assertEqual(first['prediction_id'], 'clp_' +
                             '%024x' % counter['n'])
            audit_before = store.list_events('tenant-a')['count']
            with self.assertRaises(
                    predictor.ClosurePredictorLimitError) as ctx:
                store.create_prediction_snapshot(
                    'tenant-a', corridor_label='alpha', runway_hours=5)
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(store.list_events('tenant-a')['count'],
                             audit_before)

        with self.assertRaises(
                predictor.ClosurePredictorStorageError):
            store.list_predictions('tenant-a')
        for bad_kwargs in (
            {'now': 123},
            {'id_generator': 123},
            {'max_predictions_per_tenant': 0},
            {'max_events_per_tenant': 20001},
        ):
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError):
                predictor.PilotClosurePredictorStore(
                    ':memory:', **bad_kwargs)
        bad_generator_store = predictor.PilotClosurePredictorStore(
            ':memory:', now=lambda: FIXED_NOW,
            id_generator=lambda prefix: 'bad-id')
        self.addCleanup(bad_generator_store.close)
        with self.assertRaisesRegex(
                predictor.ClosurePredictorValidationError,
                'id generator is invalid'):
            bad_generator_store.create_historical_event(
                'tenant-a', corridor_label='alpha', duration_hours=2)

        symlink_path = os.path.join(self.tmp, 'link.sqlite3')
        os.symlink(os.path.join(self.tmp, 'target.sqlite3'), symlink_path)
        with self.assertRaises(
                predictor.ClosurePredictorStorageError):
            predictor.PilotClosurePredictorStore(symlink_path)


if __name__ == '__main__':
    unittest.main()

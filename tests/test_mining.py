import json
import math
import unittest
from datetime import datetime, timezone
from corridor_lifeline.mining import calculate_continuity, compare_contingencies, demo, demo_scenario, investigate


class MiningTests(unittest.TestCase):
    def setUp(self):
        self.inputs = demo_scenario()['inputs']

    def test_flagship_example(self):
        result = calculate_continuity(self.inputs)
        self.assertAlmostEqual(result['hours_to_reserve'], 38.4)
        self.assertAlmostEqual(result['interruption_hours'], 9.6)
        self.assertAlmostEqual(result['exposure_aud'], 240000)

    def test_contingency_fixed_horizon_and_cost(self):
        result = compare_contingencies(self.inputs, demo_scenario()['options'])
        alternate = next(x for x in result['options'] if x['id'] == 'alternative')
        self.assertEqual(alternate['continuity']['horizon_hours'], 48)
        self.assertAlmostEqual(alternate['net_benefit_aud'], 205000)
        self.assertEqual(alternate['execution_status'], 'not_executed')

    def test_reserve_and_insufficient_delivery(self):
        result = calculate_continuity(dict(self.inputs, reserve_l=6000, preserve_reserve=True, delivery_l=1000, horizon_hours=60))
        self.assertEqual(result['hours_to_reserve'], 36)
        self.assertAlmostEqual(result['interruption_hours'], 23.6)
        self.assertEqual(result['fuel_at_horizon_l'], 6000)

    def test_delivery_after_horizon(self):
        result = calculate_continuity(dict(self.inputs, delivery_hours=100, horizon_hours=40))
        self.assertAlmostEqual(result['interruption_hours'], 1.6)
        self.assertEqual(result['fuel_at_horizon_l'], 0)

    def test_exact_and_immediate_delivery(self):
        for eta in (0, 38.4):
            result = calculate_continuity(dict(self.inputs, delivery_hours=eta, horizon_hours=48))
            self.assertEqual(result['interruption_hours'], 0)

    def test_invalid_inputs(self):
        for key in self.inputs:
            for value in (-1, math.nan, math.inf, True, '12', None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    calculate_continuity(dict(self.inputs, **{key: value}))
        for changes in ({'preserve_reserve': 'yes'}, {'capacity_l': 100}):
            with self.assertRaises(ValueError):
                calculate_continuity(dict(self.inputs, **changes))

    def test_unverified_demo_and_serializable(self):
        result = demo()
        self.assertTrue(result['gaps'])
        self.assertEqual(result['analysis_type'], 'deterministic_tools_not_ai')
        self.assertEqual(result['ai_status'], 'not_connected')
        json.dumps(result, allow_nan=False)

    def test_stale_evidence_not_refreshed_on_fetch(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        entry = {'title': 'Example evidence', 'url': 'https://example.org/source',
                 'observed_at': '2026-12-01T00:00:00Z', 'retrieved_at': now.isoformat(), 'max_age_hours': 24}
        result = investigate(demo_scenario(), [entry], now)
        self.assertEqual(result['evidence'][0]['health'], 'stale')
        self.assertTrue(result['gaps'])
        self.assertNotIn('health', entry)

    def test_invalid_evidence_visible(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        entry = {'url': 'file:///etc/passwd', 'observed_at': now.isoformat(), 'max_age_hours': 24}
        self.assertEqual(investigate(demo_scenario(), [entry], now)['evidence'][0]['health'], 'invalid')

    def test_unknown_overrides_and_duplicate_options_rejected(self):
        with self.assertRaises(ValueError):
            compare_contingencies(self.inputs, [{'id': 'x', 'cost_aud': 0, 'overrides': {'fuel_l': 999}}])
        option = {'id': 'x', 'cost_aud': 0}
        with self.assertRaises(ValueError):
            compare_contingencies(self.inputs, [option, option])

    def test_future_and_missing_observation_are_gaps(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        for observed in ('2026-12-11T00:00:00Z', None, '2026-12-10T00:00:00'):
            entry = {'url': 'https://example.org/source', 'observed_at': observed,
                     'retrieved_at': now.isoformat(), 'max_age_hours': 24}
            result = investigate(demo_scenario(), [entry], now)
            self.assertEqual(result['evidence'][0]['health'], 'invalid')
            self.assertTrue(result['gaps'])

    def test_overflow_rejected(self):
        with self.assertRaises(ValueError):
            calculate_continuity(dict(self.inputs, fuel_l=1e308, consumption_lph=1e-308))

    def test_contingency_monetary_overflow_rejected(self):
        inputs = dict(self.inputs, downtime_cost_audph=1e307)
        # Each individual monetary input and exposure is finite; their total is not.
        with self.assertRaisesRegex(ValueError, 'monetary results'):
            compare_contingencies(inputs, [{'id': 'expensive', 'cost_aud': 1e308}])
        # A worse option can also overflow negative net benefit on subtraction.
        inputs = dict(self.inputs, fuel_l=0, delivery_hours=1,
                      horizon_hours=10, delivery_l=25000, downtime_cost_audph=1e307)
        with self.assertRaisesRegex(ValueError, 'monetary results'):
            compare_contingencies(inputs, [{'id': 'late', 'cost_aud': 1e308,
                                           'overrides': {'delivery_hours': 10}}])

    def test_reserve_is_advisory_not_physical_interruption(self):
        result = calculate_continuity(dict(self.inputs, reserve_l=6000))
        self.assertAlmostEqual(result['hours_to_reserve'], 36)
        self.assertAlmostEqual(result['hours_to_physical_depletion'], 38.4)
        self.assertAlmostEqual(result['interruption_hours'], 9.6)
        high_reserve = calculate_continuity(dict(self.inputs, reserve_l=100000))
        self.assertEqual(high_reserve['hours_to_reserve'], 0)
        self.assertAlmostEqual(high_reserve['interruption_hours'], 9.6)

    def test_zero_burn_no_finite_depletion(self):
        result = calculate_continuity(dict(self.inputs, consumption_lph=0))
        self.assertIsNone(result['hours_to_reserve'])
        self.assertIsNone(result['hours_to_physical_depletion'])
        self.assertIsNone(result['hours_to_empty_without_delivery'])
        self.assertEqual(result['interruption_hours'], 0)
        json.dumps(result, allow_nan=False)

    def test_multiple_partial_confirmed_deliveries(self):
        result = calculate_continuity(dict(self.inputs, fuel_l=10, consumption_lph=2, horizon_hours=12,
            deliveries=[{'hours': 4, 'quantity_l': 4, 'confirmed': True},
                        {'hours': 8, 'quantity_l': 6, 'confirmed': True},
                        {'hours': 9, 'quantity_l': 100, 'confirmed': False}]))
        self.assertEqual(result['hours_to_physical_depletion'], 7)
        self.assertEqual(result['interruption_hours'], 2)
        self.assertEqual(result['ignored_unconfirmed_deliveries'], 1)
        self.assertEqual(result['fuel_at_horizon_l'], 0)

    def test_piecewise_burn_and_capacity(self):
        result = calculate_continuity(dict(self.inputs, fuel_l=10, consumption_lph=2,
            capacity_l=12, horizon_hours=8,
            deliveries=[{'hours': 2, 'quantity_l': 10, 'confirmed': True}],
            burn_schedule=[{'hours': 4, 'consumption_lph': 4}]))
        self.assertEqual(result['capacity_overflow_l'], 4)
        self.assertEqual(result['hours_to_physical_depletion'], 6)
        self.assertEqual(result['interruption_hours'], 2)
        self.assertTrue(all(point['fuel_l'] <= 12 for point in result['inventory_trace']))

    def test_schedule_validation(self):
        for changes in ({'deliveries': [{'hours': 2, 'quantity_l': 3}]},
                        {'burn_schedule': [{'hours': -1, 'consumption_lph': 2}]},
                        {'burn_schedule': [{'hours': 1, 'consumption_lph': 2}, {'hours': 1, 'consumption_lph': 3}]}):
            with self.assertRaises(ValueError):
                calculate_continuity(dict(self.inputs, **changes))

    def test_money_half_up_line_items_and_exact_cent_comparison(self):
        inputs = dict(self.inputs, fuel_l=0, consumption_lph=1, delivery_hours=1,
                      delivery_l=0, downtime_cost_audph=0.005)
        baseline = calculate_continuity(inputs)
        self.assertEqual(baseline['exposure_aud'], 0.01)
        result = compare_contingencies(inputs, [{'id': 'tiny', 'cost_aud': 0.015,
            'overrides': {'delivery_hours': 0, 'delivery_l': 1}}])
        option = result['options'][0]
        self.assertEqual(option['cost_aud'], 0.02)
        self.assertEqual(option['avoided_exposure_aud'], 0.01)
        self.assertEqual(option['net_benefit_aud'], -0.01)
        self.assertEqual(option['total_cost_aud'], 0.02)
        self.assertEqual(result['monetary_rounding']['mode'], 'ROUND_HALF_UP')
        self.assertEqual(result['baseline']['rule_version'], '1.3')

    def test_default_financial_json_has_no_binary_exposure_tail(self):
        result = compare_contingencies(self.inputs, demo_scenario()['options'])
        self.assertEqual(result['baseline']['exposure_aud'], 240000.0)
        self.assertNotIn('240000.00000000003', json.dumps(result))
        alternate = next(option for option in result['options'] if option['id'] == 'alternative')
        self.assertEqual(alternate['net_benefit_aud'], 205000.0)
        # Engineering values retain their original calculated precision.
        self.assertEqual(result['baseline']['interruption_hours'], 48 - 96000 / 2500)

    def test_large_finite_money_and_unsafe_cent_roundtrip(self):
        inputs = dict(self.inputs, fuel_l=0, consumption_lph=1, delivery_hours=1,
                      delivery_l=0, downtime_cost_audph=123456789012.345)
        self.assertEqual(calculate_continuity(inputs)['exposure_aud'], 123456789012.35)
        huge = calculate_continuity(dict(inputs, downtime_cost_audph=1e100))
        self.assertEqual(huge['exposure_aud'], 1e100)
        json.dumps(huge, allow_nan=False)
        # This total would silently change .01 to .02 in a JSON float.
        with self.assertRaisesRegex(ValueError, 'monetary results'):
            compare_contingencies(dict(inputs, downtime_cost_audph=1e14),
                                  [{'id': 'unsafe-cent', 'cost_aud': 0.01}])

    def test_partial_cost_option_cannot_supply_qualified_headline(self):
        result = compare_contingencies(self.inputs, demo_scenario()['options'])
        reduced = next(option for option in result['options'] if option['id'] == 'reduce-burn')
        self.assertEqual(reduced['cost_coverage'], 'partial')
        self.assertTrue(reduced['excluded_costs'])
        self.assertTrue(reduced['comparison_requires_verification'])
        self.assertEqual(reduced['net_benefit_aud'], 225000.0)
        self.assertEqual(result['headline_option_id'], 'alternative')
        # Selection is metadata-driven, independent of identifiers and names.
        options = demo_scenario()['options']
        options[0].update(id='different-id', name='Renamed complete-model option')
        self.assertEqual(compare_contingencies(self.inputs, options)['headline_option_id'], 'different-id')
        partial = compare_contingencies(self.inputs, [{'id': 'unknown-coverage', 'cost_aud': 0}])
        self.assertIsNone(partial['headline_option_id'])

    def test_invalid_cost_coverage_metadata_rejected(self):
        for metadata in ({'cost_coverage': 'verified'},
                         {'cost_coverage': 'complete_within_stated_model', 'excluded_costs': ['Production loss']},
                         {'excluded_costs': [None]}, {'comparison_requires_verification': 'yes'}):
            with self.assertRaises(ValueError):
                compare_contingencies(self.inputs, [{'id': 'invalid', 'cost_aud': 0, **metadata}])

    def test_binary_duration_tail_does_not_lose_half_cent(self):
        inputs = dict(self.inputs, fuel_l=0.1, consumption_lph=1, reserve_l=0,
                      delivery_hours=0.3, delivery_l=0, downtime_cost_audph=0.025)
        result = calculate_continuity(inputs)
        self.assertEqual(result['interruption_hours'], 0.3 - 0.1)
        self.assertEqual(result['exposure_aud'], 0.01)
        self.assertIn('Exact rational', result['monetary_rounding']['timing_basis'])

    def test_variable_burn_and_partial_delivery_exact_half_cent(self):
        inputs = dict(self.inputs, fuel_l=0.1, consumption_lph=1, reserve_l=0,
                      horizon_hours=0.3, downtime_cost_audph=0.025,
                      deliveries=[{'hours': 0.1, 'quantity_l': 0.1, 'confirmed': True},
                                  {'hours': 0.2, 'quantity_l': 100, 'confirmed': False}],
                      burn_schedule=[{'hours': 0, 'consumption_lph': 2}])
        # Initial stock lasts .05h, confirmed arrival supplies another .05h;
        # exact interruption .20h × .025 AUD/h is an exact half-cent.
        result = calculate_continuity(inputs)
        self.assertAlmostEqual(result['interruption_hours'], 0.2)
        self.assertEqual(result['exposure_aud'], 0.01)
        self.assertEqual(result['ignored_unconfirmed_deliveries'], 1)

    def test_recurring_runtime_half_cent_and_capacity_policy(self):
        inputs = dict(self.inputs, fuel_l=1, consumption_lph=3, reserve_l=0,
                      delivery_hours=1, delivery_l=0, downtime_cost_audph=0.0075)
        # Exact downtime 2/3h × .0075 AUD/h is .005 AUD despite recurring division.
        self.assertEqual(calculate_continuity(inputs)['exposure_aud'], 0.01)
        inputs = dict(self.inputs, fuel_l=0.1, consumption_lph=1, reserve_l=0.05,
                      preserve_reserve=True, capacity_l=0.1, horizon_hours=0.3,
                      deliveries=[{'hours': 0.1, 'quantity_l': 0.2, 'confirmed': True}],
                      downtime_cost_audph=0.025)
        # Two .05h production windows leave .20h of reserve-policy interruption.
        result = calculate_continuity(inputs)
        self.assertAlmostEqual(result['interruption_hours'], 0.2)
        self.assertEqual(result['exposure_aud'], 0.01)
        self.assertAlmostEqual(result['capacity_overflow_l'], 0.15)

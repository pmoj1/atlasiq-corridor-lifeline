"""A294 deterministic edge-case hardening for pilot runway and options.

Audit notes: existing suites already prove many pilot runway/options edges
(zero/negative burn, reserve boundaries, stale/missing readings, delivery
policy, closure caveats, monotonicity and determinism).  This focused file
locks the requested A294 matrix using pure synthetic fixtures and fixed
timestamps only -- no wall-clock timing, HTTP server or external data.

Covers:
  * zero/negative burn -> explicit unknown; ingestion rejects;
  * empty tank -> zero runway, no invented delivery extension, no negatives;
  * reserve threshold boundary -> exact at/above/below and capacity bounds;
  * stale/missing readings -> deterministic stale flags and unknown results;
  * unit conversion consistency -> scaled-volume invariance, canonical
    numeric/timezone parsing, unknown unit column rejected;
  * corridor/closure-delayed delivery lead time -> closure not modelled, no
    silent extension, closure timing caveats retained;
  * options ordering/urgency -> deterministic order, no recommendation field,
    no modelled option claims a reserve breach earlier than baseline, and
    below reserve only emergency_topup may show a positive gain.
"""
import json
import math
import unittest
from datetime import datetime, timezone

from corridor_lifeline import fuel_ingestion, pilot_options

MEASURED = '2026-12-20T06:00:00+08:00'
MEASURED_UTC = datetime(2026, 12, 19, 22, 0, 0, tzinfo=timezone.utc)
DELIVERY_10H = '2026-12-20T16:00:00+08:00'
DELIVERY_40H = '2026-12-21T22:00:00+08:00'
DELIVERY_60H = '2026-12-22T18:00:00+08:00'
OPTION_ORDER = [
    'do_nothing',
    'bring_delivery_forward',
    'emergency_topup',
    'reduce_burn',
    'combined_delivery_and_burn_reduction',
]
STALE_ASSUMPTION = (
    'Reading is stale (>24 h old); calculations use measured_at, not the '
    'current clock')
STALE_NEEDED = (
    'Reading is stale (>24 h old): add a newer reading to confirm current '
    'stock')
FORBIDDEN_RECOMMENDATION_KEYS = {
    'recommended', 'recommendation', 'recommended_option',
    'recommended_option_id', 'best_option', 'best_option_id', 'rank',
    'ranking', 'headline_option_id',
}


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'synthetic-a294-site',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
        'next_delivery_at': DELIVERY_10H,
        'next_delivery_l': 120000.0,
        'delivery_confirmed': True,
    }
    reading.update(overrides)
    return reading


def option(result, option_id):
    for entry in result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class RunwayEdgeCaseHardeningTests(unittest.TestCase):
    def assert_finite_json(self, value):
        # allow_nan=False rejects NaN/Infinity anywhere, and explicit recursive
        # finite checks catch any non-JSON numeric objects unexpectedly leaking.
        text = json.dumps(value, allow_nan=False, ensure_ascii=False)
        self.assertNotIn('NaN', text)
        self.assertNotIn('Infinity', text)

        def walk(item):
            if isinstance(item, dict):
                for nested in item.values():
                    walk(nested)
            elif isinstance(item, list):
                for nested in item:
                    walk(nested)
            elif isinstance(item, (int, float)) and not isinstance(item, bool):
                self.assertTrue(math.isfinite(item), item)

        walk(value)

    def test_zero_and_negative_burn_return_unknown_and_reject_ingestion(self):
        for burn in (0, 0.0, -0.0, -1, -4200.0):
            with self.subTest(burn=burn):
                reading = synthetic_reading(burn_lph=burn)
                runway = fuel_ingestion.runway(reading)
                self.assertTrue(runway['unknown'])
                self.assertIsNone(runway['hours_to_reserve'])
                self.assertIsNone(runway['hours_to_empty'])
                self.assertIsNone(runway['already_below_reserve'])
                self.assertIn('burn_lph must be positive', runway['reason'])
                self.assert_finite_json(runway)

                result = pilot_options.build_runway_options(reading)
                self.assertTrue(result['options']['unknown'])
                self.assertEqual(result['options']['items'], [])
                self.assertNotIn('baseline', result['options'])
                self.assertIn('burn_lph must be positive', result['options']['reason'])
                self.assertIn('Options: none can be computed', result['headline'])
                self.assert_finite_json(result)

        for burn in (0, -1, '0', '-4200', '-0.0'):
            with self.subTest(ingestion_burn=burn):
                reading, errors = fuel_ingestion.validate_reading(
                    synthetic_reading(burn_lph=burn))
                self.assertIsNone(reading)
                self.assertIn('burn_lph must be positive', errors)

    def test_empty_tank_zero_runway_no_invented_extension_or_negatives(self):
        for reserve in (0.0, 50000.0):
            with self.subTest(reserve=reserve):
                reading = synthetic_reading(
                    fuel_level_l=0.0, reserve_l=reserve,
                    next_delivery_at=DELIVERY_10H, next_delivery_l=120000.0,
                    delivery_confirmed=True)
                runway = fuel_ingestion.runway(reading)
                self.assertFalse(runway.get('unknown', False))
                self.assertEqual(runway['hours_to_reserve'], 0.0)
                self.assertEqual(runway['hours_to_empty'], 0.0)
                self.assertTrue(runway['already_below_reserve'])
                self.assertNotIn('hours_to_reserve_with_confirmed_delivery', runway)
                self.assertFalse(runway['assumptions']['confirmed_delivery_counted'])

                result = pilot_options.build_runway_options(reading)
                baseline = result['options']['baseline']
                self.assertEqual(baseline['hours_to_reserve'], 0.0)
                self.assertTrue(baseline['already_below_reserve'])
                self.assertIn('Fuel is at or below reserve (0.0 hours of fuel left '
                              'before reserve)', result['headline'])
                self.assertEqual([entry['id'] for entry in result['options']['items']],
                                 OPTION_ORDER)
                positive = []
                for entry in result['options']['items']:
                    if entry['available']:
                        self.assertEqual(entry['status'], 'modelled')
                        self.assertGreaterEqual(entry['hours_to_reserve'], 0.0)
                        self.assertGreaterEqual(entry['hours_gained'], 0.0)
                        if entry['hours_gained'] > 0:
                            positive.append(entry['id'])
                    else:
                        self.assertIsNone(entry['hours_to_reserve'])
                        self.assertIsNone(entry['hours_gained'])
                        self.assertIsNone(entry['new_reserve_breach_at'])
                do_nothing = option(result, 'do_nothing')
                self.assertEqual(do_nothing['hours_to_reserve'], 0.0)
                self.assertEqual(do_nothing['hours_gained'], 0.0)
                self.assertIn('at or below reserve at measurement', do_nothing['summary'])
                bring = option(result, 'bring_delivery_forward')
                self.assertEqual(bring['hours_to_reserve'], 0.0)
                self.assertEqual(bring['hours_gained'], 0.0)
                self.assertIn('already at/below reserve', bring['summary'])
                self.assertEqual(option(result, 'reduce_burn')['hours_gained'], 0.0)
                self.assertEqual(
                    option(result, 'combined_delivery_and_burn_reduction')['hours_gained'],
                    0.0)
                topup = option(result, 'emergency_topup')
                self.assertTrue(topup['available'])
                self.assertEqual(topup['hours_to_reserve'], 48.0)
                self.assertEqual(topup['hours_gained'], 48.0)
                self.assertEqual(positive, ['emergency_topup'])
                self.assertNotIn('"hours_to_reserve": -', json.dumps(result))
                self.assertNotIn('"hours_gained": -', json.dumps(result))
                self.assert_finite_json(result)

    def test_reserve_threshold_boundary_and_capacity_validation(self):
        above = synthetic_reading(
            fuel_level_l=50420.0, reserve_l=50000.0, burn_lph=4200.0,
            next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False)
        runway_above = fuel_ingestion.runway(above)
        self.assertEqual(runway_above['hours_to_reserve'], 0.1)
        self.assertFalse(runway_above['already_below_reserve'])
        self.assertEqual(runway_above['hours_to_empty'], round(50420.0 / 4200.0, 2))

        at = synthetic_reading(
            fuel_level_l=50000.0, reserve_l=50000.0, burn_lph=4200.0,
            next_delivery_at=DELIVERY_10H, next_delivery_l=120000.0,
            delivery_confirmed=True)
        runway_at = fuel_ingestion.runway(at)
        self.assertEqual(runway_at['hours_to_reserve'], 0.0)
        self.assertTrue(runway_at['already_below_reserve'])
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery', runway_at)
        self.assertFalse(runway_at['assumptions']['confirmed_delivery_counted'])
        self.assertEqual(fuel_ingestion.runway(
            synthetic_reading(fuel_level_l=49999.99, reserve_l=50000.0,
                              next_delivery_at=None, next_delivery_l=None,
                              delivery_confirmed=False))['hours_to_reserve'], 0.0)

        zero_reserve = fuel_ingestion.runway(synthetic_reading(
            fuel_level_l=4200.0, reserve_l=0.0, burn_lph=4200.0,
            next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False))
        self.assertEqual(zero_reserve['hours_to_reserve'], 1.0)
        self.assertEqual(zero_reserve['hours_to_empty'], 1.0)
        self.assertFalse(zero_reserve['already_below_reserve'])

        high_reserve = fuel_ingestion.runway(synthetic_reading(
            fuel_level_l=1000.0, reserve_l=50000.0, burn_lph=1000.0,
            next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False))
        self.assertEqual(high_reserve['hours_to_reserve'], 0.0)
        self.assertTrue(high_reserve['already_below_reserve'])
        self.assertEqual(high_reserve['hours_to_empty'], 1.0)
        _, errors = fuel_ingestion.validate_reading(synthetic_reading(
            fuel_level_l=1000.0, reserve_l=50000.0, burn_lph=1000.0,
            next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False))
        self.assertEqual(errors, [])

        for reserve in (500000.0, 500001.0):
            with self.subTest(invalid_reserve=reserve):
                validated, errors = fuel_ingestion.validate_reading(
                    synthetic_reading(fuel_level_l=100000.0, reserve_l=reserve))
                self.assertIsNone(validated)
                self.assertIn('reserve_l must be less than tank_capacity_l', errors)

    def test_stale_and_missing_readings_degrade_deterministically(self):
        fresh = pilot_options.build_runway_options(synthetic_reading())
        stale = pilot_options.build_runway_options(synthetic_reading(), stale=True)
        self.assertTrue(stale['options']['reading']['stale'])
        self.assertFalse(stale['options']['reading']['future_clock_skew'])
        self.assertIn('stale reading (>24 h old) — verify or add a newer reading',
                      stale['headline'])
        self.assertEqual(stale['options']['baseline'], fresh['options']['baseline'])
        for fresh_entry, stale_entry in zip(fresh['options']['items'],
                                            stale['options']['items']):
            self.assertEqual(fresh_entry['id'], stale_entry['id'])
            self.assertEqual(fresh_entry['hours_to_reserve'],
                             stale_entry['hours_to_reserve'])
            self.assertEqual(fresh_entry['hours_gained'], stale_entry['hours_gained'])
            self.assertEqual(fresh_entry['status'], stale_entry['status'])
            self.assertIn(STALE_ASSUMPTION, stale_entry['assumptions'])
            self.assertIn(STALE_NEEDED, stale_entry['data_still_needed'])
        self.assert_finite_json(stale)

        missing_cases = [
            ('missing_burn', {'burn_lph': None}),
            ('missing_reserve', {'reserve_l': None}),
            ('missing_level', {'fuel_level_l': None}),
            ('missing_timestamp', {'measured_at': None}),
            ('nan_level', {'fuel_level_l': float('nan')}),
            ('inf_burn', {'burn_lph': float('inf')}),
        ]
        for label, overrides in missing_cases:
            with self.subTest(case=label):
                reading = synthetic_reading(**overrides)
                runway = fuel_ingestion.runway(reading)
                self.assertTrue(runway['unknown'])
                self.assertIsNone(runway['hours_to_reserve'])
                self.assertIsNone(runway['hours_to_empty'])
                self.assertIsNone(runway['already_below_reserve'])
                self.assert_finite_json(runway)
                result = pilot_options.build_runway_options(reading, stale=True)
                self.assertTrue(result['options']['unknown'])
                self.assertEqual(result['options']['items'], [])
                self.assertNotIn('baseline', result['options'])
                self.assertTrue(result['options']['reading']['stale'])
                self.assertIn('Fuel runway unavailable from reading at ', result['headline'])
                self.assertIn('Options: none can be computed', result['headline'])
                self.assert_finite_json(result)

        # Missing tank capacity without a delivery: baseline runway remains
        # known, while options honestly refuse to capacity-check rather than
        # inventing delivery/topup. With a confirmed delivery, tank capacity is
        # required and runway itself degrades to unknown.
        no_tank = synthetic_reading(
            tank_capacity_l=None, next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False)
        runway = fuel_ingestion.runway(no_tank)
        self.assertEqual(runway['hours_to_reserve'], 32.14)
        result = pilot_options.build_runway_options(no_tank)
        self.assertTrue(result['options']['unknown'])
        self.assertIn('tank_capacity_l', result['options']['reason'])
        self.assertEqual(result['options']['items'], [])
        self.assert_finite_json(result)
        no_tank_delivery = fuel_ingestion.runway(
            synthetic_reading(tank_capacity_l=None))
        self.assertTrue(no_tank_delivery['unknown'])
        self.assertIn('tank_capacity_l', no_tank_delivery['reason'])
        self.assert_finite_json(no_tank_delivery)

    def test_unit_conversion_consistency_and_explicit_unit_column_rejected(self):
        base = synthetic_reading()
        scale = 10.0
        scaled = synthetic_reading(
            tank_capacity_l=500000.0 * scale,
            fuel_level_l=185000.0 * scale,
            reserve_l=50000.0 * scale,
            burn_lph=4200.0 * scale,
            next_delivery_l=120000.0 * scale)
        params = {
            'delivery_advance_hours': 4.0,
            'burn_reduction_pct': 20.0,
            'topup_litres': 50000.0,
            'topup_litres_supplied': True,
        }
        params_scaled = dict(params, topup_litres=50000.0 * scale)
        base_runway = fuel_ingestion.runway(base)
        scaled_runway = fuel_ingestion.runway(scaled)
        for key in ('hours_to_reserve', 'hours_to_empty',
                    'hours_to_reserve_with_confirmed_delivery'):
            self.assertEqual(base_runway[key], scaled_runway[key])
        base_options = pilot_options.build_runway_options(base, parameters=params)
        scaled_options = pilot_options.build_runway_options(scaled, parameters=params_scaled)
        self.assertEqual(base_options['options']['baseline'],
                         scaled_options['options']['baseline'])
        for base_entry, scaled_entry in zip(base_options['options']['items'],
                                            scaled_options['options']['items']):
            self.assertEqual(base_entry['id'], scaled_entry['id'])
            for key in ('status', 'available', 'hours_to_reserve', 'hours_gained',
                        'modelled_arrival_hours', 'latest_safe_arrival_hours'):
                self.assertEqual(base_entry.get(key), scaled_entry.get(key),
                                 (base_entry['id'], key))
        for key in ('litres', 'capacity_headroom_l', 'litres_needed_for_target',
                    'excess_litres'):
            self.assertEqual(option(base_options, 'emergency_topup')[key] * scale,
                             option(scaled_options, 'emergency_topup')[key], key)
        self.assertEqual(option(base_options, 'bring_delivery_forward')['delivery_litres']
                         * scale,
                         option(scaled_options, 'bring_delivery_forward')['delivery_litres'])
        self.assert_finite_json(scaled_options)

        # Canonical numeric formatting and timezone representations normalize
        # consistently to the same runway/options arithmetic.
        canonical = {
            'site_id': 'synthetic-a294-site',
            'measured_at': MEASURED,
            'tank_capacity_l': '500,000', 'fuel_level_l': '185,000',
            'burn_lph': '4,200', 'reserve_l': '50,000',
            'next_delivery_at': DELIVERY_10H, 'next_delivery_l': '120,000',
            'delivery_confirmed': 'yes',
        }
        validated, errors = fuel_ingestion.validate_reading(canonical)
        self.assertEqual(errors, [])
        self.assertEqual(validated['runway'], base_runway)
        utc_validated, errors = fuel_ingestion.validate_reading(dict(
            canonical,
            measured_at='2026-12-19T22:00:00Z',
            next_delivery_at='2026-12-20T08:00:00Z'))
        self.assertEqual(errors, [])
        for key in ('hours_to_reserve', 'hours_to_empty',
                    'hours_to_reserve_with_confirmed_delivery'):
            self.assertEqual(validated['runway'][key], utc_validated['runway'][key])

        self.assertNotIn('unit', fuel_ingestion.TEMPLATE_HEADER)
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER + ['unit'])
        row = ','.join([
            'synthetic-a294-site', MEASURED, '500000', '185000', '4200',
            '50000', '', '', 'no', 'gallons'])
        readings, row_errors = fuel_ingestion.parse_csv(header + '\n' + row + '\n')
        self.assertEqual(readings, [])
        self.assertTrue(any('unknown column' in error.lower()
                            for entry in row_errors
                            for error in entry['errors']))

    def test_corridor_closure_delayed_delivery_does_not_invent_extension(self):
        early = fuel_ingestion.runway(synthetic_reading())
        self.assertEqual(early['hours_to_reserve'], 32.14)
        self.assertEqual(early['hours_to_reserve_with_confirmed_delivery'], 60.71)
        delayed = synthetic_reading(
            next_delivery_at=DELIVERY_40H, next_delivery_l=120000.0,
            delivery_confirmed=True)
        params = {'delivery_advance_hours': 0.0, 'safety_buffer_hours': 6.0}
        clean_result = pilot_options.build_runway_options(delayed, parameters=params)
        closure_result = pilot_options.build_runway_options(
            dict(delayed, corridor_status='closed', road_closure=True,
                 corridor_delay_hours=72),
            parameters=params)
        # Corridor closure is not a modelled pilot input: extra closure metadata
        # must not silently change lead time, delivery timing or arithmetic.
        self.assertEqual(closure_result, clean_result)
        runway = fuel_ingestion.runway(delayed)
        self.assertEqual(runway['hours_to_reserve'], 32.14)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery', runway)
        self.assertFalse(runway['assumptions']['confirmed_delivery_counted'])
        bring = option(clean_result, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_effect_applied'])
        self.assertEqual(bring['hours_to_reserve'], 32.14)
        self.assertEqual(bring['hours_gained'], 0.0)
        self.assertEqual(bring['modelled_arrival_hours'], 40.0)
        self.assertIn('arrival at 40 h is at/after the 32.1 h reserve breach',
                      bring['summary'])
        self.assertIn(pilot_options.CLOSURE_TIMING_NOTE, bring['assumptions'])
        self.assertIn(pilot_options.CLOSURE_TIMING_NEEDED, bring['data_still_needed'])
        combined = option(clean_result, 'combined_delivery_and_burn_reduction')
        self.assertIn(pilot_options.CLOSURE_TIMING_NOTE, combined['assumptions'])
        self.assertIn(pilot_options.CLOSURE_TIMING_NEEDED, combined['data_still_needed'])
        text = json.dumps(clean_result, allow_nan=False)
        for false_claim in ('corridor is open', 'route cleared', 'closure resolved',
                            'lead time extended', 'guaranteed supply'):
            self.assertNotIn(false_claim, text.lower())
        self.assert_finite_json(clean_result)
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER + ['corridor_status'])
        row = ','.join([
            'synthetic-a294-site', MEASURED, '500000', '185000', '4200',
            '50000', '', '', 'no', 'closed'])
        readings, row_errors = fuel_ingestion.parse_csv(header + '\n' + row + '\n')
        self.assertEqual(readings, [])
        self.assertTrue(any('unknown column' in error.lower()
                            for entry in row_errors
                            for error in entry['errors']))

    def test_options_order_and_urgency_never_recommend_reserve_breach(self):
        cases = {
            'standard': synthetic_reading(),
            'no_delivery': synthetic_reading(
                next_delivery_at=None, next_delivery_l=None,
                delivery_confirmed=False),
            'near_reserve': synthetic_reading(
                fuel_level_l=50420.0, reserve_l=50000.0, burn_lph=4200.0,
                next_delivery_at=DELIVERY_10H, next_delivery_l=120000.0,
                delivery_confirmed=True),
            'at_reserve': synthetic_reading(
                fuel_level_l=50000.0, reserve_l=50000.0, burn_lph=4200.0,
                next_delivery_at=DELIVERY_10H, next_delivery_l=120000.0,
                delivery_confirmed=True),
            'below_reserve': synthetic_reading(
                tank_capacity_l=100000.0, fuel_level_l=40000.0,
                reserve_l=50000.0, burn_lph=1000.0,
                next_delivery_at='2026-12-20T08:00:00+08:00',
                next_delivery_l=30000.0, delivery_confirmed=True),
            'empty': synthetic_reading(
                fuel_level_l=0.0, reserve_l=0.0, burn_lph=4200.0,
                next_delivery_at=DELIVERY_10H, next_delivery_l=120000.0,
                delivery_confirmed=True),
            'late_delivery': synthetic_reading(
                next_delivery_at=DELIVERY_60H, next_delivery_l=120000.0,
                delivery_confirmed=True),
            'unconfirmed': synthetic_reading(delivery_confirmed=False),
        }
        parameter_sets = [
            None,
            {'delivery_advance_hours': 4.0, 'burn_reduction_pct': 20.0},
            {'delivery_advance_hours': 36.0, 'safety_buffer_hours': 6.0,
             'target_runway_hours': 48.0, 'burn_reduction_pct': 50.0,
             'topup_litres': 20000.0, 'topup_litres_supplied': True},
            {'delivery_advance_hours': 0.0, 'safety_buffer_hours': 0.0,
             'burn_reduction_pct': 1.0, 'target_runway_hours': 1.0},
        ]
        for label, reading in cases.items():
            for parameters in parameter_sets:
                with self.subTest(case=label, parameters=parameters):
                    result = pilot_options.build_runway_options(
                        reading, parameters=parameters)
                    options = result['options']
                    self.assertFalse(options['unknown'])
                    self.assertEqual(
                        [entry['id'] for entry in options['items']],
                        OPTION_ORDER)
                    self.assertTrue(FORBIDDEN_RECOMMENDATION_KEYS.isdisjoint(
                        set(options)))
                    lower_headline = result['headline'].lower()
                    for phrase in ('recommended option', 'best option',
                                   'recommended:', 'top ranked'):
                        self.assertNotIn(phrase, lower_headline)
                    baseline = options['baseline']
                    baseline_hours = baseline['hours_to_reserve']
                    baseline_breach = datetime.fromisoformat(
                        baseline['reserve_breach_at'].replace('Z', '+00:00'))
                    positive_gain = []
                    for entry in options['items']:
                        self.assertTrue(FORBIDDEN_RECOMMENDATION_KEYS.isdisjoint(
                            set(entry)))
                        if entry['available']:
                            self.assertEqual(entry['status'], 'modelled')
                            self.assertGreaterEqual(entry['hours_gained'], 0.0)
                            self.assertGreaterEqual(entry['hours_to_reserve'],
                                                    baseline_hours)
                            breach = datetime.fromisoformat(
                                entry['new_reserve_breach_at'].replace('Z', '+00:00'))
                            self.assertGreaterEqual(breach, baseline_breach)
                            if entry['hours_gained'] > 0:
                                positive_gain.append(entry['id'])
                        else:
                            self.assertIsNone(entry['hours_to_reserve'])
                            self.assertIsNone(entry['hours_gained'])
                            self.assertIsNone(entry['new_reserve_breach_at'])
                    if baseline['already_below_reserve']:
                        self.assertLessEqual(set(positive_gain),
                                             {'emergency_topup'})
                        for entry in options['items']:
                            if entry['available'] and entry['id'] != 'emergency_topup':
                                self.assertEqual(entry['hours_to_reserve'], 0.0)
                                self.assertEqual(entry['hours_gained'], 0.0)
                    self.assert_finite_json(result)


if __name__ == '__main__':
    unittest.main()

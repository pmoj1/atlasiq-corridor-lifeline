"""A116 focused proof: pilot runway/options monotonicity invariants.

Existing tests cover options invariants in top-up litres/burn-reduction pct and
combined >= component (tests/test_pilot_options_invariants.py), typical
higher-burn arithmetic (tests/test_pilot_burn_schedule_runway.py:207-246),
reserve boundaries (tests/test_pilot_reserve_threshold.py), extreme burn
boundaries (tests/test_pilot_burn_rate_boundaries.py) and A111 extreme options
invariants. This file covers the remaining uncovered monotonicity properties on
bounded deterministic grids including zero/extreme edges:
- more usable stock never reduces runway hours (or available option hours);
- higher burn never increases runway hours (incl near-min and max-float burn);
- larger confirmed delivery quantity never worsens baseline runway/options
  (capped at tank capacity, never below baseline);
- higher reserve threshold never increases usable runway (incl delivery option
  and reserve=0 / reserve above fuel edges);
- all outputs finite and unknown/invalid data never invents a runway/options.

Synthetic fixtures only; pure stdlib/local; no network, secrets, deployment,
provider calls or package installs.
"""
import json
import math
import unittest

from corridor_lifeline import fuel_ingestion, pilot_options

MEASURED = '2026-12-20T06:00:00+08:00'
DELIVERY_AT = '2026-12-20T16:00:00+08:00'  # measured_at + 10 h


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'synthetic-monotonicity-site',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
    }
    reading.update(overrides)
    return reading


def option(result, option_id):
    for entry in result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotRunwayMonotonicityTests(unittest.TestCase):
    def assert_finite_result(self, result, label):
        text = json.dumps(result, allow_nan=False, ensure_ascii=False)
        self.assertNotIn('Infinity', text, label)
        self.assertNotIn('NaN', text, label)
        self.assertIn('Options: ', result['headline'], label)
        self.assertTrue(result['options']['items'], label)

        def walk(value, path):
            if isinstance(value, bool) or value is None or isinstance(value, str):
                return
            if isinstance(value, (int, float)):
                self.assertTrue(math.isfinite(value), f'{label} {path}={value!r}')
                return
            if isinstance(value, list):
                for index, item in enumerate(value):
                    walk(item, f'{path}[{index}]')
            elif isinstance(value, dict):
                for key, item in value.items():
                    walk(item, f'{path}.{key}')
            else:
                self.fail(f'{label} unexpected type {type(value)} at {path}')
        walk(result, 'result')

    def test_more_usable_stock_never_reduces_runway_hours(self):
        levels = [0.0, 1.0, 25000.0, 49999.0, 50000.0, 50001.0, 75000.0,
                  185000.0, 350000.0, 499999.0, 500000.0]
        previous_runway = None
        previous_baseline = None
        previous_by_option = {}
        for level in levels:
            with self.subTest(fuel_level_l=level):
                reading = synthetic_reading(fuel_level_l=level)
                runway = fuel_ingestion.runway(reading)
                self.assertTrue(math.isfinite(runway['hours_to_reserve']))
                self.assertGreaterEqual(runway['hours_to_reserve'], 0.0)
                result = pilot_options.build_runway_options(reading)
                self.assert_finite_result(result, f'stock={level}')
                baseline = option(result, 'do_nothing')['hours_to_reserve']
                self.assertEqual(baseline, runway['hours_to_reserve'])
                self.assertEqual(result['options']['baseline']['hours_to_reserve'],
                                 runway['hours_to_reserve'])
                if previous_runway is not None:
                    self.assertGreaterEqual(runway['hours_to_reserve'],
                                            previous_runway)
                    self.assertGreaterEqual(baseline, previous_baseline)
                previous_runway = runway['hours_to_reserve']
                previous_baseline = baseline
                for entry in result['options']['items']:
                    if not entry['available']:
                        self.assertIsNone(entry['hours_to_reserve'])
                        self.assertIsNone(entry['hours_gained'])
                        continue
                    self.assertEqual(entry['status'], 'modelled')
                    self.assertTrue(math.isfinite(entry['hours_to_reserve']))
                    self.assertTrue(math.isfinite(entry['hours_gained']))
                    self.assertGreaterEqual(entry['hours_to_reserve'], 0.0)
                    self.assertGreaterEqual(entry['hours_gained'], 0.0)
                    if entry['id'] in previous_by_option:
                        self.assertGreaterEqual(
                            entry['hours_to_reserve'],
                            previous_by_option[entry['id']])
                    previous_by_option[entry['id']] = entry['hours_to_reserve']
        self.assertEqual(option(pilot_options.build_runway_options(
            synthetic_reading(fuel_level_l=500000.0)), 'do_nothing')
            ['hours_to_reserve'], 107.14)

    def test_higher_burn_never_increases_runway_hours(self):
        burns = [1.1e-303, 1e-300, 1e-100, 1e-12, 1.0, 100.0, 1000.0,
                 4200.0, 1e6, 1e12, 1e100, 1e308]
        previous_reserve = None
        previous_empty = None
        previous_baseline = None
        previous_by_option = {}
        for burn in burns:
            with self.subTest(burn_lph=burn):
                reading = synthetic_reading(burn_lph=burn)
                runway = fuel_ingestion.runway(reading)
                self.assertFalse(runway.get('unknown'), runway)
                self.assertTrue(math.isfinite(runway['hours_to_reserve']))
                self.assertTrue(math.isfinite(runway['hours_to_empty']))
                self.assertGreaterEqual(runway['hours_to_reserve'], 0.0)
                self.assertGreaterEqual(runway['hours_to_empty'], 0.0)
                result = pilot_options.build_runway_options(reading)
                self.assert_finite_result(result, f'burn={burn}')
                baseline = option(result, 'do_nothing')['hours_to_reserve']
                self.assertEqual(baseline, runway['hours_to_reserve'])
                if previous_reserve is not None:
                    self.assertLessEqual(runway['hours_to_reserve'],
                                         previous_reserve)
                    self.assertLessEqual(runway['hours_to_empty'],
                                         previous_empty)
                    self.assertLessEqual(baseline, previous_baseline)
                previous_reserve = runway['hours_to_reserve']
                previous_empty = runway['hours_to_empty']
                previous_baseline = baseline
                for entry in result['options']['items']:
                    if not entry['available']:
                        continue
                    self.assertEqual(entry['status'], 'modelled')
                    self.assertTrue(math.isfinite(entry['hours_to_reserve']))
                    self.assertTrue(math.isfinite(entry['hours_gained']))
                    self.assertGreaterEqual(entry['hours_to_reserve'], 0.0)
                    if entry['id'] in previous_by_option:
                        self.assertLessEqual(
                            entry['hours_to_reserve'],
                            previous_by_option[entry['id']]['hours_to_reserve'])
                    previous_by_option[entry['id']] = {
                        'hours_to_reserve': entry['hours_to_reserve']}

        # Zero/negative/missing/non-finite burn never invents a runway or options.
        for bad_burn in (0.0, -4200.0, None, float('nan'), float('inf')):
            with self.subTest(invalid_burn=bad_burn):
                result = pilot_options.build_runway_options(
                    synthetic_reading(burn_lph=bad_burn))
                self.assertTrue(result['options']['unknown'])
                self.assertEqual(result['options']['items'], [])
                self.assertNotIn('baseline', result['options'])
                self.assertTrue(result['headline'].startswith(
                    'Fuel runway unavailable from reading at '))
                self.assertIn('Options: none can be computed', result['headline'])
                json.dumps(result, allow_nan=False)

    def test_larger_confirmed_delivery_never_worsens_runway_or_options(self):
        quantities = [0.0, 1.0, 1000.0, 50000.0, 120000.0, 240000.0,
                      315000.0, 315001.0, 400000.0, 500000.0]
        previous_extension = None
        previous_baseline = None
        previous_by_option = {}
        for quantity in quantities:
            with self.subTest(delivery_l=quantity):
                reading = synthetic_reading(
                    next_delivery_at=DELIVERY_AT, next_delivery_l=quantity,
                    delivery_confirmed=True)
                runway = fuel_ingestion.runway(reading)
                self.assertFalse(runway.get('unknown'), runway)
                self.assertTrue(math.isfinite(runway['hours_to_reserve']))
                self.assertEqual(runway['hours_to_reserve'], 32.14)
                self.assertTrue(runway['assumptions']['confirmed_delivery_counted'])
                extension = runway['hours_to_reserve_with_confirmed_delivery']
                self.assertTrue(math.isfinite(extension))
                self.assertGreaterEqual(extension, runway['hours_to_reserve'])
                self.assertLessEqual(extension, 117.14)
                if previous_extension is not None:
                    self.assertGreaterEqual(extension, previous_extension)
                previous_extension = extension

                result = pilot_options.build_runway_options(
                    reading, parameters={'delivery_advance_hours': 0.0})
                self.assert_finite_result(result, f'delivery={quantity}')
                baseline = option(result, 'do_nothing')['hours_to_reserve']
                self.assertEqual(baseline, 32.14)
                if previous_baseline is not None:
                    self.assertGreaterEqual(baseline, previous_baseline)
                previous_baseline = baseline
                self.assertTrue(result['headline'].startswith(
                    '32.1 hours of fuel left before reserve'))
                bring = option(result, 'bring_delivery_forward')
                self.assertTrue(bring['available'])
                self.assertEqual(bring['delivery_litres'], min(quantity, 500000.0))
                self.assertGreaterEqual(bring['hours_to_reserve'], 32.14)
                self.assertLessEqual(bring['hours_to_reserve'], 117.14)
                combined = option(result, 'combined_delivery_and_burn_reduction')
                self.assertTrue(combined['available'])
                self.assertGreaterEqual(combined['hours_to_reserve'], 40.18)
                self.assertLessEqual(combined['hours_to_reserve'], 143.93)
                for entry in result['options']['items']:
                    if not entry['available']:
                        continue
                    self.assertEqual(entry['status'], 'modelled')
                    self.assertTrue(math.isfinite(entry['hours_to_reserve']))
                    self.assertTrue(math.isfinite(entry['hours_gained']))
                    if entry['id'] in previous_by_option:
                        self.assertGreaterEqual(
                            entry['hours_to_reserve'],
                            previous_by_option[entry['id']]['hours_to_reserve'])
                        self.assertGreaterEqual(
                            entry['hours_gained'],
                            previous_by_option[entry['id']]['hours_gained'])
                    previous_by_option[entry['id']] = {
                        'hours_to_reserve': entry['hours_to_reserve'],
                        'hours_gained': entry['hours_gained'],
                    }
        # Capacity cap: quantities beyond headroom do not exceed full-tank runway.
        self.assertEqual(option(pilot_options.build_runway_options(
            synthetic_reading(next_delivery_at=DELIVERY_AT,
                              next_delivery_l=500000.0,
                              delivery_confirmed=True),
            parameters={'delivery_advance_hours': 0.0}),
            'bring_delivery_forward')['hours_to_reserve'], 117.14)

    def test_higher_reserve_threshold_never_increases_usable_runway(self):
        reserves = [0.0, 1.0, 25000.0, 50000.0, 75000.0, 100000.0,
                    142999.0, 143000.0, 150000.0, 184999.0, 185000.0,
                    185001.0, 300000.0, 499999.0]
        for with_delivery in (False, True):
            previous_baseline = None
            previous_effective = None
            previous_by_option = {}
            for reserve in reserves:
                overrides = {'reserve_l': reserve}
                if with_delivery:
                    overrides.update({
                        'next_delivery_at': DELIVERY_AT,
                        'next_delivery_l': 120000.0,
                        'delivery_confirmed': True,
                    })
                reading = synthetic_reading(**overrides)
                label = f'reserve={reserve} delivery={with_delivery}'
                with self.subTest(label):
                    runway = fuel_ingestion.runway(reading)
                    self.assertFalse(runway.get('unknown'), runway)
                    self.assertTrue(math.isfinite(runway['hours_to_reserve']))
                    self.assertGreaterEqual(runway['hours_to_reserve'], 0.0)
                    result = pilot_options.build_runway_options(reading)
                    self.assert_finite_result(result, label)
                    baseline = option(result, 'do_nothing')['hours_to_reserve']
                    self.assertEqual(baseline, runway['hours_to_reserve'])
                    effective = runway.get(
                        'hours_to_reserve_with_confirmed_delivery',
                        runway['hours_to_reserve'])
                    self.assertTrue(math.isfinite(effective))
                    self.assertGreaterEqual(effective, 0.0)
                    if previous_baseline is not None:
                        self.assertLessEqual(baseline, previous_baseline)
                        self.assertLessEqual(effective, previous_effective)
                    previous_baseline = baseline
                    previous_effective = effective
                    for entry in result['options']['items']:
                        if not entry['available']:
                            self.assertIsNone(entry['hours_to_reserve'])
                            self.assertIsNone(entry['hours_gained'])
                            continue
                        self.assertEqual(entry['status'], 'modelled')
                        self.assertTrue(math.isfinite(entry['hours_to_reserve']))
                        self.assertTrue(math.isfinite(entry['hours_gained']))
                        self.assertGreaterEqual(entry['hours_to_reserve'], 0.0)
                        self.assertGreaterEqual(entry['hours_gained'], 0.0)
                        if entry['id'] in previous_by_option:
                            self.assertLessEqual(
                                entry['hours_to_reserve'],
                                previous_by_option[entry['id']])
                        previous_by_option[entry['id']] = entry['hours_to_reserve']


if __name__ == '__main__':
    unittest.main()

"""A75 invariants proof for the deterministic pilot options engine.

Synthetic fixtures only (labelled synthetic test data; not customer data).
Audits the existing `pilot_options.build_runway_options` invariants:
- hours gained is monotonic in top-up litres and burn-reduction percent;
- the combined delivery + burn-reduction option is never below either single
  component option's hours gained;
- a modelled option's reserve-breach time never moves earlier than baseline;
- repeated calls with the same input are byte-identical;
- headline hours match the baseline (do-nothing) option and existing runway.

Local pure-function tests only; no network, deployment, secrets, spend,
signups, provider calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
import json
import unittest

from corridor_lifeline import fuel_ingestion, pilot_options

MEASURED = '2026-12-20T06:00:00+08:00'
MEASURED_UTC = datetime(2026, 12, 19, 22, 0, 0, tzinfo=timezone.utc)


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'synthetic-invariant-site',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
        'next_delivery_at': (MEASURED_UTC + timedelta(hours=20)).isoformat(),
        'next_delivery_l': 120000.0,
        'delivery_confirmed': True,
    }
    reading.update(overrides)
    return reading


def build(reading=None, parameters=None, *, stale=False, future_clock_skew=False):
    return pilot_options.build_runway_options(
        synthetic_reading() if reading is None else reading,
        stale=stale, future_clock_skew=future_clock_skew, parameters=parameters)


def get_option(result, option_id):
    for entry in result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotOptionsInvariantTests(unittest.TestCase):
    def test_hours_gained_is_monotonic_in_topup_litres(self):
        # Above reserve, from 1 L up to the exact tank headroom (315000 L).
        reading = synthetic_reading()
        baseline = (reading['fuel_level_l'] - reading['reserve_l']) / reading['burn_lph']
        headroom = reading['tank_capacity_l'] - reading['fuel_level_l']
        litres_grid = [1.0, 100.0, 1000.0, 10000.0, 50000.0, 100000.0,
                       200000.0, 315000.0]
        self.assertEqual(litres_grid[-1], headroom)
        previous_gain = None
        previous_hours = None
        for litres in litres_grid:
            with self.subTest(litres=litres):
                result = build(reading, {
                    'topup_litres': litres, 'topup_litres_supplied': True})
                option = get_option(result, 'emergency_topup')
                self.assertTrue(option['available'])
                self.assertEqual(option['status'], 'modelled')
                expected_hours = round(
                    max(0.0, (reading['fuel_level_l'] + litres - reading['reserve_l'])
                        / reading['burn_lph']), 2)
                expected_gain = round(
                    max(0.0, (reading['fuel_level_l'] + litres - reading['reserve_l'])
                        / reading['burn_lph']) - baseline, 2)
                self.assertEqual(option['hours_to_reserve'], expected_hours)
                self.assertEqual(option['hours_gained'], expected_gain)
                if previous_gain is not None:
                    self.assertGreaterEqual(option['hours_gained'], previous_gain)
                    self.assertGreaterEqual(option['hours_to_reserve'], previous_hours)
                previous_gain = option['hours_gained']
                previous_hours = option['hours_to_reserve']

        # Below reserve: top-up gains stay monotonic across the reserve threshold
        # and plateau once tank headroom is filled.
        low = synthetic_reading(
            tank_capacity_l=100000.0, fuel_level_l=40000.0,
            reserve_l=50000.0, burn_lph=1000.0,
            next_delivery_at=None, next_delivery_l=None,
            delivery_confirmed=False)
        previous = None
        for litres in [1.0, 5000.0, 9999.0, 10000.0, 10001.0, 11000.0,
                       30000.0, 60000.0]:
            with self.subTest(below_reserve_litres=litres):
                option = get_option(build(low, {
                    'topup_litres': litres, 'topup_litres_supplied': True}),
                    'emergency_topup')
                self.assertTrue(option['available'])
                self.assertGreaterEqual(option['hours_gained'], 0.0)
                if previous is not None:
                    self.assertGreaterEqual(option['hours_gained'], previous)
                previous = option['hours_gained']

    def test_hours_gained_is_monotonic_in_burn_reduction_pct(self):
        parameters_grid = [1.0, 5.0, 10.0, 20.0, 35.0, 50.0, 75.0, 90.0]
        reading = synthetic_reading()
        baseline = (reading['fuel_level_l'] - reading['reserve_l']) / reading['burn_lph']

        previous_gain = None
        previous_combined = None
        for pct in parameters_grid:
            with self.subTest(pct=pct):
                reduced_burn = reading['burn_lph'] * (1.0 - pct / 100.0)
                expected_gain = round(
                    (reading['fuel_level_l'] - reading['reserve_l']) / reduced_burn
                    - baseline, 2)
                result = build(reading, {'burn_reduction_pct': pct})
                option = get_option(result, 'reduce_burn')
                self.assertTrue(option['available'])
                self.assertEqual(option['hours_gained'], expected_gain)
                if previous_gain is not None:
                    self.assertGreaterEqual(option['hours_gained'], previous_gain)
                previous_gain = option['hours_gained']
                # Combined option with a delivery also never falls as curtailment deepens.
                combined = get_option(result, 'combined_delivery_and_burn_reduction')
                self.assertTrue(combined['available'])
                if previous_combined is not None:
                    self.assertGreaterEqual(combined['hours_gained'], previous_combined)
                previous_combined = combined['hours_gained']

        # Below reserve there is no reserve headroom, so reduction stays at 0 h gained.
        low = synthetic_reading(fuel_level_l=40000.0)
        gains = [get_option(build(low, {'burn_reduction_pct': pct}), 'reduce_burn')
                 ['hours_gained'] for pct in parameters_grid]
        self.assertEqual(gains, [0.0] * len(parameters_grid))
        self.assertEqual(gains, sorted(gains))

    def test_combined_option_is_never_below_each_single_component_gain(self):
        readings = {
            'standard_confirmed': synthetic_reading(),
            'standard_unconfirmed': synthetic_reading(delivery_confirmed=False),
            'tight_capacity': synthetic_reading(
                tank_capacity_l=200000.0, fuel_level_l=185000.0,
                next_delivery_at=(MEASURED_UTC + timedelta(hours=10)).isoformat(),
                next_delivery_l=100000.0),
            'late_delivery': synthetic_reading(
                next_delivery_at=(MEASURED_UTC + timedelta(hours=100)).isoformat()),
            'zero_quantity_delivery': synthetic_reading(next_delivery_l=0.0),
            'near_reserve': synthetic_reading(
                fuel_level_l=50100.0,
                next_delivery_at=(MEASURED_UTC + timedelta(hours=20)).isoformat(),
                next_delivery_l=120000.0),
        }
        checked = 0
        for name, reading in readings.items():
            for advance in (0.0, 4.0, 12.0, 36.0, 100.0):
                for pct in (1.0, 20.0, 50.0, 90.0):
                    with self.subTest(reading=name, advance=advance, pct=pct):
                        result = build(reading, {
                            'delivery_advance_hours': advance,
                            'burn_reduction_pct': pct})
                        bring = get_option(result, 'bring_delivery_forward')
                        reduce_burn = get_option(result, 'reduce_burn')
                        combined = get_option(
                            result, 'combined_delivery_and_burn_reduction')
                        self.assertTrue(bring['available'])
                        self.assertTrue(reduce_burn['available'])
                        self.assertTrue(combined['available'])
                        self.assertGreaterEqual(
                            combined['hours_gained'], bring['hours_gained'])
                        self.assertGreaterEqual(
                            combined['hours_gained'], reduce_burn['hours_gained'])
                        self.assertGreaterEqual(
                            combined['hours_to_reserve'], bring['hours_to_reserve'])
                        self.assertGreaterEqual(
                            combined['hours_to_reserve'],
                            reduce_burn['hours_to_reserve'])
                        checked += 1
        self.assertEqual(checked, 6 * 5 * 4)

    def test_valid_option_breach_time_never_moves_earlier_than_baseline(self):
        readings = [
            synthetic_reading(),
            synthetic_reading(delivery_confirmed=False),
            synthetic_reading(tank_capacity_l=200000.0, fuel_level_l=185000.0,
                              next_delivery_at=(MEASURED_UTC + timedelta(hours=10)).isoformat(),
                              next_delivery_l=100000.0),
            synthetic_reading(next_delivery_at=(MEASURED_UTC + timedelta(hours=100)).isoformat()),
            synthetic_reading(next_delivery_l=0.0),
            synthetic_reading(next_delivery_at=None, next_delivery_l=None,
                              delivery_confirmed=False),
            synthetic_reading(fuel_level_l=40000.0),
            synthetic_reading(fuel_level_l=50000.0),
            synthetic_reading(fuel_level_l=49999.0),
        ]
        parameter_sets = [
            None,
            {'delivery_advance_hours': 0.0, 'safety_buffer_hours': 0.0,
             'burn_reduction_pct': 1.0, 'target_runway_hours': 1.0},
            {'delivery_advance_hours': 4.0, 'safety_buffer_hours': 12.0,
             'topup_litres': 50000.0, 'topup_litres_supplied': True,
             'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0},
            {'delivery_advance_hours': 720.0, 'safety_buffer_hours': 168.0,
             'topup_litres': 400000.0, 'topup_litres_supplied': True,
             'burn_reduction_pct': 50.0, 'target_runway_hours': 48.0},
        ]
        checked_options = 0
        for index, reading in enumerate(readings):
            for stale, future in ((False, False), (True, False), (False, True)):
                for parameters in parameter_sets:
                    with self.subTest(reading=index, stale=stale, future=future,
                                      parameters=parameters):
                        result = build(reading, parameters, stale=stale,
                                       future_clock_skew=future)
                        self.assertFalse(result['options']['unknown'], result['headline'])
                        baseline_info = result['options']['baseline']
                        baseline_hours = baseline_info['hours_to_reserve']
                        baseline_breach = datetime.fromisoformat(
                            baseline_info['reserve_breach_at'].replace('Z', '+00:00'))
                        for option in result['options']['items']:
                            if option['available'] and option['hours_to_reserve'] is not None:
                                self.assertEqual(option['status'], 'modelled')
                                self.assertGreaterEqual(option['hours_gained'], 0.0)
                                self.assertGreaterEqual(
                                    option['hours_to_reserve'], baseline_hours)
                                breach = datetime.fromisoformat(
                                    option['new_reserve_breach_at'].replace('Z', '+00:00'))
                                self.assertGreaterEqual(breach, baseline_breach)
                                if option['id'] == 'do_nothing':
                                    self.assertEqual(
                                        option['hours_to_reserve'], baseline_hours)
                                    self.assertEqual(option['hours_gained'], 0.0)
                                    self.assertEqual(option['new_reserve_breach_at'],
                                                     baseline_info['reserve_breach_at'])
                                checked_options += 1
                            else:
                                self.assertFalse(option['available'])
                                self.assertIsNone(option['hours_to_reserve'])
                                self.assertIsNone(option['hours_gained'])
                                self.assertIsNone(option['new_reserve_breach_at'])
        self.assertGreater(checked_options, 0)

    def test_repeat_calls_are_deterministic_and_input_is_not_mutated(self):
        cases = [
            (synthetic_reading(), None, False, False),
            (synthetic_reading(), {
                'delivery_advance_hours': 4.0, 'safety_buffer_hours': 8.0,
                'topup_litres': 50000.0, 'topup_litres_supplied': True,
                'target_runway_hours': 60.0, 'burn_reduction_pct': 25.0},
             False, False),
            (synthetic_reading(delivery_confirmed=False), None, True, False),
            (synthetic_reading(fuel_level_l=40000.0), None, False, True),
            (synthetic_reading(next_delivery_at=None, next_delivery_l=None,
                               delivery_confirmed=False), None, False, False),
            (synthetic_reading(burn_lph=0.0), None, False, False),
        ]
        for index, (reading, parameters, stale, future) in enumerate(cases):
            with self.subTest(case=index):
                snapshot = json.loads(json.dumps(reading))
                outputs = [
                    json.dumps(build(reading, parameters, stale=stale,
                                     future_clock_skew=future),
                               sort_keys=True, allow_nan=False, ensure_ascii=False)
                    for _ in range(4)
                ]
                self.assertEqual(len(set(outputs)), 1)
                self.assertEqual(reading, snapshot)
                # Query-parsed parameters produce the same result as direct values.
                if parameters and 'topup_litres' in parameters:
                    query = {'topup_litres': ['50000'],
                             'delivery_advance_hours': ['4'],
                             'safety_buffer_hours': ['8'],
                             'target_runway_hours': ['60'],
                             'burn_reduction_pct': ['25']}
                    parsed = pilot_options.parse_options_query(query)
                    from_query = json.dumps(
                        build(reading, parsed, stale=stale, future_clock_skew=future),
                        sort_keys=True, allow_nan=False, ensure_ascii=False)
                    self.assertEqual(from_query, outputs[0])

    def test_headline_hours_match_baseline_option_and_runway(self):
        readings = [
            synthetic_reading(),
            synthetic_reading(fuel_level_l=150000.0, burn_lph=10000.0),
            synthetic_reading(fuel_level_l=100000.0, reserve_l=50000.0,
                              burn_lph=3000.0),
            synthetic_reading(fuel_level_l=50042.0, reserve_l=50000.0,
                              burn_lph=1000.0),
            synthetic_reading(fuel_level_l=40000.0),
            synthetic_reading(fuel_level_l=50000.0),
        ]
        for index, reading in enumerate(readings):
            for stale, future in ((False, False), (True, False), (False, True)):
                with self.subTest(reading=index, stale=stale, future=future):
                    result = build(reading, None, stale=stale,
                                   future_clock_skew=future)
                    baseline_option = get_option(result, 'do_nothing')
                    baseline_info = result['options']['baseline']
                    runway = fuel_ingestion.runway(reading)
                    self.assertEqual(baseline_option['hours_to_reserve'],
                                     baseline_info['hours_to_reserve'])
                    self.assertEqual(baseline_option['hours_to_reserve'],
                                     runway['hours_to_reserve'])
                    hours_text = f"{baseline_option['hours_to_reserve']:.1f}"
                    headline = result['headline']
                    if baseline_info['already_below_reserve']:
                        self.assertTrue(headline.startswith(
                            f'Fuel is at or below reserve (0.0 hours of fuel left before '
                            f'reserve) from reading at {MEASURED}'))
                        self.assertIn('at or below reserve at measurement (0.0 h to reserve)',
                                      headline)
                    else:
                        self.assertTrue(headline.startswith(
                            f'{hours_text} hours of fuel left before reserve '
                            f'(from reading at {MEASURED}'))
                        self.assertIn(
                            f'do nothing: reserve breach in {hours_text} h from measurement',
                            headline)
                    self.assertIn('Options: ', headline)
                    if future:
                        self.assertIn('reading timestamp is in the future — verify the timestamp',
                                      headline)
                    elif stale:
                        self.assertIn('stale reading (>24 h old) — verify or add a newer reading',
                                      headline)
                    self.assertIn('cost/feasibility not modelled — operator to confirm',
                                  json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()

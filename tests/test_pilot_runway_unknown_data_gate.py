"""A470 pilot-gate proof: ingestion/runway unknown-data honesty boundaries.

Audit of existing coverage before writing this gate file (2026-12-22):
- ``tests/test_pilot_runway_unknown_data.py`` (A128) already proves pure
  missing/nonfinite burn/level/reserve unknown runway/options, missing-tank
  baseline + options capacity-needed, partial/nonfinite delivery unknown,
  stale+unknown pure and corrupt stored HTTP rows; ``tests/test_pilot_runway_
  edge_case_hardening.py`` (A294) covers zero/empty/extreme boundaries and
  scale invariance; ``tests/test_ingestion_runway_integrity.py``/``tests/
  test_fuel_ingestion.py`` cover core validation/runway/delivery boundaries;
  ``tests/test_pilot_reserve_threshold.py`` (A99) covers HTTP reserve
  boundaries/top-up urgency; ``tests/test_pilot_bulk_import_atomicity.py``/
  ``tests/test_pilot_csv_row_errors.py`` cover mixed batch atomicity;
  ``tests/test_pilot_runway_freshness.py``/``tests/test_pilot_runway_stale_
  data.py`` cover stale/future flags. No production module is edited here.
- This new gate file does not duplicate a production capability; it composes
  the existing pure ingestion/runway/options functions and the existing
  loopback MiningService routes to lock the pilot-gate failure contract:
  missing/stale/conflicting fuel and consumption inputs never invent numeric
  runway/options values, ingestion conflicts/future timestamps write no rows,
  and exact reserve threshold boundaries stay deterministic and finite.

Synthetic fixtures/temp SQLite/loopback only; no real deployment, provider
calls, secrets, email, package installs or buyer contact. **NOT YET READY FOR
PILOTS** retained.

Production observation recorded in A470 DONE (not edited per scope): a caller
supplying ``delivery_confirmed='yes'`` with both delivery timestamp/quantity
blank is accepted by ``fuel_ingestion.validate_reading`` and normalized to
``delivery_confirmed=False`` with a numeric baseline runway (no delivery
numbers invented, but the conflicting affirmative flag is silently dropped);
direct ``fuel_ingestion.runway`` on that raw mapping returns unknown. This
file accepts either rejection or conservative normalization for that edge
while asserting no confirmed-delivery projection is invented.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
import math
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion, pilot_options
from corridor_lifeline.mining_server import MiningService

TOKEN = 'g' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a470-gate@example.invalid'
MEASURED = '2026-12-20T06:00:00+08:00'
DELIVERY_AT = '2026-12-20T16:00:00+08:00'
DELIVERY_BREACH_AT = '2026-12-21T12:00:00+08:00'
STALE_MEASURED = '2026-12-10T06:00:00+08:00'
SECRET_MARKER = 'SYNTHETIC-A470-MARKER-8c1'

ROW = {
    'site_id': 'synthetic-a470-site',
    'measured_at': MEASURED,
    'tank_capacity_l': '500000',
    'fuel_level_l': '185000',
    'burn_lph': '4200',
    'reserve_l': '50000',
}


def raw_reading(**overrides):
    value = {
        'site_id': 'synthetic-a470-raw',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
    }
    value.update(overrides)
    return value


def option(result, option_id):
    for entry in result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


def assert_finite_json(test, value, path='root'):
    text = json.dumps(value, allow_nan=False, ensure_ascii=False)
    test.assertNotIn('NaN', text)
    test.assertNotIn('Infinity', text)

    def walk(item, where):
        if isinstance(item, bool) or item is None or isinstance(item, str):
            return
        if isinstance(item, (int, float)):
            test.assertTrue(math.isfinite(item), f'{where}={item!r}')
            return
        if isinstance(item, list):
            for index, child in enumerate(item):
                walk(child, f'{where}[{index}]')
            return
        if isinstance(item, dict):
            for key, child in item.items():
                walk(child, f'{where}.{key}')
            return
        test.fail(f'unexpected JSON type {type(item)!r} at {where}')

    walk(value, path)


def collect_hour_values(value, path='root'):
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('hours_to_reserve', 'hours_to_empty', 'hours_gained',
                       'hours_to_reserve_with_confirmed_delivery',
                       'runway_days_projection', 'runway_days_lower',
                       'runway_days_upper', 'runway_hours_projection'):
                found.append((f'{path}.{key}', item))
            found.extend(collect_hour_values(item, f'{path}.{key}'))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(collect_hour_values(item, f'{path}[{index}]'))
    return found


class GateBase(unittest.TestCase):
    def assert_unknown_runway(self, result, label=''):
        self.assertIsInstance(result, dict, label)
        self.assertTrue(result.get('unknown'), (label, result))
        self.assertIsNone(result['hours_to_reserve'], label)
        self.assertIsNone(result['hours_to_empty'], label)
        self.assertIsNone(result['already_below_reserve'], label)
        self.assertIsInstance(result.get('reason'), str, label)
        self.assertTrue(result['reason'], label)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         result, label)
        assumptions = result['assumptions']
        self.assertIs(assumptions['confirmed_delivery_counted'], False,
                      label)
        for field in ('fuel_level_l', 'burn_lph', 'reserve_l'):
            value = assumptions[field]
            self.assertTrue(value is None or (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)), (label, field, value))
        assert_finite_json(self, result, label)

    def assert_unknown_options(self, result, label=''):
        options = result['options']
        self.assertTrue(options['unknown'], (label, result))
        self.assertEqual(options['items'], [], label)
        self.assertNotIn('baseline', options, label)
        self.assertTrue(options.get('reason'), label)
        self.assertIn('Options: none can be computed', result['headline'],
                      label)
        non_null = [(path, value) for path, value
                    in collect_hour_values(result) if value is not None]
        self.assertEqual(non_null, [], (label, non_null))
        assert_finite_json(self, result, label)


class IngestionValidationGateTests(GateBase):
    def test_missing_invalid_conflicting_inputs_rejected_without_numbers(self):
        cases = (
            ('missing_site', {'site_id': ''}, 'site_id'),
            ('missing_measured', {'measured_at': ''}, 'measured_at'),
            ('naive_measured', {'measured_at': '2026-12-20T06:00:00'},
             'timezone'),
            ('bad_measured', {'measured_at': 'not-a-timestamp'},
             'measured_at'),
            ('missing_capacity', {'tank_capacity_l': ''},
             'tank_capacity_l'),
            ('missing_level', {'fuel_level_l': ''}, 'fuel_level_l'),
            ('missing_burn', {'burn_lph': ''}, 'burn_lph'),
            ('missing_reserve', {'reserve_l': ''}, 'reserve_l'),
            ('zero_burn', {'burn_lph': '0'}, 'burn_lph must be positive'),
            ('negative_burn', {'burn_lph': '-4200'},
             'burn_lph must be positive'),
            ('nan_burn', {'burn_lph': 'nan'}, 'burn_lph'),
            ('inf_burn', {'burn_lph': 'inf'}, 'burn_lph'),
            ('text_burn', {'burn_lph': 'secret-burn-value'}, 'burn_lph'),
            ('negative_level', {'fuel_level_l': '-1'},
             'fuel_level_l must be zero or more'),
            ('nan_level', {'fuel_level_l': 'nan'}, 'fuel_level_l'),
            ('text_level', {'fuel_level_l': 'lots'}, 'fuel_level_l'),
            ('level_above_cap', {'fuel_level_l': '500001'},
             'fuel_level_l cannot be more than tank_capacity_l'),
            ('zero_capacity', {'tank_capacity_l': '0'},
             'tank_capacity_l must be positive'),
            ('negative_capacity', {'tank_capacity_l': '-1'},
             'tank_capacity_l must be positive'),
            ('reserve_at_cap', {'reserve_l': '500000'},
             'reserve_l must be less than tank_capacity_l'),
            ('reserve_above_cap', {'reserve_l': '500001'},
             'reserve_l must be less than tank_capacity_l'),
            ('negative_reserve', {'reserve_l': '-1'},
             'reserve_l must be zero or more'),
            ('nan_reserve', {'reserve_l': 'nan'}, 'reserve_l'),
            ('partial_delivery_ts_only',
             {'next_delivery_at': DELIVERY_AT,
              'delivery_confirmed': 'yes'},
             'next_delivery_at and next_delivery_l must be given together'),
            ('partial_delivery_qty_only',
             {'next_delivery_l': '120000', 'delivery_confirmed': 'yes'},
             'next_delivery_at and next_delivery_l must be given together'),
            ('delivery_before_measured',
             {'next_delivery_at': '2026-12-19T16:00:00+08:00',
              'next_delivery_l': '120000', 'delivery_confirmed': 'yes'},
             'next_delivery_at is before measured_at'),
            ('delivery_negative',
             {'next_delivery_at': DELIVERY_AT, 'next_delivery_l': '-1',
              'delivery_confirmed': 'yes'},
             'next_delivery_l must be zero or more'),
            ('delivery_nan',
             {'next_delivery_at': DELIVERY_AT, 'next_delivery_l': 'nan',
              'delivery_confirmed': 'yes'},
             'next_delivery_l'),
            ('delivery_text',
             {'next_delivery_at': DELIVERY_AT,
              'next_delivery_l': 'secret-qty', 'delivery_confirmed': 'yes'},
             'next_delivery_l'),
            ('bad_confirmed',
             {'next_delivery_at': DELIVERY_AT, 'next_delivery_l': '120000',
              'delivery_confirmed': 'maybe'},
             'delivery_confirmed must be yes or no'),
        )
        for label, overrides, expected_fragment in cases:
            with self.subTest(case=label):
                reading, errors = fuel_ingestion.validate_reading(
                    {**ROW, **overrides})
                self.assertIsNone(reading, (label, reading))
                self.assertIsInstance(errors, list, label)
                self.assertTrue(errors, label)
                joined = ' | '.join(errors)
                self.assertIn(expected_fragment, joined, label)
                self.assertLess(len(repr(errors)), 800, label)
                for marker in (SECRET_MARKER, 'secret-burn-value',
                               'secret-qty'):
                    self.assertNotIn(marker, joined, label)
                assert_finite_json(self, errors, f'{label}.errors')

        # CSV mixed valid + conflicting rows: only valid reading returned,
        # invalid rows carry row-level field errors and no invented values.
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
        good_row = ','.join([
            'synthetic-valid', MEASURED, '500000', '185000', '4200',
            '50000', '', '', ''])
        bad_burn = ','.join([
            'synthetic-bad-burn', MEASURED, '500000', '185000', '0',
            '50000', '', '', ''])
        bad_level = ','.join([
            'synthetic-bad-level', MEASURED, '500000', '600000', '4200',
            '50000', '', '', ''])
        missing_burn = ','.join([
            'synthetic-missing-burn', MEASURED, '500000', '185000', '',
            '50000', '', '', ''])
        text = '\n'.join([header, good_row, bad_burn, bad_level,
                          missing_burn]) + '\n'
        readings, row_errors = fuel_ingestion.parse_csv(text)
        self.assertEqual(len(readings), 1)
        self.assertEqual(readings[0]['site_id'], 'synthetic-valid')
        self.assertEqual(readings[0]['runway']['hours_to_reserve'], 32.14)
        self.assertEqual([error['row'] for error in row_errors], [3, 4, 5])
        self.assertIn('burn_lph must be positive',
                      ' '.join(row_errors[0]['errors']))
        self.assertIn('fuel_level_l cannot be more than tank_capacity_l',
                      ' '.join(row_errors[1]['errors']))
        self.assertIn('burn_lph is missing',
                      ' '.join(row_errors[2]['errors']))
        self.assertEqual(len(row_errors), 3)
        assert_finite_json(self, {'readings': readings,
                                  'row_errors': row_errors}, 'csv')

    def test_confirmed_flag_without_delivery_fields_observation(self):
        # Production observation (A470 DONE): validate_reading normalizes a
        # bare delivery_confirmed=yes/no delivery fields to False and keeps
        # numeric baseline; it never invents confirmed-delivery numbers.
        raw = {**ROW, 'delivery_confirmed': 'yes'}
        reading, errors = fuel_ingestion.validate_reading(raw)
        if reading is None:
            self.assertTrue(errors)
        else:
            self.assertIs(reading['delivery_confirmed'], False)
            self.assertNotIn(
                'hours_to_reserve_with_confirmed_delivery', reading['runway'])
            self.assertIs(
                reading['runway']['assumptions']['confirmed_delivery_counted'],
                False)
            self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
            assert_finite_json(self, reading, 'normalized-reading')
        # Direct raw runway treats the affirmative flag as unknown and never
        # invents a delivery timestamp, quantity or extension.
        direct = fuel_ingestion.runway(
            raw_reading(delivery_confirmed=True))
        self.assert_unknown_runway(direct, 'direct-bare-confirmed')
        result = pilot_options.build_runway_options(
            raw_reading(delivery_confirmed=True))
        self.assert_unknown_options(result, 'direct-bare-confirmed-options')


class PureUnknownDataGateTests(GateBase):
    def test_direct_missing_conflicting_fuel_consumption_inputs_unknown(self):
        cases = (
            ('missing_burn_key', {'burn_lph': '__DELETE__'}),
            ('burn_none', {'burn_lph': None}),
            ('burn_zero', {'burn_lph': 0.0}),
            ('burn_negative', {'burn_lph': -10.0}),
            ('burn_nan', {'burn_lph': float('nan')}),
            ('burn_inf', {'burn_lph': float('inf')}),
            ('burn_text', {'burn_lph': '4200'}),
            ('burn_bool', {'burn_lph': True}),
            ('missing_level_key', {'fuel_level_l': '__DELETE__'}),
            ('level_none', {'fuel_level_l': None}),
            ('level_negative', {'fuel_level_l': -1.0}),
            ('level_nan', {'fuel_level_l': float('nan')}),
            ('level_inf', {'fuel_level_l': float('inf')}),
            ('level_text', {'fuel_level_l': '185000'}),
            ('missing_reserve_key', {'reserve_l': '__DELETE__'}),
            ('reserve_none', {'reserve_l': None}),
            ('reserve_negative', {'reserve_l': -1.0}),
            ('reserve_nan', {'reserve_l': float('nan')}),
            ('reserve_inf', {'reserve_l': float('-inf')}),
            ('missing_measured', {'measured_at': None}),
            ('naive_measured', {'measured_at': '2026-12-20T06:00:00'}),
            ('bad_measured', {'measured_at': 'bad'}),
            ('level_above_cap', {'fuel_level_l': 600000.0}),
            ('reserve_at_cap', {'reserve_l': 500000.0}),
            ('reserve_above_cap', {'reserve_l': 500001.0}),
            ('capacity_zero', {'tank_capacity_l': 0.0}),
            ('capacity_negative', {'tank_capacity_l': -1.0}),
            ('confirmed_missing_both',
             {'delivery_confirmed': True}),
            ('confirmed_missing_timestamp',
             {'delivery_confirmed': True, 'next_delivery_l': 120000.0}),
            ('confirmed_missing_quantity',
             {'delivery_confirmed': True, 'next_delivery_at': DELIVERY_AT}),
            ('confirmed_negative_quantity',
             {'delivery_confirmed': True, 'next_delivery_at': DELIVERY_AT,
              'next_delivery_l': -1.0}),
            ('confirmed_nan_quantity',
             {'delivery_confirmed': True, 'next_delivery_at': DELIVERY_AT,
              'next_delivery_l': float('nan')}),
            ('confirmed_bad_timestamp',
             {'delivery_confirmed': True,
              'next_delivery_at': 'not-a-timestamp',
              'next_delivery_l': 120000.0}),
            ('confirmed_before_measured',
             {'delivery_confirmed': 'yes',
              'next_delivery_at': '2026-12-19T16:00:00+08:00',
              'next_delivery_l': 120000.0}),
            ('confirmed_invalid_flag',
             {'delivery_confirmed': 'maybe'}),
            ('confirmed_missing_capacity',
             {'tank_capacity_l': None, 'delivery_confirmed': True,
              'next_delivery_at': DELIVERY_AT,
              'next_delivery_l': 120000.0}),
        )
        for label, overrides in cases:
            with self.subTest(case=label):
                reading = raw_reading(**overrides)
                for key, value in list(overrides.items()):
                    if value == '__DELETE__':
                        reading.pop(key, None)
                snapshot = copy.deepcopy(reading)
                runway = fuel_ingestion.runway(reading)
                self.assert_unknown_runway(runway, label)
                first = pilot_options.build_runway_options(reading)
                second = pilot_options.build_runway_options(reading)
                self.assert_unknown_options(first, label)
                self.assertEqual(
                    json.dumps(first, sort_keys=True, allow_nan=False),
                    json.dumps(second, sort_keys=True, allow_nan=False),
                    label)
                self.assertEqual(reading, snapshot, label)

    def test_stale_and_future_flags_never_hide_unknown_or_invent_numbers(self):
        stale = raw_reading(measured_at=STALE_MEASURED)
        stale_snapshot = copy.deepcopy(stale)
        runway = fuel_ingestion.runway(stale)
        self.assertFalse(runway.get('unknown', False))
        self.assertEqual(runway['hours_to_reserve'], 32.14)
        self.assertEqual(runway['hours_to_empty'], 44.05)
        self.assertFalse(runway['already_below_reserve'])
        self.assertFalse(
            runway['assumptions']['confirmed_delivery_counted'])
        assert_finite_json(self, runway, 'stale-runway')
        self.assertEqual(fuel_ingestion.runway(stale), runway)

        stale_options = pilot_options.build_runway_options(
            stale, stale=True, future_clock_skew=False)
        self.assertFalse(stale_options['options']['unknown'],
                         stale_options)
        self.assertEqual(stale_options['options']['baseline']
                         ['hours_to_reserve'], 32.14)
        self.assertTrue(stale_options['options']['reading']['stale'])
        self.assertFalse(
            stale_options['options']['reading']['future_clock_skew'])
        self.assertIn('stale', stale_options['headline'].lower())
        assert_finite_json(self, stale_options, 'stale-options')
        self.assertEqual(stale, stale_snapshot)

        # Stale/future flags never turn missing/conflicting data into numbers.
        stale_missing = raw_reading(measured_at=STALE_MEASURED,
                                    burn_lph=None)
        stale_missing_runway = fuel_ingestion.runway(stale_missing)
        self.assert_unknown_runway(stale_missing_runway, 'stale-missing')
        stale_missing_options = pilot_options.build_runway_options(
            stale_missing, stale=True, future_clock_skew=False)
        self.assert_unknown_options(stale_missing_options, 'stale-missing')
        self.assertTrue(
            stale_missing_options['options']['reading']['stale'])
        self.assertFalse(
            stale_missing_options['options']['reading']['future_clock_skew'])

        future_conflict = raw_reading(
            measured_at='2026-12-20T06:00:00+08:00', burn_lph=0.0)
        future_runway = fuel_ingestion.runway(future_conflict)
        self.assert_unknown_runway(future_runway, 'future-conflict')
        future_options = pilot_options.build_runway_options(
            future_conflict, stale=True, future_clock_skew=True)
        self.assert_unknown_options(future_options, 'future-conflict')
        self.assertTrue(future_options['options']['reading']['stale'])
        self.assertTrue(
            future_options['options']['reading']['future_clock_skew'])

        # Valid future-dated reading stays finite arithmetic from measured_at
        # while flags explicitly surface skew; it is never silently 'fresh'.
        future_valid = raw_reading(measured_at='2026-12-21T06:00:00+08:00')
        future_payload = pilot_options.build_runway_options(
            future_valid, stale=True, future_clock_skew=True)
        self.assertFalse(future_payload['options']['unknown'])
        self.assertTrue(future_payload['options']['reading']['stale'])
        self.assertTrue(
            future_payload['options']['reading']['future_clock_skew'])
        self.assertIn('future', future_payload['headline'].lower())
        self.assertIn('future', ' '.join(
            future_payload['options']['notes']).lower()
            if isinstance(future_payload['options'].get('notes'), list)
            else json.dumps(future_payload['options'], sort_keys=True).lower())
        assert_finite_json(self, future_payload, 'future-options')


class ReserveBoundaryGateTests(GateBase):
    def test_exact_reserve_and_capacity_boundaries_deterministic(self):
        for reserve, burn in ((0.0, 0.5), (0.0, 100.0), (1.0, 4200.0),
                              (50000.0, 4200.0), (123456.78, 1000.0)):
            with self.subTest(reserve=reserve, burn=burn):
                reading = raw_reading(
                    fuel_level_l=reserve, reserve_l=reserve, burn_lph=burn,
                    tank_capacity_l=max(500000.0, reserve + 1.0))
                runway = fuel_ingestion.runway(reading)
                self.assertFalse(runway.get('unknown', False), runway)
                self.assertEqual(runway['hours_to_reserve'], 0.0)
                self.assertTrue(runway['already_below_reserve'])
                self.assertEqual(
                    runway['hours_to_empty'], round(reserve / burn, 2))
                self.assertGreaterEqual(runway['hours_to_empty'], 0.0)
                assert_finite_json(self, runway, 'reserve-exact')
                self.assertEqual(fuel_ingestion.runway(reading), runway)
                options = pilot_options.build_runway_options(reading)
                self.assertFalse(options['options']['unknown'])
                baseline = options['options']['baseline']
                self.assertEqual(baseline['hours_to_reserve'], 0.0)
                self.assertTrue(baseline['already_below_reserve'])
                do_nothing = option(options, 'do_nothing')
                self.assertEqual(do_nothing['hours_to_reserve'], 0.0)
                self.assertEqual(do_nothing['hours_gained'], 0.0)
                for path, value in collect_hour_values(options):
                    if value is not None:
                        self.assertGreaterEqual(value, 0.0,
                                                (path, value))
                assert_finite_json(self, options, 'reserve-exact-options')

        # Just below/above reserve boundaries remain deterministic, finite and
        # non-negative; validation accepts them (only reserve >= capacity is
        # a conflicting reserve bound).
        for level, expected in ((49999.99, 0.0), (50000.0, 0.0),
                                (50001.0, 0.0), (50010.0, 0.01),
                                (50100.0, 0.1), (51000.0, 1.0)):
            with self.subTest(level=level):
                reading = {**ROW, 'fuel_level_l': str(level), 'burn_lph': '1000',
                           'reserve_l': '50000', 'tank_capacity_l': '500000'}
                validated, errors = fuel_ingestion.validate_reading(reading)
                self.assertEqual(errors, [], level)
                self.assertIsNotNone(validated, level)
                runway = fuel_ingestion.runway(validated)
                self.assertFalse(runway.get('unknown', False), level)
                self.assertEqual(runway['hours_to_reserve'], expected, level)
                self.assertEqual(runway['already_below_reserve'],
                                 level <= 50000.0, level)
                self.assertGreaterEqual(runway['hours_to_empty'], 0.0)
                assert_finite_json(self, runway, f'level-{level}')
                self.assertEqual(fuel_ingestion.runway(validated), runway)
                options = pilot_options.build_runway_options(validated)
                self.assertEqual(
                    options['options']['baseline']['hours_to_reserve'],
                    expected, level)
                self.assertEqual(
                    options['options']['baseline']['already_below_reserve'],
                    level <= 50000.0, level)
                assert_finite_json(self, options, f'options-level-{level}')

        # Zero reserve/level arithmetic has no invented extension.
        empty = raw_reading(fuel_level_l=0.0, reserve_l=0.0, burn_lph=100.0)
        zero = fuel_ingestion.runway(empty)
        self.assertFalse(zero.get('unknown', False))
        self.assertEqual(zero['hours_to_reserve'], 0.0)
        self.assertEqual(zero['hours_to_empty'], 0.0)
        self.assertTrue(zero['already_below_reserve'])
        assert_finite_json(self, zero, 'zero-reserve-empty')
        one_litre = raw_reading(fuel_level_l=1.0, reserve_l=0.0,
                                burn_lph=2.0)
        small = fuel_ingestion.runway(one_litre)
        self.assertEqual(small['hours_to_reserve'], 0.5)
        self.assertEqual(small['hours_to_empty'], 0.5)
        self.assertFalse(small['already_below_reserve'])

        # Capacity bounds: level == capacity accepted; just above rejected /
        # unknown; reserve >= capacity rejected / unknown.
        at_capacity_row = {**ROW, 'fuel_level_l': '500000',
                           'tank_capacity_l': '500000', 'reserve_l': '0',
                           'burn_lph': '1000'}
        reading, errors = fuel_ingestion.validate_reading(at_capacity_row)
        self.assertEqual(errors, [])
        self.assertIsNotNone(reading)
        self.assertEqual(reading['runway']['hours_to_reserve'], 500.0)
        self.assertEqual(reading['runway']['hours_to_empty'], 500.0)
        self.assertFalse(reading['runway']['already_below_reserve'])
        for overrides, fragment in (
                ({'fuel_level_l': '500001'},
                 'fuel_level_l cannot be more than tank_capacity_l'),
                ({'reserve_l': '500000'},
                 'reserve_l must be less than tank_capacity_l'),
                ({'reserve_l': '500001'},
                 'reserve_l must be less than tank_capacity_l'),
        ):
            bad_row = {**at_capacity_row, **overrides}
            reading2, errors2 = fuel_ingestion.validate_reading(bad_row)
            self.assertIsNone(reading2)
            self.assertIn(fragment, ' '.join(errors2))
            direct = fuel_ingestion.runway({
                'site_id': 'synthetic-a470-capacity',
                'measured_at': MEASURED,
                'tank_capacity_l': 500000.0,
                'fuel_level_l': 500000.0,
                'burn_lph': 1000.0,
                'reserve_l': 50000.0,
                **{key: float(value) for key, value in overrides.items()},
            })
            self.assert_unknown_runway(direct, str(overrides))

    def test_delivery_at_exact_reserve_breach_boundary_deterministic(self):
        # 176,000 - 50,000 = 126,000 L at 4,200 L/h = exactly 30.0 h to reserve;
        # delivery at measured + 30 h is exactly at the reserve breach and is
        # not counted/extended.
        exact = raw_reading(
            fuel_level_l=176000.0, reserve_l=50000.0, burn_lph=4200.0,
            tank_capacity_l=500000.0, next_delivery_at=DELIVERY_BREACH_AT,
            next_delivery_l=120000.0, delivery_confirmed=True)
        validated, errors = fuel_ingestion.validate_reading({
            key: str(value) if isinstance(value, bool) is False else value
            for key, value in exact.items()})
        # validate_reading accepts bool confirmed, strings/numbers.
        self.assertEqual(errors, [])
        self.assertIsNotNone(validated)
        runway = fuel_ingestion.runway(exact)
        self.assertFalse(runway.get('unknown', False), runway)
        self.assertEqual(runway['hours_to_reserve'], 30.0)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery', runway)
        self.assertFalse(
            runway['assumptions']['confirmed_delivery_counted'])
        self.assertFalse(runway['already_below_reserve'])
        self.assertEqual(validated['runway'], runway)
        assert_finite_json(self, runway, 'exact-breach')
        self.assertEqual(fuel_ingestion.runway(exact), runway)

        # One litre above the exact breach at delivery time gives a finite
        # deterministic extension (never negative) and is counted.
        above = raw_reading(
            fuel_level_l=176001.0, reserve_l=50000.0, burn_lph=4200.0,
            tank_capacity_l=500000.0, next_delivery_at=DELIVERY_BREACH_AT,
            next_delivery_l=120000.0, delivery_confirmed=True)
        extended = fuel_ingestion.runway(above)
        self.assertFalse(extended.get('unknown', False), extended)
        self.assertEqual(extended['hours_to_reserve'], 30.0)
        self.assertTrue(extended['assumptions']['confirmed_delivery_counted'])
        self.assertEqual(
            extended['hours_to_reserve_with_confirmed_delivery'], 58.57)
        self.assertGreater(
            extended['hours_to_reserve_with_confirmed_delivery'], 30.0)
        assert_finite_json(self, extended, 'above-breach')
        self.assertEqual(fuel_ingestion.runway(above), extended)
        options = pilot_options.build_runway_options(above)
        self.assertFalse(options['options']['unknown'])
        assert_finite_json(self, options, 'above-breach-options')


class HTTPIngestionGateTests(GateBase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN,
                                     auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                          self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.fresh = (self.now - timedelta(hours=1)).isoformat()
        self.stale = (self.now - timedelta(hours=48)).isoformat()
        self.future = (self.now + timedelta(minutes=10)).isoformat()
        self.tenant = self.service.auth.create_tenant(
            'Synthetic A470 Gate Operator')
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        self.cookie = self.login(EMAIL, PASSWORD)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie='',
                content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw.encode('utf-8') if isinstance(raw, str) else raw
            headers['Content-Type'] = content_type or 'text/csv'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, *, measured_at=None, level=185000,
                     capacity=500000, burn=4200, reserve=50000, **extra):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or self.fresh,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        body.update(extra)
        return body

    def post_reading(self, body, cookie=None):
        return self.request('/api/pilot/readings', body=body,
                            cookie=self.cookie if cookie is None else cookie)

    def list_readings(self, cookie=None):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings?limit=500',
            cookie=self.cookie if cookie is None else cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def runway(self, site_id, cookie=None):
        return self.request(
            f'/api/pilot/sites/{site_id}/runway',
            cookie=self.cookie if cookie is None else cookie)

    def assert_missing_runway(self, site_id):
        status, payload, headers, raw = self.runway(site_id)
        self.assertEqual(status, 404, payload)
        self.assertEqual(payload.get('error'),
                         'No ingested readings for this site')
        self.assertLessEqual(set(payload), {'error', 'request_id'})
        self.assertNotIn('runway', payload)
        self.assertNotIn('hours_to_reserve', raw.decode('utf-8'))
        self.assertIsNone(headers.get('Set-Cookie'))
        assert_finite_json(self, payload, site_id)

    def test_missing_conflicting_ingestions_rejected_no_partial_runway(self):
        base = self.reading_body('synthetic-reject')
        del base['site_id']
        rejected = (
            ('missing-burn', 'synthetic-rej-missing-burn',
             {**self.reading_body('synthetic-rej-missing-burn'),
              'burn_lph': None}, 'burn_lph is missing'),
            ('zero-burn', 'synthetic-rej-zero-burn',
             self.reading_body('synthetic-rej-zero-burn', burn=0),
             'burn_lph must be positive'),
            ('negative-burn', 'synthetic-rej-neg-burn',
             self.reading_body('synthetic-rej-neg-burn', burn=-1),
             'burn_lph must be positive'),
            ('level-above-cap', 'synthetic-rej-level-cap',
             self.reading_body('synthetic-rej-level-cap',
                               level=500001, capacity=500000),
             'fuel_level_l cannot be more than tank_capacity_l'),
            ('reserve-at-cap', 'synthetic-rej-reserve-cap',
             self.reading_body('synthetic-rej-reserve-cap',
                               reserve=500000, capacity=500000),
             'reserve_l must be less than tank_capacity_l'),
            ('negative-level', 'synthetic-rej-neg-level',
             self.reading_body('synthetic-rej-neg-level', level=-1),
             'fuel_level_l must be zero or more'),
            ('partial-delivery', 'synthetic-rej-partial-delivery',
             {**self.reading_body('synthetic-rej-partial-delivery'),
              'next_delivery_at': DELIVERY_AT,
              'delivery_confirmed': True},
             'next_delivery_at and next_delivery_l must be given together'),
            ('bad-confirmed', 'synthetic-rej-bad-confirmed',
             {**self.reading_body('synthetic-rej-bad-confirmed'),
              'next_delivery_at': DELIVERY_AT,
              'next_delivery_l': 120000,
              'delivery_confirmed': 'maybe'},
             'delivery_confirmed must be yes or no'),
            ('future-timestamp', 'synthetic-rej-future',
             self.reading_body('synthetic-rej-future',
                               measured_at=self.future),
             'measured_at cannot be more than 5 minutes in the future'),
        )
        for label, site_id, body, expected_fragment in rejected:
            with self.subTest(case=label):
                status, payload, headers, raw = self.post_reading(body)
                self.assertEqual(status, 422, (label, payload))
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertEqual(set(payload),
                                 {'error', 'errors', 'request_id'})
                self.assertTrue(any(expected_fragment in error
                                    for error in payload['errors']),
                                (label, payload['errors']))
                self.assertIsNone(headers.get('Set-Cookie'))
                assert_finite_json(self, payload, label)
                self.assertNotIn(SECRET_MARKER, raw.decode('utf-8'))
                self.assert_missing_runway(site_id)

        self.assertEqual(self.list_readings()['count'], 0)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant, limit=500), [])

        # Mixed CSV valid + conflicting row is atomic 422; valid row not saved
        # and no runway numbers exist for either site.
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
        good = ','.join([
            'synthetic-csv-valid', self.fresh, '500000', '185000', '4200',
            '50000', '', '', ''])
        bad = ','.join([
            'synthetic-csv-conflict', self.fresh, '500000', '600000',
            '4200', '50000', '', '', ''])
        text = '\n'.join([header, good, bad]) + '\n'
        status, payload, headers, raw = self.request(
            '/api/pilot/readings/import', raw=text, cookie=self.cookie,
            content_type='text/csv; charset=utf-8')
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(len(payload['row_errors']), 1)
        self.assertEqual(payload['row_errors'][0]['row'], 3)
        self.assertIn('fuel_level_l cannot be more than tank_capacity_l',
                      ' '.join(payload['row_errors'][0]['errors']))
        self.assertIsNone(headers.get('Set-Cookie'))
        assert_finite_json(self, payload, 'csv-422')
        self.assertEqual(self.list_readings()['count'], 0)
        self.assert_missing_runway('synthetic-csv-valid')
        self.assert_missing_runway('synthetic-csv-conflict')

    def test_stale_ingestion_and_http_reserve_boundaries_deterministic(self):
        # Stale valid ingestion is accepted with explicit stale flag and
        # arithmetic strictly from measured_at (never wall-clock invention).
        stale_body = self.reading_body(
            'synthetic-stale-gate', measured_at=self.stale,
            level=185000, reserve=50000, burn=4200, capacity=500000)
        status, created, headers, _raw = self.post_reading(stale_body)
        self.assertEqual(status, 201, created)
        self.assertIsNone(headers.get('Set-Cookie'))
        reading = created['reading']
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(reading['runway']['hours_to_empty'], 44.05)
        self.assertFalse(reading['runway']['already_below_reserve'])
        self.assertFalse(
            reading['runway']['assumptions']['confirmed_delivery_counted'])

        status, stale_payload, headers, raw = self.runway(
            'synthetic-stale-gate')
        self.assertEqual(status, 200, stale_payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertTrue(stale_payload['stale'])
        self.assertFalse(stale_payload['future_clock_skew'])
        self.assertEqual(stale_payload['site_id'], 'synthetic-stale-gate')
        self.assertEqual(stale_payload['reading_id'], reading['id'])
        self.assertFalse(stale_payload['runway'].get('unknown', False))
        self.assertEqual(stale_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(stale_payload['runway']['hours_to_empty'], 44.05)
        self.assertEqual(stale_payload['runway']
                         ['assumptions']['measured_at'], self.stale)
        self.assertFalse(stale_payload['runway']['already_below_reserve'])
        self.assertFalse(stale_payload['options']['unknown'])
        self.assertEqual(
            stale_payload['options']['baseline']['hours_to_reserve'], 32.14)
        self.assertTrue(
            stale_payload['options']['reading']['stale'])
        self.assertIn('stale', stale_payload['headline'].lower())
        assert_finite_json(self, stale_payload, 'http-stale')
        status2, stale_payload2, headers2, _raw2 = self.runway(
            'synthetic-stale-gate')
        self.assertEqual(status2, 200)
        self.assertIsNone(headers2.get('Set-Cookie'))
        self.assertEqual(
            {k: v for k, v in stale_payload2.items() if k != 'as_of'},
            {k: v for k, v in stale_payload.items() if k != 'as_of'})
        # No other-tenant/secret data appears in the public stale payload.
        blob = json.dumps(stale_payload, sort_keys=True)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn(PASSWORD, blob)

        # Future timestamps are rejected at ingestion, write nothing and leave
        # no runway response to invent.
        future_body = self.reading_body(
            'synthetic-future-gate', measured_at=self.future)
        status, future_rejected, headers, _raw = self.post_reading(
            future_body)
        self.assertEqual(status, 422, future_rejected)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIn('measured_at cannot be more than 5 minutes in the future',
                      ' '.join(future_rejected['errors']))
        self.assert_missing_runway('synthetic-future-gate')

        # Exact/above reserve and capacity boundaries through the real
        # ingestion -> runway endpoint, deterministic on repeat.
        boundary_cases = (
            ('synthetic-reserve-exact', self.reading_body(
                'synthetic-reserve-exact', level=50000, reserve=50000,
                burn=4200, capacity=500000), 0.0, True, 11.9),
            ('synthetic-reserve-above', self.reading_body(
                'synthetic-reserve-above', level=50010, reserve=50000,
                burn=1000, capacity=500000), 0.01, False, 50.01),
            ('synthetic-capacity-exact', self.reading_body(
                'synthetic-capacity-exact', level=500000, reserve=0,
                burn=1000, capacity=500000), 500.0, False, 500.0),
        )
        for site_id, body, expected_hours, expected_below, expected_empty in (
                boundary_cases):
            with self.subTest(site=site_id):
                status, created, headers, _raw = self.post_reading(body)
                self.assertEqual(status, 201, created)
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertEqual(
                    created['reading']['runway']['hours_to_reserve'],
                    expected_hours)
                self.assertEqual(
                    created['reading']['runway']['already_below_reserve'],
                    expected_below)
                status, payload, headers, _raw = self.runway(site_id)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertFalse(payload['stale'])
                self.assertFalse(payload['future_clock_skew'])
                self.assertFalse(payload['runway'].get('unknown', False))
                self.assertEqual(payload['runway']['hours_to_reserve'],
                                 expected_hours)
                self.assertEqual(payload['runway']['hours_to_empty'],
                                 expected_empty)
                self.assertEqual(payload['runway']['already_below_reserve'],
                                 expected_below)
                self.assertEqual(
                    payload['options']['baseline']['hours_to_reserve'],
                    expected_hours)
                self.assertEqual(
                    payload['options']['baseline']['already_below_reserve'],
                    expected_below)
                for path, value in collect_hour_values(payload):
                    if value is not None:
                        self.assertGreaterEqual(value, 0.0,
                                                (site_id, path, value))
                assert_finite_json(self, payload, site_id)
                status2, payload2, _headers2, _raw2 = self.runway(site_id)
                self.assertEqual(status2, 200)
                self.assertEqual(
                    {k: v for k, v in payload2.items() if k != 'as_of'},
                    {k: v for k, v in payload.items() if k != 'as_of'})


if __name__ == '__main__':
    unittest.main()

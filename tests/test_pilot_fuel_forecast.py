"""Synthetic tests for tenant/site fuel-consumption forecast backend (A353).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant data, secrets, network, email, provider or deployment
calls. Proves:
- explicit daily usage recording validation (tenant/site ids, canonical UTC
  dates not future relative to injected clock/explicit aware at, finite
  nonnegative litres, bounded secret-free actor), duplicate conflicts,
  cross-tenant/site independence, chronological listing/filters/clamped
  pagination, missing/foreign reads and secret-free errors with raw-DB marker
  absence;
- deterministic 7-day forecast: trailing mean, n-1 sample variance/std dev,
  Monday=0..Sunday=6 weekday factors (exact clean weekday mapping), horizon
  forecast schedule, confidence band descriptive one-std method, composition
  with existing fuel_ingestion.runway (central and band projections exactly
  match calling runway with forecast burn_lph including confirmed delivery
  rule) and horizon duration changing weekday-factor forecast;
- insufficient-data handling that never invents readings: empty window, fewer
  than minimum explicit days, missing calendar day inside window (even when
  enough rows/minimum passes), old out-of-window records ignored, missing day
  listed/observed records only, all numeric forecast/band/runway fields None,
  zero consumption no infinite runway, invalid reading unknown reason mirrored
  from existing runway, non-object and mismatched-scope reading errors;
- explicit aware datetime/ISO/epoch timestamps with raising clock, invalid/
  raising clocks, default 14-day parameters, strict tenant isolation,
  persistence over reopen, `:memory:`/context-manager/closed-store storage
  errors, 0600/0700 privacy, forecast parameter validation, allowlist/exports
  and pure stdlib/SQLite/existing-runway AST import guard with no send/email/
  network hooks.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import fuel_ingestion
from corridor_lifeline import pilot_fuel_forecast as forecast_mod
from corridor_lifeline.pilot_fuel_forecast import (
    CONFIDENCE_INTERPRETATION,
    CONFIDENCE_METHOD,
    DEFAULT_HORIZON_DAYS,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MINIMUM_DAYS,
    DEFAULT_TRAILING_DAYS,
    FORECAST_FORMAT,
    FORECAST_STATUSES,
    FORECAST_VERSION,
    INSUFFICIENT_REASONS,
    MAX_ACTOR_LENGTH,
    MAX_HORIZON_DAYS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_LITRES,
    MAX_SITE_ID_LENGTH,
    MAX_TENANT_ID_LENGTH,
    MAX_TRAILING_DAYS,
    MIN_HORIZON_DAYS,
    MIN_TRAILING_DAYS,
    RUNWAY_BASIS,
    WEEKDAY_NAMES,
    ForecastConflict,
    ForecastError,
    ForecastScopeError,
    ForecastStorageError,
    ForecastValidationError,
    PilotFuelForecastStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
BASE_DATE = datetime.fromtimestamp(T0, UTC).date()
_MISSING = object()
USAGE_FIELDS = {
    'tenant_id', 'site_id', 'usage_date', 'litres', 'recorded_at',
    'recorded_by',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _conv(value):
    if type(value) in (int, float) and math.isfinite(value):
        return _dt(value)
    return value


class PilotFuelForecastTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotFuelForecastStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _record(self, tenant_id='ten_a', site_id='site-a', day=_MISSING,
                litres=4000, actor='planner@example.invalid', at=None):
        if day is _MISSING:
            day = BASE_DATE
        return self.store.record_daily_usage(
            tenant_id, site_id, day, litres, actor=actor, at=_conv(at))

    def _reading(self, tenant_id='ten_a', site_id='site-a', **overrides):
        reading = {
            'tenant_id': tenant_id,
            'site_id': site_id,
            'measured_at': _iso(T0),
            'tank_capacity_l': 500000.0,
            'fuel_level_l': 200000.0,
            'reserve_l': 20000.0,
            'burn_lph': 10000.0,
            'delivery_confirmed': False,
        }
        reading.update(overrides)
        return reading

    def _record_window(self, tenant_id='ten_a', site_id='site-a', *,
                       values_by_offset):
        for offset, litres in values_by_offset.items():
            self._record(
                tenant_id, site_id, BASE_DATE + timedelta(days=offset),
                litres, at=T0)

    def test_usage_recording_validation_listing_tenant_isolation_and_errors(self):
        recorded = self._record(actor='planner@example.invalid')
        self.assertEqual(recorded, {
            'tenant_id': 'ten_a',
            'site_id': 'site-a',
            'usage_date': BASE_DATE.isoformat(),
            'litres': 4000.0,
            'recorded_at': _iso(T0),
            'recorded_by': 'planner@example.invalid',
        })
        self.assertEqual(set(recorded), USAGE_FIELDS)
        self.assertEqual(self.store.get_daily_usage(
            'ten_a', 'site-a', BASE_DATE), recorded)
        self.assertIsNone(self.store.get_daily_usage(
            'ten_a', 'site-a', BASE_DATE - timedelta(days=1)))
        self.assertIsNone(self.store.get_daily_usage(
            'ten_other', 'site-a', BASE_DATE))
        self.assertIsNone(self.store.get_daily_usage(
            'ten_a', 'site-other', BASE_DATE))

        # Explicit date object accepted; recorded_at comes from explicit at.
        earlier = self._record(
            day=BASE_DATE - timedelta(days=1), litres=3500,
            actor='planner-2@example.invalid', at=T0 + 60)
        self.assertEqual(earlier['usage_date'],
                         (BASE_DATE - timedelta(days=1)).isoformat())
        self.assertEqual(earlier['litres'], 3500.0)
        self.assertEqual(earlier['recorded_at'], _iso(T0 + 60))
        self.assertEqual(earlier['recorded_by'], 'planner-2@example.invalid')

        # Duplicate own-tenant/site/date conflicts unchanged; other tenant and
        # other site may record same date independently.
        with self.assertRaises(ForecastConflict) as caught:
            self._record(litres=9999)
        self.assertEqual(str(caught.exception),
                         'Usage record already exists for this date')
        self.assertEqual(self.store.get_daily_usage(
            'ten_a', 'site-a', BASE_DATE)['litres'], 4000.0)
        other_tenant = self._record('ten_b', 'site-a', BASE_DATE, 9000,
                                    actor=None, at=T0 + 10)
        self.assertEqual(other_tenant['tenant_id'], 'ten_b')
        self.assertEqual(other_tenant['litres'], 9000.0)
        self.assertEqual(other_tenant['recorded_by'], 'system')
        other_site = self._record('ten_a', 'site-b', BASE_DATE, 7000,
                                  actor='site-b@example.invalid')
        self.assertEqual(other_site['site_id'], 'site-b')
        self.assertEqual(self.store.get_daily_usage(
            'ten_a', 'site-a', BASE_DATE)['litres'], 4000.0)
        self.assertEqual(len(self.store.list_daily_usage('ten_b', 'site-a')), 1)
        self.assertEqual(
            [row['usage_date'] for row in
             self.store.list_daily_usage('ten_a', 'site-a')],
            [(BASE_DATE - timedelta(days=1)).isoformat(),
             BASE_DATE.isoformat()])

        # Chronological listing, inclusive date bounds and clamped pagination.
        self._record(day=BASE_DATE - timedelta(days=3), litres=1000)
        self._record(day=BASE_DATE - timedelta(days=2), litres=2000)
        listed = self.store.list_daily_usage('ten_a', 'site-a')
        self.assertEqual([row['litres'] for row in listed],
                         [1000.0, 2000.0, 3500.0, 4000.0])
        self.assertTrue(all(set(row) == USAGE_FIELDS for row in listed))
        self.assertEqual(
            [row['litres'] for row in self.store.list_daily_usage(
                'ten_a', 'site-a',
                start_date=BASE_DATE - timedelta(days=2),
                end_date=BASE_DATE - timedelta(days=1))],
            [2000.0, 3500.0])
        self.assertEqual(
            [row['litres'] for row in self.store.list_daily_usage(
                'ten_a', 'site-a', limit=1, offset=1)], [2000.0])
        self.assertEqual(
            [row['litres'] for row in self.store.list_daily_usage(
                'ten_a', 'site-a', limit=0)], [1000.0])
        self.assertEqual(
            self.store.list_daily_usage(
                'ten_a', 'site-a', offset=10**9), [])
        self.assertEqual(
            [row['litres'] for row in self.store.list_daily_usage(
                'ten_a', 'site-a', limit=10000, offset=-5)],
            [1000.0, 2000.0, 3500.0, 4000.0])
        self.assertEqual(
            self.store.list_daily_usage('ten_missing', 'site-a'), [])
        with self.assertRaises(ForecastValidationError) as caught:
            self.store.list_daily_usage(
                'ten_a', 'site-a', start_date=BASE_DATE,
                end_date=BASE_DATE - timedelta(days=1))
        self.assertEqual(str(caught.exception),
                         'start_date must be at or before end_date')

        # Future usage date relative to injected clock/explicit at rejected.
        with self.assertRaises(ForecastValidationError) as caught:
            self._record('ten_future', 'site-future',
                         BASE_DATE + timedelta(days=1), 1000)
        self.assertEqual(str(caught.exception),
                         'usage_date cannot be after the current UTC date')
        with self.assertRaises(ForecastValidationError) as caught:
            self._record('ten_future', 'site-future', BASE_DATE, 1000,
                         at=T0 - 86400)
        self.assertEqual(str(caught.exception),
                         'usage_date cannot be after the current UTC date')
        self.assertEqual(self.store.list_daily_usage(
            'ten_future', 'site-future'), [])

        # Validation/secret rejection: fixed errors, no writes, raw marker absent.
        secret_marker = 'SYNTHETIC-A353-USAGE-SECRET-MARKER-6c1e'
        valid_day = BASE_DATE - timedelta(days=10)
        bad_kwargs = [
            {'tenant_id': ''}, {'tenant_id': None},
            {'tenant_id': ' ten'}, {'tenant_id': 'ten '},
            {'tenant_id': 'bad id'}, {'tenant_id': 'bad\nid'},
            {'tenant_id': 'x' * 201}, {'tenant_id': 12},
            {'tenant_id': f'token={secret_marker}'},
            {'site_id': ''}, {'site_id': None}, {'site_id': '   '},
            {'site_id': 'x' * 129}, {'site_id': '=site'},
            {'site_id': '+site'}, {'site_id': "'site"},
            {'site_id': 'bad\nsite'}, {'site_id': 'bad\x7fsite'},
            {'site_id': 12}, {'site_id': f'password={secret_marker}'},
            {'day': ''}, {'day': None}, {'day': '2027-1-1'},
            {'day': '2027-02-30'}, {'day': 'bad-date'},
            {'day': datetime(2027, 1, 1)}, {'day': True}, {'day': 12},
            {'litres': None}, {'litres': '100'}, {'litres': True},
            {'litres': -1}, {'litres': float('nan')},
            {'litres': float('inf')}, {'litres': MAX_LITRES + 1},
            {'litres': 10**500},
            {'actor': ''}, {'actor': '   '}, {'actor': 'x' * 255},
            {'actor': 'bad\nactor'}, {'actor': 'bad\x7factor'},
            {'actor': 12}, {'actor': f'token={secret_marker}'},
            {'actor': f'password={secret_marker}'},
            {'actor': f'Bearer {secret_marker}'},
            {'actor': f'api_key={secret_marker}'},
            {'actor': f'atlasiq_pilot_session={secret_marker}'},
            {'at': datetime(2026, 1, 1)},
            {'at': '2026-01-01T00:00:00'}, {'at': 'bad-time'},
            {'at': True}, {'at': float('nan')}, {'at': float('inf')},
            {'at': object()},
        ]
        for bad in bad_kwargs:
            with self.subTest(bad=str(bad)[:90]):
                kwargs = {
                    'tenant_id': 'ten_bad', 'site_id': 'site-bad',
                    'day': valid_day, 'litres': 1000,
                }
                kwargs.update(bad)
                with self.assertRaises(ForecastValidationError) as caught:
                    self._record(**kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_date in ('', None, 'bad-date', datetime(2026, 1, 1), 12):
            with self.assertRaises(ForecastValidationError):
                self.store.get_daily_usage('ten_a', 'site-a', bad_date)
        for bad_date in ('', 'bad-date', datetime(2026, 1, 1), 12):
            with self.assertRaises(ForecastValidationError):
                self.store.list_daily_usage(
                    'ten_a', 'site-a', start_date=bad_date)
            with self.assertRaises(ForecastValidationError):
                self.store.list_daily_usage(
                    'ten_a', 'site-a', end_date=bad_date)
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(ForecastValidationError):
                self.store.get_daily_usage(bad_tenant, 'site-a', BASE_DATE)
            with self.assertRaises(ForecastValidationError):
                self.store.list_daily_usage(bad_tenant, 'site-a')
        for bad_site in ('', None, '   ', 'bad\nsite', 'x' * 129, 12,
                         f'password={secret_marker}'):
            with self.assertRaises(ForecastValidationError) as caught:
                self.store.get_daily_usage('ten_a', bad_site, BASE_DATE)
            self.assertNotIn(secret_marker, str(caught.exception))
            with self.assertRaises(ForecastValidationError) as caught:
                self.store.list_daily_usage('ten_a', bad_site)
            self.assertNotIn(secret_marker, str(caught.exception))
        self.assertEqual(self.store.list_daily_usage(
            'ten_bad', 'site-bad'), [])
        self.assertIsNone(self.store.get_daily_usage(
            'ten_bad', 'site-bad', valid_day))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_forecast_trailing_weekday_factors_band_and_runway_composition(self):
        # Clean 7-day window: Mon/Tue/Wed 5000, Thu/Fri/Sat 3000, Sun 4000 ->
        # mean 4000, sample variance 1,000,000, std 1000, exact factors.
        weekday_values = {0: 5000, 1: 5000, 2: 5000, 3: 3000, 4: 3000,
                          5: 3000, 6: 4000}
        self._record_window(values_by_offset={
            -6: weekday_values[(BASE_DATE - timedelta(days=6)).weekday()],
            -5: weekday_values[(BASE_DATE - timedelta(days=5)).weekday()],
            -4: weekday_values[(BASE_DATE - timedelta(days=4)).weekday()],
            -3: weekday_values[(BASE_DATE - timedelta(days=3)).weekday()],
            -2: weekday_values[(BASE_DATE - timedelta(days=2)).weekday()],
            -1: weekday_values[(BASE_DATE - timedelta(days=1)).weekday()],
            0: weekday_values[BASE_DATE.weekday()],
        })
        reading = self._reading()
        result = self.store.forecast_site(
            'ten_a', 'site-a', current_reading=reading, trailing_days=7,
            minimum_days=7, horizon_days=7)
        self.assertEqual(result['format'], FORECAST_FORMAT)
        self.assertEqual(result['version'], FORECAST_VERSION)
        self.assertEqual(result['tenant_id'], 'ten_a')
        self.assertEqual(result['site_id'], 'site-a')
        self.assertEqual(result['generated_at'], _iso(T0))
        self.assertEqual(result['as_of_date'], BASE_DATE.isoformat())
        self.assertEqual(
            result['window_start_date'],
            (BASE_DATE - timedelta(days=6)).isoformat())
        self.assertEqual(result['window_end_date'], BASE_DATE.isoformat())
        self.assertEqual(result['window_complete'], True)
        self.assertEqual(result['trailing_days'], 7)
        self.assertEqual(result['minimum_days'], 7)
        self.assertEqual(result['horizon_days'], 7)
        self.assertEqual(result['sample_count'], 7)
        self.assertEqual(result['status'], 'ok')
        self.assertIsNone(result['reason'])
        self.assertEqual(result['missing_dates'], [])
        self.assertEqual(len(result['explicit_usage_records']), 7)
        self.assertEqual(
            {row['weekday']: row['litres']
             for row in result['explicit_usage_records']},
            {0: 5000.0, 1: 5000.0, 2: 5000.0, 3: 3000.0, 4: 3000.0,
             5: 3000.0, 6: 4000.0})
        self.assertEqual(result['trailing_average_litres_per_day'], 4000.0)
        self.assertEqual(result['variance_litres_per_day'], 1000000.0)
        self.assertEqual(result['std_dev_litres_per_day'], 1000.0)
        self.assertEqual(len(result['weekday_factors']), 7)
        expected_factors = {0: 1.25, 1: 1.25, 2: 1.25, 3: 0.75, 4: 0.75,
                            5: 0.75, 6: 1.0}
        expected_averages = {0: 5000.0, 1: 5000.0, 2: 5000.0, 3: 3000.0,
                             4: 3000.0, 5: 3000.0, 6: 4000.0}
        for index, factor_row in enumerate(result['weekday_factors']):
            self.assertEqual(factor_row, {
                'weekday': index,
                'weekday_name': WEEKDAY_NAMES[index],
                'sample_count': 1,
                'average_litres_per_day': expected_averages[index],
                'factor': expected_factors[index],
            })
        self.assertEqual(
            result['horizon_start_date'],
            (BASE_DATE + timedelta(days=1)).isoformat())
        self.assertEqual(
            result['horizon_end_date'],
            (BASE_DATE + timedelta(days=7)).isoformat())
        self.assertEqual(len(result['horizon_forecast']), 7)
        for offset, day_row in enumerate(result['horizon_forecast']):
            day = BASE_DATE + timedelta(days=offset + 1)
            factor = expected_factors[day.weekday()]
            self.assertEqual(day_row, {
                'date': day.isoformat(),
                'weekday': day.weekday(),
                'weekday_name': WEEKDAY_NAMES[day.weekday()],
                'factor': factor,
                'forecast_litres_per_day': round(4000.0 * factor, 2),
            })
        self.assertEqual(result['forecast_daily_litres_per_day'], 4000.0)
        self.assertEqual(result['confidence_band'], {
            'method': CONFIDENCE_METHOD,
            'interpretation': CONFIDENCE_INTERPRETATION,
            'center_litres_per_day': 4000.0,
            'lower_litres_per_day': 3000.0,
            'upper_litres_per_day': 5000.0,
            'variance_litres_per_day': 1000000.0,
            'std_dev_litres_per_day': 1000.0,
        })
        self.assertIs(result['current_reading_supplied'], True)
        self.assertEqual(result['runway_basis'], RUNWAY_BASIS)
        self.assertEqual(result['runway_hours_projection'], 1080.0)
        self.assertEqual(result['runway_days_projection'], 45.0)
        self.assertEqual(result['runway_days_lower'], 36.0)
        self.assertEqual(result['runway_days_upper'], 60.0)
        self.assertIsNone(result['runway_unknown_reason'])
        self.assertIsNone(result['runway_band_unknown_reason'])
        expected_runway = fuel_ingestion.runway(
            {**reading, 'burn_lph': 4000.0 / 24.0})
        self.assertEqual(result['runway_hours_projection'],
                         expected_runway['hours_to_reserve'])
        self.assertEqual(result['runway_assumptions'],
                         expected_runway['assumptions'])
        self.assertIn('fuel_ingestion.runway', result['runway_basis'])
        self.assertIs(expected_runway['assumptions']
                      ['confirmed_delivery_counted'], False)
        # Band projections match existing runway composition at band extremes.
        self.assertEqual(
            result['runway_days_lower'],
            round(fuel_ingestion.runway(
                {**reading, 'burn_lph': 5000.0 / 24.0}
            )['hours_to_reserve'] / 24.0, 2))
        self.assertEqual(
            result['runway_days_upper'],
            round(fuel_ingestion.runway(
                {**reading, 'burn_lph': 3000.0 / 24.0}
            )['hours_to_reserve'] / 24.0, 2))

        # Existing confirmed-delivery rule is preserved by composition.
        delivery_reading = self._reading(
            tank_capacity_l=500000.0, fuel_level_l=185000.0,
            reserve_l=50000.0, delivery_confirmed=True,
            next_delivery_at=_iso(T0 + 10 * 3600), next_delivery_l=120000.0)
        delivery_expected = fuel_ingestion.runway(
            {**delivery_reading, 'burn_lph': 4000.0 / 24.0})
        self.assertFalse(delivery_expected.get('unknown'))
        self.assertIs(delivery_expected['assumptions']
                      ['confirmed_delivery_counted'], True)
        delivery_result = self.store.forecast_site(
            'ten_a', 'site-a', current_reading=delivery_reading,
            trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertEqual(delivery_result['runway_hours_projection'],
                         delivery_expected['hours_to_reserve'])
        self.assertEqual(
            delivery_result['runway_days_projection'],
            round(delivery_expected['hours_to_reserve'] / 24.0, 2))
        self.assertEqual(delivery_result['runway_assumptions'],
                         delivery_expected['assumptions'])
        self.assertIs(delivery_result['runway_assumptions']
                      ['confirmed_delivery_counted'], True)

        # Horizon length changes weekday-factor weighting and projection.
        next_weekday = (BASE_DATE + timedelta(days=1)).weekday()
        one_day = self.store.forecast_site(
            'ten_a', 'site-a', current_reading=reading, trailing_days=7,
            minimum_days=7, horizon_days=1)
        expected_daily = round(4000.0 * expected_factors[next_weekday], 2)
        self.assertEqual(one_day['horizon_days'], 1)
        self.assertEqual(one_day['horizon_start_date'],
                         (BASE_DATE + timedelta(days=1)).isoformat())
        self.assertEqual(one_day['horizon_end_date'],
                         (BASE_DATE + timedelta(days=1)).isoformat())
        self.assertEqual(len(one_day['horizon_forecast']), 1)
        self.assertEqual(one_day['horizon_forecast'][0]['date'],
                         (BASE_DATE + timedelta(days=1)).isoformat())
        self.assertEqual(one_day['horizon_forecast'][0]['factor'],
                         expected_factors[next_weekday])
        self.assertEqual(one_day['forecast_daily_litres_per_day'],
                         expected_daily)
        self.assertEqual(
            one_day['confidence_band']['center_litres_per_day'],
            expected_daily)
        self.assertEqual(
            one_day['confidence_band']['lower_litres_per_day'],
            round(expected_daily - 1000.0, 2))
        self.assertEqual(
            one_day['confidence_band']['upper_litres_per_day'],
            round(expected_daily + 1000.0, 2))
        self.assertEqual(
            one_day['runway_hours_projection'],
            fuel_ingestion.runway(
                {**reading, 'burn_lph': expected_daily / 24.0}
            )['hours_to_reserve'])
        three_day = self.store.forecast_site(
            'ten_a', 'site-a', current_reading=reading, trailing_days=7,
            minimum_days=7, horizon_days=3)
        expected_three = round(sum(
            4000.0 * expected_factors[
                (BASE_DATE + timedelta(days=offset)).weekday()]
            for offset in (1, 2, 3)) / 3.0, 2)
        self.assertEqual(three_day['forecast_daily_litres_per_day'],
                         expected_three)
        self.assertEqual([row['date'] for row in three_day['horizon_forecast']],
                         [(BASE_DATE + timedelta(days=offset)).isoformat()
                          for offset in (1, 2, 3)])

    def test_insufficient_data_never_invents_readings_and_zero_or_unknown_runway(self):
        reading = self._reading('ten_gap', 'site-gap')
        # Empty explicit series -> insufficient, no invented zeros or readings.
        empty = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=reading, trailing_days=7,
            minimum_days=7, horizon_days=7)
        self.assertEqual(empty['status'], 'insufficient_data')
        self.assertEqual(empty['reason'], 'no_usage_records_in_window')
        self.assertEqual(empty['sample_count'], 0)
        self.assertIs(empty['window_complete'], False)
        expected_window = [
            (BASE_DATE - timedelta(days=offset)).isoformat()
            for offset in range(6, -1, -1)
        ]
        self.assertEqual(empty['missing_dates'], expected_window)
        self.assertEqual(empty['explicit_usage_records'], [])
        self.assertEqual(empty['weekday_factors'], [])
        self.assertEqual(empty['horizon_forecast'], [])
        self.assertIsNone(empty['horizon_start_date'])
        self.assertIsNone(empty['horizon_end_date'])
        for field in (
                'trailing_average_litres_per_day',
                'variance_litres_per_day', 'std_dev_litres_per_day',
                'forecast_daily_litres_per_day', 'confidence_band',
                'runway_days_projection', 'runway_hours_projection',
                'runway_days_lower', 'runway_days_upper', 'runway_assumptions'):
            self.assertIsNone(empty[field], field)
        self.assertEqual(empty['runway_unknown_reason'],
                         'insufficient_usage_data')
        self.assertEqual(empty['runway_band_unknown_reason'],
                         'insufficient_usage_data')
        self.assertIs(empty['current_reading_supplied'], True)
        self.assertEqual(self.store.list_daily_usage(
            'ten_gap', 'site-gap'), [])

        # Three explicit days only (< minimum_days) -> insufficient; observed
        # records are returned exactly and no zero/interpolated values appear.
        self._record_window('ten_gap', 'site-gap', values_by_offset={
            -6: 1000, -4: 5000, -2: 3000})
        partial = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=reading, trailing_days=7,
            minimum_days=7, horizon_days=7)
        self.assertEqual(partial['status'], 'insufficient_data')
        self.assertEqual(partial['reason'], 'insufficient_days')
        self.assertEqual(partial['sample_count'], 3)
        self.assertEqual(len(partial['explicit_usage_records']), 3)
        self.assertEqual(
            [(row['usage_date'], row['litres'])
             for row in partial['explicit_usage_records']],
            [((BASE_DATE + timedelta(days=offset)).isoformat(), float(value))
             for offset, value in ((-6, 1000), (-4, 5000), (-2, 3000))])
        self.assertEqual(len(partial['missing_dates']), 4)
        for field in (
                'trailing_average_litres_per_day',
                'variance_litres_per_day', 'std_dev_litres_per_day',
                'forecast_daily_litres_per_day', 'confidence_band',
                'runway_days_projection', 'runway_hours_projection',
                'runway_days_lower', 'runway_days_upper'):
            self.assertIsNone(partial[field], field)

        # Enough explicit rows (minimum_days=3) but one calendar date missing
        # -> insufficient missing_calendar_days; gap is never filled.
        self._record_window('ten_gap', 'site-gap', values_by_offset={
            -5: 2000, -3: 2000, -1: 2000})
        gap = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=reading, trailing_days=7,
            minimum_days=3, horizon_days=7)
        self.assertEqual(gap['status'], 'insufficient_data')
        self.assertEqual(gap['reason'], 'missing_calendar_days')
        self.assertEqual(gap['sample_count'], 6)
        self.assertEqual(gap['missing_dates'], [BASE_DATE.isoformat()])
        self.assertEqual(len(gap['explicit_usage_records']), 6)
        self.assertNotIn(BASE_DATE.isoformat(),
                         [row['usage_date']
                          for row in gap['explicit_usage_records']])
        self.assertIsNone(gap['trailing_average_litres_per_day'])
        self.assertIsNone(gap['confidence_band'])
        self.assertIsNone(gap['runway_days_projection'])
        self.assertEqual(gap['runway_unknown_reason'],
                         'insufficient_usage_data')

        # Old out-of-window record is stored/listed but never used to invent a
        # value or fill the missing window date.
        old_date = BASE_DATE - timedelta(days=20)
        self._record('ten_gap', 'site-gap', old_date, 999999, at=T0)
        gap_with_old = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=reading, trailing_days=7,
            minimum_days=3, horizon_days=7)
        self.assertEqual(gap_with_old['status'], 'insufficient_data')
        self.assertEqual(gap_with_old['reason'], 'missing_calendar_days')
        self.assertEqual(gap_with_old['missing_dates'],
                         [BASE_DATE.isoformat()])
        self.assertEqual(len(gap_with_old['explicit_usage_records']), 6)
        self.assertEqual(len(self.store.list_daily_usage(
            'ten_gap', 'site-gap')), 7)

        # Add the missing date; forecast becomes ok using all explicit values
        # and excludes the old 999999 record.
        values = {-6: 1000, -5: 2000, -4: 5000, -3: 2000, -2: 3000,
                  -1: 2000, 0: 4000}
        self._record('ten_gap', 'site-gap', BASE_DATE, 4000, at=T0)
        complete = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=reading, trailing_days=7,
            minimum_days=3, horizon_days=7)
        self.assertEqual(complete['status'], 'ok')
        self.assertIsNone(complete['reason'])
        self.assertEqual(complete['missing_dates'], [])
        self.assertEqual(complete['sample_count'], 7)
        self.assertEqual(len(complete['explicit_usage_records']), 7)
        self.assertEqual(
            [(row['usage_date'], row['litres'])
             for row in complete['explicit_usage_records']],
            [((BASE_DATE + timedelta(days=offset)).isoformat(), float(value))
             for offset, value in values.items()])
        self.assertNotIn(999999.0,
                         [row['litres']
                          for row in complete['explicit_usage_records']])
        mean = sum(values.values()) / 7
        self.assertEqual(complete['trailing_average_litres_per_day'],
                         round(mean, 2))
        self.assertEqual(complete['forecast_daily_litres_per_day'],
                         round(mean, 2))
        self.assertGreater(complete['runway_days_projection'], 0)

        # Zero consumption: no invented infinite/finite days projection.
        self._record_window('ten_zero', 'site-zero', values_by_offset={
            offset: 0 for offset in range(-6, 1)})
        zero_reading = self._reading('ten_zero', 'site-zero')
        zero = self.store.forecast_site(
            'ten_zero', 'site-zero', current_reading=zero_reading,
            trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertEqual(zero['status'], 'ok')
        self.assertEqual(zero['trailing_average_litres_per_day'], 0.0)
        self.assertEqual(zero['variance_litres_per_day'], 0.0)
        self.assertEqual(zero['std_dev_litres_per_day'], 0.0)
        self.assertTrue(all(row['factor'] == 1.0
                            and row['average_litres_per_day'] == 0.0
                            for row in zero['weekday_factors']))
        self.assertTrue(all(row['forecast_litres_per_day'] == 0.0
                            for row in zero['horizon_forecast']))
        self.assertEqual(zero['forecast_daily_litres_per_day'], 0.0)
        self.assertEqual(zero['confidence_band']['lower_litres_per_day'], 0.0)
        self.assertEqual(zero['confidence_band']['upper_litres_per_day'], 0.0)
        self.assertIsNone(zero['runway_days_projection'])
        self.assertIsNone(zero['runway_hours_projection'])
        self.assertIsNone(zero['runway_days_lower'])
        self.assertIsNone(zero['runway_days_upper'])
        self.assertEqual(zero['runway_unknown_reason'],
                         'zero_forecast_consumption')
        self.assertEqual(zero['runway_band_unknown_reason'],
                         'zero_forecast_consumption')
        self.assertIsNone(zero['runway_assumptions'])

        # No current reading: consumption forecast still returned, runway None.
        no_reading = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=None, trailing_days=7,
            minimum_days=7, horizon_days=7)
        self.assertEqual(no_reading['status'], 'ok')
        self.assertIs(no_reading['current_reading_supplied'], False)
        self.assertIsNone(no_reading['runway_days_projection'])
        self.assertEqual(no_reading['runway_unknown_reason'],
                         'current_reading_required')
        self.assertEqual(no_reading['runway_band_unknown_reason'],
                         'current_reading_required')

        # Invalid supplied reading delegates unknown handling to existing
        # runway; no numeric days invented; reason matches existing runway.
        invalid_reading = self._reading(
            'ten_gap', 'site-gap', fuel_level_l=-1.0)
        invalid = self.store.forecast_site(
            'ten_gap', 'site-gap', current_reading=invalid_reading,
            trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertEqual(invalid['status'], 'ok')
        expected_unknown = fuel_ingestion.runway(
            {**invalid_reading,
             'burn_lph': invalid['forecast_daily_litres_per_day'] / 24.0})
        self.assertTrue(expected_unknown.get('unknown'))
        self.assertIsNone(invalid['runway_days_projection'])
        self.assertIsNone(invalid['runway_hours_projection'])
        self.assertIsNone(invalid['runway_days_lower'])
        self.assertIsNone(invalid['runway_days_upper'])
        self.assertEqual(invalid['runway_unknown_reason'],
                         expected_unknown['reason'])
        self.assertEqual(invalid['runway_band_unknown_reason'],
                         expected_unknown['reason'])
        # Reading with matching scope absent is allowed; wrong scope errors.
        unscoped = self._reading()
        del unscoped['tenant_id']
        del unscoped['site_id']
        unscoped_result = self.store.forecast_site(
            'ten_a', 'site-a', current_reading=unscoped, trailing_days=7,
            minimum_days=7, horizon_days=7)
        self.assertEqual(unscoped_result['status'], 'insufficient_data')
        self.assertIs(unscoped_result['current_reading_supplied'], True)
        with self.assertRaises(ForecastValidationError) as caught:
            self.store.forecast_site(
                'ten_gap', 'site-gap', current_reading='not-an-object',
                trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertEqual(str(caught.exception),
                         'current_reading must be an object or null')
        secret_marker = 'SYNTHETIC-A353-SCOPE-SECRET-MARKER-5a9b'
        with self.assertRaises(ForecastScopeError) as caught:
            self.store.forecast_site(
                'ten_gap', 'site-gap',
                current_reading=self._reading(
                    tenant_id=f'token={secret_marker}', site_id='site-gap'),
                trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertEqual(str(caught.exception),
                         'current_reading scope does not match tenant/site')
        self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(ForecastScopeError):
            self.store.forecast_site(
                'ten_gap', 'site-gap',
                current_reading=self._reading('ten_gap', 'other-site'),
                trailing_days=7, minimum_days=7, horizon_days=7)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_clock_defaults_tenant_isolation_persistence_memory_privacy_and_pure_imports(self):
        # Cross-tenant same site/date series stay independent in data+forecast.
        self._record_window('ten_a', 'site-shared',
                            values_by_offset={offset: 1000
                                              for offset in range(-6, 1)})
        self._record_window('ten_b', 'site-shared',
                            values_by_offset={offset: 5000
                                              for offset in range(-6, 1)})
        forecast_a = self.store.forecast_site(
            'ten_a', 'site-shared', trailing_days=7, minimum_days=7,
            horizon_days=7)
        forecast_b = self.store.forecast_site(
            'ten_b', 'site-shared', trailing_days=7, minimum_days=7,
            horizon_days=7)
        self.assertEqual(forecast_a['tenant_id'], 'ten_a')
        self.assertEqual(forecast_b['tenant_id'], 'ten_b')
        self.assertEqual(forecast_a['trailing_average_litres_per_day'], 1000.0)
        self.assertEqual(forecast_b['trailing_average_litres_per_day'], 5000.0)
        self.assertTrue(all(row['litres'] == 1000.0 for row in
                            forecast_a['explicit_usage_records']))
        self.assertTrue(all(row['litres'] == 5000.0 for row in
                            forecast_b['explicit_usage_records']))
        self.assertEqual(len(self.store.list_daily_usage('ten_a', 'site-shared')),
                         7)
        self.assertEqual(len(self.store.list_daily_usage('ten_b', 'site-shared')),
                         7)
        self.assertIsNone(self.store.get_daily_usage(
            'ten_c', 'site-shared', BASE_DATE))
        self.assertEqual(self.store.list_daily_usage('ten_c', 'site-shared'), [])

        # Defaults: trailing 14 days / minimum 7 / horizon 7, constant usage.
        self._record_window(
            'ten_def', 'site-def',
            values_by_offset={offset: 2500 for offset in range(-13, 1)})
        default = self.store.forecast_site('ten_def', 'site-def')
        self.assertEqual(default['trailing_days'], DEFAULT_TRAILING_DAYS)
        self.assertEqual(default['minimum_days'], DEFAULT_MINIMUM_DAYS)
        self.assertEqual(default['horizon_days'], DEFAULT_HORIZON_DAYS)
        self.assertEqual(default['trailing_days'], 14)
        self.assertEqual(default['minimum_days'], 7)
        self.assertEqual(default['horizon_days'], 7)
        self.assertEqual(default['sample_count'], 14)
        self.assertIs(default['window_complete'], True)
        self.assertEqual(default['status'], 'ok')
        self.assertEqual(default['trailing_average_litres_per_day'], 2500.0)
        self.assertEqual(default['variance_litres_per_day'], 0.0)
        self.assertEqual(default['std_dev_litres_per_day'], 0.0)
        self.assertEqual(len(default['weekday_factors']), 7)
        self.assertTrue(all(row['sample_count'] == 2
                            and row['factor'] == 1.0
                            and row['average_litres_per_day'] == 2500.0
                            for row in default['weekday_factors']))
        self.assertTrue(all(row['forecast_litres_per_day'] == 2500.0
                            for row in default['horizon_forecast']))
        self.assertEqual(default['forecast_daily_litres_per_day'], 2500.0)
        self.assertEqual(default['confidence_band']['lower_litres_per_day'],
                         2500.0)
        self.assertEqual(default['confidence_band']['upper_litres_per_day'],
                         2500.0)
        self.assertIsNone(default['runway_days_projection'])
        self.assertEqual(default['runway_unknown_reason'],
                         'current_reading_required')
        self.assertEqual(default['runway_band_unknown_reason'],
                         'current_reading_required')

        # Explicit aware datetime/ISO/epoch timestamps with a raising clock.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotFuelForecastStore(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        recorded_time = clock_store.record_daily_usage(
            'ten_times', 'site-time', date(2026, 1, 2), 2000,
            at=aware.timestamp())
        self.assertEqual(recorded_time['usage_date'], '2026-01-02')
        self.assertEqual(recorded_time['recorded_at'], expected)
        self.assertEqual(
            clock_store.get_daily_usage(
                'ten_times', 'site-time', '2026-01-02'),
            recorded_time)
        for at_value in (aware, '2026-01-02T03:04:05Z',
                         '2026-01-02T11:04:05+08:00',
                         '2026-01-02T03:04:05+00:00', aware.timestamp()):
            forecast_time = clock_store.forecast_site(
                'ten_times', 'site-time', trailing_days=7, minimum_days=7,
                horizon_days=7, at=at_value)
            self.assertEqual(forecast_time['generated_at'], expected)
            self.assertEqual(forecast_time['as_of_date'], '2026-01-02')
            self.assertEqual(forecast_time['window_start_date'],
                             '2025-12-27')
            self.assertEqual(forecast_time['window_end_date'], '2026-01-02')
            self.assertEqual(forecast_time['status'], 'insufficient_data')
        for operation in (
                lambda: clock_store.record_daily_usage(
                    'ten_times', 'site-time', date(2026, 1, 2), 1000),
                lambda: clock_store.forecast_site('ten_times', 'site-time')):
            with self.assertRaises(ForecastValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Fuel forecast clock is invalid')
        # Reads need no clock.
        self.assertEqual(
            len(clock_store.list_daily_usage('ten_times', 'site-time')), 1)
        self.assertEqual(
            clock_store.get_daily_usage(
                'ten_times', 'site-time', '2026-01-02')['litres'], 2000.0)
        bad_at_values = (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                         'bad-time', True, float('nan'), float('inf'),
                         object())
        for bad_at in bad_at_values:
            with self.assertRaises(ForecastValidationError) as caught:
                clock_store.record_daily_usage(
                    'ten_times', 'site-time', date(2026, 1, 1), 1000,
                    at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            with self.assertRaises(ForecastValidationError) as caught:
                clock_store.forecast_site(
                    'ten_times', 'site-time', at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        self.assertEqual(
            len(clock_store.list_daily_usage('ten_times', 'site-time')), 1)

        # Invalid post-construction clocks fail safely; explicit at still works.
        bad_clocks = (
            lambda: datetime(2026, 1, 1),
            lambda: '2026-01-01T00:00:00',
            lambda: 'bad-time',
            lambda: float('nan'),
            lambda: float('inf'),
            lambda: True,
            lambda: object(),
            _boom,
        )
        for index, bad_clock in enumerate(bad_clocks):
            bad_store = PilotFuelForecastStore(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            with self.assertRaises(ForecastValidationError) as caught:
                bad_store.record_daily_usage(
                    'ten_bad_clock', 'site-x', date(2026, 1, 1), 1000)
            self.assertEqual(str(caught.exception),
                             'Fuel forecast clock is invalid')
            with self.assertRaises(ForecastValidationError) as caught:
                bad_store.forecast_site('ten_bad_clock', 'site-x')
            self.assertEqual(str(caught.exception),
                             'Fuel forecast clock is invalid')
            explicit = bad_store.record_daily_usage(
                'ten_bad_clock', 'site-x', date(2026, 1, 2), 1000, at=aware)
            self.assertEqual(explicit['recorded_at'], expected)
            explicit_forecast = bad_store.forecast_site(
                'ten_bad_clock', 'site-x', at=aware)
            self.assertEqual(explicit_forecast['generated_at'], expected)
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotFuelForecastStore(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')

        # Persistence over reopen, file privacy, memory/context/closed stores.
        before_close = self.store.list_daily_usage('ten_a', 'site-shared')
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        self.store.close()  # idempotent
        reopened = PilotFuelForecastStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.list_daily_usage('ten_a', 'site-shared'),
                         before_close)
        self.assertEqual(reopened.get_daily_usage(
            'ten_a', 'site-shared', BASE_DATE)['litres'], 1000.0)
        self.assertEqual(reopened.forecast_site(
            'ten_b', 'site-shared', trailing_days=7, minimum_days=7,
            horizon_days=7)['trailing_average_litres_per_day'], 5000.0)
        with self.assertRaises(ForecastConflict):
            reopened.record_daily_usage(
                'ten_a', 'site-shared', BASE_DATE, 1234, at=_dt(T0))
        connection = sqlite3.connect(self.store_path)
        try:
            self.assertEqual(
                connection.execute(
                    'SELECT COUNT(*) FROM pilot_fuel_usage_daily'
                ).fetchone()[0], 7 + 7 + 14)
        finally:
            connection.close()

        memory = PilotFuelForecastStore(':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        for offset in range(-6, 1):
            memory.record_daily_usage(
                'ten_mem', 'site-mem',
                BASE_DATE + timedelta(days=offset), 3000)
        mem_forecast = memory.forecast_site(
            'ten_mem', 'site-mem', trailing_days=7, minimum_days=7,
            horizon_days=7)
        self.assertEqual(mem_forecast['trailing_average_litres_per_day'],
                         3000.0)
        self.assertEqual(len(memory.list_daily_usage('ten_mem', 'site-mem')), 7)
        with PilotFuelForecastStore(
                ':memory:', now=lambda: T0) as scoped:
            scoped.record_daily_usage(
                'ten_scoped', 'site-scoped', BASE_DATE, 1000)
        with self.assertRaises(ForecastStorageError):
            scoped.get_daily_usage('ten_scoped', 'site-scoped', BASE_DATE)
        memory.close()
        for operation in (
                lambda: memory.record_daily_usage(
                    'ten_mem', 'site-mem', BASE_DATE + timedelta(days=1),
                    1000),
                lambda: memory.get_daily_usage(
                    'ten_mem', 'site-mem', BASE_DATE),
                lambda: memory.list_daily_usage('ten_mem', 'site-mem'),
                lambda: memory.forecast_site('ten_mem', 'site-mem')):
            with self.assertRaises(ForecastStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Fuel forecast storage unavailable')

        # Forecast parameter validation and no mutation on rejection.
        usage_before = self.store.list_daily_usage('ten_def', 'site-def')
        for bad_kwargs in (
                {'trailing_days': 6}, {'trailing_days': 91},
                {'trailing_days': True}, {'trailing_days': '7'},
                {'trailing_days': None}, {'trailing_days': 7.0},
                {'trailing_days': 7, 'minimum_days': 0},
                {'trailing_days': 7, 'minimum_days': 8},
                {'trailing_days': 7, 'minimum_days': True},
                {'trailing_days': 7, 'minimum_days': '7'},
                {'horizon_days': 0}, {'horizon_days': 31},
                {'horizon_days': True}, {'horizon_days': '7'},
                {'horizon_days': None}):
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(ForecastValidationError):
                    self.store.forecast_site('ten_def', 'site-def',
                                             **bad_kwargs)
        with self.assertRaises(ForecastValidationError) as caught:
            self.store.forecast_site('ten_def', 'site-def', trailing_days=6)
        self.assertEqual(str(caught.exception),
                         'trailing_days must be an integer from 7 to 90')
        with self.assertRaises(ForecastValidationError) as caught:
            self.store.forecast_site('ten_def', 'site-def', trailing_days=7,
                                     minimum_days=8)
        self.assertEqual(str(caught.exception),
                         'minimum_days must be an integer from 1 to 7')
        with self.assertRaises(ForecastValidationError) as caught:
            self.store.forecast_site('ten_def', 'site-def', horizon_days=31)
        self.assertEqual(str(caught.exception),
                         'horizon_days must be an integer from 1 to 30')
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(ForecastValidationError):
                self.store.forecast_site(bad_tenant, 'site-def')
        for bad_site in ('', None, '   ', 'bad\nsite', 'x' * 129, 12):
            with self.assertRaises(ForecastValidationError):
                self.store.forecast_site('ten_def', bad_site)
        self.assertEqual(self.store.list_daily_usage('ten_def', 'site-def'),
                         usage_before)

        # Public constants/exports and pure stdlib/SQLite/existing-runway imports.
        self.assertEqual(FORECAST_FORMAT,
                         'atlasiq-pilot-fuel-consumption-forecast')
        self.assertEqual(FORECAST_VERSION, 1)
        self.assertEqual(FORECAST_STATUSES, ('ok', 'insufficient_data'))
        self.assertEqual(INSUFFICIENT_REASONS, (
            'no_usage_records_in_window', 'insufficient_days',
            'missing_calendar_days'))
        self.assertEqual(WEEKDAY_NAMES, (
            'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
            'Saturday', 'Sunday'))
        self.assertEqual((MIN_TRAILING_DAYS, MAX_TRAILING_DAYS,
                          MIN_HORIZON_DAYS, MAX_HORIZON_DAYS),
                         (7, 90, 1, 30))
        self.assertEqual((DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT,
                          MAX_LIST_OFFSET), (500, 2000, 100000))
        self.assertEqual(CONFIDENCE_METHOD,
                         'one_sample_standard_deviation_band_descriptive')
        self.assertIn('not a calibrated confidence interval',
                      CONFIDENCE_INTERPRETATION)
        self.assertIn('fuel_ingestion.runway', RUNWAY_BASIS)
        for name in ('ForecastError', 'ForecastValidationError',
                     'ForecastConflict', 'ForecastScopeError',
                     'ForecastStorageError', 'PilotFuelForecastStore'):
            self.assertTrue(hasattr(forecast_mod, name), name)
        for constant in (MAX_TENANT_ID_LENGTH, MAX_SITE_ID_LENGTH,
                         MAX_ACTOR_LENGTH, MAX_LITRES):
            self.assertIsInstance(constant, (int, float))
        source = Path(forecast_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'math', 'os', 'pathlib', 're',
            'sqlite3', 'threading', 'time', 'fuel_ingestion', 'tenant_auth',
        })
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request', 'email'):
            self.assertFalse(hasattr(forecast_mod, forbidden), forbidden)
        self.assertIsInstance(
            re.fullmatch(r'^\d{4}-\d{2}-\d{2}$', BASE_DATE.isoformat()),
            re.Match)


if __name__ == '__main__':
    unittest.main()

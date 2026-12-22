"""A457 deterministic synthetic tests for pilot capacity forecast backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real usage,
accounts, customers, prices, network, provider, deployment, package installs,
email, notifications or external calls. Covers deterministic OLS linear
projection from caller-supplied synthetic samples to a caller-supplied
threshold, days-to-threshold from injected/explicit UTC instant, warning
flags/levels at exact boundaries, private SQLite/append-only audit events/
triggers, tenant isolation, bounds/caps and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_capacity_forecast as cf

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
MICRO = timedelta(microseconds=1)
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
FORECAST_A = 'pcf_' + 'a' * 24
FORECAST_B = 'pcf_' + 'b' * 24
SECRET_MARKER = 'SYNTHETIC-A457-SECRET-MARKER-29'
EMAIL_FIXTURE = 'synthetic.person@example.invalid'
PHONE_FIXTURE = '+61 400 555 019'
URL_FIXTURE = 'https://example.invalid/synthetic-capacity'


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


def samples_linear(start=BASE):
    return [
        {'observed_at': start, 'value': 100},
        {'observed_at': start + DAY, 'value': 110},
        {'observed_at': start + 2 * DAY, 'value': 120},
    ]


FORECAST_KEYS = {
    'forecast_id', 'tenant_id', 'resource_label', 'sample_count',
    'first_sample_at', 'last_sample_at', 'threshold', 'warning_days',
    'critical_days', 'evaluated_at', 'slope_per_day', 'intercept_usage',
    'projected_usage_at', 'days_to_threshold', 'status', 'warning_level',
    'warning_flags', 'is_threshold_reached', 'is_critical', 'is_warning',
    'warning_or_critical', 'latest_observed_usage', 'mean_observed_usage',
    'span_days', 'model_kind', 'record_source', 'modelled_only',
    'synthetic_only', 'notification_sent', 'email_sent', 'external_calls',
    'recorded', 'created_at', 'created_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'forecast_id', 'action', 'actor', 'at',
    'detail', 'record_source', 'notification_sent', 'email_sent',
    'external_calls',
}


class BaseCase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock(BASE + 2 * DAY))
        kwargs.setdefault('id_generator', DeterministicIds())
        store = cf.PilotCapacityForecastStore(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store


class ConstructorStorageTests(BaseCase):
    def test_constants_constructor_storage_aliases_bounds_and_closed(self):
        self.assertEqual(cf.FORECASTS_TABLE, 'pilot_capacity_forecasts')
        self.assertEqual(cf.EVENTS_TABLE, 'pilot_capacity_forecast_events')
        self.assertEqual(cf.FORECAST_ID_PREFIX, 'pcf_')
        self.assertEqual(cf.FORECAST_ID_PATTERN, r'^pcf_[0-9a-f]{24}$')
        self.assertEqual(cf.FORECAST_STATUSES, (
            'threshold_reached', 'projected_to_threshold',
            'not_projecting_to_threshold'))
        self.assertEqual(cf.WARNING_LEVELS, ('ok', 'warning', 'critical'))
        self.assertEqual(cf.WARNING_FLAGS, (
            'threshold_reached', 'threshold_within_critical_days',
            'threshold_within_warning_days', 'flat_or_declining_trend'))
        self.assertEqual(cf.EVENT_ACTIONS, ('forecast_created',))
        self.assertEqual(cf.MODEL_KIND,
                         'ordinary_least_squares_linear_trend')
        self.assertEqual(cf.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(cf.DEFAULT_WARNING_DAYS, 14)
        self.assertEqual(cf.DEFAULT_CRITICAL_DAYS, 7)
        self.assertEqual(cf.MAX_WARNING_DAYS, 3650)
        self.assertEqual(cf.MIN_SAMPLES, 2)
        self.assertEqual(cf.MAX_SAMPLES_PER_FORECAST, 200)
        self.assertEqual(cf.DEFAULT_MAX_FORECASTS_PER_TENANT, 5000)
        self.assertEqual(cf.HARD_MAX_FORECASTS_PER_TENANT, 20000)
        self.assertEqual(cf.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(cf.MAX_LIST_LIMIT, 500)
        self.assertEqual(cf.MAX_LIST_OFFSET, 100000)
        self.assertEqual(cf.REDACTED, '[REDACTED]')
        self.assertIs(cf.PilotCapacityForecastRegistry,
                      cf.PilotCapacityForecastStore)
        self.assertIs(cf.CapacityForecastRegistry,
                      cf.PilotCapacityForecastStore)
        self.assertIs(cf.CapacityForecastStore,
                      cf.PilotCapacityForecastStore)
        self.assertEqual(cf.CapacityForecastValidationError.status, 422)
        self.assertEqual(cf.CapacityForecastNotFoundError.status, 404)
        self.assertEqual(cf.CapacityForecastConflictError.status, 409)
        self.assertEqual(cf.CapacityForecastLimitError.status, 409)
        self.assertEqual(cf.CapacityForecastStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    cf.CapacityForecastValidationError):
                cf.PilotCapacityForecastStore(':memory:', now=bad_now)
        for bad_gen in (42, 'ids', []):
            with self.assertRaises(
                    cf.CapacityForecastValidationError):
                cf.PilotCapacityForecastStore(
                    ':memory:', id_generator=bad_gen)
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(
                    cf.CapacityForecastValidationError) as caught:
                cf.PilotCapacityForecastStore(
                    ':memory:', max_forecasts_per_tenant=bad_max)
            self.assertIn('max_forecasts_per_tenant', str(caught.exception))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        cf.CapacityForecastStorageError) as caught:
                    cf.PilotCapacityForecastStore(bad_path)
                self.assertEqual(str(caught.exception),
                                 'Capacity forecast storage unavailable')

        with cf.PilotCapacityForecastStore(
                ':memory:', now=FakeClock(BASE + 2 * DAY),
                id_generator=DeterministicIds()) as store:
            created = store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200)
            self.assertEqual(created['forecast_id'], 'pcf_' + f'{0:024x}')
            self.assertEqual(
                store.get_forecast(TENANT_A, created['forecast_id']),
                created)
        store.close()
        store.close()
        calls = (
            lambda: store.evaluate(
                TENANT_A, samples=samples_linear(), threshold=200),
            lambda: store.preview_forecast(
                TENANT_A, samples=samples_linear(), threshold=200),
            lambda: store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200),
            lambda: store.get_forecast(TENANT_A, FORECAST_A),
            lambda: store.list_forecasts(TENANT_A),
            lambda: store.list_events(TENANT_A),
            lambda: store.list_history(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    cf.CapacityForecastStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Capacity forecast storage unavailable')

    def test_id_generator_collision_retry_invalid_and_exhaustion(self):
        def raising(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        bad = self.make_store(id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(
                cf.CapacityForecastValidationError) as caught:
            bad.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200)
        self.assertEqual(str(caught.exception),
                         'Capacity forecast id generator is invalid')
        self.assertEqual(bad.list_forecasts(TENANT_A)['items'], [])
        self.assertEqual(bad.list_events(TENANT_A), [])

        raising_store = self.make_store(id_generator=raising)
        with self.assertRaises(
                cf.CapacityForecastValidationError) as caught:
            raising_store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200)
        self.assertEqual(str(caught.exception),
                         'Capacity forecast id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising_store.list_forecasts(TENANT_A)['items'], [])
        self.assertEqual(raising_store.list_events(TENANT_A), [])

        retry = self.make_store(
            id_generator=DeterministicIds(
                [FORECAST_A, FORECAST_A, FORECAST_B]))
        first = retry.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200)
        second = retry.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200)
        self.assertEqual(first['forecast_id'], FORECAST_A)
        self.assertEqual(second['forecast_id'], FORECAST_B)
        self.assertEqual(len(retry.list_forecasts(TENANT_A)['items']), 2)
        other_tenant = retry.create_forecast(
            TENANT_B, samples=samples_linear(), threshold=200,
            forecast_id=FORECAST_A)
        self.assertEqual(other_tenant['forecast_id'], FORECAST_A)

        exhausted = self.make_store(
            id_generator=lambda prefix: FORECAST_A)
        exhausted.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200)
        with self.assertRaises(
                cf.CapacityForecastStorageError) as caught:
            exhausted.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200)
        self.assertEqual(str(caught.exception),
                         'Could not allocate capacity forecast id')
        self.assertEqual(
            len(exhausted.list_forecasts(TENANT_A)['items']), 1)
        self.assertEqual(len(exhausted.list_events(TENANT_A)), 1)


class ProjectionTests(BaseCase):
    def test_linear_projection_warning_boundaries_statuses_and_clock(self):
        store = self.make_store()
        at_day2 = BASE + 2 * DAY
        base = {
            'samples': samples_linear(),
            'threshold': 200,
            'resource_label': '  Synthetic   Capacity  ',
            'warning_days': 14,
            'critical_days': 7,
        }
        preview = store.evaluate(TENANT_A, at=at_day2, **base)
        self.assertEqual(set(preview), FORECAST_KEYS)
        self.assertIsNone(preview['forecast_id'])
        self.assertIs(preview['recorded'], False)
        self.assertIsNone(preview['created_at'])
        self.assertIsNone(preview['created_by'])
        self.assertEqual(preview['tenant_id'], TENANT_A)
        self.assertEqual(preview['resource_label'], 'Synthetic   Capacity')
        self.assertEqual(preview['sample_count'], 3)
        self.assertEqual(preview['first_sample_at'], iso(BASE))
        self.assertEqual(preview['last_sample_at'], iso(BASE + 2 * DAY))
        self.assertEqual(preview['threshold'], 200.0)
        self.assertEqual(preview['warning_days'], 14.0)
        self.assertEqual(preview['critical_days'], 7.0)
        self.assertEqual(preview['evaluated_at'], iso(at_day2))
        self.assertEqual(preview['slope_per_day'], 10.0)
        self.assertEqual(preview['intercept_usage'], 100.0)
        self.assertEqual(preview['projected_usage_at'], 120.0)
        self.assertEqual(preview['days_to_threshold'], 8.0)
        self.assertEqual(preview['status'], 'projected_to_threshold')
        self.assertEqual(preview['warning_level'], 'warning')
        self.assertEqual(preview['warning_flags'],
                         ['threshold_within_warning_days'])
        self.assertFalse(preview['is_threshold_reached'])
        self.assertFalse(preview['is_critical'])
        self.assertTrue(preview['is_warning'])
        self.assertTrue(preview['warning_or_critical'])
        self.assertEqual(preview['latest_observed_usage'], 120.0)
        self.assertEqual(preview['mean_observed_usage'], 110.0)
        self.assertEqual(preview['span_days'], 2.0)
        self.assertEqual(preview['model_kind'],
                         'ordinary_least_squares_linear_trend')
        self.assertEqual(preview['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(preview['modelled_only'], True)
        self.assertIs(preview['synthetic_only'], True)
        self.assertIs(preview['notification_sent'], False)
        self.assertIs(preview['email_sent'], False)
        self.assertEqual(preview['external_calls'], 0)

        # Exact inclusive critical/warning/ok boundaries.
        critical = store.evaluate(
            TENANT_A, at=BASE + 3 * DAY, samples=samples_linear(),
            threshold=200)
        self.assertEqual(critical['projected_usage_at'], 130.0)
        self.assertEqual(critical['days_to_threshold'], 7.0)
        self.assertEqual(critical['warning_level'], 'critical')
        self.assertEqual(critical['warning_flags'],
                         ['threshold_within_critical_days'])
        self.assertTrue(critical['is_critical'])
        self.assertFalse(critical['is_warning'])

        warning = store.evaluate(
            TENANT_A, at=BASE + 3 * DAY, samples=samples_linear(),
            threshold=270)
        self.assertEqual(warning['days_to_threshold'], 14.0)
        self.assertEqual(warning['warning_level'], 'warning')
        self.assertEqual(warning['warning_flags'],
                         ['threshold_within_warning_days'])

        ok = store.evaluate(
            TENANT_A, at=BASE + 3 * DAY, samples=samples_linear(),
            threshold=271)
        self.assertEqual(ok['days_to_threshold'], 14.1)
        self.assertEqual(ok['warning_level'], 'ok')
        self.assertEqual(ok['warning_flags'], [])
        self.assertFalse(ok['warning_or_critical'])
        self.assertFalse(ok['is_warning'])

        just_more = store.evaluate(
            TENANT_A, at=BASE + 3 * DAY, samples=samples_linear(),
            threshold=200.1)
        self.assertEqual(just_more['days_to_threshold'], 7.01)
        self.assertEqual(just_more['warning_level'], 'warning')

        # Threshold reached already at evaluation instant.
        for threshold in (120, 100, 50):
            reached = store.evaluate(
                TENANT_A, at=at_day2, samples=samples_linear(),
                threshold=threshold)
            self.assertEqual(reached['status'], 'threshold_reached')
            self.assertEqual(reached['days_to_threshold'], 0.0)
            self.assertEqual(reached['warning_level'], 'critical')
            self.assertEqual(reached['warning_flags'], ['threshold_reached'])
            self.assertTrue(reached['is_threshold_reached'])
            self.assertTrue(reached['is_critical'])
            self.assertTrue(reached['warning_or_critical'])

        # Flat and declining slopes do not project to threshold.
        declining = store.evaluate(
            TENANT_A, at=at_day2,
            samples=[
                {'observed_at': BASE, 'value': 100},
                {'observed_at': BASE + DAY, 'value': 90},
                {'observed_at': BASE + 2 * DAY, 'value': 80},
            ], threshold=200)
        self.assertEqual(declining['slope_per_day'], -10.0)
        self.assertEqual(declining['projected_usage_at'], 80.0)
        self.assertEqual(declining['status'], 'not_projecting_to_threshold')
        self.assertIsNone(declining['days_to_threshold'])
        self.assertEqual(declining['warning_level'], 'ok')
        self.assertEqual(declining['warning_flags'],
                         ['flat_or_declining_trend'])
        self.assertFalse(declining['warning_or_critical'])
        flat = store.evaluate(
            TENANT_A, at=at_day2,
            samples=[
                {'observed_at': BASE, 'value': 50},
                {'observed_at': BASE + 2 * DAY, 'value': 50},
            ], threshold=100)
        self.assertEqual(flat['slope_per_day'], 0.0)
        self.assertEqual(flat['status'], 'not_projecting_to_threshold')
        self.assertEqual(flat['warning_flags'],
                         ['flat_or_declining_trend'])
        flat_reached = store.evaluate(
            TENANT_A, at=at_day2,
            samples=[
                {'observed_at': BASE, 'value': 50},
                {'observed_at': BASE + 2 * DAY, 'value': 50},
            ], threshold=50)
        self.assertEqual(flat_reached['status'], 'threshold_reached')
        self.assertEqual(flat_reached['warning_flags'],
                         ['threshold_reached'])

        # Stress synthetic-only / modelled flags and no raw sample echoes.
        with_markers = [
            {'observed_at': BASE, 'value': 100,
             'subject_label': SECRET_MARKER, 'email': EMAIL_FIXTURE,
             'phone': PHONE_FIXTURE, 'url': URL_FIXTURE},
            {'observed_at': BASE + 2 * DAY, 'value': 120,
             'comment': SECRET_MARKER},
        ]
        marked = store.evaluate(
            TENANT_A, at=at_day2, samples=with_markers,
            threshold=200, resource_label='Synthetic Clean Label')
        serialized = json.dumps(marked, sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assertNotIn(marker, serialized)

        # Injected clock and explicit aware/ISO/epoch formats.
        self.assertEqual(store.evaluate(TENANT_A, **base), preview)
        plus8 = timezone(timedelta(hours=8))
        self.assertEqual(store.evaluate(
            TENANT_A, at=at_day2.astimezone(plus8), **base), preview)
        self.assertEqual(store.evaluate(
            TENANT_A, at='2026-12-24T08:00:00+08:00', **base), preview)
        self.assertEqual(store.evaluate(
            TENANT_A, at=iso(at_day2), **base), preview)
        self.assertEqual(store.evaluate(
            TENANT_A, at=at_day2.timestamp(), **base), preview)
        self.assertEqual(len(store.list_forecasts(TENANT_A)['items']), 0)
        self.assertEqual(len(store.list_events(TENANT_A)), 0)

    def test_projection_validation_fixed_errors_and_redaction(self):
        store = self.make_store()
        at = BASE + 2 * DAY
        valid = {'samples': samples_linear(), 'threshold': 200}

        def safe_error(operation, error_type=cf.CapacityForecastError):
            with self.assertRaises(error_type) as caught:
                operation()
            text = str(caught.exception)
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker, text)
            return caught.exception

        error = safe_error(lambda: store.evaluate(
            None, at=at, **valid), cf.CapacityForecastValidationError)
        self.assertEqual(str(error), 'A valid tenant_id is required')
        for bad_tenant in (123, '', ' tenant', 'tenant ', 'a b', 'a\tb',
                           't' * 201, ['tenant'],
                           'token=' + SECRET_MARKER):
            safe_error(lambda value=bad_tenant: store.evaluate(
                value, at=at, **valid),
                cf.CapacityForecastValidationError)
        error = safe_error(lambda: store.evaluate(
            'token=' + SECRET_MARKER, at=at, **valid),
            cf.CapacityForecastValidationError)
        self.assertEqual(str(error),
                         'tenant_id must not contain secret or personal data')

        for bad_samples, message in (
                ('not-a-list', 'samples must be a list or tuple'),
                ([], 'At least two samples are required'),
                ([{'observed_at': BASE, 'value': 1}],
                 'At least two samples are required'),
                ([{'observed_at': BASE, 'value': 1}] * 201,
                 'At most 200 samples are accepted'),
        ):
            error = safe_error(lambda value=bad_samples: store.evaluate(
                TENANT_A, at=at, samples=value, threshold=200),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error), message)
        for bad_sample, message in (
                (None, 'Sample must be a mapping'),
                (42, 'Sample must be a mapping'),
                ({'value': 1}, 'observed_at must be a timezone-aware timestamp'),
                ({'observed_at': datetime(2026, 12, 22), 'value': 1},
                 'observed_at must be a timezone-aware timestamp'),
                ({'observed_at': 'bad', 'value': 1},
                 'observed_at must be a timezone-aware timestamp'),
                ({'observed_at': BASE, 'value': 1,
                  'tenant_id': TENANT_B},
                 'Sample scope does not match tenant_id'),
                ({'observed_at': BASE, 'value': -1},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': True},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': None},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': '1'},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': math.inf},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': math.nan},
                 'Sample value must be a finite non-negative number'),
                ({'observed_at': BASE, 'value': 1e16},
                 'Sample value must be a finite non-negative number'),
        ):
            good = {'observed_at': BASE + DAY, 'value': 2}
            error = safe_error(lambda bad=bad_sample: store.evaluate(
                TENANT_A, at=at, samples=[bad, good], threshold=200),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error), message)
        error = safe_error(lambda: store.evaluate(
            TENANT_A, at=at, samples=[
                {'observed_at': at + MICRO, 'value': 1},
                {'observed_at': at, 'value': 2},
            ], threshold=200), cf.CapacityForecastValidationError)
        self.assertEqual(
            str(error),
            'Sample observed_at must not be after the evaluation time')
        error = safe_error(lambda: store.evaluate(
            TENANT_A, at=at, samples=[
                {'observed_at': BASE, 'value': 1},
                {'observed_at': BASE, 'value': 2},
            ], threshold=200), cf.CapacityForecastValidationError)
        self.assertEqual(str(error), 'Sample timestamps must be distinct')
        # Own-tenant sample scope accepted and equal timestamp at eval allowed.
        equal_positions = [
            {'observed_at': BASE, 'value': 0, 'tenant_id': TENANT_A},
            {'observed_at': at, 'value': 10, 'tenant_id': TENANT_A},
        ]
        equal_at_eval = store.evaluate(
            TENANT_A, at=at, samples=equal_positions, threshold=20)
        self.assertEqual(equal_at_eval['slope_per_day'], 5.0)
        self.assertEqual(equal_at_eval['days_to_threshold'], 2.0)

        for bad_threshold in (None, 0, -1, -0.5, True, False, '5', [],
                              math.inf, math.nan, 1e16):
            error = safe_error(lambda value=bad_threshold: store.evaluate(
                TENANT_A, at=at, samples=samples_linear(), threshold=value),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error),
                             'threshold must be a finite positive number')
        for kw, bad_value, message in (
                ('warning_days', 0,
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('warning_days', -1,
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('warning_days', True,
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('warning_days', '14',
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('warning_days', 3651,
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('warning_days', math.nan,
                 'warning_days must be a finite number from 0 to 3650 days'),
                ('critical_days', -1,
                 'critical_days must be a finite number from 0 to 3650 days'),
                ('critical_days', True,
                 'critical_days must be a finite number from 0 to 3650 days'),
                ('critical_days', '7',
                 'critical_days must be a finite number from 0 to 3650 days'),
                ('critical_days', 14,
                 'critical_days must be less than warning_days'),
                ('critical_days', 15,
                 'critical_days must be less than warning_days'),
        ):
            kwargs = {'samples': samples_linear(), 'threshold': 200}
            kwargs[kw] = bad_value
            error = safe_error(lambda kwargs=kwargs: store.evaluate(
                TENANT_A, at=at, **kwargs),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error), message)
        zero_critical = store.evaluate(
            TENANT_A, at=at, samples=samples_linear(), threshold=130,
            warning_days=1, critical_days=0)
        self.assertEqual(zero_critical['warning_level'], 'warning')

        for bad_label in (None, 123, '', '   ', 'bad\nlabel', 'x' * 121,
                          'token=' + SECRET_MARKER, EMAIL_FIXTURE,
                          PHONE_FIXTURE, URL_FIXTURE):
            error = safe_error(lambda value=bad_label: store.evaluate(
                TENANT_A, at=at, samples=samples_linear(), threshold=200,
                resource_label=value), cf.CapacityForecastValidationError)
            if isinstance(bad_label, str) and (
                    bad_label in (SECRET_MARKER, EMAIL_FIXTURE,
                                  PHONE_FIXTURE, URL_FIXTURE)
                    or 'token=' in bad_label):
                self.assertEqual(
                    str(error),
                    'resource_label must not contain secret or personal data')
            self.assertNotIn(SECRET_MARKER, str(error))

        error = safe_error(lambda: store.evaluate(
            TENANT_A, at=at, samples=samples_linear(), threshold=200,
            email=EMAIL_FIXTURE),
            cf.CapacityForecastValidationError)
        self.assertEqual(str(error), 'Unsupported fields are not accepted')
        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            error = safe_error(lambda value=bad_at: store.evaluate(
                TENANT_A, at=value, samples=samples_linear(),
                threshold=200), cf.CapacityForecastValidationError)
            self.assertEqual(str(error),
                             'at must be a timezone-aware timestamp')
        for bad_clock in (math.nan, math.inf, -math.inf, True, False,
                          'bad', None, [], datetime(2026, 12, 22)):
            bad_store = self.make_store(now=FakeClock(bad_clock))
            error = safe_error(lambda s=bad_store: s.evaluate(
                TENANT_A, samples=samples_linear(), threshold=200),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error),
                             'Capacity forecast clock is invalid')

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = self.make_store(now=raising_clock)
        error = safe_error(lambda: raising.evaluate(
            TENANT_A, samples=samples_linear(), threshold=200),
            cf.CapacityForecastValidationError)
        self.assertEqual(str(error), 'Capacity forecast clock is invalid')

        # Unknown sample labels are ignored, not echoed; actor validation.
        for bad_id in ('', 'pcf_', 'pcf_123', 'PCF_' + 'a' * 24,
                       'tkt_' + 'a' * 24, 'pcf_' + 'G' * 24,
                       'pcf_' + 'a' * 25, 123, []):
            error = safe_error(lambda value=bad_id: store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                at=at, forecast_id=value),
                cf.CapacityForecastValidationError)
            self.assertEqual(str(error), 'forecast_id is invalid')
        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            error = safe_error(lambda value=bad_actor: store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                at=at, actor=value), cf.CapacityForecastValidationError)
            self.assertEqual(str(error), 'actor is invalid')


class PersistenceAuditTests(BaseCase):
    def test_create_records_events_actor_redaction_conflicts_and_isolation(self):
        store = self.make_store()
        created = store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200,
            resource_label='  Synthetic   Capacity  ', actor='  ops-admin  ',
            forecast_id=FORECAST_A)
        self.assertEqual(set(created), FORECAST_KEYS)
        self.assertEqual(created['forecast_id'], FORECAST_A)
        self.assertIs(created['recorded'], True)
        self.assertEqual(created['resource_label'], 'Synthetic   Capacity')
        self.assertEqual(created['created_at'], iso(BASE + 2 * DAY))
        self.assertEqual(created['created_by'], 'ops-admin')
        self.assertEqual(created['evaluated_at'], iso(BASE + 2 * DAY))
        self.assertEqual(created['days_to_threshold'], 8.0)
        self.assertEqual(created['warning_level'], 'warning')
        self.assertEqual(
            store.get_forecast(TENANT_A, FORECAST_A), created)
        self.assertIsNone(store.get_forecast(TENANT_B, FORECAST_A))

        with self.assertRaises(cf.CapacityForecastConflictError) as caught:
            store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                at=BASE + 2 * DAY, forecast_id=FORECAST_A)
        self.assertEqual(str(caught.exception),
                         'Capacity forecast already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(len(store.list_forecasts(TENANT_A)['items']), 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['forecast_id'], FORECAST_A)
        self.assertEqual(event['action'], 'forecast_created')
        self.assertEqual(event['actor'], 'ops-admin')
        self.assertEqual(event['at'], iso(BASE + 2 * DAY))
        self.assertEqual(event['detail'], {
            'critical_days': 7.0,
            'days_to_threshold': 8.0,
            'notification_sent': False,
            'projected_usage_at': 120.0,
            'sample_count': 3,
            'status': 'projected_to_threshold',
            'threshold': 200.0,
            'warning_days': 14.0,
            'warning_flags': ['threshold_within_warning_days'],
            'warning_level': 'warning',
        })
        self.assertEqual(event['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(event['notification_sent'], False)
        self.assertIs(event['email_sent'], False)
        self.assertEqual(event['external_calls'], 0)

        # Tenant B same explicit id is independent; tenant isolation reads.
        tenant_b = store.create_forecast(
            TENANT_B, samples=samples_linear(), threshold=200,
            actor='  b-admin  ', forecast_id=FORECAST_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['forecast_id'], FORECAST_A)
        self.assertEqual(tenant_b['created_by'], 'b-admin')
        self.assertEqual(store.get_forecast(TENANT_B, FORECAST_A),
                         tenant_b)
        self.assertEqual(store.get_forecast(TENANT_A, FORECAST_A), created)
        self.assertIsNone(store.get_forecast(TENANT_C, FORECAST_A))
        self.assertEqual(store.list_forecasts(TENANT_C), {
            'items': [], 'count': 0})
        self.assertEqual(store.list_forecasts(TENANT_C)['items'], [])
        self.assertEqual(store.list_events(TENANT_B)[0]['actor'], 'b-admin')
        self.assertEqual(store.list_events(TENANT_C), [])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_A
            for item in store.list_forecasts(TENANT_A)['items']))

        # Redaction and sample label hygiene; record alias uses deterministic id.
        marked_samples = [
            {'observed_at': BASE, 'value': 100,
             'subject_label': SECRET_MARKER, 'email': EMAIL_FIXTURE,
             'phone': PHONE_FIXTURE, 'url': URL_FIXTURE},
            {'observed_at': BASE + 2 * DAY, 'value': 120,
             'comment': EMAIL_FIXTURE},
        ]
        redacted_actor = store.record_forecast(
            TENANT_A, samples=marked_samples, threshold=200,
            resource_label='Synthetic Redacted Actor',
            actor='token=' + SECRET_MARKER)
        self.assertEqual(redacted_actor['created_by'], cf.REDACTED)
        self.assertEqual(redacted_actor['forecast_id'], 'pcf_' + f'{0:024x}')
        for actor_marker in (EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE):
            redacted = store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                resource_label='Synthetic Redacted Label',
                actor=actor_marker)
            self.assertEqual(redacted['created_by'], cf.REDACTED)
        serialized = json.dumps(
            [store.list_forecasts(TENANT_A, limit=500),
             store.list_events(TENANT_A, limit=500)], sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assertNotIn(marker, serialized)
        self.assertEqual(len(store.list_events(TENANT_A)), 5)

    def test_list_filters_order_pagination_and_event_aliases(self):
        clock = FakeClock(BASE + 2 * DAY)
        store = self.make_store(now=clock)
        store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200,
            resource_label='Synthetic Capacity', at=BASE + 2 * DAY,
            forecast_id=FORECAST_B)
        clock.value = BASE + 3 * DAY
        store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200,
            resource_label='Synthetic Capacity', actor='ops')
        clock.value = BASE + 3 * DAY + MICRO
        store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=120,
            resource_label='Synthetic Other', at=BASE + 3 * DAY + MICRO)
        store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=1000,
            resource_label='Synthetic Terciary', at=BASE + 3 * DAY + 2 * MICRO)
        store.create_forecast(
            TENANT_B, samples=samples_linear(), threshold=120,
            resource_label='Synthetic Capacity', at=BASE + 2 * DAY)

        all_items = store.list_forecasts(TENANT_A, limit=500)
        self.assertEqual(all_items['count'], 4)
        self.assertEqual(
            [(item['evaluated_at'], item['forecast_id'])
             for item in all_items['items']],
            [(iso(BASE + 3 * DAY + 2 * MICRO), 'pcf_' + f'{2:024x}'),
             (iso(BASE + 3 * DAY + MICRO), 'pcf_' + f'{1:024x}'),
             (iso(BASE + 3 * DAY), 'pcf_' + f'{0:024x}'),
             (iso(BASE + 2 * DAY), FORECAST_B)])
        self.assertEqual(
            [item['forecast_id'] for item in all_items['items']],
            ['pcf_' + f'{2:024x}', 'pcf_' + f'{1:024x}',
             'pcf_' + f'{0:024x}', FORECAST_B])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_A for item in all_items['items']))

        # Filters: resource label normalized, warning_level/status exact.
        by_label = store.list_forecasts(
            TENANT_A, resource_label='  synthetic   capacity  ', limit=500)
        self.assertEqual(by_label['count'], 2)
        self.assertEqual([item['forecast_id'] for item in by_label['items']],
                         ['pcf_' + f'{0:024x}', FORECAST_B])
        self.assertEqual(
            store.list_forecasts(
                TENANT_A, warning_level='critical', limit=500)['count'], 2)
        self.assertEqual(
            store.list_forecasts(
                TENANT_A, status='projected_to_threshold',
                limit=500)['count'], 3)
        self.assertEqual(
            store.list_forecasts(
                TENANT_A, status='threshold_reached',
                warning_level='critical', resource_label='synthetic other',
                limit=500)['count'], 1)
        self.assertEqual(
            store.list_forecasts(
                TENANT_A, resource_label='missing', limit=500)['count'], 0)
        self.assertEqual(
            store.list_forecasts(
                TENANT_A, status='not_projecting_to_threshold',
                limit=500)['count'], 0)

        ids = [item['forecast_id'] for item in all_items['items']]
        for offset in range(len(ids) + 2):
            page = store.list_forecasts(
                TENANT_A, limit=1, offset=offset)
            self.assertEqual(
                [item['forecast_id'] for item in page['items']],
                ids[offset:offset + 1])
            self.assertEqual(page['count'],
                             len(ids[offset:offset + 1]))
        self.assertEqual(
            store.list_forecasts(TENANT_A, limit=500, offset=100000),
            {'items': [], 'count': 0})
        self.assertEqual(
            store.list_forecasts(TENANT_B)['items'][0]['forecast_id'],
            'pcf_' + f'{3:024x}')
        for kwargs, message in (
                ({'limit': 0},
                 'limit must be an integer from 1 to 500'),
                ({'limit': 501},
                 'limit must be an integer from 1 to 500'),
                ({'limit': True},
                 'limit must be an integer from 1 to 500'),
                ({'offset': -1},
                 'offset must be an integer from 0 to 100000'),
                ({'offset': 100001},
                 'offset must be an integer from 0 to 100000'),
                ({'warning_level': 'urgent'},
                 'warning_level must be one of: ok, warning, critical'),
                ({'status': 'bad'},
                 'status must be one of: threshold_reached, '
                 'projected_to_threshold, not_projecting_to_threshold'),
                ({'resource_label': ''},
                 'resource_label must not be empty'),
        ):
            with self.assertRaises(
                    cf.CapacityForecastValidationError) as caught:
                store.list_forecasts(TENANT_A, **kwargs)
            self.assertEqual(str(caught.exception), message)

        # Events chronological, aliases, filters and pagination.
        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual([row['event_id'] for row in events], [1, 2, 3, 4])
        self.assertEqual(store.list_history(TENANT_A, limit=500), events)
        self.assertEqual(store.list_audit(TENANT_A, limit=500), events)
        self.assertEqual(store.forecast_history(TENANT_A, limit=500), events)
        self.assertEqual(
            [row['event_id'] for row in store.list_events(
                TENANT_A, FORECAST_B, limit=500)], [1])
        self.assertEqual(
            len(store.list_events(
                TENANT_A, action='forecast_created', limit=500)), 4)
        self.assertEqual(
            store.list_events(
                TENANT_A, action='forecast_created', limit=500, offset=100000),
            [])
        for offset in range(len(events) + 2):
            page = store.list_events(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, events[offset:offset + 2])
        for kwargs, message in (
                ({'action': 'deleted'},
                 'action must be one of: forecast_created'),
                ({'limit': 0},
                 'limit must be an integer from 1 to 500'),
                ({'limit': 501},
                 'limit must be an integer from 1 to 500'),
                ({'offset': -1},
                 'offset must be an integer from 0 to 100000'),
                ({'offset': True},
                 'offset must be an integer from 0 to 100000'),
        ):
            with self.assertRaises(
                    cf.CapacityForecastValidationError) as caught:
                store.list_events(TENANT_A, **kwargs)
            self.assertEqual(str(caught.exception), message)
        with self.assertRaises(
                cf.CapacityForecastValidationError) as caught:
            store.list_events(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'forecast_id is invalid')
        with self.assertRaises(
                cf.CapacityForecastValidationError) as caught:
            store.get_forecast(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'forecast_id is invalid')
        self.assertEqual(
            [row['tenant_id'] for row in store.list_events(TENANT_B)],
            [TENANT_B])
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_C), [])

    def test_cap_atomic_rollback_and_tenant_independence(self):
        store = self.make_store(max_forecasts_per_tenant=1)
        first = store.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200,
            at=BASE + 2 * DAY)
        self.assertEqual(first['forecast_id'], 'pcf_' + f'{0:024x}')
        with self.assertRaises(cf.CapacityForecastLimitError) as caught:
            store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                at=BASE + 2 * DAY)
        self.assertEqual(str(caught.exception),
                         'Capacity forecast limit reached for this tenant')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(len(store.list_forecasts(TENANT_A)['items']), 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)
        # Tenant B has its own cap; own id starts at its own generator index.
        second = store.create_forecast(
            TENANT_B, samples=samples_linear(), threshold=200,
            at=BASE + 2 * DAY)
        self.assertEqual(second['forecast_id'], 'pcf_' + f'{1:024x}')
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(len(store.list_forecasts(TENANT_A)['items']), 1)

        # Explicit-id conflict before insert leaves no extra event/row.
        roomy = self.make_store(max_forecasts_per_tenant=5)
        roomy.create_forecast(
            TENANT_A, samples=samples_linear(), threshold=200,
            at=BASE + 2 * DAY, forecast_id=FORECAST_A)
        with self.assertRaises(cf.CapacityForecastConflictError):
            roomy.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=200,
                at=BASE + 2 * DAY, forecast_id=FORECAST_A)
        self.assertEqual(len(roomy.list_forecasts(TENANT_A)['items']), 1)
        self.assertEqual(len(roomy.list_events(TENANT_A)), 1)


class PersistenceHygieneTests(BaseCase):
    def test_persistence_perms_schema_raw_bytes_triggers_reopen(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-capacity' / 'pilot.sqlite3'
            clock = FakeClock(BASE + 2 * DAY)
            store = cf.PilotCapacityForecastStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            samples = [
                {'observed_at': BASE, 'value': 100,
                 'subject_label': EMAIL_FIXTURE, 'secret_token': SECRET_MARKER,
                 'phone': PHONE_FIXTURE, 'url': URL_FIXTURE},
                {'observed_at': BASE + 2 * DAY, 'value': 120,
                 'comment': SECRET_MARKER},
            ]
            created = store.create_forecast(
                TENANT_A, samples=samples, threshold=200,
                resource_label='Synthetic Capacity', actor='ops-admin')
            self.assertEqual(created['forecast_id'], 'pcf_' + f'{0:024x}')
            clock.value = BASE + 2 * DAY + MICRO
            created_redacted = store.create_forecast(
                TENANT_A, samples=samples_linear(), threshold=120,
                resource_label='Synthetic Reached',
                actor='token=' + SECRET_MARKER)
            self.assertEqual(created_redacted['created_by'], cf.REDACTED)
            self.assertEqual(created_redacted['status'], 'threshold_reached')
            events = store.list_events(TENANT_A, limit=500)
            self.assertEqual(len(events), 2)
            event_ids = [row['event_id'] for row in events]

            columns = set()
            for table in (cf.FORECASTS_TABLE, cf.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            expected = {
                'tenant_id', 'forecast_id', 'resource_label', 'resource_key',
                'threshold', 'warning_days', 'critical_days', 'sample_count',
                'first_sample_at', 'last_sample_at', 'evaluated_at',
                'slope_per_day', 'intercept_usage', 'projected_usage_at',
                'days_to_threshold', 'status', 'warning_level',
                'warning_flags_json', 'latest_observed_usage',
                'mean_observed_usage', 'span_days', 'created_at',
                'created_by', 'event_id', 'action', 'actor', 'at', 'detail',
            }
            self.assertEqual(columns, expected)
            self.assertEqual(len(columns), 28)
            for forbidden in (
                    'email', 'phone', 'password', 'token', 'secret', 'subject',
                    'comment', 'customer', 'contact', 'price', 'cost',
                    'currency', 'notes', 'raw_samples', 'sample_values',
                    'notification', 'mail'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            raw_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), raw_bytes)

            # All retention/append-only triggers reject tampering.
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'UPDATE pilot_capacity_forecasts SET threshold=1 '
                    'WHERE tenant_id=? AND forecast_id=?',
                    (TENANT_A, created['forecast_id']))
            store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'DELETE FROM pilot_capacity_forecasts '
                    'WHERE tenant_id=? AND forecast_id=?',
                    (TENANT_A, created['forecast_id']))
            store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'UPDATE pilot_capacity_forecast_events SET actor=? '
                    'WHERE event_id=?', ('mallory', event_ids[0]))
            store._db.rollback()
            with self.assertRaises(sqlite3.Error):
                store._db.execute(
                    'DELETE FROM pilot_capacity_forecast_events '
                    'WHERE event_id=?', (event_ids[0],))
            store._db.rollback()
            self.assertEqual(
                store.get_forecast(TENANT_A, created['forecast_id']),
                created)
            self.assertEqual(
                store.get_forecast(TENANT_A, created_redacted['forecast_id']),
                created_redacted)
            self.assertEqual(
                store.list_events(TENANT_A, limit=500), events)

            # Reopen persistence and permissions; raw bytes stay clean.
            store.close()
            store.close()
            reopened = cf.PilotCapacityForecastStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(reopened.close)
            self.assertEqual(
                reopened.get_forecast(TENANT_A, created['forecast_id']),
                created)
            self.assertEqual(
                reopened.get_forecast(
                    TENANT_A, created_redacted['forecast_id']),
                created_redacted)
            self.assertEqual(
                reopened.list_events(TENANT_A, limit=500), events)
            self.assertEqual(
                reopened.list_forecasts(TENANT_A, limit=500)['count'], 2)
            reopened.close()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            final_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), final_bytes)


class HygieneTests(BaseCase):
    def test_import_ast_no_network_notifications_and_honesty_hygiene(self):
        source = Path(cf.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'collections', 'datetime', 'decimal', 'json',
            'math', 'pathlib', 're', 'secrets', 'sqlite3', 'threading',
            'time', 'unicodedata', 'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes', 'pilot_fuel_forecast',
            'pilot_fuel_thresholds', 'pilot_usage_metering',
            'pilot_usage_alerts', 'pilot_quota_policy', 'fuel_ingestion',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec(',
                'send_email', 'send_notification', 'smtp'):
            self.assertNotIn(forbidden_call, source)
        for doc_marker in (
                'NOT YET READY FOR PILOTS', 'modelled_only=True',
                'synthetic_only=True', 'notification_sent=False',
                'email_sent=False', 'external_calls=0', 'A353', 'A345',
                'A307', 'A320', 'A337', 'pilot_fuel_forecast.py',
                'pilot_fuel_thresholds.py', 'pilot_usage_metering.py',
                'pilot_usage_alerts.py', 'pilot_quota_policy.py'):
            self.assertIn(doc_marker, cf.__doc__)
        self.assertIn("'notification_sent': False", source)
        self.assertIn("'email_sent': False", source)
        self.assertIn("'external_calls': 0", source)
        self.assertIn("'modelled_only': True", source)
        self.assertIn("'synthetic_only': True", source)

        # Deterministic decimal rounding/display and synthetic labels.
        store = self.make_store()
        result = store.evaluate(
            TENANT_A, at=BASE + 2 * DAY, threshold=200,
            samples=samples_linear())
        self.assertEqual(result['modelled_only'], True)
        self.assertEqual(result['synthetic_only'], True)
        self.assertEqual(result['record_source'],
                         'caller_supplied_synthetic')
        self.assertEqual(result['model_kind'],
                         'ordinary_least_squares_linear_trend')
        self.assertIs(result['notification_sent'], False)
        self.assertIs(result['email_sent'], False)
        self.assertEqual(result['external_calls'], 0)
        # Fractional slope display rounds half-up to 6 decimal places.
        fractional = store.evaluate(
            TENANT_A, at=BASE + DAY,
            samples=[
                {'observed_at': BASE, 'value': 0},
                {'observed_at': BASE + DAY, 'value': Decimal('1') / 3},
            ], threshold=10)
        self.assertEqual(fractional['slope_per_day'], 0.333333)
        self.assertEqual(fractional['projected_usage_at'], 0.333333)
        self.assertEqual(fractional['days_to_threshold'], 29.0)
        # Repeated evaluation deterministic / side-effect free.
        self.assertEqual(store.evaluate(
            TENANT_A, at=BASE + DAY,
            samples=[
                {'observed_at': BASE, 'value': 0},
                {'observed_at': BASE + DAY, 'value': Decimal('1') / 3},
            ], threshold=10), fractional)
        self.assertEqual(store.list_forecasts(TENANT_A)['items'], [])
        self.assertEqual(store.list_events(TENANT_A), [])


if __name__ == '__main__':
    unittest.main()

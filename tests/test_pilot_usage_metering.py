"""A307 pilot usage metering backend tests (synthetic/local only).

Covers tenant-scoped API-call/document/export counters, UTC day/month period
bucketing, idempotent event recording/conflicts, warning/exceeded quota states,
persistence/private file mode, concurrency, cross-tenant isolation and the
absence of pricing/billing claims. No network, real credentials, deployment or
package installs.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_usage_metering import (
    DEFAULT_PERIOD, DEFAULT_QUOTA_LIMITS, DEFAULT_WARNING_PERCENT,
    QUOTA_STATES, SUPPORTED_PERIODS, USAGE_METRICS, UsageEventConflict,
    UsageMeteringError, UsageMeteringStore, evaluate_quota_states,
    period_bucket, quota_state, validate_quota_limits,
)

FIXED_NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
FORBIDDEN_PRICING_KEYS = (
    'price', 'pricing', 'cost', 'currency', 'billing', 'dollar', 'usd',
    'aud', 'revenue', 'charge', 'payment', 'fee', 'invoice',
)


def fixed_clock():
    return FIXED_NOW


def make_store(**kwargs):
    kwargs.setdefault('now', fixed_clock)
    return UsageMeteringStore(':memory:', **kwargs)


def iter_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from iter_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_keys(item)


class PeriodBucketTests(unittest.TestCase):
    def test_month_and_day_buckets_are_utc_calendar_bounds(self):
        bucket = period_bucket('2026-12-21T12:00:00+08:00', 'month')
        self.assertEqual(bucket, {
            'period': 'month', 'key': '2026-12',
            'start': '2026-12-01T00:00:00.000000+00:00',
            'end': '2027-01-01T00:00:00.000000+00:00',
        })
        day = period_bucket('2026-12-21T12:00:00+08:00', 'day')
        self.assertEqual(day, {
            'period': 'day', 'key': '2026-12-21',
            'start': '2026-12-21T00:00:00.000000+00:00',
            'end': '2026-12-22T00:00:00.000000+00:00',
        })

    def test_timezone_conversion_can_move_month_and_day_boundaries(self):
        # 2027-01-01 00:30 +08:00 is still 31 December 2026 in UTC.
        bucket = period_bucket('2027-01-01T00:30:00+08:00', 'month')
        self.assertEqual(bucket['key'], '2026-12')
        self.assertEqual(period_bucket('2027-01-01T00:30:00+08:00', 'day')['key'],
                         '2026-12-31')
        # 2026-12-31 23:30 -08:00 is already 1 January 2027 in UTC.
        bucket = period_bucket('2026-12-31T23:30:00-08:00', 'month')
        self.assertEqual(bucket['key'], '2027-01')
        self.assertEqual(period_bucket('2026-12-31T23:30:00-08:00', 'day')['key'],
                         '2027-01-01')
        # Epoch numeric instants and aware datetimes are accepted.
        self.assertEqual(period_bucket(datetime(2026, 2, 15, tzinfo=timezone.utc),
                                       'month')['end'],
                         '2026-03-01T00:00:00.000000+00:00')
        self.assertEqual(period_bucket(0, 'day')['key'], '1970-01-01')
        self.assertEqual(DEFAULT_PERIOD, 'month')
        self.assertEqual(SUPPORTED_PERIODS, ('day', 'month'))

    def test_invalid_periods_and_timestamps_are_rejected(self):
        for period in ('week', 'year', '', None, 1):
            with self.subTest(period=period):
                with self.assertRaises(UsageMeteringError):
                    period_bucket(FIXED_NOW, period)
        for bad in ('2026-12-21T12:00:00', 'not-a-date', '',
                    datetime(2026, 12, 21, 12, 0),
                    float('nan'), float('inf'), True, [], object()):
            with self.subTest(bad=bad):
                with self.assertRaises(UsageMeteringError):
                    period_bucket(bad, 'month')


class ValidationTests(unittest.TestCase):
    def test_invalid_store_and_quota_arguments_are_rejected(self):
        for period in ('week', '', None, 1):
            with self.assertRaises(UsageMeteringError):
                UsageMeteringStore(':memory:', period=period)
        for warning in (0, 101, -1, 80.5, True, '80', None):
            with self.assertRaises(UsageMeteringError):
                UsageMeteringStore(':memory:', warning_percent=warning)
        for clock in (42, 'not-callable', []):
            with self.assertRaises(UsageMeteringError):
                UsageMeteringStore(':memory:', now=clock)
        for limits in (
                {'unknown': 1}, {'api_calls': -1}, {'api_calls': True},
                {'api_calls': 1.5}, {'api_calls': '5'}, [], 'x'):
            with self.assertRaises(UsageMeteringError):
                validate_quota_limits(limits)
        for counters in (
                {'unknown': 1}, {'api_calls': -1}, {'api_calls': True},
                {'api_calls': '1'}, [], 'x'):
            with self.assertRaises(UsageMeteringError):
                evaluate_quota_states(counters, {})
        for warning in (0, 101, True, 80.5, '80'):
            with self.assertRaises(UsageMeteringError):
                evaluate_quota_states({}, {}, warning_percent=warning)

    def test_invalid_events_are_rejected_without_counting(self):
        store = make_store()
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       't' * 201, 7):
            with self.assertRaises(UsageMeteringError):
                store.record_event(tenant, 'api_calls', 'evt-1')
        for metric in (None, '', 'api', 'API_CALLS', 'price', 1):
            with self.assertRaises(UsageMeteringError):
                store.record_event('ten_a', metric, 'evt-1')
        for event_id in ('', ' evt', 'evt ', 'evt id', 'evt\x01', 'e' * 201, 1):
            with self.assertRaises(UsageMeteringError):
                store.record_event('ten_a', 'api_calls', event_id)
        for quantity in (0, -1, True, False, 1.5, '1', 1_000_001):
            with self.assertRaises(UsageMeteringError):
                store.record_event('ten_a', 'documents', 'evt-q', quantity)
        for occurred in ('2026-12-21T12:00:00', 'bad', '', True, [], object()):
            with self.assertRaises(UsageMeteringError):
                store.record_event('ten_a', 'exports', 'evt-t',
                                   occurred_at=occurred)
        self.assertEqual(store.get_usage('ten_a')['counters'],
                         {metric: 0 for metric in USAGE_METRICS})
        for bad_tenant in (None, '', 'ten a', 't' * 201):
            with self.assertRaises(UsageMeteringError):
                store.get_usage(bad_tenant)
            with self.assertRaises(UsageMeteringError):
                store.evaluate_quota(bad_tenant)
        with self.assertRaises(UsageMeteringError):
            store.get_usage('ten_a', period='week')
        with self.assertRaises(UsageMeteringError):
            store.get_usage('ten_a', at='not-a-date')
        with self.assertRaises(UsageMeteringError):
            store.evaluate_quota('ten_a', warning_percent=0)
        self.assertIsNone(store.get_event('ten_a', 'event with space'))
        self.assertEqual(store.get_event('ten_a', 'missing'), None)


class EventAndCounterTests(unittest.TestCase):
    def test_record_event_counts_api_calls_documents_and_exports_in_tenant(self):
        store = make_store()
        self.addCleanup(store.close)
        empty = store.get_usage('ten_a')
        self.assertEqual(empty['counters'],
                         {'api_calls': 0, 'documents': 0, 'exports': 0})
        self.assertEqual(empty['period'], 'month')
        self.assertEqual(empty['period_key'], '2026-12')
        self.assertEqual(empty['period_start'],
                         '2026-12-01T00:00:00.000000+00:00')
        self.assertEqual(empty['period_end'],
                         '2027-01-01T00:00:00.000000+00:00')

        api = store.record_event('ten_a', 'api_calls', 'evt-api', 2)
        self.assertTrue(api['recorded'])
        self.assertFalse(api['idempotent_replay'])
        self.assertEqual((api['tenant_id'], api['event_id'], api['metric'],
                          api['quantity']), ('ten_a', 'evt-api', 'api_calls', 2))
        self.assertEqual(api['occurred_at'], '2026-12-21T12:00:00.000000+00:00')
        self.assertEqual(api['buckets']['month']['key'], '2026-12')
        self.assertEqual(api['buckets']['day']['key'], '2026-12-21')
        self.assertEqual(api['buckets']['month']['start'],
                         '2026-12-01T00:00:00.000000+00:00')

        document = store.record_usage('ten_a', 'documents')
        self.assertTrue(document['event_id'].startswith('evt_'))
        self.assertEqual(document['quantity'], 1)
        export = store.record_event(
            'ten_a', 'exports', 'evt-export', 5,
            occurred_at='2026-12-21T12:00:00+00:00')
        self.assertEqual(export['quantity'], 5)
        usage = store.get_usage('ten_a')
        self.assertEqual(usage['counters'],
                         {'api_calls': 2, 'documents': 1, 'exports': 5})
        self.assertEqual(store.get_event('ten_a', 'evt-api'), {
            'tenant_id': 'ten_a', 'event_id': 'evt-api', 'metric': 'api_calls',
            'quantity': 2,
            'occurred_at': '2026-12-21T12:00:00.000000+00:00',
            'recorded_at': '2026-12-21T12:00:00.000000+00:00',
        })
        self.assertIsNone(store.get_event('ten_a', 'evt-missing'))

    def test_period_bucketing_keeps_month_and_day_counters_separate(self):
        store = make_store()
        self.addCleanup(store.close)
        store.record_event('ten_a', 'api_calls', 'evt-dec-day1', 2,
                           occurred_at='2026-12-01T00:00:00+00:00')
        store.record_event('ten_a', 'api_calls', 'evt-dec-day2', 3,
                           occurred_at='2026-12-02T23:59:59+00:00')
        store.record_event('ten_a', 'api_calls', 'evt-jan', 7,
                           occurred_at='2027-01-01T00:00:00+00:00')
        store.record_event('ten_a', 'documents', 'evt-dec-doc', 1,
                           occurred_at='2026-12-15T12:00:00+00:00')

        dec_month = store.get_usage(
            'ten_a', period='month', at='2026-12-20T00:00:00+00:00')
        self.assertEqual(dec_month['period_key'], '2026-12')
        self.assertEqual(dec_month['counters'],
                         {'api_calls': 5, 'documents': 1, 'exports': 0})
        jan_month = store.get_usage(
            'ten_a', period='month', at='2027-01-15T00:00:00+00:00')
        self.assertEqual(jan_month['period_key'], '2027-01')
        self.assertEqual(jan_month['counters'],
                         {'api_calls': 7, 'documents': 0, 'exports': 0})
        day_one = store.get_usage(
            'ten_a', period='day', at='2026-12-01T12:00:00+00:00')
        self.assertEqual(day_one['period_key'], '2026-12-01')
        self.assertEqual(day_one['counters']['api_calls'], 2)
        day_two = store.get_usage(
            'ten_a', period='day', at='2026-12-02T12:00:00+00:00')
        self.assertEqual(day_two['counters']['api_calls'], 3)
        empty_day = store.get_usage(
            'ten_a', period='day', at='2026-12-03T12:00:00+00:00')
        self.assertEqual(empty_day['counters'],
                         {metric: 0 for metric in USAGE_METRICS})

    def test_idempotent_replay_and_conflicting_event_id(self):
        store = make_store()
        self.addCleanup(store.close)
        first = store.record_event(
            'ten_a', 'api_calls', 'evt-idem', 3,
            occurred_at='2026-12-21T12:00:00+08:00')
        self.assertTrue(first['recorded'])
        self.assertFalse(first['idempotent_replay'])
        replay = store.record_event(
            'ten_a', 'api_calls', 'evt-idem', 3,
            occurred_at='2026-12-21T04:00:00Z')
        self.assertFalse(replay['recorded'])
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(replay['occurred_at'], first['occurred_at'])
        self.assertEqual(replay['recorded_at'], first['recorded_at'])
        self.assertEqual(replay['quantity'], 3)
        self.assertEqual(store.get_usage(
            'ten_a', period='day', at='2026-12-21T12:00:00+00:00')['counters'],
            {'api_calls': 3, 'documents': 0, 'exports': 0})

        for metric, quantity, occurred in (
                ('api_calls', 4, '2026-12-21T12:00:00+08:00'),
                ('documents', 3, '2026-12-21T12:00:00+08:00'),
                ('api_calls', 3, '2026-12-22T12:00:00+08:00')):
            with self.subTest(metric=metric, quantity=quantity, occurred=occurred):
                with self.assertRaises(UsageEventConflict):
                    store.record_event('ten_a', metric, 'evt-idem', quantity,
                                       occurred_at=occurred)
                self.assertEqual(store.get_usage(
                    'ten_a')['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 0})
        # The same tenant-scoped event id on another tenant is independent.
        other = store.record_event(
            'ten_b', 'documents', 'evt-idem', 9,
            occurred_at='2026-12-21T12:00:00+08:00')
        self.assertTrue(other['recorded'])
        self.assertEqual(store.get_usage('ten_a')['counters']['documents'], 0)
        self.assertEqual(store.get_usage('ten_b')['counters']['documents'], 9)
        self.assertEqual(store.get_event('ten_a', 'evt-idem')['metric'],
                         'api_calls')
        self.assertEqual(store.get_event('ten_b', 'evt-idem')['metric'],
                         'documents')
        self.assertIsNone(store.get_event('ten_c', 'evt-idem'))

    def test_tenant_counters_and_quota_evaluation_do_not_leak_or_mix(self):
        store = make_store()
        self.addCleanup(store.close)
        store.record_event('ten_a', 'api_calls', 'a-1', 4)
        store.record_event('ten_b', 'api_calls', 'b-1', 10)
        store.record_event('ten_b', 'exports', 'b-2', 4)
        self.assertEqual(store.get_usage('ten_a')['counters'],
                         {'api_calls': 4, 'documents': 0, 'exports': 0})
        self.assertEqual(store.get_usage('ten_b')['counters'],
                         {'api_calls': 10, 'documents': 0, 'exports': 4})
        self.assertEqual(store.get_usage('ten_unknown')['counters'],
                         {metric: 0 for metric in USAGE_METRICS})
        limits = {'api_calls': 10, 'documents': 5, 'exports': 5}
        a_quota = store.evaluate_quota('ten_a', limits)
        b_quota = store.evaluate_quota('ten_b', limits)
        self.assertEqual(a_quota['status'], 'ok')
        self.assertEqual(a_quota['quotas']['api_calls']['used'], 4)
        self.assertEqual(a_quota['quotas']['api_calls']['remaining'], 6)
        self.assertEqual(b_quota['status'], 'exceeded')
        self.assertEqual(b_quota['exceeded_metrics'], ['api_calls'])
        self.assertEqual(b_quota['warning_metrics'], ['exports'])
        self.assertEqual(b_quota['quotas']['api_calls']['remaining'], 0)
        self.assertEqual(b_quota['quotas']['exports']['state'], 'warning')
        self.assertEqual(store.get_event('ten_a', 'b-1'), None)
        self.assertEqual(store.get_event('ten_b', 'a-1'), None)
        self.assertEqual(store.get_event('ten_a', 'a-1')['quantity'], 4)


class QuotaEvaluationTests(unittest.TestCase):
    def test_warning_and_exceeded_thresholds_and_remaining_counts(self):
        store = make_store()
        self.addCleanup(store.close)
        limits = {'api_calls': 10, 'documents': 5, 'exports': 4}
        self.assertEqual(store.evaluate_quota('ten_a', limits)['status'], 'ok')
        store.record_event('ten_a', 'api_calls', 'e1', 7)
        quota = store.evaluate_quota('ten_a', limits)
        self.assertEqual(quota['status'], 'ok')
        self.assertEqual(quota['quotas']['api_calls'], {
            'used': 7, 'limit': 10, 'remaining': 3, 'state': 'ok'})
        store.record_event('ten_a', 'api_calls', 'e2', 1)
        quota = store.evaluate_quota('ten_a', limits)
        self.assertEqual(quota['status'], 'warning')
        self.assertEqual(quota['warning_metrics'], ['api_calls'])
        self.assertEqual(quota['exceeded_metrics'], [])
        self.assertEqual(quota['quotas']['api_calls']['state'], 'warning')
        self.assertEqual(quota['quotas']['api_calls']['used'], 8)
        self.assertEqual(quota['quotas']['api_calls']['remaining'], 2)
        store.record_event('ten_a', 'api_calls', 'e3', 1)
        self.assertEqual(store.evaluate_quota('ten_a', limits)['quotas'][
            'api_calls']['state'], 'warning')
        store.record_event('ten_a', 'api_calls', 'e4', 1)
        quota = store.evaluate_quota('ten_a', limits)
        self.assertEqual(quota['status'], 'exceeded')
        self.assertEqual(quota['exceeded_metrics'], ['api_calls'])
        self.assertEqual(quota['quotas']['api_calls']['state'], 'exceeded')
        self.assertEqual(quota['quotas']['api_calls']['remaining'], 0)
        store.record_event('ten_a', 'api_calls', 'e5', 5)
        quota = store.evaluate_quota('ten_a', limits)
        self.assertEqual(quota['quotas']['api_calls']['used'], 15)
        self.assertEqual(quota['quotas']['api_calls']['state'], 'exceeded')
        self.assertEqual(quota['quotas']['api_calls']['remaining'], 0)

        # Documents 4/5 with 80% warning reaches warning (4*100 >= 5*80).
        store.record_event('ten_a', 'documents', 'd1', 4)
        quota = store.evaluate_quota('ten_a', limits)
        self.assertEqual(quota['quotas']['documents']['state'], 'warning')
        self.assertIn('documents', quota['warning_metrics'])
        # Custom warning percent changes the state without changing counters.
        strict = store.evaluate_quota(
            'ten_b', {'api_calls': 10}, warning_percent=50)
        self.assertEqual(strict['status'], 'ok')
        store.record_event('ten_b', 'api_calls', 'b1', 5)
        self.assertEqual(store.evaluate_quota(
            'ten_b', {'api_calls': 10}, warning_percent=50)['status'],
            'warning')
        self.assertEqual(store.evaluate_quota(
            'ten_b', {'api_calls': 10}, warning_percent=80)['status'], 'ok')

    def test_limits_none_zero_unlimited_and_default_limits(self):
        self.assertEqual(validate_quota_limits(None),
                         DEFAULT_QUOTA_LIMITS)
        self.assertEqual(DEFAULT_WARNING_PERCENT, 80)
        self.assertEqual(
            validate_quota_limits({'api_calls': 10, 'documents': None}),
            {'api_calls': 10, 'documents': None, 'exports': None})
        self.assertEqual(quota_state(0, 0), 'exceeded')
        self.assertEqual(quota_state(0, None), 'ok')
        self.assertEqual(set(QUOTA_STATES), {'ok', 'warning', 'exceeded'})

        store = make_store()
        self.addCleanup(store.close)
        quota = store.evaluate_quota('ten_a', {'api_calls': None,
                                               'documents': 0,
                                               'exports': 1})
        self.assertEqual(quota['status'], 'exceeded')
        self.assertEqual(quota['quotas']['api_calls']['limit'], None)
        self.assertIsNone(quota['quotas']['api_calls']['remaining'])
        self.assertEqual(quota['quotas']['api_calls']['state'], 'ok')
        self.assertEqual(quota['quotas']['documents']['state'], 'exceeded')
        self.assertEqual(quota['quotas']['exports']['state'], 'ok')
        self.assertEqual(quota['exceeded_metrics'], ['documents'])
        self.assertEqual(quota['warning_metrics'], [])

        # Missing metrics are unlimited and defaults apply when limits omitted.
        missing = store.evaluate_quota('ten_a', {})
        self.assertEqual(missing['status'], 'ok')
        self.assertTrue(all(item['limit'] is None for item in
                            missing['quotas'].values()))
        default_eval = store.evaluate_quota('ten_a')
        self.assertEqual(default_eval['status'], 'ok')
        self.assertEqual(default_eval['quotas']['api_calls']['limit'],
                         DEFAULT_QUOTA_LIMITS['api_calls'])
        self.assertEqual(default_eval['quotas']['documents']['limit'],
                         DEFAULT_QUOTA_LIMITS['documents'])
        self.assertEqual(default_eval['quotas']['exports']['limit'],
                         DEFAULT_QUOTA_LIMITS['exports'])

    def test_quota_respects_period_boundaries(self):
        store = make_store()
        self.addCleanup(store.close)
        limits = {'api_calls': 5}
        store.record_event('ten_a', 'api_calls', 'dec-1', 4,
                           occurred_at='2026-12-31T23:59:59+00:00')
        self.assertEqual(store.evaluate_quota(
            'ten_a', limits, at='2026-12-31T23:59:59+00:00')['status'], 'warning')
        self.assertEqual(store.evaluate_quota(
            'ten_a', limits, at='2027-01-01T00:00:00+00:00')['status'], 'ok')
        store.record_event('ten_a', 'api_calls', 'jan-1', 5,
                           occurred_at='2027-01-01T00:00:00+00:00')
        self.assertEqual(store.evaluate_quota(
            'ten_a', limits, at='2027-01-01T00:00:00+00:00')['status'],
            'exceeded')
        self.assertEqual(store.evaluate_quota(
            'ten_a', limits, period='day',
            at='2027-01-01T12:00:00+00:00')['status'], 'exceeded')
        self.assertEqual(store.evaluate_quota(
            'ten_a', limits, period='day',
            at='2026-12-31T12:00:00+00:00')['quotas']['api_calls']['used'], 4)

    def test_responses_contain_no_pricing_or_billing_claims(self):
        store = make_store()
        self.addCleanup(store.close)
        event = store.record_event('ten_a', 'exports', 'evt-1', 2)
        usage = store.get_usage('ten_a')
        quota = store.evaluate_quota('ten_a', {'exports': 10})
        quota_states = evaluate_quota_states({'exports': 2}, {'exports': 10})
        payloads = (event, usage, quota, quota_states)
        blob = json.dumps(payloads, sort_keys=True).lower()
        for value in payloads:
            for key in iter_keys(value):
                for forbidden in FORBIDDEN_PRICING_KEYS:
                    self.assertNotIn(forbidden, key.lower(),
                                     (key, forbidden))
        for marker in ('price', 'cost', 'currency', 'billing', 'invoice',
                       'revenue', '$', 'usd', 'aud'):
            self.assertNotIn(marker, blob)


class PersistenceAndConcurrencyTests(unittest.TestCase):
    def test_file_store_persists_private_mode_counters_and_idempotency(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / 'private-data'
            path = data_dir / 'pilot.sqlite3'
            store = UsageMeteringStore(path, now=fixed_clock)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(data_dir.stat().st_mode), 0o700)
                first = store.record_event('ten_a', 'api_calls', 'evt-1', 3)
                self.assertTrue(first['recorded'])
                store.record_event('ten_a', 'documents', 'evt-2', 1)
            finally:
                store.close()
            # close is idempotent and closed stores refuse operations.
            store.close()
            with self.assertRaises(UsageMeteringError):
                store.get_usage('ten_a')
            with self.assertRaises(UsageMeteringError):
                store.record_event('ten_a', 'api_calls', 'evt-3')
            reopened = UsageMeteringStore(path, now=fixed_clock)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                replay = reopened.record_event(
                    'ten_a', 'api_calls', 'evt-1', 3)
                self.assertFalse(replay['recorded'])
                self.assertTrue(replay['idempotent_replay'])
                self.assertEqual(replay['recorded_at'], first['recorded_at'])
                self.assertEqual(reopened.get_usage(
                    'ten_a', at=fixed_clock())['counters'],
                    {'api_calls': 3, 'documents': 1, 'exports': 0})
                self.assertEqual(reopened.evaluate_quota(
                    'ten_a', {'api_calls': 3}, at=fixed_clock())['status'],
                    'exceeded')
            finally:
                reopened.close()

    def test_concurrent_idempotent_and_distinct_events_are_counted_once(self):
        store = make_store()
        self.addCleanup(store.close)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: store.record_event(
                    'ten_a', 'api_calls', 'evt-same', 2), range(16)))
        self.assertEqual(sum(1 for item in results if item['recorded']), 1)
        self.assertEqual(
            sum(1 for item in results if item['idempotent_replay']), 15)
        self.assertEqual(
            store.get_usage('ten_a')['counters']['api_calls'], 2)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda index: store.record_event(
                    'ten_a', 'documents', f'evt-{index}', 2), range(20)))
        self.assertTrue(all(item['recorded'] for item in results))
        self.assertEqual(
            store.get_usage('ten_a')['counters']['documents'], 40)
        self.assertEqual(
            store.get_usage('ten_a')['counters']['api_calls'], 2)

    def test_aliases_and_context_manager(self):
        self.assertIsNotNone(DEFAULT_PERIOD)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'usage.sqlite3'
            with UsageMeteringStore(path, now=fixed_clock) as store:
                result = store.record_usage('ten_a', 'exports', 'evt-1', 4)
                self.assertTrue(result['recorded'])
                self.assertEqual(
                    store.usage('ten_a')['counters']['exports'], 4)
                self.assertEqual(
                    store.quota_status('ten_a', {'exports': 5})['status'],
                    'warning')
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()

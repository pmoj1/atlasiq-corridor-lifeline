"""A328 deterministic synthetic tests for pilot error-budget sample tracking.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, network, provider, email or deployment calls. Covers configurable
example policy labels, synthetic availability sample recording/validation,
strict tenant isolation, rolling-window budget remaining and burn-rate maths
with boundary semantics, breach flags, no-data honesty, persistence/private
file mode, injected-clock determinism, concurrency and absence of external-call
imports or commercial commitment fields.
"""
import ast
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_error_budget as budget
from corridor_lifeline.pilot_availability import PilotAvailabilityStore

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A328-SECRET-MARKER-71'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def sample(observed_at, available, **extra):
    value = {'observed_at': observed_at, 'available': available}
    value.update(extra)
    return value


def make_policy(target_percent=80, windows=None):
    if windows is None:
        windows = (budget.BurnRateWindow('one_hour', 3600, 1.0),)
    return budget.ErrorBudgetPolicy(target_percent=target_percent,
                                    windows=windows)


def windows_by_name(report):
    return {item['name']: item for item in report['windows']}


class PolicyValidationTests(unittest.TestCase):
    def test_window_policy_validation_and_example_labels(self):
        window = budget.BurnRateWindow('one_hour', 3600, 14.4)
        self.assertEqual(window.name, 'one_hour')
        self.assertEqual(window.duration_seconds, 3600)
        self.assertEqual(window.burn_rate_threshold, Decimal('14.4'))
        for name in (None, '', '1h', 'Upper', 'has space', 'a' * 33, 7):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.BurnRateWindow(name, 60, 1)
        for duration in (None, 0, -1, True, 1.5, '60', 10 ** 12):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.BurnRateWindow('one_hour', duration, 1)
        for threshold in (None, True, '1', [], float('nan'), float('inf'),
                          -0.1, Decimal('NaN'), Decimal('-1')):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.BurnRateWindow('one_hour', 60, threshold)
        self.assertEqual(
            budget.BurnRateWindow('zero_threshold', 60, 0).burn_rate_threshold,
            Decimal('0'))

        valid_window = budget.BurnRateWindow('short', 60, 2.0)
        policy = make_policy(99.9, (valid_window,))
        self.assertEqual(policy.target_percent, 99.9)
        self.assertEqual(policy.target_decimal, Decimal('99.9'))
        self.assertEqual(policy.label, budget.DEFAULT_POLICY_LABEL)
        self.assertIs(policy.example_only, False)
        for target in (None, True, '99', [], float('nan'), float('inf'),
                       -0.01, 100.01, Decimal('NaN'), Decimal('-1')):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                make_policy(target)
        for windows in (None, [], 'not-windows', [valid_window, valid_window],
                        ['not-window'], tuple(
                            budget.BurnRateWindow(f'w{index}', 60, 1)
                            for index in range(17))):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.ErrorBudgetPolicy(99, windows)
        for label in ('', '   ', 'bad\nlabel', 'x' * 121, 7):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.ErrorBudgetPolicy(99, (valid_window,), label=label)
        with self.assertRaises(budget.ErrorBudgetValidationError):
            budget.ErrorBudgetPolicy(99, (valid_window,), example_only='yes')
        # None label falls back to the explicit caller-supplied default.
        default_label = budget.ErrorBudgetPolicy(
            99, (valid_window,), label=None)
        self.assertEqual(default_label.label, budget.DEFAULT_POLICY_LABEL)

        example = budget.example_error_budget_policy()
        self.assertIs(example.example_only, True)
        self.assertEqual(example.label, budget.EXAMPLE_POLICY_LABEL)
        self.assertEqual(example.target_percent, budget.EXAMPLE_TARGET_PERCENT)
        self.assertEqual([item.name for item in example.windows],
                         ['one_hour', 'six_hours', 'one_day'])
        custom_example = budget.example_error_budget_policy(
            target_percent=98.5, label='example_custom_label')
        self.assertEqual(custom_example.target_percent, 98.5)
        self.assertIs(custom_example.example_only, True)

        empty = budget.evaluate_error_budget(
            'ten_a', [], policy=make_policy(99), at=BASE)
        self.assertIs(empty['policy']['example_only'], False)
        self.assertEqual(empty['policy']['label'],
                         budget.DEFAULT_POLICY_LABEL)
        self.assertEqual(empty['policy']['notice'], budget.NOTICE_CALLER)
        example_report = budget.evaluate_error_budget(
            'ten_a', [], policy=None, at=BASE)
        self.assertIs(example_report['policy']['example_only'], True)
        self.assertEqual(example_report['policy']['label'],
                         budget.EXAMPLE_POLICY_LABEL)
        self.assertEqual(example_report['policy']['notice'],
                         budget.NOTICE_EXAMPLE)


class PureEvaluationTests(unittest.TestCase):
    def test_window_boundaries_counts_budget_burn_breach_and_order_invariance(self):
        policy = make_policy(90, (budget.BurnRateWindow('one_hour', 3600, 4.0),))
        at = BASE + 2 * HOUR
        samples = [
            sample(BASE + HOUR, False),            # exactly start: excluded
            sample(BASE + HOUR + SECOND, True),    # inside
            sample(BASE + 2 * HOUR, False),        # exactly end: included
            sample(BASE + 2 * HOUR + SECOND, False),  # future: ignored
        ]
        original = copy.deepcopy(samples)
        report = budget.evaluate_error_budget('ten_a', samples,
                                              policy=policy, at=at)
        self.assertEqual(report['format'], budget.REPORT_FORMAT)
        self.assertEqual(report['version'], budget.REPORT_VERSION)
        self.assertEqual(report['tenant_id'], 'ten_a')
        self.assertEqual(report['evaluated_at'],
                         '2026-12-21T02:00:00.000000+00:00')
        self.assertEqual(report['policy']['target_percent'], 90)
        self.assertEqual(report['policy']['windows'], [{
            'name': 'one_hour', 'duration_seconds': 3600,
            'burn_rate_threshold': 4,
        }])
        self.assertEqual(report['breached'], True)
        self.assertEqual(report['breach_flags'], list(budget.BREACH_FLAGS))
        self.assertEqual(report['data_sufficient'], True)
        self.assertEqual(report['status'], 'breached')
        window = windows_by_name(report)['one_hour']
        self.assertEqual(window['window_start'],
                         '2026-12-21T01:00:00.000000+00:00')
        self.assertEqual(window['window_end'],
                         '2026-12-21T02:00:00.000000+00:00')
        self.assertEqual(window['total_samples'], 2)
        self.assertEqual(window['available_samples'], 1)
        self.assertEqual(window['unavailable_samples'], 1)
        self.assertEqual(window['data_sufficient'], True)
        self.assertEqual(window['availability_percent'], 50.0)
        self.assertEqual(window['error_rate_percent'], 50.0)
        self.assertEqual(window['error_budget'], {
            'target_percent': 90,
            'allowed_unavailable_samples': 0.2,
            'consumed_unavailable_samples': 1,
            'remaining_samples': -0.8,
            'exceeded': True,
            'within_target': False,
        })
        self.assertEqual(window['budget_remaining_samples'], -0.8)
        self.assertEqual(window['burn_rate'], 5)
        self.assertIs(window['burn_rate_infinite'], False)
        self.assertIs(window['burn_rate_breached'], True)
        self.assertIs(window['budget_exceeded'], True)
        self.assertEqual(window['breach_flags'], list(budget.BREACH_FLAGS))
        self.assertIs(window['breached'], True)
        self.assertEqual(window['status'], 'breached')
        # Input not mutated; order does not change result.
        self.assertEqual(samples, original)
        reordered = budget.evaluate_error_budget(
            'ten_a', list(reversed(samples)), policy=policy, at=at)
        self.assertEqual(reordered, report)

        # Exact burn-rate threshold is not a breach (strictly greater); exact
        # consumed budget is within target with zero remaining.
        exact_policy = make_policy(
            90, (budget.BurnRateWindow('one_hour', 3600, 1.0),))
        nine_up_one_down = [
            sample(BASE + timedelta(seconds=index), True) for index in range(9)
        ] + [sample(BASE + timedelta(seconds=9), False)]
        exact = budget.evaluate_error_budget(
            'ten_a', nine_up_one_down, policy=exact_policy,
            at=BASE + timedelta(seconds=10))
        exact_window = windows_by_name(exact)['one_hour']
        self.assertEqual(exact_window['burn_rate'], 1)
        self.assertFalse(exact_window['burn_rate_breached'])
        self.assertEqual(exact_window['error_budget']['remaining_samples'], 0)
        self.assertFalse(exact_window['error_budget']['exceeded'])
        self.assertTrue(exact_window['error_budget']['within_target'])
        self.assertEqual(exact_window['breach_flags'], [])
        self.assertEqual(exact_window['status'], 'ok')
        self.assertFalse(exact['breached'])
        self.assertEqual(exact['status'], 'ok')
        tighter = budget.evaluate_error_budget(
            'ten_a', nine_up_one_down,
            policy=make_policy(90, (budget.BurnRateWindow('one_hour', 3600, 0.99),)),
            at=BASE + timedelta(seconds=10))
        self.assertEqual(
            windows_by_name(tighter)['one_hour']['breach_flags'],
            ['burn_rate_threshold_exceeded'])

    def test_multi_window_different_counts_breach_flags_and_future_old_ignored(self):
        policy = make_policy(80, (
            budget.BurnRateWindow('short', 60, 1.0),
            budget.BurnRateWindow('long', 3600, 1.5),
        ))
        at = BASE + HOUR
        samples = [
            sample(at - timedelta(seconds=1800), True),   # old up (long only)
            sample(at - timedelta(seconds=1700), True),   # old up (long only)
            sample(at - timedelta(seconds=30), False),    # recent down (both)
            sample(at - timedelta(seconds=20), True),     # recent up (both)
            sample(at - timedelta(seconds=10), True),     # recent up (both)
            sample(at + SECOND, False),                   # future ignored
        ]
        report = budget.evaluate_error_budget(
            'ten_a', samples, policy=policy, at=at)
        by_name = windows_by_name(report)
        short = by_name['short']
        self.assertEqual((short['total_samples'], short['available_samples'],
                          short['unavailable_samples']), (3, 2, 1))
        self.assertAlmostEqual(short['availability_percent'], 200.0 / 3)
        self.assertAlmostEqual(short['error_rate_percent'], 100.0 / 3)
        self.assertEqual(short['error_budget'], {
            'target_percent': 80,
            'allowed_unavailable_samples': 0.6,
            'consumed_unavailable_samples': 1,
            'remaining_samples': -0.4,
            'exceeded': True,
            'within_target': False,
        })
        self.assertAlmostEqual(short['burn_rate'], 5.0 / 3)
        self.assertTrue(short['burn_rate_breached'])
        self.assertTrue(short['budget_exceeded'])
        self.assertEqual(short['breach_flags'], list(budget.BREACH_FLAGS))
        self.assertEqual(short['status'], 'breached')

        long = by_name['long']
        self.assertEqual((long['total_samples'], long['available_samples'],
                          long['unavailable_samples']), (5, 4, 1))
        self.assertEqual(long['availability_percent'], 80.0)
        self.assertEqual(long['error_rate_percent'], 20.0)
        self.assertEqual(long['error_budget'], {
            'target_percent': 80,
            'allowed_unavailable_samples': 1,
            'consumed_unavailable_samples': 1,
            'remaining_samples': 0,
            'exceeded': False,
            'within_target': True,
        })
        self.assertEqual(long['burn_rate'], 1)
        self.assertFalse(long['burn_rate_breached'])
        self.assertFalse(long['budget_exceeded'])
        self.assertEqual(long['breach_flags'], [])
        self.assertEqual(long['status'], 'ok')
        self.assertEqual(report['breach_flags'], list(budget.BREACH_FLAGS))
        self.assertTrue(report['breached'])
        self.assertEqual(report['status'], 'breached')
        self.assertTrue(report['data_sufficient'])

        # A policy with only the long window has no breach.
        only_long = budget.evaluate_error_budget(
            'ten_a', samples,
            policy=make_policy(80, (budget.BurnRateWindow('long', 3600, 1.5),)),
            at=at)
        self.assertFalse(only_long['breached'])
        self.assertEqual(only_long['status'], 'ok')
        self.assertEqual(only_long['breach_flags'], [])

    def test_decimal_precision_target_99_9_and_zero_or_full_targets(self):
        one_hour_policy = make_policy(
            99.9, (budget.BurnRateWindow('one_hour', 3600, 14.4),))
        samples = [sample(BASE + timedelta(seconds=index), True)
                   for index in range(999)]
        samples.append(sample(BASE + timedelta(seconds=999), False))
        report = budget.evaluate_error_budget(
            'ten_a', samples, policy=one_hour_policy,
            at=BASE + timedelta(seconds=1000))
        window = windows_by_name(report)['one_hour']
        self.assertEqual(window['total_samples'], 1000)
        self.assertEqual(window['unavailable_samples'], 1)
        self.assertEqual(window['error_budget']['allowed_unavailable_samples'], 1)
        self.assertEqual(window['error_budget']['remaining_samples'], 0)
        self.assertEqual(window['error_budget']['consumed_unavailable_samples'], 1)
        self.assertFalse(window['error_budget']['exceeded'])
        self.assertEqual(window['burn_rate'], 1)
        self.assertFalse(window['burn_rate_breached'])

        strict = make_policy(
            100, (budget.BurnRateWindow('one_hour', 3600, 0.0),))
        clean = budget.evaluate_error_budget(
            'ten_a', [sample(BASE, True)], policy=strict, at=BASE)
        clean_window = windows_by_name(clean)['one_hour']
        self.assertEqual(clean_window['error_budget'], {
            'target_percent': 100,
            'allowed_unavailable_samples': 0,
            'consumed_unavailable_samples': 0,
            'remaining_samples': 0,
            'exceeded': False,
            'within_target': True,
        })
        self.assertEqual(clean_window['burn_rate'], 0)
        self.assertFalse(clean_window['burn_rate_infinite'])
        self.assertFalse(clean_window['burn_rate_breached'])
        self.assertEqual(clean_window['status'], 'ok')
        json.dumps(clean, allow_nan=False)
        broken = budget.evaluate_error_budget(
            'ten_a', [sample(BASE, False)], policy=strict, at=BASE)
        broken_window = windows_by_name(broken)['one_hour']
        self.assertEqual(broken_window['error_budget']['remaining_samples'], -1)
        self.assertTrue(broken_window['error_budget']['exceeded'])
        self.assertIsNone(broken_window['burn_rate'])
        self.assertTrue(broken_window['burn_rate_infinite'])
        self.assertTrue(broken_window['burn_rate_breached'])
        self.assertTrue(broken_window['budget_exceeded'])
        self.assertEqual(broken_window['breach_flags'], list(budget.BREACH_FLAGS))
        json.dumps(broken, allow_nan=False)

        lenient = make_policy(
            0, (budget.BurnRateWindow('one_hour', 3600, 0.5),))
        two_of_three = budget.evaluate_error_budget(
            'ten_a', [sample(BASE, True), sample(BASE, False),
                      sample(BASE, False)], policy=lenient, at=BASE)
        lenient_window = windows_by_name(two_of_three)['one_hour']
        self.assertEqual(
            lenient_window['error_budget']['allowed_unavailable_samples'], 3)
        self.assertEqual(lenient_window['error_budget']['remaining_samples'], 1)
        self.assertFalse(lenient_window['error_budget']['exceeded'])
        self.assertAlmostEqual(lenient_window['burn_rate'], 2.0 / 3)
        self.assertTrue(lenient_window['burn_rate_breached'])
        self.assertEqual(lenient_window['breach_flags'],
                         ['burn_rate_threshold_exceeded'])

    def test_no_data_and_partial_data_are_honest_not_breaches(self):
        policy = make_policy(99, (
            budget.BurnRateWindow('short', 60, 1.0),
            budget.BurnRateWindow('long', 3600, 1.0),
        ))
        empty = budget.evaluate_error_budget(
            'ten_a', [], policy=policy, at=BASE + HOUR)
        self.assertFalse(empty['breached'])
        self.assertEqual(empty['breach_flags'], [])
        self.assertFalse(empty['data_sufficient'])
        self.assertEqual(empty['status'], 'no_data')
        for window in empty['windows']:
            self.assertEqual(window['status'], 'no_data')
            self.assertFalse(window['data_sufficient'])
            self.assertFalse(window['breached'])
            self.assertIsNone(window['availability_percent'])
            self.assertIsNone(window['error_rate_percent'])
            self.assertIsNone(window['error_budget'])
            self.assertIsNone(window['budget_remaining_samples'])
            self.assertIsNone(window['burn_rate'])
            self.assertFalse(window['burn_rate_infinite'])
            self.assertFalse(window['burn_rate_breached'])
            self.assertFalse(window['budget_exceeded'])
            self.assertEqual(window['breach_flags'], [])

        partial = budget.evaluate_error_budget(
            'ten_a', [sample(BASE + HOUR - 10 * MINUTE, True)],
            policy=policy, at=BASE + HOUR)
        by_name = windows_by_name(partial)
        self.assertEqual(by_name['short']['status'], 'no_data')
        self.assertEqual(by_name['long']['status'], 'ok')
        self.assertEqual(by_name['long']['total_samples'], 1)
        self.assertFalse(partial['breached'])
        self.assertFalse(partial['data_sufficient'])
        self.assertEqual(partial['status'], 'ok')
        self.assertEqual(partial['breach_flags'], [])


class ValidationAndScopeTests(unittest.TestCase):
    def test_invalid_inputs_and_foreign_samples_raise_clear_non_echoing_errors(self):
        policy = make_policy(99)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n', 't' * 201,
                       7, True, ['ten'], ' ' + SECRET_MARKER + ' '):
            with self.assertRaises(budget.ErrorBudgetValidationError) as caught:
                budget.evaluate_error_budget(tenant, [], policy=policy, at=BASE)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_samples in (None, 'samples', b'bytes', 4,
                            {'observed_at': BASE, 'available': True},
                            [None], ['sample'], [{}],
                            [sample(BASE, 1)], [sample(BASE, 'true')],
                            [sample(BASE, None)], [{'available': True}],
                            [sample('bad', True)], [sample(SECRET_MARKER, True)],
                            [sample(datetime(2026, 12, 21, 0, 0), True)],
                            [sample(BASE, True, unknown=1)],
                            [sample(BASE, True, sample_id='bad id')],
                            [sample(BASE, True, recorded_at='bad')]):
            with self.subTest(bad_samples=repr(bad_samples)[:40]):
                with self.assertRaises(budget.ErrorBudgetValidationError) as caught:
                    budget.evaluate_error_budget(
                        'ten_a', bad_samples, policy=policy, at=BASE)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(budget.ErrorBudgetScopeError) as caught:
            budget.evaluate_error_budget(
                'ten_a',
                [sample(BASE, True, tenant_id=SECRET_MARKER)],
                policy=policy, at=BASE)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # Matching own tenant tag and timezone-equivalent ISO are accepted.
        matched = budget.evaluate_error_budget(
            'ten_a', [sample('2026-12-21T08:00:00+08:00', True,
                             tenant_id='ten_a')],
            policy=policy, at=BASE)
        self.assertEqual(windows_by_name(matched)['one_hour']['total_samples'], 1)
        for at in (None, 'bad', datetime(2026, 12, 21, 0, 0), True,
                   [], SECRET_MARKER):
            with self.assertRaises(budget.ErrorBudgetValidationError) as caught:
                budget.evaluate_error_budget('ten_a', [], policy=policy, at=at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_policy in ('policy', {}, [], 7):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.evaluate_error_budget(
                    'ten_a', [], policy=bad_policy, at=BASE)
        for target in (SECRET_MARKER, True, None, -1, 101):
            with self.assertRaises(budget.ErrorBudgetValidationError) as caught:
                budget.ErrorBudgetPolicy(
                    target, (budget.BurnRateWindow('one_hour', 60, 1),))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))


class StoreAndPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'private-budget' / 'pilot.sqlite3'
        self.clock = FakeClock(BASE)
        self.store = budget.PilotErrorBudgetStore(self.path, now=self.clock)
        self.addCleanup(self.store.close)

    def test_store_sample_validation_isolation_listing_and_private_persistence(self):
        for invalid_now in (42, 'clock', []):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                budget.PilotErrorBudgetStore(':memory:', now=invalid_now)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertIs(budget.PilotErrorBudget, budget.PilotErrorBudgetStore)
        self.assertIs(budget.evaluate_burn_rate, budget.evaluate_error_budget)

        first = self.store.record_sample(
            'ten_a', True, observed_at='2026-12-21T08:00:00+08:00',
            sample_id='smp-shared')
        self.assertEqual(first['tenant_id'], 'ten_a')
        self.assertEqual(first['sample_id'], 'smp-shared')
        self.assertEqual(first['observed_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertIs(first['available'], True)
        self.assertEqual(first['recorded_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.clock.value = BASE + 30 * MINUTE
        second = self.store.record_sample(
            'ten_a', False, observed_at=BASE + 10 * MINUTE)
        self.assertTrue(second['sample_id'].startswith('smp_'))
        self.assertEqual(second['recorded_at'],
                         '2026-12-21T00:30:00.000000+00:00')
        other = self.store.record_sample(
            'ten_b', False, observed_at=BASE, sample_id='smp-shared')
        self.assertEqual(other['tenant_id'], 'ten_b')
        self.assertEqual(other['available'], False)

        with self.assertRaises(budget.ErrorBudgetConflict) as caught:
            self.store.record_sample('ten_a', True,
                                     observed_at=BASE, sample_id='smp-shared')
        self.assertEqual(str(caught.exception), 'Sample already exists')
        self.assertEqual(self.store.get_sample('ten_a', 'smp-shared'), first)
        self.assertIsNone(self.store.get_sample('ten_b', second['sample_id']))
        self.assertIsNone(self.store.get_sample('ten_c', 'smp-shared'))
        self.assertIsNone(self.store.get_sample('ten_a', 'smp-missing'))

        a_samples = self.store.list_samples('ten_a')
        self.assertEqual([item['sample_id'] for item in a_samples],
                         ['smp-shared', second['sample_id']])
        self.assertEqual(
            [item['sample_id'] for item in self.store.list_samples(
                'ten_b')], ['smp-shared'])
        self.assertEqual(self.store.list_samples('ten_c'), [])
        self.assertEqual(
            [item['sample_id'] for item in self.store.list_samples(
                'ten_a', start=BASE + MINUTE)],
            [second['sample_id']])
        self.assertEqual(
            [item['sample_id'] for item in self.store.list_samples(
                'ten_a', end=BASE + MINUTE)],
            ['smp-shared'])
        self.assertEqual(
            [item['sample_id'] for item in self.store.list_samples(
                'ten_a', limit=1, offset=1)],
            [second['sample_id']])

        before_count = len(self.store.list_samples('ten_a'))
        for tenant in (None, '', ' ten', 'ten a', 'te\x00n', 't' * 201, 7):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.record_sample(tenant, True)
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.list_samples(tenant)
        for available in (1, 0, 'true', None, [], {}):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.record_sample('ten_a', available)
        for sample_id in ('', ' bad', 'bad id', 'a' * 129, 7):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.record_sample('ten_a', True, sample_id=sample_id)
        for observed in ('bad', '2026-12-21T00:00:00', True, []):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.record_sample(
                    'ten_a', True, observed_at=observed)
        for args in (
                dict(start='bad'), dict(end='bad'),
                dict(start=BASE + HOUR, end=BASE),
                dict(limit=0), dict(limit=501), dict(limit=True),
                dict(offset=-1), dict(offset=100001)):
            with self.assertRaises(budget.ErrorBudgetValidationError):
                self.store.list_samples('ten_a', **args)
        self.assertEqual(len(self.store.list_samples('ten_a')), before_count)

        # A325 interval-window table can coexist in the same SQLite file.
        availability_store = PilotAvailabilityStore(self.path)
        try:
            availability_store.create_window(
                'ten_a', 'incident', BASE + HOUR, BASE + 2 * HOUR,
                window_id='win-coexist')
        finally:
            availability_store.close()
        self.assertEqual(self.store.get_sample('ten_a', 'smp-shared'), first)

        self.store.close()
        self.store.close()
        for call in (
                lambda: self.store.get_sample('ten_a', 'smp-shared'),
                lambda: self.store.list_samples('ten_a'),
                lambda: self.store.record_sample('ten_a', True),
                lambda: self.store.evaluate('ten_a', at=BASE)):
            with self.assertRaises(budget.ErrorBudgetError):
                call()
        reopened = budget.PilotErrorBudgetStore(
            self.path, now=lambda: BASE + 2 * HOUR)
        try:
            self.assertEqual(reopened.get_sample('ten_a', 'smp-shared'), first)
            self.assertEqual(len(reopened.list_samples('ten_a')), 2)
            self.assertEqual(len(reopened.list_samples('ten_b')), 1)
        finally:
            reopened.close()

    def test_store_evaluation_injected_clock_tenant_isolation_and_determinism(self):
        policy = make_policy(80, (
            budget.BurnRateWindow('short', 60, 1.0),
            budget.BurnRateWindow('long', 3600, 1.5),
        ))
        self.store.record_sample(
            'ten_a', False, observed_at=BASE + HOUR - timedelta(seconds=30),
            sample_id='a-down-recent')
        self.store.record_sample(
            'ten_a', True, observed_at=BASE + HOUR - timedelta(seconds=20),
            sample_id='a-up-recent')
        self.store.record_sample(
            'ten_b', True, observed_at=BASE + HOUR - timedelta(seconds=20),
            sample_id='b-up')
        self.clock.value = BASE + HOUR
        before_samples = self.store.list_samples('ten_a')
        first = self.store.evaluate('ten_a', policy)
        self.assertEqual(first['tenant_id'], 'ten_a')
        self.assertEqual(first['evaluated_at'],
                         '2026-12-21T01:00:00.000000+00:00')
        same = self.store.report('ten_a', policy)
        self.assertEqual(first, same)
        self.assertEqual(self.store.list_samples('ten_a'), before_samples)
        # Timezone-offset equivalent evaluation instant is identical.
        plus8 = timezone(timedelta(hours=8))
        equivalent = self.store.evaluate(
            'ten_a', policy, at=(BASE + HOUR).astimezone(plus8).isoformat())
        self.assertEqual(equivalent, first)
        b_report = self.store.evaluate('ten_b', policy)
        self.assertEqual(b_report['tenant_id'], 'ten_b')
        self.assertEqual(windows_by_name(b_report)['short']['total_samples'], 1)
        self.assertEqual(windows_by_name(b_report)['short']['unavailable_samples'], 0)
        self.assertEqual(windows_by_name(b_report)['short']['status'], 'ok')
        empty_tenant = self.store.evaluate('ten_c', policy)
        self.assertEqual(empty_tenant['status'], 'no_data')
        self.assertFalse(empty_tenant['breached'])
        # Advancing the injected clock moves the rolling windows deterministically.
        self.clock.value = BASE + 2 * HOUR
        later = self.store.evaluate('ten_a', policy)
        self.assertEqual(later['evaluated_at'],
                         '2026-12-21T02:00:00.000000+00:00')
        self.assertEqual(later['status'], 'no_data')
        self.assertFalse(later['breached'])
        self.assertEqual(self.store.evaluate(
            'ten_a', policy, at=lambda: BASE + HOUR), first)

    def test_concurrent_recording_is_serialized_and_conflicts_once(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                self.store.record_sample, 'ten_a', True,
                observed_at=BASE, sample_id='smp-race') for _ in range(12)]
            successes = 0
            conflicts = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except budget.ErrorBudgetConflict:
                    conflicts += 1
        self.assertEqual((successes, conflicts), (1, 11))
        self.assertEqual(len(self.store.list_samples('ten_a')), 1)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(
                lambda index: self.store.record_sample(
                    'ten_b', index % 2 == 0,
                    observed_at=BASE + timedelta(seconds=index)),
                range(12)))
        self.assertEqual(len(results), 12)
        self.assertEqual(len(self.store.list_samples('ten_b')), 12)
        self.assertEqual(self.store.list_samples('ten_a')[0]['sample_id'],
                         'smp-race')


class CommercialAndSourceHygieneTests(unittest.TestCase):
    def test_no_external_call_imports_and_no_commercial_commitment_fields(self):
        path = Path(budget.__file__)
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'dataclasses', 'datetime', 'decimal',
            'math', 'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'pilot_availability', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        source_lower = source.lower()
        for forbidden in ('sla', 'guarantee', 'promise', 'price', 'pricing',
                          'currency', 'billing', 'invoice', 'payment',
                          'revenue', 'refund', 'credit'):
            self.assertNotIn(forbidden, source_lower)
        report = budget.evaluate_error_budget(
            'ten_a', [sample(BASE, True)], at=BASE)
        blob = json.dumps(report, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'payment', 'revenue', '$', 'usd'):
            self.assertNotIn(marker, blob)
        self.assertIs(report['policy']['example_only'], True)
        self.assertEqual(report['policy']['label'], budget.EXAMPLE_POLICY_LABEL)
        self.assertEqual(report['policy']['notice'], budget.NOTICE_EXAMPLE)


if __name__ == '__main__':
    unittest.main()

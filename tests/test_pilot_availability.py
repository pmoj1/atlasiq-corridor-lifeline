"""A325 deterministic synthetic tests for pilot availability reporting.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, network, provider or deployment calls. Covers pure synthetic uptime/
incident window maths (clipping, touching/overlap merging, order determinism,
timezone equivalence, injected clock), error-budget pure maths with caller-
supplied targets, validation/clear errors without secret echo, tenant-scoped
store isolation/persistence/read-only evaluation, authenticated wrapper scope
checks, and absence of external-call imports or commercial/SLA promise fields.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_availability as availability

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A325-SECRET-MARKER-9f3a'


def micros(delta):
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class FakeAuth:
    def __init__(self, *, error=None, result=None):
        self.error = error
        self.result = result
        self.calls = []

    def require_tenant(self, principal, tenant_id):
        self.calls.append((principal, tenant_id))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {'tenant_id': tenant_id}


class NoStoreAccess:
    def __init__(self):
        self.calls = 0

    def windows_for_tenant(self, tenant_id):
        self.calls += 1
        raise AssertionError('store accessed before authorization/validation')


class FakeWindowStore:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def windows_for_tenant(self, tenant_id):
        self.calls.append(tenant_id)
        return list(self.rows)


def window(start, end, **extra):
    value = {'start': start, 'end': end}
    value.update(extra)
    return value


class PureAvailabilityTests(unittest.TestCase):
    def test_overlap_clipping_touching_merge_order_timezone_and_boundaries(self):
        incidents = [
            window(BASE - 2 * HOUR, BASE - 1 * HOUR),          # before: ignored
            window(BASE + 30 * MINUTE, BASE + 90 * MINUTE),    # 1h
            window(BASE + 60 * MINUTE, BASE + 120 * MINUTE),   # overlaps -> 1h
            window(BASE + 120 * MINUTE, BASE + 150 * MINUTE),  # touches -> 30m
            window(BASE + 5 * HOUR, BASE + 5 * HOUR + 30 * MINUTE),
            window(BASE + 23 * HOUR + 30 * MINUTE,
                   BASE + 24 * HOUR + 30 * MINUTE),            # clipped at end
            window(BASE + 25 * HOUR, BASE + 26 * HOUR),        # after: ignored
        ]
        original = [dict(item) for item in incidents]
        report = availability.evaluate_availability(
            'ten_alpha', period_start=BASE, period_end=BASE + DAY,
            incident_windows=incidents, now=BASE + DAY)
        self.assertEqual(incidents, original)
        self.assertEqual(report['format'], availability.AVAILABILITY_FORMAT)
        self.assertEqual(report['version'], availability.AVAILABILITY_VERSION)
        self.assertEqual(report['tenant_id'], 'ten_alpha')
        self.assertEqual(report['period_start'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(report['period_end'],
                         '2026-12-22T00:00:00.000000+00:00')
        self.assertEqual(report['evaluated_at'],
                         '2026-12-22T00:00:00.000000+00:00')
        self.assertEqual(report['period_microseconds'], 86_400_000_000)
        # Raw clipped incident duration: 1h + 1h + 30m + 30m + 30m = 3.5h.
        # Merged union: 00:30-02:30 (2h) + 05:00-05:30 (30m) + 23:30-24:00
        # (30m) = 3h; trailing/leading windows are clipped/ignored.
        self.assertEqual(report['downtime_microseconds'], 10_800_000_000)
        self.assertEqual(report['uptime_microseconds'], 75_600_000_000)
        self.assertEqual(report['availability_percent'], 87.5)
        self.assertEqual(report['availability_ratio'], 0.875)
        self.assertEqual(report['window_summary'], {
            'eligible_uptime_microseconds': 86_400_000_000,
            'uncovered_microseconds': 0,
            'incident_downtime_microseconds': 10_800_000_000,
            'incident_outside_eligible_microseconds': 0,
        })
        summary = report['incident_windows']
        self.assertEqual(summary['input_count'], 7)
        self.assertEqual(summary['clipped_count'], 5)
        self.assertEqual(summary['ignored_count'], 2)
        self.assertEqual(summary['overlap_microseconds'], 1_800_000_000)
        self.assertEqual(summary['merged_duration_microseconds'],
                         10_800_000_000)
        self.assertEqual(summary['merged'], [
            {'start': '2026-12-21T00:30:00.000000+00:00',
             'end': '2026-12-21T02:30:00.000000+00:00',
             'duration_microseconds': 7_200_000_000},
            {'start': '2026-12-21T05:00:00.000000+00:00',
             'end': '2026-12-21T05:30:00.000000+00:00',
             'duration_microseconds': 1_800_000_000},
            {'start': '2026-12-21T23:30:00.000000+00:00',
             'end': '2026-12-22T00:00:00.000000+00:00',
             'duration_microseconds': 1_800_000_000},
        ])
        self.assertEqual(report['uptime_windows'], {
            'mode': 'full_period',
            'input_count': 0,
            'clipped_count': 0,
            'ignored_count': 0,
            'overlap_microseconds': 0,
            'merged_duration_microseconds': 86_400_000_000,
            'merged': [{
                'start': '2026-12-21T00:00:00.000000+00:00',
                'end': '2026-12-22T00:00:00.000000+00:00',
                'duration_microseconds': 86_400_000_000,
            }],
        })
        self.assertIsNone(report['target_percent'])
        self.assertIsNone(report['error_budget'])

        # Input order does not change the report.
        reordered = availability.evaluate_availability(
            'ten_alpha', period_start=BASE, period_end=BASE + DAY,
            incident_windows=list(reversed(incidents)), now=BASE + DAY)
        self.assertEqual(reordered, report)
        # Timezone-offset-equivalent period/window input is identical.
        plus8 = timezone(timedelta(hours=8))
        equivalent = availability.evaluate_availability(
            'ten_alpha', period_start=BASE.astimezone(plus8).isoformat(),
            period_end=(BASE + DAY).astimezone(plus8).isoformat(),
            incident_windows=[
                (item['start'].astimezone(plus8).isoformat(),
                 item['end'].astimezone(plus8).isoformat())
                for item in incidents
            ],
            now=(BASE + DAY).astimezone(plus8))
        self.assertEqual(equivalent, report)

        # Whole-period incident: zero availability, full non-negative downtime.
        outage = availability.evaluate_availability(
            'ten_alpha', period_start=BASE, period_end=BASE + DAY,
            incident_windows=[(BASE - HOUR, BASE + DAY + HOUR)],
            target_percent=100, now=BASE + DAY)
        self.assertEqual(outage['uptime_microseconds'], 0)
        self.assertEqual(outage['downtime_microseconds'], 86_400_000_000)
        self.assertEqual(outage['availability_percent'], 0.0)
        self.assertEqual(outage['incident_windows']['overlap_microseconds'], 0)
        self.assertEqual(outage['incident_windows']['merged'], [{
            'start': '2026-12-21T00:00:00.000000+00:00',
            'end': '2026-12-22T00:00:00.000000+00:00',
            'duration_microseconds': 86_400_000_000,
        }])
        self.assertTrue(outage['error_budget']['exceeded'])
        self.assertEqual(outage['error_budget']['allowed_downtime_microseconds'], 0)
        self.assertEqual(outage['error_budget']['remaining_microseconds'],
                         -86_400_000_000)

        # No windows means 100% availability for the supplied period.
        clear = availability.evaluate_availability(
            'ten_alpha', period_start=BASE, period_end=BASE + DAY,
            target_percent=99.0, now=BASE + DAY)
        self.assertEqual(clear['downtime_microseconds'], 0)
        self.assertEqual(clear['availability_percent'], 100.0)
        self.assertEqual(clear['availability_ratio'], 1.0)
        self.assertTrue(clear['error_budget']['within_target'])
        self.assertFalse(clear['error_budget']['exceeded'])
        self.assertEqual(clear['error_budget']['remaining_microseconds'],
                         864_000_000)

    def test_uptime_windows_subtraction_uncovered_and_empty_uptime(self):
        uptime = [
            window(BASE, BASE + 8 * HOUR),
            window(BASE + 5 * HOUR, BASE + 12 * HOUR),  # overlap -> 4h saved
        ]
        incidents = [
            window(BASE + 6 * HOUR, BASE + 7 * HOUR),          # inside -> 1h
            window(BASE + 11 * HOUR, BASE + 13 * HOUR),        # 1h inside+1h out
            window(BASE + 18 * HOUR, BASE + 19 * HOUR),        # outside
        ]
        report = availability.evaluate_availability(
            'ten_beta', period_start=BASE, period_end=BASE + DAY,
            uptime_windows=uptime, incident_windows=incidents,
            target_percent=50.0, now=BASE + DAY)
        # Eligible uptime union = 12h (0-8h + 5-12h raw 15h, overlap 3h).
        # Incidents clip 4h total; 2h intersects eligible uptime; 2h falls
        # outside it and is reported separately without double counting.
        # Available = 10h.
        self.assertEqual(report['uptime_windows'], {
            'mode': 'explicit_uptime_windows',
            'input_count': 2,
            'clipped_count': 2,
            'ignored_count': 0,
            'overlap_microseconds': 10_800_000_000,
            'merged_duration_microseconds': 43_200_000_000,
            'merged': [{
                'start': '2026-12-21T00:00:00.000000+00:00',
                'end': '2026-12-21T12:00:00.000000+00:00',
                'duration_microseconds': 43_200_000_000,
            }],
        })
        self.assertEqual(report['incident_windows']['input_count'], 3)
        self.assertEqual(report['incident_windows']['clipped_count'], 3)
        self.assertEqual(report['incident_windows']['ignored_count'], 0)
        self.assertEqual(report['incident_windows']['overlap_microseconds'], 0)
        self.assertEqual(report['incident_windows']['merged_duration_microseconds'],
                         14_400_000_000)
        self.assertEqual(report['window_summary'], {
            'eligible_uptime_microseconds': 43_200_000_000,
            'uncovered_microseconds': 43_200_000_000,
            'incident_downtime_microseconds': 7_200_000_000,
            'incident_outside_eligible_microseconds': 7_200_000_000,
        })
        self.assertEqual(report['uptime_microseconds'], 36_000_000_000)
        self.assertEqual(report['downtime_microseconds'], 50_400_000_000)
        self.assertEqual(report['availability_ratio'], 10.0 / 24.0)
        self.assertEqual(report['target_percent'], 50)
        self.assertEqual(report['error_budget'], {
            'target_percent': 50,
            'allowed_downtime_microseconds': 43_200_000_000,
            'consumed_downtime_microseconds': 50_400_000_000,
            'remaining_microseconds': -7_200_000_000,
            'remaining_seconds': -7200,
            'exceeded': True,
            'within_target': False,
        })

        # Explicit empty uptime windows mean zero observed uptime.
        none_up = availability.evaluate_availability(
            'ten_beta', period_start=BASE, period_end=BASE + DAY,
            uptime_windows=[], incident_windows=[], target_percent=100,
            now=BASE + DAY)
        self.assertEqual(none_up['uptime_microseconds'], 0)
        self.assertEqual(none_up['downtime_microseconds'], 86_400_000_000)
        self.assertEqual(none_up['availability_percent'], 0.0)
        self.assertEqual(none_up['uptime_windows']['mode'],
                         'explicit_uptime_windows')
        self.assertEqual(none_up['uptime_windows']['merged'], [])
        self.assertEqual(none_up['window_summary']['uncovered_microseconds'],
                         86_400_000_000)
        self.assertEqual(none_up['window_summary']['incident_downtime_microseconds'],
                         0)
        self.assertTrue(none_up['error_budget']['exceeded'])
        self.assertEqual(none_up['error_budget']['remaining_microseconds'],
                         -86_400_000_000)

        # Uptime windows wholly outside the period are ignored -> zero eligible.
        outside_up = availability.evaluate_availability(
            'ten_beta', period_start=BASE, period_end=BASE + DAY,
            uptime_windows=[window(BASE - 3 * HOUR, BASE - HOUR)],
            now=BASE + DAY)
        self.assertEqual(outside_up['uptime_windows']['input_count'], 1)
        self.assertEqual(outside_up['uptime_windows']['ignored_count'], 1)
        self.assertEqual(outside_up['uptime_microseconds'], 0)

    def test_injected_clock_callable_default_period_end_and_epoch_inputs(self):
        clock = FakeClock(BASE + 6 * HOUR)
        calls = []
        def injected_now():
            calls.append('called')
            return clock()
        report = availability.evaluate_availability(
            'ten_alpha', period_start=BASE,
            incident_windows=[window(BASE + HOUR, BASE + 2 * HOUR)],
            target_percent=80, now=injected_now)
        self.assertEqual(calls, ['called'])
        self.assertEqual(report['period_end'],
                         '2026-12-21T06:00:00.000000+00:00')
        self.assertEqual(report['evaluated_at'],
                         '2026-12-21T06:00:00.000000+00:00')
        self.assertEqual(report['period_microseconds'], 21_600_000_000)
        self.assertEqual(report['downtime_microseconds'], 3_600_000_000)
        self.assertEqual(report['uptime_microseconds'], 18_000_000_000)
        self.assertEqual(report['availability_percent'], 18_000_000_000 * 100.0 / 21_600_000_000)
        # Epoch seconds are accepted for period/window/now inputs too.
        base_epoch = BASE.timestamp()
        epoch_report = availability.evaluate_availability(
            'ten_alpha', period_start=base_epoch,
            period_end=base_epoch + 6 * 3600,
            incident_windows=[(base_epoch + 3600, base_epoch + 7200)],
            target_percent=80, now=base_epoch + 6 * 3600)
        self.assertEqual(epoch_report, report)


class ErrorBudgetMathTests(unittest.TestCase):
    def test_compute_error_budget_exact_boundaries_and_decimal_precision(self):
        period = 100_000_000  # 100 seconds in microseconds
        self.assertEqual(availability.compute_error_budget(
            period, 0, target_percent=99.0), {
            'target_percent': 99,
            'allowed_downtime_microseconds': 1_000_000,
            'consumed_downtime_microseconds': 0,
            'remaining_microseconds': 1_000_000,
            'remaining_seconds': 1,
            'exceeded': False,
            'within_target': True,
        })
        half = availability.compute_error_budget(
            period, 500_000, target_percent=99.0)
        self.assertEqual(half['remaining_microseconds'], 500_000)
        self.assertEqual(half['remaining_seconds'], 0.5)
        self.assertFalse(half['exceeded'])
        # Exactly consumed budget is still within target with zero remaining.
        boundary = availability.compute_error_budget(
            period, 1_000_000, target_percent=99.0)
        self.assertEqual(boundary['remaining_microseconds'], 0)
        self.assertEqual(boundary['remaining_seconds'], 0)
        self.assertFalse(boundary['exceeded'])
        self.assertTrue(boundary['within_target'])
        over = availability.compute_error_budget(
            period, 1_000_001, target_percent=99.0)
        self.assertEqual(over['remaining_microseconds'], -1)
        self.assertEqual(over['remaining_seconds'], -1e-06)
        self.assertTrue(over['exceeded'])
        self.assertFalse(over['within_target'])

        # Target 100 allows zero downtime; target 0 allows the whole period.
        strict = availability.compute_error_budget(
            period, 1, target_percent=100)
        self.assertEqual(strict['allowed_downtime_microseconds'], 0)
        self.assertEqual(strict['remaining_microseconds'], -1)
        self.assertTrue(strict['exceeded'])
        zero_ok = availability.compute_error_budget(
            period, 0, target_percent=100)
        self.assertEqual(zero_ok['remaining_microseconds'], 0)
        self.assertFalse(zero_ok['exceeded'])
        loose = availability.compute_error_budget(
            period, period, target_percent=0)
        self.assertEqual(loose['allowed_downtime_microseconds'], period)
        self.assertEqual(loose['remaining_microseconds'], 0)
        self.assertTrue(loose['within_target'])
        loose_ok = availability.compute_error_budget(
            period, 0, target_percent=0)
        self.assertEqual(loose_ok['remaining_microseconds'], period)

        # Decimal arithmetic avoids binary float drift on fractional targets.
        decimal_case = availability.compute_error_budget(
            1_000_000_000, 100_000, target_percent=99.95)
        self.assertEqual(decimal_case['allowed_downtime_microseconds'], 500_000)
        self.assertEqual(decimal_case['remaining_microseconds'], 400_000)
        self.assertEqual(decimal_case['remaining_seconds'], 0.4)
        self.assertFalse(decimal_case['exceeded'])
        # A target without a supplied value is refused rather than defaulted.
        with self.assertRaises(availability.AvailabilityValidationError):
            availability.compute_error_budget(period, 0, target_percent=None)

    def test_error_budget_validation_and_no_secret_echo(self):
        for period in (0, -1, True, 1.5, '100', None, [1]):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.compute_error_budget(period, 0, target_percent=99)
        for downtime in (-1, 101, True, 1.5, '1', None, [1]):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.compute_error_budget(
                    100, downtime, target_percent=99)
        for target in (None, True, '99', [], float('nan'), float('inf'),
                       -0.01, 100.01, -math.inf):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.compute_error_budget(100, 0, target_percent=target)
        with self.assertRaises(availability.AvailabilityValidationError) as caught:
            availability.compute_error_budget(100, 0, target_percent=SECRET_MARKER)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for target in (99.0, 0, 100, 99.95, 99.5):
            result = availability.compute_error_budget(100, 0,
                                                       target_percent=target)
            json.dumps(result, allow_nan=False)
            self.assertIn('remaining_microseconds', result)


class ValidationAndSafetyTests(unittest.TestCase):
    def test_invalid_inputs_raise_clear_errors_without_secret_echo(self):
        base_report_args = dict(period_start=BASE, period_end=BASE + DAY,
                                now=BASE + DAY)
        bad_tenants = (None, '', ' ten', 'ten ', 'te n', 'te\x00n', 't' * 201,
                       7, True, ['ten'])
        for tenant in bad_tenants:
            with self.subTest(tenant=repr(tenant)[:30]):
                with self.assertRaises(availability.AvailabilityValidationError):
                    availability.evaluate_availability(tenant, **base_report_args)
        for period_start, period_end in (
                (None, BASE + DAY),
                ('not-a-timestamp', BASE + DAY),
                (datetime(2026, 12, 21, 0, 0), BASE + DAY),
                (BASE, BASE),
                (BASE + DAY, BASE),
                (True, BASE + DAY),
                ([], BASE + DAY)):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.evaluate_availability(
                    'ten_a', period_start=period_start, period_end=period_end,
                    now=BASE + DAY)
        for windows in ('not-iterable', b'bytes', 4, [None], [('only-one',)],
                        [{'start': BASE}], [{'start': BASE, 'end': BASE + HOUR,
                                              'unknown': 1}],
                        [window(BASE, BASE)],
                        [window(BASE + HOUR, BASE)],
                        [window(BASE, BASE + HOUR, kind='incident')],
                        [window('bad', BASE + HOUR)],
                        [window(BASE, 'bad')],
                        [window(datetime(2026, 12, 21, 0, 0), BASE + HOUR)],
                        [window(BASE, BASE + HOUR, kind='downtime')]):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.evaluate_availability(
                    'ten_a', period_start=BASE, period_end=BASE + DAY,
                    uptime_windows=windows, now=BASE + DAY)
        for target in (True, '99', [], float('nan'), float('inf'), -1, 101):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.evaluate_availability(
                    'ten_a', period_start=BASE, period_end=BASE + DAY,
                    target_percent=target, now=BASE + DAY)
        # Foreign tenant-tagged windows are refused, matching tenant accepted.
        with self.assertRaises(availability.AvailabilityScopeError):
            availability.evaluate_availability(
                'ten_a', period_start=BASE, period_end=BASE + DAY,
                incident_windows=[window(BASE, BASE + HOUR, tenant_id='ten_b')],
                now=BASE + DAY)
        with self.assertRaises(availability.AvailabilityScopeError):
            availability.evaluate_availability(
                'ten_a', period_start=BASE, period_end=BASE + DAY,
                incident_windows=[window(BASE, BASE + HOUR, tenant_id=123)],
                now=BASE + DAY)
        matched = availability.evaluate_availability(
            'ten_a', period_start=BASE, period_end=BASE + DAY,
            incident_windows=[window(BASE, BASE + HOUR, tenant_id='ten_a',
                                     window_id='win-own',
                                     created_at=BASE)],
            now=BASE + DAY)
        self.assertEqual(matched['downtime_microseconds'], 3_600_000_000)

        # Secret-looking invalid values are never echoed in exception messages.
        cases = [
            ('tenant', lambda: availability.evaluate_availability(
                ' ' + SECRET_MARKER + ' ', **base_report_args)),
            ('target', lambda: availability.evaluate_availability(
                'ten_a', target_percent=SECRET_MARKER, **base_report_args)),
            ('period', lambda: availability.evaluate_availability(
                'ten_a', period_start=SECRET_MARKER, period_end=BASE + DAY,
                now=BASE + DAY)),
            ('window', lambda: availability.evaluate_availability(
                'ten_a', period_start=BASE, period_end=BASE + DAY,
                incident_windows=[window(SECRET_MARKER, BASE + DAY)],
                now=BASE + DAY)),
            ('scope', lambda: availability.evaluate_availability(
                'ten_a', period_start=BASE, period_end=BASE + DAY,
                incident_windows=[window(BASE, BASE + HOUR,
                                         tenant_id=SECRET_MARKER)],
                now=BASE + DAY)),
            ('clock', lambda: availability.evaluate_availability(
                'ten_a', period_start=BASE, period_end=BASE + DAY,
                now=lambda: (_ for _ in ()).throw(ValueError(SECRET_MARKER)))),
        ]
        for label, call in cases:
            with self.subTest(case=label):
                with self.assertRaises(availability.AvailabilityError) as caught:
                    call()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_module_imports_no_external_actions_and_no_commercial_promise_fields(self):
        path = Path(availability.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'datetime', 'decimal', 'math',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        source_lower = path.read_text(encoding='utf-8').lower()
        for forbidden in ('guarantee', 'promise', 'price', 'pricing', 'currency',
                          'billing', 'invoice', 'payment', 'revenue', 'refund',
                          'credit', 'sla'):
            self.assertNotIn(forbidden, source_lower)
        # Public aliases/exports remain the documented surface.
        self.assertIs(availability.PilotAvailability,
                      availability.PilotAvailabilityStore)
        self.assertIs(availability.calculate_availability,
                      availability.evaluate_availability)
        for name in ('compute_error_budget', 'evaluate_availability',
                     'build_tenant_availability_report',
                     'PilotAvailabilityStore', 'AvailabilityError',
                     'AvailabilityValidationError', 'AvailabilityConflict',
                     'AvailabilityScopeError'):
            self.assertIn(name, availability.__all__)


class StoreTenantIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'pilot_availability.sqlite3'
        self.clock = FakeClock(BASE)
        self.store = availability.PilotAvailabilityStore(
            self.path, now=self.clock)
        self.addCleanup(self.store.close)

    def test_store_isolation_validation_persistence_modes_and_read_only_eval(self):
        for invalid_now in (42, 'clock', []):
            with self.assertRaises(availability.AvailabilityValidationError):
                availability.PilotAvailabilityStore(':memory:', now=invalid_now)
        # Create overlapping incident windows in tenant A, same id in tenant B.
        created_a1 = self.store.create_window(
            'ten_a', 'incident', BASE + HOUR, BASE + 2 * HOUR,
            window_id='win-shared')
        self.assertEqual(created_a1['tenant_id'], 'ten_a')
        self.assertEqual(created_a1['kind'], 'incident')
        self.assertEqual(created_a1['recorded_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.clock.now = BASE + 30 * MINUTE
        self.store.create_window(
            'ten_a', 'incident', BASE + 90 * MINUTE, BASE + 150 * MINUTE,
            window_id='win-a-overlap')
        created_b = self.store.create_window(
            'ten_b', 'incident', BASE + 10 * HOUR, BASE + 11 * HOUR,
            window_id='win-shared')
        self.assertEqual(created_b['tenant_id'], 'ten_b')
        self.assertEqual(created_b['recorded_at'],
                         '2026-12-21T00:30:00.000000+00:00')
        self.store.create_window(
            'ten_b', 'uptime', BASE, BASE + 12 * HOUR,
            window_id='win-b-uptime')
        # Same window_id is independent per tenant; duplicate same tenant fails.
        with self.assertRaises(availability.AvailabilityConflict):
            self.store.create_window(
                'ten_a', 'incident', BASE, BASE + HOUR, window_id='win-shared')
        self.assertEqual(
            self.store.get_window('ten_a', 'win-shared')['start'],
            '2026-12-21T01:00:00.000000+00:00')
        self.assertEqual(
            self.store.get_window('ten_b', 'win-shared')['start'],
            '2026-12-21T10:00:00.000000+00:00')
        self.assertIsNone(self.store.get_window('ten_b', 'win-a-overlap'))
        self.assertIsNone(self.store.get_window('ten_a', 'missing'))
        # Invalid windows are rejected before any write.
        before_list = self.store.list_windows('ten_a')
        invalid_windows = (
            ('ten_a', 'bad-kind', BASE, BASE + HOUR),
            ('bad tenant', 'incident', BASE, BASE + HOUR),
            ('ten_a', 'incident', BASE + HOUR, BASE + HOUR),
            ('ten_a', 'incident', BASE + HOUR, BASE),
            ('ten_a', 'incident', 'not-a-date', BASE + HOUR),
        )
        for tenant, kind, start, end in invalid_windows:
            with self.assertRaises(availability.AvailabilityValidationError):
                self.store.create_window(tenant, kind, start, end)
        with self.assertRaises(availability.AvailabilityValidationError):
            self.store.create_window(
                'ten_a', 'incident', BASE, BASE + HOUR, window_id='bad id')
        with self.assertRaises(availability.AvailabilityValidationError):
            self.clock.now = datetime(2026, 12, 21, 0, 0)  # naive clock
            self.store.create_window('ten_a', 'incident', BASE, BASE + HOUR)
        self.clock.now = BASE + 30 * MINUTE
        self.assertEqual(self.store.list_windows('ten_a'), before_list)

        # List/get are tenant scoped, sorted and filterable; invalid paging clear.
        self.assertEqual([item['window_id'] for item in
                          self.store.list_windows('ten_a')],
                         ['win-shared', 'win-a-overlap'])
        self.assertEqual([item['window_id'] for item in
                          self.store.list_windows('ten_b', kind='uptime')],
                         ['win-b-uptime'])
        self.assertEqual([item['window_id'] for item in
                          self.store.list_windows('ten_b', kind='incident')],
                         ['win-shared'])
        for kwargs in ({'limit': 0}, {'limit': 501}, {'limit': True},
                       {'offset': -1}, {'offset': 100001}, {'kind': 'bad'}):
            with self.assertRaises(availability.AvailabilityValidationError):
                self.store.list_windows('ten_a', **kwargs)
        # Evaluation uses only own-tenant windows and is read-only.
        self.store._db.commit()
        bytes_before = self.path.read_bytes()
        report_a = self.store.evaluate_tenant(
            'ten_a', period_start=BASE, period_end=BASE + DAY,
            target_percent=99.0, at=BASE + DAY)
        self.assertEqual(self.path.read_bytes(), bytes_before)
        self.assertEqual(report_a['tenant_id'], 'ten_a')
        # A: incidents 01:00-02:00 and 01:30-02:30 merge to 1.5h.
        self.assertEqual(report_a['incident_windows']['input_count'], 2)
        self.assertEqual(report_a['incident_windows']['overlap_microseconds'],
                         1_800_000_000)
        self.assertEqual(report_a['downtime_microseconds'], 5_400_000_000)
        self.assertEqual(report_a['uptime_microseconds'],
                         86_400_000_000 - 5_400_000_000)
        self.assertNotIn('win-b-uptime',
                         json.dumps(report_a))
        report_b = self.store.evaluate_tenant(
            'ten_b', period_start=BASE, period_end=BASE + DAY,
            target_percent=50.0, at=BASE + DAY)
        # B: uptime 00:00-12:00 (12h), incident 10:00-11:00 inside -> 11h up.
        self.assertEqual(report_b['window_summary']['eligible_uptime_microseconds'],
                         43_200_000_000)
        self.assertEqual(report_b['window_summary']['incident_downtime_microseconds'],
                         3_600_000_000)
        self.assertEqual(report_b['uptime_microseconds'], 39_600_000_000)
        self.assertEqual(report_b['downtime_microseconds'], 46_800_000_000)
        self.assertEqual(report_b['availability_ratio'], 11.0 / 24.0)
        self.assertEqual(report_b['error_budget']['remaining_microseconds'],
                         -3_600_000_000)
        self.assertTrue(report_b['error_budget']['exceeded'])
        # Tenant C sees no windows: 100% for the period.
        report_c = self.store.evaluate_tenant(
            'ten_c', period_start=BASE, period_end=BASE + DAY, at=BASE + DAY)
        self.assertEqual(report_c['downtime_microseconds'], 0)
        self.assertEqual(report_c['availability_percent'], 100.0)
        # Injected clock is used when period_end/at are omitted.
        self.clock.now = BASE + 6 * HOUR
        clock_report = self.store.evaluate_tenant(
            'ten_a', period_start=BASE, target_percent=80)
        self.assertEqual(clock_report['period_end'],
                         '2026-12-21T06:00:00.000000+00:00')
        self.assertEqual(clock_report['evaluated_at'],
                         '2026-12-21T06:00:00.000000+00:00')
        self.assertEqual(clock_report['downtime_microseconds'],
                         5_400_000_000)
        self.assertEqual(clock_report['period_microseconds'],
                         21_600_000_000)
        # Foreign delete is a no-op; own delete only removes own row.
        self.assertFalse(self.store.delete_window('ten_b', 'win-a-overlap'))
        self.assertIsNotNone(self.store.get_window('ten_a', 'win-a-overlap'))
        self.assertTrue(self.store.delete_window('ten_a', 'win-a-overlap'))
        self.assertFalse(self.store.delete_window('ten_a', 'win-a-overlap'))
        self.assertIsNotNone(self.store.get_window('ten_b', 'win-shared'))
        self.assertEqual(len(self.store.list_windows('ten_b')), 2)

        # Private file mode, persistence across reopen, and context-manager close.
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.store.close()
        self.store.close()
        reopened = availability.PilotAvailabilityStore(
            self.path, now=FakeClock(BASE + DAY))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_window('ten_b', 'win-shared')['start'],
                         '2026-12-21T10:00:00.000000+00:00')
        reopened_report = reopened.evaluate_tenant(
            'ten_b', period_start=BASE, period_end=BASE + DAY,
            target_percent=50.0)
        self.assertEqual(reopened_report, report_b)
        with availability.PilotAvailabilityStore(':memory:',
                                                 now=FakeClock(BASE)) as memory:
            self.assertIsInstance(memory, availability.PilotAvailability)
            memory.create_window('ten_mem', 'incident', BASE, BASE + HOUR)
            self.assertEqual(
                memory.evaluate_tenant('ten_mem', period_start=BASE,
                                       period_end=BASE + DAY)['downtime_microseconds'],
                 3_600_000_000)
        with self.assertRaises(availability.AvailabilityError):
            memory.create_window('ten_mem', 'incident', BASE, BASE + HOUR)
        self.store = reopened


class AuthenticatedWrapperTests(unittest.TestCase):
    def test_auth_before_store_scope_violations_and_clear_errors(self):
        principal = {'tenant_id': 'ten_a', 'user_id': 'usr_1', 'email':
                     'synthetic-a325@example.invalid'}
        own_rows = [
            window(BASE + HOUR, BASE + 2 * HOUR, tenant_id='ten_a',
                   kind='incident', window_id='win-1',
                   created_at='2026-12-21T00:00:00.000000+00:00'),
        ]
        fake_auth = FakeAuth()
        fake_store = FakeWindowStore(own_rows)
        report = availability.build_tenant_availability_report(
            principal, auth=fake_auth, store=fake_store,
            period_start=BASE, period_end=BASE + DAY,
            target_percent=99.0, now=BASE + DAY)
        self.assertEqual(report['tenant_id'], 'ten_a')
        self.assertEqual(report['downtime_microseconds'], 3_600_000_000)
        self.assertEqual(report['error_budget']['exceeded'], True)
        self.assertEqual(fake_auth.calls, [(principal, 'ten_a')])
        self.assertEqual(fake_store.calls, ['ten_a'])

        # Unauthorized/invalid principals never touch the store and leak no auth
        # exception text or caller marker.
        secret_auth_error = RuntimeError('auth ' + SECRET_MARKER)
        no_store = NoStoreAccess()
        for bad_principal, auth in (
                (None, FakeAuth()),
                ({}, FakeAuth()),
                ('not-a-mapping', FakeAuth()),
                (principal, None),
                (principal, FakeAuth(error=secret_auth_error)),
                (principal, FakeAuth(result={'tenant_id': None})),
                (principal, FakeAuth(result={'tenant_id': ' bad tenant '}))):
            with self.subTest(principal=repr(bad_principal)[:30]):
                before = no_store.calls
                with self.assertRaises(availability.AvailabilityError) as caught:
                    availability.build_tenant_availability_report(
                        bad_principal, auth=auth, store=no_store,
                        period_start=BASE, period_end=BASE + DAY,
                        now=BASE + DAY)
                self.assertEqual(no_store.calls, before)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Invalid period/target fail before store access too.
        for kwargs in (
                {'period_start': BASE, 'period_end': BASE,
                 'target_percent': 99},
                {'period_start': BASE, 'period_end': BASE + DAY,
                 'target_percent': 101},
                {'period_start': BASE, 'period_end': BASE + DAY,
                 'target_percent': SECRET_MARKER}):
            with self.assertRaises(availability.AvailabilityValidationError) as caught:
                availability.build_tenant_availability_report(
                    principal, auth=FakeAuth(), store=no_store,
                    now=BASE + DAY, **kwargs)
            self.assertEqual(no_store.calls, 0)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Foreign/non-object rows from a store are refused, never included.
        foreign_rows = [window(BASE, BASE + HOUR, tenant_id='ten_b',
                               kind='incident')]
        with self.assertRaises(availability.AvailabilityScopeError) as caught:
            availability.build_tenant_availability_report(
                principal, auth=FakeAuth(), store=FakeWindowStore(foreign_rows),
                period_start=BASE, period_end=BASE + DAY, now=BASE + DAY)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_rows in (['not-a-row'], [{'tenant_id': 'ten_a', 'kind': 'incident',
                                          'start': BASE, 'end': BASE + HOUR,
                                          'unknown': 1}],
                         [{'tenant_id': 'ten_a', 'kind': 'downtime',
                           'start': BASE, 'end': BASE + HOUR}]):
            with self.assertRaises(availability.AvailabilityError):
                availability.build_tenant_availability_report(
                    principal, auth=FakeAuth(),
                    store=FakeWindowStore(bad_rows),
                    period_start=BASE, period_end=BASE + DAY, now=BASE + DAY)

        # Missing store or storage error yields generic safe errors.
        with self.assertRaises(availability.AvailabilityError) as caught:
            availability.build_tenant_availability_report(
                principal, auth=FakeAuth(), store=None,
                period_start=BASE, period_end=BASE + DAY, now=BASE + DAY)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        class BrokenStore:
            def windows_for_tenant(self, tenant_id):
                raise sqlite3.OperationalError(SECRET_MARKER)

        with self.assertRaises(availability.AvailabilityError) as caught:
            availability.build_tenant_availability_report(
                principal, auth=FakeAuth(), store=BrokenStore(),
                period_start=BASE, period_end=BASE + DAY, now=BASE + DAY)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Real store integration through wrapper is deterministic and isolated.
        with tempfile.TemporaryDirectory() as tmp:
            store = availability.PilotAvailabilityStore(
                Path(tmp) / 'pilot_availability.sqlite3', now=FakeClock(BASE))
            try:
                store.create_window('ten_a', 'incident', BASE + HOUR,
                                    BASE + 2 * HOUR)
                store.create_window('ten_b', 'incident', BASE + 3 * HOUR,
                                    BASE + 4 * HOUR)
                wrapped = availability.build_tenant_availability_report(
                    principal, auth=FakeAuth(), store=store,
                    period_start=BASE, period_end=BASE + DAY,
                    target_percent=99.0, now=BASE + DAY)
                self.assertEqual(wrapped['downtime_microseconds'],
                                 3_600_000_000)
                self.assertEqual(wrapped, store.evaluate_tenant(
                    'ten_a', period_start=BASE, period_end=BASE + DAY,
                    target_percent=99.0, at=BASE + DAY))
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()

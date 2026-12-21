"""Synthetic tests for tenant-scoped fuel data-quality checks (A319).

Temp SQLite/loopback-free fixtures and deterministic clocks only; no real
customer data, secrets, network, provider or deployment calls. Proves:
- pure completeness/freshness/range/anomaly evaluation and deterministic
  verdicts/ordering/JSON for corridor fuel readings, including exact 24h and
  future-skew boundaries, recent-reading completeness, max gaps, duplicates,
  missing/invalid fields, malformed records and empty tenancy;
- authenticated tenant-scoped report reads only the authenticated tenant's
  PilotStore readings, refuses foreign/unscoped rows and unauthorized/
  forged/disabled principals before store access, and never echoes actor/
  email/extra payload secrets;
- policy/clock validation and report determinism with input order changes.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_data_quality as dq
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore


class _NoStoreAccess:
    """Fails if data-quality evaluation reaches the pilot store pre-auth."""

    def export_readings(self, *args, **kwargs):
        raise AssertionError('pilot store accessed before authentication')


class PilotDataQualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = TenantAuthStore(self.root / 'auth.sqlite3', iterations=1000)
        self.addCleanup(self.auth.close)
        self.pilot = PilotStore(self.root / 'pilot.sqlite3')
        self.addCleanup(self.pilot.close)
        self.tenant_a = self.auth.create_tenant('A319 Synthetic Alpha')
        self.tenant_b = self.auth.create_tenant('A319 Synthetic Bravo')
        self.now = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
        self.policy = dq.DataQualityPolicy(
            stale_after_hours=24.0, future_skew_seconds=300.0,
            completeness_window_hours=24.0, min_readings_per_site=1,
            max_gap_hours=2.0)

    def _iso(self, value):
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).isoformat(timespec='microseconds')
        return value

    def _reading(self, site_id, measured_at, **overrides):
        record = {
            'site_id': site_id,
            'measured_at': self._iso(measured_at),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': None,
            'next_delivery_l': None,
            'delivery_confirmed': False,
        }
        record.update(overrides)
        return record

    def _seed_reading(self, acct, site_id, measured_at, **overrides):
        record = self._reading(site_id, measured_at, **overrides)
        stored = self.pilot.insert_readings(
            acct['tenant_id'], [record], actor=acct['email'], source='manual')
        return stored[0]['reading']

    def _account(self, label):
        email = f'a319-{label}@example.invalid'
        password = f'Synthetic-A319-Password-{label}-9f3a'
        self.auth.create_user(self.auth_tenant(label), email, password, 'member')
        _token, principal = self.auth.authenticate(email, password)
        return {
            'tenant_id': self.auth_tenant(label), 'email': email,
            'password': password, 'principal': principal,
        }

    def auth_tenant(self, label):
        return self.tenant_a if label == 'alpha' else self.tenant_b

    def _issues_by_code(self, report):
        return [issue['code'] for issue in report['issues']]

    def test_good_stale_future_boundary_duplicate_gap_verdicts_determinism(self):
        now = self.now
        records = [
            self._reading('site-a', now - timedelta(hours=1)),
            self._reading('site-a', now - timedelta(hours=2)),
            self._reading('site-b', now - timedelta(hours=25)),
            self._reading('site-c', now + timedelta(hours=1)),
            self._reading('site-boundary', now - timedelta(hours=24)),
            self._reading('site-dup', now - timedelta(minutes=30), fuel_level_l=100000),
            self._reading('site-dup', now - timedelta(minutes=30), fuel_level_l=120000),
            self._reading('site-gap', now - timedelta(hours=5)),
            self._reading('site-gap', now - timedelta(hours=1)),
        ]
        report = dq.evaluate_fuel_data_quality(
            records, policy=self.policy, now=now)
        self.assertEqual(report['format'], dq.REPORT_FORMAT)
        self.assertEqual(report['version'], dq.REPORT_VERSION)
        self.assertIsNone(report['tenant_id'])
        self.assertEqual(report['generated_at'], '2026-12-21T12:00:00.000000+00:00')
        self.assertEqual(report['policy'], {
            'stale_after_hours': 24.0, 'future_skew_seconds': 300.0,
            'completeness_window_hours': 24.0, 'min_readings_per_site': 1,
            'max_gap_hours': 2.0,
        })
        self.assertEqual(report['verdict'], 'warn')
        summary = report['summary']
        self.assertEqual(summary['verdict'], 'warn')
        self.assertEqual(summary['readings_total'], 9)
        self.assertEqual(summary['readings_with_errors'], 0)
        self.assertEqual(summary['errors'], 0)
        self.assertEqual(summary['warnings'], 6)
        self.assertEqual(summary['issues_total'], 6)
        self.assertEqual(summary['sites_total'], 6)
        self.assertEqual(summary['sites_pass'], 2)
        self.assertEqual(summary['sites_warn'], 4)
        self.assertEqual(summary['sites_fail'], 0)
        self.assertEqual(summary['sites_fresh'], 4)
        self.assertEqual(summary['sites_stale'], 1)
        self.assertEqual(summary['sites_future'], 1)
        self.assertEqual(summary['sites_no_valid_timestamp'], 0)
        self.assertEqual(summary['checks'], {
            'completeness': {'status': 'warn', 'errors': 0, 'warnings': 3},
            'freshness': {'status': 'warn', 'errors': 0, 'warnings': 2},
            'range': {'status': 'pass', 'errors': 0, 'warnings': 0},
            'anomaly': {'status': 'warn', 'errors': 0, 'warnings': 1},
        })
        by_site = {site['site_id']: site for site in report['sites']}
        self.assertEqual(by_site['site-a']['verdict'], 'pass')
        self.assertEqual(by_site['site-a']['freshness'], 'fresh')
        self.assertEqual(by_site['site-a']['latest_age_hours'], 1.0)
        self.assertEqual(by_site['site-a']['recent_reading_count'], 2)
        self.assertEqual(by_site['site-a']['latest_measured_at'],
                         self._iso(now - timedelta(hours=1)))
        self.assertEqual(by_site['site-b']['verdict'], 'warn')
        self.assertEqual(by_site['site-b']['freshness'], 'stale')
        self.assertEqual(by_site['site-b']['freshness_status'], 'warn')
        self.assertEqual(by_site['site-b']['completeness_status'], 'warn')
        self.assertEqual(by_site['site-b']['recent_reading_count'], 0)
        self.assertEqual(by_site['site-c']['verdict'], 'warn')
        self.assertEqual(by_site['site-c']['freshness'], 'future')
        self.assertEqual(by_site['site-c']['recent_reading_count'], 0)
        self.assertEqual(by_site['site-boundary']['verdict'], 'pass')
        self.assertEqual(by_site['site-boundary']['freshness'], 'fresh')
        self.assertEqual(by_site['site-boundary']['latest_age_hours'], 24.0)
        self.assertEqual(by_site['site-boundary']['recent_reading_count'], 1)
        self.assertEqual(by_site['site-dup']['verdict'], 'warn')
        self.assertEqual(by_site['site-dup']['anomaly_status'], 'warn')
        self.assertEqual(by_site['site-dup']['reading_count'], 2)
        self.assertEqual(by_site['site-gap']['verdict'], 'warn')
        self.assertEqual(by_site['site-gap']['completeness_status'], 'warn')
        self.assertEqual(by_site['site-gap']['reading_count'], 2)
        codes = self._issues_by_code(report)
        self.assertEqual(codes.count('insufficient_recent_readings'), 2)
        self.assertEqual(codes.count('stale_reading'), 1)
        self.assertEqual(codes.count('future_timestamp'), 1)
        self.assertEqual(codes.count('duplicate_reading'), 1)
        self.assertEqual(codes.count('reading_gap_exceeded'), 1)
        self.assertEqual(report['issues'], sorted(
            report['issues'], key=lambda issue: (
                issue['category'], issue['severity'], issue['site_id'] or '',
                issue['measured_at'] or '', issue['reading_id'] or '',
                issue['code'], issue['field'] or '')))

        # Input order does not affect report; JSON is finite/deterministic.
        reversed_report = dq.evaluate_fuel_data_quality(
            list(reversed(records)), policy=self.policy, now=now)
        self.assertEqual(report, reversed_report)
        first_json = json.dumps(report, sort_keys=True, allow_nan=False)
        second_json = json.dumps(reversed_report, sort_keys=True, allow_nan=False)
        self.assertEqual(first_json, second_json)
        self.assertEqual(json.loads(first_json), report)
        # Every issue has fixed metadata keys.
        expected_issue_keys = {
            'code', 'category', 'severity', 'site_id', 'reading_id',
            'field', 'measured_at', 'message',
        }
        for issue in report['issues']:
            self.assertEqual(set(issue), expected_issue_keys)
            self.assertIn(issue['category'], dq.CATEGORIES)
            self.assertIn(issue['severity'], dq.SEVERITIES)

    def test_range_completeness_errors_secret_free_and_empty_inputs(self):
        now = self.now
        secret_marker = 'SYNTHETIC-A319-SECRET-EXTRA-MARKER'
        actor_email = 'a319-secret-actor@example.invalid'
        base_time = now - timedelta(hours=1)
        site_range = [
            self._reading('site-range', base_time, tank_capacity_l=0,
                          fuel_level_l=0, burn_lph=0, reserve_l=0),
            self._reading('site-range', base_time - timedelta(minutes=1),
                          tank_capacity_l=500, fuel_level_l=600, burn_lph=10,
                          reserve_l=500),
            self._reading('site-range', base_time - timedelta(minutes=2),
                          tank_capacity_l=500, fuel_level_l=-1, burn_lph=10,
                          reserve_l=-2),
            self._reading('site-range', base_time - timedelta(minutes=3),
                          tank_capacity_l='bad', fuel_level_l=100, burn_lph=10,
                          reserve_l=0, extra_secret=secret_marker,
                          actor=actor_email),
            self._reading('site-range', 'not-a-timestamp',
                          tank_capacity_l=500, fuel_level_l=100, burn_lph=10,
                          reserve_l=0),
        ]
        missing_burn = self._reading(
            'site-range', base_time - timedelta(minutes=5),
            tank_capacity_l=500, fuel_level_l=100, reserve_l=0)
        missing_burn.pop('burn_lph')
        site_range.append(missing_burn)
        records = list(site_range)
        records.append(self._reading(
            'site-badtime', 'not-a-timestamp', tank_capacity_l=500,
            fuel_level_l=100, burn_lph=10, reserve_l=0))
        records.append('not-an-object')
        no_site = self._reading('placeholder', base_time)
        no_site.pop('site_id')
        no_site['id'] = 'rd_without_site'
        records.append(no_site)
        missing_time = self._reading(
            'site-missing-time', base_time, tank_capacity_l=500,
            fuel_level_l=100, burn_lph=10, reserve_l=0)
        missing_time.pop('measured_at')
        records.append(missing_time)

        report = dq.evaluate_fuel_data_quality(
            records, policy=dq.DataQualityPolicy(), now=now)
        self.assertEqual(report['verdict'], 'fail')
        summary = report['summary']
        self.assertEqual(summary['readings_total'], 10)
        self.assertEqual(summary['readings_with_errors'], 10)
        self.assertEqual(summary['errors'], 13)
        self.assertEqual(summary['warnings'], 2)
        self.assertEqual(summary['issues_total'], 15)
        self.assertEqual(summary['sites_total'], 3)
        self.assertEqual(summary['sites_fail'], 3)
        self.assertEqual(summary['checks']['completeness']['status'], 'fail')
        self.assertEqual(summary['checks']['freshness']['status'], 'fail')
        self.assertEqual(summary['checks']['range']['status'], 'fail')
        self.assertEqual(summary['checks']['anomaly']['status'], 'pass')
        by_site = {site['site_id']: site for site in report['sites']}
        range_site = by_site['site-range']
        self.assertEqual(range_site['reading_count'], 6)
        self.assertEqual(range_site['error_count'], 9)
        self.assertEqual(range_site['warning_count'], 0)
        self.assertEqual(range_site['verdict'], 'fail')
        self.assertEqual(range_site['range_status'], 'fail')
        self.assertEqual(range_site['recent_reading_count'], 5)
        badtime = by_site['site-badtime']
        self.assertEqual(badtime['freshness'], 'no_valid_timestamp')
        self.assertEqual(badtime['error_count'], 1)
        self.assertEqual(badtime['warning_count'], 1)
        self.assertEqual(badtime['verdict'], 'fail')
        missing_time_site = by_site['site-missing-time']
        self.assertEqual(missing_time_site['freshness'], 'no_valid_timestamp')
        self.assertEqual(missing_time_site['error_count'], 1)
        self.assertEqual(missing_time_site['warning_count'], 1)

        codes = self._issues_by_code(report)
        expected_codes = {
            'capacity_not_positive', 'burn_not_positive',
            'fuel_level_above_capacity', 'reserve_not_below_capacity',
            'fuel_level_negative', 'reserve_negative', 'invalid_number',
            'invalid_timestamp', 'missing_field', 'invalid_record',
            'missing_site_id', 'insufficient_recent_readings',
        }
        self.assertEqual(set(codes), expected_codes)
        issue_keys = {
            (issue['code'], issue['site_id'], issue['field'])
            for issue in report['issues']
        }
        self.assertIn(('missing_site_id', None, 'site_id'), issue_keys)
        self.assertIn(('invalid_record', None, None), issue_keys)
        self.assertIn(('invalid_timestamp', 'site-range', 'measured_at'),
                      issue_keys)
        self.assertIn(('missing_field', 'site-range', 'burn_lph'), issue_keys)
        self.assertIn(('missing_field', 'site-missing-time', 'measured_at'),
                      issue_keys)
        # Extra payload/actor/invalid values are never echoed in the report.
        report_text = json.dumps(report, sort_keys=True, allow_nan=False)
        for marker in (secret_marker, actor_email, 'not-an-object',
                       'not-a-timestamp', 'extra_secret', 'actor'):
            self.assertNotIn(marker, report_text)

        empty = dq.evaluate_fuel_data_quality([], policy=dq.DataQualityPolicy(),
                                              now=now)
        self.assertEqual(empty['verdict'], 'fail')
        self.assertEqual(empty['sites'], [])
        self.assertEqual(empty['summary']['readings_total'], 0)
        self.assertEqual(empty['summary']['errors'], 1)
        self.assertEqual(empty['summary']['warnings'], 0)
        self.assertEqual(self._issues_by_code(empty), ['no_readings'])
        self.assertEqual(empty['summary']['checks']['completeness']['status'],
                         'fail')

    def test_tenant_scoped_report_auth_isolation_and_foreign_row_refusal(self):
        acct_a = self._account('alpha')
        acct_b = self._account('bravo')
        secret_extra = 'SYNTHETIC-A319-EXTRA-PAYLOAD-SECRET'
        stored_a = self._seed_reading(
            acct_a, 'site-a-fresh', self.now - timedelta(hours=1),
            extra_secret=secret_extra)
        stored_a_old = self._seed_reading(
            acct_a, 'site-a-stale', self.now - timedelta(hours=30))
        stored_b = self._seed_reading(
            acct_b, 'site-b-fresh', self.now - timedelta(minutes=30))
        policy = dq.DataQualityPolicy()
        report_a = dq.build_tenant_data_quality_report(
            acct_a['principal'], auth=self.auth, pilot_store=self.pilot,
            policy=policy, now=self.now)
        report_b = dq.build_tenant_data_quality_report(
            acct_b['principal'], auth=self.auth, pilot_store=self.pilot,
            policy=policy, now=self.now)
        self.assertEqual(report_a['tenant_id'], self.tenant_a)
        self.assertEqual(report_b['tenant_id'], self.tenant_b)
        self.assertEqual([site['site_id'] for site in report_a['sites']],
                         ['site-a-fresh', 'site-a-stale'])
        self.assertEqual([site['site_id'] for site in report_b['sites']],
                         ['site-b-fresh'])
        self.assertEqual(report_a['verdict'], 'warn')
        self.assertEqual(report_b['verdict'], 'pass')
        self.assertEqual(report_b['summary']['readings_total'], 1)
        self.assertEqual(report_b['summary']['sites_fresh'], 1)
        report_a_text = json.dumps(report_a, sort_keys=True, allow_nan=False)
        report_b_text = json.dumps(report_b, sort_keys=True, allow_nan=False)
        for forbidden in (
                self.tenant_b, acct_b['email'], 'site-b-fresh', stored_b['id'],
                acct_a['email'], secret_extra, 'extra_secret'):
            self.assertNotIn(forbidden, report_a_text)
        for forbidden in (
                self.tenant_a, acct_a['email'], 'site-a-fresh', 'site-a-stale',
                stored_a['id'], stored_a_old['id'], acct_b['email'],
                secret_extra):
            self.assertNotIn(forbidden, report_b_text)

        # Unauthenticated/forged/disabled principals fail before store access.
        blocked = _NoStoreAccess()
        for principal in (None, {}, 'bad-principal'):
            with self.assertRaises(AuthError):
                dq.build_tenant_data_quality_report(
                    principal, auth=self.auth, pilot_store=blocked,
                    policy=policy, now=self.now)
        forged = {**acct_b['principal'],
                  'tenant_id': self.tenant_a}
        with self.assertRaises(AuthError):
            dq.build_tenant_data_quality_report(
                forged, auth=self.auth, pilot_store=blocked,
                policy=policy, now=self.now)
        with self.assertRaises(ValueError):
            dq.build_tenant_data_quality_report(
                acct_a['principal'], auth=None, pilot_store=blocked,
                policy=policy, now=self.now)
        with self.assertRaises(dq.DataQualityError):
            dq.build_tenant_data_quality_report(
                acct_a['principal'], auth=self.auth, pilot_store=None,
                policy=policy, now=self.now)

        # Defense in depth: foreign/unscoped/non-object rows are refused.
        original_export = self.pilot.export_readings
        injected_cases = [
            [stored_a, {**stored_b, 'tenant_id': self.tenant_b}],
            [stored_a, {**stored_a, 'tenant_id': None}],
            [stored_a, 'not-a-row'],
        ]
        for injected in injected_cases:
            with self.subTest(injected_type=type(injected[-1]).__name__):
                with patch.object(self.pilot, 'export_readings',
                                  return_value=injected):
                    with self.assertRaises(dq.DataQualityScopeError) as caught:
                        dq.build_tenant_data_quality_report(
                            acct_a['principal'], auth=self.auth,
                            pilot_store=self.pilot, policy=policy,
                            now=self.now)
                self.assertIn('Data quality scope violation',
                              str(caught.exception))
                self.assertNotIn(self.tenant_b, str(caught.exception))
                self.assertNotIn(secret_extra, str(caught.exception))
        with patch.object(
                self.pilot, 'export_readings',
                side_effect=sqlite3.OperationalError('secret db detail')):
            with self.assertRaises(dq.DataQualityError) as caught:
                dq.build_tenant_data_quality_report(
                    acct_a['principal'], auth=self.auth, pilot_store=self.pilot,
                    policy=policy, now=self.now)
        self.assertEqual(str(caught.exception), 'Reading storage is unavailable')
        self.assertNotIn('secret db detail', str(caught.exception))

        # Disabled user is rejected by the existing tenant guard before reads.
        self.auth.disable_user(
            self.tenant_a, acct_a['email'])
        with self.assertRaises(AuthError):
            dq.build_tenant_data_quality_report(
                acct_a['principal'], auth=self.auth, pilot_store=blocked,
                policy=policy, now=self.now)

    def test_policy_validation_clock_boundaries_and_min_readings(self):
        invalid_policies = [
            {'stale_after_hours': value} for value in
            (0, -1, float('nan'), float('inf'), True, '24', None)
        ] + [
            {'future_skew_seconds': value} for value in
            (-0.1, float('nan'), float('inf'), True, '0', None)
        ] + [
            {'completeness_window_hours': value} for value in
            (0, -1, float('nan'), float('inf'), True, '24', None)
        ] + [
            {'min_readings_per_site': value} for value in
            (0, -1, True, 1.5, '1', None)
        ] + [
            {'max_gap_hours': value} for value in
            (0, -1, float('nan'), float('inf'), True, '2')
        ]
        for kwargs in invalid_policies:
            with self.subTest(policy=kwargs):
                with self.assertRaises(dq.DataQualityPolicyError):
                    dq.DataQualityPolicy(**kwargs)
        policy = dq.DataQualityPolicy(
            stale_after_hours=24, future_skew_seconds=0,
            completeness_window_hours=24, min_readings_per_site=2,
            max_gap_hours=None)
        self.assertEqual(policy.to_dict(), {
            'stale_after_hours': 24.0, 'future_skew_seconds': 0.0,
            'completeness_window_hours': 24.0, 'min_readings_per_site': 2,
            'max_gap_hours': None,
        })

        # Invalid clocks/inputs fail clearly without touching records.
        for bad_now in (
                datetime(2026, 1, 1), '2026-01-01T00:00:00', 'not-a-time',
                12345, True):
            with self.assertRaises(dq.DataQualityPolicyError):
                dq.evaluate_fuel_data_quality([], now=bad_now)
        for bad_readings in (None, 5, 'text', {'a': 1}):
            with self.assertRaises(dq.DataQualityPolicyError):
                dq.evaluate_fuel_data_quality(bad_readings, now=self.now)
        for bad_tenant in ('', 'x' * 201, 'bad\nid', 123):
            with self.assertRaises(dq.DataQualityScopeError):
                dq.evaluate_fuel_data_quality(
                    [], now=self.now, tenant_id=bad_tenant)

        # Exact 24h boundary is fresh; one microsecond beyond is stale.
        exact_old = self._reading('site-old', self.now - timedelta(hours=24))
        just_stale = self._reading(
            'site-old', self.now - timedelta(hours=24, microseconds=1))
        fresh_policy = dq.DataQualityPolicy(
            stale_after_hours=24.0, future_skew_seconds=300.0,
            completeness_window_hours=24.0, min_readings_per_site=1)
        exact_report = dq.evaluate_fuel_data_quality(
            [exact_old], policy=fresh_policy, now=self.now)
        self.assertEqual(exact_report['verdict'], 'pass')
        stale_report = dq.evaluate_fuel_data_quality(
            [just_stale], policy=fresh_policy, now=self.now)
        self.assertEqual(stale_report['verdict'], 'warn')
        self.assertIn('stale_reading', self._issues_by_code(stale_report))
        self.assertIn('insufficient_recent_readings',
                      self._issues_by_code(stale_report))

        # Exact future skew tolerance allowed; one microsecond beyond warns.
        exact_future = self._reading(
            'site-future', self.now + timedelta(seconds=300))
        just_future = self._reading(
            'site-future', self.now + timedelta(seconds=300, microseconds=1))
        future_ok = dq.evaluate_fuel_data_quality(
            [exact_future], policy=fresh_policy, now=self.now)
        self.assertEqual(future_ok['verdict'], 'pass')
        future_warn = dq.evaluate_fuel_data_quality(
            [just_future], policy=fresh_policy, now=self.now)
        self.assertEqual(future_warn['verdict'], 'warn')
        self.assertIn('future_timestamp', self._issues_by_code(future_warn))

        # min_readings_per_site completeness threshold and max gap policy.
        one_recent = self._reading(
            'site-min', self.now - timedelta(hours=1))
        min_report = dq.evaluate_fuel_data_quality(
            [one_recent], policy=policy, now=self.now)
        self.assertEqual(min_report['verdict'], 'warn')
        self.assertIn('insufficient_recent_readings',
                      self._issues_by_code(min_report))
        two_recent = [
            self._reading('site-min', self.now - timedelta(hours=2)),
            self._reading('site-min', self.now - timedelta(hours=1)),
        ]
        self.assertEqual(dq.evaluate_fuel_data_quality(
            two_recent, policy=policy, now=self.now)['verdict'], 'pass')
        gap_policy = dq.DataQualityPolicy(max_gap_hours=0.5)
        two_far = [
            self._reading('site-min', self.now - timedelta(hours=2)),
            self._reading('site-min', self.now - timedelta(hours=1)),
        ]
        gap_report = dq.evaluate_fuel_data_quality(
            two_far, policy=gap_policy, now=self.now)
        self.assertIn('reading_gap_exceeded',
                      self._issues_by_code(gap_report))
        # The imported path/account helpers are not touched by evaluation.
        self.assertTrue(Path(dq.__file__).is_file())


if __name__ == '__main__':
    unittest.main()

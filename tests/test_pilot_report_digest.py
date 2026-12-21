"""Synthetic tests for tenant-scoped scheduled report digest planning (A322).

Temp SQLite auth fixtures and deterministic injected clocks only; no real
customer data, network, provider, email or other sending of any kind. Proves:
- deterministic report digest plans with canonical section selection from
  runway/alerts/incidents/usage inputs, normalized/sorted allow-listed summaries,
  skipped requested sections, stable plan_sha256 and no raw extra/secret echo;
- daily/weekly cadence and timezone-aware next-run calculation (UTC, Perth,
  DST-observing zone), exact schedule-boundary strictly-next behavior, injected
  clock values/callables and schedule validation;
- strict tenant isolation via TenantAuthStore.require_tenant, foreign tenant_id
  refusal anywhere in inputs without leaking the foreign id/value,
  unauthenticated/forged/disabled principal rejection and no sending/network
  imports or delivery flags;
- clear validation errors for section/input shapes, unknown fields, limits,
  duplicate ids, invalid tokens/numbers/clocks and plan hash integrity.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import pilot_report_digest as digest
from corridor_lifeline.pilot_report_digest import (
    DigestSchedule,
    DigestScopeError,
    DigestValidationError,
    build_report_digest_plan,
    next_run_for_schedule,
)
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore


class PilotReportDigestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = TenantAuthStore(self.root / 'auth.sqlite3', iterations=1000)
        self.addCleanup(self.auth.close)
        self.tenant_a = self.auth.create_tenant('A322 Synthetic Alpha')
        self.tenant_b = self.auth.create_tenant('A322 Synthetic Bravo')
        self.acct_a = self._account('alpha', self.tenant_a)
        self.acct_b = self._account('bravo', self.tenant_b)
        self.now = datetime(2026, 12, 21, 1, 30, 0, tzinfo=timezone.utc)

    def _account(self, label, tenant_id):
        email = f'a322-{label}@example.invalid'
        password = f'Synthetic-A322-Password-{label}-7c2d'
        user_id = self.auth.create_user(tenant_id, email, password, 'member')
        _token, principal = self.auth.authenticate(email, password)
        self.assertEqual(principal['user_id'], user_id)
        return {'email': email, 'password': password, 'principal': principal}

    def _inputs(self, tenant_id, prefix='a'):
        return {
            'runway': {
                'tenant_id': tenant_id,
                'sites': [
                    {
                        'tenant_id': tenant_id,
                        'site_id': f'{prefix}-site-b',
                        'status': 'ok', 'hours_to_reserve': 12.5,
                        'stale': True,
                    },
                    {
                        'tenant_id': tenant_id,
                        'site_id': f'{prefix}-site-a',
                    },
                ],
            },
            'alerts': {
                'tenant_id': tenant_id,
                'items': [
                    {
                        'tenant_id': tenant_id,
                        'id': f'{prefix}-alert-2',
                        'severity': 'critical', 'status': 'open',
                        'code': 'low_fuel',
                    },
                    {
                        'tenant_id': tenant_id,
                        'id': f'{prefix}-alert-1',
                    },
                ],
            },
            'incidents': {
                'tenant_id': tenant_id,
                'items': [
                    {
                        'tenant_id': tenant_id,
                        'id': f'{prefix}-incident-1',
                        'severity': 'warning', 'status': 'investigating',
                        'code': 'inc_1',
                    },
                ],
            },
            'usage': {
                'tenant_id': tenant_id,
                'metrics': {
                    'requests': 12, 'errors': 0, 'period_hours': 24.0,
                },
            },
        }

    def _build(self, acct=None, **overrides):
        acct = acct or self.acct_a
        kwargs = {
            'auth': self.auth,
            'schedule': overrides.pop(
                'schedule', DigestSchedule('daily', 'UTC', '09:00')),
            'sections': overrides.pop('sections', None),
            'inputs': overrides.pop('inputs', self._inputs(acct['principal'][
                'tenant_id'])),
            'now': overrides.pop('now', self.now),
        }
        kwargs.update(overrides)
        return build_report_digest_plan(acct['principal'], **kwargs)

    def _recompute_plan_hash(self, plan):
        body = {key: value for key, value in plan.items()
                if key != 'plan_sha256'}
        raw = json.dumps(
            body, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
            allow_nan=False).encode('utf-8')
        return hashlib.sha256(raw).hexdigest()

    def test_plan_normalizes_inputs_selects_sections_and_is_deterministic(self):
        inputs = self._inputs(self.tenant_a, prefix='a')
        original_inputs = json.loads(json.dumps(inputs))
        plan = self._build()
        self.assertEqual(plan['format'], digest.PLAN_FORMAT)
        self.assertEqual(plan['version'], digest.PLAN_VERSION)
        self.assertEqual(plan['tenant_id'], self.tenant_a)
        self.assertEqual(plan['generated_at'], '2026-12-21T01:30:00.000000+00:00')
        self.assertEqual(plan['schedule'], {
            'cadence': 'daily', 'timezone': 'UTC', 'local_time': '09:00',
            'weekday': None,
        })
        self.assertEqual(plan['next_run'], {
            'cadence': 'daily', 'timezone': 'UTC', 'local_time': '09:00',
            'weekday': None,
            'next_run_utc': '2026-12-21T09:00:00.000000+00:00',
            'next_run_local': '2026-12-21T09:00:00.000000+00:00',
        })
        self.assertEqual(plan['requested_sections'], list(digest.SECTION_ORDER))
        self.assertEqual(plan['selected_sections'], list(digest.SECTION_ORDER))
        self.assertEqual(plan['skipped_sections'], [])
        self.assertEqual(plan['delivery']['send'], False)
        self.assertEqual(plan['delivery']['external_calls'], False)
        self.assertEqual(plan['delivery']['channel'], 'none')
        self.assertIn('no report was sent', plan['delivery']['notice'])
        self.assertRegex(plan['plan_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(plan['plan_sha256'], self._recompute_plan_hash(plan))
        self.assertEqual(inputs, original_inputs)

        sections = {entry['section']: entry for entry in plan['sections']}
        self.assertEqual([entry['section'] for entry in plan['sections']],
                         list(digest.SECTION_ORDER))
        self.assertEqual(sections['runway']['summary'], {
            'sites': [
                {'site_id': 'a-site-a', 'status': 'unknown',
                 'hours_to_reserve': None, 'stale': False},
                {'site_id': 'a-site-b', 'status': 'ok',
                 'hours_to_reserve': 12.5, 'stale': True},
            ],
            'counts': {
                'total': 2, 'stale': 1,
                'by_status': {'ok': 1, 'unknown': 1},
            },
        })
        self.assertEqual(sections['alerts']['summary'], {
            'items': [
                {'id': 'a-alert-1', 'severity': 'unknown',
                 'status': 'unknown', 'code': ''},
                {'id': 'a-alert-2', 'severity': 'critical',
                 'status': 'open', 'code': 'low_fuel'},
            ],
            'counts': {
                'total': 2,
                'by_severity': {'critical': 1, 'unknown': 1},
                'by_status': {'open': 1, 'unknown': 1},
            },
        })
        self.assertEqual(sections['incidents']['summary'], {
            'items': [
                {'id': 'a-incident-1', 'severity': 'warning',
                 'status': 'investigating', 'code': 'inc_1'},
            ],
            'counts': {
                'total': 1,
                'by_severity': {'warning': 1},
                'by_status': {'investigating': 1},
            },
        })
        self.assertEqual(sections['usage']['summary'], {
            'metrics': {'errors': 0, 'period_hours': 24.0, 'requests': 12},
            'counts': {'metric_count': 3},
        })
        for entry in plan['sections']:
            self.assertEqual(set(entry), {'section', 'input_provided', 'summary'})
            self.assertNotIn(self.tenant_a, json.dumps(entry, sort_keys=True))

        # Reversed lists/section order and separately built inputs are identical.
        reordered_inputs = self._inputs(self.tenant_a, prefix='a')
        reordered_inputs['runway']['sites'] = list(reversed(
            reordered_inputs['runway']['sites']))
        reordered_inputs['alerts']['items'] = list(reversed(
            reordered_inputs['alerts']['items']))
        reordered = self._build(
            inputs=reordered_inputs,
            sections=['usage', 'incidents', 'alerts', 'runway'])
        self.assertEqual(plan, reordered)
        self.assertEqual(
            json.dumps(plan, sort_keys=True, allow_nan=False),
            json.dumps(reordered, sort_keys=True, allow_nan=False))

        # Subset selection includes only requested inputs and skips absent ones.
        runway_only = self._build(inputs={'runway': inputs['runway']})
        self.assertEqual(runway_only['selected_sections'], ['runway'])
        self.assertEqual(runway_only['skipped_sections'], [
            {'section': 'alerts', 'reason': 'input_not_provided'},
            {'section': 'incidents', 'reason': 'input_not_provided'},
            {'section': 'usage', 'reason': 'input_not_provided'},
        ])
        self.assertEqual([entry['section'] for entry in runway_only['sections']],
                         ['runway'])
        subset = self._build(
            sections=['usage', 'runway'], inputs={
                'runway': inputs['runway'], 'usage': inputs['usage']})
        self.assertEqual(subset['requested_sections'], ['runway', 'usage'])
        self.assertEqual(subset['selected_sections'], ['runway', 'usage'])
        self.assertEqual(subset['skipped_sections'], [])
        skipped_subset = self._build(
            sections=['usage', 'runway'], inputs={'runway': inputs['runway']})
        self.assertEqual(skipped_subset['requested_sections'], ['runway', 'usage'])
        self.assertEqual(skipped_subset['selected_sections'], ['runway'])
        self.assertEqual(skipped_subset['skipped_sections'], [
            {'section': 'usage', 'reason': 'input_not_provided'},
        ])
        empty_inputs = self._build(inputs={})
        self.assertEqual(empty_inputs['selected_sections'], [])
        self.assertEqual(empty_inputs['sections'], [])
        self.assertEqual(len(empty_inputs['skipped_sections']), 4)
        self.assertEqual(empty_inputs['delivery']['send'], False)

        # Different inputs/now change plan content and plan hash.
        other = self._build(inputs=self._inputs(self.tenant_a, prefix='z'))
        self.assertNotEqual(other['plan_sha256'], plan['plan_sha256'])
        later = self._build(now=self.now + timedelta(minutes=1))
        self.assertNotEqual(later['generated_at'], plan['generated_at'])
        self.assertNotEqual(later['plan_sha256'], plan['plan_sha256'])
        self.assertEqual(later['plan_sha256'], self._recompute_plan_hash(later))

    def test_cadence_timezone_next_run_boundaries_and_clock_injection(self):
        perth = DigestSchedule('daily', 'Australia/Perth', '9:05')
        self.assertEqual(perth.local_time, '09:05')
        self.assertEqual(perth.to_dict(), {
            'cadence': 'daily', 'timezone': 'Australia/Perth',
            'local_time': '09:05', 'weekday': None,
        })
        before_local = datetime(2026, 12, 21, 0, 30, 0, tzinfo=timezone.utc)
        run = next_run_for_schedule(perth, before_local)
        self.assertEqual(run['next_run_utc'],
                         '2026-12-21T01:05:00.000000+00:00')
        self.assertEqual(run['next_run_local'],
                         '2026-12-21T09:05:00.000000+08:00')
        exact = datetime(2026, 12, 21, 1, 5, 0, tzinfo=timezone.utc)
        next_day = next_run_for_schedule(perth, exact)
        self.assertEqual(next_day['next_run_utc'],
                         '2026-12-22T01:05:00.000000+00:00')
        self.assertEqual(next_day['next_run_local'],
                         '2026-12-22T09:05:00.000000+08:00')
        just_before = datetime(2026, 12, 21, 1, 4, 59, 999999,
                               tzinfo=timezone.utc)
        self.assertEqual(next_run_for_schedule(perth, just_before)['next_run_utc'],
                         '2026-12-21T01:05:00.000000+00:00')

        weekly = DigestSchedule('weekly', 'Australia/Perth', '18:30',
                                weekday=2)
        # Monday 2026-12-21 09:30 local -> Wednesday 2026-12-23 18:30 local.
        self.assertEqual(weekly.to_dict(), {
            'cadence': 'weekly', 'timezone': 'Australia/Perth',
            'local_time': '18:30', 'weekday': 2,
        })
        weekly_run = next_run_for_schedule(weekly, self.now)
        self.assertEqual(weekly_run['next_run_utc'],
                         '2026-12-23T10:30:00.000000+00:00')
        self.assertEqual(weekly_run['next_run_local'],
                         '2026-12-23T18:30:00.000000+08:00')
        weekly_exact = datetime(2026, 12, 23, 10, 30, 0,
                                tzinfo=timezone.utc)
        self.assertEqual(
            next_run_for_schedule(weekly, weekly_exact)['next_run_utc'],
            '2026-12-30T10:30:00.000000+00:00')
        weekly_just_before = datetime(2026, 12, 23, 10, 29, 59, 999999,
                                      tzinfo=timezone.utc)
        self.assertEqual(
            next_run_for_schedule(weekly, weekly_just_before)['next_run_utc'],
            '2026-12-23T10:30:00.000000+00:00')

        # Timezone-aware DST transition (US spring forward on 2026-03-08).
        ny = DigestSchedule('daily', 'America/New_York', '09:00')
        dst_now = datetime(2026, 3, 7, 15, 0, 0, tzinfo=timezone.utc)
        dst_run = next_run_for_schedule(ny, dst_now)
        self.assertEqual(dst_run['next_run_utc'],
                         '2026-03-08T13:00:00.000000+00:00')
        self.assertEqual(dst_run['next_run_local'],
                         '2026-03-08T09:00:00.000000-04:00')

        # Injected clock callable and aware ISO string are accepted in plans.
        clock_calls = []
        def clock():
            clock_calls.append(1)
            return self.now
        plan_clock = self._build(now=clock)
        self.assertEqual(clock_calls, [1])
        self.assertEqual(plan_clock['generated_at'],
                         '2026-12-21T01:30:00.000000+00:00')
        self.assertEqual(plan_clock['next_run']['next_run_utc'],
                         '2026-12-21T09:00:00.000000+00:00')
        plan_iso = self._build(now='2026-12-21T01:30:00Z')
        self.assertEqual(plan_clock, plan_iso)
        self.assertEqual(
            next_run_for_schedule(perth, lambda: before_local)['next_run_utc'],
            '2026-12-21T01:05:00.000000+00:00')

        # Schedule validation clear errors.
        for kwargs in (
                {'cadence': 'monthly'}, {'cadence': None}, {'cadence': 3},
                {'timezone': ''}, {'timezone': 'Not/AZone'},
                {'timezone': None}, {'local_time': '24:00'},
                {'local_time': '09:60'}, {'local_time': '09:00:00'},
                {'local_time': None}, {'weekday': 0},
                {'cadence': 'weekly', 'weekday': None},
                {'cadence': 'weekly', 'weekday': -1},
                {'cadence': 'weekly', 'weekday': 7},
                {'cadence': 'weekly', 'weekday': True},
                {'cadence': 'weekly', 'weekday': '1'}):
            with self.subTest(schedule=kwargs):
                with self.assertRaises(DigestValidationError):
                    DigestSchedule(**kwargs)
        self.assertEqual(DigestSchedule('DAILY').cadence, 'daily')
        with self.assertRaises(DigestValidationError):
            next_run_for_schedule({'cadence': 'daily'}, self.now)
        for bad_now in (
                datetime(2026, 1, 1), '2026-01-01T00:00:00', 'bad-time',
                123, lambda: datetime(2026, 1, 1),
                lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))):
            with self.assertRaises(DigestValidationError):
                next_run_for_schedule(DigestSchedule(), bad_now)

    def test_tenant_isolation_auth_foreign_inputs_and_no_sending(self):
        plan_a = self._build(self.acct_a, inputs=self._inputs(
            self.tenant_a, prefix='a'))
        plan_b = self._build(self.acct_b, inputs=self._inputs(
            self.tenant_b, prefix='b'))
        self.assertEqual(plan_a['tenant_id'], self.tenant_a)
        self.assertEqual(plan_b['tenant_id'], self.tenant_b)
        text_a = json.dumps(plan_a, sort_keys=True, allow_nan=False)
        text_b = json.dumps(plan_b, sort_keys=True, allow_nan=False)
        for marker in (self.tenant_b, 'b-site-b', 'b-alert-2',
                       'b-incident-1'):
            self.assertNotIn(marker, text_a)
        for marker in (self.tenant_a, 'a-site-b', 'a-alert-2',
                       'a-incident-1'):
            self.assertNotIn(marker, text_b)

        # Inputs without tenant_id fields are accepted for the authenticated tenant.
        untagged = {
            'runway': {'sites': [{'site_id': 'untagged-site'}]},
            'usage': {'metrics': {'requests': 1}},
        }
        untagged_plan = self._build(inputs=untagged)
        self.assertEqual(untagged_plan['tenant_id'], self.tenant_a)
        self.assertEqual(untagged_plan['selected_sections'],
                         ['runway', 'usage'])

        # Foreign tenant_id anywhere in any provided input is refused without leak.
        foreign_cases = []
        case = self._inputs(self.tenant_a, prefix='a')
        case['runway']['tenant_id'] = self.tenant_b
        foreign_cases.append(('top_runway', case))
        case = self._inputs(self.tenant_a, prefix='a')
        case['runway']['sites'][0]['tenant_id'] = self.tenant_b
        foreign_cases.append(('site_item', case))
        case = self._inputs(self.tenant_a, prefix='a')
        case['alerts']['items'][0]['tenant_id'] = self.tenant_b
        foreign_cases.append(('alert_item', case))
        case = self._inputs(self.tenant_a, prefix='a')
        case['incidents']['items'][0]['tenant_id'] = self.tenant_b
        foreign_cases.append(('incident_item', case))
        case = self._inputs(self.tenant_a, prefix='a')
        case['usage']['tenant_id'] = self.tenant_b
        foreign_cases.append(('top_usage', case))
        for label, foreign_inputs in foreign_cases:
            with self.subTest(case=label):
                with self.assertRaises(DigestScopeError) as caught:
                    self._build(inputs=foreign_inputs)
                self.assertNotIn(self.tenant_b, str(caught.exception))
                self.assertEqual(
                    str(caught.exception),
                    'Digest inputs are not scoped to the authenticated tenant')
        # Unselected provided input is still tenant-validated.
        foreign_unselected = self._inputs(self.tenant_a, prefix='a')
        foreign_unselected['usage']['tenant_id'] = self.tenant_b
        with self.assertRaises(DigestScopeError):
            self._build(sections=['runway'], inputs=foreign_unselected)

        # Auth wrapper rejects missing/malformed/forged/disabled principals.
        for principal in (None, {}, 'bad-principal'):
            with self.assertRaises(AuthError):
                build_report_digest_plan(
                    principal, auth=self.auth, schedule=DigestSchedule(),
                    inputs={}, now=self.now)
        forged = {**self.acct_b['principal'], 'tenant_id': self.tenant_a}
        with self.assertRaises(AuthError):
            build_report_digest_plan(
                forged, auth=self.auth, schedule=DigestSchedule(),
                inputs={}, now=self.now)
        with self.assertRaises(ValueError):
            build_report_digest_plan(
                self.acct_a['principal'], auth=None, schedule=DigestSchedule(),
                inputs={}, now=self.now)
        self.auth.disable_user(self.tenant_a, self.acct_a['email'])
        with self.assertRaises(AuthError):
            build_report_digest_plan(
                self.acct_a['principal'], auth=self.auth,
                schedule=DigestSchedule(), inputs={}, now=self.now)

        # Module imports no network/sending/email/process libraries and has no
        # sender function; every plan explicitly records no sending/calls.
        source = Path(digest.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertTrue(imported.issubset({
            '__future__', 'dataclasses', 'datetime', 'hashlib', 'json', 'math',
            're', 'zoneinfo',
        }), imported)
        for forbidden in ('send', 'deliver', 'smtp', 'webhook', 'request',
                          'notify'):
            self.assertFalse(hasattr(digest, forbidden))
        self.assertIs(plan_a['delivery']['send'], False)
        self.assertIs(plan_a['delivery']['external_calls'], False)
        for key in ('recipient', 'recipients', 'email', 'to', 'cc', 'bcc',
                    'from'):
            self.assertNotIn(key, plan_a)
            self.assertNotIn(key, plan_a['delivery'])

    def test_validation_limits_unknown_fields_and_clear_errors(self):
        base = self._inputs(self.tenant_a, prefix='a')
        secret_marker = 'SYNTHETIC-A322-SECRET-VALUE-9f3a'

        def bad(mutator, label):
            case = json.loads(json.dumps(base))
            mutator(case)
            with self.subTest(case=label):
                with self.assertRaises((DigestValidationError, DigestScopeError)) as caught:
                    self._build(inputs=case)
                self.assertNotIn(secret_marker, str(caught.exception))
                return str(caught.exception)

        for sections in ('runway', [], ['unknown'], ['runway', 'runway'],
                         [1], 5):
            with self.assertRaises(DigestValidationError):
                self._build(sections=sections)
        for bad_inputs in (['runway'], 'runway', 5):
            with self.assertRaises(DigestValidationError):
                self._build(inputs=bad_inputs)
        with self.assertRaises(DigestValidationError):
            self._build(inputs={'unknown': {}})
        with self.assertRaises(DigestValidationError):
            self._build(inputs={'runway': []}, sections=['runway'])
        self.assertIn('Unknown', bad(
            lambda c: c['runway'].__setitem__('recipient', secret_marker),
            'top unknown'))
        bad(lambda c: c['runway'].pop('sites'), 'runway missing sites')
        bad(lambda c: c['runway'].__setitem__('sites', 'not-a-list'),
            'runway sites type')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'email', secret_marker), 'site unknown field')
        bad(lambda c: c['runway']['sites'][0].__setitem__('site_id', ''),
            'site empty id')
        bad(lambda c: c['runway']['sites'][0].__setitem__('site_id', 'a\nb'),
            'site control id')
        bad(lambda c: c['runway']['sites'][0].__setitem__('site_id', 'x' * 129),
            'site long id')
        bad(lambda c: c['runway']['sites'][1].__setitem__(
            'site_id', c['runway']['sites'][0]['site_id']), 'duplicate site')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'height', secret_marker), 'site unknown field 2')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'status', 'BAD STATUS'), 'site status invalid')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'hours_to_reserve', -1), 'hours negative')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'hours_to_reserve', float('nan')), 'hours nan')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'hours_to_reserve', True), 'hours bool')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'hours_to_reserve', secret_marker), 'hours text')
        bad(lambda c: c['runway']['sites'][0].__setitem__(
            'stale', 'yes'), 'stale non-bool')
        bad(lambda c: c['alerts'].pop('items'), 'alerts missing items')
        bad(lambda c: c['alerts'].__setitem__('items', {}), 'alerts items type')
        bad(lambda c: c['alerts']['items'][0].__setitem__(
            'recipient', secret_marker), 'alert unknown field')
        bad(lambda c: c['alerts']['items'][0].pop('id'), 'alert missing id')
        bad(lambda c: c['alerts']['items'][1].__setitem__(
            'id', c['alerts']['items'][0]['id']), 'duplicate alert id')
        bad(lambda c: c['alerts']['items'][0].__setitem__(
            'severity', 'CRITICAL'), 'alert bad severity')
        bad(lambda c: c['alerts']['items'][0].__setitem__(
            'status', 'has space'), 'alert bad status')
        bad(lambda c: c['alerts']['items'][0].__setitem__(
            'code', 'Bad Code'), 'alert bad code')
        bad(lambda c: c['incidents'].pop('items'), 'incidents missing items')
        bad(lambda c: c['incidents']['items'][0].__setitem__(
            'severity', ''), 'incident empty severity')
        bad(lambda c: c['usage'].pop('metrics'), 'usage missing metrics')
        bad(lambda c: c['usage'].__setitem__('metrics', []),
            'usage metrics type')
        bad(lambda c: c['usage']['metrics'].__setitem__(
            'Bad-Name', 1), 'usage bad metric name')
        bad(lambda c: c['usage']['metrics'].__setitem__(
            'requests', -1), 'usage negative metric')
        bad(lambda c: c['usage']['metrics'].__setitem__(
            'requests', float('inf')), 'usage inf metric')
        bad(lambda c: c['usage']['metrics'].__setitem__(
            'requests', True), 'usage bool metric')
        bad(lambda c: c['usage']['metrics'].__setitem__(
            'requests', secret_marker), 'usage text metric')
        # Unknown nested usage metric name with secret value is rejected safely.
        case = json.loads(json.dumps(base))
        case['usage']['metrics']['EMAIL'] = secret_marker
        with self.assertRaises(DigestValidationError) as caught:
            self._build(inputs=case)
        self.assertNotIn(secret_marker, str(caught.exception))
        # Limits.
        too_many_sites = json.loads(json.dumps(base))
        too_many_sites['runway']['sites'] = [
            {'site_id': f'site-{i}'} for i in range(digest.MAX_SITES + 1)]
        with self.assertRaises(DigestValidationError):
            self._build(inputs=too_many_sites)
        too_many_metrics = json.loads(json.dumps(base))
        too_many_metrics['usage']['metrics'] = {
            f'metric_{i}': i for i in range(digest.MAX_METRICS + 1)}
        with self.assertRaises(DigestValidationError):
            self._build(inputs=too_many_metrics)
        with self.assertRaises(DigestValidationError):
            self._build(schedule={'cadence': 'daily'})
        # Scope/validation errors do not echo foreign identifiers.
        with self.assertRaises(DigestScopeError) as caught:
            build_report_digest_plan(
                self.acct_b['principal'], auth=self.auth,
                schedule=DigestSchedule(),
                inputs={'runway': {'sites': [
                    {'site_id': 'site-x', 'tenant_id': self.tenant_a}]}},
                now=self.now)
        self.assertNotIn(self.tenant_a, str(caught.exception))
        # B principal + B-tagged input is fine.
        plan_b = build_report_digest_plan(
            self.acct_b['principal'], auth=self.auth,
            schedule=DigestSchedule(),
            inputs={'runway': {'sites': [
                {'site_id': 'site-b-ok', 'tenant_id': self.tenant_b}]}},
            now=self.now)
        self.assertEqual(plan_b['tenant_id'], self.tenant_b)
        self.assertEqual(plan_b['selected_sections'], ['runway'])


if __name__ == '__main__':
    unittest.main()

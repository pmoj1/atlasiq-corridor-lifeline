"""A349 deterministic synthetic tests for tenant SLA policy backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, network, provider, deployment, signing, email or external calls. Proves
caller-supplied availability/response-band policy validation, composition with
A325 availability/error-budget maths and A328 sample error-budget reports,
incident response-time band breaches (equality within band), injected clock
determinism, strict tenant isolation, audit-ready immutable history, bounds,
private persistence and static secret-free validation errors.
"""
import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_availability
from corridor_lifeline import pilot_error_budget
from corridor_lifeline import pilot_sla_policy as sla

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_synthetic_alpha_a349'
TENANT_B = 'ten_synthetic_beta_a349'
SECRET_MARKER = 'SYNTHETIC-A349-SECRET-MARKER-9f3a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
BANDS = {'low': 3600, 'medium': 1800, 'high': 600, 'critical': 300}
POLICY_KEYS = {
    'policy_id', 'tenant_id', 'availability_target_percent',
    'response_time_bands', 'label', 'created_at', 'updated_at',
    'created_by_role', 'created_by_id', 'updated_by_role', 'updated_by_id',
}
HISTORY_KEYS = {
    'history_id', 'tenant_id', 'policy_id', 'action', 'changed_at',
    'actor_role', 'actor_id', 'before', 'after',
}


class FakeClock:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def make_store(**kwargs):
    kwargs.setdefault('now', FakeClock([BASE]))
    return sla.PilotSlaPolicyStore(':memory:', **kwargs)


def make_policy(target=90, bands=None, label='Caller policy'):
    return sla.SlaPolicy(target, BANDS if bands is None else bands, label=label)


def incident(incident_id, severity, opened, responded=None, **extra):
    value = {
        'incident_id': incident_id, 'severity': severity,
        'opened_at': opened, 'responded_at': responded,
    }
    value.update(extra)
    return value


class PolicyValidationTests(unittest.TestCase):
    def test_policy_validation_labels_and_secret_non_echo(self):
        policy = make_policy(99.9)
        self.assertEqual(policy.availability_target_percent, 99.9)
        self.assertEqual(policy.target_decimal, Decimal('99.9'))
        self.assertEqual(policy.response_time_bands, BANDS)
        self.assertEqual(policy.label, 'Caller policy')
        for severity, value in BANDS.items():
            self.assertEqual(policy.band_decimal(severity), Decimal(str(value)))
        self.assertEqual(policy.to_dict(), {
            'availability_target_percent': 99.9,
            'response_time_bands': BANDS,
            'label': 'Caller policy',
        })
        self.assertEqual(make_policy(99, label=None).label,
                         sla.DEFAULT_POLICY_LABEL)
        self.assertEqual(make_policy(0).availability_target_percent, 0)
        self.assertEqual(make_policy(100).availability_target_percent, 100)
        self.assertEqual(make_policy(
            99, {'low': 0, 'medium': 1, 'high': 2, 'critical': 3})
            .response_time_bands['low'], 0)
        for target in (None, True, '99', [], float('nan'), float('inf'),
                       -0.01, 100.01, Decimal('NaN'), Decimal('-1'), {}):
            with self.assertRaises(sla.SlaPolicyValidationError):
                sla.SlaPolicy(target, BANDS)
        for bands in (
                None, [], 'bands',
                {'low': 1, 'medium': 2, 'high': 3},
                {**BANDS, 'urgent': 5},
                {**BANDS, 'low': -1},
                {**BANDS, 'medium': True},
                {**BANDS, 'high': '600'},
                {**BANDS, 'critical': float('nan')},
                {**BANDS, 'critical': Decimal('inf')}):
            with self.assertRaises(sla.SlaPolicyValidationError):
                sla.SlaPolicy(99, bands)
        for label in ('', ' label', 'label ', 'bad\nlabel', 'l' * 121, 7,
                      SECRET_ASSIGNMENT):
            with self.assertRaises(sla.SlaPolicyValidationError):
                sla.SlaPolicy(99, BANDS, label=label)
        with self.assertRaises(sla.SlaPolicyValidationError) as caught:
            sla.SlaPolicy(SECRET_MARKER, BANDS)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # Copying response bands into policy does not retain caller mutation.
        source = dict(BANDS)
        copied = sla.SlaPolicy(99, source)
        source['low'] = 1
        self.assertEqual(copied.response_time_bands['low'], 3600)


class CompositionAndClockTests(unittest.TestCase):
    def test_availability_composition_a325_error_budget_and_breach_flags(self):
        policy = make_policy(90)
        start = BASE
        end = BASE + timedelta(hours=10)
        # 30 minutes downtime in 10h => 95% availability, within 90% target:
        # allowed downtime 1h, consumed 30m, remaining 30m.
        incident_windows = [
            (BASE + timedelta(hours=1), BASE + timedelta(hours=1, minutes=30)),
        ]
        report = sla.evaluate_sla(
            TENANT_A, policy, period_start=start, period_end=end,
            incident_windows=incident_windows, at=end, policy_id='pol-1')
        self.assertEqual(report['format'], sla.SLA_REPORT_FORMAT)
        self.assertEqual(report['version'], sla.SLA_REPORT_VERSION)
        self.assertEqual(report['tenant_id'], TENANT_A)
        self.assertEqual(report['policy_id'], 'pol-1')
        self.assertEqual(report['evaluated_at'], iso(end))
        self.assertEqual(report['notice'], sla.POLICY_NOTICE)
        self.assertEqual(report['policy'], policy.to_dict())
        direct = pilot_availability.evaluate_availability(
            TENANT_A, period_start=start, period_end=end,
            incident_windows=incident_windows, target_percent=90, now=end)
        self.assertEqual(report['availability'], direct)
        self.assertFalse(report['availability_breached'])
        self.assertEqual(report['error_budget']['availability'],
                         direct['error_budget'])
        self.assertEqual(report['error_budget']['availability'], {
            'target_percent': 90,
            'allowed_downtime_microseconds': 3_600_000_000,
            'consumed_downtime_microseconds': 1_800_000_000,
            'remaining_microseconds': 1_800_000_000,
            'remaining_seconds': 1800,
            'exceeded': False,
            'within_target': True,
        })
        self.assertIsNone(report['error_budget']['samples'])
        self.assertFalse(report['breached'])
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['breach_flags'], [])
        self.assertEqual(report['response_time']['incidents_total'], 0)
        # 2h downtime in 10h => 80% availability, target missed.
        missed = sla.evaluate_sla(
            TENANT_A, policy, period_start=start, period_end=end,
            incident_windows=[
                (BASE + timedelta(hours=1), BASE + timedelta(hours=3))],
            at=end)
        self.assertTrue(missed['availability_breached'])
        self.assertTrue(missed['availability']['error_budget']['exceeded'])
        self.assertEqual(missed['breach_flags'], ['availability_target_missed'])
        self.assertTrue(missed['breached'])
        self.assertEqual(missed['status'], 'breached')
        self.assertEqual(
            missed['error_budget']['availability']['remaining_microseconds'],
            -3_600_000_000)

    def test_incident_response_bands_boundaries_aliases_order_and_injection(self):
        policy = make_policy(90)
        moment = BASE + timedelta(hours=2)
        incidents = [
            incident('inc-crit-eq', 'critical', BASE,
                     BASE + timedelta(seconds=300)),
            incident('inc-crit-over', 'critical', BASE + timedelta(seconds=10),
                     BASE + timedelta(seconds=311)),
            incident('inc-high-unresp', 'high', moment - timedelta(seconds=601)),
            incident('inc-med-unresp-eq', 'medium',
                     moment - timedelta(seconds=1800)),
            # Alias fields id/created_at/acknowledged_at accepted.
            {'id': 'inc-low-alias', 'severity': 'low',
             'created_at': BASE + timedelta(seconds=20),
             'acknowledged_at': BASE + timedelta(seconds=20 + 3600)},
        ]
        report = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            incidents=incidents, at=moment)
        self.assertEqual(report['response_time']['incidents_total'], 5)
        self.assertEqual(report['response_time']['incidents_responded'], 3)
        self.assertEqual(report['response_time']['incidents_unresponded'], 2)
        self.assertEqual(report['response_time']['incidents_breached'], 2)
        self.assertEqual(report['response_time']['breached_incident_ids'],
                         ['inc-crit-over', 'inc-high-unresp'])
        self.assertEqual(report['response_time']['by_severity'], {
            'low': {'total': 1, 'breached': 0},
            'medium': {'total': 1, 'breached': 0},
            'high': {'total': 1, 'breached': 1},
            'critical': {'total': 2, 'breached': 1},
        })
        by_id = {item['incident_id']: item for item in report['incidents']}
        self.assertEqual([item['incident_id'] for item in report['incidents']],
                         ['inc-crit-eq', 'inc-crit-over', 'inc-low-alias',
                          'inc-med-unresp-eq', 'inc-high-unresp'])
        eq = by_id['inc-crit-eq']
        self.assertEqual(eq, {
            'incident_id': 'inc-crit-eq', 'severity': 'critical',
            'status': 'responded', 'opened_at': iso(BASE),
            'responded_at': iso(BASE + timedelta(seconds=300)),
            'response_time_microseconds': 300_000_000,
            'response_time_seconds': 300,
            'band_max_seconds': 300,
            'within_band': True, 'response_time_breached': False,
        })
        over = by_id['inc-crit-over']
        self.assertTrue(over['response_time_breached'])
        self.assertFalse(over['within_band'])
        self.assertEqual(over['response_time_seconds'], 301)
        unresponded = by_id['inc-high-unresp']
        self.assertEqual(unresponded['status'], 'unresponded')
        self.assertIsNone(unresponded['responded_at'])
        self.assertEqual(unresponded['response_time_seconds'], 601)
        self.assertTrue(unresponded['response_time_breached'])
        med_eq = by_id['inc-med-unresp-eq']
        self.assertEqual(med_eq['status'], 'unresponded')
        self.assertEqual(med_eq['response_time_seconds'], 1800)
        self.assertTrue(med_eq['within_band'])
        self.assertFalse(med_eq['response_time_breached'])
        self.assertEqual(by_id['inc-low-alias']['status'], 'responded')
        self.assertEqual(by_id['inc-low-alias']['responded_at'],
                         iso(BASE + timedelta(seconds=3620)))
        self.assertEqual(report['breach_flags'],
                         ['response_time_band_exceeded'])
        self.assertTrue(report['breached'])
        # Incident input order does not change result report.
        reversed_report = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            incidents=list(reversed(incidents)), at=moment)
        self.assertEqual(reversed_report, report)
        # No response breach => ok when availability within target.
        clean = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            incidents=[incident('inc-ok', 'critical', BASE,
                                BASE + timedelta(seconds=299))],
            at=moment)
        self.assertFalse(clean['breached'])
        self.assertEqual(clean['status'], 'ok')
        # Injected clock values resolve evaluation/period end deterministically.
        clock = FakeClock([(moment).timestamp()])
        clock_report = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE,
            incidents=[incident('inc-clk', 'high', BASE)],
            clock=clock)
        self.assertEqual(clock_report['evaluated_at'], iso(moment))
        self.assertEqual(clock_report['availability']['period_end'], iso(moment))
        self.assertEqual(clock_report['incidents'][0]['response_time_seconds'],
                         7200)
        self.assertEqual(clock.calls, 1)
        # Explicit at bypasses a clock that would raise.
        bypass = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            incidents=[incident('inc-ok2', 'low', BASE,
                                BASE + timedelta(seconds=10))],
            at=moment,
            clock=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_MARKER)))
        self.assertFalse(bypass['breached'])

    def test_sample_error_budget_composition_and_input_errors(self):
        policy = make_policy(90)
        moment = BASE + timedelta(hours=2)
        # Samples: 2 available, 2 unavailable in last hour -> availability 50%,
        # far below target 90; default A328 example policy target equals SLA
        # target and is clearly labelled example_only True.
        samples = [
            {'observed_at': BASE + timedelta(minutes=80), 'available': True},
            {'observed_at': BASE + timedelta(minutes=85), 'available': True},
            {'observed_at': BASE + timedelta(minutes=90), 'available': False},
            {'observed_at': BASE + timedelta(minutes=95), 'available': False},
        ]
        report = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            availability_samples=samples, at=moment)
        sample_summary = report['error_budget']['samples']
        self.assertIsNotNone(sample_summary)
        self.assertIs(sample_summary['example_only'], True)
        self.assertEqual(sample_summary['policy_label'],
                         pilot_error_budget.EXAMPLE_POLICY_LABEL)
        self.assertEqual(sample_summary['target_percent'], 90)
        self.assertEqual(sample_summary['notice'],
                         pilot_error_budget.NOTICE_EXAMPLE)
        self.assertEqual(sample_summary['status'], 'breached')
        self.assertTrue(sample_summary['breached'])
        self.assertEqual(
            [window['name'] for window in sample_summary['windows']],
            ['one_hour', 'six_hours', 'one_day'])
        example_policy = pilot_error_budget.example_error_budget_policy(
            target_percent=90)
        direct = pilot_error_budget.evaluate_error_budget(
            TENANT_A, samples, policy=example_policy, at=moment)
        for summary_window, direct_window in zip(
                sample_summary['windows'], direct['windows']):
            self.assertEqual(summary_window['error_budget'],
                             direct_window['error_budget'])
            self.assertEqual(summary_window['total_samples'],
                             direct_window['total_samples'])
            self.assertEqual(summary_window['breach_flags'],
                             direct_window['breach_flags'])
            self.assertEqual(summary_window['status'], direct_window['status'])
        self.assertIn('error_budget_breached', report['breach_flags'])
        self.assertTrue(report['breached'])
        # Custom A328 policy uses caller label/example label and can be ok.
        custom_policy = pilot_error_budget.ErrorBudgetPolicy(
            target_percent=90,
            windows=(pilot_error_budget.BurnRateWindow('one_hour', 3600, 100.0),),
            label='Custom sample policy')
        healthy_samples = [
            {'sample_id': 's1', 'observed_at': BASE + timedelta(minutes=90),
             'available': True},
            {'sample_id': 's2', 'observed_at': BASE + timedelta(minutes=95),
             'available': True},
        ]
        custom = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            availability_samples=healthy_samples,
            error_budget_policy=custom_policy, at=moment)
        summary = custom['error_budget']['samples']
        self.assertFalse(summary['example_only'])
        self.assertEqual(summary['policy_label'], 'Custom sample policy')
        self.assertEqual(summary['status'], 'ok')
        self.assertEqual(summary['windows'][0]['error_budget'],
                         pilot_error_budget.evaluate_error_budget(
                             TENANT_A, healthy_samples,
                             policy=custom_policy, at=moment)['windows'][0]
                         ['error_budget'])
        # Empty samples with policy yields no_data, no breach flag.
        empty = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            availability_samples=[], error_budget_policy=custom_policy,
            at=moment)
        self.assertEqual(empty['error_budget']['samples']['status'], 'no_data')
        self.assertFalse(empty['error_budget']['samples']['breached'])
        self.assertFalse(empty['breached'])
        # Policy alone with no samples also composes no_data report.
        no_samples = sla.evaluate_sla(
            TENANT_A, policy, period_start=BASE, period_end=moment,
            error_budget_policy=custom_policy, at=moment)
        self.assertEqual(no_samples['error_budget']['samples']['status'],
                         'no_data')
        # Composition input failures are static, scoped and secret-free.
        with self.assertRaises(sla.SlaPolicyValidationError):
            sla.evaluate_sla(
                TENANT_A, 'not-a-policy', period_start=BASE, period_end=moment,
                at=moment)
        with self.assertRaises(sla.SlaPolicyValidationError):
            sla.evaluate_sla(
                TENANT_A, policy, period_start=BASE, period_end=moment,
                availability_samples=[{'observed_at': BASE, 'available': 'yes'}],
                at=moment)
        with self.assertRaises(sla.SlaPolicyValidationError):
            sla.evaluate_sla(
                TENANT_A, policy, period_start=BASE, period_end=moment,
                error_budget_policy='not-policy', at=moment)
        with self.assertRaises(sla.SlaPolicyScopeError):
            sla.evaluate_sla(
                TENANT_A, policy, period_start=BASE, period_end=moment,
                availability_samples=[{
                    'observed_at': BASE, 'available': True,
                    'tenant_id': TENANT_B}], at=moment)
        with self.assertRaises(sla.SlaPolicyScopeError):
            sla.evaluate_sla(
                TENANT_A, policy, period_start=BASE, period_end=moment,
                incident_windows=[{'start': BASE, 'end': BASE + timedelta(minutes=1),
                                   'tenant_id': TENANT_B}],
                at=moment)
        for bad_incidents in (
                'not-incidents', b'bad', 42,
                [None],
                [{'severity': 'high', 'opened_at': BASE, 'unknown': 1}],
                [incident('inc-bad', 'urgent', BASE)],
                [{'severity': 'high', 'opened_at': BASE, 'opened': BASE}],
                [incident('bad id', 'high', BASE)],
                [incident('inc-bad', 'high', BASE, BASE - timedelta(seconds=1))],
                [incident('inc-bad', 'high', BASE, BASE + timedelta(seconds=301))
                 | {'severity': 'critical', 'responded_at': moment + timedelta(seconds=1)}],
                [incident('inc-future', 'high', moment + timedelta(seconds=1))],
                [incident('inc-dup', 'low', BASE),
                 incident('inc-dup', 'low', BASE)],
                [incident('inc-foreign', 'low', BASE,
                          tenant_id=TENANT_B)]):
            with self.subTest(case=str(bad_incidents)[:70]):
                with self.assertRaises(sla.SlaPolicyError):
                    sla.evaluate_sla(
                        TENANT_A, policy, period_start=BASE, period_end=moment,
                        incidents=bad_incidents, at=moment)
        # Secret-like invalid values never echo in errors.
        for call in (
                lambda: sla.SlaPolicy(SECRET_MARKER, BANDS),
                lambda: sla.SlaPolicy(99, {**BANDS, 'low': SECRET_MARKER}),
                lambda: sla.evaluate_sla(
                    ' ' + SECRET_MARKER + ' ', policy, period_start=BASE,
                    period_end=moment, at=moment),
                lambda: sla.evaluate_sla(
                    TENANT_A, policy, period_start=BASE, period_end=moment,
                    incidents=[incident(SECRET_ASSIGNMENT, 'high', BASE)],
                    at=moment),
                lambda: sla.evaluate_sla(
                    TENANT_A, policy, period_start=BASE, period_end=moment,
                    clock=lambda: (_ for _ in ()).throw(
                        RuntimeError(SECRET_MARKER))),
                lambda: sla.evaluate_sla(
                    TENANT_A, policy, period_start=BASE, period_end=moment,
                    clock=lambda: SECRET_MARKER)):
            with self.assertRaises(sla.SlaPolicyError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))


class StoreIsolationHistoryBoundsTests(unittest.TestCase):
    def test_tenant_isolation_evaluation_history_immutability_and_reuse(self):
        clock = FakeClock([
            BASE, BASE + timedelta(minutes=1), BASE + timedelta(minutes=2),
            BASE + timedelta(minutes=3), BASE + timedelta(minutes=4),
        ])
        store = make_store(now=clock)
        self.addCleanup(store.close)
        policy_a = make_policy(90)
        policy_b = make_policy(99)
        created = store.set_policy(
            TENANT_A, policy_a, policy_id='default', actor_role='admin',
            actor_id='usr_admin_a', at=BASE)
        self.assertEqual(set(created), POLICY_KEYS)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['policy_id'], 'default')
        self.assertEqual(created['availability_target_percent'], 90)
        self.assertEqual(created['response_time_bands'], BANDS)
        self.assertEqual(created['label'], 'Caller policy')
        self.assertEqual(created['created_at'], iso(BASE))
        self.assertEqual(created['updated_at'], iso(BASE))
        self.assertEqual(created['created_by_role'], 'admin')
        self.assertEqual(created['created_by_id'], 'usr_admin_a')
        self.assertEqual(store.get_policy(TENANT_A), created)
        self.assertEqual(store.list_policies(TENANT_A), [created])
        self.assertIsNone(store.get_policy(TENANT_A, 'missing'))
        # Same policy id in other tenant is independent target/policy.
        other = store.set_policy(
            TENANT_B, policy_b, policy_id='default', actor_role='member',
            actor_id='usr_member_b', at=BASE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(other['availability_target_percent'], 99)
        self.assertEqual(store.get_policy(TENANT_A), created)
        self.assertEqual(store.get_policy(TENANT_B), other)
        # Evaluate each tenant uses only its own stored policy; same synthetic
        # availability breach status can differ by tenant target.
        end = BASE + timedelta(hours=10)
        shared_args = dict(
            period_start=BASE, period_end=end,
            incident_windows=[
                (BASE + timedelta(hours=1), BASE + timedelta(hours=1,
                                                             minutes=30))],
            incidents=[incident('inc-1', 'critical', BASE,
                                BASE + timedelta(seconds=301))],
            at=end)
        report_a = store.evaluate(TENANT_A, **shared_args)
        report_b = store.evaluate(TENANT_B, **shared_args)
        self.assertEqual(report_a['tenant_id'], TENANT_A)
        self.assertEqual(report_b['tenant_id'], TENANT_B)
        self.assertEqual(report_a['policy_id'], 'default')
        self.assertEqual(report_b['policy_id'], 'default')
        self.assertEqual(report_a['policy']['availability_target_percent'], 90)
        self.assertEqual(report_b['policy']['availability_target_percent'], 99)
        # 95% availability: A target 90 ok, B target 99 breached.
        self.assertFalse(report_a['availability_breached'])
        self.assertTrue(report_b['availability_breached'])
        self.assertEqual(report_a['breach_flags'],
                         ['response_time_band_exceeded'])
        self.assertEqual(report_b['breach_flags'],
                         ['availability_target_missed',
                          'response_time_band_exceeded'])
        with self.assertRaises(sla.SlaPolicyNotFound):
            store.evaluate('ten_empty', **shared_args)
        with self.assertRaises(sla.SlaPolicyNotFound):
            store.delete_policy(TENANT_B, 'missing', actor_role='admin',
                                actor_id='usr_admin_b')
        # Update policy appends before/after history; no-op writes no history.
        updated = store.set_policy(
            TENANT_A, make_policy(95, label='Updated policy'),
            actor_role='member', actor_id='usr_member_a',
            at=BASE + timedelta(minutes=1))
        self.assertEqual(updated['availability_target_percent'], 95)
        self.assertEqual(updated['label'], 'Updated policy')
        self.assertEqual(updated['created_at'], iso(BASE))
        self.assertEqual(updated['updated_at'], iso(BASE + timedelta(minutes=1)))
        self.assertEqual(updated['created_by_id'], 'usr_admin_a')
        self.assertEqual(updated['updated_by_id'], 'usr_member_a')
        same = store.set_policy(
            TENANT_A, make_policy(95, label='Updated policy'),
            actor_role='admin', actor_id='usr_admin_a',
            at=BASE + timedelta(minutes=2))
        self.assertEqual(same, updated)
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 2)
        self.assertEqual([item['action'] for item in history],
                         ['created', 'updated'])
        for item in history:
            self.assertEqual(set(item), HISTORY_KEYS)
            self.assertEqual(item['tenant_id'], TENANT_A)
            self.assertEqual(item['policy_id'], 'default')
        self.assertIsNone(history[0]['before'])
        self.assertEqual(history[0]['after'], created)
        self.assertEqual(history[1]['before'], created)
        self.assertEqual(history[1]['after'], updated)
        self.assertEqual(history[1]['changed_at'],
                         iso(BASE + timedelta(minutes=1)))
        self.assertEqual(history[1]['actor_role'], 'member')
        self.assertEqual(history[1]['actor_id'], 'usr_member_a')
        self.assertEqual(history[1]['history_id'],
                         history[1]['history_id'])
        self.assertEqual(store.list_change_history(TENANT_A, policy_id='default'),
                         history)
        self.assertEqual(store.get_history(TENANT_A,
                                           history[0]['history_id']), history[0])
        self.assertIsNone(store.get_history(TENANT_B,
                                            history[0]['history_id']))
        self.assertEqual(len(store.list_history(TENANT_B)), 1)
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in store.list_history(TENANT_B)))
        # Delete own tenant appends deleted snapshot and preserves history.
        deleted = store.delete_policy(
            TENANT_A, 'default', actor_role='admin', actor_id='usr_admin_a',
            at=BASE + timedelta(minutes=3))
        self.assertTrue(deleted['deleted'])
        self.assertEqual(deleted['policy'], updated)
        self.assertEqual(deleted['history']['action'], 'deleted')
        self.assertIsNone(deleted['history']['after'])
        self.assertEqual(deleted['history']['before'], updated)
        self.assertIsNone(store.get_policy(TENANT_A))
        self.assertEqual(store.list_policies(TENANT_A), [])
        self.assertEqual(len(store.list_history(TENANT_A)), 3)
        self.assertEqual(store.get_policy(TENANT_B), other)
        with self.assertRaises(sla.SlaPolicyNotFound):
            store.delete_policy(TENANT_A, 'default', actor_role='admin',
                                actor_id='usr_admin_a')
        # Deleted policy id is reserved in that tenant; other tenant unaffected.
        with self.assertRaises(sla.SlaPolicyConflict):
            store.set_policy(TENANT_A, policy_a, actor_role='admin',
                             actor_id='usr_admin_a',
                             at=BASE + timedelta(minutes=4))
        self.assertEqual(len(store.list_history(TENANT_A)), 3)
        self.assertEqual(store.list_history(TENANT_B)[0]['action'], 'created')
        # Append-only history triggers abort UPDATE/DELETE without mutation.
        with store._lock:
            for statement, params in (
                    ('UPDATE pilot_sla_policy_history SET actor_id=?'
                     ' WHERE tenant_id=? AND history_id=?',
                     ('tamper', TENANT_A, history[0]['history_id'])),
                    ('DELETE FROM pilot_sla_policy_history'
                     ' WHERE tenant_id=? AND history_id=?',
                     (TENANT_A, history[0]['history_id']))):
                with self.assertRaises(sqlite3.DatabaseError):
                    store._db.execute(statement, params)
                store._db.rollback()
        self.assertEqual(store.list_history(TENANT_A)[:2], history)
        self.assertEqual(store.list_history(TENANT_A)[0]['actor_id'],
                         'usr_admin_a')

    def test_bounds_persistence_validation_clock_and_stdlib_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pilot_sla.sqlite3'
            store = sla.PilotSlaPolicyStore(
                path, now=FakeClock([BASE]), max_policies_per_tenant=1,
                max_history_per_tenant=2)
            try:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                created = store.set_policy(
                    TENANT_A, make_policy(90), actor_role='admin',
                    actor_id='usr_admin')
                self.assertEqual(created['policy_id'], 'default')
                with self.assertRaises(sla.SlaPolicyQuotaExceeded):
                    store.set_policy(
                        TENANT_A, make_policy(91), policy_id='second',
                        actor_role='admin', actor_id='usr_admin')
                self.assertIsNone(store.get_policy(TENANT_A, 'second'))
                self.assertEqual(len(store.list_history(TENANT_A)), 1)
                # history cap 2 blocks second update/delete atomically.
                store.set_policy(
                    TENANT_A, make_policy(95), actor_role='admin',
                    actor_id='usr_admin', at=BASE + timedelta(minutes=1))
                self.assertEqual(len(store.list_history(TENANT_A)), 2)
                with self.assertRaises(sla.SlaPolicyQuotaExceeded):
                    store.set_policy(
                        TENANT_A, make_policy(96), actor_role='admin',
                        actor_id='usr_admin', at=BASE + timedelta(minutes=2))
                self.assertEqual(store.get_policy(TENANT_A)
                                 ['availability_target_percent'], 95)
                with self.assertRaises(sla.SlaPolicyQuotaExceeded):
                    store.delete_policy(
                        TENANT_A, 'default', actor_role='admin',
                        actor_id='usr_admin', at=BASE + timedelta(minutes=3))
                self.assertIsNotNone(store.get_policy(TENANT_A))
                self.assertEqual(len(store.list_history(TENANT_A)), 2)
            finally:
                store.close()
            reopened = sla.PilotSlaPolicyStore(path)
            try:
                self.assertEqual(reopened.get_policy(TENANT_A)
                                 ['availability_target_percent'], 95)
                self.assertEqual(len(reopened.list_history(TENANT_A)), 2)
            finally:
                reopened.close()
        with self.assertRaises(sla.SlaPolicyError):
            reopened.get_policy(TENANT_A)
        with sla.PilotSlaPolicyStore(
                ':memory:', now=FakeClock([BASE.timestamp()])) as memory:
            self.assertIsInstance(memory, sla.PilotSlaPolicyRegistry)
            self.assertIsInstance(memory, sla.SlaPolicyStore)
            created = memory.set_policy(
                TENANT_A, make_policy(90), actor_role='admin',
                actor_id='usr_admin')
            self.assertEqual(created['created_at'], iso(BASE))
            # Clock used when at omitted; explicit at bypasses clock.
            clock = FakeClock([BASE, BASE + timedelta(minutes=1)])
            clocked = sla.PilotSlaPolicyStore(':memory:', now=clock)
            try:
                clocked.set_policy(TENANT_A, make_policy(90),
                                   actor_role='admin', actor_id='usr_admin')
                updated = clocked.set_policy(
                    TENANT_A, make_policy(91), actor_role='admin',
                    actor_id='usr_admin')
                self.assertEqual(updated['updated_at'],
                                 iso(BASE + timedelta(minutes=1)))
                explicit = clocked.set_policy(
                    TENANT_A, make_policy(92), actor_role='admin',
                    actor_id='usr_admin', at=BASE + timedelta(hours=1))
                self.assertEqual(explicit['updated_at'],
                                 iso(BASE + timedelta(hours=1)))
                self.assertEqual(clock.calls, 2)
            finally:
                clocked.close()
        # Static validation/secret non-echo/alias/import checks.
        for caps in ({'max_policies_per_tenant': 0},
                     {'max_policies_per_tenant': True},
                     {'max_history_per_tenant': 0},
                     {'max_history_per_tenant': -1},
                     {'max_history_per_tenant': 1.5}):
            with self.assertRaises(sla.SlaPolicyValidationError):
                sla.PilotSlaPolicyStore(':memory:', **caps)
        for now in (42, 'clock', []):
            with self.assertRaises(sla.SlaPolicyValidationError):
                sla.PilotSlaPolicyStore(':memory:', now=now)
        store = make_store()
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten']):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.set_policy(tenant, make_policy(90), actor_role='admin',
                                 actor_id='usr_admin')
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.get_policy(tenant)
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.list_policies(tenant)
        for policy_id in (None, '', ' bad', 'bad id', 'p' * 129, 3, True):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.set_policy(TENANT_A, make_policy(90),
                                 policy_id=policy_id, actor_role='admin',
                                 actor_id='usr_admin')
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.get_policy(TENANT_A, policy_id)
        for role in (None, '', 'owner', 'ADMIN', 1, True):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.set_policy(TENANT_A, make_policy(90), actor_role=role,
                                 actor_id='usr_admin')
        for actor in (None, '', ' usr', 'usr ', 'usr a', 'u' * 201,
                      'u\x00s', SECRET_ASSIGNMENT):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.set_policy(TENANT_A, make_policy(90), actor_role='admin',
                                 actor_id=actor)
        for at in ('bad', datetime(2026, 12, 21, 0, 0), True, [], float('nan')):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.set_policy(TENANT_A, make_policy(90), actor_role='admin',
                                 actor_id='usr_admin', at=at)
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'offset': -1}, {'offset': 100001}):
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.list_policies(TENANT_A, **bad)
            with self.assertRaises(sla.SlaPolicyValidationError):
                store.list_history(TENANT_A, **bad)
        with self.assertRaises(sla.SlaPolicyValidationError):
            store.get_history(TENANT_A, 'bad id')
        with self.assertRaises(sla.SlaPolicyError) as caught:
            store.set_policy(TENANT_A, make_policy(90), actor_role='admin',
                             actor_id=SECRET_ASSIGNMENT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # Clock error secret non-echo.
        bad_clock = sla.PilotSlaPolicyStore(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_MARKER)))
        try:
            with self.assertRaises(sla.SlaPolicyError) as caught:
                bad_clock.set_policy(TENANT_A, make_policy(90),
                                     actor_role='admin', actor_id='usr_admin')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        finally:
            bad_clock.close()
        self.assertEqual(store.list_policies(TENANT_A), [])
        self.assertEqual(store.list_history(TENANT_A), [])
        self.assertIs(sla.PilotSlaPolicyRegistry, sla.PilotSlaPolicyStore)
        self.assertIs(sla.SlaPolicyStore, sla.PilotSlaPolicyStore)
        self.assertIs(sla.evaluate_sla_policy, sla.evaluate_sla)
        self.assertEqual(sla.SLA_REPORT_FORMAT,
                         'atlasiq-pilot-sla-policy-report')
        self.assertEqual(sla.SLA_REPORT_VERSION, 1)
        self.assertEqual(sla.BREACH_FLAGS, (
            'availability_target_missed', 'response_time_band_exceeded',
            'error_budget_breached'))
        for name in ('SlaPolicy', 'evaluate_sla', 'evaluate_sla_policy',
                     'PilotSlaPolicyStore', 'PilotSlaPolicyRegistry',
                     'SlaPolicyStore', 'SlaPolicyError',
                     'SlaPolicyValidationError', 'SlaPolicyNotFound',
                     'SlaPolicyConflict', 'SlaPolicyQuotaExceeded',
                     'SlaPolicyScopeError', 'BREACH_FLAGS'):
            self.assertIn(name, sla.__all__)
        # Module imports only stdlib, existing calculation modules and auth
        # helper; no network/email/provider/job execution imports.
        path = Path(sla.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'dataclasses', 'datetime', 'decimal',
            'json', 'math', 'pathlib', 're', 'secrets', 'sqlite3',
            'threading', 'time', 'pilot_availability', 'pilot_error_budget',
            'pilot_incidents', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        # No pricing/currency/commercial promise fields in reports/policy.
        forbidden = ('price', 'cost', 'currency', 'billing', 'invoice',
                     'payment', 'revenue', 'refund', 'credit', 'charge')
        def keys_of(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield str(key).lower()
                    yield from keys_of(item)
            elif isinstance(value, list):
                for item in value:
                    yield from keys_of(item)
        report_keys = list(keys_of(sla.evaluate_sla(
            TENANT_A, make_policy(90), period_start=BASE,
            period_end=BASE + timedelta(hours=1), at=BASE + timedelta(hours=1))))
        for key in report_keys:
            for word in forbidden:
                self.assertNotIn(word, key)


if __name__ == '__main__':
    unittest.main()

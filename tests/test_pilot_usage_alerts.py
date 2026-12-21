"""A320 deterministic synthetic tests for pilot tenant usage-alert planning.

Pure functions and in-memory state only; no real data, network, email/webhook
sending, provider calls, deployment or persistence.
"""
import copy
import json
import math
import unittest

from corridor_lifeline import pilot_usage_alerts as alerts

TENANT_A = 'ten_synthetic_usage_alpha'
TENANT_B = 'ten_synthetic_usage_beta'
LIMITS = {'api_calls': 10, 'documents': 10, 'exports': 10}


def counters(api=0, documents=0, exports=0):
    return {'api_calls': api, 'documents': documents, 'exports': exports}


class EvaluationTests(unittest.TestCase):
    def test_a307_style_counters_threshold_boundaries_and_states(self):
        direct = alerts.evaluate_usage_thresholds(
            TENANT_A, counters(api=8, documents=9, exports=7), LIMITS)
        wrapped = alerts.evaluate_usage_thresholds(
            TENANT_A, {'counters': counters(api=8, documents=9, exports=7),
                       'period': '2026-12', 'status': 'warning'}, LIMITS)
        self.assertEqual(direct, wrapped)
        self.assertEqual(direct['tenant_id'], TENANT_A)
        self.assertEqual(direct['warning_percent'], 80)
        self.assertEqual(direct['critical_percent'], 100)
        self.assertEqual(direct['worst_state'], 'warning')
        self.assertEqual(direct['counters'], counters(8, 9, 7))
        self.assertEqual(direct['warning_metrics'], ['api_calls', 'documents'])
        self.assertEqual(direct['critical_metrics'], [])
        self.assertEqual(direct['metrics']['api_calls'],
                         {'used': 8, 'limit': 10, 'remaining': 2, 'state': 'warning'})
        self.assertEqual(direct['metrics']['exports']['state'], 'ok')
        self.assertEqual([item['metric'] for item in direct['alerts']],
                         ['api_calls', 'documents'])
        self.assertEqual([item['level'] for item in direct['alerts']],
                         ['warning', 'warning'])
        self.assertEqual(direct['alerts'][0]['kind'], alerts.ALERT_KIND)
        self.assertNotIn('sent', json.dumps(direct))
        self.assertNotIn('price', json.dumps(direct).lower())

        cases = [
            (7, 'ok', 3),
            (8, 'warning', 2),
            (9, 'warning', 1),
            (10, 'critical', 0),
            (12, 'critical', 0),
        ]
        for used, state, remaining in cases:
            result = alerts.evaluate_usage_thresholds(
                TENANT_A, counters(api=used), LIMITS)
            metric = result['metrics']['api_calls']
            self.assertEqual(metric['state'], state, used)
            self.assertEqual(metric['remaining'], remaining, used)
            self.assertEqual(result['worst_state'],
                             'ok' if state == 'ok' else state)

        unlimited_none = alerts.evaluate_usage_thresholds(
            TENANT_A, counters(api=1000), {'api_calls': None, 'documents': None,
                                           'exports': None})
        self.assertEqual(unlimited_none['metrics']['api_calls'],
                         {'used': 1000, 'limit': None, 'remaining': None, 'state': 'ok'})
        self.assertEqual(unlimited_none['worst_state'], 'ok')
        self.assertEqual(unlimited_none['alerts'], [])
        self.assertEqual(
            alerts.evaluate_usage_thresholds(TENANT_A, counters(api=1000), {})['worst_state'],
            'ok')

        zero_limit = alerts.evaluate_usage_thresholds(
            TENANT_A, counters(), {'api_calls': 0, 'documents': None, 'exports': None})
        self.assertEqual(zero_limit['metrics']['api_calls']['state'], 'critical')
        self.assertEqual(zero_limit['worst_state'], 'critical')

    def test_custom_thresholds_missing_metrics_ordering_and_immutability(self):
        custom = alerts.evaluate_usage_thresholds(
            TENANT_A, {'api_calls': 5},
            {'api_calls': 10, 'documents': 10, 'exports': 10},
            warning_percent=50, critical_percent=80)
        self.assertEqual(custom['counters'], {'api_calls': 5, 'documents': 0, 'exports': 0})
        self.assertEqual(custom['metrics']['api_calls']['state'], 'warning')
        self.assertEqual(custom['metrics']['documents'],
                         {'used': 0, 'limit': 10, 'remaining': 10, 'state': 'ok'})
        self.assertEqual(custom['worst_state'], 'warning')

        critical = alerts.evaluate_usage_thresholds(
            TENANT_A, counters(api=8, documents=5),
            LIMITS, warning_percent=50, critical_percent=80)
        self.assertEqual(critical['metrics']['api_calls']['state'], 'critical')
        self.assertEqual(critical['metrics']['documents']['state'], 'warning')
        self.assertEqual(critical['worst_state'], 'critical')
        self.assertEqual([item['metric'] for item in critical['alerts']],
                         ['api_calls', 'documents'])
        equal_thresholds = alerts.evaluate_usage_thresholds(
            TENANT_A, counters(api=5), LIMITS,
            warning_percent=50, critical_percent=50)
        self.assertEqual(equal_thresholds['metrics']['api_calls']['state'], 'critical')

        usage = counters(api=8)
        limits = dict(LIMITS)
        usage_before, limits_before = copy.deepcopy(usage), copy.deepcopy(limits)
        first = alerts.evaluate_usage_thresholds(TENANT_A, usage, limits)
        second = alerts.evaluate_usage_thresholds(TENANT_A, usage, limits)
        self.assertEqual(first, second)
        self.assertEqual(usage, usage_before)
        self.assertEqual(limits, limits_before)

    def test_evaluation_validation_does_not_echo_invalid_values(self):
        bad_tenants = [None, 123, '', '   ', 'bad tenant', 'bad\ntenant',
                       'x' * 201, 'bad tenant SECRET-VALUE']
        for tenant in bad_tenants:
            with self.assertRaises(alerts.UsageAlertError) as caught:
                alerts.evaluate_usage_thresholds(tenant, counters(), LIMITS)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn('SECRET-VALUE', str(caught.exception))
        bad_usages = [
            None, [], 'not-a-mapping',
            {'counters': 'not-a-mapping'},
            {'unknown_metric': 1},
            {'api_calls': -1},
            {'api_calls': True},
            {'api_calls': 1.5},
            {'api_calls': '10'},
            {'api_calls': None},
        ]
        for usage in bad_usages:
            with self.assertRaises(alerts.UsageAlertError):
                alerts.evaluate_usage_thresholds(TENANT_A, usage, LIMITS)
        bad_limits = [
            [], 'not-a-mapping',
            {'unknown_metric': 10},
            {'api_calls': -1},
            {'api_calls': True},
            {'api_calls': 1.5},
            {'api_calls': '10'},
        ]
        for limits in bad_limits:
            with self.assertRaises(alerts.UsageAlertError):
                alerts.evaluate_usage_thresholds(TENANT_A, counters(), limits)
        for warning, critical in [
                (0, 100), (-1, 100), (101, 100), (True, 100), (80.5, 100),
                ('80', 100), (90, 80), (80, 0), (80, 101), (80, False)]:
            with self.assertRaises(alerts.UsageAlertError):
                alerts.evaluate_usage_thresholds(
                    TENANT_A, counters(), LIMITS,
                    warning_percent=warning, critical_percent=critical)
        for period in ['', '  ', 'bad period', 'bad\nperiod', 'x' * 65, 123]:
            with self.assertRaises(alerts.UsageAlertError):
                alerts.evaluate_usage_thresholds(
                    TENANT_A, counters(), LIMITS, period_key=period)
        self.assertEqual(
            alerts.evaluate_usage_thresholds(
                TENANT_A, counters(), LIMITS, warning_percent=None,
                critical_percent=None)['warning_percent'], 80)


class PlanTests(unittest.TestCase):
    def test_dedupe_escalation_recovery_cooldown_and_period_reset(self):
        warning = counters(api=8)
        critical = counters(api=10)
        ok = counters(api=2)

        def step(usage, now, state, *, cooldown=60, period=None):
            return alerts.plan_alert_transitions(
                TENANT_A, usage, LIMITS, state=state, now=now,
                cooldown_seconds=cooldown, period_key=period)

        t0 = step(warning, 0, None)
        self.assertEqual([item['level'] for item in t0['alerts']], ['warning'])
        self.assertEqual(t0['suppressed'], [])
        self.assertEqual(t0['state']['tenant_id'], TENANT_A)
        self.assertEqual(t0['state']['metrics']['api_calls']['level'], 'warning')
        self.assertEqual(t0['state']['metrics']['api_calls']['last_emitted_at'],
                         {'warning': 0, 'critical': None})
        state_before = copy.deepcopy(t0['state'])
        self.assertEqual(t0['alerts'][0]['tenant_id'], TENANT_A)
        self.assertEqual(t0['alerts'][0]['kind'], alerts.ALERT_KIND)

        t1 = step(warning, 1, t0['state'])
        self.assertEqual(t1['alerts'], [])
        self.assertEqual([item['reason'] for item in t1['suppressed']],
                         ['duplicate_active_state'])
        self.assertEqual(t1['state'], t0['state'])
        self.assertEqual(t0['state'], state_before)

        # Escalation warning -> critical emits a new level even inside warning cooldown.
        t2 = step(critical, 2, t1['state'])
        self.assertEqual([item['level'] for item in t2['alerts']], ['critical'])
        self.assertEqual(t2['suppressed'], [])
        self.assertEqual(t2['state']['metrics']['api_calls']['level'], 'critical')
        self.assertEqual(t2['state']['metrics']['api_calls']['last_emitted_at'],
                         {'warning': 0, 'critical': 2})

        t3 = step(critical, 3, t2['state'])
        self.assertEqual(t3['alerts'], [])
        self.assertEqual([item['reason'] for item in t3['suppressed']],
                         ['duplicate_active_state'])

        t4 = step(ok, 4, t3['state'])
        self.assertEqual(t4['alerts'], [])
        self.assertEqual(t4['suppressed'], [])
        self.assertEqual(t4['state']['metrics']['api_calls']['level'], 'ok')
        self.assertEqual(t4['state']['metrics']['api_calls']['last_emitted_at'],
                         {'warning': 0, 'critical': 2})

        # Re-entry within cooldown is suppressed but active level updates.
        t5 = step(warning, 10, t4['state'])
        self.assertEqual(t5['alerts'], [])
        self.assertEqual([item['reason'] for item in t5['suppressed']], ['cooldown'])
        self.assertEqual(t5['suppressed'][0]['last_emitted_at'], 0)
        self.assertEqual(t5['state']['metrics']['api_calls']['level'], 'warning')
        self.assertEqual(t5['state']['metrics']['api_calls']['last_emitted_at']['warning'], 0)

        t6 = step(ok, 11, t5['state'])
        t7 = step(warning, 59, t6['state'])
        self.assertEqual(t7['alerts'], [])
        self.assertEqual([item['reason'] for item in t7['suppressed']], ['cooldown'])

        t8 = step(ok, 60, t7['state'])
        t9 = step(warning, 60, t8['state'])
        self.assertEqual([item['level'] for item in t9['alerts']], ['warning'])
        self.assertEqual(t9['suppressed'], [])
        self.assertEqual(t9['state']['metrics']['api_calls']['last_emitted_at']['warning'], 60)

        # Critical cooldown is tracked independently: t=62 - 2 = 60 -> eligible.
        t10 = step(critical, 62, t9['state'])
        self.assertEqual([item['level'] for item in t10['alerts']], ['critical'])
        self.assertEqual(t10['state']['metrics']['api_calls']['last_emitted_at']['critical'], 62)

        # Period change resets active-level dedupe; cooldown history still applies.
        p1 = step(warning, 0, None, cooldown=60, period='2026-11')
        self.assertEqual([item['level'] for item in p1['alerts']], ['warning'])
        p2 = step(warning, 1, p1['state'], cooldown=0, period='2026-12')
        self.assertEqual([item['level'] for item in p2['alerts']], ['warning'])
        self.assertEqual(p2['state']['period_key'], '2026-12')
        self.assertEqual(p2['state']['metrics']['api_calls']['last_emitted_at']['warning'], 1)
        p3 = step(warning, 60, p1['state'], cooldown=60, period='2026-12')
        self.assertEqual([item['level'] for item in p3['alerts']], ['warning'])
        p4 = step(warning, 10, p1['state'], cooldown=60, period='2026-12')
        self.assertEqual(p4['alerts'], [])
        self.assertEqual([item['reason'] for item in p4['suppressed']], ['cooldown'])
        self.assertEqual(p4['state']['metrics']['api_calls']['level'], 'warning')

    def test_multiple_metrics_ordering_and_determinism(self):
        usage = counters(api=8, documents=10, exports=0)
        first = alerts.plan_alert_transitions(
            TENANT_A, usage, LIMITS, now=5, cooldown_seconds=30,
            period_key='2026-12')
        second = alerts.plan_alert_transitions(
            TENANT_A, usage, LIMITS, now=5, cooldown_seconds=30,
            period_key='2026-12')
        self.assertEqual(first, second)
        self.assertEqual(first['evaluation']['worst_state'], 'critical')
        self.assertEqual([item['metric'] for item in first['alerts']],
                         ['api_calls', 'documents'])
        self.assertEqual([item['level'] for item in first['alerts']],
                         ['warning', 'critical'])
        self.assertEqual(first['state']['metrics']['api_calls']['level'], 'warning')
        self.assertEqual(first['state']['metrics']['documents']['level'], 'critical')
        self.assertEqual(first['state']['metrics']['exports']['level'], 'ok')
        repeat = alerts.plan_alert_transitions(
            TENANT_A, usage, LIMITS, state=first['state'], now=6,
            cooldown_seconds=30, period_key='2026-12')
        self.assertEqual(repeat['alerts'], [])
        self.assertEqual([item['reason'] for item in repeat['suppressed']],
                         ['duplicate_active_state', 'duplicate_active_state'])
        self.assertEqual(repeat['state'], first['state'])

    def test_state_validation_cross_tenant_refusal_and_number_validation(self):
        valid = alerts.plan_alert_transitions(
            TENANT_A, counters(api=8), LIMITS, now=0)['state']
        self.assertEqual(
            alerts.plan_alert_transitions(
                TENANT_A, counters(api=8), LIMITS, state=valid, now=1)['state']['tenant_id'],
            TENANT_A)
        with self.assertRaises(alerts.UsageAlertStateError) as caught:
            alerts.plan_alert_transitions(
                TENANT_B, counters(api=8), LIMITS, state=valid, now=1)
        self.assertEqual(str(caught.exception), 'alert state tenant does not match')
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn(TENANT_B, str(caught.exception))

        invalid_states = [
            'not-a-mapping',
            {'tenant_id': TENANT_A, 'extra': 1},
            {'tenant_id': TENANT_A, 'period_key': 'bad period'},
            {'tenant_id': TENANT_A, 'period_key': 123},
            {'tenant_id': TENANT_A, 'metrics': 'not-a-mapping'},
            {'tenant_id': TENANT_A, 'metrics': {'unknown_metric': {}}},
            {'tenant_id': TENANT_A, 'metrics': {'api_calls': 'not-a-mapping'}},
            {'tenant_id': TENANT_A, 'metrics': {'api_calls': {'level': 'exceeded'}}},
            {'tenant_id': TENANT_A, 'metrics': {'api_calls': {'level': 'ok', 'extra': 1}}},
            {'tenant_id': TENANT_A, 'metrics': {
                'api_calls': {'level': 'ok', 'last_emitted_at': 'bad'}}},
            {'tenant_id': TENANT_A, 'metrics': {
                'api_calls': {'level': 'ok',
                              'last_emitted_at': {'warning': None, 'extra': 1}}}},
            {'tenant_id': TENANT_A, 'metrics': {
                'api_calls': {'level': 'ok',
                              'last_emitted_at': {'warning': True, 'critical': None}}}},
            {'tenant_id': TENANT_A, 'metrics': {
                'api_calls': {'level': 'ok',
                              'last_emitted_at': {'warning': math.inf, 'critical': None}}}},
            {'tenant_id': TENANT_A, 'metrics': {
                'api_calls': {'level': 'ok',
                              'last_emitted_at': {'warning': '0', 'critical': None}}}},
        ]
        for state in invalid_states:
            with self.assertRaises(alerts.UsageAlertStateError):
                alerts.plan_alert_transitions(
                    TENANT_A, counters(), LIMITS, state=state, now=1)

        for now in (None, True, False, '0', math.nan, math.inf, -1):
            with self.assertRaises(alerts.UsageAlertError):
                alerts.plan_alert_transitions(
                    TENANT_A, counters(), LIMITS, now=now)
        for cooldown in (None, True, '0', math.nan, math.inf, -1):
            with self.assertRaises(alerts.UsageAlertError):
                alerts.plan_alert_transitions(
                    TENANT_A, counters(), LIMITS, now=0, cooldown_seconds=cooldown)
        # Missing metric entries in otherwise valid state fall back safely.
        minimal = {'tenant_id': TENANT_A, 'period_key': None, 'metrics': {}}
        result = alerts.plan_alert_transitions(
            TENANT_A, counters(), LIMITS, state=minimal, now=0)
        self.assertEqual(result['state']['tenant_id'], TENANT_A)
        self.assertEqual(result['state']['metrics']['api_calls']['level'], 'ok')

    def test_pure_plan_tenant_isolation(self):
        result_a = alerts.plan_alert_transitions(
            TENANT_A, counters(api=10), LIMITS, now=0)
        result_b = alerts.plan_alert_transitions(
            TENANT_B, counters(api=10), LIMITS, now=0)
        self.assertEqual(result_a['tenant_id'], TENANT_A)
        self.assertEqual(result_b['tenant_id'], TENANT_B)
        self.assertTrue(all(item['tenant_id'] == TENANT_A for item in result_a['alerts']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B for item in result_b['alerts']))
        self.assertEqual(result_a['state']['tenant_id'], TENANT_A)
        self.assertEqual(result_b['state']['tenant_id'], TENANT_B)
        self.assertNotIn(TENANT_B, json.dumps(result_a, sort_keys=True))
        self.assertNotIn(TENANT_A, json.dumps(result_b, sort_keys=True))


class TrackerTests(unittest.TestCase):
    def test_tracker_tenant_isolation_dedupe_cooldown_and_reset(self):
        tracker = alerts.UsageAlertTracker()
        self.assertIsNone(tracker.state_for(TENANT_A))
        a0 = tracker.evaluate(TENANT_A, counters(api=8), LIMITS, now=0,
                              cooldown_seconds=60)
        b0 = tracker.evaluate(TENANT_B, counters(api=8), LIMITS, now=0,
                              cooldown_seconds=60)
        self.assertEqual([item['level'] for item in a0['alerts']], ['warning'])
        self.assertEqual([item['level'] for item in b0['alerts']], ['warning'])
        self.assertEqual(a0['alerts'][0]['tenant_id'], TENANT_A)
        self.assertEqual(b0['alerts'][0]['tenant_id'], TENANT_B)

        a1 = tracker.evaluate(TENANT_A, counters(api=8), LIMITS, now=1,
                              cooldown_seconds=60)
        self.assertEqual(a1['alerts'], [])
        self.assertEqual([item['reason'] for item in a1['suppressed']],
                         ['duplicate_active_state'])
        b1 = tracker.evaluate(TENANT_B, counters(api=10), LIMITS, now=1,
                              cooldown_seconds=60)
        self.assertEqual([item['level'] for item in b1['alerts']], ['critical'])
        self.assertEqual(b1['suppressed'], [])

        state_a = tracker.state_for(TENANT_A)
        state_b = tracker.state_for(TENANT_B)
        self.assertEqual(state_a['tenant_id'], TENANT_A)
        self.assertEqual(state_a['metrics']['api_calls']['level'], 'warning')
        self.assertEqual(state_b['tenant_id'], TENANT_B)
        self.assertEqual(state_b['metrics']['api_calls']['level'], 'critical')
        self.assertNotIn(TENANT_B, json.dumps(state_a, sort_keys=True))
        self.assertNotIn(TENANT_A, json.dumps(state_b, sort_keys=True))

        # Returned state is a defensive copy; mutating it does not change tracker.
        state_a['metrics']['api_calls']['level'] = 'critical'
        state_a['extra'] = True
        self.assertEqual(tracker.state_for(TENANT_A)['metrics']['api_calls']['level'],
                         'warning')
        self.assertNotIn('extra', tracker.state_for(TENANT_A))

        # Reset only tenant A; tenant B keeps its cooldown/dedupe state.
        self.assertTrue(tracker.reset(TENANT_A))
        self.assertFalse(tracker.reset(TENANT_A))
        self.assertIsNone(tracker.state_for(TENANT_A))
        self.assertEqual(tracker.state_for(TENANT_B), state_b)
        a2 = tracker.evaluate(TENANT_A, counters(api=8), LIMITS, now=2,
                              cooldown_seconds=60)
        self.assertEqual([item['level'] for item in a2['alerts']], ['warning'])
        b2 = tracker.evaluate(TENANT_B, counters(api=10), LIMITS, now=2,
                              cooldown_seconds=60)
        self.assertEqual(b2['alerts'], [])
        self.assertEqual([item['reason'] for item in b2['suppressed']],
                         ['duplicate_active_state'])

    def test_tracker_errors_do_not_corrupt_other_or_own_state(self):
        tracker = alerts.UsageAlertTracker()
        tracker.evaluate(TENANT_A, counters(api=8), LIMITS, now=0)
        tracker.evaluate(TENANT_B, counters(api=2), LIMITS, now=0)
        before_a = tracker.state_for(TENANT_A)
        before_b = tracker.state_for(TENANT_B)

        for bad_tenant in (None, 123, '', 'bad tenant SECRET', 'x' * 201):
            with self.assertRaises(alerts.UsageAlertError) as caught:
                tracker.evaluate(bad_tenant, counters(), LIMITS, now=1)
            self.assertNotIn('SECRET', str(caught.exception))
            with self.assertRaises(alerts.UsageAlertError):
                tracker.state_for(bad_tenant)
            with self.assertRaises(alerts.UsageAlertError):
                tracker.reset(bad_tenant)
        for kwargs in (
                {'usage': {'unknown_metric': 1}},
                {'usage': counters(api=-1)},
                {'now': None},
                {'now': math.nan},
                {'cooldown_seconds': -1},
                {'warning_percent': 0},
                {'critical_percent': 101},
                {'period_key': 'bad period'}):
            arguments = dict(tenant_id=TENANT_A, usage=counters(api=8),
                             limits=LIMITS, now=1)
            arguments.update(kwargs)
            with self.assertRaises(alerts.UsageAlertError):
                tracker.evaluate(
                    arguments.pop('tenant_id'), arguments.pop('usage'),
                    arguments.pop('limits'), **arguments)
            self.assertEqual(tracker.state_for(TENANT_A), before_a)
            self.assertEqual(tracker.state_for(TENANT_B), before_b)
        self.assertFalse(tracker.reset('ten_unknown'))

    def test_results_have_no_sending_or_pricing_fields_and_are_json_safe(self):
        tracker = alerts.UsageAlertTracker()
        result = tracker.evaluate(
            TENANT_A, counters(api=8, documents=10), LIMITS, now=0,
            cooldown_seconds=60, period_key='2026-12')
        self.assertEqual(set(result),
                         {'tenant_id', 'period_key', 'now', 'cooldown_seconds',
                          'evaluation', 'alerts', 'suppressed', 'state'})
        for record in result['alerts']:
            self.assertEqual(set(record),
                             {'kind', 'tenant_id', 'period_key', 'metric', 'level',
                              'used', 'limit', 'remaining'})
            for forbidden in ('sent', 'delivered', 'transport', 'webhook', 'email',
                              'network', 'price', 'cost', 'currency'):
                self.assertNotIn(forbidden, set(record))
        state = tracker.state_for(TENANT_A)
        dumped = json.dumps(state, sort_keys=True, allow_nan=False)
        self.assertEqual(json.loads(dumped), state)
        self.assertNotIn('sent', dumped.lower())
        self.assertNotIn('cost', dumped.lower())
        # Lifecycle: no sending performs no external side effect; state is local.
        self.assertEqual(state['metrics']['api_calls']['level'], 'warning')
        self.assertEqual(state['metrics']['documents']['level'], 'critical')


if __name__ == '__main__':
    unittest.main()

"""A337 deterministic synthetic tests for the pilot quota policy registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/resource/limit/window/count fixtures only. No real
usage is recorded, no traffic is enforced, no pricing or customer commitments
exist, and no network/provider/deployment/email calls are made.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_quota_policy import (
    HISTORY_ACTIONS,
    HISTORY_TABLE,
    MAX_QUOTA_LIMIT,
    MAX_USAGE_COUNT,
    POLICIES_TABLE,
    POLICY_ID_PATTERN,
    QUOTA_RESULTS,
    QuotaPolicyError,
    QuotaPolicyNotFoundError,
    QuotaPolicyStorageError,
    QuotaPolicyValidationError,
    RESOURCE_NAME_PATTERN,
    SUPPORTED_WINDOWS,
    PilotQuotaPolicyRegistry,
    evaluate_quota_usage,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a337_alpha'
TENANT_B = 'ten_a337_bravo'
TENANT_C = 'ten_a337_charlie'
POLICY_ID_ONE = 'qpl_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A337-SECRET-4d92'
POLICY_RE = re.compile(POLICY_ID_PATTERN)
POLICY_KEYS = {
    'policy_id', 'tenant_id', 'resource_name', 'limit', 'window', 'revision',
    'created_at', 'created_by', 'updated_at', 'updated_by',
}
HISTORY_KEYS = {
    'history_id', 'tenant_id', 'policy_id', 'resource_name', 'action',
    'revision', 'previous_limit', 'previous_window', 'new_limit',
    'new_window', 'actor', 'changed_at',
}
EVALUATION_KEYS = {
    'limit', 'used', 'remaining', 'warning_percent', 'result',
    'within_limit', 'is_near_limit', 'is_exceeded',
}
CHECK_KEYS = EVALUATION_KEYS | {
    'tenant_id', 'resource_name', 'policy_id', 'policy_revision', 'window',
    'checked_at',
}


class QuotaPolicyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'quota_policies.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'qpl_%024x' % self._sequence

        self.registry = PilotQuotaPolicyRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def set_policy(self, resource='api_calls', *, tenant=TENANT_A, limit=100,
                   window='day', actor='tenant-admin-actor'):
        return self.registry.set_policy(
            tenant, resource, limit=limit, window=window, actor=actor)

    def check(self, resource='api_calls', used=0, *, tenant=TENANT_A,
              warning_percent=80):
        return self.registry.check_usage(
            tenant, resource, used, warning_percent=warning_percent)


class QuotaPolicyLifecycleTests(QuotaPolicyBase):
    def test_create_update_noop_history_clock_and_exact_fields(self):
        created = self.set_policy()
        self.assertEqual(set(created), {'policy', 'changed', 'history'})
        self.assertIs(created['changed'], True)
        policy = created['policy']
        self.assertEqual(set(policy), POLICY_KEYS)
        self.assertRegex(policy['policy_id'], POLICY_RE)
        self.assertEqual(policy['policy_id'], POLICY_ID_ONE)
        self.assertEqual(policy['tenant_id'], TENANT_A)
        self.assertEqual(policy['resource_name'], 'api_calls')
        self.assertEqual(policy['limit'], 100)
        self.assertEqual(policy['window'], 'day')
        self.assertEqual(policy['revision'], 1)
        self.assertEqual(policy['created_at'], T0)
        self.assertEqual(policy['created_by'], 'tenant-admin-actor')
        self.assertEqual(policy['updated_at'], T0)
        self.assertEqual(policy['updated_by'], 'tenant-admin-actor')
        history = created['history']
        self.assertEqual(set(history), HISTORY_KEYS)
        self.assertEqual(history['history_id'], 1)
        self.assertEqual(history['tenant_id'], TENANT_A)
        self.assertEqual(history['policy_id'], POLICY_ID_ONE)
        self.assertEqual(history['resource_name'], 'api_calls')
        self.assertEqual(history['action'], 'created')
        self.assertEqual(history['revision'], 1)
        self.assertIsNone(history['previous_limit'])
        self.assertIsNone(history['previous_window'])
        self.assertEqual(history['new_limit'], 100)
        self.assertEqual(history['new_window'], 'day')
        self.assertEqual(history['actor'], 'tenant-admin-actor')
        self.assertEqual(history['changed_at'], T0)
        for forbidden in ('price', 'currency', 'cost', 'billing', 'commitment',
                          'tier', 'customer', 'secret', 'password', 'token'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_policy(TENANT_A, 'api_calls'), policy)
        self.assertEqual(self.registry.list_policies(TENANT_A),
                         {'items': [policy], 'count': 1})
        self.assertEqual(self.registry.list_history(TENANT_A),
                         {'items': [history], 'count': 1})
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'quota_policies.sqlite3'})

        # Exact same limit/window: idempotent no-op, no history/timestamp churn.
        repeat = self.set_policy(actor='different-actor')
        self.assertIs(repeat['changed'], False)
        self.assertIsNone(repeat['history'])
        self.assertEqual(repeat['policy'], policy)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 1)

        self.advance(100)
        updated = self.set_policy(limit=150, window='month',
                                  actor='tenant-admin-updater')
        self.assertIs(updated['changed'], True)
        policy2 = updated['policy']
        self.assertEqual(policy2['policy_id'], POLICY_ID_ONE)
        self.assertEqual(policy2['limit'], 150)
        self.assertEqual(policy2['window'], 'month')
        self.assertEqual(policy2['revision'], 2)
        self.assertEqual(policy2['created_at'], T0)
        self.assertEqual(policy2['created_by'], 'tenant-admin-actor')
        self.assertEqual(policy2['updated_at'], T0 + 100)
        self.assertEqual(policy2['updated_by'], 'tenant-admin-updater')
        history2 = updated['history']
        self.assertEqual(history2['history_id'], 2)
        self.assertEqual(history2['policy_id'], POLICY_ID_ONE)
        self.assertEqual(history2['action'], 'updated')
        self.assertEqual(history2['revision'], 2)
        self.assertEqual(history2['previous_limit'], 100)
        self.assertEqual(history2['previous_window'], 'day')
        self.assertEqual(history2['new_limit'], 150)
        self.assertEqual(history2['new_window'], 'month')
        self.assertEqual(history2['actor'], 'tenant-admin-updater')
        self.assertEqual(history2['changed_at'], T0 + 100)
        self.assertEqual(self.registry.get_policy(TENANT_A, 'api_calls'),
                         policy2)

        self.advance(50)
        window_only = self.set_policy(
            limit=150, window='week', actor='tenant-admin-window-changer')
        self.assertIs(window_only['changed'], True)
        policy3 = window_only['policy']
        self.assertEqual(policy3['revision'], 3)
        self.assertEqual(policy3['limit'], 150)
        self.assertEqual(policy3['window'], 'week')
        self.assertEqual(policy3['updated_at'], T0 + 150)
        self.assertEqual(policy3['updated_by'], 'tenant-admin-window-changer')
        history3 = window_only['history']
        self.assertEqual(history3['previous_limit'], 150)
        self.assertEqual(history3['previous_window'], 'month')
        self.assertEqual(history3['new_limit'], 150)
        self.assertEqual(history3['new_window'], 'week')
        self.assertEqual(history3['revision'], 3)

        repeat_window = self.set_policy(
            limit=150, window='week', actor='another-actor')
        self.assertIs(repeat_window['changed'], False)
        self.assertIsNone(repeat_window['history'])
        self.assertEqual(repeat_window['policy'], policy3)
        history_all = self.registry.list_history(TENANT_A)
        self.assertEqual(history_all['count'], 3)
        self.assertEqual([item['action'] for item in history_all['items']],
                         ['created', 'updated', 'updated'])
        self.assertEqual([item['revision'] for item in history_all['items']],
                         [1, 2, 3])

        # Zero-limit policy is allowed as an explicit configurable example and
        # uses the next deterministic id; list order is resource_name ascending.
        blocked = self.set_policy('blocked_resource', limit=0, window='hour',
                                  actor='tenant-admin-actor')
        self.assertIs(blocked['changed'], True)
        self.assertEqual(blocked['policy']['policy_id'],
                         'qpl_' + '0' * 23 + '2')
        self.assertEqual(blocked['policy']['limit'], 0)
        self.assertEqual(blocked['policy']['window'], 'hour')
        self.assertEqual(blocked['history']['action'], 'created')
        self.assertIsNone(blocked['history']['previous_limit'])
        listing = self.registry.list_policies(TENANT_A)
        self.assertEqual(
            [item['resource_name'] for item in listing['items']],
            ['api_calls', 'blocked_resource'])
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 4)
        self.assertEqual(set(SUPPORTED_WINDOWS),
                         {'hour', 'day', 'week', 'month'})
        self.assertEqual(set(QUOTA_RESULTS),
                         {'allowed', 'near_limit', 'exceeded'})
        self.assertEqual(set(HISTORY_ACTIONS), {'created', 'updated'})
        self.assertTrue(re.fullmatch(RESOURCE_NAME_PATTERN, 'api_calls'))

    def test_check_usage_allowed_near_limit_exceeded_boundaries_and_clock(self):
        pure = evaluate_quota_usage(100, 0)
        self.assertEqual(set(pure), EVALUATION_KEYS)
        self.assertEqual(pure['result'], 'allowed')
        self.assertEqual(pure['remaining'], 100)
        self.assertIs(pure['within_limit'], True)
        self.assertIs(pure['is_near_limit'], False)
        self.assertIs(pure['is_exceeded'], False)
        self.assertEqual(pure['warning_percent'], 80)
        cases = [
            (100, 0, 80, 'allowed', 100, True),
            (100, 79, 80, 'allowed', 21, True),
            (100, 80, 80, 'near_limit', 20, True),
            (100, 99, 80, 'near_limit', 1, True),
            (100, 100, 80, 'exceeded', 0, False),
            (100, 150, 80, 'exceeded', 0, False),
            (100, 49, 50, 'allowed', 51, True),
            (100, 50, 50, 'near_limit', 50, True),
            (100, 99, 100, 'allowed', 1, True),
            (100, 100, 100, 'exceeded', 0, False),
            (100, 0, 1, 'allowed', 100, True),
            (100, 1, 1, 'near_limit', 99, True),
            (1, 0, 80, 'allowed', 1, True),
            (1, 1, 80, 'exceeded', 0, False),
            (0, 0, 80, 'exceeded', 0, False),
            (0, 5, 80, 'exceeded', 0, False),
        ]
        for limit, used, warning, expected, remaining, within in cases:
            result = evaluate_quota_usage(
                limit, used, warning_percent=warning)
            self.assertEqual(result['result'], expected,
                             (limit, used, warning))
            self.assertEqual(result['remaining'], remaining,
                             (limit, used, warning))
            self.assertIs(result['within_limit'], within,
                          (limit, used, warning))
            self.assertIs(result['is_near_limit'], expected == 'near_limit')
            self.assertIs(result['is_exceeded'], expected == 'exceeded')

        self.set_policy(limit=100, window='day')
        checked = self.check(used=0)
        self.assertEqual(set(checked), CHECK_KEYS)
        self.assertIsInstance(checked['policy_id'], str)
        self.assertEqual(checked['policy_revision'], 1)
        self.assertEqual(checked['tenant_id'], TENANT_A)
        self.assertEqual(checked['resource_name'], 'api_calls')
        self.assertEqual(checked['limit'], 100)
        self.assertEqual(checked['window'], 'day')
        self.assertEqual(checked['used'], 0)
        self.assertEqual(checked['remaining'], 100)
        self.assertEqual(checked['result'], 'allowed')
        self.assertIs(checked['within_limit'], True)
        self.assertIs(checked['is_near_limit'], False)
        self.assertIs(checked['is_exceeded'], False)
        self.assertEqual(checked['checked_at'], T0)
        self.assertEqual(self.check(used=79)['result'], 'allowed')
        self.assertEqual(self.check(used=80)['result'], 'near_limit')
        self.assertEqual(self.check(used=100)['result'], 'exceeded')
        self.assertEqual(self.check(used=150)['remaining'], 0)
        self.assertEqual(self.check(used=50, warning_percent=50)['result'],
                         'near_limit')
        self.assertEqual(self.check(used=99, warning_percent=100)['result'],
                         'allowed')
        self.advance(25)
        later = self.check(used=80)
        self.assertEqual(later['checked_at'], T0 + 25)
        self.assertEqual(later['result'], 'near_limit')
        self.assertEqual(later['policy_revision'], 1)

        # Read-only checks: no extra tables/usage storage/rows/history/files.
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_policies(TENANT_A)['count'], 1)
        with sqlite3.connect(self.path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")}
        self.assertEqual(tables, {POLICIES_TABLE, HISTORY_TABLE})
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'quota_policies.sqlite3'})

        update = self.set_policy(limit=50, window='month',
                                 actor='tenant-admin-updater')
        self.assertEqual(update['policy']['revision'], 2)
        self.assertEqual(self.check(used=39)['result'], 'allowed')
        self.assertEqual(self.check(used=40)['result'], 'near_limit')
        self.assertEqual(self.check(used=50)['result'], 'exceeded')
        self.assertEqual(self.check(used=40)['policy_revision'], 2)
        self.assertEqual(self.check(used=40)['window'], 'month')
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 2)

        self.set_policy('blocked_resource', limit=0, window='hour')
        blocked = self.check('blocked_resource', used=0)
        self.assertEqual(blocked['result'], 'exceeded')
        self.assertEqual(blocked['remaining'], 0)
        self.assertIs(blocked['within_limit'], False)
        self.assertIs(blocked['is_exceeded'], True)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 3)

        missing = 'synthetic_missing_resource'
        for tenant, resource in ((TENANT_A, missing), (TENANT_B, 'api_calls')):
            with self.assertRaises(QuotaPolicyNotFoundError) as caught:
                self.registry.check_usage(tenant, resource, 0)
            message = str(caught.exception)
            self.assertEqual(message, 'Quota policy not found')
            self.assertNotIn(tenant, message)
            self.assertNotIn(resource, message)
            self.assertNotIn(SECRET_SENTINEL, message)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 3)

    def test_tenant_isolation_same_resource_and_policy_ids_independent(self):
        policy_a = self.set_policy(
            tenant=TENANT_A, resource='api_calls', limit=100, window='day',
            actor='a-actor')['policy']
        policy_b = self.set_policy(
            tenant=TENANT_B, resource='api_calls', limit=50, window='month',
            actor='b-actor')['policy']
        self.assertNotEqual(policy_a['policy_id'], policy_b['policy_id'])
        self.assertEqual(self.registry.get_policy(TENANT_A, 'api_calls'),
                         policy_a)
        self.assertEqual(self.registry.get_policy(TENANT_B, 'api_calls'),
                         policy_b)
        self.assertIsNone(self.registry.get_policy(TENANT_A, 'missing_only'))
        check_a = self.check('api_calls', used=60, tenant=TENANT_A)
        check_b = self.check('api_calls', used=40, tenant=TENANT_B)
        self.assertEqual(check_a['limit'], 100)
        self.assertEqual(check_a['window'], 'day')
        self.assertEqual(check_a['result'], 'allowed')
        self.assertEqual(check_b['limit'], 50)
        self.assertEqual(check_b['window'], 'month')
        self.assertEqual(check_b['result'], 'near_limit')
        self.assertEqual(self.check('api_calls', used=10,
                                    tenant=TENANT_B)['result'], 'allowed')
        self.assertEqual(self.check('api_calls', used=90,
                                    tenant=TENANT_A)['result'], 'near_limit')

        # Updating tenant A policy never touches tenant B policy/history.
        updated_a = self.set_policy(
            tenant=TENANT_A, resource='api_calls', limit=200, window='week',
            actor='a-updater')
        self.assertIs(updated_a['changed'], True)
        self.assertEqual(updated_a['policy']['revision'], 2)
        self.assertEqual(self.registry.get_policy(TENANT_B, 'api_calls'),
                         policy_b)
        self.assertEqual(self.registry.list_policies(TENANT_B)['items'],
                         [policy_b])
        self.assertEqual(
            [item['action'] for item in self.registry.list_history(
                TENANT_A)['items']],
            ['created', 'updated'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_history(
                TENANT_B)['items']],
            ['created'])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_B
            for item in self.registry.list_history(TENANT_B)['items']))
        self.assertEqual(self.check('api_calls', used=40,
                                    tenant=TENANT_B)['result'], 'near_limit')
        self.assertEqual(self.check('api_calls', used=150,
                                    tenant=TENANT_A)['result'], 'allowed')
        self.assertEqual(self.check('api_calls', used=150,
                                    tenant=TENANT_A)['policy_revision'], 2)

        # Resource that exists only for A is invisible/missing for B.
        only_a = self.set_policy(
            tenant=TENANT_A, resource='synthetic_only_a', limit=10,
            window='week', actor='a-actor')['policy']
        self.assertIsNone(self.registry.get_policy(TENANT_B, 'synthetic_only_a'))
        self.assertEqual(
            [item['resource_name'] for item in self.registry.list_policies(
                TENANT_B)['items']], ['api_calls'])
        with self.assertRaises(QuotaPolicyNotFoundError) as caught:
            self.check('synthetic_only_a', used=0, tenant=TENANT_B)
        self.assertEqual(str(caught.exception), 'Quota policy not found')
        self.assertNotIn('synthetic_only_a', str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn(TENANT_B, str(caught.exception))
        # B may independently create the same resource name with its own policy.
        only_b = self.set_policy(
            tenant=TENANT_B, resource='synthetic_only_a', limit=5,
            window='hour', actor='b-actor')['policy']
        self.assertNotEqual(only_a['policy_id'], only_b['policy_id'])
        self.assertEqual(self.registry.get_policy(TENANT_A, 'synthetic_only_a'),
                         only_a)
        self.assertEqual(self.registry.get_policy(TENANT_B, 'synthetic_only_a'),
                         only_b)
        self.assertEqual(self.check('synthetic_only_a', used=5,
                                    tenant=TENANT_B)['result'], 'exceeded')
        self.assertEqual(self.check('synthetic_only_a', used=5,
                                    tenant=TENANT_A)['result'], 'allowed')
        self.assertEqual(
            [item['action'] for item in self.registry.list_history(
                TENANT_A, resource_name='synthetic_only_a')['items']],
            ['created'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_history(
                TENANT_B, resource_name='synthetic_only_a')['items']],
            ['created'])

        # Same generated policy_id may exist independently per tenant.
        fixed_id = 'qpl_' + 'c' * 24
        shared = PilotQuotaPolicyRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.set_policy(
            TENANT_A, 'shared_units', limit=30, window='day',
            actor='shared-a-actor')
        shared_b = shared.set_policy(
            TENANT_B, 'shared_units', limit=12, window='month',
            actor='shared-b-actor')
        self.assertEqual(shared_a['policy']['policy_id'], fixed_id)
        self.assertEqual(shared_b['policy']['policy_id'], fixed_id)
        shared.set_policy(
            TENANT_A, 'shared_units', limit=35, window='week',
            actor='shared-a-updater')
        self.assertEqual(
            shared.get_policy(TENANT_A, 'shared_units')['limit'], 35)
        self.assertEqual(
            shared.get_policy(TENANT_A, 'shared_units')['window'], 'week')
        self.assertEqual(
            shared.get_policy(TENANT_A, 'shared_units')['revision'], 2)
        self.assertEqual(
            shared.get_policy(TENANT_B, 'shared_units')['limit'], 12)
        self.assertEqual(
            shared.get_policy(TENANT_B, 'shared_units')['window'], 'month')
        self.assertEqual(
            shared.get_policy(TENANT_B, 'shared_units')['revision'], 1)
        shared_history_a = shared.list_history(
            TENANT_A, resource_name='shared_units')['items']
        shared_history_b = shared.list_history(
            TENANT_B, resource_name='shared_units')['items']
        self.assertEqual([item['action'] for item in shared_history_a],
                         ['created', 'updated'])
        self.assertEqual([item['action'] for item in shared_history_b],
                         ['created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared_history_a))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared_history_b))
        self.assertEqual(shared.get_policy(TENANT_A, 'api_calls'),
                         updated_a['policy'])
        self.assertEqual(shared.get_policy(TENANT_B, 'api_calls'), policy_b)

    def test_list_filters_pagination_ordering_and_validation(self):
        zeta = self.set_policy('zeta_resource', limit=10, window='day')
        self.advance(1)
        alpha = self.set_policy('alpha_resource', limit=20, window='month')
        self.advance(1)
        middle = self.set_policy('middle_resource', limit=30, window='day')
        self.advance(1)
        alpha_updated = self.set_policy('alpha_resource', limit=25,
                                        window='week', actor='updater')
        self.advance(1)
        self.set_policy('beta_resource', tenant=TENANT_B, limit=1,
                        window='hour', actor='b-actor')
        policies = self.registry.list_policies(TENANT_A)
        self.assertEqual(policies['count'], 3)
        self.assertEqual([item['resource_name'] for item in policies['items']],
                         ['alpha_resource', 'middle_resource', 'zeta_resource'])
        self.assertEqual(policies['items'][0], alpha_updated['policy'])
        self.assertEqual(policies['items'][1]['resource_name'], 'middle_resource')
        self.assertEqual(policies['items'][2]['resource_name'], 'zeta_resource')
        self.assertEqual(
            [item['resource_name'] for item in self.registry.list_policies(
                TENANT_A, window='day')['items']],
            ['middle_resource', 'zeta_resource'])
        self.assertEqual(
            [item['resource_name'] for item in self.registry.list_policies(
                TENANT_A, window='week')['items']],
            ['alpha_resource'])
        self.assertEqual(self.registry.list_policies(TENANT_A,
                                                     window='month')['count'], 0)
        self.assertEqual(self.registry.list_policies(TENANT_A,
                                                     window='hour')['count'], 0)
        page = self.registry.list_policies(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['resource_name'], 'middle_resource')
        tail = self.registry.list_policies(TENANT_A, limit=2, offset=2)
        self.assertEqual(tail['count'], 1)
        self.assertEqual(tail['items'][0]['resource_name'], 'zeta_resource')
        self.assertEqual(self.registry.list_policies(TENANT_A,
                                                     offset=10)['count'], 0)
        self.assertEqual(self.registry.list_policies(TENANT_A,
                                                     limit=500)['count'], 3)
        self.assertEqual(self.registry.list_policies(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_policies(TENANT_B)['count'], 1)

        history = self.registry.list_history(TENANT_A)
        self.assertEqual(history['count'], 4)
        self.assertEqual([item['action'] for item in history['items']],
                         ['created', 'created', 'created', 'updated'])
        self.assertEqual([item['resource_name'] for item in history['items']],
                         ['zeta_resource', 'alpha_resource',
                          'middle_resource', 'alpha_resource'])
        self.assertEqual([item['revision'] for item in history['items']],
                         [1, 1, 1, 2])
        self.assertEqual(
            [item['action'] for item in self.registry.list_history(
                TENANT_A, resource_name='alpha_resource')['items']],
            ['created', 'updated'])
        self.assertEqual(
            self.registry.list_history(
                TENANT_A, resource_name='missing_resource')['count'], 0)
        history_page = self.registry.list_history(TENANT_A, limit=2, offset=1)
        self.assertEqual(history_page['count'], 2)
        self.assertEqual([item['resource_name']
                          for item in history_page['items']],
                         ['alpha_resource', 'middle_resource'])
        history_tail = self.registry.list_history(TENANT_A, limit=2, offset=3)
        self.assertEqual(history_tail['count'], 1)
        self.assertEqual(history_tail['items'][0]['action'], 'updated')
        self.assertEqual(self.registry.list_history(TENANT_A,
                                                    offset=10)['count'], 0)
        self.assertEqual(self.registry.list_history(TENANT_A,
                                                    limit=500)['count'], 4)
        self.assertEqual(self.registry.list_history(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_B)['count'], 1)

        for bad in (
                {'window': 'year'}, {'window': SECRET_SENTINEL},
                {'window': True}, {'window': 1}, {'limit': 0},
                {'limit': 501}, {'limit': True}, {'limit': '1'},
                {'offset': -1}, {'offset': 100001}, {'offset': False}):
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.list_policies(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (
                {'resource_name': ''}, {'resource_name': 'Bad Name'},
                {'resource_name': SECRET_SENTINEL},
                {'resource_name': SECRET_SENTINEL + ' '},
                {'resource_name': 123}, {'resource_name': True},
                {'resource_name': 'x' * 65},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                {'offset': False}):
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.list_history(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_policies(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 4)
        self.assertEqual(zeta['policy']['resource_name'], 'zeta_resource')
        self.assertEqual(alpha['policy']['resource_name'], 'alpha_resource')
        self.assertEqual(middle['policy']['resource_name'], 'middle_resource')


class QuotaPolicyValidationAndDurabilityTests(QuotaPolicyBase):
    def test_validation_clear_errors_secret_free_no_secret_storage_and_unknown_kwargs(self):
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.set_policy(
                    bad, 'api_calls', limit=100, window='day', actor='actor')
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_resources = (
            None, '', 123, 'Api_Calls', 'api calls', 'bad\n' + SECRET_SENTINEL,
            'x' * 65, SECRET_SENTINEL, '1abc', 'api/calls', 'api calls' + SECRET_SENTINEL)
        for bad in bad_resources:
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.set_policy(
                    TENANT_A, bad, limit=100, window='day', actor='actor')
            self.assertEqual(str(caught.exception), 'resource_name is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_limits = (-1, True, False, 1.5, '60', MAX_QUOTA_LIMIT + 1, None,
                      SECRET_SENTINEL)
        for bad in bad_limits:
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.set_policy(
                    TENANT_A, 'api_calls', limit=bad, window='day',
                    actor='actor')
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 0 to %d' % MAX_QUOTA_LIMIT)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_windows = ('year', 'DAY', None, True, 1, SECRET_SENTINEL)
        for bad in bad_windows:
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.set_policy(
                    TENANT_A, 'api_calls', limit=100, window=bad, actor='actor')
            self.assertEqual(
                str(caught.exception),
                'window must be one of: hour, day, week, month')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = ('', '   ', 123, 'bad\n' + SECRET_SENTINEL,
                      'y' * 255, SECRET_SENTINEL + ' ')
        for bad in bad_actors:
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.set_policy(
                    TENANT_A, 'api_calls', limit=100, window='day', actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_policies(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.set_policy()
        valid_policy = created['policy']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_policy(bad_tenant, 'api_calls'),
                    lambda: self.registry.list_policies(bad_tenant),
                    lambda: self.registry.list_history(bad_tenant),
                    lambda: self.check('api_calls', 0, tenant=bad_tenant)):
                with self.assertRaises(QuotaPolicyValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_resource in bad_resources:
            for operation in (
                    lambda: self.registry.get_policy(TENANT_A, bad_resource),
                    lambda: self.check(bad_resource, 0),
                    lambda: self.registry.set_policy(
                        TENANT_A, bad_resource, limit=1, window='day',
                        actor='actor')):
                with self.assertRaises(QuotaPolicyValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'resource_name is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        for bad_used in (-1, True, False, 1.5, '0', MAX_USAGE_COUNT + 1, None,
                         SECRET_SENTINEL):
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.check_usage(
                    TENANT_A, 'api_calls', bad_used)
            self.assertEqual(
                str(caught.exception),
                'used must be an integer from 0 to %d' % MAX_USAGE_COUNT)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_warning in (0, 101, True, False, 50.0, '80', None,
                            SECRET_SENTINEL):
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                self.registry.check_usage(
                    TENANT_A, 'api_calls', 0, warning_percent=bad_warning)
            self.assertEqual(
                str(caught.exception),
                'warning_percent must be an integer from 1 to 100')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_call in (
                lambda: evaluate_quota_usage(-1, 0),
                lambda: evaluate_quota_usage(True, 0),
                lambda: evaluate_quota_usage(10, -1),
                lambda: evaluate_quota_usage(10, True),
                lambda: evaluate_quota_usage(10, 0, warning_percent=0),
                lambda: evaluate_quota_usage(10, 0, warning_percent=101),
                lambda: evaluate_quota_usage(10, 0, warning_percent=True),
                lambda: evaluate_quota_usage(
                    10, 0, warning_percent=SECRET_SENTINEL)):
            with self.assertRaises(QuotaPolicyValidationError) as caught:
                bad_call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.set_policy(
                TENANT_A, 'api_calls', limit=1, window='day', actor='actor',
                secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.get_policy(TENANT_A, 'api_calls', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_policies(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_history(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.check_usage(
                TENANT_A, 'api_calls', 0, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            evaluate_quota_usage(10, 0, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_policy(TENANT_A, 'api_calls'),
                         valid_policy)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 1)

        with sqlite3.connect(self.path) as db:
            policy_columns = [row[1] for row in db.execute(
                'PRAGMA table_info(' + POLICIES_TABLE + ')')]
            history_columns = [row[1] for row in db.execute(
                'PRAGMA table_info(' + HISTORY_TABLE + ')')]
            policy_rows = db.execute(
                'SELECT * FROM ' + POLICIES_TABLE).fetchall()
            history_rows = db.execute(
                'SELECT * FROM ' + HISTORY_TABLE).fetchall()
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'commitment',
            'customer', 'tier')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in policy_columns))
            self.assertFalse(any(forbidden in column.lower()
                                 for column in history_columns))
        raw = (json.dumps(policy_rows) + json.dumps(history_rows)).lower()
        for marker in (SECRET_SENTINEL.lower(), 'password', 'token', 'cookie',
                       'credential', 'price', 'currency', 'billing'):
            self.assertNotIn(marker, raw)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 1)

    def test_bad_clock_id_generator_duplicate_closed_memory_and_storage(self):
        with self.assertRaises(QuotaPolicyValidationError) as caught:
            PilotQuotaPolicyRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(QuotaPolicyValidationError) as caught:
            PilotQuotaPolicyRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotQuotaPolicyRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.set_policy(
                        TENANT_A, 'api_calls', limit=10, window='day',
                        actor='actor'),
                    lambda: store.check_usage(TENANT_A, 'api_calls', 0)):
                with self.assertRaises(QuotaPolicyError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Quota policy clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotQuotaPolicyRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(QuotaPolicyError) as caught:
            raising_store.set_policy(
                TENANT_A, 'api_calls', limit=10, window='day', actor='actor')
        self.assertEqual(str(caught.exception),
                         'Quota policy clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_policies(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'qpl_short',
            lambda: 'QPL_' + 'a' * 24,
            lambda: 'qpl_' + 'g' * 24,
            lambda: 'qpl_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotQuotaPolicyRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(QuotaPolicyError) as caught:
                store.set_policy(
                    TENANT_A, 'api_calls', limit=10, window='day',
                    actor='actor')
            self.assertEqual(str(caught.exception),
                             'Quota policy id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotQuotaPolicyRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(QuotaPolicyError) as caught:
            raising_gen_store.set_policy(
                TENANT_A, 'api_calls', limit=10, window='day', actor='actor')
        self.assertEqual(str(caught.exception),
                         'Quota policy id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotQuotaPolicyRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'qpl_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.set_policy(
            TENANT_A, 'first_resource', limit=10, window='day', actor='actor')
        self.assertEqual(first['policy']['policy_id'], 'qpl_' + 'a' * 24)
        with self.assertRaises(QuotaPolicyStorageError) as caught:
            duplicate.set_policy(
                TENANT_A, 'second_resource', limit=10, window='day',
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Could not allocate quota policy id')
        self.assertEqual(duplicate.list_policies(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_history(TENANT_A)['count'], 1)
        # Updating an existing policy never allocates a new id.
        updated = duplicate.set_policy(
            TENANT_A, 'first_resource', limit=20, window='month', actor='updater')
        self.assertIs(updated['changed'], True)
        self.assertEqual(updated['policy']['policy_id'], 'qpl_' + 'a' * 24)
        self.assertEqual(updated['policy']['revision'], 2)
        self.assertEqual(duplicate.list_history(TENANT_A)['count'], 2)

        closed = PilotQuotaPolicyRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.list_policies(TENANT_A),
                lambda: closed.list_history(TENANT_A),
                lambda: closed.get_policy(TENANT_A, 'first_resource'),
                lambda: closed.set_policy(
                    TENANT_A, 'first_resource', limit=10, window='day',
                    actor='actor'),
                lambda: closed.check_usage(TENANT_A, 'first_resource', 0)):
            with self.assertRaises(QuotaPolicyStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Quota policy storage unavailable')

        with PilotQuotaPolicyRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'qpl_' + 'b' * 24) as memory_store:
            stored = memory_store.set_policy(
                TENANT_A, 'memory_resource', limit=5, window='hour',
                actor='memory-actor')
            self.assertEqual(stored['policy']['policy_id'], 'qpl_' + 'b' * 24)
            self.assertEqual(memory_store.get_policy(
                TENANT_A, 'memory_resource'), stored['policy'])
            self.assertEqual(
                memory_store.check_usage(TENANT_A, 'memory_resource', 4)['result'],
                'near_limit')
            self.assertEqual(
                memory_store.list_history(TENANT_A)['count'], 1)
        with self.assertRaises(QuotaPolicyStorageError):
            memory_store.list_policies(TENANT_A)

    def test_persistence_reopen_permissions_append_only_history_and_restart_isolation(self):
        created_a = self.set_policy(
            tenant=TENANT_A, resource='api_calls', limit=100, window='day',
            actor='a-actor')
        updated_a = self.set_policy(
            tenant=TENANT_A, resource='api_calls', limit=150, window='month',
            actor='a-updater')
        created_b = self.set_policy(
            tenant=TENANT_B, resource='api_calls', limit=60, window='day',
            actor='b-actor')
        policy_a = updated_a['policy']
        policy_b = created_b['policy']
        history_a = self.registry.list_history(TENANT_A)
        history_b = self.registry.list_history(TENANT_B)
        self.assertEqual(history_a['count'], 2)
        self.assertEqual(history_b['count'], 1)
        self.registry.close()

        self.advance(120)
        reopened = PilotQuotaPolicyRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'qpl_' + 'b' * 24)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_policy(TENANT_A, 'api_calls'), policy_a)
        self.assertEqual(reopened.get_policy(TENANT_B, 'api_calls'), policy_b)
        self.assertEqual(reopened.list_history(TENANT_A), history_a)
        self.assertEqual(reopened.list_history(TENANT_B), history_b)
        checked = reopened.check_usage(TENANT_A, 'api_calls', 120)
        self.assertEqual(checked['checked_at'], T0 + 120)
        self.assertEqual(checked['policy_revision'], 2)
        self.assertEqual(checked['limit'], 150)
        self.assertEqual(checked['window'], 'month')
        self.assertEqual(checked['result'], 'near_limit')
        self.assertEqual(checked['remaining'], 30)
        self.assertEqual(reopened.check_usage(
            TENANT_B, 'api_calls', 60)['result'], 'exceeded')
        self.assertEqual(reopened.list_policies(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(reopened.list_history(TENANT_C),
                         {'items': [], 'count': 0})

        fresh = reopened.set_policy(
            TENANT_A, 'new_resource', limit=10, window='hour',
            actor='fresh-actor')
        self.assertEqual(fresh['policy']['policy_id'], 'qpl_' + 'b' * 24)
        self.assertEqual(fresh['policy']['revision'], 1)
        self.assertEqual(reopened.list_policies(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_history(TENANT_A)['count'], 3)
        self.assertEqual(reopened.list_policies(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_history(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_history(TENANT_A)['items'][0],
                         created_a['history'])
        self.assertEqual(reopened.list_history(TENANT_B)['items'][0],
                         created_b['history'])
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_tamper = reopened.list_history(TENANT_A)
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE " + HISTORY_TABLE + " SET actor='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + HISTORY_TABLE)
        self.assertEqual(reopened.list_history(TENANT_A), before_tamper)
        self.assertEqual(reopened.get_policy(TENANT_A, 'api_calls'), policy_a)
        reopened.close()
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'quota_policies.sqlite3'})
        self.assertEqual(set(SUPPORTED_WINDOWS),
                         {'hour', 'day', 'week', 'month'})
        self.assertEqual(MAX_QUOTA_LIMIT, 1_000_000_000_000)
        self.assertEqual(MAX_USAGE_COUNT, 1_000_000_000_000)


if __name__ == '__main__':
    unittest.main()

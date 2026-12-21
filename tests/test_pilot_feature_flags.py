"""A314 tenant feature-flag / pilot configuration backend tests (synthetic only).

Covers per-tenant defaults/overrides, allowlist and strict boolean validation,
deterministic evaluation, unknown-flag fail-closed behavior, idempotent
set/clear/reset, tenant isolation, change audit entries with no secret values
and append-only triggers, private persistence/reopen and concurrency. No
network, real credentials, deployment or package installs.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_feature_flags import (
    AUDIT_ACTIONS, DEFAULT_FLAG_DEFAULTS, FLAG_NAME_PATTERN, FeatureFlagError,
    FeatureFlagStore, FeatureFlags, REDACTED, UnknownFlagError,
)

FIXED_NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
DEFINITIONS = {
    'feedback_enabled': True,
    'document_uploads': False,
    'export_bundle': False,
    'api_keys': False,
}
SECRET_ACTOR = (
    'synthetic operator password=SYNTHETIC-A314-SECRET-77 '
    'token=SYNTHETIC-A314-TOKEN-88'
)
AUDIT_KEYS = {
    'id', 'at', 'tenant_id', 'actor', 'action', 'flag_name',
    'previous_value', 'new_value',
}
EVALUATION_KEYS = {
    'tenant_id', 'flag', 'known', 'enabled', 'value', 'default',
    'source', 'overridden', 'fail_closed',
}


def fixed_clock():
    return FIXED_NOW


def make_store(definitions=DEFINITIONS, **kwargs):
    kwargs.setdefault('now', fixed_clock)
    return FeatureFlagStore(':memory:', definitions=definitions, **kwargs)


class DefinitionAndAllowlistTests(unittest.TestCase):
    def test_builtin_allowlist_and_custom_definitions_validation(self):
        self.assertTrue(DEFAULT_FLAG_DEFAULTS)
        self.assertTrue(all(type(value) is bool
                            for value in DEFAULT_FLAG_DEFAULTS.values()))
        for name in DEFAULT_FLAG_DEFAULTS:
            self.assertRegex(name, FLAG_NAME_PATTERN)

        store = make_store()
        self.addCleanup(store.close)
        self.assertEqual(store.allowlist, tuple(sorted(DEFINITIONS)))
        self.assertEqual(store.defaults, DEFINITIONS)
        defaults_copy = store.defaults
        defaults_copy['feedback_enabled'] = False
        self.assertTrue(store.defaults['feedback_enabled'])

        supplied = dict(DEFINITIONS)
        custom = FeatureFlagStore(
            ':memory:', definitions=supplied, now=fixed_clock)
        self.addCleanup(custom.close)
        supplied['new_flag'] = True
        self.assertNotIn('new_flag', custom.allowlist)
        self.assertEqual(custom.defaults, DEFINITIONS)

        built_in = FeatureFlagStore(':memory:', now=fixed_clock)
        self.addCleanup(built_in.close)
        self.assertEqual(built_in.defaults, DEFAULT_FLAG_DEFAULTS)
        self.assertIs(FeatureFlags, FeatureFlagStore)

        invalid_definitions = [
            {}, [], 'not-a-mapping', set(),
            {'Upper': False}, {'has space': False}, {'1starts_digit': False},
            {'.dot': False}, {'a': False, 'a' * 65: False},
            {'valid': 1}, {'valid': 0}, {'valid': 'true'}, {'valid': None},
            {'valid': []}, {1: False},
        ]
        for definitions in invalid_definitions:
            with self.subTest(definitions=definitions):
                with self.assertRaises(FeatureFlagError):
                    FeatureFlagStore(':memory:', definitions=definitions)
        too_many = {f'flag_{index}': False for index in range(257)}
        with self.assertRaises(FeatureFlagError):
            FeatureFlagStore(':memory:', definitions=too_many)
        for clock in (42, 'clock', []):
            with self.assertRaises(FeatureFlagError):
                FeatureFlagStore(':memory:', definitions=DEFINITIONS, now=clock)

    def test_unknown_and_malformed_flag_names_fail_closed_on_evaluation(self):
        store = make_store()
        self.addCleanup(store.close)
        malformed = [
            'unknown_flag', 'UPPER', '', 'has space', '1bad', '.dot',
            'a' * 65, None, 3, ['flag'], {'flag': True},
        ]
        for flag_name in malformed:
            with self.subTest(flag_name=flag_name):
                result = store.evaluate('ten_a', flag_name)
                self.assertEqual(set(result), EVALUATION_KEYS)
                self.assertEqual(result['tenant_id'], 'ten_a')
                self.assertFalse(result['known'])
                self.assertFalse(result['enabled'])
                self.assertFalse(result['value'])
                self.assertIsNone(result['default'])
                self.assertEqual(result['source'], 'unknown_fail_closed')
                self.assertFalse(result['overridden'])
                self.assertTrue(result['fail_closed'])
                self.assertFalse(store.is_enabled('ten_a', flag_name))
        all_flags = store.evaluate_all('ten_a')
        self.assertEqual(list(all_flags['flags']), sorted(DEFINITIONS))
        self.assertNotIn('unknown_flag', all_flags['flags'])

    def test_writes_validate_allowlist_boolean_type_and_clean_inputs(self):
        store = make_store()
        self.addCleanup(store.close)
        secret_flag = 'secret_flag=SYNTHETIC-A314-SECRET-77'
        for flag_name in ('unknown_flag', 'UPPER', '', None, 3, 'a' * 65,
                          secret_flag):
            for label, call in (
                    ('set_flag',
                     lambda name=flag_name: store.set_flag('ten_a', name, True)),
                    ('clear_flag',
                     lambda name=flag_name: store.clear_flag('ten_a', name))):
                with self.subTest(method=label, flag=flag_name):
                    with self.assertRaises(UnknownFlagError) as raised:
                        call()
                    self.assertEqual(str(raised.exception), 'Unknown feature flag')
                    self.assertNotIn('SYNTHETIC-A314-SECRET-77',
                                     str(raised.exception))
        for value in (1, 0, 'true', None, [], {}, 1.0):
            with self.subTest(value=value):
                with self.assertRaises(FeatureFlagError):
                    store.set_flag('ten_a', 'document_uploads', value)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       't' * 201, 7):
            with self.subTest(tenant=tenant):
                with self.assertRaises(FeatureFlagError):
                    store.set_flag(tenant, 'document_uploads', True)
                with self.assertRaises(FeatureFlagError):
                    store.evaluate(tenant, 'document_uploads')
                with self.assertRaises(FeatureFlagError):
                    store.evaluate_all(tenant)
                with self.assertRaises(FeatureFlagError):
                    store.list_audit(tenant)
        for actor in (123, [], '', '   ', 'bad\nactor', 'a' * 255):
            with self.subTest(actor=actor):
                with self.assertRaises(FeatureFlagError):
                    store.set_flag('ten_a', 'document_uploads', True,
                                   actor=actor)
        self.assertEqual(store.list_overrides('ten_a'), [])
        self.assertEqual(store.list_audit('ten_a'), [])
        self.assertFalse(store.is_enabled('ten_a', 'document_uploads'))


class EvaluationTests(unittest.TestCase):
    def test_evaluate_defaults_all_flags_deterministic_no_side_effects(self):
        ticks = iter([FIXED_NOW.timestamp() + index for index in range(20)])
        store = FeatureFlagStore(
            ':memory:', definitions=DEFINITIONS,
            now=lambda: next(ticks))
        self.addCleanup(store.close)
        for flag_name, default in DEFINITIONS.items():
            result = store.evaluate('ten_a', flag_name)
            self.assertEqual(set(result), EVALUATION_KEYS)
            self.assertEqual(result, {
                'tenant_id': 'ten_a',
                'flag': flag_name,
                'known': True,
                'enabled': default,
                'value': default,
                'default': default,
                'source': 'default',
                'overridden': False,
                'fail_closed': False,
            })
            self.assertEqual(store.is_enabled('ten_a', flag_name), default)
        first = store.evaluate_all('ten_a')
        second = store.evaluate_all('ten_a')
        self.assertEqual(first, second)
        self.assertEqual(json.dumps(first, sort_keys=True),
                         json.dumps(second, sort_keys=True))
        self.assertEqual(list(first['flags']), sorted(DEFINITIONS))
        self.assertTrue(all('at' not in item and 'updated_at' not in item
                            for item in first['flags'].values()))
        # Reading flags never writes overrides or audit rows.
        self.assertEqual(store.list_overrides('ten_a'), [])
        self.assertEqual(store.list_audit('ten_a'), [])

    def test_set_and_clear_flags_are_tenant_scoped_and_idempotent(self):
        store = make_store()
        self.addCleanup(store.close)
        set_result = store.set_flag(
            'ten_a', 'document_uploads', True, actor='operator@example.invalid')
        self.assertTrue(set_result['changed'])
        self.assertTrue(set_result['enabled'])
        self.assertTrue(set_result['overridden'])
        self.assertEqual(set_result['source'], 'tenant_override')
        self.assertEqual(set_result['default'], False)
        self.assertEqual(set_result['audit']['action'], 'flag_set')
        self.assertEqual(set_result['audit']['previous_value'], False)
        self.assertEqual(set_result['audit']['new_value'], True)
        self.assertEqual(set_result['audit']['actor'],
                         'operator@example.invalid')
        self.assertTrue(store.is_enabled('ten_a', 'document_uploads'))
        self.assertFalse(store.is_enabled('ten_b', 'document_uploads'))
        self.assertEqual(store.evaluate('ten_b', 'document_uploads')['source'],
                         'default')
        self.assertEqual(store.evaluate_all('ten_a')['flags'][
            'document_uploads']['enabled'], True)
        self.assertEqual(store.evaluate_all('ten_b')['flags'][
            'document_uploads']['enabled'], False)

        again = store.set_flag('ten_a', 'document_uploads', True,
                               actor='another@example.invalid')
        self.assertFalse(again['changed'])
        self.assertIsNone(again['audit'])
        self.assertEqual(len(store.list_audit('ten_a')), 1)

        no_op_default = store.set_flag(
            'ten_a', 'export_bundle', False, actor='operator@example.invalid')
        self.assertFalse(no_op_default['changed'])
        self.assertIsNone(no_op_default['audit'])
        self.assertEqual(no_op_default['source'], 'default')
        self.assertFalse(no_op_default['overridden'])
        self.assertEqual(store.list_overrides('ten_a')[0]['flag'],
                         'document_uploads')

        override_true_default = store.set_flag(
            'ten_a', 'feedback_enabled', False, actor='operator@example.invalid')
        self.assertTrue(override_true_default['changed'])
        self.assertFalse(override_true_default['enabled'])
        self.assertFalse(store.is_enabled('ten_a', 'feedback_enabled'))
        self.assertTrue(store.is_enabled('ten_b', 'feedback_enabled'))
        self.assertEqual(
            [item['flag'] for item in store.list_overrides('ten_a')],
            ['document_uploads', 'feedback_enabled'])
        self.assertEqual(store.list_overrides('ten_b'), [])

        cleared = store.clear_flag('ten_a', 'document_uploads',
                                   actor='operator@example.invalid')
        self.assertTrue(cleared['changed'])
        self.assertTrue(cleared['fail_closed'] is False)
        self.assertFalse(cleared['enabled'])
        self.assertEqual(cleared['source'], 'default')
        self.assertFalse(cleared['overridden'])
        self.assertEqual(cleared['audit']['action'], 'flag_cleared')
        self.assertEqual(cleared['audit']['previous_value'], True)
        self.assertEqual(cleared['audit']['new_value'], False)
        self.assertFalse(store.is_enabled('ten_a', 'document_uploads'))
        cleared_again = store.clear_flag('ten_a', 'document_uploads')
        self.assertFalse(cleared_again['changed'])
        self.assertIsNone(cleared_again['audit'])
        self.assertEqual(len(store.list_audit('ten_a')), 3)

        reset = store.reset_tenant('ten_a', actor='operator@example.invalid')
        self.assertEqual(reset['changed_count'], 1)
        self.assertEqual(len(reset['audits']), 1)
        self.assertEqual(reset['audits'][0]['flag_name'], 'feedback_enabled')
        self.assertEqual(reset['audits'][0]['action'], 'flag_cleared')
        self.assertTrue(store.is_enabled('ten_a', 'feedback_enabled'))
        self.assertEqual(store.list_overrides('ten_a'), [])
        self.assertEqual(store.reset_tenant('ten_a')['changed_count'], 0)
        self.assertEqual(store.reset_tenant('ten_a')['audits'], [])

        # Tenant B's override is unaffected by tenant A resets.
        store.set_flag('ten_b', 'export_bundle', True)
        store.reset_tenant('ten_a')
        self.assertTrue(store.is_enabled('ten_b', 'export_bundle'))
        self.assertEqual([item['flag'] for item in store.list_overrides('ten_b')],
                         ['export_bundle'])
        self.assertEqual(store.list_audit('ten_a')[-1]['tenant_id'], 'ten_a')
        self.assertEqual(store.list_audit('ten_b')[-1]['tenant_id'], 'ten_b')


class AuditTests(unittest.TestCase):
    def test_change_audit_entries_are_safe_metadata_only_and_redact_actors(self):
        store = make_store()
        self.addCleanup(store.close)
        result = store.set_flag(
            'ten_a', 'api_keys', True, actor='operator@example.invalid')
        audit = result['audit']
        self.assertEqual(set(audit), AUDIT_KEYS)
        self.assertIs(type(audit['previous_value']), bool)
        self.assertIs(type(audit['new_value']), bool)
        self.assertEqual(audit['at'], '2026-12-21T12:00:00.000000+00:00')
        self.assertEqual(audit['action'], 'flag_set')
        self.assertIn(audit['action'], AUDIT_ACTIONS)
        self.assertEqual(audit['flag_name'], 'api_keys')
        self.assertIn('id', audit)
        self.assertNotIn('detail', audit)
        self.assertNotIn('value', audit)
        self.assertNotIn('password', json.dumps(audit).lower())

        redacted = store.set_flag(
            'ten_a', 'document_uploads', True, actor=SECRET_ACTOR)
        self.assertEqual(redacted['audit']['actor'], REDACTED)
        self.assertEqual(store.list_overrides('ten_a')[-1]['updated_by'],
                         REDACTED)
        audit_blob = json.dumps(store.list_audit('ten_a'), sort_keys=True)
        self.assertNotIn('SYNTHETIC-A314-SECRET-77', audit_blob)
        self.assertNotIn('SYNTHETIC-A314-TOKEN-88', audit_blob)
        self.assertNotIn('password=', audit_blob)
        self.assertNotIn('token=', audit_blob)
        self.assertEqual(len(store.list_audit('ten_a')), 2)
        self.assertEqual(store.list_audit('ten_b'), [])
        self.assertEqual(store.list_audit('ten_unknown'), [])

        # Pagination is newest-first and tenant scoped.
        page = store.list_audit('ten_a', limit=1, offset=0)
        self.assertEqual(len(page), 1)
        self.assertEqual(page[0]['flag_name'], 'document_uploads')
        page2 = store.list_audit('ten_a', limit=1, offset=1)
        self.assertEqual(len(page2), 1)
        self.assertEqual(page2[0]['flag_name'], 'api_keys')
        self.assertEqual(store.list_audit('ten_a', limit='bad', offset='bad'),
                         store.list_audit('ten_a'))

    def test_audit_is_append_only_and_persists_with_private_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / 'private-flags'
            path = data_dir / 'pilot.sqlite3'
            store = FeatureFlagStore(
                path, definitions=DEFINITIONS, now=fixed_clock)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(data_dir.stat().st_mode), 0o700)
                store.set_flag('ten_a', 'document_uploads', True,
                               actor='operator@example.invalid')
                store.set_flag('ten_b', 'export_bundle', True,
                               actor='operator@example.invalid')
            finally:
                store.close()
            # Audit UPDATE/DELETE are blocked by SQLite triggers.
            direct = sqlite3.connect(str(path))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    direct.execute(
                        "UPDATE pilot_feature_flag_audit SET actor='changed'")
                with self.assertRaises(sqlite3.IntegrityError):
                    direct.execute('DELETE FROM pilot_feature_flag_audit')
                direct.rollback()
                self.assertEqual(direct.execute(
                    'SELECT COUNT(*) FROM pilot_feature_flag_audit').fetchone()[0],
                    2)
            finally:
                direct.close()

            # Closed stores refuse operations; reopen preserves flags/audit.
            store.close()
            for call in (
                    lambda: store.evaluate('ten_a', 'document_uploads'),
                    lambda: store.evaluate_all('ten_a'),
                    lambda: store.is_enabled('ten_a', 'document_uploads'),
                    lambda: store.set_flag('ten_a', 'export_bundle', True),
                    lambda: store.clear_flag('ten_a', 'document_uploads'),
                    lambda: store.reset_tenant('ten_a'),
                    lambda: store.list_overrides('ten_a'),
                    lambda: store.list_audit('ten_a')):
                with self.assertRaises(FeatureFlagError):
                    call()
            reopened = FeatureFlagStore(
                path,
                definitions=dict(DEFINITIONS, export_bundle=True),
                now=lambda: datetime(2027, 1, 2, tzinfo=timezone.utc))
            try:
                self.assertTrue(reopened.is_enabled('ten_a',
                                                    'document_uploads'))
                # Tenant A keeps stored override; non-overridden flags use new
                # configured defaults; tenant B's explicit override wins too.
                self.assertTrue(reopened.is_enabled('ten_a', 'export_bundle'))
                self.assertTrue(reopened.is_enabled('ten_b', 'export_bundle'))
                self.assertEqual(len(reopened.list_audit('ten_a')), 1)
                self.assertEqual(len(reopened.list_audit('ten_b')), 1)
            finally:
                reopened.close()

    def test_responses_have_no_pricing_or_free_form_secret_fields(self):
        store = make_store()
        self.addCleanup(store.close)
        results = [
            store.evaluate('ten_a', 'document_uploads'),
            store.evaluate('ten_a', 'unknown'),
            store.evaluate_all('ten_a'),
            store.set_flag('ten_a', 'document_uploads', True,
                           actor='operator@example.invalid'),
            store.clear_flag('ten_a', 'document_uploads',
                             actor='operator@example.invalid'),
            store.list_overrides('ten_a'),
            store.list_audit('ten_a'),
        ]
        blob = json.dumps(results, sort_keys=True).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'revenue', '$', 'usd', 'secret=', 'token='):
            self.assertNotIn(marker, blob)
        for result in results:
            if isinstance(result, dict) and 'audit' in result and result['audit']:
                self.assertEqual(set(result['audit']), AUDIT_KEYS)


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_same_flag_sets_audit_once_and_distinct_flags_all_apply(self):
        store = make_store()
        self.addCleanup(store.close)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: store.set_flag(
                    'ten_a', 'document_uploads', True,
                    actor='operator@example.invalid'), range(16)))
        self.assertEqual(sum(1 for result in results if result['changed']), 1)
        self.assertEqual(sum(1 for result in results if result['audit']), 1)
        self.assertTrue(store.is_enabled('ten_a', 'document_uploads'))
        self.assertEqual(len(store.list_audit('ten_a')), 1)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda flag: store.set_flag(
                    'ten_b', flag, True, actor='operator@example.invalid'),
                ('export_bundle', 'api_keys', 'document_uploads')))
        self.assertTrue(all(result['changed'] for result in results))
        self.assertEqual(
            [item['flag'] for item in store.list_overrides('ten_b')],
            ['api_keys', 'document_uploads', 'export_bundle'])
        self.assertEqual(len(store.list_audit('ten_b')), 3)


if __name__ == '__main__':
    unittest.main()

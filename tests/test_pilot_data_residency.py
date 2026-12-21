"""A334 focused deterministic tests: pilot tenant data-residency policy backend.

Synthetic SQLite + injected clock + clearly labelled example-only region labels
only; no real provider/hosting regions, customer commitments, data movement,
network or external calls. Covers configurable allowlist validation, tenant
isolation, policy version/change history, compliance results and secret-free
errors for ``corridor_lifeline/pilot_data_residency.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_data_residency as pdr

UTC = timezone.utc
TENANT_A = 'ten_a334'
TENANT_B = 'ten_b334'
ACTOR = 'synthetic-a334-operator@example.invalid'
ACTOR_2 = 'synthetic-a334-approver@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A334-SECRET-MARKER-9f3a'
SECRET_TEXT = f'password={SECRET_MARKER}'
R_ALPHA, R_BETA, R_GAMMA = pdr.EXAMPLE_REGION_ALLOWLIST


class DataResidencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'data-residency.sqlite3'
        self.clock = [datetime(2026, 7, 1, 12, 0, tzinfo=UTC)]
        self.registry = pdr.PilotDataResidencyRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(self.registry.close)

    def set_default_policy(self, tenant=TENANT_A, *,
                           regions=None, primary=R_ALPHA, actor=ACTOR,
                           reason='Synthetic policy', now=None):
        if regions is None:
            regions = [R_BETA, R_ALPHA]
        return self.registry.set_policy(
            tenant, allowed_regions=regions, primary_region=primary,
            actor=actor, reason=reason, now=now)

    def test_example_allowlist_labels_configurable_validation_and_storage(self):
        self.assertEqual(self.registry.allowed_regions, pdr.EXAMPLE_REGION_ALLOWLIST)
        self.assertTrue(self.registry.allowlist_is_example)
        self.assertEqual(self.registry.allowlist_label,
                         pdr.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(self.registry.allowlist_notice,
                         pdr.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertIn('example', self.registry.allowlist_notice.lower())
        self.assertIn('not real hosting regions', self.registry.allowlist_notice)
        self.assertEqual(self.registry.validate_region(R_ALPHA), R_ALPHA)
        self.assertEqual(
            self.registry.validate_region('  EXAMPLE-REGION-BETA  '), R_BETA)
        with self.assertRaises(pdr.ResidencyRegionNotAllowedError) as caught:
            self.registry.validate_region('au-west')
        self.assertEqual(str(caught.exception),
                         'Region is not in the configured allowlist')
        self.assertEqual(caught.exception.code, 'region_not_allowed')
        self.assertNotIn('au-west', str(caught.exception))
        for bad_region in (None, '', '   ', 'bad region', 'bad;DROP', '1region',
                           '-region', 'x' * 65, 'r\x00x', 123, SECRET_TEXT):
            with self.subTest(bad_region=bad_region):
                with self.assertRaises(pdr.ResidencyValidationError) as caught:
                    self.registry.validate_region(bad_region)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        custom = pdr.PilotDataResidencyRegistry(
            ':memory:', allowed_regions=('synthetic-region-b',
                                         'synthetic-region-a'),
            now=lambda: datetime(2026, 7, 1, tzinfo=UTC))
        self.addCleanup(custom.close)
        self.assertEqual(custom.allowed_regions,
                         ('synthetic-region-a', 'synthetic-region-b'))
        self.assertFalse(custom.allowlist_is_example)
        self.assertEqual(custom.allowlist_label, 'caller-configured')
        self.assertEqual(custom.allowlist_notice, pdr.CUSTOM_ALLOWLIST_NOTICE)
        self.assertEqual(custom.validate_region('SYNTHETIC-REGION-A'),
                         'synthetic-region-a')
        with self.assertRaises(pdr.ResidencyRegionNotAllowedError):
            custom.validate_region(R_ALPHA)
        labelled = pdr.PilotDataResidencyRegistry(
            ':memory:', allowed_regions=['synthetic-region-a'],
            allowlist_label='synthetic-test-allowlist')
        self.addCleanup(labelled.close)
        self.assertEqual(labelled.allowlist_is_example, False)
        self.assertEqual(labelled.allowlist_label, 'synthetic-test-allowlist')
        for kwargs in (
            {'allowed_regions': []},
            {'allowed_regions': 'region-a'},
            {'allowed_regions': b'region-a'},
            {'allowed_regions': {'region-a': True}},
            {'allowed_regions': ['region-a', 'region-a']},
            {'allowed_regions': ['region-a', 'bad region']},
            {'allowed_regions': [f'region-{i}' for i in range(65)]},
            {'allowed_regions': ['region-a'], 'allowlist_label': ''},
            {'allowed_regions': ['region-a'], 'allowlist_label': 'x' * 101},
            {'allowed_regions': ['region-a'],
             'allowlist_label': f'label {SECRET_TEXT}'},
            {'allowed_regions': ['region-a'], 'now': 'not-callable'},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pdr.ResidencyValidationError) as caught:
                    pdr.PilotDataResidencyRegistry(':memory:', **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertTrue(self.path.is_file())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.registry.get_policy(TENANT_A), None)
        self.assertEqual(self.registry.policy_history(TENANT_A), [])

    def test_set_get_policy_versions_history_and_tenant_isolation(self):
        policy_v1 = self.set_default_policy()
        self.assertEqual(policy_v1['tenant_id'], TENANT_A)
        self.assertEqual(policy_v1['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertEqual(policy_v1['primary_region'], R_ALPHA)
        self.assertEqual(policy_v1['policy_version'], 1)
        self.assertEqual(policy_v1['changed_by'], ACTOR)
        self.assertEqual(policy_v1['change_reason'], 'Synthetic policy')
        self.assertEqual(policy_v1['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(policy_v1['updated_at'], '2026-07-01T12:00:00+00:00')
        self.assertTrue(policy_v1['allowlist_example_only'])
        self.assertEqual(policy_v1['allowlist_label'], pdr.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(policy_v1['allowlist_notice'], pdr.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertEqual(self.registry.get_policy(TENANT_A), policy_v1)
        self.assertIsNone(self.registry.get_policy(TENANT_B))
        self.assertEqual(self.registry.policy_history(TENANT_B), [])

        history = self.registry.policy_history(TENANT_A)
        self.assertEqual(len(history), 1)
        first = history[0]
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['policy_version'], 1)
        self.assertEqual(first['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertEqual(first['primary_region'], R_ALPHA)
        self.assertEqual(first['changed_by'], ACTOR)
        self.assertEqual(first['change_reason'], 'Synthetic policy')
        self.assertEqual(first['changed_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(first['change_type'], 'created')
        self.assertIsInstance(first['history_id'], int)

        # Tenant B independent policy; same regions allowed independently.
        clock_before = datetime(2026, 7, 1, 12, 5, tzinfo=UTC)
        policy_b = self.registry.set_policy(
            TENANT_B, allowed_regions=[R_GAMMA], primary_region=R_GAMMA,
            actor=ACTOR_2, reason='Tenant B synthetic policy',
            now=clock_before)
        self.assertEqual(policy_b['policy_version'], 1)
        self.assertEqual(policy_b['allowed_regions'], [R_GAMMA])
        self.assertEqual(policy_b['updated_at'], '2026-07-01T12:05:00+00:00')
        self.assertEqual(self.registry.get_policy(TENANT_A), policy_v1)
        self.assertEqual(len(self.registry.policy_history(TENANT_A)), 1)
        self.assertEqual(len(self.registry.policy_history(TENANT_B)), 1)

        # Update A -> version 2 preserves created_at, stores new snapshot and
        # appends an updated history entry.
        policy_v2 = self.registry.set_policy(
            TENANT_A, allowed_regions=[R_GAMMA, R_ALPHA],
            primary_region=R_GAMMA, actor=ACTOR_2,
            reason='Synthetic policy update', now='2026-07-01T13:00:00Z')
        self.assertEqual(policy_v2['policy_version'], 2)
        self.assertEqual(policy_v2['allowed_regions'], [R_ALPHA, R_GAMMA])
        self.assertEqual(policy_v2['primary_region'], R_GAMMA)
        self.assertEqual(policy_v2['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(policy_v2['updated_at'], '2026-07-01T13:00:00+00:00')
        self.assertEqual(self.registry.get_policy(TENANT_A), policy_v2)
        history = self.registry.policy_history(TENANT_A)
        self.assertEqual(len(history), 2)
        self.assertEqual([entry['policy_version'] for entry in history], [1, 2])
        self.assertEqual([entry['change_type'] for entry in history],
                         ['created', 'updated'])
        self.assertEqual(history[0]['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertEqual(history[1]['allowed_regions'], [R_ALPHA, R_GAMMA])
        self.assertEqual(history[1]['primary_region'], R_GAMMA)
        self.assertEqual(history[1]['changed_by'], ACTOR_2)
        self.assertEqual(history[1]['change_reason'], 'Synthetic policy update')
        self.assertEqual(history[1]['changed_at'], '2026-07-01T13:00:00+00:00')
        self.assertEqual(self.registry.policy_history(TENANT_A, limit=1, offset=1),
                         [history[1]])
        self.assertEqual(self.registry.policy_history(TENANT_A, limit=1),
                         [history[0]])
        self.assertEqual(self.registry.get_policy(TENANT_B), policy_b)
        self.assertEqual(len(self.registry.policy_history(TENANT_B)), 1)

        # Invalid updates never mutate policy or append history.
        for kwargs, fragment in [
            ({'allowed_regions': []}, 'At least one allowed region'),
            ({'allowed_regions': [R_ALPHA, R_ALPHA]},
             'Tenant allowed_regions must be unique'),
            ({'allowed_regions': ['not-allowed-region']},
             'Region is not in the configured allowlist'),
            ({'allowed_regions': [R_ALPHA], 'primary_region': R_BETA},
             'primary_region must be one of the tenant allowed_regions'),
            ({'allowed_regions': [R_ALPHA], 'actor': 'bad\nactor'},
             'Actor is invalid'),
            ({'allowed_regions': [R_ALPHA], 'actor': SECRET_TEXT},
             'Actor is invalid'),
            ({'allowed_regions': [R_ALPHA], 'reason': SECRET_TEXT},
             'Reason is invalid'),
            ({'allowed_regions': [R_ALPHA], 'reason': 'r' * 501},
             'Reason is too long'),
        ]:
            options = dict(allowed_regions=[R_ALPHA], actor=ACTOR,
                           reason='Invalid test', now='2026-07-01T14:00:00Z')
            options.update(kwargs)
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pdr.ResidencyValidationError) as caught:
                    self.registry.set_policy(TENANT_A, **options)
                self.assertIn(fragment, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.registry.get_policy(TENANT_A), policy_v2)
        self.assertEqual(len(self.registry.policy_history(TENANT_A)), 2)

    def test_compliance_results_example_allowlist_clock_and_tenant_scope(self):
        before = self.registry.check_compliance(
            TENANT_A, proposed_region=R_ALPHA, now='2026-07-01T12:00:00Z')
        self.assertEqual(before, {
            'tenant_id': TENANT_A,
            'proposed_region': R_ALPHA,
            'checked_at': '2026-07-01T12:00:00+00:00',
            'allowlist_example_only': True,
            'allowlist_label': pdr.EXAMPLE_ALLOWLIST_LABEL,
            'allowlist_notice': pdr.EXAMPLE_ALLOWLIST_NOTICE,
            'policy_configured': False,
            'policy_version': None,
            'allowed_regions': [],
            'primary_region': None,
            'policy_changed_by': None,
            'policy_updated_at': None,
            'external_calls': 0,
            'compliant': False,
            'reason': 'policy_not_configured',
        })
        self.set_default_policy()
        self.registry.set_policy(
            TENANT_B, allowed_regions=[R_GAMMA], primary_region=R_GAMMA,
            actor=ACTOR_2, reason='Tenant B policy')

        allowed = self.registry.check_compliance(
            TENANT_A, proposed_region=R_ALPHA)
        self.assertTrue(allowed['compliant'])
        self.assertIsNone(allowed['reason'])
        self.assertTrue(allowed['policy_configured'])
        self.assertEqual(allowed['policy_version'], 1)
        self.assertEqual(allowed['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertEqual(allowed['primary_region'], R_ALPHA)
        self.assertEqual(allowed['policy_changed_by'], ACTOR)
        self.assertEqual(allowed['policy_updated_at'],
                         '2026-07-01T12:00:00+00:00')
        self.assertEqual(allowed['checked_at'], '2026-07-01T12:00:00+00:00')
        self.assertTrue(allowed['allowlist_example_only'])
        self.assertEqual(allowed['allowlist_label'],
                         pdr.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(allowed['allowlist_notice'],
                         pdr.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertEqual(allowed['external_calls'], 0)
        self.assertTrue(
            self.registry.check_storage_region(
                TENANT_A, proposed_region=R_BETA)['compliant'])

        not_tenant = self.registry.check_compliance(
            TENANT_A, proposed_region=R_GAMMA, now='2026-07-01T12:30:00Z')
        self.assertFalse(not_tenant['compliant'])
        self.assertEqual(not_tenant['reason'],
                         'region_not_allowed_by_tenant_policy')
        self.assertEqual(not_tenant['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertEqual(not_tenant['policy_version'], 1)
        self.assertEqual(not_tenant['checked_at'],
                         '2026-07-01T12:30:00+00:00')

        # A valid syntax region outside the configured global allowlist is
        # non-compliant; no configuration leak beyond labels/own policy.
        external = self.registry.check_compliance(
            TENANT_A, proposed_region='synthetic-external-region')
        self.assertFalse(external['compliant'])
        self.assertEqual(external['reason'],
                         'region_not_in_configured_allowlist')
        self.assertEqual(external['allowed_regions'], [R_ALPHA, R_BETA])
        self.assertNotIn('synthetic-external-region', json.dumps(external['reason']))

        # Tenant B isolated; never sees A's policy while A never sees B's.
        b_allowed = self.registry.check_compliance(
            TENANT_B, proposed_region=R_GAMMA)
        self.assertTrue(b_allowed['compliant'])
        self.assertEqual(b_allowed['allowed_regions'], [R_GAMMA])
        b_denied = self.registry.check_compliance(
            TENANT_B, proposed_region=R_ALPHA)
        self.assertFalse(b_denied['compliant'])
        self.assertEqual(b_denied['allowed_regions'], [R_GAMMA])
        self.assertEqual(b_denied['policy_version'], 1)
        self.assertEqual(self.registry.get_policy(TENANT_A)['allowed_regions'],
                         [R_ALPHA, R_BETA])

        # Injected clock moves checked_at; explicit now overrides; bad clock or
        # malformed proposed region errors are fixed/secret-free.
        self.clock[0] = datetime(2026, 7, 1, 14, 15, 16, tzinfo=UTC)
        clocked = self.registry.check_compliance(
            TENANT_A, proposed_region=R_ALPHA)
        self.assertEqual(clocked['checked_at'],
                         '2026-07-01T14:15:16+00:00')
        override = self.registry.check_compliance(
            TENANT_A, proposed_region=R_ALPHA,
            now=date(2026, 7, 2))
        self.assertEqual(override['checked_at'],
                         '2026-07-02T00:00:00+00:00')
        for bad_region in ('bad region', '', None, SECRET_TEXT, 123):
            with self.assertRaises(pdr.ResidencyValidationError) as caught:
                self.registry.check_compliance(
                    TENANT_A, proposed_region=bad_region)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_now in (datetime(2026, 7, 1), float('nan'), True, SECRET_TEXT):
            with self.assertRaises(pdr.ResidencyValidationError) as caught:
                self.registry.check_compliance(
                    TENANT_A, proposed_region=R_ALPHA, now=bad_now)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for result in (before, allowed, not_tenant, external, b_allowed):
            json.dumps(result, allow_nan=False)
            self.assertNotIn(SECRET_MARKER, json.dumps(result))

        # Custom allowlist is labelled caller-configured, not example-only.
        custom = pdr.PilotDataResidencyRegistry(
            ':memory:', allowed_regions=['synthetic-region-a',
                                         'synthetic-region-b'],
            allowlist_label='synthetic-custom-test',
            now=lambda: datetime(2026, 7, 1, tzinfo=UTC))
        self.addCleanup(custom.close)
        custom.set_policy(
            TENANT_A, allowed_regions=['synthetic-region-b'],
            actor=ACTOR, reason='Custom allowlist policy')
        custom_result = custom.check_compliance(
            TENANT_A, proposed_region='synthetic-region-b')
        self.assertTrue(custom_result['compliant'])
        self.assertFalse(custom_result['allowlist_example_only'])
        self.assertEqual(custom_result['allowlist_label'],
                         'synthetic-custom-test')
        self.assertEqual(custom_result['allowlist_notice'],
                         pdr.CUSTOM_ALLOWLIST_NOTICE)
        denied_custom = custom.check_compliance(
            TENANT_A, proposed_region='synthetic-region-a')
        self.assertFalse(denied_custom['compliant'])
        self.assertEqual(denied_custom['reason'],
                         'region_not_allowed_by_tenant_policy')
        outside_custom = custom.check_compliance(
            TENANT_A, proposed_region='example-region-alpha')
        self.assertFalse(outside_custom['compliant'])
        self.assertEqual(outside_custom['reason'],
                         'region_not_in_configured_allowlist')

    def test_persistence_reopen_append_only_history_and_storage_errors(self):
        first = self.set_default_policy()
        second = self.registry.set_policy(
            TENANT_A, allowed_regions=[R_GAMMA], primary_region=R_GAMMA,
            actor=ACTOR_2, reason='Persist update',
            now='2026-07-01T13:00:00Z')
        self.registry.set_policy(
            TENANT_B, allowed_regions=[R_BETA], actor=ACTOR_2,
            reason='Tenant B persist')
        history_a = self.registry.policy_history(TENANT_A)
        history_b = self.registry.policy_history(TENANT_B)
        self.assertEqual([h['policy_version'] for h in history_a], [1, 2])
        self.registry.close()
        self.registry = pdr.PilotDataResidencyRegistry(
            self.path, now=lambda: datetime(2026, 7, 1, 15, 0, tzinfo=UTC))
        self.addCleanup(self.registry.close)
        self.assertEqual(self.registry.get_policy(TENANT_A), second)
        self.assertEqual(self.registry.get_policy(TENANT_B)['allowed_regions'],
                         [R_BETA])
        self.assertEqual(self.registry.policy_history(TENANT_A), history_a)
        self.assertEqual(self.registry.policy_history(TENANT_B), history_b)
        self.assertTrue(self.registry.check_compliance(
            TENANT_A, proposed_region=R_GAMMA)['compliant'])
        self.assertFalse(self.registry.check_compliance(
            TENANT_B, proposed_region=R_GAMMA)['compliant'])
        self.assertEqual(self.registry.check_compliance(
            TENANT_A, proposed_region=R_GAMMA)['checked_at'],
            '2026-07-01T15:00:00+00:00')

        # History is append-only at SQLite layer; policy table keeps current row.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pdr.HISTORY_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdr.HISTORY_TABLE} SET changed_by=? '
                    'WHERE history_id=1', ('tampered',))
        self.assertEqual(self.registry.policy_history(TENANT_A), history_a)

        # Bad storage path fails safe with no path leak; closed store rejects.
        bad_path = Path(self.tmp.name) / 'not-a-db-file'
        bad_path.mkdir()
        with self.assertRaises(pdr.ResidencyStorageError) as caught:
            pdr.PilotDataResidencyRegistry(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Data residency storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pdr.PilotDataResidencyRegistry(
            ':memory:', now=lambda: datetime(2026, 7, 1, tzinfo=UTC))
        closed.close()
        with self.assertRaises(pdr.ResidencyStorageError):
            closed.get_policy(TENANT_A)
        with pdr.PilotDataResidencyRegistry(
                ':memory:', now=lambda: date(2026, 7, 1)) as memory:
            policy = memory.set_policy(
                TENANT_A, allowed_regions=[R_ALPHA], actor=ACTOR)
            self.assertEqual(policy['created_at'],
                             '2026-07-01T00:00:00+00:00')
            self.assertEqual(policy['updated_at'],
                             '2026-07-01T00:00:00+00:00')
        self.assertEqual(first['policy_version'], 1)

    def test_validation_isolation_and_no_external_calls_or_secret_leaks(self):
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(pdr.ResidencyValidationError):
                    self.set_default_policy(tenant=bad_tenant)
                with self.assertRaises(pdr.ResidencyValidationError):
                    self.registry.get_policy(bad_tenant)
                with self.assertRaises(pdr.ResidencyValidationError):
                    self.registry.policy_history(bad_tenant)
        with self.assertRaises(pdr.ResidencyValidationError) as caught:
            self.set_default_policy(actor=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pdr.ResidencyValidationError) as caught:
            self.set_default_policy(reason=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        bad_clocks = [
            lambda: datetime(2026, 7, 1),
            lambda: 'not-a-date',
            lambda: True,
            lambda: float('nan'),
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ]
        for clock in bad_clocks:
            registry = pdr.PilotDataResidencyRegistry(':memory:', now=clock)
            self.addCleanup(registry.close)
            with self.assertRaises(pdr.ResidencyValidationError) as caught:
                registry.set_policy(
                    TENANT_A, allowed_regions=[R_ALPHA], actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(SECRET_TEXT, str(caught.exception))
        self.assertEqual(self.registry.get_policy(TENANT_A), None)
        self.assertEqual(self.registry.policy_history(TENANT_A), [])

        # Full lifecycle with network constructors boobytrapped; no external
        # call or target-file action and deterministic repeat results.
        marker = Path(self.tmp.name) / 'synthetic-target.txt'
        marker.write_text('SYNTHETIC-A334-TARGET', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')):
            policy = self.set_default_policy()
            first = self.registry.check_compliance(
                TENANT_A, proposed_region=R_ALPHA)
            second = self.registry.check_compliance(
                TENANT_A, proposed_region=R_ALPHA)
            self.assertEqual(first, second)
            self.assertTrue(first['compliant'])
            self.assertEqual(first['external_calls'], 0)
            json.dumps(policy, allow_nan=False)
            json.dumps(first, allow_nan=False)
            self.assertNotIn(self.tmp.name, json.dumps(policy) + json.dumps(first))
            self.assertNotIn(SECRET_MARKER, json.dumps(policy) + json.dumps(first))
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A334-TARGET')
        # Same history/tenant check after failure: no secret values stored.
        history = self.registry.policy_history(TENANT_A)
        self.assertNotIn(SECRET_MARKER, json.dumps(history))
        self.assertEqual(self.registry.get_policy(TENANT_B), None)


if __name__ == '__main__':
    unittest.main()

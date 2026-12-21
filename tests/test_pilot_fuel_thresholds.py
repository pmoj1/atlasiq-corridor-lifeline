"""A345 deterministic synthetic tests for pilot fuel threshold alert policy.

Temp SQLite/in-memory fixtures and injected clocks only; no real readings,
network, email/webhook sending, provider, deployment, secrets or package calls.
Covers tenant/site rule validation/canonical thresholds, warning/critical
hysteresis boundaries, deterministic alert cooldown/escalation tiers, injected
clock/timezone/reading-shape evaluation, strict tenant/site isolation, private
persistence/reopen, append-only/immutable triggers, secret-free non-echoing
errors, bounded/concurrent rule operations, and import/schema/commercial
dry-run hygiene.
"""
import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_fuel_thresholds as fuel

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
SECRET_MARKER = 'SYNTHETIC-A345-SECRET-MARKER-91'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
SITE_A = 'site_alpha'
SITE_B = 'site_beta'
SITE_C = 'site_gamma'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def result_summary(result):
    return {
        'raw': result['raw_level'],
        'previous': result['previous_level'],
        'active': result['active_level'],
        'hysteresis': result['hysteresis_applied'],
        'changed': result['state_changed'],
        'recovered': result['recovered'],
        'tier': result['escalation_tier'],
        'emitted': result['alert_emitted'],
        'suppressed_reason': result['suppressed_reason'],
        'triggers': [item['trigger'] for item in result['alerts']],
    }


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_and_aliases(self):
        self.assertEqual(fuel.REPORT_FORMAT,
                         'atlasiq-pilot-fuel-threshold-evaluation')
        self.assertEqual(fuel.REPORT_VERSION, 1)
        self.assertEqual(fuel.ALERT_KIND, 'fuel_threshold_alert')
        self.assertEqual(fuel.LEVELS, ('ok', 'warning', 'critical'))
        self.assertEqual(fuel.ALERT_LEVELS, ('warning', 'critical'))
        self.assertEqual(fuel.DEFAULT_HYSTERESIS_HOURS, 1.0)
        self.assertEqual(fuel.DEFAULT_COOLDOWN_SECONDS, 900)
        self.assertEqual(fuel.DEFAULT_ESCALATION_TIERS, 3)
        self.assertEqual(fuel.MAX_ESCALATION_TIERS, 5)
        self.assertEqual(fuel.DEFAULT_MAX_RULES_PER_TENANT, 500)
        self.assertEqual(fuel.HARD_MAX_RULES_PER_TENANT, 1000)
        self.assertEqual(fuel.HISTORY_ACTIONS, (
            'rule_created', 'rule_updated', 'rule_deleted', 'evaluation_ok',
            'recovered', 'alert_emitted', 'alert_suppressed'))
        self.assertIs(fuel.FuelThresholdStore,
                      fuel.PilotFuelThresholdStore)
        self.assertIs(fuel.PilotFuelThresholdPolicy,
                      fuel.PilotFuelThresholdStore)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                fuel.PilotFuelThresholdStore(':memory:', now=bad_now)
        for bad_max in (None, 0, -1, True, 1.5, '2', 1001):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                fuel.PilotFuelThresholdStore(
                    ':memory:', max_rules_per_tenant=bad_max)
        limited = fuel.PilotFuelThresholdStore(
            ':memory:', now=FakeClock(BASE), max_rules_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_rules_per_tenant, 1)
        limited.set_rule(TENANT_A, SITE_A, 24, 8)
        with self.assertRaises(fuel.FuelThresholdLimitError) as caught:
            limited.set_rule(TENANT_A, SITE_B, 24, 8)
        self.assertEqual(str(caught.exception),
                         'Threshold rule limit reached')
        self.assertEqual(len(limited.list_rules(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-thresholds' / 'pilot.sqlite3'
            with fuel.PilotFuelThresholdStore(
                    path, now=FakeClock(BASE)) as store:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                rule = store.set_rule(
                    TENANT_A, SITE_A, 24, 8, label='context')
                self.assertEqual(rule['revision'], 1)
            store.close()
            for call in (
                    lambda: store.set_rule(TENANT_A, SITE_A, 24, 8),
                    lambda: store.get_rule(TENANT_A, SITE_A),
                    lambda: store.list_rules(TENANT_A),
                    lambda: store.delete_rule(TENANT_A, SITE_A),
                    lambda: store.get_state(TENANT_A, SITE_A),
                    lambda: store.evaluate(TENANT_A, SITE_A, 20),
                    lambda: store.list_history(TENANT_A),
                    lambda: store.list_audit(TENANT_A)):
                with self.assertRaises(
                        fuel.FuelThresholdStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Fuel threshold storage is closed')

        with fuel.FuelThresholdStore(
                ':memory:', now=lambda: BASE) as memory:
            alias_rule = memory.set_rule(
                TENANT_A, SITE_A, 48, 12, label='memory')
            self.assertEqual(alias_rule['warning_hours'], 48)
            self.assertEqual(alias_rule['critical_hours'], 12)
        with self.assertRaises(fuel.FuelThresholdStorageError):
            memory.list_rules(TENANT_A)

        for bad_path in (123, '', '.', None):
            with self.assertRaises(
                    fuel.FuelThresholdStorageError) as caught:
                fuel.PilotFuelThresholdStore(bad_path)
            self.assertEqual(str(caught.exception),
                             'Fuel threshold storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(fuel.FuelThresholdStorageError):
                fuel.PilotFuelThresholdStore(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(fuel.FuelThresholdStorageError):
                    fuel.PilotFuelThresholdStore(symlink_path)

    def test_rule_validation_secret_free_errors_and_missing_operations(self):
        store = fuel.PilotFuelThresholdStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.set_rule(tenant, SITE_A, 24, 8)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.get_rule(tenant, SITE_A)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.list_rules(tenant)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.get_state(tenant, SITE_A)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.evaluate(tenant, SITE_A, 20)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.list_history(tenant)
        for site in (None, '', ' site', 'site ', 'site\nx', 'site\x00x',
                     's' * 129, 7, []):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.set_rule(TENANT_A, site, 24, 8)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.get_rule(TENANT_A, site)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.delete_rule(TENANT_A, site)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.get_state(TENANT_A, site)
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.evaluate(TENANT_A, site, 20)
            if site is not None:
                with self.assertRaises(fuel.FuelThresholdValidationError):
                    store.list_history(TENANT_A, site)
        for bad_hours in (None, True, False, '24', [], {}, math.nan,
                          math.inf, -math.inf, -1, 1e12):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.set_rule(TENANT_A, SITE_A, bad_hours, 8)
            self.assertEqual(
                str(caught.exception),
                'warning_hours must be a finite non-negative number')
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.set_rule(TENANT_A, SITE_A, 24, bad_hours)
            self.assertEqual(
                str(caught.exception),
                'critical_hours must be a finite non-negative number')
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8,
                    hysteresis_hours=bad_hours)
            self.assertEqual(
                str(caught.exception),
                'hysteresis_hours must be a finite non-negative number')
        for warning, critical in ((8, 8), (4, 8), (0, 0)):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.set_rule(TENANT_A, SITE_A, warning, critical)
            self.assertEqual(
                str(caught.exception),
                'warning_hours must be greater than critical_hours')
        for bad_cooldown in (None, True, False, -1, 1.5, '60',
                             fuel.MAX_COOLDOWN_SECONDS + 1):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError):
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8,
                    cooldown_seconds=bad_cooldown)
        for bad_tiers in (None, True, False, 0, 6, 1.5, '3'):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError):
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8,
                    escalation_tiers=bad_tiers)
        for bad_label in (7, [], 'x' * 121, 'line\nbreak', 'del\x7flabel',
                          'token=' + SECRET_MARKER,
                          'api_key: ' + SECRET_MARKER,
                          'sk-' + SECRET_MARKER):
            with self.assertRaises(fuel.FuelThresholdError) as caught:
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8, label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8, actor=bad_actor)
        for extra in ({'api_key': SECRET_MARKER}, {'password': SECRET_MARKER},
                      {'secret': SECRET_MARKER}, {'token': SECRET_MARKER},
                      {'credentials': SECRET_MARKER}):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.set_rule(
                    TENANT_A, SITE_A, 24, 8, **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(
                fuel.FuelThresholdValidationError) as caught:
            store.set_rule(TENANT_A, 'bad site\n' + SECRET_MARKER, 24, 8)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_rules(TENANT_A), [])
        self.assertEqual(store.list_history(TENANT_A), [])

        self.assertIsNone(store.get_rule(TENANT_A, SITE_A))
        self.assertIsNone(store.get_state(TENANT_A, SITE_A))
        with self.assertRaises(
                fuel.FuelThresholdNotFoundError) as caught:
            store.delete_rule(TENANT_A, SITE_A)
        self.assertEqual(str(caught.exception), 'Threshold rule not found')
        with self.assertRaises(
                fuel.FuelThresholdNotFoundError) as caught:
            store.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(str(caught.exception), 'Threshold rule not found')
        self.assertEqual(store.list_history(TENANT_A), [])


class RuleLifecycleAuditTests(unittest.TestCase):
    def test_rule_create_update_noop_delete_revision_and_append_only(self):
        clock = FakeClock(BASE)
        store = fuel.PilotFuelThresholdStore(
            ':memory:', now=clock, max_rules_per_tenant=2)
        self.addCleanup(store.close)
        created = store.set_rule(
            TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
            cooldown_seconds=600, escalation_tiers=3,
            label='  Alpha  ', actor='alice')
        self.assertEqual(created, {
            'tenant_id': TENANT_A,
            'site_id': SITE_A,
            'warning_hours': 24,
            'critical_hours': 8,
            'hysteresis_hours': 2,
            'cooldown_seconds': 600,
            'escalation_tiers': 3,
            'label': 'Alpha',
            'revision': 1,
            'created_at': '2026-12-21T00:00:00.000000+00:00',
            'updated_at': '2026-12-21T00:00:00.000000+00:00',
        })
        self.assertEqual(store.get_rule(TENANT_A, SITE_A), created)
        self.assertIsNone(store.get_rule(TENANT_B, SITE_A))
        self.assertEqual(store.list_rules(TENANT_A), [created])
        self.assertEqual(store.list_rules(TENANT_B), [])
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['action'], 'rule_created')
        self.assertEqual(history[0]['actor'], 'alice')
        self.assertEqual(history[0]['at'], iso(BASE))
        self.assertEqual(history[0]['detail'], {
            'rule': created,
            'previous_rule': None,
            'evaluation_state_reset': False,
        })

        # Exact no-op returns unchanged rule and does not call the clock or
        # append history (even if the clock would currently be invalid).
        clock.value = 'bad clock'
        noop = store.set_rule(
            TENANT_A, SITE_A, 24.0, 8.0, hysteresis_hours=2,
            cooldown_seconds=600, escalation_tiers=3,
            label='Alpha', actor='different-actor')
        self.assertEqual(noop, created)
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        clock.value = BASE + 10 * SECOND

        evaluated = store.evaluate(
            TENANT_A, SITE_A, 20, actor='evaluator')
        self.assertEqual(evaluated['active_level'], 'warning')
        self.assertEqual(evaluated['escalation_tier'], 1)
        state_before = store.get_state(TENANT_A, SITE_A)
        self.assertEqual(state_before['active_level'], 'warning')
        self.assertEqual(state_before['last_evaluated_at'],
                         iso(BASE + 10 * SECOND))

        # Label-only update preserves runtime state and revision increments.
        clock.value = BASE + 20 * SECOND
        relabelled = store.set_rule(
            TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
            cooldown_seconds=600, escalation_tiers=3,
            label='Beta', actor='bob')
        self.assertEqual(relabelled['revision'], 2)
        self.assertEqual(relabelled['label'], 'Beta')
        self.assertEqual(relabelled['created_at'], created['created_at'])
        self.assertEqual(relabelled['updated_at'], iso(BASE + 20 * SECOND))
        self.assertEqual(store.get_state(TENANT_A, SITE_A), state_before)
        update1 = store.list_history(TENANT_A)[-1]
        self.assertEqual(update1['action'], 'rule_updated')
        self.assertEqual(update1['actor'], 'bob')
        self.assertEqual(update1['detail']['previous_rule'], created)
        self.assertEqual(update1['detail']['rule'], relabelled)
        self.assertFalse(update1['detail']['evaluation_state_reset'])

        # Evaluation-parameter update resets runtime state, revision increments.
        clock.value = BASE + 30 * SECOND
        changed = store.set_rule(
            TENANT_A, SITE_A, 24, 8, hysteresis_hours=3,
            cooldown_seconds=600, escalation_tiers=3,
            label='Beta', actor='carol')
        self.assertEqual(changed['revision'], 3)
        self.assertEqual(changed['hysteresis_hours'], 3)
        self.assertIsNone(store.get_state(TENANT_A, SITE_A))
        update2 = store.list_history(TENANT_A)[-1]
        self.assertEqual(update2['action'], 'rule_updated')
        self.assertEqual(update2['detail']['previous_rule'], relabelled)
        self.assertEqual(update2['detail']['rule'], changed)
        self.assertTrue(update2['detail']['evaluation_state_reset'])

        # Same site/rule config in another tenant is fully independent.
        other = store.set_rule(
            TENANT_B, SITE_A, 48, 12, cooldown_seconds=0,
            label='Beta other', actor='dave')
        self.assertEqual(other['revision'], 1)
        self.assertEqual(other['warning_hours'], 48)
        self.assertEqual(store.get_rule(TENANT_A, SITE_A), changed)
        self.assertEqual(store.list_rules(TENANT_B), [other])

        # Second site fills tenant A quota; updates still work; third conflicts.
        second_site = store.set_rule(
            TENANT_A, SITE_B, 30, 10, actor='alice')
        self.assertEqual(second_site['revision'], 1)
        updated_at_limit = store.set_rule(
            TENANT_A, SITE_B, 31, 10, actor='alice')
        self.assertEqual(updated_at_limit['revision'], 2)
        history_before_limit = store.list_history(TENANT_A)
        with self.assertRaises(
                fuel.FuelThresholdLimitError) as caught:
            store.set_rule(TENANT_A, SITE_C, 24, 8)
        self.assertEqual(str(caught.exception),
                         'Threshold rule limit reached')
        self.assertEqual(store.list_history(TENANT_A), history_before_limit)
        self.assertIsNone(store.get_rule(TENANT_A, SITE_C))

        # Delete returns the removed rule, clears state, logs deleted snapshot.
        store.evaluate(TENANT_A, SITE_B, 20)
        self.assertIsNotNone(store.get_state(TENANT_A, SITE_B))
        clock.value = BASE + 40 * SECOND
        deleted = store.delete_rule(
            TENANT_A, SITE_B, actor='carol')
        self.assertEqual(deleted, updated_at_limit)
        self.assertIsNone(store.get_rule(TENANT_A, SITE_B))
        self.assertIsNone(store.get_state(TENANT_A, SITE_B))
        with self.assertRaises(
                fuel.FuelThresholdNotFoundError) as caught:
            store.evaluate(TENANT_A, SITE_B, 20)
        self.assertEqual(str(caught.exception), 'Threshold rule not found')
        with self.assertRaises(
                fuel.FuelThresholdNotFoundError):
            store.delete_rule(TENANT_A, SITE_B)
        with self.assertRaises(
                fuel.FuelThresholdNotFoundError):
            store.delete_rule(TENANT_A, SITE_C)
        self.assertEqual(store.get_rule(TENANT_B, SITE_A), other)
        delete_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(delete_event['action'], 'rule_deleted')
        self.assertEqual(delete_event['detail']['rule'],
                         updated_at_limit)
        self.assertIsNone(delete_event['detail']['previous_rule'])
        self.assertTrue(delete_event['detail']['evaluation_state_reset'])

        # Delete the remaining site too, then re-add it: revision resets to 1.
        clock.value = BASE + 45 * SECOND
        deleted_a = store.delete_rule(TENANT_A, SITE_A, actor='frank')
        self.assertEqual(deleted_a, changed)
        self.assertIsNone(store.get_rule(TENANT_A, SITE_A))
        self.assertEqual(store.get_rule(TENANT_B, SITE_A), other)
        clock.value = BASE + 50 * SECOND
        readded = store.set_rule(
            TENANT_A, SITE_A, 20, 5, label='Fresh', actor='erin')
        self.assertEqual(readded['revision'], 1)
        self.assertEqual(readded['created_at'], iso(BASE + 50 * SECOND))
        actions = [event['action'] for event in
                   store.list_history(TENANT_A, SITE_A)]
        self.assertEqual(actions, [
            'rule_created', 'alert_emitted', 'rule_updated', 'rule_updated',
            'rule_deleted', 'rule_created',
        ])

        # History is append-only and rule identity/created_at/revision guards.
        history = store.list_history(TENANT_A)
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_threshold_history SET actor=?'
                ' WHERE event_id=1', ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_fuel_threshold_history WHERE event_id=1')
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_threshold_rules SET site_id=?'
                ' WHERE tenant_id=? AND site_id=?',
                ('tampered', TENANT_A, SITE_A))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_threshold_rules SET revision=0'
                ' WHERE tenant_id=? AND site_id=?',
                (TENANT_A, SITE_A))
        store._db.rollback()
        self.assertEqual(store.list_history(TENANT_A), history)
        self.assertEqual(store.get_rule(TENANT_A, SITE_A), readded)

    def test_tenant_isolation_history_filters_redaction_and_state(self):
        clock = FakeClock(BASE)
        store = fuel.PilotFuelThresholdStore(
            ':memory:', now=clock)
        self.addCleanup(store.close)
        rule_a = store.set_rule(
            TENANT_A, SITE_A, 24, 8, cooldown_seconds=600,
            escalation_tiers=3, actor='password=' + SECRET_MARKER)
        rule_a2 = store.set_rule(TENANT_A, SITE_B, 12, 4)
        rule_b = store.set_rule(
            TENANT_B, SITE_A, 48, 16, cooldown_seconds=0)
        self.assertEqual(rule_a['revision'], 1)
        self.assertEqual(rule_a2['revision'], 1)
        self.assertEqual(rule_b['revision'], 1)
        # Secret-like rule actor is redacted in history, no marker stored.
        event = store.list_history(TENANT_A, SITE_A)[0]
        self.assertEqual(event['actor'], fuel.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(event, sort_keys=True))

        # Tenant A/SITE_A warning alert must not alter other site/tenant state.
        out_a = store.evaluate(
            TENANT_A, SITE_A, 20, actor='token=' + SECRET_MARKER)
        self.assertEqual(out_a['active_level'], 'warning')
        self.assertTrue(out_a['alert_emitted'])
        self.assertIsNone(store.get_state(TENANT_A, SITE_B))
        self.assertIsNone(store.get_state(TENANT_B, SITE_A))
        self.assertIsNone(store.get_state(TENANT_B, SITE_B))
        self.assertEqual(store.get_rule(TENANT_A, SITE_A), rule_a)
        self.assertEqual(store.get_rule(TENANT_A, SITE_B), rule_a2)
        self.assertEqual(store.get_rule(TENANT_B, SITE_A), rule_b)

        clock.value = BASE + 10 * SECOND
        # Site B under tenant A has its own thresholds (warning at <=12).
        out_a2 = store.evaluate(TENANT_A, SITE_B, 12)
        self.assertEqual(out_a2['thresholds']['warning_hours'], 12)
        self.assertEqual(out_a2['active_level'], 'warning')
        self.assertTrue(out_a2['alert_emitted'])
        # Tenant B same site id uses its own 48/16 rule (20 is warning there).
        out_b = store.evaluate(TENANT_B, SITE_A, 20)
        self.assertEqual(out_b['thresholds']['warning_hours'], 48)
        self.assertEqual(out_b['thresholds']['critical_hours'], 16)
        self.assertEqual(out_b['active_level'], 'warning')
        self.assertTrue(out_b['alert_emitted'])
        self.assertEqual(store.get_state(
            TENANT_A, SITE_A)['last_evaluated_at'], iso(BASE))
        self.assertEqual(store.get_state(
            TENANT_B, SITE_A)['last_evaluated_at'],
            iso(BASE + 10 * SECOND))

        # History is tenant/site/action filtered, chronological and paginated.
        history_a = store.list_history(TENANT_A)
        history_b = store.list_history(TENANT_B)
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in history_a))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in history_b))
        self.assertNotIn(
            store.list_history(TENANT_A, SITE_B)[-1]['event_id'],
            [item['event_id'] for item in history_a
             if item['site_id'] == SITE_A])
        site_a_actions = [
            item['action'] for item in
            store.list_history(TENANT_A, SITE_A)]
        self.assertEqual(site_a_actions, [
            'rule_created', 'alert_emitted'])
        emitted_a = store.list_history(
            TENANT_A, action='alert_emitted')
        self.assertEqual(len(emitted_a), 2)
        self.assertTrue(all(item['action'] == 'alert_emitted'
                            for item in emitted_a))
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual(store.list_history(
            TENANT_A, limit=1, offset=1)[0]['event_id'],
            history_a[1]['event_id'])
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.list_history(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.list_history(TENANT_A, offset=bad_offset)
        for bad_action in ('bad', '', SECRET_MARKER):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.list_history(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(fuel.FuelThresholdValidationError):
            store.list_history(TENANT_A, 'bad site\n' + SECRET_MARKER)
        self.assertEqual(store.list_history('tenant_unknown'), [])
        self.assertEqual(store.list_audit('tenant_unknown'), [])

        # Redacted evaluation actor persisted; marker absent from API records.
        eval_event = store.list_history(
            TENANT_A, SITE_A, action='alert_emitted')[-1]
        self.assertEqual(eval_event['actor'], fuel.REDACTED)
        blob = json.dumps({
            'rules': store.list_rules(TENANT_A),
            'states': [store.get_state(TENANT_A, SITE_A)],
            'history': history_a,
            'result': out_a,
        }, sort_keys=True, allow_nan=False)
        self.assertNotIn(SECRET_MARKER, blob)

        # Deleting own rule never affects another tenant's same site id.
        deleted = store.delete_rule(TENANT_A, SITE_A)
        self.assertEqual(deleted['tenant_id'], TENANT_A)
        self.assertIsNone(store.get_rule(TENANT_A, SITE_A))
        self.assertEqual(store.get_rule(TENANT_B, SITE_A), rule_b)
        self.assertIsNotNone(store.get_state(TENANT_B, SITE_A))
        with self.assertRaises(fuel.FuelThresholdNotFoundError):
            store.delete_rule(TENANT_A, SITE_A)
        with self.assertRaises(fuel.FuelThresholdNotFoundError):
            store.evaluate(TENANT_A, SITE_A, 20)
        # SITE_C rule exists only for B; A deletion is generic not-found.
        store.set_rule(TENANT_B, SITE_C, 24, 8)
        with self.assertRaises(fuel.FuelThresholdNotFoundError):
            store.delete_rule(TENANT_A, SITE_C)
        self.assertIsNotNone(store.get_rule(TENANT_B, SITE_C))


class ThresholdEvaluationTests(unittest.TestCase):
    def test_warning_critical_hysteresis_boundaries_and_recovery(self):
        clock = FakeClock(BASE)
        store = fuel.PilotFuelThresholdStore(':memory:', now=clock)
        self.addCleanup(store.close)
        store.set_rule(
            TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
            cooldown_seconds=0, escalation_tiers=5)
        # Sequence covers entry, exit deadbands on both boundaries, immediate
        # severity increases, downgrade and direct critical->ok recovery.
        steps = [
            (30, 'ok', 'ok', False, False, False, 0, False, None, None),
            (24, 'warning', 'warning', False, True, False, 1, True,
             'threshold_entered', None),
            (25.999, 'ok', 'warning', True, False, False, 2, True,
             'repeat_alert', None),
            (26, 'ok', 'ok', False, True, True, 0, False,
             None, None),
            (23, 'warning', 'warning', False, True, False, 1, True,
             'threshold_entered', None),
            (8, 'critical', 'critical', False, True, False, 2, True,
             'severity_escalated', None),
            (9.999, 'warning', 'critical', True, False, False, 3, True,
             'repeat_alert', None),
            (10, 'warning', 'warning', False, True, False, 4, True,
             'severity_reduced', None),
            (25.999, 'ok', 'warning', True, False, False, 5, True,
             'repeat_alert', None),
            (26, 'ok', 'ok', False, True, True, 0, False, None, None),
            (7, 'critical', 'critical', False, True, False, 1, True,
             'threshold_entered', None),
            (30, 'ok', 'ok', False, True, True, 0, False, None, None),
        ]
        last_time = None
        for index, (hours, raw, active, hysteresis, changed, recovered,
                    tier, emitted, trigger, suppressed_reason) in enumerate(
                        steps):
            if index:
                clock.value = clock.value + SECOND
            result = store.evaluate(
                TENANT_A, SITE_A,
                {'hours_to_reserve': hours, 'reading_id': f'rd-{index}'})
            self.assertEqual(result['format'], fuel.REPORT_FORMAT)
            self.assertEqual(result['version'], fuel.REPORT_VERSION)
            self.assertEqual(result['kind'], fuel.ALERT_KIND)
            self.assertEqual(result['tenant_id'], TENANT_A)
            self.assertEqual(result['site_id'], SITE_A)
            self.assertEqual(result['rule_revision'], 1)
            self.assertEqual(result['hours_to_reserve'], hours)
            self.assertEqual(result['reading_id'], f'rd-{index}')
            self.assertEqual(result['thresholds'], {
                'warning_hours': 24, 'critical_hours': 8,
                'hysteresis_hours': 2, 'cooldown_seconds': 0,
                'escalation_tiers': 5,
            })
            self.assertEqual(result['raw_level'], raw)
            self.assertEqual(result['active_level'], active)
            self.assertEqual(result['hysteresis_applied'], hysteresis)
            self.assertEqual(result['state_changed'], changed)
            self.assertEqual(result['recovered'], recovered)
            self.assertEqual(result['escalation_tier'], tier)
            self.assertEqual(result['max_escalation_tiers'], 5)
            self.assertEqual(result['alert_emitted'], emitted)
            self.assertEqual(result['suppressed_reason'], suppressed_reason)
            self.assertEqual(result['dry_run'], True)
            self.assertEqual(result['sending_performed'], False)
            self.assertEqual(result['external_calls'], 0)
            self.assertEqual(
                len(result['alerts']), 1 if emitted else 0)
            self.assertEqual(result['suppressed'], [])
            if emitted:
                alert = result['alerts'][0]
                self.assertEqual(alert['kind'], fuel.ALERT_KIND)
                self.assertEqual(alert['level'], active)
                self.assertEqual(alert['trigger'], trigger)
                self.assertEqual(alert['hours_to_reserve'], hours)
                self.assertEqual(alert['raw_level'], raw)
                self.assertEqual(alert['hysteresis_applied'], hysteresis)
                self.assertEqual(alert['escalation_tier'], tier)
                self.assertEqual(alert['max_escalation_tiers'], 5)
                self.assertEqual(alert['rule_revision'], 1)
                self.assertEqual(alert['reading_id'], f'rd-{index}')
                self.assertEqual(alert['emitted_at'],
                                 iso(BASE + index * SECOND))
                self.assertEqual(alert['next_repeat_at'],
                                 iso(BASE + index * SECOND))
                self.assertEqual(alert['dry_run'], True)
                self.assertEqual(alert['sending_performed'], False)
                self.assertEqual(alert['external_calls'], 0)
            else:
                self.assertEqual(result['trigger'], None)
            self.assertEqual(result['evaluated_at'],
                             iso(BASE + index * SECOND))
            if active != 'ok':
                self.assertEqual(result['tier_capped'], tier >= 5)
                self.assertEqual(result['cooldown_until'],
                                 iso(BASE + index * SECOND))
            else:
                self.assertFalse(result['tier_capped'])
                self.assertIsNone(result['cooldown_until'])
            last_time = iso(BASE + index * SECOND)
        final_state = store.get_state(TENANT_A, SITE_A)
        self.assertEqual(final_state['active_level'], 'ok')
        self.assertEqual(final_state['escalation_tier'], 0)
        self.assertEqual(final_state['last_evaluated_at'], last_time)
        self.assertEqual(final_state['last_hours_to_reserve'], 30)
        self.assertEqual(final_state['last_reading_id'], 'rd-11')
        actions = [item['action'] for item in
                   store.list_history(TENANT_A, SITE_A)]
        self.assertEqual(actions, [
            'rule_created', 'evaluation_ok', 'alert_emitted',
            'alert_emitted', 'recovered', 'alert_emitted', 'alert_emitted',
            'alert_emitted', 'alert_emitted', 'alert_emitted', 'recovered',
            'alert_emitted', 'recovered',
        ])

    def test_cooldown_escalation_tiers_recovery_reentry_and_cap(self):
        clock = FakeClock(BASE)
        store = fuel.PilotFuelThresholdStore(':memory:', now=clock)
        self.addCleanup(store.close)
        store.set_rule(
            TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
            cooldown_seconds=600, escalation_tiers=3)
        first = store.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(result_summary(first), {
            'raw': 'warning', 'previous': 'ok', 'active': 'warning',
            'hysteresis': False, 'changed': True, 'recovered': False,
            'tier': 1, 'emitted': True, 'suppressed_reason': None,
            'triggers': ['threshold_entered'],
        })
        self.assertEqual(first['last_alert_at'], iso(BASE))
        self.assertEqual(first['last_alert_level'], 'warning')
        self.assertEqual(first['cooldown_until'], iso(BASE + 600 * SECOND))
        self.assertEqual(first['alerts'][0]['next_repeat_at'],
                         iso(BASE + 600 * SECOND))
        self.assertFalse(first['tier_capped'])

        # Within cooldown unchanged warning suppresses and preserves tier.
        clock.value = BASE + 599 * SECOND
        suppressed = store.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(suppressed['alert_emitted'], False)
        self.assertEqual(suppressed['alerts'], [])
        self.assertEqual(suppressed['suppressed_reason'], 'cooldown')
        self.assertEqual(suppressed['escalation_tier'], 1)
        self.assertEqual(suppressed['active_level'], 'warning')
        self.assertEqual(len(suppressed['suppressed']), 1)
        record = suppressed['suppressed'][0]
        self.assertEqual(record['kind'], fuel.ALERT_KIND)
        self.assertEqual(record['level'], 'warning')
        self.assertEqual(record['trigger'], 'repeat_alert')
        self.assertEqual(record['suppressed_reason'], 'cooldown')
        self.assertEqual(record['suppressed_at'],
                         iso(BASE + 599 * SECOND))
        self.assertEqual(record['last_emitted_at'], iso(BASE))
        self.assertEqual(record['next_repeat_at'], iso(BASE + 600 * SECOND))
        self.assertEqual(record['escalation_tier'], 1)
        self.assertEqual(record['dry_run'], True)
        self.assertEqual(record['sending_performed'], False)
        self.assertEqual(record['external_calls'], 0)
        self.assertEqual(suppressed['cooldown_until'],
                         iso(BASE + 600 * SECOND))
        self.assertEqual(store.get_state(
            TENANT_A, SITE_A)['last_alert_at'], iso(BASE))
        self.assertEqual(store.get_state(
            TENANT_A, SITE_A)['last_evaluated_at'],
            iso(BASE + 599 * SECOND))

        # Exact cooldown boundary emits repeat and increments tier.
        clock.value = BASE + 600 * SECOND
        repeat = store.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(result_summary(repeat), {
            'raw': 'warning', 'previous': 'warning', 'active': 'warning',
            'hysteresis': False, 'changed': False, 'recovered': False,
            'tier': 2, 'emitted': True, 'suppressed_reason': None,
            'triggers': ['repeat_alert'],
        })
        self.assertEqual(repeat['last_alert_at'], iso(BASE + 600 * SECOND))
        self.assertEqual(repeat['alerts'][0]['next_repeat_at'],
                         iso(BASE + 1200 * SECOND))
        self.assertEqual(repeat['cooldown_until'],
                         iso(BASE + 1200 * SECOND))

        # Severity upgrade bypasses warning cooldown and increments tier to cap.
        clock.value = BASE + 700 * SECOND
        critical = store.evaluate(TENANT_A, SITE_A, 8)
        self.assertEqual(result_summary(critical), {
            'raw': 'critical', 'previous': 'warning', 'active': 'critical',
            'hysteresis': False, 'changed': True, 'recovered': False,
            'tier': 3, 'emitted': True, 'suppressed_reason': None,
            'triggers': ['severity_escalated'],
        })
        self.assertTrue(critical['tier_capped'])
        self.assertEqual(critical['last_alert_at'],
                         iso(BASE + 700 * SECOND))
        self.assertEqual(critical['cooldown_until'],
                         iso(BASE + 1300 * SECOND))

        # Critical repeat is suppressed until its own cooldown boundary; at the
        # cap repeat alert still emits with tier capped at 3.
        clock.value = BASE + 701 * SECOND
        crit_suppressed = store.evaluate(TENANT_A, SITE_A, 8)
        self.assertFalse(crit_suppressed['alert_emitted'])
        self.assertEqual(crit_suppressed['suppressed_reason'], 'cooldown')
        self.assertEqual(crit_suppressed['escalation_tier'], 3)
        self.assertEqual(crit_suppressed['suppressed'][0]['last_emitted_at'],
                         iso(BASE + 700 * SECOND))
        self.assertEqual(crit_suppressed['suppressed'][0]['next_repeat_at'],
                         iso(BASE + 1300 * SECOND))
        self.assertTrue(crit_suppressed['tier_capped'])
        clock.value = BASE + 1300 * SECOND
        crit_repeat = store.evaluate(TENANT_A, SITE_A, 8)
        self.assertTrue(crit_repeat['alert_emitted'])
        self.assertEqual(crit_repeat['alerts'][0]['trigger'], 'repeat_alert')
        self.assertEqual(crit_repeat['escalation_tier'], 3)
        self.assertTrue(crit_repeat['tier_capped'])
        self.assertEqual(crit_repeat['cooldown_until'],
                         iso(BASE + 1900 * SECOND))

        # Critical deadband exit to warning emits severity_reduced immediately.
        clock.value = BASE + 1400 * SECOND
        reduced = store.evaluate(TENANT_A, SITE_A, 10)
        self.assertEqual(result_summary(reduced), {
            'raw': 'warning', 'previous': 'critical', 'active': 'warning',
            'hysteresis': False, 'changed': True, 'recovered': False,
            'tier': 3, 'emitted': True, 'suppressed_reason': None,
            'triggers': ['severity_reduced'],
        })
        self.assertTrue(reduced['tier_capped'])

        # Warning hysteresis holds through raw-ok deadband with cooldown
        # suppression, then repeat emission after cooldown, then recovery.
        clock.value = BASE + 1401 * SECOND
        deadband = store.evaluate(TENANT_A, SITE_A, 25.999)
        self.assertEqual(deadband['raw_level'], 'ok')
        self.assertEqual(deadband['active_level'], 'warning')
        self.assertTrue(deadband['hysteresis_applied'])
        self.assertEqual(deadband['suppressed_reason'], 'cooldown')
        self.assertEqual(deadband['suppressed'][0]['raw_level'], 'ok')
        self.assertTrue(deadband['suppressed'][0]['hysteresis_applied'])
        clock.value = BASE + 2000 * SECOND
        deadband_repeat = store.evaluate(TENANT_A, SITE_A, 25.999)
        self.assertTrue(deadband_repeat['alert_emitted'])
        self.assertEqual(deadband_repeat['alerts'][0]['trigger'],
                         'repeat_alert')
        self.assertEqual(deadband_repeat['active_level'], 'warning')
        self.assertEqual(deadband_repeat['escalation_tier'], 3)
        self.assertEqual(deadband_repeat['alerts'][0]['next_repeat_at'],
                         iso(BASE + 2600 * SECOND))

        clock.value = BASE + 2100 * SECOND
        recovered = store.evaluate(TENANT_A, SITE_A, 26)
        self.assertEqual(result_summary(recovered), {
            'raw': 'ok', 'previous': 'warning', 'active': 'ok',
            'hysteresis': False, 'changed': True, 'recovered': True,
            'tier': 0, 'emitted': False, 'suppressed_reason': None,
            'triggers': [],
        })
        self.assertIsNone(recovered['cooldown_until'])
        self.assertEqual(recovered['last_alert_at'],
                         iso(BASE + 2000 * SECOND))
        self.assertEqual(recovered['last_alert_level'], 'warning')
        self.assertEqual(store.get_state(TENANT_A, SITE_A), {
            'tenant_id': TENANT_A,
            'site_id': SITE_A,
            'active_level': 'ok',
            'escalation_tier': 0,
            'last_alert_at': iso(BASE + 2000 * SECOND),
            'last_alert_level': 'warning',
            'last_evaluated_at': iso(BASE + 2100 * SECOND),
            'last_hours_to_reserve': 26,
            'last_reading_id': None,
        })

        # Re-entry after recovery is a new episode (tier 1) and emits at once.
        clock.value = BASE + 2101 * SECOND
        reentry = store.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(result_summary(reentry), {
            'raw': 'warning', 'previous': 'ok', 'active': 'warning',
            'hysteresis': False, 'changed': True, 'recovered': False,
            'tier': 1, 'emitted': True, 'suppressed_reason': None,
            'triggers': ['threshold_entered'],
        })
        self.assertEqual(reentry['cooldown_until'],
                         iso(BASE + 2701 * SECOND))

        # escalation_tiers=1 caps every emitted/repeat alert at tier 1.
        one_tier = fuel.PilotFuelThresholdStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(one_tier.close)
        one_tier.set_rule(
            TENANT_A, SITE_A, 24, 8, cooldown_seconds=10,
            escalation_tiers=1)
        first_one = one_tier.evaluate(TENANT_A, SITE_A, 20)
        self.assertEqual(first_one['escalation_tier'], 1)
        self.assertTrue(first_one['tier_capped'])
        repeat_one = one_tier.evaluate(
            TENANT_A, SITE_A, 20, at=BASE + 10 * SECOND)
        self.assertEqual(repeat_one['alerts'][0]['trigger'], 'repeat_alert')
        self.assertEqual(repeat_one['escalation_tier'], 1)
        self.assertTrue(repeat_one['tier_capped'])


class ReadingClockAndValidationTests(unittest.TestCase):
    def test_reading_shapes_scope_clock_at_monotonic_and_validation(self):
        clock = FakeClock(BASE)
        store = fuel.PilotFuelThresholdStore(':memory:', now=clock)
        self.addCleanup(store.close)
        store.set_rule(TENANT_A, SITE_A, 24, 8)
        # Plain numeric reading.
        numeric = store.evaluate(TENANT_A, SITE_A, 30)
        self.assertEqual(numeric['hours_to_reserve'], 30)
        self.assertIsNone(numeric['reading_id'])
        self.assertIsNone(numeric['measured_at'])
        self.assertEqual(numeric['active_level'], 'ok')
        self.assertEqual(numeric['alerts'], [])

        # Mapping reading with safe metadata, matching scope and normalized UTC.
        plus8 = timezone(timedelta(hours=8))
        measured = (BASE - timedelta(minutes=5)).astimezone(plus8)
        mapped = store.evaluate(TENANT_A, SITE_A, {
            'hours_to_reserve': 12.5,
            'reading_id': 'rd_alpha-1',
            'measured_at': measured.isoformat(),
            'tenant_id': TENANT_A,
            'site_id': SITE_A,
        }, actor='operator')
        self.assertEqual(mapped['hours_to_reserve'], 12.5)
        self.assertEqual(mapped['reading_id'], 'rd_alpha-1')
        self.assertEqual(mapped['measured_at'],
                         iso(BASE - timedelta(minutes=5)))
        self.assertEqual(mapped['active_level'], 'warning')
        self.assertTrue(mapped['alert_emitted'])
        state = store.get_state(TENANT_A, SITE_A)
        self.assertEqual(state['last_reading_id'], 'rd_alpha-1')
        self.assertEqual(state['last_hours_to_reserve'], 12.5)
        history = store.list_history(TENANT_A, SITE_A)
        self.assertEqual(history[-1]['actor'], 'operator')
        self.assertEqual(history[-1]['detail']['reading_id'], 'rd_alpha-1')

        # Failed scope/reading/time validations never mutate state/history.
        history_before = store.list_history(TENANT_A)
        state_before = store.get_state(TENANT_A, SITE_A)
        with self.assertRaises(fuel.FuelThresholdScopeError) as caught:
            store.evaluate(TENANT_A, SITE_A, {
                'hours_to_reserve': 10, 'tenant_id': TENANT_B})
        self.assertEqual(str(caught.exception),
                         'Reading does not match requested tenant/site')
        with self.assertRaises(fuel.FuelThresholdScopeError):
            store.evaluate(TENANT_A, SITE_A, {
                'hours_to_reserve': 10, 'site_id': SITE_B})
        with self.assertRaises(fuel.FuelThresholdScopeError):
            store.evaluate(TENANT_A, SITE_A, {
                'hours_to_reserve': 10, 'tenant_id': None})
        with self.assertRaises(fuel.FuelThresholdScopeError):
            store.evaluate(TENANT_A, SITE_A, {
                'hours_to_reserve': 10,
                'site_id': 'password=' + SECRET_MARKER})

        bad_readings = (
            None, '12', True, False, [], {},
            {'hours_to_reserve': None}, {'hours_to_reserve': True},
            {'hours_to_reserve': '12'}, {'hours_to_reserve': math.nan},
            {'hours_to_reserve': math.inf}, {'hours_to_reserve': -1},
            {'hours_to_reserve': 1e12},
            {'hours_to_reserve': 'password=' + SECRET_MARKER},
            {'hours_to_reserve': 10, 'detail': SECRET_MARKER},
            {'hours_to_reserve': 10, 'password': SECRET_MARKER},
            {'hours_to_reserve': 10, 'known': True, 'extra': 1},
        )
        for bad_reading in bad_readings:
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.evaluate(TENANT_A, SITE_A, bad_reading)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_id in (7, [], '', 'bad id', 'bad/id', 'x' * 129,
                       'bad id ' + SECRET_MARKER,
                       'token=' + SECRET_MARKER):
            with self.assertRaises(fuel.FuelThresholdError) as caught:
                store.evaluate(TENANT_A, SITE_A, {
                    'hours_to_reserve': 10, 'reading_id': bad_id})
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_measured in (
                'bad', datetime(2026, 12, 21), True, [], SECRET_MARKER,
                'token=' + SECRET_MARKER):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.evaluate(TENANT_A, SITE_A, {
                    'hours_to_reserve': 10, 'measured_at': bad_measured})
            self.assertEqual(
                str(caught.exception),
                'measured_at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(
                fuel.FuelThresholdValidationError) as caught:
            store.evaluate(TENANT_A, SITE_A, {
                'hours_to_reserve': 10,
                'measured_at': iso(BASE + SECOND)})
        self.assertEqual(str(caught.exception),
                         'measured_at must not be after evaluation time')
        for extra in ({'api_key': SECRET_MARKER}, {'secret': SECRET_MARKER},
                      {'token': SECRET_MARKER}, {'detail': SECRET_MARKER}):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.evaluate(TENANT_A, SITE_A, 10, **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.get_state(TENANT_A, SITE_A), state_before)
        self.assertEqual(store.list_history(TENANT_A), history_before)

        # Missing/foreign rule evaluation is a generic not-found, no history.
        history_count = len(store.list_history(TENANT_A))
        for tenant, site in ((TENANT_A, SITE_C), (TENANT_B, SITE_A),
                             ('tenant_gamma', SITE_A)):
            with self.assertRaises(
                    fuel.FuelThresholdNotFoundError) as caught:
                store.evaluate(tenant, site, 20)
            self.assertEqual(str(caught.exception),
                             'Threshold rule not found')
        self.assertEqual(len(store.list_history(TENANT_A)), history_count)

        # Explicit aware at overrides clock; timezone normalized; naive/bad
        # explicit timestamps fail without echo and without state mutation.
        clock.value = 'bad clock value'
        explicit = store.evaluate(
            TENANT_A, SITE_A, 30,
            at=(BASE + 15 * SECOND).astimezone(plus8))
        self.assertEqual(explicit['evaluated_at'],
                         iso(BASE + 15 * SECOND))
        for bad_at in ('bad', datetime(2026, 12, 21), True, [],
                       SECRET_MARKER, '2026-12-21T00:00:00'):
            with self.assertRaises(
                    fuel.FuelThresholdValidationError) as caught:
                store.evaluate(
                    TENANT_A, SITE_A, 30, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Clock output errors are fixed secret-free messages and write nothing.
        for bad_clock_value in (
                math.nan, math.inf, -math.inf, True, False, '1000', None,
                [], datetime(2026, 12, 21)):
            bad_store = fuel.PilotFuelThresholdStore(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(fuel.FuelThresholdError) as caught:
                bad_store.set_rule(TENANT_A, SITE_A, 24, 8)
            self.assertEqual(str(caught.exception),
                             'Fuel threshold clock is invalid')
            self.assertEqual(bad_store.list_rules(TENANT_A), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising_store = fuel.PilotFuelThresholdStore(
            ':memory:', now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(fuel.FuelThresholdError) as caught:
            raising_store.set_rule(TENANT_A, SITE_A, 24, 8)
        self.assertEqual(str(caught.exception),
                         'Fuel threshold clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising_store.list_history(TENANT_A), [])

        # Evaluation timestamps are monotonic for a rule's runtime state.
        clock.value = BASE + 120 * SECOND
        forward = store.evaluate(TENANT_A, SITE_A, 30)
        self.assertEqual(forward['evaluated_at'],
                         iso(BASE + 120 * SECOND))
        history_before_back = store.list_history(TENANT_A)
        state_before_back = store.get_state(TENANT_A, SITE_A)
        with self.assertRaises(
                fuel.FuelThresholdValidationError) as caught:
            store.evaluate(
                TENANT_A, SITE_A, 30, at=BASE + 60 * SECOND)
        self.assertEqual(str(caught.exception),
                         'evaluated_at must not precede the last evaluation')
        self.assertEqual(store.get_state(TENANT_A, SITE_A),
                         state_before_back)
        self.assertEqual(store.list_history(TENANT_A),
                         history_before_back)
        # Equal timestamp is allowed.
        equal = store.evaluate(
            TENANT_A, SITE_A, 30, at=BASE + 120 * SECOND)
        self.assertEqual(equal['evaluated_at'],
                         iso(BASE + 120 * SECOND))


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-fuel-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = fuel.PilotFuelThresholdStore(path, now=clock)
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            rule = store.set_rule(
                TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
                cooldown_seconds=600, escalation_tiers=3,
                label='Synthetic depot', actor='ops')
            first = store.evaluate(
                TENANT_A, SITE_A,
                {'hours_to_reserve': 20, 'reading_id': 'rd-persist-1'})
            self.assertTrue(first['alert_emitted'])
            self.assertEqual(first['escalation_tier'], 1)
            clock.value = BASE + 300 * SECOND
            suppressed = store.evaluate(
                TENANT_A, SITE_A,
                {'hours_to_reserve': 20, 'reading_id': 'rd-persist-2'})
            self.assertFalse(suppressed['alert_emitted'])
            self.assertEqual(suppressed['suppressed_reason'], 'cooldown')
            state_before = store.get_state(TENANT_A, SITE_A)
            history_before = store.list_history(TENANT_A)
            self.assertEqual(len(history_before), 3)

            # Rejected secret-like inputs and extra fields leave zero marker.
            with self.assertRaises(fuel.FuelThresholdSecretError) as caught:
                store.set_rule(
                    TENANT_A, SITE_B, 24, 8,
                    label='token=' + SECRET_MARKER)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(fuel.FuelThresholdSecretError) as caught:
                store.evaluate(TENANT_A, SITE_A, {
                    'hours_to_reserve': 20,
                    'reading_id': 'api_key:' + SECRET_MARKER})
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(fuel.FuelThresholdValidationError):
                store.set_rule(
                    TENANT_A, SITE_B, 24, 8,
                    password=SECRET_MARKER)
            store.set_rule(
                TENANT_A, SITE_A, 24, 8, hysteresis_hours=2,
                cooldown_seconds=600, escalation_tiers=3,
                label='Synthetic depot', actor='token=' + SECRET_MARKER)
            # No-op update does not add history; test redacted actor via delete
            # on a second small rule instead would alter state, so verify raw
            # bytes below after a redacted eval actor on a recovered state.
            self.assertEqual(store.list_history(TENANT_A),
                             history_before)

            columns = set()
            for table in (fuel.RULES_TABLE, fuel.STATES_TABLE,
                          fuel.HISTORY_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in ('secret', 'credential', 'password', 'token',
                              'cookie', 'authorization', 'api_key', 'header',
                              'forwarded', 'email'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'site_id', 'warning_hours', 'critical_hours',
                'hysteresis_hours', 'cooldown_seconds', 'escalation_tiers',
                'label', 'revision', 'created_at', 'updated_at',
                'active_level', 'escalation_tier', 'last_alert_at',
                'last_alert_level', 'last_evaluated_at',
                'last_hours_to_reserve', 'last_reading_id', 'event_id',
                'action', 'actor', 'at', 'detail',
            })

            store.close()
            store.close()
            self.assertNotIn(
                SECRET_MARKER.encode('utf-8'), path.read_bytes())

            reopened = fuel.PilotFuelThresholdStore(
                path, now=lambda: BASE + 600 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_rule(TENANT_A, SITE_A), rule)
            self.assertEqual(reopened.get_state(TENANT_A, SITE_A),
                             state_before)
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            # Cooldown/tier state survives reopen: exact boundary emits repeat.
            continued = reopened.evaluate(
                TENANT_A, SITE_A,
                {'hours_to_reserve': 20, 'reading_id': 'rd-persist-3'},
                actor='token=' + SECRET_MARKER)
            self.assertTrue(continued['alert_emitted'])
            self.assertEqual(continued['alerts'][0]['trigger'],
                             'repeat_alert')
            self.assertEqual(continued['escalation_tier'], 2)
            self.assertEqual(continued['evaluated_at'],
                             iso(BASE + 600 * SECOND))
            self.assertEqual(continued['last_alert_at'],
                             iso(BASE + 600 * SECOND))
            self.assertEqual(continued['alerts'][0]['emitted_at'],
                             iso(BASE + 600 * SECOND))
            history_after = reopened.list_history(TENANT_A)
            self.assertEqual(len(history_after), 4)
            self.assertEqual(history_after[-1]['action'], 'alert_emitted')
            self.assertEqual(history_after[-1]['actor'], fuel.REDACTED)
            self.assertEqual(reopened.get_state(
                TENANT_A, SITE_A)['escalation_tier'], 2)
            # Append-only trigger persisted across reopen.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_threshold_history SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_fuel_threshold_history'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_after)
            reopened.close()
            self.assertNotIn(
                SECRET_MARKER.encode('utf-8'), path.read_bytes())

    def test_concurrent_rule_limit_and_evaluation_serialization(self):
        store = fuel.PilotFuelThresholdStore(
            ':memory:', now=FakeClock(BASE), max_rules_per_tenant=3)
        self.addCleanup(store.close)

        def create(index):
            return store.set_rule(
                TENANT_A, f'site_{index}', 24, 8,
                cooldown_seconds=0, escalation_tiers=3)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(create, index) for index in range(8)]
            successes = 0
            limit_errors = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except fuel.FuelThresholdLimitError:
                    limit_errors += 1
        self.assertEqual((successes, limit_errors), (3, 5))
        self.assertEqual(len(store.list_rules(TENANT_A)), 3)
        created_events = store.list_history(
            TENANT_A, action='rule_created')
        self.assertEqual(len(created_events), 3)
        # Updating an existing rule at the limit still succeeds.
        existing_site = store.list_rules(TENANT_A)[0]['site_id']
        updated = store.set_rule(
            TENANT_A, existing_site, 26, 8,
            cooldown_seconds=0, escalation_tiers=3)
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(len(store.list_rules(TENANT_A)), 3)

        # Concurrent evaluations serialize state and escalation tier changes.
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda index: store.evaluate(
                    TENANT_A, existing_site, 20,
                    actor=f'worker-{index}'),
                range(12)))
        self.assertEqual(len(results), 12)
        self.assertTrue(all(item['active_level'] == 'warning'
                            for item in results))
        self.assertTrue(all(item['alert_emitted'] for item in results))
        tiers = Counter(item['escalation_tier'] for item in results)
        self.assertEqual(tiers, Counter({3: 10, 1: 1, 2: 1}))
        state = store.get_state(TENANT_A, existing_site)
        self.assertEqual(state['active_level'], 'warning')
        self.assertEqual(state['escalation_tier'], 3)
        self.assertEqual(state['last_evaluated_at'], iso(BASE))
        history = store.list_history(TENANT_A, existing_site)
        self.assertEqual(len(history), 1 + 1 + 12)
        self.assertEqual(
            [item['action'] for item in history].count('alert_emitted'),
            12)
        self.assertEqual(len(store.list_history(TENANT_B)), 0)

    def test_clock_formats_import_schema_and_commercial_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = fuel.PilotFuelThresholdStore(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_rule = aware.set_rule(TENANT_A, SITE_A, 24, 8)
        self.assertEqual(aware_rule['created_at'], iso(BASE))
        epoch = fuel.PilotFuelThresholdStore(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.set_rule(
            TENANT_A, SITE_A, 24, 8)['updated_at'], iso(BASE))
        iso_clock = fuel.PilotFuelThresholdStore(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.set_rule(
            TENANT_A, SITE_A, 24, 8)['updated_at'], iso(BASE))
        naive = fuel.PilotFuelThresholdStore(
            ':memory:', now=lambda: datetime(2026, 12, 21))
        self.addCleanup(naive.close)
        with self.assertRaises(fuel.FuelThresholdError) as caught:
            naive.set_rule(TENANT_A, SITE_A, 24, 8)
        self.assertEqual(str(caught.exception),
                         'Fuel threshold clock is invalid')

        source = Path(fuel.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        allowed_imports = {
            '__future__', 'collections.abc', 'datetime', 'decimal', 'json',
            'math', 'pathlib', 're', 'sqlite3', 'threading', 'time',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed_imports,
                             imported - allowed_imports)
        forbidden_import_prefixes = (
            'urllib', 'http', 'socket', 'ssl', 'smtplib', 'subprocess',
            'requests', 'ftplib', 'telnetlib', 'dns', 'asyncio',
        )
        for forbidden in forbidden_import_prefixes:
            self.assertFalse(any(
                name == forbidden or name.startswith(forbidden + '.')
                for name in imported), (forbidden, imported))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system', 'run',
                    'check_output', 'exec', 'eval',
                }, name)

        # Evaluation result is dry-run JSON-safe and has no commercial fields.
        store = fuel.PilotFuelThresholdStore(
            ':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        store.set_rule(TENANT_A, SITE_A, 24, 8)
        result = store.evaluate(TENANT_A, SITE_A, 20)
        blob = json.dumps(result, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'payment', 'revenue', '$', 'usd', 'customer',
                       'commitment'):
            self.assertNotIn(marker, blob)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertTrue(result['dry_run'])
        self.assertFalse(result['sending_performed'])
        self.assertEqual(result['external_calls'], 0)
        self.assertTrue(result['alert_emitted'])
        self.assertEqual(set(fuel.LEVELS),
                         {'ok', 'warning', 'critical'})
        self.assertIn(result['active_level'], fuel.LEVELS)


if __name__ == '__main__':
    unittest.main()

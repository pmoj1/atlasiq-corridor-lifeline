"""A500 deterministic synthetic tests for pilot access agent backend.

Temp private SQLite/in-memory fixtures, injected clocks and synthetic
caller-supplied labels/rules only. No real permits, authorities, roads,
customers, fees, network, email, provider, LLM or deployment calls.
"""

import ast
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECRET_MARKER = 'SYNTHETIC-A500-SECRET-MARKER-63'
SECRET_TEXT = 'password=' + SECRET_MARKER
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
COMBO_A = 'Synthetic Combination A'
COMBO_B = 'Synthetic Combination B'
ROUTE_1 = 'Synthetic Route 1'
ROUTE_2 = 'Synthetic Route 2'
SITE_1 = 'Synthetic Site One'
CORRIDOR_1 = 'Synthetic Corridor One'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self):
        self._counts = {}

    def __call__(self, prefix):
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index + 1:024x}'


def rule_payload(**overrides):
    payload = {
        'rule_label': 'Synthetic rule',
        'vehicle_combination': COMBO_A,
        'route_label': ROUTE_1,
        'effect': 'allow',
        'conditions': {},
    }
    payload.update(overrides)
    return payload


def add_rule(agent, tenant=TENANT_A, **overrides):
    return agent.create_rule(tenant, **rule_payload(**overrides))


def add_readiness(agent, tenant=TENANT_A, **overrides):
    payload = {
        'site_label': SITE_1,
        'corridor_label': CORRIDOR_1,
        'route_label': ROUTE_1,
        'route_role': 'alternate',
        'status': 'ready',
    }
    payload.update(overrides)
    return agent.record_route_readiness(tenant, **payload)


class ConstructorStorageAndGuardTests(unittest.TestCase):
    def test_constants_constructor_private_storage_and_guards(self):
        self.assertEqual(access.RULE_EFFECTS,
                         ('allow', 'conditional', 'deny'))
        self.assertEqual(access.LEGALITY_DECISIONS,
                         ('legal', 'conditional', 'illegal', 'unknown'))
        self.assertEqual(access.ROUTE_ROLES, ('primary', 'alternate'))
        self.assertEqual(access.ROUTE_STATUSES,
                         ('ready', 'degraded', 'closed', 'unknown'))
        self.assertIn('DRAFT', access.DRAFT_NOTICE)
        self.assertIn('not legal advice', access.DRAFT_NOTICE.lower())
        self.assertIs(access.AccessAgent, access.PilotAccessAgent)
        self.assertIs(access.AccessAgentStore, access.PilotAccessAgent)
        self.assertIs(access.RAVLegalityEngine, access.PilotAccessAgent)
        self.assertIs(access.evaluate_rav_legality,
                      access.evaluate_legality_rules)
        self.assertIs(access.diff_conditions, access.diff_condition_snapshots)
        mem = access.PilotAccessAgent(':memory:', now=FakeClock(BASE))
        self.addCleanup(mem.close)
        cls = access.PilotAccessAgent
        self.assertIs(cls.create_legality_rule, cls.create_rule)
        self.assertIs(cls.add_rule, cls.create_rule)
        self.assertIs(cls.evaluate_rav_legality, cls.evaluate_legality)
        self.assertIs(cls.build_legality_matrix, cls.legality_matrix)
        self.assertIs(cls.alternate_route_readiness,
                      cls.assess_alternate_routes)
        self.assertIs(cls.weekly_conditions_diff,
                      cls.diff_operating_conditions)
        self.assertIs(cls.clearance_flags, cls.invalidated_clearances)
        self.assertIs(cls.draft_permit_pack,
                      cls.generate_permit_pack_draft)
        self.assertIs(cls.audit_log, cls.list_audit)
        with self.assertRaises(access.AccessAgentValidationError):
            mem.create_rule(
                TENANT_A, rule_label='Empty combo', vehicle_combination='   ',
                route_label=ROUTE_1, effect='allow')
        with self.assertRaises(access.AccessAgentSecretError):
            mem.create_rule(
                SECRET_TEXT, rule_label='Synthetic', vehicle_combination=COMBO_A,
                route_label=ROUTE_1, effect='allow')

        for bad_now in (42, 'clock', []):
            with self.assertRaises(access.AccessAgentValidationError):
                access.PilotAccessAgent(':memory:', now=bad_now)
        for bad_ids in (42, 'ids', []):
            with self.assertRaises(access.AccessAgentValidationError):
                access.PilotAccessAgent(':memory:', id_generator=bad_ids)
        for bad_limit in (None, 0, -1, True, 1.5, '2', 5001):
            with self.assertRaises(access.AccessAgentValidationError):
                access.PilotAccessAgent(
                    ':memory:', max_rules_per_tenant=bad_limit)
        for bad_path in ('', '\x00bad'):
            with self.assertRaises(access.AccessAgentStorageError):
                access.PilotAccessAgent(bad_path)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-access' / 'pilot.sqlite3'
            with access.PilotAccessAgent(
                    path, now=FakeClock(BASE),
                    id_generator=DeterministicIds()) as agent:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                created = add_rule(agent)
                self.assertRegex(
                    created['rule_id'], access.RULE_ID_PATTERN)
                with self.assertRaises(TypeError):
                    agent.create_rule(
                        TENANT_A, rule_label='x', vehicle_combination=COMBO_A,
                        route_label=ROUTE_1, effect='allow', unexpected=1)
            agent.close()
            with self.assertRaises(access.AccessAgentStorageError):
                add_rule(agent)

            symlink = root / 'link.sqlite3'
            symlink.symlink_to(path)
            with self.assertRaises(access.AccessAgentStorageError):
                access.PilotAccessAgent(symlink)
            with self.assertRaises(access.AccessAgentStorageError):
                access.PilotAccessAgent(root)

        source = Path(access.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'datetime', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
        }
        self.assertTrue(imported <= allowed, imported - allowed)
        self.assertIn('from .tenant_auth import prepare_private_sqlite',
                      source)
        forbidden = (
            'requests', 'urllib', 'http', 'socket', 'smtplib', 'email',
            'openai', 'anthropic', 'httpx', 'aiohttp', 'subprocess',
            'webbrowser', 'ftplib', 'telnetlib', 'xmlrpc',
        )
        for word in forbidden:
            self.assertNotIn(f'import {word}', source)
            self.assertNotIn(f'from {word}', source)
        self.assertIsNone(re.search(r'\b(?:curl|wget)\b', source))


class RavLegalityMatrixTests(unittest.TestCase):
    def test_rule_engine_decision_precedence_matrix_and_validation(self):
        agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds())
        self.addCleanup(agent.close)

        allow = add_rule(
            agent, rule_label='Allow synthetic combo on route 1',
            effect='allow', conditions={'escort_required': False})
        cond = add_rule(
            agent, rule_label='Conditional synthetic combo on route 1',
            effect='conditional', conditions={'escort_required': True})
        deny = add_rule(
            agent, rule_label='Deny synthetic combo in synthetic alert',
            effect='deny',
            conditions={'escort_required': False, 'weather_alert': True})
        self.assertEqual(allow['effect'], 'allow')

        # No matching rule -> unknown, never an all-clear.
        result = agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_B, route_label='Synthetic Route 3',
            conditions={})
        self.assertEqual(result['decision'], 'unknown')
        self.assertFalse(result['legal'])
        self.assertTrue(result['is_unknown'])
        self.assertFalse(result['llm_used'])
        self.assertFalse(result['real_legal_advice'])
        self.assertEqual(result['engine'], 'caller_supplied_rules_engine')

        # Allow only.
        result = agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_A, route_label=ROUTE_1,
            conditions={'escort_required': False})
        self.assertEqual(result['decision'], 'legal')
        self.assertTrue(result['legal'])

        # Conditional rule matches -> conditional.
        result = agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_A, route_label=ROUTE_1,
            conditions={'escort_required': True})
        self.assertEqual(result['decision'], 'conditional')
        self.assertFalse(result['legal'])

        # Both allow and deny match -> deny takes precedence (fail-closed).
        result = agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_A, route_label=ROUTE_1,
            conditions={'escort_required': False, 'weather_alert': True})
        self.assertEqual(result['decision'], 'illegal')
        self.assertTrue(result['is_illegal'])
        self.assertEqual(result['decision_rule'], 'any_deny_match')
        self.assertIn(deny['rule_id'], result['matched_rule_ids'])
        self.assertIn(allow['rule_id'], result['matched_rule_ids'])

        wildcard = add_rule(
            agent, rule_label='Wildcard allow for other synthetic routes',
            vehicle_combination='*', route_label='*', effect='allow',
            conditions={}, required_documents=['Synthetic Doc Wild'])
        self.assertEqual(wildcard['effect'], 'allow')
        self.assertEqual(wildcard['vehicle_combination'], '*')
        self.assertTrue(wildcard['vehicle_combination_wildcard'])
        self.assertTrue(wildcard['route_wildcard'])
        self.assertFalse(wildcard['real_legal_rule_claimed'])
        self.assertFalse(wildcard['llm_used'])
        self.assertEqual(wildcard['external_calls'], 0)

        # Wildcard rule matches only its allowed scope and gives legal.
        result = agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_B, route_label='Synthetic Route 3',
            conditions={})
        self.assertEqual(result['decision'], 'legal')
        self.assertIn(wildcard['rule_id'], result['matched_rule_ids'])

        # No matching rule -> unknown, never an all-clear (separate tenant/rules).
        unknown_agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds())
        self.addCleanup(unknown_agent.close)
        result = unknown_agent.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO_B,
            route_label='Synthetic Route 3', conditions={})
        self.assertEqual(result['decision'], 'unknown')
        self.assertFalse(result['legal'])
        self.assertTrue(result['is_unknown'])
        self.assertFalse(result['llm_used'])
        self.assertFalse(result['real_legal_advice'])
        self.assertEqual(result['engine'], 'caller_supplied_rules_engine')

        # Pure helper matches stored engine semantics and bool != int.
        pure = access.evaluate_legality_rules(
            [
                {'rule_id': 'r1', 'rule_label': 'Bool rule',
                 'vehicle_combination': COMBO_A, 'route_label': ROUTE_1,
                 'conditions': {'flag': True}, 'effect': 'allow'},
                {'rule_id': 'r2', 'rule_label': 'Int rule',
                 'vehicle_combination': COMBO_A, 'route_label': ROUTE_1,
                 'conditions': {'flag': 1}, 'effect': 'deny'},
            ],
            vehicle_combination=COMBO_A, route_label=ROUTE_1,
            conditions={'flag': True})
        self.assertEqual(pure['decision'], 'legal')
        self.assertEqual(pure['matched_rule_ids'], ['r1'])

        # Matrix dimensions + deterministic summary + nested cells.
        matrix = agent.legality_matrix(
            TENANT_A, vehicle_combinations=[COMBO_A, COMBO_B],
            routes=[ROUTE_1, 'Synthetic Route 3'],
            conditions=[
                {'escort_required': False},
                {'escort_required': True},
                {'escort_required': False, 'weather_alert': True},
            ])
        self.assertEqual(matrix['summary']['total'], 2 * 2 * 3)
        self.assertEqual(
            sum(matrix['summary'][key] for key in access.LEGALITY_DECISIONS),
            matrix['summary']['total'])
        self.assertEqual(len(matrix['entries']), 12)
        self.assertEqual(
            set(matrix['matrix'][COMBO_A][ROUTE_1][0]),
            set(matrix['entries'][0]))
        self.assertEqual(
            matrix['matrix'][COMBO_A][ROUTE_1][0]['decision'], 'legal')
        self.assertEqual(
            matrix['matrix'][COMBO_A][ROUTE_1][1]['decision'], 'conditional')
        self.assertEqual(
            matrix['matrix'][COMBO_A][ROUTE_1][2]['decision'], 'illegal')
        self.assertFalse(matrix['llm_used'])

        # List/get/filter tenant scoping.
        listed = agent.list_rules(TENANT_A, effect='deny')
        self.assertEqual(listed['total'], 1)
        self.assertEqual(listed['items'][0]['rule_id'], deny['rule_id'])
        self.assertEqual(agent.list_rules(TENANT_B)['total'], 0)
        self.assertIsNone(agent.get_rule(TENANT_B, allow['rule_id']))
        self.assertIsNotNone(agent.get_rule(TENANT_A, allow['rule_id']))

        # Duplicate explicit rule id conflict; per-tenant limit; validation.
        explicit_id = 'ravrule_' + 'a' * 24
        add_rule(agent, rule_id=explicit_id, rule_label='Explicit rule')
        with self.assertRaises(access.AccessAgentConflictError):
            add_rule(agent, rule_id=explicit_id, rule_label='Duplicate')
        limited = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE), max_rules_per_tenant=1)
        self.addCleanup(limited.close)
        add_rule(limited)
        with self.assertRaises(access.AccessAgentLimitError):
            add_rule(limited, rule_label='Second rule')

        for bad_effect in ('legal', 'allow_all', '', None, 1):
            with self.assertRaises(access.AccessAgentValidationError):
                add_rule(agent, effect=bad_effect)
        for bad_conditions in (
                {'password': SECRET_TEXT}, {'flag': SECRET_TEXT},
                {'x': float('nan')}, {'x': [1, 2]}, {'x': {'y': 'z'}},
                'not-a-mapping', {'k': object()}, {SECRET_TEXT: 'x'}):
            with self.assertRaises(access.AccessAgentValidationError):
                add_rule(agent, conditions=bad_conditions)
        with self.assertRaises(access.AccessAgentSecretError) as caught:
            add_rule(agent, rule_label=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(access.AccessAgentValidationError):
            add_rule(agent, required_documents='Synthetic Doc Not List')
        with self.assertRaises(access.AccessAgentSecretError):
            add_rule(agent, required_documents=[SECRET_TEXT])
        # Secret-like actor is redacted, never echoed/stored raw.
        redacted = add_rule(agent, actor=SECRET_TEXT,
                            rule_label='Redacted actor rule')
        self.assertEqual(redacted['created_by'], '[REDACTED]')
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        # Matrix validation limits / invalid inputs.
        with self.assertRaises(access.AccessAgentValidationError):
            agent.legality_matrix(
                TENANT_A, vehicle_combinations=[], routes=[ROUTE_1])
        with self.assertRaises(access.AccessAgentValidationError):
            agent.legality_matrix(
                TENANT_A, vehicle_combinations=[COMBO_A],
                routes=[ROUTE_1], conditions=[{'a': 1}, 'bad'])


class AlternateRouteReadinessTests(unittest.TestCase):
    def test_alternate_route_readiness_grouping_legality_and_isolation(self):
        agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds())
        self.addCleanup(agent.close)

        empty = agent.assess_alternate_routes(TENANT_A)
        self.assertFalse(empty['has_data'])
        self.assertEqual(empty['readiness'], 'unknown')
        self.assertEqual(empty['groups'], [])

        add_rule(agent, effect='allow')
        add_rule(agent, effect='conditional', conditions={'escort': True})
        add_rule(agent, effect='deny', conditions={'weather_alert': True})

        r1 = add_readiness(agent, route_label=ROUTE_1, status='ready')
        r2 = add_readiness(agent, route_label=ROUTE_2, status='ready')
        primary = add_readiness(
            agent, route_label='Synthetic Primary', route_role='primary',
            status='ready')
        # Newer snapshot for route 2 replaces earlier latest but history kept.
        clock_value = BASE + timedelta(hours=1)
        agent._now = FakeClock(clock_value)
        r2_new = add_readiness(agent, route_label=ROUTE_2, status='closed')
        self.assertNotEqual(r1['readiness_id'], r2['readiness_id'])
        self.assertEqual(len(agent.list_route_readiness(TENANT_A)['items']), 4)

        # Stored latest: route 1 ready, route 2 closed; legality conditional.
        result = agent.assess_alternate_routes(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            vehicle_combination=COMBO_A, conditions={'escort': True})
        self.assertTrue(result['has_data'])
        self.assertEqual(result['count'], 1)
        group = result['groups'][0]
        self.assertEqual(group['site_label'], SITE_1)
        self.assertEqual(group['corridor_label'], CORRIDOR_1)
        self.assertEqual(group['primary_count'], 1)
        self.assertEqual(group['alternate_count'], 2)
        self.assertEqual(group['readiness'], 'conditional')
        self.assertTrue(group['alternate_usable'])
        routes = {item['route_label']: item for item in group['routes']}
        self.assertEqual(routes[ROUTE_1]['effective_readiness'], 'conditional')
        self.assertEqual(routes[ROUTE_2]['effective_readiness'], 'blocked')
        self.assertEqual(routes[ROUTE_2]['recorded_status'], 'closed')
        self.assertEqual(routes['Synthetic Primary']['route_role'], 'primary')
        self.assertEqual(result['effective_state_counts']['blocked'], 1)

        # No matching legality rule -> unknown, never ready.
        unknown = agent.assess_alternate_routes(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            vehicle_combination=COMBO_B, conditions={})
        self.assertEqual(unknown['readiness'], 'unknown')

        # Direct caller-supplied route maps work without persistence.
        direct = agent.assess_alternate_routes(
            TENANT_B, routes=[{
                'site_label': 'Synthetic Site Two',
                'corridor_label': 'Synthetic Corridor Two',
                'route_label': 'Synthetic Alt Two',
                'route_role': 'alternate',
                'status': 'ready',
            }])
        self.assertEqual(direct['count'], 1)
        self.assertEqual(direct['groups'][0]['readiness'], 'ready')
        self.assertTrue(direct['has_data'])
        self.assertFalse(direct['groups'][0]['real_road_status_verified'])
        # Persisted tenant A data is isolated from tenant B filters.
        self.assertEqual(agent.assess_alternate_routes(TENANT_B)['count'], 0)

        # Explicit id conflict, filters, invalid values, secret rejection.
        explicit = 'rdy_' + 'b' * 24
        add_readiness(agent, readiness_id=explicit)
        with self.assertRaises(access.AccessAgentConflictError):
            add_readiness(agent, readiness_id=explicit)
        only_alts = agent.list_route_readiness(
            TENANT_A, route_role='alternate')
        self.assertTrue(all(
            item['route_role'] == 'alternate'
            for item in only_alts['items']))
        with self.assertRaises(access.AccessAgentValidationError):
            add_readiness(agent, route_role='spare')
        with self.assertRaises(access.AccessAgentValidationError):
            add_readiness(agent, status='open')
        with self.assertRaises(access.AccessAgentSecretError):
            add_readiness(agent, route_label=SECRET_TEXT)
        with self.assertRaises(access.AccessAgentValidationError):
            agent.assess_alternate_routes(
                TENANT_A, routes=[{'site_label': SITE_1}])
        self.assertNotIn(SECRET_MARKER, json.dumps(only_alts))


class WeeklyConditionsDiffAndClearanceTests(unittest.TestCase):
    def test_weekly_conditions_diff_invalidated_clearances_and_isolation(self):
        agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds())
        self.addCleanup(agent.close)

        week1 = '2026-12-21'
        week2 = '2026-12-28'
        snap1 = agent.record_operating_conditions(
            TENANT_A, week1,
            {'escort_required': False, 'bridge_limit_t': 60,
             'weather_alert': 'none', 'road_surface': 'synthetic_dry'})
        snap2 = agent.record_operating_conditions(
            TENANT_A, week2,
            {'escort_required': True, 'bridge_limit_t': 55,
             'weather_alert': 'none', 'flood_watch': True})
        self.assertEqual(snap1['week_start'], week1)
        self.assertEqual(snap2['week_start'], week2)
        self.assertNotEqual(snap1['snapshot_id'], snap2['snapshot_id'])
        with self.assertRaises(access.AccessAgentConflictError):
            agent.record_operating_conditions(
                TENANT_A, week1, {'escort_required': False})
        # Same week independently for tenant B.
        agent.record_operating_conditions(
            TENANT_B, week1, {'escort_required': False})
        self.assertEqual(
            agent.list_operating_conditions(TENANT_B)['total'], 1)

        all_clear = agent.create_clearance(
            TENANT_A, clearance_label='Synthetic all-conditions clearance')
        escort = agent.create_clearance(
            TENANT_A, clearance_label='Synthetic escort clearance',
            condition_keys=['escort_required'])
        bridge = agent.create_clearance(
            TENANT_A, clearance_label='Synthetic bridge clearance',
            condition_keys=['bridge_limit_t'],
            vehicle_combination=COMBO_A)
        other_scope = agent.create_clearance(
            TENANT_A, clearance_label='Other site clearance',
            condition_keys=['escort_required'], site_label='Synthetic Site X')
        tenant_b_clearance = agent.create_clearance(
            TENANT_B, clearance_label='Tenant B clearance',
            condition_keys=['escort_required'])
        self.assertTrue(all_clear['depends_on_all_conditions'])
        self.assertFalse(escort['depends_on_all_conditions'])
        self.assertEqual(escort['condition_keys'], ['escort_required'])
        self.assertFalse(other_scope['real_clearance_verified'])
        self.assertFalse(tenant_b_clearance['real_clearance_verified'])

        diff = agent.diff_operating_conditions(
            TENANT_A, previous_week_start=week1, current_week_start=week2)
        self.assertEqual(diff['added_keys'], ['flood_watch'])
        self.assertEqual(diff['removed_keys'], ['road_surface'])
        self.assertEqual(diff['changed_keys'],
                         ['bridge_limit_t', 'escort_required'])
        self.assertEqual(diff['changed']['bridge_limit_t'],
                         {'previous': 60, 'current': 55})
        self.assertEqual(diff['unchanged_count'], 1)
        self.assertEqual(diff['change_count'], 4)
        self.assertTrue(diff['has_changes'])
        self.assertTrue(diff['material_change'])
        flags = {
            item['clearance_id']: item
            for item in diff['invalidated_clearances']}
        self.assertIn(all_clear['clearance_id'], flags)
        self.assertIn(escort['clearance_id'], flags)
        self.assertIn(bridge['clearance_id'], flags)
        self.assertIn(other_scope['clearance_id'], flags)
        self.assertNotIn(tenant_b_clearance['clearance_id'], flags)
        self.assertEqual(
            flags[escort['clearance_id']]['changed_keys'],
            ['escort_required'])
        self.assertEqual(
            flags[bridge['clearance_id']]['changed_keys'],
            ['bridge_limit_t'])
        self.assertEqual(diff['invalidated_clearance_count'], 4)
        self.assertEqual(
            set(diff['invalidated_clearance_labels']),
            {'Synthetic all-conditions clearance',
             'Synthetic escort clearance', 'Synthetic bridge clearance',
             'Other site clearance'})
        self.assertEqual(
            diff['invalidated_clearance_flags'], diff['invalidated_clearances'])

        # Vehicle filter excludes vehicle-specific clearance for other vehicle.
        other_vehicle_diff = agent.diff_operating_conditions(
            TENANT_A, previous_week_start=week1, current_week_start=week2,
            vehicle_combination=COMBO_B)
        other_ids = {
            item['clearance_id']
            for item in other_vehicle_diff['invalidated_clearances']}
        self.assertNotIn(bridge['clearance_id'], other_ids)
        self.assertIn(all_clear['clearance_id'], other_ids)

        # Scoped snapshots must match exact scope; auto previous-week diff.
        agent.record_operating_conditions(
            TENANT_A, week1, {'route_note_flag': 'alpha'},
            site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1)
        agent.record_operating_conditions(
            TENANT_A, week2, {'route_note_flag': 'alpha'},
            site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1)
        scoped = agent.weekly_operating_conditions_diff(
            TENANT_A, week_start=week2, site_label=SITE_1,
            corridor_label=CORRIDOR_1, route_label=ROUTE_1)
        self.assertFalse(scoped['has_changes'])
        self.assertEqual(scoped['invalidated_clearance_count'], 0)
        # No prior week for week1 -> not found, never invented.
        with self.assertRaises(access.AccessAgentNotFoundError):
            agent.weekly_operating_conditions_diff(
                TENANT_A, week_start=week1, site_label=SITE_1,
                corridor_label=CORRIDOR_1, route_label=ROUTE_1)
        # Scoped diff only flags clearances matching that scope (or global).
        agent.record_operating_conditions(
            TENANT_A, '2027-01-04', {'escort_required': False},
            site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1)
        agent.record_operating_conditions(
            TENANT_A, '2027-01-11', {'escort_required': True},
            site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1)
        scoped_flags = agent.diff_operating_conditions(
            TENANT_A, previous_week_start='2027-01-04',
            current_week_start='2027-01-11', site_label=SITE_1,
            corridor_label=CORRIDOR_1, route_label=ROUTE_1)
        self.assertTrue(scoped_flags['has_changes'])
        scoped_ids = {
            item['clearance_id']
            for item in scoped_flags['invalidated_clearances']}
        self.assertIn(all_clear['clearance_id'], scoped_ids)
        self.assertIn(escort['clearance_id'], scoped_ids)
        self.assertNotIn(bridge['clearance_id'], scoped_ids)
        self.assertNotIn(other_scope['clearance_id'], scoped_ids)
        with self.assertRaises(access.AccessAgentValidationError):
            agent.diff_operating_conditions(
                TENANT_A, previous_week_start=week2,
                current_week_start=week1)
        with self.assertRaises(access.AccessAgentNotFoundError):
            agent.diff_operating_conditions(
                TENANT_A, previous_week_start=week1,
                current_week_start=week2, site_label='Synthetic Missing')

        # Direct invalidated_clearances helper with changed keys.
        direct = agent.invalidated_clearances(
            TENANT_A, changed_keys=['bridge_limit_t'],
            vehicle_combination=COMBO_A)
        direct_ids = {
            item['clearance_id'] for item in direct['invalidated_clearances']}
        self.assertIn(bridge['clearance_id'], direct_ids)
        self.assertIn(all_clear['clearance_id'], direct_ids)
        self.assertNotIn(escort['clearance_id'], direct_ids)

        # Pure helper diff+clearance flags.
        pure = access.diff_condition_snapshots(
            {'a': 1, 'b': 'x'}, {'a': 2, 'c': True},
            clearances=[
                {'clearance_id': 'c1', 'clearance_label': 'L1',
                 'condition_keys': ['a']},
                {'clearance_id': 'c2', 'clearance_label': 'L2',
                 'condition_keys': ['b']},
                {'clearance_id': 'c3', 'clearance_label': 'L3',
                 'condition_keys': ['z']},
            ])
        self.assertEqual(pure['added_keys'], ['c'])
        self.assertEqual(pure['removed_keys'], ['b'])
        self.assertEqual(pure['changed_keys'], ['a'])
        self.assertEqual(
            [item['clearance_id'] for item in pure['invalidated_clearances']],
            ['c1', 'c2'])

        # Clearance list filters and tenant isolation.
        self.assertEqual(
            len(agent.list_clearances(TENANT_A)['items']), 4)
        self.assertEqual(
            len(agent.list_clearances(TENANT_B)['items']), 1)
        filtered = agent.list_clearances(TENANT_A, site_label=SITE_1)
        self.assertTrue(all(
            item['site_key'] in (None, 'synthetic site one')
            for item in filtered['items']))

        # Secret/control validation fixed errors non-echoing.
        with self.assertRaises(access.AccessAgentSecretError) as caught:
            agent.record_operating_conditions(
                TENANT_A, '2027-01-04', {'bridge_limit_t': SECRET_TEXT})
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(access.AccessAgentSecretError):
            agent.record_operating_conditions(
                TENANT_A, '2027-01-04', {SECRET_TEXT: 'x'})
        with self.assertRaises(access.AccessAgentSecretError):
            agent.create_clearance(
                TENANT_A, clearance_label=SECRET_TEXT)
        with self.assertRaises(access.AccessAgentValidationError):
            agent.record_operating_conditions(
                TENANT_A, 'bad-date', {'a': 1})
        with self.assertRaises(access.AccessAgentValidationError):
            agent.create_clearance(
                TENANT_A, clearance_label='x', condition_keys='not-list')
        with self.assertRaises(access.AccessAgentValidationError):
            access.diff_condition_snapshots({'a': 1}, {'a': 1},
                                            clearances='bad')


class PermitPackDraftTests(unittest.TestCase):
    def test_permit_pack_draft_checklist_documents_flags_and_isolation(self):
        agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds())
        self.addCleanup(agent.close)
        allow = add_rule(
            agent, rule_label='Synthetic allow with document',
            effect='allow',
            conditions={'escort_required': False, 'weather_alert': False},
            required_documents=['Synthetic Rule Document'])
        add_rule(
            agent, rule_label='Synthetic deny with document',
            effect='deny', conditions={'weather_alert': True},
            required_documents=['Synthetic Deny Document'])
        add_readiness(agent, status='ready')
        add_readiness(agent, route_label=ROUTE_2, status='ready')
        agent.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False, 'weather_alert': False})
        agent.record_operating_conditions(
            TENANT_A, '2026-12-28',
            {'escort_required': False, 'weather_alert': False})
        clearance = agent.create_clearance(
            TENANT_A, clearance_label='Synthetic clearance',
            condition_keys=['escort_required'])

        pack = agent.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1, vehicle_combination=COMBO_A,
            conditions={'escort_required': False, 'weather_alert': False},
            week_start='2026-12-28',
            required_documents=['Synthetic Caller Document',
                                'Synthetic Caller Document'])
        self.assertTrue(pack['pack_id'].startswith('pack_'))
        self.assertRegex(pack['pack_id'], access.PACK_ID_PATTERN)
        self.assertEqual(pack['status'], 'draft')
        self.assertEqual(pack['lodgement_status'], 'not_lodged')
        self.assertFalse(pack['lodged'])
        self.assertFalse(pack['submitted'])
        self.assertFalse(pack['lodgement_performed'])
        self.assertTrue(pack['human_lodgement_required'])
        self.assertTrue(pack['human_lodges'])
        self.assertTrue(pack['draft_only'])
        self.assertTrue(pack['modelled'])
        self.assertTrue(pack['synthetic_only'])
        self.assertFalse(pack['real_permit_claimed'])
        self.assertFalse(pack['real_legal_advice_claimed'])
        self.assertFalse(pack['llm_used'])
        self.assertFalse(pack['network_used'])
        self.assertEqual(pack['external_calls'], 0)
        self.assertEqual(pack['legality']['decision'], 'legal')
        self.assertEqual(pack['alternate_route_readiness_state'], 'ready')
        self.assertFalse(pack['operating_conditions_diff']['has_changes'])
        self.assertEqual(pack['operating_conditions_diff']
                         ['invalidated_clearance_count'], 0)
        self.assertIn('NOT LODGED', pack['pack_text'])
        self.assertIn('no lodgement', pack['pack_text'].lower())
        self.assertIn('HUMAN LODGEMENT REQUIRED: true', pack['pack_text'])
        self.assertIn('LLM not used', pack['pack_text'])
        self.assertIn(access.DRAFT_NOTICE, pack['pack_text'])
        self.assertTrue(clearance['clearance_id'].startswith('clr_'))

        labels = [doc['document_label'] for doc in pack['documents']]
        self.assertEqual(labels, [
            'Synthetic draft permit pack cover sheet',
            'Synthetic Caller Document',
            'Synthetic Rule Document',
        ])
        for doc in pack['documents']:
            self.assertEqual(doc['status'], 'draft_placeholder')
            self.assertEqual(doc['document_status'], 'draft_placeholder')
            self.assertFalse(doc['lodged'])
            self.assertTrue(doc['requires_human_completion'])
            self.assertTrue(doc['draft'])
            self.assertTrue(doc['synthetic_only'])
        self.assertEqual(pack['documents'][0]['source'],
                         'generated_draft_cover_sheet')
        self.assertEqual(pack['documents'][1]['source'],
                         'caller_supplied_required_documents')
        self.assertEqual(pack['documents'][2]['source'],
                         'caller_supplied_rule')
        checklist_ids = [item['item_id'] for item in pack['checklist']]
        self.assertEqual(checklist_ids, [
            'rules_engine_evaluated',
            'rav_legality_decision',
            'alternate_route_readiness',
            'operating_conditions_diff_reviewed',
            'draft_documents_prepared',
            'human_review_and_lodgement',
        ])
        checklist = {item['item_id']: item for item in pack['checklist']}
        self.assertEqual(checklist['rav_legality_decision']['status'],
                         'complete')
        self.assertEqual(checklist['alternate_route_readiness']['status'],
                         'complete')
        self.assertEqual(
            checklist['human_review_and_lodgement']['status'],
            'human_action_required')
        self.assertTrue(pack['ready_for_human_lodgement'])

        # Stored draft round-trips and is tenant-isolated.
        fetched = agent.get_permit_pack_draft(TENANT_A, pack['pack_id'])
        self.assertEqual(fetched, pack)
        self.assertIsNone(agent.get_permit_pack_draft(
            TENANT_B, pack['pack_id']))
        listed = agent.list_permit_pack_drafts(TENANT_A)
        self.assertEqual(listed['total'], 1)
        self.assertEqual(listed['items'][0]['pack_id'], pack['pack_id'])
        self.assertEqual(
            agent.list_permit_pack_drafts(TENANT_B)['total'], 0)

        # Conditional + conditions change invalidation -> not ready, blocks.
        change_pack = agent.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1, vehicle_combination=COMBO_A,
            conditions={'escort_required': True, 'weather_alert': False})
        self.assertEqual(change_pack['legality']['decision'], 'unknown')
        self.assertFalse(change_pack['ready_for_human_lodgement'])
        self.assertIsNone(change_pack['operating_conditions_diff'])
        change_checklist = {
            item['item_id']: item for item in change_pack['checklist']}
        self.assertEqual(
            change_checklist['rav_legality_decision']['status'],
            'needs_human_review')
        self.assertEqual(change_checklist['draft_documents_prepared']
                         ['status'], 'complete')
        self.assertIn('Synthetic draft permit pack cover sheet',
                      [doc['document_label'] for doc in change_pack['documents']])
        self.assertEqual(
            change_checklist['operating_conditions_diff_reviewed']['status'],
            'needs_human_review')

        # Deny rule -> blocked checklist and draft document from matched rule.
        denied = agent.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1, vehicle_combination=COMBO_A,
            conditions={'escort_required': False, 'weather_alert': True},
            week_start='2026-12-28',
            required_documents=['Synthetic Caller Document'])
        self.assertEqual(denied['legality']['decision'], 'illegal')
        denied_check = {
            item['item_id']: item for item in denied['checklist']}
        self.assertEqual(denied_check['rav_legality_decision']['status'],
                         'blocked')
        self.assertFalse(denied['ready_for_human_lodgement'])
        self.assertIn('Synthetic Deny Document',
                      [doc['document_label'] for doc in denied['documents']])
        self.assertNotIn('Synthetic Rule Document',
                         [doc['document_label'] for doc in denied['documents']])
        self.assertIn('Synthetic Caller Document',
                      [doc['document_label'] for doc in denied['documents']])

        # Weekly condition change + invalidated clearance appears in pack.
        agent.record_operating_conditions(
            TENANT_A, '2027-01-04',
            {'escort_required': True, 'weather_alert': False})
        flagged = agent.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, corridor_label=CORRIDOR_1,
            route_label=ROUTE_1, vehicle_combination=COMBO_A,
            conditions={'escort_required': True, 'weather_alert': False},
            week_start='2027-01-04', required_documents=['Synthetic Caller Document'])
        self.assertEqual(
            flagged['operating_conditions_diff']['invalidated_clearance_count'],
            1)
        self.assertEqual(
            flagged['operating_conditions_diff']
            ['invalidated_clearance_labels'],
            ['Synthetic clearance'])
        flagged_check = {
            item['item_id']: item for item in flagged['checklist']}
        self.assertEqual(
            flagged_check['operating_conditions_diff_reviewed']['status'],
            'action_required')
        self.assertFalse(flagged['ready_for_human_lodgement'])
        # Not lodgement network flags remain false even when flagged.
        self.assertFalse(flagged['lodged'])
        self.assertFalse(flagged['network_used'])
        self.assertEqual(flagged['external_calls'], 0)

        # Explicit pack ID conflict + per-tenant duplicate id allowed.
        explicit = 'pack_' + 'c' * 24
        first = agent.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
            vehicle_combination=COMBO_A, pack_id=explicit)
        self.assertEqual(first['pack_id'], explicit)
        with self.assertRaises(access.AccessAgentConflictError):
            agent.generate_permit_pack_draft(
                TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
                vehicle_combination=COMBO_A, pack_id=explicit)
        tenant_b_pack = agent.generate_permit_pack_draft(
            TENANT_B, site_label=SITE_1, route_label=ROUTE_1,
            vehicle_combination=COMBO_A, pack_id=explicit)
        self.assertEqual(tenant_b_pack['pack_id'], explicit)
        self.assertEqual(tenant_b_pack['legality']['decision'], 'unknown')
        self.assertIsNotNone(agent.get_permit_pack_draft(TENANT_B, explicit))

        # Secret document labels rejected non-echoing; limits enforced.
        with self.assertRaises(access.AccessAgentSecretError) as caught:
            agent.generate_permit_pack_draft(
                TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
                vehicle_combination=COMBO_A,
                required_documents=[SECRET_TEXT])
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        limited = access.PilotAccessAgent(
            ':memory:', now=FakeClock(BASE), max_packs_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        limited.generate_permit_pack_draft(
            TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
            vehicle_combination=COMBO_A)
        with self.assertRaises(access.AccessAgentLimitError):
            limited.generate_permit_pack_draft(
                TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
                vehicle_combination=COMBO_A)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            agent.list_permit_pack_drafts(TENANT_A)))


class AuditPersistenceAndTriggerTests(unittest.TestCase):
    def test_tenant_isolation_audit_append_only_triggers_and_reopen(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            path = Path(raw_tmp) / 'private-access' / 'pilot.sqlite3'
            with access.PilotAccessAgent(
                    path, now=FakeClock(BASE),
                    id_generator=DeterministicIds()) as agent:
                rule_a = add_rule(agent, tenant=TENANT_A,
                                  rule_id='ravrule_' + 'd' * 24,
                                  rule_label='Tenant A rule')
                rule_b = add_rule(agent, tenant=TENANT_B,
                                  rule_id='ravrule_' + 'd' * 24,
                                  rule_label='Tenant B rule')
                self.assertEqual(rule_a['tenant_id'], TENANT_A)
                self.assertEqual(rule_b['tenant_id'], TENANT_B)
                add_readiness(agent, tenant=TENANT_A)
                add_readiness(agent, tenant=TENANT_B)
                snap_a = agent.record_operating_conditions(
                    TENANT_A, '2026-12-21', {'flag': 'a'})
                agent.record_operating_conditions(
                    TENANT_B, '2026-12-21', {'flag': 'b'})
                agent.create_clearance(
                    TENANT_A, clearance_label='Tenant A clearance')
                agent.generate_permit_pack_draft(
                    TENANT_A, site_label=SITE_1, route_label=ROUTE_1,
                    vehicle_combination=COMBO_A,
                    required_documents=['Synthetic Audit Document'])

                audit_a = agent.list_audit(TENANT_A)
                audit_b = agent.list_audit(TENANT_B)
                self.assertEqual(audit_a['total'], 5)
                self.assertEqual(audit_b['total'], 3)
                self.assertTrue(all(
                    item['tenant_id'] == TENANT_A
                    for item in audit_a['items']))
                self.assertTrue(all(
                    item['tenant_id'] == TENANT_B
                    for item in audit_b['items']))
                self.assertEqual(
                    [item['action'] for item in audit_a['items']],
                    ['rule_created', 'route_readiness_recorded',
                     'operating_conditions_recorded', 'clearance_created',
                     'permit_pack_draft_generated'])
                self.assertEqual(audit_a['items'][0]['action'],
                                 'rule_created')
                self.assertEqual(audit_a['items'][-1]['action'],
                                 'permit_pack_draft_generated')
                filtered = agent.list_audit(
                    TENANT_A, entity_type='permit_pack')
                self.assertEqual(filtered['count'], 1)
                paged = agent.list_audit(TENANT_A, limit=2, offset=1)
                self.assertEqual(len(paged['items']), 2)
                self.assertEqual(paged['total'], 5)

                # Audit cross-tenant filters return nothing for A-only id.
                self.assertEqual(
                    agent.list_audit(
                        TENANT_B, entity_id=snap_a['snapshot_id'])['total'], 0)
                with self.assertRaises(access.AccessAgentValidationError):
                    agent.list_audit(TENANT_A, action='unknown_action')
                with self.assertRaises(access.AccessAgentValidationError):
                    agent.list_audit(TENANT_A, entity_type='unknown')
                with self.assertRaises(access.AccessAgentValidationError):
                    agent.list_audit(TENANT_A, entity_id='bad\nid')

                # Triggers reject UPDATE/DELETE on every retained table.
                tables = [
                    access.RULES_TABLE, access.ROUTE_READINESS_TABLE,
                    access.CONDITIONS_TABLE, access.CLEARANCES_TABLE,
                    access.PACKS_TABLE, access.PACK_DOCUMENTS_TABLE,
                    access.EVENTS_TABLE,
                ]
                for table in tables:
                    with self.assertRaises(sqlite3.IntegrityError):
                        agent._db.execute(
                            f'DELETE FROM {table} WHERE tenant_id=?',
                            (TENANT_A,))
                    agent._db.rollback()
                    with self.assertRaises(sqlite3.IntegrityError):
                        agent._db.execute(
                            f'UPDATE {table} SET tenant_id=tenant_id '
                            'WHERE tenant_id=?', (TENANT_A,))
                    agent._db.rollback()

                # Unknown keyword args rejected by signatures.
                with self.assertRaises(TypeError):
                    agent.record_route_readiness(
                        TENANT_A, site_label=SITE_1,
                        corridor_label=CORRIDOR_1, route_label=ROUTE_1,
                        extra='nope')

            # Persistence after close/reopen: same records, audit intact.
            with access.PilotAccessAgent(
                    path, now=FakeClock(BASE + timedelta(days=1))) as reopened:
                self.assertEqual(
                    reopened.get_rule(TENANT_A, rule_a['rule_id'])
                    ['rule_label'], 'Tenant A rule')
                self.assertEqual(
                    reopened.list_audit(TENANT_A)['total'], 5)
                self.assertEqual(
                    reopened.list_route_readiness(TENANT_A)['total'], 1)
                self.assertEqual(
                    reopened.list_operating_conditions(TENANT_A)['total'], 1)
                self.assertEqual(
                    reopened.list_clearances(TENANT_A)['total'], 1)
                self.assertEqual(
                    reopened.list_permit_pack_drafts(TENANT_A)['total'], 1)
                # Reopen clock does not mutate stored snapshots.
                snap = reopened.list_operating_conditions(TENANT_A)['items'][0]
                self.assertEqual(snap['conditions'], {'flag': 'a'})
                self.assertTrue(snap['synthetic_only'])
                self.assertFalse(snap['real_operating_conditions_verified'])

            # Closed store rejects every public operation with fixed error.
            with self.assertRaises(access.AccessAgentStorageError):
                reopened.list_audit(TENANT_A)
            with self.assertRaises(access.AccessAgentStorageError):
                reopened.assess_alternate_routes(TENANT_A)


if __name__ == '__main__':
    unittest.main()

"""A520 deterministic synthetic tests for tenant-scoped pilot agent health.

Temp private SQLite files and fixed injected clocks only; synthetic caller-
supplied fixtures; no real customers/suppliers/roads/contacts, secrets,
network, provider/LLM calls, email/buyer contact, deployment or external
actions. Covers per-agent healthy/degraded/unavailable statuses from seeded
state, tenant isolation, missing/corrupt/incomplete store fail-closed fixed
secret-free reasons, no agent-state mutation, honest synthetic/modelled labels
and static no-network/read-only contract. NOT YET READY FOR PILOTS retained.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_health as health
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline.pilot_agent_runtime import PilotAgentRuntime

T0 = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a520_alpha'
TENANT_B = 'ten_a520_bravo'
TENANT_C = 'ten_a520_charlie'
SECRET_MARKER = 'SYNTHETIC-A520-SECRET-MARKER-7d3e'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
RUNTIME_MARKER_A = 'SYNTHETIC-A520-RUNTIME-OBJECTIVE-ALPHA'
RUNTIME_MARKER_B = 'SYNTHETIC-A520-RUNTIME-OBJECTIVE-BRAVO'

EXPECTED_COMPONENT_KEYS = {
    'agent', 'status', 'reason', 'tenant_scoped', 'scope', 'read_only',
    'labels', 'external_calls', 'counts',
}
FORBIDDEN_IMPORTS = {
    'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx', 'smtplib',
    'email', 'ftplib', 'telnetlib', 'subprocess', 'asyncio', 'xmlrpc',
    'websocket', 'aiohttp', 'openai', 'anthropic',
}


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self):
        self._counts = {}

    def __call__(self, prefix):
        count = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = count
        return prefix + format(count, '024x')


def mrwa_payload(source_id='MRWA-A520-1', road='Synthetic Corridor A520'):
    return {
        'id': source_id,
        'road': road,
        'location': 'Synthetic section near Example',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'traffic_impact': 'Heavy',
        'updated_at': '23/12/2026 08:30:00',
        'detail': 'Synthetic fixture only; not a real road closure.',
    }


def brief_inputs(prefix):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': prefix + ' synthetic reserve signal',
            'site_id': prefix + '-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0,
            'p80_hours': 12.0,
        },
        'runway': {
            'measured_at': measured,
            'hours_to_reserve': 10.0,
            'safety_buffer_hours': 2.0,
        },
        'moves': [{
            'code': 'bring_forward',
            'label': prefix + ' bring delivery forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def chase_args(prefix, **overrides):
    value = {
        'supplier_id': 'sup_' + ('a' if prefix == 'a' else 'b') * 24,
        'supplier_label': 'Synthetic Supplier ' + prefix.upper(),
        'docket_reference': 'SYN-A520-DOCKET-' + prefix.upper(),
        'subject_label': 'Synthetic Load A520-' + prefix.upper(),
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner-' + prefix,
    }
    value.update(overrides)
    return value


def file_snapshot(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir()) if path.is_file()
    }


def seed_shared_store(data_dir):
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    pilot_path = str(data_dir / 'pilot.sqlite3')
    markers = {}

    # Tenant A: healthy state in the five agent modules.
    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp(),
        id_generator=DeterministicIds())
    try:
        reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A520-A', 'Synthetic Corridor A520-A'),
            source_label='Synthetic A source',
            licence_label='Synthetic licence')
        reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A520-B', 'Synthetic Corridor A520-B'),
            source_label='Synthetic B source',
            licence_label='Synthetic licence')
        signal_b = reg.list_signals(TENANT_B)[0]
        reg.cancel_signal(
            TENANT_B, signal_b['signal_id'], actor='synthetic-b',
            at=T0 + timedelta(minutes=1))
    finally:
        reg.close()

    agent = access.PilotAccessAgent(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        agent.create_rule(
            TENANT_A, rule_label='Synthetic A rule',
            vehicle_combination='Synthetic Combination A',
            route_label='Synthetic Route A', effect='allow',
            conditions={'escort_required': False})
        agent.record_route_readiness(
            TENANT_A, site_label='Synthetic Site A',
            corridor_label='Synthetic Corridor A',
            route_label='Synthetic Route A', route_role='alternate',
            status='ready')
        agent.record_operating_conditions(
            TENANT_A, '2026-12-21', {'escort_required': False})
        agent.create_rule(
            TENANT_B, rule_label='Synthetic B rule only',
            vehicle_combination='Synthetic Combination B',
            route_label='Synthetic Route B', effect='allow',
            conditions={})
    finally:
        agent.close()

    store = briefs.PilotDecisionBriefsRegistry(
        pilot_path, now=lambda: T0, id_generator=DeterministicIds())
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            rec = store.propose_decision(
                tenant, actor='synthetic-' + prefix, at=T0,
                **brief_inputs(prefix))
            decision_id = rec['decision_id']
            store.approve_decision(
                tenant, decision_id, actor='synthetic-approver-' + prefix,
                at=T0 + timedelta(hours=1))
            store.execute_decision(
                tenant, decision_id, actor='synthetic-executor-' + prefix,
                at=T0 + timedelta(hours=2))
            if tenant == TENANT_A:
                store.log_outcome(
                    tenant, decision_id,
                    predicted={'hours_gained': 6.5, 'cost': 420.5},
                    actual={'hours_gained': 8.0, 'cost': 390.0},
                    savings={
                        'modelled': {
                            'amount': 111.5,
                            'unit_label': 'synthetic_aud'},
                        'measured': {
                            'amount': 99.25,
                            'unit_label': 'synthetic_aud'},
                    },
                    actor='synthetic-clerk-a',
                    at=T0 + timedelta(hours=3))
    finally:
        store.close()

    pred = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        pred.create_historical_event(
            TENANT_A, corridor_label='Synthetic Shared Corridor A520',
            duration_hours=4)
        pred.create_prediction_snapshot(
            TENANT_A, corridor_label='Synthetic Shared Corridor A520',
            hours_to_reserve=2, hours_to_empty=10,
            actor='synthetic-a')
        decision_pred = pred.list_predictions(TENANT_A)['items'][0]
        pred.record_prediction_outcome(
            TENANT_A, decision_pred['prediction_id'], actual_breach=True,
            actual_duration_hours=4, actor='synthetic-a')
        pred.create_historical_event(
            TENANT_B, corridor_label='Synthetic Shared Corridor A520',
            duration_hours=8)
    finally:
        pred.close()

    chaser_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        chaser_store.create_chase(TENANT_A, **chase_args('a'))
        chase_b = chaser_store.create_chase(TENANT_B, **chase_args('b'))[
            'chase']
        chaser_store.raise_exception(
            TENANT_B, chase_b['chase_id'], exception_code='docket_missing',
            actor='synthetic-b', at=T0 + timedelta(minutes=1))
    finally:
        chaser_store.close()

    # Runtime: shared ledger rows deliberately contain synthetic markers from
    # both tenants; health must never read/count/leak them as tenant state.
    runtime = PilotAgentRuntime(
        audit_path=pilot_path, now=FakeClock(T0),
        id_generator=DeterministicIds())
    try:
        run_a = runtime.run(
            RUNTIME_MARKER_A + ' synthetic objective', context={},
            tool_names=['watcher.scan'])
        run_b = runtime.run(
            RUNTIME_MARKER_B + ' synthetic objective', context={},
            tool_names=['watcher.scan'])
        markers['run_a'] = run_a['run_id']
        markers['run_b'] = run_b['run_id']
    finally:
        runtime.close()
    return markers


class PilotAgentHealthTests(unittest.TestCase):

    def test_statuses_from_seeded_state_and_tenant_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'health-data'
            markers = seed_shared_store(data_dir)
            pilot_path = data_dir / 'pilot.sqlite3'
            before_files = file_snapshot(data_dir)
            before_bytes = pilot_path.read_bytes()

            agg = health.PilotAgentHealthAggregator(
                str(pilot_path), now=FakeClock(T0))
            self.addCleanup(agg.close)
            self.assertEqual(agg.list_agents(), health.AGENT_NAMES)
            self.assertEqual(health.AgentHealthAggregator,
                             health.PilotAgentHealthAggregator)
            self.assertEqual(health.PilotAgentHealth,
                             health.PilotAgentHealthAggregator)
            self.assertEqual(health.AgentHealthStore,
                             health.PilotAgentHealthAggregator)

            summary_a = agg.tenant_health(TENANT_A)
            summary_a_repeat = agg.tenant_health(TENANT_A, at=T0)
            self.assertEqual(summary_a, summary_a_repeat)
            self.assertEqual(summary_a['format'], health.HEALTH_FORMAT)
            self.assertEqual(summary_a['version'], health.HEALTH_VERSION)
            self.assertEqual(summary_a['tenant_id'], TENANT_A)
            self.assertEqual(summary_a['evaluated_at'],
                             T0.isoformat(timespec='microseconds'))
            self.assertEqual(summary_a['scope'], 'tenant')
            self.assertIs(summary_a['pilot_ready'], False)
            self.assertIs(summary_a['read_only'], True)
            self.assertEqual(summary_a['external_calls'], 0)
            self.assertIs(summary_a['network_used'], False)
            self.assertIs(summary_a['llm_used'], False)
            self.assertIn('synthetic_only', summary_a['labels'])
            self.assertIn('modelled', summary_a['labels'])
            self.assertIn('read_only', summary_a['labels'])
            self.assertIn('not a live service probe', summary_a['notice'])
            self.assertEqual(summary_a['overall_status'], 'degraded')
            self.assertEqual(summary_a['counts'], {
                'healthy': 5, 'degraded': 1, 'unavailable': 0})
            by_agent_a = {item['agent']: item
                          for item in summary_a['agents']}
            self.assertEqual([item['agent'] for item in summary_a['agents']],
                             list(health.AGENT_NAMES))
            for component in summary_a['agents']:
                self.assertEqual(set(component), EXPECTED_COMPONENT_KEYS)
                self.assertIs(component['read_only'], True)
                self.assertEqual(component['external_calls'], 0)
                self.assertEqual(component['labels'],
                                 ['synthetic_only', 'modelled'])
            self.assertEqual(by_agent_a['signal_watcher']['status'],
                             'healthy')
            self.assertEqual(by_agent_a['signal_watcher']['reason'],
                             'state_readable')
            self.assertEqual(by_agent_a['signal_watcher']['counts'], {
                'signals': 1, 'active_or_detected': 1, 'events': 1})
            self.assertEqual(by_agent_a['access_agent']['status'], 'healthy')
            self.assertEqual(by_agent_a['access_agent']['counts']['rules'],
                             1)
            self.assertEqual(
                by_agent_a['access_agent']['counts']['route_readiness'], 1)
            self.assertEqual(
                by_agent_a['access_agent']['counts'][
                    'operating_conditions'], 1)
            self.assertEqual(by_agent_a['decision_briefs']['status'],
                             'healthy')
            self.assertEqual(
                by_agent_a['decision_briefs']['counts']['executed_decisions'],
                1)
            self.assertEqual(
                by_agent_a['decision_briefs']['counts']['outcomes'], 1)
            self.assertEqual(
                by_agent_a['decision_briefs']['counts']['ledger_entries'], 2)
            self.assertEqual(by_agent_a['closure_predictor']['status'],
                             'healthy')
            self.assertEqual(
                by_agent_a['closure_predictor']['counts']['predictions'], 1)
            self.assertEqual(
                by_agent_a['closure_predictor']['counts']['outcomes'], 1)
            self.assertEqual(by_agent_a['supplier_chaser']['status'],
                             'healthy')
            self.assertEqual(
                by_agent_a['supplier_chaser']['counts']['active_chases'], 1)
            self.assertEqual(by_agent_a['supplier_chaser']['counts']['exceptions'],
                             0)
            runtime_a = by_agent_a['agent_runtime']
            self.assertEqual(runtime_a['status'], 'degraded')
            self.assertEqual(runtime_a['reason'],
                             'runtime_state_not_tenant_scoped')
            self.assertIs(runtime_a['tenant_scoped'], False)
            self.assertEqual(runtime_a['scope'], 'shared')
            self.assertIsNone(runtime_a['counts'])

            summary_b = agg.tenant_health(TENANT_B, at=T0)
            by_agent_b = {item['agent']: item
                          for item in summary_b['agents']}
            self.assertEqual(summary_b['overall_status'], 'degraded')
            self.assertEqual(summary_b['counts'], {
                'healthy': 0, 'degraded': 6, 'unavailable': 0})
            self.assertEqual(by_agent_b['signal_watcher']['status'],
                             'degraded')
            self.assertEqual(by_agent_b['signal_watcher']['reason'],
                             'no_active_signals')
            self.assertEqual(by_agent_b['signal_watcher']['counts'], {
                'signals': 1, 'active_or_detected': 0, 'events': 2})
            self.assertEqual(by_agent_b['access_agent']['status'], 'degraded')
            self.assertEqual(by_agent_b['access_agent']['reason'],
                             'access_state_incomplete')
            self.assertEqual(by_agent_b['access_agent']['counts']['rules'], 1)
            self.assertEqual(
                by_agent_b['access_agent']['counts']['route_readiness'], 0)
            self.assertEqual(
                by_agent_b['access_agent']['counts'][
                    'operating_conditions'], 0)
            self.assertEqual(by_agent_b['decision_briefs']['status'],
                             'degraded')
            self.assertEqual(by_agent_b['decision_briefs']['reason'],
                             'no_recorded_outcomes')
            self.assertEqual(
                by_agent_b['decision_briefs']['counts']['outcomes'], 0)
            self.assertEqual(by_agent_b['closure_predictor']['status'],
                             'degraded')
            self.assertEqual(by_agent_b['closure_predictor']['reason'],
                             'no_prediction_snapshots')
            self.assertEqual(
                by_agent_b['closure_predictor']['counts']['predictions'], 0)
            self.assertEqual(by_agent_b['supplier_chaser']['status'],
                             'degraded')
            self.assertEqual(by_agent_b['supplier_chaser']['reason'],
                             'open_chaser_exceptions')
            self.assertEqual(
                by_agent_b['supplier_chaser']['counts']['exceptions'], 1)
            self.assertEqual(by_agent_b['agent_runtime']['status'],
                             'degraded')
            self.assertEqual(by_agent_b['agent_runtime']['reason'],
                             'runtime_state_not_tenant_scoped')

            # Empty tenant C is degraded with no tenant data for all five and
            # the shared runtime gap; no tenant A/B counts leak into it.
            summary_c = agg.tenant_health(TENANT_C, at=T0)
            self.assertEqual(summary_c['counts'], {
                'healthy': 0, 'degraded': 6, 'unavailable': 0})
            for component in summary_c['agents']:
                self.assertEqual(component['status'], 'degraded')
                if component['agent'] == 'agent_runtime':
                    self.assertEqual(component['reason'],
                                     'runtime_state_not_tenant_scoped')
                else:
                    self.assertEqual(component['reason'], 'no_tenant_data')
                    self.assertTrue(all(
                        value == 0
                        for value in component['counts'].values()))

            # No cross-tenant IDs, tenant names, runtime markers or run IDs in
            # either tenant's summary; runtime rows are never counted/leaked.
            blob_a = json.dumps(summary_a, sort_keys=True)
            blob_b = json.dumps(summary_b, sort_keys=True)
            blob_c = json.dumps(summary_c, sort_keys=True)
            for value in (TENANT_B, 'Synthetic B', RUNTIME_MARKER_A,
                          RUNTIME_MARKER_B, markers['run_a'],
                          markers['run_b']):
                self.assertNotIn(value, blob_a)
                self.assertNotIn(value, blob_c)
            for value in (TENANT_A, 'Synthetic A', RUNTIME_MARKER_A,
                          RUNTIME_MARKER_B, markers['run_a'],
                          markers['run_b']):
                self.assertNotIn(value, blob_b)
                self.assertNotIn(value, blob_c)
            self.assertNotIn(TENANT_B, blob_a)
            self.assertIn(TENANT_A, blob_a)

            self.assertEqual(agg.agent_health(TENANT_A, 'signal_watcher'),
                             by_agent_a['signal_watcher'])
            self.assertEqual(
                agg.get_agent_health(TENANT_B, 'supplier_chaser'),
                by_agent_b['supplier_chaser'])
            self.assertEqual(agg.health_summary(TENANT_A, at=T0), summary_a)
            self.assertEqual(agg.summary(TENANT_A, at=T0), summary_a)

            # Health evaluation is read-only: bytes, directory entries and
            # DB triggers/state are unchanged after all reads.
            self.assertEqual(pilot_path.read_bytes(), before_bytes)
            self.assertEqual(file_snapshot(data_dir), before_files)
            connection = sqlite3.connect(str(pilot_path))
            try:
                before_counts = {
                    table: connection.execute(
                        f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                    for table in (
                        watcher.SIGNALS_TABLE, watcher.EVENTS_TABLE,
                        access.RULES_TABLE, access.EVENTS_TABLE,
                        briefs.DECISIONS_TABLE, briefs.OUTCOMES_TABLE,
                        predictor.AUDIT_TABLE, chaser.ITEMS_TABLE,
                        chaser.EVENTS_TABLE, 'pilot_agent_runs',
                        'pilot_agent_events')
                }
            finally:
                connection.close()
            agg.tenant_health(TENANT_A, at=T0 + timedelta(hours=1))
            conn = sqlite3.connect(str(pilot_path))
            try:
                after_counts = {
                    table: conn.execute(
                        f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                    for table in before_counts
                }
            finally:
                conn.close()
            self.assertEqual(after_counts, before_counts)
            self.assertEqual(pilot_path.read_bytes(), before_bytes)
            self.assertEqual(file_snapshot(data_dir), before_files)

            agg.close()
            try:
                agg.tenant_health(TENANT_A)
                self.fail('Expected closed aggregator rejection')
            except health.AgentHealthError as exc:
                self.assertEqual(str(exc),
                                 'Agent health aggregator is closed')

    def test_missing_corrupt_and_incomplete_store_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = FakeClock(T0)

            # Missing path: no file is created and all components unavailable.
            missing = root / 'does-not-exist.sqlite3'
            agg_missing = health.PilotAgentHealthAggregator(
                str(missing), now=clock)
            summary = agg_missing.tenant_health(TENANT_A)
            self.assertFalse(missing.exists())
            self.assertEqual(summary['overall_status'], 'unavailable')
            self.assertEqual(summary['counts'], {
                'healthy': 0, 'degraded': 0, 'unavailable': 6})
            for component in summary['agents']:
                self.assertEqual(component['status'], 'unavailable')
                self.assertEqual(component['reason'], 'store_missing')
                self.assertIsNone(component['counts'])
                self.assertEqual(component['read_only'], True)
                self.assertEqual(component['external_calls'], 0)
            self.assertIs(
                next(item for item in summary['agents']
                     if item['agent'] == 'agent_runtime')['tenant_scoped'],
                False)
            blob = json.dumps(summary, sort_keys=True)
            self.assertNotIn(str(missing), blob)
            self.assertNotIn(SECRET_MARKER, blob)

            # Corrupt non-SQLite bytes: fixed store_corrupt reason, no echo,
            # corrupt file bytes untouched.
            corrupt = root / 'corrupt.sqlite3'
            corrupt_bytes = (
                b'SYNTHETIC-A520-CORRUPT-NOT-SQLITE-' + SECRET_MARKER.encode())
            corrupt.write_bytes(corrupt_bytes)
            agg_corrupt = health.PilotAgentHealthAggregator(
                str(corrupt), now=clock)
            corrupt_summary = agg_corrupt.tenant_health(TENANT_B)
            self.assertEqual(corrupt_summary['overall_status'],
                             'unavailable')
            self.assertEqual(corrupt_summary['counts'], {
                'healthy': 0, 'degraded': 0, 'unavailable': 6})
            for component in corrupt_summary['agents']:
                self.assertEqual(component['status'], 'unavailable')
                self.assertEqual(component['reason'], 'store_corrupt')
                self.assertIsNone(component['counts'])
            corrupt_blob = json.dumps(corrupt_summary, sort_keys=True)
            for value in ('SYNTHETIC-A520-CORRUPT', SECRET_MARKER,
                          str(corrupt), 'file is not a database'):
                self.assertNotIn(value, corrupt_blob)
            self.assertEqual(corrupt.read_bytes(), corrupt_bytes)

            # Empty but valid SQLite file with none of the required tables:
            # all components fail closed as schema_incomplete.
            empty_db = root / 'empty-valid.sqlite3'
            conn = sqlite3.connect(str(empty_db))
            try:
                conn.execute('CREATE TABLE sentinel (value TEXT)')
                conn.execute("INSERT INTO sentinel VALUES ('synthetic')")
                conn.commit()
            finally:
                conn.close()
            empty_before = empty_db.read_bytes()
            agg_empty = health.PilotAgentHealthAggregator(
                str(empty_db), now=clock)
            empty_summary = agg_empty.tenant_health(TENANT_A)
            self.assertEqual(empty_summary['overall_status'], 'unavailable')
            self.assertEqual(empty_summary['counts'], {
                'healthy': 0, 'degraded': 0, 'unavailable': 6})
            for component in empty_summary['agents']:
                self.assertEqual(component['status'], 'unavailable')
                self.assertEqual(component['reason'], 'schema_incomplete')
                self.assertIsNone(component['counts'])
            self.assertEqual(empty_db.read_bytes(), empty_before)

            # Partial schema with only signal tables for tenant A: signal
            # component is healthy, every missing component unavailable.
            partial_db = root / 'partial.sqlite3'
            reg = watcher.PilotSignalWatcherRegistry(
                str(partial_db), now=lambda: T0.timestamp(),
                id_generator=DeterministicIds())
            try:
                reg.ingest_deterministic(
                    TENANT_A, 'main_roads_wa_closure',
                    mrwa_payload('MRWA-A520-PARTIAL', 'Synthetic Corridor P'),
                    source_label='Synthetic partial source',
                    licence_label='Synthetic licence')
            finally:
                reg.close()
            partial_before = partial_db.read_bytes()
            agg_partial = health.PilotAgentHealthAggregator(
                str(partial_db), now=clock)
            partial_summary = agg_partial.tenant_health(TENANT_A)
            partial_by_agent = {
                item['agent']: item for item in partial_summary['agents']}
            self.assertEqual(partial_summary['overall_status'], 'degraded')
            self.assertEqual(partial_summary['counts'], {
                'healthy': 1, 'degraded': 0, 'unavailable': 5})
            self.assertEqual(
                partial_by_agent['signal_watcher']['status'], 'healthy')
            for name in ('access_agent', 'decision_briefs',
                         'closure_predictor', 'supplier_chaser',
                         'agent_runtime'):
                self.assertEqual(partial_by_agent[name]['status'],
                                 'unavailable')
                self.assertEqual(partial_by_agent[name]['reason'],
                                 'schema_incomplete')
                self.assertIsNone(partial_by_agent[name]['counts'])
            self.assertEqual(partial_db.read_bytes(), partial_before)

            # Directory and symlink paths fail closed with fixed reason and no
            # filesystem mutation.
            directory = root / 'directory-store'
            directory.mkdir()
            dir_summary = health.PilotAgentHealthAggregator(
                str(directory), now=clock).tenant_health(TENANT_A)
            self.assertEqual(dir_summary['overall_status'], 'unavailable')
            self.assertTrue(all(
                item['reason'] == 'store_unavailable'
                for item in dir_summary['agents']))
            link = root / 'link.sqlite3'
            link.symlink_to(missing)
            link_summary = health.PilotAgentHealthAggregator(
                str(link), now=clock).tenant_health(TENANT_A)
            self.assertEqual(link_summary['overall_status'], 'unavailable')
            self.assertTrue(all(
                item['reason'] == 'store_unavailable'
                for item in link_summary['agents']))
            self.assertFalse(missing.exists())

    def test_labels_validation_errors_and_static_no_network_readonly(self):
        source = Path(health.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                if node.module:
                    imported.add(node.module.split('.')[0])
        self.assertFalse(imported & FORBIDDEN_IMPORTS,
                         imported & FORBIDDEN_IMPORTS)
        self.assertIsNone(re.search(
            r'(?i)\b(?:INSERT\s+INTO|UPDATE\s+[A-Za-z_]+\s+SET|'
            r'DELETE\s+FROM|CREATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE)\b',
            source))
        self.assertIn('NOT YET READY FOR PILOTS', health.__doc__)
        self.assertEqual(health.AGENT_NAMES, (
            'signal_watcher', 'access_agent', 'decision_briefs',
            'closure_predictor', 'supplier_chaser', 'agent_runtime'))
        self.assertEqual(health.STATUSES,
                         ('healthy', 'degraded', 'unavailable'))
        self.assertIn('pilot_ready', source)
        self.assertIn("'pilot_ready': False", source)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'empty.sqlite3'
            # Invalid constructor/clock/input errors are fixed/secret-free.
            for bad_now in (42, 'clock', []):
                with self.assertRaises(health.AgentHealthValidationError):
                    health.PilotAgentHealthAggregator(str(path), now=bad_now)
            for bad_path in (None, 42, '', []):
                with self.assertRaises(health.AgentHealthValidationError):
                    health.PilotAgentHealthAggregator(bad_path)
            agg = health.PilotAgentHealthAggregator(
                str(path), now=FakeClock(T0))
            self.addCleanup(agg.close)
            for call in (
                    lambda: agg.tenant_health(''),
                    lambda: agg.tenant_health(' tenant'),
                    lambda: agg.tenant_health(42),
                    lambda: agg.tenant_health(SECRET_ASSIGNMENT),
                    lambda: agg.agent_health(TENANT_A, 'unknown_agent'),
                    lambda: agg.agent_health(TENANT_A, SECRET_ASSIGNMENT),
                    lambda: agg.tenant_health(
                        TENANT_A, at=datetime(2026, 12, 23, 2, 0)),
                    lambda: agg.tenant_health(TENANT_A, at='not-a-time')):
                with self.assertRaises(health.AgentHealthError) as ctx:
                    call()
                message = str(ctx.exception)
                self.assertNotIn(SECRET_MARKER, message)
                self.assertLessEqual(len(message), 240)
                self.assertGreaterEqual(getattr(ctx.exception, 'status', 400),
                                        400)
            bad_clock = health.PilotAgentHealthAggregator(
                str(path), now=lambda: datetime(2026, 12, 23, 2, 0))
            with self.assertRaises(health.AgentHealthError) as ctx:
                bad_clock.tenant_health(TENANT_A)
            self.assertEqual(str(ctx.exception), 'Agent health clock is invalid')
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))

            # Output honestly labels synthetic/modelled/read-only and never
            # claims pilot readiness or external/network/LLM calls.
            summary = agg.tenant_health(TENANT_A, at=T0)
            self.assertEqual(summary['labels'],
                             ['synthetic_only', 'modelled', 'read_only'])
            self.assertIs(summary['pilot_ready'], False)
            self.assertIs(summary['network_used'], False)
            self.assertIs(summary['llm_used'], False)
            self.assertEqual(summary['external_calls'], 0)
            self.assertIn('not a readiness or pilot approval claim',
                          summary['notice'])
            for component in summary['agents']:
                self.assertEqual(component['labels'],
                                 ['synthetic_only', 'modelled'])
                self.assertIs(component['read_only'], True)
                self.assertEqual(component['external_calls'], 0)
            self.assertEqual(
                agg.agent_health(TENANT_A, 'agent_runtime')['scope'],
                'shared')
            self.assertIs(
                agg.agent_health(TENANT_A, 'agent_runtime')['tenant_scoped'],
                False)
            self.assertIsNone(
                agg.agent_health(TENANT_A, 'agent_runtime')['counts'])
            secret_error = None
            try:
                agg.tenant_health('tenant-' + SECRET_ASSIGNMENT)
            except health.AgentHealthError as exc:
                secret_error = exc
            self.assertIsInstance(secret_error, health.AgentHealthSecretError)
            self.assertNotIn(SECRET_MARKER, str(secret_error))


if __name__ == '__main__':
    unittest.main()

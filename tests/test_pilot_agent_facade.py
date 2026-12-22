"""A504 deterministic synthetic tests for read-only pilot agent facade.

Shared temp private SQLite file, injected clocks and synthetic caller-supplied
labels only. No real customers, permits, roads, suppliers, email, network,
LLM/provider, deployment or sending calls. Proves: composing the five agent
modules into one deterministic per-tenant summary, counts/status per agent,
fixed secret-free errors, cross-tenant denial, zero mutation of agent state,
read-only AST/call guard and modelled vs measured label preservation.
"""

import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser

BASE = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
FACADE_NOW = BASE + timedelta(hours=5)
TENANT_A = 'tenant_a504_alpha'
TENANT_B = 'tenant_b504_beta'
TENANT_EMPTY = 'tenant_a504_empty'
SECRET_MARKER = 'SYNTHETIC-A504-SECRET-MARKER-7c2'
SECRET_TEXT = 'password=' + SECRET_MARKER


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def decision_inputs(prefix):
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'{prefix} synthetic low fuel signal',
            'site_id': f'{prefix}-site-001',
            'observed_at': BASE - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0,
            'p80_hours': 12.0,
        },
        'runway': {
            'measured_at': BASE - timedelta(hours=2),
            'hours_to_reserve': 10.0,
            'safety_buffer_hours': 2.0,
        },
        'moves': [
            {
                'code': 'bring_forward',
                'label': 'Synthetic bring delivery forward',
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': 'synthetic_aud',
            },
            {
                'code': 'reduce_burn',
                'label': 'Synthetic reduce burn',
                'modelled_cost': 0.0,
                'modelled_lead_time_hours': 0.5,
                'modelled_hours_gained': 6.5,
            },
        ],
    }


def mrwa_fixture(identifier='MRWA-A504-1'):
    return {
        'id': identifier,
        'road': 'Synthetic Highway One',
        'location': 'Synthetic corridor section',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'traffic_impact': 'Heavy',
        'updated_at': '23/12/2026 08:30:00',
        'detail': 'Synthetic fixture for read-only facade tests only.',
    }


def seed_shared_database(path):
    """Seed both tenants through the five agents' public write APIs."""
    with signals.PilotSignalWatcherRegistry(
            path, now=FakeClock(BASE)) as store:
        first = store.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', mrwa_fixture(),
            source_label='Synthetic fixture source',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-seed-a', at=BASE)
        store.set_state(
            TENANT_A, first['signal_id'], 'active',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=1))
        store.ingest_deterministic(
            TENANT_B, 'unstructured_notice',
            {'text': 'Escorted-only travel on Great Northern Highway due to '
                     'shoulder scouring.',
             'title': 'Synthetic B notice'},
            source_label='Synthetic fixture source B',
            licence_label='Synthetic fixture licence not verified',
            corridor_labels=['Great Northern Highway'],
            actor='synthetic-seed-b', at=BASE)

    with access.PilotAccessAgent(path, now=FakeClock(BASE)) as store:
        store.create_rule(
            TENANT_A, rule_label='Synthetic allow rule',
            vehicle_combination='Synthetic Combination A',
            route_label='Synthetic Route One', effect='allow',
            conditions={'escort_required': False},
            required_documents=['Synthetic Caller Document'],
            actor='synthetic-seed-a', at=BASE)
        store.record_route_readiness(
            TENANT_A, site_label='Synthetic Site One',
            corridor_label='Synthetic Corridor One',
            route_label='Synthetic Route One', route_role='alternate',
            status='ready', actor='synthetic-seed-a', at=BASE)
        store.record_operating_conditions(
            TENANT_A, '2026-12-14',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-seed-a', at=BASE)
        store.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-seed-a', at=BASE)
        store.create_clearance(
            TENANT_A, clearance_label='Synthetic clearance',
            condition_keys=['escort_required'], actor='synthetic-seed-a',
            at=BASE)
        store.generate_permit_pack_draft(
            TENANT_A, site_label='Synthetic Site One',
            corridor_label='Synthetic Corridor One',
            route_label='Synthetic Route One',
            vehicle_combination='Synthetic Combination A',
            conditions={'escort_required': False},
            week_start='2026-12-21',
            required_documents=['Synthetic Caller Document'],
            actor='synthetic-seed-a', at=BASE)
        store.create_rule(
            TENANT_B, rule_label='Synthetic deny rule',
            vehicle_combination='Synthetic Combination B',
            route_label='Synthetic Route Two', effect='deny',
            conditions={}, actor='synthetic-seed-b', at=BASE)
        store.record_route_readiness(
            TENANT_B, site_label='Synthetic Site Two',
            corridor_label='Synthetic Corridor Two',
            route_label='Synthetic Route Two', route_role='alternate',
            status='degraded', actor='synthetic-seed-b', at=BASE)

    with decisions.PilotDecisionBriefsRegistry(
            path, now=FakeClock(BASE)) as store:
        store.propose_decision(
            TENANT_A, actor='synthetic-seed-a', at=BASE,
            **decision_inputs('a'))
        executed = store.propose_decision(
            TENANT_A, actor='synthetic-seed-a', at=BASE,
            **decision_inputs('b'))
        store.approve_decision(
            TENANT_A, executed['decision_id'], actor='synthetic-approver',
            at=BASE + timedelta(hours=1))
        store.execute_decision(
            TENANT_A, executed['decision_id'], actor='synthetic-executor',
            at=BASE + timedelta(hours=2))
        store.log_outcome(
            TENANT_A, executed['decision_id'],
            predicted={'hours_gained': 2.0, 'cost': 10.0},
            actual={'hours_gained': 3.0, 'cost': 8.0},
            savings={
                'modelled': {
                    'amount': 100.0, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 80.0, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-seed-a', at=BASE + timedelta(hours=3))
        store.propose_decision(
            TENANT_B, actor='synthetic-seed-b', at=BASE,
            **decision_inputs('c'))

    with closure.PilotClosurePredictorStore(
            path, now=FakeClock(BASE)) as store:
        for hours in (2, 4, 6, 8, 10, 12):
            store.create_historical_event(
                TENANT_A, corridor_label='Synthetic Corridor One',
                duration_hours=hours, actor='synthetic-seed-a',
                at=BASE - timedelta(days=1))
        prediction = store.create_prediction_snapshot(
            TENANT_A, corridor_label='Synthetic Corridor One',
            runway_hours=5.0, actor='synthetic-seed-a',
            at=BASE - timedelta(hours=12))
        store.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-seed-a',
            at=BASE - timedelta(hours=6))
        store.create_historical_event(
            TENANT_B, corridor_label='Synthetic Corridor Two',
            duration_hours=4.0, actor='synthetic-seed-b',
            at=BASE - timedelta(days=1))

    with chaser.PilotSupplierChaserStore(
            path, now=FakeClock(BASE)) as store:
        c1 = store.create_chase(
            TENANT_A, supplier_id='sup_' + 'a' * 24,
            supplier_label='Synthetic Supplier A',
            docket_reference='SYN-DOCKET-0001',
            subject_label='Synthetic Load One',
            chase_due_at=BASE + timedelta(hours=2),
            escalation_due_at=BASE + timedelta(hours=6),
            actor='synthetic-seed-a', at=BASE)['chase']
        draft = store.create_draft(
            TENANT_A, c1['chase_id'],
            body='Synthetic draft chase message fixture only.',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=10))
        store.approve_draft(
            TENANT_A, draft['draft']['draft_id'],
            approved_by='Synthetic Human Approver',
            at=BASE + timedelta(minutes=20))
        store.record_response(
            TENANT_A, c1['chase_id'], response_status='docket_provided',
            note='Synthetic response note.', actor='synthetic-seed-a',
            at=BASE + timedelta(minutes=30))
        c2 = store.create_chase(
            TENANT_A, supplier_id='sup_' + 'b' * 24,
            supplier_label='Synthetic Supplier B',
            docket_reference='SYN-DOCKET-0002',
            subject_label='Synthetic Load Two',
            chase_due_at=BASE + timedelta(hours=1),
            escalation_due_at=BASE + timedelta(hours=3),
            actor='synthetic-seed-a', at=BASE)['chase']
        store.create_draft(
            TENANT_A, c2['chase_id'],
            body='Synthetic pending draft chase message fixture only.',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=10))
        store.create_chase(
            TENANT_B, supplier_id='sup_' + 'c' * 24,
            supplier_label='Synthetic Supplier C',
            docket_reference='SYN-DOCKET-0003',
            subject_label='Synthetic Load Three',
            chase_due_at=BASE + timedelta(hours=2),
            escalation_due_at=BASE + timedelta(hours=4),
            actor='synthetic-seed-b', at=BASE)


def database_snapshot(path):
    connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        tables = [
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        ]
        snapshot = {}
        for table in tables:
            rows = connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            snapshot[table] = rows
        return snapshot
    finally:
        connection.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


_SHARED_TMP = None
_SHARED_PATH = None


def setUpModule():
    global _SHARED_TMP, _SHARED_PATH
    _SHARED_TMP = tempfile.TemporaryDirectory()
    _SHARED_PATH = Path(_SHARED_TMP.name) / 'pilot.sqlite3'
    seed_shared_database(_SHARED_PATH)


def tearDownModule():
    _SHARED_TMP.cleanup()


class FacadeConstructorAndGuardTests(unittest.TestCase):
    def test_constants_constructor_private_storage_guards_and_ast(self):
        self.assertEqual(facade.AGENT_ORDER, (
            'signal_watcher', 'access_agent', 'decision_briefs',
            'closure_predictor', 'supplier_chaser'))
        self.assertEqual(facade.AGENTS, facade.AGENT_ORDER)
        self.assertIs(facade.AgentFacade, facade.PilotAgentFacade)
        self.assertIs(facade.PilotAgentSummaryFacade,
                      facade.PilotAgentFacade)
        self.assertEqual(facade.PilotAgentFacade.agent_names(),
                         list(facade.AGENT_ORDER))
        self.assertIn('NOT YET READY', facade.FACADE_NOTICE)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(facade.AgentFacadeValidationError):
                facade.PilotAgentFacade(':memory:', now=bad_now)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-facade' / 'pilot.sqlite3'
            with facade.PilotAgentFacade(
                    path, now=FakeClock(FACADE_NOW)) as subject:
                info = subject.facade_info()
                self.assertTrue(info['read_only'])
                self.assertFalse(info['mutation_performed'])
                self.assertFalse(info['network_used'])
                self.assertFalse(info['llm_used'])
                self.assertEqual(info['external_calls'], 0)
                self.assertTrue(info['modelled_and_measured_labels_preserved'])
                self.assertTrue(info['not_yet_ready_for_pilots'])
                self.assertEqual(info['agent_order'], list(facade.AGENT_ORDER))
                self.assertEqual(
                    set(subject._attr_map), set(facade.AGENT_ORDER))
                self.assertEqual(
                    subject.signal_watcher.__class__.__name__,
                    'PilotSignalWatcherRegistry')
                self.assertEqual(
                    subject.access_agent.__class__.__name__,
                    'PilotAccessAgent')
                self.assertEqual(
                    subject.decision_briefs.__class__.__name__,
                    'PilotDecisionBriefsRegistry')
                self.assertEqual(
                    subject.closure_predictor.__class__.__name__,
                    'PilotClosurePredictorStore')
                self.assertEqual(
                    subject.supplier_chaser.__class__.__name__,
                    'PilotSupplierChaserStore')
            subject.close()
            subject.close()
            with self.assertRaises(facade.AgentFacadeStorageError) as caught:
                subject.summary(TENANT_EMPTY)
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(
                str(caught.exception), 'Agent facade storage is closed')

            symlink = root / 'symlink.sqlite3'
            symlink.symlink_to(path)
            with self.assertRaises(facade.AgentFacadeStorageError) as caught:
                facade.PilotAgentFacade(symlink)
            self.assertEqual(
                str(caught.exception), 'Agent facade storage unavailable')
            self.assertNotIn(str(root), str(caught.exception))
            with self.assertRaises(facade.AgentFacadeStorageError):
                facade.PilotAgentFacade(root)
            with self.assertRaises(facade.AgentFacadeStorageError):
                facade.PilotAgentFacade('')

            corrupt = root / 'corrupt.sqlite3'
            corrupt.write_bytes(SECRET_MARKER.encode('utf-8'))
            with self.assertRaises(facade.AgentFacadeStorageError) as caught:
                facade.PilotAgentFacade(corrupt)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(str(corrupt), str(caught.exception))

        source = Path(facade.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        relative_imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                elif node.level == 1:
                    for alias in node.names:
                        relative_imports.add(alias.name)
        self.assertTrue(imported <= {
            '__future__', 'datetime', 're', 'time'}, imported)
        self.assertEqual(relative_imports, {
            'pilot_access_agent', 'pilot_closure_predictor',
            'pilot_decision_briefs', 'pilot_signal_watcher',
            'pilot_supplier_chaser'})
        for forbidden in (
                'requests', 'urllib', 'http', 'socket', 'smtplib', 'email',
                'openai', 'anthropic', 'httpx', 'aiohttp', 'subprocess',
                'sqlite3', 'webbrowser', 'ftplib', 'telnetlib', 'xmlrpc'):
            self.assertNotIn(f'import {forbidden}', source)
            self.assertNotIn(f'from {forbidden}', source)
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
        mutating = {
            'create_rule', 'create_legality_rule', 'add_rule',
            'record_route_readiness', 'record_alternate_route',
            'set_route_readiness', 'record_operating_conditions',
            'snapshot_conditions', 'create_clearance', 'register_clearance',
            'record_clearance', 'generate_permit_pack_draft',
            'generate_draft_permit_pack', 'build_permit_pack_draft',
            'draft_permit_pack', 'ingest_signal', 'ingest_deterministic',
            'ingest_with_llm', 'set_state', 'activate_signal',
            'resolve_signal', 'cancel_signal', 'set_severity',
            'propose_decision', 'compose_brief', 'create_decision',
            'create_brief', 'approve_decision', 'approve', 'reject_decision',
            'reject', 'execute_decision', 'execute', 'log_outcome',
            'create_historical_event', 'create_prediction_snapshot',
            'record_prediction_outcome', 'create_chase', 'record_response',
            'create_draft', 'approve_draft', 'reject_draft', 'escalate_chase',
            'close_chase', 'cancel_chase', 'raise_exception',
            'resolve_exception', 'create', 'record', 'update', 'delete',
        }
        self.assertEqual(called & mutating, set(), called & mutating)


class FacadeCompositionAndLabelsTests(unittest.TestCase):
    def test_tenant_summary_composes_all_five_agents_deterministically(self):
        self.path = _SHARED_PATH
        subject = facade.PilotAgentFacade(
            self.path, now=FakeClock(FACADE_NOW))
        self.addCleanup(subject.close)

        snapshot_before = database_snapshot(self.path)
        file_hash_before = file_sha256(self.path)
        summary = subject.tenant_summary(TENANT_A)
        summary_again = subject.summary(TENANT_A)
        summary_iso = subject.agent_summary(TENANT_A, at=FACADE_NOW)
        self.assertEqual(summary, summary_again)
        self.assertEqual(summary, summary_iso)
        self.assertEqual(database_snapshot(self.path), snapshot_before)
        self.assertEqual(file_sha256(self.path), file_hash_before)
        self.assertEqual(json.loads(json.dumps(summary)), summary)

        self.assertEqual(summary['format'], facade.SUMMARY_FORMAT)
        self.assertEqual(summary['version'], facade.SUMMARY_VERSION)
        self.assertEqual(summary['tenant_id'], TENANT_A)
        self.assertEqual(summary['evaluated_at'],
                         FACADE_NOW.isoformat(timespec='microseconds'))
        self.assertTrue(summary['read_only'])
        self.assertFalse(summary['mutation_performed'])
        self.assertFalse(summary['network_used'])
        self.assertFalse(summary['llm_used'])
        self.assertEqual(summary['external_calls'], 0)
        self.assertTrue(summary['synthetic_only'])
        self.assertTrue(summary['modelled_and_measured_labels_preserved'])
        self.assertTrue(summary['not_yet_ready_for_pilots'])
        self.assertEqual(summary['agent_order'], list(facade.AGENT_ORDER))
        self.assertEqual(summary['agent_count'], 5)
        self.assertEqual(set(summary['agents']), set(facade.AGENT_ORDER))
        self.assertEqual(summary['per_agent_status'], {
            name: 'ok' for name in facade.AGENT_ORDER})
        self.assertTrue(summary['aggregate']['has_any_data'])
        self.assertEqual(summary['aggregate']['agents_ok'], 5)
        self.assertEqual(summary['aggregate']['agents_unavailable'], 0)
        self.assertGreater(summary['aggregate']['total_tracked_records'], 0)
        self.assertGreater(summary['aggregate']['total_audit_events'], 0)

        sw = summary['agents']['signal_watcher']
        self.assertEqual(sw['status'], 'ok')
        self.assertEqual(sw['data_state'], 'populated')
        self.assertEqual(sw['counts']['signals_total'], 1)
        self.assertEqual(sw['counts']['by_state']['active'], 1)
        self.assertEqual(sw['counts']['by_state']['detected'], 0)
        self.assertEqual(sw['counts']['by_source_type']
                         ['main_roads_wa_closure'], 1)
        self.assertEqual(sw['counts']['by_extraction_basis']
                         ['deterministic_parser'], 1)
        self.assertEqual(sw['counts']['by_extraction_basis']
                         ['llm_injected_transport'], 0)
        self.assertEqual(sw['counts']['transport_calls_total'], 0)
        self.assertGreater(sw['counts']['audit_events'], 0)
        self.assertTrue(sw['labels']['caller_supplied_labels_only'])
        self.assertFalse(sw['labels']['licence_verified'])
        self.assertFalse(sw['labels']['live_feed_verified'])

        aa = summary['agents']['access_agent']
        self.assertEqual(aa['status'], 'ok')
        self.assertEqual(aa['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 1,
            'operating_condition_snapshots': 2,
            'clearances_total': 1,
            'permit_pack_drafts': 1,
            'audit_events': 6,
        })
        self.assertEqual(
            aa['alternate_route_readiness']['readiness'], 'ready')
        self.assertTrue(aa['alternate_route_readiness']['alternate_usable'])
        self.assertTrue(
            aa['alternate_route_readiness']['real_road_status_verified']
            is False)
        self.assertEqual(aa['permit_packs']['drafts_total'], 1)
        self.assertEqual(aa['permit_packs']['lodged_count'], 0)
        self.assertEqual(aa['permit_packs']['lodgement_status'], 'not_lodged')
        self.assertTrue(aa['permit_packs']['human_lodges'])
        self.assertFalse(aa['legality_engine']['llm_used'])
        self.assertEqual(
            aa['legality_engine']['decision_source'],
            'caller_supplied_rules_only')
        self.assertTrue(aa['labels']['modelled'])
        self.assertFalse(aa['labels']['real_legal_advice'])
        self.assertFalse(aa['labels']['real_permit_verified'])

        db = summary['agents']['decision_briefs']
        self.assertEqual(db['counts']['decisions_total'], 2)
        self.assertEqual(db['counts']['by_status'], {
            'proposed': 1, 'approved': 0, 'rejected': 0, 'executed': 1})
        self.assertEqual(db['counts']['outcomes_logged'], 1)
        self.assertEqual(db['counts']['savings_entries_modelled'], 1)
        self.assertEqual(db['counts']['savings_entries_measured'], 1)
        self.assertEqual(db['savings_summary']['modelled']['by_unit'], {
            'synthetic_aud': {'entry_count': 1, 'total': 100.0}})
        self.assertEqual(db['savings_summary']['measured']['by_unit'], {
            'synthetic_aud': {'entry_count': 1, 'total': 80.0}})
        self.assertTrue(db['savings_summary']['strictly_separated'])
        self.assertFalse(db['savings_summary']['combined_total_returned'])
        self.assertTrue(
            db['labels']['modelled_and_measured_strictly_separated'])
        self.assertEqual(db['labels']['modelled_basis_label'], 'modelled')
        self.assertEqual(db['labels']['measured_basis_label'], 'measured')
        self.assertFalse(db['labels']['external_execution_performed'])
        self.assertFalse(db['labels']['measurement_verified'])

        cp = summary['agents']['closure_predictor']
        self.assertEqual(cp['counts']['historical_events'], 6)
        self.assertEqual(cp['counts']['predictions_total'], 1)
        self.assertEqual(cp['counts']['outcomes_matched'], 1)
        self.assertEqual(cp['counts']['predictions_considered'], 1)
        self.assertEqual(cp['duration_estimate']['status'], 'ok')
        self.assertEqual(cp['duration_estimate']['sample_count'], 6)
        self.assertFalse(cp['duration_estimate']['calibrated_probability'])
        self.assertFalse(cp['duration_estimate']['accuracy_claimed'])
        self.assertTrue(cp['duration_estimate']['modelled_only'])
        self.assertTrue(cp['duration_estimate']['synthetic_only'])
        self.assertEqual(cp['calibration']['status'], 'ok')
        self.assertEqual(cp['calibration']['case_count'], 1)
        self.assertFalse(cp['calibration']['calibrated_probability'])
        self.assertFalse(cp['calibration']['accuracy_claimed'])
        self.assertFalse(cp['labels']['calibrated_probability'])
        self.assertFalse(cp['labels']['accuracy_claimed'])
        self.assertFalse(cp['labels']['real_outcome_verified'])
        self.assertTrue(cp['labels']['caller_supplied_only'])

        sc = summary['agents']['supplier_chaser']
        self.assertEqual(sc['counts']['chases_total'], 2)
        self.assertEqual(sc['counts']['by_status']['responded'], 1)
        self.assertEqual(sc['counts']['by_status']['open'], 1)
        self.assertEqual(sc['counts']['by_timer_state']['overdue'], 1)
        self.assertEqual(sc['counts']['drafts_total'], 2)
        self.assertEqual(sc['counts']['drafts_by_status'], {
            'pending_approval': 1, 'approved': 1, 'rejected': 0})
        self.assertEqual(sc['counts']['responses_total'], 1)
        self.assertGreater(sc['counts']['audit_events'], 0)
        self.assertTrue(sc['labels']['draft_approval_only'])
        self.assertFalse(sc['labels']['sending_enabled'])
        self.assertTrue(sc['labels']['human_approval_required'])
        self.assertFalse(sc['labels']['network_used'])

        self.assertTrue(summary['labels']['preserved'])
        self.assertTrue(
            summary['labels']['modelled_and_measured_separated'])
        self.assertIn('decision_briefs.savings_summary.modelled',
                      summary['labels']['modelled_labels'])
        self.assertIn('decision_briefs.savings_summary.measured',
                      summary['labels']['measured_labels'])
        self.assertIn(
            'access_agent.permit_packs.lodgement_status=not_lodged',
            summary['labels']['draft_only_labels'])
        self.assertEqual(sc['counts']['drafts_by_status']['approved'], 1)
        # No raw record content/secrets appear in the summary.
        text = json.dumps(summary)
        for raw in (
                'Synthetic draft chase message', 'Synthetic response note.',
                'Synthetic Highway One', 'Synthetic Caller Document',
                'Synthetic Supplier A', SECRET_MARKER):
            self.assertNotIn(raw, text)

        # Persistence across reopen produces the identical summary.
        subject.close()
        with facade.PilotAgentFacade(
                self.path, now=FakeClock(FACADE_NOW)) as reopened:
            self.assertEqual(reopened.tenant_summary(TENANT_A), summary)

    def test_cross_tenant_isolation_denial_and_empty_tenant(self):
        self.path = _SHARED_PATH
        with facade.PilotAgentFacade(
                self.path, now=FakeClock(FACADE_NOW)) as subject:
            summary_a = subject.tenant_summary(
                TENANT_A, principal_tenant=TENANT_A)
            summary_b = subject.tenant_summary(TENANT_B)
            self.assertNotEqual(summary_a, summary_b)
            self.assertEqual(
                summary_a['agents']['signal_watcher']['counts']['by_state']
                ['active'], 1)
            self.assertEqual(
                summary_b['agents']['signal_watcher']['counts']['by_state']
                ['active'], 0)
            self.assertEqual(
                summary_b['agents']['signal_watcher']['counts']['by_state']
                ['detected'], 1)
            self.assertEqual(
                summary_b['agents']['access_agent']['counts']
                ['operating_condition_snapshots'], 0)
            self.assertEqual(
                summary_b['agents']['access_agent']['counts']
                ['permit_pack_drafts'], 0)
            self.assertEqual(
                summary_b['agents']['decision_briefs']['counts']
                ['decisions_total'], 1)
            self.assertEqual(
                summary_b['agents']['closure_predictor']['counts']
                ['historical_events'], 1)
            self.assertEqual(
                summary_b['agents']['closure_predictor']['counts']
                ['predictions_total'], 0)
            self.assertEqual(
                summary_b['agents']['supplier_chaser']['counts']
                ['chases_total'], 1)
            self.assertEqual(
                summary_b['agents']['supplier_chaser']['counts']
                ['drafts_total'], 0)
            self.assertNotIn(TENANT_A, json.dumps(summary_b))

            for method in (subject.tenant_summary, subject.summary,
                           subject.get_summary, subject.summarize_tenant):
                with self.assertRaises(
                        facade.AgentFacadeNotFoundError) as caught:
                    method(TENANT_B, principal_tenant=TENANT_A)
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code,
                                 'agent_facade_not_found')
                self.assertEqual(
                    str(caught.exception),
                    'Tenant agent summary not found')
                self.assertNotIn(TENANT_B, str(caught.exception))
                self.assertNotIn(TENANT_A, str(caught.exception))
            with self.assertRaises(facade.AgentFacadeNotFoundError):
                subject.summarize_agent(
                    TENANT_B, 'signal_watcher',
                    principal_tenant=TENANT_A)
            with self.assertRaises(facade.AgentFacadeValidationError):
                subject.summarize_agent(TENANT_A, 'not_an_agent')
            section = subject.summarize_agent(
                TENANT_A, 'decision_briefs', principal_tenant=TENANT_A)
            self.assertEqual(section, summary_a['agents']['decision_briefs'])

            empty = subject.tenant_summary(TENANT_EMPTY)
            self.assertEqual(empty['aggregate']['total_tracked_records'], 0)
            self.assertEqual(empty['aggregate']['total_audit_events'], 0)
            self.assertFalse(empty['aggregate']['has_any_data'])
            for name in facade.AGENT_ORDER:
                self.assertEqual(empty['agents'][name]['status'], 'ok')
                self.assertEqual(empty['agents'][name]['data_state'],
                                 'empty')
            self.assertEqual(
                empty['agents']['access_agent']['alternate_route_readiness']
                ['readiness'], 'unknown')
            self.assertFalse(
                empty['agents']['access_agent']['alternate_route_readiness']
                ['has_data'])
            self.assertEqual(
                empty['agents']['closure_predictor']['duration_estimate']
                ['status'], 'insufficient_data')
            self.assertEqual(
                empty['agents']['closure_predictor']['calibration']['status'],
                'insufficient_data')
            self.assertFalse(
                empty['agents']['decision_briefs']['savings_summary']
                ['modelled']['entry_count'])
            self.assertTrue(empty['labels']['preserved'])


class FacadeErrorAndReadOnlyTests(unittest.TestCase):
    def test_fixed_secret_free_validation_storage_errors(self):
        self.path = _SHARED_PATH
        subject = facade.PilotAgentFacade(
            self.path, now=FakeClock(FACADE_NOW))
        self.addCleanup(subject.close)
        for bad_tenant in ('', '   ', 'bad tenant', 'bad\ntenant', 42,
                           None, 'a' * 201):
            with self.assertRaises(facade.AgentFacadeValidationError) as ctx:
                subject.summary(bad_tenant)
            self.assertEqual(ctx.exception.status, 400)
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(facade.AgentFacadeSecretError) as ctx:
            subject.summary(SECRET_TEXT)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.code, 'agent_facade_secret_rejected')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(facade.AgentFacadeSecretError):
            subject.summary(TENANT_A, principal_tenant=SECRET_TEXT)
        with self.assertRaises(facade.AgentFacadeValidationError):
            subject.summary('bad tenant', principal_tenant=TENANT_A)

        for bad_at in (
                datetime(2026, 12, 23), 'not-a-date', object(),
                float('nan'), True):
            with self.assertRaises(facade.AgentFacadeValidationError):
                subject.summary(TENANT_A, at=bad_at)
        with facade.PilotAgentFacade(
                ':memory:', now=lambda: SECRET_MARKER + ' not a date') as bad_clock:
            with self.assertRaises(
                    facade.AgentFacadeValidationError) as ctx:
                bad_clock.summary(TENANT_EMPTY)
            self.assertEqual(str(ctx.exception),
                             'Agent facade clock is invalid')
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Explicit timezone-aware timestamp works and is deterministic.
        explicit = subject.summary(
            TENANT_A, at='2026-12-23T05:00:00+00:00')
        self.assertEqual(explicit['evaluated_at'],
                         '2026-12-23T05:00:00.000000+00:00')

        # One externally closed underlying store fails closed fixed.
        subject.signal_watcher.close()
        with self.assertRaises(facade.AgentFacadeStorageError) as caught:
            subject.summary(TENANT_A)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.code,
                         'agent_facade_storage_unavailable')
        self.assertEqual(str(caught.exception),
                         'Agent facade storage unavailable')
        self.assertNotIn(str(self.path), str(caught.exception))
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Clock failure during summary fails closed fixed.
        def failing_clock():
            raise RuntimeError(SECRET_MARKER)

        with facade.PilotAgentFacade(
                self.path, now=failing_clock) as broken_clock:
            with self.assertRaises(facade.AgentFacadeValidationError) as ctx:
                broken_clock.summary(TENANT_A)
            self.assertEqual(str(ctx.exception),
                             'Agent facade clock is invalid')
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))

        # Read-only summary caused zero mutation across all tables/file bytes.
        subject2 = facade.PilotAgentFacade(
            self.path, now=FakeClock(FACADE_NOW))
        self.addCleanup(subject2.close)
        before_tables = database_snapshot(self.path)
        before_hash = file_sha256(self.path)
        subject2.summary(TENANT_A)
        subject2.summary(TENANT_B)
        subject2.summarize_agent(TENANT_A, 'access_agent')
        subject2.summarize_agent(TENANT_A, 'closure_predictor')
        self.assertEqual(database_snapshot(self.path), before_tables)
        self.assertEqual(file_sha256(self.path), before_hash)


if __name__ == '__main__':
    unittest.main()

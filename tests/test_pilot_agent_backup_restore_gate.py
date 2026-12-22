"""A511 deterministic synthetic backup/restore gate for five agent modules.

Audit first (read-only): the five new agent modules
(``pilot_signal_watcher``, ``pilot_access_agent``, ``pilot_decision_briefs``,
``pilot_closure_predictor``, ``pilot_supplier_chaser``) each persist private
SQLite tables through ``tenant_auth.prepare_private_sqlite`` and accept a
caller-supplied database path (the existing private ``pilot.sqlite3`` path for
future shared wiring). None defines a bespoke per-module backup/restore API.
The existing file-level helper ``pilot_backup.backup_pilot_data`` /
``restore_pilot_data`` snapshots and restores the shared ``pilot.sqlite3``
(plus required ``auth.sqlite3``) with manifest hashes, SQLite integrity
checks and fresh-target-only restore semantics. This gate proves all five
modules' tenant state survives that existing mechanism honestly, without
inventing a per-module backup path.

Synthetic temp files, fixed injected clocks and deterministic IDs only; no real
roads/BOM/provider data, suppliers, customers, contacts, licences, secrets,
email, network, provider calls, deployment or external actions. Generated
manifest/errors/restored state are checked for secret-free/generic failure;
corrupted/truncated backups fail closed with no partial target. NOT YET READY
FOR PILOTS retained.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline.pilot_backup import (
    backup_pilot_data, restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import BackupError

T0 = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a511_alpha'
TENANT_B = 'ten_a511_beta'
SYNTHETIC_MARKER = 'SYNTHETIC-A511-MARKER-6c2f'

COMBINATION_A = 'Synthetic Combination A511-A'
COMBINATION_B = 'Synthetic Combination A511-B'
ROUTE_A = 'Synthetic Route A511-A'
ROUTE_B = 'Synthetic Route A511-B'
SITE_A = 'Synthetic Site A511-A'
SITE_B = 'Synthetic Site A511-B'
CORRIDOR_A = 'Synthetic Corridor A511-A'
CORRIDOR_B = 'Synthetic Corridor A511-B'
CORRIDOR_SHARED = 'Synthetic Shared Corridor A511'

RULE_A = 'ravrule_' + 'a' * 24
RULE_B = 'ravrule_' + 'b' * 24
READY_A = 'rdy_' + 'a' * 24
READY_B = 'rdy_' + 'b' * 24
SNAP_A1 = 'cond_' + 'a1' * 12
SNAP_A2 = 'cond_' + 'a2' * 12
SNAP_B1 = 'cond_' + 'b1' * 12
SNAP_B2 = 'cond_' + 'b2' * 12
CLEAR_A = 'clr_' + 'a' * 24
CLEAR_B = 'clr_' + 'b' * 24
PACK_A = 'pack_' + 'a' * 24
PACK_B = 'pack_' + 'b' * 24
DECISION_A = 'dec_' + 'a' * 24
DECISION_B = 'dec_' + 'b' * 24
EVENT_A1 = 'cle_' + 'a1' * 12
EVENT_A2 = 'cle_' + 'a2' * 12
EVENT_A3 = 'cle_' + 'a3' * 12
EVENT_B1 = 'cle_' + 'b1' * 12
EVENT_B2 = 'cle_' + 'b2' * 12
PRED_A = 'clp_' + 'a1' * 12
PRED_B = 'clp_' + 'b1' * 12
CHASE_A1 = 'chs_' + 'a1' * 12
CHASE_A2 = 'chs_' + 'a2' * 12
CHASE_A3 = 'chs_' + 'a3' * 12
CHASE_B1 = 'chs_' + 'b1' * 12
SUPPLIER_A = 'sup_' + 'a' * 24
SUPPLIER_B = 'sup_' + 'b' * 24
MISSING = {
    'signal': 'sig_' + 'f' * 24,
    'access_rule': 'ravrule_' + 'f' * 24,
    'decision': 'dec_' + 'f' * 24,
    'prediction': 'clp_' + 'f' * 24,
    'event': 'cle_' + 'f' * 24,
    'chase': 'chs_' + 'f' * 24,
    'draft': 'drf_' + 'f' * 24,
}

EXPECTED_TABLES = (
    watcher.SIGNALS_TABLE, watcher.EVENTS_TABLE,
    access.RULES_TABLE, access.ROUTE_READINESS_TABLE,
    access.CONDITIONS_TABLE, access.CLEARANCES_TABLE, access.PACKS_TABLE,
    access.PACK_DOCUMENTS_TABLE, access.EVENTS_TABLE,
    briefs.DECISIONS_TABLE, briefs.OUTCOMES_TABLE, briefs.LEDGER_TABLE,
    briefs.EVENTS_TABLE,
    predictor.EVENTS_TABLE, predictor.PREDICTIONS_TABLE,
    predictor.OUTCOMES_TABLE, predictor.AUDIT_TABLE,
    chaser.ITEMS_TABLE, chaser.DRAFTS_TABLE, chaser.RESPONSES_TABLE,
    chaser.EVENTS_TABLE,
)


class DeterministicIds:
    def __init__(self):
        self._counts = {}

    def __call__(self, prefix):
        count = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = count
        return prefix + format(count, '024x')


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def mrwa_payload(source_id, road):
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
        'supplier_id': SUPPLIER_A if prefix == 'a' else SUPPLIER_B,
        'supplier_label': 'Synthetic Supplier ' + prefix.upper(),
        'docket_reference': 'SYN-A511-DOCKET-' + prefix.upper(),
        'subject_label': 'Synthetic Load A511-' + prefix.upper(),
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner-' + prefix,
    }
    value.update(overrides)
    return value


def file_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir()) if path.is_file()
    }


def table_counts(pilot_path, tenants):
    connection = sqlite3.connect(str(pilot_path))
    try:
        present = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        counts = {}
        for table in EXPECTED_TABLES:
            if table not in present:
                counts[table] = None
                continue
            row = {}
            for column, tenant in tenants.items():
                row[column] = int(connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?',
                    (tenant,)).fetchone()[0])
            counts[table] = row
        return counts
    finally:
        connection.close()


def create_auth_marker(data_dir):
    auth_path = Path(data_dir) / 'auth.sqlite3'
    connection = sqlite3.connect(str(auth_path))
    try:
        connection.execute(
            'CREATE TABLE synthetic_auth_marker '
            '(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            'INSERT INTO synthetic_auth_marker(key, value) VALUES(?, ?)',
            ('synthetic_tenant_count', '2'))
        connection.commit()
    finally:
        connection.close()
    os.chmod(auth_path, 0o600)


def seed_state(data_dir):
    """Seed both tenants in all five modules on one shared pilot.sqlite3."""
    data_dir = Path(data_dir)
    pilot_path = str(data_dir / 'pilot.sqlite3')
    anchors = {}

    create_auth_marker(data_dir)

    # 1) Signal watcher: two A signals (one activated) and one B signal.
    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp(),
        id_generator=DeterministicIds())
    try:
        signal_a = reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A511-A1', CORRIDOR_A),
            source_label='Synthetic A source',
            licence_label='Synthetic licence')
        reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice',
            {'text': 'Escorted-only travel on ' + CORRIDOR_A + '.'},
            corridor_labels=[CORRIDOR_A],
            source_label='Synthetic A source',
            licence_label='Synthetic licence')
        reg.activate_signal(
            TENANT_A, signal_a['signal_id'], actor='synthetic-a',
            at=T0 + timedelta(minutes=1))
        signal_b = reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A511-B1', CORRIDOR_B),
            source_label='Synthetic B source',
            licence_label='Synthetic licence')
        anchors['signal_a'] = signal_a['signal_id']
        anchors['signal_a_fingerprint'] = signal_a['fingerprint']
        anchors['signal_b'] = signal_b['signal_id']
        anchors['signal_b_fingerprint'] = signal_b['fingerprint']
    finally:
        reg.close()

    # 2) Access agent: rules/readiness/conditions/clearances/permit packs.
    agent = access.PilotAccessAgent(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        for tenant, prefix, combo, route, site, corridor, rule_id, ready_id, snap1, snap2, clear_id, pack_id, doc in (
                (TENANT_A, 'A', COMBINATION_A, ROUTE_A, SITE_A, CORRIDOR_A,
                 RULE_A, READY_A, SNAP_A1, SNAP_A2, CLEAR_A, PACK_A,
                 'Synthetic Document A'),
                (TENANT_B, 'B', COMBINATION_B, ROUTE_B, SITE_B, CORRIDOR_B,
                 RULE_B, READY_B, SNAP_B1, SNAP_B2, CLEAR_B, PACK_B,
                 'Synthetic Document B')):
            agent.create_rule(
                tenant, rule_label='Synthetic rule ' + prefix,
                vehicle_combination=combo, route_label=route,
                effect='allow',
                conditions={'escort_required': False,
                            'weather_alert': False},
                rule_id=rule_id)
            agent.record_route_readiness(
                tenant, site_label=site, corridor_label=corridor,
                route_label=route, route_role='alternate', status='ready',
                readiness_id=ready_id)
            if prefix == 'A':
                prev_conditions = {
                    'escort_required': False, 'weather_alert': False,
                    'road_surface': 'dry'}
                cur_conditions = {
                    'escort_required': True, 'weather_alert': False,
                    'road_surface': 'dry'}
            else:
                prev_conditions = {
                    'escort_required': True, 'weather_alert': False,
                    'road_surface': 'dry'}
                cur_conditions = {
                    'escort_required': False, 'weather_alert': False,
                    'road_surface': 'dry'}
            agent.record_operating_conditions(
                tenant, '2026-12-21', prev_conditions, snapshot_id=snap1)
            agent.record_operating_conditions(
                tenant, '2026-12-28', cur_conditions, snapshot_id=snap2)
            agent.create_clearance(
                tenant, clearance_label='Synthetic clearance ' + prefix,
                condition_keys=['escort_required'], clearance_id=clear_id)
            agent.generate_permit_pack_draft(
                tenant, site_label=site, corridor_label=corridor,
                route_label=route, vehicle_combination=combo,
                conditions={'escort_required': False,
                            'weather_alert': False},
                week_start='2026-12-28', required_documents=[doc],
                actor='synthetic-' + prefix, pack_id=pack_id)
        anchors['rule_a'] = RULE_A
        anchors['pack_a'] = PACK_A
    finally:
        agent.close()

    # 3) Decision briefs: executed decisions, outcomes and savings ledger.
    store = briefs.PilotDecisionBriefsRegistry(
        pilot_path, now=lambda: T0, id_generator=DeterministicIds())
    try:
        for tenant, prefix, decision_id, actor, amounts in (
                (TENANT_A, 'a', DECISION_A, 'synthetic-a',
                 (111.5, 99.25)),
                (TENANT_B, 'b', DECISION_B, 'synthetic-b',
                 (222.5, 88.25))):
            store.propose_decision(
                tenant, actor='synthetic-' + prefix, at=T0,
                decision_id=decision_id, **brief_inputs(prefix))
            store.approve_decision(
                tenant, decision_id, actor='synthetic-approver-' + prefix,
                at=T0 + timedelta(hours=1))
            store.execute_decision(
                tenant, decision_id, actor='synthetic-executor-' + prefix,
                at=T0 + timedelta(hours=2))
            store.log_outcome(
                tenant, decision_id,
                predicted={'hours_gained': 6.5, 'cost': 420.5},
                actual={'hours_gained': 8.0, 'cost': 390.0},
                savings={
                    'modelled': {
                        'amount': amounts[0],
                        'unit_label': 'synthetic_aud'},
                    'measured': {
                        'amount': amounts[1],
                        'unit_label': 'synthetic_aud'},
                },
                actor='synthetic-clerk-' + prefix,
                at=T0 + timedelta(hours=3))
        anchors['decision_a'] = DECISION_A
        anchors['decision_b'] = DECISION_B
    finally:
        store.close()

    # 4) Closure predictor: shared corridor label but tenant-only aggregates.
    pred = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        for event_id, hours in ((EVENT_A1, 4), (EVENT_A2, 8),
                                (EVENT_A3, 12)):
            pred.create_historical_event(
                TENANT_A, corridor_label=CORRIDOR_SHARED,
                duration_hours=hours, event_id=event_id)
        for event_id, hours in ((EVENT_B1, 20), (EVENT_B2, 30)):
            pred.create_historical_event(
                TENANT_B, corridor_label=CORRIDOR_SHARED,
                duration_hours=hours, event_id=event_id)
        pred.create_prediction_snapshot(
            TENANT_A, corridor_label=CORRIDOR_SHARED,
            hours_to_reserve=10, hours_to_empty=18,
            actor='synthetic-a', prediction_id=PRED_A)
        pred.create_prediction_snapshot(
            TENANT_B, corridor_label=CORRIDOR_SHARED,
            hours_to_reserve=10, hours_to_empty=25,
            actor='synthetic-b', prediction_id=PRED_B)
        pred.record_prediction_outcome(
            TENANT_A, PRED_A, actual_breach=True,
            actual_duration_hours=14, actor='synthetic-a')
        pred.record_prediction_outcome(
            TENANT_B, PRED_B, actual_breach=True,
            actual_duration_hours=20, actor='synthetic-b')
        anchors['event_a'] = EVENT_A1
        anchors['prediction_a'] = PRED_A
        anchors['prediction_b'] = PRED_B
    finally:
        pred.close()

    # 5) Supplier chaser: open/escalated/responded/exception states + drafts.
    chaser_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        chaser_store.create_chase(
            TENANT_A, chase_id=CHASE_A1, **chase_args('a'))
        draft_a1 = chaser_store.create_draft(
            TENANT_A, CHASE_A1, body='Synthetic A pending draft',
            actor='synthetic-a')['draft']
        draft_a2 = chaser_store.create_draft(
            TENANT_A, CHASE_A1, body='Synthetic A approved draft',
            actor='synthetic-a')['draft']
        chaser_store.approve_draft(
            TENANT_A, draft_a2['draft_id'],
            approved_by='synthetic-reviewer-a',
            at=T0 + timedelta(minutes=1))
        chaser_store.create_chase(
            TENANT_A, chase_id=CHASE_A2, **chase_args(
                'a', docket_reference='SYN-A511-DOCKET-A2',
                subject_label='Synthetic Load A511-A2'))
        response_a = chaser_store.record_response(
            TENANT_A, CHASE_A2, response_status='eta_confirmed',
            eta_at=T0 + timedelta(hours=4),
            note='Synthetic A response', actor='synthetic-a',
            at=T0 + timedelta(minutes=2))['response']
        chaser_store.raise_exception(
            TENANT_A, CHASE_A2, exception_code='documentation_mismatch',
            note='Synthetic A exception', actor='synthetic-a',
            at=T0 + timedelta(minutes=3))
        chaser_store.create_chase(
            TENANT_A, chase_id=CHASE_A3, **chase_args(
                'a', docket_reference='SYN-A511-DOCKET-A3',
                subject_label='Synthetic Load A511-A3'))
        chaser_store.escalate_chase(
            TENANT_A, CHASE_A3, actor='synthetic-a',
            at=T0 + timedelta(minutes=4))
        chaser_store.create_chase(
            TENANT_B, chase_id=CHASE_B1, **chase_args('b'))
        draft_b1 = chaser_store.create_draft(
            TENANT_B, CHASE_B1, body='Synthetic B pending draft',
            actor='synthetic-b')['draft']
        chaser_store.record_response(
            TENANT_B, CHASE_B1, response_status='delay_notified',
            note='Synthetic B response', actor='synthetic-b',
            at=T0 + timedelta(minutes=2))
        anchors['chase_a'] = CHASE_A1
        anchors['chase_a2'] = CHASE_A2
        anchors['draft_a'] = draft_a1['draft_id']
        anchors['draft_b'] = draft_b1['draft_id']
        anchors['response_a'] = response_a['response_id']
    finally:
        chaser_store.close()
    return anchors


def read_all_state(pilot_path, anchors):
    """Read every module's public tenant state using fixed synthetic clocks."""
    state = {}

    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp())
    try:
        state['signal'] = {
            tenant: {
                'signals': reg.list_signals(tenant),
                'history': reg.list_history(tenant),
                'active': reg.active_signals(tenant),
            }
            for tenant in (TENANT_A, TENANT_B)
        }
    finally:
        reg.close()

    agent = access.PilotAccessAgent(pilot_path, now=FakeClock(T0))
    try:
        state['access'] = {
            tenant: {
                'rules': agent.list_rules(tenant),
                'readiness': agent.list_route_readiness(tenant),
                'conditions': agent.list_operating_conditions(tenant),
                'clearances': agent.list_clearances(tenant),
                'packs': agent.list_permit_pack_drafts(tenant),
                'audit': agent.list_audit(tenant),
            }
            for tenant in (TENANT_A, TENANT_B)
        }
    finally:
        agent.close()

    store = briefs.PilotDecisionBriefsRegistry(pilot_path, now=lambda: T0)
    try:
        state['briefs'] = {}
        for tenant, decision_id in ((TENANT_A, DECISION_A),
                                    (TENANT_B, DECISION_B)):
            state['briefs'][tenant] = {
                'decisions': store.list_decisions(tenant),
                'decision': store.get_decision(tenant, decision_id),
                'outcome': store.get_outcome(tenant, decision_id),
                'ledger': store.list_savings_ledger(tenant),
                'summary': store.savings_summary(tenant),
                'events': store.list_events(tenant),
            }
    finally:
        store.close()

    pred = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        state['predictor'] = {
            tenant: {
                'historical_events': pred.list_historical_events(tenant),
                'duration': pred.estimate_duration_for_tenant(
                    tenant, corridor_label=CORRIDOR_SHARED),
                'predictions': pred.list_predictions(tenant),
                'prediction': pred.get_prediction(
                    tenant, PRED_A if tenant == TENANT_A else PRED_B),
                'calibration': pred.run_calibration(
                    tenant, corridor_label=CORRIDOR_SHARED),
                'events': pred.list_events(tenant),
            }
            for tenant in (TENANT_A, TENANT_B)
        }
    finally:
        pred.close()

    chaser_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0))
    try:
        state['chaser'] = {
            tenant: {
                'chases': chaser_store.list_chases(tenant, at=T0),
                'drafts': chaser_store.list_drafts(tenant),
                'responses': chaser_store.list_responses(tenant),
                'events': chaser_store.list_events(tenant),
                'summary': chaser_store.status_summary(tenant, at=T0),
            }
            for tenant in (TENANT_A, TENANT_B)
        }
    finally:
        chaser_store.close()
    return state


def assert_restored_tenant_isolation(testcase, pilot_path, anchors):
    """Prove cross-tenant reads/mutations remain isolated after restore."""
    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp())
    try:
        testcase.assertIsNone(
            reg.get_signal(TENANT_B, anchors['signal_a']))
        testcase.assertIsNone(
            reg.get_by_fingerprint(
                TENANT_B, anchors['signal_a_fingerprint']))
        testcase.assertIsNone(
            reg.get_by_fingerprint(
                TENANT_A, anchors['signal_b_fingerprint']))
        testcase.assertTrue(all(
            item['tenant_id'] == TENANT_B
            for item in reg.list_signals(TENANT_B)))
        try:
            reg.cancel_signal(TENANT_B, anchors['signal_a'])
            testcase.fail('Expected foreign signal mutation rejection')
        except watcher.SignalNotFoundError as exc:
            message = str(exc)
        testcase.assertEqual(message, str(watcher.SignalNotFoundError(
            'Signal not found')))
        for value in (anchors['signal_a'], TENANT_A, TENANT_B,
                      SYNTHETIC_MARKER):
            testcase.assertNotIn(value, message)
        testcase.assertEqual(
            reg.get_signal(TENANT_A, anchors['signal_a'])['tenant_id'],
            TENANT_A)
    finally:
        reg.close()

    agent = access.PilotAccessAgent(pilot_path, now=FakeClock(T0))
    try:
        testcase.assertIsNone(
            agent.get_rule(TENANT_B, anchors['rule_a']))
        testcase.assertIsNone(
            agent.get_permit_pack_draft(TENANT_B, anchors['pack_a']))
        testcase.assertTrue(all(
            item['tenant_id'] == TENANT_B
            for item in agent.list_rules(TENANT_B)['items']))
        testcase.assertEqual(
            agent.list_audit(
                TENANT_B, entity_id=anchors['rule_a'])['total'], 0)
        testcase.assertIsNotNone(
            agent.get_rule(TENANT_A, anchors['rule_a']))
    finally:
        agent.close()

    store = briefs.PilotDecisionBriefsRegistry(pilot_path, now=lambda: T0)
    try:
        testcase.assertIsNone(
            store.get_decision(TENANT_B, anchors['decision_a']))
        testcase.assertIsNone(
            store.get_outcome(TENANT_B, anchors['decision_a']))
        testcase.assertEqual(
            store.list_savings_ledger(
                TENANT_B, decision_id=anchors['decision_a'])['count'], 0)
        before_b_events = store.list_events(TENANT_B)
        try:
            store.approve_decision(
                TENANT_B, anchors['decision_a'],
                actor='synthetic-b', at=T0 + timedelta(hours=4))
            testcase.fail('Expected foreign decision mutation rejection')
        except briefs.DecisionBriefsNotFoundError as exc:
            message = str(exc)
        testcase.assertEqual(message, str(
            briefs.DecisionBriefsNotFoundError('Decision not found')))
        for value in (anchors['decision_a'], TENANT_A, TENANT_B,
                      SYNTHETIC_MARKER):
            testcase.assertNotIn(value, message)
        testcase.assertEqual(store.list_events(TENANT_B), before_b_events)
        testcase.assertEqual(
            store.get_decision(TENANT_A, anchors['decision_a'])[
                'status'], 'executed')
    finally:
        store.close()

    pred = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        testcase.assertIsNone(
            pred.get_historical_event(TENANT_B, anchors['event_a']))
        testcase.assertIsNone(
            pred.get_prediction(TENANT_B, anchors['prediction_a']))
        testcase.assertIsNone(
            pred.get_prediction(TENANT_A, anchors['prediction_b']))
        testcase.assertTrue(all(
            item['tenant_id'] == TENANT_B
            for item in pred.list_predictions(TENANT_B)['items']))
        before_b_events = pred.list_events(TENANT_B)
        try:
            pred.record_prediction_outcome(
                TENANT_B, anchors['prediction_a'],
                actual_breach=False, actor='synthetic-b')
            testcase.fail('Expected foreign prediction mutation rejection')
        except predictor.ClosurePredictorNotFoundError as exc:
            message = str(exc)
        for value in (anchors['prediction_a'], TENANT_A, TENANT_B,
                      SYNTHETIC_MARKER):
            testcase.assertNotIn(value, message)
        testcase.assertEqual(pred.list_events(TENANT_B), before_b_events)
        testcase.assertEqual(
            pred.get_prediction(TENANT_A, anchors['prediction_a'])[
                'tenant_id'], TENANT_A)
    finally:
        pred.close()

    chaser_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0))
    try:
        testcase.assertIsNone(
            chaser_store.get_chase(TENANT_B, anchors['chase_a']))
        testcase.assertIsNone(
            chaser_store.get_draft(TENANT_B, anchors['draft_a']))
        testcase.assertEqual(
            chaser_store.list_drafts(
                TENANT_B, chase_id=anchors['chase_a'])['count'], 0)
        testcase.assertEqual(
            chaser_store.list_responses(
                TENANT_B, anchors['chase_a'])['count'], 0)
        testcase.assertEqual(
            chaser_store.list_events(
                TENANT_B, chase_id=anchors['chase_a'])['count'], 0)
        before_b_events = chaser_store.list_events(TENANT_B)['items']
        try:
            chaser_store.cancel_chase(TENANT_B, anchors['chase_a'])
            testcase.fail('Expected foreign chase mutation rejection')
        except chaser.SupplierChaserNotFoundError as exc:
            message = str(exc)
        testcase.assertEqual(message, str(
            chaser.SupplierChaserNotFoundError('Supplier chase not found')))
        for value in (anchors['chase_a'], TENANT_A, TENANT_B,
                      SYNTHETIC_MARKER):
            testcase.assertNotIn(value, message)
        testcase.assertEqual(
            chaser_store.list_events(TENANT_B)['items'], before_b_events)
        testcase.assertEqual(
            chaser_store.get_chase(
                TENANT_A, anchors['chase_a'])['tenant_id'], TENANT_A)
    finally:
        chaser_store.close()


class AgentBackupRestoreGateTests(unittest.TestCase):

    def test_shared_pilot_database_backup_restore_preserves_all_agent_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'live-data'
            data_dir.mkdir()
            anchors = seed_state(data_dir)
            files_after_seed = sorted(
                path.name for path in data_dir.iterdir() if path.is_file())
            self.assertEqual(files_after_seed,
                             ['auth.sqlite3', 'pilot.sqlite3'])
            # Every seeded module table exists in the one shared DB and is
            # populated for both tenants; no per-module database file exists.
            before_counts = table_counts(
                data_dir / 'pilot.sqlite3',
                {'A': TENANT_A, 'B': TENANT_B})
            self.assertNotIn(None, before_counts.values())
            self.assertEqual(set(before_counts), set(EXPECTED_TABLES))
            for table, tenant_counts in before_counts.items():
                self.assertGreater(
                    tenant_counts['A'], 0, (table, tenant_counts))
                self.assertGreater(
                    tenant_counts['B'], 0, (table, tenant_counts))

            before_state = read_all_state(
                str(data_dir / 'pilot.sqlite3'), anchors)
            live_before = file_hashes(data_dir)
            backup_dir = root / 'shared-agent-snapshot'
            receipt = backup_pilot_data(data_dir, backup_dir)
            self.assertFalse(receipt['encrypted'])
            self.assertEqual(receipt['manifest'], 'manifest.json')
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3'})
            for entry in receipt['files'].values():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(entry['table_count'], 0)
            manifest_text = (backup_dir / 'manifest.json').read_text(
                encoding='utf-8')
            manifest = json.loads(manifest_text)
            self.assertFalse(manifest['encrypted'])
            for value in (TENANT_A, TENANT_B, SYNTHETIC_MARKER,
                          'Synthetic Supplier', 'Synthetic Corridor',
                          'Synthetic Corridor A511-A'):
                self.assertNotIn(value, manifest_text)
            # Manifest is structural only; it contains no seeded labels/IDs.
            for value in (DECISION_A, CHASE_A1, PRED_A, RULE_A, PACK_A):
                self.assertNotIn(value, manifest_text)

            restored_dir = root / 'fresh-restored-data'
            restored = restore_pilot_data(backup_dir, restored_dir)
            self.assertFalse(restored['encrypted'])
            self.assertEqual(restored['files'], receipt['files'])
            self.assertEqual(
                sorted(path.name for path in restored_dir.iterdir()
                       if path.is_file()),
                ['auth.sqlite3', 'pilot.sqlite3'])
            # Live source and backup snapshot are unchanged by restore.
            self.assertEqual(file_hashes(data_dir), live_before)
            self.assertEqual(
                file_hashes(backup_dir),
                {name: hashlib.sha256(
                    (backup_dir / name).read_bytes()).hexdigest()
                 for name in ('auth.sqlite3', 'pilot.sqlite3', 'manifest.json')})

            # Restored auth marker survived; all module tables/counts match.
            auth_conn = sqlite3.connect(str(restored_dir / 'auth.sqlite3'))
            try:
                marker = auth_conn.execute(
                    'SELECT value FROM synthetic_auth_marker WHERE key=?',
                    ('synthetic_tenant_count',)).fetchone()
            finally:
                auth_conn.close()
            self.assertEqual(marker, ('2',))
            self.assertEqual(
                table_counts(restored_dir / 'pilot.sqlite3',
                             {'A': TENANT_A, 'B': TENANT_B}),
                before_counts)

            # Every module reads back identical tenant state from restored
            # location (counts, key records, audit, aggregates, summaries).
            after_state = read_all_state(
                str(restored_dir / 'pilot.sqlite3'), anchors)
            self.assertEqual(after_state, before_state)

            # Tenant isolation still holds on the restored location, with
            # fixed secret-free errors for foreign mutations.
            assert_restored_tenant_isolation(
                self, str(restored_dir / 'pilot.sqlite3'), anchors)
            # Foreign rejected mutation caused no restored-state change.
            self.assertEqual(
                read_all_state(str(restored_dir / 'pilot.sqlite3'), anchors),
                before_state)

    def test_corrupted_truncated_and_broken_manifest_backups_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'live-agent-data'
            data_dir.mkdir()
            seed_state(data_dir)
            backup_dir = root / 'agent-backup'
            backup_pilot_data(data_dir, backup_dir)
            live_before = file_hashes(data_dir)
            backup_before = file_hashes(backup_dir)

            # Corrupted snapshot bytes with an updated matching manifest hash
            # still fail database verification before any target directory.
            corrupt = root / 'corrupt-backup'
            shutil.copytree(backup_dir, corrupt)
            corrupt_bytes = (
                b'SYNTHETIC-A511-CORRUPT-NOT-SQLITE-' + b'x' * 128)
            (corrupt / 'pilot.sqlite3').write_bytes(corrupt_bytes)
            manifest_path = corrupt / 'manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(
                corrupt_bytes).hexdigest()
            manifest['files']['pilot.sqlite3']['size_bytes'] = len(
                corrupt_bytes)
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            corrupt_target = root / 'corrupt-restore-target'
            with self.assertRaises((BackupError, sqlite3.DatabaseError)) as ctx:
                restore_pilot_data(corrupt, corrupt_target)
            message = str(ctx.exception)
            self.assertFalse(corrupt_target.exists())
            for value in ('SYNTHETIC-A511-CORRUPT', SYNTHETIC_MARKER,
                          TENANT_A, TENANT_B, DECISION_A, CHASE_A1):
                self.assertNotIn(value, message)

            # Truncated snapshot with a matching manifest hash also fails
            # closed and leaves no partial target.
            truncated = root / 'truncated-backup'
            shutil.copytree(backup_dir, truncated)
            raw = (truncated / 'pilot.sqlite3').read_bytes()
            cut = raw[:max(1, len(raw) // 2)]
            (truncated / 'pilot.sqlite3').write_bytes(cut)
            manifest_path = truncated / 'manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(
                cut).hexdigest()
            manifest['files']['pilot.sqlite3']['size_bytes'] = len(cut)
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            truncated_target = root / 'truncated-restore-target'
            with self.assertRaises((BackupError, sqlite3.DatabaseError)) as ctx:
                restore_pilot_data(truncated, truncated_target)
            message = str(ctx.exception)
            self.assertFalse(truncated_target.exists())
            for value in (SYNTHETIC_MARKER, TENANT_A, TENANT_B,
                          DECISION_A, CHASE_A1):
                self.assertNotIn(value, message)

            # Broken/truncated manifest fails before target creation too.
            broken = root / 'broken-manifest-backup'
            shutil.copytree(backup_dir, broken)
            manifest_file = broken / 'manifest.json'
            raw_manifest = manifest_file.read_bytes()
            manifest_file.write_bytes(
                raw_manifest[:max(1, len(raw_manifest) // 2)])
            broken_target = root / 'broken-manifest-target'
            with self.assertRaises(BackupError) as ctx:
                restore_pilot_data(broken, broken_target)
            self.assertFalse(broken_target.exists())
            self.assertNotIn(SYNTHETIC_MARKER, str(ctx.exception))

            # Live data and original backup are untouched by all failures.
            self.assertEqual(file_hashes(data_dir), live_before)
            self.assertEqual(file_hashes(backup_dir), backup_before)
            # The original backup still restores cleanly after those failures.
            ok_target = root / 'still-valid-restore'
            restore_pilot_data(backup_dir, ok_target)
            self.assertTrue((ok_target / 'pilot.sqlite3').is_file())
            self.assertEqual(
                table_counts(ok_target / 'pilot.sqlite3',
                             {'A': TENANT_A, 'B': TENANT_B}),
                table_counts(data_dir / 'pilot.sqlite3',
                             {'A': TENANT_A, 'B': TENANT_B}))

    def test_audit_shared_backup_path_exists_no_bespoke_module_backup_api(self):
        # Existing file-level backup/restore helpers cover the shared private
        # SQLite file; no module defines its own backup/restore capability.
        self.assertTrue(callable(backup_pilot_data))
        self.assertTrue(callable(restore_pilot_data))
        for module in (watcher, access, briefs, predictor, chaser):
            source = Path(module.__file__).read_text(encoding='utf-8')
            self.assertIn('prepare_private_sqlite', source)
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = node.name.lower()
                    self.assertNotIn('backup', name,
                                     (module.__name__, node.name))
                    self.assertNotIn('restore', name,
                                     (module.__name__, node.name))
        for cls in (watcher.PilotSignalWatcherRegistry,
                    access.PilotAccessAgent,
                    briefs.PilotDecisionBriefsRegistry,
                    predictor.PilotClosurePredictorStore,
                    chaser.PilotSupplierChaserStore):
            for name in dir(cls):
                lowered = name.lower()
                self.assertNotIn('backup', lowered, (cls.__name__, name))
                self.assertNotIn('restore', lowered, (cls.__name__, name))

        # All five stores can share one private pilot.sqlite3 path; opening
        # them creates every expected table in that single file and no
        # separate module-specific database files.
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'shared-path'
            data_dir.mkdir()
            pilot_path = str(data_dir / 'pilot.sqlite3')
            for opener in (
                    lambda: watcher.PilotSignalWatcherRegistry(
                        pilot_path, now=lambda: T0.timestamp()),
                    lambda: access.PilotAccessAgent(
                        pilot_path, now=FakeClock(T0)),
                    lambda: briefs.PilotDecisionBriefsRegistry(
                        pilot_path, now=lambda: T0),
                    lambda: predictor.PilotClosurePredictorStore(
                        pilot_path, now=FakeClock(T0)),
                    lambda: chaser.PilotSupplierChaserStore(
                        pilot_path, now=FakeClock(T0))):
                store = opener()
                store.close()
            self.assertEqual(
                sorted(path.name for path in data_dir.iterdir()
                       if path.is_file()),
                ['pilot.sqlite3'])
            connection = sqlite3.connect(pilot_path)
            try:
                present = {
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")
                }
            finally:
                connection.close()
            self.assertTrue(set(EXPECTED_TABLES) <= present)


if __name__ == '__main__':
    unittest.main()

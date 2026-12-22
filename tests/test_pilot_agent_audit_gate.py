"""A507 pilot agent audit-trail gate proof.

PILOT-GATE work, not another registry. Audit first (read-only) of the five
standalone tenant agent modules:
- watcher: ``pilot_signal_watcher.py`` (``pilot_signal_watcher_events``);
- access agent: ``pilot_access_agent.py`` (``pilot_access_agent_events``);
- decision briefs: ``pilot_decision_briefs.py`` (``pilot_decision_events``);
- predictor: ``pilot_closure_predictor.py`` (``pilot_closure_predictor_events``);
- supplier chaser: ``pilot_supplier_chaser.py`` (``pilot_supplier_chase_events``).
Each module is still standalone and is NOT wired into ``mining_server.py``; none
writes to the central ``tenant_audit.TenantAuditLog`` trail or
``mining_server._audit_tenant_event``. Own-module append-only tenant-scoped
audit tables are proven below, and the central tenant audit-trail mirror is
explicitly documented as UNAUDITED with exact future wiring points named in
``CENTRAL_TRAIL_WIRING`` (mining_server service methods + error mapper +
``_audit_tenant_event``/``TenantAuditLog.append``, ``scripts/atlasiq`` read-only
commands, ``docs/api/pilot-openapi.json`` and route-inventory/contract tests).

Two real audit-payload gaps were proven failing-first by this gate: access-agent
labels and chaser docket/subject labels accepted synthetic email/phone/URL PII
and echoed it verbatim into module-local audit events. Minimal backend fixes
were applied only in the implicated append helpers:
``pilot_access_agent._append_event_locked`` and
``pilot_supplier_chaser._append_event_locked`` now pass detail through the
existing ``tenant_audit.sanitize_audit_detail`` before persistence. Watcher,
decision and predictor already rejected/redacted PII in labels/actors and keep
structural audit details. Actor identity/secret redaction remains the existing
contract (synthetic secret actors are stored as ``[REDACTED]``); synthetic
PII/secret sentinels supplied in audit detail fields must never appear in audit
histories.

Synthetic in-memory/private-SQLite fixtures and injected deterministic clocks/
fake transport only; no network, email, buyer contact, deployment, secrets or
real customer data. **NOT YET READY FOR PILOTS** retained.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline.pilot_access_agent import PilotAccessAgent
from corridor_lifeline.pilot_closure_predictor import (
    PilotClosurePredictorStore,
)
from corridor_lifeline.pilot_decision_briefs import PilotDecisionBriefsRegistry
from corridor_lifeline.pilot_signal_watcher import PilotSignalWatcherRegistry
from corridor_lifeline.pilot_supplier_chaser import PilotSupplierChaserStore
from corridor_lifeline.tenant_audit import REDACTED as TENANT_REDACTED

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 2, 0, tzinfo=UTC)
TENANT_A = 'ten_a507_alpha'
TENANT_B = 'ten_a507_beta'
ACTOR = 'synthetic-a507-operator'
ACTOR_B = 'synthetic-a507-bravo'
SECRET_MARKER = 'SYNTHETIC-A507-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a507.person@example.invalid'
PII_PHONE = '+61 400 507 507'
PII_URL = 'https://example.invalid/a507-private'
FREE_TEXT = 'SYNTHETIC-A507-FREE-TEXT-NOT-IN-AUDIT'
SENSITIVE_MARKERS = (SECRET_MARKER, PII_EMAIL, PII_PHONE, PII_URL)

# Explicit future wiring points for the central tenant audit trail (NOT wired
# in this gate; these modules remain standalone and no server/OpenAPI/frontend
# file was edited):
CENTRAL_TRAIL_WIRING = {
    'pilot_signal_watcher': (
        'mining_server.py service methods + _audit_tenant_event / '
        'tenant_audit.TenantAuditLog.append; scripts/atlasiq; OpenAPI route '
        'inventory; pilot_backup.py already covers pilot.sqlite3'),
    'pilot_access_agent': (
        'mining_server.py service methods + _audit_tenant_event / '
        'tenant_audit.TenantAuditLog.append; scripts/atlasiq; OpenAPI route '
        'inventory; pilot_backup.py already covers pilot.sqlite3'),
    'pilot_decision_briefs': (
        'mining_server.py service methods + _audit_tenant_event / '
        'tenant_audit.TenantAuditLog.append; scripts/atlasiq; OpenAPI route '
        'inventory; pilot_backup.py already covers pilot.sqlite3'),
    'pilot_closure_predictor': (
        'mining_server.py service methods + _audit_tenant_event / '
        'tenant_audit.TenantAuditLog.append; scripts/atlasiq; OpenAPI route '
        'inventory; pilot_backup.py already covers pilot.sqlite3'),
    'pilot_supplier_chaser': (
        'mining_server.py service methods + _audit_tenant_event / '
        'tenant_audit.TenantAuditLog.append; scripts/atlasiq; OpenAPI route '
        'inventory; pilot_backup.py already covers pilot.sqlite3'),
}

# State-changing public API surface covered below (including aliases checked
# by identity). Everything else public is read-only or resource close().
MUTATIONS = {
    'pilot_signal_watcher': (
        'ingest_signal', 'ingest_deterministic', 'ingest_with_llm',
        'set_state', 'activate_signal', 'resolve_signal', 'cancel_signal',
        'set_severity'),
    'pilot_access_agent': (
        'create_rule', 'record_route_readiness', 'record_operating_conditions',
        'create_clearance', 'generate_permit_pack_draft'),
    'pilot_decision_briefs': (
        'propose_decision', 'approve_decision', 'reject_decision',
        'execute_decision', 'log_outcome'),
    'pilot_closure_predictor': (
        'create_historical_event', 'create_prediction_snapshot',
        'record_prediction_outcome'),
    'pilot_supplier_chaser': (
        'create_chase', 'escalate_chase', 'close_chase', 'cancel_chase',
        'raise_exception', 'resolve_exception', 'record_response',
        'create_draft', 'approve_draft', 'reject_draft'),
}


def decision_inputs(prefix='a'):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'Synthetic {prefix} signal {FREE_TEXT}',
            'site_id': f'{prefix}-site-001',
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
        'moves': [
            {
                'code': 'bring_forward',
                'label': 'Synthetic bring forward',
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


def chase_args(**overrides):
    value = {
        'supplier_id': 'sup_' + 'a' * 24,
        'supplier_label': 'Synthetic Supplier Alpha',
        'docket_reference': 'SYN-DOCKET-0001',
        'subject_label': 'Synthetic Load 0001',
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': ACTOR,
        'at': T0,
    }
    value.update(overrides)
    return value


class AgentAuditGateTests(unittest.TestCase):
    def assert_clean_audit(self, value, *, allow_markers=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for marker in SENSITIVE_MARKERS + (FREE_TEXT,):
            if marker in allow_markers:
                continue
            self.assertNotIn(marker, text)
        for forbidden in (SECRET_TEXT, 'Traceback', 'OperationalError'):
            self.assertNotIn(forbidden, text)

    def test_watcher_every_state_change_audited_scoped_and_clean(self):
        reg = PilotSignalWatcherRegistry(
            ':memory:', now=lambda: T0.timestamp())
        self.addCleanup(reg.close)
        notice_payload = {
            'title': f'Synthetic notice {FREE_TEXT}',
            'text': f'Escorted-only travel on Brand Highway. {FREE_TEXT}',
        }
        first = reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice', notice_payload,
            corridor_labels=['Brand Highway'],
            source_label='Synthetic source', licence_label='Synthetic licence',
            actor=ACTOR)
        second = reg.ingest_with_llm(
            TENANT_A, 'unstructured_notice',
            {'text': 'Synthetic shoulder scouring on Brand Highway.'},
            transport=lambda request: {
                'title': 'Synthetic extracted notice',
                'detail': f'Synthetic extracted detail {FREE_TEXT}',
                'restriction_label': 'shoulder_scouring',
                'severity': 'advisory',
                'corridor_label': 'Brand Highway',
            },
            corridor_labels=['Brand Highway'],
            source_label='Synthetic source', licence_label='Synthetic licence',
            actor=ACTOR, model_label='fake-model-a507')
        extracted = watcher.parse_deterministic(
            'main_roads_wa_closure',
            {'id': 'MRWA-A507-1', 'road': 'Great Northern Highway',
             'closure_type': 'Closed in both directions'})
        third = reg.ingest_signal(
            TENANT_A, extracted, source_label='Synthetic source',
            licence_label='Synthetic licence', actor=ACTOR)
        reg.activate_signal(TENANT_A, first['signal_id'], actor=ACTOR,
                            at=T0 + timedelta(minutes=1))
        reg.set_severity(TENANT_A, first['signal_id'], 'severe', actor=ACTOR,
                         at=T0 + timedelta(minutes=2))
        reg.resolve_signal(TENANT_A, first['signal_id'], actor=ACTOR,
                           at=T0 + timedelta(minutes=3))
        reg.cancel_signal(TENANT_A, second['signal_id'], actor=ACTOR,
                          at=T0 + timedelta(minutes=4))
        before = len(reg.list_events(TENANT_A))
        self.assertEqual(before, 7)
        # Exact duplicate fingerprint is skipped and appends no audit row.
        duplicate = reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice', notice_payload,
            corridor_labels=['Brand Highway'],
            source_label='Synthetic source', licence_label='Synthetic licence',
            actor=ACTOR)
        self.assertEqual(duplicate['signal_id'], first['signal_id'])
        self.assertEqual(len(reg.list_events(TENANT_A)), before)
        events = reg.list_events(TENANT_A)
        self.assertEqual([e['action'] for e in events], [
            'ingested', 'ingested', 'ingested', 'state_changed',
            'severity_changed', 'state_changed', 'state_changed'])
        self.assertEqual(
            reg.list_audit(TENANT_A), reg.list_history(TENANT_A))
        self.assertEqual(
            [e['action'] for e in reg.list_events(
                TENANT_A, first['signal_id'])],
            ['ingested', 'state_changed', 'severity_changed',
             'state_changed'])
        self.assert_clean_audit(events)
        allowed_detail_keys = {
            'fingerprint', 'source_type', 'source_id', 'source_label',
            'licence_label', 'corridor_label', 'route_label',
            'restriction_label', 'severity', 'state', 'extraction_basis',
            'transport_calls', 'revision', 'from_state', 'to_state',
            'from_severity', 'to_severity',
        }
        for event in events:
            self.assertEqual(set(event['detail']) - allowed_detail_keys,
                             set())
        # Secret/PII inputs are rejected and add no audit event.
        for kwargs in (
                {'source_label': PII_EMAIL},
                {'licence_label': SECRET_TEXT},
                {'actor': PII_PHONE}):
            with self.assertRaises(watcher.SignalValidationError):
                reg.ingest_deterministic(
                    TENANT_A, 'unstructured_notice',
                    {'text': 'Synthetic escorted-only on Brand Highway.'},
                    corridor_labels=['Brand Highway'],
                    source_label=kwargs.get('source_label', 'Synthetic source'),
                    licence_label=kwargs.get('licence_label',
                                             'Synthetic licence'),
                    actor=kwargs.get('actor', ACTOR))
        self.assertEqual(len(reg.list_events(TENANT_A)), before)
        # Read-only calls append nothing; tenant B sees no A audit rows.
        reg.get_signal(TENANT_A, first['signal_id'])
        reg.get_by_fingerprint(TENANT_A, first['fingerprint'])
        reg.list_signals(TENANT_A)
        reg.match_signals(TENANT_A, ['Brand Highway'])
        reg.active_signals(TENANT_A)
        reg.get_history(TENANT_A, first['signal_id'])
        self.assertEqual(len(reg.list_events(TENANT_A)), before)
        self.assertEqual(reg.list_events(TENANT_B), [])
        self.assertIsNone(reg.get_signal(TENANT_B, third['signal_id']))
        with self.assertRaises(watcher.SignalNotFoundError):
            reg.activate_signal(TENANT_B, first['signal_id'])
        self.assertEqual(len(reg.list_events(TENANT_A)), before)
        self.assertEqual(len(reg.list_events(TENANT_B)), 0)

    def test_access_agent_every_state_change_audited_sanitized_and_scoped(self):
        agent = PilotAccessAgent(':memory:', now=lambda: T0)
        self.addCleanup(agent.close)
        cls = PilotAccessAgent
        for alias, primary in (
                ('create_legality_rule', 'create_rule'),
                ('add_rule', 'create_rule'),
                ('record_alternate_route', 'record_route_readiness'),
                ('set_route_readiness', 'record_route_readiness'),
                ('snapshot_conditions', 'record_operating_conditions'),
                ('register_clearance', 'create_clearance'),
                ('record_clearance', 'create_clearance'),
                ('generate_draft_permit_pack', 'generate_permit_pack_draft'),
                ('build_permit_pack_draft', 'generate_permit_pack_draft'),
                ('draft_permit_pack', 'generate_permit_pack_draft'),
                ('audit_log', 'list_audit')):
            self.assertIs(getattr(cls, alias), getattr(cls, primary))
        rule = agent.create_rule(
            TENANT_A, rule_label=f'Synthetic rule {PII_EMAIL}',
            vehicle_combination='Synthetic road train',
            route_label='Great Northern Highway', effect='allow',
            conditions={'escort_required': False}, actor=ACTOR, at=T0)
        readiness = agent.record_route_readiness(
            TENANT_A, site_label=f'Synthetic site {PII_PHONE}',
            corridor_label='Great Northern Highway', route_label='Route 1',
            route_role='alternate', status='ready', actor=ACTOR, at=T0)
        snapshot = agent.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False,
             'contact_note': f'Call {PII_EMAIL} {PII_PHONE} {FREE_TEXT}'},
            site_label='Synthetic Site A', corridor_label='Great Northern Highway',
            route_label='Route 1', actor=ACTOR, at=T0)
        clearance = agent.create_clearance(
            TENANT_A, clearance_label=f'Synthetic clearance {PII_URL}',
            condition_keys=['escort_required'], site_label='Synthetic Site A',
            corridor_label='Great Northern Highway', route_label='Route 1',
            vehicle_combination='Synthetic road train', actor=ACTOR, at=T0)
        pack = agent.generate_permit_pack_draft(
            TENANT_A, site_label='Synthetic Site A', route_label='Route 1',
            vehicle_combination='Synthetic road train',
            corridor_label='Great Northern Highway',
            conditions={'escort_required': False}, week_start='2026-12-21',
            required_documents=['Synthetic document'], actor=ACTOR, at=T0)
        audit = agent.list_audit(TENANT_A)
        self.assertEqual(audit['total'], 5)
        self.assertEqual([item['action'] for item in audit['items']], [
            'rule_created', 'route_readiness_recorded',
            'operating_conditions_recorded', 'clearance_created',
            'permit_pack_draft_generated'])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_A for item in audit['items']))
        self.assert_clean_audit(audit)
        audit_json = json.dumps(audit)
        self.assertIn(TENANT_REDACTED, audit_json)
        self.assertEqual(
            [item['entity_id'] for item in audit['items']],
            [rule['rule_id'], readiness['readiness_id'],
             snapshot['snapshot_id'], clearance['clearance_id'],
             pack['pack_id']])
        # Secret inputs reject without an audit event; read-only calls append none.
        with self.assertRaises(access.AccessAgentSecretError):
            agent.create_rule(
                TENANT_A, rule_label=SECRET_TEXT,
                vehicle_combination='Synthetic road train',
                route_label='Great Northern Highway', effect='allow')
        self.assertEqual(agent.list_audit(TENANT_A)['total'], 5)
        for call in (
                lambda: agent.get_rule(TENANT_A, rule['rule_id']),
                lambda: agent.list_rules(TENANT_A),
                lambda: agent.list_route_readiness(TENANT_A),
                lambda: agent.list_operating_conditions(TENANT_A),
                lambda: agent.list_clearances(TENANT_A),
                lambda: agent.get_permit_pack_draft(TENANT_A, pack['pack_id']),
                lambda: agent.list_permit_pack_drafts(TENANT_A),
                lambda: agent.audit_log(TENANT_A)):
            call()
        self.assertEqual(agent.list_audit(TENANT_A)['total'], 5)
        # Tenant B has no A audit rows; own-tenant filter returns zero.
        self.assertEqual(agent.list_audit(TENANT_B)['total'], 0)
        self.assertEqual(agent.list_audit(
            TENANT_B, entity_id=rule['rule_id'])['total'], 0)
        agent.create_rule(
            TENANT_B, rule_label='Synthetic tenant B rule',
            vehicle_combination='Synthetic road train',
            route_label='Great Northern Highway', effect='allow',
            actor=ACTOR_B, at=T0)
        audit_b = agent.list_audit(TENANT_B)
        self.assertEqual(audit_b['total'], 1)
        self.assertEqual(audit_b['items'][0]['tenant_id'], TENANT_B)
        self.assertEqual(agent.list_audit(TENANT_A)['total'], 5)

    def test_decision_briefs_every_state_change_audited_clean_and_scoped(self):
        store = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0)
        self.addCleanup(store.close)
        cls = PilotDecisionBriefsRegistry
        for alias, primary in (
                ('compose_brief', 'propose_decision'),
                ('create_decision', 'propose_decision'),
                ('create_brief', 'propose_decision'),
                ('approve', 'approve_decision'),
                ('reject', 'reject_decision'),
                ('execute', 'execute_decision')):
            self.assertIs(getattr(cls, alias), getattr(cls, primary))
        proposed = store.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, **decision_inputs('a'))
        approved = store.approve_decision(
            TENANT_A, proposed['decision_id'], actor=ACTOR,
            at=T0 + timedelta(hours=1))
        executed = store.execute_decision(
            TENANT_A, proposed['decision_id'], actor=ACTOR,
            at=T0 + timedelta(hours=2))
        outcome = store.log_outcome(
            TENANT_A, proposed['decision_id'],
            predicted={'hours_gained': 6.5, 'cost': 420.5},
            actual={'hours_gained': 8.0, 'cost': 390.0},
            savings={
                'modelled': {'amount': 1200.0,
                             'unit_label': 'synthetic_aud'},
                'measured': {'amount': 950.5,
                             'unit_label': 'synthetic_aud'},
            },
            actor=ACTOR, at=T0 + timedelta(hours=3))
        second = store.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, **decision_inputs('b'))
        rejected = store.reject_decision(
            TENANT_A, second['decision_id'], actor=ACTOR,
            at=T0 + timedelta(hours=1))
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(executed['status'], 'executed')
        self.assertEqual(rejected['status'], 'rejected')
        self.assertIsNotNone(outcome['outcome_id'])
        events = store.list_events(TENANT_A)
        self.assertEqual([e['action'] for e in events], [
            'decision_proposed', 'decision_approved', 'decision_executed',
            'outcome_logged', 'decision_proposed', 'decision_rejected'])
        self.assert_clean_audit(events)
        self.assertIn('brief_sha256', events[0]['detail'])
        self.assertNotIn('moves', json.dumps(events))
        # Failed/duplicate transitions and read-only calls append nothing.
        with self.assertRaises(decisions.DecisionBriefsStateError):
            store.approve_decision(
                TENANT_A, proposed['decision_id'], actor=ACTOR,
                at=T0 + timedelta(hours=4))
        with self.assertRaises(decisions.DecisionBriefsConflictError):
            store.log_outcome(
                TENANT_A, proposed['decision_id'],
                predicted={'hours_gained': 1, 'cost': 1},
                actual={'hours_gained': 1, 'cost': 1},
                actor=ACTOR, at=T0 + timedelta(hours=4))
        with self.assertRaises(decisions.DecisionBriefsValidationError):
            store.propose_decision(
                TENANT_A, actor=ACTOR, at=T0,
                **dict(decision_inputs('c'),
                       signal=dict(decision_inputs('c')['signal'],
                                   label=f'Label {PII_EMAIL}')))
        self.assertEqual(len(store.list_events(TENANT_A)), 6)
        store.get_decision(TENANT_A, proposed['decision_id'])
        store.list_decisions(TENANT_A)
        store.get_outcome(TENANT_A, proposed['decision_id'])
        store.list_savings_ledger(TENANT_A)
        store.savings_summary(TENANT_A)
        self.assertEqual(len(store.list_events(TENANT_A)), 6)
        # PII/secret actor is redacted; tenant B history isolated.
        other = store.propose_decision(
            TENANT_B, actor=PII_EMAIL, at=T0, **decision_inputs('d'))
        self.assertIsNotNone(other['decision_id'])
        events_b = store.list_events(TENANT_B)
        self.assertEqual(len(events_b), 1)
        self.assertEqual(events_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(events_b[0]['actor'], TENANT_REDACTED)
        self.assert_clean_audit(events_b)
        self.assertEqual(len(store.list_events(TENANT_A)), 6)

    def test_closure_predictor_every_state_change_audited_clean_and_scoped(self):
        store = PilotClosurePredictorStore(
            ':memory:', now=lambda: T0)
        self.addCleanup(store.close)
        event_a = store.create_historical_event(
            TENANT_A, corridor_label='Corridor Alpha', duration_hours=4,
            actor=ACTOR, at=T0)
        event_b = store.create_historical_event(
            TENANT_A, corridor_label='Corridor Alpha', duration_hours=8,
            source_label='synthetic-sample', actor=ACTOR, at=T0)
        prediction = store.create_prediction_snapshot(
            TENANT_A, corridor_label='Corridor Alpha', hours_to_reserve=10,
            hours_to_empty=18, actor=ACTOR, at=T0)
        outcome = store.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6, actor=ACTOR, at=T0)
        self.assertIsNotNone(event_a['event_id'])
        self.assertIsNotNone(event_b['event_id'])
        self.assertIsNotNone(outcome['actual_breach'])
        audit = store.list_events(TENANT_A)
        self.assertEqual(audit['count'], 4)
        self.assertEqual([i['action'] for i in audit['items']], [
            'event_recorded', 'event_recorded', 'prediction_recorded',
            'outcome_recorded'])
        self.assertTrue(all(
            i['tenant_id'] == TENANT_A for i in audit['items']))
        self.assert_clean_audit(audit)
        # Contact/sensitive inputs reject or redact; no audit echo.
        for kwargs in (
                {'corridor_label': PII_EMAIL, 'duration_hours': 2},
                {'corridor_label': f'https://example.invalid/{FREE_TEXT}',
                 'duration_hours': 2},
                {'corridor_label': 'Corridor Alpha', 'duration_hours': 2,
                 'source_label': PII_PHONE}):
            with self.assertRaises(
                    predictor.ClosurePredictorValidationError):
                store.create_historical_event(TENANT_A, **kwargs)
        self.assertEqual(store.list_events(TENANT_A)['count'], 4)
        # Duplicate outcome conflict and read-only calls append no audit row.
        with self.assertRaises(predictor.ClosurePredictorConflictError):
            store.record_prediction_outcome(
                TENANT_A, prediction['prediction_id'], actual_breach=False)
        self.assertEqual(store.list_events(TENANT_A)['count'], 4)
        store.run_calibration(TENANT_A)
        store.get_historical_event(TENANT_A, event_a['event_id'])
        store.list_historical_events(TENANT_A)
        store.estimate_duration_for_tenant(
            TENANT_A, corridor_label='Corridor Alpha')
        store.get_prediction(TENANT_A, prediction['prediction_id'])
        store.list_predictions(TENANT_A)
        self.assertEqual(store.list_events(TENANT_A)['count'], 4)
        # Tenant B independent; secret actor redacted with no secret in JSON.
        store.create_historical_event(
            TENANT_B, corridor_label='Corridor Beta', duration_hours=3,
            actor=SECRET_TEXT, at=T0)
        audit_b = store.list_events(TENANT_B)
        self.assertEqual(audit_b['count'], 1)
        self.assertEqual(audit_b['items'][0]['tenant_id'], TENANT_B)
        self.assertEqual(audit_b['items'][0]['actor'], TENANT_REDACTED)
        self.assert_clean_audit(audit_b)
        self.assertEqual(store.list_events(TENANT_A)['count'], 4)
        self.assertEqual(store.list_events(
            TENANT_B, action='event_recorded')['count'], 1)

    def test_supplier_chaser_every_state_change_audited_sanitized_and_scoped(self):
        store = PilotSupplierChaserStore(':memory:', now=lambda: T0)
        self.addCleanup(store.close)
        chase1 = store.create_chase(TENANT_A, **chase_args(
            docket_reference=f'DOCKET {PII_EMAIL}',
            subject_label=f'Load {PII_PHONE} {FREE_TEXT}'))['chase']
        store.raise_exception(
            TENANT_A, chase1['chase_id'], exception_code='supplier_unreachable',
            note=f'Call {PII_EMAIL} {PII_PHONE} {FREE_TEXT}', actor=ACTOR,
            at=T0 + timedelta(minutes=10))
        store.resolve_exception(
            TENANT_A, chase1['chase_id'], actor=ACTOR,
            at=T0 + timedelta(minutes=20))
        store.record_response(
            TENANT_A, chase1['chase_id'], response_status='delay_notified',
            note=f'Email {PII_EMAIL} phone {PII_PHONE} {FREE_TEXT}',
            actor=ACTOR, idempotency_key='a507-key-1',
            at=T0 + timedelta(hours=1))
        draft1 = store.create_draft(
            TENANT_A, chase1['chase_id'],
            body=f'Draft body {PII_EMAIL} {PII_PHONE} {FREE_TEXT}',
            actor=ACTOR, at=T0 + timedelta(hours=2))['draft']
        store.approve_draft(
            TENANT_A, draft1['draft_id'], approved_by='Synthetic Reviewer One',
            at=T0 + timedelta(hours=3))
        chase2 = store.create_chase(TENANT_A, **chase_args(
            docket_reference='SYN-DOCKET-0002',
            subject_label='Synthetic Load 0002'))['chase']
        draft2 = store.create_draft(
            TENANT_A, chase2['chase_id'], body='Synthetic other draft',
            actor=ACTOR, at=T0 + timedelta(hours=2))['draft']
        store.reject_draft(
            TENANT_A, draft2['draft_id'], rejected_by='Synthetic Reviewer Two',
            at=T0 + timedelta(hours=3))
        store.close_chase(
            TENANT_A, chase2['chase_id'], actor=ACTOR,
            at=T0 + timedelta(hours=4))
        chase3 = store.create_chase(TENANT_A, **chase_args(
            docket_reference='SYN-DOCKET-0003',
            subject_label='Synthetic Load 0003'))['chase']
        store.escalate_chase(
            TENANT_A, chase3['chase_id'], actor=ACTOR,
            at=T0 + timedelta(hours=1))
        chase4 = store.create_chase(TENANT_A, **chase_args(
            docket_reference='SYN-DOCKET-0004',
            subject_label='Synthetic Load 0004'))['chase']
        store.cancel_chase(
            TENANT_A, chase4['chase_id'], actor=ACTOR,
            at=T0 + timedelta(hours=1))
        audit = store.list_events(TENANT_A)
        events = audit['items']
        actions = [e['action'] for e in events]
        expected_actions = {
            'chase_created': 4, 'draft_created': 2, 'draft_approved': 1,
            'draft_rejected': 1, 'response_recorded': 1,
            'exception_raised': 1, 'exception_resolved': 1,
            'escalated': 1, 'closed': 1, 'cancelled': 1,
        }
        self.assertEqual(len(events), 14)
        for action, count in expected_actions.items():
            self.assertEqual(actions.count(action), count)
        self.assertTrue(all(
            e['tenant_id'] == TENANT_A for e in events))
        self.assert_clean_audit(audit)
        self.assertIn(TENANT_REDACTED, json.dumps(audit))
        # Free-text draft bodies and exception/response notes are never echoed.
        detail_keys = set()
        for event in events:
            detail_keys.update(event['detail'])
        for key in ('body', 'note', 'exception_note', 'contact'):
            self.assertNotIn(key, detail_keys)
        # Secret inputs reject without an audit event.
        with self.assertRaises(chaser.SupplierChaserSecretError):
            store.create_chase(TENANT_A, **chase_args(
                docket_reference=SECRET_TEXT, supplier_id='sup_' + 'b' * 24))
        self.assertEqual(store.list_events(TENANT_A)['count'], 14)
        # Read-only calls append no audit event.
        for call in (
                lambda: store.get_chase(TENANT_A, chase1['chase_id'], at=T0),
                lambda: store.list_chases(TENANT_A),
                lambda: store.chase_queue(TENANT_A),
                lambda: store.due_chases(TENANT_A),
                lambda: store.overdue_escalations(TENANT_A),
                lambda: store.list_exceptions(TENANT_A),
                lambda: store.status_summary(TENANT_A),
                lambda: store.get_draft(TENANT_A, draft1['draft_id']),
                lambda: store.list_drafts(TENANT_A),
                lambda: store.list_responses(TENANT_A),
                lambda: store.list_events(TENANT_A)):
            call()
        self.assertEqual(store.list_events(TENANT_A)['count'], 14)
        # Tenant B independent; PII in detail sanitized and secret actor redacted.
        store.create_chase(TENANT_B, **chase_args(
            supplier_id='sup_' + 'c' * 24,
            docket_reference=f'DOCKET {PII_EMAIL}',
            subject_label=f'Load {PII_PHONE}',
            actor=SECRET_TEXT))
        audit_b = store.list_events(TENANT_B)
        self.assertEqual(audit_b['count'], 1)
        self.assertEqual(audit_b['items'][0]['tenant_id'], TENANT_B)
        self.assertEqual(audit_b['items'][0]['actor'], chaser.REDACTED)
        self.assert_clean_audit(audit_b)
        self.assertEqual(
            store.list_events(TENANT_B, chase_id=chase1['chase_id'])['count'],
            0)
        self.assertEqual(store.list_events(TENANT_A)['count'], 14)

    def test_append_only_events_and_explicit_central_trail_unaudited(self):
        # Fresh minimal instance per module; one audited mutation each.
        watcher_reg = PilotSignalWatcherRegistry(
            ':memory:', now=lambda: T0.timestamp())
        self.addCleanup(watcher_reg.close)
        watcher_reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice',
            {'text': 'Escorted-only on Brand Highway.'},
            corridor_labels=['Brand Highway'], source_label='Synthetic source',
            licence_label='Synthetic licence', actor=ACTOR)
        access_agent = PilotAccessAgent(':memory:', now=lambda: T0)
        self.addCleanup(access_agent.close)
        access_agent.create_rule(
            TENANT_A, rule_label='Synthetic rule',
            vehicle_combination='Synthetic road train',
            route_label='Great Northern Highway', effect='allow', actor=ACTOR,
            at=T0)
        decision_store = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0)
        self.addCleanup(decision_store.close)
        decision_store.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, **decision_inputs('a'))
        predictor_store = PilotClosurePredictorStore(
            ':memory:', now=lambda: T0)
        self.addCleanup(predictor_store.close)
        predictor_store.create_historical_event(
            TENANT_A, corridor_label='Corridor Alpha', duration_hours=4,
            actor=ACTOR, at=T0)
        chase_store = PilotSupplierChaserStore(
            ':memory:', now=lambda: T0)
        self.addCleanup(chase_store.close)
        chase_store.create_chase(TENANT_A, **chase_args())
        stores = (
            (watcher_reg, watcher.EVENTS_TABLE),
            (access_agent, access.EVENTS_TABLE),
            (decision_store, decisions.EVENTS_TABLE),
            (predictor_store, predictor.AUDIT_TABLE),
            (chase_store, chaser.EVENTS_TABLE),
        )
        for store, table in stores:
            self.assertEqual(store._db.execute(
                f'SELECT COUNT(*) FROM {table}').fetchone()[0], 1)
            with self.assertRaises(sqlite3.DatabaseError):
                store._db.execute(
                    f'DELETE FROM {table} WHERE tenant_id=?', (TENANT_A,))
            store._db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                store._db.execute(
                    f'UPDATE {table} SET tenant_id=tenant_id')
            store._db.rollback()
            self.assertEqual(store._db.execute(
                f'SELECT COUNT(*) FROM {table}').fetchone()[0], 1)
        # Every state-changing public method is in the covered mapping and at
        # least one own-tenant audit table/getter exists per module.
        for name, methods in MUTATIONS.items():
            self.assertTrue(methods)
            self.assertIn(name, CENTRAL_TRAIL_WIRING)
            self.assertIn('_audit_tenant_event', CENTRAL_TRAIL_WIRING[name])
            self.assertIn('TenantAuditLog.append', CENTRAL_TRAIL_WIRING[name])
        self.assertEqual(set(MUTATIONS), {
            'pilot_signal_watcher', 'pilot_access_agent',
            'pilot_decision_briefs', 'pilot_closure_predictor',
            'pilot_supplier_chaser'})
        # Central tenant audit mirror is explicitly UNAUDITED until server
        # wiring: no module imports TenantAuditLog or calls _audit_tenant_event,
        # and none imports network/email/provider modules.
        forbidden_imports = {
            'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx',
            'smtplib', 'ftplib', 'subprocess', 'asyncio', 'aiohttp',
            'openai', 'anthropic', 'mining_server',
        }
        for module in (watcher, access, decisions, predictor, chaser):
            source = Path(module.__file__).read_text(encoding='utf-8')
            self.assertNotIn('TenantAuditLog', source)
            self.assertNotIn('_audit_tenant_event', source)
            tree = ast.parse(source)
            imported = set()
            imported_from = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(
                        alias.name.split('.')[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imported.add(node.module.split('.')[0])
                        imported_from.update(
                            alias.name for alias in node.names)
            self.assertFalse(imported & forbidden_imports, imported)
            self.assertNotIn('TenantAuditLog', imported_from)


if __name__ == '__main__':
    unittest.main()

"""A512 five-agent end-to-end synthetic scenario gate proof.

Deterministic synthetic fixtures on one shared private SQLite file only; no
real customers, suppliers, roads, permits, contacts, secrets, network, email,
provider, LLM or sending calls. Scenario order follows real module APIs:

1. ``pilot_signal_watcher`` ingests one synthetic Main Roads WA closure fixture
   and marks it active.
2. ``pilot_closure_predictor`` records caller-supplied synthetic historical
   durations for the same corridor label, creates one prediction snapshot and
   records one caller-supplied outcome.
3. ``pilot_access_agent`` records caller-supplied synthetic legality rule,
   alternate-route readiness, two weekly condition snapshots, one clearance
   and generates one DRAFT permit pack.
4. ``pilot_decision_briefs`` composes/proposes one brief from caller-mapped
   watcher/closure values, approves, executes (record-only) and logs one
   outcome with strictly separated modelled/measured savings.
5. ``pilot_supplier_chaser`` creates two chases, one approved manual-copy draft
   (never sent), records one docket response and leaves one active chase
   overdue at the facade evaluation instant.
6. ``pilot_agent_facade`` reads all five agents back read-only.

Important honest hand-off gap: the five individual agent modules do NOT import
or call each other in source (verified by AST import inspection in the test),
and no module automatically turns a watcher signal into a closure event, an
access pack into a decision brief, or a decision into a supplier chase. The
scenario therefore maps shared synthetic labels/values through explicit
caller-supplied arguments only; a separate test proves that ingesting a signal
alone creates zero records in the other four agents. No glue code is invented.
"""

import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser

T0 = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
FACADE_NOW = T0 + timedelta(hours=7)
TENANT_A = 'tenant_a512_scenario'
TENANT_B = 'tenant_b512_observer'
TENANT_ISOLATED = 'tenant_a512_isolated'

CORRIDOR = 'Synthetic Corridor A512'
ROUTE = 'Synthetic Route A512'
SITE = 'Synthetic Site A512'
COMBO = 'Synthetic Combination A512'
SUPPLIER_A = 'sup_' + 'a' * 24
SUPPLIER_B = 'sup_' + 'b' * 24

SECRET_MARKER = 'SYNTHETIC-A512-NOT-A-REAL-SECRET'
SECRET_TEXT = 'password=' + SECRET_MARKER
RAW_SIGNAL_DETAIL = 'SYNTHETIC-RAW-SIGNAL-DETAIL-A512'
RAW_MOVE_LABEL = 'SYNTHETIC-RAW-MOVE-LABEL-A512'
RAW_DRAFT_BODY = 'SYNTHETIC-RAW-DRAFT-BODY-A512'
RAW_RESPONSE_NOTE = 'SYNTHETIC-RAW-RESPONSE-NOTE-A512'
FORBIDDEN_OUTPUT_MARKERS = (
    RAW_SIGNAL_DETAIL, RAW_MOVE_LABEL, RAW_DRAFT_BODY, RAW_RESPONSE_NOTE,
    SECRET_MARKER,
)
SECRET_PATTERN = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer|'
    r'authorization)\s*[:=])|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')
EMAIL_PATTERN = re.compile(
    r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
PHONE_PATTERN = re.compile(r'(?:\+\d[\d\s().-]{7,}\d|\b\d{9,}\b)')

_TMP = None
_PATH = None
_INFO = {}


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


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
            snapshot[table] = connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
        return snapshot
    finally:
        connection.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _scenario_payloads():
    return {
        'mrwa': {
            'id': 'MRWA-A512-1',
            'road': CORRIDOR,
            'location': ROUTE,
            'incident_type': 'Road closure',
            'closure_type': 'Closed in both directions',
            'status': 'Active',
            'traffic_impact': 'Heavy',
            'updated_at': '23/12/2026 08:30:00',
            'detail': RAW_SIGNAL_DETAIL,
        },
    }


def _seed_scenario(path):
    info = {}
    payload = _scenario_payloads()

    # 1. Watcher signal: synthetic closure fixture -> detected -> active.
    with signals.PilotSignalWatcherRegistry(path, now=FakeClock(T0)) as store:
        signal = store.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', payload['mrwa'],
            source_label='Synthetic Main Roads WA fixture A512',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-planner', at=T0)
        active = store.set_state(
            TENANT_A, signal['signal_id'], 'active',
            actor='synthetic-planner', at=T0 + timedelta(minutes=5))
        info['signal_id'] = signal['signal_id']
        info['signal_title'] = active['title']
        info['signal_observed_at'] = active['observed_at']
        assert active['state'] == 'active'
        assert RAW_SIGNAL_DETAIL in active['detail']

    # 2. Closure predictor: caller-supplied events for the same corridor.
    event_time = T0 + timedelta(minutes=10)
    with closure.PilotClosurePredictorStore(path, now=FakeClock(T0)) as store:
        for hours in (2, 4, 6, 8, 10, 12):
            store.create_historical_event(
                TENANT_A, corridor_label=CORRIDOR, duration_hours=hours,
                source_label='synthetic_scenario_event', actor='synthetic-planner',
                at=event_time)
        prediction = store.create_prediction_snapshot(
            TENANT_A, corridor_label=CORRIDOR, runway_hours=5.0,
            actor='synthetic-planner', at=T0 + timedelta(minutes=20))
        store.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-planner',
            at=T0 + timedelta(minutes=30))
        info['prediction_id'] = prediction['prediction_id']
        info['p50_hours'] = prediction['p50_hours']
        info['p80_hours'] = prediction['p80_hours']
        assert info['p50_hours'] is not None and info['p80_hours'] is not None
        assert prediction['calibrated_probability'] is False
        assert prediction['accuracy_claimed'] is False

    # 3. Access agent: caller-supplied rules/readiness/conditions/clearance.
    with access.PilotAccessAgent(path, now=FakeClock(T0)) as store:
        rule = store.create_rule(
            TENANT_A, rule_label='Synthetic allow escort rule A512',
            vehicle_combination=COMBO, route_label=ROUTE, effect='allow',
            conditions={'escort_required': False},
            required_documents=['Synthetic Caller Document A512'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=40))
        store.record_route_readiness(
            TENANT_A, site_label=SITE, corridor_label=CORRIDOR,
            route_label=ROUTE, route_role='alternate', status='ready',
            actor='synthetic-planner', at=T0 + timedelta(minutes=41))
        store.record_operating_conditions(
            TENANT_A, '2026-12-14',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-planner', at=T0 + timedelta(minutes=42))
        store.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-planner', at=T0 + timedelta(minutes=42))
        store.create_clearance(
            TENANT_A, clearance_label='Synthetic clearance A512',
            condition_keys=['escort_required'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=43))
        pack = store.generate_permit_pack_draft(
            TENANT_A, site_label=SITE, corridor_label=CORRIDOR,
            route_label=ROUTE, vehicle_combination=COMBO,
            conditions={'escort_required': False, 'weather_alert': False},
            week_start='2026-12-21',
            required_documents=['Synthetic Caller Document A512'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=44))
        info['rule_id'] = rule['rule_id']
        info['pack_id'] = pack['pack_id']
        legality = store.evaluate_legality(
            TENANT_A, vehicle_combination=COMBO, route_label=ROUTE,
            conditions={'escort_required': False, 'weather_alert': False},
            at=T0 + timedelta(minutes=44))
        assert legality['decision'] == 'legal'
        assert legality['llm_used'] is False
        assert pack['status'] == 'draft'
        assert pack['lodged'] is False
        assert pack['lodgement_status'] == 'not_lodged'

    # 4. Decision briefs: explicit caller mapping of signal/forecast/runway.
    moves = [{
        'code': 'bring_forward',
        'label': RAW_MOVE_LABEL,
        'modelled_cost': 420.5,
        'modelled_lead_time_hours': 3.0,
        'modelled_hours_gained': 6.5,
        'cost_unit_label': 'synthetic_aud',
    }]
    with decisions.PilotDecisionBriefsRegistry(path, now=FakeClock(T0)) as store:
        decision = store.propose_decision(
            TENANT_A,
            signal={
                'code': 'synthetic_closure_warning',
                'label': info['signal_title'],
                'site_id': 'site-a512',
                'observed_at': info['signal_observed_at'],
                'severity': 'high',
                'source_label': 'synthetic',
            },
            forecast={
                'model_label': 'synthetic_runway_model_v1',
                'p50_hours': info['p50_hours'],
                'p80_hours': info['p80_hours'],
            },
            runway={
                'measured_at': T0 - timedelta(hours=2),
                'hours_to_reserve': 10.0,
                'safety_buffer_hours': 2.0,
            },
            moves=moves, actor='synthetic-planner',
            at=T0 + timedelta(hours=1))
        decision_id = decision['decision_id']
        store.approve_decision(
            TENANT_A, decision_id, actor='synthetic-duty-manager',
            at=T0 + timedelta(hours=1, minutes=10))
        store.execute_decision(
            TENANT_A, decision_id, actor='synthetic-shift-lead',
            at=T0 + timedelta(hours=1, minutes=20))
        outcome = store.log_outcome(
            TENANT_A, decision_id,
            predicted={'hours_gained': 2.0, 'cost': 10.0},
            actual={'hours_gained': 3.0, 'cost': 8.0},
            savings={
                'modelled': {
                    'amount': 100.0, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 80.0, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-planner',
            at=T0 + timedelta(hours=1, minutes=30))
        info['decision_id'] = decision_id
        info['outcome_id'] = outcome['outcome_id']
        assert RAW_MOVE_LABEL in decision['brief']['ranked_moves'][0]['label']
        assert outcome['predicted_label'] == 'modelled'
        assert outcome['actual_label'] == 'measured'
        assert outcome['modelled_and_measured_strictly_separated'] is True

    # 5. Supplier chaser: approved manual draft never sent + response + overdue.
    with chaser.PilotSupplierChaserStore(path, now=FakeClock(T0)) as store:
        chase1 = store.create_chase(
            TENANT_A, supplier_id=SUPPLIER_A,
            supplier_label='Synthetic Supplier A512',
            docket_reference='SYN-DOCKET-A512-1',
            subject_label='Synthetic Load A512-1',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-planner', at=T0 + timedelta(hours=2))['chase']
        draft = store.create_draft(
            TENANT_A, chase1['chase_id'], body=RAW_DRAFT_BODY,
            actor='synthetic-planner',
            at=T0 + timedelta(hours=2, minutes=10))['draft']
        store.approve_draft(
            TENANT_A, draft['draft_id'],
            approved_by='Synthetic Human Approver',
            at=T0 + timedelta(hours=2, minutes=20))
        response = store.record_response(
            TENANT_A, chase1['chase_id'], response_status='docket_provided',
            note=RAW_RESPONSE_NOTE, actor='synthetic-planner',
            at=T0 + timedelta(hours=2, minutes=30))
        chase2 = store.create_chase(
            TENANT_A, supplier_id=SUPPLIER_B,
            supplier_label='Synthetic Supplier B512',
            docket_reference='SYN-DOCKET-A512-2',
            subject_label='Synthetic Load A512-2',
            chase_due_at=T0 + timedelta(hours=3),
            escalation_due_at=T0 + timedelta(hours=5),
            actor='synthetic-planner', at=T0 + timedelta(hours=2))['chase']
        info['chase_1_id'] = chase1['chase_id']
        info['chase_2_id'] = chase2['chase_id']
        info['draft_id'] = draft['draft_id']
        info['response_id'] = response['response']['response_id']
        assert response['chase']['status'] == 'responded'
        assert RAW_DRAFT_BODY in draft['body']
        assert RAW_RESPONSE_NOTE in response['response']['note']
        assert draft['sent'] is False
    return info


def setUpModule():
    global _TMP, _PATH, _INFO
    _TMP = tempfile.TemporaryDirectory()
    _PATH = Path(_TMP.name) / 'pilot.sqlite3'
    _INFO = _seed_scenario(_PATH)


def tearDownModule():
    _TMP.cleanup()


def _all_audit_outputs():
    outputs = {}
    with signals.PilotSignalWatcherRegistry(
            _PATH, now=FakeClock(FACADE_NOW)) as store:
        outputs['signal_watcher'] = [
            store.list_history(TENANT_A),
            store.list_history(TENANT_B)]
    with access.PilotAccessAgent(
            _PATH, now=FakeClock(FACADE_NOW)) as store:
        outputs['access_agent'] = [
            store.list_audit(TENANT_A)['items'],
            store.list_audit(TENANT_B)['items']]
    with decisions.PilotDecisionBriefsRegistry(
            _PATH, now=FakeClock(FACADE_NOW)) as store:
        outputs['decision_briefs'] = [
            store.list_events(TENANT_A),
            store.list_events(TENANT_B)]
    with closure.PilotClosurePredictorStore(
            _PATH, now=FakeClock(FACADE_NOW)) as store:
        outputs['closure_predictor'] = [
            store.list_events(TENANT_A)['items'],
            store.list_events(TENANT_B)['items']]
    with chaser.PilotSupplierChaserStore(
            _PATH, now=FakeClock(FACADE_NOW)) as store:
        outputs['supplier_chaser'] = [
            store.list_events(TENANT_A)['items'],
            store.list_events(TENANT_B)['items']]
    return outputs


class FiveAgentScenarioGateTests(unittest.TestCase):
    def test_five_agent_scenario_facade_agreement_isolation_and_no_mutation(self):
        rows_before = database_snapshot(_PATH)
        hash_before = file_sha256(_PATH)

        with facade.PilotAgentFacade(
                _PATH, now=FakeClock(FACADE_NOW)) as subject:
            summary_a = subject.tenant_summary(TENANT_A)
            summary_a_again = subject.summary(TENANT_A)
            self.assertEqual(summary_a, summary_a_again)
            summary_b = subject.tenant_summary(TENANT_B)
            sections_a = {
                name: subject.summarize_agent(TENANT_A, name)
                for name in facade.AGENT_ORDER
            }
            with self.assertRaises(facade.AgentFacadeNotFoundError) as ctx:
                subject.tenant_summary(TENANT_B, principal_tenant=TENANT_A)
            self.assertEqual(ctx.exception.status, 404)
            self.assertEqual(str(ctx.exception),
                             'Tenant agent summary not found')
            self.assertNotIn(TENANT_A, str(ctx.exception))
            self.assertNotIn(TENANT_B, str(ctx.exception))

        rows_after = database_snapshot(_PATH)
        hash_after = file_sha256(_PATH)
        self.assertEqual(rows_after, rows_before)
        self.assertEqual(hash_after, hash_before)
        self.assertEqual(json.loads(json.dumps(summary_a)), summary_a)
        self.assertEqual(summary_a['evaluated_at'],
                         FACADE_NOW.isoformat(timespec='microseconds'))
        self.assertTrue(summary_a['read_only'])
        self.assertFalse(summary_a['mutation_performed'])
        self.assertFalse(summary_a['network_used'])
        self.assertFalse(summary_a['llm_used'])
        self.assertTrue(summary_a['modelled_and_measured_labels_preserved'])

        # Scenario-expected facade counts (exact shared-file composition).
        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts']['signals_total'],
            1)
        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts']['by_state']
            ['active'], 1)
        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts']
            ['by_extraction_basis']['deterministic_parser'], 1)
        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts']['audit_events'],
            2)
        self.assertEqual(
            summary_a['agents']['closure_predictor']['counts']
            ['historical_events'], 6)
        self.assertEqual(
            summary_a['agents']['closure_predictor']['counts']
            ['predictions_total'], 1)
        self.assertEqual(
            summary_a['agents']['closure_predictor']['counts']
            ['outcomes_matched'], 1)
        self.assertEqual(
            summary_a['agents']['closure_predictor']['counts']['audit_events'],
            8)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']['rules_total'], 1)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']
            ['route_readiness_snapshots'], 1)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']
            ['operating_condition_snapshots'], 2)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']['clearances_total'],
            1)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']
            ['permit_pack_drafts'], 1)
        self.assertEqual(
            summary_a['agents']['access_agent']['counts']['audit_events'], 6)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']
            ['decisions_total'], 1)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']['by_status'],
            {'proposed': 0, 'approved': 0, 'rejected': 0, 'executed': 1})
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']
            ['outcomes_logged'], 1)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']
            ['savings_entries_modelled'], 1)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']
            ['savings_entries_measured'], 1)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']['audit_events'],
            4)
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']['chases_total'],
            2)
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']['by_status'],
            {'open': 1, 'escalated': 0, 'responded': 1, 'exception': 0,
             'closed': 0, 'cancelled': 0})
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']
            ['by_timer_state']['overdue'], 1)
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']['drafts_total'],
            1)
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']
            ['drafts_by_status'],
            {'pending_approval': 0, 'approved': 1, 'rejected': 0})
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']
            ['responses_total'], 1)
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']['audit_events'],
            5)
        self.assertEqual(
            summary_a['aggregate']['total_tracked_records'], 19)
        self.assertEqual(
            summary_a['aggregate']['total_audit_events'], 25)
        self.assertEqual(summary_a['per_agent_status'], {
            name: 'ok' for name in facade.AGENT_ORDER})
        self.assertEqual(summary_a['per_agent_data_state'], {
            name: 'populated' for name in facade.AGENT_ORDER})

        # Direct module reads agree with facade counts/status/labels.
        with signals.PilotSignalWatcherRegistry(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            signal_rows = store.list_signals(TENANT_A)
            signal_events = store.list_history(TENANT_A)
            self.assertEqual(len(signal_rows), 1)
            self.assertEqual(signal_rows[0]['signal_id'], _INFO['signal_id'])
            self.assertEqual(signal_rows[0]['state'], 'active')
            self.assertEqual(signal_rows[0]['extraction_basis'],
                             'deterministic_parser')
            self.assertTrue(signal_rows[0]['caller_supplied_labels_only'])
            self.assertFalse(signal_rows[0]['licence_verified'])
            self.assertFalse(signal_rows[0]['live_feed_verified'])
            self.assertEqual(len(signal_events), 2)
            self.assertEqual(
                summary_a['agents']['signal_watcher']['labels']
                ['extraction_bases_preserved']['deterministic_parser'], 1)
            self.assertEqual(store.list_signals(TENANT_B), [])
            self.assertEqual(store.list_history(TENANT_B), [])

        with closure.PilotClosurePredictorStore(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            direct_events = store.list_historical_events(TENANT_A)
            direct_predictions = store.list_predictions(TENANT_A)
            direct_estimate = store.estimate_duration_for_tenant(TENANT_A)
            direct_calibration = store.run_calibration(TENANT_A)
            direct_audit = store.list_events(TENANT_A)
            self.assertEqual(direct_events['count'], 6)
            self.assertEqual(direct_predictions['count'], 1)
            self.assertEqual(direct_calibration['outcomes_matched'], 1)
            self.assertEqual(direct_calibration['predictions_considered'], 1)
            self.assertEqual(direct_audit['count'], 8)
            self.assertEqual(
                summary_a['agents']['closure_predictor']
                ['duration_estimate']['sample_count'],
                direct_estimate['sample_count'])
            self.assertEqual(
                summary_a['agents']['closure_predictor']
                ['duration_estimate']['p50_hours'],
                direct_estimate['p50_hours'])
            self.assertEqual(
                summary_a['agents']['closure_predictor']
                ['duration_estimate']['p80_hours'],
                direct_estimate['p80_hours'])
            self.assertFalse(direct_estimate['calibrated_probability'])
            self.assertFalse(direct_estimate['accuracy_claimed'])
            self.assertFalse(direct_calibration['calibrated_probability'])
            self.assertFalse(direct_calibration['accuracy_claimed'])
            self.assertEqual(
                summary_a['agents']['closure_predictor']['labels']
                ['calibrated_probability'], False)
            self.assertEqual(
                store.list_historical_events(TENANT_B)['count'], 0)
            self.assertEqual(store.list_predictions(TENANT_B)['count'], 0)
            self.assertEqual(store.list_events(TENANT_B)['count'], 0)
            self.assertEqual(
                store.estimate_duration_for_tenant(TENANT_B)['status'],
                'insufficient_data')

        with access.PilotAccessAgent(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            self.assertEqual(
                store.list_rules(TENANT_A, limit=1)['total'], 1)
            self.assertEqual(
                store.list_route_readiness(TENANT_A, limit=1)['total'], 1)
            self.assertEqual(
                store.list_operating_conditions(TENANT_A, limit=1)['total'],
                2)
            self.assertEqual(
                store.list_clearances(TENANT_A, limit=1)['total'], 1)
            self.assertEqual(
                store.list_permit_pack_drafts(TENANT_A, limit=1)['total'], 1)
            self.assertEqual(
                store.list_audit(TENANT_A, limit=1)['total'], 6)
            direct_pack = store.get_permit_pack_draft(
                TENANT_A, _INFO['pack_id'])
            self.assertFalse(direct_pack['lodged'])
            self.assertEqual(direct_pack['lodgement_status'], 'not_lodged')
            self.assertTrue(direct_pack['human_lodges'])
            self.assertFalse(direct_pack['network_used'])
            self.assertFalse(direct_pack['llm_used'])
            direct_readiness = store.assess_alternate_routes(
                TENANT_A, at=FACADE_NOW)
            self.assertEqual(direct_readiness['readiness'], 'ready')
            self.assertFalse(
                direct_readiness['real_road_status_verified'])
            self.assertEqual(
                summary_a['agents']['access_agent']
                ['alternate_route_readiness']['readiness'], 'ready')
            self.assertEqual(
                summary_a['agents']['access_agent']['permit_packs']
                ['lodgement_status'], 'not_lodged')
            self.assertEqual(
                store.list_rules(TENANT_B, limit=1)['total'], 0)
            self.assertEqual(
                store.list_audit(TENANT_B, limit=1)['total'], 0)
            self.assertEqual(
                store.assess_alternate_routes(TENANT_B, at=FACADE_NOW)
                ['has_data'], False)

        with decisions.PilotDecisionBriefsRegistry(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            direct_decisions = store.list_decisions(TENANT_A)
            direct_savings = store.savings_summary(TENANT_A)
            direct_events = store.list_events(TENANT_A)
            self.assertEqual(direct_decisions['count'], 1)
            self.assertEqual(direct_decisions['items'][0]['status'],
                             'executed')
            self.assertTrue(
                direct_decisions['items'][0]['outcome_logged'])
            self.assertEqual(len(store.list_events(TENANT_B)), 0)
            self.assertEqual(store.list_decisions(TENANT_B)['count'], 0)
            self.assertEqual(len(direct_events), 4)
            self.assertFalse(direct_savings['combined_total_returned'])
            self.assertTrue(direct_savings['strictly_separated'])
            self.assertEqual(
                summary_a['agents']['decision_briefs']['savings_summary']
                ['modelled'], direct_savings['modelled'])
            self.assertEqual(
                summary_a['agents']['decision_briefs']['savings_summary']
                ['measured'], direct_savings['measured'])
            self.assertEqual(
                direct_savings['modelled']['by_unit']['synthetic_aud'],
                {'entry_count': 1, 'total': 100.0})
            self.assertEqual(
                direct_savings['measured']['by_unit']['synthetic_aud'],
                {'entry_count': 1, 'total': 80.0})
            self.assertTrue(
                summary_a['agents']['decision_briefs']['labels']
                ['modelled_and_measured_strictly_separated'])
            self.assertFalse(
                summary_a['agents']['decision_briefs']['labels']
                ['combined_total_returned'])
            self.assertEqual(
                summary_a['labels']['modelled_and_measured_separated'], True)
            self.assertEqual(
                store.savings_summary(TENANT_B)['modelled']['entry_count'], 0)
            self.assertEqual(
                store.savings_summary(TENANT_B)['measured']['entry_count'], 0)

        with chaser.PilotSupplierChaserStore(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            direct_status = store.status_summary(
                TENANT_A, at=FACADE_NOW)
            direct_drafts = store.list_drafts(TENANT_A)
            direct_responses = store.list_responses(TENANT_A)
            direct_events = store.list_events(TENANT_A)
            self.assertEqual(direct_status['total'], 2)
            self.assertEqual(direct_status['responded'], 1)
            self.assertEqual(direct_status['open'], 1)
            self.assertEqual(direct_status['overdue'], 1)
            self.assertEqual(direct_drafts['count'], 1)
            self.assertEqual(direct_drafts['items'][0]['status'], 'approved')
            self.assertFalse(direct_drafts['items'][0]['sent'])
            self.assertEqual(direct_responses['count'], 1)
            self.assertEqual(direct_events['count'], 5)
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['chases_total'], direct_status['total'])
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['by_status']['responded'], direct_status['responded'])
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['by_status']['open'], direct_status['open'])
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['by_timer_state']['overdue'], direct_status['overdue'])
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['drafts_total'], direct_drafts['count'])
            self.assertEqual(
                summary_a['agents']['supplier_chaser']['counts']
                ['responses_total'], direct_responses['count'])
            self.assertFalse(
                summary_a['agents']['supplier_chaser']['labels']
                ['sending_enabled'])
            self.assertEqual(
                store.list_drafts(TENANT_B)['count'], 0)
            self.assertEqual(
                store.list_responses(TENANT_B)['count'], 0)
            self.assertEqual(
                store.status_summary(TENANT_B, at=FACADE_NOW)['total'], 0)

        # Second tenant sees none of tenant A through the facade either.
        self.assertEqual(summary_b['aggregate']['total_tracked_records'], 0)
        self.assertEqual(summary_b['aggregate']['total_audit_events'], 0)
        self.assertFalse(summary_b['aggregate']['has_any_data'])
        for name in facade.AGENT_ORDER:
            self.assertEqual(summary_b['agents'][name]['status'], 'ok')
            self.assertEqual(summary_b['agents'][name]['data_state'], 'empty')
        self.assertNotIn(TENANT_A, json.dumps(summary_b))
        self.assertNotEqual(summary_a, summary_b)
        for name in facade.AGENT_ORDER:
            self.assertEqual(sections_a[name], summary_a['agents'][name])

    def test_handoff_gap_and_no_leaks_into_outputs(self):
        # 1. Source-level proof: no individual agent imports another agent.
        agent_modules = {
            'pilot_signal_watcher': signals,
            'pilot_closure_predictor': closure,
            'pilot_access_agent': access,
            'pilot_decision_briefs': decisions,
            'pilot_supplier_chaser': chaser,
        }
        allowed_relative = {
            'tenant_auth', 'fuel_ingestion', 'tenant_audit'}
        for name, module in agent_modules.items():
            tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
            relative = set()
            absolute = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        absolute.add(alias.name.split('.')[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 1:
                        if node.module:
                            relative.add(node.module.split('.')[0])
                        else:
                            relative.update(
                                alias.name for alias in node.names)
                    elif node.level == 0 and node.module:
                        absolute.add(node.module.split('.')[0])
            self.assertTrue(
                relative <= allowed_relative, (name, relative))
            self.assertFalse(
                relative & set(agent_modules) or
                relative & {'pilot_agent_facade'}, (name, relative))
            self.assertFalse(
                absolute & set(agent_modules) or
                absolute & {'pilot_agent_facade'}, (name, absolute))

        # 2. Functional proof: ingesting a watcher signal alone creates no
        # records in the other four agents; no automatic hand-off glue exists.
        with tempfile.TemporaryDirectory() as raw_tmp:
            isolated_path = Path(raw_tmp) / 'isolated.sqlite3'
            with signals.PilotSignalWatcherRegistry(
                    isolated_path, now=FakeClock(T0)) as store:
                store.ingest_deterministic(
                    TENANT_ISOLATED, 'main_roads_wa_closure',
                    _scenario_payloads()['mrwa'],
                    source_label='Synthetic isolated fixture',
                    licence_label='Synthetic licence not verified',
                    actor='synthetic-planner', at=T0)
            with facade.PilotAgentFacade(
                    isolated_path, now=FakeClock(FACADE_NOW)) as subject:
                isolated = subject.tenant_summary(TENANT_ISOLATED)
            self.assertEqual(
                isolated['agents']['signal_watcher']['counts']
                ['signals_total'], 1)
            self.assertEqual(
                isolated['agents']['closure_predictor']['counts']
                ['historical_events'], 0)
            self.assertEqual(
                isolated['agents']['closure_predictor']['counts']
                ['predictions_total'], 0)
            self.assertEqual(
                isolated['agents']['access_agent']['counts']['rules_total'],
                0)
            self.assertEqual(
                isolated['agents']['decision_briefs']['counts']
                ['decisions_total'], 0)
            self.assertEqual(
                isolated['agents']['supplier_chaser']['counts']
                ['chases_total'], 0)
            self.assertEqual(
                isolated['agents']['supplier_chaser']['counts']
                ['drafts_total'], 0)
            self.assertEqual(
                isolated['aggregate']['total_tracked_records'], 1)

        # 3. Raw bodies/details exist in underlying public records, yet never
        # appear in facade summaries/sections, errors or agent audit output.
        with facade.PilotAgentFacade(
                _PATH, now=FakeClock(FACADE_NOW)) as subject:
            summary_a = subject.tenant_summary(TENANT_A)
            summary_b = subject.tenant_summary(TENANT_B)
            outputs = [summary_a, summary_b]
            outputs.extend(
                subject.summarize_agent(TENANT_A, name)
                for name in facade.AGENT_ORDER)
            with self.assertRaises(facade.AgentFacadeSecretError) as caught:
                subject.tenant_summary(SECRET_TEXT)
            self.assertEqual(
                str(caught.exception),
                'tenant_id must not contain secret-like values')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            error_text = str(caught.exception)
        facade_texts = [json.dumps(item) for item in outputs] + [error_text]
        audit_outputs = _all_audit_outputs()
        audit_texts = [
            json.dumps(value)
            for per_agent in audit_outputs.values()
            for value in per_agent
        ]
        for text in facade_texts + audit_texts:
            for marker in FORBIDDEN_OUTPUT_MARKERS:
                self.assertNotIn(marker, text)
            self.assertIsNone(SECRET_PATTERN.search(text))
            self.assertIsNone(EMAIL_PATTERN.search(text))
            self.assertIsNone(PHONE_PATTERN.search(text))

        # Confirm the raw markers really were stored in underlying records.
        with signals.PilotSignalWatcherRegistry(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            self.assertIn(
                RAW_SIGNAL_DETAIL,
                store.get_signal(TENANT_A, _INFO['signal_id'])['detail'])
        with decisions.PilotDecisionBriefsRegistry(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            record = store.get_decision(TENANT_A, _INFO['decision_id'])
            self.assertIn(
                RAW_MOVE_LABEL,
                record['brief']['ranked_moves'][0]['label'])
        with chaser.PilotSupplierChaserStore(
                _PATH, now=FakeClock(FACADE_NOW)) as store:
            draft = store.get_draft(TENANT_A, _INFO['draft_id'])
            responses = store.list_responses(TENANT_A)['items']
            self.assertIn(RAW_DRAFT_BODY, draft['body'])
            self.assertIn(RAW_RESPONSE_NOTE, responses[0]['note'])


if __name__ == '__main__':
    unittest.main()

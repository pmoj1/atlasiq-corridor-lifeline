"""A505 deterministic synthetic cross-tenant isolation gate proof.

Covers the five new pilot agent modules only: ``pilot_signal_watcher``,
``pilot_access_agent``, ``pilot_decision_briefs``,
``pilot_closure_predictor`` and ``pilot_supplier_chaser``.

Temp/in-memory private SQLite fixtures, injected clocks and deterministic IDs
only. No real roads/BOM/provider data, suppliers, customers, contacts,
licences, secrets, email, network, LLM/provider calls, deployment or external
actions. Proves tenant B cannot read, list or mutate tenant A records through
any public API, IDs are not enumerable across tenants, and foreign/missing
errors are fixed and secret-free. NOT YET READY FOR PILOTS retained.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser

T0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a505_alpha'
TENANT_B = 'ten_a505_beta'
SECRET_MARKER = 'SYNTHETIC-A505-SECRET-MARKER-8e4d'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER

SIGNAL_A = 'sig_' + 'a' * 24
SIGNAL_B = 'sig_' + 'b' * 24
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
DECISION_REJECT = 'dec_' + 'c' * 24
EVENT_A1 = 'cle_' + 'a1' * 12
EVENT_A2 = 'cle_' + 'a2' * 12
EVENT_A3 = 'cle_' + 'a3' * 12
EVENT_B1 = 'cle_' + 'b1' * 12
EVENT_B2 = 'cle_' + 'b2' * 12
PRED_A1 = 'clp_' + 'a1' * 12
PRED_A2 = 'clp_' + 'a2' * 12
PRED_B1 = 'clp_' + 'b1' * 12
CHASE_A = 'chs_' + 'a' * 24
CHASE_A2 = 'chs_' + 'c' * 24
CHASE_B = 'chs_' + 'b' * 24
SUPPLIER_A = 'sup_' + 'a' * 24
SUPPLIER_B = 'sup_' + 'b' * 24
MISSING_SIGNAL = 'sig_' + 'f' * 24
MISSING_DECISION = 'dec_' + 'f' * 24
MISSING_PREDICTION = 'clp_' + 'f' * 24
MISSING_EVENT = 'cle_' + 'f' * 24
MISSING_CHASE = 'chs_' + 'f' * 24
MISSING_DRAFT = 'drf_' + 'f' * 24
FORBIDDEN_NETWORK_IMPORTS = {
    'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx', 'smtplib',
    'ftplib', 'telnetlib', 'subprocess', 'asyncio', 'xmlrpc',
    'websocket', 'aiohttp',
}


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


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


def mrwa_payload(source_id='MRWA-A505-0001', road='Synthetic Corridor A'):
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


def brief_inputs(prefix='a'):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': prefix + ' synthetic low fuel reserve signal',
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
        'moves': [
            {
                'code': 'bring_forward',
                'label': prefix + ' bring delivery forward',
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': 'synthetic_aud',
            },
            {
                'code': 'reduce_burn',
                'label': prefix + ' reduce burn',
                'modelled_cost': 0.0,
                'modelled_lead_time_hours': 0.5,
                'modelled_hours_gained': 6.5,
            },
        ],
    }


def rule_label(tenant='A'):
    return 'Synthetic ' + tenant + ' allow rule'


def rule_payload(prefix='a', **overrides):
    payload = {
        'rule_label': rule_label(prefix.upper()),
        'vehicle_combination': 'Synthetic Combination ' + prefix.upper(),
        'route_label': 'Synthetic Route ' + prefix.upper(),
        'effect': 'allow',
        'conditions': {
            'escort_required': False, 'weather_alert': False},
    }
    payload.update(overrides)
    return payload


def readiness_payload(prefix='a', **overrides):
    payload = {
        'site_label': 'Synthetic Site ' + prefix.upper(),
        'corridor_label': 'Synthetic Corridor ' + prefix.upper(),
        'route_label': 'Synthetic Route ' + prefix.upper(),
        'route_role': 'alternate',
        'status': 'ready',
    }
    payload.update(overrides)
    return payload


def chase_args(prefix='a', **overrides):
    value = {
        'supplier_id': SUPPLIER_A if prefix == 'a' else SUPPLIER_B,
        'supplier_label': 'Synthetic Supplier ' + prefix.upper(),
        'docket_reference': 'SYN-DOCKET-' + prefix.upper() + '-001',
        'subject_label': 'Synthetic Load ' + prefix.upper() + '-001',
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner-' + prefix,
    }
    value.update(overrides)
    return value


class AgentIsolationGateTests(unittest.TestCase):

    def _capture(self, call):
        try:
            call()
        except Exception as exc:
            return exc
        self.fail('Expected an exception')

    def _assert_same_fixed_error(self, foreign_call, missing_call,
                                 forbidden=()):
        foreign = self._capture(foreign_call)
        missing = self._capture(missing_call)
        self.assertIs(type(foreign), type(missing))
        self.assertEqual(str(foreign), str(missing))
        message = str(foreign)
        self.assertTrue(message.strip())
        self.assertLess(len(message), 240)
        for value in forbidden:
            self.assertNotIn(value, message)
        self.assertNotIn(SECRET_MARKER, message)
        for attr in ('status', 'code'):
            if hasattr(foreign, attr) or hasattr(missing, attr):
                self.assertEqual(getattr(foreign, attr, None),
                                 getattr(missing, attr, None))
        if hasattr(foreign, 'status'):
            self.assertGreaterEqual(foreign.status, 400)
        return foreign

    def test_signal_watcher_cross_tenant_isolation(self):
        reg = watcher.PilotSignalWatcherRegistry(
            ':memory:', now=lambda: T0.timestamp(),
            id_generator=DeterministicIds())
        self.addCleanup(reg.close)
        source_a = 'Synthetic Tenant A fixture source'
        source_b = 'Synthetic Tenant B fixture source'
        licence = 'Synthetic fixture licence (not verified)'
        extraction = watcher.parse_deterministic(
            'main_roads_wa_closure', mrwa_payload())
        rec_a = reg.ingest_signal(
            TENANT_A, extraction, source_label=source_a,
            licence_label=licence, actor='synthetic-a', signal_id=SIGNAL_A)
        self.assertEqual(rec_a['tenant_id'], TENANT_A)
        self.assertEqual(rec_a['signal_id'], SIGNAL_A)
        fingerprint = rec_a['fingerprint']
        events_a_before = reg.list_history(TENANT_A)

        self.assertIsNone(reg.get_signal(TENANT_B, SIGNAL_A))
        self.assertIsNone(reg.get_by_fingerprint(TENANT_B, fingerprint))
        self.assertEqual(reg.list_signals(TENANT_B), [])
        self.assertEqual(reg.match_signals(
            TENANT_B, ['Synthetic Corridor A']), [])
        self.assertEqual(reg.active_signals(TENANT_B), [])
        self.assertEqual(reg.list_history(TENANT_B, SIGNAL_A), [])
        self.assertEqual(reg.list_events(TENANT_B, SIGNAL_A), [])
        self.assertEqual(reg.list_audit(TENANT_B, SIGNAL_A), [])
        self.assertEqual(reg.get_history(TENANT_B, SIGNAL_A), [])

        forbidden = (SIGNAL_A, TENANT_A, TENANT_B, source_a,
                     SECRET_MARKER)
        for foreign_call, missing_call in (
                (lambda: reg.activate_signal(TENANT_B, SIGNAL_A),
                 lambda: reg.activate_signal(TENANT_B, MISSING_SIGNAL)),
                (lambda: reg.resolve_signal(TENANT_B, SIGNAL_A),
                 lambda: reg.resolve_signal(TENANT_B, MISSING_SIGNAL)),
                (lambda: reg.cancel_signal(TENANT_B, SIGNAL_A),
                 lambda: reg.cancel_signal(TENANT_B, MISSING_SIGNAL)),
                (lambda: reg.set_state(TENANT_B, SIGNAL_A, 'active'),
                 lambda: reg.set_state(TENANT_B, MISSING_SIGNAL, 'active')),
                (lambda: reg.set_severity(TENANT_B, SIGNAL_A, 'warning'),
                 lambda: reg.set_severity(
                     TENANT_B, MISSING_SIGNAL, 'warning'))):
            self._assert_same_fixed_error(
                foreign_call, missing_call, forbidden)
        self.assertEqual(reg.get_signal(TENANT_A, SIGNAL_A), rec_a)
        self.assertEqual(reg.list_history(TENANT_A), events_a_before)

        # Tenant B can ingest its own independent records/events, including
        # the same explicit signal_id, without reading or overwriting A.
        b_extraction = watcher.parse_deterministic(
            'main_roads_wa_closure',
            mrwa_payload(source_id='MRWA-B-0000',
                         road='Synthetic Corridor B'))
        b_rec = reg.ingest_signal(
            TENANT_B, b_extraction, source_label=source_b,
            licence_label=licence, actor='synthetic-b',
            signal_id=SIGNAL_A)
        self.assertEqual(b_rec['tenant_id'], TENANT_B)
        self.assertEqual(b_rec['signal_id'], SIGNAL_A)
        self.assertEqual(b_rec['source_label'], source_b)
        self.assertEqual(reg.get_signal(TENANT_A, SIGNAL_A), rec_a)
        self.assertEqual(reg.get_signal(TENANT_B, SIGNAL_A), b_rec)
        self.assertEqual(len(reg.list_signals(TENANT_A)), 1)
        self.assertEqual(len(reg.list_signals(TENANT_B)), 1)
        self.assertNotIn(
            source_b,
            json.dumps(reg.list_signals(TENANT_A), sort_keys=True))
        self.assertNotIn(
            source_a,
            json.dumps(reg.list_signals(TENANT_B), sort_keys=True))
        self.assertEqual(reg.list_history(TENANT_B),
                         reg.list_events(TENANT_B))
        self.assertEqual(
            reg.list_audit(TENANT_B), reg.get_history(TENANT_B, SIGNAL_A))
        self.assertTrue(all(
            event['tenant_id'] == TENANT_B
            for event in reg.list_history(TENANT_B)))
        self.assertEqual(len(reg.list_history(TENANT_A)),
                         len(events_a_before))

        reg.activate_signal(
            TENANT_B, SIGNAL_A, actor='synthetic-b',
            at=T0 + timedelta(minutes=1))
        reg.set_severity(
            TENANT_B, SIGNAL_A, 'warning', actor='synthetic-b',
            at=T0 + timedelta(minutes=2))
        self.assertEqual(reg.get_signal(TENANT_A, SIGNAL_A), rec_a)
        self.assertEqual(reg.get_signal(TENANT_B, SIGNAL_A)['state'],
                         'active')
        self.assertEqual(reg.get_signal(TENANT_B, SIGNAL_A)['severity'],
                         'warning')
        self.assertEqual(reg.list_history(TENANT_A), events_a_before)

        deterministic_b = reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload(source_id='MRWA-B-0002', road='Synthetic B Corridor'),
            source_label=source_b, licence_label=licence)
        llm_b = reg.ingest_with_llm(
            TENANT_B, 'unstructured_notice',
            {'text': 'Synthetic shoulder scouring on Synthetic B Corridor.'},
            transport=lambda request: {
                'title': 'Synthetic B extracted notice',
                'restriction_label': 'shoulder_scouring',
                'corridor_label': 'Synthetic B Corridor',
                'severity': 'advisory',
            },
            corridor_labels=['Synthetic B Corridor'],
            source_label=source_b, licence_label=licence,
            model_label='fake-synthetic-model')
        self.assertEqual(deterministic_b['tenant_id'], TENANT_B)
        self.assertEqual(llm_b['tenant_id'], TENANT_B)
        self.assertEqual(reg.get_signal(TENANT_A, SIGNAL_A), rec_a)
        self.assertEqual(len(reg.list_signals(TENANT_A)), 1)
        self.assertEqual(len(reg.list_signals(TENANT_B)), 3)
        self.assertNotIn(
            'MRWA-B-0002',
            json.dumps(reg.list_signals(TENANT_A), sort_keys=True))
        self.assertNotIn(
            'MRWA-A505-0001',
            json.dumps(reg.list_signals(TENANT_B), sort_keys=True))

    def test_access_agent_cross_tenant_isolation(self):
        agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(T0),
            id_generator=DeterministicIds())
        self.addCleanup(agent.close)
        combo_a, route_a, site_a, corridor_a = (
            'Synthetic Combination A', 'Synthetic Route A',
            'Synthetic Site A', 'Synthetic Corridor A')
        combo_b, route_b, site_b, corridor_b = (
            'Synthetic Combination B', 'Synthetic Route B',
            'Synthetic Site B', 'Synthetic Corridor B')
        week_prev, week_cur = '2026-12-21', '2026-12-28'
        rule_a = agent.create_rule(
            TENANT_A, rule_label=rule_label('A'),
            vehicle_combination=combo_a, route_label=route_a,
            effect='allow',
            conditions={'escort_required': False, 'weather_alert': False},
            rule_id=RULE_A)
        rule_b = agent.create_rule(
            TENANT_B, rule_label=rule_label('B'),
            vehicle_combination=combo_b, route_label=route_b,
            effect='allow',
            conditions={'escort_required': False, 'weather_alert': False},
            rule_id=RULE_B)
        self.assertEqual(rule_a['tenant_id'], TENANT_A)
        self.assertEqual(rule_b['tenant_id'], TENANT_B)
        self.assertIsNone(agent.get_rule(TENANT_B, RULE_A))
        self.assertIsNone(agent.get_rule(TENANT_A, RULE_B))
        self.assertEqual(
            [item['rule_id'] for item in agent.list_rules(TENANT_A)['items']],
            [RULE_A])
        self.assertEqual(
            [item['rule_id'] for item in agent.list_rules(TENANT_B)['items']],
            [RULE_B])
        self.assertNotIn(
            rule_label('A'),
            json.dumps(agent.list_rules(TENANT_B), sort_keys=True))
        self.assertNotIn(
            rule_label('B'),
            json.dumps(agent.list_rules(TENANT_A), sort_keys=True))

        decision_a = agent.evaluate_legality(
            TENANT_A, vehicle_combination=combo_a, route_label=route_a,
            conditions={'escort_required': False, 'weather_alert': False})
        decision_b_foreign = agent.evaluate_legality(
            TENANT_B, vehicle_combination=combo_a, route_label=route_a,
            conditions={'escort_required': False, 'weather_alert': False})
        self.assertEqual(decision_a['decision'], 'legal')
        self.assertEqual(decision_b_foreign['rule_count'], 1)
        self.assertNotEqual(decision_b_foreign['decision'], 'legal')
        self.assertNotIn(
            rule_label('A'),
            json.dumps(decision_b_foreign, sort_keys=True))
        matrix_b = agent.legality_matrix(
            TENANT_B, vehicle_combinations=[combo_a], routes=[route_a],
            conditions={'escort_required': False, 'weather_alert': False})
        self.assertNotIn(
            rule_label('A'), json.dumps(matrix_b, sort_keys=True))

        ready_a = agent.record_route_readiness(
            TENANT_A, **readiness_payload(
                'a', site_label=site_a, corridor_label=corridor_a,
                route_label=route_a, readiness_id=READY_A))
        ready_b = agent.record_route_readiness(
            TENANT_B, **readiness_payload(
                'b', site_label=site_b, corridor_label=corridor_b,
                route_label=route_b, readiness_id=READY_B))
        self.assertEqual(ready_a['tenant_id'], TENANT_A)
        self.assertEqual(ready_b['tenant_id'], TENANT_B)
        list_ready_b = agent.list_route_readiness(TENANT_B)
        self.assertEqual(
            [item['readiness_id'] for item in list_ready_b['items']],
            [READY_B])
        self.assertNotIn(
            site_a, json.dumps(list_ready_b, sort_keys=True))
        assess_b = agent.assess_alternate_routes(TENANT_B)
        self.assertNotIn(
            site_a, json.dumps(assess_b, sort_keys=True))
        self.assertEqual(
            agent.assess_alternate_routes(
                TENANT_B, site_label=site_a)['count'], 0)

        snap_a1 = agent.record_operating_conditions(
            TENANT_A, week_prev,
            {'escort_required': False, 'weather_alert': False,
             'road_surface': 'dry'}, snapshot_id=SNAP_A1)
        snap_a2 = agent.record_operating_conditions(
            TENANT_A, week_cur,
            {'escort_required': True, 'weather_alert': False,
             'road_surface': 'wet'}, snapshot_id=SNAP_A2)
        snap_b1 = agent.record_operating_conditions(
            TENANT_B, week_prev,
            {'escort_required': True, 'weather_alert': False,
             'road_surface': 'dry'}, snapshot_id=SNAP_B1)
        snap_b2 = agent.record_operating_conditions(
            TENANT_B, week_cur,
            {'escort_required': False, 'weather_alert': False,
             'road_surface': 'dry'}, snapshot_id=SNAP_B2)
        self.assertEqual(snap_a1['snapshot_id'], SNAP_A1)
        self.assertEqual(snap_b1['snapshot_id'], SNAP_B1)
        list_cond_b = agent.list_operating_conditions(TENANT_B)
        self.assertEqual(
            [item['snapshot_id'] for item in list_cond_b['items']],
            [SNAP_B1, SNAP_B2])
        self.assertNotIn(
            SNAP_A1, json.dumps(list_cond_b, sort_keys=True))
        diff_b = agent.diff_operating_conditions(
            TENANT_B, previous_week_start=week_prev,
            current_week_start=week_cur)
        self.assertEqual(diff_b['changed_keys'], ['escort_required'])
        self.assertEqual(
            diff_b['changed']['escort_required'],
            {'previous': True, 'current': False})
        self.assertNotIn('wet', json.dumps(diff_b, sort_keys=True))
        self.assertNotIn(
            SNAP_A1, json.dumps(diff_b, sort_keys=True))
        weekly_b = agent.weekly_operating_conditions_diff(
            TENANT_B, week_start=week_cur)
        self.assertEqual(weekly_b['changed_keys'], ['escort_required'])
        self.assertNotIn('wet', json.dumps(weekly_b, sort_keys=True))
        self._assert_same_fixed_error(
            lambda: agent.diff_operating_conditions(
                TENANT_B, previous_week_start='2026-12-07',
                current_week_start=week_cur),
            lambda: agent.diff_operating_conditions(
                TENANT_B, previous_week_start='2026-12-08',
                current_week_start=week_cur),
            (SNAP_A1, TENANT_A, SECRET_MARKER))

        clearance_a = agent.create_clearance(
            TENANT_A, clearance_label='Synthetic Tenant A clearance',
            condition_keys=['escort_required'], clearance_id=CLEAR_A)
        clearance_b = agent.create_clearance(
            TENANT_B, clearance_label='Synthetic Tenant B clearance',
            condition_keys=['escort_required'], clearance_id=CLEAR_B)
        self.assertEqual(clearance_a['clearance_id'], CLEAR_A)
        self.assertEqual(clearance_b['clearance_id'], CLEAR_B)
        list_clear_b = agent.list_clearances(TENANT_B)
        self.assertEqual(
            [item['clearance_id'] for item in list_clear_b['items']],
            [CLEAR_B])
        self.assertNotIn(
            CLEAR_A, json.dumps(list_clear_b, sort_keys=True))
        invalid_b = agent.invalidated_clearances(
            TENANT_B, changed_keys=['escort_required'])
        self.assertEqual(
            invalid_b['invalidated_clearance_ids'], [CLEAR_B])
        self.assertNotIn(
            CLEAR_A, json.dumps(invalid_b, sort_keys=True))
        self.assertEqual(
            [item['clearance_id'] for item in
             agent.list_clearances(TENANT_A)['items']], [CLEAR_A])

        pack_a = agent.generate_permit_pack_draft(
            TENANT_A, site_label=site_a, corridor_label=corridor_a,
            route_label=route_a, vehicle_combination=combo_a,
            conditions={'escort_required': False, 'weather_alert': False},
            week_start=week_cur, required_documents=['Synthetic Doc A'],
            pack_id=PACK_A)
        pack_b = agent.generate_permit_pack_draft(
            TENANT_B, site_label=site_b, corridor_label=corridor_b,
            route_label=route_b, vehicle_combination=combo_b,
            conditions={'escort_required': False, 'weather_alert': False},
            week_start=week_cur, required_documents=['Synthetic Doc B'],
            pack_id=PACK_B)
        self.assertEqual(pack_a['tenant_id'], TENANT_A)
        self.assertEqual(pack_b['tenant_id'], TENANT_B)
        self.assertIsNone(agent.get_permit_pack_draft(TENANT_B, PACK_A))
        self.assertIsNone(agent.get_permit_pack_draft(TENANT_A, PACK_B))
        self.assertEqual(
            agent.get_permit_pack_draft(TENANT_B, PACK_B)['pack_id'], PACK_B)
        list_pack_b = agent.list_permit_pack_drafts(TENANT_B)
        self.assertEqual(
            [item['pack_id'] for item in list_pack_b['items']], [PACK_B])
        self.assertNotIn(
            PACK_A, json.dumps(list_pack_b, sort_keys=True))
        self.assertNotIn(
            'Synthetic Doc A', json.dumps(list_pack_b, sort_keys=True))

        audit_a = agent.list_audit(TENANT_A)
        audit_b = agent.list_audit(TENANT_B)
        self.assertTrue(audit_a['items'])
        self.assertTrue(audit_b['items'])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_B for item in audit_b['items']))
        self.assertEqual(
            agent.list_audit(TENANT_B, entity_id=RULE_A)['total'], 0)
        self.assertEqual(
            agent.list_audit(TENANT_B, entity_id=PACK_A)['total'], 0)
        audit_b_text = json.dumps(audit_b, sort_keys=True)
        for value in (RULE_A, READY_A, SNAP_A1, CLEAR_A, PACK_A,
                      rule_label('A'), site_a, 'Synthetic Doc A'):
            self.assertNotIn(value, audit_b_text)
        self.assertTrue(any(
            item['entity_id'] == RULE_B for item in audit_b['items']))
        self.assertEqual(agent.list_audit(
            TENANT_B, entity_type='rule').get('total'), 1)
        self.assertIsNone(agent.get_rule(
            TENANT_B, 'ravrule_' + 'f' * 24))
        self.assertIsNone(agent.get_permit_pack_draft(
            TENANT_B, 'pack_' + 'f' * 24))
        # B may reuse the same explicit rule id independently without
        # overwriting A's rule record.
        b_same_id_rule = agent.create_rule(
            TENANT_B, rule_label='Synthetic B reused-id rule',
            vehicle_combination=combo_b, route_label=route_b,
            effect='allow',
            conditions={'escort_required': False, 'weather_alert': False},
            rule_id=RULE_A)
        self.assertEqual(b_same_id_rule['tenant_id'], TENANT_B)
        self.assertEqual(b_same_id_rule['rule_label'],
                         'Synthetic B reused-id rule')
        self.assertEqual(agent.get_rule(TENANT_A, RULE_A), rule_a)
        self.assertEqual(agent.get_rule(TENANT_B, RULE_A),
                         b_same_id_rule)

    def test_decision_briefs_cross_tenant_isolation(self):
        clock = [T0]
        store = briefs.PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: clock[0],
            id_generator=DeterministicIds())
        self.addCleanup(store.close)
        rec_a = store.propose_decision(
            TENANT_A, actor='synthetic-actor-a', at=T0,
            decision_id=DECISION_A, **brief_inputs('a'))
        rec_b = store.propose_decision(
            TENANT_B, actor='synthetic-actor-b', at=T0,
            decision_id=DECISION_B, **brief_inputs('b'))
        self.assertEqual(rec_a['tenant_id'], TENANT_A)
        self.assertEqual(rec_b['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_decision(TENANT_B, DECISION_A))
        self.assertIsNone(store.get_decision(TENANT_A, DECISION_B))
        list_b = store.list_decisions(TENANT_B)
        self.assertEqual([item['decision_id'] for item in list_b['items']],
                         [DECISION_B])
        self.assertNotIn(DECISION_A, json.dumps(list_b, sort_keys=True))
        self.assertEqual(store.list_decisions(
            TENANT_B, site_id='a-site-001')['count'], 0)
        self.assertEqual(store.list_decisions(
            TENANT_B, signal_code='low_fuel_reserve')['count'], 1)
        self.assertIsNone(store.get_outcome(TENANT_B, DECISION_A))
        self.assertEqual(
            store.list_savings_ledger(TENANT_B, decision_id=DECISION_A)[
                'count'], 0)
        summary_b_foreign = store.savings_summary(
            TENANT_B, decision_id=DECISION_A)
        self.assertEqual(summary_b_foreign['modelled']['entry_count'], 0)
        self.assertEqual(summary_b_foreign['measured']['entry_count'], 0)
        self.assertEqual(store.list_events(
            TENANT_B, decision_id=DECISION_A), [])
        events_a_before = store.list_events(TENANT_A)
        events_b_before = store.list_events(TENANT_B)

        forbidden = (DECISION_A, TENANT_A, TENANT_B, 'a synthetic',
                     'a-site-001', SECRET_MARKER)
        for foreign_call, missing_call in (
                (lambda: store.approve_decision(
                    TENANT_B, DECISION_A, actor='synthetic-b', at=T0),
                 lambda: store.approve_decision(
                     TENANT_B, MISSING_DECISION, actor='synthetic-b', at=T0)),
                (lambda: store.reject_decision(
                    TENANT_B, DECISION_A, actor='synthetic-b', at=T0),
                 lambda: store.reject_decision(
                     TENANT_B, MISSING_DECISION, actor='synthetic-b', at=T0)),
                (lambda: store.execute_decision(
                    TENANT_B, DECISION_A, actor='synthetic-b', at=T0),
                 lambda: store.execute_decision(
                     TENANT_B, MISSING_DECISION, actor='synthetic-b', at=T0)),
                (lambda: store.log_outcome(
                    TENANT_B, DECISION_A,
                    predicted={'hours_gained': 1, 'cost': 1},
                    actual={'hours_gained': 1, 'cost': 1},
                    actor='synthetic-b', at=T0),
                 lambda: store.log_outcome(
                     TENANT_B, MISSING_DECISION,
                     predicted={'hours_gained': 1, 'cost': 1},
                     actual={'hours_gained': 1, 'cost': 1},
                     actor='synthetic-b', at=T0))):
            self._assert_same_fixed_error(
                foreign_call, missing_call, forbidden)
        self.assertEqual(store.list_events(TENANT_A), events_a_before)
        self.assertEqual(store.list_events(TENANT_B), events_b_before)
        self.assertEqual(store.get_decision(TENANT_A, DECISION_A), rec_a)

        # A owns its lifecycle and outcome; B cannot see or modify them.
        store.approve_decision(
            TENANT_A, DECISION_A, actor='synthetic-approver-a',
            at=T0 + timedelta(hours=1))
        store.execute_decision(
            TENANT_A, DECISION_A, actor='synthetic-executor-a',
            at=T0 + timedelta(hours=2))
        outcome_a = store.log_outcome(
            TENANT_A, DECISION_A,
            predicted={'hours_gained': 6.5, 'cost': 420.5},
            actual={'hours_gained': 8.0, 'cost': 390.0},
            savings={
                'modelled': {
                    'amount': 111.5, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 99.25, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-clerk-a', at=T0 + timedelta(hours=3))
        self.assertEqual(outcome_a['tenant_id'], TENANT_A)
        self.assertIsNone(store.get_outcome(TENANT_B, DECISION_A))
        self.assertEqual(
            store.list_savings_ledger(TENANT_B)['count'], 0)
        self.assertEqual(
            store.savings_summary(TENANT_B, decision_id=DECISION_A)[
                'measured']['entry_count'], 0)
        self.assertEqual(
            store.list_events(TENANT_B, decision_id=DECISION_A), [])

        # B owns an independent lifecycle; ledgers/events/summaries stay
        # strictly tenant-scoped.
        store.approve_decision(
            TENANT_B, DECISION_B, actor='synthetic-approver-b',
            at=T0 + timedelta(hours=1))
        store.execute_decision(
            TENANT_B, DECISION_B, actor='synthetic-executor-b',
            at=T0 + timedelta(hours=2))
        outcome_b = store.log_outcome(
            TENANT_B, DECISION_B,
            predicted={'hours_gained': 2.0, 'cost': 20.0},
            actual={'hours_gained': 3.0, 'cost': 15.0},
            savings={
                'modelled': {
                    'amount': 222.5, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 88.25, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-clerk-b', at=T0 + timedelta(hours=3))
        self.assertEqual(outcome_b['tenant_id'], TENANT_B)
        ledger_a = store.list_savings_ledger(TENANT_A)
        ledger_b = store.list_savings_ledger(TENANT_B)
        self.assertEqual(ledger_a['count'], 2)
        self.assertEqual(ledger_b['count'], 2)
        a_bases = {
            item['basis']: item for item in ledger_a['items']}
        b_bases = {
            item['basis']: item for item in ledger_b['items']}
        self.assertEqual(a_bases['modelled']['amount'], 111.5)
        self.assertEqual(a_bases['measured']['amount'], 99.25)
        self.assertEqual(b_bases['modelled']['amount'], 222.5)
        self.assertEqual(b_bases['measured']['amount'], 88.25)
        self.assertEqual(
            store.list_savings_ledger(
                TENANT_B, decision_id=DECISION_A)['count'], 0)
        self.assertEqual(
            store.list_savings_ledger(
                TENANT_A, decision_id=DECISION_B)['count'], 0)
        self.assertEqual(
            store.savings_summary(TENANT_B, decision_id=DECISION_A)[
                'modelled']['entry_count'], 0)
        self.assertEqual(
            store.savings_summary(TENANT_A, decision_id=DECISION_B)[
                'modelled']['entry_count'], 0)
        self.assertEqual(
            store.get_outcome(TENANT_B, DECISION_B), outcome_b)
        self.assertIsNone(store.get_outcome(TENANT_A, DECISION_B))
        self.assertEqual(
            [event['decision_id'] for event in
             store.list_events(TENANT_B)], [DECISION_B] * 4)
        self.assertEqual(
            [event['decision_id'] for event in
             store.list_events(TENANT_A)], [DECISION_A] * 4)
        self.assertEqual(
            store.list_events(
                TENANT_B, decision_id=DECISION_A, action='outcome_logged'),
            [])
        self.assertEqual(
            store.list_events(TENANT_B, action='outcome_logged')[0][
                'tenant_id'], TENANT_B)
        self.assertNotIn(
            'a synthetic', json.dumps(
                store.list_events(TENANT_B), sort_keys=True))
        self.assertNotIn(
            'b synthetic', json.dumps(
                store.list_events(TENANT_A), sort_keys=True))

        # Reject path remains tenant-scoped.
        rec_reject = store.propose_decision(
            TENANT_A, actor='synthetic-actor-a',
            at=T0 + timedelta(minutes=5), decision_id=DECISION_REJECT,
            **brief_inputs('c'))
        self.assertEqual(rec_reject['status'], 'proposed')
        self._assert_same_fixed_error(
            lambda: store.reject_decision(
                TENANT_B, DECISION_REJECT, actor='synthetic-b',
                at=T0 + timedelta(hours=1)),
            lambda: store.reject_decision(
                TENANT_B, MISSING_DECISION, actor='synthetic-b',
                at=T0 + timedelta(hours=1)),
            (DECISION_REJECT, TENANT_A, SECRET_MARKER))
        rejected = store.reject_decision(
            TENANT_A, DECISION_REJECT, actor='synthetic-approver-a',
            at=T0 + timedelta(hours=1))
        self.assertEqual(rejected['status'], 'rejected')
        self.assertIsNone(store.get_decision(TENANT_B, DECISION_REJECT))
        # B may reuse the same explicit decision id independently without
        # overwriting or exposing A's executed decision/outcome.
        b_same = store.propose_decision(
            TENANT_B, actor='synthetic-actor-b',
            at=T0 + timedelta(hours=4), decision_id=DECISION_A,
            **brief_inputs('b'))
        self.assertEqual(b_same['tenant_id'], TENANT_B)
        self.assertEqual(b_same['status'], 'proposed')
        self.assertEqual(store.get_decision(TENANT_A, DECISION_A)[
            'status'], 'executed')
        self.assertEqual(store.get_decision(TENANT_B, DECISION_A)[
            'status'], 'proposed')
        self.assertEqual(store.get_outcome(TENANT_A, DECISION_A)[
            'tenant_id'], TENANT_A)
        self.assertEqual(store.get_outcome(TENANT_B, DECISION_A), None)

    def test_closure_predictor_cross_tenant_isolation(self):
        store = predictor.PilotClosurePredictorStore(
            ':memory:', now=FakeClock(T0))
        self.addCleanup(store.close)
        corridor = 'Corridor Alpha'
        for event_id, hours in ((EVENT_A1, 4), (EVENT_A2, 8),
                                (EVENT_A3, 12)):
            store.create_historical_event(
                TENANT_A, corridor_label=corridor,
                duration_hours=hours, event_id=event_id)
        for event_id, hours in ((EVENT_B1, 20), (EVENT_B2, 30)):
            store.create_historical_event(
                TENANT_B, corridor_label=corridor,
                duration_hours=hours, event_id=event_id)
        self.assertIsNone(store.get_historical_event(TENANT_B, EVENT_A1))
        self.assertIsNone(store.get_historical_event(TENANT_A, EVENT_B1))
        list_b = store.list_historical_events(TENANT_B)
        self.assertEqual(
            [item['event_id'] for item in list_b['items']],
            [EVENT_B1, EVENT_B2])
        self.assertNotIn(EVENT_A1, json.dumps(list_b, sort_keys=True))
        list_a = store.list_historical_events(TENANT_A)
        self.assertEqual(
            [item['event_id'] for item in list_a['items']],
            [EVENT_A1, EVENT_A2, EVENT_A3])
        self.assertNotIn(EVENT_B1, json.dumps(list_a, sort_keys=True))

        est_a = store.estimate_duration_for_tenant(
            TENANT_A, corridor_label=corridor)
        est_b = store.estimate_duration_for_tenant(
            TENANT_B, corridor_label=corridor)
        self.assertEqual(est_a['sample_count'], 3)
        self.assertEqual(est_a['p50_hours'], 8.0)
        self.assertEqual(est_a['p80_hours'], 10.4)
        self.assertEqual(est_b['sample_count'], 2)
        self.assertEqual(est_b['p50_hours'], 25.0)
        self.assertEqual(est_b['p80_hours'], 28.0)
        self.assertEqual(est_b['tenant_id'], TENANT_B)
        other_b = store.estimate_duration_for_tenant(
            TENANT_B, corridor_label='Corridor Only A')
        self.assertEqual(other_b['sample_count'], 0)
        self.assertEqual(other_b['status'], 'insufficient_data')

        breach_a = store.estimate_breach_probability_for_tenant(
            TENANT_A, corridor_label=corridor, runway_hours=10)
        breach_b = store.estimate_breach_probability_for_tenant(
            TENANT_B, corridor_label=corridor, runway_hours=10)
        self.assertEqual(breach_a['sample_count'], 3)
        self.assertAlmostEqual(breach_a['probability'], 1 / 3, places=6)
        self.assertEqual(breach_b['sample_count'], 2)
        self.assertEqual(breach_b['probability'], 1.0)
        vs_a = store.breach_probability_vs_runway_for_tenant(
            TENANT_A, corridor_label=corridor, hours_to_reserve=10,
            hours_to_empty=18)
        vs_b = store.breach_probability_vs_runway_for_tenant(
            TENANT_B, corridor_label=corridor, hours_to_reserve=10,
            hours_to_empty=25)
        self.assertAlmostEqual(
            vs_a['breach_probability_vs_reserve'], 1 / 3, places=6)
        self.assertEqual(vs_a['breach_probability_vs_empty'], 0.0)
        self.assertEqual(vs_b['breach_probability_vs_reserve'], 1.0)
        self.assertEqual(vs_b['breach_probability_vs_empty'], 0.5)

        pred_a = store.create_prediction_snapshot(
            TENANT_A, corridor_label=corridor, hours_to_reserve=10,
            hours_to_empty=18, actor='synthetic-a',
            prediction_id=PRED_A1)
        pred_b = store.create_prediction_snapshot(
            TENANT_B, corridor_label=corridor, hours_to_reserve=10,
            hours_to_empty=25, actor='synthetic-b',
            prediction_id=PRED_B1)
        self.assertEqual(pred_a['sample_count'], 3)
        self.assertEqual(pred_a['p50_hours'], 8.0)
        self.assertEqual(pred_b['sample_count'], 2)
        self.assertEqual(pred_b['p50_hours'], 25.0)
        self.assertIsNone(store.get_prediction(TENANT_B, PRED_A1))
        self.assertIsNone(store.get_prediction(TENANT_A, PRED_B1))
        self.assertEqual(
            [item['prediction_id'] for item in
             store.list_predictions(TENANT_B)['items']], [PRED_B1])
        self.assertEqual(
            [item['prediction_id'] for item in
             store.list_predictions(TENANT_A)['items']], [PRED_A1])
        self.assertNotIn(
            PRED_A1, json.dumps(
                store.list_predictions(TENANT_B), sort_keys=True))
        with self.assertRaises(predictor.ClosurePredictorValidationError):
            store.create_prediction_snapshot(
                TENANT_B, corridor_label='Corridor Only A',
                hours_to_reserve=10)

        events_a_before = store.list_events(TENANT_A)
        events_b_before = store.list_events(TENANT_B)
        forbidden = (PRED_A1, TENANT_A, TENANT_B, SECRET_MARKER)
        foreign = self._assert_same_fixed_error(
            lambda: store.record_prediction_outcome(
                TENANT_B, PRED_A1, actual_breach=True,
                actual_duration_hours=14, actor='synthetic-b'),
            lambda: store.record_prediction_outcome(
                TENANT_B, MISSING_PREDICTION, actual_breach=True,
                actual_duration_hours=14, actor='synthetic-b'),
            forbidden)
        self.assertEqual(foreign.status, 404)
        self.assertEqual(store.list_events(TENANT_A), events_a_before)
        self.assertEqual(store.list_events(TENANT_B), events_b_before)
        outcome_a = store.record_prediction_outcome(
            TENANT_A, PRED_A1, actual_breach=True,
            actual_duration_hours=14, actor='synthetic-a')
        self.assertEqual(outcome_a['tenant_id'], TENANT_A)
        self.assertEqual(outcome_a['prediction_id'], PRED_A1)
        outcome_b = store.record_prediction_outcome(
            TENANT_B, PRED_B1, actual_breach=True,
            actual_duration_hours=20, actor='synthetic-b')
        self.assertEqual(outcome_b['tenant_id'], TENANT_B)
        self.assertEqual(outcome_b['prediction_id'], PRED_B1)

        # Add an unmatched A prediction; B calibration must not see it.
        pred_a2 = store.create_prediction_snapshot(
            TENANT_A, corridor_label=corridor, hours_to_reserve=10,
            actor='synthetic-a', prediction_id=PRED_A2)
        self.assertEqual(pred_a2['sample_count'], 3)
        calib_a = store.run_calibration(TENANT_A, corridor_label=corridor)
        calib_b = store.run_calibration(TENANT_B, corridor_label=corridor)
        self.assertEqual(calib_a['predictions_considered'], 2)
        self.assertEqual(calib_a['outcomes_matched'], 1)
        self.assertEqual(calib_b['predictions_considered'], 1)
        self.assertEqual(calib_b['outcomes_matched'], 1)
        self.assertEqual(calib_b['tenant_id'], TENANT_B)
        self.assertNotIn(
            PRED_A1, json.dumps(calib_b, sort_keys=True))

        events_a = store.list_events(TENANT_A)
        events_b = store.list_events(TENANT_B)
        self.assertTrue(events_a['items'])
        self.assertTrue(events_b['items'])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_B for item in events_b['items']))
        self.assertNotIn(
            PRED_A1, json.dumps(events_b, sort_keys=True))
        self.assertNotIn(
            EVENT_A1, json.dumps(events_b, sort_keys=True))
        self.assertEqual(
            store.list_events(TENANT_B, action='prediction_recorded')[
                'count'], 1)
        self.assertEqual(
            store.list_events(TENANT_A, action='outcome_recorded')[
                'count'], 1)
        # Historical event lookup returns None for foreign/missing alike;
        # same explicit id in B creates an independent record without
        # overwriting A.
        self.assertIsNone(store.get_historical_event(TENANT_B, EVENT_A1))
        b_same = store.create_historical_event(
            TENANT_B, corridor_label='Corridor Only B', duration_hours=7,
            event_id=EVENT_A1)
        self.assertEqual(b_same['tenant_id'], TENANT_B)
        self.assertEqual(
            store.get_historical_event(TENANT_A, EVENT_A1)['tenant_id'],
            TENANT_A)
        self.assertEqual(
            store.get_historical_event(TENANT_A, EVENT_A1)[
                'duration_hours'], 4.0)
        self.assertEqual(
            store.get_historical_event(TENANT_B, EVENT_A1)[
                'duration_hours'], 7.0)

    def test_supplier_chaser_cross_tenant_isolation(self):
        store = chaser.PilotSupplierChaserStore(
            ':memory:', now=FakeClock(T0),
            id_generator=DeterministicIds())
        self.addCleanup(store.close)
        chase_a = store.create_chase(
            TENANT_A, chase_id=CHASE_A, **chase_args('a'))['chase']
        chase_a2 = store.create_chase(
            TENANT_A, chase_id=CHASE_A2, **chase_args(
                'a', docket_reference='SYN-DOCKET-A-002',
                subject_label='Synthetic Load A-002'))['chase']
        chase_b = store.create_chase(
            TENANT_B, chase_id=CHASE_B, **chase_args('b'))['chase']
        store.raise_exception(
            TENANT_A, CHASE_A2, exception_code='docket_missing',
            at=T0 + timedelta(minutes=1))
        draft_a = store.create_draft(
            TENANT_A, CHASE_A, body='Synthetic Tenant A chase draft',
            actor='synthetic-a')['draft']
        draft_a_id = draft_a['draft_id']
        self.assertEqual(chase_a['tenant_id'], TENANT_A)
        self.assertEqual(chase_b['tenant_id'], TENANT_B)
        self.assertEqual(draft_a['chase_id'], CHASE_A)
        self.assertIsNone(store.get_chase(TENANT_B, CHASE_A))
        self.assertIsNone(store.get_chase(TENANT_B, CHASE_A2))
        self.assertIsNone(store.get_draft(TENANT_B, draft_a_id))
        self.assertEqual(
            [item['chase_id'] for item in
             store.list_chases(TENANT_B)['items']], [CHASE_B])
        self.assertNotIn(
            CHASE_A, json.dumps(store.list_chases(TENANT_B),
                                sort_keys=True))
        self.assertEqual(
            [item['chase_id'] for item in
             store.chase_queue(TENANT_B, at=T0)['items']], [CHASE_B])
        self.assertEqual(
            store.due_chases(TENANT_B, at=T0 + timedelta(hours=3))['count'],
            1)  # B's own chase becomes due; no A overdue records leak.
        self.assertEqual(
            store.overdue_escalations(
                TENANT_B, at=T0 + timedelta(hours=7))['count'], 1)
        self.assertEqual(
            store.list_exceptions(TENANT_B, at=T0)['count'], 0)
        self.assertEqual(
            store.list_drafts(TENANT_B)['count'], 0)
        self.assertEqual(
            store.list_drafts(TENANT_B, chase_id=CHASE_A)['count'], 0)
        self.assertEqual(
            store.list_responses(TENANT_B, CHASE_A)['count'], 0)
        self.assertEqual(
            store.list_events(TENANT_B, chase_id=CHASE_A)['count'], 0)
        summary_b = store.status_summary(TENANT_B, at=T0)
        self.assertEqual(summary_b['total'], 1)
        self.assertEqual(summary_b['open'], 1)
        self.assertEqual(summary_b['exception'], 0)
        self.assertNotIn(
            CHASE_A, json.dumps(summary_b, sort_keys=True))

        events_a_before = store.list_events(TENANT_A)['items']
        events_b_before = store.list_events(TENANT_B)['items']
        forbidden = (CHASE_A, CHASE_A2, draft_a_id, TENANT_A, TENANT_B,
                     SECRET_MARKER)
        for foreign_call, missing_call in (
                (lambda: store.record_response(
                    TENANT_B, CHASE_A, response_status='no_response'),
                 lambda: store.record_response(
                     TENANT_B, MISSING_CHASE, response_status='no_response')),
                (lambda: store.create_draft(
                    TENANT_B, CHASE_A, body='Synthetic foreign draft'),
                 lambda: store.create_draft(
                     TENANT_B, MISSING_CHASE,
                     body='Synthetic foreign draft')),
                (lambda: store.escalate_chase(TENANT_B, CHASE_A),
                 lambda: store.escalate_chase(TENANT_B, MISSING_CHASE)),
                (lambda: store.raise_exception(
                    TENANT_B, CHASE_A, exception_code='other'),
                 lambda: store.raise_exception(
                     TENANT_B, MISSING_CHASE, exception_code='other')),
                (lambda: store.resolve_exception(TENANT_B, CHASE_A),
                 lambda: store.resolve_exception(TENANT_B, MISSING_CHASE)),
                (lambda: store.close_chase(TENANT_B, CHASE_A),
                 lambda: store.close_chase(TENANT_B, MISSING_CHASE)),
                (lambda: store.cancel_chase(TENANT_B, CHASE_A),
                 lambda: store.cancel_chase(TENANT_B, MISSING_CHASE))):
            self._assert_same_fixed_error(
                foreign_call, missing_call, forbidden)
        for foreign_call, missing_call in (
                (lambda: store.approve_draft(
                    TENANT_B, draft_a_id, approved_by='synthetic-reviewer'),
                 lambda: store.approve_draft(
                     TENANT_B, MISSING_DRAFT,
                     approved_by='synthetic-reviewer')),
                (lambda: store.reject_draft(
                    TENANT_B, draft_a_id, rejected_by='synthetic-reviewer'),
                 lambda: store.reject_draft(
                     TENANT_B, MISSING_DRAFT,
                     rejected_by='synthetic-reviewer'))):
            self._assert_same_fixed_error(
                foreign_call, missing_call, forbidden)
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A), chase_a)
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A2)['status'],
                         'exception')
        self.assertEqual(store.get_draft(TENANT_A, draft_a_id)['status'],
                         'pending_approval')
        self.assertEqual(store.list_events(TENANT_A)['items'],
                         events_a_before)
        self.assertEqual(store.list_events(TENANT_B)['items'],
                         events_b_before)
        self.assertEqual(
            store.list_events(TENANT_B)['items'][0]['tenant_id'], TENANT_B)
        self.assertNotIn(
            'Synthetic Tenant A chase draft',
            json.dumps(store.list_events(TENANT_B), sort_keys=True))

        # B's own mutations stay B-only; A's records/audit are untouched.
        store.record_response(
            TENANT_B, CHASE_B, response_status='eta_confirmed',
            eta_at=T0 + timedelta(hours=4), note='Synthetic B response',
            at=T0 + timedelta(minutes=5))
        store.close_chase(
            TENANT_B, CHASE_B, at=T0 + timedelta(minutes=10))
        self.assertEqual(store.get_chase(TENANT_B, CHASE_B)['status'],
                         'closed')
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A), chase_a)
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A2)['status'],
                         'exception')
        self.assertEqual(store.list_events(TENANT_A)['items'],
                         events_a_before)
        self.assertEqual(
            store.get_draft(TENANT_A, draft_a_id)['status'],
            'pending_approval')

        # Same explicit chase id in B is independent and never overwrites A.
        b_same = store.create_chase(
            TENANT_B, chase_id=CHASE_A, **chase_args(
                'b', supplier_label='Synthetic Supplier B Same Id',
                docket_reference='SYN-DOCKET-B-SAME',
                subject_label='Synthetic Load B Same Id'))['chase']
        self.assertEqual(b_same['tenant_id'], TENANT_B)
        self.assertEqual(b_same['supplier_label'],
                         'Synthetic Supplier B Same Id')
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A), chase_a)
        self.assertEqual(
            store.get_chase(TENANT_B, CHASE_A)['supplier_label'],
            'Synthetic Supplier B Same Id')
        self.assertEqual(store.get_chase(TENANT_A, CHASE_A2)['status'],
                         'exception')
        self.assertEqual(store.list_events(TENANT_A)['items'],
                         events_a_before)

    def test_secret_free_errors_and_static_no_network_contract(self):
        # Secret-like tenant ids are rejected with fixed messages that never
        # echo the secret marker across all five modules.
        watcher_reg = watcher.PilotSignalWatcherRegistry(
            ':memory:', now=lambda: T0.timestamp())
        self.addCleanup(watcher_reg.close)
        access_agent = access.PilotAccessAgent(
            ':memory:', now=FakeClock(T0))
        self.addCleanup(access_agent.close)
        briefs_store = briefs.PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0)
        self.addCleanup(briefs_store.close)
        predictor_store = predictor.PilotClosurePredictorStore(
            ':memory:', now=FakeClock(T0))
        self.addCleanup(predictor_store.close)
        chaser_store = chaser.PilotSupplierChaserStore(
            ':memory:', now=FakeClock(T0))
        self.addCleanup(chaser_store.close)
        for call, error_type in (
                (lambda: watcher_reg.list_signals(SECRET_ASSIGNMENT),
                 watcher.SignalValidationError),
                (lambda: access_agent.list_rules(SECRET_ASSIGNMENT),
                 access.AccessAgentError),
                (lambda: briefs_store.list_decisions(SECRET_ASSIGNMENT),
                 briefs.DecisionBriefsError),
                (lambda: predictor_store.list_events(SECRET_ASSIGNMENT),
                 predictor.ClosurePredictorError),
                (lambda: chaser_store.list_chases(SECRET_ASSIGNMENT),
                 chaser.SupplierChaserError)):
            exc = self._capture(call)
            self.assertIsInstance(exc, error_type)
            self.assertNotIn(SECRET_MARKER, str(exc))
            self.assertLess(len(str(exc)), 240)

        self.assertIn('NOT YET READY FOR PILOTS',
                      ' '.join((__doc__ or '').split()))
        # No network/send imports or hidden external calls in the five
        # agent modules; all retain the honest pilot-readiness notice.
        for module in (watcher, access, briefs, predictor, chaser):
            source = Path(module.__file__).read_text(encoding='utf-8')
            tree = ast.parse(source)
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(
                        alias.name.split('.')[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    if node.module:
                        imported.add(node.module.split('.')[0])
            self.assertFalse(
                imported & FORBIDDEN_NETWORK_IMPORTS,
                (module.__name__, imported & FORBIDDEN_NETWORK_IMPORTS))
        # Supplier chaser has no send/network method at all.
        for forbidden_name in ('send_draft', 'send_message', 'send_email',
                               'deliver', 'send'):
            self.assertFalse(hasattr(
                chaser.PilotSupplierChaserStore, forbidden_name))


if __name__ == '__main__':
    unittest.main()

"""A517 HTTP gate tests for the read-only agent facade route.

Synthetic fixtures on one shared temp private SQLite file and loopback HTTP
only; no real customers, suppliers, roads, permits, contacts, secrets, email,
network, provider, LLM or sending calls. Proves: tenant-authenticated
``GET /api/pilot/agents`` returns only the authenticated tenant's agent
summary shape, unauthenticated/forged/tenant-confusion attempts fail fixed
secret-free, storage failure returns fixed 503 shape, GET/POST perform no
facade mutation, and modelled/synthetic labels are preserved.
"""

from datetime import datetime, timedelta, timezone
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline.mining_server import MiningService, route_for_log

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
T0 = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
FIXED_NOW = T0 + timedelta(hours=7)
CORRIDOR = 'Synthetic Corridor A517'
ROUTE = 'Synthetic Route A517'
SITE = 'Synthetic Site A517'
COMBO = 'Synthetic Combination A517'
RAW_SIGNAL_DETAIL = 'SYNTHETIC-RAW-SIGNAL-DETAIL-A517'
RAW_MOVE_LABEL = 'SYNTHETIC-RAW-MOVE-LABEL-A517'
RAW_DRAFT_BODY = 'SYNTHETIC-RAW-DRAFT-BODY-A517'
RAW_RESPONSE_NOTE = 'SYNTHETIC-RAW-RESPONSE-NOTE-A517'
FORBIDDEN_OUTPUT_MARKERS = (
    RAW_SIGNAL_DETAIL, RAW_MOVE_LABEL, RAW_DRAFT_BODY, RAW_RESPONSE_NOTE,
)
SECRET_PATTERN = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer|'
    r'authorization)\s*[:=])|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')
EMAIL_PATTERN = re.compile(
    r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
PHONE_PATTERN = re.compile(r'(?:\+\d[\d\s().-]{7,}\d|\b\d{9,}\b)')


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
        return {
            table: connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            for table in tables
        }
    finally:
        connection.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def seed_facade_data(path, tenant_a, tenant_b):
    """Seed tenant A scenario and tenant B signals via real public APIs."""
    with signals.PilotSignalWatcherRegistry(path, now=FakeClock(T0)) as store:
        signal = store.ingest_deterministic(
            tenant_a, 'main_roads_wa_closure', {
                'id': 'MRWA-A517-1',
                'road': CORRIDOR,
                'location': ROUTE,
                'incident_type': 'Road closure',
                'closure_type': 'Closed in both directions',
                'status': 'Active',
                'traffic_impact': 'Heavy',
                'updated_at': '23/12/2026 08:30:00',
                'detail': RAW_SIGNAL_DETAIL,
            },
            source_label='Synthetic Main Roads WA fixture A517',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-planner', at=T0)
        store.set_state(
            tenant_a, signal['signal_id'], 'active',
            actor='synthetic-planner', at=T0 + timedelta(minutes=5))
        for index in (1, 2):
            store.ingest_deterministic(
                tenant_b, 'main_roads_wa_closure', {
                    'id': f'MRWA-B517-{index}',
                    'road': 'Synthetic Corridor B517',
                    'location': f'Synthetic Route B517-{index}',
                    'incident_type': 'Road closure',
                    'closure_type': 'Closed in both directions',
                    'status': 'Active',
                    'traffic_impact': 'Heavy',
                    'updated_at': '23/12/2026 09:00:00',
                    'detail': 'Synthetic fixture B only.',
                },
                source_label='Synthetic Main Roads WA fixture B517',
                licence_label='Synthetic fixture licence not verified',
                actor='synthetic-planner', at=T0)

    with closure.PilotClosurePredictorStore(path, now=FakeClock(T0)) as store:
        for hours in (2, 4, 6, 8):
            store.create_historical_event(
                tenant_a, corridor_label=CORRIDOR, duration_hours=hours,
                source_label='synthetic_scenario_event',
                actor='synthetic-planner',
                at=T0 + timedelta(minutes=10))
        prediction = store.create_prediction_snapshot(
            tenant_a, corridor_label=CORRIDOR, runway_hours=5.0,
            actor='synthetic-planner', at=T0 + timedelta(minutes=20))
        store.record_prediction_outcome(
            tenant_a, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-planner',
            at=T0 + timedelta(minutes=30))

    with access.PilotAccessAgent(path, now=FakeClock(T0)) as store:
        store.create_rule(
            tenant_a, rule_label='Synthetic allow escort rule A517',
            vehicle_combination=COMBO, route_label=ROUTE, effect='allow',
            conditions={'escort_required': False},
            required_documents=['Synthetic Caller Document A517'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=40))
        store.record_route_readiness(
            tenant_a, site_label=SITE, corridor_label=CORRIDOR,
            route_label=ROUTE, route_role='alternate', status='ready',
            actor='synthetic-planner', at=T0 + timedelta(minutes=41))
        store.record_operating_conditions(
            tenant_a, '2026-12-14',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-planner', at=T0 + timedelta(minutes=42))
        store.record_operating_conditions(
            tenant_a, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-planner', at=T0 + timedelta(minutes=42))
        store.create_clearance(
            tenant_a, clearance_label='Synthetic clearance A517',
            condition_keys=['escort_required'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=43))
        store.generate_permit_pack_draft(
            tenant_a, site_label=SITE, corridor_label=CORRIDOR,
            route_label=ROUTE, vehicle_combination=COMBO,
            conditions={'escort_required': False, 'weather_alert': False},
            week_start='2026-12-21',
            required_documents=['Synthetic Caller Document A517'],
            actor='synthetic-planner', at=T0 + timedelta(minutes=44))

    with decisions.PilotDecisionBriefsRegistry(path, now=FakeClock(T0)) as store:
        decision = store.propose_decision(
            tenant_a,
            signal={
                'code': 'synthetic_closure_warning',
                'label': 'Synthetic corridor closure warning A517',
                'site_id': 'site-a517',
                'observed_at': T0 - timedelta(minutes=15),
                'severity': 'high',
                'source_label': 'synthetic',
            },
            forecast={
                'model_label': 'synthetic_runway_model_v1',
                'p50_hours': 7.0,
                'p80_hours': 10.4,
            },
            runway={
                'measured_at': T0 - timedelta(hours=2),
                'hours_to_reserve': 10.0,
                'safety_buffer_hours': 2.0,
            },
            moves=[{
                'code': 'bring_forward',
                'label': RAW_MOVE_LABEL,
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': 'synthetic_aud',
            }],
            actor='synthetic-planner', at=T0 + timedelta(hours=1))
        decision_id = decision['decision_id']
        store.approve_decision(
            tenant_a, decision_id, actor='synthetic-duty-manager',
            at=T0 + timedelta(hours=1, minutes=10))
        store.execute_decision(
            tenant_a, decision_id, actor='synthetic-shift-lead',
            at=T0 + timedelta(hours=1, minutes=20))
        store.log_outcome(
            tenant_a, decision_id,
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

    with chaser.PilotSupplierChaserStore(path, now=FakeClock(T0)) as store:
        first = store.create_chase(
            tenant_a, supplier_id='sup_' + 'a' * 24,
            supplier_label='Synthetic Supplier A517',
            docket_reference='SYN-DOCKET-A517-1',
            subject_label='Synthetic Load A517-1',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-planner', at=T0 + timedelta(hours=2))['chase']
        draft = store.create_draft(
            tenant_a, first['chase_id'], body=RAW_DRAFT_BODY,
            actor='synthetic-planner',
            at=T0 + timedelta(hours=2, minutes=10))['draft']
        store.approve_draft(
            tenant_a, draft['draft_id'],
            approved_by='Synthetic Human Approver',
            at=T0 + timedelta(hours=2, minutes=20))
        store.record_response(
            tenant_a, first['chase_id'], response_status='docket_provided',
            note=RAW_RESPONSE_NOTE, actor='synthetic-planner',
            at=T0 + timedelta(hours=2, minutes=30))
        store.create_chase(
            tenant_a, supplier_id='sup_' + 'b' * 24,
            supplier_label='Synthetic Supplier B517',
            docket_reference='SYN-DOCKET-A517-2',
            subject_label='Synthetic Load A517-2',
            chase_due_at=T0 + timedelta(hours=3),
            escalation_due_at=T0 + timedelta(hours=5),
            actor='synthetic-planner', at=T0 + timedelta(hours=2))


class FacadeHTTPGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.service.auth.create_user(
            self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, 'b@example.com', PASSWORD_B, 'member')
        self.path = Path(self.tmp.name) / 'pilot.sqlite3'
        seed_facade_data(self.path, self.tenant_a, self.tenant_b)
        # Freeze facade clock deterministically after real service wiring.
        self.service.agent_facade._now = lambda: FIXED_NOW

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, extra=None, cookie='', method=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method=method or ('POST' if body is not None else 'GET'))
        try:
            response = urlopen(req, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type:
            payload = json.loads(raw)
        else:
            payload = raw
        return response.status, payload, response.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login',
            {'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(payload.get('status'), 'authenticated')
        return headers['Set-Cookie'].split(';')[0]

    def assert_secret_pii_free(self, payload):
        text = json.dumps(payload, sort_keys=True)
        for marker in FORBIDDEN_OUTPUT_MARKERS:
            self.assertNotIn(marker, text)
        self.assertIsNone(SECRET_PATTERN.search(text))
        self.assertIsNone(EMAIL_PATTERN.search(text))
        self.assertIsNone(PHONE_PATTERN.search(text))

    def test_authenticated_summary_shape_isolation_auth_and_no_mutation(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        cookie_b = self.login('b@example.com', PASSWORD_B)
        rows_before = database_snapshot(self.path)
        hash_before = file_sha256(self.path)

        self.assertEqual(
            route_for_log('/api/pilot/agents?tenant_id=secret-query'),
            '/api/pilot/agents')

        status, summary_a, headers = self.request(
            '/api/pilot/agents', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(summary_a['format'], facade.SUMMARY_FORMAT)
        self.assertEqual(summary_a['version'], facade.SUMMARY_VERSION)
        self.assertEqual(summary_a['tenant_id'], self.tenant_a)
        self.assertEqual(
            summary_a['evaluated_at'],
            FIXED_NOW.isoformat(timespec='microseconds'))
        self.assertTrue(summary_a['read_only'])
        self.assertFalse(summary_a['mutation_performed'])
        self.assertFalse(summary_a['network_used'])
        self.assertFalse(summary_a['llm_used'])
        self.assertEqual(summary_a['external_calls'], 0)
        self.assertTrue(summary_a['synthetic_only'])
        self.assertTrue(
            summary_a['modelled_and_measured_labels_preserved'])
        self.assertTrue(summary_a['not_yet_ready_for_pilots'])
        self.assertEqual(
            summary_a['agent_order'], list(facade.AGENT_ORDER))
        self.assertEqual(summary_a['agent_count'], 5)
        self.assertEqual(summary_a['per_agent_status'], {
            name: 'ok' for name in facade.AGENT_ORDER})
        self.assertEqual(summary_a['per_agent_data_state'], {
            name: 'populated' for name in facade.AGENT_ORDER})

        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts'], {
                'signals_total': 1,
                'by_state': {
                    'detected': 0, 'active': 1,
                    'resolved': 0, 'cancelled': 0},
                'by_severity': {
                    'unknown': 0, 'advisory': 0, 'watch': 0,
                    'warning': 0, 'severe': 1},
                'by_source_type': {
                    'main_roads_wa_closure': 1, 'bom_warning': 0,
                    'unstructured_notice': 0},
                'by_extraction_basis': {
                    'deterministic_parser': 1,
                    'llm_injected_transport': 0},
                'active_signals': 1,
                'open_signals': 1,
                'transport_calls_total': 0,
                'audit_events': 2,
            })
        self.assertEqual(
            summary_a['agents']['access_agent']['counts'], {
                'rules_total': 1,
                'route_readiness_snapshots': 1,
                'operating_condition_snapshots': 2,
                'clearances_total': 1,
                'permit_pack_drafts': 1,
                'audit_events': 6,
            })
        self.assertEqual(
            summary_a['agents']['access_agent']['permit_packs']
            ['lodgement_status'], 'not_lodged')
        self.assertEqual(
            summary_a['agents']['access_agent']['legality_engine']
            ['decision_source'], 'caller_supplied_rules_only')
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts'], {
                'decisions_total': 1,
                'by_status': {
                    'proposed': 0, 'approved': 0,
                    'rejected': 0, 'executed': 1},
                'outcomes_logged': 1,
                'savings_entries_modelled': 1,
                'savings_entries_measured': 1,
                'audit_events': 4,
            })
        self.assertEqual(
            summary_a['agents']['decision_briefs']['savings_summary']
            ['modelled']['by_unit']['synthetic_aud'],
            {'entry_count': 1, 'total': 100.0})
        self.assertEqual(
            summary_a['agents']['decision_briefs']['savings_summary']
            ['measured']['by_unit']['synthetic_aud'],
            {'entry_count': 1, 'total': 80.0})
        self.assertTrue(
            summary_a['agents']['decision_briefs']['savings_summary']
            ['strictly_separated'])
        self.assertFalse(
            summary_a['agents']['decision_briefs']['savings_summary']
            ['combined_total_returned'])
        self.assertEqual(
            summary_a['agents']['closure_predictor']['counts'], {
                'historical_events': 4,
                'predictions_total': 1,
                'outcomes_matched': 1,
                'predictions_considered': 1,
                'audit_events': 6,
            })
        self.assertFalse(
            summary_a['agents']['closure_predictor']['labels']
            ['calibrated_probability'])
        self.assertFalse(
            summary_a['agents']['closure_predictor']['labels']
            ['accuracy_claimed'])
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts'], {
                'chases_total': 2,
                'by_status': {
                    'open': 1, 'escalated': 0, 'responded': 1,
                    'exception': 0, 'closed': 0, 'cancelled': 0},
                'by_timer_state': {
                    'scheduled': 0, 'due': 0, 'overdue': 1},
                'drafts_total': 1,
                'drafts_by_status': {
                    'pending_approval': 0, 'approved': 1, 'rejected': 0},
                'responses_total': 1,
                'audit_events': 5,
            })
        self.assertFalse(
            summary_a['agents']['supplier_chaser']['labels']
            ['sending_enabled'])
        self.assertEqual(
            summary_a['aggregate']['total_tracked_records'], 17)
        self.assertEqual(
            summary_a['aggregate']['total_audit_events'], 23)
        self.assertTrue(summary_a['labels']['preserved'])
        self.assertTrue(
            summary_a['labels']['modelled_and_measured_separated'])
        self.assert_secret_pii_free(summary_a)
        self.assertEqual(summary_a['tenant_id'], self.tenant_a)
        self.assertNotIn(self.tenant_b, json.dumps(summary_a))
        self.assertTrue(headers.get('X-Request-ID'))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')

        # Deterministic repeat GET and no state mutation.
        status2, summary_a2, _ = self.request(
            '/api/pilot/agents', cookie=cookie_a)
        self.assertEqual(status2, 200)
        self.assertEqual(summary_a2, summary_a)
        self.assertEqual(database_snapshot(self.path), rows_before)
        self.assertEqual(file_sha256(self.path), hash_before)

        # Tenant B sees only its own two signals and none of tenant A.
        status_b, summary_b, _ = self.request(
            '/api/pilot/agents', cookie=cookie_b)
        self.assertEqual(status_b, 200)
        self.assertEqual(summary_b['tenant_id'], self.tenant_b)
        self.assertEqual(
            summary_b['agents']['signal_watcher']['counts']
            ['signals_total'], 2)
        self.assertEqual(
            summary_b['agents']['signal_watcher']['counts']['by_state']
            ['detected'], 2)
        self.assertEqual(
            summary_b['agents']['signal_watcher']['counts']['by_state']
            ['active'], 0)
        self.assertEqual(
            summary_b['agents']['access_agent']['counts']['rules_total'], 0)
        self.assertEqual(
            summary_b['agents']['decision_briefs']['counts']
            ['decisions_total'], 0)
        self.assertEqual(
            summary_b['agents']['closure_predictor']['counts']
            ['historical_events'], 0)
        self.assertEqual(
            summary_b['agents']['supplier_chaser']['counts']
            ['chases_total'], 0)
        self.assertEqual(
            summary_b['aggregate']['total_tracked_records'], 2)
        self.assertEqual(
            summary_b['aggregate']['total_audit_events'], 2)
        self.assertNotEqual(summary_a, summary_b)
        self.assertNotIn(self.tenant_a, json.dumps(summary_b))
        self.assert_secret_pii_free(summary_b)
        self.assertEqual(database_snapshot(self.path), rows_before)
        self.assertEqual(file_sha256(self.path), hash_before)

        # Tenant-confusion query params are ignored; tenant from session only.
        status_bq, summary_bq, _ = self.request(
            f'/api/pilot/agents?tenant_id={self.tenant_a}'
            f'&principal_tenant={self.tenant_a}', cookie=cookie_b)
        self.assertEqual(status_bq, 200)
        self.assertEqual(summary_bq, summary_b)
        status_aq, summary_aq, _ = self.request(
            f'/api/pilot/agents?tenant_id={self.tenant_b}', cookie=cookie_a)
        self.assertEqual(status_aq, 200)
        self.assertEqual(summary_aq, summary_a)

        # Unauthenticated and forged sessions are fixed secret-free 401s.
        for cookie in ('', 'atlasiq_pilot_session=forged-session-token'):
            status_u, payload_u, headers_u = self.request(
                '/api/pilot/agents', cookie=cookie)
            self.assertEqual(status_u, 401)
            self.assertEqual(
                payload_u['error'],
                'Sign in with a pilot account to continue.')
            self.assertEqual(
                set(payload_u), {'error', 'request_id'})
            self.assertEqual(
                payload_u['request_id'], headers_u['X-Request-ID'])
            self.assertNotIn('Set-Cookie', headers_u)
            self.assert_secret_pii_free(payload_u)
            self.assertNotIn(self.tenant_a, json.dumps(payload_u))
            self.assertNotIn(self.tenant_b, json.dumps(payload_u))

        # Shared-token-only request cannot bypass pilot session auth.
        shared_status, shared_payload, _ = self.request(
            '/api/login', {'token': TOKEN}, cookie='')
        self.assertEqual(shared_status, 200)
        status_s, payload_s, _ = self.request(
            '/api/pilot/agents', cookie='')
        self.assertEqual(status_s, 401)
        self.assertNotIn('summary', payload_s)

        # Read-only route: POST is unsupported and mutates nothing.
        status_p, payload_p, _ = self.request(
            '/api/pilot/agents', body={}, cookie=cookie_a)
        self.assertIn(status_p, (404, 405))
        self.assertEqual(payload_p.get('error'), 'Not found')
        self.assert_secret_pii_free(payload_p)
        self.assertEqual(database_snapshot(self.path), rows_before)
        self.assertEqual(file_sha256(self.path), hash_before)

    def test_storage_failure_returns_fixed_503_shape(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        rows_before = database_snapshot(self.path)
        hash_before = file_sha256(self.path)
        # Close the wired facade to simulate storage unavailable fail-closed.
        self.service.agent_facade.close()
        status, payload, headers = self.request(
            '/api/pilot/agents', cookie=cookie_a)
        self.assertEqual(status, 503)
        self.assertEqual(payload['error'], 'Storage unavailable')
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotIn('Set-Cookie', headers)
        self.assert_secret_pii_free(payload)
        self.assertNotIn(str(self.path), json.dumps(payload))
        self.assertNotIn(self.tmp.name, json.dumps(payload))
        self.assertEqual(database_snapshot(self.path), rows_before)
        self.assertEqual(file_sha256(self.path), hash_before)

        # Other pilot session route still works after facade failure.
        status_session, session_payload, _ = self.request(
            '/api/pilot/session', cookie=cookie_a)
        self.assertEqual(status_session, 200)
        self.assertEqual(
            session_payload['principal']['tenant_id'], self.tenant_a)

        # Reopening the same facade store restores read-only summaries.
        self.service.agent_facade = facade.PilotAgentFacade(
            str(self.path), now=FakeClock(FIXED_NOW))
        status_ok, recovered, _ = self.request(
            '/api/pilot/agents', cookie=cookie_a)
        self.assertEqual(status_ok, 200)
        self.assertEqual(recovered['tenant_id'], self.tenant_a)
        self.assertEqual(
            recovered['aggregate']['total_tracked_records'], 17)
        self.assertTrue(recovered['labels']['preserved'])
        self.assert_secret_pii_free(recovered)


if __name__ == '__main__':
    unittest.main()

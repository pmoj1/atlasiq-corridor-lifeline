"""A528 HTTP gate tests for the read-only operator summary route.

Synthetic fixtures on one shared temp private SQLite file and loopback HTTP
only; no real customers, suppliers, roads, permits, contacts, secrets, email,
network, provider, LLM, deployment or sending calls. **NOT YET READY FOR
PILOTS** retained.

Proves the A528 `GET /api/pilot/operator-summary` route mirrors the A517
`GET /api/pilot/agents` pattern: authenticated own-tenant composer summary with
all sections, query/body tenant confusion ignored, cross-tenant/foreign
principal denial, unauthenticated/forged session and Host/Origin/CSRF guard
parity with the A517 route, missing/corrupt stores degrade only their section
with fixed secret-free reasons (never a 500 leak), closed storage fixed 503,
secret-like values never echoed, GET/read-only only and no store mutation
(file hash and DB row snapshot).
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
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_operator_summary as operator
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.mining_server import (
    MiningService,
    route_for_log,
)
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'o' * 32
EMAIL_A = 'synthetic.a528.alpha@example.invalid'
EMAIL_B = 'synthetic.a528.bravo@example.invalid'
PASSWORD_A = 'synthetic-a528-alpha-password-1'
PASSWORD_B = 'synthetic-a528-bravo-password-2'
T0 = datetime(2026, 12, 23, 2, 0, 0, tzinfo=timezone.utc)
FIXED_NOW = T0 + timedelta(hours=7)
SECRET_MARKER = 'SYNTHETIC-A528-SECRET-MARKER-8f1'
SECRET_TEXT = 'token=' + SECRET_MARKER
RAW_MARKERS = (
    'RAW-A528-ALPHA-NOTICE',
    'RAW-A528-ALPHA-CORRIDOR',
    'RAW-A528-ALPHA-RULE',
    'RAW-A528-ALPHA-VEHICLE',
    'RAW-A528-ALPHA-ROUTE',
    'RAW-A528-ALPHA-DOC',
    'RAW-A528-ALPHA-SITE',
    'RAW-A528-ALPHA-SIGNAL',
    'RAW-A528-ALPHA-MOVE',
    'RAW-A528-ALPHA-CLOSURE',
    'RAW-A528-ALPHA-DRAFT-BODY',
    'RAW-A528-ALPHA-RESPONSE-NOTE',
    'RAW-A528-ALPHA-SUPPLIER',
    'RAW-A528-ALPHA-DOCKET',
    'RAW-A528-ALPHA-SUBJECT',
    'RAW-A528-BRAVO-NOTICE',
    'RAW-A528-BRAVO-CORRIDOR',
    'RAW-A528-BRAVO-SIGNAL',
)
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
URL_RE = re.compile(r'https?://|www\.')
PHONE_RE = re.compile(r'\+\d[\d ().-]{7,}\d|\b\d{9,}\b')
SECRET_RE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer|'
    r'authorization)\s*[:=])|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')
OPERATOR_PATH = '/api/pilot/operator-summary'
AGENTS_PATH = '/api/pilot/agents'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def directory_hash_snapshot(directory):
    result = {}
    directory = Path(directory)
    if not directory.exists():
        return result
    for path in sorted(directory.rglob('*')):
        if path.is_file():
            result[str(path.relative_to(directory))] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return result


def database_rows(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        return {
            table: [tuple(row) for row in connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()]
            for table in tables
        }
    finally:
        connection.close()


def seed_operator_http_fixture(path, tenant_a, tenant_b):
    path = Path(path)
    clock = FakeClock(T0)

    with signals.PilotSignalWatcherRegistry(path, now=clock) as store:
        store.ingest_deterministic(
            tenant_a, 'unstructured_notice', {
                'source_id': 'RAW-A528-ALPHA-NOTICE',
                'title': 'RAW-A528-ALPHA-NOTICE',
                'corridor_label': 'RAW-A528-ALPHA-CORRIDOR',
                'text': (
                    'RAW-A528-ALPHA-NOTICE escorted-only movement and '
                    'shoulder scouring synthetic fixture'),
                'observed_at': iso(T0 - timedelta(hours=1)),
                'severity': 'warning',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only',
            actor='synthetic-a528', at=T0)
        for index in (1, 2):
            store.ingest_deterministic(
                tenant_b, 'unstructured_notice', {
                    'source_id': f'RAW-A528-BRAVO-NOTICE-{index}',
                    'title': f'RAW-A528-BRAVO-NOTICE {index}',
                    'corridor_label': 'RAW-A528-BRAVO-CORRIDOR',
                    'text': (
                        f'RAW-A528-BRAVO-NOTICE {index} synthetic fixture '
                        'notice for tenant B only'),
                    'observed_at': iso(T0 - timedelta(hours=1)),
                    'severity': 'warning',
                }, source_label='synthetic_fixture',
                licence_label='synthetic_test_only',
                actor='synthetic-a528', at=T0 + timedelta(seconds=index))

    with access.PilotAccessAgent(path, now=clock) as store:
        store.create_rule(
            tenant_a, rule_label='RAW-A528-ALPHA-RULE',
            vehicle_combination='RAW-A528-ALPHA-VEHICLE',
            route_label='RAW-A528-ALPHA-ROUTE', effect='allow',
            conditions={'escort_required': False},
            required_documents=['RAW-A528-ALPHA-DOC'],
            actor='synthetic-a528', at=T0)
        store.record_route_readiness(
            tenant_a, site_label='RAW-A528-ALPHA-SITE',
            corridor_label='RAW-A528-ALPHA-CORRIDOR',
            route_label='RAW-A528-ALPHA-ROUTE', route_role='alternate',
            status='ready', actor='synthetic-a528', at=T0)
        store.record_operating_conditions(
            tenant_a, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-a528', at=T0)

    with closure.PilotClosurePredictorStore(path, now=clock) as store:
        store.create_historical_event(
            tenant_a, corridor_label='RAW-A528-ALPHA-CLOSURE',
            duration_hours=4.0, actor='synthetic-a528',
            at=T0 - timedelta(days=1))
        prediction = store.create_prediction_snapshot(
            tenant_a, corridor_label='RAW-A528-ALPHA-CLOSURE',
            runway_hours=5.0, actor='synthetic-a528',
            at=T0 - timedelta(hours=12))
        store.record_prediction_outcome(
            tenant_a, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-a528',
            at=T0 - timedelta(hours=6))

    with decisions.PilotDecisionBriefsRegistry(path, now=clock) as store:
        decision = store.propose_decision(
            tenant_a,
            signal={
                'code': 'synthetic_warning',
                'label': 'RAW-A528-ALPHA-SIGNAL',
                'site_id': 'site-a528-alpha',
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
                'label': 'RAW-A528-ALPHA-MOVE',
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': 'synthetic_aud',
            }],
            actor='synthetic-a528', at=T0)
        decision_id = decision['decision_id']
        store.approve_decision(
            tenant_a, decision_id, actor='synthetic-approver',
            at=T0 + timedelta(hours=1))
        store.execute_decision(
            tenant_a, decision_id, actor='synthetic-executor',
            at=T0 + timedelta(hours=2))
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
            actor='synthetic-a528',
            at=T0 + timedelta(hours=3))

    with chaser.PilotSupplierChaserStore(path, now=clock) as store:
        chase = store.create_chase(
            tenant_a, supplier_id='sup_' + 'a' * 24,
            supplier_label='RAW-A528-ALPHA-SUPPLIER',
            docket_reference='RAW-A528-ALPHA-DOCKET',
            subject_label='RAW-A528-ALPHA-SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-a528', at=T0)['chase']
        draft = store.create_draft(
            tenant_a, chase['chase_id'],
            body='RAW-A528-ALPHA-DRAFT-BODY synthetic body only',
            actor='synthetic-a528',
            at=T0 + timedelta(minutes=10))['draft']
        store.approve_draft(
            tenant_a, draft['draft_id'],
            approved_by='Synthetic Human Approver',
            at=T0 + timedelta(minutes=20))
        store.record_response(
            tenant_a, chase['chase_id'], response_status='docket_provided',
            note='RAW-A528-ALPHA-RESPONSE-NOTE synthetic note only',
            actor='synthetic-a528',
            at=T0 + timedelta(minutes=30))

    # Minimal runtime tables keep A520 runtime explicitly degraded/unscoped.
    connection = sqlite3.connect(str(path))
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.commit()
    finally:
        connection.close()

    # Central audit mirror lives in the same private pilot.sqlite3 (the
    # composer defaults both paths there); chains: A=2 entries, B=1.
    mirror_store = mirror.PilotTenantAuditMirror(path, now=clock)
    try:
        mirror_store.append_event(
            tenant_a, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a528', at=T0,
            detail={'from_state': 'detected', 'to_state': 'active'})
        mirror_store.append_event(
            tenant_a, source_module='pilot_decision_briefs',
            source_event_id='2', action='decision_proposed',
            actor='synthetic-a528', at=T0 + timedelta(seconds=1),
            detail={'status': 'proposed'})
        mirror_store.append_event(
            tenant_b, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a528', at=T0 + timedelta(seconds=2),
            detail={'from_state': 'detected', 'to_state': 'cancelled'})
    finally:
        mirror_store.close()


class OperatorSummaryHTTPGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a528-operator-http-')
        cls.service = MiningService(
            cls.tmp.name, TOKEN, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant_a = cls.service.auth.create_tenant(
            'Synthetic A528 Alpha Operator')
        cls.tenant_b = cls.service.auth.create_tenant(
            'Synthetic A528 Bravo Operator')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.path = Path(cls.tmp.name) / 'pilot.sqlite3'
        seed_operator_http_fixture(cls.path, cls.tenant_a, cls.tenant_b)
        # Freeze the composer clock (same pattern as A517 freezing facade).
        cls.service.operator_summary._now = lambda: FIXED_NOW
        cls.cookie_a = cls._login(EMAIL_A, PASSWORD_A)
        cls.cookie_b = cls._login(EMAIL_B, PASSWORD_B)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=10)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def request(cls, path, *, cookie='', method='GET', body=None,
                host=None, origin=True, csrf=True, headers=None):
        request_headers = {}
        if host is not None:
            request_headers['Host'] = host
        if origin is not False:
            request_headers['Origin'] = (
                cls.base if origin is True else origin)
        if csrf is not False:
            request_headers['X-AtlasIQ-Token'] = (
                cls.service.csrf if csrf is True else csrf)
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        request = Request(
            cls.base + path, data=data, headers=request_headers,
            method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw:
            payload = json.loads(raw)
        else:
            payload = raw
        return response.status, payload, response.headers

    @classmethod
    def _login(cls, email, password):
        status, payload, headers = cls.request(
            '/api/pilot/login', method='POST',
            body={'email': email, 'password': password}, cookie='')
        if status != 200 or payload.get('status') != 'authenticated':
            raise AssertionError(f'login failed: {status} {payload}')
        return headers['Set-Cookie'].split(';', 1)[0]

    def setUp(self):
        self.maxDiff = None

    def assert_secret_pii_free(self, value, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in (*RAW_MARKERS, SECRET_MARKER, SECRET_TEXT,
                       EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, *extra):
            self.assertNotIn(marker, text, marker)
        for marker in ('Traceback', 'sqlite3', 'OperationalError',
                       '/Volumes/', str(self.path)):
            self.assertNotIn(marker, text, marker)
        self.assertIsNone(SECRET_RE.search(text), SECRET_RE.search(text))
        self.assertIsNone(EMAIL_RE.search(text), EMAIL_RE.search(text))
        self.assertIsNone(URL_RE.search(text), URL_RE.search(text))
        self.assertIsNone(PHONE_RE.search(text), PHONE_RE.search(text))

    def _snapshot(self):
        return (
            directory_hash_snapshot(Path(self.tmp.name)),
            database_rows(self.path),
            database_rows(Path(self.tmp.name) / 'auth.sqlite3'),
        )

    def test_authenticated_own_tenant_summary_route_sections_and_no_mutation(self):
        self.assertEqual(
            route_for_log(
                '/api/pilot/operator-summary?tenant_id=secret-query'),
            '/api/pilot/operator-summary')
        before_snapshot, before_pilot, before_auth = self._snapshot()
        status, summary_a, headers = self.request(
            OPERATOR_PATH, cookie=self.cookie_a)
        self.assertEqual(status, 200, summary_a)
        self.assertEqual(summary_a['format'], operator.SUMMARY_FORMAT)
        self.assertEqual(summary_a['version'], operator.SUMMARY_VERSION)
        self.assertEqual(summary_a['tenant_id'], self.tenant_a)
        self.assertEqual(
            summary_a['evaluated_at'],
            FIXED_NOW.isoformat(timespec='microseconds'))
        self.assertEqual(summary_a['scope'], 'tenant')
        self.assertEqual(summary_a['section_order'],
                         list(operator.SECTION_ORDER))
        self.assertEqual(list(summary_a['sections']),
                         list(operator.SECTION_ORDER))
        self.assertEqual(summary_a['labels'],
                         ['synthetic_only', 'modelled', 'read_only'])
        self.assertTrue(summary_a['read_only'])
        self.assertFalse(summary_a['mutation_performed'])
        self.assertEqual(summary_a['external_calls'], 0)
        self.assertFalse(summary_a['network_used'])
        self.assertFalse(summary_a['llm_used'])
        self.assertTrue(summary_a['synthetic_only'])
        self.assertTrue(summary_a['modelled_labels_preserved'])
        self.assertFalse(summary_a['pilot_ready'])
        self.assertTrue(summary_a['not_yet_ready_for_pilots'])
        self.assertIn('NOT YET READY FOR PILOTS', summary_a['notice'])
        self.assertEqual(summary_a['overall_status'], 'degraded')
        self.assertEqual(summary_a['counts']['sections_total'], 3)
        self.assertEqual(summary_a['counts']['sections_available'], 3)

        agents = summary_a['sections']['agents']
        self.assertEqual(agents['status'], 'ok')
        self.assertTrue(agents['available'])
        self.assertIsNone(agents['reason'])
        self.assertEqual(agents['agent_order'], list(operator.AGENT_ORDER))
        self.assertTrue(agents['modelled_and_measured_labels_preserved'])
        facade_summary = agents['summary']
        self.assertEqual(facade_summary['tenant_id'], self.tenant_a)
        self.assertEqual(facade_summary['agent_order'],
                         list(operator.AGENT_ORDER))
        self.assertEqual(
            facade_summary['agents']['signal_watcher']['counts'][
                'signals_total'], 1)
        self.assertEqual(
            facade_summary['agents']['access_agent']['counts'][
                'rules_total'], 1)
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['counts'][
                'decisions_total'], 1)
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['counts'][
                'outcomes_logged'], 1)
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'modelled']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 100.0}})
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'measured']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 80.0}})
        self.assertFalse(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'combined_total_returned'])
        self.assertEqual(
            facade_summary['agents']['closure_predictor']['counts'][
                'historical_events'], 1)
        self.assertEqual(
            facade_summary['agents']['supplier_chaser']['counts'][
                'chases_total'], 1)
        self.assertTrue(facade_summary['labels']['preserved'])

        health_section = summary_a['sections']['health']
        self.assertEqual(health_section['status'], 'degraded')
        self.assertTrue(health_section['available'])
        self.assertIsNone(health_section['reason'])
        self.assertEqual(health_section['counts'], {
            'healthy': 5, 'degraded': 1, 'unavailable': 0})
        self.assertEqual(health_section['agent_order'],
                         list(operator.HEALTH_AGENT_ORDER))
        self.assertEqual(health_section['labels_preserved'],
                         ['synthetic_only', 'modelled', 'read_only'])
        self.assertEqual(
            health_section['summary']['agents'][5]['reason'],
            'runtime_state_not_tenant_scoped')

        audit = summary_a['sections']['audit_integrity']
        self.assertEqual(audit['status'], 'verified')
        self.assertTrue(audit['available'])
        self.assertIsNone(audit['reason'])
        self.assertIs(audit['ok'], True)
        self.assertIs(audit['tamper_detected'], False)
        self.assertEqual(audit['checked'], 2)
        self.assertIsNone(audit['broken_at'])
        self.assertIs(audit['local_hash_chain'], True)
        self.assertEqual(audit['tenant_id'], self.tenant_a)

        for header in ('X-Request-ID',):
            self.assertTrue(headers.get(header))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_secret_pii_free(summary_a, (self.tenant_b,))
        self.assertNotIn(self.tenant_b, json.dumps(summary_a))

        # Deterministic repeat and ignored confusion query params.
        status_repeat, summary_repeat, _ = self.request(
            OPERATOR_PATH, cookie=self.cookie_a)
        self.assertEqual(status_repeat, 200)
        self.assertEqual(summary_repeat, summary_a)
        status_query, summary_query, _ = self.request(
            f'{OPERATOR_PATH}?tenant_id={self.tenant_b}'
            f'&principal_tenant={self.tenant_b}&token={SECRET_TEXT}',
            cookie=self.cookie_a)
        self.assertEqual(status_query, 200)
        self.assertEqual(summary_query, summary_a)

        # Tenant B sees only its own data, never tenant A.
        status_b, summary_b, _ = self.request(
            OPERATOR_PATH, cookie=self.cookie_b)
        self.assertEqual(status_b, 200, summary_b)
        self.assertEqual(summary_b['tenant_id'], self.tenant_b)
        self.assertEqual(
            summary_b['sections']['agents']['summary']['agents'][
                'signal_watcher']['counts']['signals_total'], 2)
        self.assertEqual(
            summary_b['sections']['agents']['summary']['aggregate'][
                'total_tracked_records'], 2)
        self.assertEqual(
            summary_b['sections']['health']['counts'],
            {'healthy': 1, 'degraded': 5, 'unavailable': 0})
        self.assertEqual(
            summary_b['sections']['audit_integrity']['status'], 'verified')
        self.assertEqual(
            summary_b['sections']['audit_integrity']['checked'], 1)
        self.assertNotIn(self.tenant_a, json.dumps(summary_b))
        self.assert_secret_pii_free(summary_b, (self.tenant_a,))
        self.assertNotEqual(summary_a, summary_b)
        status_b_query, summary_b_query, _ = self.request(
            f'{OPERATOR_PATH}?tenant_id={self.tenant_a}'
            f'&principal_tenant={self.tenant_a}',
            cookie=self.cookie_b)
        self.assertEqual(status_b_query, 200)
        self.assertEqual(summary_b_query, summary_b)

        # GET/POST read-only only: POST/DELETE unsupported and no mutation.
        for method in ('POST', 'DELETE'):
            kwargs = {'body': {}} if method == 'POST' else {}
            status_m, payload_m, _ = self.request(
                OPERATOR_PATH, method=method, cookie=self.cookie_a,
                **kwargs)
            self.assertEqual(status_m, 404, payload_m)
            self.assertEqual(payload_m['error'], 'Not found')
            self.assert_secret_pii_free(
                payload_m, (self.tenant_a, self.tenant_b))
        self.assertEqual(self._snapshot(), (
            before_snapshot, before_pilot, before_auth))

    def test_cross_tenant_foreign_principal_and_guard_parity_with_agents_route(self):
        before_snapshot, before_pilot, before_auth = self._snapshot()
        with self.assertRaises(operator.OperatorSummaryNotFoundError) as caught:
            self.service.operator_summary.tenant_summary(
                self.tenant_a, principal_tenant=self.tenant_b)
        self.assertEqual(str(caught.exception),
                         'Tenant operator summary not found')
        self.assertNotIn(self.tenant_a, str(caught.exception))
        self.assertNotIn(self.tenant_b, str(caught.exception))

        # Unauthenticated/forged cookies rejected identically on both routes.
        for cookie in ('', 'atlasiq_pilot_session=forged-session',
                       'atlasiq_pilot_session=' + SECRET_TEXT):
            for path in (AGENTS_PATH, OPERATOR_PATH):
                status, payload, headers = self.request(
                    path, cookie=cookie)
                self.assertEqual(status, 401, payload)
                self.assertEqual(
                    payload['error'],
                    'Sign in with a pilot account to continue.')
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertEqual(
                    payload['request_id'], headers['X-Request-ID'])
                self.assertNotIn('Set-Cookie', headers)
                self.assert_secret_pii_free(
                    payload, (self.tenant_a, self.tenant_b))
                self.assertNotIn('summary', payload)

        # Bad Host rejected (403 fixed) on GET/POST for both routes.
        for method, path_cookie, kwargs in (
                ('GET', self.cookie_a, {}),
                ('POST', self.cookie_a, {'body': {}})):
            results = []
            for path in (AGENTS_PATH, OPERATOR_PATH):
                status, payload, _ = self.request(
                    path, cookie=path_cookie, method=method,
                    host='evil.example.invalid', **kwargs)
                self.assertEqual(status, 403, payload)
                self.assertEqual(payload['error'], 'Host not allowed')
                self.assert_secret_pii_free(
                    payload, (self.tenant_a, self.tenant_b))
                results.append((status, payload['error']))
            self.assertEqual(results[0], results[1])

        # POST bad Origin / missing Origin / bad CSRF / missing CSRF rejected
        # with fixed same-origin error identically on both routes.
        for kwargs in (
                {'origin': 'http://evil.example.invalid'},
                {'origin': False},
                {'csrf': 'wrong-token'},
                {'csrf': False},
        ):
            results = []
            for path in (AGENTS_PATH, OPERATOR_PATH):
                status, payload, headers = self.request(
                    path, cookie=self.cookie_a, method='POST', body={},
                    **kwargs)
                self.assertEqual(status, 403, payload)
                self.assertEqual(
                    payload['error'],
                    'Same-origin authorization required. Reload the page.')
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertEqual(
                    payload['request_id'], headers['X-Request-ID'])
                self.assertNotIn('Set-Cookie', headers)
                self.assert_secret_pii_free(
                    payload, (self.tenant_a, self.tenant_b))
                results.append((status, payload['error']))
            self.assertEqual(results[0], results[1])

        # GET with bad Origin/CSRF mirrors A517 GET behavior (GET read routes
        # are not Origin/CSRF state-change gated; compare parity, no bypass).
        for kwargs in (
                {'origin': 'http://evil.example.invalid'},
                {'origin': False},
                {'csrf': 'wrong-token'},
                {'csrf': False},
                {'host': 'evil.example.invalid'},
        ):
            status_agents, payload_agents, _ = self.request(
                AGENTS_PATH, cookie=self.cookie_a, **kwargs)
            status_operator, payload_operator, _ = self.request(
                OPERATOR_PATH, cookie=self.cookie_a, **kwargs)
            self.assertEqual(status_agents, status_operator)
            if status_agents == 200:
                self.assertEqual(payload_agents['tenant_id'], self.tenant_a)
                self.assertEqual(payload_operator['tenant_id'], self.tenant_a)
                self.assertEqual(
                    payload_operator['sections']['agents']['status'], 'ok')
            else:
                self.assertEqual(payload_agents['error'],
                                 payload_operator['error'])
            self.assert_secret_pii_free(
                payload_agents, (self.tenant_b,))
            self.assert_secret_pii_free(
                payload_operator, (self.tenant_b,))

        # Good-header POST on both read routes is unsupported 404, no mutation.
        for path in (AGENTS_PATH, OPERATOR_PATH):
            status, payload, _ = self.request(
                path, cookie=self.cookie_a, method='POST', body={})
            self.assertEqual(status, 404, payload)
            self.assertEqual(payload['error'], 'Not found')
            self.assert_secret_pii_free(
                payload, (self.tenant_a, self.tenant_b))
        self.assertEqual(self._snapshot(), (
            before_snapshot, before_pilot, before_auth))

        # Direct service-method forged principals are denied by existing
        # auth.require_tenant (which appends its own denial audit entry); no
        # summary payload is returned and pilot data is untouched.
        pilot_before = database_rows(self.path)
        principal_a = self.service.auth.resolve_session(
            self.cookie_a.split('=', 1)[1])
        principal_b = self.service.auth.resolve_session(
            self.cookie_b.split('=', 1)[1])
        with self.assertRaises(AuthError):
            self.service.pilot_operator_summary(
                {**principal_a, 'tenant_id': self.tenant_b})
        with self.assertRaises(AuthError):
            self.service.pilot_operator_summary(
                {**principal_b, 'tenant_id': self.tenant_a})
        self.assertEqual(database_rows(self.path), pilot_before)

    def test_missing_corrupt_and_closed_store_degrade_fixed_or_fail_503(self):
        original_composer = self.service.operator_summary
        baseline_summary = original_composer.tenant_summary(self.tenant_a)
        baseline_health = baseline_summary['sections']['health']
        root_before = directory_hash_snapshot(Path(self.tmp.name))

        with tempfile.TemporaryDirectory(prefix='a528-scratch-') as scratch:
            scratch = Path(scratch) / 'scratch'
            scratch.mkdir(mode=0o700)
            missing_pilot = scratch / 'missing-pilot.sqlite3'
            missing_health = scratch / 'missing-health.sqlite3'
            missing_mirror = scratch / 'missing-mirror.sqlite3'
            corrupt_pilot = scratch / 'corrupt-pilot.sqlite3'
            corrupt_health = scratch / 'corrupt-health.sqlite3'
            corrupt_mirror = scratch / 'corrupt-mirror.sqlite3'
            for path in (corrupt_pilot, corrupt_health, corrupt_mirror):
                path.write_bytes(
                    b'not a sqlite database ' + SECRET_MARKER.encode())
            scratch_before = directory_hash_snapshot(scratch)

            def call_route(composer):
                self.service.operator_summary = composer
                try:
                    return self.request(OPERATOR_PATH, cookie=self.cookie_a)
                finally:
                    self.service.operator_summary = original_composer

            def assert_degraded(path_kwargs, section_name, reason,
                                other_sections):
                composer = operator.PilotOperatorSummaryComposer(
                    now=FakeClock(FIXED_NOW), **path_kwargs)
                try:
                    status, summary, headers = call_route(composer)
                finally:
                    composer.close()
                self.assertEqual(status, 200, summary)
                self.assertEqual(summary['tenant_id'], self.tenant_a)
                self.assertEqual(summary['overall_status'], 'degraded')
                self.assertFalse(summary['mutation_performed'])
                section = summary['sections'][section_name]
                self.assertEqual(section['status'], 'unavailable')
                self.assertFalse(section['available'])
                self.assertEqual(section['reason'], reason)
                for other in other_sections:
                    self.assertEqual(
                        summary['sections'][other]['status'],
                        baseline_summary['sections'][other]['status'])
                    self.assertEqual(
                        summary['sections'][other]['available'], True)
                if section_name != 'health':
                    self.assertEqual(summary['sections']['health'][
                        'counts'], baseline_health['counts'])
                else:
                    self.assertEqual(section['counts'], {
                        'healthy': 0, 'degraded': 0, 'unavailable': 6})
                self.assertNotIn('error', summary)
                self.assertNotIn('Set-Cookie', headers)
                self.assert_secret_pii_free(
                    summary, (self.tenant_b, str(scratch),
                               str(missing_pilot), str(missing_health),
                               str(missing_mirror), str(corrupt_pilot),
                               str(corrupt_health), str(corrupt_mirror)))
                self.assertEqual(directory_hash_snapshot(scratch),
                                 scratch_before)
                self.assertEqual(directory_hash_snapshot(
                    Path(self.tmp.name)), root_before)
                return summary

            valid = self.path
            assert_degraded(
                {'path': missing_pilot, 'health_path': valid,
                 'audit_mirror_path': valid},
                'agents', 'store_missing',
                ('health', 'audit_integrity'))
            self.assertFalse(missing_pilot.exists())
            assert_degraded(
                {'path': corrupt_pilot, 'health_path': valid,
                 'audit_mirror_path': valid},
                'agents', 'store_corrupt',
                ('health', 'audit_integrity'))
            assert_degraded(
                {'path': valid, 'health_path': missing_health,
                 'audit_mirror_path': valid},
                'health', 'store_missing',
                ('agents', 'audit_integrity'))
            self.assertFalse(missing_health.exists())
            assert_degraded(
                {'path': valid, 'health_path': corrupt_health,
                 'audit_mirror_path': valid},
                'health', 'store_corrupt',
                ('agents', 'audit_integrity'))
            assert_degraded(
                {'path': valid, 'health_path': valid,
                 'audit_mirror_path': missing_mirror},
                'audit_integrity', 'store_missing',
                ('agents', 'health'))
            self.assertFalse(missing_mirror.exists())
            assert_degraded(
                {'path': valid, 'health_path': valid,
                 'audit_mirror_path': corrupt_mirror},
                'audit_integrity', 'store_corrupt',
                ('agents', 'health'))
            self.assertEqual(directory_hash_snapshot(scratch),
                             scratch_before)

            # Closed composer maps to fixed 503 secret-free envelope, not 500;
            # other pilot routes keep working.
            closed = operator.PilotOperatorSummaryComposer(
                valid, now=FakeClock(FIXED_NOW))
            closed.close()
            status_closed, payload_closed, headers_closed = call_route(closed)
            self.assertEqual(status_closed, 503, payload_closed)
            self.assertEqual(payload_closed['error'], 'Storage unavailable')
            self.assertEqual(set(payload_closed), {'error', 'request_id'})
            self.assertEqual(
                payload_closed['request_id'],
                headers_closed['X-Request-ID'])
            self.assertNotIn('Set-Cookie', headers_closed)
            self.assert_secret_pii_free(
                payload_closed, (self.tenant_a, self.tenant_b))
            status_session, session_payload, _ = self.request(
                '/api/pilot/session', cookie=self.cookie_a)
            self.assertEqual(status_session, 200)
            self.assertEqual(
                session_payload['principal']['tenant_id'], self.tenant_a)
            status_agents, agents_payload, _ = self.request(
                AGENTS_PATH, cookie=self.cookie_a)
            self.assertEqual(status_agents, 200)
            self.assertEqual(agents_payload['tenant_id'], self.tenant_a)
            self.assertEqual(self.service.operator_summary,
                             original_composer)
            self.assertEqual(directory_hash_snapshot(
                Path(self.tmp.name)), root_before)


if __name__ == '__main__':
    unittest.main()

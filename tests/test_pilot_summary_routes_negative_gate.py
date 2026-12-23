"""A535 deterministic negative-path auth/tenancy gate for summary routes.

Synthetic in-process loopback HTTP + temp private SQLite only. No real
customers, suppliers, roads, contacts, secrets, email, provider/LLM/network
calls, deployment or external actions. Covers the read-only ``GET
/api/pilot/agents`` (A517) and ``GET /api/pilot/operator-summary`` (A528)
routes: missing/invalid/revoked/expired sessions rejected fixed secret-free on
both; tenant A session cannot read tenant B summary data or markers; wrong
methods/content-types rejected; synthetic/modelled labels and pilot_ready False
preserved where present; zero mutation of seeded stores. **NOT YET READY FOR
PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.mining_server import MiningService

TOKEN = 's' * 32
EMAIL_A = 'synthetic.a535.alpha@example.invalid'
EMAIL_B = 'synthetic.a535.bravo@example.invalid'
PASSWORD_A = 'synthetic-a535-alpha-password-1'
PASSWORD_B = 'synthetic-a535-bravo-password-2'
T0 = datetime(2026, 12, 23, 3, 0, tzinfo=timezone.utc)
FIXED_NOW = T0 + timedelta(hours=7)
AGENTS_PATH = '/api/pilot/agents'
OPERATOR_PATH = '/api/pilot/operator-summary'
SECRET_MARKER = 'SYNTHETIC-A535-SECRET-MARKER-5d2a'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a535.person@example.invalid'
PII_PHONE = '+61 400 535 535'
A_PRIVATE = 'SYNTHETIC-A535-ALPHA-PRIVATE'
B_PRIVATE = 'SYNTHETIC-A535-BRAVO-PRIVATE'
FORBIDDEN_IN_ERRORS = (
    SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE, A_PRIVATE, B_PRIVATE,
    PASSWORD_A, PASSWORD_B, EMAIL_A, EMAIL_B, 'Traceback', 'sqlite3',
    'OperationalError', 'not-json', 'wrong-content',
)
SECRET_RE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer|'
    r'authorization)\s*[:=])|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
PHONE_RE = re.compile(r'\+\d[\d ().-]{7,}\d|\b\d{9,}\b')


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def directory_snapshot(directory):
    result = {}
    for path in sorted(Path(directory).rglob('*')):
        if path.is_file():
            result[str(path.relative_to(directory))] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return result


def database_rows(path):
    connection = sqlite3.connect(
        Path(path).resolve().as_uri() + '?mode=ro', uri=True)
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


def decision_inputs(prefix):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'synthetic_notice',
            'label': f'Synthetic {prefix} signal',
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
        'moves': [{
            'code': 'bring_forward',
            'label': f'Synthetic {prefix} bring forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def seed_summary_fixture(path, tenant_a, tenant_b):
    path = Path(path)
    clock = FakeClock(T0)
    with watcher.PilotSignalWatcherRegistry(path, now=clock) as store:
        store.ingest_deterministic(
            tenant_a, 'unstructured_notice', {
                'source_id': 'A535-ALPHA-NOTICE',
                'title': f'{A_PRIVATE} synthetic notice',
                'corridor_label': 'Synthetic Corridor A535',
                'text': (f'{A_PRIVATE} escorted-only synthetic fixture '
                         'for corridor summary testing'),
                'observed_at': iso(T0 - timedelta(hours=1)),
                'severity': 'warning',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only', actor='synthetic-a535',
            at=T0)
        for index in (1, 2):
            store.ingest_deterministic(
                tenant_b, 'unstructured_notice', {
                    'source_id': f'A535-BRAVO-NOTICE-{index}',
                    'title': f'{B_PRIVATE} synthetic notice {index}',
                    'corridor_label': 'Synthetic Corridor B535',
                    'text': f'{B_PRIVATE} synthetic fixture notice {index}',
                    'observed_at': iso(T0 - timedelta(hours=1)),
                    'severity': 'warning',
                }, source_label='synthetic_fixture',
                licence_label='synthetic_test_only', actor='synthetic-a535',
                at=T0 + timedelta(seconds=index))
    with access.PilotAccessAgent(path, now=clock) as store:
        store.create_rule(
            tenant_a,
            rule_label=f'{A_PRIVATE} {PII_EMAIL} synthetic rule',
            vehicle_combination='Synthetic Combination A535',
            route_label='Synthetic Route A535', effect='allow',
            conditions={'escort_required': False},
            required_documents=['Synthetic Document A535'],
            actor='synthetic-a535', at=T0)
        store.record_route_readiness(
            tenant_a, site_label='Synthetic Site A535',
            corridor_label='Synthetic Corridor A535',
            route_label='Synthetic Route A535', route_role='alternate',
            status='ready', actor='synthetic-a535', at=T0)
        store.record_operating_conditions(
            tenant_a, '2026-12-21',
            {'escort_required': False, 'weather_alert': False,
             'contact_note': f'{PII_EMAIL} {PII_PHONE}'},
            actor='synthetic-a535', at=T0)
        store.create_rule(
            tenant_b, rule_label=f'{B_PRIVATE} synthetic rule',
            vehicle_combination='Synthetic Combination B535',
            route_label='Synthetic Route B535', effect='allow',
            conditions={}, actor='synthetic-a535', at=T0)
    with predictor.PilotClosurePredictorStore(path, now=clock) as store:
        store.create_historical_event(
            tenant_a, corridor_label=f'{A_PRIVATE} Synthetic Corridor',
            duration_hours=4.0, actor='synthetic-a535',
            at=T0 - timedelta(days=1))
        prediction = store.create_prediction_snapshot(
            tenant_a, corridor_label=f'{A_PRIVATE} Synthetic Corridor',
            runway_hours=5.0, actor='synthetic-a535',
            at=T0 - timedelta(hours=12))
        store.record_prediction_outcome(
            tenant_a, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-a535',
            at=T0 - timedelta(hours=6))
        store.create_historical_event(
            tenant_b, corridor_label=f'{B_PRIVATE} Synthetic Corridor',
            duration_hours=4.0, actor='synthetic-a535',
            at=T0 - timedelta(days=1))
    with decisions.PilotDecisionBriefsRegistry(path, now=clock) as store:
        decision = store.propose_decision(
            tenant_a, actor='synthetic-a535', at=T0,
            **decision_inputs('alpha'))
        store.approve_decision(
            tenant_a, decision['decision_id'], actor='synthetic-approver',
            at=T0 + timedelta(hours=1))
        store.execute_decision(
            tenant_a, decision['decision_id'], actor='synthetic-executor',
            at=T0 + timedelta(hours=2))
        store.log_outcome(
            tenant_a, decision['decision_id'],
            predicted={'hours_gained': 2.0, 'cost': 10.0},
            actual={'hours_gained': 3.0, 'cost': 8.0},
            savings={
                'modelled': {
                    'amount': 100.0, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 80.0, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-a535', at=T0 + timedelta(hours=3))
    with chaser.PilotSupplierChaserStore(path, now=clock) as store:
        chase = store.create_chase(
            tenant_a, supplier_id='sup_' + 'a' * 24,
            supplier_label=f'{A_PRIVATE} Supplier',
            docket_reference=f'{A_PRIVATE} DOCKET',
            subject_label=f'{A_PRIVATE} SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-a535', at=T0)['chase']
        store.create_draft(
            tenant_a, chase['chase_id'],
            body=f'{A_PRIVATE} {PII_EMAIL} synthetic body',
            actor='synthetic-a535', at=T0 + timedelta(minutes=10))
        store.record_response(
            tenant_a, chase['chase_id'], response_status='docket_provided',
            note=f'{A_PRIVATE} {PII_PHONE} synthetic note',
            actor='synthetic-a535', at=T0 + timedelta(minutes=20))
        chase_b = store.create_chase(
            tenant_b, supplier_id='sup_' + 'b' * 24,
            supplier_label=f'{B_PRIVATE} Supplier',
            docket_reference=f'{B_PRIVATE} DOCKET',
            subject_label=f'{B_PRIVATE} SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-a535', at=T0)['chase']
        store.create_draft(
            tenant_b, chase_b['chase_id'], body=f'{B_PRIVATE} synthetic body',
            actor='synthetic-a535', at=T0 + timedelta(minutes=10))

    # Minimal runtime tables keep health runtime explicitly degraded/unscoped.
    connection = sqlite3.connect(str(path))
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.commit()
    finally:
        connection.close()

    mirror_store = mirror.PilotTenantAuditMirror(path, now=clock)
    try:
        mirror_store.append_event(
            tenant_a, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a535', at=T0,
            detail={'from_state': 'detected', 'to_state': 'active',
                    'note': f'{A_PRIVATE} {PII_EMAIL} {PII_PHONE}'})
        mirror_store.append_event(
            tenant_b, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a535', at=T0 + timedelta(seconds=1),
            detail={'from_state': 'detected', 'to_state': 'cancelled',
                    'note': B_PRIVATE})
    finally:
        mirror_store.close()


class SummaryRouteNegativeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a535-summary-')
        cls.service = MiningService(
            cls.tmp.name, TOKEN, auth_iterations=1000)
        from http.server import ThreadingHTTPServer
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                        cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant_a = cls.service.auth.create_tenant(
            'Synthetic A535 Alpha Operator')
        cls.tenant_b = cls.service.auth.create_tenant(
            'Synthetic A535 Bravo Operator')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.path = Path(cls.tmp.name) / 'pilot.sqlite3'
        seed_summary_fixture(cls.path, cls.tenant_a, cls.tenant_b)
        cls.service.agent_facade._now = lambda: FIXED_NOW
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
    def request(cls, path, *, cookie='', method='GET', body=None, raw=None,
                content_type=None, origin=True, csrf=True, host=None,
                headers=None):
        request_headers = {}
        if host is not None:
            request_headers['Host'] = host
        if origin is True:
            request_headers['Origin'] = cls.base
        elif origin not in (False, None):
            request_headers['Origin'] = origin
        if csrf is True:
            request_headers['X-AtlasIQ-Token'] = cls.service.csrf
        elif csrf not in (False, None):
            request_headers['X-AtlasIQ-Token'] = csrf
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if raw is not None:
            data = raw
            if content_type:
                request_headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = content_type or 'application/json'
        request = Request(cls.base + path, data=data,
                          headers=request_headers, method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_body = response.read()
        content_type_header = response.headers.get('Content-Type') or ''
        if 'json' in content_type_header and raw_body:
            payload = json.loads(raw_body)
        else:
            payload = raw_body
        return response.status, payload, response.headers

    @classmethod
    def _login(cls, email, password):
        status, payload, headers = cls.request(
            '/api/pilot/login', method='POST',
            body={'email': email, 'password': password}, cookie='')
        if status != 200 or payload.get('status') != 'authenticated':
            raise AssertionError(f'login failed: {status} {payload}')
        return headers['Set-Cookie'].split(';', 1)[0]

    def snapshot(self):
        return (
            directory_snapshot(Path(self.tmp.name)),
            database_rows(self.path),
            database_rows(Path(self.tmp.name) / 'auth.sqlite3'),
        )

    def assert_secret_free(self, value, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for forbidden in (*FORBIDDEN_IN_ERRORS, *extra):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertIsNone(SECRET_RE.search(text))
        self.assertIsNone(EMAIL_RE.search(text))
        self.assertIsNone(PHONE_RE.search(text))
        self.assertNotIn(str(self.path), text)
        self.assertNotIn('/Volumes/', text)

    def assert_fixed_error(self, response, expected_status, expected_error,
                           forbidden=(), allow=None):
        status, payload, headers = response
        self.assertEqual(status, expected_status, payload)
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'}, payload)
        self.assertEqual(payload['error'], expected_error)
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', headers)
        if allow is None:
            self.assertNotIn('Allow', headers)
        else:
            self.assertEqual(headers.get('Allow'), allow)
        self.assertNotIn('summary', payload)
        self.assertNotIn('sections', payload)
        self.assert_secret_free(payload, forbidden)

    @staticmethod
    def _values_for_key(value, key):
        found = []
        if isinstance(value, dict):
            for name, item in value.items():
                if name == key:
                    found.append(item)
                found.extend(SummaryRouteNegativeGateTests._values_for_key(
                    item, key))
        elif isinstance(value, list):
            for item in value:
                found.extend(SummaryRouteNegativeGateTests._values_for_key(
                    item, key))
        return found

    def assert_summary_labels(self, path, payload):
        if path == AGENTS_PATH:
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['synthetic_only'], True)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertIs(
                payload['modelled_and_measured_labels_preserved'], True)
            self.assertTrue(payload['labels']['preserved'])
            self.assertTrue(
                payload['labels']['modelled_and_measured_separated'])
        else:
            self.assertEqual(
                payload['labels'],
                ['synthetic_only', 'modelled', 'read_only'])
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['synthetic_only'], True)
            self.assertIs(payload['modelled_labels_preserved'], True)
            self.assertIs(payload['pilot_ready'], False)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertIn('NOT YET READY FOR PILOTS', payload['notice'])
        pilot_ready_values = self._values_for_key(payload, 'pilot_ready')
        self.assertTrue(all(value is False for value in pilot_ready_values),
                        pilot_ready_values)
        for value in self._values_for_key(payload, 'not_yet_ready_for_pilots'):
            self.assertIs(value, True)
        self.assert_no_markers(payload)

    def assert_no_markers(self, payload, extra=()):
        text = json.dumps(payload, sort_keys=True, default=str)
        for marker in (SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE,
                       A_PRIVATE, B_PRIVATE, PASSWORD_A, PASSWORD_B,
                       EMAIL_A, EMAIL_B, *extra):
            self.assertNotIn(marker, text)

    def test_missing_invalid_revoked_and_expired_sessions_rejected(self):
        # Create and revoke a distinct session before the negative snapshot.
        revoked_cookie = self._login(EMAIL_A, PASSWORD_A)
        status, payload, _ = self.request(
            '/api/pilot/logout', method='POST', body={},
            cookie=revoked_cookie)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {'status': 'signed_out'})
        # Fresh session for exact expiry-boundary probes (capture stored
        # expires_at so elapsed setup time cannot shift the boundary).
        boundary_cookie = self._login(EMAIL_A, PASSWORD_A)
        token = boundary_cookie.split('=', 1)[1]
        session_row = self.service.auth._db.execute(
            'SELECT expires_at FROM sessions WHERE token_hash=?',
            (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        self.assertIsNotNone(session_row)
        expires_at = session_row['expires_at']
        baseline = self.snapshot()

        missing_or_bad_cookies = (
            '', 'atlasiq_pilot_session=', 'atlasiq_pilot_session=forged',
            'atlasiq_pilot_session=' + 'A' * 43,
            'atlasiq_pilot_session=' + SECRET_MARKER,
            'atlasiq_pilot_session=' + SECRET_TEXT,
            revoked_cookie,
        )
        for path in (AGENTS_PATH, OPERATOR_PATH):
            for cookie in missing_or_bad_cookies:
                with self.subTest(path=path, cookie=cookie[:40]):
                    self.assert_fixed_error(
                        self.request(path, cookie=cookie), 401,
                        'Sign in with a pilot account to continue.',
                        (self.tenant_a, self.tenant_b))

        # Exact session-expiry boundary (expires_at > now): one microsecond
        # before stored expires_at succeeds; at/after rejected on both routes.
        with patch.object(self.service.auth, '_now',
                          return_value=expires_at - 0.000001):
            for path in (AGENTS_PATH, OPERATOR_PATH):
                status, payload, _ = self.request(
                    path, cookie=boundary_cookie)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload['tenant_id'], self.tenant_a)
                self.assert_summary_labels(path, payload)
        with patch.object(self.service.auth, '_now',
                          return_value=expires_at):
            for path in (AGENTS_PATH, OPERATOR_PATH):
                with self.subTest(path=path, case='expired'):
                    self.assert_fixed_error(
                        self.request(path, cookie=boundary_cookie), 401,
                        'Sign in with a pilot account to continue.',
                        (self.tenant_a, self.tenant_b))
                    self.assert_fixed_error(
                        self.request(path, cookie=self.cookie_a), 401,
                        'Sign in with a pilot account to continue.',
                        (self.tenant_a, self.tenant_b))
        # Unpatched valid sessions still work after expired-session probes.
        for path in (AGENTS_PATH, OPERATOR_PATH):
            status, payload, _ = self.request(path, cookie=self.cookie_b)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['tenant_id'], self.tenant_b)
            self.assert_summary_labels(path, payload)
        self.assertEqual(self.snapshot(), baseline)

    def test_cross_tenant_isolation_markers_labels_and_zero_mutation(self):
        baseline = self.snapshot()
        for path in (AGENTS_PATH, OPERATOR_PATH):
            status_a, summary_a, headers_a = self.request(
                path, cookie=self.cookie_a)
            self.assertEqual(status_a, 200, summary_a)
            self.assertEqual(summary_a['tenant_id'], self.tenant_a)
            self.assert_summary_labels(path, summary_a)
            self.assert_no_markers(summary_a, (self.tenant_b,))
            self.assertIn(self.tenant_a, json.dumps(summary_a))
            self.assertTrue(headers_a.get('X-Request-ID'))
            self.assertEqual(headers_a.get('Cache-Control'), 'no-store')
            self.assertNotIn('Set-Cookie', headers_a)

            status_b, summary_b, _ = self.request(path, cookie=self.cookie_b)
            self.assertEqual(status_b, 200, summary_b)
            self.assertEqual(summary_b['tenant_id'], self.tenant_b)
            self.assert_summary_labels(path, summary_b)
            self.assert_no_markers(summary_b, (self.tenant_a,))
            self.assertNotEqual(summary_a, summary_b)

            # Tenant confusion query params are ignored; own tenant only.
            for query in (
                    f'?tenant_id={self.tenant_b}',
                    f'?tenant_id={self.tenant_b}&principal_tenant={self.tenant_b}',
                    f'?token={SECRET_TEXT}&tenant_id={self.tenant_b}'):
                status_q, summary_q, _ = self.request(
                    path + query, cookie=self.cookie_a)
                self.assertEqual(status_q, 200, summary_q)
                self.assertEqual(summary_q, summary_a)
                self.assert_no_markers(summary_q, (self.tenant_b,))

            # Own-tenant counts: A has one signal, B has two.
            if path == AGENTS_PATH:
                self.assertEqual(
                    summary_a['agents']['signal_watcher']['counts'][
                        'signals_total'], 1)
                self.assertEqual(
                    summary_b['agents']['signal_watcher']['counts'][
                        'signals_total'], 2)
                self.assertFalse(
                    summary_a['agents']['decision_briefs']['labels'][
                        'no_sending'] is False)
            else:
                agents_a = summary_a['sections']['agents']['summary']
                agents_b = summary_b['sections']['agents']['summary']
                self.assertEqual(
                    agents_a['agents']['signal_watcher']['counts'][
                        'signals_total'], 1)
                self.assertEqual(
                    agents_b['agents']['signal_watcher']['counts'][
                        'signals_total'], 2)
                self.assertIs(
                    summary_a['sections']['health']['pilot_ready'], False)
                self.assertIs(
                    summary_a['sections']['agents']['summary'][
                        'not_yet_ready_for_pilots'], True)
        self.assertEqual(self.snapshot(), baseline)

    def test_wrong_method_and_content_type_rejected_secret_free_no_mutation(self):
        baseline = self.snapshot()
        for path in (AGENTS_PATH, OPERATOR_PATH):
            # Validly authenticated JSON POST is still unsupported read-only.
            self.assert_fixed_error(
                self.request(path, method='POST', body={},
                             cookie=self.cookie_a),
                404, 'Not found', (self.tenant_a, self.tenant_b))
            # Wrong JSON content types on POST are rejected fixed 400.
            for content_type in ('text/plain', 'text/csv',
                                 'application/x-www-form-urlencoded'):
                with self.subTest(path=path, content_type=content_type):
                    raw = b'wrong-content-type-body'
                    self.assert_fixed_error(
                        self.request(
                            path, method='POST', raw=raw,
                            content_type=content_type, cookie=self.cookie_a),
                        400, 'Send a bounded JSON body',
                        (self.tenant_a, self.tenant_b))
            # Malformed JSON body with declared JSON type fails fixed 400.
            self.assert_fixed_error(
                self.request(path, method='POST', raw=b'{not-json',
                             content_type='application/json',
                             cookie=self.cookie_a),
                400,
                'Invalid request. Check required fields and send one bounded JSON object.',
                (self.tenant_a, self.tenant_b))
            # POST missing/bad CSRF or Origin fails fixed same-origin 403.
            for kwargs in (
                    {'csrf': False},
                    {'csrf': 'wrong-token'},
                    {'origin': 'http://evil.example.invalid'},
                    {'origin': False}):
                with self.subTest(path=path, **kwargs):
                    self.assert_fixed_error(
                        self.request(path, method='POST', body={},
                                     cookie=self.cookie_a, **kwargs),
                        403,
                        'Same-origin authorization required. Reload the page.',
                        (self.tenant_a, self.tenant_b))
            # Unsupported verbs on these known GET-only routes return fixed
            # 405 + Allow: GET (A608); DELETE returns fixed 404, no Allow.
            for method in ('PUT', 'PATCH', 'OPTIONS'):
                with self.subTest(path=path, method=method):
                    self.assert_fixed_error(
                        self.request(path, method=method, body={},
                                     cookie=self.cookie_a),
                        405, 'Method not allowed',
                        (self.tenant_a, self.tenant_b), allow='GET')
            self.assert_fixed_error(
                self.request(path, method='DELETE', cookie=self.cookie_a),
                404, 'Not found', (self.tenant_a, self.tenant_b))
            # Bad Host is rejected fixed 403 secret-free on both methods.
            for method in ('GET', 'POST'):
                self.assert_fixed_error(
                    self.request(path, method=method,
                                 body={} if method == 'POST' else None,
                                 cookie=self.cookie_a,
                                 host='evil.example.invalid'),
                    403, 'Host not allowed',
                    (self.tenant_a, self.tenant_b))
        self.assertEqual(self.snapshot(), baseline)


if __name__ == '__main__':
    unittest.main()

"""A540 end-to-end CLI summary gate against the real in-process server routes.

Synthetic temp private SQLite, loopback HTTP only, and subprocess invocations of
the stdlib ``scripts/atlasiq`` CLI only. No real customers, suppliers, roads,
permits, contacts, secrets, email, network, provider, LLM, deployment or
sending calls. **NOT YET READY FOR PILOTS** retained.

Proves the existing CLI ``agent-summary`` and ``operator-summary`` HTTP-client
commands work end-to-end against the real A517 ``GET /api/pilot/agents`` and
A528 ``GET /api/pilot/operator-summary`` routes for authenticated synthetic
tenants, preserve synthetic/modelled/read-only and not-yet-ready labels with
zero store mutation, fail closed secret-free on unauthenticated/forged/revoked
sessions and cached-principal tenant tampering, and handle malformed or
unreachable servers with bounded secret-free errors. ``scripts/atlasiq`` is
NOT edited by this test-only lane.
"""
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.mining_server import MiningService

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a540.alpha@example.invalid'
EMAIL_B = 'synthetic.a540.bravo@example.invalid'
PASSWORD_A = 'synthetic-a540-alpha-password-1'
PASSWORD_B = 'synthetic-a540-bravo-password-2'
T0 = datetime(2026, 12, 23, 3, 0, tzinfo=timezone.utc)
FIXED_NOW = T0 + timedelta(hours=7)
AGENTS_PATH = '/api/pilot/agents'
OPERATOR_PATH = '/api/pilot/operator-summary'
AGENT_ORDER = [
    'signal_watcher',
    'access_agent',
    'decision_briefs',
    'closure_predictor',
    'supplier_chaser',
]
SECRET_MARKER = 'SYNTHETIC-A540-SECRET-MARKER-9c4'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a540.person@example.invalid'
PII_PHONE = '+61 400 540 540'
A_PRIVATE = 'SYNTHETIC-A540-ALPHA-PRIVATE'
B_PRIVATE = 'SYNTHETIC-A540-BRAVO-PRIVATE'
NOT_SIGNED_IN_ERROR = (
    'Not signed in (not signed in). Run: atlasiq login --email <email>')
AUTH_REQUIRED_ERROR = 'Sign in with a pilot account to continue.'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
SECRET_RE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer|'
    r'authorization)\s*[:=])|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')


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
                'source_id': 'A540-ALPHA-NOTICE',
                'title': f'{A_PRIVATE} synthetic notice',
                'corridor_label': 'Synthetic Corridor A540',
                'text': (f'{A_PRIVATE} escorted-only synthetic fixture '
                         'for corridor summary testing'),
                'observed_at': iso(T0 - timedelta(hours=1)),
                'severity': 'warning',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only', actor='synthetic-a540',
            at=T0)
        for index in (1, 2):
            store.ingest_deterministic(
                tenant_b, 'unstructured_notice', {
                    'source_id': f'A540-BRAVO-NOTICE-{index}',
                    'title': f'{B_PRIVATE} synthetic notice {index}',
                    'corridor_label': 'Synthetic Corridor B540',
                    'text': f'{B_PRIVATE} synthetic fixture notice {index}',
                    'observed_at': iso(T0 - timedelta(hours=1)),
                    'severity': 'warning',
                }, source_label='synthetic_fixture',
                licence_label='synthetic_test_only', actor='synthetic-a540',
                at=T0 + timedelta(seconds=index))
    with access.PilotAccessAgent(path, now=clock) as store:
        store.create_rule(
            tenant_a,
            rule_label=f'{A_PRIVATE} {PII_EMAIL} synthetic rule',
            vehicle_combination='Synthetic Combination A540',
            route_label='Synthetic Route A540', effect='allow',
            conditions={'escort_required': False},
            required_documents=['Synthetic Document A540'],
            actor='synthetic-a540', at=T0)
        store.record_route_readiness(
            tenant_a, site_label='Synthetic Site A540',
            corridor_label='Synthetic Corridor A540',
            route_label='Synthetic Route A540', route_role='alternate',
            status='ready', actor='synthetic-a540', at=T0)
        store.record_operating_conditions(
            tenant_a, '2026-12-21',
            {'escort_required': False, 'weather_alert': False,
             'contact_note': f'{PII_EMAIL} {PII_PHONE}'},
            actor='synthetic-a540', at=T0)
        store.create_rule(
            tenant_b, rule_label=f'{B_PRIVATE} synthetic rule',
            vehicle_combination='Synthetic Combination B540',
            route_label='Synthetic Route B540', effect='allow',
            conditions={}, actor='synthetic-a540', at=T0)
    with predictor.PilotClosurePredictorStore(path, now=clock) as store:
        store.create_historical_event(
            tenant_a, corridor_label=f'{A_PRIVATE} Synthetic Corridor',
            duration_hours=4.0, actor='synthetic-a540',
            at=T0 - timedelta(days=1))
        prediction = store.create_prediction_snapshot(
            tenant_a, corridor_label=f'{A_PRIVATE} Synthetic Corridor',
            runway_hours=5.0, actor='synthetic-a540',
            at=T0 - timedelta(hours=12))
        store.record_prediction_outcome(
            tenant_a, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-a540',
            at=T0 - timedelta(hours=6))
        store.create_historical_event(
            tenant_b, corridor_label=f'{B_PRIVATE} Synthetic Corridor',
            duration_hours=4.0, actor='synthetic-a540',
            at=T0 - timedelta(days=1))
    with decisions.PilotDecisionBriefsRegistry(path, now=clock) as store:
        decision = store.propose_decision(
            tenant_a, actor='synthetic-a540', at=T0,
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
            actor='synthetic-a540', at=T0 + timedelta(hours=3))
    with chaser.PilotSupplierChaserStore(path, now=clock) as store:
        chase = store.create_chase(
            tenant_a, supplier_id='sup_' + 'a' * 24,
            supplier_label=f'{A_PRIVATE} Supplier',
            docket_reference=f'{A_PRIVATE} DOCKET',
            subject_label=f'{A_PRIVATE} SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-a540', at=T0)['chase']
        store.create_draft(
            tenant_a, chase['chase_id'],
            body=f'{A_PRIVATE} {PII_EMAIL} synthetic body',
            actor='synthetic-a540', at=T0 + timedelta(minutes=10))
        store.record_response(
            tenant_a, chase['chase_id'], response_status='docket_provided',
            note=f'{A_PRIVATE} {PII_PHONE} synthetic note',
            actor='synthetic-a540', at=T0 + timedelta(minutes=20))
        chase_b = store.create_chase(
            tenant_b, supplier_id='sup_' + 'b' * 24,
            supplier_label=f'{B_PRIVATE} Supplier',
            docket_reference=f'{B_PRIVATE} DOCKET',
            subject_label=f'{B_PRIVATE} SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8),
            actor='synthetic-a540', at=T0)['chase']
        store.create_draft(
            tenant_b, chase_b['chase_id'], body=f'{B_PRIVATE} synthetic body',
            actor='synthetic-a540', at=T0 + timedelta(minutes=10))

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

    mirror_store = mirror.PilotTenantAuditMirror(path, now=clock)
    try:
        mirror_store.append_event(
            tenant_a, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a540', at=T0,
            detail={'from_state': 'detected', 'to_state': 'active',
                    'note': f'{A_PRIVATE} {PII_EMAIL} {PII_PHONE}'})
        mirror_store.append_event(
            tenant_b, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a540', at=T0 + timedelta(seconds=1),
            detail={'from_state': 'detected', 'to_state': 'cancelled',
                    'note': B_PRIVATE})
    finally:
        mirror_store.close()


class MalformedSummaryHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMalformedA540'

    def log_message(self, fmt, *args):
        return

    @property
    def mock(self):
        return self.server.mock

    def do_GET(self):
        self.mock.calls.append({
            'method': 'GET',
            'path': self.path,
            'cookie': self.headers.get('Cookie') or '',
        })
        if self.mock.mode == 'malformed-401':
            status = 401
            body = (SECRET_MARKER + ' not-json malformed error').encode('utf-8')
        else:
            status = 200
            body = (
                '{"unterminated": "' + SECRET_MARKER
                + ' malformed summary body').encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MalformedSummaryServer:
    def __init__(self, mode='invalid-json-200'):
        self.mode = mode
        self.calls = []
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MalformedSummaryHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliSummaryE2EGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a540-cli-summary-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.data_dir.mkdir(mode=0o700)
        cls.home = cls.root / 'home'
        cls.home.mkdir(mode=0o700)
        cls.sessions = cls.root / 'sessions'
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant_a = cls.service.auth.create_tenant(
            'Synthetic A540 Alpha Operator')
        cls.tenant_b = cls.service.auth.create_tenant(
            'Synthetic A540 Bravo Operator')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.path = cls.data_dir / 'pilot.sqlite3'
        seed_summary_fixture(cls.path, cls.tenant_a, cls.tenant_b)
        cls.service.agent_facade._now = lambda: FIXED_NOW
        cls.service.operator_summary._now = lambda: FIXED_NOW
        cls.token_a, cls.path_a = cls.login_cli(
            'alpha-session.json', EMAIL_A, PASSWORD_A)
        cls.token_b, cls.path_b = cls.login_cli(
            'bravo-session.json', EMAIL_B, PASSWORD_B)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=10)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, session_path, *args, base_url=None, input_text=None,
                timeout=30):
        path = Path(session_path)
        if not path.is_absolute():
            path = cls.sessions / path
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': SECRET_MARKER,
            'OPENAI_MODEL': '',
            'ATLASIQ_TOKEN': SECRET_MARKER,
            'ATLASIQ_PASSWORD': PASSWORD_A,
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'ATLASIQ_URL': base_url or cls.base,
            'ATLASIQ_SESSION_FILE': str(path),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(REPO), timeout=timeout)

    @classmethod
    def login_cli(cls, session_name, email, password):
        path = cls.sessions / session_name
        result = cls.run_cli(
            path, 'login', '--email', email, '--password-stdin', '--json',
            input_text=password + '\n')
        if result.returncode != 0 or result.stderr:
            raise AssertionError(
                f'login {session_name} failed: rc={result.returncode} '
                f'stderr={result.stderr[:200]}')
        if path.stat().st_mode & 0o777 != 0o600:
            raise AssertionError(
                f'session file {session_name} mode is not 0600')
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
            token = payload['session_cookie']
        except (OSError, ValueError, KeyError, TypeError):
            raise AssertionError(
                f'session file {session_name} is not a usable session')
        if not isinstance(token, str) or not token:
            raise AssertionError(f'session file {session_name} lacks token')
        if password in result.stdout or token in result.stdout:
            raise AssertionError('login output leaked credentials')
        return token, path

    def write_session(self, path, *, base_url, cookie, principal_tenant=None):
        payload = {
            'base_url': base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': cookie,
            'principal': {
                'tenant_id': principal_tenant or self.tenant_a,
                'email': EMAIL_A,
                'role': 'admin',
            },
            'saved_at': iso(T0),
        }
        Path(path).write_text(
            json.dumps(payload, sort_keys=True) + '\n', encoding='utf-8')
        os.chmod(path, 0o600)

    def snapshot(self):
        return (
            directory_snapshot(self.root),
            database_rows(self.data_dir / 'pilot.sqlite3'),
            database_rows(self.data_dir / 'auth.sqlite3'),
        )

    def assert_secret_free(self, value, *extra_tokens):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        forbidden = (
            TOKEN, self.service.csrf, EMAIL_A, EMAIL_B, PASSWORD_A,
            PASSWORD_B, SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE,
            A_PRIVATE, B_PRIVATE, *extra_tokens, *STACK_MARKERS,
            'session_cookie', str(self.root), str(self.data_dir),
        )
        for marker in forbidden:
            if marker:
                self.assertNotIn(marker, text, 'secret/marker leaked')
        self.assertIsNone(SECRET_RE.search(text), 'secret pattern leaked')
        self.assertIsNone(EMAIL_RE.search(text), 'email pattern leaked')

    def assert_bounded_secret_free(self, result, *extra_tokens):
        self.assert_secret_free(result.stdout, *extra_tokens)
        self.assert_secret_free(result.stderr, *extra_tokens)
        self.assertLessEqual(len(result.stderr), 600)
        self.assertLessEqual(len(result.stdout), 600)
        self.assertLessEqual(result.stderr.count('\n'), 1)

    def assert_success(self, result, *extra_tokens):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertTrue(result.stdout)
        self.assert_secret_free(result.stdout, *extra_tokens)
        self.assert_secret_free(result.stderr, *extra_tokens)

    def assert_agent_summary(self, payload, tenant_id, signals_total):
        self.assertEqual(
            payload['format'], 'atlasiq-pilot-agent-facade-summary')
        self.assertEqual(payload['version'], 1)
        self.assertEqual(payload['tenant_id'], tenant_id)
        self.assertEqual(payload['agent_order'], AGENT_ORDER)
        self.assertIs(payload['read_only'], True)
        self.assertIs(payload['mutation_performed'], False)
        self.assertIs(payload['network_used'], False)
        self.assertIs(payload['llm_used'], False)
        self.assertEqual(payload['external_calls'], 0)
        self.assertIs(payload['synthetic_only'], True)
        self.assertIs(
            payload['modelled_and_measured_labels_preserved'], True)
        self.assertIs(payload['not_yet_ready_for_pilots'], True)
        self.assertIn('NOT YET READY FOR PILOTS', payload['notice'])
        self.assertTrue(payload['labels']['preserved'])
        self.assertTrue(
            payload['labels']['modelled_and_measured_separated'])
        self.assertEqual(
            payload['agents']['signal_watcher']['counts']['signals_total'],
            signals_total)

    def assert_operator_summary(self, payload, tenant_id, signals_total):
        self.assertEqual(
            payload['format'], 'atlasiq-pilot-operator-summary')
        self.assertEqual(payload['version'], 1)
        self.assertEqual(payload['tenant_id'], tenant_id)
        self.assertEqual(payload['scope'], 'tenant')
        self.assertEqual(
            payload['labels'], ['synthetic_only', 'modelled', 'read_only'])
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
        self.assertEqual(
            payload['section_order'],
            ['agents', 'health', 'audit_integrity'])
        self.assertIs(payload['sections']['health']['pilot_ready'], False)
        self.assertEqual(
            payload['sections']['agents']['summary']['agents'][
                'signal_watcher']['counts']['signals_total'],
            signals_total)

    def direct_summary(self, path, session_path):
        session = json.loads(
            Path(session_path).read_text(encoding='utf-8'))
        request = urllib.request.Request(
            self.base + path,
            headers={
                'Cookie': 'atlasiq_pilot_session=' + session['session_cookie'],
                'Accept': 'application/json',
            },
            method='GET')
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=10) as response:
            return json.loads(response.read().decode('utf-8'))

    def assert_human_summary(self, command, text, payload, tenant_id):
        self.assertIn(
            f'Synthetic {"agent" if command == "agent-summary" else "operator"} '
            f'summary for tenant {tenant_id}', text)
        self.assertIn('read_only=True', text)
        self.assertIn('mutation_performed=False', text)
        self.assertIn('network_used=False', text)
        self.assertIn('llm_used=False', text)
        self.assertIn('external_calls=0', text)
        self.assertIn('synthetic_only=True', text)
        self.assertIn('not_yet_ready_for_pilots=True', text)
        if command == 'agent-summary':
            self.assertIn('labels_preserved=True', text)
            self.assertIn(
                'agents: count={} order={}'.format(
                    payload['agent_count'],
                    ','.join(payload['agent_order'])), text)
        else:
            self.assertIn('modelled_labels_preserved=True', text)
            self.assertIn('pilot_ready=False', text)
            self.assertIn(
                'labels: ' + json.dumps(
                    payload['labels'], sort_keys=True,
                    separators=(',', ':'), ensure_ascii=False), text)
            self.assertIn('notice: ' + payload['notice'], text)
            for section in payload['section_order']:
                self.assertIn(f'{section}: status=', text)

    def test_authenticated_cli_summaries_e2e_labels_isolation_and_no_mutation(self):
        baseline = self.snapshot()
        tokens = (self.token_a, self.token_b)
        plans = (
            ('agent-summary', AGENTS_PATH, self.path_a, self.token_a,
             self.tenant_a, 1, (self.tenant_b, B_PRIVATE, EMAIL_B,
                                PASSWORD_B, self.token_b)),
            ('agent-summary', AGENTS_PATH, self.path_b, self.token_b,
             self.tenant_b, 2, (self.tenant_a, A_PRIVATE, EMAIL_A,
                                PASSWORD_A, self.token_a)),
            ('operator-summary', OPERATOR_PATH, self.path_a, self.token_a,
             self.tenant_a, 1, (self.tenant_b, B_PRIVATE, EMAIL_B,
                                PASSWORD_B, self.token_b)),
            ('operator-summary', OPERATOR_PATH, self.path_b, self.token_b,
             self.tenant_b, 2, (self.tenant_a, A_PRIVATE, EMAIL_A,
                                PASSWORD_A, self.token_a)),
        )
        direct_a_agent = self.direct_summary(AGENTS_PATH, self.path_a)
        direct_b_agent = self.direct_summary(AGENTS_PATH, self.path_b)
        direct_a_operator = self.direct_summary(OPERATOR_PATH, self.path_a)
        direct_b_operator = self.direct_summary(OPERATOR_PATH, self.path_b)
        self.assert_agent_summary(direct_a_agent, self.tenant_a, 1)
        self.assert_agent_summary(direct_b_agent, self.tenant_b, 2)
        self.assert_operator_summary(direct_a_operator, self.tenant_a, 1)
        self.assert_operator_summary(direct_b_operator, self.tenant_b, 2)
        direct_expected = {
            (AGENTS_PATH, self.tenant_a): direct_a_agent,
            (AGENTS_PATH, self.tenant_b): direct_b_agent,
            (OPERATOR_PATH, self.tenant_a): direct_a_operator,
            (OPERATOR_PATH, self.tenant_b): direct_b_operator,
        }
        for (command, path, session_path, _token, tenant_id, signals_total,
             foreign_values) in plans:
            with self.subTest(command=command, tenant=tenant_id):
                result = self.run_cli(session_path, command, '--json')
                self.assert_success(result, *tokens)
                payload = json.loads(result.stdout)
                self.assertEqual(
                    payload, direct_expected[(path, tenant_id)])
                if command == 'agent-summary':
                    self.assert_agent_summary(
                        payload, tenant_id, signals_total)
                else:
                    self.assert_operator_summary(
                        payload, tenant_id, signals_total)
                for foreign in foreign_values:
                    self.assertNotIn(foreign, result.stdout)
                    self.assertNotIn(foreign, result.stderr)

                if tenant_id == self.tenant_a:
                    human = self.run_cli(session_path, command)
                    self.assert_success(human, *tokens)
                    for foreign in foreign_values:
                        self.assertNotIn(foreign, human.stdout)
                    self.assert_human_summary(
                        command, human.stdout, payload, tenant_id)
        self.assertEqual(self.snapshot(), baseline)

    def test_unauthenticated_forged_revoked_and_tampered_tenant_fail_closed(self):
        revoked_token, revoked_path = self.login_cli(
            'revoked-session.json', EMAIL_A, PASSWORD_A)
        stale_path = self.sessions / 'revoked-stale.json'
        stale_path.write_bytes(revoked_path.read_bytes())
        os.chmod(stale_path, 0o600)
        logout = self.run_cli(revoked_path, 'logout', '--json')
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertEqual(logout.stderr, '')
        self.assertEqual(
            json.loads(logout.stdout),
            {'status': 'signed_out', 'server_revoked': True})
        self.assertFalse(revoked_path.exists())

        forged_path = self.sessions / 'forged-session.json'
        self.write_session(
            forged_path, base_url=self.base, cookie=SECRET_MARKER)
        tampered_path = self.sessions / 'tampered-principal.json'
        tampered = json.loads(self.path_a.read_text(encoding='utf-8'))
        tampered['principal']['tenant_id'] = self.tenant_b
        tampered['principal']['email'] = EMAIL_B
        tampered_path.write_text(
            json.dumps(tampered, sort_keys=True) + '\n', encoding='utf-8')
        os.chmod(tampered_path, 0o600)
        missing_path = self.sessions / 'never-created-session.json'
        if missing_path.exists():
            missing_path.unlink()
        tokens = (self.token_a, self.token_b, revoked_token)
        baseline = self.snapshot()

        for command in ('agent-summary', 'operator-summary'):
            with self.subTest(command=command, case='missing'):
                result = self.run_cli(missing_path, command, '--json')
                self.assertEqual(result.returncode, 4, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assert_bounded_secret_free(result, *tokens)
                self.assertEqual(
                    json.loads(result.stderr),
                    {'error': NOT_SIGNED_IN_ERROR, 'exit_code': 4})
                if command == 'agent-summary':
                    human = self.run_cli(missing_path, command)
                    self.assertEqual(human.returncode, 4, human.stderr)
                    self.assertEqual(human.stdout, '')
                    self.assertEqual(
                        human.stderr, f'error: {NOT_SIGNED_IN_ERROR}\n')
                    self.assert_bounded_secret_free(human, *tokens)

            for case, path in (('forged', forged_path),
                               ('revoked', stale_path)):
                with self.subTest(command=command, case=case):
                    result = self.run_cli(path, command, '--json')
                    self.assertEqual(result.returncode, 4, result.stderr)
                    self.assertEqual(result.stdout, '')
                    self.assert_bounded_secret_free(result, *tokens)
                    error = json.loads(result.stderr)
                    self.assertEqual(
                        set(error), {'error', 'exit_code', 'status',
                                     'request_id'})
                    self.assertEqual(error['error'], AUTH_REQUIRED_ERROR)
                    self.assertEqual(error['exit_code'], 4)
                    self.assertEqual(error['status'], 401)
                    self.assertRegex(error['request_id'], REQUEST_ID_RE)
                    self.assertNotIn(SECRET_MARKER, result.stderr)
                    if case == 'forged' and command == 'agent-summary':
                        human = self.run_cli(path, command)
                        self.assertEqual(human.returncode, 4, human.stderr)
                        self.assertEqual(human.stdout, '')
                        self.assertEqual(
                            human.stderr, f'error: {AUTH_REQUIRED_ERROR}\n')
                        self.assert_bounded_secret_free(human, *tokens)

            with self.subTest(command=command, case='tampered-principal'):
                result = self.run_cli(tampered_path, command, '--json')
                self.assert_success(result, *tokens)
                payload = json.loads(result.stdout)
                self.assertEqual(payload['tenant_id'], self.tenant_a)
                if command == 'agent-summary':
                    self.assert_agent_summary(payload, self.tenant_a, 1)
                else:
                    self.assert_operator_summary(payload, self.tenant_a, 1)
                for foreign in (self.tenant_b, B_PRIVATE, EMAIL_B):
                    self.assertNotIn(foreign, result.stdout)
                    self.assertNotIn(foreign, result.stderr)
        self.assertEqual(self.snapshot(), baseline)

    def test_malformed_and_unreachable_servers_fail_bounded_secret_free(self):
        mock = MalformedSummaryServer()
        self.addCleanup(mock.close)
        malformed_session = self.sessions / 'malformed-session.json'
        self.write_session(
            malformed_session, base_url=mock.base_url, cookie=SECRET_MARKER)
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(('127.0.0.1', 0))
        dead_port = holder.getsockname()[1]
        holder.close()
        dead_base = f'http://127.0.0.1:{dead_port}'
        dead_session = self.sessions / 'dead-session.json'
        self.write_session(
            dead_session, base_url=dead_base, cookie=SECRET_MARKER)
        tokens = (self.token_a, self.token_b)
        baseline = self.snapshot()
        expected_cookie = f'atlasiq_pilot_session={SECRET_MARKER}'
        commands = (
            ('agent-summary', AGENTS_PATH),
            ('operator-summary', OPERATOR_PATH),
        )
        for command, expected_path in commands:
            for mode, expected_code, expected_error, expected_status in (
                    ('invalid-json-200', 6,
                     'AtlasIQ returned an invalid JSON response.', None),
                    ('malformed-401', 4, 'Server returned HTTP 401.', 401)):
                with self.subTest(command=command, case=mode):
                    mock.mode = mode
                    mock.calls.clear()
                    result = self.run_cli(
                        malformed_session, command, '--json',
                        base_url=mock.base_url)
                    self.assertEqual(
                        result.returncode, expected_code, result.stderr)
                    self.assertEqual(result.stdout, '')
                    self.assert_bounded_secret_free(result, *tokens)
                    error = json.loads(result.stderr)
                    expected_keys = {'error', 'exit_code'}
                    if expected_status is not None:
                        expected_keys.add('status')
                    self.assertEqual(set(error), expected_keys)
                    self.assertEqual(error['error'], expected_error)
                    self.assertEqual(error['exit_code'], expected_code)
                    if expected_status is not None:
                        self.assertEqual(
                            error['status'], expected_status)
                    self.assertEqual(len(mock.calls), 1)
                    self.assertEqual(
                        mock.calls[0],
                        {'method': 'GET', 'path': expected_path,
                         'cookie': expected_cookie})

            if command == 'agent-summary':
                with self.subTest(command=command,
                                  case='malformed-human'):
                    mock.mode = 'invalid-json-200'
                    mock.calls.clear()
                    human = self.run_cli(
                        malformed_session, command,
                        base_url=mock.base_url)
                    self.assertEqual(human.returncode, 6, human.stderr)
                    self.assertEqual(human.stdout, '')
                    self.assertEqual(
                        human.stderr,
                        'error: AtlasIQ returned an invalid JSON response.\n')
                    self.assert_bounded_secret_free(human, *tokens)
                    self.assertEqual(len(mock.calls), 1)
                    self.assertEqual(mock.calls[0]['path'], expected_path)

            with self.subTest(command=command, case='unreachable-json'):
                result = self.run_cli(
                    dead_session, command, '--json', base_url=dead_base)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assert_bounded_secret_free(result, *tokens)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 3)
                self.assertTrue(
                    error['error'].startswith(
                        f'Cannot reach AtlasIQ server at {dead_base}:'))
                self.assertNotIn('Traceback', error['error'])

            if command == 'operator-summary':
                with self.subTest(command=command,
                                  case='unreachable-human'):
                    human = self.run_cli(
                        dead_session, command, base_url=dead_base)
                    self.assertEqual(human.returncode, 3, human.stderr)
                    self.assertEqual(human.stdout, '')
                    self.assert_bounded_secret_free(human, *tokens)
                    self.assertTrue(
                        human.stderr.startswith(
                            f'error: Cannot reach AtlasIQ server at '
                            f'{dead_base}:'))
        self.assertEqual(self.snapshot(), baseline)


if __name__ == '__main__':
    unittest.main()

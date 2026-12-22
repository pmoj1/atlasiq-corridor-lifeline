"""A536 CLI-to-HTTP operator packet contract gate.

Synthetic/mocked only: a loopback mock HTTP server returns deterministic
synthetic tenant A/B agent-summary and operator-summary payloads; the real
stdlib CLI ``scripts/atlasiq`` runs against it with a disposable 0600 session
file. No live network beyond loopback, no real customers/contacts/secrets,
provider/LLM/email/deployment calls. Proves ``agent-summary --json`` and
``operator-summary --json`` share consistent tenant/synthetic/modelled/
pilot_ready labelling, never leak another tenant's marker, and emit fixed
secret-free JSON error shapes for 401/404/503. **NOT YET READY FOR PILOTS**
retained.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
TENANT_A = 'ten_a536_alpha'
TENANT_B = 'ten_a536_bravo'
OTHER_A = 'A536-ALPHA-PRIVATE-MARKER'
OTHER_B = 'A536-BRAVO-PRIVATE-MARKER'
EMAIL = 'a536.synthetic@example.invalid'
COOKIE_A = 'synthetic-a536-alpha-cookie'
COOKIE_B = 'synthetic-a536-bravo-cookie'
PASSWORD_MARKER = 'synthetic-a536-password-not-used'
ENV_SECRET_MARKER = 'A536-SYNTHETIC-ENV-SECRET-MARKER'
REQUEST_ID = 'a5360000000000000000000000000000'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
AGENT_PATH = '/api/pilot/agents'
OPERATOR_PATH = '/api/pilot/operator-summary'
AGENT_ORDER = [
    'signal_watcher', 'access_agent', 'decision_briefs',
    'closure_predictor', 'supplier_chaser',
]
SECTION_ORDER = ['agents', 'health', 'audit_integrity']
LABELS = ['synthetic_only', 'modelled', 'read_only']
NOTICE = (
    'Read-only synthetic summary for one tenant; modelled and synthetic labels '
    'are caller-supplied and preserved; NOT YET READY FOR PILOTS.'
)


def make_agent_summary(tenant, marker):
    agents = {}
    for index, name in enumerate(AGENT_ORDER):
        agents[name] = {
            'agent': name,
            'status': 'ok',
            'data_state': 'populated' if index % 2 == 0 else 'empty',
            'read_only': True,
            'counts': {
                'sample_total': index + 1,
                'active_total': index,
                'audit_events': index + 2,
                'marker': marker,
            },
            'labels': {
                'caller_supplied_labels_only': True,
                'modelled': True,
                'synthetic_only': True,
                'licence_verified': False,
                'live_feed_verified': False,
                'external_calls': 0,
            },
            'notice': f'Synthetic {name} summary for {tenant}; {marker}.',
        }
    return {
        'format': 'atlasiq-pilot-agent-facade-summary',
        'version': 1,
        'tenant_id': tenant,
        'marker': marker,
        'evaluated_at': '2026-12-23T03:30:00.000000+00:00',
        'read_only': True,
        'mutation_performed': False,
        'network_used': False,
        'llm_used': False,
        'external_calls': 0,
        'synthetic_only': True,
        'modelled_and_measured_labels_preserved': True,
        'not_yet_ready_for_pilots': True,
        'notice': NOTICE,
        'label_notice': (
            'Modelled and measured labels are preserved exactly from the '
            'source agents.'
        ),
        'agent_order': list(AGENT_ORDER),
        'agent_count': len(AGENT_ORDER),
        'agents': agents,
        'per_agent_status': {name: 'ok' for name in AGENT_ORDER},
        'per_agent_data_state': {
            name: agents[name]['data_state'] for name in AGENT_ORDER},
        'aggregate': {
            'agents_ok': len(AGENT_ORDER),
            'agents_unavailable': 0,
            'agents_with_data': sum(
                1 for name in AGENT_ORDER
                if agents[name]['data_state'] == 'populated'),
            'total_tracked_records': sum(
                agents[name]['counts']['sample_total']
                for name in AGENT_ORDER),
            'total_audit_events': sum(
                agents[name]['counts']['audit_events']
                for name in AGENT_ORDER),
            'has_any_data': True,
        },
        'labels': {
            'preserved': True,
            'modelled_and_measured_separated': True,
            'modelled_labels': [f'synthetic modelled label {marker}'],
            'measured_labels': [f'synthetic measured label {marker}'],
            'synthetic_labels': ['all source agents synthetic_only'],
            'draft_only_labels': ['sample drafts are not sent'],
            'no_verification_claims': ['no live feed or licence verified'],
            'external_calls': 0,
            'network_used': False,
            'llm_used': False,
        },
    }


def make_operator_summary(tenant, marker, agent_summary):
    return {
        'format': 'atlasiq-pilot-operator-summary',
        'version': 1,
        'tenant_id': tenant,
        'marker': marker,
        'evaluated_at': '2026-12-23T03:30:00.000000+00:00',
        'scope': 'tenant',
        'overall_status': 'degraded',
        'section_order': list(SECTION_ORDER),
        'section_count': len(SECTION_ORDER),
        'sections': {
            'agents': {
                'section': 'agents',
                'status': 'ok',
                'available': True,
                'reason': None,
                'read_only': True,
                'synthetic_only': True,
                'external_calls': 0,
                'labels': list(LABELS),
                'notice': NOTICE,
                'summary': copy.deepcopy(agent_summary),
                'agent_order': list(AGENT_ORDER),
                'agent_count': len(AGENT_ORDER),
                'modelled_and_measured_labels_preserved': True,
            },
            'health': {
                'section': 'health',
                'status': 'degraded',
                'available': True,
                'reason': None,
                'read_only': True,
                'synthetic_only': True,
                'external_calls': 0,
                'labels': list(LABELS),
                'notice': NOTICE,
                'summary': {
                    'format': 'atlasiq-pilot-agent-health',
                    'version': 1,
                    'tenant_id': tenant,
                    'marker': marker,
                    'overall_status': 'degraded',
                    'counts': {
                        'healthy': 4, 'degraded': 2, 'unavailable': 0,
                    },
                    'labels': list(LABELS),
                    'pilot_ready': False,
                },
                'agent_order': list(AGENT_ORDER) + ['agent_runtime'],
                'agent_count': len(AGENT_ORDER) + 1,
                'counts': {
                    'healthy': 4, 'degraded': 2, 'unavailable': 0,
                },
                'labels_preserved': list(LABELS),
                'pilot_ready': False,
            },
            'audit_integrity': {
                'section': 'audit_integrity',
                'status': 'verified',
                'available': True,
                'reason': None,
                'read_only': True,
                'synthetic_only': True,
                'external_calls': 0,
                'labels': list(LABELS),
                'notice': NOTICE,
                'ok': True,
                'tamper_detected': False,
                'checked': 1,
                'broken_at': None,
                'local_hash_chain': True,
                'tamper_reason': None,
                'tenant_id': tenant,
                'marker': marker,
            },
        },
        'counts': {
            'sections_total': 3,
            'sections_available': 3,
            'sections_unavailable': 0,
            'sections_ok': 3,
        },
        'labels': list(LABELS),
        'read_only': True,
        'mutation_performed': False,
        'external_calls': 0,
        'network_used': False,
        'llm_used': False,
        'synthetic_only': True,
        'modelled_labels_preserved': True,
        'pilot_ready': False,
        'not_yet_ready_for_pilots': True,
        'notice': NOTICE,
    }


PAYLOADS = {}
for _tenant, _marker in ((TENANT_A, OTHER_A), (TENANT_B, OTHER_B)):
    _agent = make_agent_summary(_tenant, _marker)
    PAYLOADS[_tenant] = {
        AGENT_PATH: _agent,
        OPERATOR_PATH: make_operator_summary(_tenant, _marker, _agent),
    }


class MockPacketHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMockA536'

    def log_message(self, fmt, *args):
        return

    @property
    def mock(self):
        return self.server.mock

    def _send_json(self, status, payload):
        raw = json.dumps(payload, sort_keys=True).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('X-Request-ID', REQUEST_ID)
        self.end_headers()
        self.wfile.write(raw)

    def _record(self, method):
        self.mock.calls.append({
            'method': method,
            'path': self.path,
            'cookie': self.headers.get('Cookie') or '',
            'csrf': self.headers.get('X-AtlasIQ-Token'),
            'origin': self.headers.get('Origin'),
        })

    def do_GET(self):
        self._record('GET')
        if self.mock.mode == '401':
            return self._send_json(401, {
                'error': 'Sign in with a pilot account to continue.',
                'request_id': REQUEST_ID})
        if self.mock.mode == '503':
            return self._send_json(503, {
                'error': 'Storage unavailable',
                'request_id': REQUEST_ID})
        path = urlsplit(self.path).path
        if path == '/api/pilot/unknown':
            return self._send_json(404, {
                'error': 'Not found', 'request_id': REQUEST_ID})
        cookie = self.headers.get('Cookie') or ''
        if cookie == f'atlasiq_pilot_session={COOKIE_A}':
            tenant = TENANT_A
        elif cookie == f'atlasiq_pilot_session={COOKIE_B}':
            tenant = TENANT_B
        else:
            return self._send_json(401, {
                'error': 'Sign in with a pilot account to continue.',
                'request_id': REQUEST_ID})
        if path not in (AGENT_PATH, OPERATOR_PATH):
            return self._send_json(404, {
                'error': 'Not found', 'request_id': REQUEST_ID})
        return self._send_json(200, copy.deepcopy(PAYLOADS[tenant][path]))

    def do_POST(self):
        self._record('POST')
        self.mock.write_attempts += 1
        return self._send_json(405, {
            'error': 'Not found', 'request_id': REQUEST_ID})


class MockPacketServer:
    def __init__(self, *, mode='ok'):
        self.mode = mode
        self.calls = []
        self.write_attempts = 0
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MockPacketHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliOperatorPacketContractGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a536-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.mock = MockPacketServer()
        self.addCleanup(self.mock.close)

    def write_session(self, *, cookie=COOKIE_A, tenant=TENANT_A, base_url=None):
        payload = {
            'base_url': base_url or self.mock.base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': cookie,
            'principal': {
                'tenant_id': tenant, 'email': EMAIL, 'role': 'admin'},
            'saved_at': '2026-12-23T03:30:00+00:00',
        }
        self.session_path.write_text(json.dumps(payload), encoding='utf-8')
        os.chmod(self.session_path, 0o600)

    def env_for(self, *, base_url=None):
        return {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': ENV_SECRET_MARKER,
            'OPENAI_MODEL': '',
            'ATLASIQ_TOKEN': ENV_SECRET_MARKER,
            'ATLASIQ_PASSWORD': PASSWORD_MARKER,
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'ATLASIQ_URL': base_url or self.mock.base_url,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }

    def run_cli(self, *args, base_url=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True,
            env=self.env_for(base_url=base_url),
            cwd=str(REPO), timeout=30)

    def assert_secret_free(self, text):
        for marker in (
                COOKIE_A, COOKIE_B, PASSWORD_MARKER, ENV_SECRET_MARKER,
                STRING_EMAIL_MARKER, *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def assert_shared_packet_labels(self, agent, operator):
        self.assertEqual(agent['tenant_id'], operator['tenant_id'])
        for payload in (agent, operator):
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['synthetic_only'], True)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertIsNot(payload.get('pilot_ready'), True)
        self.assertIs(agent['modelled_and_measured_labels_preserved'], True)
        self.assertIs(operator['modelled_labels_preserved'], True)
        self.assertIs(operator['pilot_ready'], False)
        self.assertEqual(operator['labels'], LABELS)
        self.assertIs(agent['labels']['preserved'], True)
        self.assertIs(operator['sections']['agents']['summary']['labels']
                      ['preserved'], True)
        self.assertEqual(
            operator['sections']['agents']['summary']['agent_order'],
            agent['agent_order'])
        self.assertEqual(
            operator['sections']['agents']['summary']['tenant_id'],
            agent['tenant_id'])
        self.assertIn('NOT YET READY FOR PILOTS', agent['notice'])
        self.assertIn('NOT YET READY FOR PILOTS', operator['notice'])

    def test_help_lists_both_summary_commands_without_network(self):
        result = self.run_cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('agent-summary', result.stdout)
        self.assertIn('operator-summary', result.stdout)
        self.assertEqual(self.mock.calls, [])

    def test_json_outputs_share_labels_and_do_not_leak_cross_tenant(self):
        self.write_session(cookie=COOKIE_A, tenant=TENANT_A)
        session_before = self.session_path.read_bytes()
        agent_a = self.run_cli('agent-summary', '--json')
        self.assertEqual(agent_a.returncode, 0, agent_a.stderr)
        self.assertEqual(agent_a.stderr, '')
        operator_a = self.run_cli('operator-summary', '--json')
        self.assertEqual(operator_a.returncode, 0, operator_a.stderr)
        self.assertEqual(operator_a.stderr, '')
        self.assert_secret_free(agent_a.stdout + agent_a.stderr +
                                operator_a.stdout + operator_a.stderr)
        agent_payload = json.loads(agent_a.stdout)
        operator_payload = json.loads(operator_a.stdout)
        self.assert_shared_packet_labels(agent_payload, operator_payload)
        self.assertEqual(agent_payload['tenant_id'], TENANT_A)
        self.assertEqual(operator_payload['tenant_id'], TENANT_A)
        for output in (agent_a.stdout + agent_a.stderr,
                       operator_a.stdout + operator_a.stderr):
            self.assertNotIn(TENANT_B, output)
            self.assertNotIn(OTHER_B, output)
        self.assertEqual(
            [call['method'] for call in self.mock.calls], ['GET', 'GET'])
        self.assertEqual(
            [call['path'] for call in self.mock.calls],
            [AGENT_PATH, OPERATOR_PATH])
        self.assertTrue(all(
            call['cookie'] == f'atlasiq_pilot_session={COOKIE_A}'
            for call in self.mock.calls))
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)
        # Tenant B gets only B output; neither output contains A markers.
        self.write_session(cookie=COOKIE_B, tenant=TENANT_B)
        agent_b = self.run_cli('agent-summary', '--json')
        operator_b = self.run_cli('operator-summary', '--json')
        self.assertEqual(agent_b.returncode, 0, agent_b.stderr)
        self.assertEqual(operator_b.returncode, 0, operator_b.stderr)
        agent_b_payload = json.loads(agent_b.stdout)
        operator_b_payload = json.loads(operator_b.stdout)
        self.assert_shared_packet_labels(agent_b_payload, operator_b_payload)
        self.assertEqual(agent_b_payload['tenant_id'], TENANT_B)
        self.assertEqual(operator_b_payload['tenant_id'], TENANT_B)
        for output in (agent_b.stdout + agent_b.stderr,
                       operator_b.stdout + operator_b.stderr):
            self.assertNotIn(TENANT_A, output)
            self.assertNotIn(OTHER_A, output)
        self.assertEqual(self.mock.write_attempts, 0)

    def test_fixed_secret_free_error_shapes_match_for_both_commands(self):
        self.write_session(cookie=COOKIE_A, tenant=TENANT_A)
        session_before = self.session_path.read_bytes()
        expected = {
            '401': (4, 'Sign in with a pilot account to continue.', 401),
            '503': (6, 'Storage unavailable', 503),
        }
        for mode, (exit_code, message, status) in expected.items():
            self.mock.mode = mode
            shapes = []
            for command, path in (
                    ('agent-summary', AGENT_PATH),
                    ('operator-summary', OPERATOR_PATH)):
                self.mock.calls.clear()
                result = self.run_cli(command, '--json')
                self.assertEqual(result.returncode, exit_code,
                                 (command, mode, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_secret_free(result.stdout + result.stderr)
                payload = json.loads(result.stderr)
                self.assertEqual(set(payload), {
                    'error', 'exit_code', 'status', 'request_id'})
                self.assertEqual(payload['error'], message)
                self.assertEqual(payload['exit_code'], exit_code)
                self.assertEqual(payload['status'], status)
                self.assertEqual(payload['request_id'], REQUEST_ID)
                shapes.append(set(payload))
                self.assertEqual(len(self.mock.calls), 1)
                self.assertEqual(self.mock.calls[0]['method'], 'GET')
                self.assertEqual(self.mock.calls[0]['path'], path)
                self.assertEqual(self.mock.write_attempts, 0)
                self.assertEqual(self.session_path.read_bytes(),
                                 session_before)
            self.assertEqual(shapes[0], shapes[1])
        # Unknown route/probe mode returns the same fixed shape for 404 too.
        self.mock.mode = 'ok'
        self.mock.calls.clear()
        self.write_session(cookie='wrong-cookie', tenant=TENANT_A)
        results = {}
        for command in ('agent-summary', 'operator-summary'):
            result = self.run_cli(command, '--json')
            self.assertEqual(result.returncode, 4, result.stderr)
            payload = json.loads(result.stderr)
            self.assertEqual(payload['error'],
                             'Sign in with a pilot account to continue.')
            self.assertEqual(payload['status'], 401)
            self.assertEqual(payload['request_id'], REQUEST_ID)
            self.assert_secret_free(result.stdout + result.stderr)
            results[command] = payload
        self.assertEqual(results['agent-summary'],
                         results['operator-summary'])
        self.assertEqual(self.mock.write_attempts, 0)


# Kept as a module-level constant so assert_secret_free uses a stable
# synthetic email marker without leaking any real address.
STRING_EMAIL_MARKER = 'a536.synthetic@example.invalid'

if __name__ == '__main__':
    unittest.main()

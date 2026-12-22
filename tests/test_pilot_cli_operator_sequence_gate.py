"""A539 sequence gate: CLI ``agent-summary`` then ``operator-summary``.

Synthetic mock loopback HTTP backend only. Proves the two read-only commands
work as one operator sequence reusing one 0600 session file: GET-only requests
with the session cookie and no CSRF/Origin headers, deterministic JSON outputs
with tenant consistency, stable human outputs with modelled/synthetic labels
preserved, unchanged session bytes/mode, zero write attempts, and a second-
command 401 that exits 4 with the fixed secret-free sign-in error while the
first command's output remains intact and repeatable. No live network,
frontend files, real accounts, secrets or production edits.
"""
import copy
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
TENANT = 'ten_a539_synthetic'
OTHER_TENANT = 'ten_a539_other_should_not_appear'
EMAIL = 'a539.synthetic@example.invalid'
SESSION_COOKIE = 'synthetic-a539-session-cookie-value'
PASSWORD_MARKER = 'synthetic-a539-password-not-used'
ENV_SECRET_MARKER = 'A539-SYNTHETIC-ENV-SECRET-MARKER'
REQUEST_ID = 'a5390000000000000000000000000000'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
AGENT_PATH = '/api/pilot/agents'
OPERATOR_PATH = '/api/pilot/operator-summary'
SECRET_SIGNIN_ERROR = 'Sign in with a pilot account to continue.'
AGENT_ORDER = [
    'signal_watcher', 'access_agent', 'decision_briefs',
    'closure_predictor', 'supplier_chaser',
]
SECTION_ORDER = ['agents', 'health', 'audit_integrity']
LABELS = ['synthetic_only', 'modelled', 'read_only']


def make_agent_summary():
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
            },
            'labels': {
                'caller_supplied_labels_only': True,
                'modelled': True,
                'synthetic_only': True,
                'licence_verified': False,
                'live_feed_verified': False,
                'external_calls': 0,
            },
            'notice': f'Synthetic {name} summary labels only; not verified.',
        }
    return {
        'format': 'atlasiq-pilot-agent-facade-summary',
        'version': 1,
        'tenant_id': TENANT,
        'evaluated_at': '2026-12-22T18:00:00.000000+00:00',
        'read_only': True,
        'mutation_performed': False,
        'network_used': False,
        'llm_used': False,
        'external_calls': 0,
        'synthetic_only': True,
        'modelled_and_measured_labels_preserved': True,
        'not_yet_ready_for_pilots': True,
        'notice': (
            'Read-only synthetic agent summary for one tenant; modelled and '
            'measured labels are caller-supplied and preserved; NOT YET READY '
            'FOR PILOTS.'
        ),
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
                agents[name]['counts']['sample_total'] for name in AGENT_ORDER),
            'total_audit_events': sum(
                agents[name]['counts']['audit_events'] for name in AGENT_ORDER),
            'has_any_data': True,
        },
        'labels': {
            'preserved': True,
            'modelled_and_measured_separated': True,
            'modelled_labels': ['synthetic modelled label sample'],
            'measured_labels': ['synthetic measured label sample'],
            'synthetic_labels': ['all source agents synthetic_only'],
            'draft_only_labels': ['sample drafts are not sent'],
            'no_verification_claims': ['no live feed or licence verified'],
            'external_calls': 0,
            'network_used': False,
            'llm_used': False,
        },
    }


def make_operator_summary(agent_summary):
    return {
        'format': 'atlasiq-pilot-operator-summary',
        'version': 1,
        'tenant_id': TENANT,
        'evaluated_at': '2026-12-22T18:00:00.000000+00:00',
        'scope': 'tenant',
        'overall_status': 'degraded',
        'section_order': list(SECTION_ORDER),
        'section_count': len(SECTION_ORDER),
        'sections': {
            'agents': {
                'status': 'ok',
                'available': True,
                'reason': None,
                'labels': list(LABELS),
                'counts': {
                    'total_tracked_records': 17,
                    'total_audit_events': 23,
                },
                'summary': copy.deepcopy(agent_summary),
            },
            'health': {
                'status': 'degraded',
                'available': True,
                'reason': None,
                'labels': list(LABELS),
                'counts': {
                    'agents_total': 5,
                    'agents_ok': 4,
                    'agents_degraded': 1,
                },
                'summary': {
                    'tenant_id': TENANT,
                    'overall_status': 'degraded',
                    'counts': {
                        'agents_total': 5,
                        'agents_ok': 4,
                        'agents_degraded': 1,
                    },
                    'labels': {'preserved': True},
                },
            },
            'audit_integrity': {
                'status': 'verified',
                'available': True,
                'reason': None,
                'labels': list(LABELS),
                'counts': {'checked': 1},
                'summary': {
                    'ok': True,
                    'checked': 1,
                    'tenant_id': TENANT,
                    'labels': {'preserved': True},
                },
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
        'notice': (
            'Read-only synthetic operator summary for one tenant; modelled and '
            'synthetic labels are caller-supplied and preserved; NOT YET READY '
            'FOR PILOTS.'
        ),
    }


AGENT_SUMMARY = make_agent_summary()
OPERATOR_SUMMARY = make_operator_summary(AGENT_SUMMARY)


class MockSequenceHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMockA539'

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

    def _signin_error(self):
        return self._send_json(401, {
            'error': SECRET_SIGNIN_ERROR,
            'request_id': REQUEST_ID})

    def do_GET(self):
        self._record('GET')
        path = urlsplit(self.path).path
        if path == OPERATOR_PATH and self.mock.operator_mode == '401':
            return self._signin_error()
        if path not in (AGENT_PATH, OPERATOR_PATH):
            return self._send_json(404, {
                'error': 'Not found', 'request_id': REQUEST_ID})
        if self.headers.get('Cookie') != f'atlasiq_pilot_session={SESSION_COOKIE}':
            return self._signin_error()
        if path == AGENT_PATH:
            return self._send_json(200, copy.deepcopy(AGENT_SUMMARY))
        return self._send_json(200, copy.deepcopy(OPERATOR_SUMMARY))

    def do_POST(self):
        self._record('POST')
        self.mock.write_attempts += 1
        return self._send_json(405, {
            'error': 'Not found', 'request_id': REQUEST_ID})


class MockSequenceServer:
    def __init__(self):
        self.calls = []
        self.write_attempts = 0
        self.operator_mode = 'ok'
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MockSequenceHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliOperatorSequenceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a539-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.mock = MockSequenceServer()
        self.addCleanup(self.mock.close)

    def write_session(self):
        self.session_path.write_text(json.dumps({
            'base_url': self.mock.base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': SESSION_COOKIE,
            'principal': {
                'tenant_id': TENANT, 'email': EMAIL, 'role': 'admin'},
            'saved_at': '2026-12-22T18:00:00+00:00',
        }), encoding='utf-8')
        os.chmod(self.session_path, 0o600)

    def env_for(self):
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
            'ATLASIQ_URL': self.mock.base_url,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }

    def run_cli(self, *args, input_text=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=self.env_for(), cwd=str(REPO), timeout=30)

    def assert_secret_free(self, text):
        for marker in (
                SESSION_COOKIE, PASSWORD_MARKER, ENV_SECRET_MARKER,
                OTHER_TENANT, *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def assert_session_unchanged(self, before_bytes, before_mode):
        self.assertEqual(self.session_path.read_bytes(), before_bytes)
        self.assertEqual(
            stat.S_IMODE(self.session_path.stat().st_mode), before_mode)
        self.assertEqual(before_mode, 0o600)

    def assert_read_only_calls(self, expected_paths):
        self.assertEqual(
            [call['path'] for call in self.mock.calls], expected_paths)
        for call in self.mock.calls:
            self.assertEqual(call['method'], 'GET')
            self.assertEqual(
                call['cookie'], f'atlasiq_pilot_session={SESSION_COOKIE}')
            self.assertIsNone(call['csrf'])
            self.assertIsNone(call['origin'])
        self.assertEqual(self.mock.write_attempts, 0)

    def test_json_sequence_reuses_session_get_only_and_is_tenant_consistent(self):
        self.write_session()
        before_bytes = self.session_path.read_bytes()
        before_mode = stat.S_IMODE(self.session_path.stat().st_mode)

        first_agent = self.run_cli('agent-summary', '--json')
        self.assertEqual(first_agent.returncode, 0, first_agent.stderr)
        self.assertEqual(first_agent.stderr, '')
        self.assert_secret_free(first_agent.stdout + first_agent.stderr)
        agent_payload = json.loads(first_agent.stdout)
        self.assertEqual(agent_payload, AGENT_SUMMARY)
        self.assertEqual(agent_payload['tenant_id'], TENANT)
        self.assertIs(agent_payload['read_only'], True)
        self.assertIs(agent_payload['mutation_performed'], False)
        self.assertIs(agent_payload['synthetic_only'], True)
        self.assertIs(
            agent_payload['modelled_and_measured_labels_preserved'], True)
        self.assertTrue(agent_payload['labels']['preserved'])

        first_operator = self.run_cli('operator-summary', '--json')
        self.assertEqual(first_operator.returncode, 0, first_operator.stderr)
        self.assertEqual(first_operator.stderr, '')
        self.assert_secret_free(first_operator.stdout + first_operator.stderr)
        operator_payload = json.loads(first_operator.stdout)
        self.assertEqual(operator_payload, OPERATOR_SUMMARY)
        self.assertEqual(operator_payload['tenant_id'], TENANT)
        self.assertEqual(
            operator_payload['sections']['agents']['summary']['tenant_id'],
            TENANT)
        self.assertEqual(
            agent_payload['tenant_id'], operator_payload['tenant_id'])
        self.assertIs(operator_payload['read_only'], True)
        self.assertIs(operator_payload['mutation_performed'], False)
        self.assertIs(operator_payload['network_used'], False)
        self.assertIs(operator_payload['llm_used'], False)
        self.assertEqual(operator_payload['external_calls'], 0)
        self.assertIs(operator_payload['synthetic_only'], True)
        self.assertIs(operator_payload['modelled_labels_preserved'], True)
        self.assertIs(operator_payload['pilot_ready'], False)
        self.assertIs(operator_payload['not_yet_ready_for_pilots'], True)
        self.assertEqual(operator_payload['labels'], LABELS)
        self.assert_session_unchanged(before_bytes, before_mode)

        # Repeat the full sequence with the same session file: byte-identical
        # JSON outputs prove deterministic, tenant-consistent sequencing.
        second_agent = self.run_cli('agent-summary', '--json')
        second_operator = self.run_cli('operator-summary', '--json')
        self.assertEqual(second_agent.returncode, 0, second_agent.stderr)
        self.assertEqual(second_operator.returncode, 0, second_operator.stderr)
        self.assertEqual(second_agent.stdout, first_agent.stdout)
        self.assertEqual(second_operator.stdout, first_operator.stdout)
        self.assert_session_unchanged(before_bytes, before_mode)
        self.assert_read_only_calls(
            [AGENT_PATH, OPERATOR_PATH, AGENT_PATH, OPERATOR_PATH])

    def test_human_sequence_is_stable_and_preserves_labels(self):
        self.write_session()
        before_bytes = self.session_path.read_bytes()
        before_mode = stat.S_IMODE(self.session_path.stat().st_mode)

        agent_first = self.run_cli('agent-summary')
        operator_first = self.run_cli('operator-summary')
        self.assertEqual(agent_first.returncode, 0, agent_first.stderr)
        self.assertEqual(operator_first.returncode, 0, operator_first.stderr)
        self.assertEqual(agent_first.stderr, '')
        self.assertEqual(operator_first.stderr, '')
        self.assert_secret_free(agent_first.stdout + operator_first.stdout)
        self.assertIn(
            f'Synthetic agent summary for tenant {TENANT}', agent_first.stdout)
        self.assertIn('synthetic_only=True', agent_first.stdout)
        self.assertIn('labels_preserved=True', agent_first.stdout)
        self.assertIn('labels: ', agent_first.stdout)
        self.assertIn(
            f'Synthetic operator summary for tenant {TENANT}',
            operator_first.stdout)
        self.assertIn('scope=tenant', operator_first.stdout)
        self.assertIn('overall_status=degraded', operator_first.stdout)
        self.assertIn('synthetic_only=True', operator_first.stdout)
        self.assertIn('modelled_labels_preserved=True', operator_first.stdout)
        self.assertIn('pilot_ready=False', operator_first.stdout)
        for name in SECTION_ORDER:
            self.assertIn(f'{name}: status=', operator_first.stdout)
        self.assertIn(
            'labels: ' + json.dumps(
                LABELS, sort_keys=True, separators=(',', ':')),
            operator_first.stdout)
        self.assertIn('NOT YET READY FOR PILOTS', operator_first.stdout)
        self.assert_session_unchanged(before_bytes, before_mode)

        agent_second = self.run_cli('agent-summary')
        operator_second = self.run_cli('operator-summary')
        self.assertEqual(agent_second.returncode, 0, agent_second.stderr)
        self.assertEqual(operator_second.returncode, 0, operator_second.stderr)
        self.assertEqual(agent_second.stdout, agent_first.stdout)
        self.assertEqual(operator_second.stdout, operator_first.stdout)
        self.assert_session_unchanged(before_bytes, before_mode)
        self.assert_read_only_calls(
            [AGENT_PATH, OPERATOR_PATH, AGENT_PATH, OPERATOR_PATH])

    def test_second_command_401_keeps_first_json_output_intact(self):
        self.write_session()
        before_bytes = self.session_path.read_bytes()
        before_mode = stat.S_IMODE(self.session_path.stat().st_mode)
        self.mock.operator_mode = '401'

        first_agent = self.run_cli('agent-summary', '--json')
        self.assertEqual(first_agent.returncode, 0, first_agent.stderr)
        self.assertEqual(first_agent.stderr, '')
        self.assert_secret_free(first_agent.stdout)
        first_payload = json.loads(first_agent.stdout)
        self.assertEqual(first_payload, AGENT_SUMMARY)
        first_stdout = first_agent.stdout

        failed_operator = self.run_cli('operator-summary', '--json')
        self.assertEqual(failed_operator.returncode, 4, failed_operator.stderr)
        self.assertEqual(failed_operator.stdout, '')
        self.assert_secret_free(failed_operator.stdout + failed_operator.stderr)
        error = json.loads(failed_operator.stderr)
        self.assertEqual(error['error'], SECRET_SIGNIN_ERROR)
        self.assertEqual(error['exit_code'], 4)
        self.assertEqual(error['status'], 401)
        self.assertEqual(error['request_id'], REQUEST_ID)
        # The first command's captured output remains intact JSON and a repeat
        # first command still returns the exact same bytes.
        self.assertEqual(json.loads(first_stdout), AGENT_SUMMARY)
        repeat_agent = self.run_cli('agent-summary', '--json')
        self.assertEqual(repeat_agent.returncode, 0, repeat_agent.stderr)
        self.assertEqual(repeat_agent.stderr, '')
        self.assertEqual(repeat_agent.stdout, first_stdout)
        self.assert_session_unchanged(before_bytes, before_mode)
        self.assert_read_only_calls(
            [AGENT_PATH, OPERATOR_PATH, AGENT_PATH])

    def test_second_command_401_keeps_first_human_output_intact(self):
        self.write_session()
        before_bytes = self.session_path.read_bytes()
        before_mode = stat.S_IMODE(self.session_path.stat().st_mode)
        self.mock.operator_mode = '401'

        first_agent = self.run_cli('agent-summary')
        self.assertEqual(first_agent.returncode, 0, first_agent.stderr)
        self.assertEqual(first_agent.stderr, '')
        self.assert_secret_free(first_agent.stdout)
        self.assertIn(
            f'Synthetic agent summary for tenant {TENANT}', first_agent.stdout)
        first_stdout = first_agent.stdout

        failed_operator = self.run_cli('operator-summary')
        self.assertEqual(failed_operator.returncode, 4, failed_operator.stderr)
        self.assertEqual(failed_operator.stdout, '')
        self.assert_secret_free(failed_operator.stdout + failed_operator.stderr)
        self.assertEqual(
            failed_operator.stderr,
            f'error: {SECRET_SIGNIN_ERROR}\n')
        repeat_agent = self.run_cli('agent-summary')
        self.assertEqual(repeat_agent.returncode, 0, repeat_agent.stderr)
        self.assertEqual(repeat_agent.stderr, '')
        self.assertEqual(repeat_agent.stdout, first_stdout)
        self.assert_session_unchanged(before_bytes, before_mode)
        self.assert_read_only_calls(
            [AGENT_PATH, OPERATOR_PATH, AGENT_PATH])


if __name__ == '__main__':
    unittest.main()

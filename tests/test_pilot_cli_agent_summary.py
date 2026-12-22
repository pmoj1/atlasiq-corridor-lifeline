"""A522 synthetic/mock HTTP gate for the CLI ``agent-summary`` command.

The A517 route ``GET /api/pilot/agents`` returns the tenant-scoped read-only
agent summary shape. This file proves the stdlib-only CLI calls that route as
an authenticated HTTP GET following the existing ``Client.json_request``
base-url/session/error conventions: deterministic JSON/human output with
per-agent counts/status and modelled/synthetic labels preserved, fixed
secret-free auth/server errors, no mutation and no network beyond a synthetic
loopback mock server. No live backend/frontend/network/provider calls.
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
TENANT = 'ten_a522_synthetic'
EMAIL = 'a522.synthetic@example.invalid'
SESSION_COOKIE = 'synthetic-a522-session-cookie-value'
PASSWORD_MARKER = 'synthetic-a522-password-not-used'
ENV_SECRET_MARKER = 'A522-SYNTHETIC-ENV-SECRET-MARKER'
REQUEST_ID = 'a5220000000000000000000000000000'
AGENT_ORDER = [
    'signal_watcher', 'access_agent', 'decision_briefs',
    'closure_predictor', 'supplier_chaser',
]
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
NOTICE = (
    'Read-only synthetic agent summary for one tenant; modelled and measured '
    'labels are caller-supplied and preserved; NOT YET READY FOR PILOTS.'
)
LABEL_NOTICE = 'Modelled and measured labels are preserved exactly from the source agents.'


def make_summary():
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
        'notice': NOTICE,
        'label_notice': LABEL_NOTICE,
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


SUMMARY = make_summary()


class MockSummaryHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMockA522'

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
        if urlsplit(self.path).path != '/api/pilot/agents':
            return self._send_json(404, {
                'error': 'Not found', 'request_id': REQUEST_ID})
        if self.headers.get('Cookie') != f'atlasiq_pilot_session={SESSION_COOKIE}':
            return self._send_json(401, {
                'error': 'Sign in with a pilot account to continue.',
                'request_id': REQUEST_ID})
        return self._send_json(200, copy.deepcopy(self.mock.summary))

    def do_POST(self):
        self._record('POST')
        self.mock.write_attempts += 1
        return self._send_json(405, {
            'error': 'Not found', 'request_id': REQUEST_ID})


class MockSummaryServer:
    def __init__(self, *, mode='ok', summary=None):
        self.mode = mode
        self.summary = copy.deepcopy(summary or SUMMARY)
        self.calls = []
        self.write_attempts = 0
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MockSummaryHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliAgentSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a522-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.mock = MockSummaryServer()
        self.addCleanup(self.mock.close)

    def write_session(self, *, base_url=None, cookie=SESSION_COOKIE):
        payload = {
            'base_url': base_url or self.mock.base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': cookie,
            'principal': {
                'tenant_id': TENANT, 'email': EMAIL, 'role': 'admin'},
            'saved_at': '2026-12-22T18:00:00+00:00',
        }
        self.session_path.write_text(json.dumps(payload), encoding='utf-8')
        os.chmod(self.session_path, 0o600)

    def env_for(self, base_url=None, *, session_path=None):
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
            'ATLASIQ_SESSION_FILE': str(session_path or self.session_path),
        }

    def run_cli(self, *args, input_text=None, base_url=None,
                session_path=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=self.env_for(base_url, session_path=session_path),
            cwd=str(REPO), timeout=30)

    def assert_secret_free(self, text):
        for marker in (
                SESSION_COOKIE, PASSWORD_MARKER, ENV_SECRET_MARKER,
                *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def test_help_lists_agent_summary_without_network(self):
        result = self.run_cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('agent-summary', result.stdout)
        self.assertIn('synthetic agent summary', result.stdout.lower())
        sub_help = self.run_cli('agent-summary', '--help')
        self.assertEqual(sub_help.returncode, 0, sub_help.stderr)
        self.assertEqual(sub_help.stderr, '')
        self.assertIn('usage: atlasiq agent-summary', sub_help.stdout)
        self.assertEqual(self.mock.calls, [])
        self.assert_secret_free(result.stdout + sub_help.stdout)

    def test_authenticated_json_and_human_outputs_are_deterministic(self):
        self.write_session()
        session_before = self.session_path.read_bytes()
        json_result = self.run_cli('agent-summary', '--json')
        self.assertEqual(json_result.returncode, 0, json_result.stderr)
        self.assertEqual(json_result.stderr, '')
        self.assert_secret_free(json_result.stdout + json_result.stderr)
        self.assertEqual(json.loads(json_result.stdout), SUMMARY)
        self.assertEqual(len(self.mock.calls), 1)
        call = self.mock.calls[0]
        self.assertEqual(call['method'], 'GET')
        self.assertEqual(call['path'], '/api/pilot/agents')
        self.assertEqual(
            call['cookie'], f'atlasiq_pilot_session={SESSION_COOKIE}')
        self.assertIsNone(call['csrf'])
        self.assertIsNone(call['origin'])
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

        human_first = self.run_cli('agent-summary')
        human_second = self.run_cli('agent-summary')
        self.assertEqual(human_first.returncode, 0, human_first.stderr)
        self.assertEqual(human_second.returncode, 0, human_second.stderr)
        self.assertEqual(human_first.stderr, '')
        self.assertEqual(human_second.stderr, '')
        self.assert_secret_free(human_first.stdout + human_second.stdout)
        self.assertEqual(human_first.stdout, human_second.stdout)
        text = human_first.stdout
        self.assertIn(f'Synthetic agent summary for tenant {TENANT}', text)
        for flag in (
                'read_only=True', 'mutation_performed=False',
                'network_used=False', 'llm_used=False', 'external_calls=0',
                'synthetic_only=True', 'labels_preserved=True',
                'not_yet_ready_for_pilots=True'):
            self.assertIn(flag, text)
        for name in AGENT_ORDER:
            section = SUMMARY['agents'][name]
            expected_counts = json.dumps(
                section['counts'], sort_keys=True, separators=(',', ':'),
                ensure_ascii=False)
            expected_labels = json.dumps(
                section['labels'], sort_keys=True, separators=(',', ':'),
                ensure_ascii=False)
            self.assertIn(
                f"{name}: status=ok data_state={section['data_state']} "
                f"counts={expected_counts}", text)
            self.assertIn(f'{name}.labels: {expected_labels}', text)
        expected_top_labels = json.dumps(
            SUMMARY['labels'], sort_keys=True, separators=(',', ':'),
            ensure_ascii=False)
        self.assertIn(f'labels: {expected_top_labels}', text)
        self.assertIn(f'notice: {NOTICE}', text)
        self.assertIn(f'label_notice: {LABEL_NOTICE}', text)
        self.assertEqual(len(self.mock.calls), 3)
        self.assertTrue(all(call['method'] == 'GET' for call in self.mock.calls))
        self.assertTrue(all(
            call['path'] == '/api/pilot/agents' for call in self.mock.calls))
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

    def test_missing_session_unauthenticated_fixed_error_no_network(self):
        json_result = self.run_cli('agent-summary', '--json')
        self.assertEqual(json_result.returncode, 4, json_result.stderr)
        self.assertEqual(json_result.stdout, '')
        self.assert_secret_free(json_result.stdout + json_result.stderr)
        payload = json.loads(json_result.stderr)
        self.assertEqual(set(payload), {'error', 'exit_code'})
        self.assertEqual(payload['exit_code'], 4)
        self.assertTrue(payload['error'].startswith('Not signed in'))
        self.assertNotIn(str(self.session_path), json_result.stderr)
        self.assertEqual(self.mock.calls, [])
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertFalse(self.session_path.exists())

        human_result = self.run_cli('agent-summary')
        self.assertEqual(human_result.returncode, 4, human_result.stderr)
        self.assertEqual(human_result.stdout, '')
        self.assert_secret_free(human_result.stderr)
        self.assertIn('error: Not signed in', human_result.stderr)
        self.assertEqual(self.mock.calls, [])

    def test_server_auth_and_storage_errors_are_fixed_secret_free(self):
        self.write_session()
        session_before = self.session_path.read_bytes()
        self.mock.mode = '401'
        unauthorized = self.run_cli('agent-summary', '--json')
        self.assertEqual(unauthorized.returncode, 4, unauthorized.stderr)
        self.assertEqual(unauthorized.stdout, '')
        self.assert_secret_free(unauthorized.stdout + unauthorized.stderr)
        payload = json.loads(unauthorized.stderr)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertEqual(payload['exit_code'], 4)
        self.assertEqual(payload['status'], 401)
        self.assertEqual(payload['request_id'], REQUEST_ID)
        self.assertEqual(len(self.mock.calls), 1)
        self.assertEqual(self.mock.calls[0]['method'], 'GET')
        self.assertEqual(self.mock.calls[0]['path'], '/api/pilot/agents')
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

        self.mock.calls.clear()
        self.mock.mode = '503'
        storage_json = self.run_cli('agent-summary', '--json')
        self.assertEqual(storage_json.returncode, 6, storage_json.stderr)
        self.assertEqual(storage_json.stdout, '')
        self.assert_secret_free(storage_json.stdout + storage_json.stderr)
        storage_payload = json.loads(storage_json.stderr)
        self.assertEqual(storage_payload['error'], 'Storage unavailable')
        self.assertEqual(storage_payload['exit_code'], 6)
        self.assertEqual(storage_payload['status'], 503)
        self.assertEqual(storage_payload['request_id'], REQUEST_ID)
        self.assertEqual(len(self.mock.calls), 1)

        self.mock.calls.clear()
        storage_human = self.run_cli('agent-summary')
        self.assertEqual(storage_human.returncode, 6, storage_human.stderr)
        self.assertEqual(storage_human.stdout, '')
        self.assert_secret_free(storage_human.stderr)
        self.assertEqual(storage_human.stderr, 'error: Storage unavailable\n')
        self.assertEqual(len(self.mock.calls), 1)
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)
        self.assertEqual(
            stat.S_IMODE(self.session_path.stat().st_mode), 0o600)


if __name__ == '__main__':
    unittest.main()

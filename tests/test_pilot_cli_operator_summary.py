"""A531 synthetic/mock HTTP gate for the CLI ``operator-summary`` command.

The A528 route ``GET /api/pilot/operator-summary`` returns the tenant-scoped
read-only operator summary shape. This file proves the stdlib-only CLI calls
that route as an authenticated HTTP GET mirroring the A522 ``agent-summary``
pattern: deterministic JSON/human output with tenant-scoped section counts/
status and modelled/synthetic labels preserved, fixed secret-free auth/server
errors, no mutation and no network beyond a synthetic loopback mock server.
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
TENANT = 'ten_a531_synthetic'
EMAIL = 'a531.synthetic@example.invalid'
SESSION_COOKIE = 'synthetic-a531-session-cookie-value'
PASSWORD_MARKER = 'synthetic-a531-password-not-used'
ENV_SECRET_MARKER = 'A531-SYNTHETIC-ENV-SECRET-MARKER'
REQUEST_ID = 'a5310000000000000000000000000000'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
NOTICE = (
    'Read-only synthetic operator summary for one tenant; modelled and '
    'synthetic labels are caller-supplied and preserved; NOT YET READY FOR '
    'PILOTS.'
)
SECTION_ORDER = ['agents', 'health', 'audit_integrity']
LABELS = ['synthetic_only', 'modelled', 'read_only']


def make_operator_summary():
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
                'summary': {
                    'tenant_id': TENANT,
                    'counts': {
                        'total_tracked_records': 17,
                        'total_audit_events': 23,
                    },
                    'labels': {
                        'preserved': True,
                        'modelled_and_measured_separated': True,
                        'modelled_labels': ['modelled sample label'],
                        'synthetic_labels': ['synthetic caller-supplied sample'],
                    },
                    'notice': 'Synthetic agent section labels only.',
                },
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
        'notice': NOTICE,
    }


SUMMARY = make_operator_summary()


class MockOperatorSummaryHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMockA531'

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
        if urlsplit(self.path).path != '/api/pilot/operator-summary':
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


class MockOperatorSummaryServer:
    def __init__(self, *, mode='ok', summary=None):
        self.mode = mode
        self.summary = copy.deepcopy(summary or SUMMARY)
        self.calls = []
        self.write_attempts = 0
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MockOperatorSummaryHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliOperatorSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a531-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.mock = MockOperatorSummaryServer()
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

    def test_help_lists_operator_summary_without_network(self):
        result = self.run_cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('operator-summary', result.stdout)
        self.assertIn('synthetic operator summary', result.stdout.lower())
        sub_help = self.run_cli('operator-summary', '--help')
        self.assertEqual(sub_help.returncode, 0, sub_help.stderr)
        self.assertEqual(sub_help.stderr, '')
        self.assertIn('usage: atlasiq operator-summary', sub_help.stdout)
        self.assertEqual(self.mock.calls, [])
        self.assert_secret_free(result.stdout + sub_help.stdout)

    def test_authenticated_json_and_human_outputs_are_deterministic(self):
        self.write_session()
        session_before = self.session_path.read_bytes()
        json_result = self.run_cli('operator-summary', '--json')
        self.assertEqual(json_result.returncode, 0, json_result.stderr)
        self.assertEqual(json_result.stderr, '')
        self.assert_secret_free(json_result.stdout + json_result.stderr)
        self.assertEqual(json.loads(json_result.stdout), SUMMARY)
        self.assertEqual(len(self.mock.calls), 1)
        call = self.mock.calls[0]
        self.assertEqual(call['method'], 'GET')
        self.assertEqual(call['path'], '/api/pilot/operator-summary')
        self.assertEqual(
            call['cookie'], f'atlasiq_pilot_session={SESSION_COOKIE}')
        self.assertIsNone(call['csrf'])
        self.assertIsNone(call['origin'])
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

        human_first = self.run_cli('operator-summary')
        human_second = self.run_cli('operator-summary')
        self.assertEqual(human_first.returncode, 0, human_first.stderr)
        self.assertEqual(human_second.returncode, 0, human_second.stderr)
        self.assertEqual(human_first.stderr, '')
        self.assertEqual(human_second.stderr, '')
        self.assert_secret_free(human_first.stdout + human_second.stdout)
        self.assertEqual(human_first.stdout, human_second.stdout)
        text = human_first.stdout
        self.assertIn(f'Synthetic operator summary for tenant {TENANT}', text)
        for flag in (
                'read_only=True', 'mutation_performed=False',
                'network_used=False', 'llm_used=False', 'external_calls=0',
                'synthetic_only=True', 'modelled_labels_preserved=True',
                'pilot_ready=False', 'not_yet_ready_for_pilots=True',
                'scope=tenant', 'overall_status=degraded'):
            self.assertIn(flag, text)
        self.assertIn(
            'labels: ' + json.dumps(
                SUMMARY['labels'], sort_keys=True, separators=(',', ':')),
            text)
        self.assertIn(
            'counts: ' + json.dumps(
                SUMMARY['counts'], sort_keys=True, separators=(',', ':')),
            text)
        for name in SECTION_ORDER:
            section = SUMMARY['sections'][name]
            self.assertIn(
                f'{name}: status={section["status"]} available='
                f'{section["available"]}', text)
            self.assertIn(
                f'{name}.labels: ' + json.dumps(
                    section['labels'], sort_keys=True, separators=(',', ':')),
                text)
            nested = section['summary']
            nested_counts = nested.get('counts', nested.get('aggregate'))
            if isinstance(nested_counts, dict):
                self.assertIn(
                    f'{name}.summary.counts: ' + json.dumps(
                        nested_counts, sort_keys=True, separators=(',', ':')),
                    text)
            if isinstance(nested.get('labels'), dict):
                self.assertIn(
                    f'{name}.summary.labels: ' + json.dumps(
                        nested['labels'], sort_keys=True,
                        separators=(',', ':')),
                    text)
        self.assertIn(
            f'health.summary.overall_status: '
            f'{SUMMARY["sections"]["health"]["summary"]["overall_status"]}',
            text)
        self.assertIn(f'notice: {NOTICE}', text)
        self.assertEqual(len(self.mock.calls), 3)
        self.assertTrue(all(call['method'] == 'GET' for call in self.mock.calls))
        self.assertTrue(all(
            call['path'] == '/api/pilot/operator-summary'
            for call in self.mock.calls))
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

    def test_missing_session_unauthenticated_fixed_error_no_network(self):
        json_result = self.run_cli('operator-summary', '--json')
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

        human_result = self.run_cli('operator-summary')
        self.assertEqual(human_result.returncode, 4, human_result.stderr)
        self.assertEqual(human_result.stdout, '')
        self.assert_secret_free(human_result.stderr)
        self.assertIn('error: Not signed in', human_result.stderr)
        self.assertEqual(self.mock.calls, [])

    def test_server_auth_and_storage_errors_are_fixed_secret_free(self):
        self.write_session()
        session_before = self.session_path.read_bytes()
        self.mock.mode = '401'
        unauthorized = self.run_cli('operator-summary', '--json')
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
        self.assertEqual(self.mock.calls[0]['path'],
                         '/api/pilot/operator-summary')
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.session_path.read_bytes(), session_before)

        self.mock.calls.clear()
        self.mock.mode = '503'
        storage_json = self.run_cli('operator-summary', '--json')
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
        storage_human = self.run_cli('operator-summary')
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

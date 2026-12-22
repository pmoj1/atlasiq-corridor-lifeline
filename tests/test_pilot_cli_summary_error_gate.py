"""A562 CLI summary error-path gate for ``agent-summary`` / ``operator-summary``.

Audit read-only before adding this NEW tests-only file (``scripts/atlasiq`` was
NOT edited; no production, frontend, docs, existing-test or sibling changes):

- ``cmd_agent_summary`` and ``cmd_operator_summary`` create
  ``Client(base_url_from_env())``, call ``client.json_request('GET', <route>,
  auth=True)`` for ``/api/pilot/agents`` / ``/api/pilot/operator-summary`` and
  emit the payload. Requests are GET-only with the session cookie and no CSRF
  or Origin header.
- Existing coverage audited read-only to avoid duplication: A522
  ``test_pilot_cli_agent_summary.py`` and A531
  ``test_pilot_cli_operator_summary.py`` (success/help/missing-session/401/503),
  A536 ``test_pilot_cli_operator_packet_contract_gate.py`` (packet labels and
  401/404/503 shapes), A540 ``test_pilot_cli_summary_e2e_gate.py`` (real-route
  e2e plus invalid-json-200, malformed-401 and unreachable), A553
  ``test_pilot_cli_exit_code_contract_gate.py`` (exit-code matrix). This gate
  adds the full error-path matrix for both commands in JSON and human modes:
  unreachable (exit 3), non-JSON and malformed-JSON 200 bodies (exit 6),
  non-JSON 401/403/404/500 bodies (fixed HTTP fallback), malformed JSON error
  envelopes, and JSON error status envelopes with unknown fields dropped.
  No CLI edits were made; every output asserted below was checked empirically
  against the current ``scripts/atlasiq`` before writing the assertions.

Actual CLI behavior asserted below (assert only actual behavior):
- Unreachable loopback server: exit 3, fixed template ``Cannot reach AtlasIQ
  server at {base_url}: {os_reason}``; no session cookie/principal/env/stack.
- 2xx non-JSON, empty, invalid UTF-8 or malformed JSON body: exit 6 fixed
  ``AtlasIQ returned an invalid JSON response.``; raw body not echoed.
- HTTPError with non-JSON/malformed-JSON error body: fixed ``Server returned
  HTTP {status}.``; exit 4 for 401/403, 5 for 404, 6 for 500; raw body not
  echoed; ``status`` echoed in JSON error envelope.
- HTTPError with valid JSON error envelope: trimmed server ``error`` string is
  passed through, and only allowlisted details (``errors``, ``row_errors``,
  ``detail``, ``request_id``) are forwarded; unknown server fields are dropped;
  exit codes are non-zero; no local session cookie/tenant/email/password/env
  or stack markers appear; only one GET to the expected route, zero writes and
  the 0600 session file/repo tree are unchanged.

Documented mismatches (asserted as actual behavior; CLI NOT edited because this
lane is tests-only and the assignment says to document mismatches honestly):
1. Valid JSON 200 responses with the wrong summary shape are NOT schema
   validated: ``--json`` echoes the payload verbatim and human mode prints a
   fixed unavailable line or ``None`` flag fields, exiting 0. Not fail-closed.
2. Server-supplied JSON error ``error``/allowlisted detail text is forwarded
   verbatim; the CLI does not sanitize arbitrary server error strings. Local
   session credentials/tenant are never written into the error output, but a
   poisoned server error string/detail would be echoed (synthetic marker shown
   in the documented-mismatch test). Backend fixed error strings stay safe.

Synthetic loopback mock HTTP server, disposable temp SSD sessions/subprocess
CLI only; no real accounts/customers/emails/secrets, no live network, provider
or LLM calls, deployment, package installs, spending, email or buyer contact
(outreach PAUSED since Jaydeane 2026-12-21 02:08 AWST). **NOT YET READY FOR
PILOTS** retained.
"""
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
COMMANDS = ('agent-summary', 'operator-summary')
EXPECTED_PATHS = {
    'agent-summary': '/api/pilot/agents',
    'operator-summary': '/api/pilot/operator-summary',
}
UNAVAILABLE_LINES = {
    'agent-summary': 'Synthetic agent summary unavailable.',
    'operator-summary': 'Synthetic operator summary unavailable.',
}
LOCAL_TENANT = 'ten_a562_synthetic_alpha'
LOCAL_EMAIL = 'a562.synthetic.alpha@example.invalid'
LOCAL_COOKIE = 'synthetic-a562-session-cookie-marker'
PASSWORD_MARKER = 'synthetic-a562-password-not-used'
ENV_SECRET_MARKER = 'A562-SYNTHETIC-ENV-SECRET-MARKER'
SERVER_BODY_MARKER = 'SYNTHETIC-A562-SERVER-BODY-MARKER'
PAYLOAD_MARKER = 'SYNTHETIC-A562-PAYLOAD-MARKER'
POISON_MARKER = 'SYNTHETIC-A562-POISON-ERROR-MARKER'
REQUEST_ID = 'a562' + '0' * 28
NOT_JSON_ERROR = 'AtlasIQ returned an invalid JSON response.'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
SESSION_COOKIE_NAME = 'atlasiq_pilot_session'


def json_bytes(payload):
    return json.dumps(payload, sort_keys=True).encode('utf-8')


def closed_loopback_url():
    probe = socket.socket()
    try:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    finally:
        probe.close()
    return f'http://127.0.0.1:{port}'


class MockSummaryHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQMockA562'

    def log_message(self, fmt, *args):
        return

    @property
    def mock(self):
        return self.server.mock

    def _record(self):
        self.mock.calls.append({
            'method': self.command,
            'path': self.path,
            'cookie': self.headers.get('Cookie') or '',
            'csrf': self.headers.get('X-AtlasIQ-Token'),
            'origin': self.headers.get('Origin'),
        })

    def _send(self, status, raw, content_type):
        if isinstance(raw, str):
            raw = raw.encode('utf-8')
        raw = bytes(raw)
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._record()
        status, raw, content_type = self.mock.response
        self._send(status, raw, content_type)

    def _write(self):
        self._record()
        self.mock.write_attempts += 1
        self._send(
            405, json_bytes({'error': 'Synthetic method not allowed'}),
            'application/json')

    def do_POST(self):
        self._write()

    def do_PUT(self):
        self._write()

    def do_PATCH(self):
        self._write()

    def do_DELETE(self):
        self._write()


class MockSummaryServer:
    def __init__(self):
        self.response = (200, b'{}', 'application/json')
        self.calls = []
        self.write_attempts = 0
        self.httpd = ThreadingHTTPServer(
            ('127.0.0.1', 0), MockSummaryHandler)
        self.httpd.mock = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def set_response(self, status, raw, content_type='application/json'):
        self.response = (int(status), raw, content_type)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class CliSummaryErrorGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a562-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.mock = MockSummaryServer()
        self.addCleanup(self.mock.close)

    def write_session(self, base_url=None):
        payload = {
            'base_url': base_url or self.mock.base_url,
            'cookie_name': SESSION_COOKIE_NAME,
            'session_cookie': LOCAL_COOKIE,
            'principal': {
                'tenant_id': LOCAL_TENANT,
                'email': LOCAL_EMAIL,
                'role': 'admin',
            },
            'saved_at': '2026-12-23T04:30:00+00:00',
        }
        self.session_path.write_text(json.dumps(payload), encoding='utf-8')
        os.chmod(self.session_path, 0o600)
        return self.session_path

    def env_for(self, base_url=None, session_path=None):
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

    def run_cli(self, command, *args, base_url=None, session_path=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), command, *args],
            text=True, capture_output=True,
            env=self.env_for(base_url, session_path=session_path),
            cwd=str(REPO), timeout=30)

    def snapshot_file(self, path):
        info = path.stat()
        return path.read_bytes(), stat.S_IMODE(info.st_mode)

    def tree_snapshot(self):
        snapshot = {}
        for path in sorted(self.root.rglob('*')):
            rel = str(path.relative_to(self.root))
            mode = stat.S_IMODE(path.stat().st_mode)
            if path.is_dir():
                snapshot[rel] = ('dir', mode)
            elif path.is_file():
                snapshot[rel] = (
                    'file', mode,
                    hashlib.sha256(path.read_bytes()).hexdigest())
            else:
                snapshot[rel] = ('other', mode)
        return snapshot

    def assert_local_secret_free(self, result, extra=()):
        blob = result.stdout + result.stderr
        markers = (
            LOCAL_COOKIE, LOCAL_TENANT, LOCAL_EMAIL, PASSWORD_MARKER,
            ENV_SECRET_MARKER, str(self.session_path), *STACK_MARKERS,
            *extra)
        for marker in markers:
            self.assertNotIn(marker, blob)

    def assert_json_error(self, result, exit_code, *,
                          expected_keys, error=None, status=None):
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.returncode, exit_code, result.stderr)
        self.assertEqual(result.stderr.count('\n'), 1, result.stderr)
        self.assertTrue(result.stderr.endswith('\n'))
        payload = json.loads(result.stderr)
        self.assertEqual(set(payload), set(expected_keys))
        self.assertEqual(payload['exit_code'], exit_code)
        if error is not None:
            self.assertEqual(payload['error'], error)
        if status is not None:
            self.assertEqual(payload['status'], status)
        return payload

    def assert_single_get(self, command):
        self.assertEqual(self.mock.calls, [{
            'method': 'GET',
            'path': EXPECTED_PATHS[command],
            'cookie': f'{SESSION_COOKIE_NAME}={LOCAL_COOKIE}',
            'csrf': None,
            'origin': None,
        }])
        self.assertEqual(self.mock.write_attempts, 0)

    def test_unreachable_server_fails_closed_both_commands_no_mutation(self):
        dead_base = closed_loopback_url()
        self.write_session(base_url=dead_base)
        before_tree = self.tree_snapshot()
        session_before = self.snapshot_file(self.session_path)
        expected_prefix = f'Cannot reach AtlasIQ server at {dead_base}: '

        for command in COMMANDS:
            with self.subTest(command=command, mode='json'):
                result = self.run_cli(command, '--json', base_url=dead_base)
                payload = self.assert_json_error(
                    result, 3, expected_keys={'error', 'exit_code'})
                self.assertTrue(payload['error'].startswith(expected_prefix),
                                payload['error'])
                self.assertGreater(len(payload['error']), len(expected_prefix))
                self.assertNotIn('\n', payload['error'])
                self.assert_local_secret_free(result)
            with self.subTest(command=command, mode='human'):
                result = self.run_cli(command, base_url=dead_base)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(result.stderr.count('\n'), 1, result.stderr)
                self.assertTrue(result.stderr.startswith(
                    'error: ' + expected_prefix), result.stderr)
                self.assertGreater(len(result.stderr), len(expected_prefix) + 8)
                self.assert_local_secret_free(result)

        self.assertEqual(self.mock.calls, [])
        self.assertEqual(self.mock.write_attempts, 0)
        self.assertEqual(self.tree_snapshot(), before_tree)
        self.assertEqual(self.snapshot_file(self.session_path), session_before)
        self.assertEqual(stat.S_IMODE(self.session_path.stat().st_mode), 0o600)

    def test_non_json_and_malformed_error_bodies_fail_closed_fixed_secret_free(self):
        self.write_session()
        before_tree = self.tree_snapshot()
        session_before = self.snapshot_file(self.session_path)
        server_marker = SERVER_BODY_MARKER.encode('utf-8')
        raw_html = b'<html><body>' + server_marker + b'</body></html>'
        raw_invalid_utf8 = b'\xff\xfe' + server_marker
        raw_truncated = b'{"broken": "' + server_marker
        success_body_cases = (
            ('html-200', raw_html, 'text/html'),
            ('empty-200', b'', 'application/json'),
            ('invalid-utf8-200', raw_invalid_utf8, 'application/octet-stream'),
            ('truncated-200', raw_truncated, 'application/json'),
        )
        non_json_error_cases = (
            (401, 4, 'text/html', raw_html),
            (403, 4, 'application/octet-stream', raw_invalid_utf8),
            (404, 5, 'text/plain', b'Not found ' + server_marker),
            (500, 6, 'text/html', raw_html),
        )
        malformed_error_cases = (
            ('array-body', b'[]'),
            ('non-string-error', b'{"error": 123}'),
            ('blank-error', b'{"error": "   "}'),
            ('nested-error', json_bytes(
                {'error': {'nested': SERVER_BODY_MARKER}})),
        )

        for command in COMMANDS:
            for label, raw, content_type in success_body_cases:
                with self.subTest(command=command, case=label, mode='json'):
                    self.mock.calls.clear()
                    self.mock.set_response(200, raw, content_type)
                    result = self.run_cli(command, '--json')
                    self.assert_json_error(
                        result, 6, expected_keys={'error', 'exit_code'},
                        error=NOT_JSON_ERROR)
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)
            with self.subTest(command=command, case='html-200', mode='human'):
                self.mock.calls.clear()
                self.mock.set_response(200, raw_html, 'text/html')
                result = self.run_cli(command)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.returncode, 6, result.stderr)
                self.assertEqual(
                    result.stderr, f'error: {NOT_JSON_ERROR}\n')
                self.assert_local_secret_free(
                    result, extra=(SERVER_BODY_MARKER,))
                self.assert_single_get(command)

            for status, exit_code, content_type, raw in non_json_error_cases:
                expected_error = f'Server returned HTTP {status}.'
                with self.subTest(command=command, case=f'html-{status}',
                                  mode='json'):
                    self.mock.calls.clear()
                    self.mock.set_response(status, raw, content_type)
                    result = self.run_cli(command, '--json')
                    self.assert_json_error(
                        result, exit_code,
                        expected_keys={'error', 'exit_code', 'status'},
                        error=expected_error, status=status)
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)
                with self.subTest(command=command, case=f'html-{status}',
                                  mode='human'):
                    self.mock.calls.clear()
                    self.mock.set_response(status, raw, content_type)
                    result = self.run_cli(command)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.returncode, exit_code,
                                     result.stderr)
                    self.assertEqual(
                        result.stderr, f'error: {expected_error}\n')
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)

            for label, raw in malformed_error_cases:
                with self.subTest(command=command, case=label, mode='json'):
                    self.mock.calls.clear()
                    self.mock.set_response(500, raw, 'application/json')
                    result = self.run_cli(command, '--json')
                    self.assert_json_error(
                        result, 6,
                        expected_keys={'error', 'exit_code', 'status'},
                        error='Server returned HTTP 500.', status=500)
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)

        self.assertEqual(self.tree_snapshot(), before_tree)
        self.assertEqual(self.snapshot_file(self.session_path), session_before)

    def test_http_json_error_status_matrix_nonzero_and_unknown_fields_dropped(self):
        self.write_session()
        before_tree = self.tree_snapshot()
        session_before = self.snapshot_file(self.session_path)
        matrix = (
            (401, 4, 'Sign in with a pilot account to continue.'),
            (403, 4, 'Forbidden'),
            (404, 5, 'Not found'),
            (500, 6, 'Internal server error'),
        )
        for command in COMMANDS:
            for status, exit_code, message in matrix:
                body = {
                    'error': message,
                    'request_id': REQUEST_ID,
                    'session_cookie': LOCAL_COOKIE,
                    'tenant_id': LOCAL_TENANT,
                    'extra_detail': SERVER_BODY_MARKER,
                    'traceback': SERVER_BODY_MARKER,
                }
                self.mock.set_response(
                    status, json_bytes(body), 'application/json')
                with self.subTest(command=command, status=status, mode='json'):
                    self.mock.calls.clear()
                    result = self.run_cli(command, '--json')
                    payload = self.assert_json_error(
                        result, exit_code,
                        expected_keys={
                            'error', 'exit_code', 'status', 'request_id'},
                        error=message, status=status)
                    self.assertEqual(payload['request_id'], REQUEST_ID)
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)
                with self.subTest(command=command, status=status, mode='human'):
                    self.mock.calls.clear()
                    result = self.run_cli(command)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.returncode, exit_code,
                                     result.stderr)
                    self.assertEqual(result.stderr, f'error: {message}\n')
                    self.assert_local_secret_free(
                        result, extra=(SERVER_BODY_MARKER,))
                    self.assert_single_get(command)

        self.assertEqual(self.tree_snapshot(), before_tree)
        self.assertEqual(self.snapshot_file(self.session_path), session_before)

    def test_valid_json_wrong_shape_200_payload_exits_zero_documented_mismatch(self):
        # Documented mismatch: valid JSON 200 payloads are not schema-checked.
        # --json echoes them verbatim (exit 0) and human mode prints a fixed
        # unavailable line or None-field summary (exit 0). Asserted as actual.
        self.write_session()
        before_tree = self.tree_snapshot()
        session_before = self.snapshot_file(self.session_path)
        wrong_payloads = (
            ('null', json_bytes(None)),
            ('list', json_bytes([{'unexpected': PAYLOAD_MARKER}])),
            ('string', json_bytes(PAYLOAD_MARKER)),
            ('unexpected-dict', json_bytes({'unexpected': PAYLOAD_MARKER})),
        )
        for command in COMMANDS:
            for label, raw in wrong_payloads:
                with self.subTest(command=command, case=label, mode='json'):
                    self.mock.calls.clear()
                    self.mock.set_response(200, raw, 'application/json')
                    result = self.run_cli(command, '--json')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, '')
                    self.assertNotEqual(result.stdout.strip(), '')
                    self.assertEqual(
                        json.loads(result.stdout),
                        json.loads(raw.decode('utf-8')))
                    self.assert_local_secret_free(result)
                    self.assert_single_get(command)
                with self.subTest(command=command, case=label, mode='human'):
                    self.mock.calls.clear()
                    self.mock.set_response(200, raw, 'application/json')
                    result = self.run_cli(command)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, '')
                    if label == 'unexpected-dict':
                        noun = ('agent' if command == 'agent-summary'
                                else 'operator')
                        self.assertIn(
                            f'Synthetic {noun} summary for tenant None\n',
                            result.stdout)
                        self.assertIn(
                            'flags: read_only=None mutation_performed=None ',
                            result.stdout)
                        if command == 'agent-summary':
                            self.assertIn(
                                'agents: count=0 order=\n', result.stdout)
                    else:
                        self.assertEqual(
                            result.stdout,
                            UNAVAILABLE_LINES[command] + '\n')
                    self.assert_local_secret_free(result)
                    self.assert_single_get(command)

        self.assertEqual(self.tree_snapshot(), before_tree)
        self.assertEqual(self.snapshot_file(self.session_path), session_before)

    def test_poisoned_server_error_text_forwarded_verbatim_documented_mismatch(self):
        # Documented mismatch: JSON HTTP error strings/details are server-
        # supplied pass-through (allowlisted error/errors/row_errors/detail/
        # request_id), not locally sanitized fixed constants. Unknown server
        # fields (including local cookie/tenant markers) are dropped and local
        # session credentials are never added by the CLI. Asserted as actual.
        self.write_session()
        before_tree = self.tree_snapshot()
        session_before = self.snapshot_file(self.session_path)
        poison_body = {
            'error': f'Synthetic server error {POISON_MARKER}',
            'detail': f'Synthetic detail {POISON_MARKER}',
            'errors': [f'Synthetic item {POISON_MARKER}'],
            'row_errors': [
                {'row': 1, 'errors': [f'Synthetic row {POISON_MARKER}']}],
            'request_id': REQUEST_ID,
            'tenant_id': LOCAL_TENANT,
            'session_cookie': LOCAL_COOKIE,
        }
        self.mock.set_response(401, json_bytes(poison_body), 'application/json')
        allowed_keys = {
            'error', 'exit_code', 'status', 'detail', 'errors',
            'row_errors', 'request_id',
        }
        for command in COMMANDS:
            with self.subTest(command=command, mode='json'):
                self.mock.calls.clear()
                result = self.run_cli(command, '--json')
                payload = self.assert_json_error(
                    result, 4, expected_keys=allowed_keys,
                    error=poison_body['error'], status=401)
                self.assertEqual(payload['detail'], poison_body['detail'])
                self.assertEqual(payload['errors'], poison_body['errors'])
                self.assertEqual(
                    payload['row_errors'], poison_body['row_errors'])
                self.assertEqual(payload['request_id'], REQUEST_ID)
                self.assertIn(POISON_MARKER, result.stderr)
                self.assertNotIn(LOCAL_COOKIE, result.stderr)
                self.assertNotIn(LOCAL_TENANT, result.stderr)
                self.assertNotIn(str(self.session_path), result.stderr)
                for marker in STACK_MARKERS:
                    self.assertNotIn(marker, result.stderr)
                self.assert_single_get(command)
            with self.subTest(command=command, mode='human'):
                self.mock.calls.clear()
                result = self.run_cli(command)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.returncode, 4, result.stderr)
                expected = (
                    f'error: {poison_body["error"]}\n'
                    f'- Synthetic item {POISON_MARKER}\n'
                    f'- Row 1: Synthetic row {POISON_MARKER}\n')
                self.assertEqual(result.stderr, expected)
                self.assertNotIn(LOCAL_COOKIE, result.stderr)
                self.assertNotIn(LOCAL_TENANT, result.stderr)
                self.assertNotIn(str(self.session_path), result.stderr)
                self.assert_single_get(command)

        self.assertEqual(self.tree_snapshot(), before_tree)
        self.assertEqual(self.snapshot_file(self.session_path), session_before)


if __name__ == '__main__':
    unittest.main()

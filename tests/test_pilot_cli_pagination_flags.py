"""A101 focused proof: pilot CLI readings/audit --limit/--offset pagination flags.

Audit first: existing tests covered HTTP pagination bounds (`tests/test_a45_pilot_pagination.py`)
and CLI success/default usage (`tests/test_atlasiq_cli.py:485-518`) but
`scripts/atlasiq` only exposed `readings list --limit` and `audit` had no
pagination flags. This file proves the smallest CLI-only gap fix:

1. Defaults preserve current behaviour exactly: `readings list` omits query
   params (server default limit 100, offset 0) and `audit` omits query params
   (server default limit 200, offset 0); explicit valid flags forward exact
   `site_id`/`limit`/`offset` query params including A45 boundaries
   (limit 1..500, offset 0..100000).
2. Invalid/out-of-range/malformed flags are rejected locally as strict
   unsigned ASCII decimals matching server bounds, exit 2, clear generic
   JSON/human error with no stack/secret echo and no HTTP request sent.

Synthetic local loopback recording server + disposable temp session file only;
no real data, deployment, DNS, secrets, provider calls, package installs,
buyer contact or spending.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
SESSION_TOKEN = 'synthetic-a101-session-token'
PASSWORD = 'synthetic-a101-password'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
READINGS_PAYLOAD = {
    'items': [{'id': 'rd_synthetic_1', 'site_id': 'site-a', 'measured_at': '2026-12-20T06:00:00+08:00'}],
    'count': 1,
}
AUDIT_PAYLOAD = {
    'items': [{'at': '2026-12-20T06:00:00+08:00', 'action': 'reading_manual',
               'actor': 'synthetic-a101@example.invalid', 'entity_id': 'site-a'}],
    'auth_entries': [{'event': 'login_succeeded'}],
}


class RecordingHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQ'

    def log_message(self, *_args):
        return

    def do_GET(self):
        self.server.paths.append(self.path)
        path = urlsplit(self.path).path
        if path == '/api/pilot/readings':
            payload = READINGS_PAYLOAD
        elif path == '/api/pilot/audit':
            payload = AUDIT_PAYLOAD
        else:
            self.send_response(404)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"error":"Not found"}')
            return
        raw = json.dumps(payload).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class PilotCliPaginationFlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), RecordingHandler)
        self.server.paths = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_file = self.sessions / 'session.json'
        self.session_file.write_text(json.dumps({
            'base_url': self.base,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': SESSION_TOKEN,
            'principal': {'tenant_id': 'ten_synthetic', 'email': 'synthetic-a101@example.invalid'},
        }), encoding='utf-8')
        self.session_file.chmod(0o600)
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(self.session_file),
        }

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True, env=self.env,
            cwd=str(ROOT), timeout=45)

    def assert_no_leak(self, text):
        for secret in (SESSION_TOKEN, PASSWORD, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_forwarded(self, args, expected_path, expected_payload):
        self.server.paths.clear()
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_no_leak(result.stdout + result.stderr)
        self.assertEqual(self.server.paths, [expected_path])
        self.assertEqual(json.loads(result.stdout), expected_payload)

    def test_readings_list_and_audit_flags_forward_and_defaults_omit_query(self):
        # Existing default invocations must send no limit/offset query params.
        self.assert_forwarded(
            ('readings', 'list', '--json'), '/api/pilot/readings', READINGS_PAYLOAD)
        self.assert_forwarded(
            ('audit', '--json'), '/api/pilot/audit', AUDIT_PAYLOAD)

        # Valid flags forward exact params including A45 server bounds.
        self.assert_forwarded(
            ('readings', 'list', '--site', 'site-a', '--limit', '2', '--offset', '1', '--json'),
            '/api/pilot/readings?site_id=site-a&limit=2&offset=1', READINGS_PAYLOAD)
        self.assert_forwarded(
            ('readings', 'list', '--limit', '1', '--offset', '0', '--json'),
            '/api/pilot/readings?limit=1&offset=0', READINGS_PAYLOAD)
        self.assert_forwarded(
            ('readings', 'list', '--limit', '500', '--offset', '100000', '--json'),
            '/api/pilot/readings?limit=500&offset=100000', READINGS_PAYLOAD)
        self.assert_forwarded(
            ('readings', 'list', '--offset', '5', '--json'),
            '/api/pilot/readings?offset=5', READINGS_PAYLOAD)
        self.assert_forwarded(
            ('audit', '--limit', '5', '--offset', '3', '--json'),
            '/api/pilot/audit?limit=5&offset=3', AUDIT_PAYLOAD)
        self.assert_forwarded(
            ('audit', '--limit', '1', '--offset', '0', '--json'),
            '/api/pilot/audit?limit=1&offset=0', AUDIT_PAYLOAD)
        self.assert_forwarded(
            ('audit', '--limit', '500', '--offset', '100000', '--json'),
            '/api/pilot/audit?limit=500&offset=100000', AUDIT_PAYLOAD)
        self.assert_forwarded(
            ('audit', '--offset', '0', '--json'),
            '/api/pilot/audit?offset=0', AUDIT_PAYLOAD)

    def test_invalid_limit_and_offset_flags_fail_locally_clear_json_human_no_request(self):
        self.server.paths.clear()
        bad_limits = ('0', '501', '-1', '+1', ' 1', '1.5', 'abc', '1_0', '١',
                      '1000000000000', '')
        bad_offsets = ('-1', '100001', '+0', ' 0', '0.0', 'abc', '0_0', '١',
                       '1000000000000', '')
        for command in (('readings', 'list'), ('audit',)):
            for flag, values, expected in (
                    ('--limit', bad_limits, 'limit must be an integer from 1 to 500'),
                    ('--offset', bad_offsets,
                     'offset must be an integer from 0 to 100000')):
                for value in values:
                    with self.subTest(command=command, flag=flag, value=value):
                        self.server.paths.clear()
                        result = self.run_cli(*command, flag, value, '--json')
                        self.assertEqual(result.returncode, 2,
                                         (result.returncode, result.stdout, result.stderr))
                        self.assertEqual(result.stdout, '')
                        self.assertEqual(self.server.paths, [])
                        self.assert_no_leak(result.stdout + result.stderr)
                        error = json.loads(result.stderr)
                        self.assertEqual(set(error), {'error', 'exit_code'})
                        self.assertEqual(error['exit_code'], 2)
                        self.assertTrue(error['error'].endswith(expected), error['error'])

        # Human mode also fails clearly, non-zero, with no request/stack/secrets.
        for args, expected in (
                (('readings', 'list', '--limit', '0'),
                 'limit must be an integer from 1 to 500'),
                (('audit', '--offset', '100001'),
                 'offset must be an integer from 0 to 100000')):
            with self.subTest(human_command=args):
                self.server.paths.clear()
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.server.paths, [])
                self.assert_no_leak(result.stdout + result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertIn('error:', result.stderr)


if __name__ == '__main__':
    unittest.main()

"""A84 focused proof: pilot CLI auth/session error paths.

Audit first: existing A62 `tests/test_pilot_cli_error_paths.py` already proves
wrong-password login JSON/human (exit 4, generic `Invalid email or password`,
no password/token/cookie/stack echo), missing local session file, revoked
server session via logout (401 -> exit 4 generic sign-in message, no
token/password/stack), and closed-port unreachable reads/health (exit 3 generic
`Cannot reach AtlasIQ server`, no token/password/stack). A81
`tests/test_pilot_session_expiry.py` proves server/HTTP TTL expiry. Real gaps
covered here:

1. Actual TTL-expired CLI session file driven through `scripts/atlasiq`
   protected commands (not just logout-revoked 401).
2. Structurally invalid/corrupt local session files (malformed JSON, non-object
   JSON, wrong cookie name, blank token, different-server session) producing
   nonzero generic re-login errors without echoing file contents/token/password
   in JSON and human output.
3. Unreachable server during `scripts/atlasiq login --password-stdin` with a
   synthetic password sentinel (exit 3 generic error before auth, no password
   echo, no session file created).

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'r' * 32
EMAIL = 'a84-synthetic@example.invalid'
PASSWORD = 'correct-horse-A84'
SESSION_TTL = 12 * 3600
SECRET_TOKEN = 'a84-invalid-session-token-' + 's' * 16
SECRET_MARKER = 'A84-SECRET-FILE-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


class PilotCliAuthErrorTests(unittest.TestCase):
    """Real loopback pilot server + real `scripts/atlasiq` subprocesses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('A84 Synthetic Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        self.home = Path(self.tmp.name) / 'home'
        self.sessions = Path(self.tmp.name) / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def run_cli(self, *args, session_name='a84.json', input_text=None,
                base_url=None):
        env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': base_url or self.base,
            'ATLASIQ_SESSION_FILE': str(self.sessions / session_name),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_no_leak(self, text, *secrets_to_check):
        for secret in secrets_to_check:
            self.assertNotIn(secret, text)
        for secret in (PASSWORD, SECRET_TOKEN, SECRET_MARKER,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def login_cli(self, session_name='a84.json'):
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            session_name=session_name, input_text=PASSWORD + '\n')
        self.assertEqual(result.returncode, 0,
                         f'login exited {result.returncode}: {result.stderr[:300]}')
        self.assertEqual(result.stderr, '')
        path = self.sessions / session_name
        self.assertTrue(path.is_file())
        self.assertEqual(oct(path.stat().st_mode & 0o777), '0o600')
        token = json.loads(path.read_text(encoding='utf-8'))['session_cookie']
        self.assertTrue(token)
        combined = result.stdout + result.stderr
        self.assertNotIn(token, combined)
        self.assertNotIn(PASSWORD, combined)
        return token, path

    def write_session_file(self, name, content):
        path = self.sessions / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding='utf-8')
        path.chmod(0o600)
        return path

    def test_expired_session_cli_exits_nonzero_generic_no_token_or_password_leak(self):
        token, path = self.login_cli('expired.json')
        before = self.run_cli(
            'readings', 'list', '--json', session_name='expired.json')
        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertEqual(json.loads(before.stdout), {'items': [], 'count': 0})
        self.assertTrue(path.is_file())

        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now',
                          return_value=original_now() + SESSION_TTL + 60):
            json_run = self.run_cli(
                'readings', 'list', '--json', session_name='expired.json')
            self.assertEqual(json_run.returncode, 4)
            self.assertEqual(json_run.stdout, '')
            self.assert_no_leak(json_run.stdout + json_run.stderr,
                                token, PASSWORD)
            error = json.loads(json_run.stderr)
            self.assertEqual(set(error),
                             {'error', 'exit_code', 'status', 'request_id'})
            self.assertEqual(error['exit_code'], 4)
            self.assertEqual(error['status'], 401)
            self.assertEqual(error['error'],
                             'Sign in with a pilot account to continue.')
            self.assertRegex(error['request_id'], r'^[0-9a-f]{32}$')

            human = self.run_cli('export', session_name='expired.json')
            self.assertEqual(human.returncode, 4)
            self.assertEqual(human.stdout, '')
            self.assertEqual(
                human.stderr,
                'error: Sign in with a pilot account to continue.\n')
            self.assert_no_leak(human.stdout + human.stderr, token, PASSWORD)
        self.assertTrue(path.is_file(), 'rejected session must not be silently deleted')

    def test_invalid_local_session_files_cli_exit_nonzero_generic_no_secret_echo(self):
        cases = [
            ('corrupt.json',
             'not-json ' + SECRET_MARKER + ' ' + PASSWORD + ' ' + SECRET_TOKEN,
             'local session file is unreadable; run login again'),
            ('array.json', json.dumps([SECRET_TOKEN, SECRET_MARKER]),
             'local session file is invalid; run login again'),
            ('wrong_cookie.json', json.dumps({
                'base_url': self.base,
                'cookie_name': 'not_atlasiq_pilot_session',
                'session_cookie': SECRET_TOKEN,
                'principal': {'tenant_id': self.tenant},
            }), 'local session file is invalid; run login again'),
            ('blank_token.json', json.dumps({
                'base_url': self.base,
                'cookie_name': 'atlasiq_pilot_session',
                'session_cookie': '',
            }), 'local session file is invalid; run login again'),
            ('other_server.json', json.dumps({
                'base_url': 'http://127.0.0.1:1',
                'cookie_name': 'atlasiq_pilot_session',
                'session_cookie': SECRET_TOKEN,
                'principal': {'tenant_id': self.tenant},
            }), 'local session is for a different server (http://127.0.0.1:1)'),
        ]
        for name, content, reason in cases:
            with self.subTest(file=name):
                self.write_session_file(name, content)
                expected = (f'Not signed in ({reason}). '
                            'Run: atlasiq login --email <email>')
                result = self.run_cli(
                    'readings', 'list', '--json', session_name=name)
                self.assertEqual(result.returncode, 4)
                self.assertEqual(result.stdout, '')
                self.assert_no_leak(
                    result.stdout + result.stderr, SECRET_TOKEN, PASSWORD)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 4)
                self.assertEqual(error['error'], expected)

        # Human mode proves clear re-login text and no secret/stack echo too.
        for name, reason in (
                ('corrupt.json', 'local session file is unreadable; run login again'),
                ('wrong_cookie.json', 'local session file is invalid; run login again')):
            with self.subTest(human_file=name):
                human = self.run_cli('sites', session_name=name)
                self.assertEqual(human.returncode, 4)
                self.assertEqual(human.stdout, '')
                self.assertEqual(
                    human.stderr,
                    f'error: Not signed in ({reason}). '
                    'Run: atlasiq login --email <email>\n')
                self.assert_no_leak(
                    human.stdout + human.stderr, SECRET_TOKEN, PASSWORD)

    def test_unreachable_login_with_password_exits_nonzero_generic_no_password_echo(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        closed_url = f'http://127.0.0.1:{closed_port}'
        unreachable_password = 'unreachable-' + secrets.token_urlsafe(16)
        session_name = 'unreachable-login.json'
        session_path = self.sessions / session_name

        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            session_name=session_name, base_url=closed_url,
            input_text=unreachable_password + '\n')
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr,
                            unreachable_password, PASSWORD)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 3)
        self.assertIn('Cannot reach AtlasIQ server', error['error'])
        self.assertIn(closed_url, error['error'])
        self.assertFalse(session_path.exists())

        human = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin',
            session_name=session_name, base_url=closed_url,
            input_text=unreachable_password + '\n')
        self.assertEqual(human.returncode, 3)
        self.assertEqual(human.stdout, '')
        self.assertIn('error: Cannot reach AtlasIQ server', human.stderr)
        self.assert_no_leak(human.stdout + human.stderr,
                            unreachable_password, PASSWORD)
        self.assertFalse(session_path.exists())


if __name__ == '__main__':
    unittest.main()

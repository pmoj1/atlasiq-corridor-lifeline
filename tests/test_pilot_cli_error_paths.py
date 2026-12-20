"""A62 focused synthetic CLI operator error-path proof (stdlib + loopback only).

Starts the real local pilot-only mining_server subprocess against a disposable
temp data directory with one synthetic runtime-generated account, then drives
the real `scripts/atlasiq` subprocess through four operator error paths:
  (a) wrong-password login exits non-zero, prints only a generic error, and
      never echoes the password, token, cookie or session file;
  (b) unauthenticated / revoked-session commands exit non-zero with a clear
      re-login message and no stack trace;
  (c) unreachable server (closed loopback port) exits non-zero with a clear
      connection error, no stack trace, and no secrets;
  (d) malformed CSV import exits non-zero, reports row errors, and stores zero
      rows (whole-file atomic rejection, including the otherwise valid row).

Synthetic local data only; no customer or licence data; no network beyond
loopback; credentials/cookies are generated at runtime and never printed or
committed.
"""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline.tenant_auth import TenantAuthStore

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)
EMAIL = 'a62-synthetic@example.invalid'
SITE = 'a62-synthetic-site'


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def engine_get(url):
    opener = build_opener(ProxyHandler({}))
    request = Request(url, method='GET')
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except URLError as exc:
        if isinstance(getattr(exc, 'reason', None), OSError):
            return None, b''
        raise


class PilotCliErrorPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a62-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home_dir = cls.root / 'home'
        cls.sessions_dir = cls.root / 'sessions'
        for directory in (cls.data_dir, cls.home_dir, cls.sessions_dir):
            directory.mkdir(mode=0o700)
        cls.password = secrets.token_urlsafe(24)
        cls.server = None
        try:
            store = TenantAuthStore(str(cls.data_dir / 'auth.sqlite3'), iterations=1000)
            try:
                cls.tenant_id = store.create_tenant('A62 Synthetic Tenant')
                cls.user_id = store.create_user(
                    cls.tenant_id, EMAIL, cls.password, 'member')
            finally:
                store.close()
            cls.port = free_port()
            cls.base_url = f'http://127.0.0.1:{cls.port}'
            env = {
                'HOME': str(cls.home_dir), 'LANG': 'C.UTF-8',
                'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(REPO),
                'ATLASIQ_DATA_DIR': str(cls.data_dir),
                'ATLASIQ_PILOT_ONLY': 'true',
                'ATLASIQ_CLOUD_AUTO_AI': 'false',
                'ATLASIQ_ACCESS_TOKEN': '', 'ATLASIQ_PUBLIC_ORIGIN': '',
                'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
                'NO_PROXY': '*', 'no_proxy': '*',
            }
            cls.server = subprocess.Popen(
                [sys.executable, '-m', 'corridor_lifeline.mining_server',
                 '--host', '127.0.0.1', '--port', str(cls.port)],
                cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if cls.server.poll() is not None:
                    raise RuntimeError('pilot server exited before readiness')
                status, raw = engine_get(cls.base_url + '/api/health')
                if status == 200:
                    try:
                        if json.loads(raw.decode('utf-8')).get('status') == 'ok':
                            break
                    except ValueError:
                        pass
                time.sleep(0.05)
            else:
                raise RuntimeError('pilot server did not become ready')
        except Exception:
            cls._stop_server()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._stop_server()
        cls.tmp.cleanup()

    @classmethod
    def _stop_server(cls):
        process = getattr(cls, 'server', None)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def cli_env(self, session_name, base_url=None, extra=None):
        env = {
            'HOME': str(self.home_dir), 'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1', 'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': base_url or self.base_url,
            'ATLASIQ_SESSION_FILE': str(self.sessions_dir / session_name),
        }
        env.update(extra or {})
        return env

    def run_cli(self, *args, input_text=None, session_name='a62.json',
                base_url=None, extra_env=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=self.cli_env(session_name, base_url, extra_env),
            cwd=str(REPO), timeout=45)

    def session_path(self, session_name):
        return self.sessions_dir / session_name

    def write_session(self, session_name, base_url, token):
        path = self.session_path(session_name)
        path.write_text(json.dumps({
            'base_url': base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': token,
            'principal': {
                'user_id': self.user_id, 'tenant_id': self.tenant_id,
                'email': EMAIL, 'role': 'member',
            },
            'saved_at': '2026-12-20T00:00:00+00:00',
        }), encoding='utf-8')
        os.chmod(path, 0o600)
        return path

    def login(self, session_name='a62.json'):
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=self.password + '\n', session_name=session_name)
        self.assertEqual(result.returncode, 0,
                         f'login exited {result.returncode}: {result.stderr[:300]}')
        self.assertNotIn(self.password, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['status'], 'authenticated')
        return result, payload

    def test_wrong_password_login_exits_nonzero_generic_and_never_echoes_secrets(self):
        wrong_password = 'wrong-' + secrets.token_urlsafe(16)
        session_path = self.session_path('wrong.json')

        # JSON mode: non-zero auth exit, generic error, no password/token/cookie echo.
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=wrong_password + '\n', session_name='wrong.json')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, '')
        error = json.loads(result.stderr)
        self.assertEqual(error.get('status'), 401)
        self.assertEqual(error.get('exit_code'), 4)
        self.assertEqual(error.get('error'), 'Invalid email or password')
        combined = result.stdout + result.stderr
        for secret in (wrong_password, self.password,
                       'atlasiq_pilot_session', 'Set-Cookie', 'session_cookie',
                       'csrf', 'Traceback'):
            self.assertNotIn(secret, combined)
        self.assertNotIn('File "', combined)
        self.assertFalse(session_path.exists())

        # Human mode: non-zero exit, generic one-line error, still no secrets/stack.
        human = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin',
            input_text=wrong_password + '\n', session_name='wrong.json')
        self.assertEqual(human.returncode, 4)
        self.assertEqual(human.stdout, '')
        self.assertIn('error: Invalid email or password', human.stderr)
        human_combined = human.stdout + human.stderr
        for secret in (wrong_password, self.password,
                       'atlasiq_pilot_session', 'Set-Cookie', 'session_cookie',
                       'csrf', 'Traceback'):
            self.assertNotIn(secret, human_combined)
        self.assertNotIn('File "', human_combined)
        self.assertFalse(session_path.exists())

    def test_unauthenticated_and_revoked_session_commands_exit_nonzero_with_relogin_message(self):
        # No local session file: readings list and export fail locally before any
        # network call, with a clear re-login instruction and no stack trace.
        for args in (('readings', 'list', '--json'), ('export', '--json')):
            result = self.run_cli(*args, session_name='absent.json')
            self.assertEqual(result.returncode, 4)
            self.assertEqual(result.stdout, '')
            error = json.loads(result.stderr)
            self.assertEqual(error.get('exit_code'), 4)
            self.assertIn('Not signed in', error.get('error', ''))
            self.assertIn('atlasiq login', error.get('error', ''))
            combined = result.stdout + result.stderr
            self.assertNotIn('Traceback', combined)
            self.assertNotIn('File "', combined)
            self.assertNotIn(self.password, combined)

        # Revoked/expired server session still present in the local 0600 file:
        # login, copy the real session, revoke it via CLI logout on the copy,
        # then drive the stale local session through readings/export.
        self.login('live.json')
        live_path = self.session_path('live.json')
        session_payload = json.loads(live_path.read_text(encoding='utf-8'))
        cookie_token = session_payload['session_cookie']
        self.assertTrue(cookie_token)
        stale_path = self.session_path('stale.json')
        stale_path.write_text(json.dumps(session_payload), encoding='utf-8')
        os.chmod(stale_path, 0o600)
        self.assertEqual(stat.S_IMODE(stale_path.stat().st_mode), 0o600)
        logout = self.run_cli('logout', '--json', session_name='live.json')
        self.assertEqual(logout.returncode, 0, logout.stderr[:300])
        self.assertFalse(live_path.exists())
        self.assertNotIn(cookie_token, logout.stdout + logout.stderr)
        self.assertTrue(stale_path.is_file())

        # Server now answers 401 for the stale cookie; CLI exits auth-code 4
        # with the server's clear sign-in message and no traceback/secrets.
        stale_json = self.run_cli('readings', 'list', '--json', session_name='stale.json')
        self.assertNotEqual(stale_json.returncode, 0)
        self.assertEqual(stale_json.returncode, 4)
        self.assertEqual(stale_json.stdout, '')
        stale_error = json.loads(stale_json.stderr)
        self.assertEqual(stale_error.get('status'), 401)
        self.assertEqual(stale_error.get('exit_code'), 4)
        self.assertIn('sign in', stale_error.get('error', '').lower())
        stale_combined = stale_json.stdout + stale_json.stderr
        for secret in (cookie_token, self.password, 'Traceback'):
            self.assertNotIn(secret, stale_combined)
        self.assertNotIn('File "', stale_combined)

        stale_human = self.run_cli('export', session_name='stale.json')
        self.assertEqual(stale_human.returncode, 4)
        self.assertEqual(stale_human.stdout, '')
        self.assertIn('error:', stale_human.stderr)
        self.assertIn('sign in', stale_human.stderr.lower())
        human_combined = stale_human.stdout + stale_human.stderr
        for secret in (cookie_token, self.password, 'Traceback'):
            self.assertNotIn(secret, human_combined)
        self.assertNotIn('File "', human_combined)

    def test_unreachable_closed_loopback_port_exits_nonzero_clear_error_no_stack_no_secrets(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        closed_url = f'http://127.0.0.1:{closed_port}'
        synthetic_token = 'synthetic-unreachable-token-' + secrets.token_urlsafe(8)
        self.write_session('unreachable.json', closed_url, synthetic_token)

        # Authenticated regular command (readings list) against a closed port.
        result = self.run_cli(
            'readings', 'list', '--json', session_name='unreachable.json',
            base_url=closed_url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, '')
        error = json.loads(result.stderr)
        self.assertEqual(error.get('exit_code'), 3)
        self.assertIn('Cannot reach AtlasIQ server', error.get('error', ''))
        self.assertIn(closed_url, error.get('error', ''))
        combined = result.stdout + result.stderr
        for secret in (synthetic_token, self.password, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf', 'Traceback'):
            self.assertNotIn(secret, combined)
        self.assertNotIn('File "', combined)

        # Human mode without a session (health) also fails fast, non-zero,
        # with a clear connection error and no stack trace/secrets.
        human = self.run_cli(
            'health', session_name='absent-unreachable.json', base_url=closed_url)
        self.assertEqual(human.returncode, 3)
        self.assertEqual(human.stdout, '')
        self.assertIn('error: Cannot reach AtlasIQ server', human.stderr)
        human_combined = human.stdout + human.stderr
        for secret in (synthetic_token, self.password, 'Traceback'):
            self.assertNotIn(secret, human_combined)
        self.assertNotIn('File "', human_combined)

    def test_malformed_csv_import_exits_nonzero_reports_row_errors_and_imports_nothing_atomic(self):
        self.login('import.json')
        baseline = self.run_cli('readings', 'list', '--json', session_name='import.json')
        self.assertEqual(baseline.returncode, 0, baseline.stderr[:300])
        self.assertEqual(json.loads(baseline.stdout), {'items': [], 'count': 0})

        # Row 2 is valid; row 3 has a malformed fuel level. Whole-file atomic
        # rejection must report row errors and store neither row.
        malformed_csv = self.root / 'a62-malformed.csv'
        malformed_csv.write_text('\n'.join([
            CSV_HEADER,
            f'{SITE},2020-01-01T00:01:00+00:00,500000,185000,4200,50000,,,no',
            f'{SITE},2020-01-01T00:02:00+00:00,500000,not-a-number,4200,50000,,,no',
        ]) + '\n', encoding='utf-8')

        result = self.run_cli(
            'import', str(malformed_csv), '--json', session_name='import.json')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.returncode, 5)
        self.assertEqual(result.stdout, '')
        error = json.loads(result.stderr)
        self.assertEqual(error.get('status'), 422)
        self.assertEqual(error.get('exit_code'), 5)
        self.assertEqual(error.get('error'), 'CSV contains row errors; no rows imported')
        self.assertIsInstance(error.get('row_errors'), list)
        self.assertTrue(error['row_errors'])
        self.assertTrue(any(item.get('row') == 3 for item in error['row_errors']
                            if isinstance(item, dict)))
        combined = result.stdout + result.stderr
        self.assertNotIn('Traceback', combined)
        self.assertNotIn('File "', combined)
        self.assertNotIn(self.password, combined)
        # Generic error must not leak raw CSV values/site IDs/session cookie.
        self.assertNotIn(SITE, combined)
        self.assertNotIn('not-a-number', combined)
        self.assertNotIn('atlasiq_pilot_session', combined)

        # Human mode reports the row error plainly with no stack trace.
        human = self.run_cli(
            'import', str(malformed_csv), session_name='import.json')
        self.assertEqual(human.returncode, 5)
        self.assertEqual(human.stdout, '')
        self.assertIn('error: CSV contains row errors; no rows imported', human.stderr)
        self.assertIn('Row 3:', human.stderr)
        human_combined = human.stdout + human.stderr
        self.assertNotIn('Traceback', human_combined)
        self.assertNotIn('File "', human_combined)
        self.assertNotIn(self.password, human_combined)
        self.assertNotIn(SITE, human_combined)
        self.assertNotIn('not-a-number', human_combined)

        # Atomic proof against the real server: the valid row 2 was NOT stored.
        readings = self.run_cli(
            'readings', 'list', '--json', session_name='import.json')
        self.assertEqual(readings.returncode, 0, readings.stderr[:300])
        self.assertEqual(json.loads(readings.stdout), {'items': [], 'count': 0})
        sites = self.run_cli('sites', '--json', session_name='import.json')
        self.assertEqual(sites.returncode, 0, sites.stderr[:300])
        sites_payload = json.loads(sites.stdout)
        self.assertEqual(sites_payload, {'items': [], 'count': 0})
        self.assertNotIn(self.password, readings.stdout + readings.stderr)
        self.assertNotIn(self.password, sites.stdout + sites.stderr)

        # Invalid UTF-8 CSV is rejected locally as usage error (exit 2) with no
        # stack trace, no secret echo, and still no stored rows.
        binary_csv = self.root / 'a62-binary.csv'
        binary_csv.write_bytes(b'\xff\xfe\x00bad')
        binary = self.run_cli(
            'import', str(binary_csv), '--json', session_name='import.json')
        self.assertEqual(binary.returncode, 2)
        self.assertEqual(binary.stdout, '')
        binary_error = json.loads(binary.stderr)
        self.assertEqual(binary_error.get('exit_code'), 2)
        self.assertIn('valid UTF-8', binary_error.get('error', ''))
        binary_combined = binary.stdout + binary.stderr
        self.assertNotIn('Traceback', binary_combined)
        self.assertNotIn('File "', binary_combined)
        self.assertNotIn(self.password, binary_combined)
        after_binary = self.run_cli(
            'readings', 'list', '--json', session_name='import.json')
        self.assertEqual(after_binary.returncode, 0, after_binary.stderr[:300])
        self.assertEqual(json.loads(after_binary.stdout), {'items': [], 'count': 0})


if __name__ == '__main__':
    unittest.main()

"""A136 focused proof: pilot CLI output-channel and exit-code contract.

Audit first: existing tests cover pieces — health/doctor exact JSON/human
shapes and the doctor unreachable stdout diagnostic exception
(`tests/test_pilot_cli_health_doctor.py:122-273`), local configuration/usage
JSON-on-stderr/human-usage errors (`tests/test_pilot_cli_config_errors.py:107-210`),
invalid pagination/runway flags (`tests/test_pilot_cli_pagination_integration.py:277-328`,
`tests/test_pilot_cli_runway_options.py:176-214`), expired/revoked auth exit 4
(`tests/test_pilot_cli_auth_errors.py:125-158`, `tests/test_pilot_cli_session_lifecycle.py:150-225`,
`tests/test_pilot_cli_error_paths.py:228-285`), server validation exit 5
(`tests/test_pilot_cli_export_errors.py:370-414`, `tests/test_pilot_cli_error_paths.py:325-410`),
and individual real-server JSON success parses (A20/A78/A110/A114/A120/A125).
Uncovered gap: no focused contract proof on a real pilot-only loopback server
that walks success / local usage / server validation / auth / network failure
exit codes with exact stdout-vs-stderr separation and JSON-mode purity (stdout
is one parseable JSON document with no server log noise), including the
intentional `doctor` unreachable diagnostic report on stdout with exit 3.
`cli/SKILL.md:83,115-119` incorrectly described all `--json` failures as
error JSON on stderr; this lane corrects that documentation (no CLI code bug).

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'g' * 32
EMAIL = 'a136-synthetic@example.invalid'
PASSWORD = 'correct-horse-A136-synthetic'
SITE = 'a136-output-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


class PilotCliOutputContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a136-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.data_dir.mkdir(mode=0o700)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        if not cls.service.pilot_only:
            raise AssertionError('test server must run in pilot-only mode')
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant = cls.service.auth.create_tenant('A136 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, *args, session_name='a136.json', input_text=None,
                base_url=None):
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': base_url or cls.base,
            'ATLASIQ_SESSION_FILE': str(cls.sessions / session_name),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    @classmethod
    def login_cli(cls, session_name):
        result = cls.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            session_name=session_name, input_text=PASSWORD + '\n')
        if result.returncode != 0 or result.stderr:
            raise AssertionError(
                f'login failed: {result.returncode} {result.stderr[:300]}')
        payload = json.loads(result.stdout)
        if payload.get('status') != 'authenticated':
            raise AssertionError('login did not authenticate')
        path = cls.sessions / session_name
        if not path.is_file() or oct(path.stat().st_mode & 0o777) != '0o600':
            raise AssertionError('login did not create a 0600 session file')
        token = json.loads(path.read_text(encoding='utf-8'))['session_cookie']
        combined = result.stdout + result.stderr
        if PASSWORD in combined or token in combined or 'atlasiq_pilot_session' in combined:
            raise AssertionError('login output leaked password/token/cookie name')
        return token, path

    def assert_clean(self, text, *extra):
        for secret in (PASSWORD, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf',
                       '"error_class"', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_pure_json_stdout(self, result, expected_rc=0):
        self.assertEqual(result.returncode, expected_rc,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stderr, '')
        self.assert_clean(result.stdout + result.stderr)
        text = result.stdout.strip()
        self.assertTrue(text.startswith('{') and text.endswith('}'),
                        'stdout must be exactly one JSON document')
        return json.loads(text)

    def assert_json_error_stderr(self, result, expected_rc):
        self.assertEqual(result.returncode, expected_rc,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_clean(result.stdout + result.stderr)
        lines = result.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, 'stderr must be one JSON error object')
        payload = json.loads(lines[0])
        self.assertEqual(payload.get('exit_code'), expected_rc)
        return payload

    def test_real_pilot_only_json_success_purity_and_human_success_channels(self):
        token, path = self.login_cli('a136-success.json')
        secrets = (token,)

        # Health/doctor success: pure JSON on stdout, empty stderr, exit 0.
        health = self.assert_pure_json_stdout(
            self.run_cli('health', '--json', session_name='a136-absent.json'))
        self.assertEqual(health, {
            'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})
        doctor = self.assert_pure_json_stdout(
            self.run_cli('doctor', '--json', session_name='a136-success.json'))
        self.assertEqual(set(doctor), {'base_url', 'server', 'auth'})
        self.assertTrue(doctor['server']['reachable'])
        self.assertTrue(doctor['auth']['authenticated'])
        self.assertEqual(doctor['auth']['principal']['tenant_id'], self.tenant)
        self.assert_clean(json.dumps(doctor), *secrets)

        # Real server write success: readings add JSON is pure and parses.
        added = self.assert_pure_json_stdout(self.run_cli(
            'readings', 'add', '--json', session_name='a136-success.json',
            *('--site-id', SITE, '--measured-at', '2024-01-01T00:00:00+00:00',
              '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
              '--burn-lph', '4200', '--reserve-l', '50000')))
        self.assertIn('reading', added)
        self.assertIn('audit', added)
        self.assert_clean(json.dumps(added), *secrets)

        for args, check in (
                (('sites', '--json'), lambda p: [i['site_id'] for i in p['items']] == [SITE]),
                (('readings', 'list', '--json'), lambda p: p['count'] == 1),
                (('runway', SITE, '--json'), lambda p: 'headline' in p and 'options' in p),
                (('export', '--json'), lambda p: p['row_count'] == 1 and 'csv' in p),
                (('audit', '--json'), lambda p: bool(p['items']) and bool(p['auth_entries'])),
                (('doctor', '--json'), lambda p: p['auth']['authenticated'] is True)):
            with self.subTest(command=args):
                payload = self.assert_pure_json_stdout(self.run_cli(
                    *args, session_name='a136-success.json'))
                self.assertTrue(check(payload), payload)
                self.assert_clean(json.dumps(payload), *secrets)

        # Human-mode success writes only to stdout; stderr stays empty.
        for args, expected in (
                (('sites',), SITE),
                (('readings', 'list'), SITE)):
            with self.subTest(human_success=args):
                human = self.run_cli(*args, session_name='a136-success.json')
                self.assertEqual(human.returncode, 0, human.stderr)
                self.assertEqual(human.stderr, '')
                self.assertIn(expected, human.stdout)
                self.assert_clean(human.stdout + human.stderr, *secrets)

        logout = self.assert_pure_json_stdout(self.run_cli(
            'logout', '--json', session_name='a136-success.json'))
        self.assertEqual(logout, {'status': 'signed_out', 'server_revoked': True})
        self.assertFalse(path.exists())

    def test_real_pilot_only_exit_code_and_channel_matrix(self):
        token, path = self.login_cli('a136-matrix.json')
        secrets = (token,)

        # Exit 2 local usage failure: error JSON on stderr, empty stdout; human
        # usage/error on stderr, empty stdout.
        usage = self.assert_json_error_stderr(self.run_cli(
            'readings', 'list', '--limit', '0', '--json',
            session_name='a136-matrix.json'), 2)
        self.assertEqual(set(usage), {'error', 'exit_code'})
        self.assertTrue(usage['error'].endswith(
            'limit must be an integer from 1 to 500'))
        usage_human = self.run_cli(
            'readings', 'list', '--limit', '0', session_name='a136-matrix.json')
        self.assertEqual(usage_human.returncode, 2)
        self.assertEqual(usage_human.stdout, '')
        self.assertIn('usage:', usage_human.stderr)
        self.assertIn('error:', usage_human.stderr)
        self.assert_clean(usage_human.stdout + usage_human.stderr, *secrets)

        # Exit 5 server validation failure: JSON error only on stderr (one line),
        # human error lines only on stderr, empty stdout.
        validation = self.assert_json_error_stderr(self.run_cli(
            'readings', 'add', '--json', session_name='a136-matrix.json',
            *('--site-id', SITE, '--measured-at', 'not-a-date',
              '--tank-capacity-l', '500000', '--fuel-level-l', '-5',
              '--burn-lph', '0', '--reserve-l', '50000')), 5)
        self.assertEqual(set(validation),
                         {'error', 'exit_code', 'status', 'errors', 'request_id'})
        self.assertEqual(validation['status'], 422)
        self.assertEqual(validation['error'], 'Reading validation failed')
        self.assertTrue(validation['errors'])
        validation_human = self.run_cli(
            'readings', 'add', session_name='a136-matrix.json',
            *('--site-id', SITE, '--measured-at', '2024-01-01T00:00:00+00:00',
              '--tank-capacity-l', 'abc', '--fuel-level-l', '185000',
              '--burn-lph', '4200', '--reserve-l', '50000'))
        self.assertEqual(validation_human.returncode, 5)
        self.assertEqual(validation_human.stdout, '')
        lines = validation_human.stderr.splitlines()
        self.assertEqual(lines[0], 'error: Reading validation failed')
        self.assertTrue(all(line.startswith('- ') for line in lines[1:]))
        self.assert_clean(validation_human.stdout + validation_human.stderr, *secrets)

        # Exit 4 auth failure: copy session, logout, stale JSON/human failures
        # keep stdout empty and stderr-only generic error; no token echo.
        stale_path = self.sessions / 'a136-matrix-stale.json'
        stale_path.write_bytes(path.read_bytes())
        os.chmod(stale_path, 0o600)
        logout = self.assert_pure_json_stdout(self.run_cli(
            'logout', '--json', session_name='a136-matrix.json'))
        self.assertEqual(logout, {'status': 'signed_out', 'server_revoked': True})
        stale_json = self.assert_json_error_stderr(self.run_cli(
            'readings', 'list', '--json', session_name='a136-matrix-stale.json'), 4)
        self.assertEqual(set(stale_json),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(stale_json['status'], 401)
        self.assertEqual(stale_json['error'],
                         'Sign in with a pilot account to continue.')
        stale_human = self.run_cli(
            'export', session_name='a136-matrix-stale.json')
        self.assertEqual(stale_human.returncode, 4)
        self.assertEqual(stale_human.stdout, '')
        self.assertEqual(stale_human.stderr,
                         'error: Sign in with a pilot account to continue.\n')
        self.assert_clean(stale_human.stdout + stale_human.stderr, *secrets)

        # Exit 3 network failure: health uses stderr error contract; doctor is
        # the intentional diagnostic report on stdout with exit 3 and empty stderr.
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        closed_url = f'http://127.0.0.1:{closed_port}'
        health_json = self.assert_json_error_stderr(self.run_cli(
            'health', '--json', session_name='a136-unreachable.json',
            base_url=closed_url), 3)
        self.assertEqual(set(health_json), {'error', 'exit_code'})
        self.assertTrue(health_json['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed_url}:'))
        health_human = self.run_cli(
            'health', session_name='a136-unreachable.json', base_url=closed_url)
        self.assertEqual(health_human.returncode, 3)
        self.assertEqual(health_human.stdout, '')
        self.assertEqual(len(health_human.stderr.splitlines()), 1)
        self.assertTrue(health_human.stderr.startswith(
            f'error: Cannot reach AtlasIQ server at {closed_url}:'))
        self.assert_clean(health_human.stdout + health_human.stderr, *secrets)

        doctor_json = self.assert_pure_json_stdout(self.run_cli(
            'doctor', '--json', session_name='a136-unreachable.json',
            base_url=closed_url), expected_rc=3)
        self.assertEqual(set(doctor_json), {'base_url', 'server', 'auth'})
        self.assertEqual(doctor_json['base_url'], closed_url)
        self.assertEqual(set(doctor_json['server']), {'reachable', 'error'})
        self.assertFalse(doctor_json['server']['reachable'])
        self.assertTrue(doctor_json['server']['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed_url}:'))
        self.assertEqual(doctor_json['auth'],
                         {'authenticated': False, 'reason': 'server unreachable'})
        self.assert_clean(json.dumps(doctor_json), *secrets)

        doctor_human = self.run_cli(
            'doctor', session_name='a136-unreachable.json', base_url=closed_url)
        self.assertEqual(doctor_human.returncode, 3)
        self.assertEqual(doctor_human.stderr, '')
        lines = doctor_human.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], f'server: unreachable ({closed_url})')
        self.assertTrue(lines[1].startswith(
            f'auth: unknown (Cannot reach AtlasIQ server at {closed_url}:'))
        self.assert_clean(doctor_human.stdout + doctor_human.stderr, *secrets)


if __name__ == '__main__':
    unittest.main()

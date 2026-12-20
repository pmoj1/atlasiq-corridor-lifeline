"""A125 focused proof: pilot CLI health/doctor operator proof on real server.

Audit first: existing fake-server CLI tests cover health/doctor subset shapes
and doctor unreachable JSON exit 3 (`tests/test_atlasiq_cli.py:329-376`); A20
real pilot-only CLI workflow checks health status/mode and doctor reachable/ok/
authenticated booleans (`tests/test_pilot_integration_cli_load.py:221-256,424-426`);
A62 checks human health unreachable exit 3 generic error and no stack
(`tests/test_pilot_cli_error_paths.py:313-323`). Uncovered real-server CLI gap:
exact health/doctor JSON and human output shapes on a real pilot-only loopback
server (anonymous, authenticated, signed out), health JSON unreachable +
doctor JSON/human unreachable/wrong-port exit 3 clean errors with no session/
password/CSRF/secret echo, and no invented deployment/customer claims.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
from pathlib import Path
import os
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
TOKEN = 'h' * 32
EMAIL = 'a125-synthetic@example.invalid'
PASSWORD = 'correct-horse-A125-synthetic'
SECRET_TOKEN = 'a125-synthetic-session-token'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
HEALTH_JSON = {
    'service': 'AtlasIQ mining demo',
    'status': 'ok',
    'mode': 'synthetic',
}
SERVER_JSON = {
    'reachable': True,
    'ok': True,
    'status': 'ok',
    'service': 'AtlasIQ mining demo',
    'mode': 'synthetic',
}


class PilotCliHealthDoctorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a125-')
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
        cls.tenant = cls.service.auth.create_tenant('A125 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, *args, session_name='a125.json', input_text=None,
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
        path = cls.sessions / session_name
        if not path.is_file() or oct(path.stat().st_mode & 0o777) != '0o600':
            raise AssertionError('login did not create a 0600 session file')
        token = json.loads(path.read_text(encoding='utf-8'))['session_cookie']
        combined = result.stdout + result.stderr
        if PASSWORD in combined or token in combined or 'atlasiq_pilot_session' in combined:
            raise AssertionError('login output leaked password/token/cookie name')
        return token, path

    def assert_no_leak(self, text, *extra):
        for secret in (PASSWORD, SECRET_TOKEN, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def test_real_pilot_only_health_and_doctor_success_json_human_shapes(self):
        # Anonymous health/doctor: exact JSON and human shape, no session needed.
        health_json = self.run_cli(
            'health', '--json', session_name='a125-absent.json')
        self.assertEqual(health_json.returncode, 0, health_json.stderr)
        self.assertEqual(health_json.stderr, '')
        self.assert_no_leak(health_json.stdout + health_json.stderr)
        self.assertEqual(json.loads(health_json.stdout), HEALTH_JSON)
        health_human = self.run_cli('health', session_name='a125-absent.json')
        self.assertEqual(health_human.returncode, 0, health_human.stderr)
        self.assertEqual(health_human.stderr, '')
        self.assertEqual(health_human.stdout,
                         'AtlasIQ mining demo: ok (mode: synthetic)\n')
        self.assert_no_leak(health_human.stdout + health_human.stderr)

        anonymous = {
            'base_url': self.base,
            'server': SERVER_JSON,
            'auth': {'authenticated': False, 'reason': 'not signed in'},
        }
        doctor_json = self.run_cli(
            'doctor', '--json', session_name='a125-absent.json')
        self.assertEqual(doctor_json.returncode, 0, doctor_json.stderr)
        self.assertEqual(doctor_json.stderr, '')
        self.assert_no_leak(doctor_json.stdout + doctor_json.stderr)
        self.assertEqual(json.loads(doctor_json.stdout), anonymous)
        doctor_human = self.run_cli('doctor', session_name='a125-absent.json')
        self.assertEqual(doctor_human.returncode, 0, doctor_human.stderr)
        self.assertEqual(doctor_human.stderr, '')
        self.assertEqual(
            doctor_human.stdout,
            f'server: reachable ({self.base}) — AtlasIQ mining demo, '
            'status=ok, mode=synthetic\n'
            'auth: not signed in (not signed in)\n')
        self.assert_no_leak(doctor_human.stdout + doctor_human.stderr)

        # Authenticated doctor truthfully reports the real CLI session principal.
        token, path = self.login_cli('a125-auth.json')
        doctor_auth_json = self.run_cli(
            'doctor', '--json', session_name='a125-auth.json')
        self.assertEqual(doctor_auth_json.returncode, 0, doctor_auth_json.stderr)
        self.assertEqual(doctor_auth_json.stderr, '')
        self.assert_no_leak(doctor_auth_json.stdout + doctor_auth_json.stderr, token)
        auth_payload = json.loads(doctor_auth_json.stdout)
        self.assertEqual(set(auth_payload), {'base_url', 'server', 'auth'})
        self.assertEqual(auth_payload['base_url'], self.base)
        self.assertEqual(auth_payload['server'], SERVER_JSON)
        self.assertEqual(set(auth_payload['auth']),
                         {'authenticated', 'principal'})
        self.assertTrue(auth_payload['auth']['authenticated'])
        principal = auth_payload['auth']['principal']
        self.assertEqual(principal['tenant_id'], self.tenant)
        self.assertEqual(principal['email'], EMAIL)
        self.assertEqual(principal['role'], 'admin')
        blob = json.dumps(auth_payload).lower()
        for invented in ('deployed', 'deployment', 'production', 'customer', 'ready'):
            self.assertNotIn(invented, blob)

        doctor_auth_human = self.run_cli('doctor', session_name='a125-auth.json')
        self.assertEqual(doctor_auth_human.returncode, 0, doctor_auth_human.stderr)
        self.assertEqual(doctor_auth_human.stderr, '')
        self.assert_no_leak(doctor_auth_human.stdout + doctor_auth_human.stderr, token)
        self.assertEqual(
            doctor_auth_human.stdout,
            f'server: reachable ({self.base}) — AtlasIQ mining demo, '
            'status=ok, mode=synthetic\n'
            f'auth: signed in as {EMAIL} (tenant {self.tenant}, role admin)\n')

        # Logout returns doctor to honest not-signed-in state with exact shape.
        logout = self.run_cli('logout', '--json', session_name='a125-auth.json')
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertFalse(path.exists())
        self.assert_no_leak(logout.stdout + logout.stderr, token)
        doctor_out = self.run_cli(
            'doctor', '--json', session_name='a125-auth.json')
        self.assertEqual(doctor_out.returncode, 0, doctor_out.stderr)
        self.assertEqual(doctor_out.stderr, '')
        self.assert_no_leak(doctor_out.stdout + doctor_out.stderr, token)
        self.assertEqual(json.loads(doctor_out.stdout), anonymous)

    def test_real_cli_health_doctor_unreachable_wrong_port_clean_no_secret_echo(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        closed_url = f'http://127.0.0.1:{closed_port}'
        session_name = 'a125-unreachable.json'
        session_path = self.sessions / session_name
        session_path.write_text(json.dumps({
            'base_url': closed_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': SECRET_TOKEN,
            'principal': {'tenant_id': self.tenant, 'email': EMAIL, 'role': 'admin'},
        }), encoding='utf-8')
        session_path.chmod(0o600)
        before_bytes = session_path.read_bytes()

        # health --json: exit 3, JSON error on stderr, empty stdout, no secrets/stack.
        health_json = self.run_cli(
            'health', '--json', session_name=session_name, base_url=closed_url)
        self.assertEqual(health_json.returncode, 3, health_json.stderr)
        self.assertEqual(health_json.stdout, '')
        self.assert_no_leak(health_json.stdout + health_json.stderr)
        error = json.loads(health_json.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 3)
        self.assertTrue(error['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed_url}:'))

        # health human: exit 3, empty stdout, clean stderr generic error.
        health_human = self.run_cli(
            'health', session_name=session_name, base_url=closed_url)
        self.assertEqual(health_human.returncode, 3)
        self.assertEqual(health_human.stdout, '')
        self.assert_no_leak(health_human.stdout + health_human.stderr)
        self.assertTrue(health_human.stderr.startswith(
            f'error: Cannot reach AtlasIQ server at {closed_url}:'))
        self.assertEqual(len(health_human.stderr.splitlines()), 1)

        # doctor --json: exit 3, exact honest unreachable JSON on stdout, empty stderr.
        doctor_json = self.run_cli(
            'doctor', '--json', session_name=session_name, base_url=closed_url)
        self.assertEqual(doctor_json.returncode, 3, doctor_json.stderr)
        self.assertEqual(doctor_json.stderr, '')
        self.assert_no_leak(doctor_json.stdout + doctor_json.stderr)
        report = json.loads(doctor_json.stdout)
        self.assertEqual(set(report), {'base_url', 'server', 'auth'})
        self.assertEqual(report['base_url'], closed_url)
        self.assertEqual(set(report['server']), {'reachable', 'error'})
        self.assertFalse(report['server']['reachable'])
        self.assertTrue(report['server']['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed_url}:'))
        self.assertEqual(report['auth'],
                         {'authenticated': False, 'reason': 'server unreachable'})

        # doctor human: exit 3, two-line honest unreachable output, no secrets/stack.
        doctor_human = self.run_cli(
            'doctor', session_name=session_name, base_url=closed_url)
        self.assertEqual(doctor_human.returncode, 3)
        self.assertEqual(doctor_human.stderr, '')
        self.assert_no_leak(doctor_human.stdout + doctor_human.stderr)
        lines = doctor_human.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], f'server: unreachable ({closed_url})')
        self.assertTrue(lines[1].startswith(
            f'auth: unknown (Cannot reach AtlasIQ server at {closed_url}:'))
        self.assertEqual(session_path.read_bytes(), before_bytes)
        self.assertTrue(session_path.is_file())


if __name__ == '__main__':
    unittest.main()

"""A114 focused proof: pilot CLI session lifecycle end-to-end on real server.

Audit first: existing coverage proves single-tenant CLI expiry
(`tests/test_pilot_cli_auth_errors.py:125-158`), single-tenant CLI logout copy
stale-session rejection (`tests/test_pilot_cli_error_paths.py:228-285`), server
store/HTTP expiry and token non-echo (`tests/test_pilot_session_expiry.py:56,157,184`),
and two-tenant real-server CLI pagination isolation without logout/expiry
(`tests/test_pilot_cli_pagination_integration.py:61-92,209-276`). Uncovered
real-CLI gap: two tenants on a real pilot-only loopback server, real CLI logins,
then one tenant's logout revocation or TTL expiry rejected generically by a
subsequent CLI call with no session/CSRF/password/foreign-tenant data in
stdout/stderr while the other tenant's session remains fully usable.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
import os
from pathlib import Path
import re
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
TOKEN = 'q' * 32
EMAIL_A = 'a114-alpha@example.invalid'
EMAIL_B = 'a114-beta@example.invalid'
PASSWORD_A = 'correct-horse-A114-alpha'
PASSWORD_B = 'correct-horse-A114-beta'
SITE_A = 'a114-alpha-only-site'
SITE_B = 'a114-beta-only-site'
SESSION_TTL = 12 * 3600
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(site_id, level):
    return {
        'site_id': site_id,
        'measured_at': '2024-01-01T00:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliSessionLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a114-')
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
        cls.tenant_a = cls.service.auth.create_tenant('A114 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A114 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [reading(SITE_A, 185000)], actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading(SITE_B, 220000)], actor=EMAIL_B, source='manual')
        cls.ids_a = [item['reading']['id'] for item in stored_a]
        cls.ids_b = [item['reading']['id'] for item in stored_b]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, session_name, *args, input_text=None):
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': cls.base,
            'ATLASIQ_SESSION_FILE': str(cls.sessions / session_name),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    @classmethod
    def login_cli(cls, session_name, email, password):
        result = cls.run_cli(
            session_name, 'login', '--email', email, '--password-stdin',
            '--json', input_text=password + '\n')
        if result.returncode != 0 or result.stderr:
            raise AssertionError(
                f'login {session_name} failed: {result.returncode} {result.stderr[:300]}')
        path = cls.sessions / session_name
        if not path.is_file() or oct(path.stat().st_mode & 0o777) != '0o600':
            raise AssertionError(f'session file {session_name} missing or not 0600')
        payload = json.loads(path.read_text(encoding='utf-8'))
        token = payload['session_cookie']
        if not token:
            raise AssertionError('login session token missing')
        combined = result.stdout + result.stderr
        if password in combined or token in combined or 'atlasiq_pilot_session' in combined:
            raise AssertionError('login output leaked credentials or cookie name')
        return token, path

    def assert_clean_output(self, text, tokens, *foreign_values):
        for secret in (PASSWORD_A, PASSWORD_B, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf', *tokens):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)
        for foreign in foreign_values:
            self.assertNotIn(foreign, text)

    def assert_rejected_session(self, result, tokens, *foreign_values):
        self.assertEqual(result.returncode, 4, (result.returncode, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_clean_output(result.stdout + result.stderr, tokens, *foreign_values)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(error['exit_code'], 4)
        self.assertEqual(error['status'], 401)
        self.assertEqual(error['error'], 'Sign in with a pilot account to continue.')
        self.assertRegex(error['request_id'], REQUEST_ID_RE)

    def test_real_cli_login_logout_revokes_only_that_tenant_session(self):
        token_a, path_a = self.login_cli('a-logout.json', EMAIL_A, PASSWORD_A)
        token_b, path_b = self.login_cli('b-logout.json', EMAIL_B, PASSWORD_B)
        tokens = (token_a, token_b)
        foreign_from_a = (*self.ids_b, self.tenant_b, EMAIL_B, SITE_B)
        foreign_from_b = (*self.ids_a, self.tenant_a, EMAIL_A, SITE_A)

        # Both CLI sessions work for their own tenant before logout.
        a_before = self.run_cli('a-logout.json', 'sites', '--json')
        self.assertEqual(a_before.returncode, 0, a_before.stderr)
        self.assertEqual(a_before.stderr, '')
        self.assert_clean_output(a_before.stdout + a_before.stderr, tokens,
                                 *foreign_from_a)
        self.assertEqual([item['site_id'] for item in json.loads(a_before.stdout)['items']],
                         [SITE_A])
        b_before = self.run_cli('b-logout.json', 'readings', 'list', '--json')
        self.assertEqual(b_before.returncode, 0, b_before.stderr)
        self.assertEqual(b_before.stderr, '')
        self.assert_clean_output(b_before.stdout + b_before.stderr, tokens,
                                 *foreign_from_b)
        b_payload = json.loads(b_before.stdout)
        self.assertEqual(b_payload['count'], 1)
        self.assertEqual(b_payload['items'][0]['site_id'], SITE_B)
        self.assertIn(b_payload['items'][0]['id'], self.ids_b)

        # Keep a copy of A's real session file to replay after CLI logout.
        stale_path = self.sessions / 'a-logout-stale.json'
        stale_path.write_bytes(path_a.read_bytes())
        os.chmod(stale_path, 0o600)
        logout = self.run_cli('a-logout.json', 'logout', '--json')
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertEqual(logout.stderr, '')
        self.assert_clean_output(logout.stdout + logout.stderr, tokens,
                                 *foreign_from_a)
        logout_payload = json.loads(logout.stdout)
        self.assertEqual(logout_payload,
                         {'status': 'signed_out', 'server_revoked': True})
        self.assertFalse(path_a.exists())
        self.assertTrue(stale_path.is_file())
        self.assertTrue(path_b.is_file())

        # Replaying revoked A session is rejected generically; no secrets/foreign data.
        stale_json = self.run_cli(
            'a-logout-stale.json', 'readings', 'list', '--json')
        self.assert_rejected_session(stale_json, tokens, *foreign_from_a)
        stale_human = self.run_cli('a-logout-stale.json', 'export')
        self.assertEqual(stale_human.returncode, 4)
        self.assertEqual(stale_human.stdout, '')
        self.assertEqual(
            stale_human.stderr,
            'error: Sign in with a pilot account to continue.\n')
        self.assert_clean_output(stale_human.stdout + stale_human.stderr,
                                 tokens, *foreign_from_a)

        # Other tenant B session remains valid and sees only B data after A logout.
        b_after = self.run_cli('b-logout.json', 'readings', 'list', '--json')
        self.assertEqual(b_after.returncode, 0, b_after.stderr)
        self.assertEqual(b_after.stderr, '')
        self.assert_clean_output(b_after.stdout + b_after.stderr, tokens,
                                 *foreign_from_b)
        b_after_payload = json.loads(b_after.stdout)
        self.assertEqual(b_after_payload['count'], 1)
        self.assertEqual(b_after_payload['items'][0]['site_id'], SITE_B)
        self.assertIn(b_after_payload['items'][0]['id'], self.ids_b)
        b_audit = self.run_cli('b-logout.json', 'audit', '--json')
        self.assertEqual(b_audit.returncode, 0, b_audit.stderr)
        self.assertEqual(b_audit.stderr, '')
        self.assert_clean_output(b_audit.stdout + b_audit.stderr, tokens,
                                 *foreign_from_b)
        b_audit_payload = json.loads(b_audit.stdout)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_audit_payload['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_b
                            for entry in b_audit_payload['auth_entries']))
        self.assertTrue(path_b.is_file())

    def test_real_cli_expired_session_rejected_without_affecting_other_tenant(self):
        token_a, path_a = self.login_cli('a-expiry.json', EMAIL_A, PASSWORD_A)
        real_now = self.service.auth._now()
        future = real_now + SESSION_TTL + 60
        with patch.object(self.service.auth, '_now', return_value=future):
            # A's session is now expired; B logs in freshly at the patched clock.
            token_b, path_b = self.login_cli('b-expiry.json', EMAIL_B, PASSWORD_B)
            tokens = (token_a, token_b)
            foreign_from_a = (*self.ids_b, self.tenant_b, EMAIL_B, SITE_B)
            foreign_from_b = (*self.ids_a, self.tenant_a, EMAIL_A, SITE_A)

            stale_json = self.run_cli(
                'a-expiry.json', 'readings', 'list', '--json')
            self.assert_rejected_session(stale_json, tokens, *foreign_from_a)
            self.assertTrue(path_a.is_file(),
                            'rejected session file must not be silently deleted')
            stale_human = self.run_cli('a-expiry.json', 'export')
            self.assertEqual(stale_human.returncode, 4)
            self.assertEqual(stale_human.stdout, '')
            self.assertEqual(
                stale_human.stderr,
                'error: Sign in with a pilot account to continue.\n')
            self.assert_clean_output(stale_human.stdout + stale_human.stderr,
                                     tokens, *foreign_from_a)

            # Other tenant B's fresh session remains valid and isolated.
            b_after = self.run_cli('b-expiry.json', 'readings', 'list', '--json')
            self.assertEqual(b_after.returncode, 0, b_after.stderr)
            self.assertEqual(b_after.stderr, '')
            self.assert_clean_output(b_after.stdout + b_after.stderr, tokens,
                                     *foreign_from_b)
            b_payload = json.loads(b_after.stdout)
            self.assertEqual(b_payload['count'], 1)
            self.assertEqual(b_payload['items'][0]['site_id'], SITE_B)
            self.assertIn(b_payload['items'][0]['id'], self.ids_b)
            b_audit = self.run_cli('b-expiry.json', 'audit', '--json')
            self.assertEqual(b_audit.returncode, 0, b_audit.stderr)
            self.assertEqual(b_audit.stderr, '')
            self.assert_clean_output(b_audit.stdout + b_audit.stderr, tokens,
                                     *foreign_from_b)
            b_audit_payload = json.loads(b_audit.stdout)
            self.assertTrue(all(item['tenant_id'] == self.tenant_b
                                for item in b_audit_payload['items']))
            self.assertTrue(path_b.is_file())


if __name__ == '__main__':
    unittest.main()

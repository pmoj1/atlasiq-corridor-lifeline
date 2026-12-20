"""A154 focused proof: pilot CLI audit-command contract.

Audit first: existing tests already cover JSON-mode CLI audit success/own-tenant
isolation and pagination — A52 `tests/test_a52_cross_lane_integration.py:262-282`
(real server `audit --json` exact `{items,auth_entries}`, own tenant_id, token
not echoed), A110 `tests/test_pilot_cli_pagination_integration.py:159-207,209-276`
(real CLI audit full/paged exact own rows, auth_entries unpaginated, two-tenant
isolation), A120 `tests/test_pilot_cli_tenant_isolation.py:170-225` (full audit
own audit IDs/tenant/auth entries, no foreign IDs/tenant/email/site), A101
`tests/test_pilot_cli_pagination_flags.py:166-208` + integration `:277-328`
(audit invalid limit/offset JSON/human exit 2), A136
`tests/test_pilot_cli_output_contract.py:142-313` (audit JSON success purity),
A153 `tests/test_pilot_cli_rate_limit.py:157-266` (audit JSON 429 exit 5 and
doctor rate limit). Code truth `scripts/atlasiq:790-818` cmd_audit/
_print_audit: JSON emits server payload unchanged; human prints
`Audit events: N · account events: M`, each item `at · action · actor · entity
<entity_id>`, then auth_entries[:20] `at · account · event`; `:184-255`
429/server error status -> exit 5 generic message/no stack; missing/stale
session -> exit 4 generic `Not signed in`/sign-in error.

Uncovered CLI gaps: (1) no test asserts exact human-mode audit output contract
and JSON/human consistency including only own-tenant events, no token/secret/
stack/foreign data; (2) no audit-specific test for unauthenticated missing
session file, stale/revoked session, or human-mode server 429 rejection with
clean generic error/non-zero exit/no secret leak and session file untouched.

Synthetic local temp SQLite/loopback server only; no real data, deployment,
DNS, secrets, provider calls, package installs, buyer contact or spending.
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
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'n' * 32
EMAIL_A = 'a154-alpha@example.invalid'
EMAIL_B = 'a154-beta@example.invalid'
PASSWORD_A = 'correct-horse-A154-alpha'
PASSWORD_B = 'correct-horse-A154-beta'
SITE_A = 'a154-alpha-site'
SITE_B = 'a154-beta-site'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


class PilotCliAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server_tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a154-srv-')
        cls.service = MiningService(
            str(Path(cls.server_tmp.name) / 'data'), TOKEN,
            pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant_a = cls.service.auth.create_tenant('A154 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A154 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        measured = '2024-01-01T00:00:00+00:00'
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [
                {'site_id': SITE_A, 'measured_at': measured,
                 'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                 'burn_lph': 4200, 'reserve_l': 50000},
                {'site_id': SITE_A, 'measured_at': '2024-01-01T00:01:00+00:00',
                 'tank_capacity_l': 500000, 'fuel_level_l': 184000,
                 'burn_lph': 4200, 'reserve_l': 50000},
            ], actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [
                {'site_id': SITE_B, 'measured_at': measured,
                 'tank_capacity_l': 500000, 'fuel_level_l': 220000,
                 'burn_lph': 4200, 'reserve_l': 50000},
            ], actor=EMAIL_B, source='manual')
        cls.ids_a = [item['reading']['id'] for item in stored_a]
        cls.ids_b = [item['reading']['id'] for item in stored_b]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.server_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a154-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(self.sessions / 'a.json'),
        }

    def run_cli(self, *args, session_name='a.json', input_text=None):
        env = dict(self.env)
        env['ATLASIQ_SESSION_FILE'] = str(self.sessions / session_name)
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True, env=env,
            cwd=str(self.root), timeout=45)

    def login_cli(self, session_name, email, password):
        result = self.run_cli(
            'login', '--email', email, '--password-stdin', '--json',
            session_name=session_name, input_text=password + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        path = self.sessions / session_name
        self.assertTrue(path.is_file())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        token = json.loads(path.read_text(encoding='utf-8'))['session_cookie']
        combined = result.stdout + result.stderr
        self.assertNotIn(password, combined)
        self.assertNotIn(token, combined)
        self.assertNotIn('atlasiq_pilot_session', combined)
        return token, path

    def assert_clean(self, text, *extra):
        for secret in (PASSWORD_A, PASSWORD_B, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def foreign_from_a(self, tokens):
        return (*tokens, *self.ids_b, self.tenant_b, EMAIL_B, SITE_B)

    def test_real_pilot_only_audit_human_and_json_own_tenant_contract_no_secrets(self):
        token_a, path_a = self.login_cli('a.json', EMAIL_A, PASSWORD_A)
        token_b, _path_b = self.login_cli('b.json', EMAIL_B, PASSWORD_B)
        tokens = (token_a, token_b)
        path_a_before = path_a.read_bytes()

        json_result = self.run_cli('audit', '--json', session_name='a.json')
        self.assertEqual(json_result.returncode, 0, json_result.stderr)
        self.assertEqual(json_result.stderr, '')
        self.assert_clean(json_result.stdout + json_result.stderr, *tokens)
        json_blob = json.dumps(json.loads(json_result.stdout))
        for foreign in self.foreign_from_a(tokens):
            self.assertNotIn(foreign, json_blob)
        payload = json.loads(json_result.stdout.strip())
        self.assertEqual(set(payload), {'items', 'auth_entries'})
        self.assertTrue(payload['items'])
        self.assertTrue(payload['auth_entries'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in payload['auth_entries']))
        self.assertIn('reading_manual',
                      [item['action'] for item in payload['items']])
        self.assertTrue({item['entity_id'] for item in payload['items']}
                        <= set(self.ids_a))
        self.assertTrue(all(item['entity_id'] for item in payload['items']))

        # Exact human-mode format derived from JSON payload, same own-tenant rows.
        human = self.run_cli('audit', session_name='a.json')
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assert_clean(human.stdout + human.stderr, *tokens)
        for foreign in self.foreign_from_a(tokens):
            self.assertNotIn(foreign, human.stdout)
        expected_lines = [
            f"Audit events: {len(payload['items'])} · "
            f"account events: {len(payload['auth_entries'])}"]
        for item in payload['items']:
            expected_lines.append(
                f"{item.get('at')} · {item.get('action')} · "
                f"{item.get('actor')} · entity {item.get('entity_id')}")
        for entry in payload['auth_entries'][:20]:
            expected_lines.append(
                f"{entry.get('at')} · account · {entry.get('event')}")
        self.assertEqual(human.stdout.splitlines(), expected_lines)
        # Session files were read only; both remain 0600 and A bytes unchanged.
        self.assertEqual(path_a.read_bytes(), path_a_before)
        self.assertEqual(path_a.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.sessions / 'b.json').stat().st_mode & 0o777, 0o600)

    def test_audit_unauthenticated_stale_session_and_server_429_clean_errors(self):
        # Missing local session: clean generic exit 4 JSON and human, no secrets/stack.
        absent_json = self.run_cli('audit', '--json', session_name='absent.json')
        self.assertEqual(absent_json.returncode, 4, absent_json.stderr)
        self.assertEqual(absent_json.stdout, '')
        self.assert_clean(absent_json.stdout + absent_json.stderr)
        error = json.loads(absent_json.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 4)
        self.assertEqual(
            error['error'],
            'Not signed in (not signed in). Run: atlasiq login --email <email>')
        absent_human = self.run_cli('audit', session_name='absent.json')
        self.assertEqual(absent_human.returncode, 4)
        self.assertEqual(absent_human.stdout, '')
        self.assertEqual(
            absent_human.stderr,
            'error: Not signed in (not signed in). '
            'Run: atlasiq login --email <email>\n')
        self.assertFalse((self.sessions / 'absent.json').exists())

        # Revoked/stale real session: exit 4 generic sign-in error JSON/human.
        token_a, live_path = self.login_cli('live.json', EMAIL_A, PASSWORD_A)
        stale_path = self.sessions / 'stale.json'
        stale_path.write_bytes(live_path.read_bytes())
        stale_path.chmod(0o600)
        stale_before = stale_path.read_bytes()
        logout = self.run_cli('logout', '--json', session_name='live.json')
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertFalse(live_path.exists())
        stale_json = self.run_cli('audit', '--json', session_name='stale.json')
        self.assertEqual(stale_json.returncode, 4, stale_json.stderr)
        self.assertEqual(stale_json.stdout, '')
        self.assert_clean(stale_json.stdout + stale_json.stderr, token_a)
        error = json.loads(stale_json.stderr)
        self.assertEqual(set(error),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(error['exit_code'], 4)
        self.assertEqual(error['status'], 401)
        self.assertEqual(error['error'],
                         'Sign in with a pilot account to continue.')
        self.assertRegex(error['request_id'], REQUEST_ID_RE)
        stale_human = self.run_cli('audit', session_name='stale.json')
        self.assertEqual(stale_human.returncode, 4)
        self.assertEqual(stale_human.stdout, '')
        self.assertEqual(stale_human.stderr,
                         'error: Sign in with a pilot account to continue.\n')
        self.assert_clean(stale_human.stdout + stale_human.stderr, token_a)
        self.assertEqual(stale_path.read_bytes(), stale_before)

        # Server rejects audit read with 429: human-mode exit 5 clean one-line
        # generic error, no stack/secret, session file untouched.
        token_r, rate_path = self.login_cli('rate.json', EMAIL_A, PASSWORD_A)
        rate_before = rate_path.read_bytes()
        original_limit = self.service.pilot_read_limit
        try:
            self.service.limits.clear()
            self.service.pilot_read_limit = 1
            req = Request(self.base + '/api/pilot/session', headers={
                'Cookie': f'atlasiq_pilot_session={token_r}',
                'Origin': self.base,
                'X-AtlasIQ-Token': self.service.csrf,
            })
            with urlopen(req, timeout=5) as response:
                self.assertEqual(response.status, 200)
            human = self.run_cli('audit', session_name='rate.json')
            self.assertEqual(human.returncode, 5, human.stderr)
            self.assertEqual(human.stdout, '')
            self.assertEqual(
                human.stderr,
                'error: Too many pilot read requests; wait one minute\n')
            self.assert_clean(human.stdout + human.stderr, token_r, token_a)
            self.assertEqual(rate_path.read_bytes(), rate_before)
            self.assertEqual(rate_path.stat().st_mode & 0o777, 0o600)
        finally:
            self.service.pilot_read_limit = original_limit
            self.service.limits.clear()


if __name__ == '__main__':
    unittest.main()

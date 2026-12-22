"""A553 pilot CLI exit-code contract gate (subprocess-only synthetic proof).

Audit first (read-only): ``scripts/atlasiq`` documents exit codes 0 ok, 1
error, 2 usage, 3 unreachable, 4 auth, 5 rejected/not found, 6 server/invalid
response (top-level help epilog and ``cli/SKILL.md``). Existing tests prove
pieces of the matrix (``test_pilot_cli_output_contract.py``,
``test_pilot_cli_error_paths.py``, ``test_pilot_cli_auth_errors.py``,
``test_pilot_cli_config_errors.py``, ``test_pilot_cli_help_honesty_gate.py``,
``test_pilot_cli_usage_diagnostics_gate.py``). This gate consolidates the
four requested documented outcomes across every current pilot subcommand with
fixed secret-free error output and synthetic/read-only scope labels preserved:
success (0), usage error (2), auth failure (4) and server unreachable (3).
The intentional ``doctor`` diagnostic exceptions are pinned explicitly:
reachable with invalid/absent auth exits 0 with ``auth.authenticated:false``;
unreachable exits 3 with its diagnostic report on stdout and empty stderr.

Synthetic local subprocess/loopback/temp-SSD fixtures only: no real accounts,
customers, secrets, external network, provider/LLM calls, deployment, email,
buyer contact, frontend or production edits. **NOT YET READY FOR PILOTS**
retained.
"""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
TOKEN = 'z' * 32
EMAIL = 'a553.synthetic.cli@example.invalid'
PASSWORD = 'synthetic-a553-cli-password-1'
WRONG_PASSWORD = 'synthetic-a553-wrong-password-marker'
TENANT_NAME = 'A553 Synthetic CLI Operator'
SITE = 'a553-synthetic-site'
IMPORT_SITE = 'a553-synthetic-import-site'
COOKIE_MARKER = 'a553-synthetic-cookie-marker'
ENV_SECRET_MARKER = 'A553-SYNTHETIC-ENV-SECRET-MARKER'
STALE_COOKIE_TOKEN = 'a553-stale-session-cookie-marker'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
SCOPE_PREFIX = 'Scope: synthetic pilot demo data only;'
NOT_READY = 'NOT YET READY FOR PILOTS'
NO_SESSION_ERROR = (
    'Not signed in (not signed in). Run: atlasiq login --email <email>')
STALE_SESSION_ERROR = 'Sign in with a pilot account to continue.'
EXIT_LEGEND = (
    'Exit codes: 0 ok, 1 error, 2 usage, 3 unreachable, 4 auth, '
    '5 rejected/not found, 6 server/invalid response.')

READ_ONLY_COMMANDS = (
    ('doctor',),
    ('health',),
    ('sites',),
    ('runway',),
    ('readings', 'list'),
    ('export',),
    ('audit',),
    ('agent-summary',),
    ('operator-summary',),
)
WRITE_COMMANDS = (
    ('login',),
    ('logout',),
    ('readings', 'add'),
    ('import',),
)
MIXED_COMMANDS = (('readings',),)
ALL_HELP_COMMANDS = READ_ONLY_COMMANDS + WRITE_COMMANDS + MIXED_COMMANDS
HELP_DESCRIPTIONS = {
    ('doctor',): 'Check server reachability and local auth state',
    ('health',): 'Read /api/health (no login required)',
    ('login',): 'Sign in and store the session cookie in a 0600 file',
    ('logout',): 'Revoke the server session and remove the local session file',
    ('sites',): 'List own-tenant sites with ingested readings',
    ('runway',): 'Show the runway-first headline and options for one site',
    ('readings',): 'List or add pilot readings',
    ('readings', 'list'): 'List own-tenant readings',
    ('readings', 'add'): 'Add one manual reading',
    ('import',): 'Import a template CSV of readings',
    ('export',): 'Export own-tenant readings as CSV',
    ('audit',): 'Show own-tenant pilot and account audit events',
    ('agent-summary',): 'Read own-tenant synthetic agent summary (read-only)',
    ('operator-summary',): 'Read own-tenant synthetic operator summary (read-only)',
}


def closed_loopback_url():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return f'http://127.0.0.1:{port}'


class PilotCliExitCodeContractGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a553-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.sub_tmp = self.root / 'tmp'
        for directory in (self.home, self.sessions, self.sub_tmp):
            directory.mkdir(mode=0o700)
        self.service = None
        self.server = None
        self.thread = None

    def start_live_server(self):
        data_dir = self.root / 'data'
        data_dir.mkdir(mode=0o700)
        service = MiningService(
            str(data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        if not service.pilot_only:
            raise AssertionError('test server must run pilot-only')
        tenant = service.auth.create_tenant(TENANT_NAME)
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            service.close()

        self.addCleanup(cleanup)
        self.service = service
        self.server = server
        self.thread = thread
        return f'http://127.0.0.1:{server.server_port}'

    def env_for(self, base_url, session_path):
        return {
            'HOME': str(self.home),
            'TMPDIR': str(self.sub_tmp),
            'TMP': str(self.sub_tmp),
            'TEMP': str(self.sub_tmp),
            'LANG': 'C.UTF-8',
            'LC_ALL': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': ENV_SECRET_MARKER,
            'OPENAI_MODEL': '',
            'ATLASIQ_TOKEN': ENV_SECRET_MARKER,
            'ATLASIQ_PASSWORD': ENV_SECRET_MARKER,
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'ATLASIQ_URL': base_url,
            'ATLASIQ_SESSION_FILE': str(session_path),
        }

    def run_cli(self, *args, base_url=None, session_name='session.json',
                input_text=None, env_extra=None):
        session_path = self.sessions / session_name
        env = self.env_for(base_url or closed_loopback_url(), session_path)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(REPO), timeout=45)

    def write_session(self, session_name, base_url, token):
        path = self.sessions / session_name
        path.write_text(json.dumps({
            'base_url': base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': token,
            'principal': {'email': EMAIL, 'tenant_id': 'synthetic-a553'},
            'saved_at': '2026-12-23T00:00:00+00:00',
        }), encoding='utf-8')
        os.chmod(path, 0o600)
        return path

    def write_csv(self, name='a553-import.csv'):
        path = self.root / name
        path.write_text(
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,'
            'reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed\n'
            f'{IMPORT_SITE},2024-01-01T00:00:00+00:00,500000,150000,'
            '3000,40000,,,no\n', encoding='utf-8')
        return path

    def assert_secret_free(self, result, *extra):
        blob = result.stdout + result.stderr
        for marker in (
                PASSWORD, WRONG_PASSWORD, TOKEN, COOKIE_MARKER,
                STALE_COOKIE_TOKEN, ENV_SECRET_MARKER, 'session_cookie',
                'atlasiq_pilot_session', 'Set-Cookie', 'Traceback',
                'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
                *extra):
            self.assertNotIn(marker, blob)
        self.assertIsNone(re.search(
            r'(?i)(?:password|passwd|secret|token|api[_-]?key)\s*[:=]', blob))

    def assert_json_error(self, result, expected_rc, *,
                          allowed_keys=('error', 'exit_code'),
                          required_keys=('error', 'exit_code')):
        self.assertEqual(result.returncode, expected_rc,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_secret_free(result)
        lines = result.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1,
                         'JSON error stderr must be one parseable object')
        payload = json.loads(lines[0])
        self.assertTrue(set(required_keys) <= set(payload))
        self.assertTrue(set(payload) <= set(allowed_keys))
        self.assertEqual(payload['exit_code'], expected_rc)
        self.assertIsInstance(payload['error'], str)
        self.assertTrue(payload['error'].strip())
        return payload

    def assert_json_success(self, result):
        self.assertEqual(result.returncode, 0,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stderr, '')
        payload = json.loads(result.stdout)
        self.assertIsInstance(payload, dict)
        return payload

    @staticmethod
    def normalise(text):
        return re.sub(r'\s+', ' ', text).strip()

    # ---- 0: success matrix + dry-run/idempotent local successes -------------
    def test_success_exit_zero_matrix_and_scope_labels_preserved(self):
        base = self.start_live_server()
        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            base_url=base, session_name='live.json',
            input_text=PASSWORD + '\n')
        payload = self.assert_json_success(login)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['base_url'], base)
        self.assertEqual(payload['principal']['email'], EMAIL)
        self.assert_secret_free(login)
        session_path = self.sessions / 'live.json'
        self.assertTrue(session_path.is_file())
        self.assertEqual(os.stat(session_path).st_mode & 0o777, 0o600)
        cookie = json.loads(session_path.read_text(encoding='utf-8'))[
            'session_cookie']
        self.assertNotIn(cookie, login.stdout + login.stderr)

        # doctor (authenticated) + health.
        doctor = self.assert_json_success(self.run_cli(
            'doctor', '--json', base_url=base, session_name='live.json'))
        self.assertEqual(set(doctor), {'base_url', 'server', 'auth'})
        self.assertTrue(doctor['server']['reachable'])
        self.assertTrue(doctor['auth']['authenticated'])
        health = self.assert_json_success(self.run_cli(
            'health', '--json', base_url=base, session_name='absent.json'))
        self.assertEqual(health.get('status'), 'ok')
        self.assertEqual(health.get('mode'), 'synthetic')

        # readings add (write) success.
        add = self.assert_json_success(self.run_cli(
            'readings', 'add', '--json', base_url=base,
            session_name='live.json',
            *('--site-id', SITE,
              '--measured-at', '2024-01-01T00:00:00+00:00',
              '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
              '--burn-lph', '4200', '--reserve-l', '50000')))
        self.assertIn('reading', add)
        self.assertEqual(add['reading']['site_id'], SITE)

        # import (write) success.
        csv_path = self.write_csv()
        imported = self.assert_json_success(self.run_cli(
            'import', str(csv_path), '--json', base_url=base,
            session_name='live.json'))
        self.assertEqual(imported.get('imported'), 1)

        # Read-only commands success (JSON) + read_only/synthetic labels where
        # the server exposes them.
        sites = self.assert_json_success(self.run_cli(
            'sites', '--json', base_url=base, session_name='live.json'))
        self.assertIn(SITE, [item['site_id'] for item in sites['items']])
        self.assertIn(IMPORT_SITE,
                      [item['site_id'] for item in sites['items']])
        readings = self.assert_json_success(self.run_cli(
            'readings', 'list', '--json', base_url=base,
            session_name='live.json'))
        self.assertGreaterEqual(readings['count'], 2)
        runway = self.assert_json_success(self.run_cli(
            'runway', SITE, '--json', base_url=base,
            session_name='live.json'))
        self.assertIn('headline', runway)
        self.assertIn('options', runway)
        export = self.assert_json_success(self.run_cli(
            'export', '--json', base_url=base, session_name='live.json'))
        self.assertGreaterEqual(export['row_count'], 2)
        self.assertIn('csv', export)
        audit = self.assert_json_success(self.run_cli(
            'audit', '--json', base_url=base, session_name='live.json'))
        self.assertIn('items', audit)
        agent = self.assert_json_success(self.run_cli(
            'agent-summary', '--json', base_url=base,
            session_name='live.json'))
        self.assertIs(agent.get('read_only'), True)
        self.assertIs(agent.get('synthetic_only'), True)
        self.assertIs(agent.get('not_yet_ready_for_pilots'), True)
        operator = self.assert_json_success(self.run_cli(
            'operator-summary', '--json', base_url=base,
            session_name='live.json'))
        self.assertIs(operator.get('read_only'), True)
        self.assertIs(operator.get('synthetic_only'), True)
        self.assertIs(operator.get('not_yet_ready_for_pilots'), True)

        # logout success removes the session file.
        logout = self.assert_json_success(self.run_cli(
            'logout', '--json', base_url=base, session_name='live.json'))
        self.assertEqual(logout, {'status': 'signed_out',
                                  'server_revoked': True})
        self.assertFalse(session_path.exists())

        # Local-only success paths: dry-run add/import never contact the server
        # (closed loopback URL) and idempotent logout without session exits 0.
        closed = closed_loopback_url()
        dry_add = self.assert_json_success(self.run_cli(
            'readings', 'add', '--dry-run', '--json', base_url=closed,
            session_name='dry.json',
            *('--site-id', SITE,
              '--measured-at', '2024-01-01T00:00:00+00:00',
              '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
              '--burn-lph', '4200', '--reserve-l', '50000')))
        self.assertIs(dry_add.get('dry_run'), True)
        dry_import = self.assert_json_success(self.run_cli(
            'import', str(csv_path), '--dry-run', '--json', base_url=closed,
            session_name='dry-import.json'))
        self.assertIs(dry_import.get('dry_run'), True)
        idempotent_logout = self.assert_json_success(self.run_cli(
            'logout', '--json', base_url=closed, session_name='absent.json'))
        self.assertEqual(idempotent_logout['status'], 'signed_out')
        self.assertIs(idempotent_logout['server_revoked'], False)
        self.assertFalse((self.sessions / 'absent.json').exists())

        # Help exit 0 and synthetic/read-only (or write/auth) scope labels are
        # preserved for every pilot subcommand; help stays deterministic and
        # leak-free on a closed URL with secret-looking env markers.
        self.assertEqual(set(ALL_HELP_COMMANDS),
                         set(READ_ONLY_COMMANDS) | set(WRITE_COMMANDS)
                         | set(MIXED_COMMANDS))
        for args in ALL_HELP_COMMANDS:
            with self.subTest(help_command=args):
                first = self.run_cli(
                    *args, '--help', base_url=closed, session_name='help.json')
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(first.stderr, '')
                self.assert_secret_free(first)
                text = self.normalise(first.stdout)
                self.assertIn(f'usage: atlasiq {" ".join(args)}', text)
                self.assertIn(HELP_DESCRIPTIONS[args], text)
                self.assertIn(SCOPE_PREFIX, text)
                self.assertIn(NOT_READY, text)
                if args in READ_ONLY_COMMANDS:
                    self.assertIn('read-only server access', text)
                    self.assertIn('no server mutation', text)
                    self.assertNotIn('not read-only', text)
                elif args in WRITE_COMMANDS:
                    self.assertIn('write/auth command', text)
                    self.assertIn('not read-only', text)
                    self.assertIn(
                        'changes server or local session data as described',
                        text)
                    self.assertNotIn('no server mutation', text)
                else:
                    self.assertIn('list is read-only', text)
                    self.assertIn('add writes data', text)
                self.assertFalse((self.sessions / 'help.json').exists())
        top = self.run_cli(
            '--help', base_url=closed, session_name='help.json')
        top_again = self.run_cli(
            '--help', base_url=closed, session_name='help.json')
        self.assertEqual(top.returncode, 0, top.stderr)
        self.assertEqual(top_again.returncode, 0, top_again.stderr)
        self.assertEqual(top.stdout, top_again.stdout)
        self.assertEqual(top.stderr, '')
        self.assert_secret_free(top)
        top_text = self.normalise(top.stdout)
        self.assertIn(EXIT_LEGEND, top_text)
        for command in (
                'doctor', 'health', 'login', 'logout', 'sites', 'runway',
                'readings', 'import', 'export', 'audit', 'agent-summary',
                'operator-summary'):
            self.assertIn(command, top_text)

    # ---- 2: usage error matrix (local, no network) -------------------------
    def test_usage_error_exit_two_matrix_is_local_deterministic_and_secret_free(self):
        closed = closed_loopback_url()
        json_cases = (
            ('doctor_unknown_option', ('doctor', '--bogus', '--json')),
            ('health_unexpected_flag', ('health', '--limit', '5', '--json')),
            ('login_missing_email', ('login', '--json')),
            ('logout_extra_positional', ('logout', 'extra', '--json')),
            ('sites_rejected_delete', ('sites', '--delete', '--json')),
            ('runway_missing_site', ('runway', '--json')),
            ('readings_missing_action', ('readings', '--json')),
            ('readings_list_bad_limit', (
                'readings', 'list', '--limit', '0', '--json')),
            ('readings_add_missing_fields', (
                'readings', 'add', '--site-id', 's', '--json')),
            ('import_missing_csv', ('import', '--json')),
            ('export_extra_positional', ('export', 'extra', '--json')),
            ('audit_bad_limit', ('audit', '--limit', '0', '--json')),
            ('agent_summary_extra_positional', (
                'agent-summary', 'extra', '--json')),
            ('operator_summary_unexpected_flag', (
                'operator-summary', '--limit', '5', '--json')),
            ('unknown_command_secret_value', (
                'not-a-command', ENV_SECRET_MARKER, '--json')),
            ('unknown_readings_action_secret_value', (
                'readings', 'token=' + ENV_SECRET_MARKER, '--json')),
            ('unknown_option_secret_value', (
                'health', '--token=' + ENV_SECRET_MARKER, '--json')),
            ('no_command_json', ('--json',)),
        )
        first_results = {}
        for label, args in json_cases:
            with self.subTest(case=label):
                result = self.run_cli(
                    *args, base_url=closed, session_name='usage.json')
                first_results[label] = (args, result)
                self.assert_json_error(result, 2)
                self.assertNotIn(ENV_SECRET_MARKER,
                                 result.stdout + result.stderr)
                self.assert_not_traceback(result)
                self.assertFalse((self.sessions / 'usage.json').exists())
            # Closed URL would be exit 3 if any network attempt happened; the
            # deterministic exit 2 proves parser/local rejection happened first.
        for label in (
                'unknown_command_secret_value',
                'readings_list_bad_limit',
                'login_missing_email',
                'operator_summary_unexpected_flag',
        ):
            args, first = first_results[label]
            with self.subTest(deterministic_usage=label):
                second = self.run_cli(
                    *args, base_url=closed, session_name='usage.json')
                self.assert_json_error(second, 2)
                self.assertEqual(first.returncode, second.returncode)
                self.assertEqual(first.stdout, second.stdout)
                self.assertEqual(first.stderr, second.stderr)

        human_cases = (
            ('readings_list_bad_limit', (
                'readings', 'list', '--limit', '0')),
            ('login_missing_email', ('login',)),
            ('unknown_command_secret_value', (
                'not-a-command', ENV_SECRET_MARKER)),
            ('sites_rejected_delete', ('sites', '--delete')),
        )
        for label, args in human_cases:
            with self.subTest(human_case=label):
                result = self.run_cli(
                    *args, base_url=closed, session_name='usage.json')
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout,
                                  result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_secret_free(result)
                self.assertNotIn(ENV_SECRET_MARKER,
                                 result.stdout + result.stderr)
                self.assert_not_traceback(result)
                self.assertIn('usage: atlasiq', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertFalse((self.sessions / 'usage.json').exists())

    # ---- 4: auth failure matrix (reachable server) -------------------------
    def test_auth_failure_exit_four_matrix_fixed_secret_free(self):
        base = self.start_live_server()
        protected_reads = (
            ('sites', ('sites', '--json')),
            ('runway', ('runway', SITE, '--json')),
            ('readings_list', ('readings', 'list', '--json')),
            ('export', ('export', '--json')),
            ('audit', ('audit', '--json')),
            ('agent_summary', ('agent-summary', '--json')),
            ('operator_summary', ('operator-summary', '--json')),
        )
        for label, args in protected_reads:
            with self.subTest(no_session=label):
                result = self.run_cli(
                    *args, base_url=base, session_name='missing.json')
                payload = self.assert_json_error(result, 4)
                self.assertEqual(payload['error'], NO_SESSION_ERROR)
                self.assertEqual(payload['exit_code'], 4)
                self.assertFalse((self.sessions / 'missing.json').exists())

        # Stale/revoked server-side cookie -> 401 -> fixed 4.
        stale_path = self.write_session(
            'stale.json', base, STALE_COOKIE_TOKEN)
        for label, args in (
                ('sites', ('sites', '--json')),
                ('audit', ('audit', '--json')),
                ('readings_list', ('readings', 'list', '--json')),
                ('export', ('export', '--json')),
                ('agent_summary', ('agent-summary', '--json')),
                ('operator_summary', ('operator-summary', '--json')),
        ):
            with self.subTest(stale=label):
                result = self.run_cli(
                    *args, base_url=base, session_name='stale.json')
                payload = self.assert_json_error(
                    result, 4,
                    allowed_keys=('error', 'exit_code', 'status', 'request_id'))
                self.assertEqual(payload['exit_code'], 4)
                self.assertEqual(payload['error'], STALE_SESSION_ERROR)
                self.assertEqual(payload['status'], 401)
                self.assertIn('request_id', payload)
                self.assertNotIn(STALE_COOKIE_TOKEN,
                                 result.stdout + result.stderr)
        self.assertTrue(stale_path.is_file())

        # Human mode auth failures keep stdout empty and stderr generic.
        human_no_session = self.run_cli(
            'sites', base_url=base, session_name='missing.json')
        self.assertEqual(human_no_session.returncode, 4)
        self.assertEqual(human_no_session.stdout, '')
        self.assertEqual(human_no_session.stderr,
                         f'error: {NO_SESSION_ERROR}\n')
        self.assert_secret_free(human_no_session)
        human_stale = self.run_cli(
            'sites', base_url=base, session_name='stale.json')
        self.assertEqual(human_stale.returncode, 4)
        self.assertEqual(human_stale.stdout, '')
        self.assertEqual(human_stale.stderr,
                         f'error: {STALE_SESSION_ERROR}\n')
        self.assert_secret_free(human_stale)

        # Wrong-password login: HTTP 401 -> exit 4, generic error, no session.
        wrong = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            base_url=base, session_name='wrong.json',
            input_text=WRONG_PASSWORD + '\n')
        payload = self.assert_json_error(
            wrong, 4,
            allowed_keys=('error', 'exit_code', 'status', 'request_id'))
        self.assertEqual(payload['error'], 'Invalid email or password')
        self.assertEqual(payload['status'], 401)
        self.assertNotIn(EMAIL, wrong.stdout + wrong.stderr)
        self.assertFalse((self.sessions / 'wrong.json').exists())

        # Write commands with no session still exit 4 against a reachable
        # server and leave no reading/session side effect.
        add_args = (
            'readings', 'add', '--json', '--site-id', SITE,
            '--measured-at', '2024-01-01T00:00:00+00:00',
            '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
            '--burn-lph', '4200', '--reserve-l', '50000')
        for label, args, input_text in (
                ('readings_add', add_args, None),
                ('import', ('import', str(self.write_csv()), '--json'), None),
        ):
            with self.subTest(no_session_write=label):
                result = self.run_cli(
                    *args, base_url=base, session_name='missing.json',
                    input_text=input_text)
                payload = self.assert_json_error(result, 4)
                self.assertEqual(payload['error'], NO_SESSION_ERROR)
                self.assertFalse((self.sessions / 'missing.json').exists())

        # Prove the rejected write added no reading: login and list.
        login = self.assert_json_success(self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            base_url=base, session_name='check.json',
            input_text=PASSWORD + '\n'))
        self.assertEqual(login['status'], 'authenticated')
        readings = self.assert_json_success(self.run_cli(
            'readings', 'list', '--json', base_url=base,
            session_name='check.json'))
        self.assertEqual(readings['count'], 0)

        # doctor with stale cookie is the documented diagnostic exception:
        # reachable -> exit 0, auth.authenticated false, not exit 4.
        doctor = self.assert_json_success(self.run_cli(
            'doctor', '--json', base_url=base, session_name='stale.json'))
        self.assertTrue(doctor['server']['reachable'])
        self.assertIs(doctor['auth']['authenticated'], False)
        self.assertEqual(doctor['auth']['reason'], STALE_SESSION_ERROR)
        self.assertEqual(doctor['auth']['status'], 401)

    # ---- 3: server-unreachable matrix (closed loopback + session) ----------
    def test_unreachable_exit_three_matrix_diagnostic_exception_and_secret_free(self):
        closed = closed_loopback_url()
        session = self.write_session(
            'unreachable.json', closed, COOKIE_MARKER)
        original_bytes = session.read_bytes()
        original_mode = os.stat(session).st_mode & 0o777

        read_commands = (
            ('sites', ('sites', '--json')),
            ('runway', ('runway', SITE, '--json')),
            ('readings_list', ('readings', 'list', '--json')),
            ('export', ('export', '--json')),
            ('audit', ('audit', '--json')),
            ('agent_summary', ('agent-summary', '--json')),
            ('operator_summary', ('operator-summary', '--json')),
        )
        for label, args in read_commands:
            with self.subTest(unreachable_read=label):
                result = self.run_cli(
                    *args, base_url=closed, session_name='unreachable.json')
                payload = self.assert_json_error(result, 3)
                self.assertEqual(payload['exit_code'], 3)
                self.assertTrue(payload['error'].startswith(
                    f'Cannot reach AtlasIQ server at {closed}:'))
                self.assertNotIn(COOKIE_MARKER,
                                 result.stdout + result.stderr)

        export_path = self.root / 'a553-no-export.csv'
        write_commands = (
            ('logout', ('logout', '--json'), None),
            ('readings_add', (
                'readings', 'add', '--json', '--site-id', SITE,
                '--measured-at', '2024-01-01T00:00:00+00:00',
                '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
                '--burn-lph', '4200', '--reserve-l', '50000'), None),
            ('import', ('import', str(self.write_csv()), '--json'), None),
            ('export_output', (
                'export', '-o', str(export_path), '--json'), None),
        )
        for label, args, input_text in write_commands:
            with self.subTest(unreachable_write=label):
                result = self.run_cli(
                    *args, base_url=closed, session_name='unreachable.json',
                    input_text=input_text)
                payload = self.assert_json_error(result, 3)
                self.assertEqual(payload['exit_code'], 3)
                self.assertTrue(payload['error'].startswith(
                    f'Cannot reach AtlasIQ server at {closed}:'))
                self.assertNotIn(COOKIE_MARKER,
                                 result.stdout + result.stderr)
        self.assertFalse(export_path.exists())

        # login with password sentinel: exit 3, no password echo, no session.
        password_probe = 'a553-unreachable-password-marker'
        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            base_url=closed, session_name='new.json',
            input_text=password_probe + '\n')
        payload = self.assert_json_error(login, 3)
        self.assertTrue(payload['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed}:'))
        self.assertNotIn(password_probe, login.stdout + login.stderr)
        self.assertFalse((self.sessions / 'new.json').exists())

        # health has no auth: closed port -> exit 3 stderr JSON, empty stdout.
        health = self.run_cli(
            'health', '--json', base_url=closed, session_name='absent.json')
        payload = self.assert_json_error(health, 3)
        self.assertTrue(payload['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed}:'))
        human_health = self.run_cli(
            'health', base_url=closed, session_name='absent.json')
        self.assertEqual(human_health.returncode, 3)
        self.assertEqual(human_health.stdout, '')
        self.assertTrue(human_health.stderr.startswith(
            f'error: Cannot reach AtlasIQ server at {closed}:'))
        self.assertEqual(len(human_health.stderr.splitlines()), 1)
        self.assert_secret_free(human_health)

        # doctor unreachable is the documented diagnostic exception: exit 3,
        # JSON diagnostic on STDOUT, empty stderr, no top-level error/exit_code.
        doctor_json = self.run_cli(
            'doctor', '--json', base_url=closed, session_name='absent.json')
        self.assertEqual(doctor_json.returncode, 3, doctor_json.stderr)
        self.assertEqual(doctor_json.stderr, '')
        self.assert_secret_free(doctor_json)
        diagnostic = json.loads(doctor_json.stdout)
        self.assertEqual(set(diagnostic), {'base_url', 'server', 'auth'})
        self.assertEqual(diagnostic['base_url'], closed)
        self.assertIs(diagnostic['server']['reachable'], False)
        self.assertTrue(diagnostic['server']['error'].startswith(
            f'Cannot reach AtlasIQ server at {closed}:'))
        self.assertEqual(diagnostic['auth'], {
            'authenticated': False, 'reason': 'server unreachable'})
        doctor_human = self.run_cli(
            'doctor', base_url=closed, session_name='absent.json')
        self.assertEqual(doctor_human.returncode, 3)
        self.assertEqual(doctor_human.stderr, '')
        lines = doctor_human.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], f'server: unreachable ({closed})')
        self.assertTrue(lines[1].startswith(
            f'auth: unknown (Cannot reach AtlasIQ server at {closed}:'))
        self.assert_secret_free(doctor_human)

        # Human unreachable error for a normal command stays stderr-only.
        human_sites = self.run_cli(
            'sites', base_url=closed, session_name='unreachable.json')
        self.assertEqual(human_sites.returncode, 3)
        self.assertEqual(human_sites.stdout, '')
        self.assertTrue(human_sites.stderr.startswith(
            f'error: Cannot reach AtlasIQ server at {closed}:'))
        self.assertEqual(len(human_sites.stderr.splitlines()), 1)
        self.assert_secret_free(human_sites)

        # Failed unreachable calls never mutate the existing 0600 session file.
        self.assertTrue(session.is_file())
        self.assertEqual(session.read_bytes(), original_bytes)
        self.assertEqual(os.stat(session).st_mode & 0o777, original_mode)

        # logout with no local session is intentionally local/idempotent: exit
        # 0 even when the configured server is unreachable; no session created.
        logout = self.assert_json_success(self.run_cli(
            'logout', '--json', base_url=closed, session_name='absent.json'))
        self.assertEqual(logout['status'], 'signed_out')
        self.assertIs(logout['server_revoked'], False)
        self.assertFalse((self.sessions / 'absent.json').exists())

    @staticmethod
    def assert_not_traceback(result):
        blob = result.stdout + result.stderr
        for marker in STACK_MARKERS:
            if marker in blob:
                raise AssertionError(f'stack marker leaked: {marker}')


if __name__ == '__main__':
    unittest.main()

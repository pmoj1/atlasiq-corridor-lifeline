"""A508 pilot CLI + A499-A503 agent cross-lane integration gate.

Audit of ``scripts/atlasiq`` before writing this file:
- The CLI is stdlib-only and exposes exactly the existing pilot HTTP commands
  (doctor/health/login/logout/sites/runway/readings {list,add}/import/export/
  audit); it has no agent-module commands imported or wired.
- Read-only/status commands call only ``ATLASIQ_URL`` (default loopback) and
  never import frontend/dashboard modules. CSRF comes from the public JSON
  bootstrap; the HTML fallback is only an HTTP page fallback, not a local
  frontend-file read.
- Real break proven in parser diagnostics: unknown commands/actions and
  unknown options echoed arbitrary caller text from argparse (for example a
  secret-like unknown command string appeared verbatim in stderr). Smallest
  CLI fix: ``JsonArgumentParser.error`` now strips caller-supplied values and
  emits fixed secret-free diagnostic prefixes (still keeping the documented
  ``invalid choice``/``unrecognized arguments`` wording and exit code 2).

All tests are synthetic/local-only: temp dirs/SQLite, in-process loopback
MiningService, a closed loopback port for no-network parser/dry-run checks,
and fake env markers. No live network, provider calls, deployment, real
accounts, frontend edits or secrets in code/logs. Tests only touch the CLI and
backend in read/dry-run paths; frontend asset bytes are hashed before/after.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline.mining_server import MiningService

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
FRONTEND_DIR = REPO / 'corridor_lifeline' / 'dashboard_assets'
AGENT_MODULES = (
    'pilot_signal_watcher.py',
    'pilot_access_agent.py',
    'pilot_decision_briefs.py',
    'pilot_closure_predictor.py',
    'pilot_supplier_chaser.py',
    'pilot_agent_facade.py',
)
EMAIL = 'a508.synthetic.cli@example.invalid'
PASSWORD = 'synthetic-a508-cli-password-1'
TENANT_NAME = 'A508 Synthetic CLI Operator'
SITE = 'a508-synthetic-site'
SECRET_MARKER = 'A508-SYNTHETIC-SECRET-MARKER-91'
SECRET_EMAIL = 'a508-secret-person@example.invalid'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def closed_loopback_url():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return f'http://127.0.0.1:{port}'


def frontend_hashes():
    return {
        str(path.relative_to(REPO)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(FRONTEND_DIR.rglob('*'))
        if path.is_file()
    }


class PilotCliAgentGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a508-')
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.tenant_id = cls.service.auth.create_tenant(TENANT_NAME)
        cls.service.auth.create_user(
            cls.tenant_id, EMAIL, PASSWORD, 'admin')
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f'http://127.0.0.1:{cls.server.server_port}'
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with opener.open(cls.base_url + '/api/health', timeout=2) as resp:
                    if resp.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        else:
            raise AssertionError('local synthetic pilot backend did not start')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.data = tempfile.TemporaryDirectory(prefix='atlasiq-a508-test-')
        self.addCleanup(self.data.cleanup)
        self.root = Path(self.data.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'

    def env_for(self, base_url, *, session_path=None):
        env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': SECRET_MARKER,
            'OPENAI_MODEL': '',
            'ATLASIQ_TOKEN': SECRET_MARKER,
            'ATLASIQ_PASSWORD': SECRET_MARKER,
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'ATLASIQ_URL': base_url,
            'ATLASIQ_SESSION_FILE': str(session_path or self.session_path),
        }
        return env

    def run_cli(self, *args, base_url=None, input_text=None,
                session_path=None, env_extra=None, timeout=45):
        env = self.env_for(
            base_url or closed_loopback_url(), session_path=session_path)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(REPO), timeout=timeout)

    def assert_secret_free(self, *texts):
        blob = '\n'.join(texts)
        for marker in (PASSWORD, SECRET_MARKER, SECRET_EMAIL,
                       self.service.csrf, 'session_cookie',
                       *STACK_MARKERS):
            self.assertNotIn(marker, blob)
        self.assertNotIn('token=', blob)
        self.assertNotIn('password:', blob.lower())

    def assert_json_error(self, result, expected_exit, expected_prefix):
        self.assertEqual(result.returncode, expected_exit, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_secret_free(result.stdout, result.stderr)
        payload = json.loads(result.stderr)
        self.assertEqual(set(payload), {'error', 'exit_code'})
        self.assertEqual(payload['exit_code'], expected_exit)
        self.assertIsInstance(payload['error'], str)
        self.assertIn(expected_prefix, payload['error'])
        return payload

    def test_cli_source_is_stdlib_only_frontend_free_and_agent_isolated(self):
        self.assertTrue(os.access(CLI_SCRIPT, os.X_OK))
        source = CLI_SCRIPT.read_text(encoding='utf-8')
        for token in (
                'dashboard_assets', 'frontend', 'website', 'pilot.html',
                'pilot.js', 'pilot.css', 'mining.js', '/assets/'):
            self.assertNotIn(token, source.lower())
        tree = ast.parse(source)
        imported = set()
        string_urls = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.match(r'^https?://', node.value):
                    string_urls.append(node.value)
        self.assertLessEqual(imported, {
            'argparse', 'csv', 'datetime', 'getpass', 'hashlib', 'html',
            'http', 'io', 'ipaddress', 'json', 'os', 'pathlib', 're', 'sys',
            'tempfile', 'urllib',
        })
        self.assertFalse(imported & {
            'requests', 'socket', 'webbrowser', 'subprocess', 'fastapi',
            'playwright', 'selenium',
        })
        self.assertTrue(string_urls)
        for value in string_urls:
            parsed = urllib.parse.urlsplit(value)
            self.assertIn(parsed.hostname, ('127.0.0.1', 'localhost'), value)
        self.assertEqual(
            urllib.parse.urlsplit(next(
                value for value in string_urls
                if value.endswith('8780'))).hostname,
            '127.0.0.1')
        # The five A499-A503 agent modules are present in the landed tree
        # but the CLI deliberately exposes none of them as commands/imports.
        for module in AGENT_MODULES:
            self.assertTrue((REPO / 'corridor_lifeline' / module).is_file())
            self.assertNotIn(module[:-3], source)
        for agent_command in (
                'watcher', 'access-agent', 'decision-brief', 'predictor',
                'chaser', 'facade'):
            self.assertNotIn(agent_command, source.lower())

    def test_help_and_unknown_commands_fixed_secret_free_errors_no_network(self):
        before_frontend = frontend_hashes()
        help_result = self.run_cli('--help')
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertEqual(help_result.stderr, '')
        for command in (
                'doctor', 'health', 'login', 'logout', 'sites', 'runway',
                'readings', 'import', 'export', 'audit'):
            self.assertIn(command, help_result.stdout)
        for absent in ('watcher', 'access-agent', 'predictor', 'chaser'):
            self.assertNotIn(absent, help_result.stdout)
        for args in (
                ('health', '--help'), ('doctor', '--help'),
                ('readings', '--help'), ('readings', 'list', '--help'),
                ('readings', 'add', '--help'), ('export', '--help'),
                ('audit', '--help')):
            with self.subTest(help_args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assertIn('usage: atlasiq', result.stdout)

        # Closed loopback URL proves parser failures never touch network.
        unknown = self.run_cli(
            '--json', 'token=' + SECRET_MARKER)
        payload = self.assert_json_error(
            unknown, 2, 'argument COMMAND: invalid choice')
        self.assertEqual(payload['error'], 'argument COMMAND: invalid choice')
        human_unknown = self.run_cli('token=' + SECRET_MARKER)
        self.assertEqual(human_unknown.returncode, 2)
        self.assertEqual(human_unknown.stdout, '')
        self.assertIn('usage: atlasiq', human_unknown.stderr)
        self.assertIn('invalid choice', human_unknown.stderr)
        self.assert_secret_free(human_unknown.stderr)

        action = self.run_cli(
            '--json', 'readings', 'token=' + SECRET_MARKER)
        self.assert_json_error(
            action, 2, 'argument ACTION: invalid choice')
        option = self.run_cli(
            '--json', 'health', '--email=' + SECRET_EMAIL)
        self.assert_json_error(option, 2, 'unrecognized arguments')
        self.assertEqual(before_frontend, frontend_hashes())

    def test_dry_run_commands_local_only_do_not_touch_network_or_frontend(self):
        before_frontend = frontend_hashes()
        measured = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        add = self.run_cli(
            'readings', 'add', '--dry-run', '--json',
            '--site-id', SITE, '--measured-at', measured,
            '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
            '--burn-lph', '4200', '--reserve-l', '50000')
        self.assertEqual(add.returncode, 0, add.stderr)
        self.assertEqual(add.stderr, '')
        self.assert_secret_free(add.stdout)
        add_payload = json.loads(add.stdout)
        self.assertIs(add_payload['dry_run'], True)
        self.assertEqual(add_payload['method'], 'POST')
        self.assertEqual(add_payload['path'], '/api/pilot/readings')
        self.assertEqual(add_payload['payload']['site_id'], SITE)
        self.assertEqual(add_payload['payload']['fuel_level_l'], '185000')

        csv_path = self.root / 'synthetic-a508.csv'
        csv_body = (
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
            'next_delivery_at,next_delivery_l,delivery_confirmed\n'
            f'{SITE},{measured},500000,185000,4200,50000,,,\n')
        csv_path.write_text(csv_body, encoding='utf-8')
        csv_bytes = csv_path.read_bytes()
        imp = self.run_cli('import', str(csv_path), '--dry-run', '--json')
        self.assertEqual(imp.returncode, 0, imp.stderr)
        self.assertEqual(imp.stderr, '')
        self.assert_secret_free(imp.stdout)
        imp_payload = json.loads(imp.stdout)
        self.assertIs(imp_payload['dry_run'], True)
        self.assertEqual(imp_payload['method'], 'POST')
        self.assertEqual(imp_payload['path'], '/api/pilot/readings/import')
        self.assertEqual(imp_payload['bytes'], len(csv_bytes))
        self.assertEqual(imp_payload['rows'], 1)
        self.assertEqual(csv_path.read_bytes(), csv_bytes)

        logout = self.run_cli('logout', '--json')
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertEqual(logout.stderr, '')
        self.assert_secret_free(logout.stdout)
        logout_payload = json.loads(logout.stdout)
        self.assertEqual(logout_payload['status'], 'signed_out')
        self.assertIs(logout_payload['server_revoked'], False)
        self.assertFalse(self.session_path.exists())
        self.assertEqual(before_frontend, frontend_hashes())

    def test_cli_status_read_only_and_lifecycle_against_current_backend(self):
        before_frontend = frontend_hashes()
        base = self.base_url

        health = self.run_cli('health', '--json', base_url=base)
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(health.stderr, '')
        self.assert_secret_free(health.stdout)
        health_payload = json.loads(health.stdout)
        self.assertEqual(health_payload['status'], 'ok')
        self.assertIn('AtlasIQ', health_payload['service'])
        self.assertEqual(health_payload['mode'], 'synthetic')

        doctor_unauth = self.run_cli('doctor', '--json', base_url=base)
        self.assertEqual(doctor_unauth.returncode, 0, doctor_unauth.stderr)
        self.assertEqual(doctor_unauth.stderr, '')
        self.assert_secret_free(doctor_unauth.stdout)
        doctor_payload = json.loads(doctor_unauth.stdout)
        self.assertIs(doctor_payload['server']['reachable'], True)
        self.assertIs(doctor_payload['server']['ok'], True)
        self.assertIs(doctor_payload['auth']['authenticated'], False)

        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            base_url=base, input_text=PASSWORD + '\n')
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertEqual(login.stderr, '')
        self.assert_secret_free(login.stdout)
        login_payload = json.loads(login.stdout)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['email'], EMAIL)
        self.assertEqual(login_payload['session_file'], str(self.session_path))
        self.assertTrue(self.session_path.is_file())
        self.assertEqual(
            stat.S_IMODE(self.session_path.stat().st_mode), 0o600)
        session_text = self.session_path.read_text(encoding='utf-8')
        self.assertNotIn(PASSWORD, session_text)
        session_data = json.loads(session_text)
        self.assertEqual(session_data['base_url'], base)
        self.assertNotIn(session_data['session_cookie'], login.stdout + login.stderr)

        doctor = self.run_cli('doctor', '--json', base_url=base)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertEqual(doctor.stderr, '')
        self.assert_secret_free(doctor.stdout)
        doctor_auth = json.loads(doctor.stdout)
        self.assertIs(doctor_auth['auth']['authenticated'], True)
        self.assertEqual(doctor_auth['auth']['principal']['email'], EMAIL)

        measured = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        added = self.run_cli(
            'readings', 'add', '--json', '--site-id', SITE,
            '--measured-at', measured, '--tank-capacity-l', '500000',
            '--fuel-level-l', '185000', '--burn-lph', '4200',
            '--reserve-l', '50000', base_url=base)
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertEqual(added.stderr, '')
        self.assert_secret_free(added.stdout)
        added_payload = json.loads(added.stdout)
        reading_id = added_payload['reading']['id']
        self.assertTrue(reading_id.startswith('rd_'))
        self.assertEqual(added_payload['reading']['site_id'], SITE)
        self.assertRegex(added_payload['audit'].get('request_id', ''), r'^[0-9a-f]{32}$')

        sites = self.run_cli('sites', '--json', base_url=base)
        self.assertEqual(sites.returncode, 0, sites.stderr)
        self.assertEqual(sites.stderr, '')
        self.assert_secret_free(sites.stdout)
        sites_payload = json.loads(sites.stdout)
        site_ids = {item['site_id'] for item in sites_payload['items']}
        self.assertIn(SITE, site_ids)
        self.assertGreaterEqual(sites_payload['count'], 1)

        readings = self.run_cli('readings', 'list', '--json', base_url=base)
        self.assertEqual(readings.returncode, 0, readings.stderr)
        self.assertEqual(readings.stderr, '')
        self.assert_secret_free(readings.stdout)
        readings_payload = json.loads(readings.stdout)
        self.assertGreaterEqual(readings_payload['count'], 1)
        self.assertTrue(any(
            item.get('id') == reading_id and item.get('site_id') == SITE
            for item in readings_payload['items']))

        runway = self.run_cli('runway', SITE, '--json', base_url=base)
        self.assertEqual(runway.returncode, 0, runway.stderr)
        self.assertEqual(runway.stderr, '')
        self.assert_secret_free(runway.stdout)
        runway_payload = json.loads(runway.stdout)
        self.assertEqual(runway_payload['site_id'], SITE)
        self.assertIs(runway_payload['stale'], False)
        self.assertIs(runway_payload['future_clock_skew'], False)
        self.assertIsInstance(runway_payload['runway'], dict)
        self.assertIsInstance(runway_payload['options'], dict)
        self.assertIsInstance(runway_payload['headline'], str)
        self.assertTrue(runway_payload['headline'])

        export = self.run_cli('export', '--json', base_url=base)
        self.assertEqual(export.returncode, 0, export.stderr)
        self.assertEqual(export.stderr, '')
        self.assert_secret_free(export.stdout)
        export_payload = json.loads(export.stdout)
        self.assertGreater(export_payload['bytes'], 0)
        self.assertGreaterEqual(export_payload['row_count'], 1)
        self.assertIn(SITE, export_payload['csv'])
        self.assertRegex(export_payload['sha256'], r'^[0-9a-f]{64}$')

        out_path = self.root / 'a508-export.csv'
        export_file = self.run_cli(
            'export', '--site', SITE, '-o', str(out_path), '--json',
            base_url=base)
        self.assertEqual(export_file.returncode, 0, export_file.stderr)
        self.assertEqual(export_file.stderr, '')
        self.assert_secret_free(export_file.stdout)
        self.assertTrue(out_path.is_file())
        self.assertIn(SITE, out_path.read_text(encoding='utf-8'))

        audit = self.run_cli('audit', '--json', base_url=base)
        self.assertEqual(audit.returncode, 0, audit.stderr)
        self.assertEqual(audit.stderr, '')
        self.assert_secret_free(audit.stdout)
        audit_payload = json.loads(audit.stdout)
        self.assertTrue(any(
            item.get('action') == 'reading_manual'
            for item in audit_payload['items']))
        self.assertTrue(any(
            'login_succeeded' in str(entry.get('event'))
            for entry in audit_payload.get('auth_entries', [])))

        logout = self.run_cli('logout', '--json', base_url=base)
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertEqual(logout.stderr, '')
        self.assert_secret_free(logout.stdout)
        logout_payload = json.loads(logout.stdout)
        self.assertEqual(logout_payload['status'], 'signed_out')
        self.assertIs(logout_payload['server_revoked'], True)
        self.assertFalse(self.session_path.exists())

        unauth = self.run_cli('sites', '--json', base_url=base)
        error = self.assert_json_error(unauth, 4, 'Not signed in')
        self.assertEqual(error['exit_code'], 4)
        self.assertEqual(before_frontend, frontend_hashes())

    def test_read_only_agent_facade_is_tenant_scoped_and_never_mutates(self):
        facade_path = self.root / 'a508-agent-facade.sqlite3'
        fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        with facade.PilotAgentFacade(
                facade_path, now=lambda: fixed_now) as subject:
            self.assertEqual(
                subject.facade_info()['agent_order'], list(facade.AGENT_ORDER))
            before = facade_path.read_bytes()
            summary_a = subject.tenant_summary(
                'ten_a508_alpha', principal_tenant='ten_a508_alpha')
            after = facade_path.read_bytes()
            self.assertEqual(before, after)
            self.assertIs(summary_a['read_only'], True)
            self.assertIs(summary_a['mutation_performed'], False)
            self.assertIs(summary_a['network_used'], False)
            self.assertIs(summary_a['llm_used'], False)
            self.assertEqual(summary_a['external_calls'], 0)
            self.assertIs(summary_a['synthetic_only'], True)
            self.assertIs(summary_a['not_yet_ready_for_pilots'], True)
            self.assertEqual(summary_a['agent_order'], list(facade.AGENT_ORDER))
            self.assertEqual(summary_a['agent_count'], 5)
            self.assertEqual(
                summary_a['per_agent_status'],
                {name: 'ok' for name in facade.AGENT_ORDER})
            self.assertIn('NOT YET READY FOR PILOTS', summary_a['notice'])

            summary_b = subject.tenant_summary(
                'ten_a508_bravo', principal_tenant='ten_a508_bravo')
            self.assertEqual(summary_b['tenant_id'], 'ten_a508_bravo')
            self.assertNotIn('ten_a508_alpha', json.dumps(summary_b))
            self.assertEqual(
                summary_b['per_agent_status'],
                {name: 'ok' for name in facade.AGENT_ORDER})

            with self.assertRaises(facade.AgentFacadeNotFoundError) as caught:
                subject.tenant_summary(
                    'ten_a508_bravo', principal_tenant='ten_a508_alpha')
            self.assertEqual(str(caught.exception),
                             'Tenant agent summary not found')
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.code, 'agent_facade_not_found')
            self.assertNotIn('ten_a508_bravo', str(caught.exception))
            self.assertNotIn('ten_a508_alpha', str(caught.exception))

            with self.assertRaises(facade.AgentFacadeSecretError) as secret:
                subject.tenant_summary('token=' + SECRET_MARKER)
            self.assertNotIn(SECRET_MARKER, str(secret.exception))
            self.assertEqual(
                str(secret.exception),
                'tenant_id must not contain secret-like values')
            self.assertEqual(facade_path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()

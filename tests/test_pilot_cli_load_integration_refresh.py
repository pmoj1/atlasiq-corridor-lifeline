"""A471 CLI + load-harness cross-lane integration refresh (synthetic/local only).

This lane edits no production code: it audits the current merged backend and
adds one focused integration test file. The CLI workflow runs the real
``scripts/atlasiq`` subprocess against a real ``MiningService`` HTTP handler
started in-process on an ephemeral ``127.0.0.1`` port with disposable synthetic
SQLite data, synthetic generated credentials and temp files outside the repo.
The A9 harness test calls ``scripts/load_check.py:run_load_check`` directly in
process at small deterministic synthetic scale (concurrency=1, rounds=1). No
external/live network, deployment, secrets, buyer contact or provider calls are
made; audit/load logs never contain generated credentials or cookies.
"""
import argparse
import ast
import csv
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import ThreadingHTTPServer
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import TenantAuthStore

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
LOAD_CHECK_SCRIPT = REPO / 'scripts' / 'load_check.py'
MINING_SERVER = REPO / 'corridor_lifeline' / 'mining_server.py'
EMAIL = 'a471.cli.synthetic@example.invalid'
TENANT_NAME = 'A471 Synthetic CLI Operator'
MANUAL_SITE = 'a471-manual-site'
IMPORT_SITE = 'a471-import-site'
DECOY_SECRETS = (
    'decoy-a471-openai-key-synthetic',
    'decoy-a471-model-value-synthetic',
    'decoy-a471-shared-token-synthetic',
    'decoy-a471-env-secret-synthetic',
)
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)
EXPECTED_CLI_COMMANDS = {
    'doctor', 'health', 'login', 'logout', 'sites', 'runway', 'readings',
    'import', 'export', 'audit', 'agent-summary', 'operator-summary',
}
EXPECTED_LOAD_OPERATIONS = {
    'health': 1,
    'pilot_login': 1,
    'pilot_session': 1,
    'runway': 1,
    'csv_import': 1,
    'csv_export': 1,
}
CLI_BACKEND_ROUTES = (
    '/api/health', '/api/pilot/login', '/api/pilot/logout',
    '/api/pilot/session', '/api/pilot/csrf', '/api/pilot/readings',
    '/api/pilot/readings/import', '/api/pilot/sites', '/api/pilot/audit',
    '/api/pilot/export.csv',
)


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(base, path, timeout=10):
    request = urllib.request.Request(base + path, method='GET')
    try:
        with _opener().open(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw.decode('utf-8')) if raw else None)


def _source_imports(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split('.')[0])
    return roots


def _stdlib_roots():
    names = getattr(sys, 'stdlib_module_names', None)
    if names is not None:
        return set(names) | {'__future__'}
    stdlib = Path(sysconfig.get_paths()['stdlib'])
    roots = set(sys.builtin_module_names) | {'__future__'}
    if stdlib.is_dir():
        for entry in stdlib.iterdir():
            if entry.is_dir():
                roots.add(entry.name)
            elif entry.suffix == '.py':
                roots.add(entry.stem)
    return roots


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PilotCliLoadIntegrationRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a471-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home_dir = cls.root / 'home'
        cls.sessions_dir = cls.root / 'sessions'
        cls.data_dir.mkdir(mode=0o700)
        cls.home_dir.mkdir(mode=0o700)
        cls.sessions_dir.mkdir(mode=0o700)
        cls.password = secrets.token_urlsafe(24)
        cls.service = None
        cls.server = None
        cls.thread = None
        try:
            auth = TenantAuthStore(
                str(cls.data_dir / 'auth.sqlite3'), iterations=1000)
            try:
                cls.tenant_id = auth.create_tenant(TENANT_NAME)
                cls.user_id = auth.create_user(
                    cls.tenant_id, EMAIL, cls.password, 'member')
            finally:
                auth.close()
            cls.service = MiningService(
                str(cls.data_dir), 'x' * 32,
                pilot_only=True, auth_iterations=1000)
            cls.server = ThreadingHTTPServer(
                ('127.0.0.1', 0), cls.service.handler())
            cls.thread = threading.Thread(
                target=cls.server.serve_forever, daemon=True)
            cls.thread.start()
            cls.base_url = 'http://127.0.0.1:%d' % cls.server.server_port
            cls._wait_for_health()
        except Exception:
            cls._stop_server()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._stop_server()
        cls.tmp.cleanup()

    @classmethod
    def _wait_for_health(cls):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                status, payload = _http_json(cls.base_url, '/api/health')
                if (status == 200 and payload
                        and payload.get('status') == 'ok'):
                    return
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        raise AssertionError('in-process pilot service did not become ready')

    @classmethod
    def _stop_server(cls):
        if getattr(cls, 'server', None) is not None:
            try:
                cls.server.shutdown()
                cls.server.server_close()
            except Exception:
                pass
            cls.server = None
        if getattr(cls, 'thread', None) is not None:
            cls.thread.join(timeout=5)
            cls.thread = None
        if getattr(cls, 'service', None) is not None:
            try:
                cls.service.close()
            except Exception:
                pass
            cls.service = None

    def setUp(self):
        self.cli_calls = 0
        self.assertTrue(self.base_url.startswith('http://127.0.0.1:'))

    def _cli_env(self, session_path, extra=None):
        env = {
            'HOME': str(self.home_dir),
            'LANG': 'C.UTF-8',
            'LC_ALL': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*',
            'no_proxy': '*',
            'ATLASIQ_URL': self.base_url,
            'ATLASIQ_SESSION_FILE': str(session_path),
            'OPENAI_API_KEY': DECOY_SECRETS[0],
            'OPENAI_MODEL': DECOY_SECRETS[1],
            'ATLASIQ_ACCESS_TOKEN': DECOY_SECRETS[2],
            'A471_DECOY_SECRET': DECOY_SECRETS[3],
        }
        tdir = os.environ.get('TMPDIR')
        if tdir:
            env['TMPDIR'] = tdir
        env.update(extra or {})
        return env

    def _run_cli(self, session_path, *args, input_text=None, extra_env=None):
        self.cli_calls += 1
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            cwd=str(REPO), env=self._cli_env(session_path, extra_env),
            input=input_text, text=True, capture_output=True, timeout=45)

    def _assert_secret_free(self, result, secrets_used=()):
        combined = result.stdout + result.stderr
        self.assertNotIn('Traceback', combined)
        self.assertNotIn('atlasiq_pilot_session=', combined)
        for secret in tuple(secrets_used) + DECOY_SECRETS:
            if secret:
                self.assertNotIn(str(secret), combined)

    def _assert_json_ok(self, result, label, secrets_used=()):
        self.assertEqual(result.returncode, 0, label + ' exit ' + str(result.returncode))
        self.assertEqual(result.stderr, '', label + ' unexpected stderr')
        self._assert_secret_free(result, secrets_used)
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            self.fail(label + ' did not return JSON on stdout')
        return payload

    def _error_payload(self, result):
        self.assertTrue(result.stderr.strip(), 'expected JSON error on stderr')
        self._assert_secret_free(result)
        return json.loads(result.stderr)

    def test_cli_and_load_harness_are_stdlib_only_and_routes_exist_in_backend(self):
        loader = importlib.machinery.SourceFileLoader(
            'atlasiq_a471_parser', str(CLI_SCRIPT))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cli_module = importlib.util.module_from_spec(spec)
        loader.exec_module(cli_module)
        parser = cli_module.build_parser()
        top = next(action for action in parser._actions
                   if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(set(top.choices), EXPECTED_CLI_COMMANDS)
        readings = next(action for action in top.choices['readings']._actions
                        if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(set(readings.choices), {'list', 'add'})
        for absent in ('feedback', 'documents', 'backup', 'provision',
                       'oncall', 'rotations', 'preflight', 'invites'):
            self.assertNotIn(absent, top.choices)

        stdlib = _stdlib_roots()
        cli_imports = _source_imports(CLI_SCRIPT)
        self.assertTrue(cli_imports <= stdlib, cli_imports - stdlib)
        load_imports = _source_imports(LOAD_CHECK_SCRIPT)
        self.assertTrue(load_imports <= stdlib, load_imports - stdlib)
        for imports in (cli_imports, load_imports):
            self.assertFalse(imports & {
                'corridor_lifeline', 'requests', 'httpx', 'aiohttp',
                'urllib3', 'smtplib'})

        cli_text = CLI_SCRIPT.read_text(encoding='utf-8')
        backend_text = MINING_SERVER.read_text(encoding='utf-8')
        for route in CLI_BACKEND_ROUTES:
            with self.subTest(route=route):
                self.assertIn(route, cli_text)
                self.assertIn(route, backend_text)

    def test_cli_full_workflow_against_in_process_merged_backend(self):
        session_path = self.sessions_dir / 'workflow.json'
        if session_path.exists():
            session_path.unlink()

        unauth = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(unauth.returncode, 4)
        self.assertEqual(unauth.stdout, '')
        error = self._error_payload(unauth)
        self.assertEqual(error.get('exit_code'), 4)
        self.assertIn('Not signed in', error.get('error', ''))
        self.assertFalse(session_path.exists())

        unknown = self._run_cli(session_path, 'not-a-command', '--json')
        self.assertEqual(unknown.returncode, 2)
        self.assertEqual(unknown.stdout, '')
        error = self._error_payload(unknown)
        self.assertEqual(error.get('exit_code'), 2)
        self.assertIn('invalid choice', error.get('error', ''))
        self.assertFalse(session_path.exists())

        health = self._assert_json_ok(
            self._run_cli(session_path, 'health', '--json'), 'health')
        self.assertEqual(health.get('status'), 'ok')
        self.assertEqual(health.get('mode'), 'synthetic')
        self.assertIn('service', health)

        doctor_unauth = self._assert_json_ok(
            self._run_cli(session_path, 'doctor', '--json'), 'doctor-unauth')
        self.assertTrue(doctor_unauth['server']['reachable'])
        self.assertTrue(doctor_unauth['server']['ok'])
        self.assertEqual(doctor_unauth['server']['status'], 'ok')
        self.assertFalse(doctor_unauth['auth']['authenticated'])

        login = self._run_cli(
            session_path, 'login', '--email', EMAIL,
            '--password-stdin', '--json', input_text=self.password + '\n')
        login_payload = self._assert_json_ok(
            login, 'login', secrets_used=(self.password,))
        self.assertEqual(login_payload.get('status'), 'authenticated')
        self.assertEqual(login_payload['principal']['email'], EMAIL)
        self.assertEqual(login_payload['principal']['tenant_id'], self.tenant_id)
        self.assertEqual(login_payload['principal']['role'], 'member')
        self.assertEqual(login_payload['base_url'], self.base_url)
        self.assertEqual(login_payload['session_file'], str(session_path))
        self.assertTrue(session_path.is_file())
        self.assertEqual(stat.S_IMODE(session_path.stat().st_mode), 0o600)
        try:
            session_path.resolve().relative_to(REPO.resolve())
        except ValueError:
            pass
        else:
            self.fail('CLI session file must stay outside repository')
        session_token = json.loads(
            session_path.read_text(encoding='utf-8'))['session_cookie']
        self.assertNotIn(session_token, login.stdout + login.stderr)
        token_secret = (self.password, session_token)

        doctor_auth = self._assert_json_ok(
            self._run_cli(session_path, 'doctor', '--json'),
            'doctor-auth', token_secret)
        self.assertTrue(doctor_auth['auth']['authenticated'])
        self.assertEqual(doctor_auth['auth']['principal']['email'], EMAIL)
        self.assertEqual(
            doctor_auth['auth']['principal']['tenant_id'], self.tenant_id)

        sites_empty = self._assert_json_ok(
            self._run_cli(session_path, 'sites', '--json'),
            'sites-empty', token_secret)
        self.assertEqual(sites_empty, {'items': [], 'count': 0})

        measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=2)
        ).replace(microsecond=0).isoformat()
        add_args = (
            'readings', 'add', '--site-id', MANUAL_SITE,
            '--measured-at', measured_at,
            '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
            '--burn-lph', '4200', '--reserve-l', '50000',
        )
        add_dry = self._assert_json_ok(
            self._run_cli(session_path, *add_args, '--dry-run', '--json'),
            'readings-add-dry', token_secret)
        self.assertTrue(add_dry['dry_run'])
        self.assertEqual(add_dry['method'], 'POST')
        self.assertEqual(add_dry['path'], '/api/pilot/readings')
        self.assertEqual(add_dry['payload']['site_id'], MANUAL_SITE)
        self.assertEqual(add_dry['payload']['fuel_level_l'], '185000')
        sites_still_empty = self._assert_json_ok(
            self._run_cli(session_path, 'sites', '--json'),
            'sites-after-dry', token_secret)
        self.assertEqual(sites_still_empty, {'items': [], 'count': 0})

        add_real = self._assert_json_ok(
            self._run_cli(session_path, *add_args, '--json'),
            'readings-add-real', token_secret)
        reading = add_real['reading']
        self.assertTrue(reading['id'].startswith('rd_'))
        self.assertEqual(reading['site_id'], MANUAL_SITE)
        self.assertEqual(reading['tenant_id'], self.tenant_id)
        self.assertEqual(reading['source'], 'manual')
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertAlmostEqual(
            reading['runway']['hours_to_reserve'], 32.14, places=2)
        self.assertAlmostEqual(
            reading['runway']['hours_to_empty'], 44.05, places=2)
        self.assertEqual(add_real['audit']['reading_id'], reading['id'])

        csv_path = self.root / 'a471-import.csv'
        with csv_path.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_HEADER.split(','))
            writer.writerow([
                IMPORT_SITE, measured_at, '250000', '92000', '3100', '25000',
                '', '', '',
            ])
        import_dry = self._assert_json_ok(
            self._run_cli(session_path, 'import', str(csv_path),
                          '--dry-run', '--json'),
            'import-dry', token_secret)
        self.assertTrue(import_dry['dry_run'])
        self.assertEqual(import_dry['method'], 'POST')
        self.assertEqual(import_dry['path'], '/api/pilot/readings/import')
        self.assertEqual(import_dry['rows'], 1)
        self.assertEqual(import_dry['header'], CSV_HEADER.split(','))
        self.assertEqual(import_dry['bytes'], csv_path.stat().st_size)
        sites_after_import_dry = self._assert_json_ok(
            self._run_cli(session_path, 'sites', '--json'),
            'sites-after-import-dry', token_secret)
        self.assertEqual(sites_after_import_dry['count'], 1)

        import_real = self._assert_json_ok(
            self._run_cli(session_path, 'import', str(csv_path), '--json'),
            'import-real', token_secret)
        self.assertEqual(import_real['imported'], 1)
        self.assertEqual(import_real['sites'], [IMPORT_SITE])
        self.assertEqual(import_real['row_errors'], [])

        sites = self._assert_json_ok(
            self._run_cli(session_path, 'sites', '--json'),
            'sites-after-import', token_secret)
        self.assertEqual(sites['count'], 2)
        self.assertEqual({item['site_id'] for item in sites['items']},
                         {MANUAL_SITE, IMPORT_SITE})
        self.assertTrue(all(item['reading_count'] == 1
                            for item in sites['items']))

        readings = self._assert_json_ok(
            self._run_cli(
                session_path, 'readings', 'list', '--site', MANUAL_SITE,
                '--limit', '10', '--offset', '0', '--json'),
            'readings-list', token_secret)
        self.assertEqual(readings['count'], 1)
        self.assertEqual(readings['count'], len(readings['items']))
        self.assertEqual(readings['items'][0]['id'], reading['id'])
        self.assertEqual(readings['items'][0]['site_id'], MANUAL_SITE)

        runway = self._assert_json_ok(
            self._run_cli(session_path, 'runway', MANUAL_SITE, '--json'),
            'runway', token_secret)
        self.assertEqual(runway['site_id'], MANUAL_SITE)
        self.assertEqual(runway['tenant_id'], self.tenant_id)
        self.assertEqual(runway['reading_id'], reading['id'])
        self.assertTrue(runway['headline'])
        self.assertIsInstance(runway['options']['items'], list)
        self.assertAlmostEqual(
            runway['runway']['hours_to_reserve'], 32.14, places=2)
        self.assertIsInstance(runway['stale'], bool)

        export_path = self.root / 'a471-export.csv'
        export = self._assert_json_ok(
            self._run_cli(
                session_path, 'export', '--site', MANUAL_SITE,
                '-o', str(export_path), '--json'),
            'export', token_secret)
        self.assertEqual(export['site_id'], MANUAL_SITE)
        self.assertEqual(export['row_count'], 1)
        self.assertEqual(export['output'], str(export_path))
        self.assertTrue(export_path.is_file())
        raw_export = export_path.read_bytes()
        self.assertEqual(export['bytes'], len(raw_export))
        self.assertEqual(export['sha256'], hashlib.sha256(raw_export).hexdigest())
        exported_rows = list(csv.DictReader(io.StringIO(
            raw_export.decode('utf-8'))))
        self.assertEqual(len(exported_rows), 1)
        self.assertEqual(exported_rows[0]['site_id'], MANUAL_SITE)
        self.assertEqual(float(exported_rows[0]['fuel_level_l']), 185000.0)
        self.assertEqual(set(exported_rows[0]), set(CSV_HEADER.split(',')))

        audit = self._assert_json_ok(
            self._run_cli(session_path, 'audit', '--limit', '200',
                          '--offset', '0', '--json'),
            'audit', token_secret)
        self.assertIsInstance(audit['items'], list)
        self.assertIsInstance(audit['auth_entries'], list)
        actions = [item['action'] for item in audit['items']]
        for expected_action in (
                'reading_manual', 'reading_csv_import', 'data_export'):
            self.assertIn(expected_action, actions)
        self.assertEqual(
            {item['tenant_id'] for item in audit['items']}, {self.tenant_id})
        self.assertTrue(any(entry.get('event') == 'login_succeeded'
                            for entry in audit['auth_entries']))

        logout = self._assert_json_ok(
            self._run_cli(session_path, 'logout', '--json'),
            'logout', token_secret)
        self.assertEqual(logout, {'status': 'signed_out',
                                  'server_revoked': True})
        self.assertFalse(session_path.exists())
        after_logout = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(after_logout.returncode, 4)
        self.assertEqual(after_logout.stdout, '')
        self.assertEqual(self._error_payload(after_logout).get('exit_code'), 4)
        self.assertFalse(session_path.exists())
        health_after = self._assert_json_ok(
            self._run_cli(session_path, 'health', '--json'), 'health-after')
        self.assertEqual(health_after.get('status'), 'ok')
        self.assertEqual(self.cli_calls, 21)

    def test_load_harness_small_scale_in_process_passes_and_is_secret_free(self):
        load_module = _load_module('a471_load_check', LOAD_CHECK_SCRIPT)
        out, err = io.StringIO(), io.StringIO()
        from contextlib import redirect_stderr, redirect_stdout
        with redirect_stdout(out), redirect_stderr(err):
            report = load_module.run_load_check(
                concurrency=1, rounds=1, timeout=15.0)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertIs(report['ok'], True)
        self.assertEqual(report['check'], 'atlasiq-local-loopback-load-check')
        self.assertIs(report['synthetic_data_only'], True)
        self.assertIs(report['loopback_only'], True)
        self.assertIs(report['pilot_only'], True)
        self.assertEqual(report['concurrency'], 1)
        self.assertEqual(report['rounds'], 1)
        self.assertEqual(set(report['operations']),
                         set(EXPECTED_LOAD_OPERATIONS))
        for name, count in EXPECTED_LOAD_OPERATIONS.items():
            operation = report['operations'][name]
            self.assertEqual(operation['requests'], count, name)
            self.assertEqual(operation['errors'], 0, name)
            self.assertEqual(operation['error_classes'], {}, name)
            self.assertEqual(
                set(operation['latency_ms']),
                {'p50', 'p95', 'p99', 'max'}, name)
            for value in operation['latency_ms'].values():
                self.assertIsInstance(value, (int, float), name)
                self.assertGreaterEqual(value, 0.0, name)
        self.assertEqual(report['totals']['requests'], 6)
        self.assertEqual(report['totals']['errors'], 0)
        self.assertEqual(report['totals']['error_classes'], {})
        self.assertEqual(
            set(report['totals']['latency_ms']),
            {'p50', 'p95', 'p99', 'max'})
        dumped = json.dumps(report, sort_keys=True, allow_nan=False)
        for forbidden in (
                *DECOY_SECRETS, '@', 'example.invalid', 'load-site',
                'password', 'cookie', 'token', 'csrf', 'secret', 'traceback',
                str(self.root), str(REPO), '/private/', '/tmp/'):
            self.assertNotIn(forbidden.lower(), dumped.lower(), forbidden)


if __name__ == '__main__':
    unittest.main()

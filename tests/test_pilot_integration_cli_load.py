"""Cross-lane integration proof (A20): real pilot server + A10 CLI + A9 load harness.

Starts the real pilot server on loopback with disposable synthetic data and
ATLASIQ_PILOT_ONLY=true, provisions synthetic tenants/users through the real
pilot_admin entrypoint, drives scripts/atlasiq as a subprocess, and runs
scripts/load_check.py once at modest settings. Synthetic/local data only; no
network beyond loopback; credentials/cookies are generated at runtime and are
never printed or committed.
"""
import csv
import io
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
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from corridor_lifeline import pilot_admin

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
LOAD_CHECK_SCRIPT = REPO / 'scripts' / 'load_check.py'
EMAIL_A = 'a20-tenant-a@example.invalid'
EMAIL_B = 'a20-tenant-b@example.invalid'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)


def _free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _open_get(url, headers=None):
    """GET over loopback with proxies disabled; return (status, body bytes)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers=headers or {}, method='GET')
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class PilotCliLoadIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a20-integration-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home_dir = cls.root / 'home'
        cls.data_dir.mkdir(mode=0o700)
        cls.home_dir.mkdir(mode=0o700)
        cls.sessions_dir = cls.root / 'sessions'
        cls.password_a = secrets.token_urlsafe(24)
        cls.password_b = secrets.token_urlsafe(24)
        cls.server = None
        try:
            cls.tenant_a, cls.user_a = cls._provision(
                'A20 Synthetic Tenant A', EMAIL_A, cls.password_a)
            cls.tenant_b, cls.user_b = cls._provision(
                'A20 Synthetic Tenant B', EMAIL_B, cls.password_b)
            cls.port = _free_loopback_port()
            cls.base_url = f'http://127.0.0.1:{cls.port}'
            cls.server_env = cls._minimal_server_env()
            cls.server = subprocess.Popen(
                [sys.executable, '-m', 'corridor_lifeline.mining_server',
                 '--host', '127.0.0.1', '--port', str(cls.port)],
                cwd=str(REPO), env=cls.server_env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True)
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
    def _minimal_server_env(cls):
        return {
            'HOME': str(cls.home_dir),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'ATLASIQ_DATA_DIR': str(cls.data_dir),
            'ATLASIQ_PILOT_ONLY': 'true',
            'ATLASIQ_CLOUD_AUTO_AI': 'false',
            'ATLASIQ_ACCESS_TOKEN': '',
            'ATLASIQ_PUBLIC_ORIGIN': '',
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
            'NO_PROXY': '*',
            'no_proxy': '*',
        }

    @classmethod
    def _provision(cls, tenant_name, email, password):
        out = io.StringIO()
        with redirect_stdout(out):
            pilot_admin.main([
                '--data-dir', str(cls.data_dir), 'create-tenant',
                '--name', tenant_name])
        tenant_id = json.loads(out.getvalue().strip())['tenant_id']
        out = io.StringIO()
        with patch('corridor_lifeline.pilot_admin.getpass.getpass',
                   side_effect=[password, password]), redirect_stdout(out):
            pilot_admin.main([
                '--data-dir', str(cls.data_dir), 'create-user',
                '--tenant-id', tenant_id, '--email', email, '--role', 'member'])
        summary = json.loads(out.getvalue().strip())
        return tenant_id, summary['user_id']

    @classmethod
    def _wait_for_health(cls):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if cls.server.poll() is not None:
                raise RuntimeError('pilot server exited before becoming ready')
            try:
                status, raw = _open_get(cls.base_url + '/api/health')
                if status == 200:
                    payload = json.loads(raw.decode('utf-8'))
                    if (payload.get('status') == 'ok'
                            and payload.get('mode') == 'synthetic'):
                        return
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        raise RuntimeError('pilot server did not become ready')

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

    def _cli_env(self, session_name, extra=None):
        env = {
            'HOME': str(self.home_dir),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*',
            'no_proxy': '*',
            'ATLASIQ_URL': self.base_url,
            'ATLASIQ_SESSION_FILE': str(self.sessions_dir / session_name),
        }
        env.update(extra or {})
        return env

    def _run_cli(self, session_name, *args, input_text=None, env_extra=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=self._cli_env(session_name, env_extra),
            cwd=str(REPO), timeout=45)

    def _session_path(self, session_name):
        return self.sessions_dir / session_name

    def _assert_ok(self, result, label):
        self.assertEqual(result.returncode, 0, f'{label} exited {result.returncode}')
        self.assertNotIn('Traceback', result.stderr)

    def _login(self, session_name, email, password):
        result = self._run_cli(
            session_name, 'login', '--email', email,
            '--password-stdin', '--json', input_text=password + '\n')
        self._assert_ok(result, 'login')
        payload = json.loads(result.stdout)
        self.assertEqual(payload.get('status'), 'authenticated')
        combined = result.stdout + result.stderr
        self.assertFalse(password in combined, 'CLI output leaked login password')
        return result, payload

    def _error_payload(self, result):
        self.assertTrue(result.stderr.strip(), 'expected JSON error on stderr')
        return json.loads(result.stderr)

    def test_cli_full_workflow_against_real_pilot_only_server(self):
        # The real server was started with ATLASIQ_PILOT_ONLY=true; prove the
        # legacy surface is blocked and pilot session auth is active.
        status, raw = _open_get(self.base_url + '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode('utf-8'))['mode'], 'synthetic')
        self.assertEqual(_open_get(self.base_url + '/api/v1/sites')[0], 404)
        self.assertEqual(_open_get(self.base_url + '/api/pilot/session')[0], 401)
        # A12 auth hardening: private pilot DB files are 0600.
        self.assertEqual(stat.S_IMODE(
            (self.data_dir / 'auth.sqlite3').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            (self.data_dir / 'pilot.sqlite3').stat().st_mode), 0o600)

        health = self._run_cli('a.json', 'health', '--json')
        self._assert_ok(health, 'health')
        health_payload = json.loads(health.stdout)
        self.assertEqual(health_payload.get('status'), 'ok')
        self.assertEqual(health_payload.get('mode'), 'synthetic')

        doctor = self._run_cli('a.json', 'doctor', '--json')
        self._assert_ok(doctor, 'doctor unauth')
        doctor_payload = json.loads(doctor.stdout)
        self.assertTrue(doctor_payload['server']['reachable'])
        self.assertTrue(doctor_payload['server']['ok'])
        self.assertFalse(doctor_payload['auth']['authenticated'])

        login, login_payload = self._login('a.json', EMAIL_A, self.password_a)
        self.assertEqual(login_payload['principal']['email'], EMAIL_A)
        self.assertEqual(login_payload['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(login_payload['base_url'], self.base_url)
        session_path = self._session_path('a.json')
        self.assertTrue(session_path.is_file())
        self.assertEqual(stat.S_IMODE(session_path.stat().st_mode), 0o600)
        try:
            session_path.resolve().relative_to(REPO.resolve())
        except ValueError:
            pass
        else:
            self.fail('CLI session file must stay outside the repository')
        session_token = json.loads(session_path.read_text(encoding='utf-8'))['session_cookie']
        self.assertFalse(session_token in login.stdout + login.stderr,
                         'CLI output leaked session cookie')

        doctor_after = self._run_cli('a.json', 'doctor', '--json')
        self._assert_ok(doctor_after, 'doctor auth')
        doctor_after_payload = json.loads(doctor_after.stdout)
        self.assertTrue(doctor_after_payload['auth']['authenticated'])
        self.assertEqual(doctor_after_payload['auth']['principal']['tenant_id'],
                         self.tenant_a)

        sites_empty = self._run_cli('a.json', 'sites', '--json')
        self._assert_ok(sites_empty, 'empty sites')
        empty_payload = json.loads(sites_empty.stdout)
        self.assertEqual(empty_payload.get('items'), [])
        self.assertEqual(empty_payload.get('count'), 0)

        now = datetime.now(timezone.utc)
        measured_alpha = (now - timedelta(hours=1)).replace(microsecond=0).isoformat()
        measured_beta_old = (now - timedelta(hours=3)).replace(microsecond=0).isoformat()
        measured_beta_new = (now - timedelta(hours=2)).replace(microsecond=0).isoformat()
        add_args = (
            'readings', 'add', '--site-id', 'site-alpha',
            '--measured-at', measured_alpha,
            '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
            '--burn-lph', '4200', '--reserve-l', '50000')

        add_dry = self._run_cli('a.json', *add_args, '--dry-run', '--json')
        self._assert_ok(add_dry, 'readings add dry-run')
        dry_payload = json.loads(add_dry.stdout)
        self.assertTrue(dry_payload['dry_run'])
        self.assertEqual(dry_payload['method'], 'POST')
        self.assertEqual(dry_payload['path'], '/api/pilot/readings')
        self.assertEqual(dry_payload['payload']['site_id'], 'site-alpha')
        self.assertEqual(dry_payload['payload']['fuel_level_l'], '185000')
        self.assertFalse(dry_payload['payload']['delivery_confirmed'])
        after_dry = self._run_cli('a.json', 'readings', 'list', '--json')
        self._assert_ok(after_dry, 'readings list after dry-run')
        self.assertEqual(json.loads(after_dry.stdout).get('count'), 0)

        add_real = self._run_cli('a.json', *add_args, '--json')
        self._assert_ok(add_real, 'readings add real')
        add_payload = json.loads(add_real.stdout)
        reading = add_payload['reading']
        self.assertTrue(reading['id'].startswith('rd_'))
        self.assertEqual(reading['site_id'], 'site-alpha')
        self.assertEqual(reading['tenant_id'], self.tenant_a)
        self.assertEqual(reading['source'], 'manual')
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(add_payload['audit']['reading_id'], reading['id'])

        csv_text = '\n'.join([
            CSV_HEADER,
            f'site-beta,{measured_beta_old},400000,150000,3000,40000,,,',
            f'site-beta,{measured_beta_new},400000,148000,3000,40000,,,',
        ]) + '\n'
        csv_path = self.root / 'synthetic-readings.csv'
        csv_path.write_text(csv_text, encoding='utf-8')

        import_dry = self._run_cli(
            'a.json', 'import', str(csv_path), '--dry-run', '--json')
        self._assert_ok(import_dry, 'import dry-run')
        import_dry_payload = json.loads(import_dry.stdout)
        self.assertTrue(import_dry_payload['dry_run'])
        self.assertEqual(import_dry_payload['rows'], 2)
        self.assertEqual(import_dry_payload['bytes'], len(csv_text.encode('utf-8')))
        self.assertEqual(import_dry_payload['header'], CSV_HEADER.split(','))
        sites_after_import_dry = json.loads(
            self._run_cli('a.json', 'sites', '--json').stdout)
        self.assertEqual([item['site_id'] for item in sites_after_import_dry['items']],
                         ['site-alpha'])

        import_real = self._run_cli('a.json', 'import', str(csv_path), '--json')
        self._assert_ok(import_real, 'import real')
        import_payload = json.loads(import_real.stdout)
        self.assertEqual(import_payload.get('imported'), 2)
        self.assertEqual(import_payload.get('sites'), ['site-beta'])
        self.assertEqual(import_payload.get('row_errors'), [])

        sites = json.loads(self._run_cli('a.json', 'sites', '--json').stdout)
        by_site = {item['site_id']: item for item in sites['items']}
        self.assertEqual(set(by_site), {'site-alpha', 'site-beta'})
        self.assertEqual(by_site['site-alpha']['reading_count'], 1)
        self.assertEqual(by_site['site-beta']['reading_count'], 2)

        beta_listing = json.loads(self._run_cli(
            'a.json', 'readings', 'list', '--site', 'site-beta', '--json').stdout)
        self.assertEqual(beta_listing.get('count'), 2)
        self.assertEqual({item['site_id'] for item in beta_listing['items']},
                         {'site-beta'})

        runway_result = self._run_cli('a.json', 'runway', 'site-alpha', '--json')
        self._assert_ok(runway_result, 'runway with data')
        runway_payload = json.loads(runway_result.stdout)
        self.assertEqual(runway_payload['site_id'], 'site-alpha')
        self.assertEqual(runway_payload['tenant_id'], self.tenant_a)
        self.assertEqual(runway_payload['reading_id'], reading['id'])
        hours = runway_payload['runway']['hours_to_reserve']
        self.assertIsInstance(hours, (int, float))
        self.assertNotIsInstance(hours, bool)
        self.assertAlmostEqual(hours, 32.14, places=2)
        self.assertAlmostEqual(runway_payload['runway']['hours_to_empty'], 44.05, places=2)
        self.assertFalse(runway_payload['runway']['already_below_reserve'])
        self.assertFalse(runway_payload['stale'])

        missing_runway = self._run_cli(
            'a.json', 'runway', 'no-such-site', '--json')
        self.assertEqual(missing_runway.returncode, 5)
        missing_error = self._error_payload(missing_runway)
        self.assertEqual(missing_error.get('status'), 404)
        self.assertEqual(missing_error.get('error'),
                         'No ingested readings for this site')
        self.assertNotIn('hours_to_reserve', missing_runway.stdout + missing_runway.stderr)

        export_path = self.root / 'export-alpha.csv'
        export_one = self._run_cli(
            'a.json', 'export', '--site', 'site-alpha', '-o', str(export_path), '--json')
        self._assert_ok(export_one, 'export site')
        export_one_payload = json.loads(export_one.stdout)
        self.assertEqual(export_one_payload['site_id'], 'site-alpha')
        self.assertEqual(export_one_payload['row_count'], 1)
        self.assertEqual(export_one_payload['filename'],
                         'atlasiq-site-alpha-readings.csv')
        self.assertEqual(export_one_payload['output'], str(export_path))
        self.assertNotIn('csv', export_one_payload)
        self.assertTrue(export_path.is_file())
        exported_rows = list(csv.DictReader(io.StringIO(
            export_path.read_text(encoding='utf-8'))))
        self.assertEqual(len(exported_rows), 1)
        self.assertEqual(exported_rows[0]['site_id'], 'site-alpha')
        self.assertEqual(float(exported_rows[0]['fuel_level_l']), 185000.0)
        self.assertEqual(set(exported_rows[0]), set(CSV_HEADER.split(',')))

        export_all = self._run_cli('a.json', 'export', '--json')
        self._assert_ok(export_all, 'export all')
        export_all_payload = json.loads(export_all.stdout)
        self.assertEqual(export_all_payload['filename'],
                         'atlasiq-all-sites-readings.csv')
        self.assertEqual(export_all_payload['row_count'], 3)
        self.assertIn('csv', export_all_payload)
        all_rows = list(csv.DictReader(io.StringIO(export_all_payload['csv'])))
        self.assertEqual(len(all_rows), 3)
        self.assertEqual({row['site_id'] for row in all_rows},
                         {'site-alpha', 'site-beta'})
        export_combined = export_all.stdout + export_one.stdout
        self.assertFalse(self.password_a in export_combined)
        self.assertFalse(session_token in export_combined)

        audit = self._run_cli('a.json', 'audit', '--json')
        self._assert_ok(audit, 'audit')
        audit_payload = json.loads(audit.stdout)
        actions = [item['action'] for item in audit_payload['items']]
        self.assertEqual(actions.count('reading_manual'), 1)
        self.assertEqual(actions.count('reading_csv_import'), 2)
        self.assertEqual(actions.count('data_export'), 1)
        self.assertEqual(actions.count('data_export_all'), 1)
        self.assertEqual({item['tenant_id'] for item in audit_payload['items']},
                         {self.tenant_a})
        self.assertEqual({item['actor'] for item in audit_payload['items']},
                         {EMAIL_A})
        self.assertTrue(any(entry.get('event') == 'login_succeeded'
                            for entry in audit_payload['auth_entries']))
        audit_combined = audit.stdout + audit.stderr
        self.assertFalse(self.password_a in audit_combined)
        self.assertFalse(session_token in audit_combined)

        logout = self._run_cli('a.json', 'logout', '--json')
        self._assert_ok(logout, 'logout')
        logout_payload = json.loads(logout.stdout)
        self.assertEqual(logout_payload.get('status'), 'signed_out')
        self.assertTrue(logout_payload.get('server_revoked'))
        self.assertFalse(session_path.exists())
        logout_combined = logout.stdout + logout.stderr
        self.assertFalse(session_token in logout_combined)
        self.assertFalse(self.password_a in logout_combined)

        doctor_signed_out = self._run_cli('a.json', 'doctor', '--json')
        self._assert_ok(doctor_signed_out, 'doctor signed out')
        self.assertFalse(json.loads(doctor_signed_out.stdout)['auth']['authenticated'])
        sites_signed_out = self._run_cli('a.json', 'sites', '--json')
        self.assertEqual(sites_signed_out.returncode, 4)
        signed_out_error = self._error_payload(sites_signed_out)
        self.assertEqual(signed_out_error.get('exit_code'), 4)
        self.assertIn('Not signed in', signed_out_error.get('error', ''))
        status, _body = _open_get(
            self.base_url + '/api/pilot/sites',
            headers={'Cookie': f'atlasiq_pilot_session={session_token}'})
        self.assertEqual(status, 401)

    def test_cli_wrong_password_and_cross_tenant_denials_are_non_leaking(self):
        _login_b, login_b_payload = self._login('b.json', EMAIL_B, self.password_b)
        self.assertEqual(login_b_payload['principal']['tenant_id'], self.tenant_b)
        now = datetime.now(timezone.utc)
        measured_b = (now - timedelta(hours=1)).replace(microsecond=0).isoformat()
        add_b = self._run_cli(
            'b.json', 'readings', 'add', '--json',
            '--site-id', 'beta-private', '--measured-at', measured_b,
            '--tank-capacity-l', '300000', '--fuel-level-l', '120000',
            '--burn-lph', '2000', '--reserve-l', '30000')
        self._assert_ok(add_b, 'tenant B add')
        add_b_payload = json.loads(add_b.stdout)
        self.assertEqual(add_b_payload['reading']['tenant_id'], self.tenant_b)

        _login_a, login_a_payload = self._login('a.json', EMAIL_A, self.password_a)
        self.assertNotEqual(login_a_payload['principal']['tenant_id'], self.tenant_b)

        sites_a = self._run_cli('a.json', 'sites', '--json')
        self._assert_ok(sites_a, 'tenant A sites')
        sites_a_payload = json.loads(sites_a.stdout)
        self.assertNotIn('beta-private',
                         {item['site_id'] for item in sites_a_payload.get('items', [])})
        self.assertNotIn(EMAIL_B, sites_a.stdout)
        self.assertNotIn(self.tenant_b, sites_a.stdout)

        list_a = self._run_cli(
            'a.json', 'readings', 'list', '--site', 'beta-private', '--json')
        self._assert_ok(list_a, 'tenant A list foreign site')
        self.assertEqual(json.loads(list_a.stdout), {'items': [], 'count': 0})
        self.assertNotIn(EMAIL_B, list_a.stdout)
        self.assertNotIn(self.tenant_b, list_a.stdout)

        foreign_runway = self._run_cli(
            'a.json', 'runway', 'beta-private', '--json')
        self.assertEqual(foreign_runway.returncode, 5)
        foreign_error = self._error_payload(foreign_runway)
        self.assertEqual(foreign_error.get('status'), 404)
        self.assertEqual(foreign_error.get('error'),
                         'No ingested readings for this site')
        self.assertNotIn(EMAIL_B, foreign_runway.stdout + foreign_runway.stderr)
        self.assertNotIn(self.tenant_b, foreign_runway.stdout + foreign_runway.stderr)
        self.assertNotIn('beta-private', foreign_runway.stderr)
        missing_runway = self._run_cli(
            'a.json', 'runway', 'never-seen-site', '--json')
        self.assertEqual(missing_runway.returncode, 5)
        missing_error = self._error_payload(missing_runway)
        visible = lambda payload: {key: value for key, value in payload.items()
                                   if key != 'request_id'}
        self.assertEqual(visible(foreign_error), visible(missing_error))

        foreign_export = self._run_cli(
            'a.json', 'export', '--site', 'beta-private', '--json')
        self.assertEqual(foreign_export.returncode, 5)
        foreign_export_error = self._error_payload(foreign_export)
        self.assertEqual(foreign_export_error.get('status'), 404)
        self.assertEqual(foreign_runway.stdout, '')
        self.assertNotIn(EMAIL_B, foreign_export.stdout + foreign_export.stderr)
        self.assertNotIn(self.tenant_b, foreign_export.stdout + foreign_export.stderr)

        audit_a = self._run_cli('a.json', 'audit', '--json')
        self._assert_ok(audit_a, 'tenant A audit')
        self.assertNotIn(EMAIL_B, audit_a.stdout)
        self.assertNotIn(self.tenant_b, audit_a.stdout)
        self.assertNotIn('beta-private', audit_a.stdout)

        wrong_password = 'wrong-' + secrets.token_urlsafe(12)
        wrong = self._run_cli(
            'wrong.json', 'login', '--email', EMAIL_A,
            '--password-stdin', '--json', input_text=wrong_password + '\n')
        self.assertEqual(wrong.returncode, 4)
        wrong_error = self._error_payload(wrong)
        self.assertEqual(wrong_error.get('status'), 401)
        self.assertEqual(wrong_error.get('error'), 'Invalid email or password')
        self.assertFalse(self._session_path('wrong.json').exists())
        wrong_combined = wrong.stdout + wrong.stderr
        self.assertFalse(wrong_password in wrong_combined)
        self.assertFalse(self.password_a in wrong_combined)
        self.assertNotIn(EMAIL_A, wrong_combined)

        unknown_email = 'nobody-a20@example.invalid'
        unknown = self._run_cli(
            'unknown.json', 'login', '--email', unknown_email,
            '--password-stdin', '--json', input_text=self.password_a + '\n')
        self.assertEqual(unknown.returncode, 4)
        unknown_error = self._error_payload(unknown)
        self.assertEqual(unknown_error.get('status'), 401)
        self.assertEqual(visible(unknown_error), visible(wrong_error))
        self.assertFalse(self._session_path('unknown.json').exists())
        unknown_combined = unknown.stdout + unknown.stderr
        self.assertFalse(self.password_a in unknown_combined)
        self.assertNotIn(unknown_email, unknown_combined)

    def test_load_check_cli_succeeds_with_zero_errors_on_merged_tree(self):
        env = {
            'HOME': str(self.root),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*',
            'no_proxy': '*',
        }
        result = subprocess.run(
            [sys.executable, str(LOAD_CHECK_SCRIPT),
             '--concurrency', '2', '--rounds', '1'],
            cwd=str(REPO), env=env, text=True, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0,
                         f'load_check exited {result.returncode}')
        self.assertNotIn('Traceback', result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report['ok'])
        self.assertEqual(report['check'], 'atlasiq-local-loopback-load-check')
        self.assertTrue(report['synthetic_data_only'])
        self.assertTrue(report['loopback_only'])
        self.assertTrue(report['pilot_only'])
        self.assertEqual(report['concurrency'], 2)
        self.assertEqual(report['rounds'], 1)
        self.assertEqual(report['totals']['errors'], 0)
        self.assertEqual(report['totals']['error_classes'], {})
        self.assertEqual(report['totals']['requests'], 12)
        expected = {
            'health': 2, 'pilot_login': 2, 'pilot_session': 2,
            'runway': 2, 'csv_import': 2, 'csv_export': 2,
        }
        self.assertEqual(set(report['operations']), set(expected))
        for name, count in expected.items():
            operation = report['operations'][name]
            self.assertEqual(operation['requests'], count, name)
            self.assertEqual(operation['errors'], 0, name)
            self.assertEqual(operation['error_classes'], {}, name)
            self.assertEqual(set(operation['latency_ms']),
                             {'p50', 'p95', 'p99', 'max'}, name)
            for value in operation['latency_ms'].values():
                self.assertIsInstance(value, (int, float), name)
                self.assertGreaterEqual(value, 0.0, name)


if __name__ == '__main__':
    unittest.main()

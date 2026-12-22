"""A443 CLI/backend integration verification tests (synthetic/local only).

Audit + verification only: no production, CLI, harness, backend, frontend or
sibling files are edited by this lane. All fixtures are disposable synthetic
data under ``tempfile.TemporaryDirectory`` (SSD TMPDIR during focused runs),
all servers bind loopback ``127.0.0.1`` on ephemeral ports, and no external
network/provider/email/deployment/secret calls are made.

Verifies:
- A10 ``scripts/atlasiq`` help entrypoints and command inventory run locally
  with exit 0 and no network/secrets, and usage errors return exit 2.
- A10 read-only commands (``health``, ``doctor``, ``sites``, ``runway``,
  ``readings list``, ``export``, ``audit``) against a real merged loopback
  pilot server on a synthetic temp data dir, after provisioning disposable
  synthetic accounts via the real ``pilot_admin`` entrypoint. One synthetic
  reading is seeded via CLI as fixture setup (dry-run then real add) so the
  read-only runway/list/export/audit commands have data to observe.
- A10 exit codes 0/1/2/3/4/5/6, JSON/stdout/stderr contracts and secret-free
  output (no synthetic password, session cookie/token, CSRF token, decoy
  environment secret, server response body or traceback in captured output).
- A9 ``scripts/load_check.py`` entrypoints (``run_load_check``/``main``),
  help, bounded flags, and a bounded synthetic ``--concurrency 1 --rounds 1``
  run with safe aggregate JSON only.
"""
import ast
import csv
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from corridor_lifeline import pilot_admin

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
LOAD_CHECK_SCRIPT = REPO / 'scripts' / 'load_check.py'

EMAIL_READONLY = 'a443.readonly@example.invalid'
EMAIL_ERRORS = 'a443.errors@example.invalid'
READONLY_SITE = 'a443-readonly-site'
MISSING_SITE = 'a443-missing-site'
TENANT_READONLY_NAME = 'A443 Synthetic Readonly'
TENANT_ERRORS_NAME = 'A443 Synthetic Errors'
DECOY_SECRETS = (
    'decoy-a443-openai-secret',
    'decoy-a443-model-secret',
    'decoy-a443-access-token',
    'decoy-a443-env-secret',
)
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)


def _free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _open_get(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, method='GET')
    return opener.open(request, timeout=5)


class _InvalidJsonHandler(BaseHTTPRequestHandler):
    """Loopback-only stub returning a non-JSON 200 for health."""

    server_version = 'AtlasIQStub'

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        raw = b'not-json-A443-SERVER-BODY-MARKER'
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class CliBackendIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a443-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home_dir = cls.root / 'home'
        cls.sessions_dir = cls.root / 'sessions'
        cls.data_dir.mkdir(mode=0o700)
        cls.home_dir.mkdir(mode=0o700)
        cls.sessions_dir.mkdir(mode=0o700)
        cls.password_readonly = secrets.token_urlsafe(24)
        cls.password_errors = secrets.token_urlsafe(24)
        cls.server = None
        try:
            cls.tenant_readonly, cls.user_readonly = cls._provision(
                TENANT_READONLY_NAME, EMAIL_READONLY, cls.password_readonly)
            cls.tenant_errors, cls.user_errors = cls._provision(
                TENANT_ERRORS_NAME, EMAIL_ERRORS, cls.password_errors)
            cls.port = _free_loopback_port()
            cls.base_url = f'http://127.0.0.1:{cls.port}'
            cls.server = subprocess.Popen(
                [sys.executable, '-m', 'corridor_lifeline.mining_server',
                 '--host', '127.0.0.1', '--port', str(cls.port)],
                cwd=str(REPO), env=cls._server_env(),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True)
            cls._wait_for_health()
            cls.csrf_token = cls._fetch_csrf_token()
        except Exception:
            cls._stop_server()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._stop_server()
        cls.tmp.cleanup()

    @classmethod
    def _base_env(cls):
        env = {
            'HOME': str(cls.home_dir),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*',
            'no_proxy': '*',
        }
        tmpdir = os.environ.get('TMPDIR')
        if tmpdir:
            env['TMPDIR'] = tmpdir
        return env

    @classmethod
    def _server_env(cls):
        env = cls._base_env()
        env.update({
            'PYTHONPATH': str(REPO),
            'ATLASIQ_DATA_DIR': str(cls.data_dir),
            'ATLASIQ_PILOT_ONLY': 'true',
            'ATLASIQ_CLOUD_AUTO_AI': 'false',
            'ATLASIQ_ACCESS_TOKEN': '',
            'ATLASIQ_PUBLIC_ORIGIN': '',
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
        })
        return env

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
                '--tenant-id', tenant_id, '--email', email,
                '--role', 'member'])
        summary = json.loads(out.getvalue().strip())
        return tenant_id, summary['user_id']

    @classmethod
    def _wait_for_health(cls):
        # Generous local startup budget so concurrent lane/test load does not
        # turn a slow process spawn into a false failure; health itself is
        # still only loopback and exits as soon as the server is ready.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if cls.server.poll() is not None:
                raise RuntimeError('pilot server exited before ready')
            try:
                with _open_get(cls.base_url + '/api/health') as response:
                    if response.status == 200:
                        payload = json.loads(
                            response.read().decode('utf-8'))
                        if (payload.get('status') == 'ok'
                                and payload.get('mode') == 'synthetic'):
                            return
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        raise RuntimeError('pilot server did not become ready')

    @classmethod
    def _fetch_csrf_token(cls):
        with _open_get(cls.base_url + '/api/pilot/csrf') as response:
            payload = json.loads(response.read().decode('utf-8'))
        token = payload.get('csrf_token')
        if not isinstance(token, str) or not token:
            raise RuntimeError('CSRF bootstrap token unavailable')
        return token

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

    def _session_path(self, name):
        return self.sessions_dir / name

    def _cli_env(self, session_path, extra=None):
        env = self._base_env()
        env.update({
            'ATLASIQ_URL': self.base_url,
            'ATLASIQ_SESSION_FILE': str(session_path),
            'OPENAI_API_KEY': DECOY_SECRETS[0],
            'OPENAI_MODEL': DECOY_SECRETS[1],
            'ATLASIQ_ACCESS_TOKEN': DECOY_SECRETS[2],
            'A443_DECOY_SECRET': DECOY_SECRETS[3],
        })
        env.update(extra or {})
        return env

    def _run_cli(self, session_path, *args, input_text=None, env_extra=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            cwd=str(REPO), env=self._cli_env(session_path, env_extra),
            input=input_text, text=True, capture_output=True, timeout=45)

    def _assert_secret_free(self, result, secrets_used=()):
        combined = result.stdout + result.stderr
        self.assertNotIn('Traceback', combined)
        self.assertNotIn('atlasiq_pilot_session=', combined)
        for value in tuple(secrets_used) + DECOY_SECRETS + (self.csrf_token,):
            if value:
                self.assertNotIn(str(value), combined)

    def _error_payload(self, result):
        self.assertTrue(result.stderr.strip(), 'expected JSON error on stderr')
        return json.loads(result.stderr)

    def _login(self, session_path, email, password):
        result = self._run_cli(
            session_path, 'login', '--email', email, '--password-stdin',
            '--json', input_text=password + '\n')
        self.assertEqual(result.returncode, 0, 'CLI login failed')
        self.assertEqual(result.stderr, '')
        self._assert_secret_free(result, (password,))
        payload = json.loads(result.stdout)
        self.assertEqual(payload.get('status'), 'authenticated')
        self.assertEqual(payload.get('principal', {}).get('email'), email)
        self.assertEqual(payload.get('base_url'), self.base_url)
        self.assertEqual(payload.get('session_file'), str(session_path))
        self.assertTrue(session_path.is_file())
        self.assertEqual(
            stat.S_IMODE(session_path.stat().st_mode), 0o600)
        try:
            session_path.resolve().relative_to(REPO.resolve())
        except ValueError:
            pass
        else:
            self.fail('CLI session file must stay outside the repository')
        session_token = json.loads(
            session_path.read_text(encoding='utf-8'))['session_cookie']
        self.assertNotIn(session_token, result.stdout + result.stderr)
        return payload, session_token

    def test_cli_help_exits_zero_locally_and_covers_commands_and_exit_codes(self):
        self.assertTrue(CLI_SCRIPT.is_file())
        self.assertTrue(os.access(CLI_SCRIPT, os.X_OK))
        self.assertTrue(CLI_SCRIPT.read_text(encoding='utf-8').startswith(
            '#!/usr/bin/env python3\n'))
        session_path = self._session_path('help-no-session.json')
        self.assertFalse(session_path.exists())
        help_cases = [
            ('--help',),
            ('doctor', '--help'),
            ('health', '--help'),
            ('login', '--help'),
            ('logout', '--help'),
            ('sites', '--help'),
            ('runway', '--help'),
            ('readings', '--help'),
            ('readings', 'list', '--help'),
            ('readings', 'add', '--help'),
            ('import', '--help'),
            ('export', '--help'),
            ('audit', '--help'),
        ]
        outputs = {}
        for args in help_cases:
            with self.subTest(args=args):
                result = self._run_cli(
                    session_path, *args,
                    env_extra={'ATLASIQ_URL': 'http://127.0.0.1:1'})
                self.assertEqual(result.returncode, 0, ' '.join(args))
                self.assertEqual(result.stderr, '', ' '.join(args))
                self.assertIn('usage:', result.stdout)
                self._assert_secret_free(result)
                outputs[' '.join(args)] = result.stdout
        self.assertFalse(session_path.exists())
        root_help = re.sub(r'\s+', ' ', outputs['--help'])
        for command in (
            'doctor', 'health', 'login', 'logout', 'sites', 'runway',
            'readings', 'import', 'export', 'audit',
        ):
            self.assertIn(command, root_help)
        for legend in (
            '0 ok', '1 error', '2 usage', '3 unreachable', '4 auth',
            '5 rejected/not found', '6 server/invalid response',
        ):
            self.assertIn(legend, root_help)
        self.assertIn('--password-stdin', outputs['login --help'])
        self.assertIn('--delivery-advance-hours', outputs['runway --help'])
        self.assertIn('list', outputs['readings --help'])
        self.assertIn('add', outputs['readings --help'])
        self.assertIn('--limit', outputs['readings list --help'])
        self.assertIn('--offset', outputs['readings list --help'])
        self.assertIn('--dry-run', outputs['readings add --help'])
        self.assertIn('--dry-run', outputs['import --help'])
        self.assertIn('-o', outputs['export --help'])
        self.assertIn('--limit', outputs['audit --help'])
        self.assertIn('--offset', outputs['audit --help'])

        for args, marker in (
            (('not-a-command', '--json'), 'invalid choice'),
            (('readings', 'list', '--limit', '0', '--json'), '1 to 500'),
            (('readings', 'list', '--offset', '-1', '--json'), '0 to 100000'),
            (('import', str(self.root / 'missing-a443.csv'), '--dry-run',
              '--json'), 'CSV file not found'),
        ):
            with self.subTest(usage_args=args):
                result = self._run_cli(
                    session_path, *args,
                    env_extra={'ATLASIQ_URL': 'http://127.0.0.1:1'})
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self._assert_secret_free(result)
                error = self._error_payload(result)
                self.assertEqual(error.get('exit_code'), 2)
                self.assertIn(marker, error.get('error', ''))
        self.assertFalse(session_path.exists())

    def test_cli_read_only_commands_run_against_synthetic_pilot_server(self):
        session_path = self._session_path('readonly.json')

        health = self._run_cli(session_path, 'health', '--json')
        self.assertEqual(health.returncode, 0)
        self.assertEqual(health.stderr, '')
        self._assert_secret_free(health)
        health_payload = json.loads(health.stdout)
        self.assertEqual(health_payload.get('status'), 'ok')
        self.assertEqual(health_payload.get('mode'), 'synthetic')
        self.assertEqual(health_payload.get('service'), 'AtlasIQ mining demo')

        doctor = self._run_cli(session_path, 'doctor', '--json')
        self.assertEqual(doctor.returncode, 0)
        self.assertEqual(doctor.stderr, '')
        self._assert_secret_free(doctor)
        doctor_payload = json.loads(doctor.stdout)
        self.assertTrue(doctor_payload['server']['reachable'])
        self.assertTrue(doctor_payload['server']['ok'])
        self.assertEqual(doctor_payload['server']['status'], 'ok')
        self.assertEqual(doctor_payload['server']['mode'], 'synthetic')
        self.assertFalse(doctor_payload['auth']['authenticated'])

        unauth = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(unauth.returncode, 4)
        self.assertEqual(unauth.stdout, '')
        self._assert_secret_free(unauth)
        unauth_error = self._error_payload(unauth)
        self.assertEqual(unauth_error.get('exit_code'), 4)
        self.assertIn('Not signed in', unauth_error.get('error', ''))
        self.assertFalse(session_path.exists())

        login_payload, session_token = self._login(
            session_path, EMAIL_READONLY, self.password_readonly)
        self.assertEqual(
            login_payload['principal']['tenant_id'], self.tenant_readonly)
        token_secret = (self.password_readonly, session_token)

        doctor_auth = self._run_cli(session_path, 'doctor', '--json')
        self.assertEqual(doctor_auth.returncode, 0)
        self.assertEqual(doctor_auth.stderr, '')
        self._assert_secret_free(doctor_auth, token_secret)
        doctor_auth_payload = json.loads(doctor_auth.stdout)
        self.assertTrue(doctor_auth_payload['auth']['authenticated'])
        self.assertEqual(
            doctor_auth_payload['auth']['principal']['tenant_id'],
            self.tenant_readonly)
        self.assertEqual(
            doctor_auth_payload['auth']['principal']['email'], EMAIL_READONLY)

        sites_empty = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(sites_empty.returncode, 0)
        self.assertEqual(sites_empty.stderr, '')
        self._assert_secret_free(sites_empty, token_secret)
        self.assertEqual(json.loads(sites_empty.stdout), {
            'items': [], 'count': 0})

        readings_empty = self._run_cli(
            session_path, 'readings', 'list', '--json')
        self.assertEqual(readings_empty.returncode, 0)
        self.assertEqual(readings_empty.stderr, '')
        self._assert_secret_free(readings_empty, token_secret)
        self.assertEqual(json.loads(readings_empty.stdout), {
            'items': [], 'count': 0})

        audit_initial = self._run_cli(session_path, 'audit', '--json')
        self.assertEqual(audit_initial.returncode, 0)
        self.assertEqual(audit_initial.stderr, '')
        self._assert_secret_free(audit_initial, token_secret)
        audit_initial_payload = json.loads(audit_initial.stdout)
        self.assertIsInstance(audit_initial_payload['items'], list)
        self.assertIsInstance(audit_initial_payload['auth_entries'], list)
        self.assertTrue(any(
            entry.get('event') == 'login_succeeded'
            for entry in audit_initial_payload['auth_entries']))

        missing = self._run_cli(
            session_path, 'runway', MISSING_SITE, '--json')
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(missing.stdout, '')
        self._assert_secret_free(missing, token_secret)
        missing_error = self._error_payload(missing)
        self.assertEqual(missing_error.get('status'), 404)
        self.assertEqual(missing_error.get('exit_code'), 5)
        self.assertEqual(
            missing_error.get('error'), 'No ingested readings for this site')
        self.assertNotIn(
            'hours_to_reserve', missing.stdout + missing.stderr)
        self.assertNotIn(MISSING_SITE, missing.stdout + missing.stderr)

        measured_at = (
            datetime.now(timezone.utc) - timedelta(hours=1)
        ).replace(microsecond=0).isoformat()
        add_args = (
            'readings', 'add', '--site-id', READONLY_SITE,
            '--measured-at', measured_at,
            '--tank-capacity-l', '500000', '--fuel-level-l', '185000',
            '--burn-lph', '4200', '--reserve-l', '50000',
        )
        add_dry = self._run_cli(
            session_path, *add_args, '--dry-run', '--json')
        self.assertEqual(add_dry.returncode, 0)
        self.assertEqual(add_dry.stderr, '')
        self._assert_secret_free(add_dry, token_secret)
        dry_payload = json.loads(add_dry.stdout)
        self.assertTrue(dry_payload['dry_run'])
        self.assertEqual(dry_payload['method'], 'POST')
        self.assertEqual(dry_payload['path'], '/api/pilot/readings')
        self.assertEqual(dry_payload['payload']['site_id'], READONLY_SITE)
        self.assertEqual(dry_payload['payload']['fuel_level_l'], '185000')
        self.assertFalse(dry_payload['payload']['delivery_confirmed'])
        sites_after_dry = self._run_cli(
            session_path, 'sites', '--json')
        self.assertEqual(sites_after_dry.returncode, 0)
        self.assertEqual(json.loads(sites_after_dry.stdout), {
            'items': [], 'count': 0})
        self._assert_secret_free(sites_after_dry, token_secret)

        add_real = self._run_cli(session_path, *add_args, '--json')
        self.assertEqual(add_real.returncode, 0)
        self.assertEqual(add_real.stderr, '')
        self._assert_secret_free(add_real, token_secret)
        add_payload = json.loads(add_real.stdout)
        reading = add_payload['reading']
        self.assertTrue(reading['id'].startswith('rd_'))
        self.assertEqual(reading['site_id'], READONLY_SITE)
        self.assertEqual(reading['tenant_id'], self.tenant_readonly)
        self.assertEqual(reading['source'], 'manual')
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(add_payload['audit']['reading_id'], reading['id'])

        sites = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(sites.returncode, 0)
        self.assertEqual(sites.stderr, '')
        self._assert_secret_free(sites, token_secret)
        sites_payload = json.loads(sites.stdout)
        self.assertEqual(sites_payload.get('count'), 1)
        self.assertEqual(len(sites_payload['items']), 1)
        self.assertEqual(sites_payload['items'][0]['site_id'], READONLY_SITE)
        self.assertEqual(sites_payload['items'][0]['reading_count'], 1)

        readings = self._run_cli(
            session_path, 'readings', 'list', '--site', READONLY_SITE,
            '--limit', '10', '--offset', '0', '--json')
        self.assertEqual(readings.returncode, 0)
        self.assertEqual(readings.stderr, '')
        self._assert_secret_free(readings, token_secret)
        readings_payload = json.loads(readings.stdout)
        self.assertEqual(set(readings_payload), {'items', 'count'})
        self.assertEqual(readings_payload['count'], 1)
        self.assertEqual(len(readings_payload['items']), 1)
        self.assertEqual(readings_payload['items'][0]['id'], reading['id'])
        self.assertEqual(
            readings_payload['items'][0]['site_id'], READONLY_SITE)

        runway = self._run_cli(
            session_path, 'runway', READONLY_SITE, '--json')
        self.assertEqual(runway.returncode, 0)
        self.assertEqual(runway.stderr, '')
        self._assert_secret_free(runway, token_secret)
        runway_payload = json.loads(runway.stdout)
        self.assertEqual(runway_payload['site_id'], READONLY_SITE)
        self.assertEqual(runway_payload['tenant_id'], self.tenant_readonly)
        self.assertEqual(runway_payload['reading_id'], reading['id'])
        self.assertAlmostEqual(
            runway_payload['runway']['hours_to_reserve'], 32.14, places=2)
        self.assertAlmostEqual(
            runway_payload['runway']['hours_to_empty'], 44.05, places=2)
        self.assertFalse(
            runway_payload['runway']['already_below_reserve'])
        self.assertIsInstance(runway_payload['stale'], bool)
        self.assertTrue(runway_payload['headline'])
        self.assertIsInstance(runway_payload['options']['items'], list)

        export_path = self.root / 'a443-readonly-export.csv'
        export_one = self._run_cli(
            session_path, 'export', '--site', READONLY_SITE,
            '-o', str(export_path), '--json')
        self.assertEqual(export_one.returncode, 0)
        self.assertEqual(export_one.stderr, '')
        self._assert_secret_free(export_one, token_secret)
        export_one_payload = json.loads(export_one.stdout)
        self.assertEqual(export_one_payload['site_id'], READONLY_SITE)
        self.assertEqual(
            export_one_payload['filename'],
            f'atlasiq-{READONLY_SITE}-readings.csv')
        self.assertEqual(export_one_payload['row_count'], 1)
        self.assertEqual(export_one_payload['output'], str(export_path))
        self.assertNotIn('csv', export_one_payload)
        self.assertTrue(export_path.is_file())
        export_bytes = export_path.read_bytes()
        self.assertEqual(export_one_payload['bytes'], len(export_bytes))
        self.assertEqual(
            export_one_payload['sha256'],
            hashlib.sha256(export_bytes).hexdigest())
        exported_rows = list(csv.DictReader(io.StringIO(
            export_bytes.decode('utf-8'))))
        self.assertEqual(len(exported_rows), 1)
        self.assertEqual(exported_rows[0]['site_id'], READONLY_SITE)
        self.assertEqual(float(exported_rows[0]['fuel_level_l']), 185000.0)
        self.assertEqual(set(exported_rows[0]), set(CSV_HEADER.split(',')))

        export_all = self._run_cli(session_path, 'export', '--json')
        self.assertEqual(export_all.returncode, 0)
        self.assertEqual(export_all.stderr, '')
        self._assert_secret_free(export_all, token_secret)
        export_all_payload = json.loads(export_all.stdout)
        self.assertEqual(
            export_all_payload['filename'],
            'atlasiq-all-sites-readings.csv')
        self.assertEqual(export_all_payload['row_count'], 1)
        self.assertIn('csv', export_all_payload)
        all_rows = list(csv.DictReader(io.StringIO(
            export_all_payload['csv'])))
        self.assertEqual(len(all_rows), 1)
        self.assertEqual(all_rows[0]['site_id'], READONLY_SITE)
        self.assertEqual(all_rows[0], exported_rows[0])

        audit = self._run_cli(session_path, 'audit', '--json')
        self.assertEqual(audit.returncode, 0)
        self.assertEqual(audit.stderr, '')
        self._assert_secret_free(audit, token_secret)
        audit_payload = json.loads(audit.stdout)
        actions = [item['action'] for item in audit_payload['items']]
        self.assertEqual(actions.count('reading_manual'), 1)
        self.assertEqual(actions.count('data_export'), 1)
        self.assertEqual(actions.count('data_export_all'), 1)
        self.assertEqual(
            {item['tenant_id'] for item in audit_payload['items']},
            {self.tenant_readonly})
        self.assertTrue(any(
            entry.get('event') == 'login_succeeded'
            for entry in audit_payload['auth_entries']))
        self.assertTrue(all(
            item.get('action') != 'reading_manual'
            or item.get('tenant_id') == self.tenant_readonly
            for item in audit_payload['items']))

    def test_cli_exit_codes_1_to_6_and_secret_free_error_contract(self):
        session_path = self._session_path('errors.json')
        unauth = self._run_cli(session_path, 'sites', '--json')
        self.assertEqual(unauth.returncode, 4)
        self.assertEqual(unauth.stdout, '')
        self._assert_secret_free(unauth)
        unauth_error = self._error_payload(unauth)
        self.assertEqual(unauth_error.get('exit_code'), 4)
        self.assertIn('Not signed in', unauth_error.get('error', ''))
        self.assertFalse(session_path.exists())

        wrong_password = secrets.token_urlsafe(20)
        wrong = self._run_cli(
            session_path, 'login', '--email', EMAIL_ERRORS,
            '--password-stdin', '--json',
            input_text=wrong_password + '\n')
        self.assertEqual(wrong.returncode, 4)
        self.assertEqual(wrong.stdout, '')
        self._assert_secret_free(
            wrong, (wrong_password, self.password_errors))
        wrong_error = self._error_payload(wrong)
        self.assertEqual(wrong_error.get('status'), 401)
        self.assertEqual(wrong_error.get('exit_code'), 4)
        self.assertEqual(
            wrong_error.get('error'), 'Invalid email or password')
        self.assertNotIn(wrong_password, wrong.stdout + wrong.stderr)
        self.assertNotIn(self.password_errors, wrong.stdout + wrong.stderr)
        self.assertNotIn(EMAIL_ERRORS, wrong.stdout + wrong.stderr)
        self.assertFalse(session_path.exists())

        bad_url = self._run_cli(
            session_path, 'health', '--json',
            env_extra={'ATLASIQ_URL': 'http://203.0.113.10:8780'})
        self.assertEqual(bad_url.returncode, 2)
        self.assertEqual(bad_url.stdout, '')
        self._assert_secret_free(bad_url)
        bad_url_error = self._error_payload(bad_url)
        self.assertEqual(bad_url_error.get('exit_code'), 2)
        self.assertIn('Invalid ATLASIQ_URL', bad_url_error.get('error', ''))

        bad_limit = self._run_cli(
            session_path, 'readings', 'list', '--limit', '0', '--json',
            env_extra={'ATLASIQ_URL': 'http://127.0.0.1:1'})
        self.assertEqual(bad_limit.returncode, 2)
        self.assertEqual(bad_limit.stdout, '')
        self._assert_secret_free(bad_limit)
        self.assertIn('1 to 500', self._error_payload(bad_limit)['error'])

        closed_port = _free_loopback_port()
        unreachable_url = f'http://127.0.0.1:{closed_port}'
        doctor_unreachable = self._run_cli(
            session_path, 'doctor', '--json',
            env_extra={'ATLASIQ_URL': unreachable_url})
        self.assertEqual(doctor_unreachable.returncode, 3)
        self.assertEqual(doctor_unreachable.stderr, '')
        self._assert_secret_free(doctor_unreachable)
        doctor_report = json.loads(doctor_unreachable.stdout)
        self.assertEqual(doctor_report['base_url'], unreachable_url)
        self.assertFalse(doctor_report['server']['reachable'])
        self.assertIn('Cannot reach AtlasIQ server',
                      doctor_report['server']['error'])
        self.assertFalse(doctor_report['auth']['authenticated'])
        self.assertEqual(
            doctor_report['auth']['reason'], 'server unreachable')

        health_unreachable = self._run_cli(
            session_path, 'health', '--json',
            env_extra={'ATLASIQ_URL': unreachable_url})
        self.assertEqual(health_unreachable.returncode, 3)
        self.assertEqual(health_unreachable.stdout, '')
        self._assert_secret_free(health_unreachable)
        health_unreachable_error = self._error_payload(health_unreachable)
        self.assertEqual(health_unreachable_error.get('exit_code'), 3)
        self.assertIn('Cannot reach AtlasIQ server',
                      health_unreachable_error.get('error', ''))

        login_payload, session_token = self._login(
            session_path, EMAIL_ERRORS, self.password_errors)
        self.assertEqual(
            login_payload['principal']['tenant_id'], self.tenant_errors)
        error_secret = (self.password_errors, session_token)

        missing = self._run_cli(
            session_path, 'runway', MISSING_SITE, '--json')
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(missing.stdout, '')
        self._assert_secret_free(missing, error_secret)
        missing_error = self._error_payload(missing)
        self.assertEqual(missing_error.get('status'), 404)
        self.assertEqual(missing_error.get('exit_code'), 5)
        self.assertEqual(
            missing_error.get('error'), 'No ingested readings for this site')
        self.assertNotIn(
            'hours_to_reserve', missing.stdout + missing.stderr)
        self.assertNotIn(MISSING_SITE, missing.stdout + missing.stderr)

        blocker_dir = self.root / 'a443-session-target-dir'
        blocker_dir.mkdir(mode=0o700, exist_ok=True)
        local_error = self._run_cli(
            blocker_dir, 'login', '--email', EMAIL_ERRORS,
            '--password-stdin', '--json',
            input_text=self.password_errors + '\n')
        self.assertEqual(local_error.returncode, 1)
        self.assertEqual(local_error.stdout, '')
        self._assert_secret_free(local_error, error_secret)
        local_error_payload = self._error_payload(local_error)
        self.assertEqual(local_error_payload.get('exit_code'), 1)
        self.assertIn(
            'Could not save the session file',
            local_error_payload.get('error', ''))
        self.assertTrue(blocker_dir.is_dir())

        stub_server = ThreadingHTTPServer(
            ('127.0.0.1', 0), _InvalidJsonHandler)
        stub_thread = threading.Thread(
            target=stub_server.serve_forever, daemon=True)
        stub_thread.start()
        try:
            stub_url = f'http://127.0.0.1:{stub_server.server_port}'
            invalid = self._run_cli(
                self._session_path('stub-session.json'), 'health', '--json',
                env_extra={'ATLASIQ_URL': stub_url})
        finally:
            stub_server.shutdown()
            stub_server.server_close()
            stub_thread.join(timeout=5)
        self.assertEqual(invalid.returncode, 6)
        self.assertEqual(invalid.stdout, '')
        self._assert_secret_free(invalid)
        invalid_error = self._error_payload(invalid)
        self.assertEqual(invalid_error.get('exit_code'), 6)
        self.assertEqual(
            invalid_error.get('error'),
            'AtlasIQ returned an invalid JSON response.')
        self.assertNotIn(
            'not-json-A443-SERVER-BODY-MARKER',
            invalid.stdout + invalid.stderr)

    def test_a9_load_smoke_harness_entrypoints_and_bounded_synthetic_run(self):
        self.assertTrue(LOAD_CHECK_SCRIPT.is_file())
        source = LOAD_CHECK_SCRIPT.read_text(encoding='utf-8')
        self.assertTrue(source.startswith('#!/usr/bin/env python3\n'))
        tree = ast.parse(source)
        top_level_functions = {
            node.name for node in tree.body
            if isinstance(node, ast.FunctionDef)}
        self.assertIn('main', top_level_functions)
        self.assertIn('run_load_check', top_level_functions)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(
            imports <= set(sys.stdlib_module_names),
            f'non-stdlib imports: {sorted(imports - set(sys.stdlib_module_names))}')
        self.assertNotIn('corridor_lifeline', imports)
        self.assertFalse(imports & {
            'requests', 'httpx', 'aiohttp', 'urllib3'})

        env = self._harness_env()
        help_result = subprocess.run(
            [sys.executable, str(LOAD_CHECK_SCRIPT), '--help'],
            cwd=str(REPO), env=env, text=True, capture_output=True,
            timeout=30)
        self.assertEqual(help_result.returncode, 0)
        self.assertEqual(help_result.stderr, '')
        help_text = re.sub(r'\s+', ' ', help_result.stdout)
        self.assertIn('usage:', help_text)
        self.assertIn('--concurrency', help_text)
        self.assertIn('--rounds', help_text)
        self.assertIn('--timeout', help_text)
        self.assertIn('synthetic data only', help_text)
        self.assertNotIn('Traceback', help_result.stdout + help_result.stderr)
        for decoy in DECOY_SECRETS:
            self.assertNotIn(decoy, help_result.stdout + help_result.stderr)

        bounded = subprocess.run(
            [sys.executable, str(LOAD_CHECK_SCRIPT),
             '--concurrency', '1', '--rounds', '1'],
            cwd=str(REPO), env=env, text=True, capture_output=True,
            timeout=120)
        self.assertEqual(
            bounded.returncode, 0,
            f'load_check exited {bounded.returncode}')
        self.assertNotIn('Traceback', bounded.stdout + bounded.stderr)
        report = json.loads(bounded.stdout)
        self.assertEqual(
            report['check'], 'atlasiq-local-loopback-load-check')
        self.assertTrue(report['synthetic_data_only'])
        self.assertTrue(report['loopback_only'])
        self.assertTrue(report['pilot_only'])
        self.assertTrue(report['ok'])
        self.assertEqual(report['concurrency'], 1)
        self.assertEqual(report['rounds'], 1)
        expected_counts = {
            'health': 1, 'pilot_login': 1, 'pilot_session': 1,
            'runway': 1, 'csv_import': 1, 'csv_export': 1,
        }
        self.assertEqual(set(report['operations']), set(expected_counts))
        for name, count in expected_counts.items():
            operation = report['operations'][name]
            self.assertEqual(operation['requests'], count, name)
            self.assertEqual(operation['errors'], 0, name)
            self.assertEqual(operation['error_classes'], {}, name)
            self.assertEqual(
                set(operation['latency_ms']),
                {'p50', 'p95', 'p99', 'max'}, name)
            for value in operation['latency_ms'].values():
                self.assertIsInstance(value, (int, float), name)
                self.assertNotIsInstance(value, bool, name)
                self.assertTrue(math.isfinite(value), name)
                self.assertGreaterEqual(value, 0.0, name)
        totals = report['totals']
        self.assertEqual(totals['requests'], 6)
        self.assertEqual(totals['errors'], 0)
        self.assertEqual(totals['error_classes'], {})
        self.assertEqual(
            set(totals['latency_ms']), {'p50', 'p95', 'p99', 'max'})
        for value in totals['latency_ms'].values():
            self.assertIsInstance(value, (int, float))
            self.assertNotIsInstance(value, bool)
            self.assertTrue(math.isfinite(value))
            self.assertGreaterEqual(value, 0.0)

        combined_lower = (bounded.stdout + bounded.stderr).lower()
        for forbidden in (
            *DECOY_SECRETS, '@', 'example.invalid', 'password', 'cookie',
            'token', 'secret', 'csrf', 'request_id', 'tenant', 'load-site',
            '500000', '185000', '4200', '50000',
            'atlasiq_pilot_session', 'set-cookie', str(self.root),
        ):
            self.assertNotIn(
                str(forbidden).lower(), combined_lower, str(forbidden))

        for flags in (
            ('--concurrency', '0'), ('--concurrency', '9'),
            ('--rounds', '0'), ('--rounds', '21'), ('--timeout', '0'),
        ):
            with self.subTest(flags=flags):
                bad = subprocess.run(
                    [sys.executable, str(LOAD_CHECK_SCRIPT), *flags],
                    cwd=str(REPO), env=env, text=True, capture_output=True,
                    timeout=30)
                self.assertEqual(bad.returncode, 2)
                self.assertEqual(bad.stdout, '')
                self.assertIn('usage:', bad.stderr.lower())
                self.assertNotIn('Traceback', bad.stdout + bad.stderr)
                for decoy in DECOY_SECRETS:
                    self.assertNotIn(decoy, bad.stdout + bad.stderr)

    def _harness_env(self):
        env = self._base_env()
        env.update({
            'OPENAI_API_KEY': DECOY_SECRETS[0],
            'OPENAI_MODEL': DECOY_SECRETS[1],
            'ATLASIQ_ACCESS_TOKEN': DECOY_SECRETS[2],
            'ATLASIQ_PILOT_ONLY': 'false',
            'ATLASIQ_DATA_DIR': '/decoy/a443-data-dir',
            'A443_DECOY_SECRET': DECOY_SECRETS[3],
        })
        return env


if __name__ == '__main__':
    unittest.main()

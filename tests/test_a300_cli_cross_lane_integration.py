"""A300 CLI cross-lane integration proof (synthetic/local only).

Audit of existing CLI entry points on the merged tree before writing this file:
- ``scripts/atlasiq`` exposes doctor/health/login/logout/sites/runway/
  readings {list,add}/import/export/audit (mirrors pilot OpenAPI; no invented
  feedback/document/backup/provision commands).
- ``python -m corridor_lifeline.pilot_tenant_provisioning`` (A296) exposes
  provision-tenant / disable-tenant / enable-tenant.
- ``python -m corridor_lifeline.pilot_admin`` exposes existing lifecycle
  commands create-tenant/create-user/reset-password/disable-user/enable-user.
- ``python -m corridor_lifeline.pilot_backup`` exposes backup/restore;
  ``python -m corridor_lifeline.pilot_backup_drill`` (A292) exposes the
  self-cleaning synthetic backup/restore proof drill.
- Surfaces with NO CLI on current origin/main are audited honestly here by
  asserting no command/entry point was invented: A290 feedback backend is
  exposed over HTTP only; A289 document ingestion and A295 durable document
  store are module APIs only (no HTTP/CLI wiring yet); A293 tenant_audit is a
  module API used by A298 service wiring but has no dedicated CLI query
  command; A297 tenant_export_bundle is a module API only (no CLI/HTTP wiring).
  They are still exercised through their actual backend APIs where useful so
  backup/audit capture is proven.

No existing code files are edited by this lane. Every test uses disposable
temp directories/SQLite and loopback only; all credentials are generated at
runtime by A296 provisioning and never written to fixtures or logs.
"""
import argparse
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_document_store
from corridor_lifeline.mining_server import MiningService

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
TENANT_NAME = 'A300 Synthetic Provisioning Operator'
ADMIN_EMAIL = 'a300.admin@example.invalid'
SITE_MANUAL = 'a300-manual-site'
SITE_IMPORT = 'a300-import-site'
FEEDBACK_MESSAGE = 'A300-SYNTHETIC-FEEDBACK-MESSAGE-71'
FEEDBACK_TITLE = 'A300 Synthetic Feedback Title'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def minimal_env(home, *, session_file=None, base_url=None):
    env = {
        'HOME': str(home),
        'LANG': 'C.UTF-8',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONPATH': str(REPO),
        'OPENAI_API_KEY': '',
        'OPENAI_MODEL': '',
        'NO_PROXY': '*',
        'no_proxy': '*',
    }
    if session_file is not None:
        env['ATLASIQ_SESSION_FILE'] = str(session_file)
    if base_url is not None:
        env['ATLASIQ_URL'] = base_url
    return env


def run_process(argv, env, *, input_text=None, timeout=90):
    return subprocess.run(
        argv, input=input_text, text=True, capture_output=True,
        env=env, cwd=str(REPO), timeout=timeout)


def run_module(module, *args, env, input_text=None, timeout=90):
    return run_process(
        [sys.executable, '-m', module, *args], env,
        input_text=input_text, timeout=timeout)


def run_cli(env, *args, input_text=None, timeout=45):
    return run_process(
        [sys.executable, str(CLI_SCRIPT), *args], env,
        input_text=input_text, timeout=timeout)


def http_json(base, method, path, *, body=None, headers=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request_headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        request_headers.setdefault('Content-Type', 'application/json')
    request = urllib.request.Request(
        base + path, data=data, headers=request_headers, method=method)
    try:
        response = opener.open(request, timeout=10)
    except urllib.error.HTTPError as exc:
        response = exc
    raw = response.read()
    payload = json.loads(raw.decode('utf-8')) if raw else None
    return response.status, payload


@contextmanager
def running_mining_service(data_dir):
    service = MiningService(
        str(data_dir), 'x' * 32, pilot_only=True, auth_iterations=1000)
    server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                status, payload = http_json(base, 'GET', '/api/health')
                if status == 200 and payload.get('status') == 'ok':
                    break
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        else:
            raise AssertionError('in-process pilot server did not become ready')
        yield service, base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


class A300CliCrossLaneIntegrationTests(unittest.TestCase):
    def test_cli_entrypoint_inventory_and_no_invented_commands(self):
        # scripts/atlasiq exposes exactly its documented pilot API commands.
        loader = importlib.machinery.SourceFileLoader(
            'atlasiq_a300_parser', str(CLI_SCRIPT))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        parser = module.build_parser()
        top = next(action for action in parser._actions
                   if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(set(top.choices), {
            'doctor', 'health', 'login', 'logout', 'sites', 'runway',
            'readings', 'import', 'export', 'audit', 'agent-summary',
            'operator-summary'})
        readings = next(action for action in top.choices['readings']._actions
                        if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(set(readings.choices), {'list', 'add'})
        for absent in ('feedback', 'documents', 'document', 'backup', 'drill',
                       'provision', 'provision-tenant', 'admin'):
            self.assertNotIn(absent, top.choices)

        # Parser rejects unknown commands locally (exit 2), no invented surface.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / 'home'
            sessions = root / 'sessions'
            home.mkdir(mode=0o700)
            sessions.mkdir(mode=0o700)
            env = minimal_env(
                home, session_file=sessions / 'session.json',
                base_url='http://127.0.0.1:1')
            for command in ('feedback', 'documents', 'backup', 'provision'):
                with self.subTest(command=command):
                    result = run_cli(env, command, '--json')
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, '')
                    error = json.loads(result.stderr)
                    self.assertEqual(error['exit_code'], 2)
                    self.assertIn('invalid choice', error['error'])

        # Existing module CLIs are present with only their real subcommands.
        expected_module_help = {
            'corridor_lifeline.pilot_tenant_provisioning': [
                'provision-tenant', 'disable-tenant', 'enable-tenant'],
            'corridor_lifeline.pilot_backup': ['backup', 'restore'],
            'corridor_lifeline.pilot_admin': [
                'create-tenant', 'create-user', 'reset-password',
                'disable-user', 'enable-user'],
            'corridor_lifeline.pilot_backup_drill': ['--work-dir'],
        }
        with tempfile.TemporaryDirectory() as tmp:
            env = minimal_env(Path(tmp))
            for module_name, expected in expected_module_help.items():
                with self.subTest(module=module_name):
                    result = run_module(module_name, '--help', env=env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, '')
                    for token in expected:
                        self.assertIn(token, result.stdout)

        # Honest no-CLI surfaces: these modules have no parser/main entrypoint.
        no_cli_sources = {
            'feedback_loop.py': REPO / 'corridor_lifeline' / 'feedback_loop.py',
            'pilot_document_ingestion.py': (
                REPO / 'corridor_lifeline' / 'pilot_document_ingestion.py'),
            'pilot_document_store.py': (
                REPO / 'corridor_lifeline' / 'pilot_document_store.py'),
            'tenant_audit.py': REPO / 'corridor_lifeline' / 'tenant_audit.py',
            'tenant_export_bundle.py': (
                REPO / 'corridor_lifeline' / 'tenant_export_bundle.py'),
        }
        for label, path in no_cli_sources.items():
            with self.subTest(no_cli=label):
                source = path.read_text(encoding='utf-8')
                self.assertNotIn('ArgumentParser', source)
                self.assertNotIn("if __name__ == '__main__'", source)
                self.assertNotIn('if __name__ == "__main__"', source)
                import ast
                tree = ast.parse(source)
                self.assertFalse(any(
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == 'main' for node in ast.walk(tree)))

    def test_provisioning_cli_and_scripts_cli_end_to_end_against_backends(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a300-') as tmp:
            root = Path(tmp)
            data_dir = root / 'data'
            home = root / 'home'
            sessions = root / 'sessions'
            home.mkdir(mode=0o700)
            sessions.mkdir(mode=0o700)
            session_file = sessions / 'session.json'
            module_env = minimal_env(home)
            provision_args = (
                '--data-dir', str(data_dir), 'provision-tenant',
                '--name', TENANT_NAME, '--admin-email', ADMIN_EMAIL)

            dry = run_module(
                'corridor_lifeline.pilot_tenant_provisioning',
                *provision_args, '--dry-run', env=module_env)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertEqual(dry.stderr, '')
            dry_payload = json.loads(dry.stdout)
            self.assertTrue(dry_payload['dry_run'])
            self.assertIsNone(dry_payload['one_time_credential'])
            self.assertFalse(data_dir.exists())

            provisioned = run_module(
                'corridor_lifeline.pilot_tenant_provisioning',
                *provision_args, env=module_env)
            self.assertEqual(provisioned.returncode, 0, provisioned.stderr)
            self.assertEqual(provisioned.stderr, '')
            provision_payload = json.loads(provisioned.stdout)
            self.assertEqual(provision_payload['status'], 'provisioned')
            self.assertEqual(provision_payload['role'], 'admin')
            self.assertEqual(provision_payload['admin_email'], ADMIN_EMAIL)
            self.assertTrue(provision_payload['tenant_id'].startswith('ten_'))
            self.assertTrue(provision_payload['user_id'].startswith('usr_'))
            self.assertTrue(provision_payload['credential_issued_once'])
            credential = provision_payload['one_time_credential']
            self.assertIsInstance(credential, str)
            self.assertGreaterEqual(len(credential), 32)
            self.assertEqual(provisioned.stdout.count(credential), 1)
            self.assertNotIn(credential, provisioned.stderr)
            tenant_id = provision_payload['tenant_id']
            user_id = provision_payload['user_id']
            self.assertEqual(sorted(path.name for path in data_dir.iterdir()),
                             ['auth.sqlite3'])
            raw_auth_before = (data_dir / 'auth.sqlite3').read_bytes()
            self.assertNotIn(credential.encode('utf-8'), raw_auth_before)

            rerun = run_module(
                'corridor_lifeline.pilot_tenant_provisioning',
                *provision_args, env=module_env)
            self.assertEqual(rerun.returncode, 2)
            self.assertEqual(rerun.stdout, '')
            self.assertIn('re-run refused', rerun.stderr)
            self.assertNotIn(credential, rerun.stderr)
            self.assertEqual((data_dir / 'auth.sqlite3').read_bytes(),
                             raw_auth_before)

            with running_mining_service(data_dir) as (_service, base):
                cli_env = minimal_env(
                    home, session_file=session_file, base_url=base)
                health = run_cli(cli_env, 'health', '--json')
                self.assertEqual(health.returncode, 0, health.stderr)
                self.assertEqual(health.stderr, '')
                self.assertEqual(json.loads(health.stdout)['status'], 'ok')
                doctor = run_cli(cli_env, 'doctor', '--json')
                self.assertEqual(doctor.returncode, 0, doctor.stderr)
                doctor_payload = json.loads(doctor.stdout)
                self.assertTrue(doctor_payload['server']['reachable'])
                self.assertFalse(doctor_payload['auth']['authenticated'])

                login = run_cli(
                    cli_env, 'login', '--email', ADMIN_EMAIL,
                    '--password-stdin', '--json',
                    input_text=credential + '\n')
                self.assertEqual(login.returncode, 0, login.stderr)
                self.assertEqual(login.stderr, '')
                login_payload = json.loads(login.stdout)
                self.assertEqual(login_payload['status'], 'authenticated')
                self.assertEqual(login_payload['principal'], {
                    'user_id': user_id, 'tenant_id': tenant_id,
                    'email': ADMIN_EMAIL, 'role': 'admin'})
                self.assertTrue(session_file.is_file())
                self.assertEqual(stat.S_IMODE(session_file.stat().st_mode),
                                 0o600)
                session_token = json.loads(
                    session_file.read_text(encoding='utf-8'))['session_cookie']
                login_blob = login.stdout + login.stderr
                for secret in (credential, session_token,
                               'atlasiq_pilot_session', 'session_cookie'):
                    self.assertNotIn(secret, login_blob)

                doctor_auth = run_cli(cli_env, 'doctor', '--json')
                self.assertEqual(doctor_auth.returncode, 0, doctor_auth.stderr)
                self.assertTrue(json.loads(doctor_auth.stdout)['auth'][
                    'authenticated'])
                sites_empty = run_cli(cli_env, 'sites', '--json')
                self.assertEqual(sites_empty.returncode, 0, sites_empty.stderr)
                self.assertEqual(json.loads(sites_empty.stdout),
                                 {'items': [], 'count': 0})

                now = datetime.now(timezone.utc)
                measured = (now - timedelta(hours=1)).replace(
                    microsecond=0).isoformat()
                add_args = (
                    'readings', 'add', '--site-id', SITE_MANUAL,
                    '--measured-at', measured, '--tank-capacity-l', '500000',
                    '--fuel-level-l', '185000', '--burn-lph', '4200',
                    '--reserve-l', '50000')
                add_dry = run_cli(
                    cli_env, *add_args, '--dry-run', '--json')
                self.assertEqual(add_dry.returncode, 0, add_dry.stderr)
                self.assertTrue(json.loads(add_dry.stdout)['dry_run'])
                self.assertEqual(json.loads(run_cli(
                    cli_env, 'readings', 'list', '--json').stdout)['count'], 0)
                add_real = run_cli(cli_env, *add_args, '--json')
                self.assertEqual(add_real.returncode, 0, add_real.stderr)
                reading = json.loads(add_real.stdout)['reading']
                self.assertEqual(reading['tenant_id'], tenant_id)
                self.assertEqual(reading['actor'], ADMIN_EMAIL)
                self.assertEqual(reading['source'], 'manual')
                self.assertEqual(reading['site_id'], SITE_MANUAL)
                self.assertAlmostEqual(reading['fuel_level_l'], 185000.0)

                csv_path = root / 'a300-import.csv'
                csv_path.write_text('\n'.join([
                    CSV_HEADER,
                    f'{SITE_IMPORT},{(now - timedelta(hours=3)).isoformat()},'
                    '400000,150000,3000,40000,,,',
                    f'{SITE_IMPORT},{(now - timedelta(hours=2)).isoformat()},'
                    '400000,148000,3000,40000,,,',
                ]) + '\n', encoding='utf-8')
                import_dry = run_cli(
                    cli_env, 'import', str(csv_path), '--dry-run', '--json')
                self.assertEqual(import_dry.returncode, 0, import_dry.stderr)
                self.assertEqual(json.loads(import_dry.stdout)['rows'], 2)
                import_real = run_cli(
                    cli_env, 'import', str(csv_path), '--json')
                self.assertEqual(import_real.returncode, 0, import_real.stderr)
                imported = json.loads(import_real.stdout)
                self.assertEqual(imported['imported'], 2)
                self.assertEqual(imported['sites'], [SITE_IMPORT])
                self.assertEqual(imported['row_errors'], [])
                sites = json.loads(run_cli(
                    cli_env, 'sites', '--json').stdout)
                by_site = {item['site_id']: item for item in sites['items']}
                self.assertEqual(set(by_site), {SITE_MANUAL, SITE_IMPORT})
                self.assertEqual(by_site[SITE_MANUAL]['reading_count'], 1)
                self.assertEqual(by_site[SITE_IMPORT]['reading_count'], 2)
                listed = run_cli(
                    cli_env, 'readings', 'list', '--site', SITE_IMPORT,
                    '--json')
                self.assertEqual(listed.returncode, 0, listed.stderr)
                listed_payload = json.loads(listed.stdout)
                self.assertEqual(listed_payload['count'], 2)
                self.assertTrue(all(
                    item['tenant_id'] == tenant_id
                    for item in listed_payload['items']))

                runway = run_cli(cli_env, 'runway', SITE_MANUAL, '--json')
                self.assertEqual(runway.returncode, 0, runway.stderr)
                runway_payload = json.loads(runway.stdout)
                self.assertEqual(runway_payload['tenant_id'], tenant_id)
                self.assertEqual(runway_payload['reading_id'],
                                 reading['id'])
                self.assertTrue(runway_payload['headline'].strip())
                self.assertTrue(runway_payload['options']['items'])
                self.assertIn('cost_feasibility_note',
                              runway_payload['options'])
                human_runway = run_cli(cli_env, 'runway', SITE_MANUAL)
                self.assertEqual(human_runway.returncode, 0,
                                 human_runway.stderr)
                self.assertEqual(human_runway.stdout.splitlines()[0],
                                 runway_payload['headline'])

                # A290 feedback backend exists over HTTP, with no CLI command.
                csrf_status, csrf_payload = http_json(
                    base, 'GET', '/api/pilot/csrf')
                self.assertEqual(csrf_status, 200)
                csrf_token = csrf_payload['csrf_token']
                auth_headers = {
                    'Cookie': f'atlasiq_pilot_session={session_token}',
                    'Origin': base,
                    'X-AtlasIQ-Token': csrf_token,
                }
                feedback_status, feedback_payload = http_json(
                    base, 'POST', '/api/pilot/feedback',
                    body={'category': 'bug', 'message': FEEDBACK_MESSAGE,
                          'title': FEEDBACK_TITLE},
                    headers=auth_headers)
                self.assertEqual(feedback_status, 201, feedback_payload)
                feedback = feedback_payload['feedback']
                self.assertEqual(feedback['tenant_id'], tenant_id)
                self.assertEqual(feedback['actor'], ADMIN_EMAIL)
                self.assertEqual(feedback['status'], 'new')
                status_update, updated_payload = http_json(
                    base, 'POST', '/api/pilot/feedback/status',
                    body={'feedback_id': feedback['id'], 'status': 'triaged'},
                    headers=auth_headers)
                self.assertEqual(status_update, 200, updated_payload)
                self.assertEqual(updated_payload['feedback']['status'],
                                 'triaged')
                summary_status, summary_payload = http_json(
                    base, 'GET', '/api/pilot/feedback/summary',
                    headers={'Cookie': f'atlasiq_pilot_session={session_token}'})
                self.assertEqual(summary_status, 200)
                self.assertEqual(summary_payload['total'], 1)
                self.assertEqual(summary_payload['by_status']['triaged'], 1)
                self.assertEqual(summary_payload['by_category']['bug'], 1)

                export_file = root / 'site-export.csv'
                export_one = run_cli(
                    cli_env, 'export', '--site', SITE_MANUAL,
                    '-o', str(export_file), '--json')
                self.assertEqual(export_one.returncode, 0, export_one.stderr)
                export_payload = json.loads(export_one.stdout)
                self.assertEqual(export_payload['site_id'], SITE_MANUAL)
                self.assertEqual(export_payload['row_count'], 1)
                self.assertEqual(export_payload['output'], str(export_file))
                self.assertEqual(len(export_payload['sha256']), 64)
                self.assertNotIn('csv', export_payload)
                exported_rows = list(csv.DictReader(io.StringIO(
                    export_file.read_text(encoding='utf-8'))))
                self.assertEqual(len(exported_rows), 1)
                self.assertEqual(exported_rows[0]['site_id'], SITE_MANUAL)
                self.assertNotIn(credential,
                                 export_one.stdout + export_one.stderr)
                self.assertNotIn(session_token,
                                 export_one.stdout + export_one.stderr)

                export_all = run_cli(cli_env, 'export', '--json')
                self.assertEqual(export_all.returncode, 0, export_all.stderr)
                export_all_payload = json.loads(export_all.stdout)
                self.assertEqual(export_all_payload['row_count'], 3)
                self.assertIn('csv', export_all_payload)
                all_rows = list(csv.DictReader(io.StringIO(
                    export_all_payload['csv'])))
                self.assertEqual({row['site_id'] for row in all_rows},
                                 {SITE_MANUAL, SITE_IMPORT})

                audit = run_cli(cli_env, 'audit', '--json')
                self.assertEqual(audit.returncode, 0, audit.stderr)
                self.assertEqual(audit.stderr, '')
                audit_payload = json.loads(audit.stdout)
                self.assertEqual(set(audit_payload), {'items', 'auth_entries'})
                actions = [item['action'] for item in audit_payload['items']]
                for action in ('reading_manual', 'reading_csv_import',
                               'data_export', 'data_export_all',
                               'feedback_created',
                               'feedback_status_changed'):
                    self.assertIn(action, actions)
                self.assertTrue(all(item['tenant_id'] == tenant_id
                                    for item in audit_payload['items']))
                self.assertTrue(all(item['actor'] == ADMIN_EMAIL
                                    for item in audit_payload['items']))
                self.assertTrue(any(
                    entry.get('event') == 'login_succeeded'
                    for entry in audit_payload['auth_entries']))
                self.assertTrue(all(entry.get('tenant_id') == tenant_id
                                    for entry in audit_payload['auth_entries']))
                audit_blob = audit.stdout + audit.stderr
                for secret in (credential, session_token,
                               FEEDBACK_MESSAGE, FEEDBACK_TITLE):
                    self.assertNotIn(secret, audit_blob)

                logout = run_cli(cli_env, 'logout', '--json')
                self.assertEqual(logout.returncode, 0, logout.stderr)
                logout_payload = json.loads(logout.stdout)
                self.assertEqual(logout_payload['status'], 'signed_out')
                self.assertTrue(logout_payload['server_revoked'])
                self.assertFalse(session_file.exists())
                signed_out = run_cli(cli_env, 'sites', '--json')
                self.assertEqual(signed_out.returncode, 4)
                self.assertEqual(json.loads(signed_out.stderr)['exit_code'], 4)

            # A289/A295 document backend has no CLI; exercise the real durable
            # store against the provisioned tenant and prove backup includes it.
            store = pilot_document_store.PilotDocumentStore(
                data_dir / 'pilot.sqlite3')
            try:
                document = store.ingest(
                    tenant_id, 'a300-synthetic-readings.csv',
                    ('site_id,measured_at,tank_capacity_l,fuel_level_l,'
                     'burn_lph,reserve_l\nsynthetic-a300-doc,'
                     '2026-12-19T06:00:00+08:00,500000,185000,4200,50000\n'
                     ).encode('utf-8'),
                    actor=ADMIN_EMAIL)
                self.assertTrue(document['ok'])
                self.assertEqual(document['tenant_id'], tenant_id)
                self.assertTrue(document['upload_id'].startswith('upl_'))
                self.assertEqual(store.count_uploads(tenant_id), 1)
                self.assertEqual(
                    [item['upload_id'] for item in store.list_uploads(tenant_id)],
                    [document['upload_id']])
            finally:
                store.close()

            # Existing backup/restore CLI captures all merged pilot stores.
            backup_dir = root / 'backup'
            restore_dir = root / 'restored'
            backup_result = run_module(
                'corridor_lifeline.pilot_backup', 'backup',
                '--data-dir', str(data_dir), '--backup-dir', str(backup_dir),
                env=module_env)
            self.assertEqual(backup_result.returncode, 0, backup_result.stderr)
            self.assertEqual(backup_result.stderr, '')
            backup_receipt = json.loads(backup_result.stdout)
            self.assertIs(backup_receipt['encrypted'], False)
            self.assertEqual(set(backup_receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3',
                              'mining.sqlite3'})
            self.assertTrue(all(entry['integrity'] == 'ok' for entry in
                                backup_receipt['files'].values()))
            restore_result = run_module(
                'corridor_lifeline.pilot_backup', 'restore',
                '--backup-dir', str(backup_dir),
                '--target-dir', str(restore_dir), env=module_env)
            self.assertEqual(restore_result.returncode, 0,
                             restore_result.stderr)
            self.assertEqual(restore_result.stderr, '')
            restore_receipt = json.loads(restore_result.stdout)
            self.assertEqual(restore_receipt['files'],
                             backup_receipt['files'])
            with tempfile.TemporaryDirectory() as inspect_tmp:
                import sqlite3
                auth_db = sqlite3.connect(str(restore_dir / 'auth.sqlite3'))
                pilot_db = sqlite3.connect(str(restore_dir / 'pilot.sqlite3'))
                try:
                    self.assertEqual(auth_db.execute(
                        'SELECT COUNT(*) FROM tenants WHERE id=?',
                        (tenant_id,)).fetchone()[0], 1)
                    self.assertEqual(auth_db.execute(
                        'SELECT COUNT(*) FROM users WHERE id=? AND email=?',
                        (user_id, ADMIN_EMAIL)).fetchone()[0], 1)
                    self.assertEqual(pilot_db.execute(
                        'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                        (tenant_id,)).fetchone()[0], 3)
                    self.assertEqual(pilot_db.execute(
                        'SELECT COUNT(*) FROM pilot_feedback WHERE tenant_id=?',
                        (tenant_id,)).fetchone()[0], 1)
                    self.assertEqual(pilot_db.execute(
                        'SELECT COUNT(*) FROM pilot_document_uploads'
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0], 1)
                finally:
                    auth_db.close()
                    pilot_db.close()
            restored_raw = (restore_dir / 'auth.sqlite3').read_bytes()
            self.assertNotIn(credential.encode('utf-8'), restored_raw)

    def test_disabled_tenant_and_pilot_admin_cli_lifecycle_cross_lane(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a300-life-') as tmp:
            root = Path(tmp)
            data_dir = root / 'data'
            home = root / 'home'
            sessions = root / 'sessions'
            home.mkdir(mode=0o700)
            sessions.mkdir(mode=0o700)
            module_env = minimal_env(home)
            provisioned = run_module(
                'corridor_lifeline.pilot_tenant_provisioning',
                '--data-dir', str(data_dir), 'provision-tenant',
                '--name', TENANT_NAME, '--admin-email', ADMIN_EMAIL,
                env=module_env)
            self.assertEqual(provisioned.returncode, 0, provisioned.stderr)
            payload = json.loads(provisioned.stdout)
            tenant_id = payload['tenant_id']
            credential = payload['one_time_credential']

            with running_mining_service(data_dir) as (_service, base):
                env_a = minimal_env(
                    home, session_file=sessions / 'a.json', base_url=base)
                login = run_cli(
                    env_a, 'login', '--email', ADMIN_EMAIL,
                    '--password-stdin', '--json',
                    input_text=credential + '\n')
                self.assertEqual(login.returncode, 0, login.stderr)
                self.assertEqual(run_cli(env_a, 'sites', '--json').returncode, 0)

                disable_tenant = run_module(
                    'corridor_lifeline.pilot_tenant_provisioning',
                    '--data-dir', str(data_dir), 'disable-tenant',
                    '--tenant-id', tenant_id, env=module_env)
                self.assertEqual(disable_tenant.returncode, 0,
                                 disable_tenant.stderr)
                self.assertEqual(disable_tenant.stderr, '')
                disabled_payload = json.loads(disable_tenant.stdout)
                self.assertEqual(disabled_payload['status'], 'disabled')
                self.assertEqual(disabled_payload['users_disabled'], 1)
                denied = run_cli(
                    minimal_env(home, session_file=sessions / 'denied.json',
                                base_url=base),
                    'login', '--email', ADMIN_EMAIL, '--password-stdin',
                    '--json', input_text=credential + '\n')
                self.assertEqual(denied.returncode, 4, denied.stderr)
                self.assertEqual(denied.stdout, '')
                denied_error = json.loads(denied.stderr)
                self.assertEqual(denied_error['status'], 401)
                self.assertEqual(denied_error['error'],
                                 'Invalid email or password')
                self.assertNotIn(credential, denied.stdout + denied.stderr)
                old_session = run_cli(env_a, 'sites', '--json')
                self.assertEqual(old_session.returncode, 4)

                enable_tenant = run_module(
                    'corridor_lifeline.pilot_tenant_provisioning',
                    '--data-dir', str(data_dir), 'enable-tenant',
                    '--tenant-id', tenant_id, env=module_env)
                self.assertEqual(enable_tenant.returncode, 0,
                                 enable_tenant.stderr)
                self.assertEqual(enable_tenant.stderr, '')
                self.assertEqual(json.loads(enable_tenant.stdout)['status'],
                                 'active')
                relogin = run_cli(
                    env_a, 'login', '--email', ADMIN_EMAIL,
                    '--password-stdin', '--json',
                    input_text=credential + '\n')
                self.assertEqual(relogin.returncode, 0, relogin.stderr)
                self.assertEqual(run_cli(env_a, 'sites', '--json').returncode, 0)

                # Existing pilot_admin CLI lifecycle interoperates with the
                # A296-provisioned tenant and the scripts/atlasiq session.
                disable_user = run_module(
                    'corridor_lifeline.pilot_admin',
                    '--data-dir', str(data_dir), 'disable-user',
                    '--tenant-id', tenant_id, '--email', ADMIN_EMAIL,
                    env=module_env)
                self.assertEqual(disable_user.returncode, 0,
                                 disable_user.stderr)
                self.assertEqual(disable_user.stderr, '')
                disabled_user_payload = json.loads(disable_user.stdout)
                self.assertEqual(disabled_user_payload['status'], 'disabled')
                self.assertGreaterEqual(
                    disabled_user_payload['sessions_revoked'], 1)
                self.assertEqual(run_cli(env_a, 'sites', '--json').returncode, 4)
                denied_after_disable = run_cli(
                    env_a, 'login', '--email', ADMIN_EMAIL,
                    '--password-stdin', '--json',
                    input_text=credential + '\n')
                self.assertEqual(denied_after_disable.returncode, 4)
                self.assertNotIn(credential,
                                 denied_after_disable.stdout
                                 + denied_after_disable.stderr)

                enable_user = run_module(
                    'corridor_lifeline.pilot_admin',
                    '--data-dir', str(data_dir), 'enable-user',
                    '--tenant-id', tenant_id, '--email', ADMIN_EMAIL,
                    env=module_env)
                self.assertEqual(enable_user.returncode, 0, enable_user.stderr)
                self.assertEqual(enable_user.stderr, '')
                self.assertEqual(json.loads(enable_user.stdout)['status'],
                                 'enabled')
                recovered = run_cli(
                    env_a, 'login', '--email', ADMIN_EMAIL,
                    '--password-stdin', '--json',
                    input_text=credential + '\n')
                self.assertEqual(recovered.returncode, 0, recovered.stderr)
                self.assertEqual(run_cli(env_a, 'sites', '--json').returncode, 0)
                logout = run_cli(env_a, 'logout', '--json')
                self.assertEqual(logout.returncode, 0, logout.stderr)

    def test_backup_drill_cli_runs_end_to_end_on_current_tree(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a300-drill-') as tmp:
            root = Path(tmp)
            home = root / 'home'
            home.mkdir(mode=0o700)
            work_dir = root / 'drill-artifacts'
            result = run_module(
                'corridor_lifeline.pilot_backup_drill',
                '--work-dir', str(work_dir),
                env=minimal_env(home), timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertNotIn('Traceback', result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report['status'], 'pass')
            self.assertIs(report['synthetic_only'], True)
            self.assertIs(report['encrypted'], False)
            self.assertEqual(report['engine'],
                             'corridor_lifeline.pilot_backup')
            self.assertEqual(report['manifest'], 'manifest.json')
            self.assertTrue(report['checks'])
            self.assertTrue(all(report['checks'].values()),
                            report['checks'])
            self.assertEqual(set(report['backup_files']),
                             {'auth.sqlite3', 'pilot.sqlite3',
                              'mining.sqlite3'})
            self.assertTrue(report['refusals']['corrupt']['refused'])
            self.assertFalse(
                report['refusals']['corrupt']['target_created'])
            self.assertTrue(report['refusals']['truncated']['refused'])
            self.assertFalse(
                report['refusals']['truncated']['target_created'])
            self.assertTrue((work_dir / 'snapshot' / 'manifest.json').is_file())
            self.assertTrue((work_dir / 'restored-data' / 'auth.sqlite3').is_file())


if __name__ == '__main__':
    unittest.main()

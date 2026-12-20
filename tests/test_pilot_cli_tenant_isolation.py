"""A120 focused proof: pilot CLI cross-tenant isolation end-to-end.

Audit first: existing coverage already proves parts of CLI cross-tenant
isolation — A20 real-server CLI foreign site/runway/export/audit denials
(`tests/test_pilot_integration_cli_load.py:437-500`), A110 real pilot-only
pagination/audit tenant isolation (`tests/test_pilot_cli_pagination_integration.py:209-276`),
A114 real pilot-only CLI sites isolation + other-tenant session unaffected
(`tests/test_pilot_cli_session_lifecycle.py:150-225`), and A45/A61 server HTTP
isolation/error-contract tests (`tests/test_a45_pilot_pagination.py:259-315`,
`tests/test_pilot_http_error_contract.py:264-332`). Uncovered CLI gap: no single
real pilot-only server + real CLI subprocess proof that tenant A cannot list or
read tenant B's sites/readings/audit with B's actual reading IDs and audit IDs,
tenant ID, email and site absent from stdout+stderr, while foreign-site runway/
export give generic missing-site-parity 404 errors and tenant B still sees only
its own data.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 't' * 32
EMAIL_A = 'a120-alpha@example.invalid'
EMAIL_B = 'a120-beta@example.invalid'
PASSWORD_A = 'correct-horse-A120-alpha'
PASSWORD_B = 'correct-horse-A120-beta'
SITE_A = 'a120-alpha-private-site'
SITE_B = 'a120-beta-private-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')


def reading(site_id, measured_at, level):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliTenantIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a120-')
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
        cls.tenant_a = cls.service.auth.create_tenant('A120 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A120 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [
                reading(SITE_A, '2024-01-01T00:00:00+00:00', 185000),
                reading(SITE_A, '2024-01-01T00:01:00+00:00', 184000),
            ], actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [
                reading(SITE_B, '2024-01-01T00:05:00+00:00', 220000),
                reading(SITE_B, '2024-01-01T00:06:00+00:00', 219000),
                reading(SITE_B, '2024-01-01T00:07:00+00:00', 218000),
            ], actor=EMAIL_B, source='manual')
        cls.ids_a = list(reversed([item['reading']['id'] for item in stored_a]))
        cls.ids_b = list(reversed([item['reading']['id'] for item in stored_b]))
        cls.audit_ids_a = [item['id'] for item in cls.service.pilot_store.list_audit(
            cls.tenant_a, 500, 0)]
        cls.audit_ids_b = [item['id'] for item in cls.service.pilot_store.list_audit(
            cls.tenant_b, 500, 0)]
        cls.login_cli('a.json', EMAIL_A, PASSWORD_A)
        cls.login_cli('b.json', EMAIL_B, PASSWORD_B)
        cls.token_a = cls.session_token('a.json')
        cls.token_b = cls.session_token('b.json')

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
        combined = result.stdout + result.stderr
        if (password in combined or token in combined
                or 'atlasiq_pilot_session' in combined):
            raise AssertionError('login output leaked credentials or cookie name')

    @classmethod
    def session_token(cls, session_name):
        path = cls.sessions / session_name
        return json.loads(path.read_text(encoding='utf-8'))['session_cookie']

    def assert_no_leak(self, text, *foreign_values):
        secrets = (PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
                   self.service.csrf, 'atlasiq_pilot_session', 'session_cookie', 'csrf')
        for secret in secrets:
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)
        for foreign in foreign_values:
            self.assertNotIn(foreign, text)

    def cli_json(self, session_name, *args):
        result = self.run_cli(session_name, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        return result, json.loads(result.stdout)

    def foreign_b(self):
        return (*self.ids_b, self.tenant_b, EMAIL_B, SITE_B)

    def foreign_a(self):
        return (*self.ids_a, self.tenant_a, EMAIL_A, SITE_A)

    def test_tenant_a_cli_cannot_list_or_read_tenant_b_sites_readings_audit(self):
        # Tenant A sites list contains only A's site; no B IDs/tenant/email/site.
        a_sites_res, a_sites = self.cli_json('a.json', 'sites', '--json')
        self.assertEqual([item['site_id'] for item in a_sites['items']], [SITE_A])
        self.assert_no_leak(a_sites_res.stdout + a_sites_res.stderr, *self.foreign_b())

        # Tenant A readings: default and B-only site filter expose no B rows.
        a_readings_res, a_readings = self.cli_json(
            'a.json', 'readings', 'list', '--json')
        self.assertEqual([item['id'] for item in a_readings['items']], self.ids_a)
        self.assertEqual(a_readings['count'], 2)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_readings['items']))
        self.assert_no_leak(a_readings_res.stdout + a_readings_res.stderr,
                            *self.foreign_b())
        foreign_filter_res, foreign_filter = self.cli_json(
            'a.json', 'readings', 'list', '--site', SITE_B, '--json')
        self.assertEqual(foreign_filter, {'items': [], 'count': 0})
        self.assert_no_leak(foreign_filter_res.stdout + foreign_filter_res.stderr,
                            *self.foreign_b())

        # Tenant A audit full list exposes only A audit rows/auth entries, no B IDs.
        a_audit_res, a_audit = self.cli_json('a.json', 'audit', '--json')
        self.assertEqual([item['id'] for item in a_audit['items']],
                         self.audit_ids_a)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_audit['items']))
        self.assertTrue(a_audit['auth_entries'])
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in a_audit['auth_entries']))
        self.assert_no_leak(a_audit_res.stdout + a_audit_res.stderr,
                            *self.foreign_b())

        # Symmetric: tenant B sees only its own site/readings/audit, no A data.
        b_sites_res, b_sites = self.cli_json('b.json', 'sites', '--json')
        self.assertEqual([item['site_id'] for item in b_sites['items']], [SITE_B])
        self.assert_no_leak(b_sites_res.stdout + b_sites_res.stderr,
                            *self.foreign_a())
        b_readings_res, b_readings = self.cli_json(
            'b.json', 'readings', 'list', '--json')
        self.assertEqual([item['id'] for item in b_readings['items']], self.ids_b)
        self.assertEqual(b_readings['count'], 3)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_readings['items']))
        self.assert_no_leak(b_readings_res.stdout + b_readings_res.stderr,
                            *self.foreign_a())
        b_audit_res, b_audit = self.cli_json('b.json', 'audit', '--json')
        self.assertEqual([item['id'] for item in b_audit['items']],
                         self.audit_ids_b)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_audit['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_b
                            for entry in b_audit['auth_entries']))
        self.assert_no_leak(b_audit_res.stdout + b_audit_res.stderr,
                            *self.foreign_a())

    def test_tenant_a_foreign_site_errors_are_generic_missing_site_parity_no_leak(self):
        foreign = self.foreign_b()
        missing_site = 'a120-never-seen-site'

        # Foreign runway and missing runway return identical generic payloads.
        foreign_runway = self.run_cli(
            'a.json', 'runway', SITE_B, '--json')
        self.assertEqual(foreign_runway.returncode, 5, foreign_runway.stderr)
        self.assertEqual(foreign_runway.stdout, '')
        self.assert_no_leak(foreign_runway.stdout + foreign_runway.stderr, *foreign)
        foreign_error = json.loads(foreign_runway.stderr)
        self.assertEqual(set(foreign_error),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(foreign_error['exit_code'], 5)
        self.assertEqual(foreign_error['status'], 404)
        self.assertEqual(foreign_error['error'], 'No ingested readings for this site')
        self.assertRegex(foreign_error['request_id'], REQUEST_ID_RE)
        missing_runway = self.run_cli(
            'a.json', 'runway', missing_site, '--json')
        self.assertEqual(missing_runway.returncode, 5, missing_runway.stderr)
        self.assertEqual(missing_runway.stdout, '')
        self.assert_no_leak(missing_runway.stdout + missing_runway.stderr, *foreign)
        missing_error = json.loads(missing_runway.stderr)
        visible = lambda payload: {key: value for key, value in payload.items()
                                   if key != 'request_id'}
        self.assertEqual(visible(foreign_error), visible(missing_error))

        # Foreign export and missing export return identical generic payloads.
        foreign_export = self.run_cli(
            'a.json', 'export', '--site', SITE_B, '--json')
        self.assertEqual(foreign_export.returncode, 5, foreign_export.stderr)
        self.assertEqual(foreign_export.stdout, '')
        self.assert_no_leak(foreign_export.stdout + foreign_export.stderr, *foreign)
        foreign_export_error = json.loads(foreign_export.stderr)
        self.assertEqual(set(foreign_export_error),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(foreign_export_error['exit_code'], 5)
        self.assertEqual(foreign_export_error['status'], 404)
        self.assertEqual(foreign_export_error['error'],
                         'No ingested readings found for export')
        self.assertRegex(foreign_export_error['request_id'], REQUEST_ID_RE)
        missing_export = self.run_cli(
            'a.json', 'export', '--site', missing_site, '--json')
        self.assertEqual(missing_export.returncode, 5, missing_export.stderr)
        self.assertEqual(missing_export.stdout, '')
        self.assert_no_leak(missing_export.stdout + missing_export.stderr, *foreign)
        missing_export_error = json.loads(missing_export.stderr)
        self.assertEqual(visible(foreign_export_error), visible(missing_export_error))

        # Human foreign error stays generic and never echoes foreign site/IDs/tenant.
        human = self.run_cli('a.json', 'export', '--site', SITE_B)
        self.assertEqual(human.returncode, 5)
        self.assertEqual(human.stdout, '')
        self.assertEqual(human.stderr,
                         'error: No ingested readings found for export\n')
        self.assert_no_leak(human.stdout + human.stderr, *foreign)


if __name__ == '__main__':
    unittest.main()

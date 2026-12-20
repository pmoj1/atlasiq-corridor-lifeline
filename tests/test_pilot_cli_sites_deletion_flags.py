"""A189 focused proof: pilot CLI sites-deletion flags/arguments honesty.

Audit first — existing coverage cited (not duplicated):
- CLI has no delete command: `scripts/atlasiq:863-919` parser defines only
  `doctor`/`health`/`login`/`logout`/`sites`/`runway`/`readings list`/
  `readings add`/`import`/`export`/`audit` (no top-level `delete`, no `sites
  delete/remove/rm`, no `--delete`/`--confirm`/`--yes`/`--force` flags);
  `COMMANDS :923-933` and `main :936-951` dispatch no deletion handler;
  `cli/SKILL.md:39-41` states there is no `delete` command and site-reading
  deletion is an operator API action. `tests/test_cli_openapi_coverage.py:107-111`
  statically records `DELETE /api/pilot/sites/{site_id}/readings` as
  intentionally not exposed by the CLI.
- Backend site-reading deletion truth: `corridor_lifeline/mining_server.py:829-842`
  `pilot_delete_site_readings` is session/tenant scoped, enforces write rate
  limit, deletes via store, returns generic 404 `No ingested readings for this
  site` for missing/foreign/already-deleted and 200
  `{status:'deleted',site_id,deleted_count}`; `do_DELETE :1573-1646` requires
  Host/Origin/CSRF/auth, exact path `/api/pilot/sites/{site_id}/readings`,
  bounded JSON body and exact `confirm == site_id`; `pilot_data.py:408-443`
  `delete_site_readings` tenant-scoped `BEGIN IMMEDIATE` delete + safe
  `data_deletion` audit (zero rows rolls back/no audit; quota fails closed);
  `docs/api/pilot-openapi.json:1924-2038` documents route/confirm/404/422/200.
- Deletion semantics and post-deletion observability are already proven:
  A184 `tests/test_pilot_cli_readings_deletion_flags.py:309-518` proves own-site
  deletion affects only named site/tenant, same-named B unaffected, CLI
  readings/sites/runway/audit honest empty/retained-audit side effects, repeat
  deletion generic 404 no new audit, no secret/stack/foreign leak, and A184
  `:243-307` already rejects some generic delete/readings-delete invocations;
  A186 `tests/test_pilot_tenant_deletion_cascade.py` proves tenant deletion
  cascade/delivery/audit/repeat honesty; `tests/test_pilot_http.py:927-1032`
  proves cascade/confirmation/auth, `:1034-1098` proves other-tenant deletion
  cannot cross tenants and foreign/missing are indistinguishable generic 404
  with B unchanged/no leak, `:1100-1124` proves rollback; 
  `tests/test_backend_contract.py:369-417` proves happy path/repeat 404/audit;
  `tests/test_pilot_site_lifecycle.py:108-148` proves site lifecycle/update
  endpoints absent generic no side effects; `tests/test_pilot_readings_deletion_proof.py:27-115`
  proves deletion response/audit/DB secret safety; A186
  `tests/test_pilot_tenant_deletion_cascade.py:330-500` proves own-delete
  delivery cascade, repeat 404 no audit, same-named B untouched/no leak.

Uncovered gap closed here only: A184 covers a few JSON site-deletion parser
invocations but no human-mode `sites delete` rejection and no focused matrix of
site-deletion argument/flag variants (`--site`, missing site/confirm, empty or
mismatched confirm, extra `--yes`/`--force`/`--dry-run`, `remove`/`rm`,
`--delete`, `--site-id`, plus human stderr usage/error). This focused file
proves those unsupported site-deletion flags/arguments fail cleanly exit2 in
JSON and human modes with no silent ignore, no HTTP request (especially no
DELETE), no state/session/audit change, and no secret/stack/foreign leak.
Other requested deletion semantics (tenant/site scoping, foreign/unknown 404,
repeat idempotence) are already fully proven by the cited A184/A186/backend
tests and are not duplicated here.

Synthetic local temp SQLite/loopback server + real CLI subprocesses only; no
production changes, no frontend/UI, no real data/deployment/DNS/secrets/spend/
signups/provider calls/package installs/buyer contact.
"""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 's' * 32
EMAIL_A = 'a189-alpha@example.invalid'
EMAIL_B = 'a189-beta@example.invalid'
PASSWORD_A = 'correct-horse-A189-alpha'
PASSWORD_B = 'correct-horse-A189-beta'
SITE_DELETE = 'a189-delete-site'
SITE_KEEP = 'a189-keep-site'
SITE_B = 'a189-beta-site'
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


class PilotCliSitesDeletionFlagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a189-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.data_dir.mkdir(mode=0o700)
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A189 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A189 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [
                reading(SITE_DELETE, 180000),
                reading(SITE_KEEP, 182000),
            ], actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading(SITE_B, 220000)],
            actor=EMAIL_B, source='manual')
        cls.a_ids = [item['reading']['id'] for item in stored_a]
        cls.b_id = stored_b[0]['reading']['id']

        cls.requests = []
        base_handler = cls.service.handler()

        class RecordingHandler(base_handler):
            def do_GET(self):
                cls.requests.append(('GET', self.path))
                return super().do_GET()

            def do_POST(self):
                cls.requests.append(('POST', self.path))
                return super().do_POST()

            def do_DELETE(self):
                cls.requests.append(('DELETE', self.path))
                return super().do_DELETE()

        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), RecordingHandler)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        cls.session_paths = {
            'a': cls.sessions / 'a.json',
            'b': cls.sessions / 'b.json',
        }
        cls.tokens = {}
        for key, email, password in (
                ('a', EMAIL_A, PASSWORD_A), ('b', EMAIL_B, PASSWORD_B)):
            login = cls.run_cli(
                key, 'login', '--email', email, '--password-stdin', '--json',
                input_text=password + '\n')
            if login.returncode != 0 or login.stderr:
                raise AssertionError(
                    f'login {key} failed: {login.returncode} {login.stderr[:300]}')
            if password in login.stdout + login.stderr:
                raise AssertionError('login output leaked password')
            path = cls.session_paths[key]
            if path.stat().st_mode & 0o777 != 0o600:
                raise AssertionError('session file must be 0600')
            cls.tokens[key] = json.loads(
                path.read_text(encoding='utf-8'))['session_cookie']
        cls.requests.clear()
        cls.session_bytes = {
            key: path.read_bytes() for key, path in cls.session_paths.items()}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, session_key, *args, input_text=None):
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': cls.base,
            'ATLASIQ_SESSION_FILE': str(cls.session_paths[session_key]),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_clean(self, text):
        for secret in (PASSWORD_A, PASSWORD_B, self.tokens['a'],
                       self.tokens['b'], self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf',
                       self.tenant_b, EMAIL_B, SITE_B, self.b_id):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def snapshots(self):
        return {
            'readings_a': self.service.pilot_store.export_readings(self.tenant_a),
            'sites_a': self.service.pilot_store.list_sites(self.tenant_a),
            'audit_a': self.service.pilot_store.list_audit(
                self.tenant_a, limit=500, offset=0),
            'readings_b': self.service.pilot_store.export_readings(self.tenant_b),
            'sites_b': self.service.pilot_store.list_sites(self.tenant_b),
            'audit_b': self.service.pilot_store.list_audit(
                self.tenant_b, limit=500, offset=0),
            'auth_a': self.service.auth.audit_for_tenant(self.tenant_a, 500),
            'auth_b': self.service.auth.audit_for_tenant(self.tenant_b, 500),
        }

    def assert_sessions_unchanged(self):
        for key, path in self.session_paths.items():
            self.assertEqual(path.read_bytes(), self.session_bytes[key])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_sites_delete_json_flag_and_argument_variants_reject_clean_no_request(self):
        before = self.snapshots()
        cases = (
            (('sites', 'delete', '--site', SITE_DELETE, '--json'), 'delete'),
            (('sites', 'delete', '--json'), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--json'), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', '', '--json'),
             'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', 'wrong-site',
              '--json'), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', SITE_DELETE,
              '--yes', '--json'), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', SITE_DELETE,
              '--force', '--json'), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', SITE_DELETE,
              '--dry-run', '--json'), 'delete'),
            (('sites', 'remove', SITE_DELETE, '--confirm', SITE_DELETE,
              '--json'), 'remove'),
            (('sites', 'rm', SITE_DELETE, '--json'), 'rm'),
            (('sites', '--delete', '--site', SITE_DELETE, '--json'),
             '--delete'),
            (('sites', '--site-id', SITE_DELETE, '--json'), '--site-id'),
            (('sites', '--confirm', SITE_DELETE, '--yes', '--json'),
             '--confirm'),
            (('sites', '--delete', '--confirm', SITE_DELETE, '--json'),
             '--delete'),
        )
        for args, expected_token in cases:
            with self.subTest(args=args):
                self.requests.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.requests, [])
                self.assert_clean(result.stdout + result.stderr)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn(expected_token, error['error'])
                self.assertEqual(self.snapshots(), before)
                self.assert_sessions_unchanged()

    def test_sites_delete_human_flag_and_argument_variants_reject_clean_no_request(self):
        before = self.snapshots()
        cases = (
            (('sites', 'delete', SITE_DELETE, '--confirm', SITE_DELETE),
             'delete'),
            (('sites', 'delete', SITE_DELETE), 'delete'),
            (('sites', 'delete', '--site', SITE_DELETE,
              '--confirm', SITE_DELETE), 'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', ''),
             'delete'),
            (('sites', 'delete', SITE_DELETE, '--confirm', 'wrong-site'),
             'delete'),
            (('sites', 'remove', SITE_DELETE, '--confirm', SITE_DELETE),
             'remove'),
            (('sites', 'rm', SITE_DELETE), 'rm'),
            (('sites', '--delete', '--site', SITE_DELETE), '--delete'),
            (('sites', '--confirm', SITE_DELETE), '--confirm'),
            (('sites', '--site-id', SITE_DELETE), '--site-id'),
        )
        for args, expected_token in cases:
            with self.subTest(args=args):
                self.requests.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.requests, [])
                self.assert_clean(result.stdout + result.stderr)
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertIn(expected_token, result.stderr)
                self.assertEqual(self.snapshots(), before)
                self.assert_sessions_unchanged()


if __name__ == '__main__':
    unittest.main()

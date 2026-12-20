"""A184 focused proof: pilot CLI readings-deletion flags honesty and post-deletion reads.

Audit first — existing coverage cited (not duplicated): the pilot CLI
deliberately has **no delete command**: `scripts/atlasiq:863-919` parser
defines only `doctor`/`health`/`login`/`logout`/`sites`/`runway`/`readings
list`/`readings add`/`import`/`export`/`audit` (no top-level `delete`, no
`readings delete`/`remove`/`clear`, no `sites delete`, no `--delete`/`--confirm`
flags); `COMMANDS` `:923-933` and `main` `:936-951` dispatch no deletion
handler; `cli/SKILL.md:39-41` documents "There is no `delete` command in this
CLI; site-reading deletion is an operator API action, not part of this
skill." `tests/test_cli_openapi_coverage.py:107-111` records
`DELETE /api/pilot/sites/{site_id}/readings` as intentionally uncovered only
statically (no runtime CLI rejection/no-state-change proof). Backend deletion
truth: `corridor_lifeline/mining_server.py:829-842`
`pilot_delete_site_readings` authenticates/requires tenant, enforces write
rate limit, calls store delete, returns 404 `No ingested readings for this
site` for missing/foreign/already-deleted and 200
`{status:'deleted',site_id,deleted_count}`; `do_DELETE` `:1573-1646` requires
Host/Origin/CSRF/auth, exact path `/api/pilot/sites/{site_id}/readings`,
bounded JSON body and exact `confirm == site_id` (else 422 `Deletion
confirmation required`, `data_deletion_rejected` audit); `pilot_data.py:408-443`
`delete_site_readings` tenant-scoped `BEGIN IMMEDIATE` delete + `data_deletion`
audit (zero rows rolls back with no audit; quota fail closed); OpenAPI
`docs/api/pilot-openapi.json:1924-2038` documents route/confirm/404/422/200.
Existing backend deletion coverage already proves happy path/repeat 404/
cascade/audit/confirmation/auth/secret-safe/tenant isolation:
`tests/test_backend_contract.py:369-417`,
`tests/test_pilot_http.py:927-1030`,
`tests/test_pilot_readings_deletion_proof.py:27-115`,
`tests/test_pilot_tenant_export_isolation.py:340-455`,
`tests/test_pilot_audit_export_isolation.py:455-645`,
`tests/test_pilot_site_lifecycle.py:108-148`,
`tests/test_a27_security_p2_hardening.py:472-485`,
`tests/test_pilot_json_request_guards.py:171-205`.

Uncovered gaps closed here: (1) no runtime CLI test proves deletion
commands/subactions/unsupported deletion flags are rejected cleanly exit2
JSON/human with no silent ignore, no HTTP request (especially no DELETE), no
state/session/audit change, and no secret/stack/foreign leak; (2) no CLI test
drives real CLI reads after an actual backend deletion to prove honest
already-deleted/empty readings shape/human text, `sites`/runway honesty,
retained prior audit + one safe `data_deletion` audit side effect, repeated
delete 404 no new audit, and unaffected same-named other-tenant data/no
foreign leak. No production/CLI/backend defect found; tests-only proof in
synthetic temp SQLite/loopback; no frontend/UI, deployment/DNS/secrets/spend/
signups/provider calls/package installs/buyer contact.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'u' * 32
EMAIL_A = 'a184-alpha@example.invalid'
EMAIL_B = 'a184-beta@example.invalid'
PASSWORD_A = 'correct-horse-A184-alpha'
PASSWORD_B = 'correct-horse-A184-beta'
SITE_DELETE = 'a184-delete-site'
SITE_KEEP = 'a184-keep-site'
SITE_B_OTHER = 'a184-beta-other'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(site_id, measured_at, level):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliReadingsDeletionFlagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a184-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.data_dir.mkdir(mode=0o700)
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A184 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A184 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a_delete = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [
                reading(SITE_DELETE, '2024-01-01T00:00:00+00:00', 180000),
                reading(SITE_DELETE, '2024-01-01T00:01:00+00:00', 181000),
            ], actor=EMAIL_A, source='manual')
        stored_a_keep = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [reading(SITE_KEEP, '2024-01-01T00:02:00+00:00', 182000)],
            actor=EMAIL_A, source='manual')
        stored_b_same = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [reading(SITE_DELETE, '2024-01-01T00:00:00+00:00', 220000)],
            actor=EMAIL_B, source='manual')
        stored_b_other = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [reading(SITE_B_OTHER, '2024-01-01T00:01:00+00:00', 221000)],
            actor=EMAIL_B, source='manual')
        cls.a_delete_ids = [item['reading']['id'] for item in stored_a_delete]
        cls.a_keep_id = stored_a_keep[0]['reading']['id']
        cls.b_same_id = stored_b_same[0]['reading']['id']
        cls.b_other_id = stored_b_other[0]['reading']['id']
        cls.b_reading_ids = [cls.b_same_id, cls.b_other_id]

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
        cls.port = cls.server.server_port
        cls.base = f'http://127.0.0.1:{cls.port}'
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

    def assert_clean(self, text, *extra):
        for secret in (PASSWORD_A, PASSWORD_B, self.tokens['a'],
                       self.tokens['b'], self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf',
                       *extra):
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

    def http_delete(self, session_key, site_id, confirm):
        headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
            'Cookie': f'atlasiq_pilot_session={self.tokens[session_key]}',
            'Content-Type': 'application/json',
        }
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(
                'DELETE', f'/api/pilot/sites/{site_id}/readings',
                body=json.dumps({'confirm': confirm}), headers=headers)
            response = connection.getresponse()
            raw = response.read().decode('utf-8')
            status = response.status
        finally:
            connection.close()
        return status, json.loads(raw), raw

    def test_cli_rejects_delete_commands_and_deletion_flags_clean_without_requests(self):
        before = self.snapshots()
        json_cases = (
            (('delete', '--site-id', SITE_DELETE, '--confirm', SITE_DELETE,
              '--json'), 'delete'),
            (('delete', SITE_DELETE, '--confirm', SITE_DELETE, '--json'),
             'delete'),
            (('readings', 'delete', '--site', SITE_DELETE, '--json'), 'delete'),
            (('readings', 'delete', '--site-id', SITE_DELETE,
              '--confirm', SITE_DELETE, '--json'), 'delete'),
            (('readings', 'remove', '--site', SITE_DELETE, '--json'), 'remove'),
            (('readings', 'clear', '--site', SITE_DELETE, '--json'), 'clear'),
            (('sites', 'delete', SITE_DELETE, '--confirm', SITE_DELETE,
              '--json'), 'delete'),
            (('sites', 'delete', '--site-id', SITE_DELETE, '--json'), 'delete'),
            (('readings', 'list', '--site', SITE_DELETE, '--delete',
              '--json'), '--delete'),
            (('readings', 'list', '--site', SITE_DELETE,
              '--confirm', SITE_DELETE, '--json'), '--confirm'),
            (('sites', '--confirm', SITE_DELETE, '--json'), '--confirm'),
            (('readings', 'list', '--site', SITE_DELETE, '--force',
              '--json'), '--force'),
        )
        for args, expected_token in json_cases:
            with self.subTest(json_args=args):
                self.requests.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.requests, [])
                self.assert_clean(
                    result.stdout + result.stderr,
                    self.tenant_b, EMAIL_B, SITE_B_OTHER,
                    self.b_same_id, self.b_other_id)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn(expected_token, error['error'])
                self.assertEqual(self.snapshots(), before)
                self.assert_sessions_unchanged()

        human_cases = (
            (('readings', 'delete', '--site', SITE_DELETE,
              '--confirm', SITE_DELETE), 'delete'),
            (('delete', SITE_DELETE, '--confirm', SITE_DELETE), 'delete'),
            (('readings', 'list', '--site', SITE_DELETE, '--delete'),
             '--delete'),
        )
        for args, expected_token in human_cases:
            with self.subTest(human_args=args):
                self.requests.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.requests, [])
                self.assert_clean(
                    result.stdout + result.stderr,
                    self.tenant_b, EMAIL_B, SITE_B_OTHER,
                    self.b_same_id, self.b_other_id)
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertIn(expected_token, result.stderr)
                self.assertEqual(self.snapshots(), before)
                self.assert_sessions_unchanged()

    def test_post_deletion_cli_reads_are_honest_tenant_scoped_and_audit_safe(self):
        before = self.snapshots()
        # Baseline CLI listing has all three own readings before deletion.
        self.requests.clear()
        baseline = self.run_cli('a', 'readings', 'list', '--json')
        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        self.assertEqual(baseline.stderr, '')
        self.assert_clean(baseline.stdout + baseline.stderr)
        self.assertEqual(self.requests, [('GET', '/api/pilot/readings')])
        baseline_payload = json.loads(baseline.stdout.strip())
        self.assertEqual(baseline_payload['count'], 3)
        self.assertEqual([item['id'] for item in baseline_payload['items']],
                         [self.a_keep_id, *reversed(self.a_delete_ids)])

        # Actual backend deletion of only A's named site via exact confirm.
        self.requests.clear()
        status, deleted, raw = self.http_delete(
            'a', SITE_DELETE, SITE_DELETE)
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted, {
            'status': 'deleted', 'site_id': SITE_DELETE, 'deleted_count': 2})
        self.assertEqual(self.requests, [
            ('DELETE', f'/api/pilot/sites/{SITE_DELETE}/readings')])
        self.assert_clean(raw, self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)

        # CLI A readings list after deletion: only keep-site reading remains.
        self.requests.clear()
        remaining = self.run_cli('a', 'readings', 'list', '--json')
        self.assertEqual(remaining.returncode, 0, remaining.stderr)
        self.assertEqual(remaining.stderr, '')
        self.assert_clean(remaining.stdout + remaining.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        self.assertEqual(self.requests, [('GET', '/api/pilot/readings')])
        remaining_payload = json.loads(remaining.stdout.strip())
        self.assertEqual(remaining_payload['count'], 1)
        self.assertEqual([item['id'] for item in remaining_payload['items']],
                         [self.a_keep_id])
        self.assertEqual([item['site_id'] for item in remaining_payload['items']],
                         [SITE_KEEP])
        for deleted_id in self.a_delete_ids:
            self.assertNotIn(deleted_id, remaining.stdout + remaining.stderr)

        # Deleted site is an honest empty page in CLI JSON/human and sites.
        self.requests.clear()
        empty = self.run_cli(
            'a', 'readings', 'list', '--site', SITE_DELETE, '--json')
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(empty.stderr, '')
        self.assert_clean(empty.stdout + empty.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        self.assertEqual(json.loads(empty.stdout.strip()),
                         {'items': [], 'count': 0})
        self.assertIn('site_id=a184-delete-site', self.requests[-1][1])

        self.requests.clear()
        empty_human = self.run_cli(
            'a', 'readings', 'list', '--site', SITE_DELETE)
        self.assertEqual(empty_human.returncode, 0, empty_human.stderr)
        self.assertEqual(empty_human.stderr, '')
        self.assertEqual(empty_human.stdout, 'No readings.\n')
        self.assert_clean(empty_human.stdout + empty_human.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)

        sites = self.run_cli('a', 'sites', '--json')
        self.assertEqual(sites.returncode, 0, sites.stderr)
        self.assertEqual(sites.stderr, '')
        self.assert_clean(sites.stdout + sites.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        sites_payload = json.loads(sites.stdout.strip())
        self.assertEqual(sites_payload['count'], 1)
        self.assertEqual([item['site_id'] for item in sites_payload['items']],
                         [SITE_KEEP])

        # Deleted site runway is a generic rejected 404, no secret/foreign leak.
        runway = self.run_cli('a', 'runway', SITE_DELETE, '--json')
        self.assertEqual(runway.returncode, 5, runway.stderr)
        self.assertEqual(runway.stdout, '')
        self.assert_clean(runway.stdout + runway.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        runway_error = json.loads(runway.stderr)
        self.assertEqual(set(runway_error),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(runway_error['exit_code'], 5)
        self.assertEqual(runway_error['status'], 404)
        self.assertEqual(runway_error['error'],
                         'No ingested readings for this site')
        self.assertRegex(runway_error['request_id'], REQUEST_ID_RE)

        # CLI A audit shows retained prior reading snapshots + exactly one safe
        # data_deletion side-effect row.
        audit = self.run_cli('a', 'audit', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual(audit.returncode, 0, audit.stderr)
        self.assertEqual(audit.stderr, '')
        self.assert_clean(audit.stdout + audit.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        audit_payload = json.loads(audit.stdout.strip())
        actions = [item['action'] for item in audit_payload['items']]
        deletions = [item for item in audit_payload['items']
                     if item['action'] == 'data_deletion']
        self.assertEqual(len(deletions), 1)
        deletion = deletions[0]
        self.assertEqual(deletion['tenant_id'], self.tenant_a)
        self.assertEqual(deletion['actor'], EMAIL_A)
        self.assertEqual(deletion['entity_id'], SITE_DELETE)
        self.assertEqual(set(deletion['detail']),
                         {'site_id', 'deleted_count', 'deleted_at'})
        self.assertEqual(deletion['detail']['site_id'], SITE_DELETE)
        self.assertEqual(deletion['detail']['deleted_count'], 2)
        reading_manual_entities = [
            item['entity_id'] for item in audit_payload['items']
            if item['action'] == 'reading_manual']
        for deleted_id in self.a_delete_ids:
            self.assertIn(deleted_id, reading_manual_entities)
        self.assertIn(self.a_keep_id, reading_manual_entities)

        # Tenant B CLI remains fully intact, including its same-named site,
        # and has no data_deletion audit row or A-tenant leak.
        b_sites = self.run_cli('b', 'sites', '--json')
        self.assertEqual(b_sites.returncode, 0, b_sites.stderr)
        self.assertEqual(b_sites.stderr, '')
        self.assert_clean(b_sites.stdout + b_sites.stderr,
                          self.tenant_a, EMAIL_A, SITE_KEEP,
                          self.a_keep_id, *self.a_delete_ids)
        b_sites_payload = json.loads(b_sites.stdout.strip())
        self.assertEqual(b_sites_payload, {
            'items': before['sites_b'], 'count': 2})
        self.assertEqual(
            [item['site_id'] for item in b_sites_payload['items']],
            [SITE_B_OTHER, SITE_DELETE])

        b_readings = self.run_cli('b', 'readings', 'list', '--json')
        self.assertEqual(b_readings.returncode, 0, b_readings.stderr)
        self.assertEqual(b_readings.stderr, '')
        self.assert_clean(b_readings.stdout + b_readings.stderr,
                          self.tenant_a, EMAIL_A, SITE_KEEP,
                          self.a_keep_id, *self.a_delete_ids)
        b_readings_payload = json.loads(b_readings.stdout.strip())
        self.assertEqual(b_readings_payload['count'], 2)
        self.assertEqual(
            {item['id'] for item in b_readings_payload['items']},
            {self.b_same_id, self.b_other_id})
        b_audit = self.run_cli('b', 'audit', '--limit', '500', '--json')
        self.assertEqual(b_audit.returncode, 0, b_audit.stderr)
        self.assertEqual(b_audit.stderr, '')
        self.assert_clean(b_audit.stdout + b_audit.stderr,
                          self.tenant_a, EMAIL_A, SITE_KEEP,
                          self.a_keep_id, *self.a_delete_ids)
        b_audit_payload = json.loads(b_audit.stdout.strip())
        self.assertNotIn('data_deletion',
                         [item['action'] for item in b_audit_payload['items']])
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_audit_payload['items']))

        # Repeating the exact deletion returns generic 404, adds no audit row,
        # and leaves CLI readings/sites/audit unchanged.
        self.requests.clear()
        repeat_status, repeat_payload, repeat_raw = self.http_delete(
            'a', SITE_DELETE, SITE_DELETE)
        self.assertEqual(repeat_status, 404, repeat_payload)
        self.assertEqual(set(repeat_payload), {'error', 'request_id'})
        self.assertEqual(repeat_payload['error'],
                         'No ingested readings for this site')
        self.assertRegex(repeat_payload['request_id'], REQUEST_ID_RE)
        self.assert_clean(repeat_raw, self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        self.assertEqual(self.requests, [
            ('DELETE', f'/api/pilot/sites/{SITE_DELETE}/readings')])

        after_repeat_audit = self.run_cli(
            'a', 'audit', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual(after_repeat_audit.returncode, 0,
                         after_repeat_audit.stderr)
        self.assertEqual(after_repeat_audit.stderr, '')
        self.assert_clean(after_repeat_audit.stdout + after_repeat_audit.stderr,
                          self.tenant_b, EMAIL_B, SITE_B_OTHER,
                          self.b_same_id, self.b_other_id)
        self.assertEqual(json.loads(after_repeat_audit.stdout.strip()),
                         audit_payload)
        after_empty = self.run_cli(
            'a', 'readings', 'list', '--site', SITE_DELETE, '--json')
        self.assertEqual(after_empty.returncode, 0, after_empty.stderr)
        self.assertEqual(json.loads(after_empty.stdout.strip()),
                         {'items': [], 'count': 0})

        # Tenant B and sessions remain unchanged across A's deletion/repeat.
        current_b_readings = self.service.pilot_store.export_readings(
            self.tenant_b)
        current_b_sites = self.service.pilot_store.list_sites(self.tenant_b)
        self.assertEqual(current_b_readings, before['readings_b'])
        self.assertEqual(current_b_sites, before['sites_b'])
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_a),
            [item for item in before['readings_a']
             if item['site_id'] != SITE_DELETE])
        self.assertEqual(self.service.auth.audit_for_tenant(self.tenant_a, 500),
                         before['auth_a'])
        self.assertEqual(self.service.auth.audit_for_tenant(self.tenant_b, 500),
                         before['auth_b'])
        self.assert_sessions_unchanged()


if __name__ == '__main__':
    unittest.main()

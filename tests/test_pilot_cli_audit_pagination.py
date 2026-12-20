"""A169 focused proof: pilot CLI audit-log pagination/filter honesty.

Audit first — existing coverage cited: `scripts/atlasiq:817-829` `cmd_audit`
forwards only supplied `limit`/`offset` query params; strict validators
`:240-257` (`_bounded_int_type`/`_limit_type`/`_offset_type`); parser
`:915-919` exposes only `--limit` and `--offset` (no filter flag).
`scripts/atlasiq:832-845` `_print_audit` human output prints
`Audit events: N · account events: M`, item lines
`at · action · actor · entity <entity_id>`, then `auth_entries[:20]`
`at · account · event`. Backend `corridor_lifeline/pilot_data.py:502-515`
`list_audit` clamps limit/offset, tenant-scopes and orders fixed
`ORDER BY id DESC LIMIT ? OFFSET ?`; `corridor_lifeline/mining_server.py:844-848`
`pilot_audit` returns those paginated items plus fixed latest-100 tenant
`auth_entries`; HTTP route `:1147-1159` parses only `limit`/`offset` with strict
`pilot_query_int` (`:196-216`) and generic 422s; `docs/api/pilot-openapi.json:1113-1188`
documents only `limit`/`offset` on `/api/pilot/audit` (no action/actor/site
filter or sort params); A45 `tests/test_a45_pilot_pagination.py:193-220`
proves HTTP audit slices/auth_entries unpaginated/beyond empty, `:285-299`
cross-tenant audit pagination isolation, `:326-334` exact
`{limit,offset}` OpenAPI params. Existing CLI audit-command proof A154
`tests/test_pilot_cli_audit.py:151-200` covers full unpaginated human/JSON
own-tenant format/no-secret contract and `:201-281` missing/stale-session and
429 errors (do not duplicate); A101
`tests/test_pilot_cli_pagination_flags.py:133-165` fake-server audit
limit/offset forwarding/default omission and `:166-205` invalid audit flags
exit2 JSON/human no request; A110
`tests/test_pilot_cli_pagination_integration.py:187-207` real-server audit
pages/auth_entries unpaginated, `:250-276` two-tenant page isolation,
`:277-324` invalid flags/no side effects; A120
`tests/test_pilot_cli_tenant_isolation.py:191-224` full own-tenant audit
isolation; A52 `tests/test_a52_cross_lane_integration.py:262-282` JSON audit
shape; A136/A153 output/contract and 429 CLI coverage.

Uncovered CLI gaps closed here: (1) no real-server real-CLI proof of exact
audit query-string paths across default/full/limit-only/offset-only/combined
flags and page slices; (2) human-mode paginated audit page and honest empty
page (`Audit events: 0 · account events: M` with auth_entries still listed)
were not proven through the real CLI; (3) unsupported audit filter flags
(no backend/OpenAPI/CLI action/actor/site filter parameter exists) and
missing flag-value failures were not specifically proven clean exit2 with no
request/traceback/secret leak; (4) other-tenant pilot audit rows **and auth
entries** were not proven absent across every paginated JSON page, human
page and empty page including foreign row ids/tenant/email/site.

Synthetic local temp SQLite/loopback server + real CLI subprocesses only; no
real data, deployment, DNS, secrets, provider calls, package installs, buyer
contact or spending.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'z' * 32
EMAIL_A = 'a169-alpha@example.invalid'
EMAIL_B = 'a169-beta@example.invalid'
PASSWORD_A = 'correct-horse-A169-alpha'
PASSWORD_B = 'correct-horse-A169-beta'
SITE_A = 'a169-alpha-site'
SITE_B = 'a169-beta-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(site_id, index, fuel_level_l):
    return {
        'site_id': site_id,
        'measured_at': f'2024-01-01T00:{index:02d}:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': fuel_level_l,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliAuditPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a169-')
        cls.root = Path(cls.tmp.name)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.session_path = cls.sessions / 'a169.json'
        cls.service = MiningService(
            str(cls.root / 'data'), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A169 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A169 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [reading(SITE_A, index, 180000 + index) for index in range(5)],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [reading(SITE_B, index, 220000 + index) for index in range(3)],
            actor=EMAIL_B, source='manual')
        cls.reading_ids_a = [item['reading']['id'] for item in stored_a]
        cls.reading_ids_b = [item['reading']['id'] for item in stored_b]

        cls.paths = []
        base_handler = cls.service.handler()

        class RecordingHandler(base_handler):
            def do_GET(self):
                cls.paths.append(self.path)
                return super().do_GET()

        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), RecordingHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        login = cls.run_cli(
            'login', '--email', EMAIL_A, '--password-stdin', '--json',
            input_text=PASSWORD_A + '\n')
        if login.returncode != 0 or login.stderr:
            raise AssertionError(
                f'login failed: {login.returncode} {login.stderr[:300]}')
        cls.paths.clear()
        cls.session = json.loads(cls.session_path.read_text(encoding='utf-8'))
        cls.session_token = cls.session['session_cookie']
        cls.session_bytes = cls.session_path.read_bytes()

        # Snapshot expected tenant-scoped rows after login (login adds A's
        # auth audit entry, not a pilot audit item).
        cls.items_a = cls.service.pilot_store.list_audit(
            cls.tenant_a, limit=500, offset=0)
        cls.auth_a = cls.service.auth.audit_for_tenant(cls.tenant_a, 100)
        cls.items_b = cls.service.pilot_store.list_audit(
            cls.tenant_b, limit=500, offset=0)
        cls.auth_b = cls.service.auth.audit_for_tenant(cls.tenant_b, 100)
        if len(cls.items_a) != 5 or len(cls.items_b) != 3:
            raise AssertionError('synthetic audit seed counts unexpected')
        if not cls.auth_a or not cls.auth_b:
            raise AssertionError('synthetic auth audit rows missing')
        cls.foreign_b = (cls.tenant_b, EMAIL_B, SITE_B,
                         *cls.reading_ids_b)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def run_cli(cls, *args, input_text=None):
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': cls.base,
            'ATLASIQ_SESSION_FILE': str(cls.session_path),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_clean(self, text):
        for secret in (PASSWORD_A, PASSWORD_B, self.session_token,
                       self.service.csrf, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for foreign in self.foreign_b:
            self.assertNotIn(foreign, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_state_unchanged(self):
        self.assertEqual(self.session_path.read_bytes(), self.session_bytes)
        self.assertEqual(self.session_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            self.service.pilot_store.list_audit(self.tenant_a, limit=500, offset=0),
            self.items_a)
        self.assertEqual(
            self.service.pilot_store.list_audit(self.tenant_b, limit=500, offset=0),
            self.items_b)
        self.assertEqual(
            self.service.auth.audit_for_tenant(self.tenant_a, 100), self.auth_a)
        self.assertEqual(
            self.service.auth.audit_for_tenant(self.tenant_b, 100), self.auth_b)

    def expected_human_lines(self, items, auth_entries):
        lines = [f'Audit events: {len(items)} · account events: {len(auth_entries)}']
        for item in items:
            lines.append(
                f'{item.get("at")} · {item.get("action")} · '
                f'{item.get("actor")} · entity {item.get("entity_id")}')
        for entry in auth_entries[:20]:
            if isinstance(entry, dict):
                lines.append(
                    f'{entry.get("at")} · account · {entry.get("event")}')
        return lines

    def assert_audit_payload(self, result, expected_path, expected_items):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_clean(result.stdout + result.stderr)
        self.assertEqual(self.paths, [expected_path])
        payload = json.loads(result.stdout.strip())
        self.assertEqual(set(payload), {'items', 'auth_entries'})
        self.assertEqual(payload['items'], expected_items)
        self.assertEqual(payload['auth_entries'], self.auth_a)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in payload['auth_entries']))
        # Foreign tenant pilot audit/auth entries and reading IDs never appear.
        self.assertEqual(
            {item['id'] for item in payload['items']}
            & {item['id'] for item in self.items_b}, set())
        blob = json.dumps(payload)
        for foreign in self.foreign_b:
            self.assertNotIn(foreign, blob)
        return payload

    def assert_error_clean(self, result, expected=None, contains=None):
        self.assertEqual(result.returncode, 2,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_clean(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        if expected is not None:
            self.assertTrue(error['error'].endswith(expected), error['error'])
        if contains is not None:
            self.assertIn(contains, error['error'])
        return error

    def test_cli_audit_pagination_flags_and_human_empty_pages_are_honest(self):
        # Default request omits query params; exact bounded full request.
        self.paths.clear()
        default = self.run_cli('audit', '--json')
        self.assert_audit_payload(default, '/api/pilot/audit', self.items_a)
        self.assertEqual(len(self.items_a), 5)
        self.assertEqual([item['id'] for item in self.items_a],
                         sorted((item['id'] for item in self.items_a), reverse=True))

        self.paths.clear()
        full = self.run_cli(
            'audit', '--limit', '500', '--offset', '0', '--json')
        self.assert_audit_payload(
            full, '/api/pilot/audit?limit=500&offset=0', self.items_a)

        # Partial flags forward only what was supplied.
        self.paths.clear()
        limit_only = self.run_cli('audit', '--limit', '1', '--json')
        self.assert_audit_payload(
            limit_only, '/api/pilot/audit?limit=1', self.items_a[:1])
        self.paths.clear()
        offset_only = self.run_cli('audit', '--offset', '3', '--json')
        self.assert_audit_payload(
            offset_only, '/api/pilot/audit?offset=3', self.items_a[3:])

        # limit=2 pages partition full order; every page keeps auth_entries
        # unpaginated and identical, with no foreign tenant data.
        page_ids = []
        for offset in (0, 2, 4):
            with self.subTest(json_offset=offset):
                self.paths.clear()
                page = self.run_cli(
                    'audit', '--limit', '2', '--offset', str(offset), '--json')
                expected = self.items_a[offset:offset + 2]
                self.assert_audit_payload(
                    page, f'/api/pilot/audit?limit=2&offset={offset}', expected)
                page_ids.extend(item['id'] for item in expected)
        self.assertEqual(page_ids, [item['id'] for item in self.items_a])
        self.assertEqual(len(page_ids), len(set(page_ids)))

        # Human paginated page is exact JSON-consistent ordering and count.
        self.paths.clear()
        human_page = self.run_cli('audit', '--limit', '2', '--offset', '1')
        self.assertEqual(human_page.returncode, 0, human_page.stderr)
        self.assertEqual(human_page.stderr, '')
        self.assert_clean(human_page.stdout + human_page.stderr)
        self.assertEqual(self.paths, ['/api/pilot/audit?limit=2&offset=1'])
        self.assertEqual(
            human_page.stdout.splitlines(),
            self.expected_human_lines(self.items_a[1:3], self.auth_a))

        # Empty pages are honest: items empty, auth_entries still present and
        # unpaginated; past-end and max valid offset both exact query paths.
        for flags, expected_path in (
                (('--limit', '2', '--offset', '5', '--json'),
                 '/api/pilot/audit?limit=2&offset=5'),
                (('--offset', '100000', '--limit', '500', '--json'),
                 '/api/pilot/audit?limit=500&offset=100000')):
            with self.subTest(empty_json=flags):
                self.paths.clear()
                empty = self.run_cli('audit', *flags)
                payload = self.assert_audit_payload(empty, expected_path, [])
                self.assertEqual(payload, {'items': [], 'auth_entries': self.auth_a})

        self.paths.clear()
        human_empty = self.run_cli('audit', '--limit', '2', '--offset', '5')
        self.assertEqual(human_empty.returncode, 0, human_empty.stderr)
        self.assertEqual(human_empty.stderr, '')
        self.assert_clean(human_empty.stdout + human_empty.stderr)
        self.assertEqual(self.paths, ['/api/pilot/audit?limit=2&offset=5'])
        self.assertEqual(
            human_empty.stdout.splitlines(),
            self.expected_human_lines([], self.auth_a))
        self.assert_state_unchanged()

    def test_invalid_pagination_and_unsupported_filter_flags_fail_clean_no_requests(self):
        bad_flags = (
            (('--limit', '0'), 'limit must be an integer from 1 to 500'),
            (('--limit', '501'), 'limit must be an integer from 1 to 500'),
            (('--limit', '-1'), 'limit must be an integer from 1 to 500'),
            (('--limit', '1.5'), 'limit must be an integer from 1 to 500'),
            (('--limit', 'abc'), 'limit must be an integer from 1 to 500'),
            (('--limit', ''), 'limit must be an integer from 1 to 500'),
            (('--offset', '-1'), 'offset must be an integer from 0 to 100000'),
            (('--offset', '100001'), 'offset must be an integer from 0 to 100000'),
            (('--offset', 'abc'), 'offset must be an integer from 0 to 100000'),
            (('--offset', '1.5'), 'offset must be an integer from 0 to 100000'),
            (('--offset', ''), 'offset must be an integer from 0 to 100000'),
        )
        for flags, expected in bad_flags:
            with self.subTest(json_flags=flags):
                self.paths.clear()
                result = self.run_cli('audit', *flags, '--json')
                self.assert_error_clean(result, expected=expected)
                self.assertEqual(self.paths, [])
                self.assert_state_unchanged()

        for flag in ('--limit', '--offset'):
            with self.subTest(missing_value=flag):
                self.paths.clear()
                result = self.run_cli('audit', flag, '--json')
                self.assert_error_clean(result, contains='expected one argument')
                self.assertEqual(self.paths, [])

        # No audit filter flag exists in CLI/backend/OpenAPI (only limit/offset);
        # action/actor/site/filter options must fail cleanly before any request.
        for flags, expected_flag in (
                (('--action', 'reading_manual', '--json'), '--action'),
                (('--actor', EMAIL_A, '--json'), '--actor'),
                (('--site', SITE_A, '--json'), '--site'),
                (('--filter', 'action=reading_manual', '--json'), '--filter')):
            with self.subTest(filter_flags=flags):
                self.paths.clear()
                result = self.run_cli('audit', *flags)
                self.assert_error_clean(result, contains=expected_flag)
                self.assertEqual(self.paths, [])
                self.assert_state_unchanged()

        self.paths.clear()
        filter_human = self.run_cli('audit', '--action', 'reading_manual')
        self.assertEqual(filter_human.returncode, 2)
        self.assertEqual(filter_human.stdout, '')
        self.assert_clean(filter_human.stdout + filter_human.stderr)
        self.assertIn('usage:', filter_human.stderr)
        self.assertIn('error:', filter_human.stderr)
        self.assertIn('--action', filter_human.stderr)
        self.assertEqual(self.paths, [])

        self.paths.clear()
        invalid_human = self.run_cli('audit', '--limit', '0')
        self.assertEqual(invalid_human.returncode, 2)
        self.assertEqual(invalid_human.stdout, '')
        self.assert_clean(invalid_human.stdout + invalid_human.stderr)
        self.assertIn('usage:', invalid_human.stderr)
        self.assertIn('error:', invalid_human.stderr)
        self.assertIn('limit must be an integer from 1 to 500', invalid_human.stderr)
        self.assertEqual(self.paths, [])
        self.assert_state_unchanged()


if __name__ == '__main__':
    unittest.main()

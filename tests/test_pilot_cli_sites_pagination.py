"""A174 focused proof: pilot CLI sites-list pagination/sorting honesty.

Audit first — existing coverage cited: `scripts/atlasiq:503-509` `cmd_sites`
always requests `GET /api/pilot/sites` with no query params; `_print_sites`
`:512-521` prints each item as
`<site_id>: <reading_count> reading(s), latest measured_at <latest or unavailable>`
and empty list as `No sites with ingested readings.`; parser `:870`
`command('sites', ...)` exposes only global `--json` (**no `--limit`, `--offset`,
`--sort`, or filter flags**). Backend `corridor_lifeline/pilot_data.py:487-500`
`list_sites` returns every own-tenant site grouped/filtered by tenant and
ordered fixed `ORDER BY site_id` (latest past measured_at subquery); 
`corridor_lifeline/mining_server.py:753-756` `pilot_list_sites` returns
`{'items': ..., 'count': len(items)}` with no limit/offset parameters; route
`:1120-1122` dispatches `/api/pilot/sites` without query parsing;
`docs/api/pilot-openapi.json:1813-1856` `/api/pilot/sites` GET documents no
query parameters (no pagination/sort/filter contract). A45
`tests/test_a45_pilot_pagination.py:99-150,193-220,312-334` covers pagination
only for readings/audit and asserts their exact parameter sets; A158
`tests/test_pilot_readings_pagination.py:102-103` snapshots sites unchanged.
Existing sites coverage: `tests/test_atlasiq_cli.py:485-497` fake-server sites
JSON; A160 `tests/test_pilot_cli_config.py:341-351` empty-tenant sites JSON
`{'items': [], 'count': 0}` and human `No sites with ingested readings.`; A120
`tests/test_pilot_cli_tenant_isolation.py:170-225` tenant A/B one-site JSON
isolation; A136 `tests/test_pilot_cli_output_contract.py:142-196` sites
JSON/human success channel purity; A153 `tests/test_pilot_cli_rate_limit.py:157-221`
sites 429 JSON/human; A62 `tests/test_pilot_cli_error_paths.py:381-386` sites
after import; backend `tests/test_backend_contract.py:280-282,572,626,676`
and `tests/test_pilot_http.py:413,440-441,507-511,689-691,720-724,866-870,938-951`
cover sites shape/counts/latest/delete/tenant API behavior.

Uncovered CLI gaps closed here: (1) no real-CLI proof of multi-site fixed
backend `site_id` ascending order across non-alphabetical insertion order or
exact `/api/pilot/sites` request path via recording handler; (2) no symmetric
multi-site tenant scoping through real CLI plus an empty tenant while other
tenants have sites (honest empty JSON/human output, no invented/foreign rows);
(3) no proof that unsupported sites pagination/sorting flags (`--limit`,
`--offset`, `--sort`) are rejected cleanly exit2 JSON/human with no request,
traceback, secret leak, or state change. **Honest pagination finding:** the
sites endpoint intentionally has no limit/offset/sort/filter parameters and
CLI has no such flags; tests-only proof, no pagination feature invented.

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
TOKEN = 'y' * 32
EMAIL_A = 'a174-alpha@example.invalid'
EMAIL_B = 'a174-beta@example.invalid'
EMAIL_C = 'a174-empty@example.invalid'
PASSWORD_A = 'correct-horse-A174-alpha'
PASSWORD_B = 'correct-horse-A174-beta'
PASSWORD_C = 'correct-horse-A174-empty'
SITE_A_ZETA = 'a174-zeta'
SITE_A_ALPHA = 'a174-alpha'
SITE_A_MIKE = 'a174-mike'
SITE_B_TWO = 'a174-bravo-two'
SITE_B_ONE = 'a174-bravo-one'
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


class PilotCliSitesPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a174-')
        cls.root = Path(cls.tmp.name)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.root / 'data'), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A174 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A174 Synthetic Beta')
        cls.tenant_c = cls.service.auth.create_tenant('A174 Synthetic Empty')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.service.auth.create_user(cls.tenant_c, EMAIL_C, PASSWORD_C, 'admin')

        # Non-alphabetical insertion proves backend fixed site_id ascending
        # ordering surfaced through the CLI. Tenant C has no readings/sites.
        stored_a = []
        for site_id, indexes in (
                (SITE_A_ZETA, (0, 1)),
                (SITE_A_ALPHA, (2,)),
                (SITE_A_MIKE, (3, 4, 5))):
            stored_a.extend(cls.service.pilot_store.insert_readings(
                cls.tenant_a,
                [reading(site_id, index, 180000 + index) for index in indexes],
                actor=EMAIL_A, source='manual'))
        stored_b = []
        for site_id, indexes in (
                (SITE_B_TWO, (10,)),
                (SITE_B_ONE, (11, 12))):
            stored_b.extend(cls.service.pilot_store.insert_readings(
                cls.tenant_b,
                [reading(site_id, index, 220000 + index) for index in indexes],
                actor=EMAIL_B, source='manual'))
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

        cls.session_paths = {
            'a': cls.sessions / 'a.json',
            'b': cls.sessions / 'b.json',
            'c': cls.sessions / 'c.json',
        }
        cls.tokens = {}
        for key, email, password in (
                ('a', EMAIL_A, PASSWORD_A),
                ('b', EMAIL_B, PASSWORD_B),
                ('c', EMAIL_C, PASSWORD_C)):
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
        cls.paths.clear()
        cls.session_bytes = {
            key: path.read_bytes() for key, path in cls.session_paths.items()}

        cls.expected_sites_a = cls.service.pilot_store.list_sites(cls.tenant_a)
        cls.expected_sites_b = cls.service.pilot_store.list_sites(cls.tenant_b)
        cls.expected_sites_c = cls.service.pilot_store.list_sites(cls.tenant_c)
        if [item['site_id'] for item in cls.expected_sites_a] != [
                SITE_A_ALPHA, SITE_A_MIKE, SITE_A_ZETA]:
            raise AssertionError('tenant A site ordering/setup unexpected')
        if [item['site_id'] for item in cls.expected_sites_b] != [
                SITE_B_ONE, SITE_B_TWO]:
            raise AssertionError('tenant B site ordering/setup unexpected')
        if cls.expected_sites_c:
            raise AssertionError('tenant C must have no sites')
        cls.foreign_b_for_a = (SITE_B_ONE, SITE_B_TWO, EMAIL_B,
                               cls.tenant_b, *cls.reading_ids_b,
                               cls.tokens['b'], cls.tokens['c'])
        cls.foreign_a_for_b = (SITE_A_ALPHA, SITE_A_MIKE, SITE_A_ZETA,
                               EMAIL_A, cls.tenant_a, *cls.reading_ids_a,
                               cls.tokens['a'], cls.tokens['c'])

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
        for secret in (PASSWORD_A, PASSWORD_B, PASSWORD_C,
                       self.tokens['a'], self.tokens['b'], self.tokens['c'],
                       self.service.csrf, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_state_unchanged(self):
        for key, path in self.session_paths.items():
            self.assertEqual(path.read_bytes(), self.session_bytes[key])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a),
            self.expected_sites_a)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_b),
            self.expected_sites_b)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_c),
            self.expected_sites_c)

    def expected_human_lines(self, items):
        if not items:
            return ['No sites with ingested readings.']
        return [
            f'{item["site_id"]}: {item["reading_count"]} reading(s), '
            f'latest measured_at {item["latest_measured_at"] or "unavailable"}'
            for item in items
        ]

    def test_real_cli_sites_fixed_order_tenant_scoping_and_empty_tenant_honest(self):
        # Tenant A JSON: exact request path, full own sorted sites, no B/C data.
        self.paths.clear()
        a_json = self.run_cli('a', 'sites', '--json')
        self.assertEqual(a_json.returncode, 0, a_json.stderr)
        self.assertEqual(a_json.stderr, '')
        self.assert_clean(a_json.stdout + a_json.stderr,
                          *self.foreign_b_for_a)
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        a_payload = json.loads(a_json.stdout.strip())
        self.assertEqual(set(a_payload), {'items', 'count'})
        self.assertEqual(a_payload['count'], 3)
        self.assertEqual(a_payload, {
            'items': self.expected_sites_a, 'count': 3})
        self.assertEqual([item['site_id'] for item in a_payload['items']],
                         [SITE_A_ALPHA, SITE_A_MIKE, SITE_A_ZETA])
        self.assertEqual([item['reading_count'] for item in a_payload['items']],
                         [1, 3, 2])
        self.assertTrue(all(set(item) == {
            'site_id', 'reading_count', 'latest_measured_at',
            'latest_imported_at'} for item in a_payload['items']))
        self.assertTrue(all(item['latest_measured_at']
                            for item in a_payload['items']))

        # Tenant A human: exact fixed order/format, no foreign/secret/stack data.
        self.paths.clear()
        a_human = self.run_cli('a', 'sites')
        self.assertEqual(a_human.returncode, 0, a_human.stderr)
        self.assertEqual(a_human.stderr, '')
        self.assert_clean(a_human.stdout + a_human.stderr,
                          *self.foreign_b_for_a)
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        self.assertEqual(a_human.stdout.splitlines(),
                         self.expected_human_lines(self.expected_sites_a))

        # Tenant B symmetric: own two sites in fixed order, no A/C leak.
        self.paths.clear()
        b_json = self.run_cli('b', 'sites', '--json')
        self.assertEqual(b_json.returncode, 0, b_json.stderr)
        self.assertEqual(b_json.stderr, '')
        self.assert_clean(b_json.stdout + b_json.stderr,
                          *self.foreign_a_for_b)
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        b_payload = json.loads(b_json.stdout.strip())
        self.assertEqual(b_payload, {
            'items': self.expected_sites_b, 'count': 2})
        self.assertEqual([item['site_id'] for item in b_payload['items']],
                         [SITE_B_ONE, SITE_B_TWO])

        # Tenant C empty while other tenants have sites: honest empty JSON and
        # human output, exit 0, no invented/foreign rows.
        self.paths.clear()
        c_json = self.run_cli('c', 'sites', '--json')
        self.assertEqual(c_json.returncode, 0, c_json.stderr)
        self.assertEqual(c_json.stderr, '')
        self.assert_clean(c_json.stdout + c_json.stderr,
                          *(self.foreign_b_for_a + (
                              SITE_A_ALPHA, SITE_A_MIKE, SITE_A_ZETA,
                              EMAIL_A, self.tenant_a)))
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        self.assertEqual(json.loads(c_json.stdout.strip()),
                         {'items': [], 'count': 0})

        self.paths.clear()
        c_human = self.run_cli('c', 'sites')
        self.assertEqual(c_human.returncode, 0, c_human.stderr)
        self.assertEqual(c_human.stderr, '')
        self.assert_clean(c_human.stdout + c_human.stderr,
                          *(self.foreign_b_for_a + (
                              SITE_A_ALPHA, SITE_A_MIKE, SITE_A_ZETA,
                              EMAIL_A, self.tenant_a)))
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        self.assertEqual(c_human.stdout, 'No sites with ingested readings.\n')
        self.assert_state_unchanged()

    def test_unsupported_sites_pagination_sort_flags_fail_clean_no_requests(self):
        # Sites endpoint has no limit/offset/sort/filter contract and CLI has
        # no such flags; all must fail exit2 before any request with no leak.
        cases = (
            (('--limit', '1', '--json'), '--limit'),
            (('--limit', '0', '--json'), '--limit'),
            (('--limit', '501', '--json'), '--limit'),
            (('--offset', '0', '--json'), '--offset'),
            (('--offset', '-1', '--json'), '--offset'),
            (('--offset', 'abc', '--json'), '--offset'),
            (('--sort', 'site_id', '--json'), '--sort'),
            (('--sort', '--json'), '--sort'),
            (('--limit', '1', '--offset', '1', '--json'), '--limit'),
            (('--offset', '--json'), '--offset'),
        )
        for flags, expected_flag in cases:
            with self.subTest(json_flags=flags):
                self.paths.clear()
                result = self.run_cli('a', 'sites', *flags)
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_b_for_a)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn(expected_flag, error['error'])
                self.assertEqual(self.paths, [])
                self.assert_state_unchanged()

        for flags, expected_flag in (
                (('--limit', '1'), '--limit'),
                (('--offset', '0'), '--offset'),
                (('--sort', 'site_id'), '--sort')):
            with self.subTest(human_flags=flags):
                self.paths.clear()
                result = self.run_cli('a', 'sites', *flags)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_b_for_a)
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertIn(expected_flag, result.stderr)
                self.assertEqual(self.paths, [])
                self.assert_state_unchanged()


if __name__ == '__main__':
    unittest.main()

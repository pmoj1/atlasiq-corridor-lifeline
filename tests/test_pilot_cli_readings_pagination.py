"""A166 focused proof: pilot CLI readings-list pagination/filter/sort honesty.

Audit first — existing coverage cited: `scripts/atlasiq:609-623`
`cmd_readings_list` forwards only `site_id`/`limit`/`offset` when supplied,
uses `_bounded_int_type`/`_limit_type`/`_offset_type` (`:240-258`) strict
ASCII unsigned local validation, and parser `:886-892` exposes only `--site`,
`--limit`, `--offset` on `readings list`; there is **no `--sort` flag**.
Backend `corridor_lifeline/pilot_data.py:450-464` clamps limit/offset,
tenant-scopes queries and fixes ordering as
`ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ? OFFSET ?` with
optional site filter; `corridor_lifeline/mining_server.py:1123-1140` parses
only limit/offset/site_id with strict `pilot_query_int` (`:196-216`) and
generic 422s; `docs/api/pilot-openapi.json:1434-1469` documents only those
three query params (no sort/date filter), and A45
`tests/test_a45_pilot_pagination.py:312-325` asserts that exact parameter set.
A158 `tests/test_pilot_readings_pagination.py:329-431` proves HTTP-only
same-instant UTC+rowid tie-break ordering across pages/filters, past-end
`{'items': [], 'count': 0}` and that unknown date-like keys do not filter.
Existing CLI coverage: A101 `tests/test_pilot_cli_pagination_flags.py:133-205`
proves fake-server query forwarding/default omission and invalid limit/offset
exit2 JSON/human no request; A110
`tests/test_pilot_cli_pagination_integration.py:159-324` proves real-server
disjoint ordered pages/tenant isolation/invalid flags for strictly increasing
timestamps; A52 `tests/test_a52_cross_lane_integration.py:225-260` covers
`readings list --limit` + HTTP offset; A120
`tests/test_pilot_cli_tenant_isolation.py:170-225` covers tenant isolation;
A136/A101/A154 cover output/audit contracts.

Uncovered CLI gaps closed here: (1) A158 same-instant UTC+rowid tie ordering
was only proven over direct HTTP, not through real CLI paginated commands, and
not with exact CLI query-string path assertions for combined
site/limit/offset/default flags; (2) human-mode paginated output ordering and
exact empty-page `No readings.` behavior were not proven; (3) unsupported
`--sort` flag rejection (fixed backend sort; no invented CLI sort) and missing
flag-value/empty-value edge failures with no traceback/request/side effects
were not specifically proven.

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
TOKEN = 'q' * 32
EMAIL_A = 'a166-alpha@example.invalid'
EMAIL_B = 'a166-beta@example.invalid'
PASSWORD_A = 'correct-horse-A166-alpha'
SITE_A = 'a166-alpha-site'
SITE_B = 'a166-beta-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(spec):
    site_id, measured_at, fuel_level_l = spec
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': fuel_level_l,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliReadingsPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a166-')
        cls.root = Path(cls.tmp.name)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.session_path = cls.sessions / 'a166.json'
        cls.service = MiningService(
            str(cls.root / 'data'), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A166 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A166 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, 'password-B166-synthetic', 'admin')

        # Insertion order ids[0..4]. Three rows share one UTC instant expressed
        # with different offsets: ids[1..3] tie, broken by rowid DESC (newest
        # insertion first). Newest UTC is ids[4]; oldest is ids[0].
        cls.specs = (
            (SITE_A, '2024-01-01T07:30:00+08:00', 180000),
            (SITE_A, '2024-01-01T08:00:00+08:00', 181000),
            (SITE_B, '2023-12-31T19:00:00-05:00', 182000),
            (SITE_A, '2024-01-01T00:00:00Z', 183000),
            (SITE_B, '2024-01-01T09:00:00+08:00', 184000),
        )
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [reading(spec) for spec in cls.specs],
            actor=EMAIL_A, source='manual')
        cls.ids_a = [item['reading']['id'] for item in stored_a]
        cls.expected_order = [cls.ids_a[4], cls.ids_a[3], cls.ids_a[2],
                              cls.ids_a[1], cls.ids_a[0]]
        cls.expected_site_a = [cls.ids_a[3], cls.ids_a[1], cls.ids_a[0]]
        cls.expected_site_b = [cls.ids_a[4], cls.ids_a[2]]
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading((SITE_A, '2024-01-01T00:00:00Z', 190000))],
            actor=EMAIL_B, source='manual')
        cls.id_b = stored_b[0]['reading']['id']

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
        for secret in (PASSWORD_A, self.session_token, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf',
                       self.id_b, self.tenant_b, EMAIL_B):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_read_only_state_unchanged(self):
        self.assertEqual(self.session_path.read_bytes(), self.session_bytes)
        self.assertEqual(self.session_path.stat().st_mode & 0o777, 0o600)
        a_ids = [item['id'] for item in self.service.pilot_store.list_readings(
            self.tenant_a, limit=500, offset=0)]
        self.assertEqual(a_ids, self.expected_order)
        b_ids = [item['id'] for item in self.service.pilot_store.list_readings(
            self.tenant_b, limit=500, offset=0)]
        self.assertEqual(b_ids, [self.id_b])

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

    def test_cli_readings_pagination_and_fixed_sort_honesty(self):
        # Default request omits query params; full explicit boundary forwards
        # exact query and returns deterministic newest-UTC-first + rowid-DESC
        # ordering across differently formatted same-instant offsets.
        self.paths.clear()
        default = self.run_cli('readings', 'list', '--json')
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertEqual(default.stderr, '')
        self.assert_clean(default.stdout + default.stderr)
        self.assertEqual(self.paths, ['/api/pilot/readings'])
        default_payload = json.loads(default.stdout.strip())
        self.assertEqual(set(default_payload), {'items', 'count'})
        self.assertEqual(default_payload['count'], 5)
        self.assertEqual([item['id'] for item in default_payload['items']],
                         self.expected_order)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in default_payload['items']))
        item_by_id = {item['id']: item for item in default_payload['items']}

        self.paths.clear()
        full_result = self.run_cli(
            'readings', 'list', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual(full_result.returncode, 0, full_result.stderr)
        self.assertEqual(full_result.stderr, '')
        self.assert_clean(full_result.stdout + full_result.stderr)
        self.assertEqual(self.paths, ['/api/pilot/readings?limit=500&offset=0'])
        full_payload = json.loads(full_result.stdout.strip())
        self.assertEqual(full_payload, default_payload)
        self.assertEqual([item['measured_at'] for item in full_payload['items']],
                         [self.specs[4][1], self.specs[3][1], self.specs[2][1],
                          self.specs[1][1], self.specs[0][1]])

        # limit=2 pages partition the full order across the tie-break boundary.
        page_ids = []
        for offset in (0, 2, 4):
            with self.subTest(offset=offset):
                self.paths.clear()
                page = self.run_cli(
                    'readings', 'list', '--limit', '2', '--offset', str(offset), '--json')
                self.assertEqual(page.returncode, 0, page.stderr)
                self.assertEqual(page.stderr, '')
                self.assert_clean(page.stdout + page.stderr)
                self.assertEqual(
                    self.paths,
                    [f'/api/pilot/readings?limit=2&offset={offset}'])
                payload = json.loads(page.stdout.strip())
                expected = self.expected_order[offset:offset + 2]
                self.assertEqual([item['id'] for item in payload['items']], expected)
                self.assertEqual(payload['count'], len(expected))
                page_ids.extend(item['id'] for item in payload['items'])
        self.assertEqual(page_ids, self.expected_order)
        self.assertEqual(len(page_ids), len(set(page_ids)))

        # Site filter passes exact site_id/limit/offset and preserves ordering.
        site_page_ids = []
        for offset in (0, 1, 2):
            with self.subTest(site_site_a_offset=offset):
                self.paths.clear()
                page = self.run_cli(
                    'readings', 'list', '--site', SITE_A, '--limit', '1',
                    '--offset', str(offset), '--json')
                self.assertEqual(page.returncode, 0, page.stderr)
                self.assertEqual(page.stderr, '')
                self.assert_clean(page.stdout + page.stderr)
                self.assertEqual(
                    self.paths,
                    [f'/api/pilot/readings?site_id={SITE_A}&limit=1&offset={offset}'])
                payload = json.loads(page.stdout.strip())
                self.assertEqual(payload['count'], 1)
                self.assertEqual([item['id'] for item in payload['items']],
                                 [self.expected_site_a[offset]])
                self.assertEqual(payload['items'][0]['site_id'], SITE_A)
                site_page_ids.extend(item['id'] for item in payload['items'])
        self.assertEqual(site_page_ids, self.expected_site_a)

        self.paths.clear()
        site_b = self.run_cli(
            'readings', 'list', '--site', SITE_B, '--limit', '500', '--json')
        self.assertEqual(site_b.returncode, 0, site_b.stderr)
        self.assertEqual(site_b.stderr, '')
        self.assert_clean(site_b.stdout + site_b.stderr)
        self.assertEqual(self.paths,
                         [f'/api/pilot/readings?site_id={SITE_B}&limit=500'])
        self.assertEqual([item['id'] for item in json.loads(site_b.stdout.strip())['items']],
                         self.expected_site_b)

        # Human mode honors combined site/limit/offset and prints only that page
        # in deterministic order; no foreign row or secret is echoed.
        self.paths.clear()
        human = self.run_cli(
            'readings', 'list', '--site', SITE_A, '--limit', '2', '--offset', '1')
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assert_clean(human.stdout + human.stderr)
        self.assertEqual(
            self.paths,
            [f'/api/pilot/readings?site_id={SITE_A}&limit=2&offset=1'])
        expected_lines = []
        for reading_id in (self.ids_a[1], self.ids_a[0]):
            item = item_by_id[reading_id]
            expected_lines.append(
                f'{item["id"]} · site {item["site_id"]} · '
                f'measured_at {item["measured_at"]} · '
                f'fuel_level_l {item["fuel_level_l"]} · '
                f'burn_lph {item["burn_lph"]}')
        self.assertEqual(human.stdout.splitlines(), expected_lines)

        # Empty pages are honest: exact JSON empty shape and human "No readings."
        # at past-end offset, site-filter end and max valid offset boundary.
        for flags, expected_path in (
                (('--limit', '2', '--offset', '5', '--json'),
                 '/api/pilot/readings?limit=2&offset=5'),
                (('--offset', '100000', '--limit', '500', '--json'),
                 '/api/pilot/readings?limit=500&offset=100000'),
                (('--site', SITE_A, '--limit', '2', '--offset', '3', '--json'),
                 f'/api/pilot/readings?site_id={SITE_A}&limit=2&offset=3')):
            with self.subTest(empty_json=flags):
                self.paths.clear()
                result = self.run_cli('readings', 'list', *flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assert_clean(result.stdout + result.stderr)
                self.assertEqual(self.paths, [expected_path])
                self.assertEqual(json.loads(result.stdout.strip()),
                                 {'items': [], 'count': 0})

        self.paths.clear()
        human_empty = self.run_cli(
            'readings', 'list', '--site', SITE_A, '--limit', '2', '--offset', '3')
        self.assertEqual(human_empty.returncode, 0, human_empty.stderr)
        self.assertEqual(human_empty.stderr, '')
        self.assert_clean(human_empty.stdout + human_empty.stderr)
        self.assertEqual(self.paths,
                         [f'/api/pilot/readings?site_id={SITE_A}&limit=2&offset=3'])
        self.assertEqual(human_empty.stdout, 'No readings.\n')
        self.assert_read_only_state_unchanged()

    def test_invalid_pagination_and_unsupported_sort_flags_fail_clean_without_requests(self):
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
                result = self.run_cli('readings', 'list', *flags, '--json')
                self.assert_error_clean(result, expected=expected)
                self.assertEqual(self.paths, [])
                self.assert_read_only_state_unchanged()

        # Missing values for supported pagination flags fail usage cleanly.
        for flag in ('--limit', '--offset'):
            with self.subTest(missing_value=flag):
                self.paths.clear()
                result = self.run_cli('readings', 'list', flag, '--json')
                self.assert_error_clean(result, contains='expected one argument')
                self.assertEqual(self.paths, [])

        # There is no CLI or backend sort parameter (backend fixed UTC/rowid
        # DESC ordering); --sort must be rejected honestly before any request.
        for flags in (
                ('--sort', 'measured_at:asc', '--json'),
                ('--sort', 'desc', '--json'),
                ('--sort', '--json')):
            with self.subTest(sort_flags=flags):
                self.paths.clear()
                result = self.run_cli('readings', 'list', *flags)
                self.assert_error_clean(result, contains='--sort')
                self.assertEqual(self.paths, [])

        self.paths.clear()
        sort_human = self.run_cli('readings', 'list', '--sort', 'desc')
        self.assertEqual(sort_human.returncode, 2)
        self.assertEqual(sort_human.stdout, '')
        self.assert_clean(sort_human.stdout + sort_human.stderr)
        self.assertIn('usage:', sort_human.stderr)
        self.assertIn('error:', sort_human.stderr)
        self.assertIn('--sort', sort_human.stderr)
        self.assertEqual(self.paths, [])

        self.paths.clear()
        invalid_human = self.run_cli('readings', 'list', '--limit', '0')
        self.assertEqual(invalid_human.returncode, 2)
        self.assertEqual(invalid_human.stdout, '')
        self.assert_clean(invalid_human.stdout + invalid_human.stderr)
        self.assertIn('usage:', invalid_human.stderr)
        self.assertIn('error:', invalid_human.stderr)
        self.assertIn('limit must be an integer from 1 to 500', invalid_human.stderr)
        self.assertEqual(self.paths, [])
        self.assert_read_only_state_unchanged()


if __name__ == '__main__':
    unittest.main()

"""A176 focused proof: pilot CLI deliveries-list pagination/sorting honesty.

Audit first — existing coverage cited: `scripts/atlasiq:923-933` COMMANDS and
`build_parser` `:848-920` expose only doctor/health/login/logout/sites/runway/
readings/import/export/audit (plus readings add/list); there is **no CLI
`deliveries` command** and no `deliveries list` parser/flags. `scripts/atlasiq`
`cmd_readings_list` `:609-623` forwards only supplied `site_id`/`limit`/`offset`
with strict local validators `_bounded_int_type`/`_limit_type`/`_offset_type`
`:240-258`; parser `:886-892` exposes only `--site`, `--limit`, `--offset` and
there is no `--sort` flag. Backend `corridor_lifeline/pilot_data.py:450-464`
clamps limit/offset, tenant-scopes queries, and fixes row order as
`ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ? OFFSET ?` with
optional site filter; `mining_server.py:1123-1140` parses only
limit/offset/site_id with strict `pilot_query_int` `:196-216`; there is no
`/api/pilot/deliveries` list route and no OpenAPI deliveries-list path.
Deliveries are fields on each reading snapshot: `fuel_ingestion.py:126-153`
validates paired `next_delivery_at`/`next_delivery_l` and
`delivery_confirmed`; `export_csv` `:365-385` writes them; CLI `readings add`
`:639-650,902-905` accepts `--next-delivery-at`, `--next-delivery-l`,
`--delivery-confirmed`; JSON `readings list` returns those stored reading
fields. Existing A168 `tests/test_pilot_delivery_idempotency.py:163-495`
covers HTTP delivery duplicate/idempotency and cross-tenant delivery reads
(not CLI); A166 `tests/test_pilot_cli_readings_pagination.py:195-393` covers
general CLI readings ordering/pagination/tenant scoping/empty and
`--sort`/invalid-flag rejection using rows without delivery fields; A101/A110
cover CLI pagination flags and A154/A169/A174/A176, and
`tests/test_atlasiq_cli.py:529-536` checks CLI `readings add` delivery body.

Uncovered CLI gaps closed here (tests-only; no invented deliveries command):
(1) no real-CLI proof that the absent `deliveries list` command and its
pagination/sorting flags are rejected honestly before any HTTP request with
no silent ignore, traceback/secret/foreign-tenant leak, or state change, while
no backend `/api/pilot/deliveries` list endpoint exists;
(2) no real-CLI proof that delivery-bearing readings listed through the
existing `readings list` preserve exact delivery fields across deterministic
UTC+rowid ordering, limit/offset pages, site filter, same-named cross-tenant
isolation, past-end empty pages (`{'items': [], 'count': 0}` / `No readings.`)
and human output without foreign/secret leakage.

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
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'r' * 32
EMAIL_A = 'a176-alpha@example.invalid'
EMAIL_B = 'a176-beta@example.invalid'
EMAIL_C = 'a176-empty@example.invalid'
PASSWORD_A = 'correct-horse-A176-alpha'
PASSWORD_B = 'correct-horse-A176-beta'
PASSWORD_C = 'correct-horse-A176-empty'
SITE_A_ONE = 'a176-one'
SITE_A_TWO = 'a176-two'
SITE_B_ONE = 'a176-bravo-one'
SITE_B_TWO = 'a176-bravo-two'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(site_id, measured_at, fuel_level_l, delivery_at=None,
            delivery_l=None, confirmed=False):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': fuel_level_l,
        'burn_lph': 4200,
        'reserve_l': 50000,
        'next_delivery_at': delivery_at,
        'next_delivery_l': delivery_l,
        'delivery_confirmed': confirmed if delivery_at is not None else False,
    }


class PilotCliDeliveriesPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a176-')
        cls.root = Path(cls.tmp.name)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.root / 'data'), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A176 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A176 Synthetic Beta')
        cls.tenant_c = cls.service.auth.create_tenant('A176 Synthetic Empty')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.service.auth.create_user(cls.tenant_c, EMAIL_C, PASSWORD_C, 'admin')

        # Tenant A: 5 delivery-bearing/no-delivery rows across 2 sites. Ids[1..3]
        # share one UTC instant with different offsets; fixed backend order is
        # measured_at DESC, rowid DESC, so tie order is ids[3], ids[2], ids[1].
        specs_a = (
            (SITE_A_ONE, '2024-01-01T07:30:00+08:00', 180000, None, None, False),
            (SITE_A_ONE, '2024-01-01T08:00:00+08:00', 181000,
             '2024-01-01T10:00:00+00:00', 120000, True),
            (SITE_A_TWO, '2023-12-31T19:00:00-05:00', 182000,
             '2024-01-01T11:00:00+00:00', 75000, False),
            (SITE_A_ONE, '2024-01-01T00:00:00Z', 183000, None, None, False),
            (SITE_A_TWO, '2024-01-01T09:00:00+08:00', 184000,
             '2024-01-01T12:00:00+00:00', 90000, True),
        )
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [reading(*spec) for spec in specs_a],
            actor=EMAIL_A, source='manual')
        cls.ids_a = [item['reading']['id'] for item in stored_a]
        cls.expected_order = [cls.ids_a[4], cls.ids_a[3], cls.ids_a[2],
                              cls.ids_a[1], cls.ids_a[0]]
        cls.expected_site_one = [cls.ids_a[3], cls.ids_a[1], cls.ids_a[0]]
        cls.expected_site_two = [cls.ids_a[4], cls.ids_a[2]]
        cls.delivery_by_id_a = {
            cls.ids_a[0]: (None, None, False),
            cls.ids_a[1]: ('2024-01-01T10:00:00+00:00', 120000, True),
            cls.ids_a[2]: ('2024-01-01T11:00:00+00:00', 75000, False),
            cls.ids_a[3]: (None, None, False),
            cls.ids_a[4]: ('2024-01-01T12:00:00+00:00', 90000, True),
        }
        cls.site_by_id_a = {
            cls.ids_a[0]: SITE_A_ONE,
            cls.ids_a[1]: SITE_A_ONE,
            cls.ids_a[2]: SITE_A_TWO,
            cls.ids_a[3]: SITE_A_ONE,
            cls.ids_a[4]: SITE_A_TWO,
        }
        cls.level_by_id_a = {
            cls.ids_a[0]: 180000.0, cls.ids_a[1]: 181000.0,
            cls.ids_a[2]: 182000.0, cls.ids_a[3]: 183000.0,
            cls.ids_a[4]: 184000.0,
        }
        # Tenant B: same site ids and timestamps as A, own delivery values/levels;
        # proves CLI tenant scoping cannot leak A delivery data into B or back.
        specs_b = (
            (SITE_A_ONE, '2024-01-01T00:00:00Z', 280000,
             '2024-01-01T05:00:00+00:00', 333000, True),
            (SITE_A_TWO, '2024-01-01T01:00:00Z', 290000,
             '2024-01-01T06:00:00+00:00', 222000, False),
        )
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading(*spec) for spec in specs_b],
            actor=EMAIL_B, source='manual')
        cls.ids_b = [item['reading']['id'] for item in stored_b]
        cls.expected_order_b = [cls.ids_b[1], cls.ids_b[0]]
        cls.delivery_by_id_b = {
            cls.ids_b[0]: ('2024-01-01T05:00:00+00:00', 333000, True),
            cls.ids_b[1]: ('2024-01-01T06:00:00+00:00', 222000, False),
        }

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

    def foreign_for_a(self):
        return (EMAIL_B, self.tenant_b, *self.ids_b,
                '280000', '290000', '333000', '222000',
                '2024-01-01T05:00:00+00:00', '2024-01-01T06:00:00+00:00')

    def foreign_for_b(self):
        return (EMAIL_A, self.tenant_a, *self.ids_a,
                '180000', '181000', '182000', '183000', '184000',
                '120000', '75000',
                '2024-01-01T10:00:00+00:00', '2024-01-01T11:00:00+00:00',
                '2024-01-01T12:00:00+00:00')

    def assert_read_only_state_unchanged(self):
        for key, path in self.session_paths.items():
            self.assertEqual(path.read_bytes(), self.session_bytes[key])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        a_ids = [item['id'] for item in self.service.pilot_store.list_readings(
            self.tenant_a, limit=500, offset=0)]
        b_ids = [item['id'] for item in self.service.pilot_store.list_readings(
            self.tenant_b, limit=500, offset=0)]
        self.assertEqual(a_ids, self.expected_order)
        self.assertEqual(b_ids, self.expected_order_b)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_c, limit=500, offset=0), [])

    def assert_delivery_fields_a(self, items):
        for item in items:
            self.assertEqual(
                (item['next_delivery_at'], item['next_delivery_l'],
                 item['delivery_confirmed']),
                self.delivery_by_id_a[item['id']])
        for item in items:
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertEqual(item['actor'], EMAIL_A)

    def test_deliveries_command_and_delivery_sort_flags_rejected_honestly_no_requests(self):
        # No deliveries-list command exists (COMMANDS/parser only expose the
        # documented commands). The parser, not a transport layer, must reject
        # it honestly exit2 before any HTTP request, in both JSON and human modes.
        json_cases = (
            ('deliveries', 'list', '--json'),
            ('deliveries', 'list', '--limit', '1', '--json'),
            ('deliveries', 'list', '--limit', '0', '--offset', '0', '--json'),
            ('deliveries', 'list', '--offset', '1', '--sort', 'measured_at:asc', '--json'),
            ('deliveries', '--limit', '1', '--offset', '1', '--json'),
            ('deliveries', 'list', '--sort', 'next_delivery_at:desc', '--json'),
        )
        for args in json_cases:
            with self.subTest(json_args=args):
                self.paths.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_for_a())
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn('invalid choice', error['error'])
                self.assertIn('deliveries', error['error'])
                self.assertEqual(self.paths, [])
                self.assert_read_only_state_unchanged()

        for args in (
                ('deliveries', 'list'),
                ('deliveries', 'list', '--limit', '1'),
                ('deliveries', 'list', '--offset', '0', '--sort', 'measured_at')):
            with self.subTest(human_args=args):
                self.paths.clear()
                result = self.run_cli('a', *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_for_a())
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertIn('invalid choice', result.stderr)
                self.assertIn('deliveries', result.stderr)
                self.assertEqual(self.paths, [])
                self.assert_read_only_state_unchanged()

        # No backend deliveries-list endpoint exists; an authenticated GET is
        # generic 404 and leaks no delivery/tenant/stack data.
        self.paths.clear()
        session_a = json.loads(
            self.session_paths['a'].read_text(encoding='utf-8'))
        req = Request(
            self.base + '/api/pilot/deliveries?limit=1&offset=0&sort=next_delivery_at',
            headers={'Cookie': f'{session_a["cookie_name"]}={session_a["session_cookie"]}'},
            method='GET')
        try:
            response = urlopen(req, timeout=5)
            status, raw = response.status, response.read()
            headers = response.headers
        except HTTPError as exc:
            status, raw, headers = exc.code, exc.read(), exc.headers
        self.assertEqual(status, 404)
        self.assertNotIn('Set-Cookie', headers)
        blob = raw.decode('utf-8')
        self.assert_clean(blob, *self.foreign_for_a())
        payload = json.loads(blob)
        self.assertEqual(payload.get('error'), 'Not found')
        self.assertNotIn('items', payload)
        self.paths.clear()

        # The existing readings list has no sort flag either; delivery-based
        # sort keys are rejected locally exit2 with zero HTTP requests.
        for sort_key in ('next_delivery_at:asc', 'delivery_confirmed', 'desc'):
            with self.subTest(readings_sort=sort_key):
                self.paths.clear()
                result = self.run_cli(
                    'a', 'readings', 'list', '--sort', sort_key, '--json')
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_for_a())
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn('--sort', error['error'])
                self.assertEqual(self.paths, [])
                self.assert_read_only_state_unchanged()

        self.paths.clear()
        human_sort = self.run_cli(
            'a', 'readings', 'list', '--sort', 'next_delivery_at:asc')
        self.assertEqual(human_sort.returncode, 2)
        self.assertEqual(human_sort.stdout, '')
        self.assert_clean(human_sort.stdout + human_sort.stderr,
                          *self.foreign_for_a())
        self.assertIn('usage:', human_sort.stderr)
        self.assertIn('error:', human_sort.stderr)
        self.assertIn('--sort', human_sort.stderr)
        self.assertEqual(self.paths, [])

    def test_delivery_bearing_readings_cli_pagination_order_scoping_empty_and_no_leak(self):
        # Tenant A default JSON: exact request path, fixed newest-UTC + rowid
        # DESC order across offset-equivalent instants, exact delivery fields.
        self.paths.clear()
        a_default = self.run_cli('a', 'readings', 'list', '--json')
        self.assertEqual(a_default.returncode, 0, a_default.stderr)
        self.assertEqual(a_default.stderr, '')
        self.assert_clean(a_default.stdout + a_default.stderr,
                          *self.foreign_for_a())
        self.assertEqual(self.paths, ['/api/pilot/readings'])
        a_payload = json.loads(a_default.stdout.strip())
        self.assertEqual(set(a_payload), {'items', 'count'})
        self.assertEqual(a_payload['count'], 5)
        self.assertEqual([item['id'] for item in a_payload['items']],
                         self.expected_order)
        self.assert_delivery_fields_a(a_payload['items'])
        item_by_id_a = {item['id']: item for item in a_payload['items']}
        self.assertEqual(
            [item['measured_at'] for item in a_payload['items']],
            ['2024-01-01T09:00:00+08:00', '2024-01-01T00:00:00Z',
             '2023-12-31T19:00:00-05:00', '2024-01-01T08:00:00+08:00',
             '2024-01-01T07:30:00+08:00'])

        # limit=2 pages partition the exact order and carry delivery fields.
        page_ids = []
        for offset, expected in ((0, [self.ids_a[4], self.ids_a[3]]),
                                 (2, [self.ids_a[2], self.ids_a[1]]),
                                 (4, [self.ids_a[0]])):
            with self.subTest(offset=offset):
                self.paths.clear()
                page = self.run_cli(
                    'a', 'readings', 'list', '--limit', '2',
                    '--offset', str(offset), '--json')
                self.assertEqual(page.returncode, 0, page.stderr)
                self.assertEqual(page.stderr, '')
                self.assert_clean(page.stdout + page.stderr,
                                  *self.foreign_for_a())
                self.assertEqual(
                    self.paths,
                    [f'/api/pilot/readings?limit=2&offset={offset}'])
                payload = json.loads(page.stdout.strip())
                self.assertEqual(payload['count'], len(expected))
                self.assertEqual([item['id'] for item in payload['items']], expected)
                self.assert_delivery_fields_a(payload['items'])
                page_ids.extend(item['id'] for item in payload['items'])
        self.assertEqual(page_ids, self.expected_order)
        self.assertEqual(len(page_ids), len(set(page_ids)))

        # Site filter pages own delivery-bearing site rows and never other sites.
        site_one_ids = []
        for offset in (0, 1, 2):
            with self.subTest(site_one_offset=offset):
                self.paths.clear()
                page = self.run_cli(
                    'a', 'readings', 'list', '--site', SITE_A_ONE,
                    '--limit', '1', '--offset', str(offset), '--json')
                self.assertEqual(page.returncode, 0, page.stderr)
                self.assertEqual(page.stderr, '')
                self.assert_clean(page.stdout + page.stderr,
                                  *self.foreign_for_a())
                self.assertEqual(
                    self.paths,
                    [f'/api/pilot/readings?site_id={SITE_A_ONE}&limit=1&offset={offset}'])
                payload = json.loads(page.stdout.strip())
                self.assertEqual(payload['count'], 1)
                item = payload['items'][0]
                self.assertEqual(item['site_id'], SITE_A_ONE)
                self.assertEqual(item['id'], self.expected_site_one[offset])
                self.assertEqual(
                    (item['next_delivery_at'], item['next_delivery_l'],
                     item['delivery_confirmed']),
                    self.delivery_by_id_a[item['id']])
                site_one_ids.append(item['id'])
        self.assertEqual(site_one_ids, self.expected_site_one)
        self.paths.clear()
        site_two = self.run_cli(
            'a', 'readings', 'list', '--site', SITE_A_TWO,
            '--limit', '500', '--json')
        self.assertEqual(site_two.returncode, 0, site_two.stderr)
        self.assertEqual(site_two.stderr, '')
        self.assert_clean(site_two.stdout + site_two.stderr,
                          *self.foreign_for_a())
        self.assertEqual(self.paths,
                         [f'/api/pilot/readings?site_id={SITE_A_TWO}&limit=500'])
        payload_two = json.loads(site_two.stdout.strip())
        self.assertEqual([item['id'] for item in payload_two['items']],
                         self.expected_site_two)
        self.assert_delivery_fields_a(payload_two['items'])

        # Human page honors limit/offset and renders only that own delivery page.
        self.paths.clear()
        human = self.run_cli(
            'a', 'readings', 'list', '--limit', '2', '--offset', '1')
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assert_clean(human.stdout + human.stderr, *self.foreign_for_a())
        self.assertEqual(self.paths, ['/api/pilot/readings?limit=2&offset=1'])
        expected_lines = []
        for reading_id in (self.ids_a[3], self.ids_a[2]):
            item = item_by_id_a[reading_id]
            expected_lines.append(
                f'{item["id"]} · site {item["site_id"]} · '
                f'measured_at {item["measured_at"]} · '
                f'fuel_level_l {item["fuel_level_l"]} · '
                f'burn_lph {item["burn_lph"]}')
        self.assertEqual(human.stdout.splitlines(), expected_lines)

        # Past-end and max-boundary pages are honest empty JSON/human pages.
        for flags, expected_path in (
                (('--limit', '2', '--offset', '5', '--json'),
                 '/api/pilot/readings?limit=2&offset=5'),
                (('--offset', '100000', '--limit', '500', '--json'),
                 '/api/pilot/readings?limit=500&offset=100000'),
                (('--site', SITE_A_ONE, '--limit', '2', '--offset', '3', '--json'),
                 f'/api/pilot/readings?site_id={SITE_A_ONE}&limit=2&offset=3')):
            with self.subTest(empty_json=flags):
                self.paths.clear()
                result = self.run_cli('a', 'readings', 'list', *flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_for_a())
                self.assertEqual(self.paths, [expected_path])
                self.assertEqual(json.loads(result.stdout.strip()),
                                 {'items': [], 'count': 0})
        self.paths.clear()
        human_empty = self.run_cli(
            'a', 'readings', 'list', '--site', SITE_A_ONE,
            '--limit', '2', '--offset', '3')
        self.assertEqual(human_empty.returncode, 0, human_empty.stderr)
        self.assertEqual(human_empty.stderr, '')
        self.assert_clean(human_empty.stdout + human_empty.stderr,
                          *self.foreign_for_a())
        self.assertEqual(self.paths,
                         [f'/api/pilot/readings?site_id={SITE_A_ONE}&limit=2&offset=3'])
        self.assertEqual(human_empty.stdout, 'No readings.\n')

        # Tenant B has same-named sites/timestamps but only its own delivery rows.
        self.paths.clear()
        b_json = self.run_cli('b', 'readings', 'list', '--json')
        self.assertEqual(b_json.returncode, 0, b_json.stderr)
        self.assertEqual(b_json.stderr, '')
        self.assert_clean(b_json.stdout + b_json.stderr, *self.foreign_for_b())
        self.assertEqual(self.paths, ['/api/pilot/readings'])
        b_payload = json.loads(b_json.stdout.strip())
        self.assertEqual(b_payload['count'], 2)
        self.assertEqual([item['id'] for item in b_payload['items']],
                         self.expected_order_b)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_payload['items']))
        self.assertEqual({item['fuel_level_l'] for item in b_payload['items']},
                         {280000.0, 290000.0})
        self.assertEqual({item['next_delivery_l'] for item in b_payload['items']},
                         {333000.0, 222000.0})
        for item in b_payload['items']:
            self.assertEqual(
                (item['next_delivery_at'], item['next_delivery_l'],
                 item['delivery_confirmed']),
                self.delivery_by_id_b[item['id']])

        # Tenant C is empty while A/B have delivery rows: honest JSON/human empty.
        self.paths.clear()
        c_json = self.run_cli('c', 'readings', 'list', '--json')
        self.assertEqual(c_json.returncode, 0, c_json.stderr)
        self.assertEqual(c_json.stderr, '')
        self.assert_clean(c_json.stdout + c_json.stderr,
                          *(self.foreign_for_a() + self.foreign_for_b() +
                            (SITE_A_ONE, SITE_A_TWO, EMAIL_A, self.tenant_a,
                             EMAIL_B, self.tenant_b)))
        self.assertEqual(self.paths, ['/api/pilot/readings'])
        self.assertEqual(json.loads(c_json.stdout.strip()),
                         {'items': [], 'count': 0})
        self.paths.clear()
        c_human = self.run_cli('c', 'readings', 'list')
        self.assertEqual(c_human.returncode, 0, c_human.stderr)
        self.assertEqual(c_human.stderr, '')
        self.assert_clean(c_human.stdout + c_human.stderr,
                          *(self.foreign_for_a() + self.foreign_for_b() +
                            (SITE_A_ONE, SITE_A_TWO, EMAIL_A, self.tenant_a,
                             EMAIL_B, self.tenant_b)))
        self.assertEqual(self.paths, ['/api/pilot/readings'])
        self.assertEqual(c_human.stdout, 'No readings.\n')
        self.assert_read_only_state_unchanged()


if __name__ == '__main__':
    unittest.main()

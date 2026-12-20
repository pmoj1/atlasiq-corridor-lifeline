"""A110 focused proof: CLI pagination flags end-to-end against real pilot-only server.

Existing A101 `tests/test_pilot_cli_pagination_flags.py` proves CLI query
forwarding and local flag validation against a recording fake server; existing
A45 `tests/test_a45_pilot_pagination.py` proves server HTTP slices/order/bounds
and tenant isolation. This file closes the remaining end-to-end gap by driving
real `scripts/atlasiq` subprocesses against a real in-process pilot-only
`MiningService` loopback server on synthetic temp SQLite:

1. `readings list --limit/--offset` and `audit --limit/--offset` return
   disjoint ordered pages matching the full CLI listing; audit `auth_entries`
   stay unpaginated.
2. Two tenants sharing the same site name see only their own readings/audit
   rows across pages and filters; no foreign reading ID/email/tenant leaks.
3. Invalid limit/offset flags fail non-zero with clear generic JSON/human
   errors, no stack/secret echo, and no change to tenant data.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
from datetime import datetime, timedelta, timezone
import json
import os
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
TOKEN = 'p' * 32
EMAIL_A = 'a110-alpha@example.invalid'
EMAIL_B = 'a110-beta@example.invalid'
PASSWORD_A = 'correct-horse-A110-alpha'
PASSWORD_B = 'correct-horse-A110-beta'
TENANT_A_NAME = 'A110 Synthetic Alpha'
TENANT_B_NAME = 'A110 Synthetic Beta'
SITE = 'shared-site'
BASE_TIME = datetime(2024, 1, 1, tzinfo=timezone.utc)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def reading(site_id, index, level=185000):
    return {
        'site_id': site_id,
        'measured_at': (BASE_TIME + timedelta(seconds=index)).isoformat(),
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliPaginationIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a110-')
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
        cls.tenant_a = cls.service.auth.create_tenant(TENANT_A_NAME)
        cls.tenant_b = cls.service.auth.create_tenant(TENANT_B_NAME)
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [reading(SITE, index) for index in range(5)],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [reading(SITE, index) for index in range(10, 14)],
            actor=EMAIL_B, source='manual')
        cls.ids_a = [item['reading']['id'] for item in stored_a]
        cls.ids_b = [item['reading']['id'] for item in stored_b]
        cls.expected_readings_a = list(reversed(cls.ids_a))
        cls.expected_readings_b = list(reversed(cls.ids_b))
        cls.login('a.json', EMAIL_A, PASSWORD_A)
        cls.login('b.json', EMAIL_B, PASSWORD_B)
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
    def cli_env(cls, session_name):
        return {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': cls.base,
            'ATLASIQ_SESSION_FILE': str(cls.sessions / session_name),
        }

    @classmethod
    def run_cli(cls, session_name, *args, input_text=None):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=cls.cli_env(session_name), cwd=str(ROOT), timeout=45)

    @classmethod
    def login(cls, session_name, email, password):
        result = cls.run_cli(
            session_name, 'login', '--email', email, '--password-stdin',
            '--json', input_text=password + '\n')
        if result.returncode != 0:
            raise AssertionError(f'login failed: {result.returncode} {result.stderr[:300]}')
        if result.stderr:
            raise AssertionError(f'login stderr not empty: {result.stderr[:300]}')
        combined = result.stdout + result.stderr
        if password in combined or 'atlasiq_pilot_session' in combined:
            raise AssertionError('login output leaked password or cookie name')

    @classmethod
    def session_token(cls, session_name):
        path = cls.sessions / session_name
        return json.loads(path.read_text(encoding='utf-8'))['session_cookie']

    def assert_no_leak(self, text):
        secrets = (PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
                   self.service.csrf, 'atlasiq_pilot_session', 'session_cookie', 'csrf')
        for secret in secrets:
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def cli_json(self, session_name, *args):
        result = self.run_cli(session_name, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_no_leak(result.stdout + result.stderr)
        return result, json.loads(result.stdout)

    def test_real_pilot_only_readings_and_audit_pages_disjoint_ordered(self):
        _res, full_readings = self.cli_json(
            'a.json', 'readings', 'list', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual(full_readings['count'], 5)
        self.assertEqual([item['id'] for item in full_readings['items']],
                         self.expected_readings_a)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in full_readings['items']))

        page_ids = []
        for offset in (0, 2, 4):
            _res, page = self.cli_json(
                'a.json', 'readings', 'list', '--limit', '2', '--offset', str(offset), '--json')
            expected = self.expected_readings_a[offset:offset + 2]
            self.assertEqual([item['id'] for item in page['items']], expected)
            self.assertEqual(page['count'], len(expected))
            self.assertTrue(all(item['tenant_id'] == self.tenant_a for item in page['items']))
            times = [item['measured_at'] for item in page['items']]
            self.assertEqual(times, sorted(times, reverse=True))
            page_ids.extend(item['id'] for item in page['items'])
        self.assertEqual(len(page_ids), len(set(page_ids)))
        self.assertEqual(page_ids, self.expected_readings_a)
        _res, filtered = self.cli_json(
            'a.json', 'readings', 'list', '--site', SITE,
            '--limit', '2', '--offset', '1', '--json')
        self.assertEqual([item['id'] for item in filtered['items']],
                         self.expected_readings_a[1:3])

        _res, full_audit = self.cli_json(
            'a.json', 'audit', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual(len(full_audit['items']), 5)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in full_audit['items']))
        self.assertTrue(all(item['action'] == 'reading_manual'
                            for item in full_audit['items']))
        full_audit_ids = [item['id'] for item in full_audit['items']]
        auth_entries = full_audit['auth_entries']
        self.assertTrue(auth_entries)

        audit_page_ids = []
        for offset in (0, 2, 4):
            _res, page = self.cli_json(
                'a.json', 'audit', '--limit', '2', '--offset', str(offset), '--json')
            expected = full_audit_ids[offset:offset + 2]
            self.assertEqual([item['id'] for item in page['items']], expected)
            self.assertEqual(page['auth_entries'], auth_entries)
            audit_page_ids.extend(item['id'] for item in page['items'])
        self.assertEqual(len(audit_page_ids), len(set(audit_page_ids)))
        self.assertEqual(audit_page_ids, full_audit_ids)

    def test_real_pilot_only_pagination_tenant_isolation_pages_and_audit(self):
        _res, a_all = self.cli_json(
            'a.json', 'readings', 'list', '--limit', '500', '--offset', '0', '--json')
        _res, b_all = self.cli_json(
            'b.json', 'readings', 'list', '--limit', '500', '--offset', '0', '--json')
        self.assertEqual([item['id'] for item in a_all['items']],
                         self.expected_readings_a)
        self.assertEqual([item['id'] for item in b_all['items']],
                         self.expected_readings_b)
        self.assertEqual(a_all['count'], 5)
        self.assertEqual(b_all['count'], 4)
        self.assertTrue({item['id'] for item in a_all['items']}.isdisjoint(
            {item['id'] for item in b_all['items']}))

        _res, a_page = self.cli_json(
            'a.json', 'readings', 'list', '--site', SITE,
            '--limit', '2', '--offset', '1', '--json')
        _res, b_page = self.cli_json(
            'b.json', 'readings', 'list', '--site', SITE,
            '--limit', '2', '--offset', '1', '--json')
        self.assertEqual([item['id'] for item in a_page['items']],
                         self.expected_readings_a[1:3])
        self.assertEqual([item['id'] for item in b_page['items']],
                         self.expected_readings_b[1:3])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_page['items']))
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_page['items']))
        a_blob = json.dumps(a_page)
        for foreign in (*self.ids_b, self.tenant_b, EMAIL_B):
            self.assertNotIn(foreign, a_blob)
        b_blob = json.dumps(b_page)
        for foreign in (*self.ids_a, self.tenant_a, EMAIL_A):
            self.assertNotIn(foreign, b_blob)
        _res, beyond_a = self.cli_json(
            'a.json', 'readings', 'list', '--limit', '2', '--offset', '5', '--json')
        _res, beyond_b = self.cli_json(
            'b.json', 'readings', 'list', '--limit', '2', '--offset', '4', '--json')
        self.assertEqual((beyond_a['items'], beyond_b['items']), ([], []))
        self.assertEqual((beyond_a['count'], beyond_b['count']), (0, 0))

        _res, a_audit_all = self.cli_json(
            'a.json', 'audit', '--limit', '500', '--offset', '0', '--json')
        _res, b_audit_all = self.cli_json(
            'b.json', 'audit', '--limit', '500', '--offset', '0', '--json')
        a_audit_ids = [item['id'] for item in a_audit_all['items']]
        b_audit_ids = [item['id'] for item in b_audit_all['items']]
        _res, a_audit_page = self.cli_json(
            'a.json', 'audit', '--limit', '2', '--offset', '1', '--json')
        _res, b_audit_page = self.cli_json(
            'b.json', 'audit', '--limit', '2', '--offset', '1', '--json')
        self.assertEqual([item['id'] for item in a_audit_page['items']],
                         a_audit_ids[1:3])
        self.assertEqual([item['id'] for item in b_audit_page['items']],
                         b_audit_ids[1:3])
        a_audit_blob = json.dumps(a_audit_page)
        for foreign in (*self.ids_b, self.tenant_b, EMAIL_B):
            self.assertNotIn(foreign, a_audit_blob)
        b_audit_blob = json.dumps(b_audit_page)
        for foreign in (*self.ids_a, self.tenant_a, EMAIL_A):
            self.assertNotIn(foreign, b_audit_blob)
        for page, tenant in ((a_audit_page, self.tenant_a),
                             (b_audit_page, self.tenant_b)):
            for item in page['items']:
                self.assertEqual(item['tenant_id'], tenant)
            for entry in page['auth_entries']:
                self.assertEqual(entry['tenant_id'], tenant)

    def test_real_pilot_only_invalid_pagination_flags_generic_no_leak_no_side_effects(self):
        before = (
            len(self.service.pilot_store.list_readings(self.tenant_a, 500, 0)),
            len(self.service.pilot_store.list_audit(self.tenant_a, 500, 0)),
            len(self.service.pilot_store.list_readings(self.tenant_b, 500, 0)),
            len(self.service.pilot_store.list_audit(self.tenant_b, 500, 0)),
        )
        cases = (
            (('readings', 'list', '--limit', '0'), 'limit must be an integer from 1 to 500'),
            (('readings', 'list', '--limit', '501'), 'limit must be an integer from 1 to 500'),
            (('readings', 'list', '--offset', '-1'), 'offset must be an integer from 0 to 100000'),
            (('readings', 'list', '--offset', '100001'), 'offset must be an integer from 0 to 100000'),
            (('audit', '--limit', 'abc'), 'limit must be an integer from 1 to 500'),
            (('audit', '--offset', '1.5'), 'offset must be an integer from 0 to 100000'),
        )
        for base_args, expected in cases:
            with self.subTest(args=base_args):
                result = self.run_cli('a.json', *base_args, '--json')
                self.assertEqual(result.returncode, 2, (result.returncode, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_no_leak(result.stdout + result.stderr)
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertTrue(error['error'].endswith(expected), error['error'])
                self.assertNotIn(EMAIL_B, result.stderr)
                self.assertNotIn(self.tenant_b, result.stderr)

        for base_args, expected in (
                (('readings', 'list', '--limit', '501'),
                 'limit must be an integer from 1 to 500'),
                (('audit', '--offset', '100001'),
                 'offset must be an integer from 0 to 100000')):
            with self.subTest(human_args=base_args):
                result = self.run_cli('a.json', *base_args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_no_leak(result.stdout + result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertIn('error:', result.stderr)

        after = (
            len(self.service.pilot_store.list_readings(self.tenant_a, 500, 0)),
            len(self.service.pilot_store.list_audit(self.tenant_a, 500, 0)),
            len(self.service.pilot_store.list_readings(self.tenant_b, 500, 0)),
            len(self.service.pilot_store.list_audit(self.tenant_b, 500, 0)),
        )
        self.assertEqual(after, before)


if __name__ == '__main__':
    unittest.main()

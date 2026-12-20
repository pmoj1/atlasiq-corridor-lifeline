"""A183 focused proof: CLI audit-export + export flags honesty aligned with A179.

Audit summary (existing coverage, not duplicated here):
- A179 ``tests/test_pilot_audit_export_isolation.py:227-...`` proves the HTTP
  ``GET /api/pilot/audit`` audit export beyond the 500-row page boundary is
  complete/ordered/tenant-isolated with auth_entries fixed latest 100.
- A169 ``tests/test_pilot_cli_audit_pagination.py:244-385`` proves real-CLI
  audit ``--limit``/``--offset`` paths for a small 5-row tenant, human/JSON
  empty pages beyond offset, invalid limit/offset values, filter flags
  ``--action``/``--actor``/``--site``/``--filter`` rejected cleanly, no leaks.
- A154 ``tests/test_pilot_cli_audit.py:151-281`` proves human/JSON audit
  contract and auth/server errors; A101/A110/A120/A45 prove forwarding,
  integration and tenant isolation.
- A148/A89/A140/A120 prove CLI ``export`` ``-o``/``--json`` safety, file
  write errors, empty/unknown/foreign site 404 generic errors and leaks.

Uncovered gaps proven here with synthetic temp SQLite/loopback + real CLI:
- CLI ``audit`` export aligned with A179's >500 backend boundary: default 200
  is bounded/incomplete, ``--limit 500 --offset 0`` + ``--offset 500`` pages
  cover all 507 own-tenant items in strict descending id order with
  auth_entries unpaginated, tenant B/C never leak, empty page is honest;
- unsupported audit EXPORT flags (``-o``/``--output``/``--format``/
  ``--delimiter``/``--sort``) and unsupported ``export`` flags (``--limit``/
  ``--offset``/``--sort``/``--format``/``--filter``) are rejected as unknown
  CLI options (exit2, no request, no output file, no silent ignore);
- CLI ``export`` all-sites own-tenant scoping and empty-tenant all-sites JSON/
  human honesty (generic 404, no file/partial target, existing target
  untouched, no secret/stack/foreign-tenant leak).

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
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
TOKEN = 'e' * 32
EMAIL_A = 'a183-alpha@example.invalid'
EMAIL_B = 'a183-beta@example.invalid'
EMAIL_C = 'a183-empty@example.invalid'
PASSWORD_A = 'correct-horse-A183-alpha'
PASSWORD_B = 'correct-horse-A183-beta'
PASSWORD_C = 'correct-horse-A183-empty'
SITE_A = 'a183-alpha-site'
SITE_B = 'a183-beta-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')


def reading(site_id, level):
    return {
        'site_id': site_id,
        'measured_at': '2024-01-01T00:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


class PilotCliAuditExportFlagsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a183-')
        cls.root = Path(cls.tmp.name)
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.out = cls.root / 'out'
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.out.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.root / 'data'), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A183 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A183 Synthetic Beta')
        cls.tenant_c = cls.service.auth.create_tenant('A183 Synthetic Empty')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        cls.service.auth.create_user(cls.tenant_c, EMAIL_C, PASSWORD_C, 'member')

        # One reading each for A/B (so CSV export has one own row), then 506
        # extra A audit rows => 507 A pilot audit items (>500 hard page limit);
        # B has 3 total; empty tenant C has zero readings/pilot audit rows.
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [reading(SITE_A, 185000)], actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading(SITE_B, 220000)], actor=EMAIL_B, source='manual')
        cls.reading_id_a = stored_a[0]['reading']['id']
        cls.reading_id_b = stored_b[0]['reading']['id']
        for index in range(506):
            cls.service.pilot_store.add_audit(
                cls.tenant_a, EMAIL_A, 'data_export', 'all',
                {'format': 'csv', 'row_count': 1, 'index': index})
        for index in range(2):
            cls.service.pilot_store.add_audit(
                cls.tenant_b, EMAIL_B, 'data_export', 'all',
                {'format': 'csv', 'row_count': 1, 'index': index})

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
        cls.session_paths = {}
        cls.session_bytes = {}
        cls.session_tokens = {}
        for label, email, password in (
                ('a', EMAIL_A, PASSWORD_A),
                ('b', EMAIL_B, PASSWORD_B),
                ('c', EMAIL_C, PASSWORD_C)):
            path = cls.sessions / f'a183-{label}.json'
            login = cls.run_cli(path, 'login', '--email', email,
                                '--password-stdin', '--json',
                                input_text=password + '\n')
            if login.returncode != 0 or login.stderr:
                raise AssertionError(
                    f'login {label} failed: {login.returncode} {login.stderr[:300]}')
            cls.session_paths[label] = path
            cls.session_bytes[label] = path.read_bytes()
            session = json.loads(path.read_text(encoding='utf-8'))
            cls.session_tokens[label] = session['session_cookie']
        cls.paths.clear()

        cls.items_a = (
            cls.service.pilot_store.list_audit(cls.tenant_a, limit=500, offset=0)
            + cls.service.pilot_store.list_audit(cls.tenant_a, limit=500, offset=500))
        cls.items_b = cls.service.pilot_store.list_audit(
            cls.tenant_b, limit=500, offset=0)
        cls.auth_a = cls.service.auth.audit_for_tenant(cls.tenant_a, 100)
        cls.auth_b = cls.service.auth.audit_for_tenant(cls.tenant_b, 100)
        cls.auth_c = cls.service.auth.audit_for_tenant(cls.tenant_c, 100)
        if len(cls.items_a) != 507 or len(cls.items_b) != 3:
            raise AssertionError('synthetic audit seed counts unexpected')
        if len(cls.service.pilot_store.list_audit(cls.tenant_c, limit=500, offset=0)) != 0:
            raise AssertionError('synthetic empty tenant should have zero pilot audit rows')
        if [item['id'] for item in cls.items_a] != sorted(
                (item['id'] for item in cls.items_a), reverse=True):
            raise AssertionError('expected audit rows must be newest-first')
        if not cls.auth_a or not cls.auth_b:
            raise AssertionError('synthetic auth audit rows missing')
        cls.foreign_a = (cls.tenant_a, EMAIL_A, SITE_A, cls.reading_id_a)
        cls.foreign_b = (cls.tenant_b, EMAIL_B, SITE_B, cls.reading_id_b)
        cls.foreign_c = (cls.tenant_c, EMAIL_C)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.case_out = self.out / self._testMethodName
        self.case_out.mkdir(mode=0o700, exist_ok=True)
        self.initial_state = self.capture_state()

    def capture_state(self):
        return {
            'session_bytes': {label: path.read_bytes()
                              for label, path in self.session_paths.items()},
            'session_modes': {label: path.stat().st_mode & 0o777
                              for label, path in self.session_paths.items()},
            'items_a': (
                self.service.pilot_store.list_audit(self.tenant_a, limit=500, offset=0)
                + self.service.pilot_store.list_audit(self.tenant_a, limit=500, offset=500)),
            'items_b': self.service.pilot_store.list_audit(
                self.tenant_b, limit=500, offset=0),
            'items_c': self.service.pilot_store.list_audit(
                self.tenant_c, limit=500, offset=0),
            'auth_a': self.service.auth.audit_for_tenant(self.tenant_a, 100),
            'auth_b': self.service.auth.audit_for_tenant(self.tenant_b, 100),
            'auth_c': self.service.auth.audit_for_tenant(self.tenant_c, 100),
        }

    @classmethod
    def run_cli(cls, session_path, *args, input_text=None):
        env = {
            'HOME': str(cls.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': cls.base,
            'ATLASIQ_SESSION_FILE': str(session_path),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_clean(self, text, foreign=()):
        for secret in (PASSWORD_A, PASSWORD_B, PASSWORD_C,
                       *self.session_tokens.values(), self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in foreign:
            self.assertNotIn(marker, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_session_unchanged(self):
        for label, path in self.session_paths.items():
            self.assertEqual(path.read_bytes(), self.session_bytes[label])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def assert_state_unchanged(self):
        current = self.capture_state()
        self.assertEqual(current, self.initial_state)

    def assert_error_clean(self, result, *, expected=None, contains=None, foreign=()):
        self.assertEqual(result.returncode, 2,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_clean(result.stdout + result.stderr, foreign)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        if expected is not None:
            self.assertTrue(error['error'].endswith(expected), error['error'])
        if contains is not None:
            self.assertIn(contains, error['error'])
        return error

    def expected_human_lines(self, items, auth_entries):
        lines = [f'Audit events: {len(items)} · account events: {len(auth_entries)}']
        for item in items:
            lines.append(
                f'{item.get("at")} · {item.get("action")} · '
                f'{item.get("actor")} · entity {item.get("entity_id")}')
        for entry in auth_entries[:20]:
            if isinstance(entry, dict):
                lines.append(f'{entry.get("at")} · account · {entry.get("event")}')
        return lines

    def assert_audit_json(self, result, expected_path, expected_items, *,
                          tenant, auth_entries, foreign):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_clean(result.stdout + result.stderr, foreign)
        self.assertEqual(self.paths, [expected_path])
        payload = json.loads(result.stdout.strip())
        self.assertEqual(set(payload), {'items', 'auth_entries'})
        self.assertEqual(payload['items'], expected_items)
        self.assertEqual(payload['auth_entries'], auth_entries)
        self.assertTrue(all(item['tenant_id'] == tenant for item in payload['items']))
        self.assertTrue(all(entry['tenant_id'] == tenant
                            for entry in payload['auth_entries']))
        return payload

    def test_cli_audit_export_beyond_hard_page_and_empty_page_honest(self):
        # Default limit 200 honestly returns only the newest 200 of 507.
        self.paths.clear()
        default = self.run_cli(self.session_paths['a'], 'audit', '--json')
        payload_default = self.assert_audit_json(
            default, '/api/pilot/audit', self.items_a[:200],
            tenant=self.tenant_a, auth_entries=self.auth_a, foreign=self.foreign_b + self.foreign_c)
        self.assertEqual(len(payload_default['items']), 200)
        self.assertLess(len(payload_default['items']), len(self.items_a))

        # Bounded full pages: limit 500 + offset 500 cover all 507 own rows once
        # in strict newest-first order (A179 backend >500 boundary through CLI).
        self.paths.clear()
        page1 = self.run_cli(
            self.session_paths['a'], 'audit', '--limit', '500', '--offset', '0', '--json')
        p1 = self.assert_audit_json(
            page1, '/api/pilot/audit?limit=500&offset=0', self.items_a[:500],
            tenant=self.tenant_a, auth_entries=self.auth_a, foreign=self.foreign_b + self.foreign_c)
        self.paths.clear()
        page2 = self.run_cli(
            self.session_paths['a'], 'audit', '--offset', '500', '--json')
        p2 = self.assert_audit_json(
            page2, '/api/pilot/audit?offset=500', self.items_a[500:],
            tenant=self.tenant_a, auth_entries=self.auth_a, foreign=self.foreign_b + self.foreign_c)
        combined = p1['items'] + p2['items']
        self.assertEqual(len(p1['items']), 500)
        self.assertEqual(len(p2['items']), 7)
        self.assertEqual([item['id'] for item in combined],
                         [item['id'] for item in self.items_a])
        self.assertEqual(len({item['id'] for item in combined}), 507)
        self.assertEqual(p1['auth_entries'], p2['auth_entries'])
        self.assertNotIn(self.tenant_b, page1.stdout + page2.stdout)
        self.assertNotIn(EMAIL_B, page1.stdout + page2.stdout)
        self.assertNotIn(SITE_B, page1.stdout + page2.stdout)
        self.assertNotIn(self.reading_id_b, page1.stdout + page2.stdout)

        # Tenant B own audit export stays scoped; empty tenant C sees zero items.
        self.paths.clear()
        b_export = self.run_cli(
            self.session_paths['b'], 'audit', '--limit', '500', '--json')
        self.assert_audit_json(
            b_export, '/api/pilot/audit?limit=500', self.items_b,
            tenant=self.tenant_b, auth_entries=self.auth_b, foreign=self.foreign_a + self.foreign_c)
        self.paths.clear()
        c_export = self.run_cli(
            self.session_paths['c'], 'audit', '--limit', '500', '--json')
        self.assert_audit_json(
            c_export, '/api/pilot/audit?limit=500', [],
            tenant=self.tenant_c, auth_entries=self.auth_c, foreign=self.foreign_a + self.foreign_b)

        # Empty page beyond 507 is honest JSON + human, keeping auth_entries.
        self.paths.clear()
        empty_json = self.run_cli(
            self.session_paths['a'], 'audit', '--limit', '500', '--offset', '507', '--json')
        self.assert_audit_json(
            empty_json, '/api/pilot/audit?limit=500&offset=507', [],
            tenant=self.tenant_a, auth_entries=self.auth_a, foreign=self.foreign_b + self.foreign_c)
        self.paths.clear()
        empty_human = self.run_cli(
            self.session_paths['a'], 'audit', '--offset', '507')
        self.assertEqual(empty_human.returncode, 0, empty_human.stderr)
        self.assertEqual(empty_human.stderr, '')
        self.assert_clean(empty_human.stdout + empty_human.stderr,
                          self.foreign_b + self.foreign_c)
        self.assertEqual(self.paths, ['/api/pilot/audit?offset=507'])
        self.assertEqual(
            empty_human.stdout.splitlines(),
            self.expected_human_lines([], self.auth_a))
        self.assert_state_unchanged()

    def test_unsupported_audit_export_and_export_flags_rejected_no_requests(self):
        target = self.case_out / 'a183-should-not-exist.csv'
        # Unsupported audit EXPORT flags (audit has no file/format/sort export
        # option; A169 covered action/actor/site/filter filters).
        for flags, flag in (
                (('-o', str(target), '--json'), '-o'),
                (('--output', str(target), '--json'), '--output'),
                (('--format', 'csv', '--json'), '--format'),
                (('--delimiter', ',', '--json'), '--delimiter'),
                (('--sort', 'id', '--json'), '--sort')):
            with self.subTest(audit_flags=flags):
                self.paths.clear()
                result = self.run_cli(self.session_paths['a'], 'audit', *flags)
                self.assert_error_clean(
                    result, contains=flag, foreign=self.foreign_b + self.foreign_c)
                self.assertEqual(self.paths, [])
                self.assertFalse(target.exists())
                self.assertEqual(list(self.case_out.iterdir()), [])
                self.assert_state_unchanged()

        self.paths.clear()
        human = self.run_cli(self.session_paths['a'], 'audit', '-o', str(target))
        self.assertEqual(human.returncode, 2)
        self.assertEqual(human.stdout, '')
        self.assert_clean(human.stdout + human.stderr, self.foreign_b + self.foreign_c)
        self.assertIn('usage:', human.stderr)
        self.assertIn('error:', human.stderr)
        self.assertIn('-o', human.stderr)
        self.assertEqual(self.paths, [])
        self.assertFalse(target.exists())
        self.assertEqual(list(self.case_out.iterdir()), [])

        # Unsupported export flags (export supports only --site and -o/--output).
        for flags, flag in (
                (('--limit', '1', '--json'), '--limit'),
                (('--offset', '0', '--json'), '--offset'),
                (('--sort', 'site_id', '--json'), '--sort'),
                (('--format', 'json', '--json'), '--format'),
                (('--filter', f'site={SITE_A}', '--json'), '--filter')):
            with self.subTest(export_flags=flags):
                self.paths.clear()
                result = self.run_cli(self.session_paths['a'], 'export', *flags)
                self.assert_error_clean(
                    result, contains=flag, foreign=self.foreign_b + self.foreign_c)
                self.assertEqual(self.paths, [])
                self.assertFalse(target.exists())
                self.assertEqual(list(self.case_out.iterdir()), [])
                self.assert_state_unchanged()

        self.paths.clear()
        human_export = self.run_cli(
            self.session_paths['a'], 'export', '--limit', '1', '-o', str(target))
        self.assertEqual(human_export.returncode, 2)
        self.assertEqual(human_export.stdout, '')
        self.assert_clean(human_export.stdout + human_export.stderr,
                          self.foreign_b + self.foreign_c)
        self.assertIn('usage:', human_export.stderr)
        self.assertIn('error:', human_export.stderr)
        self.assertIn('--limit', human_export.stderr)
        self.assertEqual(self.paths, [])
        self.assertFalse(target.exists())
        self.assertEqual(list(self.case_out.iterdir()), [])
        self.assert_state_unchanged()

    def test_cli_export_tenant_scoping_and_empty_tenant_honesty(self):
        # A and B all-sites CSV exports contain only their own one reading.
        for label, own_site, own_tenant, foreign in (
                ('a', SITE_A, self.tenant_a, self.foreign_b + self.foreign_c),
                ('b', SITE_B, self.tenant_b, self.foreign_a + self.foreign_c)):
            with self.subTest(tenant=label):
                self.paths.clear()
                result = self.run_cli(self.session_paths[label], 'export', '--json')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assert_clean(result.stdout + result.stderr, foreign)
                self.assertEqual(self.paths, ['/api/pilot/export.csv'])
                meta = json.loads(result.stdout)
                self.assertEqual(meta['site_id'], None)
                self.assertEqual(meta['filename'], 'atlasiq-all-sites-readings.csv')
                self.assertEqual(meta['row_count'], 1)
                self.assertEqual(meta['bytes'], len(meta['csv'].encode('utf-8')))
                lines = meta['csv'].splitlines()
                self.assertEqual(len(lines), 2)
                self.assertTrue(lines[0].startswith('site_id,measured_at,'))
                self.assertIn(own_site, lines[1])
                for marker in foreign:
                    self.assertNotIn(marker, result.stdout)
                self.assertTrue(own_site in lines[1])
                self.assertEqual(meta['content_type'], 'text/csv; charset=utf-8')
        # Empty tenant C: all-sites export is generic 404 exit5 with no file or
        # partial output; existing target stays unchanged; human/JSON clean.
        self.paths.clear()
        empty_json = self.run_cli(
            self.session_paths['c'], 'export', '-o', str(self.case_out / 'no.csv'), '--json')
        self.assertEqual(empty_json.returncode, 5, empty_json.stderr)
        self.assertEqual(empty_json.stdout, '')
        self.assert_clean(empty_json.stdout + empty_json.stderr,
                          self.foreign_a + self.foreign_b)
        self.assertEqual(self.paths, ['/api/pilot/export.csv'])
        error = json.loads(empty_json.stderr)
        self.assertEqual(set(error), {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(error['exit_code'], 5)
        self.assertEqual(error['status'], 404)
        self.assertEqual(error['error'], 'No ingested readings found for export')
        self.assertRegex(error['request_id'], REQUEST_ID)
        self.assertFalse((self.case_out / 'no.csv').exists())
        self.assertEqual(list(self.case_out.iterdir()), [])

        existing = self.case_out / 'existing.csv'
        original = b'preserve-existing-on-empty-export\n'
        existing.write_bytes(original)
        self.paths.clear()
        empty_human = self.run_cli(
            self.session_paths['c'], 'export', '-o', str(existing))
        self.assertEqual(empty_human.returncode, 5, empty_human.stderr)
        self.assertEqual(empty_human.stdout, '')
        self.assert_clean(empty_human.stdout + empty_human.stderr,
                          self.foreign_a + self.foreign_b)
        self.assertEqual(self.paths, ['/api/pilot/export.csv'])
        self.assertEqual(empty_human.stderr,
                         'error: No ingested readings found for export\n')
        self.assertEqual(existing.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.case_out.iterdir()),
                         ['existing.csv'])
        # Successful own-tenant exports append data_export_all audit rows by
        # existing policy; empty-tenant 404 exports add none and session stays
        # untouched. Check the exact added rows are only A/B export actions.
        self.assert_session_unchanged()
        current = self.capture_state()
        added_a = current['items_a'][:len(current['items_a']) - len(self.initial_state['items_a'])]
        added_b = current['items_b'][:len(current['items_b']) - len(self.initial_state['items_b'])]
        self.assertEqual(len(added_a), 1)
        self.assertEqual(len(added_b), 1)
        self.assertEqual([row['action'] for row in added_a], ['data_export_all'])
        self.assertEqual([row['action'] for row in added_b], ['data_export_all'])
        self.assertEqual(current['items_c'], self.initial_state['items_c'])


if __name__ == '__main__':
    unittest.main()

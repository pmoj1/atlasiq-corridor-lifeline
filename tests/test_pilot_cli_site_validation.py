"""A178 focused proof: pilot CLI site create/update validation and tenant honesty.

Audit first — existing coverage cited (not duplicated): pilot has **no separate
site create/update/rename/archive API or CLI command**; sites are implicit
`site_id` values validated on reading ingestion. CLI `scripts/atlasiq:870`
defines `command('sites', 'List own-tenant sites with ingested readings')`
with only global `--json` (no subcommands/site-id option); `cmd_sites`
`:503-509` only GETs `/api/pilot/sites`. Site-creating writes are
`cmd_readings_add` `:639-674` (POST `/api/pilot/readings` with `--site-id`
required parser arg `:895`; dry-run locally prints payload `:651-663` without
server validation) and `cmd_import` `:713-742` (POST
`/api/pilot/readings/import` raw CSV; dry-run `_summarise_csv` `:694-710` is
summary only). CLI HTTP errors map server 422 to exit 5 (`:211-218`), retain
generic `errors`/`row_errors`/`request_id` details (`:223-232`) and print JSON
stderr or human error/detail lines (`emit_error` `:354-368`). Backend
validation: `corridor_lifeline/fuel_ingestion.py:110-143` `validate_reading`
(rule `:115-120`: missing/whitespace site_id, >128 chars, formula prefixes
`=+-@'`, control chars; static messages without raw echo), `parse_csv`
`:300-362`; manual handler `mining_server.py:673-700` and CSV import
`:702-745` reject atomically with bounded `reading_rejected`/
`csv_import_rejected` audit entries. Existing HTTP proofs: A172
`tests/test_pilot_site_validation_honesty.py:168-271` invalid site fields on
manual/mixed CSV, `:273-386` padded canonical site/spoof/tenant separation,
`:388-474` foreign/own/missing PUT/PATCH generic 501 no side effects; A91
`tests/test_pilot_site_lifecycle.py:108-148` site create/update/rename/archive
API absent (404/501 generic, no side effects), `:150-245` invalid site IDs on
HTTP manual/mixed CSV atomic. Existing CLI proofs: A89
`tests/test_pilot_cli_export_errors.py:325-368` import local file errors/
malformed CSV dry-run, `:370-414` readings add invalid measured_at/non-numeric
fields clean generic exit5 no side effects (site_id was valid); A62
`tests/test_pilot_cli_error_paths.py:325-405` malformed CSV import invalid
fuel-level row errors/atomic/no raw site echo (site_id valid); A136
`tests/test_pilot_cli_output_contract.py:198-245` invalid readings add
generic exit5/no scripts echo; A131
`tests/test_pilot_cli_config_errors.py:164-210` missing/unknown args exit2;
A101/A154/A166/A169/A174 CLI command/pagination proofs; A84/A125 output/auth.

Uncovered CLI gaps closed here: (1) no CLI proof that nonexistent site
create/update/rename/archive commands/options fail cleanly exit2 before any
request and that missing `--site-id` on readings add is rejected locally;
(2) no CLI proof that invalid/missing site_id values through real
`readings add`/mixed CSV `import` produce honest exit5 422 errors
(`Reading validation failed`/`CSV contains row errors; no rows imported`),
exact `errors`/`row_errors`, no raw invalid site/formula/control echo, no
secrets/stack/foreign leak, and no partial site/reading creation (valid CSV
row and existing tenant A/B data unchanged, bounded rejection audits only);
(3) no CLI-level tenant-scoping proof around rejected site writes (tenant B
data/sessions unchanged; A/B own site lists remain isolated). No production/
CLI/backend defect was found; tests-only proof in synthetic temp
SQLite/loopback, no frontend/UI, no real data/deployment/DNS/secrets/spend/
signups/provider calls/package installs/buyer contact.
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

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'w' * 32
EMAIL_A = 'a178-alpha@example.invalid'
EMAIL_B = 'a178-beta@example.invalid'
PASSWORD_A = 'correct-horse-A178-alpha'
PASSWORD_B = 'correct-horse-A178-beta'
SITE_A = 'a178-existing-site'
SITE_B = 'a178-beta-site'
CSV_HEADER = ','.join(TEMPLATE_HEADER)
VALIDATION_MESSAGE = ('site_id must be at most 128 characters without '
                      'formula prefixes or control characters')
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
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


def csv_row(site_id, measured_at):
    return f'{site_id},{measured_at},500000,180000,4200,50000,,,no'


class PilotCliSiteValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a178-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home = cls.root / 'home'
        cls.sessions = cls.root / 'sessions'
        cls.data_dir.mkdir(mode=0o700)
        cls.home.mkdir(mode=0o700)
        cls.sessions.mkdir(mode=0o700)
        cls.service = MiningService(
            str(cls.data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A178 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A178 Synthetic Beta')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, [reading(SITE_A, 185000)],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, [reading(SITE_B, 222000)],
            actor=EMAIL_B, source='manual')
        cls.reading_id_a = stored_a[0]['reading']['id']
        cls.reading_id_b = stored_b[0]['reading']['id']

        cls.paths = []
        base_handler = cls.service.handler()

        class RecordingHandler(base_handler):
            def do_GET(self):
                cls.paths.append(self.path)
                return super().do_GET()

            def do_POST(self):
                cls.paths.append(self.path)
                return super().do_POST()

        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), RecordingHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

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
        for secret in (PASSWORD_A, PASSWORD_B, self.tokens['a'],
                       self.tokens['b'], self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf',
                       *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    @classmethod
    def foreign_b(cls):
        return (cls.tenant_b, EMAIL_B, SITE_B, cls.reading_id_b)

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

    def add_invalid_site(self, site_id, *, human=False):
        args = [
            'readings', 'add',
            '--site-id=' + site_id,
            '--measured-at', '2024-01-02T06:00:00+00:00',
            '--tank-capacity-l', '500000',
            '--fuel-level-l', '180000',
            '--burn-lph', '4200',
            '--reserve-l', '50000',
        ]
        if not human:
            args.append('--json')
        return self.run_cli('a', *args)

    def test_cli_has_no_site_create_update_commands_and_rejects_unknown_site_actions(self):
        before = self.snapshots()
        for action in ('create', 'update', 'rename', 'archive'):
            with self.subTest(action=action):
                self.paths.clear()
                result = self.run_cli(
                    'a', 'sites', action, '--site-id', 'new-site', '--json')
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_b())
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertIn(action, error['error'])
                self.assertEqual(self.paths, [])
                self.assertEqual(self.snapshots(), before)
                self.assert_sessions_unchanged()

        self.paths.clear()
        human = self.run_cli('a', 'sites', 'create', '--site-id', 'new-site')
        self.assertEqual(human.returncode, 2)
        self.assertEqual(human.stdout, '')
        self.assert_clean(human.stdout + human.stderr, *self.foreign_b())
        self.assertIn('usage:', human.stderr)
        self.assertIn('error:', human.stderr)
        self.assertIn('create', human.stderr)
        self.assertEqual(self.paths, [])
        self.assertEqual(self.snapshots(), before)

        # Missing required --site-id on readings add fails locally before any
        # request; no partial site/reading/audit write.
        base_args = [
            'readings', 'add',
            '--measured-at', '2024-01-02T06:00:00+00:00',
            '--tank-capacity-l', '500000',
            '--fuel-level-l', '180000',
            '--burn-lph', '4200',
            '--reserve-l', '50000',
        ]
        self.paths.clear()
        missing = self.run_cli('a', *base_args, '--json')
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(missing.stdout, '')
        self.assert_clean(missing.stdout + missing.stderr, *self.foreign_b())
        error = json.loads(missing.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertIn('--site-id', error['error'])
        self.assertIn('required', error['error'])
        self.assertEqual(self.paths, [])
        self.assertEqual(self.snapshots(), before)
        self.assert_sessions_unchanged()

        self.paths.clear()
        missing_human = self.run_cli('a', *base_args)
        self.assertEqual(missing_human.returncode, 2)
        self.assertEqual(missing_human.stdout, '')
        self.assert_clean(missing_human.stdout + missing_human.stderr,
                          *self.foreign_b())
        self.assertIn('usage:', missing_human.stderr)
        self.assertIn('error:', missing_human.stderr)
        self.assertIn('--site-id', missing_human.stderr)
        self.assertEqual(self.paths, [])
        self.assertEqual(self.snapshots(), before)

    def test_cli_readings_add_invalid_site_ids_rejected_422_atomically_no_leak(self):
        before = self.snapshots()
        invalid_cases = (
            ('empty', '', ['site_id is missing']),
            ('spaces', '   ', ['site_id is missing']),
            ('oversized', 's' * 129, [VALIDATION_MESSAGE]),
            ('formula', '=SUM(A1)', [VALIDATION_MESSAGE]),
            ('minus_formula', '-cmd', [VALIDATION_MESSAGE]),
            ('at_formula', '@cmd', [VALIDATION_MESSAGE]),
            ('control', 'site\x7fdelete', [VALIDATION_MESSAGE]),
        )
        for label, bad_site, expected_errors in invalid_cases:
            with self.subTest(case=label):
                self.paths.clear()
                result = self.add_invalid_site(bad_site)
                self.assertEqual(result.returncode, 5,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.paths[-1], '/api/pilot/readings')
                self.assertFalse(any(p.startswith('/api/pilot/sites')
                                     for p in self.paths))
                extra = () if not bad_site.strip() else (bad_site,)
                self.assert_clean(result.stdout + result.stderr,
                                  *extra, *self.foreign_b())
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {
                    'error', 'exit_code', 'status', 'errors', 'request_id'})
                self.assertEqual(error['exit_code'], 5)
                self.assertEqual(error['status'], 422)
                self.assertEqual(error['error'], 'Reading validation failed')
                self.assertEqual(error['errors'], expected_errors)
                self.assertRegex(error['request_id'], REQUEST_ID_RE)
                if bad_site:
                    self.assertNotIn(bad_site, json.dumps(error))
                # No reading/site partial create; only bounded rejection audit.
                after = self.snapshots()
                self.assertEqual(after['readings_a'], before['readings_a'])
                self.assertEqual(after['sites_a'], before['sites_a'])
                self.assertEqual(after['readings_b'], before['readings_b'])
                self.assertEqual(after['sites_b'], before['sites_b'])
                self.assertEqual(after['audit_b'], before['audit_b'])
                self.assertEqual(after['auth_a'], before['auth_a'])
                self.assertEqual(after['auth_b'], before['auth_b'])
                self.assertEqual(
                    [item['site_id'] for item in after['sites_a']], [SITE_A])
                self.assertEqual(
                    [item['site_id'] for item in after['sites_b']], [SITE_B])
                self.assert_sessions_unchanged()

        # Human mode: exact first error line + detail line, no raw invalid site.
        self.paths.clear()
        human = self.add_invalid_site('=SUM(A1)', human=True)
        self.assertEqual(human.returncode, 5)
        self.assertEqual(human.stdout, '')
        self.assert_clean(human.stdout + human.stderr,
                          '=SUM(A1)', *self.foreign_b())
        self.assertEqual(human.stderr.splitlines(), [
            'error: Reading validation failed', f'- {VALIDATION_MESSAGE}'])
        self.assertEqual(self.paths[-1], '/api/pilot/readings')

        # Only bounded reading_rejected audit rows were added on tenant A; no
        # raw bad site/secret appears in audit rows or persisted SQLite bytes.
        after = self.snapshots()
        self.assertEqual(after['readings_a'], before['readings_a'])
        self.assertEqual(after['sites_a'], before['sites_a'])
        self.assertEqual(after['readings_b'], before['readings_b'])
        self.assertEqual(after['sites_b'], before['sites_b'])
        self.assertEqual(after['audit_b'], before['audit_b'])
        new_audit = after['audit_a'][:len(after['audit_a']) - len(before['audit_a'])]
        self.assertEqual(len(new_audit), len(invalid_cases) + 1)
        self.assertEqual({item['action'] for item in new_audit},
                         {'reading_rejected'})
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            and item['entity_id'] is None
                            and set(item['detail']) <= {'reason', 'count'}
                            for item in new_audit))
        for marker in ('=SUM(A1)', '-cmd', '@cmd', 'site\x7fdelete', 's' * 129):
            self.assertNotIn(marker, json.dumps(new_audit))
        raw_pilot = (self.data_dir / 'pilot.sqlite3').read_bytes()
        for marker in (b'=SUM(A1)', b'-cmd', b'@cmd', b'site\x7fdelete',
                       b's' * 129):
            self.assertNotIn(marker, raw_pilot)
        self.assertEqual(
            [item['site_id'] for item in after['sites_a']], [SITE_A])
        self.assert_sessions_unchanged()

    def test_cli_import_mixed_site_rows_atomic_no_partial_create_tenant_scoped(self):
        before = self.snapshots()
        import_file = self.root / 'a178-mixed-site-import.csv'
        rows = [
            CSV_HEADER,
            csv_row('a178-csv-valid', '2024-01-02T06:00:00+00:00'),
            csv_row('', '2024-01-02T06:01:00+00:00'),
            csv_row('s' * 129, '2024-01-02T06:02:00+00:00'),
            csv_row('=SUM(A1)', '2024-01-02T06:03:00+00:00'),
            csv_row('site\x7fdelete', '2024-01-02T06:04:00+00:00'),
        ]
        import_file.write_text('\n'.join(rows) + '\n', encoding='utf-8')

        self.paths.clear()
        result = self.run_cli('a', 'import', str(import_file), '--json')
        self.assertEqual(result.returncode, 5,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assertEqual(self.paths[-1], '/api/pilot/readings/import')
        self.assertFalse(any(p.startswith('/api/pilot/sites')
                             for p in self.paths))
        self.assert_clean(result.stdout + result.stderr,
                          'a178-csv-valid', '=SUM(A1)', 'site\x7fdelete',
                          *self.foreign_b())
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {
            'error', 'exit_code', 'status', 'row_errors', 'request_id'})
        self.assertEqual(error['exit_code'], 5)
        self.assertEqual(error['status'], 422)
        self.assertEqual(error['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(error['row_errors'], [
            {'row': 3, 'errors': ['site_id is missing']},
            {'row': 4, 'errors': [VALIDATION_MESSAGE]},
            {'row': 5, 'errors': [VALIDATION_MESSAGE]},
            {'row': 6, 'errors': [VALIDATION_MESSAGE]},
        ])
        self.assertRegex(error['request_id'], REQUEST_ID_RE)
        self.assertNotIn('a178-csv-valid', json.dumps(error))
        self.assertNotIn('=SUM(A1)', json.dumps(error))

        # Atomic whole-file rejection: even valid row 2 was not stored and no
        # new site/reading/foreign-tenant data changed.
        after_json = self.snapshots()
        self.assertEqual(after_json['readings_a'], before['readings_a'])
        self.assertEqual(after_json['sites_a'], before['sites_a'])
        self.assertEqual(after_json['readings_b'], before['readings_b'])
        self.assertEqual(after_json['sites_b'], before['sites_b'])
        self.assertEqual(after_json['audit_b'], before['audit_b'])
        self.assertEqual(after_json['auth_a'], before['auth_a'])
        self.assertEqual(after_json['auth_b'], before['auth_b'])
        self.assertEqual(
            [item['site_id'] for item in after_json['sites_a']], [SITE_A])
        self.assertEqual(
            [item['site_id'] for item in after_json['sites_b']], [SITE_B])

        # Human mode reports each row error plainly, no raw site/secret/stack.
        self.paths.clear()
        human = self.run_cli('a', 'import', str(import_file))
        self.assertEqual(human.returncode, 5)
        self.assertEqual(human.stdout, '')
        self.assertEqual(self.paths[-1], '/api/pilot/readings/import')
        self.assert_clean(human.stdout + human.stderr,
                          'a178-csv-valid', '=SUM(A1)', 'site\x7fdelete',
                          *self.foreign_b())
        self.assertEqual(human.stderr.splitlines(), [
            'error: CSV contains row errors; no rows imported',
            '- Row 3: site_id is missing',
            f'- Row 4: {VALIDATION_MESSAGE}',
            f'- Row 5: {VALIDATION_MESSAGE}',
            f'- Row 6: {VALIDATION_MESSAGE}',
        ])

        after_human = self.snapshots()
        self.assertEqual(after_human['readings_a'], before['readings_a'])
        self.assertEqual(after_human['sites_a'], before['sites_a'])
        self.assertEqual(after_human['readings_b'], before['readings_b'])
        self.assertEqual(after_human['sites_b'], before['sites_b'])
        self.assertEqual(after_human['audit_b'], before['audit_b'])
        self.assertEqual(after_human['auth_a'], before['auth_a'])
        self.assertEqual(after_human['auth_b'], before['auth_b'])
        new_audit = after_human['audit_a'][:len(after_human['audit_a'])
                                            - len(before['audit_a'])]
        self.assertEqual(len(new_audit), 2)
        self.assertEqual([item['action'] for item in new_audit],
                         ['csv_import_rejected', 'csv_import_rejected'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            and item['entity_id'] is None
                            and item['detail'] == {'reason': 'row_errors',
                                                   'count': 4}
                            for item in new_audit))
        raw_pilot = (self.data_dir / 'pilot.sqlite3').read_bytes()
        for marker in (b'a178-csv-valid', b'=SUM(A1)', b'site\x7fdelete',
                       b's' * 129):
            self.assertNotIn(marker, raw_pilot)

        # CLI tenant scoping remains isolated after failed writes: own sorted
        # site lists only, no foreign sites/tenant/email/reading ids.
        self.paths.clear()
        a_sites = self.run_cli('a', 'sites', '--json')
        self.assertEqual(a_sites.returncode, 0, a_sites.stderr)
        self.assertEqual(a_sites.stderr, '')
        self.assert_clean(a_sites.stdout + a_sites.stderr, *self.foreign_b())
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        self.assertEqual(json.loads(a_sites.stdout.strip()), {
            'items': after_human['sites_a'], 'count': 1})
        self.assertEqual(
            [item['site_id'] for item in json.loads(a_sites.stdout)['items']],
            [SITE_A])

        self.paths.clear()
        b_sites = self.run_cli('b', 'sites', '--json')
        self.assertEqual(b_sites.returncode, 0, b_sites.stderr)
        self.assertEqual(b_sites.stderr, '')
        self.assert_clean(b_sites.stdout + b_sites.stderr,
                          SITE_A, self.tenant_a, EMAIL_A, self.reading_id_a)
        self.assertEqual(self.paths, ['/api/pilot/sites'])
        self.assertEqual(json.loads(b_sites.stdout.strip()), {
            'items': after_human['sites_b'], 'count': 1})
        self.assertEqual(
            [item['site_id'] for item in json.loads(b_sites.stdout)['items']],
            [SITE_B])
        self.assert_sessions_unchanged()


if __name__ == '__main__':
    unittest.main()

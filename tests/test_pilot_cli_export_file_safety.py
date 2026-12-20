"""A148 focused proof: pilot CLI export-to-file safety.

Audit first: existing tests already cover much of CLI export —
`tests/test_pilot_cli_export_errors.py:200-291` (JSON write errors:
nonexistent parent, directory target, parent-is-file, forced RLIMIT_FSIZE
partial write to new/existing target, existing preserved on failure, no
`.atlasiq-export-*` temp leftovers, readings unchanged), `:292-324`
(unknown-site export exit 5 no output/existing untouched), `:416-477` backup
CLI target path errors; `tests/test_atlasiq_cli.py:485-518` fake-server export
`-o`/`--json` success metadata and CSV content; `tests/test_pilot_integration_cli_load.py:362-388`
real-server export `-o` success + CSV DictReader rows + no password/session
token in stdout; `tests/test_pilot_cli_session_file_safety.py:116-261` session
file 0600/atomic/failure safety; `tests/test_pilot_export_roundtrip_isolation.py`
(A145, API-level export round-trip/isolation; untouched). Code truth
`scripts/atlasiq:737-787` cmd_export writes `-o` via same-dir
`.atlasiq-export-*.tmp`, flush/fsync, `os.replace`, unlink on OSError, generic
`Cannot write export to <operator path>: ...` exit 1; no `-o` streams CSV or
puts CSV in JSON metadata.

Uncovered CLI gaps: (1) success export writes ONLY the requested path (no
stray temp/default files; human and JSON modes; session file unchanged) and
all-locations/all-sites CSV/JSON round-trips valid header/rows; (2) successful
overwrite of an existing file is safe/atomic (old content/path replaced with
complete valid CSV at 0600, no temp) and symlink path replaces only the link
without overwriting its target; (3) exported file + stdout/stderr contain no
session token/password/CSRF/cookie secret; (4) human-mode unwritable path
clean generic one-line stderr exit 1 (A89 covered JSON only).

Synthetic local temp SQLite/loopback server only; no real data, deployment,
DNS, secrets, provider calls, package installs, buyer contact or spending.
"""
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'k' * 32
EMAIL = 'a148-synthetic@example.invalid'
PASSWORD = 'correct-horse-A148-synthetic'
SITE_A = 'a148-alpha-site'
SITE_B = 'a148-beta-site'
HEADER = ['site_id', 'measured_at', 'tank_capacity_l', 'fuel_level_l',
          'burn_lph', 'reserve_l', 'next_delivery_at', 'next_delivery_l',
          'delivery_confirmed']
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


def parse_csv_bytes(raw):
    text = raw.decode('utf-8-sig') if isinstance(raw, (bytes, bytearray)) else raw
    reader = csv.DictReader(io.StringIO(text, newline=''))
    rows = list(reader)
    return reader.fieldnames, rows


class PilotCliExportFileSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server_tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a148-srv-')
        cls.service = MiningService(
            str(Path(cls.server_tmp.name) / 'data'), TOKEN,
            pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant = cls.service.auth.create_tenant('A148 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')
        stored = cls.service.pilot_store.insert_readings(
            cls.tenant, [
                reading(SITE_A, '2024-01-01T00:00:00+00:00', 185000),
                reading(SITE_A, '2024-01-01T00:01:00+00:00', 184000),
                reading(SITE_B, '2024-01-01T00:02:00+00:00', 220000),
            ], actor=EMAIL, source='manual')
        cls.seed_ids = [item['reading']['id'] for item in stored]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.server_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a148-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.work = self.root / 'work'
        self.session_path = self.root / 'private' / 'session.json'
        self.home.mkdir(mode=0o700)
        self.work.mkdir(mode=0o700)
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }
        login = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), 'login', '--email', EMAIL,
             '--password-stdin', '--json'],
            input=PASSWORD + '\n', text=True, capture_output=True,
            env=self.env, cwd=str(self.work), timeout=45)
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertEqual(login.stderr, '')
        self.assertNotIn(PASSWORD, login.stdout + login.stderr)
        self.assertTrue(self.session_path.is_file())
        self.assertEqual(stat.S_IMODE(self.session_path.stat().st_mode), 0o600)
        session_data = json.loads(self.session_path.read_text(encoding='utf-8'))
        self.session_token = session_data['session_cookie']
        self.session_bytes = self.session_path.read_bytes()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True, env=self.env,
            cwd=str(self.work), timeout=45)

    def assert_clean(self, text, *extra):
        secrets = (PASSWORD, self.session_token, self.service.csrf,
                   'atlasiq_pilot_session', 'session_cookie', 'csrf', *extra)
        for secret in secrets:
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_session_and_server_unchanged(self):
        self.assertEqual(self.session_path.read_bytes(), self.session_bytes)
        self.assertEqual(self.session_path.stat().st_mode & 0o777, 0o600)
        rows = self.service.pilot_store.list_readings(
            self.tenant, limit=500, offset=0)
        self.assertEqual({row['id'] for row in rows}, set(self.seed_ids))
        self.assertEqual(len(rows), 3)

    def test_export_writes_only_requested_path_valid_csv_json_no_secrets(self):
        out_dir = self.root / 'exports'
        out_dir.mkdir(mode=0o700)
        target = out_dir / 'site-a.csv'

        result = self.run_cli(
            'export', '--site', SITE_A, '-o', str(target), '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_clean(result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip())
        self.assertEqual(set(payload), {
            'site_id', 'filename', 'content_type', 'bytes', 'sha256',
            'row_count', 'output'})
        self.assertNotIn('csv', payload)
        self.assertEqual(payload['site_id'], SITE_A)
        self.assertEqual(payload['filename'],
                         f'atlasiq-{SITE_A}-readings.csv')
        self.assertEqual(payload['output'], str(target))
        raw = target.read_bytes()
        self.assertEqual(payload['bytes'], len(raw))
        self.assertEqual(payload['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(payload['row_count'], 2)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        fieldnames, rows = parse_csv_bytes(raw)
        self.assertEqual(fieldnames, HEADER)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['site_id'] == SITE_A for row in rows))
        self.assertEqual({float(row['fuel_level_l']) for row in rows},
                         {185000.0, 184000.0})
        self.assertEqual({row['measured_at'] for row in rows},
                         {'2024-01-01T00:00:00+00:00',
                          '2024-01-01T00:01:00+00:00'})
        self.assert_clean(raw.decode('utf-8-sig'))
        # Only the requested path was created; no stray/temp/default files.
        self.assertEqual([path.name for path in out_dir.iterdir()],
                         [target.name])
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_session_and_server_unchanged()

        # All-sites export without -o: pure JSON metadata + valid CSV, no file.
        all_export = self.run_cli('export', '--json')
        self.assertEqual(all_export.returncode, 0, all_export.stderr)
        self.assertEqual(all_export.stderr, '')
        self.assert_clean(all_export.stdout + all_export.stderr)
        all_payload = json.loads(all_export.stdout.strip())
        self.assertEqual(all_payload['site_id'], None)
        self.assertEqual(all_payload['filename'],
                         'atlasiq-all-sites-readings.csv')
        self.assertEqual(all_payload['row_count'], 3)
        self.assertNotIn('output', all_payload)
        self.assertIn('csv', all_payload)
        fieldnames, rows = parse_csv_bytes(all_payload['csv'])
        self.assertEqual(fieldnames, HEADER)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row['site_id'] for row in rows}, {SITE_A, SITE_B})
        self.assertEqual(list(out_dir.iterdir()), [target])
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_session_and_server_unchanged()

        # Human mode success writes only requested file and prints stdout line.
        human_target = out_dir / 'human.csv'
        human = self.run_cli('export', '--site', SITE_A, '-o', str(human_target))
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assert_clean(human.stdout + human.stderr)
        self.assertTrue(human.stdout.startswith('Wrote '))
        self.assertIn(str(human_target), human.stdout)
        fieldnames, rows = parse_csv_bytes(human_target.read_bytes())
        self.assertEqual(fieldnames, HEADER)
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(path.name for path in out_dir.iterdir()),
                         {target.name, human_target.name})
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_session_and_server_unchanged()

    def test_export_safely_overwrites_existing_file_and_symlink_path(self):
        out_dir = self.root / 'exports'
        out_dir.mkdir(mode=0o700)
        existing = out_dir / 'existing.csv'
        old_content = (b'OLD-CONTENT-' + b'X' * 4096 + b'\n')
        existing.write_bytes(old_content)
        existing.chmod(0o644)

        result = self.run_cli(
            'export', '--site', SITE_A, '-o', str(existing), '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_clean(result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip())
        self.assertEqual(payload['output'], str(existing))
        self.assertEqual(payload['row_count'], 2)
        new_content = existing.read_bytes()
        self.assertNotIn(b'OLD-CONTENT', new_content)
        self.assertEqual(payload['bytes'], len(new_content))
        self.assertEqual(payload['sha256'], hashlib.sha256(new_content).hexdigest())
        self.assertEqual(stat.S_IMODE(existing.stat().st_mode), 0o600)
        fieldnames, rows = parse_csv_bytes(new_content)
        self.assertEqual(fieldnames, HEADER)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['site_id'] == SITE_A for row in rows))
        self.assertEqual([path.name for path in out_dir.iterdir()],
                         [existing.name])
        self.assert_session_and_server_unchanged()

        # Symlink path: atomically replaces only the link, never its target.
        sentinel = out_dir / 'sentinel.csv'
        sentinel_content = b'SENTINEL-TARGET-ORIGINAL\n'
        sentinel.write_bytes(sentinel_content)
        link = out_dir / 'link.csv'
        link.symlink_to(sentinel)
        linked = self.run_cli(
            'export', '--site', SITE_B, '-o', str(link), '--json')
        self.assertEqual(linked.returncode, 0, linked.stderr)
        self.assertEqual(linked.stderr, '')
        self.assert_clean(linked.stdout + linked.stderr)
        linked_payload = json.loads(linked.stdout.strip())
        self.assertEqual(linked_payload['output'], str(link))
        self.assertEqual(linked_payload['row_count'], 1)
        self.assertEqual(sentinel.read_bytes(), sentinel_content)
        self.assertTrue(sentinel.is_file())
        self.assertFalse(link.is_symlink())
        fieldnames, rows = parse_csv_bytes(link.read_bytes())
        self.assertEqual(fieldnames, HEADER)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['site_id'], SITE_B)
        self.assertEqual(set(path.name for path in out_dir.iterdir()),
                         {existing.name, sentinel.name, link.name})
        self.assert_session_and_server_unchanged()

    def test_unwritable_export_path_clean_generic_nonzero_human_and_json(self):
        blocker = self.root / 'blocker-file'
        blocker.write_bytes(b'BLOCKER-ORIGINAL')
        target = blocker / 'export.csv'
        before = blocker.read_bytes()

        result = self.run_cli(
            'export', '--site', SITE_A, '-o', str(target), '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_clean(result.stdout + result.stderr)
        error = json.loads(result.stderr.strip())
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 1)
        self.assertTrue(error['error'].startswith(
            f'Cannot write export to {target}:'))
        self.assertEqual(blocker.read_bytes(), before)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.glob('.atlasiq-export-*')), [])
        self.assert_session_and_server_unchanged()

        # Human mode on an existing directory target: clean one-line stderr exit 1.
        directory_target = self.root / 'as-directory'
        directory_target.mkdir(mode=0o700)
        keep = directory_target / 'keep.txt'
        keep.write_text('keep-me', encoding='utf-8')
        human = self.run_cli(
            'export', '--site', SITE_A, '-o', str(directory_target))
        self.assertEqual(human.returncode, 1, human.stderr)
        self.assertEqual(human.stdout, '')
        self.assert_clean(human.stdout + human.stderr)
        self.assertEqual(len(human.stderr.splitlines()), 1)
        self.assertTrue(human.stderr.startswith(
            f'error: Cannot write export to {directory_target}:'))
        self.assertTrue(directory_target.is_dir())
        self.assertEqual(keep.read_text(encoding='utf-8'), 'keep-me')
        self.assertEqual([path.name for path in directory_target.iterdir()],
                         ['keep.txt'])
        self.assertEqual(list(self.root.glob('.atlasiq-export-*')), [])
        self.assertEqual(list(self.work.iterdir()), [])
        self.assert_session_and_server_unchanged()


if __name__ == '__main__':
    unittest.main()

"""A89 focused proof: pilot CLI export/backup/data-command error paths.

Audit first: existing tests already cover CLI success paths
(`tests/test_atlasiq_cli.py:485-548`), wrong-password/revoked-session/
closed-port and malformed CSV row import atomic rejection
(`tests/test_pilot_cli_error_paths.py:190-410`), expired/invalid session
handling (`tests/test_pilot_cli_auth_errors.py`), runway option flag errors
(`tests/test_pilot_cli_runway_options.py`), and backup/restore corrupt-
snapshot/missing-directory/existing-target cleanup
(`tests/test_pilot_backup_negative.py:71-250`,
`tests/test_pilot_backup_restore_integrity.py:263-305`,
`tests/test_a14_pilot_backup.py:102-188`). Uncovered error paths covered here:

1. `scripts/atlasiq export -o` output write failures (nonexistent parent,
   directory target, parent-is-file, and partial write caused by a file-size
   limit): clean nonzero generic error, no stack/secret echo, no partial or
   truncated output file left, existing target preserved, readings unchanged.
2. Export of a missing/unknown own-tenant site with `-o`: nonzero generic 404
   error, no output file created and existing target untouched.
3. Local import file errors not covered by existing CLI tests: empty CSV,
   >1,000,000-byte CSV, and malformed CSV syntax dry-run: nonzero generic
   errors, no stack/secret echo (including raw malformed content), no readings
   created.
4. `readings add` invalid server input in JSON+human modes: nonzero generic
   validation error, no stack/secret echo, no reading created.
5. `corridor_lifeline.pilot_backup` CLI backup/restore target path failures
   (parent-is-file, existing target, restore target parent-is-file): nonzero
   generic error, no stack/secret echo, no partial/overwritten target, source
   data and valid backup unchanged.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import resource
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
TOKEN = 'e' * 32
EMAIL = 'a89-synthetic@example.invalid'
PASSWORD = 'correct-horse-A89'
SITE_ID = 'synthetic-a89-site'
SECRET_MARKER = 'A89-SECRET-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def hash_tree(directory):
    directory = Path(directory)
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob('*')) if path.is_file()
    }


class PilotCliExportErrorTests(unittest.TestCase):
    """Real loopback pilot server + real CLI subprocesses, synthetic temp only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('A89 Synthetic Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_file = self.sessions / 'a89.json'
        self.cookie = self.login_http()
        self.session_token = self.cookie.split('=', 1)[1]
        self.session_file.write_text(json.dumps({
            'base_url': self.base,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': self.session_token,
            'principal': {'tenant_id': self.tenant, 'email': EMAIL, 'role': 'admin'},
        }), encoding='utf-8')
        self.session_file.chmod(0o600)
        self.add_reading_http()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers
        return resp.status, raw, resp.headers

    def login_http(self):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_reading_http(self):
        now = datetime.now(timezone.utc)
        status, payload, _headers = self.request('/api/pilot/readings', {
            'site_id': SITE_ID,
            'measured_at': now.isoformat(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': (now + timedelta(hours=20)).isoformat(),
            'next_delivery_l': 120000,
            'delivery_confirmed': True,
        }, cookie=self.cookie)
        self.assertEqual(status, 201, payload)

    def reading_count(self):
        status, payload, _headers = self.request(
            '/api/pilot/readings', cookie=self.cookie)
        self.assertEqual(status, 200, payload)
        return payload['count']

    def run_cli(self, *args, input_text=None, preexec_fn=None, session_name='a89.json',
                base_url=None, extra_env=None):
        env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': base_url or self.base,
            'ATLASIQ_SESSION_FILE': str(self.sessions / session_name),
        }
        env.update(extra_env or {})
        # Keep parent-process server structured logs out of test output.
        with contextlib.redirect_stderr(io.StringIO()):
            return subprocess.run(
                [sys.executable, str(CLI_SCRIPT), *args],
                input=input_text, text=True, capture_output=True, env=env,
                cwd=str(ROOT), timeout=45, preexec_fn=preexec_fn)

    def run_backup_cli(self, *args):
        env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*', 'no_proxy': '*',
        }
        with contextlib.redirect_stderr(io.StringIO()) as server_log:
            result = subprocess.run(
                [sys.executable, '-m', 'corridor_lifeline.pilot_backup', *args],
                text=True, capture_output=True, env=env, cwd=str(ROOT), timeout=60)
        return result, server_log.getvalue()

    def assert_no_leak(self, text, *extra):
        for secret in (PASSWORD, self.session_token, self.service.csrf,
                       SECRET_MARKER, *extra):
            self.assertNotIn(secret, text)
        for secret in ('atlasiq_pilot_session', 'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_no_export_temp_leftovers(self, directory):
        directory = Path(directory)
        leftovers = [path.name for path in directory.iterdir()
                     if path.name.startswith('.atlasiq-export-')]
        self.assertEqual(leftovers, [], f'leftover export temp files: {leftovers}')

    def test_export_output_write_errors_clean_generic_no_partial_or_corruption(self):
        before = self.reading_count()
        out_root = self.root / 'exports'
        out_root.mkdir()

        # Nonexistent parent directory.
        missing = out_root / 'missing-parent' / 'export.csv'
        result = self.run_cli('export', '-o', str(missing), '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 1)
        self.assertTrue(error['error'].startswith(f'Cannot write export to {missing}:'))
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())
        self.assert_no_export_temp_leftovers(out_root)

        # Existing directory target.
        directory_target = out_root / 'as-directory'
        directory_target.mkdir()
        keep = directory_target / 'keep.txt'
        keep.write_text('keep-me', encoding='utf-8')
        result = self.run_cli('export', '-o', str(directory_target), '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertTrue(error['error'].startswith(
            f'Cannot write export to {directory_target}:'))
        self.assertTrue(directory_target.is_dir())
        self.assertEqual(keep.read_text(encoding='utf-8'), 'keep-me')
        self.assert_no_export_temp_leftovers(out_root)
        self.assert_no_export_temp_leftovers(directory_target)

        # Parent path is a regular file.
        blocker = out_root / 'parent-file'
        blocker.write_bytes(b'blocker-content')
        under_file = blocker / 'export.csv'
        result = self.run_cli('export', '-o', str(under_file), '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertTrue(error['error'].startswith(
            f'Cannot write export to {under_file}:'))
        self.assertEqual(blocker.read_bytes(), b'blocker-content')
        self.assertFalse(under_file.exists())
        self.assert_no_export_temp_leftovers(out_root)

        # Forced partial write via RLIMIT_FSIZE (simulates full disk / write
        # failure after bytes start): no partial output may be left behind.
        def small_file_limit():
            resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))

        partial_target = out_root / 'partial-new.csv'
        result = self.run_cli(
            'export', '-o', str(partial_target), '--json',
            preexec_fn=small_file_limit)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertTrue(error['error'].startswith(
            f'Cannot write export to {partial_target}:'))
        self.assertFalse(
            partial_target.exists(),
            'failed export left a partial output file at the target path')
        self.assert_no_export_temp_leftovers(out_root)

        # Existing target must remain intact on write failure (no truncation).
        existing_target = out_root / 'existing.csv'
        original = b'operator-original-export-content\n'
        existing_target.write_bytes(original)
        result = self.run_cli(
            'export', '-o', str(existing_target), '--json',
            preexec_fn=small_file_limit)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertTrue(error['error'].startswith(
            f'Cannot write export to {existing_target}:'))
        self.assertEqual(
            existing_target.read_bytes(), original,
            'failed export truncated or corrupted the existing output file')
        self.assert_no_export_temp_leftovers(out_root)
        self.assertEqual(self.reading_count(), before)

    def test_export_unknown_site_clean_error_no_output_or_side_effects(self):
        before = self.reading_count()
        out_root = self.root / 'exports-unknown'
        out_root.mkdir()
        target = out_root / 'unknown.csv'
        result = self.run_cli(
            'export', '--site', 'a89-no-such-site', '-o', str(target), '--json')
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error),
                         {'error', 'exit_code', 'status', 'request_id'})
        self.assertEqual(error['exit_code'], 5)
        self.assertEqual(error['status'], 404)
        self.assertEqual(error['error'], 'No ingested readings found for export')
        self.assertRegex(error['request_id'], r'^[0-9a-f]{32}$')
        self.assertFalse(target.exists())
        self.assert_no_export_temp_leftovers(out_root)

        existing = out_root / 'existing.csv'
        original = b'keep-existing-on-404\n'
        existing.write_bytes(original)
        human = self.run_cli(
            'export', '--site', 'a89-no-such-site', '-o', str(existing))
        self.assertEqual(human.returncode, 5, human.stderr)
        self.assertEqual(human.stdout, '')
        self.assertEqual(human.stderr,
                         'error: No ingested readings found for export\n')
        self.assert_no_leak(human.stdout + human.stderr)
        self.assertEqual(existing.read_bytes(), original)
        self.assertEqual(self.reading_count(), before)

    def test_import_local_file_errors_clean_generic_no_side_effects(self):
        before = self.reading_count()
        files = self.root / 'imports'
        files.mkdir()

        empty = files / 'empty.csv'
        empty.write_bytes(b'')
        result = self.run_cli('import', str(empty), '--dry-run', '--json')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertEqual(error['error'],
                         'CSV must be between 1 and 1,000,000 bytes.')

        oversized = files / 'oversized.csv'
        oversized.write_bytes(b'a' * 1_000_001)
        result = self.run_cli('import', str(oversized), '--json')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertEqual(error['error'],
                         'CSV must be between 1 and 1,000,000 bytes.')

        malformed = files / 'malformed.csv'
        malformed.write_text(
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
            'next_delivery_at,next_delivery_l,delivery_confirmed\n'
            '"unterminated-' + SECRET_MARKER + '\n', encoding='utf-8')
        result = self.run_cli('import', str(malformed), '--dry-run', '--json')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr, SECRET_MARKER)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertTrue(error['error'].startswith('Malformed CSV:'))
        self.assertNotIn(SECRET_MARKER, error['error'])
        self.assertEqual(self.reading_count(), before)

    def test_readings_add_invalid_input_clean_generic_no_side_effects(self):
        before = self.reading_count()
        invalid_args = [
            'readings', 'add', '--json',
            '--site-id', SITE_ID,
            '--measured-at', 'not-a-timestamp-' + SECRET_MARKER,
            '--tank-capacity-l', '500000',
            '--fuel-level-l', '-5',
            '--burn-lph', '0',
            '--reserve-l', '50000',
        ]
        result = self.run_cli(*invalid_args)
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error),
                         {'error', 'exit_code', 'status', 'errors', 'request_id'})
        self.assertEqual(error['exit_code'], 5)
        self.assertEqual(error['status'], 422)
        self.assertEqual(error['error'], 'Reading validation failed')
        self.assertIsInstance(error['errors'], list)
        self.assertTrue(error['errors'])
        self.assertTrue(all(isinstance(item, str) for item in error['errors']))
        self.assertRegex(error['request_id'], r'^[0-9a-f]{32}$')
        self.assertNotIn(SECRET_MARKER, json.dumps(error))
        self.assertEqual(self.reading_count(), before)

        human_args = [
            'readings', 'add',
            '--site-id', SITE_ID,
            '--measured-at', '2026-12-20T06:00:00+08:00',
            '--tank-capacity-l', 'abc',
            '--fuel-level-l', '185000',
            '--burn-lph', '4200',
            '--reserve-l', '50000',
        ]
        human = self.run_cli(*human_args)
        self.assertEqual(human.returncode, 5, human.stderr)
        self.assertEqual(human.stdout, '')
        self.assert_no_leak(human.stdout + human.stderr)
        lines = human.stderr.splitlines()
        self.assertEqual(lines[0], 'error: Reading validation failed')
        self.assertTrue(all(line.startswith('- ') for line in lines[1:]))
        self.assertEqual(self.reading_count(), before)

    def test_backup_cli_target_path_errors_clean_generic_no_partial_or_side_effects(self):
        backup_data = self.root / 'backup-data'
        seeded = MiningService(str(backup_data), TOKEN, auth_iterations=1000)
        seeded.close()
        source_before = hash_tree(backup_data)
        work = self.root / 'backup-errors'
        work.mkdir()

        # Backup target parent is a regular file.
        blocker = work / 'blocker-file'
        blocker.write_bytes(b'blocker')
        blocked_target = blocker / 'backup-snapshot'
        result, _log = self.run_backup_cli(
            'backup', '--data-dir', str(backup_data), '--backup-dir', str(blocked_target))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assert_no_leak(result.stdout + result.stderr)
        self.assertEqual(blocker.read_bytes(), b'blocker')
        self.assertFalse(blocked_target.exists())
        self.assertEqual(hash_tree(backup_data), source_before)

        # Backup target already exists: refuse without touching contents.
        existing = work / 'existing-backup'
        existing.mkdir()
        keep = existing / 'keep.txt'
        keep.write_text('keep-existing', encoding='utf-8')
        result, _log = self.run_backup_cli(
            'backup', '--data-dir', str(backup_data), '--backup-dir', str(existing))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assert_no_leak(result.stdout + result.stderr)
        self.assertEqual(keep.read_text(encoding='utf-8'), 'keep-existing')
        self.assertEqual([path.name for path in existing.iterdir()], ['keep.txt'])
        self.assertEqual(hash_tree(backup_data), source_before)

        # Valid backup, then restore target parent is a regular file.
        valid_backup = work / 'valid-backup'
        result, _log = self.run_backup_cli(
            'backup', '--data-dir', str(backup_data), '--backup-dir', str(valid_backup))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        backup_before = hash_tree(valid_backup)
        restore_blocker = work / 'restore-blocker'
        restore_blocker.write_bytes(b'restore-blocker')
        blocked_restore = restore_blocker / 'restored-data'
        result, _log = self.run_backup_cli(
            'restore', '--backup-dir', str(valid_backup),
            '--target-dir', str(blocked_restore))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assert_no_leak(result.stdout + result.stderr)
        self.assertEqual(restore_blocker.read_bytes(), b'restore-blocker')
        self.assertFalse(blocked_restore.exists())
        self.assertEqual(hash_tree(valid_backup), backup_before)
        self.assertEqual(hash_tree(backup_data), source_before)


if __name__ == '__main__':
    unittest.main()

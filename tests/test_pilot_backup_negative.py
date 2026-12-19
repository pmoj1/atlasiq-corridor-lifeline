"""Negative-path regression tests for the synthetic pilot backup/restore helper."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_backup
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import backup_pilot_data, restore_pilot_data
from corridor_lifeline.sqlite_backup import BackupError, verify_database

REPO_ROOT = Path(__file__).resolve().parents[1]
EMAIL = 'synthetic.backup@example.invalid'
PASSWORD = 'synthetic-backup-password-123'
SITE = 'synthetic-backup-site'


def seed_data(directory):
    service = MiningService(str(directory), '', auth_iterations=1000)
    try:
        tenant = service.auth.create_tenant('Synthetic Backup Operator')
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        service.pilot_store.insert_readings(
            tenant,
            [{'site_id': SITE, 'measured_at': '2000-01-01T00:00:00+00:00',
              'tank_capacity_l': 500000, 'fuel_level_l': 185123,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL, source='manual')
        return tenant
    finally:
        service.close()


def tree_hashes(directory):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(directory).iterdir()) if path.is_file()}


class PilotBackupNegativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'live-data'
        self.data.mkdir()
        self.tenant = seed_data(self.data)
        self.backup = self.root / 'snapshot'
        self.receipt = backup_pilot_data(self.data, self.backup)

    def copy_backup(self, name):
        target = self.root / name
        shutil.copytree(self.backup, target)
        return target

    def read_manifest(self, backup):
        return json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))

    def write_manifest(self, backup, manifest):
        (backup / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')

    def assert_absent(self, path):
        self.assertFalse(path.exists() or path.is_symlink(), path)

    def test_missing_manifest_and_corrupt_or_truncated_manifest_rejected_before_target(self):
        missing = self.copy_backup('missing-manifest')
        (missing / 'manifest.json').unlink()
        target = self.root / 'missing-manifest-target'
        with self.assertRaises(BackupError) as context:
            restore_pilot_data(missing, target)
        self.assertIn('missing', str(context.exception).lower())
        self.assert_absent(target)

        raw = (self.backup / 'manifest.json').read_bytes()
        variants = {
            'truncated-json': raw[: max(1, len(raw) // 2)],
            'invalid-utf8': b'\xff\xfe\x00not-a-manifest',
            'not-an-object': b'[]',
            'empty-file': b'',
        }
        for name, corrupt in variants.items():
            with self.subTest(variant=name):
                backup = self.copy_backup('corrupt-manifest-' + name)
                (backup / 'manifest.json').write_bytes(corrupt)
                target = self.root / ('corrupt-manifest-target-' + name)
                with self.assertRaises(BackupError):
                    restore_pilot_data(backup, target)
                self.assert_absent(target)

    def test_truncated_or_corrupted_snapshot_rejected_even_when_manifest_hash_matches(self):
        cases = {
            'truncated': lambda raw: raw[:100],
            'corrupted': lambda raw: b'not a SQLite database, synthetic corruption',
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                backup = self.copy_backup('corrupt-snapshot-' + name)
                snapshot = backup / 'pilot.sqlite3'
                corrupted = mutate(snapshot.read_bytes())
                snapshot.write_bytes(corrupted)
                manifest = self.read_manifest(backup)
                manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(corrupted).hexdigest()
                manifest['files']['pilot.sqlite3']['size_bytes'] = len(corrupted)
                self.write_manifest(backup, manifest)
                target = self.root / ('corrupt-snapshot-target-' + name)
                with self.assertRaises((BackupError, sqlite3.DatabaseError)):
                    restore_pilot_data(backup, target)
                self.assert_absent(target)

    def test_path_traversal_and_unexpected_manifest_entries_rejected_without_writes(self):
        escaped = self.root / 'escaped.sqlite3'
        absolute = self.root / 'absolute-escaped.sqlite3'
        nested = self.root / 'nested' / 'escaped.sqlite3'
        malicious_names = (
            '../escaped.sqlite3',
            '../../escaped.sqlite3',
            str(absolute),
            'nested/escaped.sqlite3',
        )
        for index, name in enumerate(malicious_names):
            with self.subTest(entry=name):
                backup = self.copy_backup(f'traversal-{index}')
                manifest = self.read_manifest(backup)
                manifest['files'][name] = dict(manifest['files']['auth.sqlite3'])
                self.write_manifest(backup, manifest)
                target = self.root / f'traversal-target-{index}'
                with self.assertRaises(BackupError):
                    restore_pilot_data(backup, target)
                self.assert_absent(target)
                self.assert_absent(escaped)
                self.assert_absent(absolute)
                self.assert_absent(nested)

    def test_wrong_or_missing_data_and_backup_directories_rejected(self):
        missing_data = self.root / 'absent-data-directory'
        backup_target = self.root / 'absent-data-backup'
        with self.assertRaises(ValueError):
            backup_pilot_data(missing_data, backup_target)
        self.assert_absent(backup_target)
        self.assert_absent(missing_data)

        file_data = self.root / 'data-is-a-file'
        file_data.write_text('synthetic not-a-directory', encoding='utf-8')
        backup_target = self.root / 'file-data-backup'
        with self.assertRaises(ValueError):
            backup_pilot_data(file_data, backup_target)
        self.assert_absent(backup_target)

        corrupt_data = self.root / 'corrupt-source-data'
        corrupt_data.mkdir()
        (corrupt_data / 'auth.sqlite3').write_bytes(b'synthetic corrupt auth')
        (corrupt_data / 'pilot.sqlite3').write_bytes(b'synthetic corrupt pilot')
        backup_target = self.root / 'corrupt-source-backup'
        with self.assertRaises((sqlite3.DatabaseError, BackupError)):
            backup_pilot_data(corrupt_data, backup_target)
        self.assert_absent(backup_target)

        missing_backup = self.root / 'absent-backup-directory'
        restore_target = self.root / 'absent-backup-restore'
        with self.assertRaises(ValueError):
            restore_pilot_data(missing_backup, restore_target)
        self.assert_absent(restore_target)
        self.assert_absent(missing_backup)

        file_backup = self.root / 'backup-is-a-file'
        file_backup.write_text('synthetic not-a-directory', encoding='utf-8')
        restore_target = self.root / 'file-backup-restore'
        with self.assertRaises(ValueError):
            restore_pilot_data(file_backup, restore_target)
        self.assert_absent(restore_target)

    def test_failed_restore_leaves_live_data_and_backup_untouched_and_cleans_partial_target(self):
        live_before = tree_hashes(self.data)
        backup_before = tree_hashes(self.backup)
        source_backup = self.copy_backup('partial-restore-source')
        source_before = tree_hashes(source_backup)
        target = self.root / 'partial-restore-target'
        real_restore = pilot_backup.restore_database
        calls = []

        def fail_second(snapshot, destination, *, timeout_seconds=30.0):
            calls.append(Path(snapshot).name)
            if len(calls) == 2:
                raise BackupError('synthetic failure on second database')
            return real_restore(snapshot, destination, timeout_seconds=timeout_seconds)

        with patch.object(pilot_backup, 'restore_database', side_effect=fail_second):
            with self.assertRaises(BackupError) as context:
                restore_pilot_data(source_backup, target)
        self.assertIn('synthetic failure', str(context.exception))
        self.assertEqual(len(calls), 2)
        self.assert_absent(target)
        self.assertEqual(tree_hashes(self.data), live_before)
        self.assertEqual(tree_hashes(self.backup), backup_before)
        self.assertEqual(tree_hashes(source_backup), source_before)
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(verify_database(self.data / name)['integrity'], 'ok')

        # A failed verification (missing manifest) also leaves original data intact.
        broken = self.copy_backup('broken-restore-source')
        (broken / 'manifest.json').unlink()
        broken_before = tree_hashes(broken)
        broken_target = self.root / 'broken-restore-target'
        with self.assertRaises(BackupError):
            restore_pilot_data(broken, broken_target)
        self.assert_absent(broken_target)
        self.assertEqual(tree_hashes(self.data), live_before)
        self.assertEqual(tree_hashes(broken), broken_before)
        service = MiningService(str(self.data), '', auth_iterations=1000)
        try:
            token, principal = service.pilot_login(EMAIL, PASSWORD)
            self.assertTrue(token)
            self.assertEqual(principal['tenant_id'], self.tenant)
            rows = service.pilot_store.list_readings(self.tenant)
            self.assertEqual([row['site_id'] for row in rows], [SITE])
        finally:
            service.close()

    def test_cli_missing_data_or_backup_directory_fails_without_output(self):
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        missing_data = self.root / 'cli-absent-data'
        cli_backup = self.root / 'cli-absent-data-backup'
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'backup',
             '--data-dir', str(missing_data), '--backup-dir', str(cli_backup)],
            capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        for secret in (EMAIL, PASSWORD):
            self.assertNotIn(secret, result.stderr)
        self.assert_absent(cli_backup)

        missing_backup = self.root / 'cli-absent-backup'
        cli_target = self.root / 'cli-absent-backup-target'
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
             '--backup-dir', str(missing_backup), '--target-dir', str(cli_target)],
            capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assert_absent(cli_target)


if __name__ == '__main__':
    unittest.main()

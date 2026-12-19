"""A14 synthetic backup/restore drill for the pilot data set (no customer data)."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import (
    backup_pilot_data, restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import BackupError, verify_database

REPO_ROOT = Path(__file__).resolve().parents[1]
EMAIL = 'synthetic.pilot@example.invalid'
PASSWORD = 'synthetic-password-123'
SITE = 'synthetic-site'


def seed_data(directory):
    service = MiningService(directory, '', auth_iterations=1000)
    try:
        tenant = service.auth.create_tenant('Synthetic Operator')
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        service.pilot_store.insert_readings(
            tenant,
            [{'site_id': SITE, 'measured_at': '2000-01-01T00:00:00+00:00',
              'tank_capacity_l': 500000, 'fuel_level_l': 185123,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL, source='manual')
        service.pilot_store.add_audit(
            tenant, EMAIL, 'data_export', entity_id=SITE,
            detail={'actor': EMAIL, 'format': 'csv', 'row_count': 1})
        return tenant
    finally:
        service.close()


class PilotBackupTests(unittest.TestCase):
    def test_synthetic_backup_restore_roundtrip_proves_application_data_returns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'live-data'
            data.mkdir()
            tenant = seed_data(data)
            source_before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in data.iterdir() if path.is_file()}
            backup = root / 'snapshot-set'
            receipt = backup_pilot_data(data, backup)
            self.assertFalse(receipt['encrypted'])
            self.assertEqual(receipt['manifest'], 'manifest.json')
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            for name, entry in receipt['files'].items():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(entry['table_count'], 0)
                self.assertEqual((backup / name).stat().st_mode & 0o777, 0o600)
            manifest_path = backup / 'manifest.json'
            self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)
            manifest_text = manifest_path.read_text()
            manifest = json.loads(manifest_text)
            self.assertEqual(manifest['encrypted'], False)
            self.assertEqual(manifest['format'], 'atlasiq-pilot-backup')
            # Manifest carries only structural metadata, never customer content.
            for forbidden in (EMAIL, PASSWORD, SITE, '185123', 'Synthetic Operator'):
                self.assertNotIn(forbidden, manifest_text)
            self.assertFalse(any('readings' in key for key in manifest))

            target = root / 'isolated-restore'
            restored = restore_pilot_data(backup, target)
            self.assertFalse(restored['encrypted'])
            self.assertEqual(restored['files'], receipt['files'])
            for name in receipt['files']:
                self.assertEqual((target / name).stat().st_mode & 0o777, 0o600)
                self.assertEqual(verify_database(target / name)['integrity'], 'ok')
            # The snapshot remains untouched; the backup read changed no source file.
            self.assertEqual(verify_database(backup / 'pilot.sqlite3')['integrity'], 'ok')
            source_after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in data.iterdir() if path.is_file()}
            self.assertEqual(source_before, source_after)

            service = MiningService(str(target), '', auth_iterations=1000)
            try:
                token, principal = service.pilot_login(EMAIL, PASSWORD)
                self.assertTrue(token)
                self.assertEqual(principal['tenant_id'], tenant)
                rows = service.pilot_store.list_readings(tenant)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['site_id'], SITE)
                self.assertEqual(rows[0]['fuel_level_l'], 185123)
                actions = [row['action'] for row in service.pilot_store.list_audit(tenant)]
                self.assertIn('reading_manual', actions)
                self.assertIn('data_export', actions)
            finally:
                service.close()

    def test_restore_refuses_existing_target_and_tampered_or_incomplete_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'data'
            data.mkdir()
            seed_data(data)
            backup = root / 'snapshot'
            backup_pilot_data(data, backup)

            existing = root / 'existing'
            existing.mkdir()
            sentinel = existing / 'keep.txt'
            sentinel.write_text('preserve')
            with self.assertRaises(FileExistsError):
                restore_pilot_data(backup, existing)
            self.assertEqual(sentinel.read_text(), 'preserve')
            with self.assertRaises(FileExistsError):
                backup_pilot_data(data, backup)

            # Tampered snapshot bytes fail before any target directory appears.
            snapshot = backup / 'pilot.sqlite3'
            original = snapshot.read_bytes()
            snapshot.write_bytes(original + b'tamper')
            target = root / 'tampered-target'
            with self.assertRaises(BackupError):
                restore_pilot_data(backup, target)
            self.assertFalse(target.exists())
            snapshot.write_bytes(original)

            # Tampered manifest hash fails before target creation.
            manifest_path = backup / 'manifest.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['files']['auth.sqlite3']['sha256'] = '0' * 64
            manifest_path.write_text(json.dumps(manifest))
            target = root / 'bad-manifest-target'
            with self.assertRaises(BackupError):
                restore_pilot_data(backup, target)
            self.assertFalse(target.exists())

            # Missing required pilot database refuses to create a partial set.
            partial = root / 'partial-data'
            partial.mkdir()
            with sqlite3.connect(partial / 'pilot.sqlite3') as db:
                db.execute('CREATE TABLE pilot_readings(id TEXT PRIMARY KEY)')
            target = root / 'partial-snapshot'
            with self.assertRaises(ValueError):
                backup_pilot_data(partial, target)
            self.assertFalse(target.exists())

    def test_cli_backup_and_restore_roundtrip_into_disposable_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'data'
            data.mkdir()
            seed_data(data)
            backup = root / 'snapshot'
            target = root / 'restored'
            env = dict(os.environ)
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            created = subprocess.run(
                [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'backup',
                 '--data-dir', str(data), '--backup-dir', str(backup)],
                capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
            self.assertEqual(created.returncode, 0, created.stderr)
            backup_receipt = json.loads(created.stdout)
            self.assertFalse(backup_receipt['encrypted'])
            self.assertNotIn(EMAIL, created.stdout)
            restored = subprocess.run(
                [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
                 '--backup-dir', str(backup), '--target-dir', str(target)],
                capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
            self.assertEqual(restored.returncode, 0, restored.stderr)
            restore_receipt = json.loads(restored.stdout)
            self.assertEqual(restore_receipt['files'], backup_receipt['files'])
            self.assertFalse(restore_receipt['encrypted'])
            self.assertNotIn(EMAIL, restored.stdout)
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            refused = subprocess.run(
                [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
                 '--backup-dir', str(backup), '--target-dir', str(target)],
                capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, before)


if __name__ == '__main__':
    unittest.main()

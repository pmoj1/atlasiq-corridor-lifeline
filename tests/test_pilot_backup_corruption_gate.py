"""A583 (assignment A581 renumbered above max on claim collision) pilot backup
corrupted/truncated restore-failure honesty gate.

Read-only audit first (no production edits by this lane):
- ``pilot_backup.py`` snapshots ``auth.sqlite3`` and ``pilot.sqlite3`` (plus
  optional ``mining.sqlite3``) with per-file SHA-256, size, integrity, table
  count and user_version in ``manifest.json``. ``restore_pilot_data`` refuses
  an existing/symlink target before touching anything, verifies every manifest
  snapshot hash/integrity/schema before creating the new target directory,
  restores each database into that new path, checks restored hashes, and
  cleans a partially created target on failure. It is strictly new-path only
  and never overwrites existing tenant data.
- Existing coverage audited without duplication: A14
  ``test_a14_pilot_backup.py``, ``test_pilot_backup_negative.py``,
  ``test_pilot_backup_restore_proof.py``, ``test_pilot_backup_restore_integrity.py``,
  ``test_pilot_backup_restore_drill_gate.py``, ``test_pilot_backup_restore_proof_a468.py``
  and ``test_pilot_backup_encryption_honesty_gate.py``.
- No genuine silent-partial-restore bug was reproduced, so no production code
  was changed. This gate proves: corrupted snapshots (with or without matching
  manifest hash), truncated snapshots/manifests, and a wrong-tenant backup
  aimed at an existing live tenant directory fail cleanly with honest errors;
  existing tenant files/rows remain byte-for-byte untouched with no partial
  target; mid-restore failure cleans the new target; and a valid backup still
  restores with both tenants isolated.
- Honest gap documented: the local backup manifest deliberately contains no
  tenant identity/ownership binding (it is an all-tenant operator snapshot).
  Restoring a valid backup from another tenant into a *new* path succeeds as a
  legitimate new-environment restore; protection of existing tenant data comes
  from the new-path-only refusal, not from tenant-name matching. A partial
  target cleanup failure is swallowed by ``_cleanup_directory`` (the restore
  still raises the original error, not success) and cleanup uses flat deletion.

Synthetic temp SQLite/directories only; no network, installs, secrets, real
customers or email/buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_backup
from corridor_lifeline.pilot_backup import backup_pilot_data, restore_pilot_data
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.sqlite_backup import BackupError, verify_database
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
EMAIL_A = 'synthetic.a583.alpha@example.invalid'
EMAIL_B = 'synthetic.a583.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A583-Password-Alpha-1'
PASSWORD_B = 'Synthetic-A583-Password-Bravo-1'
SITE_A = 'a583-synthetic-site-alpha'
SITE_B = 'a583-synthetic-site-bravo'
SECRET_MARKERS = (EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                  'SYNTHETIC-A583-CORRUPT-MARKER')


def tree_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir()) if path.is_file()
    }


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def readonly_state(directory):
    """Read users and readings via mode=ro connections (no side effects)."""
    auth_path = Path(directory) / 'auth.sqlite3'
    with sqlite3.connect(auth_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        users = sorted(tuple(row) for row in db.execute(
            'SELECT tenant_id, email FROM users ORDER BY tenant_id, email'))
    pilot_path = Path(directory) / 'pilot.sqlite3'
    with sqlite3.connect(pilot_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        readings = sorted(tuple(row) for row in db.execute(
            'SELECT tenant_id, site_id FROM pilot_readings ORDER BY tenant_id, site_id'))
    return users, readings


class PilotBackupCorruptionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a583-backup-corruption-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.live = self.root / 'live-data'
        self.live.mkdir()
        self.tenant_a, self.tenant_b = self._seed_live(self.live)
        self.live_hashes = tree_hashes(self.live)
        self.live_state = readonly_state(self.live)
        self.backup = self.root / 'valid-backup'
        self.receipt = backup_pilot_data(self.live, self.backup)
        self.backup_hashes = tree_hashes(self.backup)

    def _seed_live(self, directory, *, include_a=True, include_b=True):
        auth = TenantAuthStore(
            str(Path(directory) / 'auth.sqlite3'), iterations=1000)
        pilot = PilotStore(Path(directory) / 'pilot.sqlite3')
        try:
            tenant_a = None
            tenant_b = None
            if include_a:
                tenant_a = auth.create_tenant('A583 Synthetic Tenant Alpha')
                auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
                pilot.insert_readings(tenant_a, [{
                    'site_id': SITE_A,
                    'measured_at': '2026-12-20T00:00:00+00:00',
                    'tank_capacity_l': 500000,
                    'fuel_level_l': 185000,
                    'burn_lph': 4200,
                    'reserve_l': 50000,
                    'next_delivery_at': None,
                    'next_delivery_l': None,
                    'delivery_confirmed': False,
                }], actor=EMAIL_A, source='manual')
            if include_b:
                tenant_b = auth.create_tenant('A583 Synthetic Tenant Bravo')
                auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
                pilot.insert_readings(tenant_b, [{
                    'site_id': SITE_B,
                    'measured_at': '2026-12-20T00:00:00+00:00',
                    'tank_capacity_l': 500000,
                    'fuel_level_l': 170000,
                    'burn_lph': 3000,
                    'reserve_l': 40000,
                    'next_delivery_at': None,
                    'next_delivery_l': None,
                    'delivery_confirmed': False,
                }], actor=EMAIL_B, source='manual')
            return tenant_a, tenant_b
        finally:
            pilot.close()
            auth.close()

    def _copy_backup(self, name):
        target = self.root / name
        shutil.copytree(self.backup, target)
        return target

    def _manifest(self, backup):
        return json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))

    def _write_manifest(self, backup, manifest):
        (backup / 'manifest.json').write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + '\n',
            encoding='utf-8')

    def _assert_error_honest(self, error):
        message = str(error)
        self.assertTrue(message.strip())
        self.assertNotIn(str(self.root), message)
        self.assertNotIn(str(self.live), message)
        self.assertNotIn('Traceback', message)
        for marker in SECRET_MARKERS:
            self.assertNotIn(marker, message)

    def _assert_live_untouched(self):
        self.assertEqual(tree_hashes(self.live), self.live_hashes)
        self.assertEqual(readonly_state(self.live), self.live_state)
        self.assertEqual(tree_hashes(self.backup), self.backup_hashes)
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(
                verify_database(self.live / name)['integrity'], 'ok')

    def test_corrupted_and_truncated_snapshots_fail_before_target_or_live_change(self):
        cases = (
            ('corrupt-pilot-matching-hash', 'pilot.sqlite3',
             lambda raw: b'SYNTHETIC-A583-CORRUPT-MARKER' + b'x' * 256),
            ('truncated-pilot-matching-hash', 'pilot.sqlite3',
             lambda raw: raw[:max(1, len(raw) // 2)]),
            ('corrupt-auth-matching-hash', 'auth.sqlite3',
             lambda raw: b'SYNTHETIC-A583-CORRUPT-MARKER' + b'x' * 256),
        )
        for label, snapshot_name, mutate in cases:
            with self.subTest(case=label):
                broken = self._copy_backup(label)
                snapshot = broken / snapshot_name
                mutated = mutate(snapshot.read_bytes())
                snapshot.write_bytes(mutated)
                manifest = self._manifest(broken)
                manifest['files'][snapshot_name]['sha256'] = hashlib.sha256(
                    mutated).hexdigest()
                manifest['files'][snapshot_name]['size_bytes'] = len(mutated)
                self._write_manifest(broken, manifest)
                broken_hashes = tree_hashes(broken)
                target = self.root / ('target-' + label)
                with self.assertRaises((BackupError, sqlite3.DatabaseError)) as caught:
                    restore_pilot_data(broken, target)
                self._assert_error_honest(caught.exception)
                self.assertTrue(any(
                    fragment in str(caught.exception).lower()
                    for fragment in (
                        'file is not a database',
                        'database disk image is malformed',
                        'sqlite integrity verification failed',
                    )))
                self.assertFalse(target.exists() or target.is_symlink())
                self._assert_live_untouched()
                self.assertEqual(tree_hashes(broken), broken_hashes)

        # Hash mismatch without updating the manifest fails before target too.
        mismatch = self._copy_backup('hash-mismatch')
        (mismatch / 'auth.sqlite3').write_bytes(
            b'SYNTHETIC-A583-CORRUPT-MARKER' + b'x' * 128)
        target = self.root / 'target-hash-mismatch'
        with self.assertRaises(BackupError) as caught:
            restore_pilot_data(mismatch, target)
        self.assertEqual(
            str(caught.exception),
            'Backup snapshot hash mismatch: auth.sqlite3')
        self._assert_error_honest(caught.exception)
        self.assertFalse(target.exists() or target.is_symlink())
        self._assert_live_untouched()

    def test_truncated_or_corrupt_manifest_and_cli_error_are_clean(self):
        for label, content in (
                ('truncated-manifest', None),
                ('corrupt-manifest', b'SYNTHETIC-A583-CORRUPT-MARKER not json'),
                ('empty-manifest', b''),
        ):
            with self.subTest(case=label):
                broken = self._copy_backup(label)
                manifest_path = broken / 'manifest.json'
                if content is None:
                    manifest_path.write_bytes(
                        (self.backup / 'manifest.json').read_bytes()[:20])
                else:
                    manifest_path.write_bytes(content)
                target = self.root / ('target-' + label)
                with self.assertRaises(BackupError) as caught:
                    restore_pilot_data(broken, target)
                self.assertEqual(str(caught.exception),
                                 'Backup manifest is unreadable')
                self._assert_error_honest(caught.exception)
                self.assertFalse(target.exists() or target.is_symlink())
                self._assert_live_untouched()

        # The CLI reports an honest bounded error with empty stdout/no target.
        cli_corrupt = self._copy_backup('cli-corrupt')
        corrupt_bytes = b'SYNTHETIC-A583-CORRUPT-MARKER-cli' + b'x' * 256
        (cli_corrupt / 'pilot.sqlite3').write_bytes(corrupt_bytes)
        manifest = self._manifest(cli_corrupt)
        manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(
            corrupt_bytes).hexdigest()
        manifest['files']['pilot.sqlite3']['size_bytes'] = len(corrupt_bytes)
        self._write_manifest(cli_corrupt, manifest)
        cli_target = self.root / 'cli-target'
        env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
               'TMPDIR': str(self.root)}
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
             '--backup-dir', str(cli_corrupt), '--target-dir', str(cli_target)],
            capture_output=True, text=True, timeout=60, cwd=str(ROOT), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed: ', result.stderr)
        self.assertIn('file is not a database', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        for marker in SECRET_MARKERS:
            self.assertNotIn(marker, result.stderr)
        self.assertFalse(cli_target.exists() or cli_target.is_symlink())
        self._assert_live_untouched()

    def test_wrong_tenant_backup_cannot_overwrite_existing_tenant_data(self):
        tenant_a_dir = self.root / 'tenant-a-only-live'
        tenant_a_dir.mkdir()
        tenant_a, _ = self._seed_live(
            tenant_a_dir, include_a=True, include_b=False)
        a_hashes = tree_hashes(tenant_a_dir)
        a_state = readonly_state(tenant_a_dir)

        tenant_b_dir = self.root / 'tenant-b-only-live'
        tenant_b_dir.mkdir()
        _, tenant_b = self._seed_live(
            tenant_b_dir, include_a=False, include_b=True)
        b_backup = self.root / 'wrong-tenant-b-backup'
        backup_pilot_data(tenant_b_dir, b_backup)
        b_backup_hashes = tree_hashes(b_backup)

        # Wrong-tenant backup aimed at existing tenant A data is refused
        # before any write: existing A data stays byte/row identical.
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(b_backup, tenant_a_dir)
        self.assertEqual(str(caught.exception),
                         'Restore target already exists')
        self._assert_error_honest(caught.exception)
        self.assertEqual(tree_hashes(tenant_a_dir), a_hashes)
        self.assertEqual(readonly_state(tenant_a_dir), a_state)
        self.assertEqual(tree_hashes(b_backup), b_backup_hashes)
        self.assertEqual(readonly_state(tenant_a_dir)[0],
                         sorted([(tenant_a, EMAIL_A)]))
        self.assertNotIn((tenant_b, EMAIL_B), readonly_state(tenant_a_dir)[0])

        # Honest gap: the manifest has no tenant-ownership field, so this
        # valid all-tenant B snapshot restores normally into a brand-new path.
        fresh = self.root / 'wrong-tenant-fresh-target'
        receipt = restore_pilot_data(b_backup, fresh)
        self.assertFalse(receipt['encrypted'])
        self.assertEqual(readonly_state(fresh)[0],
                         sorted([(tenant_b, EMAIL_B)]))
        self.assertEqual(readonly_state(fresh)[1],
                         sorted([(tenant_b, SITE_B)]))

    def test_failed_mid_restore_cleans_partial_target_and_preserves_live(self):
        target = self.root / 'mid-restore-failure-target'
        real_restore = pilot_backup.restore_database
        calls = []

        def fail_second(snapshot, destination, *, timeout_seconds=30.0):
            calls.append(Path(snapshot).name)
            if len(calls) == 2:
                raise BackupError(
                    'Synthetic A583 mid-restore failure after first file')
            return real_restore(snapshot, destination,
                                timeout_seconds=timeout_seconds)

        with patch.object(pilot_backup, 'restore_database',
                          side_effect=fail_second):
            with self.assertRaises(BackupError) as caught:
                restore_pilot_data(self.backup, target)
        self.assertEqual(len(calls), 2)
        self.assertIn('Synthetic A583 mid-restore failure',
                      str(caught.exception))
        self._assert_error_honest(caught.exception)
        self.assertFalse(target.exists() or target.is_symlink())
        self._assert_live_untouched()

    def test_valid_backup_still_restores_and_preserves_tenant_isolation(self):
        target = self.root / 'valid-restore-target'
        receipt = restore_pilot_data(self.backup, target)
        self.assertEqual(receipt['target_dir'], str(target))
        self.assertEqual(receipt['manifest'], 'manifest.json')
        self.assertIs(receipt['encrypted'], False)
        self.assertEqual(set(receipt['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        self.assertEqual(readonly_state(target), self.live_state)
        manifest = self._manifest(self.backup)
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            with self.subTest(file=name):
                self.assertEqual(receipt['files'][name]['integrity'], 'ok')
                self.assertEqual(sha256_file(target / name),
                                 manifest['files'][name]['sha256'])
                self.assertEqual(stat.S_IMODE((target / name).stat().st_mode),
                                 0o600)
                self.assertEqual(
                    verify_database(target / name)['integrity'], 'ok')
        self.assertEqual(tree_hashes(self.live), self.live_hashes)
        self.assertEqual(tree_hashes(self.backup), self.backup_hashes)

        # Restored copy is genuinely usable for both tenants and isolated.
        auth = TenantAuthStore(str(target / 'auth.sqlite3'), iterations=1000)
        pilot = PilotStore(target / 'pilot.sqlite3')
        try:
            principal_a = auth.authenticate(EMAIL_A, PASSWORD_A)[1]
            principal_b = auth.authenticate(EMAIL_B, PASSWORD_B)[1]
            self.assertEqual(principal_a['tenant_id'], self.tenant_a)
            self.assertEqual(principal_b['tenant_id'], self.tenant_b)
            self.assertEqual(
                [row['site_id'] for row in pilot.export_readings(
                    self.tenant_a, SITE_A)], [SITE_A])
            self.assertEqual(
                [row['site_id'] for row in pilot.export_readings(
                    self.tenant_b, SITE_B)], [SITE_B])
            self.assertEqual(
                pilot.export_readings(self.tenant_a, SITE_B), [])
            self.assertEqual(
                pilot.export_readings(self.tenant_b, SITE_A), [])
            self.assertTrue(auth.verify_audit_chain()['ok'])
            self.assertTrue(pilot.verify_audit_chain()['ok'])
            with self.assertRaises(AuthError):
                auth.authenticate(EMAIL_A, PASSWORD_B)
        finally:
            pilot.close()
            auth.close()


if __name__ == '__main__':
    unittest.main()

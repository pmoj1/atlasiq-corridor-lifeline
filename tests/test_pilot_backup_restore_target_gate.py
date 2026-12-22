"""A587 pilot backup restore target-safety gate.

Read-only audit first (no backend edits by this lane):
- ``pilot_backup.restore_pilot_data`` refuses a target where ``exists()`` or
  ``is_symlink()`` is true, raising fixed ``FileExistsError('Restore target
  already exists')`` before reading the manifest or writing anything. It
  verifies all snapshots before creating a new target directory and cleans a
  partially created target on failure. It is new-path-only, so an existing
  empty directory, non-empty/live tenant directory, regular file, symlink
  target or dangling symlink target are all refused.
- ``_read_manifest`` requires only auth.sqlite3/pilot.sqlite3 (optional
  mining.sqlite3) names, rejecting unexpected/traversal names with fixed
  ``BackupError('Backup manifest contains an unexpected database name')``
  before any target is created.
- Honest gaps reproduced against actual behaviour: the final target path is
  checked, but symlinked parent directories and '..' segments in a
  caller-supplied new target are not rejected/confined (a new directory is
  created at the resolved location while existing paths remain untouched);
  the manifest is an all-tenant snapshot with no tenant identity/ownership
  binding, so a valid B-only backup restored to a fresh path succeeds (only
  existing targets are protected); a running store is protected only because
  its target path already exists, not by a database service lock.
- Existing coverage audited without duplication: ``test_sqlite_backup.py``
  (low-level existing/dangling target), ``test_pilot_backup_negative.py``
  (manifest traversal, partial restore), A583
  ``test_pilot_backup_corruption_gate.py`` (corrupt/truncated restore),
  ``test_pilot_backup_restore_proof.py``/
  ``test_pilot_backup_restore_integrity.py`` (corruption/CLI).

Synthetic temp SQLite/stores on SSD only; no network, installs, secrets, real
customers or email/buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_backup import backup_pilot_data, restore_pilot_data
from corridor_lifeline.sqlite_backup import BackupError, verify_database
from corridor_lifeline.tenant_auth import TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
EMAIL_A = 'synthetic.a587.alpha@example.invalid'
EMAIL_B = 'synthetic.a587.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A587-Password-Alpha-1'
PASSWORD_B = 'Synthetic-A587-Password-Bravo-1'
SITE_A = 'a587-synthetic-site-alpha'
SITE_B = 'a587-synthetic-site-bravo'
SECRET_MARKERS = (EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                  'SYNTHETIC-A587-TARGET-MARKER')


def tree_hashes(directory):
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(directory).iterdir()) if path.is_file()
    }


def readonly_state(directory):
    directory = Path(directory)
    with sqlite3.connect(
            (directory / 'auth.sqlite3').resolve().as_uri() + '?mode=ro',
            uri=True) as db:
        users = sorted(tuple(row) for row in db.execute(
            'SELECT tenant_id, email FROM users ORDER BY tenant_id, email'))
    with sqlite3.connect(
            (directory / 'pilot.sqlite3').resolve().as_uri() + '?mode=ro',
            uri=True) as db:
        readings = sorted(tuple(row) for row in db.execute(
            'SELECT tenant_id, site_id FROM pilot_readings '
            'ORDER BY tenant_id, site_id'))
    return users, readings


class PilotBackupRestoreTargetGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix='a587-backup-restore-target-')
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
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        auth = TenantAuthStore(
            str(directory / 'auth.sqlite3'), iterations=1000)
        pilot = PilotStore(directory / 'pilot.sqlite3')
        try:
            tenant_a = tenant_b = None
            if include_a:
                tenant_a = auth.create_tenant('A587 Synthetic Tenant Alpha')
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
                tenant_b = auth.create_tenant('A587 Synthetic Tenant Bravo')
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

    def _assert_error_honest(self, error, *, expected=None):
        message = str(error)
        self.assertTrue(message.strip())
        if expected is not None:
            self.assertEqual(message, expected)
        self.assertNotIn(str(self.root), message)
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

    def test_non_empty_live_empty_and_file_targets_refused_without_overwrite(self):
        # Non-empty/live tenant target: refused before any write.
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, self.live)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self._assert_live_untouched()

        # Existing empty directory is still an existing target (new-path-only).
        empty = self.root / 'existing-empty-target'
        empty.mkdir()
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, empty)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self.assertEqual(list(empty.iterdir()), [])
        self.assertTrue(empty.is_dir())
        self._assert_live_untouched()

        # Existing regular file target is refused and its bytes stay intact.
        existing_file = self.root / 'existing-file-target'
        existing_file.write_bytes(b'SYNTHETIC-A587-TARGET-MARKER')
        file_before = existing_file.read_bytes()
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, existing_file)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self.assertEqual(existing_file.read_bytes(), file_before)
        self._assert_live_untouched()

        # CLI refuses the live target with fixed bounded stderr and empty stdout.
        env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
               'TMPDIR': str(self.root)}
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
             '--backup-dir', str(self.backup), '--target-dir', str(self.live)],
            capture_output=True, text=True, timeout=60, cwd=str(ROOT), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn(
            'Pilot database operation failed: Restore target already exists',
            result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        for marker in SECRET_MARKERS:
            self.assertNotIn(marker, result.stderr)
        self._assert_live_untouched()

    def test_symlink_target_refused_and_parent_symlink_or_dotdot_actual_gap(self):
        # Symlink target to existing live data is refused as existing target.
        link_to_live = self.root / 'symlink-to-live'
        link_to_live.symlink_to(self.live, target_is_directory=True)
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, link_to_live)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self.assertTrue(link_to_live.is_symlink())
        self._assert_live_untouched()

        # Dangling symlink target is also refused and left as a symlink.
        dangling = self.root / 'dangling-target-link'
        dangling.symlink_to(self.root / 'does-not-exist')
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, dangling)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self.assertTrue(dangling.is_symlink())
        self.assertFalse(dangling.exists())
        self._assert_live_untouched()

        # Honest gap (actual behaviour): a new target below a symlinked parent
        # is created through the parent symlink; the final target did not exist
        # and no existing data is overwritten, but the parent is not confined.
        real_parent = self.root / 'real-parent'
        real_parent.mkdir()
        linked_parent = self.root / 'linked-parent'
        linked_parent.symlink_to(real_parent, target_is_directory=True)
        nested_target = linked_parent / 'new-target-through-parent-link'
        receipt = restore_pilot_data(self.backup, nested_target)
        self.assertIs(receipt['encrypted'], False)
        self.assertEqual(readonly_state(real_parent / 'new-target-through-parent-link'),
                         self.live_state)
        self.assertTrue((real_parent / 'new-target-through-parent-link').is_dir())
        self._assert_live_untouched()

        # Honest gap (actual behaviour): '..' in a new target is resolved by the
        # OS and creates the new path at the resolved location (existing paths
        # are still refused because target.exists() is checked first).
        subdir = self.root / 'subdir'
        subdir.mkdir()
        dotdot_target = subdir / '..' / 'new-target-with-dotdot'
        receipt = restore_pilot_data(self.backup, dotdot_target)
        self.assertIs(receipt['encrypted'], False)
        self.assertEqual(readonly_state(self.root / 'new-target-with-dotdot'),
                         self.live_state)
        self._assert_live_untouched()

        # Existing path reached through '..' is still refused, no overwrite.
        through_dotdot = self.root / 'subdir' / '..' / 'live-data'
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(self.backup, through_dotdot)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self._assert_live_untouched()

    def test_manifest_path_traversal_names_rejected_without_escaping_or_target(self):
        traversal_names = ('../a587-escaped.sqlite3',
                           '../../a587-escaped.sqlite3',
                           '/tmp/a587-absolute-escaped.sqlite3',
                           'nested/a587-escaped.sqlite3')
        for index, name in enumerate(traversal_names):
            with self.subTest(entry=name):
                broken = self._copy_backup(f'manifest-traversal-{index}')
                manifest = json.loads(
                    (broken / 'manifest.json').read_text(encoding='utf-8'))
                manifest['files'][name] = dict(
                    manifest['files']['auth.sqlite3'])
                (broken / 'manifest.json').write_text(
                    json.dumps(manifest), encoding='utf-8')
                target = self.root / f'manifest-traversal-target-{index}'
                with self.assertRaises(BackupError) as caught:
                    restore_pilot_data(broken, target)
                self._assert_error_honest(
                    caught.exception,
                    expected='Backup manifest contains an unexpected database name')
                self.assertFalse(target.exists() or target.is_symlink())
                self.assertFalse((self.root / 'a587-escaped.sqlite3').exists())
                self.assertFalse((self.root.parent / 'a587-escaped.sqlite3').exists())
                self._assert_live_untouched()

    def test_wrong_tenant_backup_cannot_overwrite_existing_tenant_data(self):
        tenant_a_dir = self.root / 'tenant-a-existing-live'
        self._seed_live(tenant_a_dir, include_a=True, include_b=False)
        a_hashes = tree_hashes(tenant_a_dir)
        a_state = readonly_state(tenant_a_dir)

        tenant_b_dir = self.root / 'tenant-b-source-live'
        _, tenant_b = self._seed_live(
            tenant_b_dir, include_a=False, include_b=True)
        b_backup = self.root / 'wrong-tenant-b-backup'
        backup_pilot_data(tenant_b_dir, b_backup)
        b_backup_hashes = tree_hashes(b_backup)

        # Wrong-tenant B backup aimed at existing A data: refused before writes.
        with self.assertRaises(FileExistsError) as caught:
            restore_pilot_data(b_backup, tenant_a_dir)
        self._assert_error_honest(
            caught.exception, expected='Restore target already exists')
        self.assertEqual(tree_hashes(tenant_a_dir), a_hashes)
        self.assertEqual(readonly_state(tenant_a_dir), a_state)
        self.assertEqual(tree_hashes(b_backup), b_backup_hashes)
        self.assertTrue(all(row[1] == EMAIL_A
                            for row in readonly_state(tenant_a_dir)[0]))

        # Honest gap: no tenant ownership binding in the all-tenant manifest;
        # valid B backup restores normally into a brand-new target path.
        fresh = self.root / 'wrong-tenant-fresh-target'
        receipt = restore_pilot_data(b_backup, fresh)
        self.assertIs(receipt['encrypted'], False)
        self.assertEqual(readonly_state(fresh)[0], [(tenant_b, EMAIL_B)])
        self.assertEqual(readonly_state(fresh)[1], [(tenant_b, SITE_B)])
        self.assertTrue((fresh / 'auth.sqlite3').is_file())
        self.assertTrue((fresh / 'pilot.sqlite3').is_file())

    def test_restore_over_running_store_refused_and_store_stays_healthy(self):
        running_dir = self.root / 'running-store-live'
        running_dir.mkdir()
        service = MiningService(str(running_dir), '', auth_iterations=1000)
        try:
            tenant = service.auth.create_tenant('A587 Running Store Tenant')
            service.auth.create_user(
                tenant, EMAIL_A, PASSWORD_A, 'admin')
            token, principal = service.auth.authenticate(EMAIL_A, PASSWORD_A)
            service.pilot_store.insert_readings(tenant, [{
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
            running_backup = self.root / 'running-store-backup'
            backup_pilot_data(running_dir, running_backup)
            before = tree_hashes(running_dir)

            with self.assertRaises(FileExistsError) as caught:
                restore_pilot_data(running_backup, running_dir)
            self._assert_error_honest(
                caught.exception, expected='Restore target already exists')
            self.assertEqual(tree_hashes(running_dir), before)

            # The running store still works for reads, auth and new writes.
            self.assertEqual(service.auth.resolve_session(token), principal)
            self.assertEqual(
                [row['site_id'] for row in service.pilot_store.export_readings(
                    tenant, SITE_A)], [SITE_A])
            service.pilot_store.insert_readings(tenant, [{
                'site_id': SITE_A,
                'measured_at': '2026-12-20T01:00:00+00:00',
                'tank_capacity_l': 500000,
                'fuel_level_l': 184000,
                'burn_lph': 4200,
                'reserve_l': 50000,
                'next_delivery_at': None,
                'next_delivery_l': None,
                'delivery_confirmed': False,
            }], actor=EMAIL_A, source='manual')
            self.assertEqual(
                len(service.pilot_store.export_readings(tenant, SITE_A)), 2)
            self.assertTrue(service.auth.verify_audit_chain()['ok'])
            self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
            for name in ('auth.sqlite3', 'pilot.sqlite3'):
                self.assertEqual(
                    verify_database(running_dir / name)['integrity'], 'ok')
        finally:
            service.close()

        # A valid backup still restores to a fresh path (gate non-breaking).
        fresh = self.root / 'valid-fresh-target'
        receipt = restore_pilot_data(self.backup, fresh)
        self.assertIs(receipt['encrypted'], False)
        self.assertEqual(readonly_state(fresh), self.live_state)
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(
                hashlib.sha256((fresh / name).read_bytes()).hexdigest(),
                hashlib.sha256((self.backup / name).read_bytes()).hexdigest())
            self.assertEqual(
                verify_database(fresh / name)['integrity'], 'ok')
        self._assert_live_untouched()


if __name__ == '__main__':
    unittest.main()

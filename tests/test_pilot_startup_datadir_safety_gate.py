"""A551 pilot startup data-directory safety gate proof.

Deterministic synthetic/private-SQLite tests only on SSD temp dirs with
injected clocks; no real customers, contacts, secrets, network/provider/LLM/
email/deployment calls. Audits/proves documented behavior of
``tenant_auth.prepare_private_directory`` / ``prepare_private_sqlite`` and
representative startup/caller stores: restrictive 0700 directory and 0600 SQLite
files under permissive umasks, symlink/pre-existing unsafe path refusal or
documented tightening, corrupt/unwritable paths failing without echoing
secret/PII/path sentinels, and tenant isolation after reopen.
**NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline import pilot_tenant_data_lifecycle as lifecycle
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import (
    AuthError,
    TenantAuthStore,
    prepare_private_directory,
    prepare_private_sqlite,
)

T0 = datetime(2026, 12, 23, 4, 10, tzinfo=timezone.utc)
CLOCK = T0.timestamp()
TENANT_A = 'ten_a551_alpha'
TENANT_B = 'ten_a551_bravo'
EMAIL_A = 'a551.alpha.synthetic@example.invalid'
EMAIL_B = 'a551.bravo.synthetic@example.invalid'
PASSWORD_A = 'synthetic-a551-alpha-password-1'
PASSWORD_B = 'synthetic-a551-bravo-password-2'
SECRET_MARKER = 'SYNTHETIC-A551-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a551.person@example.invalid'
PII_PHONE = '+61 400 551 551'
SENTINELS = (SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE)


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def reading(site_id, value):
    return {
        'site_id': site_id,
        'measured_at': '2026-12-23T01:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': value,
        'burn_lph': 4200,
        'reserve_l': 50000,
        'delivery_confirmed': False,
    }


class StartupDataDirSafetyGateTests(unittest.TestCase):
    def assert_no_sentinel_echo(self, value, extra=()):
        text = str(value)
        for marker in (*SENTINELS, *extra):
            self.assertNotIn(str(marker), text)
        self.assertIsNone(re.search(
            r'(?i)(?:Traceback|OperationalError|password\s*[:=])', text))

    def test_private_directory_and_sqlite_permissions_under_permissive_umasks(self):
        for umask in (0o000, 0o022):
            with self.subTest(umask=oct(umask)), \
                    tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                old_umask = os.umask(umask)
                try:
                    data_dir = base / 'private-data'
                    prepared = prepare_private_directory(data_dir)
                    self.assertEqual(prepared, data_dir)
                    self.assertEqual(mode(data_dir), 0o700)
                    self.assertEqual(os.stat(data_dir).st_uid, os.geteuid())
                    # Pre-existing permissive directory is tightened to 0700.
                    os.chmod(data_dir, 0o755)
                    prepare_private_directory(data_dir)
                    self.assertEqual(mode(data_dir), 0o700)
                    # New SQLite file is pre-created 0600 under any umask.
                    db_path = data_dir / 'pilot.sqlite3'
                    self.assertEqual(prepare_private_sqlite(db_path), db_path)
                    self.assertTrue(db_path.is_file())
                    self.assertFalse(db_path.is_symlink())
                    self.assertEqual(mode(db_path), 0o600)
                    # Pre-existing permissive regular file is tightened 0600
                    # and its bytes preserved.
                    db_path.write_bytes(b'synthetic-existing-private-bytes')
                    os.chmod(db_path, 0o644)
                    prepare_private_sqlite(db_path)
                    self.assertEqual(mode(db_path), 0o600)
                    self.assertEqual(
                        db_path.read_bytes(), b'synthetic-existing-private-bytes')
                    # Repeat calls stay deterministic/idempotent.
                    prepare_private_directory(data_dir)
                    prepare_private_sqlite(db_path)
                    self.assertEqual(mode(data_dir), 0o700)
                    self.assertEqual(mode(db_path), 0o600)
                    # :memory: is a documented no-file path.
                    before = sorted(p.name for p in base.iterdir())
                    self.assertEqual(
                        prepare_private_sqlite(':memory:'), Path(':memory:'))
                    self.assertEqual(
                        sorted(p.name for p in base.iterdir()), before)
                finally:
                    os.umask(old_umask)

    def test_pre_existing_unsafe_paths_and_symlinks_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / f'target-{SECRET_MARKER}.bin'
            target.write_bytes(b'synthetic-target-untouched')
            target_before = target.read_bytes()

            # Symlinked data directory refused with fixed ValueError message.
            real_dir = base / 'real-data'
            prepare_private_directory(real_dir)
            link_dir = base / f'link-{PII_EMAIL}'
            link_dir.symlink_to(real_dir, target_is_directory=True)
            with self.assertRaises(ValueError) as caught:
                prepare_private_directory(link_dir)
            self.assertEqual(str(caught.exception),
                             'Private data directory must not be a symlink')
            self.assert_no_sentinel_echo(caught.exception)

            # Existing non-directory path at data-dir location refused.
            file_as_dir = base / f'not-a-dir-{SECRET_MARKER}'
            file_as_dir.write_text('synthetic')
            with self.assertRaises(ValueError) as caught:
                prepare_private_directory(file_as_dir)
            self.assertEqual(str(caught.exception),
                             'Private data path must be a directory')
            self.assert_no_sentinel_echo(caught.exception)

            # Parent symlink, DB-file symlink, and sidecar symlinks all fail
            # closed with fixed messages and never follow/overwrite target.
            parent_link = base / 'parent-link'
            parent_link.symlink_to(real_dir, target_is_directory=True)
            with self.assertRaises(ValueError) as caught:
                prepare_private_sqlite(parent_link / 'pilot.sqlite3')
            self.assertEqual(
                str(caught.exception),
                'Private data directory must not be a symlink')
            for suffix in ('', '-journal', '-wal', '-shm'):
                if suffix == '':
                    db_link = base / 'db.sqlite3'
                else:
                    db_link = base / f'db-{suffix}.sqlite3{suffix}'
                    if db_link.exists() or db_link.is_symlink():
                        db_link.unlink()
                if suffix == '-journal':
                    candidate = base / 'pilot.sqlite3-journal'
                    (base / 'pilot.sqlite3').write_bytes(b'')
                    candidate.symlink_to(target)
                    path = base / 'pilot.sqlite3'
                elif suffix == '-wal':
                    candidate = base / 'pilot.sqlite3-wal'
                    candidate.symlink_to(target)
                    path = base / 'pilot.sqlite3'
                elif suffix == '-shm':
                    candidate = base / 'pilot.sqlite3-shm'
                    candidate.symlink_to(target)
                    path = base / 'pilot.sqlite3'
                elif suffix == '-journal':
                    path = base / 'pilot.sqlite3'
                else:
                    db_link.symlink_to(target)
                    path = db_link
                if suffix in ('-journal', '-wal', '-shm'):
                    with self.assertRaises(ValueError) as caught:
                        prepare_private_sqlite(path)
                    self.assertEqual(
                        str(caught.exception),
                        'Private database sidecar must not be a symlink')
                    self.assert_no_sentinel_echo(caught.exception)
                    candidate.unlink()
                else:
                    with self.assertRaises(ValueError) as caught:
                        prepare_private_sqlite(path)
                    self.assertEqual(
                        str(caught.exception),
                        'Private database path must not be a symlink')
                    self.assert_no_sentinel_echo(caught.exception)
                    db_link.unlink()

            # Directory sitting at DB path is refused (not a regular file).
            dir_at_db = base / 'dir-at-db'
            dir_at_db.mkdir()
            with self.assertRaises(ValueError) as caught:
                prepare_private_sqlite(dir_at_db)
            self.assertEqual(
                str(caught.exception),
                'Private database path must be a regular file')
            # Regular-file blocker as parent fails closed without creating data.
            blocker = base / f'blocker-{PII_PHONE}'
            blocker.write_text('synthetic-blocker')
            with self.assertRaises(ValueError) as caught:
                prepare_private_directory(blocker / 'child')
            self.assertEqual(str(caught.exception),
                             'Private data directory could not be created')
            self.assert_no_sentinel_echo(caught.exception)
            with self.assertRaises(ValueError) as caught:
                prepare_private_sqlite(blocker / 'pilot.sqlite3')
            self.assertEqual(str(caught.exception),
                             'Private data path must be a directory')
            self.assert_no_sentinel_echo(caught.exception)
            self.assertFalse((blocker / 'child').exists())
            # Representative callers reject symlinked paths closed and never
            # touch the symlink target.
            with self.assertRaises(ValueError):
                TenantAuthStore(str(link_dir / 'auth.sqlite3'), iterations=1000)
            with self.assertRaises(ValueError):
                PilotStore(link_dir / 'pilot.sqlite3')
            dir_link_auth = base / 'auth-link.sqlite3'
            dir_link_auth.symlink_to(target)
            with self.assertRaises(ValueError):
                TenantAuthStore(str(dir_link_auth), iterations=1000)
            with self.assertRaises(mirror.AuditMirrorStorageError) as caught:
                mirror.PilotTenantAuditMirror(
                    str(dir_link_auth), now=lambda: CLOCK)
            self.assertEqual(str(caught.exception),
                             'Audit mirror storage unavailable')
            self.assert_no_sentinel_echo(caught.exception)
            self.assertEqual(target.read_bytes(), target_before)
            self.assertEqual((base / ('blocker-' + PII_PHONE)).stat().st_size,
                             len('synthetic-blocker'))

    def test_corrupt_and_unwritable_paths_error_without_secret_or_pii_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prepare_private_directory(base)
            corrupt = base / f'pilot-{SECRET_MARKER}.sqlite3'
            corrupt.write_bytes(
                (b'not a sqlite database ' + SECRET_TEXT.encode() + b' '
                 + PII_EMAIL.encode() + b' ' + PII_PHONE.encode()))
            original = corrupt.read_bytes()
            errors = []
            for factory in (
                lambda: TenantAuthStore(str(corrupt), iterations=1000),
                lambda: PilotStore(corrupt),
                lambda: TenantAuditLog(corrupt, now=lambda: CLOCK),
                lambda: mirror.PilotTenantAuditMirror(
                    str(corrupt), now=lambda: CLOCK),
                lambda: watcher.PilotSignalWatcherRegistry(
                    str(corrupt), now=lambda: CLOCK),
            ):
                with self.assertRaises(Exception) as caught:
                    factory()
                errors.append(caught.exception)
            self.assertGreaterEqual(len(errors), 5)
            for error in errors:
                self.assert_no_sentinel_echo(error, (str(base),))
            self.assertEqual(corrupt.read_bytes(), original)
            # A526 lifecycle reports fixed store_corrupt per-store reasons and
            # never echoes corrupt bytes/path/sentinels.
            lifecycle_store = lifecycle.PilotTenantDataLifecycle(
                corrupt, now=lambda: T0)
            export = lifecycle_store.export_tenant(TENANT_A)
            self.assertFalse(export['ok'])
            self.assertEqual(
                {error['reason'] for error in export['errors']},
                {lifecycle.REASON_STORE_CORRUPT})
            self.assert_no_sentinel_echo(export, (str(base),))
            deleted = lifecycle_store.delete_tenant(TENANT_A)
            self.assertFalse(deleted['ok'])
            self.assertFalse(deleted['deleted'])
            self.assertEqual(
                {error['reason'] for error in deleted['errors']},
                {lifecycle.REASON_STORE_CORRUPT})
            self.assert_no_sentinel_echo(deleted, (str(base),))
            # Unwritable/blocker parent paths fail closed without echo/creation.
            blocker = base / f'blocked-{SECRET_MARKER}'
            blocker.write_bytes(b'synthetic-blocker-bytes')
            for call in (
                    lambda: prepare_private_directory(blocker / 'data'),
                    lambda: prepare_private_sqlite(blocker / 'pilot.sqlite3'),
                    lambda: TenantAuthStore(
                        str(blocker / 'auth.sqlite3'), iterations=1000),
                    lambda: PilotStore(blocker / 'pilot.sqlite3')):
                with self.assertRaises(Exception) as caught:
                    call()
                self.assert_no_sentinel_echo(caught.exception)
            self.assertFalse((blocker / 'data').exists())
            self.assertEqual(blocker.read_bytes(), b'synthetic-blocker-bytes')
            # Corrupt existing DB also fails lifecycle delete/export closed.
            corrupt_no_secret = base / 'corrupt.sqlite3'
            corrupt_no_secret.write_bytes(b'garbage synthetic sqlite bytes')
            export = lifecycle.PilotTenantDataLifecycle(
                corrupt_no_secret, now=lambda: T0).export_tenant(TENANT_A)
            self.assertFalse(export['ok'])
            self.assertEqual(export['errors'][0]['reason'],
                             lifecycle.REASON_STORE_CORRUPT)

    def test_reopen_keeps_private_modes_and_tenant_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data_dir = base / 'pilot-startup-data'
            old_umask = os.umask(0o000)
            try:
                prepare_private_directory(data_dir)
                auth_path = data_dir / 'auth.sqlite3'
                pilot_path = data_dir / 'pilot.sqlite3'
                auth = TenantAuthStore(
                    str(auth_path), iterations=1000, now=lambda: CLOCK)
                pilot = PilotStore(pilot_path)
                audit = TenantAuditLog(pilot_path, now=lambda: CLOCK)
                mirror_store = mirror.PilotTenantAuditMirror(
                    str(pilot_path), now=lambda: CLOCK)
                signal_store = watcher.PilotSignalWatcherRegistry(
                    str(pilot_path), now=lambda: CLOCK)
                try:
                    tenant_a = auth.create_tenant('Synthetic A551 Alpha')
                    tenant_b = auth.create_tenant('Synthetic A551 Bravo')
                    auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
                    auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'admin')
                    pilot.insert_readings(
                        tenant_a, [reading('site-alpha', 185000)],
                        actor=EMAIL_A, source='manual')
                    pilot.insert_readings(
                        tenant_b, [reading('site-bravo', 195000)],
                        actor=EMAIL_B, source='manual')
                    audit.append(
                        tenant_a, 'synthetic-a551', 'synthetic_alpha_event',
                        entity_id='entity-alpha', detail={'marker': 'alpha'})
                    audit.append(
                        tenant_b, 'synthetic-a551', 'synthetic_bravo_event',
                        entity_id='entity-bravo', detail={'marker': 'bravo'})
                    mirror_store.append_event(
                        tenant_a, source_module='pilot_signal_watcher',
                        source_event_id='a551-1', action='state_changed',
                        actor='synthetic-a551', at=T0,
                        detail={'from_state': 'detected',
                                'to_state': 'active'})
                    mirror_store.append_event(
                        tenant_b, source_module='pilot_signal_watcher',
                        source_event_id='a551-1', action='state_changed',
                        actor='synthetic-a551', at=T0,
                        detail={'from_state': 'detected',
                                'to_state': 'cancelled'})
                    signal_store.ingest_deterministic(
                        tenant_a, 'unstructured_notice',
                        {'text': 'Synthetic alpha escorted-only Brand Highway.'},
                        corridor_labels=['Brand Highway'],
                        source_label='Synthetic source',
                        licence_label='Synthetic licence',
                        actor='synthetic-a551')
                    signal_store.ingest_deterministic(
                        tenant_b, 'unstructured_notice',
                        {'text': 'Synthetic bravo shoulder scouring Brand Highway.'},
                        corridor_labels=['Brand Highway'],
                        source_label='Synthetic source',
                        licence_label='Synthetic licence',
                        actor='synthetic-a551')
                finally:
                    auth.close()
                    pilot.close()
                    audit.close()
                    mirror_store.close()
                    signal_store.close()
                self.assertEqual(mode(data_dir), 0o700)
                self.assertEqual(mode(auth_path), 0o600)
                self.assertEqual(mode(pilot_path), 0o600)
                self.assertFalse(auth_path.is_symlink())
                self.assertFalse(pilot_path.is_symlink())

                # Reopen: private modes preserved and tenant isolation holds.
                auth2 = TenantAuthStore(
                    str(auth_path), iterations=1000, now=lambda: CLOCK)
                pilot2 = PilotStore(pilot_path)
                audit2 = TenantAuditLog(pilot_path, now=lambda: CLOCK)
                mirror2 = mirror.PilotTenantAuditMirror(
                    str(pilot_path), now=lambda: CLOCK)
                signal2 = watcher.PilotSignalWatcherRegistry(
                    str(pilot_path), now=lambda: CLOCK)
                try:
                    self.assertEqual(mode(data_dir), 0o700)
                    self.assertEqual(mode(auth_path), 0o600)
                    self.assertEqual(mode(pilot_path), 0o600)
                    token_a, principal_a = auth2.authenticate(
                        EMAIL_A, PASSWORD_A)
                    token_b, principal_b = auth2.authenticate(
                        EMAIL_B, PASSWORD_B)
                    self.assertEqual(principal_a['tenant_id'], tenant_a)
                    self.assertEqual(principal_b['tenant_id'], tenant_b)
                    self.assertEqual(
                        auth2.resolve_session(token_a)['tenant_id'], tenant_a)
                    self.assertEqual(
                        auth2.resolve_session(token_b)['tenant_id'], tenant_b)
                    auth2.require_tenant(principal_a, tenant_a)
                    with self.assertRaises(AuthError):
                        auth2.require_tenant(principal_a, tenant_b)
                    with self.assertRaises(AuthError):
                        auth2.require_tenant(principal_b, tenant_a)
                    rows_a = pilot2.list_readings(tenant_a)
                    rows_b = pilot2.list_readings(tenant_b)
                    self.assertEqual([r['site_id'] for r in rows_a],
                                     ['site-alpha'])
                    self.assertEqual([r['site_id'] for r in rows_b],
                                     ['site-bravo'])
                    self.assertEqual(
                        [r['tenant_id'] for r in rows_a], [tenant_a])
                    self.assertEqual(
                        [r['tenant_id'] for r in rows_b], [tenant_b])
                    self.assertEqual(
                        [item['action'] for item in audit2.query(tenant_a)],
                        ['synthetic_alpha_event'])
                    self.assertEqual(
                        [item['action'] for item in audit2.query(tenant_b)],
                        ['synthetic_bravo_event'])
                    self.assertTrue(audit2.verify_chain()['ok'])
                    self.assertTrue(mirror2.verify_chain(tenant_a)['ok'])
                    self.assertTrue(mirror2.verify_chain(tenant_b)['ok'])
                    self.assertEqual(
                        [e['tenant_id'] for e in mirror2.list_events(
                            tenant_a)['items']], [tenant_a])
                    self.assertEqual(
                        [e['tenant_id'] for e in mirror2.list_events(
                            tenant_b)['items']], [tenant_b])
                    signals_a = signal2.list_signals(tenant_a)
                    signals_b = signal2.list_signals(tenant_b)
                    self.assertEqual(len(signals_a), 1)
                    self.assertEqual(len(signals_b), 1)
                    self.assertEqual(signals_a[0]['tenant_id'], tenant_a)
                    self.assertEqual(signals_b[0]['tenant_id'], tenant_b)
                    self.assertIsNone(signal2.get_signal(
                        tenant_b, signals_a[0]['signal_id']))
                finally:
                    auth2.close()
                    pilot2.close()
                    audit2.close()
                    mirror2.close()
                    signal2.close()
            finally:
                os.umask(old_umask)

    def test_startup_service_directory_modes_and_symlink_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / f'target-{SECRET_MARKER}'
            target.mkdir(mode=0o755)
            (target / 'sentinel.txt').write_text('synthetic-untouched')
            sentinel_before = (target / 'sentinel.txt').read_bytes()
            link = base / f'startup-{PII_EMAIL}'
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(ValueError) as caught:
                MiningService(str(link), '', auth_iterations=1000)
            self.assertEqual(str(caught.exception),
                             'Private data directory must not be a symlink')
            self.assert_no_sentinel_echo(caught.exception)
            self.assertEqual((target / 'sentinel.txt').read_bytes(),
                             sentinel_before)

            data_dir = base / 'service-data'
            data_dir.mkdir()
            os.chmod(data_dir, 0o755)
            old_umask = os.umask(0o000)
            try:
                service = MiningService(
                    str(data_dir), '', auth_iterations=1000)
                try:
                    self.assertEqual(mode(data_dir), 0o700)
                    self.assertEqual(mode(data_dir / 'auth.sqlite3'), 0o600)
                    self.assertEqual(mode(data_dir / 'pilot.sqlite3'), 0o600)
                finally:
                    service.close()
                self.assertEqual(mode(data_dir), 0o700)
                self.assertEqual(mode(data_dir / 'auth.sqlite3'), 0o600)
                self.assertEqual(mode(data_dir / 'pilot.sqlite3'), 0o600)
            finally:
                os.umask(old_umask)


if __name__ == '__main__':
    unittest.main()

"""Recovery drills use generated, non-personal fixture rows exclusively."""
from pathlib import Path
import json
import errno
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline.sqlite_backup import (
    BackupError, SnapshotPublishedError, backup_database, restore_database, verify_database,
)


class SQLiteBackupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "synthetic.sqlite3"
        with sqlite3.connect(self.source) as connection:
            connection.executescript(
                "CREATE TABLE readings(id INTEGER PRIMARY KEY, litres INTEGER);"
                "INSERT INTO readings VALUES(1, 1200); PRAGMA user_version=7;"
            )
        self.target = self.root / "snapshot.sqlite3"

    def assert_no_partial(self):
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.glob(".sqlite-backup-*")), [])

    def test_round_trip_integrity_schema_and_synthetic_rows(self):
        result = backup_database(self.source, self.target)
        self.assertEqual(result, {"integrity": "ok", "table_count": 1, "user_version": 7})
        restored = self.root / "restored.sqlite3"
        self.assertEqual(restore_database(self.target, restored), result)
        with sqlite3.connect(restored) as connection:
            self.assertEqual(connection.execute("SELECT * FROM readings").fetchall(),
                             [(1, 1200)])
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.glob(".sqlite-backup-*")), [])

    def test_wal_commits_included_uncommitted_changes_excluded(self):
        connection = sqlite3.connect(self.source)
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        connection.execute("INSERT INTO readings VALUES(2, 2400)")
        connection.commit()
        self.assertGreater(Path(str(self.source) + "-wal").stat().st_size, 0)
        connection.execute("INSERT INTO readings VALUES(3, 3600)")
        backup_database(self.source, self.target)
        with sqlite3.connect(self.target) as snapshot:
            self.assertEqual(snapshot.execute("SELECT * FROM readings ORDER BY id").fetchall(),
                             [(1, 1200), (2, 2400)])
        connection.rollback()

    def test_existing_target_and_dangling_symlink_not_overwritten(self):
        self.target.write_bytes(b"existing synthetic sentinel")
        with self.assertRaises(FileExistsError):
            backup_database(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"existing synthetic sentinel")
        self.target.unlink()
        self.target.symlink_to(self.root / "absent")
        with self.assertRaises(FileExistsError):
            backup_database(self.source, self.target)
        self.assertTrue(self.target.is_symlink())

    def test_restore_refuses_existing_target(self):
        backup_database(self.source, self.target)
        with self.assertRaises(FileExistsError):
            restore_database(self.source, self.target)

    def test_existing_sidecar_rejected(self):
        Path(str(self.target) + "-wal").write_bytes(b"synthetic sentinel")
        with self.assertRaises(FileExistsError):
            backup_database(self.source, self.target)
        self.assert_no_partial()

    def test_missing_source_is_not_created(self):
        missing = self.root / "missing.sqlite3"
        with self.assertRaises(FileNotFoundError):
            backup_database(missing, self.target)
        self.assertFalse(missing.exists())
        self.assert_no_partial()

    def test_corruption_rejected_and_cleaned_up(self):
        self.source.write_bytes(b"not a SQLite database")
        with self.assertRaises(sqlite3.DatabaseError):
            backup_database(self.source, self.target)
        with self.assertRaises(sqlite3.DatabaseError):
            restore_database(self.source, self.target)
        self.assert_no_partial()

    def test_verification_failure_cleans_up(self):
        with patch("corridor_lifeline.sqlite_backup.verify_database",
                   side_effect=BackupError("synthetic failure")):
            with self.assertRaises(BackupError):
                backup_database(self.source, self.target)
        self.assert_no_partial()

    def test_publication_race_preserves_other_target(self):
        def competing_publish(temporary, target):
            Path(target).write_bytes(b"competing synthetic sentinel")
            raise FileExistsError("synthetic race")
        with patch("corridor_lifeline.sqlite_backup.os.link",
                   side_effect=competing_publish):
            with self.assertRaises(FileExistsError):
                backup_database(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"competing synthetic sentinel")
        self.assertEqual(list(self.root.glob(".sqlite-backup-*")), [])

    def test_deadline_failure_cleans_up(self):
        with patch("corridor_lifeline.sqlite_backup.time.monotonic", side_effect=[0, 2]):
            with self.assertRaises(BackupError):
                backup_database(self.source, self.target, timeout_seconds=1)
        self.assert_no_partial()

    def test_invalid_allowance(self):
        for value in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                backup_database(self.source, self.target, timeout_seconds=value)
        self.assert_no_partial()

    def test_snapshot_file_then_parent_directory_are_fsynced(self):
        kinds = []
        fsync = os.fsync

        def record(fd):
            kinds.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
            fsync(fd)

        with patch("corridor_lifeline.sqlite_backup.os.fsync", side_effect=record):
            backup_database(self.source, self.target)
        self.assertEqual(kinds, ["file", "directory"])
        self.assertEqual(list(self.root.glob(".sqlite-backup-*")), [])

    def test_post_publication_cleanup_fault_preserves_verified_target(self):
        unlink = Path.unlink

        def fail_temporary(path, *args, **kwargs):
            if path.name.startswith(".sqlite-backup-") and path.suffix == ".sqlite3":
                raise PermissionError("synthetic cleanup fault")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_temporary):
            with self.assertRaises(SnapshotPublishedError) as outcome:
                backup_database(self.source, self.target)
        self.assertTrue(outcome.exception.published)
        self.assertTrue(outcome.exception.directory_synced)
        self.assertFalse(outcome.exception.cleanup_complete)
        self.assertEqual(verify_database(self.target)["integrity"], "ok")
        leftovers = list(self.root.glob(".sqlite-backup-*"))
        self.assertEqual(len(leftovers), 1)
        self.assertEqual(leftovers[0].stat().st_ino, self.target.stat().st_ino)

    def test_directory_fsync_unsupported_or_failed_is_explicit_published_outcome(self):
        for code in (errno.EINVAL, errno.ENOTSUP, errno.EIO):
            with self.subTest(code=code):
                with patch("corridor_lifeline.sqlite_backup._sync_directory",
                           side_effect=OSError(code, "synthetic directory fsync fault")):
                    with self.assertRaises(SnapshotPublishedError) as outcome:
                        backup_database(self.source, self.target)
                self.assertTrue(outcome.exception.published)
                self.assertFalse(outcome.exception.directory_synced)
                self.assertTrue(outcome.exception.cleanup_complete)
                self.assertEqual(verify_database(self.target)["integrity"], "ok")
                self.assertEqual(list(self.root.glob(".sqlite-backup-*")), [])
                self.target.unlink()

    def test_pre_publication_fsync_failure_cleans_up(self):
        with patch("corridor_lifeline.sqlite_backup.os.fsync",
                   side_effect=OSError("synthetic file fsync fault")):
            with self.assertRaises(OSError):
                backup_database(self.source, self.target)
        self.assert_no_partial()

    def test_directory_descriptor_closed_when_fsync_fails(self):
        directory_fds = []
        fsync = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directory_fds.append(fd)
                raise OSError(errno.EINVAL, "synthetic unsupported directory fsync")
            fsync(fd)

        with patch("corridor_lifeline.sqlite_backup.os.fsync", side_effect=fail_directory):
            with self.assertRaises(SnapshotPublishedError):
                backup_database(self.source, self.target)
        self.assertEqual(len(directory_fds), 1)
        with self.assertRaises(OSError):
            os.fstat(directory_fds[0])
        self.assertEqual(verify_database(self.target)["integrity"], "ok")

    def test_combined_post_publication_faults_report_both_outcomes(self):
        with patch("corridor_lifeline.sqlite_backup._cleanup", return_value=False):
            with patch("corridor_lifeline.sqlite_backup._sync_directory",
                       side_effect=OSError("synthetic directory fault")):
                with self.assertRaises(SnapshotPublishedError) as outcome:
                    backup_database(self.source, self.target)
        self.assertTrue(outcome.exception.published)
        self.assertFalse(outcome.exception.directory_synced)
        self.assertFalse(outcome.exception.cleanup_complete)
        self.assertEqual(verify_database(self.target)["integrity"], "ok")

    def test_integrity_failure_and_cleanup_failure_never_report_success(self):
        with patch("corridor_lifeline.sqlite_backup.verify_database",
                   side_effect=BackupError("synthetic integrity failure")):
            with patch("corridor_lifeline.sqlite_backup._cleanup", return_value=False):
                with self.assertRaises(BackupError) as outcome:
                    backup_database(self.source, self.target)
        self.assertFalse(self.target.exists())
        self.assertNotIsInstance(outcome.exception, SnapshotPublishedError)
        self.assertIsInstance(outcome.exception.__cause__, BackupError)
        self.assertEqual(str(outcome.exception.__cause__), "synthetic integrity failure")

    def test_cli_reports_published_but_unconfirmed_durability_as_nonzero(self):
        from corridor_lifeline import mining_admin
        arguments = ["mining_admin", "backup", "--database", str(self.source),
                     "--file", str(self.target)]
        with patch.object(sys, "argv", arguments):
            with patch("corridor_lifeline.sqlite_backup._sync_directory",
                       side_effect=OSError(errno.ENOTSUP, "synthetic unsupported fsync")):
                with patch("sys.stderr") as stderr:
                    with self.assertRaises(SystemExit) as outcome:
                        mining_admin.main()
        self.assertEqual(outcome.exception.code, 1)
        self.assertTrue(any("Snapshot published and integrity verified" in str(call)
                            for call in stderr.write.call_args_list))
        self.assertEqual(verify_database(self.target)["integrity"], "ok")

    def test_existing_admin_cli_synthetic_backup_restore_drill(self):
        def run(*arguments):
            return subprocess.run(
                [sys.executable, "-m", "corridor_lifeline.mining_admin", *arguments],
                capture_output=True, text=True, check=False,
            )
        backup = run("backup", "--database", str(self.source), "--file", str(self.target))
        self.assertEqual(backup.returncode, 0, backup.stderr)
        receipt = json.loads(backup.stdout)
        self.assertEqual(receipt["integrity"], "ok")
        self.assertFalse(receipt["encrypted"])
        self.assertEqual(len(receipt["sha256"]), 64)
        restored = self.root / "cli-restored.sqlite3"
        recovery = run("restore", "--database", str(restored), "--file", str(self.target))
        self.assertEqual(recovery.returncode, 0, recovery.stderr)
        self.assertEqual(json.loads(recovery.stdout)["sha256"], receipt["sha256"])
        self.assertEqual(verify_database(restored)["integrity"], "ok")
        before = restored.read_bytes()
        refused = run("restore", "--database", str(restored), "--file", str(self.target))
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(restored.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

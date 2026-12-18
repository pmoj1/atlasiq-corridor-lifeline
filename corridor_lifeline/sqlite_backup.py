"""Explicit local SQLite snapshots; no scheduling, credentials or service access.

Callers must select authorized sources and a trusted destination directory.
SQLite's online backup API includes committed WAL pages, unlike copying a file.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from contextlib import closing


class BackupError(RuntimeError):
    """A snapshot failed verification or exceeded its time allowance."""


class SnapshotPublishedError(BackupError):
    """Verified target exists; do not blindly retry or remove that target."""

    published = True

    def __init__(self, *, directory_synced: bool, cleanup_complete: bool):
        self.directory_synced = directory_synced
        self.cleanup_complete = cleanup_complete
        details = []
        if not directory_synced:
            details.append("directory fsync unconfirmed (possibly unsupported)")
        if not cleanup_complete:
            details.append("temporary cleanup incomplete")
        super().__init__("Snapshot published and integrity verified; " + "; ".join(details))


def _cleanup(temporary: Path) -> bool:
    complete = True
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(temporary) + suffix).unlink(missing_ok=True)
        except OSError:
            complete = False
    return complete


def _sync_directory(directory: Path) -> None:
    # Some platforms/filesystems reject directory open/fsync. Do not silently
    # downgrade durability: the caller reports an explicit published outcome.
    fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _reader(path: Path) -> sqlite3.Connection:
    # mode=ro prevents a typo from creating an empty source database.
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro",
                           uri=True, timeout=0.1)


def verify_database(path: str | Path) -> dict[str, int | str]:
    """Check structural integrity without returning application rows or schema."""
    with closing(_reader(Path(path))) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("SQLite integrity verification failed")
        return {
            "integrity": "ok",
            "table_count": connection.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0],
            "user_version": connection.execute("PRAGMA user_version").fetchone()[0],
        }


def backup_database(source: str | Path, target: str | Path, *,
                    timeout_seconds: float = 30.0) -> dict[str, int | str]:
    """Publish a verified, mode-0600 snapshot without replacing any target.

    Parent directories must already exist and be trusted (not adversary-writable).
    A same-directory temporary file is verified, flushed, then hard-linked into
    place atomically with no-clobber semantics. Filesystems must support links.
    The deadline bounds backup progress/busy retries, not integrity-check runtime.
    Success also requires cleanup and parent-directory fsync. Unsupported fsync
    or cleanup failure raises SnapshotPublishedError with explicit outcome flags;
    the verified target remains. This is not a hardware/power-loss recovery proof.
    """
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be finite and positive")
    source, target = Path(source), Path(target)
    # lexists also catches dangling symlinks; stale sidecars must not be reused.
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.lexists(str(target) + suffix):
            raise FileExistsError("Snapshot target or sidecar already exists")
    with closing(_reader(source)) as reader:
        fd, name = tempfile.mkstemp(prefix=".sqlite-backup-", suffix=".sqlite3",
                                    dir=target.parent)
        temporary = Path(name)
        try:
            os.close(fd)
            deadline = time.monotonic() + timeout_seconds

            def progress(status: int, remaining: int, total: int) -> None:
                if time.monotonic() >= deadline:
                    raise BackupError("SQLite backup time allowance exceeded")

            with closing(sqlite3.connect(temporary)) as writer:
                reader.backup(writer, pages=128, progress=progress, sleep=0.01)
                writer.execute("PRAGMA journal_mode=DELETE")
            result = verify_database(temporary)
            with temporary.open("rb") as stream:
                os.fsync(stream.fileno())
            os.link(temporary, target)  # Atomic failure if target appeared meanwhile.
        except BaseException as error:
            if not _cleanup(temporary):
                raise BackupError(
                    "Snapshot not published; temporary cleanup incomplete"
                ) from error
            raise
        cleanup_complete = _cleanup(temporary)
        directory_synced = False
        try:
            _sync_directory(target.parent)
            directory_synced = True
        except OSError:
            pass
        if not directory_synced or not cleanup_complete:
            raise SnapshotPublishedError(
                directory_synced=directory_synced,
                cleanup_complete=cleanup_complete,
            )
        return result


def restore_database(snapshot: str | Path, target: str | Path, *,
                     timeout_seconds: float = 30.0) -> dict[str, int | str]:
    """Restore to a NEW offline path, verifying both snapshot and restored copy.

    This does not stop a service, replace an active database, or validate business
    semantics. The caller must separately arrange an authorized recovery cutover.
    """
    verify_database(snapshot)
    return backup_database(snapshot, target, timeout_seconds=timeout_seconds)

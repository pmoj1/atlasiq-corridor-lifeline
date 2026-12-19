"""Coherent local backup/restore for the pilot SQLite data set (stdlib only).

A pilot restore needs both ``auth.sqlite3`` (accounts, sessions, auth audit)
and ``pilot.sqlite3`` (readings, pilot audit), plus the legacy ledger when it
exists so the complete data directory remains consistent. Each file is
snapshotted through SQLite's online backup API (committed WAL pages included),
integrity-checked and recorded with a SHA-256 in a small manifest. The
manifest deliberately contains no credentials, emails, readings or audit rows.

Restore is strictly new-path only: it verifies every snapshot hash and schema
before creating the target directory, and it never overwrites an existing
path. Snapshots are NOT encrypted (receipts report ``encrypted: false``);
approved storage/encryption remains an operator responsibility.

Usage:
    python -m corridor_lifeline.pilot_backup backup \
        --data-dir output/mining --backup-dir /approved/snapshot-dir
    python -m corridor_lifeline.pilot_backup restore \
        --backup-dir /approved/snapshot-dir --target-dir /isolated/restore-check
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from datetime import datetime, timezone

from .sqlite_backup import (
    BackupError, SnapshotPublishedError, _sync_directory, backup_database,
    restore_database, verify_database,
)

MANIFEST_NAME = 'manifest.json'
MANIFEST_FORMAT = 'atlasiq-pilot-backup'
MANIFEST_VERSION = 1
PILOT_DATABASES = ('auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3')
REQUIRED_DATABASES = ('auth.sqlite3', 'pilot.sqlite3')
_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _write_manifest(path, manifest):
    raw = (json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')
    temporary = path.parent / ('.' + path.name + '.tmp')
    if os.path.lexists(temporary):
        raise FileExistsError('Manifest temporary path already exists')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        os.replace(temporary, path)
        _sync_directory(path.parent)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _cleanup_directory(directory):
    """Remove only a directory this process just created and its flat files."""
    try:
        for entry in Path(directory).iterdir():
            for suffix in ('', '-wal', '-shm', '-journal'):
                try:
                    Path(str(entry) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
        Path(directory).rmdir()
    except OSError:
        pass


def backup_pilot_data(data_dir, backup_dir, *, timeout_seconds=30.0):
    """Write a verified snapshot set and manifest into a new directory."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be finite and positive')
    source, target = Path(data_dir), Path(backup_dir)
    if not source.is_dir():
        raise ValueError('Pilot data directory does not exist')
    if target.exists() or target.is_symlink():
        raise FileExistsError('Backup directory already exists')
    selected = []
    for name in PILOT_DATABASES:
        path = source / name
        if name in REQUIRED_DATABASES:
            if not path.is_file() or path.is_symlink():
                raise ValueError('Required pilot database is missing: ' + name)
            selected.append(name)
        elif path.is_file() and not path.is_symlink():
            selected.append(name)
        elif os.path.lexists(path):
            raise ValueError('Pilot database must be a regular file: ' + name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(mode=0o700)
    files = {}
    try:
        for name in selected:
            result = backup_database(source / name, target / name,
                                     timeout_seconds=timeout_seconds)
            files[name] = {
                'sha256': _sha256(target / name),
                'size_bytes': (target / name).stat().st_size,
                'integrity': result['integrity'],
                'table_count': result['table_count'],
                'user_version': result['user_version'],
            }
        created_at = datetime.now(timezone.utc).isoformat()
        manifest = {
            'format': MANIFEST_FORMAT,
            'version': MANIFEST_VERSION,
            'created_at': created_at,
            'encrypted': False,
            'files': files,
        }
        _write_manifest(target / MANIFEST_NAME, manifest)
        return {
            'backup_dir': str(target),
            'manifest': MANIFEST_NAME,
            'created_at': created_at,
            'encrypted': False,
            'files': files,
        }
    except SnapshotPublishedError:
        raise
    except BaseException:
        _cleanup_directory(target)
        raise


def _read_manifest(backup_dir):
    manifest_path = backup_dir / MANIFEST_NAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise BackupError('Backup manifest is missing or not a regular file')
    if manifest_path.stat().st_size > 1_000_000:
        raise BackupError('Backup manifest is unexpectedly large')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError):
        raise BackupError('Backup manifest is unreadable') from None
    if not isinstance(manifest, dict) or manifest.get('format') != MANIFEST_FORMAT:
        raise BackupError('Backup manifest format is not supported')
    if manifest.get('version') != MANIFEST_VERSION:
        raise BackupError('Backup manifest version is not supported')
    if manifest.get('encrypted') is not False:
        raise BackupError('Backup manifest must declare encrypted: false for this helper')
    files = manifest.get('files')
    if not isinstance(files, dict):
        raise BackupError('Backup manifest file list is invalid')
    if not set(REQUIRED_DATABASES) <= set(files):
        raise BackupError('Backup set is incomplete: auth.sqlite3 and pilot.sqlite3 are required')
    if not set(files) <= set(PILOT_DATABASES):
        raise BackupError('Backup manifest contains an unexpected database name')
    cleaned = {}
    for name, entry in files.items():
        if not isinstance(entry, dict):
            raise BackupError('Backup manifest entry is invalid')
        digest = entry.get('sha256')
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise BackupError('Backup manifest hash is invalid')
        if entry.get('integrity') != 'ok':
            raise BackupError('Backup manifest does not record verified integrity')
        table_count = entry.get('table_count')
        user_version = entry.get('user_version')
        if (type(table_count) is not int or table_count < 0
                or type(user_version) is not int or user_version < 0):
            raise BackupError('Backup manifest verification metadata is invalid')
        cleaned[name] = entry
    return manifest, cleaned


def restore_pilot_data(backup_dir, target_dir, *, timeout_seconds=30.0):
    """Verify a snapshot set and restore it into a brand-new directory."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be finite and positive')
    source, target = Path(backup_dir), Path(target_dir)
    if not source.is_dir():
        raise ValueError('Backup directory does not exist')
    if target.exists() or target.is_symlink():
        raise FileExistsError('Restore target already exists')
    manifest, files = _read_manifest(source)
    # Verify every snapshot and hash BEFORE creating any target output.
    for name, entry in files.items():
        snapshot = source / name
        if not snapshot.is_file() or snapshot.is_symlink():
            raise BackupError('Backup snapshot is missing or not a regular file: ' + name)
        if _sha256(snapshot) != entry['sha256']:
            raise BackupError('Backup snapshot hash mismatch: ' + name)
        verified = verify_database(snapshot)
        if (verified['integrity'] != entry['integrity']
                or verified['table_count'] != entry['table_count']
                or verified['user_version'] != entry['user_version']):
            raise BackupError('Backup snapshot verification mismatch: ' + name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(mode=0o700)
    restored = {}
    try:
        for name, entry in files.items():
            result = restore_database(source / name, target / name,
                                      timeout_seconds=timeout_seconds)
            restored_digest = _sha256(target / name)
            if restored_digest != entry['sha256']:
                raise BackupError('Restored database hash mismatch: ' + name)
            restored[name] = {
                'sha256': restored_digest,
                'size_bytes': (target / name).stat().st_size,
                'integrity': result['integrity'],
                'table_count': result['table_count'],
                'user_version': result['user_version'],
            }
        return {
            'target_dir': str(target),
            'manifest': MANIFEST_NAME,
            'created_at': manifest['created_at'],
            'encrypted': False,
            'files': restored,
        }
    except SnapshotPublishedError:
        raise
    except BaseException:
        _cleanup_directory(target)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description='Backup/restore the pilot SQLite data set')
    commands = parser.add_subparsers(dest='command', required=True)
    backup = commands.add_parser('backup', help='Create a verified snapshot set')
    backup.add_argument('--data-dir', default=os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'))
    backup.add_argument('--backup-dir', required=True)
    restore = commands.add_parser('restore', help='Restore a snapshot set to a new directory')
    restore.add_argument('--backup-dir', required=True)
    restore.add_argument('--target-dir', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'backup':
            receipt = backup_pilot_data(args.data_dir, args.backup_dir)
        else:
            receipt = restore_pilot_data(args.backup_dir, args.target_dir)
        print(json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False))
    except (ValueError, OSError, sqlite3.Error, BackupError) as exc:
        parser.exit(1, 'Pilot database operation failed: ' + str(exc) + '\n')


if __name__ == '__main__':
    sys.exit(main())

"""Tenant-scoped pilot backup-verification registry backend (A327).

Audit of related existing backup/restore/audit code before this module
(2026-12-21):
- ``pilot_backup.py`` creates coherent local snapshot sets (``backup_pilot_data``)
  with SHA-256/integrity manifest metadata and restores into a new path
  (``restore_pilot_data``); it is a filesystem backup helper, not a persistent
  tenant registry of backup verification records, restore-test history,
  freshness/staleness evaluation or failure escalation flags.
- ``sqlite_backup.py`` performs local SQLite online backup/restore and
  ``verify_database`` integrity checks (``BackupError``); it is an offline
  file operation only.
- ``pilot_backup_drill.py`` (A292) runs a disposable synthetic backup->restore
  proof drill and prints a counts/checksums-only report; it is not a tenant
  store, does not persist per-tenant records, restore-test results, freshness
  checks or escalation flags, and is not wired into any service.
- ``tenant_audit.py`` and ``pilot_data.py``/``tenant_auth.py`` audit tables are
  append-only event logs, not a backup verification state registry;
  ``pilot_diagnostics.py`` and ``pilot_readiness_checks.py`` are support/service
  snapshots, not backup verification history. Existing backup restore tests
  prove the local file engine/drill, not a tenant-scoped verification registry.

No tenant backup-verification registry capability was found, so A327 adds ONE
new standalone stdlib-only backend module and tests without editing
``pilot_backup.py``, ``sqlite_backup.py``, ``pilot_backup_drill.py``,
``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Public contract:
- ``PilotBackupVerificationStore(path, *, now=None,
  max_verification_age_hours=24.0)`` stores records in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 dir; ``:memory:`` supported).
  Callers may pass the existing private ``pilot.sqlite3`` path for future
  wiring so existing backup sets include the tables without adding a database
  file. Every read/write is filtered by the caller-supplied ``tenant_id``;
  foreign and missing ids/queries are indistinguishable and no cross-tenant
  audit/test/record visibility exists.
- Tables (all append-only evidence tables protected by SQLite triggers):
  ``pilot_backup_verifications`` (primary key ``(tenant_id, backup_id)``:
  label, backup_created_at, registered_at/by, latest test summary, test/pass/
  fail counts, escalation_required/escalated_at/escalation_cleared_at),
  ``pilot_backup_restore_tests`` (append-only history: restore_test_id,
  backup_id, tested_at, result passed/failed, actor, optional finite
  non-negative restore_duration_seconds) and
  ``pilot_backup_verification_audit`` (append-only fixed-metadata audit rows:
  id, at, tenant_id, backup_id, actor, action, result — no titles/labels/notes/
  arbitrary detail/secrets).
- ``register_backup(tenant_id, backup_id=None, *, label='',
  backup_created_at=None, actor=None)`` validates clean tenant/id/label/actor,
  rejects secret-like text values, generates a bounded public id when omitted,
  records registered_at from the injected clock (or default current time),
  stores optional snapshot ``backup_created_at`` (default registered_at),
  initially has no restore test, and appends a ``backup_registered`` audit row.
  Duplicate own-tenant backup_id raises ``BackupVerificationConflict``; the
  same backup id in another tenant is independent.
- ``record_restore_test(tenant_id, backup_id, result, *, restore_test_id=None,
  actor=None, tested_at=None, restore_duration_seconds=None)`` appends an
  immutable history row and updates the own-tenant backup summary atomically:
  result must be ``passed`` or ``failed``; optional deterministic
  ``tested_at``/duration are validated; a failed result sets
  ``escalation_required=True`` and ``escalated_at=tested_at``; a passed result
  clears ``escalation_required=False`` and records
  ``escalation_cleared_at=tested_at`` (the failure remains in append-only test
  history and audit rows). Returns ``{'backup': public_record, 'test':
  test_record, 'audit': audit_record}``; missing/foreign backup id raises the
  same ``BackupVerificationNotFound`` without writing any test/audit row.
- ``get_backup``/``list_backups``/``list_restore_tests``/``list_audit`` are
  own-tenant public reads with deterministic ordering and bounded pagination;
  restore test history and audit rows are append-only (UPDATE/DELETE triggers
  abort).
- ``evaluate_freshness(tenant_id, backup_id, *, at=None,
  max_age_hours=None)`` and ``check_freshness(tenant_id, *, backup_id=None,
  at=None, max_age_hours=None)`` evaluate verification freshness deterministically
  with the injected clock (or explicit aware ``at``): freshness is ``untested``
  when no restore test exists, ``failed`` when the latest result failed,
  ``future`` when the latest passing test time is after the checked clock,
  ``stale`` when the latest passing test age exceeds the max age (exact boundary
  is fresh), else ``fresh``. Results include age hours, booleans
  is_fresh/is_stale/needs_attention, ``escalation_required`` and the latest test
  metadata; evaluation is read-only and never mutates records/audit. The
  aggregate form returns deterministic own-tenant counts and per-backup entries
  sorted by backup_id.
- No actual backup/restore/filesystem operation, network, email, provider,
  deployment, package-install or external action is performed by this module;
  it is a synthetic tests-only backend seam. Labels/actors/test ids/actions are
  bounded and secret-like strings are rejected without echoing the value; audit
  rows never carry free text. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

DEFAULT_MAX_VERIFICATION_AGE_HOURS = 24.0
RESTORE_TEST_RESULTS = ('passed', 'failed')
MAX_TENANT_ID_LENGTH = 200
MAX_BACKUP_ID_LENGTH = 128
MAX_TEST_ID_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_LABEL_LENGTH = 200
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
_BACKUP_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_RESTORE_TEST_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_backup_verifications (
    tenant_id TEXT NOT NULL,
    backup_id TEXT NOT NULL,
    label TEXT NOT NULL,
    backup_created_at TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    registered_by TEXT NOT NULL,
    last_test_at TEXT,
    last_test_result TEXT CHECK(last_test_result IN ('passed','failed') OR last_test_result IS NULL),
    last_test_id TEXT,
    test_count INTEGER NOT NULL DEFAULT 0 CHECK(test_count >= 0),
    pass_count INTEGER NOT NULL DEFAULT 0 CHECK(pass_count >= 0),
    fail_count INTEGER NOT NULL DEFAULT 0 CHECK(fail_count >= 0),
    escalation_required INTEGER NOT NULL DEFAULT 0 CHECK(escalation_required IN (0,1)),
    escalated_at TEXT,
    escalation_cleared_at TEXT,
    PRIMARY KEY(tenant_id, backup_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_backup_verif_tenant_registered
    ON pilot_backup_verifications(tenant_id, registered_at, backup_id);
CREATE TABLE IF NOT EXISTS pilot_backup_restore_tests (
    tenant_id TEXT NOT NULL,
    restore_test_id TEXT NOT NULL,
    backup_id TEXT NOT NULL,
    tested_at TEXT NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('passed','failed')),
    actor TEXT NOT NULL,
    restore_duration_seconds REAL,
    PRIMARY KEY(tenant_id, restore_test_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_backup_tests_tenant_backup
    ON pilot_backup_restore_tests(tenant_id, backup_id, tested_at);
CREATE TRIGGER IF NOT EXISTS trg_pilot_backup_tests_no_update
    BEFORE UPDATE ON pilot_backup_restore_tests
    BEGIN SELECT RAISE(ABORT, 'pilot_backup_restore_tests is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_backup_tests_no_delete
    BEFORE DELETE ON pilot_backup_restore_tests
    BEGIN SELECT RAISE(ABORT, 'pilot_backup_restore_tests is append-only'); END;
CREATE TABLE IF NOT EXISTS pilot_backup_verification_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    backup_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    result TEXT
);
CREATE INDEX IF NOT EXISTS idx_pilot_backup_verif_audit_tenant
    ON pilot_backup_verification_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_backup_audit_no_update
    BEFORE UPDATE ON pilot_backup_verification_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_backup_verification_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_backup_audit_no_delete
    BEFORE DELETE ON pilot_backup_verification_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_backup_verification_audit is append-only'); END;
"""


class BackupVerificationError(ValueError):
    """Safe base error for backup verification registry operations."""


class BackupVerificationValidationError(BackupVerificationError):
    """Invalid input/query/clock value (never echoes secret values)."""


class BackupVerificationNotFound(BackupVerificationError):
    """Own-tenant record not found (missing/foreign indistinguishable)."""


class BackupVerificationConflict(BackupVerificationError):
    """Backup or restore-test id already exists in this tenant."""


class BackupVerificationStorageError(BackupVerificationError):
    """Private SQLite registry storage is unavailable."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise BackupVerificationValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise BackupVerificationValidationError('tenant_id is invalid')
    return tenant_id


def _clean_backup_id(backup_id, *, allow_none=False):
    if backup_id is None and allow_none:
        return None
    if (not isinstance(backup_id, str) or not backup_id
            or len(backup_id) > MAX_BACKUP_ID_LENGTH
            or not _BACKUP_ID_RE.match(backup_id)):
        raise BackupVerificationValidationError('backup_id is invalid')
    return backup_id


def _clean_test_id(test_id, *, allow_none=False):
    if test_id is None and allow_none:
        return None
    if (not isinstance(test_id, str) or not test_id
            or len(test_id) > MAX_TEST_ID_LENGTH
            or not _RESTORE_TEST_ID_RE.match(test_id)):
        raise BackupVerificationValidationError('restore_test_id is invalid')
    return test_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise BackupVerificationValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise BackupVerificationValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise BackupVerificationValidationError(
            'actor must not contain secret values')
    return cleaned


def _clean_label(label):
    if label is None:
        return ''
    if not isinstance(label, str):
        raise BackupVerificationValidationError('label is invalid')
    cleaned = label.strip()
    if len(cleaned) > MAX_LABEL_LENGTH:
        raise BackupVerificationValidationError('label is too long')
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise BackupVerificationValidationError('label is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise BackupVerificationValidationError(
            'label must not contain secret values')
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise BackupVerificationValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise BackupVerificationValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise BackupVerificationValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise BackupVerificationValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise BackupVerificationValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise BackupVerificationValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BackupVerificationValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise BackupVerificationValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _validate_max_age(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BackupVerificationValidationError(
            'max_verification_age_hours must be a finite positive number')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise BackupVerificationValidationError(
            'max_verification_age_hours must be a finite positive number') from None
    if not math.isfinite(number) or number <= 0:
        raise BackupVerificationValidationError(
            'max_verification_age_hours must be a finite positive number')
    return number


def _validate_duration(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BackupVerificationValidationError(
            'restore_duration_seconds must be a non-negative finite number')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise BackupVerificationValidationError(
            'restore_duration_seconds must be a non-negative finite number') from None
    if not math.isfinite(number) or number < 0:
        raise BackupVerificationValidationError(
            'restore_duration_seconds must be a non-negative finite number')
    return number


def _clamp_limit(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_offset(value, maximum):
    try:
        return max(0, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotBackupVerificationStore:
    """Private SQLite-backed tenant-scoped backup verification registry."""

    def __init__(self, path, *, now=None,
                 max_verification_age_hours=DEFAULT_MAX_VERIFICATION_AGE_HOURS):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self.max_verification_age_hours = _validate_max_age(
            max_verification_age_hours)
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise BackupVerificationStorageError(
                'Backup verification storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise BackupVerificationStorageError(
                'Backup verification storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Verification clock')
        except Exception:
            raise BackupVerificationValidationError(
                'Verification clock is invalid') from None

    def _resolve_at(self, value, label='at'):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _backup_dict(row):
        return {
            'backup_id': row['backup_id'],
            'tenant_id': row['tenant_id'],
            'label': row['label'],
            'backup_created_at': row['backup_created_at'],
            'registered_at': row['registered_at'],
            'registered_by': row['registered_by'],
            'last_test_at': row['last_test_at'],
            'last_test_result': row['last_test_result'],
            'last_test_id': row['last_test_id'],
            'test_count': int(row['test_count']),
            'pass_count': int(row['pass_count']),
            'fail_count': int(row['fail_count']),
            'escalation_required': bool(row['escalation_required']),
            'escalated_at': row['escalated_at'],
            'escalation_cleared_at': row['escalation_cleared_at'],
        }

    @staticmethod
    def _test_dict(row):
        return {
            'restore_test_id': row['restore_test_id'],
            'tenant_id': row['tenant_id'],
            'backup_id': row['backup_id'],
            'tested_at': row['tested_at'],
            'result': row['result'],
            'actor': row['actor'],
            'restore_duration_seconds': row['restore_duration_seconds'],
        }

    @staticmethod
    def _audit_dict(row):
        return {
            'id': row['id'],
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'backup_id': row['backup_id'],
            'actor': row['actor'],
            'action': row['action'],
            'result': row['result'],
        }

    def _append_audit_locked(self, at, tenant_id, backup_id, actor, action,
                             result=None):
        self._db.execute(
            'INSERT INTO pilot_backup_verification_audit'
            '(at, tenant_id, backup_id, actor, action, result)'
            ' VALUES(?,?,?,?,?,?)',
            (at, tenant_id, backup_id, actor, action, result))
        row = self._db.execute(
            'SELECT id, at, tenant_id, backup_id, actor, action, result'
            ' FROM pilot_backup_verification_audit WHERE id=?',
            (self._db.execute('SELECT last_insert_rowid()').fetchone()[0],)
        ).fetchone()
        return self._audit_dict(row)

    def _fetch_backup_locked(self, tenant_id, backup_id):
        return self._db.execute(
            'SELECT * FROM pilot_backup_verifications'
            ' WHERE tenant_id=? AND backup_id=?',
            (tenant_id, backup_id)).fetchone()

    def register_backup(self, tenant_id, backup_id=None, *, label='',
                        backup_created_at=None, actor=None):
        tenant_id = _clean_tenant_id(tenant_id)
        backup_id = _clean_backup_id(backup_id, allow_none=True)
        if backup_id is None:
            backup_id = 'bkp_' + secrets.token_hex(8)
        label = _clean_label(label)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            registered = self._clock_instant()
            if backup_created_at is None:
                created = registered
            else:
                created = _coerce_instant(backup_created_at, 'backup_created_at')
            registered_iso = _iso(registered)
            created_iso = _iso(created)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._fetch_backup_locked(tenant_id, backup_id) is not None:
                    self._rollback_quietly()
                    raise BackupVerificationConflict(
                        'Backup verification record already exists')
                self._db.execute(
                    'INSERT INTO pilot_backup_verifications('
                    'tenant_id, backup_id, label, backup_created_at, registered_at,'
                    ' registered_by, last_test_at, last_test_result, last_test_id,'
                    ' test_count, pass_count, fail_count, escalation_required,'
                    ' escalated_at, escalation_cleared_at)'
                    " VALUES(?,?,?,?,?,?,NULL,NULL,NULL,0,0,0,0,NULL,NULL)",
                    (tenant_id, backup_id, label, created_iso, registered_iso, actor))
                audit = self._append_audit_locked(
                    registered_iso, tenant_id, backup_id, actor,
                    'backup_registered', None)
                row = self._fetch_backup_locked(tenant_id, backup_id)
                self._db.commit()
            except BackupVerificationConflict:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return {'backup': self._backup_dict(row), 'audit': audit}

    def record_restore_test(self, tenant_id, backup_id, result, *,
                            restore_test_id=None, actor=None, tested_at=None,
                            restore_duration_seconds=None):
        tenant_id = _clean_tenant_id(tenant_id)
        backup_id = _clean_backup_id(backup_id)
        if not isinstance(result, str) or result not in RESTORE_TEST_RESULTS:
            raise BackupVerificationValidationError(
                'result must be passed or failed')
        restore_test_id = _clean_test_id(restore_test_id, allow_none=True)
        if restore_test_id is None:
            restore_test_id = 'tst_' + secrets.token_hex(8)
        actor = _clean_actor(actor)
        duration = _validate_duration(restore_duration_seconds)
        with self._lock:
            self._require_open()
            tested = self._resolve_at(tested_at, 'tested_at')
            tested_iso = _iso(tested)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_backup_locked(tenant_id, backup_id)
                if existing is None:
                    self._rollback_quietly()
                    raise BackupVerificationNotFound(
                        'Backup verification record not found')
                duplicate = self._db.execute(
                    'SELECT 1 FROM pilot_backup_restore_tests'
                    ' WHERE tenant_id=? AND restore_test_id=?',
                    (tenant_id, restore_test_id)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise BackupVerificationConflict(
                        'Restore test already exists')
                self._db.execute(
                    'INSERT INTO pilot_backup_restore_tests('
                    'tenant_id, restore_test_id, backup_id, tested_at, result,'
                    ' actor, restore_duration_seconds) VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, restore_test_id, backup_id, tested_iso, result,
                     actor, duration))
                if result == 'passed':
                    self._db.execute(
                        'UPDATE pilot_backup_verifications SET last_test_at=?,'
                        ' last_test_result=?, last_test_id=?,'
                        ' test_count=test_count+1, pass_count=pass_count+1,'
                        ' escalation_required=0, escalation_cleared_at=?'
                        ' WHERE tenant_id=? AND backup_id=?',
                        (tested_iso, result, restore_test_id, tested_iso,
                         tenant_id, backup_id))
                    action = 'restore_test_passed'
                else:
                    self._db.execute(
                        'UPDATE pilot_backup_verifications SET last_test_at=?,'
                        ' last_test_result=?, last_test_id=?,'
                        ' test_count=test_count+1, fail_count=fail_count+1,'
                        ' escalation_required=1, escalated_at=?'
                        ' WHERE tenant_id=? AND backup_id=?',
                        (tested_iso, result, restore_test_id, tested_iso,
                         tenant_id, backup_id))
                    action = 'restore_test_failed'
                audit = self._append_audit_locked(
                    tested_iso, tenant_id, backup_id, actor, action, result)
                backup_row = self._fetch_backup_locked(tenant_id, backup_id)
                test_row = self._db.execute(
                    'SELECT * FROM pilot_backup_restore_tests'
                    ' WHERE tenant_id=? AND restore_test_id=?',
                    (tenant_id, restore_test_id)).fetchone()
                self._db.commit()
            except (BackupVerificationNotFound, BackupVerificationConflict):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return {
                'backup': self._backup_dict(backup_row),
                'test': self._test_dict(test_row),
                'audit': audit,
            }

    def get_backup(self, tenant_id, backup_id):
        tenant_id = _clean_tenant_id(tenant_id)
        backup_id = _clean_backup_id(backup_id)
        with self._lock:
            self._require_open()
            try:
                row = self._fetch_backup_locked(tenant_id, backup_id)
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return self._backup_dict(row) if row is not None else None

    def list_backups(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset, MAX_LIST_OFFSET)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_backup_verifications WHERE tenant_id=?'
                    ' ORDER BY registered_at DESC, backup_id ASC'
                    ' LIMIT ? OFFSET ?',
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return [self._backup_dict(row) for row in rows]

    def list_restore_tests(self, tenant_id, backup_id=None, *,
                           limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if backup_id is not None:
            backup_id = _clean_backup_id(backup_id)
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset, MAX_LIST_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if backup_id is not None:
            clauses.append('backup_id=?')
            params.append(backup_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_backup_restore_tests WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY tested_at DESC, restore_test_id DESC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return [self._test_dict(row) for row in rows]

    def list_audit(self, tenant_id, backup_id=None, *,
                   limit=DEFAULT_AUDIT_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if backup_id is not None:
            backup_id = _clean_backup_id(backup_id)
        limit = _clamp_limit(limit, DEFAULT_AUDIT_LIMIT, MAX_AUDIT_LIMIT)
        offset = _clamp_offset(offset, MAX_AUDIT_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if backup_id is not None:
            clauses.append('backup_id=?')
            params.append(backup_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT id, at, tenant_id, backup_id, actor, action, result'
                    ' FROM pilot_backup_verification_audit WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY id DESC LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            return [self._audit_dict(row) for row in rows]

    @staticmethod
    def _evaluate_row(row, *, checked: datetime, checked_iso, max_age_hours):
        last_at = row['last_test_at']
        last_result = row['last_test_result']
        age_hours = None
        parsed_last = None
        if last_at is not None:
            parsed_last = _coerce_instant(last_at, 'last_test_at')
            age_hours = (checked - parsed_last).total_seconds() / 3600.0
        escalation = bool(row['escalation_required'])
        if last_result is None or last_at is None:
            freshness = 'untested'
        elif last_result == 'failed':
            freshness = 'failed'
            escalation = True
        elif parsed_last > checked:
            freshness = 'future'
        elif age_hours > max_age_hours:
            freshness = 'stale'
        else:
            freshness = 'fresh'
        return {
            'tenant_id': row['tenant_id'],
            'backup_id': row['backup_id'],
            'checked_at': checked_iso,
            'max_age_hours': max_age_hours,
            'freshness': freshness,
            'is_fresh': freshness == 'fresh',
            'is_stale': freshness == 'stale',
            'needs_attention': freshness != 'fresh' or escalation,
            'escalation_required': escalation,
            'verification_age_hours': age_hours,
            'last_test_at': last_at,
            'last_test_result': last_result,
            'last_test_id': row['last_test_id'],
            'test_count': int(row['test_count']),
            'fail_count': int(row['fail_count']),
        }

    def evaluate_freshness(self, tenant_id, backup_id, *, at=None,
                           max_age_hours=None):
        tenant_id = _clean_tenant_id(tenant_id)
        backup_id = _clean_backup_id(backup_id)
        max_age = (self.max_verification_age_hours if max_age_hours is None
                   else _validate_max_age(max_age_hours))
        with self._lock:
            self._require_open()
            checked = self._resolve_at(at, 'at')
            try:
                row = self._fetch_backup_locked(tenant_id, backup_id)
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            if row is None:
                raise BackupVerificationNotFound(
                    'Backup verification record not found')
            return self._evaluate_row(
                row, checked=checked, checked_iso=_iso(checked),
                max_age_hours=max_age)

    def check_freshness(self, tenant_id, *, backup_id=None, at=None,
                        max_age_hours=None):
        if backup_id is not None:
            return self.evaluate_freshness(
                tenant_id, backup_id, at=at, max_age_hours=max_age_hours)
        tenant_id = _clean_tenant_id(tenant_id)
        max_age = (self.max_verification_age_hours if max_age_hours is None
                   else _validate_max_age(max_age_hours))
        with self._lock:
            self._require_open()
            checked = self._resolve_at(at, 'at')
            checked_iso = _iso(checked)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_backup_verifications WHERE tenant_id=?'
                    ' ORDER BY backup_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise BackupVerificationStorageError(
                    'Backup verification storage unavailable') from None
            evaluations = [
                self._evaluate_row(
                    row, checked=checked, checked_iso=checked_iso,
                    max_age_hours=max_age)
                for row in rows
            ]
        counts = {status: 0 for status in
                  ('fresh', 'stale', 'failed', 'untested', 'future')}
        for item in evaluations:
            counts[item['freshness']] += 1
        return {
            'tenant_id': tenant_id,
            'checked_at': checked_iso,
            'max_age_hours': max_age,
            'total_backups': len(evaluations),
            'fresh': counts['fresh'],
            'stale': counts['stale'],
            'failed': counts['failed'],
            'untested': counts['untested'],
            'future': counts['future'],
            'escalation_required_count': sum(
                1 for item in evaluations if item['escalation_required']),
            'needs_attention_count': sum(
                1 for item in evaluations if item['needs_attention']),
            'backups': evaluations,
        }


__all__ = [
    'DEFAULT_MAX_VERIFICATION_AGE_HOURS',
    'RESTORE_TEST_RESULTS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_BACKUP_ID_LENGTH',
    'MAX_TEST_ID_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_AUDIT_LIMIT',
    'MAX_AUDIT_LIMIT',
    'MAX_AUDIT_OFFSET',
    'BackupVerificationError',
    'BackupVerificationValidationError',
    'BackupVerificationNotFound',
    'BackupVerificationConflict',
    'BackupVerificationStorageError',
    'PilotBackupVerificationStore',
]

"""Tenant-scoped pilot scheduled-job / maintenance registry (A318, stdlib only).

Audit of existing code before this module (2026-12-21):
- ``pilot_event_outbox.py`` (A306) already defines deterministic capped
  exponential backoff helpers ``compute_backoff`` / ``backoff_schedule`` used by
  delivery retries; this module reuses ``compute_backoff`` and its default
  backoff values rather than duplicating the formula. The outbox is an
  append-only notification delivery queue, not a job registry.
- ``pilot_webhook_delivery.py`` (A310) records append-only delivery attempts;
  ``mining_jobs.py`` is an in-memory/ledger job manager bound to one
  ``MiningService`` for assessment jobs, not a tenant-scoped maintenance
  registry. ``pilot_retention.py`` explicitly documents no scheduler/automatic
  expiry job exists. ``global_intelligence.py``/``hazard_intelligence.py``/
  ``news_intelligence.py``/``open_operations.py``/``monitoring.py`` run local
  interval loops without persisted tenant-scoped due jobs, claims, leases or
  failure/backoff state. This new standalone module fills that gap; no existing
  live module or call site is edited and NO external calls are made.
- Table names are ``pilot_maintenance_jobs`` and ``pilot_maintenance_claims`` in
  a caller-supplied private SQLite file (0600; ``:memory:`` supported). Every
  operation requires a clean authenticated ``tenant_id`` and every query
  filters by it; same job/claim keys may be used independently by different
  tenants, while cross-tenant get/list/due/claim/complete calls cannot see or
  mutate another tenant's jobs (missing and foreign targets return None/generic
  results without existence or content leaks).

Contract summary:
- ``register_job(...)`` stores a job definition (``job_key`` unique per tenant,
  ``job_type`` label only, positive integer ``interval_seconds``, optional
  ``start_at``/``enabled``, ``max_attempts`` consecutive-failure limit, backoff
  parameters, bounded secret-free JSON ``metadata``) with initial status
  ``scheduled`` and ``next_due_at`` anchored to ``start_at`` (or registration
  ``now`` when omitted). ``get_job``/``list_jobs`` are tenant-scoped and
  deterministic (ordered by ``job_key``). ``set_job_enabled`` can pause/resume
  due eligibility without deleting state.
- ``compute_next_due_at(previous_due_at, interval_seconds, *, now)`` is a pure
  deterministic drift-free schedule helper: the next occurrence is
  ``previous_due_at + interval_seconds`` advanced in whole intervals until it
  is strictly greater than ``now`` (missed slots are skipped, not replayed).
  ``due_jobs`` returns enabled ``scheduled``/``failed`` jobs whose ``next_due_at
  <= now`` plus ``running`` jobs whose lease has expired, ordered by
  ``(next_due_at, job_key)``. No wall clock or sleep is used when an injected
  clock/``now`` is supplied.
- ``claim_job(tenant_id, job_key, claim_id, *, now=None, lease_seconds=...)``
  atomically claims a due job with ``BEGIN IMMEDIATE``: it inserts one claim
  row and moves the job to ``running`` with a lease. Repeating the same
  ``(tenant_id, claim_id)`` for the same job is an idempotent replay
  (``idempotent_replay=True``) that returns the existing claim without
  incrementing attempts, changing due time or creating a duplicate claim. A
  different claim id while an unexpired claim exists returns
  ``claimed=False, reason='already_claimed'``; an expired running claim may be
  reclaimed (old claim becomes ``expired``). A claim id already used for a
  different job in the same tenant raises a safe conflict; claim ids are
  scoped per tenant.
- ``succeed_job(...)``/``fail_job(...)`` require the active claim id and are
  idempotent for repeated completion reports of the same claim. Success resets
  consecutive failures, records success time and computes the next drift-free
  due time from the claim's scheduled occurrence. Failure increments the
  consecutive-failure count, stores a bounded secret-free error code/text, and
  either moves to ``failed`` with ``next_due_at = now + compute_backoff(n)`` or
  reaches ``dead`` after ``max_attempts`` consecutive failures (``next_due_at``
  None and no longer due). Stale/expired/completed mismatched claim ids raise a
  safe conflict and never mutate a newer claim. ``list_claims`` exposes
  tenant-scoped claim history for auditing/tests.
- The registry is pure bookkeeping: ``job_type`` values are labels and this
  module never executes a job, calls a network/provider/email service, sends
  notifications, touches deployment/secrets, or performs spending/signups.
  A future runner must claim first, perform its own local/approved work, then
  report success/failure with the same claim id; this lane adds no runner,
  HTTP/CLI route or existing-file edit.

Synthetic/local tests only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .pilot_event_outbox import (
    DEFAULT_BACKOFF_MULTIPLIER,
    DEFAULT_BASE_BACKOFF_SECONDS,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_MAX_BACKOFF_SECONDS,
    OutboxValidationError,
    compute_backoff,
)
from .tenant_auth import prepare_private_sqlite

JOBS_TABLE = 'pilot_maintenance_jobs'
CLAIMS_TABLE = 'pilot_maintenance_claims'
JOB_STATUSES = ('scheduled', 'running', 'failed', 'dead')
CLAIM_STATUSES = ('claimed', 'succeeded', 'failed', 'expired')
DUE_STATUSES = ('scheduled', 'failed')

DEFAULT_LEASE_SECONDS = 300.0
MAX_LEASE_SECONDS = 604_800.0
MAX_INTERVAL_SECONDS = 31_536_000
MAX_TENANT_ID_LENGTH = 200
MAX_JOB_KEY_LENGTH = 64
MAX_JOB_TYPE_LENGTH = 64
MAX_CLAIM_ID_LENGTH = 128
MAX_ERROR_CHARS = 240
MAX_METADATA_BYTES = 4096
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
DEFAULT_DUE_LIMIT = 100
MAX_DUE_LIMIT = 500
MAX_OFFSET = 100_000

_JOB_KEY_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_JOB_TYPE_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_CLAIM_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SENSITIVE_KEY = re.compile(
    r'(?i)(password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|credential|csrf)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {JOBS_TABLE} (
    tenant_id TEXT NOT NULL,
    job_key TEXT NOT NULL,
    job_type TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL CHECK(interval_seconds > 0),
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    status TEXT NOT NULL CHECK(status IN ('scheduled','running','failed','dead')),
    next_due_at REAL,
    last_run_at REAL,
    last_succeeded_at REAL,
    last_failed_at REAL,
    last_error TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK(consecutive_failures >= 0),
    total_claims INTEGER NOT NULL DEFAULT 0 CHECK(total_claims >= 0),
    max_attempts INTEGER NOT NULL CHECK(max_attempts >= 1),
    base_backoff_seconds REAL NOT NULL,
    backoff_multiplier REAL NOT NULL,
    max_backoff_seconds REAL NOT NULL,
    claim_id TEXT,
    claim_expires_at REAL,
    metadata TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(tenant_id, job_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_maintenance_jobs_due
    ON {JOBS_TABLE}(tenant_id, status, enabled, next_due_at, job_key);
CREATE TABLE IF NOT EXISTS {CLAIMS_TABLE} (
    tenant_id TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    job_key TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK(attempt >= 1),
    scheduled_for REAL NOT NULL,
    claimed_at REAL NOT NULL,
    lease_expires_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('claimed','succeeded','failed','expired')),
    completed_at REAL,
    error TEXT,
    backoff_seconds REAL,
    next_due_at REAL,
    PRIMARY KEY(tenant_id, claim_id),
    FOREIGN KEY(tenant_id, job_key)
        REFERENCES {JOBS_TABLE}(tenant_id, job_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_maintenance_claims_job
    ON {CLAIMS_TABLE}(tenant_id, job_key, attempt, claim_id);
"""


class MaintenanceError(ValueError):
    """Safe, secret-free maintenance registry error base."""


class MaintenanceValidationError(MaintenanceError):
    """Invalid tenant/job/claim/schedule/backoff/error/query input."""


class MaintenanceConflictError(MaintenanceError):
    """Safe conflict for duplicate/mismatched/stale job or claim operations."""


class MaintenanceStorageError(MaintenanceError):
    """Private SQLite maintenance storage unavailable and failed safely."""


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise MaintenanceValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_identifier(value, label, pattern, max_length):
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise MaintenanceValidationError(f'{label} is invalid')
    if value != value.strip() or _has_control(value):
        raise MaintenanceValidationError(f'{label} is invalid')
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise MaintenanceValidationError(f'{label} is invalid') from None
    if pattern.fullmatch(value) is None:
        raise MaintenanceValidationError(f'{label} is invalid')
    return value


def _clean_job_key(job_key):
    return _clean_identifier(
        job_key, 'Job key', _JOB_KEY_RE, MAX_JOB_KEY_LENGTH)


def _clean_job_type(job_type):
    return _clean_identifier(
        job_type, 'Job type', _JOB_TYPE_RE, MAX_JOB_TYPE_LENGTH)


def _clean_claim_id(claim_id):
    return _clean_identifier(
        claim_id, 'Claim id', _CLAIM_ID_RE, MAX_CLAIM_ID_LENGTH)


def _clean_interval(interval_seconds):
    if (not _is_int(interval_seconds)
            or not 1 <= interval_seconds <= MAX_INTERVAL_SECONDS):
        raise MaintenanceValidationError(
            f'interval_seconds must be an integer from 1 to {MAX_INTERVAL_SECONDS}')
    return int(interval_seconds)


def _clean_lease(lease_seconds):
    if (isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, (int, float))
            or not math.isfinite(float(lease_seconds))
            or not 0 < float(lease_seconds) <= MAX_LEASE_SECONDS):
        raise MaintenanceValidationError(
            f'lease_seconds must be a finite positive number up to {MAX_LEASE_SECONDS}')
    return float(lease_seconds)


def _clean_max_attempts(max_attempts):
    if not _is_int(max_attempts) or not 1 <= max_attempts <= 20:
        raise MaintenanceValidationError(
            'max_attempts must be an integer from 1 to 20')
    return int(max_attempts)


def _clean_backoff(base_seconds, multiplier, max_seconds):
    for name, value in (
        ('base_backoff_seconds', base_seconds),
        ('backoff_multiplier', multiplier),
        ('max_backoff_seconds', max_seconds),
    ):
        if (isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))):
            raise MaintenanceValidationError(f'{name} must be a finite number')
    base = float(base_seconds)
    mult = float(multiplier)
    cap = float(max_seconds)
    if base <= 0:
        raise MaintenanceValidationError('base_backoff_seconds must be positive')
    if mult < 1:
        raise MaintenanceValidationError('backoff_multiplier must be at least 1')
    if cap < base:
        raise MaintenanceValidationError(
            'max_backoff_seconds must be at least base_backoff_seconds')
    return base, mult, cap


def _clean_timestamp(value, label='timestamp'):
    if (isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))):
        raise MaintenanceValidationError(f'{label} must be a finite number')
    return float(value)


def _clean_error(error):
    if error is None:
        return None
    if not isinstance(error, str):
        raise MaintenanceValidationError('error must be text')
    cleaned = error.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_ERROR_CHARS:
        raise MaintenanceValidationError('error is too long')
    if _has_control(cleaned):
        raise MaintenanceValidationError('error contains control characters')
    if _SECRET_TEXT.search(cleaned):
        raise MaintenanceValidationError('error must not contain secret values')
    return cleaned


def _clean_metadata_value(value, depth=0):
    if depth > 5:
        raise MaintenanceValidationError('metadata is nested too deeply')
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise MaintenanceValidationError('metadata numbers must be finite')
        return value
    if isinstance(value, str):
        if len(value) > 1024 or _has_control(value):
            raise MaintenanceValidationError('metadata values are invalid')
        if _SECRET_TEXT.search(value):
            raise MaintenanceValidationError('metadata must not contain secret values')
        return value
    if isinstance(value, list):
        if len(value) > 100:
            raise MaintenanceValidationError('metadata lists are too long')
        return [_clean_metadata_value(item, depth + 1) for item in value]
    if isinstance(value, Mapping):
        if len(value) > 50:
            raise MaintenanceValidationError('metadata objects are too large')
        cleaned = {}
        for key, item in value.items():
            if (not isinstance(key, str) or not key or len(key) > 100
                    or _has_control(key)):
                raise MaintenanceValidationError('metadata keys are invalid')
            if _SENSITIVE_KEY.search(key):
                raise MaintenanceValidationError('metadata must not contain secret fields')
            cleaned[key] = _clean_metadata_value(item, depth + 1)
        return cleaned
    raise MaintenanceValidationError('metadata values are invalid')


def _clean_metadata(metadata):
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise MaintenanceValidationError('metadata must be an object')
    cleaned = _clean_metadata_value(metadata)
    try:
        raw = json.dumps(
            cleaned, sort_keys=True, allow_nan=False,
            separators=(',', ':'), ensure_ascii=False)
    except (TypeError, ValueError, OverflowError, UnicodeError):
        raise MaintenanceValidationError('metadata must be valid JSON data') from None
    try:
        encoded = raw.encode('utf-8')
    except UnicodeError:
        raise MaintenanceValidationError('metadata must be valid UTF-8') from None
    if len(encoded) > MAX_METADATA_BYTES:
        raise MaintenanceValidationError(
            f'metadata must be at most {MAX_METADATA_BYTES} bytes')
    return json.loads(raw)


def compute_next_due_at(previous_due_at, interval_seconds, *, now):
    """Pure drift-free next due time strictly after ``now``.

    Starts from ``previous_due_at + interval_seconds`` and advances in whole
    intervals until > ``now``; missed occurrences are skipped, never replayed.
    """
    previous = _clean_timestamp(previous_due_at, 'previous_due_at')
    current = _clean_timestamp(now, 'now')
    interval = _clean_interval(interval_seconds)
    candidate = previous + interval
    if candidate <= current:
        steps = math.floor((current - candidate) / interval) + 1
        candidate += steps * interval
    return float(candidate)


def _job_public(row):
    metadata = json.loads(row['metadata'])
    return {
        'tenant_id': row['tenant_id'],
        'job_key': row['job_key'],
        'job_type': row['job_type'],
        'interval_seconds': int(row['interval_seconds']),
        'enabled': bool(row['enabled']),
        'status': row['status'],
        'next_due_at': row['next_due_at'],
        'last_run_at': row['last_run_at'],
        'last_succeeded_at': row['last_succeeded_at'],
        'last_failed_at': row['last_failed_at'],
        'last_error': row['last_error'],
        'consecutive_failures': int(row['consecutive_failures']),
        'total_claims': int(row['total_claims']),
        'max_attempts': int(row['max_attempts']),
        'base_backoff_seconds': float(row['base_backoff_seconds']),
        'backoff_multiplier': float(row['backoff_multiplier']),
        'max_backoff_seconds': float(row['max_backoff_seconds']),
        'claim_id': row['claim_id'],
        'claim_expires_at': row['claim_expires_at'],
        'metadata': metadata,
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def _claim_public(row):
    return {
        'tenant_id': row['tenant_id'],
        'claim_id': row['claim_id'],
        'job_key': row['job_key'],
        'attempt': int(row['attempt']),
        'scheduled_for': row['scheduled_for'],
        'claimed_at': row['claimed_at'],
        'lease_expires_at': row['lease_expires_at'],
        'status': row['status'],
        'completed_at': row['completed_at'],
        'error': row['error'],
        'backoff_seconds': row['backoff_seconds'],
        'next_due_at': row['next_due_at'],
    }


def _claim_response(claimed, idempotent_replay, job_row, claim_row, reason=None):
    return {
        'claimed': bool(claimed),
        'idempotent_replay': bool(idempotent_replay),
        'reason': reason,
        'job': _job_public(job_row) if job_row is not None else None,
        'claim': _claim_public(claim_row) if claim_row is not None else None,
    }


def _completion_response(completed, idempotent_replay, status, next_due_at,
                         backoff_seconds, job_row, claim_row):
    return {
        'completed': bool(completed),
        'idempotent_replay': bool(idempotent_replay),
        'status': status,
        'next_due_at': next_due_at,
        'backoff_seconds': backoff_seconds,
        'job': _job_public(job_row),
        'claim': _claim_public(claim_row),
    }


def _clamp_limit(limit, default, maximum):
    try:
        return max(1, min(int(limit), maximum))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_offset(offset):
    try:
        return max(0, min(int(offset), MAX_OFFSET))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotMaintenanceJobRegistry:
    """Tenant-scoped persistent maintenance job registry and claim ledger."""

    def __init__(self, path, *, now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise MaintenanceValidationError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                str(path) if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, sqlite3.Error):
            raise MaintenanceStorageError(
                'Maintenance job storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def _require_open_locked(self):
        if self._closed:
            raise MaintenanceStorageError('Maintenance job storage unavailable')

    def _timestamp(self, now=None):
        if now is None:
            try:
                value = self._now()
            except Exception:
                raise MaintenanceValidationError('Maintenance clock is invalid') from None
        else:
            value = now
        return _clean_timestamp(value, 'now')

    def register_job(self, tenant_id, job_key, job_type, *, interval_seconds,
                     start_at=None, enabled=True, max_attempts=DEFAULT_MAX_ATTEMPTS,
                     base_backoff_seconds=DEFAULT_BASE_BACKOFF_SECONDS,
                     backoff_multiplier=DEFAULT_BACKOFF_MULTIPLIER,
                     max_backoff_seconds=DEFAULT_MAX_BACKOFF_SECONDS,
                     metadata=None, now=None):
        """Register one tenant-scoped job; duplicate tenant/job_key conflicts."""
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        job_type = _clean_job_type(job_type)
        interval_seconds = _clean_interval(interval_seconds)
        if type(enabled) is not bool:
            raise MaintenanceValidationError('enabled must be true or false')
        max_attempts = _clean_max_attempts(max_attempts)
        base, mult, cap = _clean_backoff(
            base_backoff_seconds, backoff_multiplier, max_backoff_seconds)
        metadata = _clean_metadata(metadata)
        current = self._timestamp(now)
        next_due = (current if start_at is None
                    else _clean_timestamp(start_at, 'start_at'))
        metadata_json = json.dumps(
            metadata, sort_keys=True, allow_nan=False,
            separators=(',', ':'), ensure_ascii=False)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT 1 FROM {JOBS_TABLE}'
                    ' WHERE tenant_id=? AND job_key=?',
                    (tenant_id, job_key)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise MaintenanceConflictError('Job already exists')
                self._db.execute(
                    f'INSERT INTO {JOBS_TABLE}'
                    '(tenant_id,job_key,job_type,interval_seconds,enabled,status,'
                    ' next_due_at,last_run_at,last_succeeded_at,last_failed_at,'
                    ' last_error,consecutive_failures,total_claims,max_attempts,'
                    ' base_backoff_seconds,backoff_multiplier,max_backoff_seconds,'
                    ' claim_id,claim_expires_at,metadata,created_at,updated_at)'
                    ' VALUES(?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,0,0,?,?,?,?,NULL,NULL,?,?,?)',
                    (tenant_id, job_key, job_type, interval_seconds,
                     1 if enabled else 0, 'scheduled', next_due,
                     max_attempts, base, mult, cap, metadata_json,
                     current, current))
                self._db.commit()
            except MaintenanceError:
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                (tenant_id, job_key)).fetchone()
        return _job_public(row)

    def get_job(self, tenant_id, job_key):
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                    (tenant_id, job_key)).fetchone()
            except sqlite3.Error:
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
        return _job_public(row) if row is not None else None

    def list_jobs(self, tenant_id, *, enabled=None, status=None,
                  limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if enabled is not None and type(enabled) is not bool:
            raise MaintenanceValidationError('enabled must be true, false or null')
        if status is not None and status not in JOB_STATUSES:
            raise MaintenanceValidationError('Invalid job status')
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if enabled is not None:
            clauses.append('enabled=?')
            params.append(1 if enabled else 0)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {JOBS_TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY job_key ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
        return [_job_public(row) for row in rows]

    def set_job_enabled(self, tenant_id, job_key, enabled, *, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        if type(enabled) is not bool:
            raise MaintenanceValidationError('enabled must be true or false')
        current = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                    (tenant_id, job_key)).fetchone()
                if row is None:
                    self._db.rollback()
                    return None
                self._db.execute(
                    f'UPDATE {JOBS_TABLE} SET enabled=?, updated_at=?'
                    ' WHERE tenant_id=? AND job_key=?',
                    (1 if enabled else 0, current, tenant_id, job_key))
                self._db.commit()
            except MaintenanceError:
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                (tenant_id, job_key)).fetchone()
        return _job_public(row)

    def due_jobs(self, tenant_id, *, now=None, limit=DEFAULT_DUE_LIMIT):
        tenant_id = _clean_tenant_id(tenant_id)
        current = self._timestamp(now)
        if not _is_int(limit) or not 1 <= limit <= MAX_DUE_LIMIT:
            raise MaintenanceValidationError(
                f'limit must be an integer from 1 to {MAX_DUE_LIMIT}')
        query = (
            f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND enabled=1 AND ('
            " (status IN ('scheduled','failed')"
            ' AND next_due_at IS NOT NULL AND next_due_at <= ?)'
            " OR (status='running'"
            ' AND claim_expires_at IS NOT NULL AND claim_expires_at <= ?)'
            ') ORDER BY next_due_at ASC, job_key ASC LIMIT ?'
        )
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(
                    query, (tenant_id, current, current, limit)).fetchall()
            except sqlite3.Error:
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
        return [_job_public(row) for row in rows]

    def list_claims(self, tenant_id, *, job_key=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if job_key is not None:
            job_key = _clean_job_key(job_key)
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if job_key is not None:
            clauses.append('job_key=?')
            params.append(job_key)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {CLAIMS_TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY job_key ASC, attempt ASC, claim_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
        return [_claim_public(row) for row in rows]

    def claim_job(self, tenant_id, job_key, claim_id, *, now=None,
                  lease_seconds=DEFAULT_LEASE_SECONDS):
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        claim_id = _clean_claim_id(claim_id)
        current = self._timestamp(now)
        lease = _clean_lease(lease_seconds)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing_claim = self._db.execute(
                    f'SELECT * FROM {CLAIMS_TABLE}'
                    ' WHERE tenant_id=? AND claim_id=?',
                    (tenant_id, claim_id)).fetchone()
                if existing_claim is not None:
                    if existing_claim['job_key'] != job_key:
                        self._db.rollback()
                        raise MaintenanceConflictError(
                            'Claim id already used for another job')
                    job_row = self._db.execute(
                        f'SELECT * FROM {JOBS_TABLE}'
                        ' WHERE tenant_id=? AND job_key=?',
                        (tenant_id, job_key)).fetchone()
                    if job_row is None:
                        self._db.rollback()
                        return None
                    self._db.rollback()
                    return _claim_response(
                        False, True, job_row, existing_claim,
                        reason='idempotent_replay')
                job_row = self._db.execute(
                    f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                    (tenant_id, job_key)).fetchone()
                if job_row is None:
                    self._db.rollback()
                    return None
                if not job_row['enabled']:
                    self._db.rollback()
                    return _claim_response(
                        False, False, job_row, None, reason='disabled')
                if job_row['status'] == 'dead':
                    self._db.rollback()
                    return _claim_response(
                        False, False, job_row, None, reason='dead')
                if job_row['status'] == 'running':
                    expires = job_row['claim_expires_at']
                    if expires is not None and float(expires) > current:
                        self._db.rollback()
                        return _claim_response(
                            False, False, job_row, None,
                            reason='already_claimed')
                    old_claim_id = job_row['claim_id']
                    if old_claim_id:
                        self._db.execute(
                            f'UPDATE {CLAIMS_TABLE} SET status=?, completed_at=?'
                            ' WHERE tenant_id=? AND claim_id=? AND status=?',
                            ('expired', current, tenant_id, old_claim_id,
                             'claimed'))
                elif job_row['status'] in ('scheduled', 'failed'):
                    next_due = job_row['next_due_at']
                    if next_due is None or float(next_due) > current:
                        self._db.rollback()
                        return _claim_response(
                            False, False, job_row, None, reason='not_due')
                else:  # pragma: no cover - constrained status set
                    self._db.rollback()
                    raise MaintenanceConflictError(
                        'Job status cannot be claimed')
                scheduled_for = job_row['next_due_at']
                if scheduled_for is None:
                    scheduled_for = current
                scheduled_for = float(scheduled_for)
                attempt = int(job_row['total_claims']) + 1
                lease_until = current + lease
                self._db.execute(
                    f'INSERT INTO {CLAIMS_TABLE}'
                    '(tenant_id,claim_id,job_key,attempt,scheduled_for,'
                    ' claimed_at,lease_expires_at,status,completed_at,error,'
                    ' backoff_seconds,next_due_at)'
                    " VALUES(?,?,?,?,?,?,?,'claimed',NULL,NULL,NULL,NULL)",
                    (tenant_id, claim_id, job_key, attempt, scheduled_for,
                     current, lease_until))
                self._db.execute(
                    f'UPDATE {JOBS_TABLE} SET status=?, claim_id=?,'
                    ' claim_expires_at=?, total_claims=?, updated_at=?'
                    ' WHERE tenant_id=? AND job_key=?',
                    ('running', claim_id, lease_until, attempt, current,
                     tenant_id, job_key))
                self._db.commit()
            except MaintenanceError:
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
            job_row = self._db.execute(
                f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
                (tenant_id, job_key)).fetchone()
            claim_row = self._db.execute(
                f'SELECT * FROM {CLAIMS_TABLE}'
                ' WHERE tenant_id=? AND claim_id=?',
                (tenant_id, claim_id)).fetchone()
        return _claim_response(True, False, job_row, claim_row)

    def _completion_rows(self, tenant_id, job_key, claim_id):
        claim_row = self._db.execute(
            f'SELECT * FROM {CLAIMS_TABLE} WHERE tenant_id=? AND claim_id=?',
            (tenant_id, claim_id)).fetchone()
        if claim_row is None or claim_row['job_key'] != job_key:
            return None, None
        job_row = self._db.execute(
            f'SELECT * FROM {JOBS_TABLE} WHERE tenant_id=? AND job_key=?',
            (tenant_id, job_key)).fetchone()
        if job_row is None:
            return None, None
        return job_row, claim_row

    def succeed_job(self, tenant_id, job_key, claim_id, *, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        claim_id = _clean_claim_id(claim_id)
        current = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                job_row, claim_row = self._completion_rows(
                    tenant_id, job_key, claim_id)
                if job_row is None:
                    self._db.rollback()
                    return None
                if claim_row['status'] == 'succeeded':
                    self._db.rollback()
                    return _completion_response(
                        True, True, 'succeeded', claim_row['next_due_at'],
                        None, job_row, claim_row)
                if claim_row['status'] != 'claimed':
                    self._db.rollback()
                    raise MaintenanceConflictError('Claim is no longer active')
                if (job_row['status'] != 'running'
                        or job_row['claim_id'] != claim_id):
                    self._db.rollback()
                    raise MaintenanceConflictError('Claim is no longer active')
                try:
                    next_due = compute_next_due_at(
                        float(claim_row['scheduled_for']),
                        int(job_row['interval_seconds']), now=current)
                except MaintenanceValidationError:
                    self._db.rollback()
                    raise MaintenanceStorageError(
                        'Maintenance job schedule is invalid') from None
                self._db.execute(
                    f'UPDATE {CLAIMS_TABLE} SET status=?, completed_at=?,'
                    ' error=NULL, backoff_seconds=NULL, next_due_at=?'
                    ' WHERE tenant_id=? AND claim_id=?',
                    ('succeeded', current, next_due, tenant_id, claim_id))
                self._db.execute(
                    f'UPDATE {JOBS_TABLE} SET status=?, claim_id=NULL,'
                    ' claim_expires_at=NULL, consecutive_failures=0,'
                    ' last_run_at=?, last_succeeded_at=?, last_error=NULL,'
                    ' next_due_at=?, updated_at=?'
                    ' WHERE tenant_id=? AND job_key=?',
                    ('scheduled', current, current, next_due, current,
                     tenant_id, job_key))
                self._db.commit()
            except MaintenanceError:
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
            job_row, claim_row = self._completion_rows(
                tenant_id, job_key, claim_id)
        return _completion_response(
            True, False, 'succeeded', next_due, None, job_row, claim_row)

    def fail_job(self, tenant_id, job_key, claim_id, *, now=None, error=None):
        tenant_id = _clean_tenant_id(tenant_id)
        job_key = _clean_job_key(job_key)
        claim_id = _clean_claim_id(claim_id)
        current = self._timestamp(now)
        cleaned_error = _clean_error(error)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                job_row, claim_row = self._completion_rows(
                    tenant_id, job_key, claim_id)
                if job_row is None:
                    self._db.rollback()
                    return None
                if claim_row['status'] == 'failed':
                    self._db.rollback()
                    replay_status = (
                        'dead' if claim_row['backoff_seconds'] is None
                        else 'failed')
                    return _completion_response(
                        True, True, replay_status, claim_row['next_due_at'],
                        claim_row['backoff_seconds'], job_row, claim_row)
                if claim_row['status'] != 'claimed':
                    self._db.rollback()
                    raise MaintenanceConflictError('Claim is no longer active')
                if (job_row['status'] != 'running'
                        or job_row['claim_id'] != claim_id):
                    self._db.rollback()
                    raise MaintenanceConflictError('Claim is no longer active')
                failure_number = int(job_row['consecutive_failures']) + 1
                if failure_number >= int(job_row['max_attempts']):
                    new_status = 'dead'
                    delay = None
                    next_due = None
                else:
                    try:
                        delay = compute_backoff(
                            failure_number,
                            base_seconds=float(job_row['base_backoff_seconds']),
                            multiplier=float(job_row['backoff_multiplier']),
                            max_seconds=float(job_row['max_backoff_seconds']))
                    except OutboxValidationError:
                        self._db.rollback()
                        raise MaintenanceStorageError(
                            'Maintenance job backoff configuration is invalid') from None
                    new_status = 'failed'
                    next_due = current + delay
                self._db.execute(
                    f'UPDATE {CLAIMS_TABLE} SET status=?, completed_at=?,'
                    ' error=?, backoff_seconds=?, next_due_at=?'
                    ' WHERE tenant_id=? AND claim_id=?',
                    ('failed', current, cleaned_error, delay, next_due,
                     tenant_id, claim_id))
                self._db.execute(
                    f'UPDATE {JOBS_TABLE} SET status=?, claim_id=NULL,'
                    ' claim_expires_at=NULL, consecutive_failures=?,'
                    ' last_run_at=?, last_failed_at=?, last_error=?,'
                    ' next_due_at=?, updated_at=?'
                    ' WHERE tenant_id=? AND job_key=?',
                    (new_status, failure_number, current, current,
                     cleaned_error, next_due, current, tenant_id, job_key))
                self._db.commit()
            except MaintenanceError:
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise MaintenanceStorageError(
                    'Maintenance job storage unavailable') from None
            job_row, claim_row = self._completion_rows(
                tenant_id, job_key, claim_id)
        return _completion_response(
            True, False, new_status, next_due, delay, job_row, claim_row)

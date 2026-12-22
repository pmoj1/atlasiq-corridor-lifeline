"""Tenant-scoped pilot training and certification record registry backend (A383, stdlib only).

Synthetic, caller-supplied operational label metadata only. This module stores
no real personal data: labels are display/filter identifiers and never claim a
real person holds a real certification, licence, ticket or training completion.
Every public record carries ``synthetic_labels_only=True``,
``real_certification_verified=False``, the fixed ``label_only_notice`` and
``external_calls=0``. No network, email, provider, deployment or external
verification call occurs. Synthetic temp SQLite fixtures only; **NOT YET READY
FOR PILOTS** retained.

Public contract:
- Constants: ``TRAINING_RECORD_ID_PREFIX='trn_'``,
  ``TRAINING_RECORD_ID_PATTERN=r'^trn_[0-9a-f]{24}$'``,
  ``RAW_STATUSES=('active','suspended','revoked')``,
  ``STATUSES=('active','suspended','expired','revoked')``,
  ``EVENT_ACTIONS=('created','status_changed','renewed')``,
  ``DEFAULT_MAX_RECORDS_PER_TENANT=500``,
  ``HARD_MAX_RECORDS_PER_TENANT=1000``.
- ``PilotTrainingRecordRegistry(path, *, now=None, id_generator=None,
  max_records_per_tenant=500)`` (aliases ``PilotTrainingRecordStore``,
  ``TrainingRecordRegistry``, ``TrainingRecordStore``) persists private SQLite
  tables ``pilot_training_records`` and append-only
  ``pilot_training_record_events`` via ``prepare_private_sqlite`` (0600 file /
  0700 directory; ``:memory:``; context manager; idempotent close; closed/
  invalid storage raises safe 503 error). Callers may pass the existing private
  ``pilot.sqlite3`` path for future coordinated wiring without a new database
  file. Record ids default ``trn_<24 lowercase hex>`` or optional callable
  ``id_generator(prefix)`` with bounded collision retry; identity is scoped by
  ``(tenant_id, training_record_id)`` and same ids/labels may exist
  independently in another tenant.
- ``create_record(tenant_id, *, person_label, course_type_label,
  issuer_label, issued_date, expiry_date, actor=None, at=None)`` validates
  clean bounded tenant and secret-free display labels (person/course type/
  issuer, <=160 chars), strict calendar dates (date or YYYY-MM-DD; expiry may
  not precede issued), actor (default ``system``; secret-like actor stored
  ``[REDACTED]``), injected clock/explicit aware ``at``, and rejects extra
  unsupported fields. Duplicate prevention is per tenant on normalized
  ``(person_key, course_type_key, issuer_key)``: a duplicate raises
  ``TrainingRecordConflictError`` with no mutation/event; same labels in
  another tenant are independent. Creates raw-active revision 1 and appends a
  ``created`` history event atomically.
- Computed status uses injected clock/explicit aware ``at``'s UTC date:
  raw ``active`` with current date strictly after ``expiry_date`` ->
  ``expired`` (expiry day remains active); raw ``suspended`` -> ``suspended``;
  raw ``revoked`` -> ``revoked``.
- ``renew_record(tenant_id, training_record_id, *, new_expiry_date,
  actor=None, at=None)`` (alias ``renew``) updates expiry on an own-tenant
  non-revoked record: ``new_expiry_date`` must be a valid date strictly after
  the current expiry date; revision increments, updater/last-renewed metadata
  and ``renewal_count`` advance, and a ``renewed`` event records previous/new
  expiry, renewal count and revision atomically. Revoked records refuse
  renewal; missing/foreign ids raise generic not-found; failures roll back.
- ``set_status(tenant_id, training_record_id, status, *, actor=None,
  reason=None, at=None)`` plus convenience ``suspend_record``,
  ``activate_record`` (alias ``reactivate_record``) and ``revoke_record``
  enforce target statuses active/suspended/revoked (target ``expired`` is
  refused as derived), idempotent same-raw-status no-op without event or
  revision churn, legal raw transitions active->suspended/revoked,
  suspended->active/revoked and revoked terminal; computed-expired active
  records are terminal for status changes (renewal remains available) and
  suspended expired records cannot be reactivated. Legal changes increment
  revision and append ``status_changed`` detail.
- Read-only ``get_record(tenant_id, training_record_id, *, at=None)`` returns
  own public record evaluated at clock/``at`` or ``None`` for missing/foreign.
  ``list_records(tenant_id, *, status=None, person_label=None,
  course_type_label=None, issuer_label=None, limit=200, offset=0, at=None)``
  returns own records ordered ``(expiry_date ASC, training_record_id ASC)``
  with validated computed-status/label filters and strict bounded pagination.
  ``expiring_soon(tenant_id, *, within_days=30, include_suspended=False,
  limit=200, offset=0, at=None)`` (alias ``expiring_within``) returns a
  read-only report of raw-active (plus raw-suspended only when
  ``include_suspended=True``) records whose expiry is from today through
  today+within_days inclusive, excluding already-expired records and revoked
  records. ``expired_records(tenant_id, *, include_suspended=False, limit=200,
  offset=0, at=None)`` (alias ``list_expired``) returns raw-active (plus
  raw-suspended when requested) records whose expiry is strictly before today.
  Both reports include deterministic ordering, considered/total counts,
  pagination and per-item public record + days metadata.
- ``list_history(tenant_id, training_record_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_events``/``list_audit``) and
  ``get_history(tenant_id, training_record_id, *, action=None, limit=200,
  offset=0)`` return chronological own-tenant append-only events
  (``event_id, tenant_id, training_record_id, action, actor, at, detail``).
  SQLite triggers retain records (no DELETE), protect identity/created fields
  and monotonic revision, enforce legal raw status transitions and renewal
  monotonicity/metadata, reject updates to revoked records and reject event
  UPDATE/DELETE.
- All validation/secret/conflict/not-found/transition/state/limit/storage
  errors are fixed secret-free messages with status/code attributes and never
  echo raw inputs, labels, ids, dates, reasons or paths.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .tenant_auth import prepare_private_sqlite

TRAINING_RECORDS_TABLE = 'pilot_training_records'
TRAINING_EVENTS_TABLE = 'pilot_training_record_events'
TRAINING_RECORD_ID_PREFIX = 'trn_'
TRAINING_RECORD_ID_PATTERN = r'^trn_[0-9a-f]{24}$'
_TRAINING_RECORD_ID_RE = re.compile(TRAINING_RECORD_ID_PATTERN)
RAW_STATUSES = ('active', 'suspended', 'revoked')
STATUSES = ('active', 'suspended', 'expired', 'revoked')
EVENT_ACTIONS = ('created', 'status_changed', 'renewed')
RAW_TRANSITIONS = {
    'active': ('suspended', 'revoked'),
    'suspended': ('active', 'revoked'),
    'revoked': (),
}
LABEL_ONLY_NOTICE = (
    'Synthetic label-only training and certification records; not evidence '
    'that a real person holds a real certification, licence, ticket or '
    'completed training.'
)
DEFAULT_MAX_RECORDS_PER_TENANT = 500
HARD_MAX_RECORDS_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_WARNING_DAYS = 3650
DEFAULT_WARNING_DAYS = 30
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TRAINING_RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    training_record_id TEXT NOT NULL,
    person_label TEXT NOT NULL,
    person_key TEXT NOT NULL,
    course_type_label TEXT NOT NULL,
    course_type_key TEXT NOT NULL,
    issuer_label TEXT NOT NULL,
    issuer_key TEXT NOT NULL,
    issued_date TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    raw_status TEXT NOT NULL CHECK(raw_status IN (
        'active','suspended','revoked')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    renewal_count INTEGER NOT NULL DEFAULT 0 CHECK(renewal_count >= 0),
    last_renewed_by TEXT,
    last_renewed_at TEXT,
    PRIMARY KEY(tenant_id, training_record_id),
    UNIQUE(tenant_id, person_key, course_type_key, issuer_key),
    CHECK(expiry_date >= issued_date)
);
CREATE INDEX IF NOT EXISTS idx_pilot_training_records_tenant_expiry
    ON {TRAINING_RECORDS_TABLE}(tenant_id, expiry_date, training_record_id);
CREATE TABLE IF NOT EXISTS {TRAINING_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    training_record_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','status_changed','renewed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_training_events_tenant
    ON {TRAINING_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_no_delete
    BEFORE DELETE ON {TRAINING_RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot training records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_immutable
    BEFORE UPDATE ON {TRAINING_RECORDS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.training_record_id IS NOT OLD.training_record_id
      OR NEW.person_label IS NOT OLD.person_label
      OR NEW.person_key IS NOT OLD.person_key
      OR NEW.course_type_label IS NOT OLD.course_type_label
      OR NEW.course_type_key IS NOT OLD.course_type_key
      OR NEW.issuer_label IS NOT OLD.issuer_label
      OR NEW.issuer_key IS NOT OLD.issuer_key
      OR NEW.issued_date IS NOT OLD.issued_date
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot training record immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_revoked_terminal
    BEFORE UPDATE ON {TRAINING_RECORDS_TABLE}
    WHEN OLD.raw_status = 'revoked'
    BEGIN SELECT RAISE(ABORT, 'pilot training record is revoked and immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_status_transition
    BEFORE UPDATE OF raw_status ON {TRAINING_RECORDS_TABLE}
    WHEN NEW.raw_status IS NOT OLD.raw_status
      AND NOT (
        (OLD.raw_status = 'active' AND NEW.raw_status IN ('suspended','revoked'))
        OR (OLD.raw_status = 'suspended' AND NEW.raw_status IN ('active','revoked'))
      )
    BEGIN SELECT RAISE(ABORT, 'pilot training record invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_expiry_renewal
    BEFORE UPDATE OF expiry_date ON {TRAINING_RECORDS_TABLE}
    WHEN NEW.expiry_date <= OLD.expiry_date
    BEGIN SELECT RAISE(ABORT, 'pilot training record renewal must extend expiry'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_status_metadata
    BEFORE UPDATE ON {TRAINING_RECORDS_TABLE}
    WHEN (NEW.raw_status = OLD.raw_status AND (
            NEW.status_changed_by IS NOT OLD.status_changed_by
            OR NEW.status_changed_at IS NOT OLD.status_changed_at))
      OR (NEW.raw_status <> OLD.raw_status AND (
            NEW.status_changed_by IS NULL OR NEW.status_changed_at IS NULL))
    BEGIN SELECT RAISE(ABORT, 'pilot training record status metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_records_renewal_metadata
    BEFORE UPDATE ON {TRAINING_RECORDS_TABLE}
    WHEN (NEW.expiry_date <> OLD.expiry_date AND (
            NEW.renewal_count <> OLD.renewal_count + 1
            OR NEW.last_renewed_by IS NULL OR NEW.last_renewed_at IS NULL))
      OR (NEW.expiry_date = OLD.expiry_date AND (
            NEW.renewal_count IS NOT OLD.renewal_count
            OR NEW.last_renewed_by IS NOT OLD.last_renewed_by
            OR NEW.last_renewed_at IS NOT OLD.last_renewed_at))
    BEGIN SELECT RAISE(ABORT, 'pilot training record renewal metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_events_no_update
    BEFORE UPDATE ON {TRAINING_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot training events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_training_events_no_delete
    BEFORE DELETE ON {TRAINING_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot training events are append-only'); END;
"""


class TrainingRecordRegistryError(ValueError):
    """Fixed, secret-free training-record-registry error base."""

    status = 400
    code = 'training_record_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class TrainingRecordValidationError(TrainingRecordRegistryError):
    status = 422
    code = 'training_record_validation_error'


class TrainingRecordSecretError(TrainingRecordValidationError):
    code = 'training_record_secret_error'


class TrainingRecordNotFoundError(TrainingRecordRegistryError):
    status = 404
    code = 'training_record_not_found'


class TrainingRecordConflictError(TrainingRecordRegistryError):
    status = 409
    code = 'training_record_conflict'


class TrainingRecordStateError(TrainingRecordRegistryError):
    status = 409
    code = 'training_record_state_error'


class TrainingRecordTransitionError(TrainingRecordStateError):
    code = 'training_record_transition_error'


class TrainingRecordLimitError(TrainingRecordRegistryError):
    status = 409
    code = 'training_record_limit_reached'


class TrainingRecordStorageError(TrainingRecordRegistryError):
    status = 503
    code = 'training_record_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise TrainingRecordValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_record_id(training_record_id):
    if (not isinstance(training_record_id, str) or not training_record_id
            or len(training_record_id) > MAX_ID_LENGTH
            or training_record_id != training_record_id.strip()
            or _has_control(training_record_id)
            or _TRAINING_RECORD_ID_RE.fullmatch(training_record_id) is None):
        raise TrainingRecordValidationError('Training record id is invalid')
    return training_record_id


def _clean_label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise TrainingRecordValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise TrainingRecordValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise TrainingRecordValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise TrainingRecordSecretError(
            f'{label} must not contain secret-like values')
    return cleaned


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    collapsed = ' '.join(normalized.split())
    return collapsed.casefold()


def _clean_status(value):
    if value not in STATUSES:
        raise TrainingRecordValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_date(value, label):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise TrainingRecordValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise TrainingRecordValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise TrainingRecordValidationError(message) from None
    return parsed.isoformat()


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise TrainingRecordValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise TrainingRecordValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise TrainingRecordValidationError('Reason is invalid')
    if _has_control(reason):
        raise TrainingRecordValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise TrainingRecordValidationError('Reason is invalid')
    return cleaned


def _clean_warning_days(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_DAYS:
        raise TrainingRecordValidationError(
            f'within_days must be an integer from 0 to {MAX_WARNING_DAYS}')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise TrainingRecordValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise TrainingRecordValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise TrainingRecordValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise TrainingRecordValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise TrainingRecordValidationError(label) from None
    else:
        raise TrainingRecordValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise TrainingRecordValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotTrainingRecordRegistry:
    """Private SQLite-backed tenant-scoped training/certification registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT):
        if (type(max_records_per_tenant) is not int
                or not 1 <= max_records_per_tenant
                <= HARD_MAX_RECORDS_PER_TENANT):
            raise TrainingRecordValidationError(
                'max_records_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RECORDS_PER_TENANT}')
        if now is not None and not callable(now):
            raise TrainingRecordValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise TrainingRecordValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_records_per_tenant = max_records_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path).strip() or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise TrainingRecordStorageError(
                'Training record registry storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or self._db is None:
            raise TrainingRecordStorageError(
                'Training record registry storage is closed')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise TrainingRecordValidationError(
                'Training record registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Training record registry clock is invalid')
        except TrainingRecordValidationError:
            raise TrainingRecordValidationError(
                'Training record registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_record_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = TRAINING_RECORD_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(TRAINING_RECORD_ID_PREFIX)
                except Exception:
                    raise TrainingRecordValidationError(
                        'Training record registry id generator is invalid'
                    ) from None
                if (not isinstance(candidate, str)
                        or _TRAINING_RECORD_ID_RE.fullmatch(candidate) is None):
                    raise TrainingRecordValidationError(
                        'Training record registry id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {TRAINING_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND training_record_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise TrainingRecordStorageError('Could not allocate training record id')

    @staticmethod
    def _computed_status(raw_status, expiry_date, today):
        if raw_status == 'active':
            try:
                expiry = date.fromisoformat(expiry_date)
            except (TypeError, ValueError):
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
            if today > expiry:
                return 'expired'
        return raw_status

    @staticmethod
    def _days_until_expiry(expiry_date, today):
        try:
            expiry = date.fromisoformat(expiry_date)
        except (TypeError, ValueError):
            raise TrainingRecordStorageError(
                'Training record registry storage unavailable') from None
        return (expiry - today).days

    def _public_record(self, row, instant):
        today = instant.date()
        status = self._computed_status(
            row['raw_status'], row['expiry_date'], today)
        days_until = self._days_until_expiry(row['expiry_date'], today)
        return {
            'tenant_id': row['tenant_id'],
            'training_record_id': row['training_record_id'],
            'person_label': row['person_label'],
            'course_type_label': row['course_type_label'],
            'issuer_label': row['issuer_label'],
            'issued_date': row['issued_date'],
            'expiry_date': row['expiry_date'],
            'status': status,
            'is_active': status == 'active',
            'is_suspended': status == 'suspended',
            'is_expired': status == 'expired',
            'is_revoked': status == 'revoked',
            'days_until_expiry': days_until,
            'evaluated_at': _iso(instant),
            'revision': row['revision'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'renewal_count': row['renewal_count'],
            'last_renewed_by': row['last_renewed_by'],
            'last_renewed_at': row['last_renewed_at'],
            'synthetic_labels_only': True,
            'real_certification_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            detail = {}
        return {
            'event_id': row['event_id'],
            'tenant_id': row['tenant_id'],
            'training_record_id': row['training_record_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_record_locked(self, tenant_id, training_record_id):
        return self._db.execute(
            f'SELECT * FROM {TRAINING_RECORDS_TABLE}'
            ' WHERE tenant_id=? AND training_record_id=?',
            (tenant_id, training_record_id)).fetchone()

    def _append_history_locked(self, tenant_id, training_record_id, action,
                               actor, at, detail):
        self._db.execute(
            f'INSERT INTO {TRAINING_EVENTS_TABLE}'
            ' (tenant_id, training_record_id, action, actor, at, detail)'
            ' VALUES (?,?,?,?,?,?)',
            (tenant_id, training_record_id, action, actor, at,
             json.dumps(detail, sort_keys=True, separators=(',', ':'),
                        allow_nan=False)))

    def create_record(
            self, tenant_id, *, person_label, course_type_label, issuer_label,
            issued_date, expiry_date, actor=None, at=None, **extra):
        if extra:
            raise TrainingRecordValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        person_display = _clean_label(person_label, 'Person label')
        course_display = _clean_label(course_type_label, 'Course type label')
        issuer_display = _clean_label(issuer_label, 'Issuer label')
        issued = _clean_date(issued_date, 'issued_date')
        expiry = _clean_date(expiry_date, 'expiry_date')
        if expiry < issued:
            raise TrainingRecordValidationError(
                'expiry_date must not be before issued_date')
        cleaned_actor = _clean_actor(actor)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        person_key = _label_key(person_display)
        course_key = _label_key(course_display)
        issuer_key = _label_key(issuer_display)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count = self._db.execute(
                    f'SELECT COUNT(*) FROM {TRAINING_RECORDS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count >= self.max_records_per_tenant:
                    self._rollback_quietly()
                    raise TrainingRecordLimitError(
                        'Training record limit reached for this tenant')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {TRAINING_RECORDS_TABLE}'
                    ' WHERE tenant_id=? AND person_key=? AND course_type_key=?'
                    ' AND issuer_key=?',
                    (tenant_id, person_key, course_key, issuer_key)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise TrainingRecordConflictError(
                        'Training record already exists for this person, '
                        'course type and issuer')
                record_id = self._new_record_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {TRAINING_RECORDS_TABLE}'
                    ' (tenant_id, training_record_id, person_label, '
                    ' person_key, course_type_label, course_type_key, '
                    ' issuer_label, issuer_key, issued_date, expiry_date, '
                    ' raw_status, revision, created_by, created_at, '
                    ' updated_by, updated_at, status_changed_by, '
                    ' status_changed_at, renewal_count, last_renewed_by, '
                    ' last_renewed_at)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, record_id, person_display, person_key,
                     course_display, course_key, issuer_display, issuer_key,
                     issued, expiry, 'active', 1, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, None, None, 0, None, None))
                self._append_history_locked(
                    tenant_id, record_id, 'created', cleaned_actor, timestamp,
                    {'person_label': person_display,
                     'course_type_label': course_display,
                     'issuer_label': issuer_display,
                     'issued_date': issued, 'expiry_date': expiry,
                     'status': 'active', 'revision': 1})
                self._db.commit()
            except TrainingRecordRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise TrainingRecordConflictError(
                    'Training record already exists for this person, '
                    'course type and issuer') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
            row = self._fetch_record_locked(tenant_id, record_id)
            if row is None:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable')
            return self._public_record(row, instant)

    def get_record(self, tenant_id, training_record_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        training_record_id = _clean_record_id(training_record_id)
        instant = self._resolve_instant(at)
        self._require_open()
        with self._lock:
            try:
                row = self._fetch_record_locked(tenant_id, training_record_id)
            except sqlite3.Error:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
        if row is None:
            return None
        return self._public_record(row, instant)

    def list_records(
            self, tenant_id, *, status=None, person_label=None,
            course_type_label=None, issuer_label=None, limit=DEFAULT_LIST_LIMIT,
            offset=0, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        person_key = (_label_key(_clean_label(person_label, 'Person label'))
                      if person_label is not None else None)
        course_key = (_label_key(_clean_label(
            course_type_label, 'Course type label'))
            if course_type_label is not None else None)
        issuer_key = (_label_key(_clean_label(issuer_label, 'Issuer label'))
                      if issuer_label is not None else None)
        limit, offset = _clean_limit_offset(limit, offset)
        instant = self._resolve_instant(at)
        self._require_open()
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if person_key is not None:
            clauses.append('person_key=?')
            params.append(person_key)
        if course_key is not None:
            clauses.append('course_type_key=?')
            params.append(course_key)
        if issuer_key is not None:
            clauses.append('issuer_key=?')
            params.append(issuer_key)
        query = (f'SELECT * FROM {TRAINING_RECORDS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY expiry_date ASC, training_record_id ASC')
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
        records = [self._public_record(row, instant) for row in rows]
        if status is not None:
            records = [record for record in records
                       if record['status'] == status]
        return records[offset:offset + limit]

    def renew_record(
            self, tenant_id, training_record_id, *, new_expiry_date,
            actor=None, at=None, **extra):
        if extra:
            raise TrainingRecordValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        training_record_id = _clean_record_id(training_record_id)
        new_expiry = _clean_date(new_expiry_date, 'new_expiry_date')
        cleaned_actor = _clean_actor(actor)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_record_locked(tenant_id, training_record_id)
                if row is None:
                    self._rollback_quietly()
                    raise TrainingRecordNotFoundError(
                        'Training record not found')
                if row['raw_status'] == 'revoked':
                    self._rollback_quietly()
                    raise TrainingRecordTransitionError(
                        'Revoked training record cannot be renewed')
                if new_expiry <= row['expiry_date']:
                    self._rollback_quietly()
                    raise TrainingRecordValidationError(
                        'new_expiry_date must be after current expiry_date')
                revision = row['revision'] + 1
                renewal_count = row['renewal_count'] + 1
                self._db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET expiry_date=?,'
                    ' revision=?, updated_by=?, updated_at=?,'
                    ' renewal_count=?, last_renewed_by=?, last_renewed_at=?'
                    ' WHERE tenant_id=? AND training_record_id=?',
                    (new_expiry, revision, cleaned_actor, timestamp,
                     renewal_count, cleaned_actor, timestamp, tenant_id,
                     training_record_id))
                self._append_history_locked(
                    tenant_id, training_record_id, 'renewed', cleaned_actor,
                    timestamp,
                    {'previous_expiry_date': row['expiry_date'],
                     'expiry_date': new_expiry,
                     'renewal_count': renewal_count,
                     'revision': revision})
                self._db.commit()
                updated = self._fetch_record_locked(
                    tenant_id, training_record_id)
            except TrainingRecordRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
            if updated is None:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable')
            return self._public_record(updated, instant)

    renew = renew_record

    def set_status(
            self, tenant_id, training_record_id, status, *, actor=None,
            reason=None, at=None, **extra):
        if extra:
            raise TrainingRecordValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        training_record_id = _clean_record_id(training_record_id)
        status = _clean_status(status)
        cleaned_actor = _clean_actor(actor)
        cleaned_reason = _clean_reason(reason)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        today = instant.date()
        if status == 'expired':
            raise TrainingRecordTransitionError(
                'Expired status is derived from expiry date')
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_record_locked(tenant_id, training_record_id)
                if row is None:
                    self._rollback_quietly()
                    raise TrainingRecordNotFoundError(
                        'Training record not found')
                old_raw = row['raw_status']
                current_status = self._computed_status(
                    old_raw, row['expiry_date'], today)
                if old_raw == status:
                    self._rollback_quietly()
                    return self._public_record(row, instant)
                if old_raw == 'revoked':
                    self._rollback_quietly()
                    raise TrainingRecordTransitionError(
                        'Revoked training record cannot change status')
                if current_status == 'expired':
                    self._rollback_quietly()
                    raise TrainingRecordTransitionError(
                        'Expired training record cannot change status')
                if status not in RAW_TRANSITIONS[old_raw]:
                    self._rollback_quietly()
                    raise TrainingRecordTransitionError(
                        'Training record status transition is not allowed')
                if status == 'active':
                    expiry = date.fromisoformat(row['expiry_date'])
                    if today > expiry:
                        self._rollback_quietly()
                        raise TrainingRecordTransitionError(
                            'Expired training record cannot be reactivated')
                revision = row['revision'] + 1
                self._db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET raw_status=?,'
                    ' revision=?, updated_by=?, updated_at=?,'
                    ' status_changed_by=?, status_changed_at=?'
                    ' WHERE tenant_id=? AND training_record_id=?',
                    (status, revision, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, tenant_id, training_record_id))
                self._append_history_locked(
                    tenant_id, training_record_id, 'status_changed',
                    cleaned_actor, timestamp,
                    {'previous_status': current_status, 'status': status,
                     'reason': cleaned_reason, 'revision': revision})
                self._db.commit()
                updated = self._fetch_record_locked(
                    tenant_id, training_record_id)
            except TrainingRecordRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
            if updated is None:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable')
            return self._public_record(updated, instant)

    def suspend_record(self, tenant_id, training_record_id, *, actor=None,
                       reason=None, at=None):
        return self.set_status(tenant_id, training_record_id, 'suspended',
                               actor=actor, reason=reason, at=at)

    def activate_record(self, tenant_id, training_record_id, *, actor=None,
                        reason=None, at=None):
        return self.set_status(tenant_id, training_record_id, 'active',
                               actor=actor, reason=reason, at=at)

    reactivate_record = activate_record

    def revoke_record(self, tenant_id, training_record_id, *, actor=None,
                      reason=None, at=None):
        return self.set_status(tenant_id, training_record_id, 'revoked',
                               actor=actor, reason=reason, at=at)

    def expiring_soon(
            self, tenant_id, *, within_days=DEFAULT_WARNING_DAYS,
            include_suspended=False, limit=DEFAULT_LIST_LIMIT, offset=0,
            at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        within_days = _clean_warning_days(within_days)
        if not isinstance(include_suspended, bool):
            raise TrainingRecordValidationError(
                'include_suspended must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        instant = self._resolve_instant(at)
        today = instant.date()
        horizon = today + timedelta(days=within_days)
        raw_statuses = ('active', 'suspended') if include_suspended else (
            'active',)
        placeholders = ','.join('?' for _ in raw_statuses)
        query = (
            f'SELECT * FROM {TRAINING_RECORDS_TABLE}'
            f' WHERE tenant_id=? AND raw_status IN ({placeholders})'
            ' ORDER BY expiry_date ASC, training_record_id ASC')
        self._require_open()
        with self._lock:
            try:
                rows = self._db.execute(
                    query, (tenant_id,) + raw_statuses).fetchall()
            except sqlite3.Error:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
        considered_count = len(rows)
        items = []
        for row in rows:
            expiry = date.fromisoformat(row['expiry_date'])
            if today <= expiry <= horizon:
                record = self._public_record(row, instant)
                items.append({
                    'record': record,
                    'days_until_expiry': (expiry - today).days,
                    'is_expired_expiry': False,
                })
        total_expiring = len(items)
        page = items[offset:offset + limit]
        return {
            'tenant_id': tenant_id,
            'as_of_date': today.isoformat(),
            'horizon_date': horizon.isoformat(),
            'within_days': within_days,
            'checked_at': _iso(instant),
            'include_suspended': include_suspended,
            'considered_count': considered_count,
            'total_expiring': total_expiring,
            'items': page,
            'count': len(page),
        }

    expiring_within = expiring_soon

    def expired_records(
            self, tenant_id, *, include_suspended=False,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(include_suspended, bool):
            raise TrainingRecordValidationError(
                'include_suspended must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        instant = self._resolve_instant(at)
        today = instant.date()
        raw_statuses = ('active', 'suspended') if include_suspended else (
            'active',)
        placeholders = ','.join('?' for _ in raw_statuses)
        query = (
            f'SELECT * FROM {TRAINING_RECORDS_TABLE}'
            f' WHERE tenant_id=? AND raw_status IN ({placeholders})'
            ' ORDER BY expiry_date ASC, training_record_id ASC')
        self._require_open()
        with self._lock:
            try:
                rows = self._db.execute(
                    query, (tenant_id,) + raw_statuses).fetchall()
            except sqlite3.Error:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
        considered_count = len(rows)
        items = []
        for row in rows:
            expiry = date.fromisoformat(row['expiry_date'])
            if expiry < today:
                record = self._public_record(row, instant)
                days_expired = (today - expiry).days
                items.append({
                    'record': record,
                    'days_until_expiry': -days_expired,
                    'days_expired': days_expired,
                    'is_expired_expiry': True,
                })
        total_expired = len(items)
        page = items[offset:offset + limit]
        return {
            'tenant_id': tenant_id,
            'as_of_date': today.isoformat(),
            'checked_at': _iso(instant),
            'include_suspended': include_suspended,
            'considered_count': considered_count,
            'total_expired': total_expired,
            'items': page,
            'count': len(page),
        }

    list_expired = expired_records

    def list_history(
            self, tenant_id, training_record_id=None, *, action=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if training_record_id is not None:
            training_record_id = _clean_record_id(training_record_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise TrainingRecordValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if training_record_id is not None:
            clauses.append('training_record_id=?')
            params.append(training_record_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        query = (f'SELECT * FROM {TRAINING_EVENTS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        self._require_open()
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TrainingRecordStorageError(
                    'Training record registry storage unavailable') from None
        return [self._history_record(row) for row in rows]

    def list_events(self, tenant_id, training_record_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, training_record_id, action=action, limit=limit,
            offset=offset)

    def list_audit(self, tenant_id, training_record_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, training_record_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, training_record_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, training_record_id, action=action, limit=limit,
            offset=offset)


PilotTrainingRecordStore = PilotTrainingRecordRegistry
TrainingRecordRegistry = PilotTrainingRecordRegistry
TrainingRecordStore = PilotTrainingRecordRegistry

__all__ = [
    'TRAINING_RECORDS_TABLE',
    'TRAINING_EVENTS_TABLE',
    'TRAINING_RECORD_ID_PREFIX',
    'TRAINING_RECORD_ID_PATTERN',
    'RAW_STATUSES',
    'STATUSES',
    'EVENT_ACTIONS',
    'RAW_TRANSITIONS',
    'LABEL_ONLY_NOTICE',
    'DEFAULT_MAX_RECORDS_PER_TENANT',
    'HARD_MAX_RECORDS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'MAX_WARNING_DAYS',
    'DEFAULT_WARNING_DAYS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'TrainingRecordRegistryError',
    'TrainingRecordValidationError',
    'TrainingRecordSecretError',
    'TrainingRecordNotFoundError',
    'TrainingRecordConflictError',
    'TrainingRecordStateError',
    'TrainingRecordTransitionError',
    'TrainingRecordLimitError',
    'TrainingRecordStorageError',
    'PilotTrainingRecordRegistry',
    'PilotTrainingRecordStore',
    'TrainingRecordRegistry',
    'TrainingRecordStore',
]

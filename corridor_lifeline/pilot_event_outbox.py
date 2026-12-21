"""Tenant-scoped append-only event outbox for pilot notifications (A306).

Audit of existing code before this module (2026-12-21):
- No notification outbox, delivery queue, retry/backoff or provider sender exists
  in ``corridor_lifeline``. Existing SQLite audit tables (``tenant_audit.py``
  and ``pilot_data.py``) are append-only evidence logs, not delivery queues;
  ``workflow_engine.py`` has execution idempotency keys and an event ledger for
  internal workflow state only; ``alerts.py`` drafts plain-text/email content
  without sending. This is a new standalone backend module; no existing live
  call site is edited.
- Table ``pilot_event_outbox`` lives in its own private SQLite file (0600;
  ``:memory:`` supported for tests). Event identity/content columns are
  immutable and rows cannot be deleted (SQLite triggers reject DELETE and
  immutable-field UPDATE); only delivery state/time/attempt/error columns move.
  Every operation requires a nonempty tenant_id and every query filters by it,
  so one tenant cannot see or transition another tenant's events. Idempotency
  keys are unique per tenant (same tenant/key + same content replays the same
  event; different content raises a generic conflict; different tenants may use
  the same key independently).
- Payloads are bounded JSON objects; sensitive payload keys or embedded
  password/Bearer/cookie-like strings are rejected with fixed secret-free
  errors and never stored, echoed in errors or logged. No actual sending,
  provider calls, SMTP or network operation is implemented. Delivery attempts
  are recorded via explicit state transitions (pending -> sent/failed/dead,
  failed -> sent/failed/dead; sent/dead terminal) and retry delays use the
  deterministic capped exponential backoff helpers ``compute_backoff`` /
  ``backoff_schedule``. Wiring points are listed in the A306 DONE evidence.

Synthetic/local only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

OUTBOX_STATUSES = ('pending', 'sent', 'failed', 'dead')
MAX_TENANT_ID_LENGTH = 200
MAX_IDEMPOTENCY_KEY_LENGTH = 128
MAX_EVENT_TYPE_LENGTH = 64
MAX_RECIPIENT_LENGTH = 254
MAX_PAYLOAD_BYTES = 4096
MAX_ERROR_CHARS = 240
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_BASE_BACKOFF_SECONDS = 60.0
DEFAULT_BACKOFF_MULTIPLIER = 2.0
DEFAULT_MAX_BACKOFF_SECONDS = 3600.0
MAX_QUERY_LIMIT = 500
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_OFFSET = 100000
TABLE = 'pilot_event_outbox'
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_.:-]{0,63}$")
_SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|passcode|secret|token|cookie|authorization|"
    r"credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)"
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|credential|csrf)\s*[:=])|"
    r"^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)="
)
_OUTBOX_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    id INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    recipient TEXT,
    payload TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','sent','failed','dead')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    next_attempt_at REAL,
    sent_at REAL,
    failed_at REAL,
    dead_at REAL,
    last_error TEXT,
    UNIQUE(tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_event_outbox_tenant_status
    ON {TABLE}(tenant_id, status, next_attempt_at, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_event_outbox_no_delete
    BEFORE DELETE ON {TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot_event_outbox is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_event_outbox_immutable_event
    BEFORE UPDATE ON {TABLE}
    WHEN NEW.id IS NOT OLD.id
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.idempotency_key IS NOT OLD.idempotency_key
      OR NEW.event_type IS NOT OLD.event_type
      OR NEW.recipient IS NOT OLD.recipient
      OR NEW.payload IS NOT OLD.payload
      OR NEW.created_at IS NOT OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot_event_outbox event fields are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_event_outbox_status_transition
    BEFORE UPDATE OF status ON {TABLE}
    WHEN NOT (
        (OLD.status = 'pending' AND NEW.status IN ('sent','failed','dead'))
        OR (OLD.status = 'failed' AND NEW.status IN ('sent','failed','dead'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot_event_outbox invalid status transition'); END;
"""


class OutboxError(ValueError):
    """Safe, secret-free outbox error base."""


class OutboxValidationError(OutboxError):
    """Invalid tenant/id/key/type/status/error input."""


class OutboxPayloadError(OutboxValidationError):
    """Invalid, oversized or secret-bearing payload/recipient input."""


class OutboxConflictError(OutboxError):
    """Idempotency key already used with different event content."""


class OutboxNotFoundError(OutboxError):
    """Missing or foreign-tenant event (generic, non-leaking)."""


class OutboxTransitionError(OutboxError):
    """Requested delivery-state transition is not allowed."""


class OutboxStorageError(OutboxError):
    """Private SQLite storage unavailable or failed safely."""


def _bounded_text(value, label, max_length, *, allow_empty=False):
    if not isinstance(value, str):
        raise OutboxValidationError(f'{label} is required')
    if not value and not allow_empty:
        raise OutboxValidationError(f'{label} is required')
    if len(value) > max_length:
        raise OutboxValidationError(f'{label} is too long')
    if value != value.strip():
        raise OutboxValidationError(f'{label} must not have surrounding whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise OutboxValidationError(f'{label} contains control characters')
    return value


def _clean_tenant_id(tenant_id):
    return _bounded_text(tenant_id, 'Tenant id', MAX_TENANT_ID_LENGTH)


def _clean_idempotency_key(key):
    if not isinstance(key, str) or not _IDEMPOTENCY_KEY.fullmatch(key):
        raise OutboxValidationError(
            'Idempotency key must be 1-128 letters, digits, _, ., : or -')
    return key


def _clean_event_type(event_type):
    if not isinstance(event_type, str) or not _EVENT_TYPE.fullmatch(event_type):
        raise OutboxValidationError(
            'event_type must be 1-64 lowercase letters, digits, _, ., : or -')
    return event_type


def _clean_recipient(recipient):
    if recipient is None:
        return None
    if not isinstance(recipient, str):
        raise OutboxPayloadError('recipient must be text')
    if not recipient or len(recipient) > MAX_RECIPIENT_LENGTH:
        raise OutboxPayloadError('recipient is invalid')
    if recipient != recipient.strip():
        raise OutboxPayloadError('recipient must not have surrounding whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in recipient):
        raise OutboxPayloadError('recipient contains control characters')
    if _SECRET_TEXT.search(recipient):
        raise OutboxPayloadError('recipient must not contain secret values')
    return recipient


def _check_no_secrets(value, depth=0):
    if depth > 6:
        raise OutboxPayloadError('payload is nested too deeply')
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if len(value) > MAX_PAYLOAD_BYTES:
            raise OutboxPayloadError('payload exceeds size limit')
        if _SECRET_TEXT.search(value):
            raise OutboxPayloadError('payload must not contain secret values')
        return
    if isinstance(value, int):
        if value.bit_length() > 1024:
            raise OutboxPayloadError('payload contains an out-of-range integer')
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise OutboxPayloadError('payload must contain finite JSON-safe values')
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 200:
            raise OutboxPayloadError('payload list is too long')
        for item in value:
            _check_no_secrets(item, depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > 100:
            raise OutboxPayloadError('payload object has too many fields')
        for key, item in value.items():
            if (not isinstance(key, str) or not key or len(key) > 100
                    or any(ord(char) < 32 or ord(char) == 127 for char in key)):
                raise OutboxPayloadError('payload keys must be bounded JSON text')
            if _SENSITIVE_KEY.search(key):
                raise OutboxPayloadError('payload must not contain secret values')
            _check_no_secrets(item, depth + 1)
        return
    raise OutboxPayloadError('payload must contain finite JSON-safe values')


def _canonical_payload(payload, max_bytes):
    if not isinstance(payload, dict):
        raise OutboxPayloadError('payload must be an object')
    _check_no_secrets(payload)
    try:
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False,
                             separators=(',', ':'))
    except (TypeError, ValueError, OverflowError):
        raise OutboxPayloadError('payload must contain finite JSON-safe values') from None
    if len(encoded.encode('utf-8')) > max_bytes:
        raise OutboxPayloadError('payload exceeds size limit')
    return encoded


def _clean_error(error):
    if error is None:
        return ''
    if not isinstance(error, str):
        raise OutboxValidationError('error must be text')
    if len(error) > MAX_ERROR_CHARS:
        raise OutboxValidationError('error is too long')
    if any(ord(char) < 32 or ord(char) == 127 for char in error):
        raise OutboxValidationError('error contains control characters')
    if _SECRET_TEXT.search(error):
        raise OutboxValidationError('error must not contain secret values')
    return error


def _validate_backoff_params(base_seconds, multiplier, max_seconds):
    for name, value in (('base_seconds', base_seconds),
                        ('multiplier', multiplier),
                        ('max_seconds', max_seconds)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(float(value))):
            raise OutboxValidationError(f'{name} must be a finite number')
    base = float(base_seconds)
    mult = float(multiplier)
    cap = float(max_seconds)
    if base <= 0:
        raise OutboxValidationError('base_seconds must be positive')
    if mult < 1:
        raise OutboxValidationError('multiplier must be at least 1')
    if cap < base:
        raise OutboxValidationError('max_seconds must be at least base_seconds')
    return base, mult, cap


def compute_backoff(attempt, *, base_seconds=DEFAULT_BASE_BACKOFF_SECONDS,
                    multiplier=DEFAULT_BACKOFF_MULTIPLIER,
                    max_seconds=DEFAULT_MAX_BACKOFF_SECONDS):
    """Delay before retrying after the given failed attempt (1-based)."""
    if type(attempt) is not int or attempt < 1:
        raise OutboxValidationError('attempt must be a positive integer')
    base, mult, cap = _validate_backoff_params(
        base_seconds, multiplier, max_seconds)
    try:
        delay = base * (mult ** (attempt - 1))
    except OverflowError:
        delay = cap
    if not math.isfinite(delay) or delay > cap:
        delay = cap
    return float(delay)


def backoff_schedule(max_attempts=DEFAULT_MAX_ATTEMPTS, *,
                     base_seconds=DEFAULT_BASE_BACKOFF_SECONDS,
                     multiplier=DEFAULT_BACKOFF_MULTIPLIER,
                     max_seconds=DEFAULT_MAX_BACKOFF_SECONDS):
    """Return retry delays for failures 1..max_attempts-1 (last attempt dead)."""
    if type(max_attempts) is not int or not 1 <= max_attempts <= 100:
        raise OutboxValidationError('max_attempts must be an integer from 1 to 100')
    _validate_backoff_params(base_seconds, multiplier, max_seconds)
    return tuple(compute_backoff(attempt, base_seconds=base_seconds,
                                 multiplier=multiplier, max_seconds=max_seconds)
                 for attempt in range(1, max_attempts))


class PilotEventOutbox:
    """Append-only tenant-scoped notification outbox backed by private SQLite."""

    def __init__(self, path, *, max_payload_bytes=MAX_PAYLOAD_BYTES,
                 max_attempts=DEFAULT_MAX_ATTEMPTS,
                 base_backoff_seconds=DEFAULT_BASE_BACKOFF_SECONDS,
                 backoff_multiplier=DEFAULT_BACKOFF_MULTIPLIER,
                 max_backoff_seconds=DEFAULT_MAX_BACKOFF_SECONDS, now=None):
        if type(max_payload_bytes) is not int or not 32 <= max_payload_bytes <= 65536:
            raise OutboxValidationError('max_payload_bytes must be 32-65536')
        if type(max_attempts) is not int or not 1 <= max_attempts <= 20:
            raise OutboxValidationError('max_attempts must be an integer from 1 to 20')
        base, mult, cap = _validate_backoff_params(
            base_backoff_seconds, backoff_multiplier, max_backoff_seconds)
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self.max_payload_bytes = max_payload_bytes
        self.max_attempts = max_attempts
        self.base_backoff_seconds = base
        self.backoff_multiplier = mult
        self.max_backoff_seconds = cap
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise OutboxValidationError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_OUTBOX_SCHEMA)
                self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            raise OutboxStorageError('Event outbox storage unavailable') from None

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def _timestamp(self):
        try:
            value = float(self._now())
        except (TypeError, ValueError, OverflowError):
            raise OutboxStorageError('Event outbox clock is invalid') from None
        if not math.isfinite(value):
            raise OutboxStorageError('Event outbox clock is invalid')
        return value

    @staticmethod
    def _row_dict(row):
        return {
            'id': row['id'], 'tenant_id': row['tenant_id'],
            'idempotency_key': row['idempotency_key'],
            'event_type': row['event_type'], 'recipient': row['recipient'],
            'payload': json.loads(row['payload']), 'status': row['status'],
            'attempts': row['attempts'], 'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'next_attempt_at': row['next_attempt_at'],
            'sent_at': row['sent_at'], 'failed_at': row['failed_at'],
            'dead_at': row['dead_at'], 'last_error': row['last_error'],
        }

    def _fetch_event_locked(self, tenant_id, event_id):
        return self._db.execute(
            f'SELECT * FROM {TABLE} WHERE tenant_id=? AND id=?',
            (tenant_id, event_id)).fetchone()

    @staticmethod
    def _clean_event_id(event_id):
        if type(event_id) is not int or event_id < 1:
            raise OutboxValidationError('Event id must be a positive integer')
        return event_id

    @staticmethod
    def _clamp_limit(limit, default=DEFAULT_QUERY_LIMIT):
        try:
            return max(1, min(int(limit), MAX_QUERY_LIMIT))
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def _clamp_offset(offset):
        try:
            return max(0, min(int(offset), MAX_QUERY_OFFSET))
        except (TypeError, ValueError, OverflowError):
            return 0

    def enqueue(self, tenant_id, idempotency_key, event_type, payload, *,
                recipient=None):
        """Append a pending event; same tenant/key/content is idempotent."""
        tenant_id = _clean_tenant_id(tenant_id)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        event_type = _clean_event_type(event_type)
        recipient = _clean_recipient(recipient)
        payload_json = _canonical_payload(payload, self.max_payload_bytes)
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=? AND idempotency_key=?',
                    (tenant_id, idempotency_key)).fetchone()
                if existing is not None:
                    if (existing['event_type'] == event_type
                            and existing['recipient'] == recipient
                            and existing['payload'] == payload_json):
                        self._db.commit()
                        return self._row_dict(existing)
                    raise OutboxConflictError(
                        'Idempotency key already used with different event content')
                now = self._timestamp()
                cursor = self._db.execute(
                    f'INSERT INTO {TABLE}'
                    '(tenant_id,idempotency_key,event_type,recipient,payload,'
                    ' status,attempts,created_at,updated_at,next_attempt_at)'
                    " VALUES(?,?,?,?,?,'pending',0,?,?,?)",
                    (tenant_id, idempotency_key, event_type, recipient,
                     payload_json, now, now, now))
                event_id = cursor.lastrowid
                row = self._fetch_event_locked(tenant_id, event_id)
                self._db.commit()
                return self._row_dict(row)
            except OutboxError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise OutboxStorageError('Event outbox storage unavailable') from None

    def get_event(self, tenant_id, event_id):
        tenant_id = _clean_tenant_id(tenant_id)
        event_id = self._clean_event_id(event_id)
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                row = self._fetch_event_locked(tenant_id, event_id)
            except sqlite3.Error:
                raise OutboxStorageError('Event outbox storage unavailable') from None
        return self._row_dict(row) if row is not None else None

    def get_by_idempotency_key(self, tenant_id, idempotency_key):
        tenant_id = _clean_tenant_id(tenant_id)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=? AND idempotency_key=?',
                    (tenant_id, idempotency_key)).fetchone()
            except sqlite3.Error:
                raise OutboxStorageError('Event outbox storage unavailable') from None
        return self._row_dict(row) if row is not None else None

    def list_events(self, tenant_id, *, status=None, event_type=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in OUTBOX_STATUSES:
            raise OutboxValidationError('Unknown event status')
        if event_type is not None:
            event_type = _clean_event_type(event_type)
        limit = self._clamp_limit(limit)
        offset = self._clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if event_type is not None:
            clauses.append('event_type=?')
            params.append(event_type)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY id ASC LIMIT ? OFFSET ?')
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise OutboxStorageError('Event outbox storage unavailable') from None
        return [self._row_dict(row) for row in rows]

    def list_due(self, tenant_id, *, limit=100):
        """List pending/failed events whose next_attempt_at is due now."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit = self._clamp_limit(limit, 100)
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                now = self._timestamp()
                rows = self._db.execute(
                    f"SELECT * FROM {TABLE} WHERE tenant_id=?"
                    " AND status IN ('pending','failed')"
                    ' AND next_attempt_at IS NOT NULL AND next_attempt_at<=?'
                    ' ORDER BY next_attempt_at ASC, id ASC LIMIT ?',
                    (tenant_id, now, limit)).fetchall()
            except OutboxError:
                raise
            except sqlite3.Error:
                raise OutboxStorageError('Event outbox storage unavailable') from None
        return [self._row_dict(row) for row in rows]

    def _transition_row(self, tenant_id, event_id, allowed_from, update_fn):
        tenant_id = _clean_tenant_id(tenant_id)
        event_id = self._clean_event_id(event_id)
        with self._lock:
            if self._closed:
                raise OutboxStorageError('Event outbox storage unavailable')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_event_locked(tenant_id, event_id)
                if row is None:
                    raise OutboxNotFoundError('Event not found')
                if row['status'] not in allowed_from:
                    raise OutboxTransitionError(
                        f"Invalid status transition: {row['status']} -> {update_fn['target']}")
                now = self._timestamp()
                updates = update_fn['build'](row, now)
                assignments = ', '.join(f'{name}=?' for name in updates)
                values = list(updates.values()) + [tenant_id, event_id]
                self._db.execute(
                    f'UPDATE {TABLE} SET {assignments} WHERE tenant_id=? AND id=?',
                    values)
                updated = self._fetch_event_locked(tenant_id, event_id)
                self._db.commit()
                return self._row_dict(updated)
            except OutboxError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise OutboxStorageError('Event outbox storage unavailable') from None

    def mark_sent(self, tenant_id, event_id):
        """Record a successful delivery attempt (pending/failed -> sent)."""
        return self._transition_row(tenant_id, event_id, ('pending', 'failed'), {
            'target': 'sent',
            'build': lambda row, now: {
                'status': 'sent', 'attempts': row['attempts'] + 1,
                'updated_at': now, 'sent_at': now,
                'next_attempt_at': None, 'last_error': None,
            },
        })

    def mark_failed(self, tenant_id, event_id, *, error='', retryable=True):
        """Record a failed attempt; retry with backoff or mark dead at limit."""
        if type(retryable) is not bool:
            raise OutboxValidationError('retryable must be true or false')
        error = _clean_error(error)

        def build(row, now):
            attempts = row['attempts'] + 1
            if not retryable or attempts >= self.max_attempts:
                return {
                    'status': 'dead', 'attempts': attempts, 'updated_at': now,
                    'failed_at': now, 'dead_at': now,
                    'next_attempt_at': None, 'last_error': error or None,
                }
            delay = compute_backoff(
                attempts, base_seconds=self.base_backoff_seconds,
                multiplier=self.backoff_multiplier,
                max_seconds=self.max_backoff_seconds)
            return {
                'status': 'failed', 'attempts': attempts, 'updated_at': now,
                'failed_at': now, 'dead_at': row['dead_at'],
                'next_attempt_at': now + delay, 'last_error': error or None,
            }

        return self._transition_row(tenant_id, event_id, ('pending', 'failed'), {
            'target': 'failed',
            'build': build,
        })

    def mark_dead(self, tenant_id, event_id, *, error=''):
        """Terminally stop a pending/failed event without further retries."""
        error = _clean_error(error)
        return self._transition_row(tenant_id, event_id, ('pending', 'failed'), {
            'target': 'dead',
            'build': lambda row, now: {
                'status': 'dead', 'attempts': row['attempts'],
                'updated_at': now, 'dead_at': now,
                'next_attempt_at': None, 'last_error': error or None,
            },
        })

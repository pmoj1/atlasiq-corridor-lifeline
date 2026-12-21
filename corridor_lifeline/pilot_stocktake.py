"""Tenant/site-scoped pilot fuel stocktake reconciliation backend (A361, stdlib only).

Audit of existing fuel/data-quality/threshold code before this module
(2026-12-21):
- ``pilot_data_quality.py`` (A319) evaluates supplied fuel-reading snapshots
  for completeness, freshness, range and duplicate anomalies against a
  read-only ``DataQualityPolicy``; it stores no stocktake session, caller-
  supplied recorded litres, physical tank count, variance/tolerance
  reconciliation or submit/approve/reject lifecycle. It is not duplicated here.
- ``pilot_fuel_thresholds.py`` (A345) stores tenant/site hours-to-reserve
  warning/critical alert rules with hysteresis, cooldown, escalation and
  evaluation history; it has no litres reconciliation, physical count,
  variance percent or approval workflow. This module does not duplicate or
  modify rule evaluation/alerting; future wiring may source recorded litres
  from validated readings/data-quality reports and optionally feed approved
  variance outcomes to existing threshold/notification consumers.
- ``fuel_ingestion.py``/``pilot_data.py`` validate and store reading snapshots
  and compute runway arithmetic; they perform no physical tank count
  reconciliation or two-person approval. ``pilot_delivery_confirmations.py``
  (A347) computes expected-vs-confirmed delivery quantity variance/timing per
  one-off delivery id, not a stocktake session lifecycle over recorded vs
  physical site stock. ``pilot_site_registry.py`` (A346) stores site metadata
  only. No existing stocktake reconciliation capability was found, so this new
  standalone module + tests add it without editing any existing file, HTTP,
  CLI or frontend code.

Contract summary:
- ``PilotStocktakeStore(path, *, now=None, id_generator=None)`` (alias
  ``PilotStocktakeRegistry``) uses private SQLite tables
  ``pilot_stocktake_sessions`` and append-only ``pilot_stocktake_history`` via
  ``prepare_private_sqlite`` (0600 file, ``:memory:`` supported, context
  manager/idempotent close). Session ids are generated
  ``stk_<24 lowercase hex>`` by default or via injectable
  ``id_generator(prefix)``; records are unique per ``(tenant_id, session_id)``
  and the same id may exist independently under another tenant.
- ``open_session(tenant_id, *, site_id, recorded_litres,
  tolerance_percent=0.0, created_by, at=None)`` requires clean tenant/site
  identifiers, strictly positive finite caller-supplied ``recorded_litres``,
  finite zero-or-more ``tolerance_percent`` and bounded secret-free creator.
  It creates one ``open`` session revision 1 with UTC timestamps, no physical
  count/variance yet, no fuel movement and a ``opened`` history event. No
  reading is read or written and no ledger/recorded value is derived silently.
- ``submit_session(tenant_id, session_id, *, physical_litres, submitted_by,
  at=None)`` accepts only an own-tenant ``open`` session and finite zero-or-more
  physical count litres; it computes deterministic ``variance_litres =
  physical_litres - recorded_litres`` and ``variance_percent = (variance_litres
  / recorded_litres) * 100`` (both rounded to 6 decimal places, `-0.0`
  normalized to `0.0`) plus exact ``within_tolerance = abs(variance_percent) <=
  tolerance_percent`` (exact boundary is within tolerance) and
  ``tolerance_exceeded = not within_tolerance``. The session moves to
  ``submitted`` with submitter/timestamp, revision increment and a
  ``submitted`` history event atomically; repeats/final states fail safely
  without mutation.
- Pure ``compute_stocktake_variance(recorded_litres, physical_litres,
  tolerance_percent=0.0)`` exposes the same validation/math for composition
  without persistence. It rejects non-finite/out-of-range/non-numeric inputs
  with fixed secret-free errors.
- ``approve_session(tenant_id, session_id, *, approver, reason=None,
  at=None)`` and ``reject_session(..., approver, reason, at=None)`` accept only
  own-tenant ``submitted`` sessions. The trimmed/casefolded approver identity
  must differ from the recorded submitter (``StocktakeSeparationError`` when
  self-approval/self-rejection is attempted), approvals are optional-reason
  while rejections require a bounded secret-free reason, decisions are final
  (repeat/conflicting decisions raise ``StocktakeStateError`` without
  mutation) and foreign/missing sessions raise the same generic
  ``StocktakeNotFoundError('Stocktake session not found')``. Decisions append
  ``approved``/``rejected`` events with before/after snapshots and revision.
- ``get_session`` returns the public record with chronological immutable
  ``audit_events`` or None (foreign/missing alike); ``list_sessions`` filters
  site/status with deterministic newest-first ordering and clamped pagination;
  ``list_history``/``list_audit`` expose own-tenant chronological events and
  ``get_history`` returns one own-tenant event or None. Public records include
  status booleans, recorded/physical/variance litres, variance percent,
  tolerance/within/exceeded flags, revision and lifecycle actor+UTC metadata,
  ``fuel_movement_performed=False``, ``external_calls=0``. SQLite triggers
  retain session rows (no DELETE), protect immutable fields/revision and
  submitted/final state snapshots, restrict lifecycle transitions to
  ``open -> submitted`` and ``submitted -> approved/rejected`` and reject any
  UPDATE/DELETE of history rows.
- Timestamps use injected clock or explicit aware ``at`` overrides; inputs and
  errors are secret-free and never echo raw values, secrets or paths. No
  actual fuel movement, delivery, sending, network, email, webhook, provider,
  deployment or external calls exist. Synthetic local fixtures only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

SESSIONS_TABLE = 'pilot_stocktake_sessions'
HISTORY_TABLE = 'pilot_stocktake_history'
STOCKTAKE_STATUSES = ('open', 'submitted', 'approved', 'rejected')
HISTORY_ACTIONS = ('opened', 'submitted', 'approved', 'rejected')
SESSION_ID_PREFIX = 'stk_'
SESSION_ID_PATTERN = r'^stk_[0-9a-f]{24}$'
_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_ID_LENGTH = 128
MAX_SESSION_ID_LENGTH = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LITRES = 1_000_000_000_000.0
MAX_PERCENT = 1_000_000.0
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {SESSIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    recorded_litres REAL NOT NULL CHECK(recorded_litres > 0),
    tolerance_percent REAL NOT NULL CHECK(tolerance_percent >= 0),
    status TEXT NOT NULL CHECK(status IN ('open','submitted','approved','rejected')),
    physical_litres REAL,
    variance_litres REAL,
    variance_percent REAL,
    within_tolerance INTEGER CHECK(within_tolerance IS NULL OR within_tolerance IN (0,1)),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    submitted_by TEXT,
    submitted_at REAL,
    decided_by TEXT,
    decided_at REAL,
    decision_reason TEXT,
    PRIMARY KEY(tenant_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_stocktake_sessions_tenant
    ON {SESSIONS_TABLE}(tenant_id, created_at DESC, session_id DESC);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('opened','submitted','approved','rejected')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_stocktake_history_tenant
    ON {HISTORY_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_stocktake_history_session
    ON {HISTORY_TABLE}(tenant_id, session_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_stocktake_sessions_no_delete
    BEFORE DELETE ON {SESSIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot stocktake sessions are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_stocktake_sessions_immutable
    BEFORE UPDATE ON {SESSIONS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.session_id IS NOT OLD.session_id
      OR NEW.site_id IS NOT OLD.site_id
      OR NEW.recorded_litres IS NOT OLD.recorded_litres
      OR NEW.tolerance_percent IS NOT OLD.tolerance_percent
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
      OR OLD.status IN ('approved','rejected')
      OR (OLD.status != 'open' AND (
          NEW.physical_litres IS NOT OLD.physical_litres
          OR NEW.variance_litres IS NOT OLD.variance_litres
          OR NEW.variance_percent IS NOT OLD.variance_percent
          OR NEW.within_tolerance IS NOT OLD.within_tolerance
          OR NEW.submitted_by IS NOT OLD.submitted_by
          OR NEW.submitted_at IS NOT OLD.submitted_at))
    BEGIN SELECT RAISE(ABORT, 'pilot stocktake immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_stocktake_sessions_transition
    BEFORE UPDATE OF status ON {SESSIONS_TABLE}
    WHEN NOT ((OLD.status = 'open' AND NEW.status = 'submitted')
              OR (OLD.status = 'submitted' AND NEW.status IN ('approved','rejected')))
    BEGIN SELECT RAISE(ABORT, 'pilot stocktake invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_stocktake_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot stocktake history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_stocktake_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot stocktake history is append-only'); END;
"""


class StocktakeError(ValueError):
    """Fixed, secret-free stocktake error base."""

    status = 400
    code = 'stocktake_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class StocktakeValidationError(StocktakeError):
    status = 422
    code = 'stocktake_validation_error'


class StocktakeNotFoundError(StocktakeError):
    status = 404
    code = 'stocktake_not_found'


class StocktakeStateError(StocktakeError):
    status = 409
    code = 'stocktake_state_error'


class StocktakeSeparationError(StocktakeStateError):
    code = 'stocktake_separation_required'


class StocktakeStorageError(StocktakeError):
    status = 503
    code = 'stocktake_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise StocktakeValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_site_id(site_id):
    if not isinstance(site_id, str):
        raise StocktakeValidationError('Site id is invalid')
    cleaned = site_id.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_SITE_ID_LENGTH
        or cleaned[0] in "=+-@'"
        or not _valid_utf8(cleaned)
        or _has_control(cleaned)
        or _SECRET_TEXT.search(cleaned)
    ):
        raise StocktakeValidationError('Site id is invalid')
    return cleaned


def _clean_session_id(session_id):
    if (
        not isinstance(session_id, str)
        or not session_id
        or len(session_id) > MAX_SESSION_ID_LENGTH
        or session_id != session_id.strip()
        or not _valid_utf8(session_id)
        or _has_control(session_id)
        or _SESSION_ID_RE.fullmatch(session_id) is None
    ):
        raise StocktakeValidationError('Stocktake session id is invalid')
    return session_id


def _clean_actor(actor, label):
    if not isinstance(actor, str) or not actor.strip() or not _valid_utf8(actor):
        raise StocktakeValidationError(f'{label} is required')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise StocktakeValidationError(f'{label} is invalid')
    return cleaned


def _clean_optional_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise StocktakeValidationError('Decision reason is invalid')
    if _has_control(reason):
        raise StocktakeValidationError('Decision reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise StocktakeValidationError('Decision reason is invalid')
    return cleaned


def _clean_required_reason(reason):
    cleaned = _clean_optional_reason(reason)
    if cleaned is None:
        raise StocktakeValidationError('Rejection reason is required')
    return cleaned


def _finite_litres(value, label, *, positive):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StocktakeValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise StocktakeValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number') from None
    if not math.isfinite(number):
        raise StocktakeValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    if (positive and number <= 0) or number < 0 or number > MAX_LITRES:
        raise StocktakeValidationError(f'{label} is out of range')
    return number


def _clean_recorded_litres(value):
    return _finite_litres(value, 'recorded_litres', positive=True)


def _clean_physical_litres(value):
    return _finite_litres(value, 'physical_litres', positive=False)


def _clean_tolerance_percent(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StocktakeValidationError(
            'tolerance_percent must be a zero-or-more finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise StocktakeValidationError(
            'tolerance_percent must be a zero-or-more finite number') from None
    if not math.isfinite(number) or number < 0:
        raise StocktakeValidationError(
            'tolerance_percent must be a zero-or-more finite number')
    if number > MAX_PERCENT:
        raise StocktakeValidationError('tolerance_percent is out of range')
    return number


def _rounded_six(value):
    result = round(float(value), 6)
    if result == 0:
        return 0.0
    return result


def compute_stocktake_variance(recorded_litres, physical_litres,
                               tolerance_percent=0.0):
    """Deterministically compute litres/percent variance and tolerance flag.

    ``variance_litres = physical_litres - recorded_litres`` and
    ``variance_percent = (variance_litres / recorded_litres) * 100`` are
    rounded to 6 decimal places; tolerance comparison uses the exact decimal
    percent and counts an exact boundary as within tolerance.
    """
    recorded = _clean_recorded_litres(recorded_litres)
    physical = _clean_physical_litres(physical_litres)
    tolerance = _clean_tolerance_percent(tolerance_percent)
    recorded_d = Decimal(str(recorded))
    physical_d = Decimal(str(physical))
    tolerance_d = Decimal(str(tolerance))
    variance_d = physical_d - recorded_d
    percent_d = (variance_d / recorded_d) * Decimal('100')
    try:
        variance_value = float(variance_d)
        percent_value = float(percent_d)
    except (OverflowError, InvalidOperation, ValueError):
        raise StocktakeValidationError('Stocktake variance is out of range') from None
    if not math.isfinite(variance_value) or not math.isfinite(percent_value):
        raise StocktakeValidationError('Stocktake variance is out of range')
    within_tolerance = abs(percent_d) <= tolerance_d
    return {
        'recorded_litres': recorded,
        'physical_litres': physical,
        'variance_litres': _rounded_six(variance_value),
        'variance_percent': _rounded_six(percent_value),
        'tolerance_percent': tolerance,
        'within_tolerance': within_tolerance,
        'tolerance_exceeded': not within_tolerance,
    }


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise StocktakeValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise StocktakeValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise StocktakeValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise StocktakeValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise StocktakeValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise StocktakeValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise StocktakeValidationError(message)
        try:
            if _DATE_RE.fullmatch(cleaned):
                parsed_date = date.fromisoformat(cleaned)
                return datetime(
                    parsed_date.year, parsed_date.month, parsed_date.day,
                    tzinfo=timezone.utc)
            if 'T' not in cleaned:
                raise ValueError
            parsed = datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise StocktakeValidationError(message) from None
    raise StocktakeValidationError(message)


def _iso_epoch(value):
    if value is None:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()


def _clamp_limit(limit):
    try:
        return max(1, min(int(limit), MAX_LIST_LIMIT))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_LIST_LIMIT


def _clamp_offset(offset):
    try:
        return max(0, min(int(offset), MAX_OFFSET))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotStocktakeStore:
    """Tenant/site stocktake reconciliation sessions + append-only history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise StocktakeValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise StocktakeValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if getattr(self, '_db', None) is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            raise StocktakeStorageError('Stocktake storage unavailable') from None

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
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def _require_open_locked(self):
        if self._closed:
            raise StocktakeStorageError('Stocktake storage unavailable')

    def _timestamp(self, at=None):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise StocktakeValidationError('Stocktake clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(value, 'Stocktake date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self):
        if self._id_generator is None:
            return SESSION_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(SESSION_ID_PREFIX)
        except Exception:
            raise StocktakeValidationError(
                'Stocktake id generator is invalid') from None
        if not isinstance(value, str) or _SESSION_ID_RE.fullmatch(value) is None:
            raise StocktakeValidationError('Stocktake id generator is invalid')
        return value

    @staticmethod
    def _snapshot_from_row(row):
        within = row['within_tolerance']
        within_bool = None if within is None else bool(within)
        return {
            'session_id': row['session_id'],
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'status': row['status'],
            'is_open': row['status'] == 'open',
            'is_submitted': row['status'] == 'submitted',
            'is_approved': row['status'] == 'approved',
            'is_rejected': row['status'] == 'rejected',
            'recorded_litres': float(row['recorded_litres']),
            'physical_litres': (
                None if row['physical_litres'] is None
                else float(row['physical_litres'])),
            'variance_litres': (
                None if row['variance_litres'] is None
                else float(row['variance_litres'])),
            'variance_percent': (
                None if row['variance_percent'] is None
                else float(row['variance_percent'])),
            'tolerance_percent': float(row['tolerance_percent']),
            'within_tolerance': within_bool,
            'tolerance_exceeded': (
                None if within_bool is None else not within_bool),
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': _iso_epoch(row['created_at']),
            'updated_by': row['updated_by'],
            'updated_at': _iso_epoch(row['updated_at']),
            'submitted_by': row['submitted_by'],
            'submitted_at': _iso_epoch(row['submitted_at']),
            'decided_by': row['decided_by'],
            'decided_at': _iso_epoch(row['decided_at']),
            'decision_reason': row['decision_reason'],
            'fuel_movement_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'session_id': row['session_id'],
            'site_id': row['site_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': _iso_epoch(row['at']),
            'detail': json.loads(row['detail']),
        }

    def _fetch_session_locked(self, tenant_id, session_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {SESSIONS_TABLE}'
                ' WHERE tenant_id=? AND session_id=?',
                (tenant_id, session_id)).fetchone()
        except sqlite3.Error:
            raise StocktakeStorageError('Stocktake storage unavailable') from None

    def _fetch_events_locked(self, tenant_id, session_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {HISTORY_TABLE}'
                ' WHERE tenant_id=? AND session_id=? ORDER BY event_id ASC',
                (tenant_id, session_id)).fetchall()
        except sqlite3.Error:
            raise StocktakeStorageError('Stocktake storage unavailable') from None

    def _fresh_snapshot_locked(self, tenant_id, session_id):
        row = self._fetch_session_locked(tenant_id, session_id)
        if row is None:
            raise StocktakeStorageError('Stocktake storage unavailable')
        return self._snapshot_from_row(row)

    def _load_session_locked(self, tenant_id, session_id):
        row = self._fetch_session_locked(tenant_id, session_id)
        if row is None:
            return None
        events = self._fetch_events_locked(tenant_id, session_id)
        record = self._snapshot_from_row(row)
        record['audit_events'] = [self._event_public(e) for e in events]
        return record

    def _append_history_locked(self, tenant_id, session_id, site_id, action,
                               actor, at, detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {HISTORY_TABLE}'
                '(tenant_id,session_id,site_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?,?)',
                (tenant_id, session_id, site_id, action, actor, at, payload))
        except sqlite3.Error:
            raise StocktakeStorageError('Stocktake storage unavailable') from None

    def open_session(self, tenant_id, *, site_id, recorded_litres,
                     tolerance_percent=0.0, created_by, at=None):
        """Open one own-tenant/site stocktake session with caller litres."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        recorded = _clean_recorded_litres(recorded_litres)
        tolerance = _clean_tolerance_percent(tolerance_percent)
        created_by = _clean_actor(created_by, 'Creator')
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                session_id = self._new_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._db.execute(
                        f'SELECT 1 FROM {SESSIONS_TABLE}'
                        ' WHERE tenant_id=? AND session_id=?',
                        (tenant_id, session_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        continue
                    self._db.execute(
                        f'INSERT INTO {SESSIONS_TABLE}'
                        '(tenant_id,session_id,site_id,recorded_litres,'
                        ' tolerance_percent,status,physical_litres,'
                        ' variance_litres,variance_percent,within_tolerance,'
                        ' revision,created_by,created_at,updated_by,updated_at,'
                        ' submitted_by,submitted_at,decided_by,decided_at,'
                        ' decision_reason)'
                        " VALUES(?,?,?,?,?,'open',NULL,NULL,NULL,NULL,1,?,?,?,?,"
                        'NULL,NULL,NULL,NULL,NULL)',
                        (tenant_id, session_id, site_id, recorded, tolerance,
                         created_by, current, created_by, current))
                    snapshot = self._fresh_snapshot_locked(tenant_id, session_id)
                    self._append_history_locked(
                        tenant_id, session_id, site_id, 'opened', created_by,
                        current, {'after': snapshot})
                    self._db.commit()
                except StocktakeError:
                    self._rollback_quietly()
                    raise
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise StocktakeStorageError(
                        'Stocktake storage unavailable') from None
                return self._load_session_locked(tenant_id, session_id)
        raise StocktakeStorageError('Could not allocate stocktake session id')

    def submit_session(self, tenant_id, session_id, *, physical_litres,
                       submitted_by, at=None):
        """Submit physical count for an own-tenant open stocktake session."""
        tenant_id = _clean_tenant_id(tenant_id)
        session_id = _clean_session_id(session_id)
        physical = _clean_physical_litres(physical_litres)
        submitted_by = _clean_actor(submitted_by, 'Submitter')
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_session_locked(tenant_id, session_id)
                if row is None:
                    self._rollback_quietly()
                    raise StocktakeNotFoundError('Stocktake session not found')
                status = row['status']
                if status == 'submitted':
                    self._rollback_quietly()
                    raise StocktakeStateError(
                        'Stocktake session has already been submitted')
                if status in ('approved', 'rejected'):
                    self._rollback_quietly()
                    raise StocktakeStateError(
                        'Stocktake session is already decided')
                before = self._snapshot_from_row(row)
                variance = compute_stocktake_variance(
                    row['recorded_litres'], physical, row['tolerance_percent'])
                revision = before['revision'] + 1
                self._db.execute(
                    f'UPDATE {SESSIONS_TABLE} SET status=?, physical_litres=?,'
                    ' variance_litres=?, variance_percent=?, within_tolerance=?,'
                    ' revision=?, updated_by=?, updated_at=?, submitted_by=?,'
                    ' submitted_at=? WHERE tenant_id=? AND session_id=?',
                    ('submitted', variance['physical_litres'],
                     variance['variance_litres'], variance['variance_percent'],
                     1 if variance['within_tolerance'] else 0, revision,
                     submitted_by, current, submitted_by, current, tenant_id,
                     session_id))
                after = self._fresh_snapshot_locked(tenant_id, session_id)
                self._append_history_locked(
                    tenant_id, session_id, before['site_id'], 'submitted',
                    submitted_by, current, {
                        'before': before,
                        'after': after,
                        'revision': revision,
                    })
                self._db.commit()
            except StocktakeError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise StocktakeStorageError(
                    'Stocktake storage unavailable') from None
            return self._load_session_locked(tenant_id, session_id)

    def _decide_session(self, tenant_id, session_id, *, approver, reason,
                        new_status, action, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        session_id = _clean_session_id(session_id)
        approver = _clean_actor(approver, 'Approver')
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_session_locked(tenant_id, session_id)
                if row is None:
                    self._rollback_quietly()
                    raise StocktakeNotFoundError('Stocktake session not found')
                status = row['status']
                if status == 'open':
                    self._rollback_quietly()
                    raise StocktakeStateError(
                        'Stocktake session has not been submitted')
                if status in ('approved', 'rejected'):
                    self._rollback_quietly()
                    raise StocktakeStateError(
                        'Stocktake session is already decided')
                if approver.casefold() == row['submitted_by'].casefold():
                    self._rollback_quietly()
                    raise StocktakeSeparationError(
                        'Approver must differ from the submitter')
                before = self._snapshot_from_row(row)
                revision = before['revision'] + 1
                self._db.execute(
                    f'UPDATE {SESSIONS_TABLE} SET status=?, decided_by=?,'
                    ' decided_at=?, decision_reason=?, revision=?, updated_by=?,'
                    ' updated_at=? WHERE tenant_id=? AND session_id=?',
                    (new_status, approver, current, reason, revision, approver,
                     current, tenant_id, session_id))
                after = self._fresh_snapshot_locked(tenant_id, session_id)
                self._append_history_locked(
                    tenant_id, session_id, before['site_id'], action, approver,
                    current, {
                        'before': before,
                        'after': after,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except StocktakeError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise StocktakeStorageError(
                    'Stocktake storage unavailable') from None
            return self._load_session_locked(tenant_id, session_id)

    def approve_session(self, tenant_id, session_id, *, approver, reason=None,
                        at=None):
        """Approve one own-tenant submitted session (approver != submitter)."""
        cleaned_reason = _clean_optional_reason(reason)
        return self._decide_session(
            tenant_id, session_id, approver=approver, reason=cleaned_reason,
            new_status='approved', action='approved', at=at)

    def reject_session(self, tenant_id, session_id, *, approver, reason,
                       at=None):
        """Reject one own-tenant submitted session with required reason."""
        cleaned_reason = _clean_required_reason(reason)
        return self._decide_session(
            tenant_id, session_id, approver=approver, reason=cleaned_reason,
            new_status='rejected', action='rejected', at=at)

    def get_session(self, tenant_id, session_id):
        """Return one own-tenant public session record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        session_id = _clean_session_id(session_id)
        with self._lock:
            self._require_open_locked()
            return self._load_session_locked(tenant_id, session_id)

    def list_sessions(self, tenant_id, *, site_id=None, status=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant sessions deterministically with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_id is not None:
            site_id = _clean_site_id(site_id)
        if status is not None and status not in STOCKTAKE_STATUSES:
            raise StocktakeValidationError(
                'status must be one of: ' + ', '.join(STOCKTAKE_STATUSES))
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_id is not None:
            clauses.append('site_id=?')
            params.append(site_id)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {SESSIONS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, session_id DESC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                records = []
                for row in rows:
                    events = self._fetch_events_locked(
                        tenant_id, row['session_id'])
                    record = self._snapshot_from_row(row)
                    record['audit_events'] = [
                        self._event_public(event) for event in events]
                    records.append(record)
                return records
            except StocktakeError:
                raise
            except sqlite3.Error:
                raise StocktakeStorageError(
                    'Stocktake storage unavailable') from None

    def list_history(self, tenant_id, *, session_id=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if session_id is not None:
            session_id = _clean_session_id(session_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if session_id is not None:
            clauses.append('session_id=?')
            params.append(session_id)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {HISTORY_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise StocktakeStorageError(
                    'Stocktake storage unavailable') from None
        return [self._event_public(row) for row in rows]

    def list_audit(self, tenant_id, *, session_id=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history."""
        return self.list_history(
            tenant_id, session_id=session_id, limit=limit, offset=offset)

    def get_history(self, tenant_id, event_id):
        """Return one own-tenant history event or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(event_id) is not int or event_id <= 0:
            raise StocktakeValidationError('History event id is invalid')
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {HISTORY_TABLE}'
                    ' WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
            except sqlite3.Error:
                raise StocktakeStorageError(
                    'Stocktake storage unavailable') from None
        return self._event_public(row) if row is not None else None


PilotStocktakeRegistry = PilotStocktakeStore

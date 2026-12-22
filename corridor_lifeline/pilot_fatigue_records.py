"""Tenant-scoped pilot fatigue/rest period registry backend (A385, stdlib only).

Audit of existing driver/shift/availability code before this module
(2026-12-22):
- ``pilot_driver_registry.py`` (A363) stores tenant-scoped synthetic driver/
  operator labels, licence labels/classes/expiry dates and active/suspended/
  inactive lifecycle; it has no duty/rest periods, duration thresholds,
  rest-compliance flags, overlap rejection or period history.
- ``pilot_shift_roster.py`` (A371) stores immutable driver shift intervals
  with same-driver overlap rejection, hours clipping and shift audit events;
  it has no duty-vs-rest period kind, rest periods, caller-supplied
  max-duty/min-rest thresholds, rest-compliance flags or breach history.
- ``pilot_availability.py`` (A325), ``pilot_data_quality.py`` (A319) and
  ``pilot_corridor_disruptions.py`` (A374) evaluate availability windows,
  fuel-reading quality and corridor disruptions respectively; none stores
  driver/operator duty/rest intervals or caller-threshold fatigue math.
- Repo-wide grep found no fatigue/rest-period registry or
  ``pilot_fatigue_records.py``. This module is therefore ONE new standalone
  stdlib module + NEW tests only; it imports only ``prepare_private_sqlite``
  from ``tenant_auth``, edits no existing file (including ``mining_server.py``)
  and duplicates no driver/shift/availability/data-quality logic. Future
  service wiring may correlate opaque ``driver_label`` keys with driver/
  shift registries, but no foreign-key link is made here.

Honesty boundary (caller-supplied labels/values only):
- Every driver/operator identifier is an opaque caller-supplied label string,
  never a real person/contact channel; no names beyond labels, emails, phone
  numbers, addresses, licence numbers, dates of birth, payroll/price/currency,
  telematics payloads or free-text notes exist.
- ``period_kind`` is limited to ``duty`` or ``rest``. Start/end timestamps and
  duration hours are caller-supplied synthetic values with an injected clock;
  no GPS/telematics, device, provider, network or external call is used.
- Caller-supplied thresholds (``max_duty_hours`` and/or ``min_rest_hours``)
  are mathematical configuration values only: ``duty_over_max``,
  ``rest_below_min``, ``duty_compliant`` and ``rest_compliant`` flags are
  deterministic threshold comparisons, **not** legal/regulatory compliance
  certification, legal advice, employment-law approval or a real telematics/
  safety determination. Public records carry explicit honesty flags:
  ``caller_supplied_only=True``, ``legal_regulatory_compliance_claimed=False``,
  ``telematics_data_used=False`` and ``external_calls=0``.

Public contract:
- ``PilotFatigueRecordRegistry(path, *, now=None, id_generator=None)``
  (alias ``PilotFatigueRecordStore``) uses private SQLite tables
  ``pilot_fatigue_records`` and append-only ``pilot_fatigue_record_events``
  via ``prepare_private_sqlite`` (0600 file, ``:memory:`` supported, context
  manager/idempotent close; injectable clock plus explicit aware ``at``/
  ``start_at`` overrides). Record ids are generated ``fat_<24 lowercase hex>``
  by default or via injectable ``id_generator(prefix)`` with same-tenant
  collision retry; identity is scoped by ``(tenant_id, period_id)`` and same
  ids/driver labels may exist independently in another tenant. SQLite triggers
  reject UPDATE/DELETE on records and history rows (immutable append-only).
- ``record_period(tenant_id, driver_label, *, period_kind, end_at,
  thresholds, start_at=None, actor=None, at=None)`` requires a clean tenant;
  bounded trimmed valid-UTF8 control-free/secret-free opaque ``driver_label``
  (<=160 chars, normalized NFKC/whitespace/casefold key for filtering/overlap
  while preserving display label); ``period_kind`` in ``PERIOD_KINDS=
  ('duty','rest')``; timezone-aware finite ``start_at`` (defaults to the
  injected clock/explicit aware ``at``) and required timezone-aware
  ``end_at`` with ``end_at > start_at`` and bounded period duration from
  1 minute through 7 days (fixed secret-free errors otherwise; no freshness/
  future-skew or real-time check); non-empty Mapping ``thresholds`` with
  allowlisted keys ``max_duty_hours`` and/or ``min_rest_hours``, each finite
  non-boolean number in ``[0, 168]`` (caller-supplied only, no defaults
  invented); and bounded secret-free optional ``actor`` (default ``system``).
  It checks own-tenant same-driver (casefold-keyed) overlap over half-open
  intervals ``[start_at, end_at)``; touching endpoints do not overlap and
  different drivers/tenants never conflict. Any overlap raises
  ``FatigueOverlapError('Period overlaps an existing period for this driver')``
  with no write/event. Otherwise it inserts the immutable record with computed
  deterministic ``duration_hours`` (6-dp public rounding), threshold snapshot,
  compliance flags and appends a ``period_recorded`` history event atomically.
- Pure ``evaluate_rest_compliance(period_kind, duration_hours, thresholds)``
  validates inputs and deterministically computes caller-threshold math:
  ``duration_hours`` finite positive, threshold mapping as above; for a
  ``duty`` period ``duty_over_max=True`` iff ``max_duty_hours`` is supplied and
  ``duration_hours > max_duty_hours`` (exact equality is compliant) and
  ``duty_compliant`` is its negation when supplied else ``None``; for a
  ``rest`` period ``rest_below_min=True`` iff ``min_rest_hours`` is supplied
  and ``duration_hours < min_rest_hours`` (exact equality is compliant) and
  ``rest_compliant`` is its negation when supplied else ``None``; non-applicable
  flags are ``False`` and compliance fields ``None``; canonical
  ``breach_flags`` subset of ``('duty_over_max_hours',
  'rest_below_min_hours')``, ``breach_count`` and ``any_breach`` are returned
  with normalized ``thresholds``. Flags are computed from the caller-supplied
  thresholds only and are never a legal/regulatory certification.
- Read-only queries: ``get_period`` returns one own-tenant public record or
  None (foreign/missing alike); ``list_periods(tenant_id, *, driver_label=None,
  period_kind=None, breached_only=None, limit=200, offset=0)`` returns own-
  tenant records chronological ``start_at ASC, period_id ASC`` with validated
  optional normalized driver/kind filters, strict-boolean breached filter
  (True = any_breach, False = no breach, None = all) and strict pagination
  (limit integer 1..500, offset 0..100000); ``breach_history(tenant_id, *,
  driver_label=None, limit=200, offset=0)`` returns own-tenant breached
  periods chronological; ``list_events(tenant_id, *, period_id=None,
  driver_label=None, action=None, limit=200, offset=0)`` and aliases
  ``list_history``/``list_audit`` return chronological append-only audit
  events with optional filters and strict pagination. Public record fields:
  ``period_id, tenant_id, driver_label, period_kind, start_at, end_at,
  duration_hours, recorded_at, recorded_by, thresholds, duty_over_max,
  rest_below_min, duty_compliant, rest_compliant, breach_flags, breach_count,
  any_breach, caller_supplied_only, legal_regulatory_compliance_claimed,
  telematics_data_used, external_calls``. Event fields: ``event_id, tenant_id,
  period_id, driver_label, action, actor, at, detail``.
- Validation/overlap/storage errors are fixed secret-free subclasses with
  status/code and never echo raw inputs, labels, thresholds, secrets or paths;
  no logging, network, email/webhook, telematics, provider, deployment or
  external calls exist. Synthetic local SQLite fixtures only. **NOT YET READY
  FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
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

RECORDS_TABLE = 'pilot_fatigue_records'
EVENTS_TABLE = 'pilot_fatigue_record_events'
PERIOD_ID_PREFIX = 'fat_'
PERIOD_ID_PATTERN = r'^fat_[0-9a-f]{24}$'
_PERIOD_ID_RE = re.compile(PERIOD_ID_PATTERN)
PERIOD_KINDS = ('duty', 'rest')
EVENT_ACTIONS = ('period_recorded',)
THRESHOLD_KEYS = ('max_duty_hours', 'min_rest_hours')
BREACH_FLAG_NAMES = ('duty_over_max_hours', 'rest_below_min_hours')
MAX_TENANT_ID_LENGTH = 200
MAX_DRIVER_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_THRESHOLD_HOURS = 168.0
MIN_PERIOD_SECONDS = 60.0
MAX_PERIOD_SECONDS = 7 * 24 * 3600.0
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    period_id TEXT NOT NULL,
    driver_label TEXT NOT NULL,
    driver_key TEXT NOT NULL,
    period_kind TEXT NOT NULL CHECK(period_kind IN ('duty','rest')),
    start_at REAL NOT NULL,
    end_at REAL NOT NULL,
    duration_hours REAL NOT NULL CHECK(duration_hours > 0),
    recorded_at REAL NOT NULL,
    recorded_by TEXT NOT NULL,
    thresholds TEXT NOT NULL,
    duty_over_max INTEGER NOT NULL CHECK(duty_over_max IN (0,1)),
    rest_below_min INTEGER NOT NULL CHECK(rest_below_min IN (0,1)),
    any_breach INTEGER NOT NULL CHECK(any_breach IN (0,1)),
    breach_flags TEXT NOT NULL,
    PRIMARY KEY(tenant_id, period_id),
    CHECK(end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_driver_time
    ON {RECORDS_TABLE}(tenant_id, driver_key, start_at ASC, period_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_tenant_time
    ON {RECORDS_TABLE}(tenant_id, start_at ASC, period_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    period_id TEXT NOT NULL,
    driver_label TEXT NOT NULL,
    driver_key TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('period_recorded')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_events_period
    ON {EVENTS_TABLE}(tenant_id, period_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_records_no_update
    BEFORE UPDATE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_records_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue events are append-only'); END;
"""


class FatigueRecordError(ValueError):
    """Fixed, secret-free fatigue-record error base."""

    status = 400
    code = 'fatigue_record_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FatigueValidationError(FatigueRecordError):
    status = 422
    code = 'fatigue_record_validation_error'


class FatigueConflictError(FatigueRecordError):
    status = 409
    code = 'fatigue_record_conflict'


class FatigueOverlapError(FatigueConflictError):
    code = 'fatigue_period_overlap'


class FatigueStorageError(FatigueRecordError):
    status = 503
    code = 'fatigue_record_storage_unavailable'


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
        raise FatigueValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_period_id(period_id):
    if (
        not isinstance(period_id, str)
        or not period_id
        or len(period_id) > 64
        or period_id != period_id.strip()
        or not _valid_utf8(period_id)
        or _has_control(period_id)
        or _PERIOD_ID_RE.fullmatch(period_id) is None
    ):
        raise FatigueValidationError('Period id is invalid')
    return period_id


def _clean_driver_label(driver_label):
    if (
        not isinstance(driver_label, str)
        or not driver_label.strip()
        or not _valid_utf8(driver_label)
    ):
        raise FatigueValidationError('driver_label is required')
    if _has_control(driver_label):
        raise FatigueValidationError('driver_label is invalid')
    cleaned = driver_label.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_DRIVER_LABEL_CHARS
        or _SECRET_TEXT.search(cleaned)
    ):
        raise FatigueValidationError('driver_label is invalid')
    key = ' '.join(unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise FatigueValidationError('driver_label is required')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not actor.strip() or not _valid_utf8(actor):
        raise FatigueValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise FatigueValidationError('Actor is invalid')
    return cleaned


def _clean_period_kind(period_kind):
    if period_kind not in PERIOD_KINDS:
        raise FatigueValidationError('period_kind must be duty or rest')
    return period_kind


def _bounded_hour_value(value, field, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FatigueValidationError(
            f'{field} must be a finite number from 0 to {MAX_THRESHOLD_HOURS:g}')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise FatigueValidationError(
            f'{field} must be a finite number from 0 to {MAX_THRESHOLD_HOURS:g}') from None
    if (not math.isfinite(number) or number < 0
            or (positive and number == 0)
            or number > MAX_THRESHOLD_HOURS):
        if field == 'duration_hours':
            raise FatigueValidationError(
                'duration_hours must be a finite positive number')
        raise FatigueValidationError(
            f'{field} must be a finite number from 0 to {MAX_THRESHOLD_HOURS:g}')
    return number


def _clean_thresholds(thresholds):
    if not isinstance(thresholds, Mapping):
        raise FatigueValidationError(
            'thresholds must be a non-empty object of caller-supplied thresholds')
    if not thresholds:
        raise FatigueValidationError(
            'thresholds must include at least one threshold')
    cleaned = {}
    for key, value in thresholds.items():
        if not isinstance(key, str) or key not in THRESHOLD_KEYS:
            raise FatigueValidationError('thresholds contains an unknown key')
        cleaned[key] = _bounded_hour_value(value, key)
    return {key: cleaned[key] for key in sorted(cleaned)}


def evaluate_rest_compliance(period_kind, duration_hours, thresholds):
    """Deterministic caller-threshold duty/rest compliance math only."""
    period_kind = _clean_period_kind(period_kind)
    duration = _bounded_hour_value(
        duration_hours, 'duration_hours', positive=True)
    cleaned_thresholds = _clean_thresholds(thresholds)
    duty_over_max = (
        period_kind == 'duty'
        and 'max_duty_hours' in cleaned_thresholds
        and duration > cleaned_thresholds['max_duty_hours'])
    rest_below_min = (
        period_kind == 'rest'
        and 'min_rest_hours' in cleaned_thresholds
        and duration < cleaned_thresholds['min_rest_hours'])
    duty_compliant = None
    if period_kind == 'duty' and 'max_duty_hours' in cleaned_thresholds:
        duty_compliant = not duty_over_max
    rest_compliant = None
    if period_kind == 'rest' and 'min_rest_hours' in cleaned_thresholds:
        rest_compliant = not rest_below_min
    flag_values = {
        'duty_over_max_hours': duty_over_max,
        'rest_below_min_hours': rest_below_min,
    }
    breach_flags = [name for name in BREACH_FLAG_NAMES if flag_values[name]]
    return {
        'period_kind': period_kind,
        'duration_hours': duration,
        'thresholds': cleaned_thresholds,
        'duty_over_max': duty_over_max,
        'rest_below_min': rest_below_min,
        'duty_compliant': duty_compliant,
        'rest_compliant': rest_compliant,
        'breach_flags': breach_flags,
        'breach_count': len(breach_flags),
        'any_breach': bool(breach_flags),
    }


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise FatigueValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise FatigueValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise FatigueValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise FatigueValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FatigueValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise FatigueValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise FatigueValidationError(message)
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
            raise FatigueValidationError(message) from None
    raise FatigueValidationError(message)


def _rounded_six(value):
    result = round(float(value), 6)
    if result == 0:
        return 0.0
    return result


def _iso_epoch(value):
    if value is None:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FatigueValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
        raise FatigueValidationError(
            f'offset must be an integer from 0 to {MAX_OFFSET}')


class PilotFatigueRecordRegistry:
    """Tenant-scoped opaque-label duty/rest periods and threshold history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise FatigueValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FatigueValidationError('id_generator must be callable')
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
            raise FatigueStorageError('Fatigue record storage unavailable') from None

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
            raise FatigueStorageError('Fatigue record storage unavailable')

    def _timestamp(self, at=None):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise FatigueValidationError(
                    'Fatigue record clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(
            value, 'Fatigue record date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_period_id(self):
        if self._id_generator is None:
            return PERIOD_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(PERIOD_ID_PREFIX)
        except Exception:
            raise FatigueValidationError(
                'Period id generator is invalid') from None
        if not isinstance(value, str) or _PERIOD_ID_RE.fullmatch(value) is None:
            raise FatigueValidationError('Period id generator is invalid')
        return value

    @staticmethod
    def _snapshot_from_row(row):
        flags = json.loads(row['breach_flags'])
        thresholds = json.loads(row['thresholds'])
        kind = row['period_kind']
        duty_compliant = None
        if kind == 'duty' and 'max_duty_hours' in thresholds:
            duty_compliant = not bool(row['duty_over_max'])
        rest_compliant = None
        if kind == 'rest' and 'min_rest_hours' in thresholds:
            rest_compliant = not bool(row['rest_below_min'])
        return {
            'period_id': row['period_id'],
            'tenant_id': row['tenant_id'],
            'driver_label': row['driver_label'],
            'period_kind': kind,
            'start_at': _iso_epoch(row['start_at']),
            'end_at': _iso_epoch(row['end_at']),
            'duration_hours': float(row['duration_hours']),
            'recorded_at': _iso_epoch(row['recorded_at']),
            'recorded_by': row['recorded_by'],
            'thresholds': thresholds,
            'duty_over_max': bool(row['duty_over_max']),
            'rest_below_min': bool(row['rest_below_min']),
            'duty_compliant': duty_compliant,
            'rest_compliant': rest_compliant,
            'breach_flags': list(flags),
            'breach_count': len(flags),
            'any_breach': bool(row['any_breach']),
            'caller_supplied_only': True,
            'legal_regulatory_compliance_claimed': False,
            'telematics_data_used': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'period_id': row['period_id'],
            'driver_label': row['driver_label'],
            'action': row['action'],
            'actor': row['actor'],
            'at': _iso_epoch(row['at']),
            'detail': json.loads(row['detail']),
        }

    def _fetch_period_locked(self, tenant_id, period_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {RECORDS_TABLE}'
                ' WHERE tenant_id=? AND period_id=?',
                (tenant_id, period_id)).fetchone()
        except sqlite3.Error:
            raise FatigueStorageError('Fatigue record storage unavailable') from None

    def _append_event_locked(self, tenant_id, period_id, driver_label,
                             driver_key, actor, at, detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,period_id,driver_label,driver_key,action,actor,'
                ' at,detail)'
                " VALUES(?,?,?,?,'period_recorded',?,?,?)",
                (tenant_id, period_id, driver_label, driver_key, actor, at,
                 payload))
        except sqlite3.Error:
            raise FatigueStorageError('Fatigue record storage unavailable') from None

    def record_period(self, tenant_id, driver_label, *, period_kind, end_at,
                      thresholds, start_at=None, actor=None, at=None):
        """Record one immutable own-tenant duty/rest period."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_clean, driver_key = _clean_driver_label(driver_label)
        kind = _clean_period_kind(period_kind)
        recorded_dt = self._timestamp(at)
        start_dt = (
            recorded_dt if start_at is None
            else _coerce_datetime(
                start_at, 'start_at must be a timezone-aware timestamp'))
        end_dt = _coerce_datetime(
            end_at, 'end_at must be a timezone-aware timestamp')
        seconds = (end_dt - start_dt).total_seconds()
        if seconds <= 0:
            raise FatigueValidationError('end_at must be after start_at')
        if seconds < MIN_PERIOD_SECONDS or seconds > MAX_PERIOD_SECONDS:
            raise FatigueValidationError(
                'Period duration must be between 1 minute and 7 days')
        duration_hours = _rounded_six(seconds / 3600.0)
        compliance = evaluate_rest_compliance(kind, duration_hours, thresholds)
        actor = _clean_actor(actor)
        start_ts = start_dt.timestamp()
        end_ts = end_dt.timestamp()
        recorded_ts = recorded_dt.timestamp()
        thresholds_json = json.dumps(
            compliance['thresholds'], sort_keys=True, separators=(',', ':'))
        flags_json = json.dumps(
            compliance['breach_flags'], separators=(',', ':'))
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                period_id = self._new_period_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {RECORDS_TABLE}'
                        ' WHERE tenant_id=? AND period_id=?',
                        (tenant_id, period_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    overlapping = self._db.execute(
                        f'SELECT 1 FROM {RECORDS_TABLE}'
                        ' WHERE tenant_id=? AND driver_key=?'
                        ' AND start_at < ? AND end_at > ? LIMIT 1',
                        (tenant_id, driver_key, end_ts, start_ts)).fetchone()
                    if overlapping is not None:
                        self._rollback_quietly()
                        raise FatigueOverlapError(
                            'Period overlaps an existing period for this driver')
                    self._db.execute(
                        f'INSERT INTO {RECORDS_TABLE}'
                        '(tenant_id,period_id,driver_label,driver_key,'
                        ' period_kind,start_at,end_at,duration_hours,'
                        ' recorded_at,recorded_by,thresholds,duty_over_max,'
                        ' rest_below_min,any_breach,breach_flags)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, period_id, driver_clean, driver_key, kind,
                         start_ts, end_ts, duration_hours, recorded_ts, actor,
                         thresholds_json,
                         1 if compliance['duty_over_max'] else 0,
                         1 if compliance['rest_below_min'] else 0,
                         1 if compliance['any_breach'] else 0, flags_json))
                    row = self._fetch_period_locked(tenant_id, period_id)
                    if row is None:
                        raise FatigueStorageError(
                            'Fatigue record storage unavailable')
                    snapshot = self._snapshot_from_row(row)
                    self._append_event_locked(
                        tenant_id, period_id, driver_clean, driver_key, actor,
                        recorded_ts, {'after': snapshot})
                    self._db.commit()
                except FatigueRecordError:
                    self._rollback_quietly()
                    raise
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FatigueStorageError(
                        'Fatigue record storage unavailable') from None
                return snapshot
        raise FatigueStorageError('Could not allocate fatigue period id')

    def get_period(self, tenant_id, period_id):
        """Return one own-tenant public fatigue period or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        period_id = _clean_period_id(period_id)
        with self._lock:
            self._require_open_locked()
            row = self._fetch_period_locked(tenant_id, period_id)
        return self._snapshot_from_row(row) if row is not None else None

    def list_periods(self, tenant_id, *, driver_label=None, period_kind=None,
                     breached_only=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant duty/rest periods chronological with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_key = None
        if driver_label is not None:
            _cleaned, driver_key = _clean_driver_label(driver_label)
        if period_kind is not None:
            period_kind = _clean_period_kind(period_kind)
        if breached_only is not None and type(breached_only) is not bool:
            raise FatigueValidationError('breached_only must be a boolean')
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if driver_key is not None:
            clauses.append('driver_key=?')
            params.append(driver_key)
        if period_kind is not None:
            clauses.append('period_kind=?')
            params.append(period_kind)
        if breached_only is True:
            clauses.append('any_breach=1')
        elif breached_only is False:
            clauses.append('any_breach=0')
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {RECORDS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY start_at ASC, period_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FatigueStorageError(
                    'Fatigue record storage unavailable') from None
        return [self._snapshot_from_row(row) for row in rows]

    def breach_history(self, tenant_id, *, driver_label=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant breached duty/rest periods chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_key = None
        if driver_label is not None:
            _cleaned, driver_key = _clean_driver_label(driver_label)
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?', 'any_breach=1']
        params = [tenant_id]
        if driver_key is not None:
            clauses.append('driver_key=?')
            params.append(driver_key)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {RECORDS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY start_at ASC, period_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FatigueStorageError(
                    'Fatigue record storage unavailable') from None
        return [self._snapshot_from_row(row) for row in rows]

    def list_events(self, tenant_id, *, period_id=None, driver_label=None,
                    action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if period_id is not None:
            period_id = _clean_period_id(period_id)
        driver_key = None
        if driver_label is not None:
            _cleaned, driver_key = _clean_driver_label(driver_label)
        if action is not None and action not in EVENT_ACTIONS:
            raise FatigueValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if period_id is not None:
            clauses.append('period_id=?')
            params.append(period_id)
        if driver_key is not None:
            clauses.append('driver_key=?')
            params.append(driver_key)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FatigueStorageError(
                    'Fatigue record storage unavailable') from None
        return [self._event_public(row) for row in rows]

    def list_history(self, tenant_id, *, period_id=None, driver_label=None,
                     action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_events."""
        return self.list_events(
            tenant_id, period_id=period_id, driver_label=driver_label,
            action=action, limit=limit, offset=offset)

    def list_audit(self, tenant_id, *, period_id=None, driver_label=None,
                   action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_events."""
        return self.list_events(
            tenant_id, period_id=period_id, driver_label=driver_label,
            action=action, limit=limit, offset=offset)


PilotFatigueRecordStore = PilotFatigueRecordRegistry

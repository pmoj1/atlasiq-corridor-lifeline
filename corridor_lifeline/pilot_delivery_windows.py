"""Tenant/site-scoped recurring pilot delivery-window scheduling backend (A352).

Audit of existing delivery/scheduling code before this module (2026-12-21):
- ``pilot_delivery_confirmations.py`` (A347) records one-off expected delivery
  windows as explicit UTC timestamps per ``delivery_id`` for expected/confirmed
  litres, variance and timing evaluation; its module audit explicitly notes
  there is no separate tenant/site delivery schedule registry. It has no
  recurring weekday allowlist, local start/end times, timezone validation,
  blackout dates, overlap rejection or next-window computation.
- ``pilot_maintenance_windows.py`` (A340) stores maintenance-operation windows
  (UTC weekday minutes or one-off UTC dates, no ``site_id``, no local IANA
  timezone conversion, no blackout dates) with maintenance overlap/next-window
  logic. Delivery windows are a distinct tenant/site commercial scheduling
  domain using local site times, IANA timezones, weekday allowlists and
  blackout dates; no maintenance-window table, code or tests are reused or
  duplicated.
- ``fuel_ingestion.py``/``pilot_data.py`` store optional delivery fields inside
  each reading snapshot; the confirmed-delivery rule only counts explicitly
  confirmed deliveries and never plans recurring valid delivery windows.
  ``pilot_report_digest.py`` has a daily/weekly digest timezone schedule but no
  blackout dates, site scope, overlap rejection or delivery occurrences;
  ``pilot_notification_prefs.py`` has quiet-hours helpers only.
  ``pilot_site_registry.py`` (A346) stores site metadata/timezone but no
  recurring delivery windows. No existing recurring delivery-window scheduling
  capability was found, so this new standalone stdlib-only module and tests
  add it without editing existing files, HTTP, CLI or frontend code.

Contract summary:
- ``PilotDeliveryWindowStore(path, *, now=None, id_generator=None)`` (alias
  ``PilotDeliveryWindowRegistry``) uses private SQLite tables
  ``pilot_delivery_windows`` (active records) and append-only
  ``pilot_delivery_window_history`` (created/updated/deleted audit events) via
  ``prepare_private_sqlite`` (0600 file, ``:memory:`` supported, context manager
  and idempotent close). Each record is scoped by ``(tenant_id, window_id)``
  (generated ``dwin_<24 lowercase hex>`` ids or injectable generator), has
  ``tenant_id``/``site_id``, non-empty unique integer ``weekdays`` allowlist
  (Monday=0..Sunday=6), canonical local ``HH:MM`` ``start_time``/``end_time``
  (``start_time != end_time``; end earlier than start denotes an overnight
  window crossing local midnight), validated IANA ``timezone`` label via
  ``zoneinfo.ZoneInfo``, unique sorted ``YYYY-MM-DD`` local ``blackout_dates``,
  optional bounded secret-free ``label``, revision, creator/updater UTC
  metadata and computed ``duration_minutes``/``overnight`` flags. All active
  windows for one own-tenant site must share the same timezone label.
- ``create_window(tenant_id, *, site_id, weekdays, start_time, end_time,
  timezone, blackout_dates=(), label=None, actor, at=None)`` validates all
  inputs, rejects own-tenant same-site weekday/time overlap
  (``DeliveryWindowOverlapError``) and per-site timezone mismatch, inserts
  revision 1 and appends a ``created`` history event atomically.
  ``update_window(tenant_id, window_id, *, actor, weekdays=_UNSET,
  start_time=_UNSET, end_time=_UNSET, timezone=_UNSET,
  blackout_dates=_UNSET, label=_UNSET, at=None)`` performs a partial update:
  at least one field must change, overlap/timezone checks exclude the window
  itself, revision increments, updater/timestamp change and a history event
  records ``before``/``after`` snapshots plus exact field ``changes``.
  ``delete_window(...)`` removes the active own-tenant record and appends a
  ``deleted`` event retaining its ``before`` snapshot; ``get_window`` returns
  one public record or None (foreign/missing alike), and all mutations raise
  the same generic ``DeliveryWindowNotFoundError('Delivery window not found')``
  for foreign/missing ids. SQLite triggers protect immutable window fields/
  revision monotonicity and reject UPDATE/DELETE of history rows.
- Pure ``delivery_windows_overlap(window_a, window_b)`` compares validated
  weekday/time specs as circular local-week minute intervals (including
  overnight and Sunday-to-Monday wrap; touching endpoints do not overlap;
  different tenants or sites are non-overlapping; same-site different
  timezones are rejected). Overlap checks ignore blackout dates (conservative
  weekly schedule overlap).
- ``next_window(tenant_id, site_id, *, at=None)`` computes the earliest own-
  tenant/site recurring occurrence whose UTC ``start_at`` is at/after the
  instant resolved from explicit ``at`` or the injected clock (inclusive start;
  tie-break ``(start_at, window_id)``), skipping an occurrence if either its
  local start date or local end date is in that window's blackout dates and
  handling IANA timezone/DST conversion through ``ZoneInfo`` (default fold
  selection for ambiguous local times; no extra gap policy). It returns
  deterministic UTC ``start_at``/``end_at``, local dates/end date, occurrence
  weekday, integer nonnegative ``starts_in_seconds``, window metadata/revision,
  ``duration_minutes``/``overnight``, ``external_calls=0`` or ``None`` when no
  window/occurrence exists in the bounded search horizon. No delivery is sent,
  queued or executed.
- ``list_windows`` / ``list_history`` / ``list_audit`` / ``get_history`` are
  tenant-filtered with bounded clamped pagination and deterministic ordering;
  list windows optionally filters site/weekday. Validation/storage errors are
  fixed secret-free subclasses with status/code and never echo raw inputs,
  secrets or paths. Timestamps are UTC ISO strings from injected clock/explicit
  overrides; no logging, network, email/webhook, deployment or external calls
  exist. Synthetic local fixtures only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .tenant_auth import prepare_private_sqlite

WINDOWS_TABLE = 'pilot_delivery_windows'
HISTORY_TABLE = 'pilot_delivery_window_history'
WEEKDAYS = (0, 1, 2, 3, 4, 5, 6)  # Monday=0 .. Sunday=6 local site time
HISTORY_ACTIONS = ('created', 'updated', 'deleted')
MINUTES_PER_DAY = 1440
MINUTES_PER_WEEK = 10080
WINDOW_ID_PREFIX = 'dwin_'
WINDOW_ID_PATTERN = r'^dwin_[0-9a-f]{24}$'
_WINDOW_ID_RE = re.compile(WINDOW_ID_PATTERN)
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_ID_LENGTH = 128
MAX_WINDOW_ID_LENGTH = 64
MAX_LABEL_CHARS = 120
MAX_ACTOR_CHARS = 254
MAX_BLACKOUT_DATES = 366
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000
MAX_NEXT_SEARCH_DAYS = MAX_BLACKOUT_DATES + 8

_LOCAL_TIME_RE = re.compile(r'^([01]?[0-9]|2[0-3]):([0-5][0-9])$')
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
CREATE TABLE IF NOT EXISTS {WINDOWS_TABLE} (
    tenant_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    weekdays TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    timezone TEXT NOT NULL,
    blackout_dates TEXT NOT NULL,
    label TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(tenant_id, window_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_delivery_windows_tenant_site
    ON {WINDOWS_TABLE}(tenant_id, site_id, start_time, window_id);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated','deleted')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_delivery_window_history_tenant
    ON {HISTORY_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_delivery_window_history_window
    ON {HISTORY_TABLE}(tenant_id, window_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_delivery_windows_immutable
    BEFORE UPDATE ON {WINDOWS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.window_id IS NOT OLD.window_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot delivery window immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_delivery_window_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot delivery window history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_delivery_window_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot delivery window history is append-only'); END;
"""

_UNSET = object()


class DeliveryWindowError(ValueError):
    """Fixed, secret-free delivery-window error base."""

    status = 400
    code = 'delivery_window_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DeliveryWindowValidationError(DeliveryWindowError):
    status = 422
    code = 'delivery_window_validation_error'


class DeliveryWindowNotFoundError(DeliveryWindowError):
    status = 404
    code = 'delivery_window_not_found'


class DeliveryWindowConflictError(DeliveryWindowError):
    status = 409
    code = 'delivery_window_conflict'


class DeliveryWindowOverlapError(DeliveryWindowConflictError):
    code = 'delivery_window_overlap'


class DeliveryWindowStorageError(DeliveryWindowError):
    status = 503
    code = 'delivery_window_storage_unavailable'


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
        raise DeliveryWindowValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_site_id(site_id):
    if not isinstance(site_id, str):
        raise DeliveryWindowValidationError('Site id is invalid')
    cleaned = site_id.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_SITE_ID_LENGTH
        or cleaned[0] in "=+-@'"
        or not _valid_utf8(cleaned)
        or _has_control(cleaned)
        or _SECRET_TEXT.search(cleaned)
    ):
        raise DeliveryWindowValidationError('Site id is invalid')
    return cleaned


def _clean_window_id(window_id):
    if (
        not isinstance(window_id, str)
        or not window_id
        or len(window_id) > MAX_WINDOW_ID_LENGTH
        or window_id != window_id.strip()
        or not _valid_utf8(window_id)
        or _has_control(window_id)
        or _WINDOW_ID_RE.fullmatch(window_id) is None
    ):
        raise DeliveryWindowValidationError('Delivery window id is invalid')
    return window_id


def _clean_weekdays(weekdays):
    if isinstance(weekdays, (str, bytes, bytearray, Mapping)):
        raise DeliveryWindowValidationError(
            'weekdays must be a non-empty list of unique integers from 0 (Monday) to 6 (Sunday)')
    try:
        values = list(weekdays)
    except TypeError:
        raise DeliveryWindowValidationError(
            'weekdays must be a non-empty list of unique integers from 0 (Monday) to 6 (Sunday)') from None
    if not values:
        raise DeliveryWindowValidationError(
            'weekdays must be a non-empty list of unique integers from 0 (Monday) to 6 (Sunday)')
    cleaned = []
    seen = set()
    for value in values:
        if type(value) is not int or value not in WEEKDAYS or value in seen:
            raise DeliveryWindowValidationError(
                'weekdays must be a non-empty list of unique integers from 0 (Monday) to 6 (Sunday)')
        seen.add(value)
        cleaned.append(value)
    return tuple(sorted(cleaned))


def _clean_local_time(value, label):
    if not isinstance(value, str) or not _valid_utf8(value) or _has_control(value):
        raise DeliveryWindowValidationError(f'{label} must be local HH:MM time')
    cleaned = value.strip()
    match = _LOCAL_TIME_RE.fullmatch(cleaned)
    if match is None:
        raise DeliveryWindowValidationError(f'{label} must be local HH:MM time')
    return f'{int(match.group(1)):02d}:{match.group(2)}'


def _clean_time_pair(start_time, end_time):
    start = _clean_local_time(start_time, 'start_time')
    end = _clean_local_time(end_time, 'end_time')
    if start == end:
        raise DeliveryWindowValidationError('end_time must differ from start_time')
    return start, end


def _local_minutes(value):
    hours, minutes = value.split(':', 1)
    return int(hours) * 60 + int(minutes)


def _duration_minutes(start_time, end_time):
    start = _local_minutes(start_time)
    end = _local_minutes(end_time)
    if end > start:
        return end - start
    return (MINUTES_PER_DAY - start) + end


def _clean_timezone(value):
    if not isinstance(value, str):
        raise DeliveryWindowValidationError('timezone must be a valid IANA timezone label')
    if not _valid_utf8(value) or _has_control(value):
        raise DeliveryWindowValidationError('timezone must be a valid IANA timezone label')
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > 64
        or any(char.isspace() for char in cleaned)
    ):
        raise DeliveryWindowValidationError('timezone must be a valid IANA timezone label')
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise DeliveryWindowValidationError(
            'timezone must be a valid IANA timezone label') from None
    return cleaned


def _clean_blackout_dates(blackout_dates):
    if isinstance(blackout_dates, (str, bytes, bytearray, Mapping)):
        raise DeliveryWindowValidationError(
            'blackout_dates must be a list of YYYY-MM-DD dates')
    try:
        values = list(blackout_dates)
    except TypeError:
        raise DeliveryWindowValidationError(
            'blackout_dates must be a list of YYYY-MM-DD dates') from None
    if len(values) > MAX_BLACKOUT_DATES:
        raise DeliveryWindowValidationError(
            f'blackout_dates must contain at most {MAX_BLACKOUT_DATES} dates')
    cleaned = []
    seen = set()
    for value in values:
        if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
            raise DeliveryWindowValidationError(
                'blackout_dates must be a list of YYYY-MM-DD dates')
        try:
            parsed = date.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise DeliveryWindowValidationError(
                'blackout_dates must be a list of YYYY-MM-DD dates') from None
        if parsed.isoformat() != value:
            raise DeliveryWindowValidationError(
                'blackout_dates must be a list of YYYY-MM-DD dates')
        if value in seen:
            raise DeliveryWindowValidationError('blackout_dates must be unique')
        seen.add(value)
        cleaned.append(value)
    return tuple(sorted(cleaned))


def _clean_label(label):
    if label is None:
        return None
    if not isinstance(label, str) or not _valid_utf8(label):
        raise DeliveryWindowValidationError('label is invalid')
    if _has_control(label):
        raise DeliveryWindowValidationError('label is invalid')
    cleaned = label.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_LABEL_CHARS or _SECRET_TEXT.search(cleaned):
        raise DeliveryWindowValidationError('label is invalid')
    return cleaned


def _clean_actor(actor):
    if not isinstance(actor, str) or not actor.strip() or not _valid_utf8(actor):
        raise DeliveryWindowValidationError('Actor is required')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise DeliveryWindowValidationError('Actor is invalid')
    return cleaned


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise DeliveryWindowValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise DeliveryWindowValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise DeliveryWindowValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise DeliveryWindowValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DeliveryWindowValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise DeliveryWindowValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise DeliveryWindowValidationError(message)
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
            raise DeliveryWindowValidationError(message) from None
    raise DeliveryWindowValidationError(message)


def _iso_datetime(instant):
    return instant.astimezone(timezone.utc).isoformat()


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


def _weekly_intervals(weekdays, start_time, end_time):
    start_min = _local_minutes(start_time)
    duration = _duration_minutes(start_time, end_time)
    intervals = []
    for weekday in weekdays:
        start = weekday * MINUTES_PER_DAY + start_min
        end = start + duration
        if end <= MINUTES_PER_WEEK:
            intervals.append((start, end))
        else:
            intervals.extend([
                (start, MINUTES_PER_WEEK),
                (0, end - MINUTES_PER_WEEK),
            ])
    return intervals


def _intervals_overlap(intervals_a, intervals_b):
    return any(
        a_start < b_end and b_start < a_end
        for a_start, a_end in intervals_a
        for b_start, b_end in intervals_b
    )


def _normalise_overlap_spec(window, label):
    if not isinstance(window, Mapping):
        raise DeliveryWindowValidationError(f'{label} must be an object')
    tenant_id = window.get('tenant_id')
    if tenant_id is not None:
        tenant_id = _clean_tenant_id(tenant_id)
    site_id = window.get('site_id')
    if site_id is not None:
        site_id = _clean_site_id(site_id)
    weekdays = _clean_weekdays(window.get('weekdays'))
    start_time, end_time = _clean_time_pair(
        window.get('start_time'), window.get('end_time'))
    timezone_label = window.get('timezone')
    if timezone_label is not None:
        timezone_label = _clean_timezone(timezone_label)
    return {
        'tenant_id': tenant_id,
        'site_id': site_id,
        'timezone': timezone_label,
        'intervals': _weekly_intervals(weekdays, start_time, end_time),
    }


def delivery_windows_overlap(window_a, window_b):
    """Return whether two recurring delivery-window weekly intervals overlap."""
    spec_a = _normalise_overlap_spec(window_a, 'window_a')
    spec_b = _normalise_overlap_spec(window_b, 'window_b')
    if (spec_a['tenant_id'] is not None and spec_b['tenant_id'] is not None
            and spec_a['tenant_id'] != spec_b['tenant_id']):
        return False
    if (spec_a['site_id'] is not None and spec_b['site_id'] is not None
            and spec_a['site_id'] != spec_b['site_id']):
        return False
    if (spec_a['timezone'] is not None and spec_b['timezone'] is not None
            and spec_a['timezone'] != spec_b['timezone']):
        raise DeliveryWindowValidationError(
            'Delivery windows for the same site must use the same timezone')
    return _intervals_overlap(spec_a['intervals'], spec_b['intervals'])


def _local_to_utc(local_date, hour, minute, zone):
    local = datetime(
        local_date.year, local_date.month, local_date.day,
        hour, minute, tzinfo=zone)
    return local.astimezone(timezone.utc)


def _seconds_until(start, current):
    delta = start - current
    return (
        (delta.days * 86400 + delta.seconds) * 1_000_000
        + delta.microseconds
    ) // 1_000_000


class PilotDeliveryWindowStore:
    """Tenant/site delivery-window registry with append-only change history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise DeliveryWindowValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise DeliveryWindowValidationError('id_generator must be callable')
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
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable') from None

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
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable')

    def _timestamp(self, at=None):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise DeliveryWindowValidationError(
                    'Delivery window clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(value, 'Delivery window date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self):
        if self._id_generator is None:
            return WINDOW_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(WINDOW_ID_PREFIX)
        except Exception:
            raise DeliveryWindowValidationError(
                'Delivery window id generator is invalid') from None
        if not isinstance(value, str) or _WINDOW_ID_RE.fullmatch(value) is None:
            raise DeliveryWindowValidationError(
                'Delivery window id generator is invalid')
        return value

    @staticmethod
    def _row_to_window(row):
        weekdays = json.loads(row['weekdays'])
        blackout_dates = json.loads(row['blackout_dates'])
        duration = _duration_minutes(row['start_time'], row['end_time'])
        return {
            'window_id': row['window_id'],
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'weekdays': list(weekdays),
            'start_time': row['start_time'],
            'end_time': row['end_time'],
            'timezone': row['timezone'],
            'blackout_dates': list(blackout_dates),
            'label': row['label'],
            'duration_minutes': duration,
            'overnight': _local_minutes(row['end_time']) < _local_minutes(row['start_time']),
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': _iso_epoch(row['created_at']),
            'updated_by': row['updated_by'],
            'updated_at': _iso_epoch(row['updated_at']),
            'external_calls': 0,
        }

    @staticmethod
    def _history_public(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'window_id': row['window_id'],
            'site_id': row['site_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': _iso_epoch(row['at']),
            'detail': json.loads(row['detail']),
        }

    def _fetch_window_locked(self, tenant_id, window_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {WINDOWS_TABLE}'
                ' WHERE tenant_id=? AND window_id=?',
                (tenant_id, window_id)).fetchone()
        except sqlite3.Error:
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable') from None

    def _append_history_locked(self, tenant_id, window_id, site_id, action,
                               actor, at, detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {HISTORY_TABLE}'
                '(tenant_id,window_id,site_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?,?)',
                (tenant_id, window_id, site_id, action, actor, at, payload))
        except sqlite3.Error:
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable') from None

    def _check_timezone_conflict_locked(self, tenant_id, site_id, timezone_label,
                                        *, exclude_window_id=None):
        try:
            rows = self._db.execute(
                f'SELECT window_id, timezone FROM {WINDOWS_TABLE}'
                ' WHERE tenant_id=? AND site_id=?',
                (tenant_id, site_id)).fetchall()
        except sqlite3.Error:
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable') from None
        for row in rows:
            if row['window_id'] == exclude_window_id:
                continue
            if row['timezone'] != timezone_label:
                raise DeliveryWindowConflictError(
                    'All delivery windows for a site must use the same timezone')

    def _check_overlap_locked(self, tenant_id, site_id, weekdays, start_time,
                              end_time, *, exclude_window_id=None):
        try:
            rows = self._db.execute(
                f'SELECT window_id, weekdays, start_time, end_time'
                f' FROM {WINDOWS_TABLE}'
                ' WHERE tenant_id=? AND site_id=?',
                (tenant_id, site_id)).fetchall()
        except sqlite3.Error:
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable') from None
        candidate = _weekly_intervals(weekdays, start_time, end_time)
        for row in rows:
            if row['window_id'] == exclude_window_id:
                continue
            existing = _weekly_intervals(
                json.loads(row['weekdays']), row['start_time'], row['end_time'])
            if _intervals_overlap(candidate, existing):
                raise DeliveryWindowOverlapError(
                    'Delivery window overlaps an existing window for this site')

    def _fetch_window_after_write_locked(self, tenant_id, window_id):
        row = self._fetch_window_locked(tenant_id, window_id)
        if row is None:
            raise DeliveryWindowStorageError(
                'Delivery window storage unavailable')
        return self._row_to_window(row)

    def create_window(self, tenant_id, *, site_id, weekdays, start_time,
                      end_time, timezone, blackout_dates=(), label=None,
                      actor, at=None):
        """Create one own-tenant/site recurring delivery window."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        weekdays = _clean_weekdays(weekdays)
        start_time, end_time = _clean_time_pair(start_time, end_time)
        timezone_label = _clean_timezone(timezone)
        blackouts = _clean_blackout_dates(blackout_dates)
        label = _clean_label(label)
        actor = _clean_actor(actor)
        current = self._timestamp(at).timestamp()
        weekdays_json = json.dumps(list(weekdays), separators=(',', ':'))
        blackouts_json = json.dumps(list(blackouts), separators=(',', ':'))
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                window_id = self._new_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {WINDOWS_TABLE}'
                        ' WHERE tenant_id=? AND window_id=?',
                        (tenant_id, window_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    self._check_timezone_conflict_locked(
                        tenant_id, site_id, timezone_label)
                    self._check_overlap_locked(
                        tenant_id, site_id, weekdays, start_time, end_time)
                    self._db.execute(
                        f'INSERT INTO {WINDOWS_TABLE}'
                        '(tenant_id,window_id,site_id,weekdays,start_time,'
                        ' end_time,timezone,blackout_dates,label,revision,'
                        ' created_by,created_at,updated_by,updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,1,?,?,?,?)',
                        (tenant_id, window_id, site_id, weekdays_json,
                         start_time, end_time, timezone_label, blackouts_json,
                         label, actor, current, actor, current))
                    snapshot = self._fetch_window_after_write_locked(
                        tenant_id, window_id)
                    self._append_history_locked(
                        tenant_id, window_id, site_id, 'created', actor,
                        current, {'after': snapshot})
                    self._db.commit()
                except DeliveryWindowError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    raise DeliveryWindowStorageError(
                        'Delivery window storage unavailable') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise DeliveryWindowStorageError(
                        'Delivery window storage unavailable') from None
                return snapshot
        raise DeliveryWindowStorageError('Could not allocate delivery window id')

    def update_window(self, tenant_id, window_id, *, actor, weekdays=_UNSET,
                      start_time=_UNSET, end_time=_UNSET, timezone=_UNSET,
                      blackout_dates=_UNSET, label=_UNSET, at=None):
        """Partially update one own-tenant delivery window and append history."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        actor = _clean_actor(actor)
        provided = {
            'weekdays': weekdays, 'start_time': start_time,
            'end_time': end_time, 'timezone': timezone,
            'blackout_dates': blackout_dates, 'label': label,
        }
        if all(value is _UNSET for value in provided.values()):
            raise DeliveryWindowValidationError(
                'Delivery window update must change at least one field')
        new_weekdays = None if weekdays is _UNSET else _clean_weekdays(weekdays)
        new_start = (None if start_time is _UNSET
                     else _clean_local_time(start_time, 'start_time'))
        new_end = (None if end_time is _UNSET
                   else _clean_local_time(end_time, 'end_time'))
        new_timezone = (None if timezone is _UNSET
                        else _clean_timezone(timezone))
        new_blackouts = (None if blackout_dates is _UNSET
                         else _clean_blackout_dates(blackout_dates))
        new_label = None if label is _UNSET else _clean_label(label)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_window_locked(tenant_id, window_id)
                if row is None:
                    self._rollback_quietly()
                    raise DeliveryWindowNotFoundError('Delivery window not found')
                before = self._row_to_window(row)
                final_weekdays = (
                    before['weekdays'] if weekdays is _UNSET
                    else list(new_weekdays))
                final_start = before['start_time'] if start_time is _UNSET else new_start
                final_end = before['end_time'] if end_time is _UNSET else new_end
                final_timezone = before['timezone'] if timezone is _UNSET else new_timezone
                final_blackouts = (
                    before['blackout_dates'] if blackout_dates is _UNSET
                    else list(new_blackouts))
                final_label = before['label'] if label is _UNSET else new_label
                _clean_time_pair(final_start, final_end)
                candidate_fields = {
                    'weekdays': final_weekdays,
                    'start_time': final_start,
                    'end_time': final_end,
                    'timezone': final_timezone,
                    'blackout_dates': final_blackouts,
                    'label': final_label,
                }
                changes = {}
                for field, value in candidate_fields.items():
                    if before[field] != value:
                        changes[field] = {'from': before[field], 'to': value}
                if not changes:
                    self._rollback_quietly()
                    raise DeliveryWindowValidationError(
                        'Delivery window update must change at least one field')
                self._check_timezone_conflict_locked(
                    tenant_id, before['site_id'], final_timezone,
                    exclude_window_id=window_id)
                self._check_overlap_locked(
                    tenant_id, before['site_id'], final_weekdays,
                    final_start, final_end, exclude_window_id=window_id)
                revision = before['revision'] + 1
                weekdays_json = json.dumps(
                    list(final_weekdays), separators=(',', ':'))
                blackouts_json = json.dumps(
                    list(final_blackouts), separators=(',', ':'))
                self._db.execute(
                    f'UPDATE {WINDOWS_TABLE} SET weekdays=?, start_time=?,'
                    ' end_time=?, timezone=?, blackout_dates=?, label=?,'
                    ' revision=?, updated_by=?, updated_at=?'
                    ' WHERE tenant_id=? AND window_id=?',
                    (weekdays_json, final_start, final_end, final_timezone,
                     blackouts_json, final_label, revision, actor, current,
                     tenant_id, window_id))
                after = self._fetch_window_after_write_locked(
                    tenant_id, window_id)
                self._append_history_locked(
                    tenant_id, window_id, before['site_id'], 'updated', actor,
                    current, {
                        'before': before,
                        'after': after,
                        'changes': changes,
                        'revision': revision,
                    })
                self._db.commit()
            except DeliveryWindowError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
            return after

    def delete_window(self, tenant_id, window_id, *, actor, at=None):
        """Delete one own-tenant active window, retaining its history event."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        actor = _clean_actor(actor)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_window_locked(tenant_id, window_id)
                if row is None:
                    self._rollback_quietly()
                    raise DeliveryWindowNotFoundError('Delivery window not found')
                before = self._row_to_window(row)
                self._db.execute(
                    f'DELETE FROM {WINDOWS_TABLE}'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id))
                self._append_history_locked(
                    tenant_id, window_id, before['site_id'], 'deleted', actor,
                    current, {'before': before, 'deleted': True})
                self._db.commit()
            except DeliveryWindowError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
            return before

    def get_window(self, tenant_id, window_id):
        """Return one own-tenant public delivery window or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        with self._lock:
            self._require_open_locked()
            row = self._fetch_window_locked(tenant_id, window_id)
        return self._row_to_window(row) if row is not None else None

    def list_windows(self, tenant_id, *, site_id=None, weekday=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant windows deterministically with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_id is not None:
            site_id = _clean_site_id(site_id)
        if weekday is not None:
            if type(weekday) is not int or weekday not in WEEKDAYS:
                raise DeliveryWindowValidationError(
                    'weekday filter must be an integer from 0 (Monday) to 6 (Sunday)')
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_id is not None:
            clauses.append('site_id=?')
            params.append(site_id)
        query = (
            f'SELECT * FROM {WINDOWS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY site_id ASC, start_time ASC, window_id ASC')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
            records = [self._row_to_window(row) for row in rows]
        if weekday is not None:
            records = [record for record in records
                       if weekday in record['weekdays']]
        return records[offset:offset + limit]

    def list_history(self, tenant_id, *, window_id=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only change history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if window_id is not None:
            window_id = _clean_window_id(window_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if window_id is not None:
            clauses.append('window_id=?')
            params.append(window_id)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {HISTORY_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
        return [self._history_public(row) for row in rows]

    def list_audit(self, tenant_id, *, window_id=None, limit=DEFAULT_LIST_LIMIT,
                   offset=0):
        """Alias for list_history."""
        return self.list_history(
            tenant_id, window_id=window_id, limit=limit, offset=offset)

    def get_history(self, tenant_id, event_id):
        """Return one own-tenant history event or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(event_id) is not int or event_id <= 0:
            raise DeliveryWindowValidationError('History event id is invalid')
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {HISTORY_TABLE}'
                    ' WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
            except sqlite3.Error:
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
        return self._history_public(row) if row is not None else None

    def next_window(self, tenant_id, site_id, *, at=None):
        """Compute earliest upcoming own-tenant/site recurring occurrence."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        now_utc = self._timestamp(at)
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {WINDOWS_TABLE}'
                    ' WHERE tenant_id=? AND site_id=? ORDER BY window_id ASC',
                    (tenant_id, site_id)).fetchall()
            except sqlite3.Error:
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
            windows = [self._row_to_window(row) for row in rows]
        best = None
        for window in windows:
            try:
                zone = ZoneInfo(window['timezone'])
            except (ZoneInfoNotFoundError, ValueError, OSError):
                raise DeliveryWindowStorageError(
                    'Delivery window storage unavailable') from None
            weekdays = set(window['weekdays'])
            blackouts = set(window['blackout_dates'])
            start_min = _local_minutes(window['start_time'])
            end_min = _local_minutes(window['end_time'])
            start_hour, start_minute = divmod(start_min, 60)
            end_hour, end_minute = divmod(end_min, 60)
            overnight = end_min < start_min
            local_today = now_utc.astimezone(zone).date()
            for day_offset in range(-1, MAX_NEXT_SEARCH_DAYS + 1):
                local_date = local_today + timedelta(days=day_offset)
                if local_date.weekday() not in weekdays:
                    continue
                start_utc = _local_to_utc(
                    local_date, start_hour, start_minute, zone)
                if start_utc < now_utc:
                    continue
                end_date = (
                    local_date + timedelta(days=1) if overnight else local_date)
                if (local_date.isoformat() in blackouts
                        or end_date.isoformat() in blackouts):
                    continue
                end_utc = _local_to_utc(
                    end_date, end_hour, end_minute, zone)
                occurrence = {
                    'window_id': window['window_id'],
                    'tenant_id': window['tenant_id'],
                    'site_id': window['site_id'],
                    'timezone': window['timezone'],
                    'label': window['label'],
                    'weekday': local_date.weekday(),
                    'local_date': local_date.isoformat(),
                    'local_start_time': window['start_time'],
                    'local_end_date': end_date.isoformat(),
                    'local_end_time': window['end_time'],
                    'start_at': _iso_datetime(start_utc),
                    'end_at': _iso_datetime(end_utc),
                    'duration_minutes': window['duration_minutes'],
                    'overnight': window['overnight'],
                    'revision': window['revision'],
                    'external_calls': 0,
                }
                candidate = (
                    start_utc, window['window_id'], now_utc, occurrence)
                if best is None or candidate[:2] < best[:2]:
                    best = candidate
                break
        if best is None:
            return None
        start_utc, _window_id, now_utc, occurrence = best
        occurrence['starts_in_seconds'] = _seconds_until(start_utc, now_utc)
        return occurrence


PilotDeliveryWindowRegistry = PilotDeliveryWindowStore

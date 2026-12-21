"""Tenant-scoped pilot business calendar registry backend (A378, stdlib only).

Audit of existing delivery-window/shift-roster/maintenance-window/contracts/
notification/digest/date code before this module (2026-12-21):
- ``pilot_delivery_windows.py`` (A352) stores recurring tenant/site delivery
  windows (weekday allowlists, local HH:MM times, IANA timezones, per-window
  blackout dates, overlap/next-window computation). It has no tenant/region
  date-entry registry, entry type/name labels, whole-day business calendar,
  weekend+registered-non-working business-day calculation, next-business-day
  query or business-days-between query; delivery window logic is not duplicated.
- ``pilot_maintenance_windows.py`` (A340) stores tenant-wide recurring/one-off
  UTC maintenance windows (weekday/minute schedules and overlap/next-window
  evaluation), not calendar date entries or business-day arithmetic.
- ``pilot_shift_roster.py`` (A371) stores immutable driver/site/role shift
  intervals, same-driver overlap rejection and hours totals; it has no calendar
  dates, region labels, entry types/names or business-day queries.
- ``pilot_contracts.py`` (A354), ``pilot_inspections.py`` (A367) and
  ``pilot_permits.py`` (A373) contain term/inspection/permit expiry or renewal
  dates in their own domains; none is a tenant/region business calendar with
  caller-supplied non-working entries or Mon-Fri business-day calculations.
  ``pilot_notification_prefs.py`` has quiet-hours helpers and
  ``pilot_report_digest.py`` has digest timezone schedules; neither stores
  business-calendar entries. Repo-wide grep found no business-calendar registry
  or business-day calculation capability and no ``pilot_business_calendar.py``.
  This module therefore adds ONE new standalone backend module + tests without
  editing ``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Honesty boundary: calendar entries are **caller-supplied labels only**. The
module never fetches, imports or claims an authoritative public-holiday,
government, jurisdiction or authority feed and performs no external calls.
Business-day calculations use caller-registered entries for one explicit region
label plus fixed Saturday/Sunday weekends; an empty region simply has no
registered non-working weekday entries (it is not evidence that no real holiday
exists). Every entry/status result carries ``caller_supplied_only=True``,
``authoritative_holiday_feed=False`` and fixed ``caller_supplied_notice``.
Synthetic tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ENTRY_ID_PREFIX='cal_'``,
  ``EVENT_ACTIONS=('created','deleted')``,
  ``WEEKEND_DAYS=(5,6)`` (Saturday=5, Sunday=6; Monday=0),
  ``DEFAULT_MAX_ENTRIES_PER_TENANT=1000``,
  ``HARD_MAX_ENTRIES_PER_TENANT=10000``, ``MAX_SEARCH_DAYS=3660``,
  ``MAX_DATE_RANGE_DAYS=36600``, fixed ``CALLER_SUPPLIED_NOTICE``.
- ``PilotBusinessCalendarRegistry(path, *, now=None, id_generator=None,
  max_entries_per_tenant=1000)`` (aliases ``BusinessCalendarRegistry``,
  ``PilotBusinessCalendarStore``) persists tables
  ``pilot_business_calendar_entries`` and append-only
  ``pilot_business_calendar_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path for
  future wiring so existing backup sets include both tables without a new
  database file. Entry ids are generated ``cal_<24 lowercase hex>`` by default
  or via optional ``id_generator(prefix)`` with bounded collision retry;
  identity is scoped by ``(tenant_id, entry_id)`` and the same ids/labels may
  exist independently in another tenant. Schema has no price, cost, currency,
  customer, contact, email, phone, address, secret, token, password,
  authority/feed/source URL or free-text-note columns.
- ``create_entry(tenant_id, *, region_label, date, entry_type_label,
  name_label, actor=None, at=None)`` validates clean bounded tenant, non-empty
  bounded UTF-8/control-free/secret-free region/entry-type/name labels (each
  trimmed; region/type/name normalized NFKC/whitespace/casefold keys for
  filters/matching while preserving display labels), valid calendar ``date``
  (``datetime.date`` or strict ``YYYY-MM-DD``; ``datetime`` rejected), actor
  (default ``system``; secret-like actor text stored ``[REDACTED]``), and
  injected clock or explicit aware ``at``. Creates one calendar entry at
  revision-free identity with UTC created metadata, bounded per-tenant entry
  count, duplicate check on normalized ``(region,date,entry_type,name)`` tuple
  (conflict fixed ``Calendar entry already exists`` without echo), and appends
  a ``created`` history event atomically; validation/limit/conflict writes
  neither entry nor event. Extra fields (authority/feed/source_url/country_code/
  fee/price/customer/contact etc.) are rejected static ``Unsupported fields
  are not accepted``. Entries are caller-supplied non-working dates only; no
  working-day override, timezone conversion or holiday-feed fetch exists.
- ``get_entry(tenant_id, entry_id)`` returns own-tenant public entry metadata or
  ``None`` for missing/foreign ids. ``list_entries(tenant_id, *,
  region_label=None, entry_type_label=None, start_date=None, end_date=None,
  limit=200, offset=0)`` returns own-tenant entries ordered deterministically
  ``(date ASC, region_key ASC, entry_id ASC)`` with case/whitespace-insensitive
  normalized region/entry-type label filters, inclusive ``[start_date,
  end_date]`` date filters (start must not be later than end), and strict
  bounded pagination. Public entry keys are tenant/entry ids, region label,
  date, entry type label, name label, weekday (Monday=0..Sunday=6), is_weekend,
  created_by, created_at, ``caller_supplied_only=True``,
  ``authoritative_holiday_feed=False``, fixed ``caller_supplied_notice`` and
  ``external_calls=0``.
- ``delete_entry(tenant_id, entry_id, *, actor=None, reason=None, at=None)``
  (alias ``remove_entry``) deletes one own-tenant entry atomically, appends a
  ``deleted`` history event with safe snapshot/reason/revision-free metadata and
  returns the removed public entry. Missing/foreign entry ids raise generic
  ``BusinessCalendarNotFoundError('Calendar entry not found')`` without
  mutation. No update API exists; entries are immutable except deletion; SQLite
  triggers reject entry UPDATE and reject UPDATE/DELETE of history rows.
- Business-day calculation uses fixed Saturday/Sunday weekends and registered
  entries for the requested own-tenant region only; other regions/tenants never
  affect a result. ``business_day_status(tenant_id, date=None, *,
  region_label, at=None)`` (when ``date`` is omitted uses the injected clock or
  explicit aware ``at`` UTC date) returns ``tenant_id``, region_label, date,
  weekday, ``is_weekend``, ``is_non_working_entry``, ``is_business_day``,
  ``reason`` in ``('weekend','registered_non_working','business_day')`` (weekend
  precedence when both), sorted matching ``entries``, caller-supplied honesty
  fields and ``external_calls=0``; ``is_business_day`` is a boolean convenience
  with identical validation. Weekdays with no registered entry are business
  days; weekend days are never business days even if an entry also exists.
- ``next_business_day(tenant_id, *, region_label, from_date=None,
  include_start=False, at=None)`` resolves anchor date from explicit
  ``from_date`` or injected clock/explicit aware ``at`` UTC date, searches from
  ``anchor`` when strict-boolean ``include_start=True`` else from the next
  calendar day, skipping weekends and registered non-working dates for that
  region within a bounded ``MAX_SEARCH_DAYS`` horizon. Returns ``tenant_id``,
  region_label, ``from_date``, ``include_start``, ``next_business_date``,
  weekday, ``days_advanced`` (result-minus-anchor non-negative days),
  ``checked_at`` (resolved instant UTC ISO), caller-supplied honesty fields and
  ``external_calls=0``; when no business day exists in the horizon raises fixed
  ``BusinessCalendarHorizonError('No business day found within the search
  horizon')`` without writes. ``business_days_between(tenant_id, start_date,
  end_date, *, region_label)`` counts half-open ``[start_date, end_date)``
  weekdays excluding registered non-working dates for that region, requires
  ``end_date >= start_date`` and range <= ``MAX_DATE_RANGE_DAYS``, and returns
  tenant_id, region_label, start_date/end_date, ``calendar_days``,
  ``weekend_days``, ``registered_non_working_days`` (distinct weekday dates
  excluded by entries), ``business_days``, caller-supplied honesty fields and
  ``external_calls=0``. Read-only calculations never write history or state.
- ``list_history``/``list_audit(tenant_id, entry_id=None, *, action=None,
  limit=200, offset=0)`` return own-tenant chronological append-only rows with
  optional entry/action filters and strict pagination. All validation/secret/
  conflict/notfound/limit/horizon/storage errors are fixed secret-free messages
  with status/code attributes and never echo raw inputs, labels, ids, dates,
  reasons or paths. No network, holiday-feed import, email, payment, provider,
  deployment, background-thread or external action occurs. Synthetic tests
  only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date as Date, datetime, timedelta, timezone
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

ENTRIES_TABLE = 'pilot_business_calendar_entries'
EVENTS_TABLE = 'pilot_business_calendar_events'
ENTRY_ID_PREFIX = 'cal_'
ENTRY_ID_PATTERN = r'^cal_[0-9a-f]{24}$'
_ENTRY_ID_RE = re.compile(ENTRY_ID_PATTERN)
EVENT_ACTIONS = ('created', 'deleted')
WEEKEND_DAYS = (5, 6)  # Saturday=5, Sunday=6; Monday=0
DEFAULT_MAX_ENTRIES_PER_TENANT = 1000
HARD_MAX_ENTRIES_PER_TENANT = 10000
MAX_SEARCH_DAYS = 3660
MAX_DATE_RANGE_DAYS = 36600
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied calendar entries only; not an authoritative holiday feed '
    'or official government/authority calendar.'
)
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
CREATE TABLE IF NOT EXISTS {ENTRIES_TABLE} (
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    region_label TEXT NOT NULL,
    region_key TEXT NOT NULL,
    entry_date TEXT NOT NULL,
    entry_type_label TEXT NOT NULL,
    entry_type_key TEXT NOT NULL,
    name_label TEXT NOT NULL,
    name_key TEXT NOT NULL,
    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, entry_id),
    UNIQUE(tenant_id, region_key, entry_date, entry_type_key, name_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_business_calendar_entries_tenant
    ON {ENTRIES_TABLE}(tenant_id, region_key, entry_date, entry_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','deleted')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_business_calendar_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_business_calendar_entries_immutable
    BEFORE UPDATE ON {ENTRIES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot business calendar entries are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_business_calendar_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot business calendar events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_business_calendar_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot business calendar events are append-only'); END;
"""


class BusinessCalendarError(ValueError):
    """Fixed, secret-free business-calendar error base."""

    status = 400
    code = 'business_calendar_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class BusinessCalendarValidationError(BusinessCalendarError):
    status = 422
    code = 'business_calendar_validation_error'


class BusinessCalendarSecretError(BusinessCalendarValidationError):
    code = 'business_calendar_secret_error'


class BusinessCalendarNotFoundError(BusinessCalendarError):
    status = 404
    code = 'business_calendar_not_found'


class BusinessCalendarConflictError(BusinessCalendarError):
    status = 409
    code = 'business_calendar_conflict'


class BusinessCalendarLimitError(BusinessCalendarError):
    status = 409
    code = 'business_calendar_limit_reached'


class BusinessCalendarHorizonError(BusinessCalendarError):
    status = 422
    code = 'business_calendar_horizon_error'


class BusinessCalendarStorageError(BusinessCalendarError):
    status = 503
    code = 'business_calendar_storage_unavailable'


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
        raise BusinessCalendarValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_entry_id(entry_id):
    if (not isinstance(entry_id, str) or not entry_id
            or len(entry_id) > MAX_ID_LENGTH
            or entry_id != entry_id.strip()
            or _has_control(entry_id)
            or _ENTRY_ID_RE.fullmatch(entry_id) is None):
        raise BusinessCalendarValidationError(
            'Calendar entry id is invalid')
    return entry_id


def _clean_label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise BusinessCalendarValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise BusinessCalendarValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise BusinessCalendarValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise BusinessCalendarSecretError(
            f'{label} must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise BusinessCalendarValidationError(f'{label} is required')
    return cleaned, key


def _clean_date(value, label):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise BusinessCalendarValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise BusinessCalendarValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise BusinessCalendarValidationError(message) from None


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise BusinessCalendarValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise BusinessCalendarValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise BusinessCalendarValidationError('Reason is invalid')
    if _has_control(reason):
        raise BusinessCalendarValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise BusinessCalendarValidationError('Reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise BusinessCalendarValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise BusinessCalendarValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise BusinessCalendarValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise BusinessCalendarValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise BusinessCalendarValidationError(label) from None
    else:
        raise BusinessCalendarValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise BusinessCalendarValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotBusinessCalendarRegistry:
    """Private SQLite-backed tenant-scoped business calendar + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_entries_per_tenant=DEFAULT_MAX_ENTRIES_PER_TENANT):
        if (type(max_entries_per_tenant) is not int
                or not 1 <= max_entries_per_tenant
                <= HARD_MAX_ENTRIES_PER_TENANT):
            raise BusinessCalendarValidationError(
                'max_entries_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ENTRIES_PER_TENANT}')
        if now is not None and not callable(now):
            raise BusinessCalendarValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise BusinessCalendarValidationError(
                'id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_entries_per_tenant = max_entries_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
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
            raise BusinessCalendarStorageError(
                'Business calendar storage unavailable') from None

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
            raise BusinessCalendarStorageError(
                'Business calendar storage is closed')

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
            raise BusinessCalendarValidationError(
                'Business calendar clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Business calendar clock is invalid')
        except BusinessCalendarValidationError:
            raise BusinessCalendarValidationError(
                'Business calendar clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_entry_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = ENTRY_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(ENTRY_ID_PREFIX)
                except Exception:
                    raise BusinessCalendarValidationError(
                        'Business calendar id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _ENTRY_ID_RE.fullmatch(candidate) is None):
                    raise BusinessCalendarValidationError(
                        'Business calendar id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {ENTRIES_TABLE}'
                ' WHERE tenant_id=? AND entry_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise BusinessCalendarStorageError('Could not allocate calendar entry id')

    @staticmethod
    def _public_entry(row):
        weekday = int(row['weekday'])
        return {
            'tenant_id': row['tenant_id'],
            'entry_id': row['entry_id'],
            'region_label': row['region_label'],
            'date': row['entry_date'],
            'entry_type_label': row['entry_type_label'],
            'name_label': row['name_label'],
            'weekday': weekday,
            'is_weekend': weekday in WEEKEND_DAYS,
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'caller_supplied_only': True,
            'authoritative_holiday_feed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise BusinessCalendarStorageError(
                'Business calendar storage unavailable') from None
        if not isinstance(detail, dict):
            raise BusinessCalendarStorageError(
                'Business calendar storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'entry_id': row['entry_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_entry_locked(self, tenant_id, entry_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ENTRIES_TABLE}'
                ' WHERE tenant_id=? AND entry_id=?',
                (tenant_id, entry_id)).fetchone()
        except sqlite3.Error:
            raise BusinessCalendarStorageError(
                'Business calendar storage unavailable') from None

    def _append_history_locked(self, tenant_id, entry_id, action, actor, at,
                               detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError):
            raise BusinessCalendarStorageError(
                'Business calendar storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, entry_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, entry_id, action, actor, at, encoded))

    def create_entry(self, tenant_id, *, region_label, date,
                     entry_type_label, name_label, actor=None, at=None,
                     **extra):
        """Create one caller-supplied non-working calendar entry."""
        if extra:
            raise BusinessCalendarValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        region_label, region_key = _clean_label(
            region_label, 'Region label')
        entry_type_label, entry_type_key = _clean_label(
            entry_type_label, 'Entry type label')
        name_label, name_key = _clean_label(name_label, 'Name label')
        entry_date = _clean_date(date, 'date')
        entry_date_iso = entry_date.isoformat()
        weekday = entry_date.weekday()
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND region_key=? AND entry_date=?'
                    ' AND entry_type_key=? AND name_key=?',
                    (tenant_id, region_key, entry_date_iso, entry_type_key,
                     name_key)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise BusinessCalendarConflictError(
                        'Calendar entry already exists')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_entries_per_tenant:
                    self._rollback_quietly()
                    raise BusinessCalendarLimitError(
                        'Business calendar entry limit reached for this tenant')
                entry_id = self._new_entry_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {ENTRIES_TABLE}'
                    '(tenant_id, entry_id, region_label, region_key,'
                    ' entry_date, entry_type_label, entry_type_key,'
                    ' name_label, name_key, weekday, created_by, created_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, entry_id, region_label, region_key,
                     entry_date_iso, entry_type_label, entry_type_key,
                     name_label, name_key, weekday, actor, at_iso))
                self._append_history_locked(
                    tenant_id, entry_id, 'created', actor, at_iso, {
                        'region_label': region_label,
                        'date': entry_date_iso,
                        'entry_type_label': entry_type_label,
                        'name_label': name_label,
                        'weekday': weekday,
                        'is_weekend': weekday in WEEKEND_DAYS,
                    })
                self._db.commit()
                row = self._fetch_entry_locked(tenant_id, entry_id)
                if row is None:
                    raise BusinessCalendarStorageError(
                        'Business calendar storage unavailable')
                return self._public_entry(row)
            except BusinessCalendarError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise BusinessCalendarConflictError(
                    'Calendar entry already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None

    def get_entry(self, tenant_id, entry_id):
        """Return own-tenant entry metadata or None for missing/foreign id."""
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_entry_id(entry_id)
        with self._lock:
            self._require_open()
            row = self._fetch_entry_locked(tenant_id, entry_id)
            return None if row is None else self._public_entry(row)

    def delete_entry(self, tenant_id, entry_id, *, actor=None, reason=None,
                     at=None, **extra):
        """Delete one own-tenant calendar entry and append a deleted snapshot."""
        if extra:
            raise BusinessCalendarValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_entry_id(entry_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_entry_locked(tenant_id, entry_id)
                if row is None:
                    self._rollback_quietly()
                    raise BusinessCalendarNotFoundError(
                        'Calendar entry not found')
                cursor = self._db.execute(
                    f'DELETE FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND entry_id=?',
                    (tenant_id, entry_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise BusinessCalendarNotFoundError(
                        'Calendar entry not found')
                self._append_history_locked(
                    tenant_id, entry_id, 'deleted', actor, at_iso, {
                        'region_label': row['region_label'],
                        'date': row['entry_date'],
                        'entry_type_label': row['entry_type_label'],
                        'name_label': row['name_label'],
                        'weekday': int(row['weekday']),
                        'is_weekend': int(row['weekday']) in WEEKEND_DAYS,
                        'reason': reason,
                    })
                self._db.commit()
                return self._public_entry(row)
            except BusinessCalendarError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None

    remove_entry = delete_entry

    def list_entries(self, tenant_id, *, region_label=None,
                     entry_type_label=None, start_date=None, end_date=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant calendar entries deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        region_key = None
        if region_label is not None:
            _, region_key = _clean_label(region_label, 'Region label')
        entry_type_key = None
        if entry_type_label is not None:
            _, entry_type_key = _clean_label(
                entry_type_label, 'Entry type label')
        start = None if start_date is None else _clean_date(
            start_date, 'start_date')
        end = None if end_date is None else _clean_date(
            end_date, 'end_date')
        if start is not None and end is not None and start > end:
            raise BusinessCalendarValidationError(
                'start_date must not be later than end_date')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ENTRIES_TABLE} WHERE tenant_id=?'
                    ' ORDER BY entry_date ASC, region_key ASC, entry_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None
            items = [(self._public_entry(row), row) for row in rows]
            if region_key is not None:
                items = [(record, row) for record, row in items
                         if row['region_key'] == region_key]
            if entry_type_key is not None:
                items = [(record, row) for record, row in items
                         if row['entry_type_key'] == entry_type_key]
            if start is not None:
                items = [(record, row) for record, row in items
                         if record['date'] >= start.isoformat()]
            if end is not None:
                items = [(record, row) for record, row in items
                         if record['date'] <= end.isoformat()]
            records = [record for record, _row in items]
            return records[offset:offset + limit]

    def business_day_status(self, tenant_id, date=None, *, region_label,
                            at=None):
        """Return deterministic weekend/non-working business-day status."""
        tenant_id = _clean_tenant_id(tenant_id)
        region_display, region_key = _clean_label(
            region_label, 'Region label')
        if date is None:
            day = self._resolve_instant(at).date()
        else:
            day = _clean_date(date, 'date')
        day_iso = day.isoformat()
        weekday = day.weekday()
        is_weekend = weekday in WEEKEND_DAYS
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND region_key=? AND entry_date=?'
                    ' ORDER BY entry_type_key ASC, name_key ASC, entry_id ASC',
                    (tenant_id, region_key, day_iso)).fetchall()
            except sqlite3.Error:
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None
            entries = [self._public_entry(row) for row in rows]
        is_non_working_entry = bool(entries)
        is_business_day = not is_weekend and not is_non_working_entry
        if is_weekend:
            reason = 'weekend'
        elif is_non_working_entry:
            reason = 'registered_non_working'
        else:
            reason = 'business_day'
        return {
            'tenant_id': tenant_id,
            'region_label': region_display,
            'date': day_iso,
            'weekday': weekday,
            'is_weekend': is_weekend,
            'is_non_working_entry': is_non_working_entry,
            'is_business_day': is_business_day,
            'reason': reason,
            'entries': entries,
            'caller_supplied_only': True,
            'authoritative_holiday_feed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    def is_business_day(self, tenant_id, date=None, *, region_label, at=None):
        """Boolean convenience around ``business_day_status``."""
        return bool(self.business_day_status(
            tenant_id, date, region_label=region_label,
            at=at)['is_business_day'])

    def next_business_day(self, tenant_id, *, region_label, from_date=None,
                          include_start=False, at=None):
        """Find earliest business day from anchor/include_start or after anchor."""
        tenant_id = _clean_tenant_id(tenant_id)
        region_display, region_key = _clean_label(
            region_label, 'Region label')
        if type(include_start) is not bool:
            raise BusinessCalendarValidationError(
                'include_start must be a boolean')
        explicit_from = (None if from_date is None
                         else _clean_date(from_date, 'from_date'))
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            anchor = (explicit_from if explicit_from is not None
                      else instant.date())
            start = anchor if include_start else anchor + timedelta(days=1)
            try:
                rows = self._db.execute(
                    f'SELECT entry_date FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND region_key=?',
                    (tenant_id, region_key)).fetchall()
            except sqlite3.Error:
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None
            non_working = {row['entry_date'] for row in rows}
            found = None
            for offset in range(MAX_SEARCH_DAYS):
                candidate = start + timedelta(days=offset)
                if candidate.weekday() in WEEKEND_DAYS:
                    continue
                if candidate.isoformat() in non_working:
                    continue
                found = candidate
                break
            if found is None:
                raise BusinessCalendarHorizonError(
                    'No business day found within the search horizon')
            return {
                'tenant_id': tenant_id,
                'region_label': region_display,
                'from_date': anchor.isoformat(),
                'include_start': include_start,
                'next_business_date': found.isoformat(),
                'weekday': found.weekday(),
                'days_advanced': (found - anchor).days,
                'checked_at': _iso(instant),
                'caller_supplied_only': True,
                'authoritative_holiday_feed': False,
                'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
                'external_calls': 0,
            }

    def business_days_between(self, tenant_id, start_date, end_date, *,
                              region_label):
        """Count half-open [start_date, end_date) business days for one region."""
        tenant_id = _clean_tenant_id(tenant_id)
        region_display, region_key = _clean_label(
            region_label, 'Region label')
        start = _clean_date(start_date, 'start_date')
        end = _clean_date(end_date, 'end_date')
        if end < start:
            raise BusinessCalendarValidationError(
                'end_date must not be before start_date')
        calendar_days = (end - start).days
        if calendar_days > MAX_DATE_RANGE_DAYS:
            raise BusinessCalendarHorizonError(
                'Date range exceeds the supported horizon')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT DISTINCT entry_date FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND region_key=?'
                    ' AND entry_date>=? AND entry_date<?',
                    (tenant_id, region_key, start.isoformat(),
                     end.isoformat())).fetchall()
            except sqlite3.Error:
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None
            non_working = {row['entry_date'] for row in rows}
            weekend_days = 0
            registered_non_working_days = 0
            business_days = 0
            for offset in range(calendar_days):
                day = start + timedelta(days=offset)
                if day.weekday() in WEEKEND_DAYS:
                    weekend_days += 1
                elif day.isoformat() in non_working:
                    registered_non_working_days += 1
                else:
                    business_days += 1
            return {
                'tenant_id': tenant_id,
                'region_label': region_display,
                'start_date': start.isoformat(),
                'end_date': end.isoformat(),
                'calendar_days': calendar_days,
                'weekend_days': weekend_days,
                'registered_non_working_days': registered_non_working_days,
                'business_days': business_days,
                'caller_supplied_only': True,
                'authoritative_holiday_feed': False,
                'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
                'external_calls': 0,
            }

    def list_history(self, tenant_id, entry_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only business-calendar history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if entry_id is not None:
            entry_id = _clean_entry_id(entry_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise BusinessCalendarValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if entry_id is not None:
            query += ' AND entry_id=?'
            params.append(entry_id)
        if action is not None:
            query += ' AND action=?'
            params.append(action)
        query += ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise BusinessCalendarStorageError(
                    'Business calendar storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, entry_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant audit rows)."""
        return self.list_history(
            tenant_id, entry_id, action=action, limit=limit, offset=offset)


BusinessCalendarRegistry = PilotBusinessCalendarRegistry
PilotBusinessCalendarStore = PilotBusinessCalendarRegistry

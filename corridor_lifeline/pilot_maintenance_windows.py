"""Tenant-scoped pilot maintenance-window policy backend (A340).

Audit of existing code before adding this module (2026-12-21):
- ``pilot_maintenance_jobs.py`` (A318) is a tenant-scoped scheduled-job
  definition/claim/lease/retry registry; it never stores recurring/one-off UTC
  maintenance windows, weekday/minute policy, overlap conflict checks,
  is-in-maintenance/next-window calculations or maintenance window change
  history. This module does not duplicate job execution/claim/lease state.
- ``pilot_readiness_checks.py`` (A308), ``pilot_diagnostics.py`` (A315) and
  ``pilot_availability.py`` (A325) are point-in-time readiness/redacted
  snapshot/window availability-report helpers, not a maintenance-window
  schedule/policy registry.
- ``pilot_incidents.py`` (A321) has incident ack/escalation timers, not
  planned maintenance schedules.
No existing maintenance-window policy capability was found, so A340 adds ONE
new standalone stdlib-only module and tests without editing
``pilot_maintenance_jobs.py``, ``mining_server.py`` or any existing file.

Public contract:
- Windows are tenant-scoped records with: ``window_id``, ``tenant_id``,
  ``kind`` in ``recurring``/``one_off``, UTC ``weekday`` (Monday=0..Sunday=6;
  derived from ``window_date`` for one-off), ``window_date`` (``YYYY-MM-DD``
  only for one-off, None for recurring), ``start_minute`` 0..1439 and
  ``end_minute`` 0..1440 both in UTC minutes, ``label`` (bounded secret-free
  text), ``enabled`` boolean and created/updated UTC microsecond metadata with
  actor role/id. ``end_minute == start_minute`` is rejected; ``end_minute <
  start_minute`` denotes an overnight window wrapping past UTC midnight; the
  duration is ``end - start`` for same-day or ``(1440 - start) + end`` for
  overnight windows. ``end_minute=1440`` is the next UTC midnight.
- ``PilotMaintenanceWindowRegistry(path, *, now=None,
  max_windows_per_tenant=500, max_history_per_tenant=20000)`` (aliases
  ``PilotMaintenanceWindowStore``/``MaintenanceWindowRegistry``) stores active
  windows in ``pilot_maintenance_windows`` and audit-ready append-only change
  history in ``pilot_maintenance_window_history`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file/0700 directory; ``:memory:`` supported;
  context manager; idempotent close). History rows record action
  ``created``/``updated``/``deleted``, change timestamp, actor role/id and
  JSON ``before``/``after`` window snapshots; SQLite triggers abort UPDATE/
  DELETE on history. Every query/mutation is scoped by caller-supplied
  ``tenant_id``; same window ids/schedules are independent across tenants and
  foreign/missing ids behave like missing (``None`` or generic not-found).
  Bounded entries: per-tenant active window count and history event count caps
  are enforced transactionally (no partial write/history on quota refusal) plus
  strict validated list pagination (limit 1..500, offset 0..100000).
- Injected clock: constructor ``now`` callable (default ``time.time``) supplies
  timestamps for mutations and evaluation when explicit ``at`` is omitted;
  clock values may be timezone-aware datetimes or finite numeric epoch seconds;
  explicit ``at`` accepts timezone-aware datetime/ISO-8601/epoch seconds,
  bypasses the clock and normalizes UTC microseconds deterministically.
  Invalid clock/at values raise static secret-free errors.
- Evaluation methods: ``is_in_maintenance(tenant_id, *, at=None) -> bool``
  whether any enabled own-tenant window contains the instant using half-open
  intervals ``[start, end)`` (start inclusive, end exclusive; overnight/
  weekly boundaries handled by explicit UTC datetime arithmetic);
  ``active_windows(tenant_id, *, at=None)``/``active_window(...)`` return
  matching public window records; ``next_window(tenant_id, *, at=None)``
  returns the earliest enabled occurrence whose start is at/after the instant
  (deterministic ``(start, window_id)`` tie-break) with flattened window
  identity/label and UTC ISO ``start``/``end`` plus integer
  ``starts_in_seconds``, or ``None`` when no future occurrence exists.
- Overlap detection: pure ``windows_overlap(window_a, window_b)`` compares
  two validated window mappings in UTC (recurring weekly circular intervals
  split at week boundaries, one-off actual datetime intervals, mixed
  occurrence overlap; touching endpoints do not overlap; windows tagged for
  different tenants are treated as non-overlapping). Store mutations
  ``create_window``/``update_window``/``set_enabled`` reject enabled windows
  that overlap another enabled own-tenant window by default with
  ``MaintenanceWindowOverlapError`` unless ``allow_overlap=True``; disabled
  windows may overlap freely. ``detect_overlaps(tenant_id, *,
  include_disabled=False)`` returns deterministic own-tenant overlapping pairs
  as ``{'window_a': public_window, 'window_b': public_window}``.
- Validation/errors: clean bounded tenant/window/history ids, strict booleans,
  weekday/minute/date/kind validation, secret-like actor/label patterns
  rejected with static errors that never echo raw values; no signing, job
  execution, network, email, provider or deployment action is performed.
  Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

MAINTENANCE_WINDOW_FORMAT = 'atlasiq-pilot-maintenance-window-policy'
MAINTENANCE_WINDOW_VERSION = 1
WINDOW_KINDS = ('recurring', 'one_off')
WEEKDAYS = (0, 1, 2, 3, 4, 5, 6)  # Monday=0 .. Sunday=6, UTC
HISTORY_ACTIONS = ('created', 'updated', 'deleted')
ACTOR_ROLES = ('admin', 'member')
MINUTES_PER_DAY = 1440
MINUTES_PER_WEEK = 10080
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 120
MAX_WINDOW_ID_LENGTH = 128
MAX_HISTORY_ID_LENGTH = 128
MAX_ACTOR_ID_LENGTH = 200
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_WINDOWS_PER_TENANT = 500
DEFAULT_MAX_HISTORY_PER_TENANT = 20000
_WINDOW_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_HISTORY_ID_RE = _WINDOW_ID_RE
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_UNSET = object()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_maintenance_windows (
    tenant_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('recurring','one_off')),
    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
    window_date TEXT,
    start_minute INTEGER NOT NULL CHECK(start_minute BETWEEN 0 AND 1439),
    end_minute INTEGER NOT NULL CHECK(end_minute BETWEEN 0 AND 1440),
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_role TEXT NOT NULL,
    created_by_id TEXT NOT NULL,
    updated_by_role TEXT NOT NULL,
    updated_by_id TEXT NOT NULL,
    PRIMARY KEY(tenant_id, window_id),
    CHECK((kind='recurring' AND window_date IS NULL)
          OR (kind='one_off' AND window_date IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_pilot_maintenance_windows_tenant
    ON pilot_maintenance_windows(tenant_id, enabled, weekday, start_minute,
                                 end_minute, window_id);
CREATE TABLE IF NOT EXISTS pilot_maintenance_window_history (
    tenant_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated','deleted')),
    changed_at TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    PRIMARY KEY(tenant_id, history_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_maintenance_history_tenant
    ON pilot_maintenance_window_history(tenant_id, changed_at);
CREATE INDEX IF NOT EXISTS idx_pilot_maintenance_history_window
    ON pilot_maintenance_window_history(tenant_id, window_id, changed_at);
CREATE TRIGGER IF NOT EXISTS trg_pilot_maintenance_history_no_update
    BEFORE UPDATE ON pilot_maintenance_window_history
    BEGIN SELECT RAISE(ABORT, 'pilot maintenance window history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_maintenance_history_no_delete
    BEFORE DELETE ON pilot_maintenance_window_history
    BEGIN SELECT RAISE(ABORT, 'pilot maintenance window history is append-only'); END;
"""


class MaintenanceWindowError(ValueError):
    """Base safe error for maintenance-window policy operations."""


class MaintenanceWindowValidationError(MaintenanceWindowError):
    """Invalid tenant/window/schedule/label/actor/query/clock input."""


class MaintenanceWindowNotFound(MaintenanceWindowError):
    """Own-tenant window or history record was not found."""


class MaintenanceWindowConflict(MaintenanceWindowError):
    """Duplicate window id or history/window conflict."""


class MaintenanceWindowOverlapError(MaintenanceWindowConflict):
    """Enabled maintenance window overlaps another enabled window."""


class MaintenanceWindowQuotaExceeded(MaintenanceWindowError):
    """Tenant maintenance-window or history cap would be exceeded."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise MaintenanceWindowValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise MaintenanceWindowValidationError('tenant_id is invalid')
    return tenant_id


def _clean_label(label):
    if not isinstance(label, str) or not label:
        raise MaintenanceWindowValidationError('label is required')
    if len(label) > MAX_LABEL_LENGTH:
        raise MaintenanceWindowValidationError('label is too long')
    if label != label.strip():
        raise MaintenanceWindowValidationError(
            'label must not have leading or trailing whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in label):
        raise MaintenanceWindowValidationError(
            'label contains control characters')
    if _SECRET_TEXT.search(label):
        raise MaintenanceWindowValidationError(
            'label must not contain secret-like values')
    return label


def _clean_actor_role(actor_role):
    if not isinstance(actor_role, str) or actor_role not in ACTOR_ROLES:
        raise MaintenanceWindowValidationError(
            'actor_role must be one of: ' + ', '.join(ACTOR_ROLES))
    return actor_role


def _clean_actor_id(actor_id):
    if not isinstance(actor_id, str) or not actor_id:
        raise MaintenanceWindowValidationError('actor_id is required')
    if (len(actor_id) > MAX_ACTOR_ID_LENGTH
            or actor_id != actor_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in actor_id)):
        raise MaintenanceWindowValidationError('actor_id is invalid')
    if _SECRET_TEXT.search(actor_id):
        raise MaintenanceWindowValidationError(
            'actor_id must not contain secret-like values')
    return actor_id


def _clean_required_id(value, label, pattern, max_length):
    if (not isinstance(value, str) or not value or len(value) > max_length
            or pattern.fullmatch(value) is None):
        raise MaintenanceWindowValidationError(f'{label} is invalid')
    return value


def _clean_new_id(value, label, prefix, pattern, max_length):
    if value is None:
        return prefix + secrets.token_hex(12)
    return _clean_required_id(value, label, pattern, max_length)


def _clean_window_id(window_id):
    return _clean_required_id(
        window_id, 'window_id', _WINDOW_ID_RE, MAX_WINDOW_ID_LENGTH)


def _clean_history_id(history_id):
    return _clean_required_id(
        history_id, 'history_id', _HISTORY_ID_RE, MAX_HISTORY_ID_LENGTH)


def _clean_kind(kind):
    if not isinstance(kind, str) or kind not in WINDOW_KINDS:
        raise MaintenanceWindowValidationError(
            'kind must be one of: ' + ', '.join(WINDOW_KINDS))
    return kind


def _clean_weekday(weekday):
    if type(weekday) is not int or weekday not in WEEKDAYS:
        raise MaintenanceWindowValidationError(
            'weekday must be an integer from 0 (Monday) to 6 (Sunday) UTC')
    return weekday


def _clean_start_minute(value):
    if type(value) is not int or not 0 <= value <= 1439:
        raise MaintenanceWindowValidationError(
            'start_minute must be an integer from 0 to 1439')
    return value


def _clean_end_minute(value):
    if type(value) is not int or not 0 <= value <= 1440:
        raise MaintenanceWindowValidationError(
            'end_minute must be an integer from 0 to 1440')
    return value


def _clean_minute_pair(start_minute, end_minute):
    start_minute = _clean_start_minute(start_minute)
    end_minute = _clean_end_minute(end_minute)
    if start_minute == end_minute:
        raise MaintenanceWindowValidationError(
            'end_minute must differ from start_minute')
    return start_minute, end_minute


def _duration_minutes(start_minute, end_minute):
    if end_minute > start_minute:
        return end_minute - start_minute
    return (MINUTES_PER_DAY - start_minute) + end_minute


def _clean_window_date(value):
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise MaintenanceWindowValidationError(
            'window_date must be a YYYY-MM-DD UTC date')
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise MaintenanceWindowValidationError(
            'window_date must be a YYYY-MM-DD UTC date') from None
    if parsed.isoformat() != value:
        raise MaintenanceWindowValidationError(
            'window_date must be a YYYY-MM-DD UTC date')
    return parsed


def _clean_enabled(value):
    if type(value) is not bool:
        raise MaintenanceWindowValidationError('enabled must be a boolean')
    return value


def _clean_flag(value, label):
    if type(value) is not bool:
        raise MaintenanceWindowValidationError(f'{label} must be a boolean')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise MaintenanceWindowValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise MaintenanceWindowValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise MaintenanceWindowValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise MaintenanceWindowValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise MaintenanceWindowValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise MaintenanceWindowValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise MaintenanceWindowValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _one_off_bounds(spec):
    day = date.fromisoformat(spec['window_date'])
    start = datetime(
        day.year, day.month, day.day, 0, 0, 0, tzinfo=timezone.utc
    ) + timedelta(minutes=spec['start_minute'])
    end = start + timedelta(minutes=spec['duration_minutes'])
    return start, end


def _recurring_bounds(spec, week_start, week_offset):
    day = week_start + timedelta(
        days=spec['weekday'] + 7 * week_offset)
    start = datetime(
        day.year, day.month, day.day, 0, 0, 0, tzinfo=timezone.utc
    ) + timedelta(minutes=spec['start_minute'])
    end = start + timedelta(minutes=spec['duration_minutes'])
    return start, end


def _normalise_overlap_spec(window, label):
    if not isinstance(window, Mapping):
        raise MaintenanceWindowValidationError(f'{label} must be an object')
    kind = _clean_kind(window.get('kind'))
    start_minute, end_minute = _clean_minute_pair(
        window.get('start_minute'), window.get('end_minute'))
    tenant = window.get('tenant_id')
    if tenant is not None:
        tenant = _clean_tenant_id(tenant)
    if kind == 'recurring':
        if window.get('window_date') is not None:
            raise MaintenanceWindowValidationError(
                'recurring window must not have window_date')
        weekday = _clean_weekday(window.get('weekday'))
        window_date = None
    else:
        parsed_date = _clean_window_date(window.get('window_date'))
        weekday = window.get('weekday')
        if weekday is not None:
            weekday = _clean_weekday(weekday)
            if weekday != parsed_date.weekday():
                raise MaintenanceWindowValidationError(
                    'weekday does not match window_date')
        else:
            weekday = parsed_date.weekday()
        window_date = parsed_date.isoformat()
    return {
        'tenant_id': tenant,
        'kind': kind,
        'weekday': weekday,
        'window_date': window_date,
        'start_minute': start_minute,
        'end_minute': end_minute,
        'duration_minutes': _duration_minutes(start_minute, end_minute),
    }


def _recurring_week_intervals(spec):
    start = spec['weekday'] * MINUTES_PER_DAY + spec['start_minute']
    end = start + spec['duration_minutes']
    if end <= MINUTES_PER_WEEK:
        return [(start, end)]
    return [(start, MINUTES_PER_WEEK), (0, end - MINUTES_PER_WEEK)]


def _specs_overlap(a, b):
    if a['kind'] == 'recurring' and b['kind'] == 'recurring':
        intervals_a = _recurring_week_intervals(a)
        intervals_b = _recurring_week_intervals(b)
        return any(
            a_start < b_end and b_start < a_end
            for a_start, a_end in intervals_a
            for b_start, b_end in intervals_b
        )
    if a['kind'] == 'one_off' and b['kind'] == 'one_off':
        a_start, a_end = _one_off_bounds(a)
        b_start, b_end = _one_off_bounds(b)
        return a_start < b_end and b_start < a_end
    recurring = a if a['kind'] == 'recurring' else b
    one_off = b if a['kind'] == 'recurring' else a
    off_start, off_end = _one_off_bounds(one_off)
    week_start = off_start.date() - timedelta(days=off_start.weekday())
    for offset in (-1, 0, 1):
        rec_start, rec_end = _recurring_bounds(recurring, week_start, offset)
        if rec_start < off_end and off_start < rec_end:
            return True
    return False


def windows_overlap(window_a, window_b):
    """Return whether two validated maintenance windows overlap in UTC."""
    spec_a = _normalise_overlap_spec(window_a, 'window_a')
    spec_b = _normalise_overlap_spec(window_b, 'window_b')
    if (spec_a['tenant_id'] is not None and spec_b['tenant_id'] is not None
            and spec_a['tenant_id'] != spec_b['tenant_id']):
        return False
    return _specs_overlap(spec_a, spec_b)


def _row_to_window(row):
    return {
        'window_id': row['window_id'],
        'tenant_id': row['tenant_id'],
        'kind': row['kind'],
        'weekday': int(row['weekday']),
        'window_date': row['window_date'],
        'start_minute': int(row['start_minute']),
        'end_minute': int(row['end_minute']),
        'label': row['label'],
        'enabled': bool(row['enabled']),
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'created_by_role': row['created_by_role'],
        'created_by_id': row['created_by_id'],
        'updated_by_role': row['updated_by_role'],
        'updated_by_id': row['updated_by_id'],
    }


def _row_to_history(row):
    return {
        'history_id': row['history_id'],
        'tenant_id': row['tenant_id'],
        'window_id': row['window_id'],
        'action': row['action'],
        'changed_at': row['changed_at'],
        'actor_role': row['actor_role'],
        'actor_id': row['actor_id'],
        'before': (None if row['before_json'] is None
                   else json.loads(row['before_json'])),
        'after': (None if row['after_json'] is None
                  else json.loads(row['after_json'])),
    }


class PilotMaintenanceWindowRegistry:
    """SQLite-backed tenant-scoped recurring/one-off maintenance window policy."""

    def __init__(self, path, *, now=None,
                 max_windows_per_tenant=DEFAULT_MAX_WINDOWS_PER_TENANT,
                 max_history_per_tenant=DEFAULT_MAX_HISTORY_PER_TENANT):
        if now is not None and not callable(now):
            raise MaintenanceWindowValidationError('now must be callable')
        if (type(max_windows_per_tenant) is not int
                or max_windows_per_tenant < 1):
            raise MaintenanceWindowValidationError(
                'max_windows_per_tenant must be a positive integer')
        if (type(max_history_per_tenant) is not int
                or max_history_per_tenant < 1):
            raise MaintenanceWindowValidationError(
                'max_history_per_tenant must be a positive integer')
        self._now = time.time if now is None else now
        self.max_windows_per_tenant = max_windows_per_tenant
        self.max_history_per_tenant = max_history_per_tenant
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA busy_timeout=5000')
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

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
            self._db.close()

    def _require_open(self):
        if self._closed:
            raise MaintenanceWindowError(
                'Maintenance window registry is closed')

    def _clock_now(self):
        try:
            value = self._now()
        except Exception:
            raise MaintenanceWindowError(
                'Maintenance window clock is invalid') from None
        try:
            return _coerce_instant(value, 'clock')
        except MaintenanceWindowValidationError:
            raise MaintenanceWindowError(
                'Maintenance window clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, 'at')

    def _window_snapshot_locked(self, tenant_id, window_id):
        row = self._db.execute(
            'SELECT * FROM pilot_maintenance_windows'
            ' WHERE tenant_id=? AND window_id=?',
            (tenant_id, window_id)).fetchone()
        return None if row is None else _row_to_window(row)

    def _check_overlap_locked(self, tenant_id, candidate, *,
                              exclude_window_id=None):
        if not candidate['enabled']:
            return
        candidate_spec = _normalise_overlap_spec(candidate, 'candidate')
        rows = self._db.execute(
            'SELECT * FROM pilot_maintenance_windows'
            ' WHERE tenant_id=? AND enabled=1', (tenant_id,)).fetchall()
        for row in rows:
            if row['window_id'] == exclude_window_id:
                continue
            other = _row_to_window(row)
            if _specs_overlap(
                    candidate_spec,
                    _normalise_overlap_spec(other, 'existing')):
                raise MaintenanceWindowOverlapError(
                    'Maintenance window overlaps another enabled window')

    def _append_history_locked(self, tenant_id, window_id, action, changed_at,
                               actor_role, actor_id, before, after):
        count = self._db.execute(
            'SELECT COUNT(*) FROM pilot_maintenance_window_history'
            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
        if count + 1 > self.max_history_per_tenant:
            raise MaintenanceWindowQuotaExceeded(
                'Maintenance window history quota reached; no change recorded')
        history_id = 'mwh_' + secrets.token_hex(12)
        before_json = (None if before is None else json.dumps(
            before, sort_keys=True, allow_nan=False, separators=(',', ':')))
        after_json = (None if after is None else json.dumps(
            after, sort_keys=True, allow_nan=False, separators=(',', ':')))
        self._db.execute(
            'INSERT INTO pilot_maintenance_window_history'
            '(tenant_id, history_id, window_id, action, changed_at,'
            ' actor_role, actor_id, before_json, after_json)'
            ' VALUES(?,?,?,?,?,?,?,?,?)',
            (tenant_id, history_id, window_id, action, changed_at,
             actor_role, actor_id, before_json, after_json))
        row = self._db.execute(
            'SELECT * FROM pilot_maintenance_window_history'
            ' WHERE tenant_id=? AND history_id=?',
            (tenant_id, history_id)).fetchone()
        return _row_to_history(row)

    def create_window(self, tenant_id, *, kind, label, start_minute,
                      end_minute, weekday=None, window_date=None,
                      enabled=True, window_id=None, actor_role, actor_id,
                      at=None, allow_overlap=False):
        """Create one tenant-scoped recurring/one-off maintenance window."""
        tenant_id = _clean_tenant_id(tenant_id)
        kind = _clean_kind(kind)
        label = _clean_label(label)
        start_minute, end_minute = _clean_minute_pair(start_minute, end_minute)
        enabled = _clean_enabled(enabled)
        allow_overlap = _clean_flag(allow_overlap, 'allow_overlap')
        if kind == 'recurring':
            if window_date is not None:
                raise MaintenanceWindowValidationError(
                    'recurring window must not have window_date')
            weekday = _clean_weekday(weekday)
            window_date_value = None
        else:
            parsed_date = _clean_window_date(window_date)
            if weekday is not None:
                weekday = _clean_weekday(weekday)
                if weekday != parsed_date.weekday():
                    raise MaintenanceWindowValidationError(
                        'weekday does not match window_date')
            else:
                weekday = parsed_date.weekday()
            window_date_value = parsed_date.isoformat()
        window_id = _clean_new_id(
            window_id, 'window_id', 'mw_', _WINDOW_ID_RE,
            MAX_WINDOW_ID_LENGTH)
        actor_role = _clean_actor_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        stamp = _iso(self._resolve_at(at))
        candidate = {
            'window_id': window_id,
            'tenant_id': tenant_id,
            'kind': kind,
            'weekday': weekday,
            'window_date': window_date_value,
            'start_minute': start_minute,
            'end_minute': end_minute,
            'label': label,
            'enabled': enabled,
            'created_at': stamp,
            'updated_at': stamp,
            'created_by_role': actor_role,
            'created_by_id': actor_id,
            'updated_by_role': actor_role,
            'updated_by_id': actor_id,
        }
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id)).fetchone()
                history_reuse = self._db.execute(
                    'SELECT 1 FROM pilot_maintenance_window_history'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id)).fetchone()
                if existing is not None or history_reuse is not None:
                    self._db.rollback()
                    raise MaintenanceWindowConflict(
                        'Maintenance window already exists')
                count = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count + 1 > self.max_windows_per_tenant:
                    self._db.rollback()
                    raise MaintenanceWindowQuotaExceeded(
                        'Tenant maintenance window quota reached; nothing created')
                if not allow_overlap:
                    self._check_overlap_locked(tenant_id, candidate)
                self._db.execute(
                    'INSERT INTO pilot_maintenance_windows'
                    '(tenant_id, window_id, kind, weekday, window_date,'
                    ' start_minute, end_minute, label, enabled, created_at,'
                    ' updated_at, created_by_role, created_by_id,'
                    ' updated_by_role, updated_by_id)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, window_id, kind, weekday, window_date_value,
                     start_minute, end_minute, label, 1 if enabled else 0,
                     stamp, stamp, actor_role, actor_id, actor_role, actor_id))
                self._append_history_locked(
                    tenant_id, window_id, 'created', stamp, actor_role,
                    actor_id, None, candidate)
                self._db.commit()
            except (MaintenanceWindowConflict,
                    MaintenanceWindowOverlapError,
                    MaintenanceWindowQuotaExceeded):
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return candidate

    def get_window(self, tenant_id, window_id):
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        with self._lock:
            self._require_open()
            return self._window_snapshot_locked(tenant_id, window_id)

    def list_windows(self, tenant_id, *, kind=None, enabled=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if kind is not None:
            kind = _clean_kind(kind)
        if enabled is not None:
            enabled = _clean_enabled(enabled)
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if kind is not None:
            clauses.append('kind=?')
            params.append(kind)
        if enabled is not None:
            clauses.append('enabled=?')
            params.append(1 if enabled else 0)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_maintenance_windows WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY weekday ASC, start_minute ASC, end_minute ASC,'
                ' window_id ASC LIMIT ? OFFSET ?', params).fetchall()
        return [_row_to_window(row) for row in rows]

    def update_window(self, tenant_id, window_id, *, label=_UNSET,
                      enabled=_UNSET, weekday=_UNSET, window_date=_UNSET,
                      start_minute=_UNSET, end_minute=_UNSET,
                      actor_role, actor_id, at=None, allow_overlap=False):
        """Update own-tenant window fields and append an audit history event."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        actor_role = _clean_actor_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        allow_overlap = _clean_flag(allow_overlap, 'allow_overlap')
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT * FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise MaintenanceWindowNotFound('Maintenance window not found')
                before = _row_to_window(row)
                new_label = (before['label'] if label is _UNSET
                             else _clean_label(label))
                new_enabled = (before['enabled'] if enabled is _UNSET
                               else _clean_enabled(enabled))
                new_start = (before['start_minute'] if start_minute is _UNSET
                             else _clean_start_minute(start_minute))
                new_end = (before['end_minute'] if end_minute is _UNSET
                           else _clean_end_minute(end_minute))
                new_start, new_end = _clean_minute_pair(new_start, new_end)
                if before['kind'] == 'recurring':
                    if window_date is not _UNSET:
                        raise MaintenanceWindowValidationError(
                            'recurring window must not have window_date')
                    new_weekday = (before['weekday'] if weekday is _UNSET
                                   else _clean_weekday(weekday))
                    new_date = None
                else:
                    if weekday is not _UNSET:
                        requested_weekday = _clean_weekday(weekday)
                    else:
                        requested_weekday = None
                    if window_date is _UNSET:
                        parsed_date = date.fromisoformat(before['window_date'])
                    else:
                        parsed_date = _clean_window_date(window_date)
                    if (requested_weekday is not None
                            and requested_weekday != parsed_date.weekday()):
                        raise MaintenanceWindowValidationError(
                            'weekday does not match window_date')
                    new_weekday = parsed_date.weekday()
                    new_date = parsed_date.isoformat()
                if (new_label == before['label']
                        and new_enabled == before['enabled']
                        and new_weekday == before['weekday']
                        and new_date == before['window_date']
                        and new_start == before['start_minute']
                        and new_end == before['end_minute']):
                    self._db.rollback()
                    return before
                candidate = {
                    **before,
                    'label': new_label,
                    'enabled': new_enabled,
                    'weekday': new_weekday,
                    'window_date': new_date,
                    'start_minute': new_start,
                    'end_minute': new_end,
                    'updated_at': stamp,
                    'updated_by_role': actor_role,
                    'updated_by_id': actor_id,
                }
                if not allow_overlap:
                    self._check_overlap_locked(
                        tenant_id, candidate, exclude_window_id=window_id)
                self._db.execute(
                    'UPDATE pilot_maintenance_windows SET label=?, enabled=?,'
                    ' weekday=?, window_date=?, start_minute=?, end_minute=?,'
                    ' updated_at=?, updated_by_role=?, updated_by_id=?'
                    ' WHERE tenant_id=? AND window_id=?',
                    (new_label, 1 if new_enabled else 0, new_weekday, new_date,
                     new_start, new_end, stamp, actor_role, actor_id,
                     tenant_id, window_id))
                self._append_history_locked(
                    tenant_id, window_id, 'updated', stamp, actor_role,
                    actor_id, before, candidate)
                self._db.commit()
            except (MaintenanceWindowNotFound,
                    MaintenanceWindowOverlapError,
                    MaintenanceWindowQuotaExceeded):
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return candidate

    def set_enabled(self, tenant_id, window_id, enabled, *, actor_role,
                    actor_id, at=None, allow_overlap=False):
        enabled = _clean_enabled(enabled)
        return self.update_window(
            tenant_id, window_id, enabled=enabled, actor_role=actor_role,
            actor_id=actor_id, at=at, allow_overlap=allow_overlap)

    def delete_window(self, tenant_id, window_id, *, actor_role, actor_id,
                      at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        actor_role = _clean_actor_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT * FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise MaintenanceWindowNotFound('Maintenance window not found')
                before = _row_to_window(row)
                self._db.execute(
                    'DELETE FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id))
                history = self._append_history_locked(
                    tenant_id, window_id, 'deleted', stamp, actor_role,
                    actor_id, before, None)
                self._db.commit()
            except MaintenanceWindowNotFound:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {'window': before, 'history': history, 'deleted': True}

    def detect_overlaps(self, tenant_id, *, include_disabled=False):
        tenant_id = _clean_tenant_id(tenant_id)
        include_disabled = _clean_flag(include_disabled, 'include_disabled')
        with self._lock:
            self._require_open()
            if include_disabled:
                rows = self._db.execute(
                    'SELECT * FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? ORDER BY window_id ASC',
                    (tenant_id,)).fetchall()
            else:
                rows = self._db.execute(
                    'SELECT * FROM pilot_maintenance_windows'
                    ' WHERE tenant_id=? AND enabled=1 ORDER BY window_id ASC',
                    (tenant_id,)).fetchall()
        windows = [_row_to_window(row) for row in rows]
        specs = {
            item['window_id']: _normalise_overlap_spec(item, 'window')
            for item in windows
        }
        overlaps = []
        for index, first in enumerate(windows):
            for second in windows[index + 1:]:
                if _specs_overlap(specs[first['window_id']],
                                  specs[second['window_id']]):
                    overlaps.append({'window_a': first, 'window_b': second})
        return overlaps

    def active_windows(self, tenant_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        moment = self._resolve_at(at)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_maintenance_windows'
                ' WHERE tenant_id=? AND enabled=1 ORDER BY window_id ASC',
                (tenant_id,)).fetchall()
        active = []
        for row in rows:
            window = _row_to_window(row)
            spec = _normalise_overlap_spec(window, 'window')
            if spec['kind'] == 'one_off':
                start, end = _one_off_bounds(spec)
                if start <= moment < end:
                    active.append(window)
            else:
                week_start = moment.date() - timedelta(days=moment.weekday())
                matched = False
                for offset in (-1, 0, 1):
                    start, end = _recurring_bounds(spec, week_start, offset)
                    if start <= moment < end:
                        matched = True
                        break
                if matched:
                    active.append(window)
        return active

    def active_window(self, tenant_id, *, at=None):
        active = self.active_windows(tenant_id, at=at)
        return active[0] if active else None

    def is_in_maintenance(self, tenant_id, *, at=None):
        return bool(self.active_windows(tenant_id, at=at))

    def next_window(self, tenant_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        moment = self._resolve_at(at)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_maintenance_windows'
                ' WHERE tenant_id=? AND enabled=1 ORDER BY window_id ASC',
                (tenant_id,)).fetchall()
        best = None
        for row in rows:
            window = _row_to_window(row)
            spec = _normalise_overlap_spec(window, 'window')
            candidates = []
            if spec['kind'] == 'one_off':
                start, end = _one_off_bounds(spec)
                if start >= moment:
                    candidates.append((start, end))
            else:
                week_start = moment.date() - timedelta(days=moment.weekday())
                for offset in (-1, 0, 1, 2):
                    start, end = _recurring_bounds(spec, week_start, offset)
                    if start >= moment:
                        candidates.append((start, end))
            if not candidates:
                continue
            start, end = min(candidates, key=lambda item: item[0])
            candidate = (start, window['window_id'], window, end)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        if best is None:
            return None
        start, _window_id, window, end = best
        delta = start - moment
        starts_in_seconds = (
            (delta.days * 86400 + delta.seconds) * 1000000
            + delta.microseconds) // 1000000
        return {
            'window_id': window['window_id'],
            'tenant_id': window['tenant_id'],
            'kind': window['kind'],
            'weekday': window['weekday'],
            'window_date': window['window_date'],
            'label': window['label'],
            'enabled': True,
            'start': _iso(start),
            'end': _iso(end),
            'starts_in_seconds': starts_in_seconds,
        }

    def list_history(self, tenant_id, *, window_id=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if window_id is not None:
            window_id = _clean_window_id(window_id)
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if window_id is not None:
            clauses.append('window_id=?')
            params.append(window_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_maintenance_window_history WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY changed_at ASC, rowid ASC'
                ' LIMIT ? OFFSET ?', params).fetchall()
        return [_row_to_history(row) for row in rows]

    list_change_history = list_history

    def get_history(self, tenant_id, history_id):
        tenant_id = _clean_tenant_id(tenant_id)
        history_id = _clean_history_id(history_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_maintenance_window_history'
                ' WHERE tenant_id=? AND history_id=?',
                (tenant_id, history_id)).fetchone()
        return _row_to_history(row) if row is not None else None


PilotMaintenanceWindowStore = PilotMaintenanceWindowRegistry
MaintenanceWindowRegistry = PilotMaintenanceWindowRegistry

__all__ = [
    'MAINTENANCE_WINDOW_FORMAT',
    'MAINTENANCE_WINDOW_VERSION',
    'WINDOW_KINDS',
    'WEEKDAYS',
    'HISTORY_ACTIONS',
    'ACTOR_ROLES',
    'MINUTES_PER_DAY',
    'MINUTES_PER_WEEK',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_WINDOW_ID_LENGTH',
    'MAX_HISTORY_ID_LENGTH',
    'MAX_ACTOR_ID_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_MAX_WINDOWS_PER_TENANT',
    'DEFAULT_MAX_HISTORY_PER_TENANT',
    'MaintenanceWindowError',
    'MaintenanceWindowValidationError',
    'MaintenanceWindowNotFound',
    'MaintenanceWindowConflict',
    'MaintenanceWindowOverlapError',
    'MaintenanceWindowQuotaExceeded',
    'windows_overlap',
    'PilotMaintenanceWindowRegistry',
    'PilotMaintenanceWindowStore',
    'MaintenanceWindowRegistry',
]

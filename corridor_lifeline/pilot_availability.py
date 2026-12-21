"""Tenant-scoped pilot availability reporting from synthetic windows (A325).

Audit of existing readiness/incident/diagnostics code before this module
(2026-12-21):
- ``pilot_readiness_checks.py`` (A308) returns point-in-time dependency
  ready/degraded/not_ready verdicts; it has no time-window availability
  aggregation, overlap handling, injected clock or target comparison.
- ``pilot_incidents.py`` (A321) stores tenant incidents and deterministic
  escalation timers (states/acknowledgement/resolution), not uptime/downtime
  intervals or availability reports; open/resolved incident timestamps are not
  service uptime windows.
- ``pilot_diagnostics.py`` (A315) builds a redacted support snapshot with
  store counts and a readiness summary, not per-tenant uptime/incident-window
  availability calculation.
- ``mining_server.py`` ``readiness_status`` is a read-only store/ledger probe
  for ``/api/ready``; no window-based availability report exists in the code.
No tenant-scoped availability-reporting capability was found, so A325 adds
ONE new standalone stdlib-only backend module and tests without editing
``mining_server.py``, stores, ``scripts/atlasiq`` or any other lane's files.

Public contract:
- Pure window maths with integer microsecond precision:
  * ``evaluate_availability(tenant_id, *, period_start, period_end=None,
    uptime_windows=None, incident_windows=(), target_percent=None, now=None)``
    computes an own-tenant synthetic availability report for one UTC-normalized
    reporting period. Inputs accept timezone-aware datetime/ISO-8601/epoch
    seconds; ``now`` may also be a zero-argument injected clock callable and
    defaults ``period_end`` when omitted and report ``evaluated_at``.
  * Windows are objects (``start``/``end``, optional ``kind``/``tenant_id``/
    ``window_id``/``created_at`` metadata) or two-item ``(start, end)``
    sequences. End must be after start; invalid/naive inputs fail with a clear
    ``AvailabilityValidationError`` without echoing raw secret values.
    Windows with a ``tenant_id`` other than the requested tenant are refused
    with ``AvailabilityScopeError``. Windows outside the period are clipped/
    ignored; overlapping/touching intervals within a kind are merged exactly so
    duplicate intervals never double-count downtime; windows are sorted before
    calculation so input order does not change results.
  * ``uptime_windows=None`` treats the whole period as eligible uptime (the
    normal incident-only case); supplying uptime windows restricts eligible
    uptime to the union of those windows clipped to the period. Incidents are
    subtracted from eligible uptime via exact interval subtraction; uncovered
    time outside eligible uptime windows is unavailable (not ignored) and
    incident time outside eligible windows is reported separately without
    double-counting.
  * Report fields include UTC period bounds, ``evaluated_at``, exact
    ``period_microseconds``/``uptime_microseconds``/``downtime_microseconds``,
    ``availability_percent``/``availability_ratio``, window summaries (input/
    clipped/ignored counts, overlap removed, merged intervals, eligible/
    uncovered/incident-downtime microsecond breakdown) and, only when a
    caller-supplied ``target_percent`` is provided, an ``error_budget`` result.
- Pure error-budget maths:
  ``compute_error_budget(period_microseconds, downtime_microseconds, *,
  target_percent)`` requires a caller-supplied finite target in [0, 100] — no
  default target or availability commitment is invented. It returns allowed
  downtime (``percent`` of period), consumed downtime, signed remaining
  downtime (negative when exceeded), remaining seconds, and mathematical
  ``exceeded``/``within_target`` booleans. Decimal arithmetic avoids binary
  float rounding drift in the budget calculation. The target is a caller-
  supplied mathematical reference input only; this module makes no commercial
  or service-level commitment.
- Tenant-scoped store:
  ``PilotAvailabilityStore(path, *, now=None)`` stores synthetic ``uptime``/
  ``incident`` windows in private SQLite via ``prepare_private_sqlite`` (0600
  file/0700 directory; ``:memory:`` supported, context manager, idempotent
  close, alias ``PilotAvailability``). Callers may choose an isolated test path
  or the existing private ``pilot.sqlite3`` path for future coordinated wiring
  so existing backup/restore sets include ``pilot_availability_windows``
  without adding a database file. Every get/list/delete/evaluation query is
  scoped by caller-supplied ``tenant_id``; same window ids may exist
  independently across tenants; foreign and missing ids are indistinguishable.
  ``create_window`` validates kind/start/end/window id/duplicate conflicts;
  ``recorded_at`` and ``evaluate_tenant`` use the injected store clock when no
  explicit timestamp is supplied. ``evaluate_tenant`` is read-only.
- Authenticated wrapper:
  ``build_tenant_availability_report(principal, *, auth, store,
  period_start, period_end=None, target_percent=None, now=None)`` requires a
  principal validated by ``auth.require_tenant`` before touching the store;
  the tenant id is derived only from the validated principal and no tenant id
  is accepted as a caller argument. Returned rows are defensively checked to
  be own-tenant window objects; foreign/unscoped rows raise
  ``AvailabilityScopeError`` and are never included. Authentication/storage
  errors are generic and do not echo caller/tenant/secret values.

No network, email, provider, deployment, package-install or external action is
performed by this module; no commercial or service-level commitment is made.
Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

AVAILABILITY_FORMAT = 'atlasiq-pilot-availability-report'
AVAILABILITY_VERSION = 1
WINDOW_KINDS = ('uptime', 'incident')
MAX_TENANT_ID_LENGTH = 200
MAX_WINDOW_ID_LENGTH = 128
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_WINDOW_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_WINDOW_KEYS = frozenset({
    'start', 'end', 'tenant_id', 'kind', 'window_id', 'created_at',
    'recorded_at',
})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_availability_windows (
    tenant_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('uptime','incident')),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, window_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_availability_windows_tenant_range
    ON pilot_availability_windows(tenant_id, kind, start_at, end_at);
"""


class AvailabilityError(ValueError):
    """Base safe error for availability operations."""


class AvailabilityValidationError(AvailabilityError):
    """Invalid availability input, window, period, target or stored metadata."""


class AvailabilityConflict(AvailabilityError):
    """A window id already exists in the caller tenant."""


class AvailabilityScopeError(AvailabilityError):
    """A request/window row is not scoped to the authenticated tenant."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise AvailabilityValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise AvailabilityValidationError('tenant_id is invalid')
    return tenant_id


def _clean_window_id(window_id):
    if not isinstance(window_id, str) or not window_id:
        raise AvailabilityValidationError('window_id is invalid')
    if (len(window_id) > MAX_WINDOW_ID_LENGTH
            or _WINDOW_ID_RE.fullmatch(window_id) is None):
        raise AvailabilityValidationError('window_id is invalid')
    return window_id


def _validate_kind(kind):
    if not isinstance(kind, str) or kind not in WINDOW_KINDS:
        raise AvailabilityValidationError(
            'kind must be one of: ' + ', '.join(WINDOW_KINDS))
    return kind


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AvailabilityValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AvailabilityValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AvailabilityValidationError(label) from None
    else:
        raise AvailabilityValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AvailabilityValidationError(label) from None


def _resolve_now(now):
    if now is None:
        return datetime.now(timezone.utc)
    if callable(now):
        try:
            now = now()
        except Exception:
            raise AvailabilityValidationError('now clock is invalid') from None
    return _coerce_instant(now, 'now must be a timezone-aware timestamp')


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _delta_us(start, end):
    delta = end - start
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


def _validate_target_percent(target_percent):
    if target_percent is None:
        return None
    if (isinstance(target_percent, bool)
            or not isinstance(target_percent, (int, float))):
        raise AvailabilityValidationError(
            'target_percent must be a finite number from 0 to 100')
    try:
        number = float(target_percent)
    except (TypeError, ValueError, OverflowError):
        raise AvailabilityValidationError(
            'target_percent must be a finite number from 0 to 100') from None
    if not math.isfinite(number) or not 0.0 <= number <= 100.0:
        raise AvailabilityValidationError(
            'target_percent must be a finite number from 0 to 100')
    try:
        return Decimal(str(target_percent))
    except Exception:
        raise AvailabilityValidationError(
            'target_percent must be a finite number from 0 to 100') from None


def _json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _merge_intervals(intervals):
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            if end > last_end:
                merged[-1] = (last_start, end)
        else:
            merged.append((start, end))
    return merged


def _interval_duration(intervals):
    return sum(end - start for start, end in intervals)


def _subtract_intervals(base, removed):
    if not base or not removed:
        return list(base)
    output = []
    j = 0
    for base_start, base_end in base:
        cursor = base_start
        k = j
        while k < len(removed) and removed[k][1] <= cursor:
            k += 1
        j = k
        while k < len(removed) and removed[k][0] < base_end:
            remove_start, remove_end = removed[k]
            if remove_start > cursor:
                output.append((cursor, min(remove_start, base_end)))
            if remove_end > cursor:
                cursor = remove_end
            if cursor >= base_end:
                break
            k += 1
        if cursor < base_end:
            output.append((cursor, base_end))
    return _merge_intervals(output)


def _normalise_window(window, expected_kind, tenant_id, label):
    if isinstance(window, Mapping):
        unknown = set(window) - _WINDOW_KEYS
        if unknown:
            raise AvailabilityValidationError(
                'window contains an unknown field')
        if 'start' not in window or 'end' not in window:
            raise AvailabilityValidationError(
                'window start and end are required')
        if 'tenant_id' in window and window.get('tenant_id') is not None:
            supplied_tenant = window.get('tenant_id')
            if (not isinstance(supplied_tenant, str)
                    or supplied_tenant != tenant_id):
                raise AvailabilityScopeError(
                    'Window belongs to another tenant; refused')
        supplied_kind = window.get('kind')
        if supplied_kind is not None and supplied_kind != expected_kind:
            raise AvailabilityValidationError(
                'window kind does not match the expected window list')
        raw_start = window.get('start')
        raw_end = window.get('end')
    elif isinstance(window, (tuple, list)):
        if len(window) != 2:
            raise AvailabilityValidationError(
                'each window sequence must contain start and end')
        raw_start, raw_end = window[0], window[1]
    else:
        raise AvailabilityValidationError(
            f'{label} must be window objects or (start, end) sequences')
    start = _coerce_instant(
        raw_start, f'{label} start must be a timezone-aware timestamp')
    end = _coerce_instant(
        raw_end, f'{label} end must be a timezone-aware timestamp')
    if end <= start:
        raise AvailabilityValidationError(
            'window end must be after window start')
    return start, end


def _normalise_windows(windows, expected_kind, tenant_id, label):
    if isinstance(windows, (str, bytes)) or not hasattr(windows, '__iter__'):
        raise AvailabilityValidationError(
            f'{label} must be an iterable of windows')
    return [
        _normalise_window(item, expected_kind, tenant_id, label)
        for item in windows
    ]


def _clip_intervals(windows, period_start, period_end):
    clipped = []
    ignored = 0
    for start, end in windows:
        if end <= period_start or start >= period_end:
            ignored += 1
            continue
        clip_start = max(start, period_start)
        clip_end = min(end, period_end)
        if clip_start < clip_end:
            clipped.append((
                _delta_us(period_start, clip_start),
                _delta_us(period_start, clip_end),
            ))
        else:
            ignored += 1
    raw_sum = _interval_duration(clipped)
    merged = _merge_intervals(clipped)
    merged_sum = _interval_duration(merged)
    merged_windows = [
        {
            'start': _iso(period_start + timedelta(microseconds=start)),
            'end': _iso(period_start + timedelta(microseconds=end)),
            'duration_microseconds': end - start,
        }
        for start, end in merged
    ]
    summary = {
        'input_count': len(windows),
        'clipped_count': len(clipped),
        'ignored_count': ignored,
        'overlap_microseconds': raw_sum - merged_sum,
        'merged_duration_microseconds': merged_sum,
        'merged': merged_windows,
    }
    return merged, summary


def compute_error_budget(period_microseconds, downtime_microseconds, *,
                         target_percent):
    """Pure error-budget arithmetic for a caller-supplied target reference.

    All arithmetic uses Decimal over exact integer microseconds. No default
    target or availability commitment is assumed; callers must supply
    ``target_percent`` in the closed range 0..100.
    """
    if (type(period_microseconds) is not int
            or period_microseconds <= 0):
        raise AvailabilityValidationError(
            'period_microseconds must be a positive integer')
    if (type(downtime_microseconds) is not int
            or downtime_microseconds < 0
            or downtime_microseconds > period_microseconds):
        raise AvailabilityValidationError(
            'downtime_microseconds must be an integer from 0 to '
            'period_microseconds')
    target = _validate_target_percent(target_percent)
    if target is None:
        raise AvailabilityValidationError(
            'target_percent is required for error budget calculation')
    period = Decimal(period_microseconds)
    consumed = Decimal(downtime_microseconds)
    allowed = period * (Decimal(100) - target) / Decimal(100)
    remaining = allowed - consumed
    return {
        'target_percent': _json_number(target),
        'allowed_downtime_microseconds': _json_number(allowed),
        'consumed_downtime_microseconds': downtime_microseconds,
        'remaining_microseconds': _json_number(remaining),
        'remaining_seconds': _json_number(remaining / Decimal(1_000_000)),
        'exceeded': consumed > allowed,
        'within_target': consumed <= allowed,
    }


def evaluate_availability(tenant_id, *, period_start, period_end=None,
                          uptime_windows=None, incident_windows=(),
                          target_percent=None, now=None):
    """Compute a deterministic synthetic availability report for one tenant.

    The result is pure maths over supplied windows and a caller-selected
    reporting period; no wall clock is read when an injected ``now`` callable
    or value is provided. ``target_percent`` is optional and only controls the
    mathematical error-budget fields.
    """
    tenant_id = _clean_tenant_id(tenant_id)
    current = _resolve_now(now)
    start = _coerce_instant(
        period_start, 'period_start must be a timezone-aware timestamp')
    end = (current if period_end is None else _coerce_instant(
        period_end, 'period_end must be a timezone-aware timestamp'))
    if end <= start:
        raise AvailabilityValidationError(
            'period_end must be after period_start')
    target = _validate_target_percent(target_percent)
    period_us = _delta_us(start, end)
    incident_input = [] if incident_windows is None else incident_windows

    uptime_normalised = None
    if uptime_windows is not None:
        uptime_normalised = _normalise_windows(
            uptime_windows, 'uptime', tenant_id, 'uptime_windows')
    incident_normalised = _normalise_windows(
        incident_input, 'incident', tenant_id, 'incident_windows')

    if uptime_normalised is None:
        eligible_intervals = [(0, period_us)]
        uptime_summary = {
            'mode': 'full_period',
            'input_count': 0,
            'clipped_count': 0,
            'ignored_count': 0,
            'overlap_microseconds': 0,
            'merged_duration_microseconds': period_us,
            'merged': [{
                'start': _iso(start),
                'end': _iso(end),
                'duration_microseconds': period_us,
            }],
        }
    else:
        eligible_intervals, uptime_summary = _clip_intervals(
            uptime_normalised, start, end)
        uptime_summary = {'mode': 'explicit_uptime_windows', **uptime_summary}

    incident_intervals, incident_summary = _clip_intervals(
        incident_normalised, start, end)
    eligible_us = _interval_duration(eligible_intervals)
    incident_union_us = _interval_duration(incident_intervals)
    available_intervals = _subtract_intervals(
        eligible_intervals, incident_intervals)
    available_us = _interval_duration(available_intervals)
    unavailable_us = period_us - available_us
    uncovered_us = period_us - eligible_us
    incident_downtime_us = eligible_us - available_us
    incident_outside_us = incident_union_us - incident_downtime_us

    budget = (None if target is None else compute_error_budget(
        period_us, unavailable_us, target_percent=target_percent))
    return {
        'format': AVAILABILITY_FORMAT,
        'version': AVAILABILITY_VERSION,
        'tenant_id': tenant_id,
        'period_start': _iso(start),
        'period_end': _iso(end),
        'evaluated_at': _iso(current),
        'period_microseconds': period_us,
        'uptime_microseconds': available_us,
        'downtime_microseconds': unavailable_us,
        'availability_percent': available_us * 100.0 / period_us,
        'availability_ratio': available_us / period_us,
        'window_summary': {
            'eligible_uptime_microseconds': eligible_us,
            'uncovered_microseconds': uncovered_us,
            'incident_downtime_microseconds': incident_downtime_us,
            'incident_outside_eligible_microseconds': incident_outside_us,
        },
        'uptime_windows': uptime_summary,
        'incident_windows': incident_summary,
        'target_percent': None if target is None else _json_number(target),
        'error_budget': budget,
    }


def _window_row_dict(row):
    return {
        'window_id': row['window_id'],
        'tenant_id': row['tenant_id'],
        'kind': row['kind'],
        'start': row['start_at'],
        'end': row['end_at'],
        'recorded_at': row['recorded_at'],
    }


class PilotAvailabilityStore:
    """SQLite-backed tenant-scoped synthetic uptime/incident window store."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise AvailabilityValidationError('now must be callable')
        self._now = time.time if now is None else now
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
            raise AvailabilityError('Availability store is closed')

    def _clock_now(self):
        try:
            value = self._now()
        except Exception:
            raise AvailabilityError('Availability clock is invalid') from None
        return _coerce_instant(value, 'Availability clock is invalid')

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def create_window(self, tenant_id, kind, start, end, *, window_id=None,
                      recorded_at=None):
        """Create one own-tenant synthetic uptime/incident window."""
        tenant_id = _clean_tenant_id(tenant_id)
        kind = _validate_kind(kind)
        start_instant = _coerce_instant(
            start, 'start must be a timezone-aware timestamp')
        end_instant = _coerce_instant(
            end, 'end must be a timezone-aware timestamp')
        if end_instant <= start_instant:
            raise AvailabilityValidationError(
                'window end must be after window start')
        if window_id is None:
            window_id = 'win_' + secrets.token_hex(12)
        else:
            window_id = _clean_window_id(window_id)
        recorded_instant = (self._clock_now() if recorded_at is None
                            else _coerce_instant(
                                recorded_at,
                                'recorded_at must be a timezone-aware timestamp'))
        start_iso = _iso(start_instant)
        end_iso = _iso(end_instant)
        recorded_iso = _iso(recorded_instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_availability_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise AvailabilityConflict('Window already exists')
                self._db.execute(
                    'INSERT INTO pilot_availability_windows'
                    '(tenant_id, window_id, kind, start_at, end_at, recorded_at)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, window_id, kind, start_iso, end_iso,
                     recorded_iso))
                self._db.commit()
            except AvailabilityConflict:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'window_id': window_id,
            'tenant_id': tenant_id,
            'kind': kind,
            'start': start_iso,
            'end': end_iso,
            'recorded_at': recorded_iso,
        }

    def get_window(self, tenant_id, window_id):
        """Return one own-tenant window, or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT tenant_id, window_id, kind, start_at, end_at,'
                ' recorded_at FROM pilot_availability_windows'
                ' WHERE tenant_id=? AND window_id=?',
                (tenant_id, window_id)).fetchone()
        return _window_row_dict(row) if row is not None else None

    def list_windows(self, tenant_id, *, kind=None, limit=DEFAULT_LIST_LIMIT,
                     offset=0):
        """Return own-tenant windows deterministically ordered by time/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if kind is not None:
            kind = _validate_kind(kind)
        if (type(limit) is not int
                or not 1 <= limit <= MAX_LIST_LIMIT):
            raise AvailabilityValidationError(
                f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
        if (type(offset) is not int
                or not 0 <= offset <= MAX_LIST_OFFSET):
            raise AvailabilityValidationError(
                f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if kind is not None:
            clauses.append('kind=?')
            params.append(kind)
        params.extend([limit, offset])
        query = (
            'SELECT tenant_id, window_id, kind, start_at, end_at, recorded_at'
            ' FROM pilot_availability_windows WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY start_at ASC, end_at ASC, kind ASC, window_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            rows = self._db.execute(query, params).fetchall()
        return [_window_row_dict(row) for row in rows]

    def windows_for_tenant(self, tenant_id):
        """Return all own-tenant windows for deterministic evaluation."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT tenant_id, window_id, kind, start_at, end_at,'
                ' recorded_at FROM pilot_availability_windows'
                ' WHERE tenant_id=?'
                ' ORDER BY start_at ASC, end_at ASC, kind ASC, window_id ASC',
                (tenant_id,)).fetchall()
        return [_window_row_dict(row) for row in rows]

    def delete_window(self, tenant_id, window_id):
        """Delete one own-tenant window; foreign/missing returns False."""
        tenant_id = _clean_tenant_id(tenant_id)
        window_id = _clean_window_id(window_id)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                cursor = self._db.execute(
                    'DELETE FROM pilot_availability_windows'
                    ' WHERE tenant_id=? AND window_id=?',
                    (tenant_id, window_id))
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return cursor.rowcount > 0

    def evaluate_tenant(self, tenant_id, *, period_start, period_end=None,
                        target_percent=None, at=None):
        """Read-only availability report for one tenant using its own windows."""
        tenant_id = _clean_tenant_id(tenant_id)
        current = self._resolve_at(at)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT tenant_id, window_id, kind, start_at, end_at,'
                ' recorded_at FROM pilot_availability_windows'
                ' WHERE tenant_id=?'
                ' ORDER BY start_at ASC, end_at ASC, kind ASC, window_id ASC',
                (tenant_id,)).fetchall()
            windows = [_window_row_dict(row) for row in rows]
        uptime = [item for item in windows if item['kind'] == 'uptime']
        incident = [item for item in windows if item['kind'] == 'incident']
        return evaluate_availability(
            tenant_id, period_start=period_start, period_end=period_end,
            uptime_windows=(uptime if uptime else None),
            incident_windows=incident, target_percent=target_percent,
            now=current)


def _require_auth_tenant(principal, auth):
    if not isinstance(principal, Mapping):
        raise AvailabilityError('availability request is not authorized')
    request_check = getattr(auth, 'require_tenant', None) if auth is not None else None
    if not callable(request_check):
        raise AvailabilityError('availability request is not authorized')
    try:
        validated = request_check(principal, principal.get('tenant_id'))
    except Exception:
        raise AvailabilityError('availability request is not authorized') from None
    tenant_id = (validated.get('tenant_id')
                 if isinstance(validated, Mapping) else None)
    if _clean_tenant_id_or_none(tenant_id) is None:
        raise AvailabilityScopeError(
            'Authenticated tenant principal is required for availability reporting')
    return tenant_id


def _clean_tenant_id_or_none(tenant_id):
    try:
        return _clean_tenant_id(tenant_id)
    except AvailabilityValidationError:
        return None


def _assert_own_tenant_rows(rows, tenant_id):
    for row in rows:
        if not isinstance(row, Mapping):
            raise AvailabilityScopeError(
                'Availability scope violation: store returned a non-object '
                'window; refused')
        if row.get('tenant_id') != tenant_id:
            raise AvailabilityScopeError(
                'Availability scope violation: store returned a window outside '
                'the authenticated tenant; refused')


def build_tenant_availability_report(principal, *, auth, store, period_start,
                                     period_end=None, target_percent=None,
                                     now=None):
    """Read-only authenticated own-tenant availability report wrapper."""
    current = _resolve_now(now)
    start = _coerce_instant(
        period_start, 'period_start must be a timezone-aware timestamp')
    end = (current if period_end is None else _coerce_instant(
        period_end, 'period_end must be a timezone-aware timestamp'))
    if end <= start:
        raise AvailabilityValidationError(
            'period_end must be after period_start')
    _validate_target_percent(target_percent)
    tenant_id = _require_auth_tenant(principal, auth)
    if store is None or not callable(getattr(store, 'windows_for_tenant', None)):
        raise AvailabilityError(
            'availability store with windows_for_tenant is required')
    try:
        rows = list(store.windows_for_tenant(tenant_id))
    except AvailabilityError:
        raise
    except (sqlite3.Error, OSError):
        raise AvailabilityError('Availability storage is unavailable') from None
    except Exception:
        raise AvailabilityError('Availability storage is unavailable') from None
    _assert_own_tenant_rows(rows, tenant_id)
    uptime = []
    incident = []
    for row in rows:
        kind = row.get('kind')
        if kind == 'uptime':
            uptime.append(row)
        elif kind == 'incident':
            incident.append(row)
        else:
            raise AvailabilityValidationError(
                'kind must be one of: ' + ', '.join(WINDOW_KINDS))
    return evaluate_availability(
        tenant_id, period_start=start, period_end=end,
        uptime_windows=(uptime if uptime else None),
        incident_windows=incident, target_percent=target_percent,
        now=current)


PilotAvailability = PilotAvailabilityStore
calculate_availability = evaluate_availability

__all__ = [
    'AVAILABILITY_FORMAT',
    'AVAILABILITY_VERSION',
    'WINDOW_KINDS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WINDOW_ID_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'AvailabilityError',
    'AvailabilityValidationError',
    'AvailabilityConflict',
    'AvailabilityScopeError',
    'PilotAvailabilityStore',
    'PilotAvailability',
    'compute_error_budget',
    'evaluate_availability',
    'calculate_availability',
    'build_tenant_availability_report',
]

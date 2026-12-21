"""Tenant-scoped pilot shift roster registry backend (A371, stdlib only).

Audit of existing driver/delivery-window code before this module
(2026-12-21):
- ``pilot_driver_registry.py`` (A363) stores tenant-scoped synthetic driver
  records (name/licence/class/expiry/home-site labels, active/suspended/
  inactive lifecycle, licence-expiry warning queries, audit events) with no
  shift intervals, sites/role labels per shift, same-driver overlap detection
  or hours calculation.
- ``pilot_delivery_windows.py`` (A352) stores recurring tenant/site delivery
  windows (weekday allowlists, local HH:MM times, IANA timezones, blackout
  dates, per-site overlap and next-window computation) and
  ``pilot_delivery_confirmations.py`` (A347) records one-off expected/
  confirmed delivery litres; neither is a personnel shift roster with driver/
  site/role labels, absolute shift start/end instants, same-driver overlap
  rejection or hours totals.
- ``pilot_maintenance_windows.py`` (A340) stores tenant-wide maintenance
  operation windows; no driver roster exists. Repo-wide grep found no shift
  roster/hours capability and no ``pilot_shift_roster.py``. A371 therefore
  composes ONE new standalone stdlib module + NEW tests only, importing only
  existing ``prepare_private_sqlite`` from ``tenant_auth.py`` and duplicating
  no driver/delivery-window logic; no ``mining_server.py``, driver/delivery
  window file or other lane file is edited.

The registry stores synthetic shift-roster metadata only: clean bounded
driver/site/role labels, finite absolute shift start/end instants, computed
hours and append-only structural audit events. No real personal information
(emails, phones, addresses, dates of birth, licence numbers, payroll/tax
identifiers), customer names, prices, currency, wages, billing, secrets or
free-text notes are accepted, stored, generated, logged or echoed. No email,
network/provider, deployment, payroll, dispatch or external calls occur.

``PilotShiftRosterRegistry(path, *, now=None, id_generator=None)`` stores
records in a caller-supplied private SQLite file prepared via
``prepare_private_sqlite`` (0600 file / 0700 parent; ``:memory:`` supported;
wiring should pass the existing private ``pilot.sqlite3`` so existing backup/
restore snapshots cover it) with two tables:
- ``pilot_shift_roster_shifts``: composite key ``(tenant_id, shift_id)``,
  generated shift id ``shf_`` + 24 hex (optional deterministic
  ``id_generator`` with 5-attempt collision retry; same shift ids/driver
  labels may exist independently in different tenants), bounded clean
  ``driver_label``/``site_label``/``role_label`` (casefolded internal keys),
  finite absolute ``shift_start``/``shift_end`` instants with strict
  ``shift_end > shift_start``, ``created_at``/``created_by`` and deterministic
  computed ``hours = (shift_end - shift_start) / 3600`` (rounded to 6 decimals
  in public computed totals). SQLite triggers abort every UPDATE and DELETE on
  shift rows so roster shift records are immutable.
- ``pilot_shift_roster_events``: append-only chronological audit history
  (SQLite no-update/no-delete triggers) for action ``shift_created`` with
  tenant/shift/driver label/action/actor/at and safe structural JSON detail
  (site/role labels, start/end instants, computed hours only; no secrets or
  free text).

Public API:
- ``create_shift(tenant_id, driver_label, *, site_label, role_label,
  shift_start, shift_end, actor)`` validates clean bounded labels/actor and
  finite shift instants (``shift_end > shift_start`` with finite duration),
  then inside one immediate transaction checks the own-tenant same-driver
  (casefolded ``driver_label``) roster for an overlap using half-open
  intervals ``[shift_start, shift_end)``: existing ``start < new_end and
  existing_end > new_start`` (touching endpoints ``end == start`` do not
  overlap; different drivers, sites, roles and tenants never conflict). Any
  overlap raises generic ``ShiftOverlapError(\"Shift overlaps an existing
  shift for this driver\")`` with no mutation/event and no echoed labels;
  otherwise inserts the immutable shift and appends one ``shift_created``
  event, returning the public record with exact keys ``shift_id``,
  ``tenant_id``, ``driver_label``, ``site_label``, ``role_label``,
  ``shift_start``, ``shift_end``, ``hours``, ``created_at``, ``created_by``.
- ``get_shift(tenant_id, shift_id)`` returns own-tenant public shift metadata
  or ``None`` for missing/foreign ids.
- ``list_shifts(tenant_id, *, driver_label=None, site_label=None,
  role_label=None, limit=200, offset=0)`` returns own-tenant public shifts
  ordered ``(shift_start ASC, shift_id ASC)`` with optional casefolded
  driver/site/role label filters and bounded pagination.
- ``overlapping_shifts(tenant_id, driver_label, *, shift_start, shift_end)``
  is a read-only overlap query returning own-tenant shifts for that
  casefolded driver whose half-open interval overlaps the supplied candidate
  interval, ordered ``(shift_start ASC, shift_id ASC)`` as
  ``{'items': [...], 'count': n}``; it never mutates state or exposes another
  tenant's shifts.
- ``calculate_hours(tenant_id, *, driver_label=None, site_label=None,
  role_label=None, range_start=None, range_end=None)`` is a deterministic
  read-only hours calculation over matching own-tenant shifts ordered
  ``(shift_start ASC, shift_id ASC)``. With no range, each matching shift
  counts its full ``hours``. When both ``range_start`` and ``range_end`` are
  supplied (finite, ``range_end > range_start``), only shifts overlapping
  half-open range ``[range_start, range_end)`` are included and each counts
  the clipped overlap ``(min(shift_end, range_end) - max(shift_start,
  range_start)) / 3600`` hours (touching boundaries excluded); supplying only
  one range endpoint raises a fixed validation error. Result exact keys are
  ``tenant_id``, ``driver_label``, ``site_label``, ``role_label``,
  ``range_start``, ``range_end``, ``shift_count``, ``total_hours`` and
  ``items`` where each item has exact keys ``shift_id``, ``driver_label``,
  ``site_label``, ``role_label``, ``shift_start``, ``shift_end``, ``hours``,
  ``counted_start``, ``counted_end``, ``counted_hours`` (hours/counted_hours
  rounded to 6 decimal places; total_hours is the sum rounded to 6 decimals).
- ``list_events(tenant_id, *, shift_id=None, driver_label=None, limit=200,
  offset=0)`` returns own-tenant chronological append-only audit events with
  optional shift/driver filters and bounded pagination; event exact keys are
  ``event_id``, ``tenant_id``, ``shift_id``, ``driver_label``, ``action``,
  ``actor``, ``at``, ``detail``.

Strict tenant isolation: every shift/overlap/hours/event query and mutation
filters by ``tenant_id``; same driver/site/role labels and generated shift ids
may exist independently in different tenants; foreign/missing reads return
``None``/empty/non-conflicting results; all errors are fixed secret-free
messages that never echo raw input, ids, tenant, actor, labels, shift times or
other caller values; unknown keyword arguments are rejected by Python
signatures and never stored. Injected clock controls created_at and event
timestamps; clock/generator/storage failures fail closed with fixed
secret-free errors; files are private 0700/0600 and persist across reopen.
Synthetic tests only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

SHIFTS_TABLE = 'pilot_shift_roster_shifts'
EVENTS_TABLE = 'pilot_shift_roster_events'
SHIFT_ID_PREFIX = 'shf_'
SHIFT_ID_BYTES = 12
SHIFT_ID_PATTERN = r'^shf_[0-9a-f]{24}$'
_SHIFT_ID_RE = re.compile(SHIFT_ID_PATTERN)
EVENT_ACTIONS = ('shift_created',)
MAX_TENANT_ID_LENGTH = 200
MAX_DRIVER_LABEL_LENGTH = 160
MAX_SITE_LABEL_LENGTH = 128
MAX_ROLE_LABEL_LENGTH = 64
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
SECONDS_PER_HOUR = 3600.0

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SHIFTS_TABLE} (
    tenant_id TEXT NOT NULL,
    shift_id TEXT NOT NULL,
    driver_label TEXT NOT NULL,
    driver_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    role_label TEXT NOT NULL,
    role_key TEXT NOT NULL,
    shift_start REAL NOT NULL,
    shift_end REAL NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, shift_id),
    CHECK(shift_end > shift_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_shifts_driver_range
    ON {SHIFTS_TABLE}(tenant_id, driver_key, shift_start, shift_end, shift_id);
CREATE INDEX IF NOT EXISTS idx_pilot_shifts_tenant_range
    ON {SHIFTS_TABLE}(tenant_id, shift_start, shift_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    shift_id TEXT NOT NULL,
    driver_label TEXT NOT NULL,
    driver_key TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('shift_created')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_shift_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_shifts_no_update
    BEFORE UPDATE ON {SHIFTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot roster shifts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shifts_no_delete
    BEFORE DELETE ON {SHIFTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot roster shifts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot shift events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot shift events are append-only'); END;
"""


class ShiftRosterError(ValueError):
    """Safe base error for pilot shift roster operations."""


class ShiftValidationError(ShiftRosterError):
    """Invalid identifier/label/time/range/query input (no raw echo)."""


class ShiftConflictError(ShiftValidationError):
    """Same-driver roster overlap conflict."""


class ShiftOverlapError(ShiftConflictError):
    """Candidate shift overlaps an existing own-tenant same-driver shift."""


class ShiftStorageError(ShiftRosterError):
    """Private shift roster storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ShiftValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise ShiftValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_driver_label(value):
    return _clean_text(value, "driver_label", MAX_DRIVER_LABEL_LENGTH)


def _clean_site_label(value):
    return _clean_text(value, "site_label", MAX_SITE_LABEL_LENGTH)


def _clean_role_label(value):
    return _clean_text(value, "role_label", MAX_ROLE_LABEL_LENGTH)


def _clean_shift_id(value):
    if not isinstance(value, str) or not _SHIFT_ID_RE.fullmatch(value):
        raise ShiftValidationError("shift_id is invalid")
    return value


def _clean_instant(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ShiftValidationError(label + " must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ShiftValidationError(label + " must be a finite number") from None
    if not math.isfinite(number):
        raise ShiftValidationError(label + " must be a finite number")
    return number


def _clean_shift_times(shift_start, shift_end):
    start = _clean_instant(shift_start, "shift_start")
    end = _clean_instant(shift_end, "shift_end")
    if end <= start:
        raise ShiftValidationError("shift_end must be after shift_start")
    if not math.isfinite(end - start):
        raise ShiftValidationError(
            "shift_start and shift_end are out of range")
    return start, end


def _clean_range(range_start, range_end):
    if range_start is None and range_end is None:
        return None, None
    if range_start is None or range_end is None:
        raise ShiftValidationError(
            "range_start and range_end must be provided together")
    start = _clean_instant(range_start, "range_start")
    end = _clean_instant(range_end, "range_end")
    if end <= start:
        raise ShiftValidationError("range_end must be after range_start")
    if not math.isfinite(end - start):
        raise ShiftValidationError(
            "range_start and range_end are out of range")
    return start, end


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ShiftValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ShiftValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _hours(start, end):
    return round((end - start) / SECONDS_PER_HOUR, 6)


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ShiftRosterError("Shift clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ShiftRosterError("Shift clock is invalid") from None
    if not math.isfinite(number):
        raise ShiftRosterError("Shift clock is invalid")
    return number


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotShiftRosterRegistry:
    """Private SQLite-backed tenant-scoped pilot shift roster registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ShiftValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ShiftValidationError('id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise ShiftStorageError('Shift storage unavailable') from None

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
            raise ShiftStorageError('Shift storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise ShiftRosterError("Shift clock is invalid") from None
        return _coerce_clock(value)

    def _new_shift_id(self):
        if self._id_generator is None:
            return SHIFT_ID_PREFIX + secrets.token_hex(SHIFT_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise ShiftRosterError(
                "Shift id generator is invalid") from None
        if not isinstance(value, str) or not _SHIFT_ID_RE.fullmatch(value):
            raise ShiftRosterError("Shift id generator is invalid")
        return value

    @staticmethod
    def _public_shift(row):
        try:
            start = float(row['shift_start'])
            end = float(row['shift_end'])
            if (not math.isfinite(start) or not math.isfinite(end)
                    or end <= start):
                raise ValueError
        except (TypeError, ValueError):
            raise ShiftStorageError('Shift storage unavailable') from None
        return {
            'shift_id': row['shift_id'],
            'tenant_id': row['tenant_id'],
            'driver_label': row['driver_label'],
            'site_label': row['site_label'],
            'role_label': row['role_label'],
            'shift_start': start,
            'shift_end': end,
            'hours': _hours(start, end),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ShiftStorageError('Shift storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'shift_id': row['shift_id'],
            'driver_label': row['driver_label'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, shift_id, driver_label,
                             driver_key, actor, at, detail):
        try:
            self._db.execute(
                "INSERT INTO " + EVENTS_TABLE +
                "(tenant_id,shift_id,driver_label,driver_key,action,actor,at,"
                "detail) VALUES(?,?,?,?,'shift_created',?,?,?)",
                (tenant_id, shift_id, driver_label, driver_key, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise ShiftStorageError('Shift storage unavailable') from None

    def _fetch_shift_locked(self, tenant_id, shift_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + SHIFTS_TABLE +
                " WHERE tenant_id=? AND shift_id=?",
                (tenant_id, shift_id)).fetchone()
        except sqlite3.Error:
            raise ShiftStorageError('Shift storage unavailable') from None

    def create_shift(self, tenant_id, driver_label, *, site_label, role_label,
                     shift_start, shift_end, actor):
        """Create one immutable own-tenant driver shift; reject same-driver overlap."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_label = _clean_driver_label(driver_label)
        site_label = _clean_site_label(site_label)
        role_label = _clean_role_label(role_label)
        shift_start, shift_end = _clean_shift_times(shift_start, shift_end)
        actor = _clean_actor(actor)
        driver_key = driver_label.casefold()
        site_key = site_label.casefold()
        role_key = role_label.casefold()
        hours = _hours(shift_start, shift_end)
        detail = {
            'site_label': site_label,
            'role_label': role_label,
            'shift_start': shift_start,
            'shift_end': shift_end,
            'hours': hours,
        }
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            for _attempt in range(5):
                shift_id = self._new_shift_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    overlap = self._db.execute(
                        "SELECT 1 FROM " + SHIFTS_TABLE +
                        " WHERE tenant_id=? AND driver_key=?"
                        " AND shift_start < ? AND shift_end > ? LIMIT 1",
                        (tenant_id, driver_key, shift_end, shift_start)
                    ).fetchone()
                    if overlap is not None:
                        self._rollback_quietly()
                        raise ShiftOverlapError(
                            "Shift overlaps an existing shift for this driver")
                    self._db.execute(
                        "INSERT INTO " + SHIFTS_TABLE +
                        "(tenant_id,shift_id,driver_label,driver_key,site_label,"
                        "site_key,role_label,role_key,shift_start,shift_end,"
                        "created_at,created_by)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (tenant_id, shift_id, driver_label, driver_key,
                         site_label, site_key, role_label, role_key,
                         shift_start, shift_end, now, actor))
                    self._append_event_locked(
                        tenant_id, shift_id, driver_label, driver_key, actor,
                        now, detail)
                    row = self._fetch_shift_locked(tenant_id, shift_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ShiftStorageError(
                        'Shift storage unavailable') from None
                return self._public_shift(row)
        raise ShiftStorageError('Could not allocate shift id')

    def get_shift(self, tenant_id, shift_id):
        """Return own-tenant public shift metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        shift_id = _clean_shift_id(shift_id)
        with self._lock:
            self._require_open()
            row = self._fetch_shift_locked(tenant_id, shift_id)
            return None if row is None else self._public_shift(row)

    def list_shifts(self, tenant_id, *, driver_label=None, site_label=None,
                    role_label=None, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant shifts ordered (shift_start ASC, shift_id ASC)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if driver_label is not None:
            driver_label = _clean_driver_label(driver_label)
        if site_label is not None:
            site_label = _clean_site_label(site_label)
        if role_label is not None:
            role_label = _clean_role_label(role_label)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if driver_label is not None:
            clauses.append('driver_key=?')
            params.append(driver_label.casefold())
        if site_label is not None:
            clauses.append('site_key=?')
            params.append(site_label.casefold())
        if role_label is not None:
            clauses.append('role_key=?')
            params.append(role_label.casefold())
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + SHIFTS_TABLE +
                    " WHERE " + " AND ".join(clauses) +
                    " ORDER BY shift_start ASC, shift_id ASC",
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise ShiftStorageError('Shift storage unavailable') from None
            items = [self._public_shift(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def overlapping_shifts(self, tenant_id, driver_label, *, shift_start,
                           shift_end):
        """Read-only own-tenant same-driver shifts overlapping candidate range."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_label = _clean_driver_label(driver_label)
        shift_start, shift_end = _clean_shift_times(shift_start, shift_end)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + SHIFTS_TABLE +
                    " WHERE tenant_id=? AND driver_key=?"
                    " AND shift_start < ? AND shift_end > ?"
                    " ORDER BY shift_start ASC, shift_id ASC",
                    (tenant_id, driver_label.casefold(), shift_end,
                     shift_start)).fetchall()
            except sqlite3.Error:
                raise ShiftStorageError('Shift storage unavailable') from None
            items = [self._public_shift(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def calculate_hours(self, tenant_id, *, driver_label=None, site_label=None,
                        role_label=None, range_start=None, range_end=None):
        """Deterministic own-tenant shift hours total, optionally clipped to range."""
        tenant_id = _clean_tenant_id(tenant_id)
        if driver_label is not None:
            driver_label = _clean_driver_label(driver_label)
        if site_label is not None:
            site_label = _clean_site_label(site_label)
        if role_label is not None:
            role_label = _clean_role_label(role_label)
        range_start, range_end = _clean_range(range_start, range_end)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if driver_label is not None:
            clauses.append('driver_key=?')
            params.append(driver_label.casefold())
        if site_label is not None:
            clauses.append('site_key=?')
            params.append(site_label.casefold())
        if role_label is not None:
            clauses.append('role_key=?')
            params.append(role_label.casefold())
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + SHIFTS_TABLE +
                    " WHERE " + " AND ".join(clauses) +
                    " ORDER BY shift_start ASC, shift_id ASC",
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise ShiftStorageError('Shift storage unavailable') from None
            records = [self._public_shift(row) for row in rows]
        items = []
        for record in records:
            start = record['shift_start']
            end = record['shift_end']
            if range_start is not None:
                counted_start = max(start, range_start)
                counted_end = min(end, range_end)
                if counted_end <= counted_start:
                    continue
                counted_hours = _hours(counted_start, counted_end)
            else:
                counted_start = start
                counted_end = end
                counted_hours = record['hours']
            items.append({
                'shift_id': record['shift_id'],
                'driver_label': record['driver_label'],
                'site_label': record['site_label'],
                'role_label': record['role_label'],
                'shift_start': start,
                'shift_end': end,
                'hours': record['hours'],
                'counted_start': counted_start,
                'counted_end': counted_end,
                'counted_hours': counted_hours,
            })
        total_hours = round(sum(item['counted_hours'] for item in items), 6)
        return {
            'tenant_id': tenant_id,
            'driver_label': driver_label,
            'site_label': site_label,
            'role_label': role_label,
            'range_start': range_start,
            'range_end': range_end,
            'shift_count': len(items),
            'total_hours': total_hours,
            'items': items,
        }

    def list_events(self, tenant_id, *, shift_id=None, driver_label=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only shift audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if shift_id is not None:
            shift_id = _clean_shift_id(shift_id)
        if driver_label is not None:
            driver_label = _clean_driver_label(driver_label)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if shift_id is not None:
            clauses.append('shift_id=?')
            params.append(shift_id)
        if driver_label is not None:
            clauses.append('driver_key=?')
            params.append(driver_label.casefold())
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + EVENTS_TABLE +
                    " WHERE " + " AND ".join(clauses) +
                    " ORDER BY event_id ASC LIMIT ? OFFSET ?",
                    tuple(params) + (limit, offset)).fetchall()
            except sqlite3.Error:
                raise ShiftStorageError('Shift storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "PilotShiftRosterRegistry",
    "SHIFTS_TABLE",
    "SHIFT_ID_PATTERN",
    "ShiftConflictError",
    "ShiftOverlapError",
    "ShiftRosterError",
    "ShiftStorageError",
    "ShiftValidationError",
]

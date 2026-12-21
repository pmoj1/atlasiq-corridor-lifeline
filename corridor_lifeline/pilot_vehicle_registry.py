"""Tenant-scoped pilot fuel tanker/vehicle registry backend (A358, stdlib only).

Audit of existing site/delivery code before this module (2026-12-21):
- ``pilot_site_registry.py`` (A346) stores tenant/site metadata
  (name/region/timezone/storage capacity/reserve floor, active/decommissioned
  status and site audit events); it has no fuel tanker/vehicle records,
  registration labels, vehicle capacity litres, compartment counts, home-site
  labels, vehicle active/maintenance/retired lifecycle or vehicle availability
  queries excluding maintenance windows.
- ``pilot_delivery_confirmations.py`` (A347) records one-off expected/confirmed
  delivery litres with variance/timing state; ``pilot_delivery_windows.py``
  (A352) schedules recurring tenant/site delivery windows; neither stores
  vehicles/tankers or checks vehicle availability.
- ``pilot_maintenance_windows.py`` (A340) stores tenant-wide UTC recurring/
  one-off maintenance-operation windows; it has no vehicle registry and this
  module does not reuse or duplicate its schedule store — availability accepts
  caller-supplied maintenance windows only.
- ``fuel_ingestion.py``/``pilot_data.py`` validate reading/delivery fields;
  ``pilot_options.py`` computes runway options; no existing tanker/vehicle
  registry or tanker availability capability was found (grep found no
  vehicle/tanker registry module) and no ``pilot_vehicle_registry.py`` exists.
  A358 therefore adds ONE new standalone stdlib module + NEW tests only,
  importing only existing ``prepare_private_sqlite`` from ``tenant_auth.py``;
  no ``mining_server.py``, site/delivery/maintenance file or other lane file
  is edited.

The registry stores operational vehicle metadata only: tenant-scoped
synthetic registration labels, finite positive capacity litres, integer
compartment counts, home site labels, active/maintenance/retired lifecycle and
append-only structural audit events. No customer names, prices, currency,
billing, ownership documents, driver personal data, secrets or free-text notes
are accepted, stored, generated or echoed. No email, network/provider,
deployment, telematics or external calls occur.

``PilotVehicleRegistry(path, *, now=None, id_generator=None)`` stores records
in a caller-supplied private SQLite file prepared via ``prepare_private_sqlite``
(0600 file / 0700 parent; ``:memory:`` supported; wiring should pass the
existing private ``pilot.sqlite3`` so existing backup/restore snapshots cover
it) with two tables:
- ``pilot_vehicles``: composite key ``(tenant_id, vehicle_id)``, generated
  vehicle id ``veh_`` + 24 hex (optional deterministic ``id_generator`` with
  5-attempt collision retry; same vehicle ids/registrations may exist
  independently in different tenants), bounded registration label pattern
  ``^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`` with a casefolded registration key
  unique per tenant (duplicate own-tenant registration as any case variant
  raises generic ``VehicleConflictError(\"Registration label already exists
  for this tenant\")`` without echoing the label), finite positive
  ``capacity_litres`` (int/float not bool, finite and > 0; derived
  ``litres_per_compartment`` deterministic positive ratio), integer
  ``compartment_count`` from 1 to 1000, clean bounded ``home_site_label``,
  raw lifecycle status in ``active``/``maintenance``/``retired``, created/
  updated timestamps/actors and status-change timestamp/actor. SQLite triggers
  abort DELETE and abort every UPDATE except a real status transition from a
  non-retired status with updated/status-change metadata while all immutable
  registration/capacity/compartment/home-site/created fields stay identical.
- ``pilot_vehicle_events``: append-only chronological audit history (SQLite
  no-update/no-delete triggers) for actions ``vehicle_created`` and
  ``status_changed`` with tenant/vehicle/action/actor/at and safe structural
  JSON detail (capacity/compartment/home-site labels on create, previous/new
  status on change only; no secrets/free-text/content).

Public API:
- ``create_vehicle(tenant_id, registration_label, *, capacity_litres,
  compartment_count, home_site_label, actor)`` validates all inputs, creates
  an ``active`` vehicle record (revision-free immutable metadata) and appends
  a ``vehicle_created`` event atomically; returns the public record with exact
  keys ``vehicle_id``, ``tenant_id``, ``registration_label``,
  ``capacity_litres``, ``compartment_count``, ``litres_per_compartment``,
  ``home_site_label``, ``status``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``status_changed_by``.
- ``set_status(tenant_id, vehicle_id, status, *, actor)`` validates
  ``status`` in ``active``/``maintenance``/``retired`` and transitions an
  own-tenant non-retired vehicle among active/maintenance or to retired,
  recording ``updated_at=now``/``updated_by=actor``/
  ``status_changed_at=now``/``status_changed_by=actor`` and appending
  ``status_changed`` (``previous_status``/``status``) in one transaction;
  setting the same status is an idempotent no-op returning the original record
  with no new event/timestamp churn; a ``retired`` vehicle is terminal
  (``VehicleStateError(\"Retired vehicle cannot change status\")``); missing/
  foreign ids raise generic ``VehicleNotFoundError(\"Vehicle not found\")``
  without echoing ids/tenant/actor; no mutations occur on errors.
- ``get_vehicle(tenant_id, vehicle_id)`` returns own-tenant public metadata or
  ``None`` for missing/foreign ids. ``list_vehicles(tenant_id, *, status=None,
  home_site_label=None, limit=200, offset=0)`` returns own-tenant public
  records ordered by casefolded registration key then vehicle id with optional
  status/home-site filters and bounded pagination.
- ``availability_for_date(tenant_id, on_date, *, maintenance_windows=None)``
  is a deterministic read-only availability query for one UTC calendar date
  (``YYYY-MM-DD`` string or ``datetime.date``; normalized UTC day interval
  ``[day_start, day_end)``). Caller-supplied ``maintenance_windows`` is a
  list/tuple of mappings containing exactly ``vehicle_id``, ``start_at`` and
  ``end_at`` finite numeric timestamps with ``end_at > start_at``; windows
  overlapping the queried UTC day via half-open interval overlap
  (``start_at < day_end and end_at > day_start``; touching endpoints do not
  overlap) exclude matching own-tenant vehicles with reason
  ``maintenance_window``; windows for unknown/foreign vehicle ids are ignored
  without existence leaks. A vehicle is unavailable when its status is
  ``maintenance`` (reason ``maintenance_status``), ``retired`` (reason
  ``retired``) or an active vehicle overlaps a supplied maintenance window
  (reason ``maintenance_window``); otherwise active vehicles are available.
  Result keys are ``tenant_id``, ``date``, ``day_start``, ``day_end``,
  ``checked_at`` (injected clock), ``maintenance_window_count`` (supplied
  valid window count), ``total_count``, ``available_count``,
  ``unavailable_count``, ``available_vehicles``, ``unavailable_vehicles``
  (items ``{'vehicle': public_record, 'reasons': sorted_reason_list}``) and
  ``maintenance_window_vehicle_ids`` (sorted matching own-tenant vehicle ids).
  Availability queries never write events/records or persist caller windows.
- ``list_events(tenant_id, *, vehicle_id=None, limit=200, offset=0)`` returns
  own-tenant chronological append-only audit events with optional vehicle
  filter and bounded pagination; event keys are ``event_id``, ``tenant_id``,
  ``vehicle_id``, ``action``, ``actor``, ``at``, ``detail``.

Strict tenant isolation: every vehicle/event query/mutation and availability
lookup filters by ``tenant_id``; same vehicle names/registrations/ids may
exist independently in different tenants; foreign/missing reads return
``None``/empty/not-found generically; all errors are fixed secret-free
messages that never echo raw input, ids, tenant, actor, labels, capacities,
dates or other caller values; unknown keyword arguments are rejected by
Python signatures and never stored. Injected clock controls created/updated/
status timestamps and availability ``checked_at``; clock/generator/storage
failures fail closed with fixed secret-free errors; files are private
0700/0600 and persist across reopen. Synthetic tests only; **NOT YET READY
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

from .tenant_auth import prepare_private_sqlite

VEHICLES_TABLE = 'pilot_vehicles'
EVENTS_TABLE = 'pilot_vehicle_events'
VEHICLE_ID_PREFIX = 'veh_'
VEHICLE_ID_BYTES = 12
VEHICLE_ID_PATTERN = r'^veh_[0-9a-f]{24}$'
_VEHICLE_ID_RE = re.compile(VEHICLE_ID_PATTERN)
REGISTRATION_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'
_REGISTRATION_RE = re.compile(REGISTRATION_PATTERN)
VEHICLE_STATUSES = ('active', 'maintenance', 'retired')
EVENT_ACTIONS = ('vehicle_created', 'status_changed')
MAX_TENANT_ID_LENGTH = 200
MAX_REGISTRATION_LENGTH = 64
MAX_HOME_SITE_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_COMPARTMENT_COUNT = 1000
MAX_MAINTENANCE_WINDOWS = 5000
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
SECONDS_PER_DAY = 86400.0

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {VEHICLES_TABLE} (
    tenant_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL,
    registration_label TEXT NOT NULL,
    registration_key TEXT NOT NULL,
    capacity_litres REAL NOT NULL CHECK(capacity_litres > 0),
    compartment_count INTEGER NOT NULL CHECK(compartment_count >= 1),
    home_site_label TEXT NOT NULL,
    raw_status TEXT NOT NULL CHECK(raw_status IN (
        'active', 'maintenance', 'retired')),
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at REAL,
    status_changed_by TEXT,
    PRIMARY KEY(tenant_id, vehicle_id),
    UNIQUE(tenant_id, registration_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_vehicles_tenant
    ON {VEHICLES_TABLE}(tenant_id, registration_key, vehicle_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('vehicle_created','status_changed')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_vehicle_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_vehicles_no_delete
    BEFORE DELETE ON {VEHICLES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot vehicle records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_vehicles_status_only
    BEFORE UPDATE ON {VEHICLES_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.vehicle_id = OLD.vehicle_id
        AND NEW.registration_label = OLD.registration_label
        AND NEW.registration_key = OLD.registration_key
        AND NEW.capacity_litres = OLD.capacity_litres
        AND NEW.compartment_count = OLD.compartment_count
        AND NEW.home_site_label = OLD.home_site_label
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.raw_status != OLD.raw_status
        AND OLD.raw_status != 'retired'
        AND NEW.raw_status IN ('active', 'maintenance', 'retired')
        AND NEW.updated_at IS NOT NULL
        AND NEW.updated_by IS NOT NULL
        AND NEW.status_changed_at IS NOT NULL
        AND NEW.status_changed_by IS NOT NULL
    )
    BEGIN SELECT RAISE(ABORT, 'pilot vehicle records are immutable except status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_vehicle_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot vehicle events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_vehicle_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot vehicle events are append-only'); END;
"""


class VehicleRegistryError(ValueError):
    """Safe base error for pilot vehicle registry operations."""


class VehicleValidationError(VehicleRegistryError):
    """Invalid identifier/registration/capacity/compartment/query input."""


class VehicleConflictError(VehicleValidationError):
    """Duplicate own-tenant registration label."""


class VehicleNotFoundError(VehicleRegistryError):
    """Generic own-tenant vehicle-not-found error (foreign and missing alike)."""


class VehicleStateError(VehicleRegistryError):
    """Requested status transition is not allowed for the current state."""


class VehicleStorageError(VehicleRegistryError):
    """Private vehicle storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise VehicleValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise VehicleValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_registration_label(value):
    if (not isinstance(value, str) or len(value) > MAX_REGISTRATION_LENGTH
            or not _REGISTRATION_RE.fullmatch(value)):
        raise VehicleValidationError("registration_label is invalid")
    return value


def _clean_home_site_label(value):
    return _clean_text(value, "home_site_label", MAX_HOME_SITE_LENGTH)


def _clean_vehicle_id(value):
    if not isinstance(value, str) or not _VEHICLE_ID_RE.fullmatch(value):
        raise VehicleValidationError("vehicle_id is invalid")
    return value


def _clean_status(value):
    if not isinstance(value, str) or value not in VEHICLE_STATUSES:
        raise VehicleValidationError(
            "status must be one of: " + ", ".join(VEHICLE_STATUSES))
    return value


def _clean_capacity(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VehicleValidationError(
            "capacity_litres must be a positive finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise VehicleValidationError(
            "capacity_litres must be a positive finite number") from None
    if not math.isfinite(number) or number <= 0:
        raise VehicleValidationError(
            "capacity_litres must be a positive finite number")
    return number


def _clean_compartment_count(value):
    if (type(value) is not int or not 1 <= value <= MAX_COMPARTMENT_COUNT):
        raise VehicleValidationError(
            "compartment_count must be an integer from 1 to %d"
            % MAX_COMPARTMENT_COUNT)
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise VehicleValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise VehicleValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _clean_date(on_date):
    if isinstance(on_date, datetime):
        raise VehicleValidationError("date must be a valid YYYY-MM-DD date")
    if isinstance(on_date, date):
        parsed = on_date
    elif (isinstance(on_date, str) and len(on_date) == 10):
        try:
            parsed = datetime.strptime(on_date, "%Y-%m-%d").date()
        except ValueError:
            raise VehicleValidationError(
                "date must be a valid YYYY-MM-DD date") from None
        if parsed.isoformat() != on_date:
            raise VehicleValidationError(
                "date must be a valid YYYY-MM-DD date")
    else:
        raise VehicleValidationError("date must be a valid YYYY-MM-DD date")
    normalized = parsed.isoformat()
    day_start = datetime(parsed.year, parsed.month, parsed.day,
                         tzinfo=timezone.utc).timestamp()
    return normalized, day_start, day_start + SECONDS_PER_DAY


def _clean_window_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VehicleValidationError(
            "maintenance window " + label + " must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise VehicleValidationError(
            "maintenance window " + label + " must be a finite number") from None
    if not math.isfinite(number):
        raise VehicleValidationError(
            "maintenance window " + label + " must be a finite number")
    return number


def _clean_maintenance_windows(windows):
    if windows is None:
        return []
    if not isinstance(windows, (list, tuple)):
        raise VehicleValidationError(
            "maintenance_windows must be a list of window objects")
    if len(windows) > MAX_MAINTENANCE_WINDOWS:
        raise VehicleValidationError(
            "maintenance_windows contains too many entries")
    cleaned = []
    for entry in windows:
        if (not isinstance(entry, Mapping)
                or set(entry.keys()) != {'vehicle_id', 'start_at', 'end_at'}):
            raise VehicleValidationError(
                "maintenance window entries must contain only vehicle_id, "
                "start_at and end_at")
        vehicle_id = _clean_vehicle_id(entry['vehicle_id'])
        start_at = _clean_window_number(entry['start_at'], 'start_at')
        end_at = _clean_window_number(entry['end_at'], 'end_at')
        if end_at <= start_at:
            raise VehicleValidationError(
                "maintenance window end_at must be after start_at")
        cleaned.append((vehicle_id, start_at, end_at))
    return cleaned


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VehicleRegistryError("Vehicle clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise VehicleRegistryError("Vehicle clock is invalid") from None
    if not math.isfinite(number):
        raise VehicleRegistryError("Vehicle clock is invalid")
    return number


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotVehicleRegistry:
    """Private SQLite-backed tenant-scoped fuel tanker/vehicle registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise VehicleValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise VehicleValidationError('id_generator must be callable')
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
            raise VehicleStorageError(
                'Vehicle storage unavailable') from None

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
            raise VehicleStorageError('Vehicle storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise VehicleRegistryError(
                "Vehicle clock is invalid") from None
        return _coerce_clock(value)

    def _new_vehicle_id(self):
        if self._id_generator is None:
            return VEHICLE_ID_PREFIX + secrets.token_hex(VEHICLE_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise VehicleRegistryError(
                "Vehicle id generator is invalid") from None
        if not isinstance(value, str) or not _VEHICLE_ID_RE.fullmatch(value):
            raise VehicleRegistryError(
                "Vehicle id generator is invalid")
        return value

    @staticmethod
    def _public_vehicle(row):
        try:
            capacity = float(row['capacity_litres'])
            compartments = int(row['compartment_count'])
            status = row['raw_status']
            if (not math.isfinite(capacity) or capacity <= 0
                    or compartments < 1 or status not in VEHICLE_STATUSES):
                raise ValueError
        except (TypeError, ValueError):
            raise VehicleStorageError(
                'Vehicle storage unavailable') from None
        return {
            'vehicle_id': row['vehicle_id'],
            'tenant_id': row['tenant_id'],
            'registration_label': row['registration_label'],
            'capacity_litres': capacity,
            'compartment_count': compartments,
            'litres_per_compartment': capacity / compartments,
            'home_site_label': row['home_site_label'],
            'status': status,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'status_changed_by': row['status_changed_by'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise VehicleStorageError(
                'Vehicle storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'vehicle_id': row['vehicle_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, vehicle_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                "INSERT INTO " + EVENTS_TABLE +
                "(tenant_id,vehicle_id,action,actor,at,detail)"
                " VALUES(?,?,?,?,?,?)",
                (tenant_id, vehicle_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise VehicleStorageError(
                'Vehicle storage unavailable') from None

    def _fetch_vehicle_locked(self, tenant_id, vehicle_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + VEHICLES_TABLE +
                " WHERE tenant_id=? AND vehicle_id=?",
                (tenant_id, vehicle_id)).fetchone()
        except sqlite3.Error:
            raise VehicleStorageError(
                'Vehicle storage unavailable') from None

    def create_vehicle(self, tenant_id, registration_label, *,
                       capacity_litres, compartment_count, home_site_label,
                       actor):
        """Create one own-tenant active fuel tanker record."""
        tenant_id = _clean_tenant_id(tenant_id)
        registration_label = _clean_registration_label(registration_label)
        capacity = _clean_capacity(capacity_litres)
        compartments = _clean_compartment_count(compartment_count)
        home_site = _clean_home_site_label(home_site_label)
        actor = _clean_actor(actor)
        registration_key = registration_label.casefold()
        created_detail = {
            'capacity_litres': capacity,
            'compartment_count': compartments,
            'home_site_label': home_site,
        }
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                existing = self._db.execute(
                    "SELECT 1 FROM " + VEHICLES_TABLE +
                    " WHERE tenant_id=? AND registration_key=?",
                    (tenant_id, registration_key)).fetchone()
            except sqlite3.Error:
                raise VehicleStorageError(
                    'Vehicle storage unavailable') from None
            if existing is not None:
                raise VehicleConflictError(
                    "Registration label already exists for this tenant")
            for _attempt in range(5):
                vehicle_id = self._new_vehicle_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + VEHICLES_TABLE +
                        "(tenant_id,vehicle_id,registration_label,"
                        "registration_key,capacity_litres,compartment_count,"
                        "home_site_label,raw_status,created_at,created_by,"
                        "updated_at,updated_by,status_changed_at,"
                        "status_changed_by)"
                        " VALUES(?,?,?,?,?,?,?,'active',?,?,?,?,NULL,NULL)",
                        (tenant_id, vehicle_id, registration_label,
                         registration_key, capacity, compartments, home_site,
                         now, actor, now, actor))
                    self._append_event_locked(
                        tenant_id, vehicle_id, "vehicle_created", actor, now,
                        created_detail)
                    row = self._fetch_vehicle_locked(tenant_id, vehicle_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    try:
                        duplicate = self._db.execute(
                            "SELECT 1 FROM " + VEHICLES_TABLE +
                            " WHERE tenant_id=? AND registration_key=?",
                            (tenant_id, registration_key)).fetchone()
                    except sqlite3.Error:
                        duplicate = None
                    if duplicate is not None:
                        raise VehicleConflictError(
                            "Registration label already exists for this "
                            "tenant") from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise VehicleStorageError(
                        'Vehicle storage unavailable') from None
                return self._public_vehicle(row)
        raise VehicleStorageError('Could not allocate vehicle id')

    def get_vehicle(self, tenant_id, vehicle_id):
        """Return own-tenant public vehicle metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        vehicle_id = _clean_vehicle_id(vehicle_id)
        with self._lock:
            self._require_open()
            row = self._fetch_vehicle_locked(tenant_id, vehicle_id)
            return None if row is None else self._public_vehicle(row)

    def list_vehicles(self, tenant_id, *, status=None, home_site_label=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant vehicles ordered by casefolded registration/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        if home_site_label is not None:
            home_site_label = _clean_home_site_label(home_site_label)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + VEHICLES_TABLE +
                    " WHERE tenant_id=?"
                    " ORDER BY registration_key ASC, vehicle_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise VehicleStorageError(
                    'Vehicle storage unavailable') from None
            items = [self._public_vehicle(row) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            if home_site_label is not None:
                items = [item for item in items
                         if item['home_site_label'] == home_site_label]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def set_status(self, tenant_id, vehicle_id, status, *, actor):
        """Transition own-tenant non-retired vehicle status; same status no-op."""
        tenant_id = _clean_tenant_id(tenant_id)
        vehicle_id = _clean_vehicle_id(vehicle_id)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_vehicle_locked(tenant_id, vehicle_id)
            if row is None:
                raise VehicleNotFoundError("Vehicle not found")
            current_status = row['raw_status']
            if current_status not in VEHICLE_STATUSES:
                raise VehicleStorageError('Vehicle storage unavailable')
            if status == current_status:
                return self._public_vehicle(row)
            if current_status == 'retired':
                raise VehicleStateError(
                    "Retired vehicle cannot change status")
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + VEHICLES_TABLE +
                    " SET raw_status=?, updated_at=?, updated_by=?,"
                    " status_changed_at=?, status_changed_by=?"
                    " WHERE tenant_id=? AND vehicle_id=? AND raw_status=?",
                    (status, now, actor, now, actor, tenant_id, vehicle_id,
                     current_status))
                self._append_event_locked(
                    tenant_id, vehicle_id, "status_changed", actor, now,
                    {'previous_status': current_status, 'status': status})
                updated = self._fetch_vehicle_locked(tenant_id, vehicle_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise VehicleStorageError(
                    'Vehicle storage unavailable') from None
            return self._public_vehicle(updated)

    def availability_for_date(self, tenant_id, on_date, *,
                              maintenance_windows=None):
        """Read-only own-tenant vehicle availability for one UTC calendar date."""
        tenant_id = _clean_tenant_id(tenant_id)
        date_label, day_start, day_end = _clean_date(on_date)
        windows = _clean_maintenance_windows(maintenance_windows)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + VEHICLES_TABLE +
                    " WHERE tenant_id=?"
                    " ORDER BY registration_key ASC, vehicle_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise VehicleStorageError(
                    'Vehicle storage unavailable') from None
            records = [self._public_vehicle(row) for row in rows]
        own_ids = {record['vehicle_id'] for record in records}
        windows_by_vehicle = {}
        for window_vehicle_id, start_at, end_at in windows:
            if window_vehicle_id not in own_ids:
                continue
            if start_at < day_end and end_at > day_start:
                windows_by_vehicle.setdefault(window_vehicle_id, []).append(
                    (start_at, end_at))
        available = []
        unavailable = []
        for record in records:
            vehicle_id = record['vehicle_id']
            overlap = vehicle_id in windows_by_vehicle
            reasons = []
            if record['status'] == 'maintenance':
                reasons.append('maintenance_status')
            elif record['status'] == 'retired':
                reasons.append('retired')
            if overlap:
                reasons.append('maintenance_window')
            if reasons:
                unavailable.append({
                    'vehicle': record,
                    'reasons': sorted(reasons),
                })
            else:
                available.append(record)
        return {
            'tenant_id': tenant_id,
            'date': date_label,
            'day_start': day_start,
            'day_end': day_end,
            'checked_at': now,
            'maintenance_window_count': len(windows),
            'total_count': len(records),
            'available_count': len(available),
            'unavailable_count': len(unavailable),
            'available_vehicles': available,
            'unavailable_vehicles': unavailable,
            'maintenance_window_vehicle_ids': sorted(windows_by_vehicle),
        }

    def list_events(self, tenant_id, *, vehicle_id=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if vehicle_id is not None:
            vehicle_id = _clean_vehicle_id(vehicle_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if vehicle_id is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? ORDER BY event_id ASC"
                        " LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? AND vehicle_id=?"
                        " ORDER BY event_id ASC LIMIT ? OFFSET ?",
                        (tenant_id, vehicle_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise VehicleStorageError(
                    'Vehicle storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "MAX_COMPARTMENT_COUNT",
    "MAX_MAINTENANCE_WINDOWS",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "PilotVehicleRegistry",
    "REGISTRATION_PATTERN",
    "VEHICLES_TABLE",
    "VEHICLE_ID_PATTERN",
    "VEHICLE_STATUSES",
    "VehicleConflictError",
    "VehicleNotFoundError",
    "VehicleRegistryError",
    "VehicleStateError",
    "VehicleStorageError",
    "VehicleValidationError",
]

"""Tenant-scoped pilot driver/operator registry backend (A363, stdlib only).

Audit of existing vehicle/site/access-review code before this module
(2026-12-21):
- ``pilot_vehicle_registry.py`` (A358) stores tenant-scoped fuel tanker
  records (registration label, capacity litres, compartment count, home-site
  label, active/maintenance/retired lifecycle, availability windows); it has
  no driver/operator records, synthetic name labels, licence labels/classes,
  licence expiry dates or expiry-warning queries.
- ``pilot_site_registry.py`` (A346) stores tenant/site metadata (name/region/
  timezone/capacity/reserve floor, active/decommissioned lifecycle, site audit
  events) with no drivers, licences or expiry warnings.
- ``pilot_access_reviews.py`` (A348) manages periodic access-review campaigns
  over reviewer-assigned user/role snapshots with approve/revoke decisions,
  overdue detection and completion summaries; it is not a driver/operator or
  licence-expiry registry.
- Repo-wide grep found no driver/operator registry or licence-expiry warning
  capability and no ``pilot_driver_registry.py``. A363 therefore composes a
  NEW standalone stdlib module + NEW tests only, importing only existing
  ``prepare_private_sqlite`` from ``tenant_auth.py`` and duplicating no
  vehicle/site/access-review logic; no ``mining_server.py``, vehicle/site/
  access-review file or other lane file is edited.

The registry stores synthetic operational driver metadata only: synthetic
name/licence/class/home-site labels, licence expiry dates, active/suspended/
inactive status and append-only structural audit events. No real personal
information (emails, phone numbers, addresses, dates of birth, photos, actual
licence numbers), customer names, prices, currency, billing, secrets or
free-text notes are accepted, stored, generated, logged or echoed. No email,
network/provider, deployment, verification/registry-enquiry, signing or
external calls occur; callers supply synthetic labels and dates.

``PilotDriverRegistry(path, *, now=None, id_generator=None)`` stores records
in a caller-supplied private SQLite file prepared via ``prepare_private_sqlite``
(0600 file / 0700 parent; ``:memory:`` supported; wiring should pass the
existing private ``pilot.sqlite3`` so existing backup/restore snapshots cover
it) with two tables:
- ``pilot_drivers``: composite key ``(tenant_id, driver_id)``, generated
  driver id ``drv_`` + 24 hex (optional deterministic ``id_generator`` with
  5-attempt collision retry; same driver ids/licence labels may exist
  independently in different tenants), bounded clean ``name_label`` (<=160),
  bounded clean ``licence_label`` (<=64) with a casefolded ``licence_key``
  unique per tenant (duplicate own-tenant licence label in any case variant
  raises generic ``DriverConflictError(\"Licence label already exists for this
  tenant\")`` without echoing the label), bounded clean ``licence_class_label``
  (<=64), canonical ``licence_expiry_date`` UTC calendar date string
  ``YYYY-MM-DD`` (real calendar date; any date accepted at write time so
  already-expired/upcoming dates can be represented), bounded clean
  ``home_site_label`` (<=128), raw status in ``active``/``suspended``/
  ``inactive``, created/updated timestamps/actors and status-change timestamp/
  actor. SQLite triggers abort DELETE and abort every UPDATE except a real
  status transition with updated/status-change metadata while immutable
  name/licence/class/expiry/home-site/created fields stay identical.
- ``pilot_driver_events``: append-only chronological audit history (SQLite
  no-update/no-delete triggers) for actions ``driver_created`` and
  ``status_changed`` with tenant/driver/action/actor/at and safe structural
  JSON detail (licence class/expiry date/home-site label on create, previous/
  new status on change only; no real-person fields, secrets or free text).

Public API:
- ``create_driver(tenant_id, name_label, *, licence_label,
  licence_class_label, licence_expiry_date, home_site_label, actor)``
  validates all inputs (clean secret-free labels, real ``YYYY-MM-DD`` string
  or ``datetime.date`` expiry date excluding ``datetime``, clean actor),
  creates an ``active`` driver record and appends ``driver_created``
  atomically; public record exact keys are ``driver_id``, ``tenant_id``,
  ``name_label``, ``licence_label``, ``licence_class_label``,
  ``licence_expiry_date``, ``home_site_label``, ``status``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``status_changed_by``.
- ``set_status(tenant_id, driver_id, status, *, actor)`` validates ``status``
  in ``active``/``suspended``/``inactive`` and transitions an own-tenant
  driver to a different status, recording ``updated_at=now``/
  ``updated_by=actor``/``status_changed_at=now``/``status_changed_by=actor``
  and appending ``status_changed`` (``previous_status``/``status``) in one
  transaction; setting the same status is an idempotent no-op returning the
  original record with no new event/timestamp churn; missing/foreign ids raise
  generic ``DriverNotFoundError(\"Driver not found\")`` without echoing ids/
  tenant/actor; no mutations occur on errors.
- ``get_driver(tenant_id, driver_id)`` returns own-tenant public metadata or
  ``None`` for missing/foreign ids. ``list_drivers(tenant_id, *, status=None,
  home_site_label=None, licence_class_label=None, limit=200, offset=0)``
  returns own-tenant public records ordered by casefolded name label then
  driver id with optional status/home-site/licence-class filters and bounded
  pagination.
- ``expiry_warnings(tenant_id, *, warning_days=30,
  include_non_active=False, limit=200, offset=0)`` is a deterministic
  read-only licence-expiry warning query using the injected clock's UTC
  calendar date (``as_of_date``): ``warning_days`` is a non-negative whole
  number 0..3650, ``horizon_date = as_of_date + warning_days`` and
  ``include_non_active`` is a strict boolean selecting whether suspended/
  inactive drivers are considered (default only ``active`` drivers are
  considered). A considered driver whose ``licence_expiry_date <=
  horizon_date`` appears in ``items`` (including already-expired dates) with
  warning item keys ``driver`` (public record), ``days_until_expiry``
  (``expiry_date - as_of_date`` in days; negative when expired, 0 on expiry
  day), ``is_expired`` (True only when days_until_expiry < 0) and ``warning``
  (``expired`` or ``expiring_soon``). Items are ordered
  ``(licence_expiry_date ASC, licence_key ASC, driver_id ASC)``. Result exact
  keys are ``tenant_id``, ``as_of_date``, ``horizon_date``, ``warning_days``,
  ``checked_at`` (injected clock), ``include_non_active``,
  ``considered_count`` (in-scope drivers before expiry filter),
  ``total_warnings`` (all matched before pagination), ``expired_count``,
  ``expiring_soon_count``, ``items`` (bounded page), ``count`` (page length).
  Warning queries never mutate records/events or persist warnings.
- ``list_events(tenant_id, *, driver_id=None, limit=200, offset=0)`` returns
  own-tenant chronological append-only audit events with optional driver
  filter and bounded pagination; event keys are ``event_id``, ``tenant_id``,
  ``driver_id``, ``action``, ``actor``, ``at``, ``detail``.

Strict tenant isolation: every driver/event query/mutation and expiry-warning
lookup filters by ``tenant_id``; same name/licence labels and generated driver
ids may exist independently in different tenants; foreign/missing reads
return ``None``/empty/not-found generically; all errors are fixed secret-free
messages that never echo raw input, ids, tenant, actor, labels, expiry dates
or other caller values; unknown keyword arguments are rejected by Python
signatures and never stored. Injected clock controls created/updated/status
timestamps and expiry-warning ``as_of_date``/``checked_at``; clock/generator/
storage failures fail closed with fixed secret-free errors; files are private
0700/0600 and persist across reopen. Synthetic tests only; **NOT YET READY
FOR PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

DRIVERS_TABLE = 'pilot_drivers'
EVENTS_TABLE = 'pilot_driver_events'
DRIVER_ID_PREFIX = 'drv_'
DRIVER_ID_BYTES = 12
DRIVER_ID_PATTERN = r'^drv_[0-9a-f]{24}$'
_DRIVER_ID_RE = re.compile(DRIVER_ID_PATTERN)
DRIVER_STATUSES = ('active', 'suspended', 'inactive')
EVENT_ACTIONS = ('driver_created', 'status_changed')
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_LABEL_LENGTH = 160
MAX_LICENCE_LABEL_LENGTH = 64
MAX_LICENCE_CLASS_LENGTH = 64
MAX_HOME_SITE_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_WARNING_DAYS = 3650
DEFAULT_WARNING_DAYS = 30
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {DRIVERS_TABLE} (
    tenant_id TEXT NOT NULL,
    driver_id TEXT NOT NULL,
    name_label TEXT NOT NULL,
    name_key TEXT NOT NULL,
    licence_label TEXT NOT NULL,
    licence_key TEXT NOT NULL,
    licence_class_label TEXT NOT NULL,
    licence_expiry_date TEXT NOT NULL,
    home_site_label TEXT NOT NULL,
    raw_status TEXT NOT NULL CHECK(raw_status IN (
        'active', 'suspended', 'inactive')),
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at REAL,
    status_changed_by TEXT,
    PRIMARY KEY(tenant_id, driver_id),
    UNIQUE(tenant_id, licence_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_drivers_tenant
    ON {DRIVERS_TABLE}(tenant_id, name_key, driver_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    driver_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('driver_created','status_changed')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_driver_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_drivers_no_delete
    BEFORE DELETE ON {DRIVERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot driver records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_drivers_status_only
    BEFORE UPDATE ON {DRIVERS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.driver_id = OLD.driver_id
        AND NEW.name_label = OLD.name_label
        AND NEW.name_key = OLD.name_key
        AND NEW.licence_label = OLD.licence_label
        AND NEW.licence_key = OLD.licence_key
        AND NEW.licence_class_label = OLD.licence_class_label
        AND NEW.licence_expiry_date = OLD.licence_expiry_date
        AND NEW.home_site_label = OLD.home_site_label
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.raw_status != OLD.raw_status
        AND NEW.raw_status IN ('active', 'suspended', 'inactive')
        AND NEW.updated_at IS NOT NULL
        AND NEW.updated_by IS NOT NULL
        AND NEW.status_changed_at IS NOT NULL
        AND NEW.status_changed_by IS NOT NULL
    )
    BEGIN SELECT RAISE(ABORT, 'pilot driver records are immutable except status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_driver_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot driver events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_driver_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot driver events are append-only'); END;
"""


class DriverRegistryError(ValueError):
    """Safe base error for pilot driver registry operations."""


class DriverValidationError(DriverRegistryError):
    """Invalid identifier/label/date/status/query input (no raw echo)."""


class DriverConflictError(DriverValidationError):
    """Duplicate own-tenant licence label."""


class DriverNotFoundError(DriverRegistryError):
    """Generic own-tenant driver-not-found error (foreign and missing alike)."""


class DriverStorageError(DriverRegistryError):
    """Private driver storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise DriverValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise DriverValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_name_label(value):
    return _clean_text(value, "name_label", MAX_NAME_LABEL_LENGTH)


def _clean_licence_label(value):
    return _clean_text(value, "licence_label", MAX_LICENCE_LABEL_LENGTH)


def _clean_licence_class_label(value):
    return _clean_text(value, "licence_class_label", MAX_LICENCE_CLASS_LENGTH)


def _clean_home_site_label(value):
    return _clean_text(value, "home_site_label", MAX_HOME_SITE_LENGTH)


def _clean_driver_id(value):
    if not isinstance(value, str) or not _DRIVER_ID_RE.fullmatch(value):
        raise DriverValidationError("driver_id is invalid")
    return value


def _clean_status(value):
    if not isinstance(value, str) or value not in DRIVER_STATUSES:
        raise DriverValidationError(
            "status must be one of: " + ", ".join(DRIVER_STATUSES))
    return value


def _clean_expiry_date(value):
    if isinstance(value, datetime):
        raise DriverValidationError(
            "licence_expiry_date must be a valid YYYY-MM-DD date")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and len(value) == 10:
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise DriverValidationError(
                "licence_expiry_date must be a valid YYYY-MM-DD date") from None
        if parsed.isoformat() == value:
            return value
    raise DriverValidationError(
        "licence_expiry_date must be a valid YYYY-MM-DD date")


def _clean_warning_days(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_DAYS:
        raise DriverValidationError(
            "warning_days must be an integer from 0 to %d" % MAX_WARNING_DAYS)
    return value


def _clean_bool(value, label):
    if type(value) is not bool:
        raise DriverValidationError(label + " must be a boolean")
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise DriverValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise DriverValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DriverRegistryError("Driver clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise DriverRegistryError("Driver clock is invalid") from None
    if not math.isfinite(number):
        raise DriverRegistryError("Driver clock is invalid")
    return number


def _utc_date(now):
    try:
        return datetime.fromtimestamp(now, tz=timezone.utc).date()
    except (OverflowError, OSError, ValueError):
        raise DriverRegistryError("Driver clock is invalid") from None


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotDriverRegistry:
    """Private SQLite-backed tenant-scoped driver/operator registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise DriverValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise DriverValidationError('id_generator must be callable')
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
            raise DriverStorageError('Driver storage unavailable') from None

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
            raise DriverStorageError('Driver storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise DriverRegistryError("Driver clock is invalid") from None
        return _coerce_clock(value)

    def _new_driver_id(self):
        if self._id_generator is None:
            return DRIVER_ID_PREFIX + secrets.token_hex(DRIVER_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise DriverRegistryError(
                "Driver id generator is invalid") from None
        if not isinstance(value, str) or not _DRIVER_ID_RE.fullmatch(value):
            raise DriverRegistryError(
                "Driver id generator is invalid")
        return value

    @staticmethod
    def _public_driver(row):
        status = row['raw_status']
        if status not in DRIVER_STATUSES:
            raise DriverStorageError('Driver storage unavailable')
        return {
            'driver_id': row['driver_id'],
            'tenant_id': row['tenant_id'],
            'name_label': row['name_label'],
            'licence_label': row['licence_label'],
            'licence_class_label': row['licence_class_label'],
            'licence_expiry_date': row['licence_expiry_date'],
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
            raise DriverStorageError('Driver storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'driver_id': row['driver_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, driver_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                "INSERT INTO " + EVENTS_TABLE +
                "(tenant_id,driver_id,action,actor,at,detail)"
                " VALUES(?,?,?,?,?,?)",
                (tenant_id, driver_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise DriverStorageError('Driver storage unavailable') from None

    def _fetch_driver_locked(self, tenant_id, driver_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + DRIVERS_TABLE +
                " WHERE tenant_id=? AND driver_id=?",
                (tenant_id, driver_id)).fetchone()
        except sqlite3.Error:
            raise DriverStorageError('Driver storage unavailable') from None

    def create_driver(self, tenant_id, name_label, *, licence_label,
                      licence_class_label, licence_expiry_date,
                      home_site_label, actor):
        """Create one own-tenant active synthetic driver/operator record."""
        tenant_id = _clean_tenant_id(tenant_id)
        name_label = _clean_name_label(name_label)
        licence_label = _clean_licence_label(licence_label)
        licence_class_label = _clean_licence_class_label(licence_class_label)
        expiry_date = _clean_expiry_date(licence_expiry_date)
        home_site = _clean_home_site_label(home_site_label)
        actor = _clean_actor(actor)
        name_key = name_label.casefold()
        licence_key = licence_label.casefold()
        created_detail = {
            'licence_class_label': licence_class_label,
            'licence_expiry_date': expiry_date,
            'home_site_label': home_site,
        }
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                existing = self._db.execute(
                    "SELECT 1 FROM " + DRIVERS_TABLE +
                    " WHERE tenant_id=? AND licence_key=?",
                    (tenant_id, licence_key)).fetchone()
            except sqlite3.Error:
                raise DriverStorageError('Driver storage unavailable') from None
            if existing is not None:
                raise DriverConflictError(
                    "Licence label already exists for this tenant")
            for _attempt in range(5):
                driver_id = self._new_driver_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + DRIVERS_TABLE +
                        "(tenant_id,driver_id,name_label,name_key,"
                        "licence_label,licence_key,licence_class_label,"
                        "licence_expiry_date,home_site_label,raw_status,"
                        "created_at,created_by,updated_at,updated_by,"
                        "status_changed_at,status_changed_by)"
                        " VALUES(?,?,?,?,?,?,?,?,?,'active',?,?,?,?,NULL,NULL)",
                        (tenant_id, driver_id, name_label, name_key,
                         licence_label, licence_key, licence_class_label,
                         expiry_date, home_site, now, actor, now, actor))
                    self._append_event_locked(
                        tenant_id, driver_id, "driver_created", actor, now,
                        created_detail)
                    row = self._fetch_driver_locked(tenant_id, driver_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    try:
                        duplicate = self._db.execute(
                            "SELECT 1 FROM " + DRIVERS_TABLE +
                            " WHERE tenant_id=? AND licence_key=?",
                            (tenant_id, licence_key)).fetchone()
                    except sqlite3.Error:
                        duplicate = None
                    if duplicate is not None:
                        raise DriverConflictError(
                            "Licence label already exists for this tenant"
                        ) from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise DriverStorageError(
                        'Driver storage unavailable') from None
                return self._public_driver(row)
        raise DriverStorageError('Could not allocate driver id')

    def get_driver(self, tenant_id, driver_id):
        """Return own-tenant public driver metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_id = _clean_driver_id(driver_id)
        with self._lock:
            self._require_open()
            row = self._fetch_driver_locked(tenant_id, driver_id)
            return None if row is None else self._public_driver(row)

    def list_drivers(self, tenant_id, *, status=None, home_site_label=None,
                     licence_class_label=None, limit=DEFAULT_QUERY_LIMIT,
                     offset=0):
        """List own-tenant drivers ordered by casefolded name label/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        if home_site_label is not None:
            home_site_label = _clean_home_site_label(home_site_label)
        if licence_class_label is not None:
            licence_class_label = _clean_licence_class_label(
                licence_class_label)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + DRIVERS_TABLE +
                    " WHERE tenant_id=? ORDER BY name_key ASC, driver_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise DriverStorageError('Driver storage unavailable') from None
            items = [self._public_driver(row) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            if home_site_label is not None:
                items = [item for item in items
                         if item['home_site_label'] == home_site_label]
            if licence_class_label is not None:
                items = [item for item in items
                         if item['licence_class_label'] == licence_class_label]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def set_status(self, tenant_id, driver_id, status, *, actor):
        """Transition own-tenant driver status; same status is an idempotent no-op."""
        tenant_id = _clean_tenant_id(tenant_id)
        driver_id = _clean_driver_id(driver_id)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_driver_locked(tenant_id, driver_id)
            if row is None:
                raise DriverNotFoundError("Driver not found")
            current_status = row['raw_status']
            if current_status not in DRIVER_STATUSES:
                raise DriverStorageError('Driver storage unavailable')
            if status == current_status:
                return self._public_driver(row)
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + DRIVERS_TABLE +
                    " SET raw_status=?, updated_at=?, updated_by=?,"
                    " status_changed_at=?, status_changed_by=?"
                    " WHERE tenant_id=? AND driver_id=? AND raw_status=?",
                    (status, now, actor, now, actor, tenant_id, driver_id,
                     current_status))
                self._append_event_locked(
                    tenant_id, driver_id, "status_changed", actor, now,
                    {'previous_status': current_status, 'status': status})
                updated = self._fetch_driver_locked(tenant_id, driver_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise DriverStorageError(
                    'Driver storage unavailable') from None
            return self._public_driver(updated)

    def expiry_warnings(self, tenant_id, *, warning_days=DEFAULT_WARNING_DAYS,
                        include_non_active=False, limit=DEFAULT_QUERY_LIMIT,
                        offset=0):
        """Read-only own-tenant licence-expiry warnings at injected clock date."""
        tenant_id = _clean_tenant_id(tenant_id)
        warning_days = _clean_warning_days(warning_days)
        include_non_active = _clean_bool(
            include_non_active, 'include_non_active')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            today = _utc_date(now)
            horizon = today + timedelta(days=warning_days)
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + DRIVERS_TABLE +
                    " WHERE tenant_id=? ORDER BY name_key ASC, driver_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise DriverStorageError('Driver storage unavailable') from None
            records = [self._public_driver(row) for row in rows]
        considered = []
        for record in records:
            if not include_non_active and record['status'] != 'active':
                continue
            considered.append(record)
        matches = []
        for record in considered:
            expiry = date.fromisoformat(record['licence_expiry_date'])
            days = (expiry - today).days
            if days <= warning_days:
                is_expired = days < 0
                matches.append((
                    record['licence_expiry_date'],
                    record['licence_label'].casefold(),
                    record['driver_id'],
                    {
                        'driver': record,
                        'days_until_expiry': days,
                        'is_expired': is_expired,
                        'warning': 'expired' if is_expired
                        else 'expiring_soon',
                    },
                ))
        matches.sort(key=lambda item: (item[0], item[1], item[2]))
        warnings = [item[3] for item in matches]
        expired_count = sum(1 for item in warnings if item['is_expired'])
        expiring_count = len(warnings) - expired_count
        page = warnings[offset:offset + limit]
        return {
            'tenant_id': tenant_id,
            'as_of_date': today.isoformat(),
            'horizon_date': horizon.isoformat(),
            'warning_days': warning_days,
            'checked_at': now,
            'include_non_active': include_non_active,
            'considered_count': len(considered),
            'total_warnings': len(warnings),
            'expired_count': expired_count,
            'expiring_soon_count': expiring_count,
            'items': page,
            'count': len(page),
        }

    def list_events(self, tenant_id, *, driver_id=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if driver_id is not None:
            driver_id = _clean_driver_id(driver_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if driver_id is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? ORDER BY event_id ASC"
                        " LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? AND driver_id=?"
                        " ORDER BY event_id ASC LIMIT ? OFFSET ?",
                        (tenant_id, driver_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise DriverStorageError('Driver storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "DEFAULT_WARNING_DAYS",
    "DRIVERS_TABLE",
    "DRIVER_ID_PATTERN",
    "DRIVER_STATUSES",
    "DriverConflictError",
    "DriverNotFoundError",
    "DriverRegistryError",
    "DriverStorageError",
    "DriverValidationError",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_WARNING_DAYS",
    "PilotDriverRegistry",
]

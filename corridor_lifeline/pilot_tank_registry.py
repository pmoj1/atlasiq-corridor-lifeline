"""Tenant-scoped pilot storage tank registry backend (A365, stdlib only).

Audit of existing site/fuel/threshold code before this module (2026-12-21):
- ``pilot_site_registry.py`` (A346) stores tenant-scoped *site* metadata
  (site name, region allowlist, IANA timezone, a site-level storage tank
  capacity/reserve floor, active/decommissioned lifecycle and events). It has
  no individual storage-tank records, tank labels, fuel-grade allowlist,
  caller-supplied tank current level, ullage/percent-full calculations,
  maintenance lifecycle or low-level tank query.
- ``pilot_fuel_thresholds.py`` (A345) stores tenant/site hours-to-reserve
  warning/critical alert rules with hysteresis, cooldown, escalation and
  evaluation history; it has no litres tank inventory/capacity/current-level
  records, ullage, percent-full or low-level threshold query. This module does
  not duplicate or modify rule evaluation/alerting.
- ``pilot_data_quality.py`` (A319) read-only evaluates reading snapshots for
  completeness/freshness/range/anomaly, and ``fuel_ingestion.py`` validates
  single reading/CSV fuel fields; neither stores a tank registry or caller-
  supplied tank current level/status lifecycle. ``pilot_stocktake.py`` (A361)
  stores recorded-vs-physical stocktake reconciliation sessions with approval;
  it does not store tank metadata, capacity/current-level invariants, ullage or
  percent-full. ``pilot_supplier_registry.py`` (A351) is a supplier directory
  with site storage-capacity policy metadata, not a tank inventory; tanker/
  vehicle modules are vehicles, not fixed storage tanks. No existing storage
  tank registry capability was found, so this new standalone module + tests
  add it without editing any existing file, HTTP, CLI or frontend code.

Contract summary:
- ``PilotTankRegistry(path, *, allowed_fuel_grades=None, now=None,
  id_generator=None)`` (alias ``PilotTankStore``) uses private SQLite tables
  ``pilot_tank_registry_tanks`` and append-only
  ``pilot_tank_registry_events`` via ``prepare_private_sqlite`` (0600 file,
  ``:memory:`` supported, context manager/idempotent close). Tank ids are
  generated ``tnk_<24 lowercase hex>`` by default or via injectable
  ``id_generator(prefix)``; records are unique per ``(tenant_id, tank_id)``
  and the same id may exist independently in another tenant. Tank/site labels
  are bounded trimmed display labels with NFKC/whitespace/casefold keys;
  normalized ``(site_label, tank_label)`` pairs are unique per tenant while
  preserving display labels. Fuel grades are normalized lowercase identifiers
  validated against a configurable non-empty allowlist; the default is a
  generic configurable category list (``avgas``, ``diesel``, ``jet_a1``,
  ``other``, ``petrol``), not a chemical/safety/regulatory certification.
- ``create_tank(tenant_id, *, tank_label, site_label, fuel_grade,
  capacity_litres, current_level_litres, actor, at=None)`` requires clean
  tenant/labels, allowlisted fuel grade, finite positive capacity litres,
  finite zero-or-more caller-supplied current level litres not above capacity,
  and bounded secret-free actor. It creates one ``active`` tank revision 1 with
  UTC metadata, computed ``ullage_litres = capacity_litres -
  current_level_litres`` and ``percent_full = (current_level_litres /
  capacity_litres) * 100`` (both rounded to 6 decimal places, `-0.0`
  normalized to `0.0`), ``fuel_movement_performed=False``, ``external_calls=0``
  and a ``created`` event atomically. No reading/sensor/ledger is read or
  modified.
- Pure ``compute_tank_metrics(capacity_litres, current_level_litres)`` exposes
  the same deterministic validation/math: capacity must be finite positive,
  level finite zero-or-more and never above capacity (or below zero), and
  returns capacity/current/ullage litres plus percent full. Explicit fixed
  errors reject out-of-range, non-finite, non-numeric and above-capacity
  values without echoing secrets or inputs.
- ``update_tank(tenant_id, tank_id, *, actor, tank_label=_UNSET,
  site_label=_UNSET, fuel_grade=_UNSET, capacity_litres=_UNSET,
  current_level_litres=_UNSET, reason=None, at=None)`` performs a partial
  update on an own-tenant non-decommissioned tank: requires at least one
  actual field change, recomputes metrics after applying supplied values,
  enforces level in ``[0, capacity]`` (including capacity reductions below an
  unchanged level), checks tenant/site/tank label uniqueness excluding itself,
  increments revision, updates updater/timestamp and appends an ``updated``
  event with before/after snapshots, exact field changes, optional bounded
  secret-free reason and revision. Decommissioned tanks cannot be updated.
- Lifecycle methods operate only on own-tenant tanks: ``start_maintenance``
  transitions ``active -> maintenance`` (repeat raises a conflict, decommissioned
  is rejected), ``end_maintenance`` transitions ``maintenance -> active``
  (repeat raises a conflict, decommissioned is rejected) and
  ``decommission_tank`` transitions ``active`` or ``maintenance`` ->
  ``decommissioned`` (repeat raises a conflict; decommissioned is terminal/
  immutable). Each increments revision, records lifecycle actor/UTC metadata
  and appends a before/after/reason/revision history event atomically. Records
  are retained: there is no delete method and SQLite triggers reject tank
  DELETE, immutable-field/revision/decommissioned-row updates, illegal
  lifecycle transitions and any UPDATE/DELETE of event rows.
- Reads are tenant-filtered: ``get_tank`` returns public record with
  chronological immutable ``audit_events`` or None (foreign/missing alike);
  ``list_tanks`` supports validated site-label/fuel-grade/status filters with
  deterministic ``site_label_key, tank_label_key, tank_id`` ordering and
  clamped limit/offset; ``list_low_level_tanks(tenant_id, *,
  threshold_litres, site_label=None, status=None, limit=200, offset=0)``
  returns own-tenant tanks with caller-supplied nonnegative finite
  ``current_level_litres <= threshold_litres`` (inclusive boundary) ordered
  lowest-level-first by ``current_level_litres, tank_id`` with clamped
  pagination, storing/reusing no threshold policy; ``list_history``/
  ``list_audit`` expose chronological own-tenant events with optional tank
  filter and ``get_history`` returns one own-tenant event or None. Public
  records include tank/site labels, fuel grade, capacity/current/ullage litres,
  percent full, status booleans, revision, lifecycle actor+UTC metadata and
  audit events. All values are strict JSON safe; fixed secret-free
  validation/fuel-grade/not-found/conflict/state/storage error subclasses carry
  status/code and never echo raw values, secrets or paths. No logging, network,
  email/webhook, deployment, cloud, provider or external calls exist.

Synthetic local SQLite fixtures only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from collections.abc import Mapping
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

TANKS_TABLE = 'pilot_tank_registry_tanks'
EVENTS_TABLE = 'pilot_tank_registry_events'
TANK_STATUSES = ('active', 'maintenance', 'decommissioned')
EVENT_ACTIONS = (
    'created', 'updated', 'maintenance_started', 'maintenance_ended',
    'decommissioned',
)
DEFAULT_FUEL_GRADES = ('avgas', 'diesel', 'jet_a1', 'other', 'petrol')
MAX_FUEL_GRADES = 64
TANK_ID_PREFIX = 'tnk_'
TANK_ID_PATTERN = r'^tnk_[0-9a-f]{24}$'
_TANK_ID_RE = re.compile(TANK_ID_PATTERN)
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_GRADE_LENGTH = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LITRES = 1_000_000_000_000.0
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_GRADE_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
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
CREATE TABLE IF NOT EXISTS {TANKS_TABLE} (
    tenant_id TEXT NOT NULL,
    tank_id TEXT NOT NULL,
    tank_label TEXT NOT NULL,
    tank_label_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_label_key TEXT NOT NULL,
    fuel_grade TEXT NOT NULL,
    capacity_litres REAL NOT NULL CHECK(capacity_litres > 0),
    current_level_litres REAL NOT NULL CHECK(current_level_litres >= 0),
    ullage_litres REAL NOT NULL CHECK(ullage_litres >= 0),
    percent_full REAL NOT NULL CHECK(percent_full >= 0 AND percent_full <= 100),
    status TEXT NOT NULL CHECK(status IN ('active','maintenance','decommissioned')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    maintenance_started_by TEXT,
    maintenance_started_at REAL,
    maintenance_ended_by TEXT,
    maintenance_ended_at REAL,
    decommissioned_by TEXT,
    decommissioned_at REAL,
    PRIMARY KEY(tenant_id, tank_id),
    UNIQUE(tenant_id, site_label_key, tank_label_key),
    CHECK(current_level_litres <= capacity_litres)
);
CREATE INDEX IF NOT EXISTS idx_pilot_tank_registry_tenant
    ON {TANKS_TABLE}(tenant_id, site_label_key, tank_label_key, tank_id);
CREATE INDEX IF NOT EXISTS idx_pilot_tank_registry_level
    ON {TANKS_TABLE}(tenant_id, current_level_litres, tank_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    tank_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','updated','maintenance_started','maintenance_ended',
        'decommissioned')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, tank_id)
        REFERENCES {TANKS_TABLE}(tenant_id, tank_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_tank_registry_events_tank
    ON {EVENTS_TABLE}(tenant_id, tank_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_tank_registry_tanks_no_delete
    BEFORE DELETE ON {TANKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot tank registry records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tank_registry_tanks_immutable
    BEFORE UPDATE ON {TANKS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.tank_id IS NOT OLD.tank_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
      OR OLD.status = 'decommissioned'
    BEGIN SELECT RAISE(ABORT, 'pilot tank registry immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tank_registry_tanks_transition
    BEFORE UPDATE OF status ON {TANKS_TABLE}
    WHEN NOT ((OLD.status = 'active' AND NEW.status IN ('maintenance','decommissioned'))
              OR (OLD.status = 'maintenance' AND NEW.status IN ('active','decommissioned')))
    BEGIN SELECT RAISE(ABORT, 'pilot tank registry invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tank_registry_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot tank registry events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tank_registry_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot tank registry events are append-only'); END;
"""

_UNSET = object()


class TankRegistryError(ValueError):
    """Fixed, secret-free tank-registry error base."""

    status = 400
    code = 'tank_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class TankValidationError(TankRegistryError):
    status = 422
    code = 'tank_validation_error'


class TankFuelGradeNotAllowedError(TankValidationError):
    code = 'tank_fuel_grade_not_allowed'


class TankNotFoundError(TankRegistryError):
    status = 404
    code = 'tank_not_found'


class TankConflictError(TankRegistryError):
    status = 409
    code = 'tank_conflict'


class TankStateError(TankRegistryError):
    status = 409
    code = 'tank_state_error'


class TankStorageError(TankRegistryError):
    status = 503
    code = 'tank_storage_unavailable'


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
        raise TankValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_tank_id(tank_id):
    if (
        not isinstance(tank_id, str)
        or not tank_id
        or len(tank_id) > 64
        or tank_id != tank_id.strip()
        or not _valid_utf8(tank_id)
        or _has_control(tank_id)
        or _TANK_ID_RE.fullmatch(tank_id) is None
    ):
        raise TankValidationError('Tank id is invalid')
    return tank_id


def _clean_display_label(value, label):
    if not isinstance(value, str) or not value.strip() or not _valid_utf8(value):
        raise TankValidationError(f'{label} is required')
    if _has_control(value):
        raise TankValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_LABEL_CHARS or _SECRET_TEXT.search(cleaned):
        raise TankValidationError(f'{label} is invalid')
    key = ' '.join(unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise TankValidationError(f'{label} is required')
    return cleaned, key


def _clean_actor(actor, label='Actor'):
    if not isinstance(actor, str) or not actor.strip() or not _valid_utf8(actor):
        raise TankValidationError(f'{label} is required')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise TankValidationError(f'{label} is invalid')
    return cleaned


def _clean_optional_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise TankValidationError('Reason is invalid')
    if _has_control(reason):
        raise TankValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise TankValidationError('Reason is invalid')
    return cleaned


def _normalise_fuel_grade_syntax(grade):
    if not isinstance(grade, str) or not _valid_utf8(grade) or _has_control(grade):
        raise TankValidationError('fuel_grade is invalid')
    cleaned = grade.strip().lower()
    if (
        not cleaned
        or len(cleaned) > MAX_GRADE_LENGTH
        or _GRADE_RE.fullmatch(cleaned) is None
    ):
        raise TankValidationError('fuel_grade is invalid')
    return cleaned


def _clean_grade_allowlist(allowed_fuel_grades):
    if isinstance(allowed_fuel_grades, (str, bytes, bytearray, Mapping)):
        raise TankValidationError(
            'allowed_fuel_grades must be a non-empty list of fuel grades')
    try:
        values = list(allowed_fuel_grades)
    except TypeError:
        raise TankValidationError(
            'allowed_fuel_grades must be a non-empty list of fuel grades') from None
    if not values:
        raise TankValidationError(
            'allowed_fuel_grades must be a non-empty list of fuel grades')
    if len(values) > MAX_FUEL_GRADES:
        raise TankValidationError(
            f'allowed_fuel_grades must contain at most {MAX_FUEL_GRADES} grades')
    cleaned = []
    seen = set()
    for value in values:
        grade = _normalise_fuel_grade_syntax(value)
        if grade in seen:
            raise TankValidationError('allowed_fuel_grades must be unique')
        seen.add(grade)
        cleaned.append(grade)
    return tuple(sorted(cleaned))


def _finite_litres(value, label, *, positive):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TankValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise TankValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number') from None
    if not math.isfinite(number):
        raise TankValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    if (positive and number <= 0) or number < 0 or number > MAX_LITRES:
        raise TankValidationError(f'{label} is out of range')
    return number


def _clean_capacity_litres(value):
    return _finite_litres(value, 'capacity_litres', positive=True)


def _clean_current_level_litres(value):
    return _finite_litres(value, 'current_level_litres', positive=False)


def _clean_threshold_litres(value):
    return _finite_litres(value, 'threshold_litres', positive=False)


def _rounded_six(value):
    result = round(float(value), 6)
    if result == 0:
        return 0.0
    return result


def compute_tank_metrics(capacity_litres, current_level_litres):
    """Deterministically compute ullage and percent full; enforce bounds.

    Capacity must be finite positive; current level must be finite zero-or-more
    and never above capacity (nor below zero). Ullage and percent full are
    rounded to 6 decimal places and negative zero is normalized to ``0.0``.
    """
    capacity = _clean_capacity_litres(capacity_litres)
    level = _clean_current_level_litres(current_level_litres)
    if level > capacity:
        raise TankValidationError(
            'current_level_litres cannot exceed capacity_litres')
    capacity_d = Decimal(str(capacity))
    level_d = Decimal(str(level))
    ullage_d = capacity_d - level_d
    percent_d = (level_d / capacity_d) * Decimal('100')
    try:
        ullage_value = float(ullage_d)
        percent_value = float(percent_d)
    except (OverflowError, InvalidOperation, ValueError):
        raise TankValidationError('Tank metrics are out of range') from None
    if not math.isfinite(ullage_value) or not math.isfinite(percent_value):
        raise TankValidationError('Tank metrics are out of range')
    return {
        'capacity_litres': capacity,
        'current_level_litres': level,
        'ullage_litres': _rounded_six(ullage_value),
        'percent_full': _rounded_six(percent_value),
    }


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise TankValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise TankValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise TankValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise TankValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise TankValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise TankValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise TankValidationError(message)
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
            raise TankValidationError(message) from None
    raise TankValidationError(message)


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


class PilotTankRegistry:
    """Tenant-scoped storage tank inventory, metrics and lifecycle ledger."""

    def __init__(self, path, *, allowed_fuel_grades=None, now=None,
                 id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise TankValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise TankValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        if allowed_fuel_grades is None:
            self._allowed_fuel_grades = _clean_grade_allowlist(DEFAULT_FUEL_GRADES)
        else:
            self._allowed_fuel_grades = _clean_grade_allowlist(allowed_fuel_grades)
        self._allowed_set = frozenset(self._allowed_fuel_grades)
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
            raise TankStorageError('Tank registry storage unavailable') from None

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

    @property
    def allowed_fuel_grades(self):
        """Configured fuel-grade allowlist (sorted canonical tuple copy)."""
        return tuple(self._allowed_fuel_grades)

    def _require_open_locked(self):
        if self._closed:
            raise TankStorageError('Tank registry storage unavailable')

    def _timestamp(self, at=None):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise TankValidationError('Tank registry clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(value, 'Tank registry date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self):
        if self._id_generator is None:
            return TANK_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(TANK_ID_PREFIX)
        except Exception:
            raise TankValidationError('Tank id generator is invalid') from None
        if not isinstance(value, str) or _TANK_ID_RE.fullmatch(value) is None:
            raise TankValidationError('Tank id generator is invalid')
        return value

    def validate_fuel_grade(self, fuel_grade):
        """Validate grade syntax + configured allowlist membership."""
        cleaned = _normalise_fuel_grade_syntax(fuel_grade)
        if cleaned not in self._allowed_set:
            raise TankFuelGradeNotAllowedError(
                'Fuel grade is not in the configured allowlist')
        return cleaned

    @staticmethod
    def _snapshot_from_row(row):
        return {
            'tank_id': row['tank_id'],
            'tenant_id': row['tenant_id'],
            'tank_label': row['tank_label'],
            'site_label': row['site_label'],
            'fuel_grade': row['fuel_grade'],
            'capacity_litres': float(row['capacity_litres']),
            'current_level_litres': float(row['current_level_litres']),
            'ullage_litres': float(row['ullage_litres']),
            'percent_full': float(row['percent_full']),
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_maintenance': row['status'] == 'maintenance',
            'is_decommissioned': row['status'] == 'decommissioned',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': _iso_epoch(row['created_at']),
            'updated_by': row['updated_by'],
            'updated_at': _iso_epoch(row['updated_at']),
            'maintenance_started_by': row['maintenance_started_by'],
            'maintenance_started_at': _iso_epoch(row['maintenance_started_at']),
            'maintenance_ended_by': row['maintenance_ended_by'],
            'maintenance_ended_at': _iso_epoch(row['maintenance_ended_at']),
            'decommissioned_by': row['decommissioned_by'],
            'decommissioned_at': _iso_epoch(row['decommissioned_at']),
            'fuel_movement_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'tank_id': row['tank_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': _iso_epoch(row['at']),
            'detail': json.loads(row['detail']),
        }

    def _fetch_tank_locked(self, tenant_id, tank_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {TANKS_TABLE}'
                ' WHERE tenant_id=? AND tank_id=?',
                (tenant_id, tank_id)).fetchone()
        except sqlite3.Error:
            raise TankStorageError('Tank registry storage unavailable') from None

    def _fetch_events_locked(self, tenant_id, tank_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {EVENTS_TABLE}'
                ' WHERE tenant_id=? AND tank_id=? ORDER BY event_id ASC',
                (tenant_id, tank_id)).fetchall()
        except sqlite3.Error:
            raise TankStorageError('Tank registry storage unavailable') from None

    def _fresh_snapshot_locked(self, tenant_id, tank_id):
        row = self._fetch_tank_locked(tenant_id, tank_id)
        if row is None:
            raise TankStorageError('Tank registry storage unavailable')
        return self._snapshot_from_row(row)

    def _load_tank_locked(self, tenant_id, tank_id):
        row = self._fetch_tank_locked(tenant_id, tank_id)
        if row is None:
            return None
        events = self._fetch_events_locked(tenant_id, tank_id)
        record = self._snapshot_from_row(row)
        record['audit_events'] = [self._event_public(e) for e in events]
        return record

    def _record_from_row_locked(self, tenant_id, row):
        events = self._fetch_events_locked(tenant_id, row['tank_id'])
        record = self._snapshot_from_row(row)
        record['audit_events'] = [self._event_public(e) for e in events]
        return record

    def _append_history_locked(self, tenant_id, tank_id, action, actor, at,
                               detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,tank_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, tank_id, action, actor, at, payload))
        except sqlite3.Error:
            raise TankStorageError('Tank registry storage unavailable') from None

    def create_tank(self, tenant_id, *, tank_label, site_label, fuel_grade,
                    capacity_litres, current_level_litres, actor, at=None):
        """Create one own-tenant active storage tank with caller-supplied level."""
        tenant_id = _clean_tenant_id(tenant_id)
        tank_label, tank_key = _clean_display_label(tank_label, 'tank_label')
        site_label, site_key = _clean_display_label(site_label, 'site_label')
        grade = self.validate_fuel_grade(fuel_grade)
        metrics = compute_tank_metrics(capacity_litres, current_level_litres)
        actor = _clean_actor(actor)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                tank_id = self._new_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {TANKS_TABLE}'
                        ' WHERE tenant_id=? AND tank_id=?',
                        (tenant_id, tank_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {TANKS_TABLE}'
                        ' WHERE tenant_id=? AND site_label_key=? AND tank_label_key=?',
                        (tenant_id, site_key, tank_key)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise TankConflictError(
                            'Tank label already exists for this site in this tenant')
                    self._db.execute(
                        f'INSERT INTO {TANKS_TABLE}'
                        '(tenant_id,tank_id,tank_label,tank_label_key,'
                        ' site_label,site_label_key,fuel_grade,capacity_litres,'
                        ' current_level_litres,ullage_litres,percent_full,status,'
                        ' revision,created_by,created_at,updated_by,updated_at,'
                        ' maintenance_started_by,maintenance_started_at,'
                        ' maintenance_ended_by,maintenance_ended_at,'
                        ' decommissioned_by,decommissioned_at)'
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,'active',1,?,?,?,?,"
                        'NULL,NULL,NULL,NULL,NULL,NULL)',
                        (tenant_id, tank_id, tank_label, tank_key, site_label,
                         site_key, grade, metrics['capacity_litres'],
                         metrics['current_level_litres'],
                         metrics['ullage_litres'], metrics['percent_full'],
                         actor, current, actor, current))
                    snapshot = self._fresh_snapshot_locked(tenant_id, tank_id)
                    self._append_history_locked(
                        tenant_id, tank_id, 'created', actor, current,
                        {'after': snapshot})
                    self._db.commit()
                except TankRegistryError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError as exc:
                    self._rollback_quietly()
                    if 'tank_label_key' in str(exc) or 'UNIQUE' in str(exc):
                        raise TankConflictError(
                            'Tank label already exists for this site in this tenant') from None
                    raise TankStorageError(
                        'Tank registry storage unavailable') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise TankStorageError(
                        'Tank registry storage unavailable') from None
                return self._load_tank_locked(tenant_id, tank_id)
        raise TankStorageError('Could not allocate tank id')

    def update_tank(self, tenant_id, tank_id, *, actor, tank_label=_UNSET,
                    site_label=_UNSET, fuel_grade=_UNSET,
                    capacity_litres=_UNSET, current_level_litres=_UNSET,
                    reason=None, at=None):
        """Partially update one non-decommissioned own-tenant tank."""
        tenant_id = _clean_tenant_id(tenant_id)
        tank_id = _clean_tank_id(tank_id)
        actor = _clean_actor(actor)
        reason = _clean_optional_reason(reason)
        provided = {
            'tank_label': tank_label, 'site_label': site_label,
            'fuel_grade': fuel_grade, 'capacity_litres': capacity_litres,
            'current_level_litres': current_level_litres,
        }
        if all(value is _UNSET for value in provided.values()):
            raise TankValidationError('Tank update must change at least one field')
        new_tank_label = new_tank_key = None
        if tank_label is not _UNSET:
            new_tank_label, new_tank_key = _clean_display_label(
                tank_label, 'tank_label')
        new_site_label = new_site_key = None
        if site_label is not _UNSET:
            new_site_label, new_site_key = _clean_display_label(
                site_label, 'site_label')
        new_grade = None if fuel_grade is _UNSET else self.validate_fuel_grade(fuel_grade)
        new_capacity_input = (
            None if capacity_litres is _UNSET
            else _clean_capacity_litres(capacity_litres))
        new_level_input = (
            None if current_level_litres is _UNSET
            else _clean_current_level_litres(current_level_litres))
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_tank_locked(tenant_id, tank_id)
                if row is None:
                    self._rollback_quietly()
                    raise TankNotFoundError('Tank not found')
                if row['status'] == 'decommissioned':
                    self._rollback_quietly()
                    raise TankStateError('Decommissioned tank cannot be updated')
                before = self._snapshot_from_row(row)
                final_tank_label = (
                    before['tank_label'] if tank_label is _UNSET
                    else new_tank_label)
                final_tank_key = (
                    row['tank_label_key'] if tank_label is _UNSET
                    else new_tank_key)
                final_site_label = (
                    before['site_label'] if site_label is _UNSET
                    else new_site_label)
                final_site_key = (
                    row['site_label_key'] if site_label is _UNSET
                    else new_site_key)
                final_grade = before['fuel_grade'] if fuel_grade is _UNSET else new_grade
                final_capacity = (
                    before['capacity_litres'] if capacity_litres is _UNSET
                    else new_capacity_input)
                final_level = (
                    before['current_level_litres']
                    if current_level_litres is _UNSET else new_level_input)
                metrics = compute_tank_metrics(final_capacity, final_level)
                changes = {}
                for field, old_value, new_value in (
                    ('tank_label', before['tank_label'], final_tank_label),
                    ('site_label', before['site_label'], final_site_label),
                    ('fuel_grade', before['fuel_grade'], final_grade),
                    ('capacity_litres', before['capacity_litres'], final_capacity),
                    ('current_level_litres', before['current_level_litres'],
                     final_level),
                ):
                    if old_value != new_value:
                        changes[field] = {'from': old_value, 'to': new_value}
                if not changes:
                    self._rollback_quietly()
                    raise TankValidationError(
                        'Tank update must change at least one field')
                if (final_site_key != row['site_label_key']
                        or final_tank_key != row['tank_label_key']):
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {TANKS_TABLE}'
                        ' WHERE tenant_id=? AND site_label_key=?'
                        ' AND tank_label_key=? AND tank_id<>?',
                        (tenant_id, final_site_key, final_tank_key,
                         tank_id)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise TankConflictError(
                            'Tank label already exists for this site in this tenant')
                revision = before['revision'] + 1
                self._db.execute(
                    f'UPDATE {TANKS_TABLE} SET tank_label=?, tank_label_key=?,'
                    ' site_label=?, site_label_key=?, fuel_grade=?,'
                    ' capacity_litres=?, current_level_litres=?,'
                    ' ullage_litres=?, percent_full=?, revision=?,'
                    ' updated_by=?, updated_at=?'
                    ' WHERE tenant_id=? AND tank_id=?',
                    (final_tank_label, final_tank_key, final_site_label,
                     final_site_key, final_grade, metrics['capacity_litres'],
                     metrics['current_level_litres'], metrics['ullage_litres'],
                     metrics['percent_full'], revision, actor, current,
                     tenant_id, tank_id))
                after = self._fresh_snapshot_locked(tenant_id, tank_id)
                self._append_history_locked(
                    tenant_id, tank_id, 'updated', actor, current, {
                        'before': before,
                        'after': after,
                        'changes': changes,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except TankRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError as exc:
                self._rollback_quietly()
                if 'tank_label_key' in str(exc) or 'UNIQUE' in str(exc):
                    raise TankConflictError(
                        'Tank label already exists for this site in this tenant') from None
                raise TankStorageError(
                    'Tank registry storage unavailable') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise TankStorageError(
                    'Tank registry storage unavailable') from None
            return self._load_tank_locked(tenant_id, tank_id)

    def _transition_tank(self, tenant_id, tank_id, *, actor, reason, at,
                         action):
        tenant_id = _clean_tenant_id(tenant_id)
        tank_id = _clean_tank_id(tank_id)
        actor = _clean_actor(actor)
        reason = _clean_optional_reason(reason)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_tank_locked(tenant_id, tank_id)
                if row is None:
                    self._rollback_quietly()
                    raise TankNotFoundError('Tank not found')
                status = row['status']
                revision = int(row['revision']) + 1
                if action == 'maintenance_started':
                    if status == 'maintenance':
                        self._rollback_quietly()
                        raise TankConflictError('Tank is already in maintenance')
                    if status == 'decommissioned':
                        self._rollback_quietly()
                        raise TankStateError(
                            'Decommissioned tank cannot enter maintenance')
                    new_status = 'maintenance'
                    self._db.execute(
                        f'UPDATE {TANKS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, maintenance_started_by=?,'
                        ' maintenance_started_at=?'
                        ' WHERE tenant_id=? AND tank_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, tank_id))
                elif action == 'maintenance_ended':
                    if status == 'active':
                        self._rollback_quietly()
                        raise TankConflictError('Tank is already active')
                    if status == 'decommissioned':
                        self._rollback_quietly()
                        raise TankStateError(
                            'Decommissioned tank cannot return to service')
                    new_status = 'active'
                    self._db.execute(
                        f'UPDATE {TANKS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, maintenance_ended_by=?,'
                        ' maintenance_ended_at=?'
                        ' WHERE tenant_id=? AND tank_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, tank_id))
                else:  # decommissioned
                    if status == 'decommissioned':
                        self._rollback_quietly()
                        raise TankConflictError('Tank is already decommissioned')
                    new_status = 'decommissioned'
                    self._db.execute(
                        f'UPDATE {TANKS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, decommissioned_by=?,'
                        ' decommissioned_at=?'
                        ' WHERE tenant_id=? AND tank_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, tank_id))
                before = self._snapshot_from_row(row)
                after = self._fresh_snapshot_locked(tenant_id, tank_id)
                self._append_history_locked(
                    tenant_id, tank_id, action, actor, current, {
                        'before': before,
                        'after': after,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except TankRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TankStorageError(
                    'Tank registry storage unavailable') from None
            return self._load_tank_locked(tenant_id, tank_id)

    def start_maintenance(self, tenant_id, tank_id, *, actor, reason=None,
                          at=None):
        """Transition one active own-tenant tank to maintenance."""
        return self._transition_tank(
            tenant_id, tank_id, actor=actor, reason=reason, at=at,
            action='maintenance_started')

    def end_maintenance(self, tenant_id, tank_id, *, actor, reason=None,
                        at=None):
        """Transition one maintenance own-tenant tank back to active."""
        return self._transition_tank(
            tenant_id, tank_id, actor=actor, reason=reason, at=at,
            action='maintenance_ended')

    def decommission_tank(self, tenant_id, tank_id, *, actor, reason=None,
                          at=None):
        """Transition one active/maintenance own-tenant tank to decommissioned."""
        return self._transition_tank(
            tenant_id, tank_id, actor=actor, reason=reason, at=at,
            action='decommissioned')

    def get_tank(self, tenant_id, tank_id):
        """Return one own-tenant public tank record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        tank_id = _clean_tank_id(tank_id)
        with self._lock:
            self._require_open_locked()
            return self._load_tank_locked(tenant_id, tank_id)

    def list_tanks(self, tenant_id, *, site_label=None, fuel_grade=None,
                   status=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant tanks deterministically with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_key = None
        if site_label is not None:
            _cleaned, site_key = _clean_display_label(site_label, 'site_label')
        if fuel_grade is not None:
            fuel_grade = self.validate_fuel_grade(fuel_grade)
        if status is not None and status not in TANK_STATUSES:
            raise TankValidationError(
                'status must be one of: ' + ', '.join(TANK_STATUSES))
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_label_key=?')
            params.append(site_key)
        if fuel_grade is not None:
            clauses.append('fuel_grade=?')
            params.append(fuel_grade)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {TANKS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY site_label_key ASC, tank_label_key ASC, tank_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                return [
                    self._record_from_row_locked(tenant_id, row) for row in rows
                ]
            except TankRegistryError:
                raise
            except sqlite3.Error:
                raise TankStorageError(
                    'Tank registry storage unavailable') from None

    def list_low_level_tanks(self, tenant_id, *, threshold_litres,
                             site_label=None, status=None,
                             limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant tanks with current level <= caller threshold."""
        tenant_id = _clean_tenant_id(tenant_id)
        threshold = _clean_threshold_litres(threshold_litres)
        site_key = None
        if site_label is not None:
            _cleaned, site_key = _clean_display_label(site_label, 'site_label')
        if status is not None and status not in TANK_STATUSES:
            raise TankValidationError(
                'status must be one of: ' + ', '.join(TANK_STATUSES))
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?', 'current_level_litres <= ?']
        params = [tenant_id, threshold]
        if site_key is not None:
            clauses.append('site_label_key=?')
            params.append(site_key)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {TANKS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY current_level_litres ASC, tank_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                return [
                    self._record_from_row_locked(tenant_id, row) for row in rows
                ]
            except TankRegistryError:
                raise
            except sqlite3.Error:
                raise TankStorageError(
                    'Tank registry storage unavailable') from None

    def list_history(self, tenant_id, *, tank_id=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if tank_id is not None:
            tank_id = _clean_tank_id(tank_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if tank_id is not None:
            clauses.append('tank_id=?')
            params.append(tank_id)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TankStorageError(
                    'Tank registry storage unavailable') from None
        return [self._event_public(row) for row in rows]

    def list_audit(self, tenant_id, *, tank_id=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history."""
        return self.list_history(
            tenant_id, tank_id=tank_id, limit=limit, offset=offset)

    def get_history(self, tenant_id, event_id):
        """Return one own-tenant history event or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(event_id) is not int or event_id <= 0:
            raise TankValidationError('History event id is invalid')
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE}'
                    ' WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
            except sqlite3.Error:
                raise TankStorageError(
                    'Tank registry storage unavailable') from None
        return self._event_public(row) if row is not None else None


PilotTankStore = PilotTankRegistry

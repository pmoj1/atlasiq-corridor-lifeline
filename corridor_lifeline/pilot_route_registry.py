"""Tenant-scoped pilot fuel-delivery route registry backend (A360, stdlib only).

Audit of existing route/site code before this module (2026-12-21):
- ``mapped_route.py`` is a fixed demonstration spherical point-to-mapped-rail
  GeoJSON distance screen (``position``/``point_distance``/``route_blocks``/
  ``mapped_screen`` and module-level ``ROUTE_PATH``). It reads fictional
  corridor geometry for the shared demo dashboard, has no tenant scoping,
  no route records, origin/destination site labels, caller-supplied distance/
  transit fields, alternate-route label, active/suspended/retired lifecycle or
  audit history, and is not a pilot fuel-delivery route registry. This module
  does not call or modify it and never computes a distance from coordinates,
  speed, map geometry or customer/site names.
- ``pilot_site_registry.py`` (A346) stores tenant-scoped *site* metadata (name,
  region, IANA timezone, storage capacity, reserve floor, active/decommissioned
  lifecycle and append-only events). It has no delivery route record, route
  uniqueness by origin/destination, distance/transit fields, alternate route
  label or active/suspended/retired route lifecycle. This module stores
  caller-supplied origin/destination *site labels* as text only; it does not
  duplicate, validate against or mutate site records, and a future service
  wiring layer may select labels from the own-tenant site registry before
  calling it.
- ``pilot_supplier_registry.py`` (A351) stores fuel supplier identities and
  service areas; ``pilot_delivery_windows.py`` (A352) stores recurring
  site delivery windows; ``pilot_delivery_confirmations.py`` (A347) stores
  expected vs confirmed delivery litres/timing; ``pilot_fuel_forecast.py``
  (A353) stores synthetic daily site usage and forecasts consumption;
  ``pilot_maintenance_windows.py`` (A340) stores maintenance windows;
  ``fuel_ingestion.py``/``pilot_options.py``/``pilot_data.py`` compute or
  store reading-level runway/delivery fields. None stores tenant-scoped
  delivery route records with origin/destination labels, caller-supplied
  distance km/estimated transit hours, alternate-route label and
  active/suspended/retired lifecycle with append-only audit history.
  ``mining_domain.py``/``geospatial.py`` route placeholders are fictional demo
  seed data outside tenant scope; no real route geometry, customer identities,
  distances, transit times or supplier commitments are invented here.
- No existing route-registry capability was found, so A360 adds ONE standalone
  stdlib module + tests without editing ``mapped_route.py``,
  ``pilot_site_registry.py``, ``mining_server.py``, ``scripts/atlasiq`` or any
  other lane's files.

Public contract (stdlib only; synthetic/local use; no distance/customer invention):
- ``PilotRouteRegistry(path, *, now=None, id_generator=None)`` persists private
  SQLite tables ``pilot_route_registry_routes`` and append-only
  ``pilot_route_registry_events`` via ``prepare_private_sqlite`` (0600 file /
  0700 directory; ``:memory:`` supported; context manager; idempotent close;
  closed stores refuse work) so callers may pass the isolated private
  ``pilot.sqlite3`` path for future wiring without a new database file. Route
  ids are generated ``route_<24 lowercase hex>`` by default or via optional
  ``id_generator(prefix)``; identity is scoped by ``(tenant_id, route_id)`` and
  the same route id/origin-destination pair may exist independently in another
  tenant. No coordinate, geometry, customer identity, assumed speed, computed
  distance/transit, pricing, contact detail or free-text note columns exist.
- Route fields: ``route_id``, ``tenant_id``, caller-supplied
  ``origin_site_label`` and ``destination_site_label`` (trimmed display labels
  preserving case/Unicode; uniqueness key uses NFKC + collapsed whitespace +
  casefold; non-empty, valid UTF-8, control-free, bounded, secret-like values
  rejected; origin and destination must differ by normalized key),
  caller-supplied finite positive ``distance_km`` and
  ``estimated_transit_hours`` (bounded by ``MAX_DISTANCE_KM`` /
  ``MAX_TRANSIT_HOURS``; no default/derived/invented value),
  optional ``alternate_route_label`` (``None`` means none; non-empty label
  otherwise), lifecycle ``status`` in ``LIFECYCLE_STATES=('active','suspended',
  'retired')``, revision, created/updated/suspended/reactivated/retired
  actor and UTC microsecond ISO timestamp metadata and ``external_calls=0``.
  Uniqueness is strict per tenant + normalized origin + normalized destination
  across all retained records (including suspended/retired records); swapped
  origin/destination is a distinct ordered pair and different tenants are
  independent.
- Lifecycle: creations start ``active``; ``suspend_route`` moves active ->
  suspended (already suspended raises fixed ``RouteStateError('Route is
  already suspended')``; retired raises ``'Retired route cannot be
  suspended'``); ``reactivate_route`` moves suspended -> active (already
  active / retired fixed state errors); ``retire_route`` moves active or
  suspended -> retired (already retired fixed state error). Retired routes are
  retained and terminal: metadata updates raise fixed ``'Retired route cannot
  be updated'`` and cannot be suspended/reactivated. Each transition increments
  revision, records the relevant actor/timestamp fields and appends one
  append-only history event; invalid transitions/unknown/foreign ids roll back
  with no writes. SQLite triggers reject route DELETE, immutable identity/
  created_at/revision-decrease updates, illegal lifecycle status transitions
  and any UPDATE/DELETE of event rows.
- ``create_route(tenant_id, *, origin_site_label, destination_site_label,
  distance_km, estimated_transit_hours, alternate_route_label=None, actor=None,
  at=None)`` validates clean bounded inputs (actor defaults ``system``),
  rejects unsupported extra fields, duplicate tenant+origin+destination
  (``RouteConflictError('Route already exists for this origin and
  destination')``) atomically with no writes, inserts revision 1 active record
  and appends a ``created`` event with safe field snapshot; returns public
  route record.
- ``update_route(tenant_id, route_id, *, actor=None, origin_site_label=_UNSET,
  destination_site_label=_UNSET, distance_km=_UNSET,
  estimated_transit_hours=_UNSET, alternate_route_label=_UNSET, reason=None,
  at=None)`` partially updates an own-tenant active or suspended route;
  validates supplied fields, recomputes origin/destination difference and
  uniqueness excluding itself, requires at least one actual field change
  (``RouteValidationError('At least one route field must change')`` with no
  writes), increments revision, records updated metadata and appends an
  ``updated`` event with bounded safe from/to field changes, optional bounded
  secret-free reason and revision. Passing ``alternate_route_label=None``
  explicitly clears it; omitting it leaves it unchanged.
- ``get_route(tenant_id, route_id)`` returns the public own-tenant record or
  ``None`` for missing/foreign ids. ``list_routes(tenant_id, *, status=None,
  origin_site_label=None, destination_site_label=None, limit=200, offset=0)``
  returns own-tenant records deterministically ordered newest-first
  (``created_at DESC, route_id DESC``) with optional validated lifecycle/
  normalized-label filters and strict bounded pagination. ``list_history``/
  ``list_events``/``list_audit`` return chronological own-tenant append-only
  event rows (``event_id, tenant_id, route_id, action, actor, at, detail``)
  with optional route/action filters and strict bounded pagination; actions are
  ``created/updated/suspended/reactivated/retired``. Public route records never
  contain email/contact details, coordinates, computed distances, secrets or
  invented customer/site commitments; route history detail contains only fixed
  safe field snapshots/changes, statuses, revision, reason and timestamps.
- Injected clock accepts aware datetime/ISO/epoch or explicit per-call aware
  ``at``; naive/non-finite/raising clocks fail safely. Validation/scope/
  conflict/state/not-found/storage errors are fixed secret-free subclasses with
  status/code attributes and never echo raw invalid inputs, secrets or paths.
  No network, email, webhook, provider, deployment, background thread or
  external action occurs. Synthetic temp SQLite/in-memory fixtures only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

ROUTES_TABLE = 'pilot_route_registry_routes'
EVENTS_TABLE = 'pilot_route_registry_events'
ROUTE_ID_PREFIX = 'route_'
ROUTE_ID_PATTERN = r'^route_[0-9a-f]{24}$'
_ROUTE_ID_RE = re.compile(ROUTE_ID_PATTERN)
LIFECYCLE_STATES = ('active', 'suspended', 'retired')
EVENT_ACTIONS = ('created', 'updated', 'suspended', 'reactivated', 'retired')
ALLOWED_TRANSITIONS = {
    'active': ('suspended', 'retired'),
    'suspended': ('active', 'retired'),
    'retired': (),
}
MAX_TENANT_ID_LENGTH = 200
MAX_ROUTE_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_DISTANCE_KM = 1_000_000.0
MAX_TRANSIT_HOURS = 1_000_000.0
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_ID_ALLOCATION_ATTEMPTS = 5

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {ROUTES_TABLE} (
    tenant_id TEXT NOT NULL,
    route_id TEXT NOT NULL,
    origin_site_label TEXT NOT NULL,
    origin_key TEXT NOT NULL,
    destination_site_label TEXT NOT NULL,
    destination_key TEXT NOT NULL,
    distance_km REAL NOT NULL CHECK(distance_km > 0),
    estimated_transit_hours REAL NOT NULL CHECK(estimated_transit_hours > 0),
    alternate_route_label TEXT,
    status TEXT NOT NULL CHECK(status IN ('active','suspended','retired')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    suspended_by TEXT,
    suspended_at TEXT,
    reactivated_by TEXT,
    reactivated_at TEXT,
    retired_by TEXT,
    retired_at TEXT,
    PRIMARY KEY(tenant_id, route_id),
    UNIQUE(tenant_id, origin_key, destination_key),
    CHECK(origin_key <> destination_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_route_registry_routes_tenant
    ON {ROUTES_TABLE}(tenant_id, created_at DESC, route_id DESC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    route_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated','suspended','reactivated','retired')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, route_id)
        REFERENCES {ROUTES_TABLE}(tenant_id, route_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_route_registry_events_route
    ON {EVENTS_TABLE}(tenant_id, route_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_route_registry_routes_no_delete
    BEFORE DELETE ON {ROUTES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot route registry records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_route_registry_routes_immutable
    BEFORE UPDATE ON {ROUTES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.route_id IS NOT OLD.route_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot route registry immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_route_registry_routes_transition
    BEFORE UPDATE OF status ON {ROUTES_TABLE}
    WHEN NOT ((OLD.status = 'active' AND NEW.status IN ('suspended','retired'))
              OR (OLD.status = 'suspended' AND NEW.status IN ('active','retired')))
    BEGIN SELECT RAISE(ABORT, 'pilot route registry invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_route_registry_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot route registry events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_route_registry_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot route registry events are append-only'); END;
"""

_UNSET = object()


class RouteRegistryError(ValueError):
    """Fixed, secret-free route-registry error base."""

    status = 400
    code = 'route_registry_error'


class RouteValidationError(RouteRegistryError):
    """Invalid input/query/clock/id-generator value (no input echo)."""

    status = 422
    code = 'route_validation_error'


class RouteNotFoundError(RouteRegistryError):
    """Own-tenant route id not found (missing/foreign indistinguishable)."""

    status = 404
    code = 'route_not_found'


class RouteConflictError(RouteRegistryError):
    """Tenant + origin + destination route pair already exists."""

    status = 409
    code = 'route_conflict'


class RouteStateError(RouteRegistryError):
    """Requested route lifecycle transition/update is not allowed."""

    status = 409
    code = 'route_state_error'


class RouteStorageError(RouteRegistryError):
    """Private route registry SQLite storage is unavailable/closed."""

    status = 503
    code = 'route_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise RouteValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise RouteValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise RouteValidationError('tenant_id must not contain secret values')
    return tenant_id


def _clean_route_id(route_id):
    if (not isinstance(route_id, str) or not route_id
            or len(route_id) > MAX_ROUTE_ID_LENGTH
            or route_id != route_id.strip()
            or _has_control(route_id)
            or _ROUTE_ID_RE.fullmatch(route_id) is None):
        raise RouteValidationError('route_id is invalid')
    return route_id


def _clean_label(value, role, *, allow_none=False):
    if value is None:
        if allow_none:
            return None, None
        raise RouteValidationError(f'{role} is required')
    if not isinstance(value, str):
        raise RouteValidationError(f'{role} is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise RouteValidationError(f'{role} is invalid')
    cleaned = value.strip()
    if not cleaned:
        if allow_none:
            raise RouteValidationError(f'{role} is invalid')
        raise RouteValidationError(f'{role} is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise RouteValidationError(
            f'{role} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise RouteValidationError(
            f'{role} must not contain secret values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise RouteValidationError(f'{role} is invalid')
    return cleaned, key


def _clean_positive_number(value, label, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RouteValidationError(
            f'{label} must be a positive finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        raise RouteValidationError(
            f'{label} must be a positive finite number') from None
    if not math.isfinite(number) or number <= 0 or number > maximum:
        raise RouteValidationError(
            f'{label} must be a positive finite number')
    return number


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise RouteValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise RouteValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise RouteValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise RouteValidationError('actor must not contain secret values')
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise RouteValidationError('reason is invalid')
    if not _valid_utf8(reason) or _has_control(reason):
        raise RouteValidationError('reason is invalid')
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > MAX_REASON_CHARS:
        raise RouteValidationError('reason is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise RouteValidationError('reason must not contain secret values')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise RouteValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise RouteValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise RouteValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise RouteValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise RouteValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise RouteValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise RouteValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise RouteValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RouteValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise RouteValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


class PilotRouteRegistry:
    """Tenant-scoped fuel-delivery route records + append-only history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError('id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                try:
                    self.path.chmod(0o600)
                except OSError:
                    raise
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise RouteStorageError(
                'Route registry storage unavailable') from None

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
            raise RouteStorageError('Route registry storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Route registry clock')
        except Exception:
            raise RouteValidationError(
                'Route registry clock is invalid') from None

    def _resolve_at(self, value):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, 'at')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id_locked(self, tenant_id):
        for _attempt in range(_ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = ROUTE_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(ROUTE_ID_PREFIX)
                except Exception:
                    raise RouteValidationError(
                        'Route id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _ROUTE_ID_RE.fullmatch(candidate) is None):
                    raise RouteValidationError(
                        'Route id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {ROUTES_TABLE}'
                ' WHERE tenant_id=? AND route_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise RouteStorageError('Could not allocate route id')

    @staticmethod
    def _public_route(row):
        return {
            'tenant_id': row['tenant_id'],
            'route_id': row['route_id'],
            'origin_site_label': row['origin_site_label'],
            'destination_site_label': row['destination_site_label'],
            'distance_km': float(row['distance_km']),
            'estimated_transit_hours': float(row['estimated_transit_hours']),
            'alternate_route_label': row['alternate_route_label'],
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_suspended': row['status'] == 'suspended',
            'is_retired': row['status'] == 'retired',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'suspended_by': row['suspended_by'],
            'suspended_at': row['suspended_at'],
            'reactivated_by': row['reactivated_by'],
            'reactivated_at': row['reactivated_at'],
            'retired_by': row['retired_by'],
            'retired_at': row['retired_at'],
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise RouteStorageError(
                'Route registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise RouteStorageError('Route registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'route_id': row['route_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, route_id, action, actor, at,
                             detail):
        try:
            payload = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, route_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, route_id, action, actor, at, payload))
        except (TypeError, ValueError, sqlite3.Error):
            raise RouteStorageError(
                'Route registry storage unavailable') from None

    def _fetch_route_locked(self, tenant_id, route_id):
        return self._db.execute(
            f'SELECT * FROM {ROUTES_TABLE}'
            ' WHERE tenant_id=? AND route_id=?',
            (tenant_id, route_id)).fetchone()

    def _pair_exists_locked(self, tenant_id, origin_key, destination_key,
                            *, exclude_route_id=None):
        query = (
            f'SELECT 1 FROM {ROUTES_TABLE}'
            ' WHERE tenant_id=? AND origin_key=? AND destination_key=?')
        params = [tenant_id, origin_key, destination_key]
        if exclude_route_id is not None:
            query += ' AND route_id<>?'
            params.append(exclude_route_id)
        return self._db.execute(query, params).fetchone() is not None

    def create_route(self, tenant_id, *, origin_site_label,
                     destination_site_label, distance_km,
                     estimated_transit_hours, alternate_route_label=None,
                     actor=None, at=None, **extra):
        """Create one active own-tenant route and append its created event."""
        if extra:
            raise RouteValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        origin_label, origin_key = _clean_label(
            origin_site_label, 'Origin site label')
        destination_label, destination_key = _clean_label(
            destination_site_label, 'Destination site label')
        if origin_key == destination_key:
            raise RouteValidationError(
                'Origin and destination site labels must be different')
        distance = _clean_positive_number(
            distance_km, 'distance_km', MAX_DISTANCE_KM)
        transit = _clean_positive_number(
            estimated_transit_hours, 'estimated_transit_hours',
            MAX_TRANSIT_HOURS)
        alternate_label, _alternate_key = _clean_label(
            alternate_route_label, 'Alternate route label', allow_none=True)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._pair_exists_locked(
                        tenant_id, origin_key, destination_key):
                    self._rollback_quietly()
                    raise RouteConflictError(
                        'Route already exists for this origin and destination')
                route_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {ROUTES_TABLE}('
                    'tenant_id, route_id, origin_site_label, origin_key,'
                    ' destination_site_label, destination_key, distance_km,'
                    ' estimated_transit_hours, alternate_route_label, status,'
                    ' revision, created_by, created_at, updated_by, updated_at,'
                    ' suspended_by, suspended_at, reactivated_by,'
                    ' reactivated_at, retired_by, retired_at)'
                    " VALUES(?,?,?,?,?,?,?,?,?,'active',1,?,?,?,?,NULL,NULL,"
                    'NULL,NULL,NULL,NULL)',
                    (tenant_id, route_id, origin_label, origin_key,
                     destination_label, destination_key, distance, transit,
                     alternate_label, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, route_id, 'created', actor, stamp, {
                        'origin_site_label': origin_label,
                        'destination_site_label': destination_label,
                        'distance_km': distance,
                        'estimated_transit_hours': transit,
                        'alternate_route_label': alternate_label,
                        'status': 'active',
                        'revision': 1,
                    })
                row = self._fetch_route_locked(tenant_id, route_id)
                self._db.commit()
            except RouteRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise RouteConflictError(
                    'Route already exists for this origin and destination'
                ) from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return self._public_route(row)

    def update_route(self, tenant_id, route_id, *, actor=None,
                     origin_site_label=_UNSET, destination_site_label=_UNSET,
                     distance_km=_UNSET, estimated_transit_hours=_UNSET,
                     alternate_route_label=_UNSET, reason=None, at=None,
                     **extra):
        """Partially update metadata for own active/suspended route."""
        if extra:
            raise RouteValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        route_id = _clean_route_id(route_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        origin_clean = None
        destination_clean = None
        distance_clean = None
        transit_clean = None
        alternate_clean = _UNSET
        if origin_site_label is not _UNSET:
            origin_clean = _clean_label(
                origin_site_label, 'Origin site label')
        if destination_site_label is not _UNSET:
            destination_clean = _clean_label(
                destination_site_label, 'Destination site label')
        if distance_km is not _UNSET:
            distance_clean = _clean_positive_number(
                distance_km, 'distance_km', MAX_DISTANCE_KM)
        if estimated_transit_hours is not _UNSET:
            transit_clean = _clean_positive_number(
                estimated_transit_hours, 'estimated_transit_hours',
                MAX_TRANSIT_HOURS)
        if alternate_route_label is not _UNSET:
            alternate_clean = _clean_label(
                alternate_route_label, 'Alternate route label',
                allow_none=True)[0]
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_route_locked(tenant_id, route_id)
                if row is None:
                    self._rollback_quietly()
                    raise RouteNotFoundError('Route not found')
                if row['status'] == 'retired':
                    self._rollback_quietly()
                    raise RouteStateError('Retired route cannot be updated')
                final_origin_label = (
                    row['origin_site_label'] if origin_clean is None
                    else origin_clean[0])
                final_origin_key = (
                    row['origin_key'] if origin_clean is None
                    else origin_clean[1])
                final_destination_label = (
                    row['destination_site_label']
                    if destination_clean is None else destination_clean[0])
                final_destination_key = (
                    row['destination_key'] if destination_clean is None
                    else destination_clean[1])
                if final_origin_key == final_destination_key:
                    self._rollback_quietly()
                    raise RouteValidationError(
                        'Origin and destination site labels must be different')
                final_distance = (
                    float(row['distance_km']) if distance_clean is None
                    else distance_clean)
                final_transit = (
                    float(row['estimated_transit_hours'])
                    if transit_clean is None else transit_clean)
                final_alternate = (
                    row['alternate_route_label']
                    if alternate_clean is _UNSET else alternate_clean)
                changes = {}
                if final_origin_label != row['origin_site_label']:
                    changes['origin_site_label'] = {
                        'from': row['origin_site_label'],
                        'to': final_origin_label,
                    }
                if final_destination_label != row['destination_site_label']:
                    changes['destination_site_label'] = {
                        'from': row['destination_site_label'],
                        'to': final_destination_label,
                    }
                if final_distance != float(row['distance_km']):
                    changes['distance_km'] = {
                        'from': float(row['distance_km']),
                        'to': final_distance,
                    }
                if final_transit != float(row['estimated_transit_hours']):
                    changes['estimated_transit_hours'] = {
                        'from': float(row['estimated_transit_hours']),
                        'to': final_transit,
                    }
                if final_alternate != row['alternate_route_label']:
                    changes['alternate_route_label'] = {
                        'from': row['alternate_route_label'],
                        'to': final_alternate,
                    }
                if not changes:
                    self._rollback_quietly()
                    raise RouteValidationError(
                        'At least one route field must change')
                if self._pair_exists_locked(
                        tenant_id, final_origin_key, final_destination_key,
                        exclude_route_id=route_id):
                    self._rollback_quietly()
                    raise RouteConflictError(
                        'Route already exists for this origin and destination')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {ROUTES_TABLE} SET origin_site_label=?,'
                    ' origin_key=?, destination_site_label=?,'
                    ' destination_key=?, distance_km=?,'
                    ' estimated_transit_hours=?, alternate_route_label=?,'
                    ' revision=?, updated_by=?, updated_at=?'
                    ' WHERE tenant_id=? AND route_id=?',
                    (final_origin_label, final_origin_key,
                     final_destination_label, final_destination_key,
                     final_distance, final_transit, final_alternate, revision,
                     actor, stamp, tenant_id, route_id))
                self._append_event_locked(
                    tenant_id, route_id, 'updated', actor, stamp, {
                        'changes': changes,
                        'reason': reason,
                        'revision': revision,
                    })
                updated = self._fetch_route_locked(tenant_id, route_id)
                self._db.commit()
            except RouteRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise RouteConflictError(
                    'Route already exists for this origin and destination'
                ) from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return self._public_route(updated)

    def _transition_route(self, tenant_id, route_id, *, expected_status,
                          new_status, action, actor, reason, at, **extra):
        if extra:
            raise RouteValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        route_id = _clean_route_id(route_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_route_locked(tenant_id, route_id)
                if row is None:
                    self._rollback_quietly()
                    raise RouteNotFoundError('Route not found')
                current = row['status']
                if new_status == 'retired':
                    if current == 'retired':
                        self._rollback_quietly()
                        raise RouteStateError('Route is already retired')
                elif current != expected_status:
                    self._rollback_quietly()
                    if current == 'retired':
                        raise RouteStateError(
                            f'Retired route cannot be {action}')
                    if current == 'active':
                        raise RouteStateError('Route is already active')
                    if current == 'suspended':
                        raise RouteStateError('Route is already suspended')
                    raise RouteStateError(
                        'Invalid route lifecycle transition')
                if new_status not in ALLOWED_TRANSITIONS.get(current, ()):
                    self._rollback_quietly()
                    raise RouteStateError(
                        'Invalid route lifecycle transition')
                revision = int(row['revision']) + 1
                if new_status == 'suspended':
                    self._db.execute(
                        f'UPDATE {ROUTES_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, suspended_by=?,'
                        ' suspended_at=? WHERE tenant_id=? AND route_id=?',
                        (new_status, revision, actor, stamp, actor, stamp,
                         tenant_id, route_id))
                elif new_status == 'active':
                    self._db.execute(
                        f'UPDATE {ROUTES_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, reactivated_by=?,'
                        ' reactivated_at=? WHERE tenant_id=? AND route_id=?',
                        (new_status, revision, actor, stamp, actor, stamp,
                         tenant_id, route_id))
                else:
                    self._db.execute(
                        f'UPDATE {ROUTES_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, retired_by=?,'
                        ' retired_at=? WHERE tenant_id=? AND route_id=?',
                        (new_status, revision, actor, stamp, actor, stamp,
                         tenant_id, route_id))
                self._append_event_locked(
                    tenant_id, route_id, action, actor, stamp, {
                        'from_status': current,
                        'to_status': new_status,
                        'reason': reason,
                        'revision': revision,
                    })
                updated = self._fetch_route_locked(tenant_id, route_id)
                self._db.commit()
            except RouteRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return self._public_route(updated)

    def suspend_route(self, tenant_id, route_id, *, actor=None, reason=None,
                      at=None, **extra):
        """Transition one active own-tenant route to suspended."""
        return self._transition_route(
            tenant_id, route_id, expected_status='active',
            new_status='suspended', action='suspended', actor=actor,
            reason=reason, at=at, **extra)

    def reactivate_route(self, tenant_id, route_id, *, actor=None, reason=None,
                         at=None, **extra):
        """Transition one suspended own-tenant route back to active."""
        return self._transition_route(
            tenant_id, route_id, expected_status='suspended',
            new_status='active', action='reactivated', actor=actor,
            reason=reason, at=at, **extra)

    def retire_route(self, tenant_id, route_id, *, actor=None, reason=None,
                     at=None, **extra):
        """Retire one active/suspended own-tenant route (retained terminal)."""
        return self._transition_route(
            tenant_id, route_id, expected_status=None,
            new_status='retired', action='retired', actor=actor,
            reason=reason, at=at, **extra)

    def get_route(self, tenant_id, route_id):
        """Return own-tenant public record or None for missing/foreign id."""
        tenant_id = _clean_tenant_id(tenant_id)
        route_id = _clean_route_id(route_id)
        with self._lock:
            self._require_open()
            try:
                row = self._fetch_route_locked(tenant_id, route_id)
            except sqlite3.Error:
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return None if row is None else self._public_route(row)

    def list_routes(self, tenant_id, *, status=None, origin_site_label=None,
                    destination_site_label=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """List own-tenant routes newest-first with optional safe filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in LIFECYCLE_STATES:
            raise RouteValidationError(
                'status must be one of: ' + ', '.join(LIFECYCLE_STATES))
        origin_key = None
        destination_key = None
        if origin_site_label is not None:
            origin_key = _clean_label(
                origin_site_label, 'Origin site label')[1]
        if destination_site_label is not None:
            destination_key = _clean_label(
                destination_site_label, 'Destination site label')[1]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if origin_key is not None:
            clauses.append('origin_key=?')
            params.append(origin_key)
        if destination_key is not None:
            clauses.append('destination_key=?')
            params.append(destination_key)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ROUTES_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, route_id DESC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return [self._public_route(row) for row in rows]

    def list_history(self, tenant_id, route_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only route history events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if route_id is not None:
            route_id = _clean_route_id(route_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise RouteValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if route_id is not None:
            clauses.append('route_id=?')
            params.append(route_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise RouteStorageError(
                    'Route registry storage unavailable') from None
            return [self._event_public(row) for row in rows]

    def list_events(self, tenant_id, route_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (chronological route audit events)."""
        return self.list_history(
            tenant_id, route_id=route_id, action=action, limit=limit,
            offset=offset)

    def list_audit(self, tenant_id, route_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (own-tenant audit-ready history)."""
        return self.list_history(
            tenant_id, route_id=route_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, route_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological history for one own-tenant route id."""
        return self.list_history(
            tenant_id, route_id=route_id, action=action, limit=limit,
            offset=offset)


# Short aliases for callers that use explicit store naming.
PilotRouteRegistryStore = PilotRouteRegistry
RouteRegistry = PilotRouteRegistry

__all__ = [
    'ROUTES_TABLE',
    'EVENTS_TABLE',
    'ROUTE_ID_PREFIX',
    'ROUTE_ID_PATTERN',
    'LIFECYCLE_STATES',
    'EVENT_ACTIONS',
    'ALLOWED_TRANSITIONS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ROUTE_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'MAX_DISTANCE_KM',
    'MAX_TRANSIT_HOURS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'RouteRegistryError',
    'RouteValidationError',
    'RouteNotFoundError',
    'RouteConflictError',
    'RouteStateError',
    'RouteStorageError',
    'PilotRouteRegistry',
    'PilotRouteRegistryStore',
    'RouteRegistry',
]

"""Tenant-scoped pilot geofence registry backend (A387, stdlib only).

Audit of existing site/route/weather/geospatial code before adding this module
(2026-12-22):
- ``pilot_site_registry.py`` (A346) stores tenant site names/regions/timezones/
  capacity/reserve-floor/lifecycle metadata; it has no coordinates, geofence
  definitions, radius/point-in-geofence evaluation or entry/exit events.
- ``pilot_route_registry.py`` (A360) stores caller-labelled route origin/
  destination text labels plus distance/transit metadata; it has no geo
  coordinates, geofence centres/radii or point evaluation.
- ``geospatial.py`` is a read-only fictional dashboard GeoJSON viewport/display
  helper (``point``/``geometry_points``/``in_view``/``features``); it has no
  tenant geofence registry, radius validation, entry/exit event store or
  history queries and is not imported/duplicated here.
- ``mapped_route.py``/``locations.py`` provide schematic corridor screening
  helpers; ``pilot_weather_observations.py`` (A377) stores caller-supplied
  weather observations and ``weather.py``/``road_watch.py`` fetch/assess point
  forecasts. None stores tenant geofence definitions or entry/exit events.
  This module imports only the existing pure spherical distance helper
  ``locations._angular_distance`` and ``locations.EARTH_RADIUS_KM`` rather
  than reimplementing haversine/earth-radius arithmetic; it does not read the
  schematic location catalog or call any site/route/weather provider.

Honesty boundary (caller-supplied values only):
Every geofence label, opaque site/corridor location label, centre latitude/
longitude/radius and evaluated point coordinate is caller-supplied synthetic
input. This module performs deterministic spherical point-in-circle evaluation
only; it NEVER claims live GPS/telematics, real device/vehicle tracking,
surveyed boundaries, geofence compliance or real site/corridor existence.
Public geofence/evaluation/event records carry ``caller_supplied_only=True``
and ``external_calls=0``. Entry/exit events are derived from caller-supplied
coordinates and are not proof of real-world entry/exit. No network, GPS,
provider, email, deployment or external call occurs. Synthetic temp SQLite/
in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``GEOFENCE_FORMAT='atlasiq-pilot-geofence'``,
  ``GEOFENCE_VERSION=1``, ``GEOFENCE_ID_PREFIX='geo_'``,
  ``EVENT_ACTIONS=('geofence_created','geofence_entry','geofence_exit')``,
  ``EVENT_TYPES=('entry','exit')``, ``BOUNDARY_INCLUSIVE=True``,
  coordinate domains latitude -90..90, longitude -180..180, radius
  ``0 < radius_km <= 20000``.
- ``PilotGeofenceRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``GeofenceRegistry``/``PilotGeofenceStore``) stores own-tenant definitions
  and append-only events in private SQLite tables (0600 file / 0700 directory
  via ``prepare_private_sqlite``; ``:memory:`` supported; context manager;
  idempotent close; wiring should use existing private ``pilot.sqlite3``
  backup/restore set without adding a file):
  - ``pilot_geofences``: composite key ``(tenant_id, geofence_id)``, unique
    natural key ``(tenant_id, label_key)``, bounded label-only label and opaque
    site/corridor ``location_label``, bounded finite centre_lat/center_lon and
    positive radius_km, created_at/created_by metadata. No contact/email/phone/
    price/cost/notes/telematics-provider/live-tracking columns exist; SQLite
    triggers reject UPDATE and DELETE (definitions are immutable/retained).
  - ``pilot_geofence_events``: append-only chronological audit/event history
    (no-UPDATE/no-DELETE triggers) for ``geofence_created``,
    ``geofence_entry`` and ``geofence_exit`` with tenant/geofence/action/actor/
    at and safe structural JSON detail (definition summary or typed entry/exit
    coordinate evaluation snapshot).
- Pure ``evaluate_point_in_geofence(lat, lon, *, center_lat, center_lon,
  radius_km)`` validates finite bounded coordinates and positive radius,
  computes deterministic spherical distance in km using existing
  ``locations._angular_distance``/``EARTH_RADIUS_KM`` and returns normalized
  point/centre/radius, ``distance_km``, ``inside = distance_km <= radius_km``
  (boundary inclusive) and ``boundary_inclusive=True``. Pure helper
  ``distance_between_points_km(lat, lon, other_lat, other_lon)`` is exported
  for deterministic distance tests/composition.
- ``create_geofence(tenant_id, *, label, location_label, center_lat,
  center_lon, radius_km, actor=None, geofence_id=None, at=None)`` validates
  clean bounded secret-free labels/actor, coordinates/radius, optional
  explicit id and injectable/explicit aware ``at``; generates ``geo_`` + 24
  hex ids via optional ``id_generator(prefix)`` with 5-attempt collision
  retry; duplicate natural label (casefolded) or explicit duplicate id in a
  tenant raises fixed ``GeofenceConflictError`` with no mutation; same ids/
  labels are independent across tenants; appends a ``geofence_created`` event
  atomically. Public geofence keys are ``geofence_id``, ``tenant_id``,
  ``label``, ``location_label``, ``center_lat``, ``center_lon``,
  ``radius_km``, ``created_at``, ``created_by``, ``caller_supplied_only``
  (True) and ``external_calls`` (0).
- ``get_geofence(tenant_id, geofence_id)`` returns own public definition or
  ``None`` (foreign/missing). ``list_geofences(tenant_id, *, label=None,
  location_label=None, limit=200, offset=0)`` returns own definitions ordered
  ``label_key ASC, geofence_id ASC`` with validated casefold label / exact
  opaque location filters and strict bounded pagination (``{'items', 'count'}``).
- ``evaluate_geofence_point(tenant_id, geofence_id, *, lat, lon)`` fetches an
  own-tenant definition (missing/foreign raises generic
  ``GeofenceNotFoundError('Geofence not found')``) and returns definition
  identity/labels/centre/radius plus evaluated point, ``distance_km``,
  ``inside``, ``boundary_inclusive=True``, ``caller_supplied_only=True`` and
  ``external_calls=0``; read-only/no clock.
- ``record_geofence_event(tenant_id, geofence_id, *, event_type, lat, lon,
  actor=None, at=None)`` validates ``event_type`` in ``entry``/``exit``,
  caller-supplied coordinates and actor, uses explicit aware ``at`` or the
  injected clock, evaluates point-in-geofence on the own-tenant definition,
  requires an ``entry`` coordinate to be inside and an ``exit`` coordinate to
  be outside (boundary is inside, so exit at exact boundary is rejected with
  fixed validation error), and atomically appends a ``geofence_entry`` or
  ``geofence_exit`` audit event. Returns typed event keys ``event_id``,
  ``tenant_id``, ``geofence_id``, ``event_type``, ``geofence_label``,
  ``location_label``, ``lat``, ``lon``, ``inside``, ``distance_km``,
  ``occurred_at``, ``recorded_by``, ``caller_supplied_only`` and
  ``external_calls``. No event is stored for invalid/inconsistent points.
- ``list_event_history(tenant_id, *, geofence_id=None, event_type=None,
  limit=200, offset=0)`` returns own-tenant typed entry/exit event records
  newest-first (``event_id DESC``) with validated geofence/type filters and
  strict bounded pagination; ``list_events``/``list_history``/``list_audit(
  tenant_id, *, geofence_id=None, action=None, limit=200, offset=0)`` returns
  own-tenant chronological append-only audit rows (``event_id ASC``) for all
  actions with event keys ``event_id``, ``tenant_id``, ``geofence_id``,
  ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every definition/event/read/write/audit query
  filters by tenant_id; same ids/labels can exist independently across
  tenants; foreign/missing reads return None/empty/generic not-found; all
  validation/conflict/notfound/storage/clock/id-generator errors are fixed
  bounded secret-free messages that never echo raw inputs. Injected clock
  accepts aware datetime/ISO-8601/epoch seconds normalized UTC microseconds;
  bad clocks fail closed. Only stdlib plus existing ``locations`` distance
  helper/radius and ``prepare_private_sqlite`` are imported. No live GPS/
  telematics/real-location claim, external call, email or notification
  sending. Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

from .locations import EARTH_RADIUS_KM, _angular_distance
from .tenant_auth import prepare_private_sqlite

GEOFENCE_FORMAT = 'atlasiq-pilot-geofence'
GEOFENCE_VERSION = 1
GEOFENCE_TABLE = 'pilot_geofences'
EVENTS_TABLE = 'pilot_geofence_events'
GEOFENCE_ID_PREFIX = 'geo_'
GEOFENCE_ID_BYTES = 12
GEOFENCE_ID_PATTERN = r'^geo_[0-9a-f]{24}$'
_GEOFENCE_ID_RE = re.compile(GEOFENCE_ID_PATTERN)
LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
_LABEL_RE = re.compile(LABEL_PATTERN)
EVENT_ACTIONS = ('geofence_created', 'geofence_entry', 'geofence_exit')
EVENT_TYPES = ('entry', 'exit')
BOUNDARY_INCLUSIVE = True
MIN_LATITUDE = -90.0
MAX_LATITUDE = 90.0
MIN_LONGITUDE = -180.0
MAX_LONGITUDE = 180.0
MAX_RADIUS_KM = 20000.0
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5
CALLER_SUPPLIED_ONLY_NOTICE = (
    'Caller-supplied synthetic geofence values/coordinates only; not live GPS, '
    'telematics or real-location tracking.'
)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {GEOFENCE_TABLE} (
    tenant_id TEXT NOT NULL,
    geofence_id TEXT NOT NULL,
    label TEXT NOT NULL,
    label_key TEXT NOT NULL,
    location_label TEXT NOT NULL,
    center_lat REAL NOT NULL CHECK(center_lat >= -90.0 AND center_lat <= 90.0),
    center_lon REAL NOT NULL CHECK(center_lon >= -180.0 AND center_lon <= 180.0),
    radius_km REAL NOT NULL CHECK(radius_km > 0.0 AND radius_km <= 20000.0),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, geofence_id),
    UNIQUE(tenant_id, label_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_geofences_tenant
    ON {GEOFENCE_TABLE}(tenant_id, label_key, geofence_id);
CREATE INDEX IF NOT EXISTS idx_pilot_geofences_location
    ON {GEOFENCE_TABLE}(tenant_id, location_label, label_key);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    geofence_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'geofence_created', 'geofence_entry', 'geofence_exit')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_geofence_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_geofences_no_update
    BEFORE UPDATE ON {GEOFENCE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot geofences are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_geofences_no_delete
    BEFORE DELETE ON {GEOFENCE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot geofences are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_geofence_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot geofence events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_geofence_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot geofence events are append-only'); END;
"""


class GeofenceError(ValueError):
    """Safe base error for geofence registry operations."""


class GeofenceValidationError(GeofenceError):
    """Invalid identifier/label/coordinate/radius/event/query/clock input."""


class GeofenceNotFoundError(GeofenceError):
    """Generic own-tenant geofence-not-found error (foreign/missing alike)."""


class GeofenceConflictError(GeofenceError):
    """Duplicate natural label or explicit geofence id in the caller tenant."""


class GeofenceStorageError(GeofenceError):
    """Private geofence storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise GeofenceValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise GeofenceValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    value = _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)
    if _SECRET_TEXT.search(value):
        raise GeofenceValidationError(
            'tenant_id must not contain secret-like values')
    return value


def _clean_actor(value):
    if value is None:
        return 'system'
    value = _clean_text(value, 'actor', MAX_ACTOR_LENGTH)
    if _SECRET_TEXT.search(value):
        raise GeofenceValidationError(
            'actor must not contain secret-like values')
    return value


def _clean_geofence_id(value):
    if (not isinstance(value, str)
            or not _GEOFENCE_ID_RE.fullmatch(value)):
        raise GeofenceValidationError('geofence_id is invalid')
    return value


def _clean_label(value, label):
    if (not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH
            or not _LABEL_RE.fullmatch(value)):
        raise GeofenceValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise GeofenceValidationError(
            label + ' must not contain secret-like values')
    return value


def _clean_number(value, label, minimum, maximum, *, positive=False):
    if (isinstance(value, bool)
            or not isinstance(value, (int, float))):
        raise GeofenceValidationError(
            label + ' must be a finite number in range')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise GeofenceValidationError(
            label + ' must be a finite number in range') from None
    if (not math.isfinite(number) or number < minimum
            or number > maximum or (positive and number <= 0.0)):
        raise GeofenceValidationError(
            label + ' must be a finite number in range')
    return number


def _clean_lat(value, label='lat'):
    return _clean_number(value, label, MIN_LATITUDE, MAX_LATITUDE)


def _clean_lon(value, label='lon'):
    return _clean_number(value, label, MIN_LONGITUDE, MAX_LONGITUDE)


def _clean_radius(value):
    return _clean_number(
        value, 'radius_km', 0.0, MAX_RADIUS_KM, positive=True)


def _clean_event_type(value):
    if not isinstance(value, str) or value not in EVENT_TYPES:
        raise GeofenceValidationError(
            'event_type must be one of: ' + ', '.join(EVENT_TYPES))
    return value


def _clean_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise GeofenceValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise GeofenceValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise GeofenceValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
    return limit, offset


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def distance_between_points_km(lat, lon, other_lat, other_lon):
    """Pure spherical distance using existing locations helper/radius."""
    lat = _clean_lat(lat, 'lat')
    lon = _clean_lon(lon, 'lon')
    other_lat = _clean_lat(other_lat, 'center_lat')
    other_lon = _clean_lon(other_lon, 'center_lon')
    return EARTH_RADIUS_KM * _angular_distance(
        lat, lon, other_lat, other_lon)


def evaluate_point_in_geofence(lat, lon, *, center_lat, center_lon,
                               radius_km):
    """Pure deterministic spherical point-in-circle evaluation."""
    lat = _clean_lat(lat, 'lat')
    lon = _clean_lon(lon, 'lon')
    center_lat = _clean_lat(center_lat, 'center_lat')
    center_lon = _clean_lon(center_lon, 'center_lon')
    radius_km = _clean_radius(radius_km)
    distance_km = EARTH_RADIUS_KM * _angular_distance(
        lat, lon, center_lat, center_lon)
    return {
        'lat': lat,
        'lon': lon,
        'center_lat': center_lat,
        'center_lon': center_lon,
        'radius_km': radius_km,
        'distance_km': distance_km,
        'inside': distance_km <= radius_km,
        'boundary_inclusive': BOUNDARY_INCLUSIVE,
    }


class PilotGeofenceRegistry:
    """Private SQLite-backed tenant-scoped geofence definition/event registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise GeofenceValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise GeofenceValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise GeofenceValidationError('id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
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
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            self._db = None
            self._closed = True
            raise GeofenceStorageError(
                'Geofence storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise GeofenceStorageError('Geofence storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_moment(self, at):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise GeofenceError('Geofence clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise GeofenceError('Geofence clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise GeofenceValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_geofence_id(self):
        if self._id_generator is None:
            return GEOFENCE_ID_PREFIX + secrets.token_hex(
                GEOFENCE_ID_BYTES)
        try:
            value = self._id_generator(GEOFENCE_ID_PREFIX)
        except Exception:
            raise GeofenceError(
                'Geofence id generator is invalid') from None
        if (not isinstance(value, str)
                or not _GEOFENCE_ID_RE.fullmatch(value)):
            raise GeofenceError('Geofence id generator is invalid')
        return value

    @staticmethod
    def _fetch_geofence_locked(db, tenant_id, geofence_id):
        try:
            return db.execute(
                'SELECT * FROM ' + GEOFENCE_TABLE +
                ' WHERE tenant_id=? AND geofence_id=?',
                (tenant_id, geofence_id)).fetchone()
        except sqlite3.Error:
            raise GeofenceStorageError(
                'Geofence storage unavailable') from None

    @staticmethod
    def _fetch_by_label_locked(db, tenant_id, label_key):
        try:
            return db.execute(
                'SELECT * FROM ' + GEOFENCE_TABLE +
                ' WHERE tenant_id=? AND label_key=?',
                (tenant_id, label_key)).fetchone()
        except sqlite3.Error:
            raise GeofenceStorageError(
                'Geofence storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, geofence_id, action, actor, at,
                             detail):
        try:
            cursor = db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,geofence_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, geofence_id, action, actor, at,
                 _canonical_json(detail)))
            row = db.execute(
                'SELECT * FROM ' + EVENTS_TABLE + ' WHERE event_id=?',
                (cursor.lastrowid,)).fetchone()
        except sqlite3.Error:
            raise GeofenceStorageError(
                'Geofence storage unavailable') from None
        return PilotGeofenceRegistry._audit_event_record(row)

    @staticmethod
    def _public_geofence(row):
        return {
            'geofence_id': row['geofence_id'],
            'tenant_id': row['tenant_id'],
            'label': row['label'],
            'location_label': row['location_label'],
            'center_lat': float(row['center_lat']),
            'center_lon': float(row['center_lon']),
            'radius_km': float(row['radius_km']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'caller_supplied_only': True,
            'external_calls': 0,
        }

    @staticmethod
    def _decode_detail(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise GeofenceStorageError(
                'Geofence storage unavailable') from None
        if not isinstance(detail, dict):
            raise GeofenceStorageError('Geofence storage unavailable')
        return detail

    @classmethod
    def _audit_event_record(cls, row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'geofence_id': row['geofence_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': cls._decode_detail(row),
        }

    @classmethod
    def _typed_event_record(cls, row):
        detail = cls._decode_detail(row)
        required = {
            'event_type', 'geofence_label', 'location_label', 'lat', 'lon',
            'inside', 'distance_km',
        }
        if (row['action'] not in ('geofence_entry', 'geofence_exit')
                or set(detail) != required
                or detail['event_type'] not in EVENT_TYPES
                or not isinstance(detail['geofence_label'], str)
                or not isinstance(detail['location_label'], str)
                or not isinstance(detail['inside'], bool)):
            raise GeofenceStorageError('Geofence storage unavailable')
        for key in ('lat', 'lon', 'distance_km'):
            value = detail[key]
            if (isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))):
                raise GeofenceStorageError('Geofence storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'geofence_id': row['geofence_id'],
            'event_type': detail['event_type'],
            'geofence_label': detail['geofence_label'],
            'location_label': detail['location_label'],
            'lat': float(detail['lat']),
            'lon': float(detail['lon']),
            'inside': detail['inside'],
            'distance_km': float(detail['distance_km']),
            'occurred_at': row['at'],
            'recorded_by': row['actor'],
            'caller_supplied_only': True,
            'external_calls': 0,
        }

    def create_geofence(self, tenant_id, *, label, location_label,
                        center_lat, center_lon, radius_km, actor=None,
                        geofence_id=None, at=None):
        """Create one immutable own-tenant caller-supplied geofence definition."""
        tenant_id = _clean_tenant_id(tenant_id)
        label = _clean_label(label, 'label')
        location_label = _clean_label(location_label, 'location_label')
        center_lat = _clean_lat(center_lat, 'center_lat')
        center_lon = _clean_lon(center_lon, 'center_lon')
        radius_km = _clean_radius(radius_km)
        actor = _clean_actor(actor)
        explicit_id = geofence_id is not None
        if explicit_id:
            geofence_id = _clean_geofence_id(geofence_id)
        label_key = label.casefold()
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (geofence_id if explicit_id
                             else self._new_geofence_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    duplicate = self._fetch_by_label_locked(
                        self._db, tenant_id, label_key)
                    if duplicate is not None:
                        self._db.rollback()
                        raise GeofenceConflictError(
                            'A geofence with this label already exists')
                    existing = self._fetch_geofence_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise GeofenceConflictError(
                                'Geofence already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + GEOFENCE_TABLE +
                        '(tenant_id,geofence_id,label,label_key,'
                        'location_label,center_lat,center_lon,radius_km,'
                        'created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, candidate, label, label_key,
                         location_label, center_lat, center_lon, radius_km,
                         stamp, actor))
                    detail = {
                        'label': label,
                        'location_label': location_label,
                        'center_lat': center_lat,
                        'center_lon': center_lon,
                        'radius_km': radius_km,
                    }
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'geofence_created',
                        actor, stamp, detail)
                    row = self._fetch_geofence_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    return self._public_geofence(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise GeofenceConflictError(
                            'Geofence already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise GeofenceStorageError(
                        'Geofence storage unavailable') from None
                except GeofenceError:
                    self._rollback_quietly()
                    raise
            raise GeofenceStorageError('Could not allocate geofence id')

    def get_geofence(self, tenant_id, geofence_id):
        """Return one own-tenant geofence definition or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        geofence_id = _clean_geofence_id(geofence_id)
        with self._lock:
            self._require_open()
            row = self._fetch_geofence_locked(
                self._db, tenant_id, geofence_id)
            return None if row is None else self._public_geofence(row)

    def list_geofences(self, tenant_id, *, label=None, location_label=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant geofences ordered label key then geofence id."""
        tenant_id = _clean_tenant_id(tenant_id)
        label_key = None
        if label is not None:
            label = _clean_label(label, 'label')
            label_key = label.casefold()
        if location_label is not None:
            location_label = _clean_label(location_label, 'location_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if label_key is not None:
            clauses.append('label_key=?')
            params.append(label_key)
        if location_label is not None:
            clauses.append('location_label=?')
            params.append(location_label)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + GEOFENCE_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY label_key ASC, geofence_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise GeofenceStorageError(
                    'Geofence storage unavailable') from None
            items = [self._public_geofence(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def evaluate_geofence_point(self, tenant_id, geofence_id, *, lat, lon):
        """Evaluate a caller-supplied point against an own-tenant geofence."""
        tenant_id = _clean_tenant_id(tenant_id)
        geofence_id = _clean_geofence_id(geofence_id)
        lat = _clean_lat(lat, 'lat')
        lon = _clean_lon(lon, 'lon')
        with self._lock:
            self._require_open()
            row = self._fetch_geofence_locked(
                self._db, tenant_id, geofence_id)
        if row is None:
            raise GeofenceNotFoundError('Geofence not found')
        evaluation = evaluate_point_in_geofence(
            lat, lon, center_lat=float(row['center_lat']),
            center_lon=float(row['center_lon']),
            radius_km=float(row['radius_km']))
        return {
            'geofence_id': row['geofence_id'],
            'tenant_id': row['tenant_id'],
            'label': row['label'],
            'location_label': row['location_label'],
            'center_lat': evaluation['center_lat'],
            'center_lon': evaluation['center_lon'],
            'radius_km': evaluation['radius_km'],
            'lat': evaluation['lat'],
            'lon': evaluation['lon'],
            'distance_km': evaluation['distance_km'],
            'inside': evaluation['inside'],
            'boundary_inclusive': BOUNDARY_INCLUSIVE,
            'caller_supplied_only': True,
            'external_calls': 0,
        }

    def record_geofence_event(self, tenant_id, geofence_id, *, event_type,
                              lat, lon, actor=None, at=None):
        """Append one deterministic entry/exit event for caller coordinates."""
        tenant_id = _clean_tenant_id(tenant_id)
        geofence_id = _clean_geofence_id(geofence_id)
        event_type = _clean_event_type(event_type)
        lat = _clean_lat(lat, 'lat')
        lon = _clean_lon(lon, 'lon')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_geofence_locked(
                    self._db, tenant_id, geofence_id)
                if row is None:
                    self._db.rollback()
                    raise GeofenceNotFoundError('Geofence not found')
                evaluation = evaluate_point_in_geofence(
                    lat, lon, center_lat=float(row['center_lat']),
                    center_lon=float(row['center_lon']),
                    radius_km=float(row['radius_km']))
                inside = evaluation['inside']
                if event_type == 'entry' and not inside:
                    self._db.rollback()
                    raise GeofenceValidationError(
                        'Entry event requires a point inside the geofence')
                if event_type == 'exit' and inside:
                    self._db.rollback()
                    raise GeofenceValidationError(
                        'Exit event requires a point outside the geofence')
                action = ('geofence_entry' if event_type == 'entry'
                          else 'geofence_exit')
                detail = {
                    'event_type': event_type,
                    'geofence_label': row['label'],
                    'location_label': row['location_label'],
                    'lat': evaluation['lat'],
                    'lon': evaluation['lon'],
                    'inside': inside,
                    'distance_km': evaluation['distance_km'],
                }
                event = self._append_event_locked(
                    self._db, tenant_id, geofence_id, action, actor, stamp,
                    detail)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise GeofenceStorageError(
                    'Geofence storage unavailable') from None
            except GeofenceError:
                self._rollback_quietly()
                raise
            event_row = {
                'event_id': event['event_id'],
                'tenant_id': tenant_id,
                'geofence_id': geofence_id,
                'action': action,
                'actor': actor,
                'at': stamp,
                'detail': _canonical_json(detail),
            }
            return self._typed_event_record(event_row)

    def list_event_history(self, tenant_id, *, geofence_id=None,
                           event_type=None, limit=DEFAULT_QUERY_LIMIT,
                           offset=0):
        """List newest-first own-tenant typed entry/exit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if geofence_id is not None:
            geofence_id = _clean_geofence_id(geofence_id)
        if event_type is not None:
            event_type = _clean_event_type(event_type)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?',
                   "action IN ('geofence_entry','geofence_exit')"]
        params = [tenant_id]
        if geofence_id is not None:
            clauses.append('geofence_id=?')
            params.append(geofence_id)
        if event_type is not None:
            clauses.append('action=?')
            params.append('geofence_' + event_type)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id DESC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise GeofenceStorageError(
                    'Geofence storage unavailable') from None
            return {'items': [self._typed_event_record(row) for row in rows],
                    'count': len(rows)}

    def list_events(self, tenant_id, *, geofence_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only audit/event rows."""
        tenant_id = _clean_tenant_id(tenant_id)
        if geofence_id is not None:
            geofence_id = _clean_geofence_id(geofence_id)
        if action is not None:
            action = _clean_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if geofence_id is not None:
            clauses.append('geofence_id=?')
            params.append(geofence_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise GeofenceStorageError(
                    'Geofence storage unavailable') from None
            return {'items': [self._audit_event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


GeofenceRegistry = PilotGeofenceRegistry
PilotGeofenceStore = PilotGeofenceRegistry

__all__ = [
    'BOUNDARY_INCLUSIVE',
    'CALLER_SUPPLIED_ONLY_NOTICE',
    'DEFAULT_QUERY_LIMIT',
    'EARTH_RADIUS_KM',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'EVENT_TYPES',
    'GEOFENCE_TABLE',
    'GEOFENCE_FORMAT',
    'GEOFENCE_ID_BYTES',
    'GEOFENCE_ID_PATTERN',
    'GEOFENCE_ID_PREFIX',
    'GEOFENCE_VERSION',
    'GeofenceConflictError',
    'GeofenceError',
    'GeofenceNotFoundError',
    'GeofenceRegistry',
    'GeofenceStorageError',
    'GeofenceValidationError',
    'LABEL_PATTERN',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_LATITUDE',
    'MAX_LONGITUDE',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_RADIUS_KM',
    'MAX_TENANT_ID_LENGTH',
    'MIN_LATITUDE',
    'MIN_LONGITUDE',
    'PilotGeofenceRegistry',
    'PilotGeofenceStore',
    'distance_between_points_km',
    'evaluate_point_in_geofence',
]

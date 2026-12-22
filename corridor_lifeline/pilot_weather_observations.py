"""Tenant-scoped pilot weather observation registry backend (A377).

Audit of existing weather/disruption/availability/data-quality code before
adding this module (2026-12-21):
- ``weather.py`` fetches live point forecasts from Open-Meteo/ECMWF over the
  network and ``road_watch.py`` evaluates those forecast hours against fixed
  road-watch rain/wind thresholds. Neither stores tenant-scoped caller-supplied
  weather observations, condition/source labels, bounded wind/rain/temperature
  fields, caller-supplied threshold snapshots, latest-observation queries or
  breach history; this module imports/calls neither and makes no network,
  forecast or live-feed claim.
- ``pilot_corridor_disruptions.py`` (A374) stores caller-labelled corridor
  disruption timelines/lifecycle; ``pilot_incident_downtime.py`` (A376) and
  ``pilot_incidents.py`` (A321) store incident/downtime records and timers;
  none stores weather observations or threshold-breach metrics.
- ``pilot_availability.py`` (A325) evaluates synthetic availability windows;
  ``pilot_data_quality.py`` (A319) checks fuel-reading completeness/freshness/
  range/anomaly and ``pilot_fuel_forecast.py`` (A353) forecasts fuel usage
  from daily litres. None is a per-observation weather registry with
  caller-supplied thresholds and breach history. No duplicate capability was
  found, so A377 adds ONE standalone module + NEW tests only; no existing
  file is edited.

Honesty boundary (caller-supplied synthetic data only):
Every observation has caller-supplied ``location_label`` (site or corridor
label), ``condition_label``, ``source_label`` and numeric wind/rain/temperature
values plus caller-supplied thresholds. The module NEVER fetches weather,
claims real weather data, validates a real station/site or presents a live
feed; public records carry ``caller_supplied_only=True`` and
``external_calls=0``. ``condition_label``/``source_label`` are opaque bounded
labels only, never links, verified facts or contact channels. Synthetic temp
SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``WEATHER_OBSERVATION_FORMAT='atlasiq-pilot-weather-observation'``,
  ``WEATHER_OBSERVATION_VERSION=1``, ``OBSERVATION_ID_PREFIX='wxo_'``,
  ``THRESHOLD_METRICS=('wind_kmh','rain_mm','temperature_c')``,
  ``EVENT_ACTIONS=('observation_recorded',)``, bounded numeric domains
  ``WIND_KMH 0..500``, ``RAIN_MM 0..2000``, ``TEMPERATURE_C -100..70`` and
  ``CALLER_SUPPLIED_ONLY_NOTICE``.
- ``PilotWeatherObservationRegistry(path, *, now=None, id_generator=None)``
  (aliases ``WeatherObservationRegistry``/``WeatherObservationStore``/
  ``PilotWeatherObservationStore``)
  stores own-tenant append-only observations and events in private SQLite
  tables (0600 file / 0700 directory via ``prepare_private_sqlite``;
  ``:memory:`` supported; context manager; idempotent close; wiring should use
  existing private ``pilot.sqlite3`` backup/restore set):
  - ``pilot_weather_observations``: composite key ``(tenant_id,
    observation_id)`` with label-only location/condition/source, UTC
    microsecond observed_at/recorded_at, recorded_by, bounded finite numeric
    wind_kmh/rain_mm/temperature_c and nullable caller-supplied threshold
    columns. No coordinates, provider URLs, live-feed payloads, customer/
    contact/email/phone/pricing/notes/free-text columns exist; SQLite triggers
    reject UPDATE and DELETE (observations are immutable/retained).
  - ``pilot_weather_observation_events``: append-only chronological audit
    history (no-UPDATE/no-DELETE triggers) for ``observation_recorded`` with
    tenant/observation/action/actor/at and safe structural JSON detail
    (labels, observed time, numeric values, threshold snapshot, breach
    metrics only).
- Pure ``evaluate_threshold_breaches(wind_kmh, rain_mm, temperature_c,
  thresholds)`` validates all values and caller-supplied thresholds (dict
  subset of ``THRESHOLD_METRICS``; unknown keys/bad numbers rejected; omitted
  metrics have ``None`` threshold and never breach — no defaults invented) and
  deterministically returns normalized ``thresholds`` (all three keys,
  float/None), inclusive ``breach_flags`` (``value >= threshold`` only when a
  threshold exists), ordered ``breach_metrics`` (THRESHOLD_METRICS order),
  ``any_breach`` and ``breach_count``. No clock, I/O or external lookup.
- ``record_observation(tenant_id, *, location_label, condition_label,
  source_label, wind_kmh, rain_mm, temperature_c, thresholds,
  observed_at=None, actor=None, observation_id=None, at=None)`` records one
  immutable own-tenant observation: all labels
  are bounded secret-free label strings, actor defaults ``system``, numbers
  are bounded finite int/float (bools/strings/NaN/inf/out-of-range rejected),
  ``thresholds`` is a caller-supplied dict (may be empty; unknown keys and
  bad values rejected), and ``observed_at`` defaults to explicit/injected
  clock instant but may be an earlier aware timestamp (future observations
  relative to the record clock are rejected). Generates ``wxo_`` + 24 hex ids
  (optional deterministic ``id_generator(prefix)`` with 5-attempt collision
  retry) and appends an ``observation_recorded`` event atomically. Explicit
  duplicate observation id in the same tenant raises
  ``WeatherObservationConflictError('Weather observation already exists')``;
  same ids/labels are independent across tenants.
- Public observation keys are ``observation_id``, ``tenant_id``,
  ``location_label``, ``condition_label``, ``source_label``, ``observed_at``,
  ``recorded_at``, ``recorded_by``, ``wind_kmh``, ``rain_mm``,
  ``temperature_c``, ``thresholds``, ``breach_flags``, ``breach_metrics``,
  ``any_breach``, ``breach_count``, ``caller_supplied_only`` (True) and
  ``external_calls`` (0). Threshold breach flags are recomputed
  deterministically from stored values and caller-supplied threshold snapshot
  on every read (never stale).
- ``get_observation(tenant_id, observation_id)`` returns own public record or
  ``None`` (foreign/missing). ``list_observations(tenant_id, *,
  location_label=None, condition_label=None, source_label=None, breached=None,
  limit=200, offset=0)`` returns own observations newest-first
  (``observed_at DESC, recorded_at DESC, observation_id DESC``) with validated
  optional label filters, strict-boolean breached filter and strict bounded
  pagination (``{'items': [...], 'count': n}``). ``latest_observation(
  tenant_id, *, location_label=None)`` returns the latest own observation
  (newest ordering above, optional location filter) or ``None``; latest means
  latest caller-supplied ``observed_at``/recording order, never a live feed.
  ``breach_history(tenant_id, *, location_label=None, metric=None,
  limit=200, offset=0)`` returns newest-first own observations with
  ``any_breach=True``, optional location and breached-metric filter
  (``wind_kmh``/``rain_mm``/``temperature_c``) and strict pagination.
- ``list_events(tenant_id, *, observation_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events with validated filters and strict
  pagination; event keys are ``event_id``, ``tenant_id``, ``observation_id``,
  ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every read/write/audit query filters by tenant_id;
  same ids/labels may exist independently across tenants; foreign/missing
  reads return None/empty; all validation/conflict/storage/clock/id-generator
  errors are fixed bounded secret-free messages that never echo raw inputs.
  Injected clock accepts aware datetime/ISO-8601/epoch seconds normalized UTC
  microseconds; bad clocks fail closed. Only stdlib plus
  ``prepare_private_sqlite`` are imported. No external calls, live weather
  feed, email or notification sending; labels/caller-supplied values only.
  Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

WEATHER_OBSERVATION_FORMAT = 'atlasiq-pilot-weather-observation'
WEATHER_OBSERVATION_VERSION = 1
OBSERVATIONS_TABLE = 'pilot_weather_observations'
EVENTS_TABLE = 'pilot_weather_observation_events'
OBSERVATION_ID_PREFIX = 'wxo_'
OBSERVATION_ID_BYTES = 12
OBSERVATION_ID_PATTERN = r'^wxo_[0-9a-f]{24}$'
_OBSERVATION_ID_RE = re.compile(OBSERVATION_ID_PATTERN)
LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
_LABEL_RE = re.compile(LABEL_PATTERN)
THRESHOLD_METRICS = ('wind_kmh', 'rain_mm', 'temperature_c')
EVENT_ACTIONS = ('observation_recorded',)
WIND_KMH_MIN = 0.0
WIND_KMH_MAX = 500.0
RAIN_MM_MIN = 0.0
RAIN_MM_MAX = 2000.0
TEMPERATURE_C_MIN = -100.0
TEMPERATURE_C_MAX = 70.0
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5
CALLER_SUPPLIED_ONLY_NOTICE = (
    'Caller-supplied synthetic observations only; not real weather data or a '
    'live feed.'
)
_NUMERIC_BOUNDS = {
    'wind_kmh': (WIND_KMH_MIN, WIND_KMH_MAX),
    'rain_mm': (RAIN_MM_MIN, RAIN_MM_MAX),
    'temperature_c': (TEMPERATURE_C_MIN, TEMPERATURE_C_MAX),
}
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {OBSERVATIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    location_label TEXT NOT NULL,
    condition_label TEXT NOT NULL,
    source_label TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    wind_kmh REAL NOT NULL CHECK(wind_kmh >= 0.0 AND wind_kmh <= 500.0),
    rain_mm REAL NOT NULL CHECK(rain_mm >= 0.0 AND rain_mm <= 2000.0),
    temperature_c REAL NOT NULL CHECK(temperature_c >= -100.0 AND temperature_c <= 70.0),
    wind_threshold_kmh REAL CHECK(
        wind_threshold_kmh IS NULL
        OR (wind_threshold_kmh >= 0.0 AND wind_threshold_kmh <= 500.0)),
    rain_threshold_mm REAL CHECK(
        rain_threshold_mm IS NULL
        OR (rain_threshold_mm >= 0.0 AND rain_threshold_mm <= 2000.0)),
    temperature_threshold_c REAL CHECK(
        temperature_threshold_c IS NULL
        OR (temperature_threshold_c >= -100.0 AND temperature_threshold_c <= 70.0)),
    PRIMARY KEY(tenant_id, observation_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_weather_observations_tenant_time
    ON {OBSERVATIONS_TABLE}(tenant_id, observed_at DESC, recorded_at DESC,
                            observation_id DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_weather_observations_location
    ON {OBSERVATIONS_TABLE}(tenant_id, location_label, observed_at DESC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('observation_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_weather_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_weather_observations_no_update
    BEFORE UPDATE ON {OBSERVATIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot weather observations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weather_observations_no_delete
    BEFORE DELETE ON {OBSERVATIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot weather observations are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weather_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot weather observation events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weather_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot weather observation events are append-only'); END;
"""


class WeatherObservationError(ValueError):
    """Safe base error for weather observation registry operations."""


class WeatherObservationValidationError(WeatherObservationError):
    """Invalid identifier/label/numeric/threshold/time/query input."""


class WeatherObservationConflictError(WeatherObservationError):
    """Duplicate observation id in the caller tenant."""


class WeatherObservationStorageError(WeatherObservationError):
    """Private weather observation storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise WeatherObservationValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise WeatherObservationValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    value = _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)
    if _SECRET_TEXT.search(value):
        raise WeatherObservationValidationError(
            'tenant_id must not contain secret-like values')
    return value


def _clean_actor(value):
    if value is None:
        return 'system'
    value = _clean_text(value, 'actor', MAX_ACTOR_LENGTH)
    if _SECRET_TEXT.search(value):
        raise WeatherObservationValidationError(
            'actor must not contain secret-like values')
    return value


def _clean_observation_id(value):
    if (not isinstance(value, str)
            or not _OBSERVATION_ID_RE.fullmatch(value)):
        raise WeatherObservationValidationError('observation_id is invalid')
    return value


def _clean_label(value, label):
    if (not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH
            or not _LABEL_RE.fullmatch(value)):
        raise WeatherObservationValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise WeatherObservationValidationError(
            label + ' must not contain secret-like values')
    return value


def _clean_number(value, label, bounds_key=None):
    low, high = _NUMERIC_BOUNDS[bounds_key or label]
    if (isinstance(value, bool)
            or not isinstance(value, (int, float))):
        raise WeatherObservationValidationError(
            label + ' must be a finite number from %g to %g' % (low, high))
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise WeatherObservationValidationError(
            label + ' must be a finite number from %g to %g'
            % (low, high)) from None
    if not math.isfinite(number) or number < low or number > high:
        raise WeatherObservationValidationError(
            label + ' must be a finite number from %g to %g' % (low, high))
    return number


def _clean_thresholds(thresholds):
    if not isinstance(thresholds, dict):
        raise WeatherObservationValidationError(
            'thresholds must be an object')
    unknown = set(thresholds) - set(THRESHOLD_METRICS)
    if unknown:
        raise WeatherObservationValidationError(
            'thresholds contain an unknown metric')
    normalized = {metric: None for metric in THRESHOLD_METRICS}
    for metric in THRESHOLD_METRICS:
        if metric in thresholds:
            normalized[metric] = _clean_number(
                thresholds[metric], 'thresholds.' + metric, metric)
    return normalized


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise WeatherObservationValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _validate_metric(value):
    if not isinstance(value, str) or value not in THRESHOLD_METRICS:
        raise WeatherObservationValidationError(
            'metric must be one of: ' + ', '.join(THRESHOLD_METRICS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise WeatherObservationValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise WeatherObservationValidationError(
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


def _coerce_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise WeatherObservationValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _threshold_result(wind_kmh, rain_mm, temperature_c, thresholds):
    values = {
        'wind_kmh': wind_kmh,
        'rain_mm': rain_mm,
        'temperature_c': temperature_c,
    }
    breach_flags = {}
    breach_metrics = []
    for metric in THRESHOLD_METRICS:
        threshold = thresholds.get(metric)
        breached = threshold is not None and values[metric] >= threshold
        breach_flags[metric] = breached
        if breached:
            breach_metrics.append(metric)
    return {
        'thresholds': {metric: thresholds.get(metric)
                       for metric in THRESHOLD_METRICS},
        'breach_flags': breach_flags,
        'breach_metrics': breach_metrics,
        'any_breach': bool(breach_metrics),
        'breach_count': len(breach_metrics),
    }


def evaluate_threshold_breaches(wind_kmh, rain_mm, temperature_c, thresholds):
    """Pure deterministic threshold breach flags from caller-supplied values."""
    wind = _clean_number(wind_kmh, 'wind_kmh')
    rain = _clean_number(rain_mm, 'rain_mm')
    temperature = _clean_number(temperature_c, 'temperature_c')
    normalized = _clean_thresholds(thresholds)
    return _threshold_result(wind, rain, temperature, normalized)


class PilotWeatherObservationRegistry:
    """Private SQLite-backed tenant-scoped weather observation registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise WeatherObservationValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise WeatherObservationValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise WeatherObservationValidationError(
                'id_generator must be callable')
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
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable') from None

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
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable')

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
                raise WeatherObservationError(
                    'Weather observation clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise WeatherObservationError(
                    'Weather observation clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise WeatherObservationValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_observation_id(self):
        if self._id_generator is None:
            return OBSERVATION_ID_PREFIX + secrets.token_hex(
                OBSERVATION_ID_BYTES)
        try:
            value = self._id_generator(OBSERVATION_ID_PREFIX)
        except Exception:
            raise WeatherObservationError(
                'Weather observation id generator is invalid') from None
        if (not isinstance(value, str)
                or not _OBSERVATION_ID_RE.fullmatch(value)):
            raise WeatherObservationError(
                'Weather observation id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, observation_id):
        try:
            return db.execute(
                'SELECT * FROM ' + OBSERVATIONS_TABLE +
                ' WHERE tenant_id=? AND observation_id=?',
                (tenant_id, observation_id)).fetchone()
        except sqlite3.Error:
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, observation_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,observation_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, observation_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable') from None

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable') from None
        if not isinstance(detail, dict):
            raise WeatherObservationStorageError(
                'Weather observation storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'observation_id': row['observation_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @classmethod
    def _public_observation(cls, row):
        wind = float(row['wind_kmh'])
        rain = float(row['rain_mm'])
        temperature = float(row['temperature_c'])
        thresholds = {
            'wind_kmh': (None if row['wind_threshold_kmh'] is None
                         else float(row['wind_threshold_kmh'])),
            'rain_mm': (None if row['rain_threshold_mm'] is None
                        else float(row['rain_threshold_mm'])),
            'temperature_c': (
                None if row['temperature_threshold_c'] is None
                else float(row['temperature_threshold_c'])),
        }
        result = _threshold_result(wind, rain, temperature, thresholds)
        return {
            'observation_id': row['observation_id'],
            'tenant_id': row['tenant_id'],
            'location_label': row['location_label'],
            'condition_label': row['condition_label'],
            'source_label': row['source_label'],
            'observed_at': row['observed_at'],
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
            'wind_kmh': wind,
            'rain_mm': rain,
            'temperature_c': temperature,
            'thresholds': result['thresholds'],
            'breach_flags': result['breach_flags'],
            'breach_metrics': result['breach_metrics'],
            'any_breach': result['any_breach'],
            'breach_count': result['breach_count'],
            'caller_supplied_only': True,
            'external_calls': 0,
        }

    def record_observation(self, tenant_id, *, location_label,
                           condition_label, source_label, wind_kmh, rain_mm,
                           temperature_c, thresholds, observed_at=None,
                           actor=None, observation_id=None, at=None):
        """Append one immutable caller-supplied weather observation."""
        tenant_id = _clean_tenant_id(tenant_id)
        location_label = _clean_label(location_label, 'location_label')
        condition_label = _clean_label(condition_label, 'condition_label')
        source_label = _clean_label(source_label, 'source_label')
        wind = _clean_number(wind_kmh, 'wind_kmh')
        rain = _clean_number(rain_mm, 'rain_mm')
        temperature = _clean_number(temperature_c, 'temperature_c')
        normalized_thresholds = _clean_thresholds(thresholds)
        actor = _clean_actor(actor)
        explicit_id = observation_id is not None
        if explicit_id:
            observation_id = _clean_observation_id(observation_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            observed = (moment if observed_at is None
                        else _coerce_instant(
                            observed_at,
                            'observed_at must be a timezone-aware timestamp'))
            if observed > moment:
                raise WeatherObservationValidationError(
                    'observed_at must not be in the future')
            observed_iso = _iso(observed)
            recorded_iso = _iso(moment)
            result = _threshold_result(
                wind, rain, temperature, normalized_thresholds)
            detail = {
                'location_label': location_label,
                'condition_label': condition_label,
                'source_label': source_label,
                'observed_at': observed_iso,
                'wind_kmh': wind,
                'rain_mm': rain,
                'temperature_c': temperature,
                'thresholds': normalized_thresholds,
                'breach_metrics': result['breach_metrics'],
            }
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (observation_id if explicit_id
                             else self._new_observation_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise WeatherObservationConflictError(
                                'Weather observation already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + OBSERVATIONS_TABLE +
                        '(tenant_id,observation_id,location_label,'
                        'condition_label,source_label,observed_at,'
                        'recorded_at,recorded_by,wind_kmh,rain_mm,'
                        'temperature_c,wind_threshold_kmh,'
                        'rain_threshold_mm,temperature_threshold_c)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, candidate, location_label,
                         condition_label, source_label, observed_iso,
                         recorded_iso, actor, wind, rain, temperature,
                         normalized_thresholds['wind_kmh'],
                         normalized_thresholds['rain_mm'],
                         normalized_thresholds['temperature_c']))
                    self._append_event_locked(
                        self._db, tenant_id, candidate,
                        'observation_recorded', actor, recorded_iso, detail)
                    row = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    return self._public_observation(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise WeatherObservationConflictError(
                            'Weather observation already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise WeatherObservationStorageError(
                        'Weather observation storage unavailable') from None
                except WeatherObservationError:
                    self._rollback_quietly()
                    raise
            raise WeatherObservationStorageError(
                'Could not allocate weather observation id')

    def get_observation(self, tenant_id, observation_id):
        """Return one own-tenant observation or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        observation_id = _clean_observation_id(observation_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, observation_id)
            return None if row is None else self._public_observation(row)

    def list_observations(self, tenant_id, *, location_label=None,
                          condition_label=None, source_label=None,
                          breached=None, limit=DEFAULT_QUERY_LIMIT,
                          offset=0):
        """List own-tenant observations newest-first with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if location_label is not None:
            location_label = _clean_label(location_label, 'location_label')
        if condition_label is not None:
            condition_label = _clean_label(
                condition_label, 'condition_label')
        if source_label is not None:
            source_label = _clean_label(source_label, 'source_label')
        if breached is not None and type(breached) is not bool:
            raise WeatherObservationValidationError(
                'breached must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('location_label', location_label),
                ('condition_label', condition_label),
                ('source_label', source_label)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + OBSERVATIONS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY observed_at DESC, recorded_at DESC,'
                    ' observation_id DESC', params).fetchall()
            except sqlite3.Error:
                raise WeatherObservationStorageError(
                    'Weather observation storage unavailable') from None
            items = [self._public_observation(row) for row in rows]
            if breached is not None:
                items = [item for item in items
                         if item['any_breach'] is breached]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def latest_observation(self, tenant_id, *, location_label=None):
        """Return latest own-tenant observation by caller observed_at/record order."""
        tenant_id = _clean_tenant_id(tenant_id)
        if location_label is not None:
            location_label = _clean_label(location_label, 'location_label')
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if location_label is not None:
            clauses.append('location_label=?')
            params.append(location_label)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    'SELECT * FROM ' + OBSERVATIONS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY observed_at DESC, recorded_at DESC,'
                    ' observation_id DESC LIMIT 1', params).fetchone()
            except sqlite3.Error:
                raise WeatherObservationStorageError(
                    'Weather observation storage unavailable') from None
            return None if row is None else self._public_observation(row)

    def breach_history(self, tenant_id, *, location_label=None, metric=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0):
        """Return newest-first own observations with threshold breaches."""
        tenant_id = _clean_tenant_id(tenant_id)
        if location_label is not None:
            location_label = _clean_label(location_label, 'location_label')
        if metric is not None:
            metric = _validate_metric(metric)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if location_label is not None:
            clauses.append('location_label=?')
            params.append(location_label)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + OBSERVATIONS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY observed_at DESC, recorded_at DESC,'
                    ' observation_id DESC', params).fetchall()
            except sqlite3.Error:
                raise WeatherObservationStorageError(
                    'Weather observation storage unavailable') from None
            items = []
            for row in rows:
                item = self._public_observation(row)
                if not item['any_breach']:
                    continue
                if metric is not None and not item['breach_flags'][metric]:
                    continue
                items.append(item)
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_events(self, tenant_id, *, observation_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only observation audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if observation_id is not None:
            observation_id = _clean_observation_id(observation_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if observation_id is not None:
            clauses.append('observation_id=?')
            params.append(observation_id)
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
                raise WeatherObservationStorageError(
                    'Weather observation storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


WeatherObservationRegistry = PilotWeatherObservationRegistry
WeatherObservationStore = PilotWeatherObservationRegistry
PilotWeatherObservationStore = PilotWeatherObservationRegistry

__all__ = [
    'CALLER_SUPPLIED_ONLY_NOTICE',
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'LABEL_PATTERN',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'OBSERVATIONS_TABLE',
    'OBSERVATION_ID_BYTES',
    'OBSERVATION_ID_PATTERN',
    'OBSERVATION_ID_PREFIX',
    'PilotWeatherObservationRegistry',
    'PilotWeatherObservationStore',
    'RAIN_MM_MAX',
    'RAIN_MM_MIN',
    'TEMPERATURE_C_MAX',
    'TEMPERATURE_C_MIN',
    'THRESHOLD_METRICS',
    'WIND_KMH_MAX',
    'WIND_KMH_MIN',
    'WEATHER_OBSERVATION_FORMAT',
    'WEATHER_OBSERVATION_VERSION',
    'WeatherObservationConflictError',
    'WeatherObservationError',
    'WeatherObservationRegistry',
    'WeatherObservationStorageError',
    'WeatherObservationStore',
    'WeatherObservationValidationError',
    'evaluate_threshold_breaches',
]

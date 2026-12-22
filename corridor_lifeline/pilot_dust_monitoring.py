"""Tenant-scoped pilot dust monitoring registry backend (A401, stdlib only).

Audit of related pilot monitoring/weather/quality/alert modules before adding
this module (2026-12-22):
- ``pilot_weather_observations.py`` (A377) stores caller-supplied weather
  observations (wind/rain/temperature) with threshold breaches; it has no
  site/monitor/period dust readings, caller-supplied particulate unit label or
  dust value/threshold rollups.
- ``pilot_noise_monitoring.py`` (A400) stores dB readings with site/monitor/
  period labels, warning/critical thresholds, alerts and dB rollups;
  ``pilot_water_usage.py`` (A397) stores litre readings with meter/period
  labels, thresholds and litre rollups. Neither stores particulate values with
  a caller-supplied unit label or dust-specific rollups.
- ``pilot_data_quality.py`` (A319) evaluates fuel-reading completeness/
  freshness/range; ``pilot_fuel_thresholds.py`` (A345) stores fuel rule state;
  ``pilot_usage_metering.py``/``pilot_usage_alerts.py`` count operational usage
  and quota percentages; ``pilot_availability.py`` (A325),
  ``pilot_corridor_disruptions.py`` (A374) and incident modules cover
  availability/disruptions/incidents. None is a dust monitoring reading
  registry.
- No repo-wide dust/particulate monitoring registry or
  ``pilot_dust_monitoring.py`` existed. This module adds ONE new standalone
  stdlib module + NEW tests only; it edits no existing file (including
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or other lanes) and
  duplicates none of the above domains.

Honesty boundary (caller-supplied labels/values only):
- Readings are **caller-supplied synthetic labels and values only**. This
  module never talks to a dust/particulate monitor, sensor, SCADA/BMS,
  regulator, laboratory or external feed, performs no live monitoring, makes
  no external calls and never claims a real sensor reading, regulatory/
  compliance measurement, exposure assessment, health/legal/safety advice or
  certification. Every public reading carries ``caller_supplied_only=True``,
  ``live_sensor_integration=False``,
  ``regulatory_compliance_claimed=False``, fixed ``caller_supplied_notice``
  and ``external_calls=0``.
- ``unit_label`` is an opaque bounded caller-supplied label (for example a
  synthetic ``ug/m3`` or ``mg/m3`` label) with no allowlist, conversion,
  inference or regulatory meaning. Value and thresholds are compared as raw
  decimals in that same caller-supplied unit; no unit conversion occurs.
- Site/monitor/period/unit labels are bounded secret/PII-free labels; schema
  has no personal, customer, contact, email, phone, address, price, cost,
  currency, licence, free-text, notes, secret/token/password or real sensor/
  device/feed columns. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``DUST_READINGS_TABLE='pilot_dust_monitoring_readings'``,
  ``DUST_EVENTS_TABLE='pilot_dust_monitoring_events'``,
  ``READING_ID_PREFIX='dus_'``, ``READING_ID_PATTERN=r'^dus_[0-9a-f]{24}$'``,
  ``ALERT_LEVELS=('normal','warning','critical')``,
  ``ALERT_FILTER_LEVELS=('warning','critical')``,
  ``EVENT_ACTIONS=('created','alert_raised')``,
  ``GROUP_BYS=('period','site','monitor')``,
  ``MAX_PARTICULATE_VALUE=Decimal('1000000000')``,
  ``MAX_DECIMAL_PLACES=6``, ``DEFAULT_MAX_READINGS_PER_TENANT=5000`` /
  ``HARD_MAX_READINGS_PER_TENANT=10000``, label/period/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotDustMonitoringRegistry(path, *, now=None, id_generator=None,
  max_readings_per_tenant=5000)`` (aliases ``DustMonitoringRegistry``,
  ``PilotDustMonitoringStore``, ``DustMonitoringStore``) persists tables
  ``pilot_dust_monitoring_readings`` and append-only
  ``pilot_dust_monitoring_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore snapshots include both tables
  without a new database file. Reading ids default ``dus_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; optional
  explicit ``reading_id`` must match ``dus_<24 lowercase hex>``. Identity is
  scoped by ``(tenant_id, reading_id)``; the same ids/labels/units may exist
  independently in another tenant. Readings are immutable and retained: SQLite
  triggers reject UPDATE/DELETE on readings and event rows; no update/delete
  method exists.
- ``create_reading(tenant_id, *, site_label, monitor_label, period,
  unit_label, particulate_value, warning_threshold,
  critical_threshold=None, actor=None, at=None, reading_id=None, **extra)``
  rejects unsupported extra contact/price/sensor/device fields with fixed
  ``'Unsupported fields are not accepted'``; validates clean bounded tenant;
  bounded UTF-8/control-free secret/PII-free ``site_label`` (<=160 chars),
  ``monitor_label`` (<=160 chars) and ``unit_label`` (<=64 chars) with
  NFKC/whitespace/casefold filter keys; safe ``period`` identifier
  (``^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$``, secret/PII-free); bounded
  non-negative plain decimals ``particulate_value``, ``warning_threshold``
  and optional ``critical_threshold`` (Decimal/int/finite float/plain string,
  canonical plain string <=``MAX_PARTICULATE_VALUE`` with <=6 fractional
  places, never bool/NaN/inf/negative); when supplied
  ``critical_threshold`` must be >= ``warning_threshold``; actor defaults
  ``system`` (secret/PII-like actor text stored ``[REDACTED]``); injected
  clock or explicit aware UTC ``at``. Computes deterministic alert flags from
  caller-supplied thresholds only: ``critical`` when critical is set and
  ``particulate_value >= critical_threshold``; else ``warning`` when
  ``particulate_value >= warning_threshold``; else ``normal`` (exact
  boundaries inclusive; critical takes precedence). Creates one immutable
  reading plus one ``created`` event atomically, and one ``alert_raised``
  event when alert level is warning or critical; enforces per-tenant cap
  default 5000 / hard 10000; duplicate explicit id in same tenant raises
  ``DustMonitoringConflictError('Dust monitoring reading already exists')``;
  failures write neither reading nor events.
- Public reading keys: ``reading_id``, ``tenant_id``, ``site_label``,
  ``monitor_label``, ``period``, ``unit_label``, ``particulate_value``,
  ``warning_threshold``, ``critical_threshold`` (string or None),
  ``alert_level``, ``is_normal``, ``is_warning``, ``is_critical``,
  ``threshold_exceeded``, ``warning_exceeded``, ``critical_exceeded``,
  ``created_at``, ``created_by``, ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``live_sensor_integration=False``,
  ``regulatory_compliance_claimed=False``, fixed ``caller_supplied_notice``
  and ``external_calls=0``.
- Read-only queries: ``get_reading(tenant_id, reading_id)`` returns one
  own-tenant public reading or None (foreign/missing);
  ``list_readings(tenant_id, *, alert_level=None, site_label=None,
  monitor_label=None, period=None, unit_label=None, limit=200, offset=0)``
  returns ``{'items','count'}`` ordered ``created_at DESC, reading_id ASC``
  with validated optional alert-level (normal/warning/critical), normalized
  label/period/unit filters and strict bounded pagination (limit 1..500,
  offset 0..100000); ``list_alerts(tenant_id, *, alert_level=None,
  site_label=None, monitor_label=None, period=None, unit_label=None,
  limit=200, offset=0)`` returns warning/critical readings only (optional
  exact warning/critical filter). ``rollup_readings(tenant_id, *,
  group_by='period', site_label=None, monitor_label=None, period=None,
  unit_label=None, alert_level=None)`` validates ``group_by`` in
  period/site/monitor and filters, groups own-tenant readings by normalized
  group key **and** normalized unit label so different units are never summed
  together, sorts groups by ``(group_key, unit_key)`` and returns
  ``{'tenant_id','group_by','groups','group_count','total_readings',
  'normal_count','warning_count','critical_count','alert_count',
  'unit_totals','mixed_units','total_particulate_value'}``. Each group has
  ``group_key, label, unit_label, reading_count, total_particulate_value,
  normal_count, warning_count, critical_count, alert_count`` (label from
  earliest created/id row in group); ``unit_totals`` lists per-unit
  ``unit_label, reading_count, total_particulate_value``;
  ``total_particulate_value`` is the canonical sum when zero/one unit matches
  and None when mixed units are present (``mixed_units=True``).
  Convenience wrappers ``period_rollup``, ``site_rollup`` and
  ``monitor_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, reading_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``dust_history``) returns chronological own-tenant append-only event rows
  with fixed keys ``event_id, tenant_id, reading_id, action, actor, at,
  detail`` (safe structural created/alert detail only; no secrets/raw input
  echo) and strict filters/pagination.
- All validation/secret/PII/notfound/conflict/limit/storage/clock/id-generator
  errors are fixed secret-free subclasses with status/code attributes and
  never echo raw inputs, labels, values, ids, unit labels, secrets or paths.
  No logging, network, email, provider, sensor/SCADA feed, deployment or
  external calls exist. Synthetic local fixtures only; **NOT YET READY FOR
  PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

DUST_READINGS_TABLE = 'pilot_dust_monitoring_readings'
DUST_EVENTS_TABLE = 'pilot_dust_monitoring_events'
READING_ID_PREFIX = 'dus_'
READING_ID_PATTERN = r'^dus_[0-9a-f]{24}$'
ALERT_LEVELS = ('normal', 'warning', 'critical')
ALERT_FILTER_LEVELS = ('warning', 'critical')
EVENT_ACTIONS = ('created', 'alert_raised')
GROUP_BYS = ('period', 'site', 'monitor')
MAX_PARTICULATE_VALUE = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_READINGS_PER_TENANT = 5000
HARD_MAX_READINGS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_UNIT_CHARS = 64
MAX_PERIOD_CHARS = 64
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied dust readings, unit labels and thresholds only; not a '
    'live particulate sensor, regulatory compliance measurement, exposure '
    'assessment, health advice or alerting service.'
)

_READING_ID_RE = re.compile(READING_ID_PATTERN)
_UNSIGNED_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_PERIOD_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')'
)
_PII_TEXT = re.compile(
    r'(?i)(?:'
    r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}'
    r'|https?://|www\.'
    r'|\b\d{9,}\b'
    r'|\+\d[\d(). -]{7,}\d'
    r'|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}'
    r')'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {DUST_READINGS_TABLE} (
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    monitor_label TEXT NOT NULL,
    monitor_key TEXT NOT NULL,
    period_label TEXT NOT NULL,
    period_key TEXT NOT NULL,
    unit_label TEXT NOT NULL,
    unit_key TEXT NOT NULL,
    particulate_value TEXT NOT NULL,
    warning_threshold TEXT NOT NULL,
    critical_threshold TEXT,
    alert_level TEXT NOT NULL CHECK(
        alert_level IN ('normal','warning','critical')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, reading_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_dust_monitoring_readings_tenant_created
    ON {DUST_READINGS_TABLE}(tenant_id, created_at DESC, reading_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_dust_monitoring_readings_tenant_filters
    ON {DUST_READINGS_TABLE}(
        tenant_id, site_key, monitor_key, period_key, unit_key, alert_level);
CREATE TABLE IF NOT EXISTS {DUST_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','alert_raised')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_dust_monitoring_events_tenant
    ON {DUST_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_dust_monitoring_readings_no_delete
    BEFORE DELETE ON {DUST_READINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dust monitoring readings are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dust_monitoring_readings_no_update
    BEFORE UPDATE ON {DUST_READINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dust monitoring readings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dust_monitoring_events_no_update
    BEFORE UPDATE ON {DUST_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dust monitoring events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dust_monitoring_events_no_delete
    BEFORE DELETE ON {DUST_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dust monitoring events are append-only'); END;
"""


class DustMonitoringError(ValueError):
    """Fixed, secret-free dust-monitoring-registry error base."""

    status = 400
    code = 'dust_monitoring_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DustMonitoringValidationError(DustMonitoringError):
    status = 422
    code = 'dust_monitoring_validation_error'


class DustMonitoringSecretError(DustMonitoringValidationError):
    code = 'dust_monitoring_secret_error'


class DustMonitoringPIIError(DustMonitoringValidationError):
    code = 'dust_monitoring_pii_error'


class DustMonitoringNotFoundError(DustMonitoringError):
    status = 404
    code = 'dust_monitoring_not_found'


class DustMonitoringConflictError(DustMonitoringError):
    status = 409
    code = 'dust_monitoring_conflict'


class DustMonitoringLimitError(DustMonitoringError):
    status = 409
    code = 'dust_monitoring_limit'


class DustMonitoringStorageError(DustMonitoringError):
    status = 503
    code = 'dust_monitoring_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _contains_secret(value):
    return _SECRET_TEXT.search(value) is not None


def _contains_pii(value):
    return _PII_TEXT.search(value) is not None


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    return ' '.join(normalized.split()).casefold()


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in tenant_id
        )
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise DustMonitoringValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise DustMonitoringValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise DustMonitoringValidationError(label + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise DustMonitoringValidationError(
            label + f' must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise DustMonitoringSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise DustMonitoringPIIError(
            label + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key:
        raise DustMonitoringValidationError(label + ' is required')
    return cleaned, key


def _clean_period(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_PERIOD_CHARS
        or value != value.strip()
        or _PERIOD_RE.fullmatch(value) is None
    ):
        raise DustMonitoringValidationError(
            'period must be a bounded identifier up to 64 characters')
    if _contains_secret(value):
        raise DustMonitoringSecretError(
            'period must not contain secret-like values')
    if _contains_pii(value):
        raise DustMonitoringPIIError('period must not contain personal data')
    return value, _label_key(value)


def _clean_reading_id(value):
    if (
        not isinstance(value, str)
        or len(value) > MAX_PERIOD_CHARS
        or _READING_ID_RE.fullmatch(value) is None
    ):
        raise DustMonitoringValidationError('reading_id is invalid')
    return value


def _format_decimal(parsed):
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    return text


def _canonical_decimal(value, label):
    if isinstance(value, bool) or value is None:
        raise DustMonitoringValidationError(
            label + ' must be a bounded decimal')
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise DustMonitoringValidationError(
                label + ' must be a finite bounded decimal')
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError, OverflowError):
            raise DustMonitoringValidationError(
                label + ' must be a bounded decimal') from None
    elif isinstance(value, str):
        if (
            not value
            or value != value.strip()
            or len(value) > 80
            or _UNSIGNED_DECIMAL_RE.fullmatch(value) is None
        ):
            raise DustMonitoringValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise DustMonitoringValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise DustMonitoringValidationError(label + ' must be a bounded decimal')
    try:
        if not parsed.is_finite():
            raise DustMonitoringValidationError(
                label + ' must be a finite bounded decimal')
        if parsed < 0:
            raise DustMonitoringValidationError(
                label + ' must be a zero-or-more bounded decimal')
        if parsed > MAX_PARTICULATE_VALUE:
            raise DustMonitoringValidationError(
                label + ' exceeds the configured bound')
        text = _format_decimal(parsed)
    except DustMonitoringValidationError:
        raise
    except (InvalidOperation, ValueError, OverflowError):
        raise DustMonitoringValidationError(
            label + ' must be a bounded decimal') from None
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise DustMonitoringValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise DustMonitoringValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise DustMonitoringValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DustMonitoringValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise DustMonitoringValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise DustMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DustMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise DustMonitoringValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DustMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise DustMonitoringValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DustMonitoringValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DustMonitoringValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DustMonitoringValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DustMonitoringValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_alert_filter(value, *, include_normal=True):
    allowed = ALERT_LEVELS if include_normal else ALERT_FILTER_LEVELS
    if not isinstance(value, str) or value not in allowed:
        raise DustMonitoringValidationError(
            'alert_level must be one of: ' + ', '.join(allowed))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise DustMonitoringValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise DustMonitoringValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _alert_flags(reading_text, warning_text, critical_text):
    reading = Decimal(reading_text)
    warning = Decimal(warning_text)
    critical = None if critical_text is None else Decimal(critical_text)
    warning_exceeded = reading >= warning
    critical_exceeded = critical is not None and reading >= critical
    if critical_exceeded:
        level = 'critical'
    elif warning_exceeded:
        level = 'warning'
    else:
        level = 'normal'
    return {
        'alert_level': level,
        'is_normal': level == 'normal',
        'is_warning': level == 'warning',
        'is_critical': level == 'critical',
        'threshold_exceeded': level != 'normal',
        'warning_exceeded': warning_exceeded,
        'critical_exceeded': critical_exceeded,
    }


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotDustMonitoringRegistry:
    """Private SQLite-backed tenant dust readings, alerts and rollups."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_readings_per_tenant=DEFAULT_MAX_READINGS_PER_TENANT):
        if now is not None and not callable(now):
            raise DustMonitoringValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise DustMonitoringValidationError(
                'id_generator must be callable')
        if (
            type(max_readings_per_tenant) is not int
            or not 1 <= max_readings_per_tenant
            <= HARD_MAX_READINGS_PER_TENANT
        ):
            raise DustMonitoringValidationError(
                'max_readings_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_READINGS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_readings_per_tenant = max_readings_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (
                    not str(path)
                    or self.path.is_symlink()
                    or self.path.is_dir()
                ):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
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
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable') from None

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
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable')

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
            raise DustMonitoringValidationError(
                'Dust monitoring registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Dust monitoring registry clock')
        except DustMonitoringValidationError:
            raise DustMonitoringValidationError(
                'Dust monitoring registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = READING_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(READING_ID_PREFIX)
                except Exception:
                    raise DustMonitoringValidationError(
                        'Dust monitoring id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _READING_ID_RE.fullmatch(candidate) is None
                ):
                    raise DustMonitoringValidationError(
                        'Dust monitoring id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {DUST_READINGS_TABLE}'
                    ' WHERE tenant_id=? AND reading_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            if existing is None:
                return candidate
        raise DustMonitoringStorageError(
            'Could not allocate dust monitoring reading id')

    def _fetch_locked(self, tenant_id, reading_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {DUST_READINGS_TABLE}'
                ' WHERE tenant_id=? AND reading_id=?',
                (tenant_id, reading_id),
            ).fetchone()
        except sqlite3.Error:
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable') from None

    @staticmethod
    def _public(row):
        try:
            flags = _alert_flags(
                row['particulate_value'], row['warning_threshold'],
                row['critical_threshold'])
        except (InvalidOperation, ValueError, TypeError):
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable') from None
        return {
            'reading_id': row['reading_id'],
            'tenant_id': row['tenant_id'],
            'site_label': row['site_label'],
            'monitor_label': row['monitor_label'],
            'period': row['period_label'],
            'unit_label': row['unit_label'],
            'particulate_value': row['particulate_value'],
            'warning_threshold': row['warning_threshold'],
            'critical_threshold': row['critical_threshold'],
            'alert_level': flags['alert_level'],
            'is_normal': flags['is_normal'],
            'is_warning': flags['is_warning'],
            'is_critical': flags['is_critical'],
            'threshold_exceeded': flags['threshold_exceeded'],
            'warning_exceeded': flags['warning_exceeded'],
            'critical_exceeded': flags['critical_exceeded'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_sensor_integration': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'reading_id': row['reading_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, reading_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {DUST_EVENTS_TABLE}'
                '(tenant_id,reading_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, reading_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise DustMonitoringStorageError(
                'Dust monitoring registry storage unavailable') from None

    def create_reading(self, tenant_id, *, site_label, monitor_label, period,
                       unit_label, particulate_value, warning_threshold,
                       critical_threshold=None, actor=None, at=None,
                       reading_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant dust reading."""
        if extra:
            raise DustMonitoringValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(site_label, 'site_label')
        monitor_display, monitor_key = _clean_label(
            monitor_label, 'monitor_label')
        period_display, period_key = _clean_period(period)
        unit_display, unit_key = _clean_label(
            unit_label, 'unit_label', max_chars=MAX_UNIT_CHARS)
        reading_text = _canonical_decimal(
            particulate_value, 'particulate_value')
        warning_text = _canonical_decimal(
            warning_threshold, 'warning_threshold')
        if critical_threshold is None:
            critical_text = None
        else:
            critical_text = _canonical_decimal(
                critical_threshold, 'critical_threshold')
            if Decimal(critical_text) < Decimal(warning_text):
                raise DustMonitoringValidationError(
                    'critical_threshold must be greater than or equal to '
                    'warning_threshold')
        flags = _alert_flags(reading_text, warning_text, critical_text)
        actor = _clean_actor(actor)
        explicit_id = (
            None if reading_id is None else _clean_reading_id(reading_id))
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {DUST_READINGS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_readings_per_tenant:
                    self._rollback_quietly()
                    raise DustMonitoringLimitError(
                        'Dust monitoring reading limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {DUST_READINGS_TABLE}'
                        ' WHERE tenant_id=? AND reading_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise DustMonitoringConflictError(
                            'Dust monitoring reading already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {DUST_READINGS_TABLE}('
                    'tenant_id, reading_id, site_label, site_key,'
                    ' monitor_label, monitor_key, period_label, period_key,'
                    ' unit_label, unit_key, particulate_value,'
                    ' warning_threshold, critical_threshold, alert_level,'
                    ' created_at, created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, site_display, site_key,
                        monitor_display, monitor_key, period_display,
                        period_key, unit_display, unit_key, reading_text,
                        warning_text, critical_text, flags['alert_level'],
                        at_iso, actor,
                    ),
                )
                created_detail = {
                    'site_label': site_display,
                    'monitor_label': monitor_display,
                    'period': period_display,
                    'unit_label': unit_display,
                    'particulate_value': reading_text,
                    'warning_threshold': warning_text,
                    'critical_threshold': critical_text,
                    'alert_level': flags['alert_level'],
                    'threshold_exceeded': flags['threshold_exceeded'],
                    'warning_exceeded': flags['warning_exceeded'],
                    'critical_exceeded': flags['critical_exceeded'],
                    'record_source': 'caller_supplied_synthetic',
                    'caller_supplied_only': True,
                    'live_sensor_integration': False,
                    'regulatory_compliance_claimed': False,
                    'external_calls': 0,
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                if flags['alert_level'] != 'normal':
                    self._append_event_locked(
                        tenant_id, allocated_id, 'alert_raised', actor,
                        at_iso, {
                            'alert_level': flags['alert_level'],
                            'site_label': site_display,
                            'monitor_label': monitor_display,
                            'period': period_display,
                            'unit_label': unit_display,
                            'particulate_value': reading_text,
                            'warning_threshold': warning_text,
                            'critical_threshold': critical_text,
                        })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise DustMonitoringStorageError(
                        'Dust monitoring registry storage unavailable')
                self._db.commit()
            except DustMonitoringError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            return self._public(row)

    def get_reading(self, tenant_id, reading_id):
        """Return one own-tenant public reading or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        reading_id = _clean_reading_id(reading_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, reading_id)
            return None if row is None else self._public(row)

    def _query_filters(self, tenant_id, *, alert_level, site_label,
                       monitor_label, period, unit_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if alert_level is not None:
            clauses.append('alert_level=?')
            params.append(alert_level)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        if monitor_label is not None:
            _display, monitor_key = _clean_label(
                monitor_label, 'monitor_label')
            clauses.append('monitor_key=?')
            params.append(monitor_key)
        if period is not None:
            _display, period_key = _clean_period(period)
            clauses.append('period_key=?')
            params.append(period_key)
        if unit_label is not None:
            _display, unit_key = _clean_label(
                unit_label, 'unit_label', max_chars=MAX_UNIT_CHARS)
            clauses.append('unit_key=?')
            params.append(unit_key)
        return clauses, params

    def list_readings(self, tenant_id, *, alert_level=None, site_label=None,
                      monitor_label=None, period=None, unit_label=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant readings deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {DUST_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def list_alerts(self, tenant_id, *, alert_level=None, site_label=None,
                    monitor_label=None, period=None, unit_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List warning/critical own-tenant readings deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(
                alert_level, include_normal=False)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label)
        clauses.append("alert_level IN ('warning','critical')")
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {DUST_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def rollup_readings(self, tenant_id, *, group_by='period',
                        site_label=None, monitor_label=None, period=None,
                        unit_label=None, alert_level=None):
        """Deterministically aggregate own-tenant values without mixing units."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label)
        query = (
            f'SELECT * FROM {DUST_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, reading_id ASC')
        group_key_column = {
            'period': 'period_key',
            'site': 'site_key',
            'monitor': 'monitor_key',
        }[group_by]
        label_column = {
            'period': 'period_label',
            'site': 'site_label',
            'monitor': 'monitor_label',
        }[group_by]
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            groups = {}
            unit_totals = {}
            totals = {
                'count': 0,
                'normal': 0,
                'warning': 0,
                'critical': 0,
            }
            for row in rows:
                key = row[group_key_column]
                unit_key = row['unit_key']
                composite = (key, unit_key)
                group = groups.get(composite)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': row[label_column],
                        'unit_label': row['unit_label'],
                        'reading_count': 0,
                        'value': Decimal('0'),
                        'normal_count': 0,
                        'warning_count': 0,
                        'critical_count': 0,
                    }
                    groups[composite] = group
                unit_total = unit_totals.get(unit_key)
                if unit_total is None:
                    unit_total = {
                        'unit_label': row['unit_label'],
                        'reading_count': 0,
                        'value': Decimal('0'),
                    }
                    unit_totals[unit_key] = unit_total
                value = Decimal(row['particulate_value'])
                level = row['alert_level']
                group['reading_count'] += 1
                group['value'] += value
                group[f'{level}_count'] += 1
                unit_total['reading_count'] += 1
                unit_total['value'] += value
                totals['count'] += 1
                totals[level] += 1
            public_groups = []
            for composite in sorted(groups):
                group = groups[composite]
                warning_count = group['warning_count']
                critical_count = group['critical_count']
                public_groups.append({
                    'group_key': group['group_key'],
                    'label': group['label'],
                    'unit_label': group['unit_label'],
                    'reading_count': group['reading_count'],
                    'total_particulate_value': _format_decimal(group['value']),
                    'normal_count': group['normal_count'],
                    'warning_count': warning_count,
                    'critical_count': critical_count,
                    'alert_count': warning_count + critical_count,
                })
            public_units = []
            for unit_key in sorted(unit_totals):
                unit_total = unit_totals[unit_key]
                public_units.append({
                    'unit_label': unit_total['unit_label'],
                    'reading_count': unit_total['reading_count'],
                    'total_particulate_value': _format_decimal(
                        unit_total['value']),
                })
            if not public_units:
                total_value = '0'
            elif len(public_units) == 1:
                total_value = public_units[0]['total_particulate_value']
            else:
                total_value = None
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_readings': totals['count'],
                'normal_count': totals['normal'],
                'warning_count': totals['warning'],
                'critical_count': totals['critical'],
                'alert_count': totals['warning'] + totals['critical'],
                'unit_totals': public_units,
                'mixed_units': len(public_units) > 1,
                'total_particulate_value': total_value,
            }

    def period_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                      period=None, unit_label=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='period', site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label,
            alert_level=alert_level)

    def site_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                    period=None, unit_label=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='site', site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label,
            alert_level=alert_level)

    def monitor_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                       period=None, unit_label=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='monitor', site_label=site_label,
            monitor_label=monitor_label, period=period, unit_label=unit_label,
            alert_level=alert_level)

    def list_history(self, tenant_id, reading_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only dust events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if reading_id is not None:
            clauses.append('reading_id=?')
            params.append(_clean_reading_id(reading_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {DUST_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DustMonitoringStorageError(
                    'Dust monitoring registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    dust_history = list_history


DustMonitoringRegistry = PilotDustMonitoringRegistry
PilotDustMonitoringStore = PilotDustMonitoringRegistry
DustMonitoringStore = PilotDustMonitoringRegistry

__all__ = [
    'DUST_READINGS_TABLE',
    'DUST_EVENTS_TABLE',
    'READING_ID_PREFIX',
    'READING_ID_PATTERN',
    'ALERT_LEVELS',
    'ALERT_FILTER_LEVELS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'MAX_PARTICULATE_VALUE',
    'MAX_DECIMAL_PLACES',
    'DEFAULT_MAX_READINGS_PER_TENANT',
    'HARD_MAX_READINGS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_UNIT_CHARS',
    'MAX_PERIOD_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'DustMonitoringError',
    'DustMonitoringValidationError',
    'DustMonitoringSecretError',
    'DustMonitoringPIIError',
    'DustMonitoringNotFoundError',
    'DustMonitoringConflictError',
    'DustMonitoringLimitError',
    'DustMonitoringStorageError',
    'PilotDustMonitoringRegistry',
    'DustMonitoringRegistry',
    'PilotDustMonitoringStore',
    'DustMonitoringStore',
]

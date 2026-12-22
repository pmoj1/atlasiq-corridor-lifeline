"""Tenant-scoped pilot cold-chain temperature log registry backend (A404, stdlib only).

Audit of related pilot monitoring/weather/quality/alert modules before adding
this module (2026-12-22):
- ``pilot_dust_monitoring.py`` (A401), ``pilot_vibration_monitoring.py``
  (A402) and ``pilot_noise_monitoring.py`` (A400) store single-sided upper
  threshold readings (particulate value/unit, ppv/unit, dB) with site/monitor/
  period labels, warning/critical alerts and rollups; none stores cold-chain
  temperature readings with caller-supplied lower **and** upper warning/
  critical thresholds, low/high excursion flags/directions or temperature
  min/max rollups. Not duplicated here.
- ``pilot_water_usage.py`` (A397) stores litre readings with meter/period
  labels and litre rollups; ``pilot_weather_observations.py`` (A377) stores
  weather observations (wind/rain/temperature) with threshold breaches;
  neither is a tenant cold-chain asset/sensor temperature log with low/high
  warning+critical excursions or asset/sensor/period rollups.
- ``pilot_data_quality.py`` (A319) evaluates fuel-reading quality;
  ``pilot_fuel_thresholds.py`` (A345) stores fuel rule state;
  ``pilot_usage_metering.py``/``pilot_usage_alerts.py`` count operational
  usage; ``pilot_availability.py`` (A325), ``pilot_corridor_disruptions.py``
  (A374) and incident modules cover other domains. None is a cold-chain
  temperature log registry. No repo-wide cold-chain/temperature-log registry
  or ``pilot_cold_chain_logs.py`` existed, so this module adds ONE new
  standalone stdlib module + NEW tests only; it edits no existing file
  (including ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or other
  lanes) and duplicates none of the above domains.

Honesty boundary (caller-supplied labels/values only):
- Readings are **caller-supplied synthetic labels and values only**. This
  module never talks to a temperature probe/sensor, cold-room controller,
  refrigeration unit, SCADA/BMS, laboratory, food-safety authority or external
  feed; performs no live monitoring; makes no external calls; and never claims
  a real sensor reading, food-safety/regulatory/legal/medical/safety compliance
  certification, temperature validation or alerting service. Every public
  reading carries ``caller_supplied_only=True``,
  ``live_sensor_integration=False``, ``sensor_verified=False``,
  ``food_safety_claimed=False``, ``regulatory_compliance_claimed=False``,
  fixed ``caller_supplied_notice`` and ``external_calls=0``.
- ``unit_label`` is an opaque bounded caller-supplied label (for example a
  synthetic ``degC`` or ``degF`` label) with no allowlist, conversion,
  inference or regulatory meaning. Temperature value and all four thresholds
  are compared as raw decimals in that same caller-supplied unit; no unit
  conversion occurs.
- Asset/sensor/unit/period labels are bounded secret/PII-free labels; schema
  has no personal, customer, contact, email, phone, address, price, cost,
  currency, licence, free-text, notes, secret/token/password or real sensor/
  device/feed columns. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``COLD_CHAIN_READINGS_TABLE='pilot_cold_chain_logs_readings'``,
  ``COLD_CHAIN_EVENTS_TABLE='pilot_cold_chain_logs_events'``,
  ``READING_ID_PREFIX='ccl_'``, ``READING_ID_PATTERN=r'^ccl_[0-9a-f]{24}$'``,
  ``EXCURSION_LEVELS=('normal','warning','critical')``,
  ``EXCURSION_FILTER_LEVELS=('warning','critical')``,
  ``EXCURSION_DIRECTIONS=('normal','low','high')``,
  ``EVENT_ACTIONS=('created','excursion_raised')``,
  ``GROUP_BYS=('period','asset','sensor')``,
  ``MIN_TEMPERATURE_VALUE=Decimal('-1000000000')``,
  ``MAX_TEMPERATURE_VALUE=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_READINGS_PER_TENANT=5000`` /
  ``HARD_MAX_READINGS_PER_TENANT=10000``, label/period/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotColdChainLogRegistry(path, *, now=None, id_generator=None,
  max_readings_per_tenant=5000)`` (aliases ``ColdChainLogRegistry``,
  ``PilotColdChainLogStore``, ``ColdChainLogStore``) persists tables
  ``pilot_cold_chain_logs_readings`` and append-only
  ``pilot_cold_chain_logs_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore snapshots include both tables
  without a new database file. Reading ids default ``ccl_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; optional
  explicit ``reading_id`` must match ``ccl_<24 lowercase hex>``. Identity is
  scoped by ``(tenant_id, reading_id)``; the same ids/labels/units may exist
  independently in another tenant. Readings are immutable and retained:
  SQLite triggers reject UPDATE/DELETE on readings and event rows; no update/
  delete method exists.
- ``create_reading(tenant_id, *, asset_label, sensor_label, temperature_value,
  unit_label, period, low_critical_threshold, low_warning_threshold,
  high_warning_threshold, high_critical_threshold, actor=None, at=None,
  reading_id=None, **extra)`` rejects unsupported extra contact/price/sensor
  fields with fixed ``'Unsupported fields are not accepted'``; validates clean
  bounded tenant; bounded UTF-8/control-free secret/PII-free ``asset_label``
  (<=160 chars), ``sensor_label`` (<=160 chars) and ``unit_label`` (<=64 chars)
  with NFKC/whitespace/casefold filter keys; safe ``period`` identifier
  (``^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$``, secret/PII-free); bounded signed
  plain decimals for ``temperature_value`` and all four thresholds (Decimal/
  int/finite float/plain string with optional sign, canonical plain string
  within ``MIN_TEMPERATURE_VALUE..MAX_TEMPERATURE_VALUE`` and <=6 fractional
  places, never bool/NaN/inf); threshold ordering
  ``low_critical <= low_warning < high_warning <= high_critical`` (no
  defaults invented); actor defaults ``system`` (secret/PII-like actor stored
  ``[REDACTED]``); injected clock or explicit aware UTC ``at``. Deterministic
  caller-threshold excursion math: warning when
  ``temperature_value <= low_warning_threshold`` or
  ``temperature_value >= high_warning_threshold``; critical when
  ``temperature_value <= low_critical_threshold`` or
  ``temperature_value >= high_critical_threshold`` (exact boundaries are
  inclusive; critical takes precedence; direction is ``low``, ``high`` or
  ``normal``). Creates one immutable reading plus one ``created`` event
  atomically, and one ``excursion_raised`` event when excursion level is
  warning/critical; enforces per-tenant cap default 5000 / hard 10000;
  duplicate explicit id in same tenant raises
  ``ColdChainConflictError('Cold-chain reading already exists')``; failures
  write neither reading nor events.
- Public reading keys: ``reading_id``, ``tenant_id``, ``asset_label``,
  ``sensor_label``, ``temperature_value``, ``unit_label``, ``period``,
  ``low_critical_threshold``, ``low_warning_threshold``,
  ``high_warning_threshold``, ``high_critical_threshold``,
  ``excursion_level``, ``excursion_direction``, ``has_excursion``,
  ``is_normal``, ``is_warning``, ``is_critical``, ``threshold_exceeded``,
  ``warning_exceeded``, ``critical_exceeded``, ``low_warning_exceeded``,
  ``low_critical_exceeded``, ``high_warning_exceeded``,
  ``high_critical_exceeded``, ``created_at``, ``created_by``,
  ``record_source='caller_supplied_synthetic'``, ``caller_supplied_only=True``,
  ``live_sensor_integration=False``, ``sensor_verified=False``,
  ``food_safety_claimed=False``, ``regulatory_compliance_claimed=False``,
  fixed ``caller_supplied_notice`` and ``external_calls=0``.
- Read-only queries: ``get_reading(tenant_id, reading_id)`` returns one
  own-tenant public reading or None (foreign/missing);
  ``list_readings(tenant_id, *, excursion_level=None,
  excursion_direction=None, asset_label=None, sensor_label=None,
  unit_label=None, period=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered ``created_at DESC, reading_id ASC`` with
  validated optional level/direction/labels/period filters and strict
  pagination (limit 1..500, offset 0..100000); ``list_excursions(tenant_id, *,
  excursion_level=None, excursion_direction=None, asset_label=None,
  sensor_label=None, unit_label=None, period=None, limit=200, offset=0)``
  returns warning/critical readings only (optional exact warning/critical
  level and low/high direction filter). ``rollup_readings(tenant_id, *,
  group_by='period', asset_label=None, sensor_label=None, unit_label=None,
  period=None, excursion_level=None, excursion_direction=None)`` validates
  ``group_by`` in period/asset/sensor and filters, groups own-tenant readings
  by normalized group key **and** normalized unit label so different units
  are never mixed, sorts groups by ``(group_key, unit_key)`` and returns
  deterministic count/min/max/excursion summaries: each group has
  ``group_key``, ``label``, ``unit_label``, ``reading_count``,
  ``min_temperature``, ``max_temperature`` (canonical decimal strings from
  actual readings), ``normal_count``, ``warning_count``, ``critical_count``,
  ``excursion_count``, ``low_excursion_count``, ``high_excursion_count``;
  top-level has ``tenant_id``, ``group_by``, ``groups``, ``group_count``,
  ``total_readings``, same aggregate counts, ``unit_totals`` (per-unit label,
  reading_count, min/max and counts), ``mixed_units``, and
  ``min_temperature``/``max_temperature`` only when exactly one unit matches
  (else None). Convenience wrappers ``period_rollup``, ``asset_rollup`` and
  ``sensor_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, reading_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``cold_chain_history``) returns chronological own-tenant append-only event
  rows with fixed keys ``event_id, tenant_id, reading_id, action, actor, at,
  detail`` (safe structural created/excursion detail only; no secrets/raw
  input echo) and strict filters/pagination.
- All validation/secret/PII/conflict/limit/storage/clock/id-generator errors
  are fixed secret-free subclasses with status/code attributes and never echo
  raw inputs, labels, values, thresholds, ids, units, secrets or paths. No
  logging, network, email, provider, sensor/SCADA feed, deployment or external
  calls exist. Synthetic local fixtures only; **NOT YET READY FOR PILOTS**
  retained.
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

COLD_CHAIN_READINGS_TABLE = 'pilot_cold_chain_logs_readings'
COLD_CHAIN_EVENTS_TABLE = 'pilot_cold_chain_logs_events'
READING_ID_PREFIX = 'ccl_'
READING_ID_PATTERN = r'^ccl_[0-9a-f]{24}$'
EXCURSION_LEVELS = ('normal', 'warning', 'critical')
EXCURSION_FILTER_LEVELS = ('warning', 'critical')
EXCURSION_DIRECTIONS = ('normal', 'low', 'high')
EVENT_ACTIONS = ('created', 'excursion_raised')
GROUP_BYS = ('period', 'asset', 'sensor')
MIN_TEMPERATURE_VALUE = Decimal('-1000000000')
MAX_TEMPERATURE_VALUE = Decimal('1000000000')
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
    'Caller-supplied cold-chain temperature readings, units and thresholds '
    'only; not a real temperature sensor, not food-safety, medical, legal, '
    'regulatory or compliance evidence and not an alerting service.'
)

_READING_ID_RE = re.compile(READING_ID_PATTERN)
_SIGNED_DECIMAL_RE = re.compile(r'^[+-]?[0-9]+(?:\.[0-9]+)?$')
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
CREATE TABLE IF NOT EXISTS {COLD_CHAIN_READINGS_TABLE} (
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    asset_key TEXT NOT NULL,
    sensor_label TEXT NOT NULL,
    sensor_key TEXT NOT NULL,
    temperature_value TEXT NOT NULL,
    unit_label TEXT NOT NULL,
    unit_key TEXT NOT NULL,
    period_label TEXT NOT NULL,
    period_key TEXT NOT NULL,
    low_critical_threshold TEXT NOT NULL,
    low_warning_threshold TEXT NOT NULL,
    high_warning_threshold TEXT NOT NULL,
    high_critical_threshold TEXT NOT NULL,
    excursion_level TEXT NOT NULL CHECK(
        excursion_level IN ('normal','warning','critical')),
    excursion_direction TEXT NOT NULL CHECK(
        excursion_direction IN ('normal','low','high')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, reading_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_cold_chain_logs_readings_tenant_created
    ON {COLD_CHAIN_READINGS_TABLE}(tenant_id, created_at DESC, reading_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_cold_chain_logs_readings_tenant_filters
    ON {COLD_CHAIN_READINGS_TABLE}(
        tenant_id, asset_key, sensor_key, period_key, unit_key,
        excursion_level, excursion_direction);
CREATE TABLE IF NOT EXISTS {COLD_CHAIN_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','excursion_raised')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_cold_chain_logs_events_tenant
    ON {COLD_CHAIN_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_cold_chain_logs_readings_no_delete
    BEFORE DELETE ON {COLD_CHAIN_READINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cold-chain readings are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cold_chain_logs_readings_no_update
    BEFORE UPDATE ON {COLD_CHAIN_READINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cold-chain readings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cold_chain_logs_events_no_update
    BEFORE UPDATE ON {COLD_CHAIN_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cold-chain events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cold_chain_logs_events_no_delete
    BEFORE DELETE ON {COLD_CHAIN_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cold-chain events are append-only'); END;
"""


class ColdChainLogError(ValueError):
    """Fixed, secret-free cold-chain-log-registry error base."""

    status = 400
    code = 'cold_chain_log_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ColdChainValidationError(ColdChainLogError):
    status = 422
    code = 'cold_chain_validation_error'


class ColdChainSecretError(ColdChainValidationError):
    code = 'cold_chain_secret_error'


class ColdChainPIIError(ColdChainValidationError):
    code = 'cold_chain_pii_error'


class ColdChainConflictError(ColdChainLogError):
    status = 409
    code = 'cold_chain_conflict'


class ColdChainLimitError(ColdChainLogError):
    status = 409
    code = 'cold_chain_limit'


class ColdChainStorageError(ColdChainLogError):
    status = 503
    code = 'cold_chain_storage_unavailable'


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
        raise ColdChainValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise ColdChainValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ColdChainValidationError(label + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise ColdChainValidationError(
            label + f' must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise ColdChainSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise ColdChainPIIError(label + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key:
        raise ColdChainValidationError(label + ' is required')
    return cleaned, key


def _clean_period(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_PERIOD_CHARS
        or value != value.strip()
        or _PERIOD_RE.fullmatch(value) is None
    ):
        raise ColdChainValidationError(
            'period must be a bounded identifier up to 64 characters')
    if _contains_secret(value):
        raise ColdChainSecretError(
            'period must not contain secret-like values')
    if _contains_pii(value):
        raise ColdChainPIIError('period must not contain personal data')
    return value, _label_key(value)


def _clean_reading_id(value):
    if (
        not isinstance(value, str)
        or len(value) > MAX_PERIOD_CHARS
        or _READING_ID_RE.fullmatch(value) is None
    ):
        raise ColdChainValidationError('reading_id is invalid')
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
        raise ColdChainValidationError(label + ' must be a bounded decimal')
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ColdChainValidationError(
                label + ' must be a finite bounded decimal')
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError, OverflowError):
            raise ColdChainValidationError(
                label + ' must be a bounded decimal') from None
    elif isinstance(value, str):
        if (
            not value
            or value != value.strip()
            or len(value) > 80
            or _SIGNED_DECIMAL_RE.fullmatch(value) is None
        ):
            raise ColdChainValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise ColdChainValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise ColdChainValidationError(label + ' must be a bounded decimal')
    try:
        if not parsed.is_finite():
            raise ColdChainValidationError(
                label + ' must be a finite bounded decimal')
        if (
            parsed < MIN_TEMPERATURE_VALUE
            or parsed > MAX_TEMPERATURE_VALUE
        ):
            raise ColdChainValidationError(
                label + ' is outside the configured temperature bound')
        text = _format_decimal(parsed)
    except ColdChainValidationError:
        raise
    except (InvalidOperation, ValueError, OverflowError):
        raise ColdChainValidationError(
            label + ' must be a bounded decimal') from None
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise ColdChainValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ColdChainValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ColdChainValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ColdChainValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise ColdChainValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise ColdChainValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ColdChainValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise ColdChainValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ColdChainValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise ColdChainValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ColdChainValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ColdChainValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ColdChainValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ColdChainValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_excursion_filter(value, *, include_normal=True):
    allowed = EXCURSION_LEVELS if include_normal else EXCURSION_FILTER_LEVELS
    if not isinstance(value, str) or value not in allowed:
        raise ColdChainValidationError(
            'excursion_level must be one of: ' + ', '.join(allowed))
    return value


def _clean_direction_filter(value, *, include_normal=True):
    allowed = EXCURSION_DIRECTIONS if include_normal else ('low', 'high')
    if not isinstance(value, str) or value not in allowed:
        raise ColdChainValidationError(
            'excursion_direction must be one of: ' + ', '.join(allowed))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ColdChainValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise ColdChainValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _excursion_flags(temperature_text, low_critical_text,
                     low_warning_text, high_warning_text,
                     high_critical_text):
    temperature = Decimal(temperature_text)
    low_critical = Decimal(low_critical_text)
    low_warning = Decimal(low_warning_text)
    high_warning = Decimal(high_warning_text)
    high_critical = Decimal(high_critical_text)
    low_warning_exceeded = temperature <= low_warning
    low_critical_exceeded = temperature <= low_critical
    high_warning_exceeded = temperature >= high_warning
    high_critical_exceeded = temperature >= high_critical
    warning_exceeded = low_warning_exceeded or high_warning_exceeded
    critical_exceeded = low_critical_exceeded or high_critical_exceeded
    if critical_exceeded:
        level = 'critical'
    elif warning_exceeded:
        level = 'warning'
    else:
        level = 'normal'
    if level == 'normal':
        direction = 'normal'
    elif low_warning_exceeded:
        direction = 'low'
    else:
        direction = 'high'
    return {
        'excursion_level': level,
        'excursion_direction': direction,
        'has_excursion': level != 'normal',
        'is_normal': level == 'normal',
        'is_warning': level == 'warning',
        'is_critical': level == 'critical',
        'threshold_exceeded': level != 'normal',
        'warning_exceeded': warning_exceeded,
        'critical_exceeded': critical_exceeded,
        'low_warning_exceeded': low_warning_exceeded,
        'low_critical_exceeded': low_critical_exceeded,
        'high_warning_exceeded': high_warning_exceeded,
        'high_critical_exceeded': high_critical_exceeded,
    }


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotColdChainLogRegistry:
    """Private SQLite-backed tenant cold-chain temperature readings/rollups."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_readings_per_tenant=DEFAULT_MAX_READINGS_PER_TENANT):
        if now is not None and not callable(now):
            raise ColdChainValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ColdChainValidationError('id_generator must be callable')
        if (
            type(max_readings_per_tenant) is not int
            or not 1 <= max_readings_per_tenant
            <= HARD_MAX_READINGS_PER_TENANT
        ):
            raise ColdChainValidationError(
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
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable') from None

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
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable')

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
            raise ColdChainValidationError(
                'Cold-chain registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Cold-chain registry clock')
        except ColdChainValidationError:
            raise ColdChainValidationError(
                'Cold-chain registry clock is invalid') from None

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
                    raise ColdChainValidationError(
                        'Cold-chain id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _READING_ID_RE.fullmatch(candidate) is None
                ):
                    raise ColdChainValidationError(
                        'Cold-chain id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {COLD_CHAIN_READINGS_TABLE}'
                    ' WHERE tenant_id=? AND reading_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            if existing is None:
                return candidate
        raise ColdChainStorageError(
            'Could not allocate cold-chain reading id')

    def _fetch_locked(self, tenant_id, reading_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {COLD_CHAIN_READINGS_TABLE}'
                ' WHERE tenant_id=? AND reading_id=?',
                (tenant_id, reading_id),
            ).fetchone()
        except sqlite3.Error:
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable') from None

    @staticmethod
    def _public(row):
        try:
            flags = _excursion_flags(
                row['temperature_value'],
                row['low_critical_threshold'],
                row['low_warning_threshold'],
                row['high_warning_threshold'],
                row['high_critical_threshold'],
            )
        except (InvalidOperation, ValueError, TypeError):
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable') from None
        return {
            'reading_id': row['reading_id'],
            'tenant_id': row['tenant_id'],
            'asset_label': row['asset_label'],
            'sensor_label': row['sensor_label'],
            'temperature_value': row['temperature_value'],
            'unit_label': row['unit_label'],
            'period': row['period_label'],
            'low_critical_threshold': row['low_critical_threshold'],
            'low_warning_threshold': row['low_warning_threshold'],
            'high_warning_threshold': row['high_warning_threshold'],
            'high_critical_threshold': row['high_critical_threshold'],
            'excursion_level': flags['excursion_level'],
            'excursion_direction': flags['excursion_direction'],
            'has_excursion': flags['has_excursion'],
            'is_normal': flags['is_normal'],
            'is_warning': flags['is_warning'],
            'is_critical': flags['is_critical'],
            'threshold_exceeded': flags['threshold_exceeded'],
            'warning_exceeded': flags['warning_exceeded'],
            'critical_exceeded': flags['critical_exceeded'],
            'low_warning_exceeded': flags['low_warning_exceeded'],
            'low_critical_exceeded': flags['low_critical_exceeded'],
            'high_warning_exceeded': flags['high_warning_exceeded'],
            'high_critical_exceeded': flags['high_critical_exceeded'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_sensor_integration': False,
            'sensor_verified': False,
            'food_safety_claimed': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable')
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
                f'INSERT INTO {COLD_CHAIN_EVENTS_TABLE}'
                '(tenant_id,reading_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, reading_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise ColdChainStorageError(
                'Cold-chain log registry storage unavailable') from None

    def create_reading(self, tenant_id, *, asset_label, sensor_label,
                       temperature_value, unit_label, period,
                       low_critical_threshold, low_warning_threshold,
                       high_warning_threshold, high_critical_threshold,
                       actor=None, at=None, reading_id=None, **extra):
        """Create one immutable caller-supplied own-tenant temperature reading."""
        if extra:
            raise ColdChainValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_display, asset_key = _clean_label(asset_label, 'asset_label')
        sensor_display, sensor_key = _clean_label(sensor_label, 'sensor_label')
        unit_display, unit_key = _clean_label(
            unit_label, 'unit_label', max_chars=MAX_UNIT_CHARS)
        period_display, period_key = _clean_period(period)
        temperature_text = _canonical_decimal(
            temperature_value, 'temperature_value')
        low_critical_text = _canonical_decimal(
            low_critical_threshold, 'low_critical_threshold')
        low_warning_text = _canonical_decimal(
            low_warning_threshold, 'low_warning_threshold')
        high_warning_text = _canonical_decimal(
            high_warning_threshold, 'high_warning_threshold')
        high_critical_text = _canonical_decimal(
            high_critical_threshold, 'high_critical_threshold')
        if Decimal(low_critical_text) > Decimal(low_warning_text):
            raise ColdChainValidationError(
                'low_critical_threshold must be less than or equal to '
                'low_warning_threshold')
        if Decimal(low_warning_text) >= Decimal(high_warning_text):
            raise ColdChainValidationError(
                'low_warning_threshold must be less than '
                'high_warning_threshold')
        if Decimal(high_critical_text) < Decimal(high_warning_text):
            raise ColdChainValidationError(
                'high_critical_threshold must be greater than or equal to '
                'high_warning_threshold')
        flags = _excursion_flags(
            temperature_text, low_critical_text, low_warning_text,
            high_warning_text, high_critical_text)
        actor = _clean_actor(actor)
        explicit_id = (
            None if reading_id is None else _clean_reading_id(reading_id))
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {COLD_CHAIN_READINGS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_readings_per_tenant:
                    self._rollback_quietly()
                    raise ColdChainLimitError(
                        'Cold-chain reading limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {COLD_CHAIN_READINGS_TABLE}'
                        ' WHERE tenant_id=? AND reading_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise ColdChainConflictError(
                            'Cold-chain reading already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {COLD_CHAIN_READINGS_TABLE}('
                    'tenant_id, reading_id, asset_label, asset_key,'
                    ' sensor_label, sensor_key, temperature_value, unit_label,'
                    ' unit_key, period_label, period_key,'
                    ' low_critical_threshold, low_warning_threshold,'
                    ' high_warning_threshold, high_critical_threshold,'
                    ' excursion_level, excursion_direction, created_at,'
                    ' created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, asset_display, asset_key,
                        sensor_display, sensor_key, temperature_text,
                        unit_display, unit_key, period_display, period_key,
                        low_critical_text, low_warning_text,
                        high_warning_text, high_critical_text,
                        flags['excursion_level'],
                        flags['excursion_direction'], at_iso, actor,
                    ),
                )
                created_detail = {
                    'asset_label': asset_display,
                    'sensor_label': sensor_display,
                    'temperature_value': temperature_text,
                    'unit_label': unit_display,
                    'period': period_display,
                    'low_critical_threshold': low_critical_text,
                    'low_warning_threshold': low_warning_text,
                    'high_warning_threshold': high_warning_text,
                    'high_critical_threshold': high_critical_text,
                    'excursion_level': flags['excursion_level'],
                    'excursion_direction': flags['excursion_direction'],
                    'has_excursion': flags['has_excursion'],
                    'warning_exceeded': flags['warning_exceeded'],
                    'critical_exceeded': flags['critical_exceeded'],
                    'record_source': 'caller_supplied_synthetic',
                    'caller_supplied_only': True,
                    'live_sensor_integration': False,
                    'sensor_verified': False,
                    'food_safety_claimed': False,
                    'regulatory_compliance_claimed': False,
                    'external_calls': 0,
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                if flags['has_excursion']:
                    self._append_event_locked(
                        tenant_id, allocated_id, 'excursion_raised', actor,
                        at_iso, {
                            'asset_label': asset_display,
                            'sensor_label': sensor_display,
                            'temperature_value': temperature_text,
                            'unit_label': unit_display,
                            'period': period_display,
                            'excursion_level': flags['excursion_level'],
                            'excursion_direction':
                                flags['excursion_direction'],
                            'low_warning_exceeded':
                                flags['low_warning_exceeded'],
                            'low_critical_exceeded':
                                flags['low_critical_exceeded'],
                            'high_warning_exceeded':
                                flags['high_warning_exceeded'],
                            'high_critical_exceeded':
                                flags['high_critical_exceeded'],
                            'low_critical_threshold': low_critical_text,
                            'low_warning_threshold': low_warning_text,
                            'high_warning_threshold': high_warning_text,
                            'high_critical_threshold': high_critical_text,
                        })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise ColdChainStorageError(
                        'Cold-chain log registry storage unavailable')
                self._db.commit()
            except ColdChainLogError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            return self._public(row)

    def get_reading(self, tenant_id, reading_id):
        """Return one own-tenant public reading or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        reading_id = _clean_reading_id(reading_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, reading_id)
            return None if row is None else self._public(row)

    def _query_filters(self, tenant_id, *, excursion_level,
                       excursion_direction, asset_label, sensor_label,
                       unit_label, period):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if excursion_level is not None:
            clauses.append('excursion_level=?')
            params.append(excursion_level)
        if excursion_direction is not None:
            clauses.append('excursion_direction=?')
            params.append(excursion_direction)
        if asset_label is not None:
            _display, asset_key = _clean_label(asset_label, 'asset_label')
            clauses.append('asset_key=?')
            params.append(asset_key)
        if sensor_label is not None:
            _display, sensor_key = _clean_label(sensor_label, 'sensor_label')
            clauses.append('sensor_key=?')
            params.append(sensor_key)
        if unit_label is not None:
            _display, unit_key = _clean_label(
                unit_label, 'unit_label', max_chars=MAX_UNIT_CHARS)
            clauses.append('unit_key=?')
            params.append(unit_key)
        if period is not None:
            _display, period_key = _clean_period(period)
            clauses.append('period_key=?')
            params.append(period_key)
        return clauses, params

    def list_readings(self, tenant_id, *, excursion_level=None,
                      excursion_direction=None, asset_label=None,
                      sensor_label=None, unit_label=None, period=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant readings deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if excursion_level is not None:
            excursion_level = _clean_excursion_filter(excursion_level)
        if excursion_direction is not None:
            excursion_direction = _clean_direction_filter(
                excursion_direction)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, excursion_level=excursion_level,
            excursion_direction=excursion_direction,
            asset_label=asset_label, sensor_label=sensor_label,
            unit_label=unit_label, period=period)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {COLD_CHAIN_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def list_excursions(self, tenant_id, *, excursion_level=None,
                        excursion_direction=None, asset_label=None,
                        sensor_label=None, unit_label=None, period=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0):
        """List warning/critical own-tenant readings deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if excursion_level is not None:
            excursion_level = _clean_excursion_filter(
                excursion_level, include_normal=False)
        if excursion_direction is not None:
            excursion_direction = _clean_direction_filter(
                excursion_direction, include_normal=False)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, excursion_level=excursion_level,
            excursion_direction=excursion_direction,
            asset_label=asset_label, sensor_label=sensor_label,
            unit_label=unit_label, period=period)
        clauses.append("excursion_level IN ('warning','critical')")
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {COLD_CHAIN_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    @staticmethod
    def _empty_counts():
        return {
            'normal': 0,
            'warning': 0,
            'critical': 0,
            'low': 0,
            'high': 0,
        }

    @staticmethod
    def _update_range(holder, key_min, key_max, value):
        if holder[key_min] is None or value < holder[key_min]:
            holder[key_min] = value
        if holder[key_max] is None or value > holder[key_max]:
            holder[key_max] = value

    def rollup_readings(self, tenant_id, *, group_by='period',
                        asset_label=None, sensor_label=None, unit_label=None,
                        period=None, excursion_level=None,
                        excursion_direction=None):
        """Deterministically aggregate own-tenant min/max/counts per unit."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if excursion_level is not None:
            excursion_level = _clean_excursion_filter(excursion_level)
        if excursion_direction is not None:
            excursion_direction = _clean_direction_filter(
                excursion_direction)
        clauses, params = self._query_filters(
            tenant_id, excursion_level=excursion_level,
            excursion_direction=excursion_direction,
            asset_label=asset_label, sensor_label=sensor_label,
            unit_label=unit_label, period=period)
        query = (
            f'SELECT * FROM {COLD_CHAIN_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, reading_id ASC')
        group_key_column = {
            'period': 'period_key',
            'asset': 'asset_key',
            'sensor': 'sensor_key',
        }[group_by]
        label_column = {
            'period': 'period_label',
            'asset': 'asset_label',
            'sensor': 'sensor_label',
        }[group_by]
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            groups = {}
            unit_totals = {}
            totals = self._empty_counts()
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
                        'min_temperature': None,
                        'max_temperature': None,
                        'counts': self._empty_counts(),
                    }
                    groups[composite] = group
                unit_total = unit_totals.get(unit_key)
                if unit_total is None:
                    unit_total = {
                        'unit_label': row['unit_label'],
                        'reading_count': 0,
                        'min_temperature': None,
                        'max_temperature': None,
                        'counts': self._empty_counts(),
                    }
                    unit_totals[unit_key] = unit_total
                value = Decimal(row['temperature_value'])
                level = row['excursion_level']
                direction = row['excursion_direction']
                group['reading_count'] += 1
                unit_total['reading_count'] += 1
                self._update_range(
                    group, 'min_temperature', 'max_temperature', value)
                self._update_range(
                    unit_total, 'min_temperature', 'max_temperature', value)
                group['counts'][level] += 1
                unit_total['counts'][level] += 1
                if direction in ('low', 'high'):
                    group['counts'][direction] += 1
                    unit_total['counts'][direction] += 1
                    totals[direction] += 1
                totals[level] += 1
            public_groups = []
            for composite in sorted(groups):
                group = groups[composite]
                counts = group['counts']
                public_groups.append({
                    'group_key': group['group_key'],
                    'label': group['label'],
                    'unit_label': group['unit_label'],
                    'reading_count': group['reading_count'],
                    'min_temperature': _format_decimal(
                        group['min_temperature']),
                    'max_temperature': _format_decimal(
                        group['max_temperature']),
                    'normal_count': counts['normal'],
                    'warning_count': counts['warning'],
                    'critical_count': counts['critical'],
                    'excursion_count': counts['warning'] + counts['critical'],
                    'low_excursion_count': counts['low'],
                    'high_excursion_count': counts['high'],
                })
            public_units = []
            for unit_key in sorted(unit_totals):
                unit_total = unit_totals[unit_key]
                counts = unit_total['counts']
                public_units.append({
                    'unit_label': unit_total['unit_label'],
                    'reading_count': unit_total['reading_count'],
                    'min_temperature': _format_decimal(
                        unit_total['min_temperature']),
                    'max_temperature': _format_decimal(
                        unit_total['max_temperature']),
                    'normal_count': counts['normal'],
                    'warning_count': counts['warning'],
                    'critical_count': counts['critical'],
                    'excursion_count': counts['warning'] + counts['critical'],
                    'low_excursion_count': counts['low'],
                    'high_excursion_count': counts['high'],
                })
            if len(public_units) == 1:
                overall_min = public_units[0]['min_temperature']
                overall_max = public_units[0]['max_temperature']
            else:
                overall_min = None
                overall_max = None
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_readings': sum(
                    group['reading_count'] for group in public_groups),
                'normal_count': totals['normal'],
                'warning_count': totals['warning'],
                'critical_count': totals['critical'],
                'excursion_count': totals['warning'] + totals['critical'],
                'low_excursion_count': totals['low'],
                'high_excursion_count': totals['high'],
                'unit_totals': public_units,
                'mixed_units': len(public_units) > 1,
                'min_temperature': overall_min,
                'max_temperature': overall_max,
            }

    def period_rollup(self, tenant_id, *, asset_label=None,
                      sensor_label=None, unit_label=None, period=None,
                      excursion_level=None, excursion_direction=None):
        return self.rollup_readings(
            tenant_id, group_by='period', asset_label=asset_label,
            sensor_label=sensor_label, unit_label=unit_label, period=period,
            excursion_level=excursion_level,
            excursion_direction=excursion_direction)

    def asset_rollup(self, tenant_id, *, asset_label=None, sensor_label=None,
                     unit_label=None, period=None, excursion_level=None,
                     excursion_direction=None):
        return self.rollup_readings(
            tenant_id, group_by='asset', asset_label=asset_label,
            sensor_label=sensor_label, unit_label=unit_label, period=period,
            excursion_level=excursion_level,
            excursion_direction=excursion_direction)

    def sensor_rollup(self, tenant_id, *, asset_label=None, sensor_label=None,
                      unit_label=None, period=None, excursion_level=None,
                      excursion_direction=None):
        return self.rollup_readings(
            tenant_id, group_by='sensor', asset_label=asset_label,
            sensor_label=sensor_label, unit_label=unit_label, period=period,
            excursion_level=excursion_level,
            excursion_direction=excursion_direction)

    def list_history(self, tenant_id, reading_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only cold-chain events."""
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
            f'SELECT * FROM {COLD_CHAIN_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ColdChainStorageError(
                    'Cold-chain log registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    cold_chain_history = list_history


ColdChainLogRegistry = PilotColdChainLogRegistry
PilotColdChainLogStore = PilotColdChainLogRegistry
ColdChainLogStore = PilotColdChainLogRegistry

__all__ = [
    'COLD_CHAIN_READINGS_TABLE',
    'COLD_CHAIN_EVENTS_TABLE',
    'READING_ID_PREFIX',
    'READING_ID_PATTERN',
    'EXCURSION_LEVELS',
    'EXCURSION_FILTER_LEVELS',
    'EXCURSION_DIRECTIONS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'MIN_TEMPERATURE_VALUE',
    'MAX_TEMPERATURE_VALUE',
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
    'ColdChainLogError',
    'ColdChainValidationError',
    'ColdChainSecretError',
    'ColdChainPIIError',
    'ColdChainConflictError',
    'ColdChainLimitError',
    'ColdChainStorageError',
    'PilotColdChainLogRegistry',
    'ColdChainLogRegistry',
    'PilotColdChainLogStore',
    'ColdChainLogStore',
]

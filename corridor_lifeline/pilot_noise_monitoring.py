"""Tenant-scoped pilot noise monitoring registry backend (A400, stdlib only).

Audit of related pilot weather/water-usage/usage-metering/data-quality/corridor/
incident modules before this module (2026-12-22):
- ``pilot_weather_observations.py`` (A377) stores caller-supplied weather
  observations (wind/rain/temperature), condition/source labels and
  threshold-breach flags/history; it has no site/monitor/period dB
  readings or period/site/monitor dB rollups. Not duplicated here.
- ``pilot_water_usage.py`` (A397) stores caller-supplied water readings in
  litres with site/meter/period labels, thresholds and litre rollups; it has
  no decibel noise readings, site/monitor/period labels, dB thresholds or dB
  rollups. ``pilot_usage_metering.py`` (A307) counts operational usage units
  into day/month buckets; ``pilot_data_quality.py`` (A319) checks fuel-reading
  quality; ``pilot_corridor_disruptions.py`` (A374)/incident modules store
  disruption/incident state. None is a noise monitoring reading registry.
- No repo-wide noise monitoring registry or ``pilot_noise_monitoring.py``
  existed, so this module adds ONE new standalone backend module + tests
  without editing ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or any
  other lane's files.

Honesty boundary: readings are **caller-supplied labels and values only**.
This module never talks to a noise monitor, sound-level sensor, utility,
authority, SCADA/BMS or external feed, performs no live monitoring and makes
no external calls. It never claims regulatory compliance, authority
measurement validity or a real sensor reading. Every public reading carries
``caller_supplied_only=True``, ``live_sensor_integration=False``, the fixed
``caller_supplied_notice`` and ``external_calls=0``. Site/monitor/period
labels are bounded secret/PII-free labels; no personal/customer/contact/
price/cost/currency/free-text/secret columns exist. Synthetic tests only.
**NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``NOISE_READINGS_TABLE='pilot_noise_monitoring_readings'``,
  ``NOISE_EVENTS_TABLE='pilot_noise_monitoring_events'``,
  ``READING_ID_PREFIX='noi_'``, ``READING_ID_PATTERN=r'^noi_[0-9a-f]{24}$'``,
  ``ALERT_LEVELS=('normal','warning','critical')``,
  ``ALERT_FILTER_LEVELS=('warning','critical')``,
  ``EVENT_ACTIONS=('created','alert_raised')``,
  ``GROUP_BYS=('period','site','monitor')``,
  ``MAX_NOISE_DB=Decimal('200')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_READINGS_PER_TENANT=5000`` /
  ``HARD_MAX_READINGS_PER_TENANT=10000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotNoiseMonitoringRegistry(path, *, now=None, id_generator=None,
  max_readings_per_tenant=5000)`` (aliases ``NoiseMonitoringRegistry``,
  ``PilotNoiseMonitoringStore``, ``NoiseMonitoringStore``) persists tables
  ``pilot_noise_monitoring_readings`` and append-only
  ``pilot_noise_monitoring_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without a new database file. Reading ids default ``noi_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; explicit
  optional ``reading_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, reading_id)``; the same ids/labels may exist independently in
  another tenant. Readings are immutable and retained: no update/delete
  method exists; schema has no price, cost, currency, customer, contact,
  email, phone, address, person/name, secret, token, password, notes,
  authority/feed or live-monitor/device columns.
- ``create_reading(tenant_id, *, site_label, monitor_label, period,
  reading_db, warning_threshold_db,
  critical_threshold_db=None, actor=None, at=None, reading_id=None,
  **extra)`` validates clean bounded tenant; non-empty bounded UTF-8/control-
  free secret/PII-free ``site_label`` and ``monitor_label`` (trimmed display;
  NFKC/whitespace/casefold keys for filters/rollups); safe ``period``
  identifier (``^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$``; secret-free; NFKC/
  casefold key); bounded non-negative plain decimals
  ``reading_db``/``warning_threshold_db``/optional
  ``critical_threshold_db`` (Decimal/int/finite float/plain string,
  canonical plain string, <=``MAX_NOISE_DB``, <=6 fractional decimal places,
  never bool/NaN/inf/negative); ``critical_threshold_db`` when supplied
  must be >= ``warning_threshold_db``; actor (default ``system``;
  secret-like text stored ``[REDACTED]``); injected clock or explicit aware
  ``at``. Extra keyword fields (price/cost/currency/customer/contact/email/
  phone/address/secret/token/sensor_id/utility/etc.) are rejected fixed
  ``'Unsupported fields are not accepted'``. Computes deterministic alert
  flags from caller-supplied thresholds: ``critical`` when critical is set
  and reading >= critical; else ``warning`` when reading >= warning; else
  ``normal`` (exact boundaries are inclusive; critical takes precedence).
  Creates one immutable reading with UTC created metadata, bounded per-tenant
  count, duplicate explicit reading-id conflict
  ``'Noise monitoring reading already exists'``, and appends a ``created`` event
  atomically plus an ``alert_raised`` event when alert level is warning or
  critical; failures write neither reading nor events.
- Public reading keys: ``reading_id``, ``tenant_id``, ``site_label``,
  ``monitor_label``, ``period``, ``reading_db``,
  ``warning_threshold_db``, ``critical_threshold_db`` (string or
  None), ``alert_level``, ``is_normal``, ``is_warning``, ``is_critical``,
  ``threshold_exceeded``, ``warning_exceeded``, ``critical_exceeded``,
  ``created_at``, ``created_by``, ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``live_sensor_integration=False``, fixed
  ``caller_supplied_notice`` and ``external_calls=0``.
- Reads: ``get_reading(tenant_id, reading_id)`` returns own-tenant public
  reading or None for missing/foreign ids. ``list_readings(tenant_id, *,
  alert_level=None, site_label=None, monitor_label=None, period=None,
  limit=200, offset=0)`` returns ``{'items','count'}`` ordered
  deterministically ``created_at DESC, reading_id ASC`` with validated
  alert-level (``normal``/``warning``/``critical``), normalized label/period
  filters and strict bounded pagination. ``list_alerts(tenant_id, *,
  alert_level=None, site_label=None, monitor_label=None, period=None,
  limit=200, offset=0)`` returns the same envelope restricted to
  warning/critical readings (optional exact ``warning``/``critical`` filter).
- Rollups: ``rollup_readings(tenant_id, *, group_by='period', site_label=None,
  monitor_label=None, period=None, alert_level=None)`` validates
  ``group_by`` in ``period``/``site``/``monitor``, optional same filters, and
  groups own-tenant readings by normalized key (display label taken
  deterministically from the earliest created/id reading in the group) into
  sorted groups with ``group_key``, ``label``, ``reading_count``,
  ``total_db`` (canonical decimal string sum), ``normal_count``,
  ``warning_count``, ``critical_count`` and ``alert_count`` plus overall
  totals ``group_count``, ``total_readings``, ``total_db``,
  ``normal_count``, ``warning_count``, ``critical_count`` and
  ``alert_count``. Convenience wrappers ``period_rollup``, ``site_rollup``
  and ``monitor_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, reading_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``noise_history``) returns chronological own-tenant append-only event rows
  with fixed keys ``event_id``, ``tenant_id``, ``reading_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural created/alert detail only;
  no secrets/raw input echo). SQLite triggers reject reading DELETE/UPDATE and
  event UPDATE/DELETE.
- All validation/secret/PII/notfound/conflict/limit/storage/clock/id-
  generator errors are fixed secret-free messages with status/code attributes
  and never echo raw inputs, labels, readings, ids, timestamps or paths. No
  network, email, buyer/supplier contact, live monitor/utility/SCADA feed,
  payment, provider, deployment, background thread or external action occurs.
  Synthetic local fixtures only. **NOT YET READY FOR PILOTS** retained.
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

NOISE_READINGS_TABLE = 'pilot_noise_monitoring_readings'
NOISE_EVENTS_TABLE = 'pilot_noise_monitoring_events'
READING_ID_PREFIX = 'noi_'
READING_ID_PATTERN = r'^noi_[0-9a-f]{24}$'
ALERT_LEVELS = ('normal', 'warning', 'critical')
ALERT_FILTER_LEVELS = ('warning', 'critical')
EVENT_ACTIONS = ('created', 'alert_raised')
GROUP_BYS = ('period', 'site', 'monitor')
MAX_NOISE_DB = Decimal('200')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_READINGS_PER_TENANT = 5000
HARD_MAX_READINGS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_PERIOD_CHARS = 64
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied noise readings and labels only; not a live sensor or '
    'sound-level meter, authority compliance measurement, regulatory report '
    'or alerting service.'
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
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_noise_monitoring_readings (
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    monitor_label TEXT NOT NULL,
    monitor_key TEXT NOT NULL,
    period_label TEXT NOT NULL,
    period_key TEXT NOT NULL,
    reading_db TEXT NOT NULL,
    warning_threshold_db TEXT NOT NULL,
    critical_threshold_db TEXT,
    alert_level TEXT NOT NULL CHECK(
        alert_level IN ('normal','warning','critical')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, reading_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_noise_monitoring_readings_tenant_created
    ON pilot_noise_monitoring_readings(tenant_id, created_at DESC, reading_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_noise_monitoring_readings_tenant_filters
    ON pilot_noise_monitoring_readings(
        tenant_id, site_key, monitor_key, period_key, alert_level);
CREATE TABLE IF NOT EXISTS pilot_noise_monitoring_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    reading_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','alert_raised')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_noise_monitoring_events_tenant
    ON pilot_noise_monitoring_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_noise_monitoring_readings_no_delete
    BEFORE DELETE ON pilot_noise_monitoring_readings
    BEGIN SELECT RAISE(ABORT, 'pilot noise monitoring readings are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_noise_monitoring_readings_no_update
    BEFORE UPDATE ON pilot_noise_monitoring_readings
    BEGIN SELECT RAISE(ABORT, 'pilot noise monitoring readings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_noise_monitoring_events_no_update
    BEFORE UPDATE ON pilot_noise_monitoring_events
    BEGIN SELECT RAISE(ABORT, 'pilot noise monitoring events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_noise_monitoring_events_no_delete
    BEFORE DELETE ON pilot_noise_monitoring_events
    BEGIN SELECT RAISE(ABORT, 'pilot noise monitoring events are append-only'); END;
"""


class NoiseMonitoringError(ValueError):
    """Fixed, secret-free noise monitoring error base."""

    status = 400
    code = 'noise_monitoring_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class NoiseMonitoringValidationError(NoiseMonitoringError):
    status = 422
    code = 'noise_monitoring_validation_error'


class NoiseMonitoringSecretError(NoiseMonitoringValidationError):
    code = 'noise_monitoring_secret_error'


class NoiseMonitoringPIIError(NoiseMonitoringValidationError):
    code = 'noise_monitoring_pii_error'


class NoiseMonitoringNotFoundError(NoiseMonitoringError):
    status = 404
    code = 'noise_monitoring_not_found'


class NoiseMonitoringConflictError(NoiseMonitoringError):
    status = 409
    code = 'noise_monitoring_conflict'


class NoiseMonitoringLimitError(NoiseMonitoringError):
    status = 409
    code = 'noise_monitoring_limit_reached'


class NoiseMonitoringStorageError(NoiseMonitoringError):
    status = 503
    code = 'noise_monitoring_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise NoiseMonitoringValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise NoiseMonitoringSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise NoiseMonitoringValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise NoiseMonitoringValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise NoiseMonitoringValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise NoiseMonitoringValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise NoiseMonitoringSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise NoiseMonitoringPIIError(label + ' must not contain personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise NoiseMonitoringValidationError(label + ' is invalid')
    return cleaned, key


def _clean_period(value):
    if not isinstance(value, str) or not value or len(value) > MAX_PERIOD_CHARS:
        raise NoiseMonitoringValidationError('period is invalid')
    if _SECRET_TEXT.search(value):
        raise NoiseMonitoringSecretError(
            'period must not contain secret-like values')
    if _PERIOD_RE.fullmatch(value) is None:
        raise NoiseMonitoringValidationError('period is invalid')
    key = unicodedata.normalize('NFKC', value).casefold()
    if not key or len(key) > MAX_PERIOD_CHARS:
        raise NoiseMonitoringValidationError('period is invalid')
    return value, key


def _clean_reading_id(value):
    if not isinstance(value, str) or _READING_ID_RE.fullmatch(value) is None:
        raise NoiseMonitoringValidationError('reading_id is invalid')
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
        raise NoiseMonitoringValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise NoiseMonitoringValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if (not value or value != value.strip() or len(value) > 80
                or _UNSIGNED_DECIMAL_RE.fullmatch(value) is None):
            raise NoiseMonitoringValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise NoiseMonitoringValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise NoiseMonitoringValidationError(label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise NoiseMonitoringValidationError(
            label + ' must be a finite bounded decimal')
    if parsed < 0:
        raise NoiseMonitoringValidationError(
            label + ' must be a zero-or-more bounded decimal')
    if parsed > MAX_NOISE_DB:
        raise NoiseMonitoringValidationError(
            label + ' exceeds the configured bound')
    text = _format_decimal(parsed)
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise NoiseMonitoringValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise NoiseMonitoringValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise NoiseMonitoringValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise NoiseMonitoringValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise NoiseMonitoringValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise NoiseMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise NoiseMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise NoiseMonitoringValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise NoiseMonitoringValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise NoiseMonitoringValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NoiseMonitoringValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise NoiseMonitoringValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise NoiseMonitoringValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise NoiseMonitoringValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_alert_filter(value, *, include_normal=True):
    allowed = ALERT_LEVELS if include_normal else ALERT_FILTER_LEVELS
    if not isinstance(value, str) or value not in allowed:
        raise NoiseMonitoringValidationError(
            'alert_level must be one of: ' + ', '.join(allowed))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise NoiseMonitoringValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise NoiseMonitoringValidationError(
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


class PilotNoiseMonitoringRegistry:
    """Private SQLite-backed tenant noise monitoring readings, alerts, rollups."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_readings_per_tenant=DEFAULT_MAX_READINGS_PER_TENANT):
        if now is not None and not callable(now):
            raise NoiseMonitoringValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise NoiseMonitoringValidationError('id_generator must be callable')
        if (type(max_readings_per_tenant) is not int
                or not 1 <= max_readings_per_tenant
                <= HARD_MAX_READINGS_PER_TENANT):
            raise NoiseMonitoringValidationError(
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
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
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
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable') from None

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
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable')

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
            raise NoiseMonitoringValidationError(
                'Noise monitoring registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Noise monitoring registry clock')
        except NoiseMonitoringValidationError:
            raise NoiseMonitoringValidationError(
                'Noise monitoring registry clock is invalid') from None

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
                    raise NoiseMonitoringValidationError(
                        'Noise monitoring id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _READING_ID_RE.fullmatch(candidate) is None):
                    raise NoiseMonitoringValidationError(
                        'Noise monitoring id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {NOISE_READINGS_TABLE}'
                ' WHERE tenant_id=? AND reading_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise NoiseMonitoringStorageError(
            'Could not allocate noise monitoring reading id')

    def _fetch_locked(self, tenant_id, reading_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {NOISE_READINGS_TABLE}'
                ' WHERE tenant_id=? AND reading_id=?',
                (tenant_id, reading_id)).fetchone()
        except sqlite3.Error:
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable') from None

    @staticmethod
    def _public(row):
        try:
            flags = _alert_flags(
                row['reading_db'], row['warning_threshold_db'],
                row['critical_threshold_db'])
        except (InvalidOperation, ValueError, TypeError):
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable') from None
        return {
            'reading_id': row['reading_id'],
            'tenant_id': row['tenant_id'],
            'site_label': row['site_label'],
            'monitor_label': row['monitor_label'],
            'period': row['period_label'],
            'reading_db': row['reading_db'],
            'warning_threshold_db': row['warning_threshold_db'],
            'critical_threshold_db': row['critical_threshold_db'],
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
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable')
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
                f'INSERT INTO {NOISE_EVENTS_TABLE}'
                '(tenant_id, reading_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, reading_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise NoiseMonitoringStorageError(
                'Noise monitoring registry storage unavailable') from None

    def create_reading(
            self, tenant_id, *, site_label, monitor_label, period,
            reading_db, warning_threshold_db,
            critical_threshold_db=None, actor=None, at=None,
            reading_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant noise reading."""
        if extra:
            raise NoiseMonitoringValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(site_label, 'site_label')
        monitor_display, monitor_key = _clean_label(monitor_label, 'monitor_label')
        period_display, period_key = _clean_period(period)
        reading_text = _canonical_decimal(
            reading_db, 'reading_db')
        warning_text = _canonical_decimal(
            warning_threshold_db, 'warning_threshold_db')
        if critical_threshold_db is None:
            critical_text = None
        else:
            critical_text = _canonical_decimal(
                critical_threshold_db, 'critical_threshold_db')
            if Decimal(critical_text) < Decimal(warning_text):
                raise NoiseMonitoringValidationError(
                    'critical_threshold_db must be greater than or equal '
                    'to warning_threshold_db')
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
                    f'SELECT COUNT(*) FROM {NOISE_READINGS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_readings_per_tenant:
                    self._rollback_quietly()
                    raise NoiseMonitoringLimitError(
                        'Noise monitoring reading limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {NOISE_READINGS_TABLE}'
                        ' WHERE tenant_id=? AND reading_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise NoiseMonitoringConflictError(
                            'Noise monitoring reading already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {NOISE_READINGS_TABLE}('
                    'tenant_id, reading_id, site_label, site_key, monitor_label,'
                    ' monitor_key, period_label, period_key, reading_db,'
                    ' warning_threshold_db, critical_threshold_db,'
                    ' alert_level, created_at, created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, site_display, site_key,
                     monitor_display, monitor_key, period_display, period_key,
                     reading_text, warning_text, critical_text,
                     flags['alert_level'], at_iso, actor))
                created_detail = {
                    'site_label': site_display,
                    'monitor_label': monitor_display,
                    'period': period_display,
                    'reading_db': reading_text,
                    'warning_threshold_db': warning_text,
                    'critical_threshold_db': critical_text,
                    'alert_level': flags['alert_level'],
                    'threshold_exceeded': flags['threshold_exceeded'],
                    'warning_exceeded': flags['warning_exceeded'],
                    'critical_exceeded': flags['critical_exceeded'],
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                if flags['alert_level'] != 'normal':
                    self._append_event_locked(
                        tenant_id, allocated_id, 'alert_raised', actor,
                        at_iso, {
                            'alert_level': flags['alert_level'],
                            'reading_db': reading_text,
                            'warning_threshold_db': warning_text,
                            'critical_threshold_db': critical_text,
                        })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except NoiseMonitoringError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable') from None
            if row is None:
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable')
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
                       monitor_label, period):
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
            _display, monitor_key = _clean_label(monitor_label, 'monitor_label')
            clauses.append('monitor_key=?')
            params.append(monitor_key)
        if period is not None:
            _display, period_key = _clean_period(period)
            clauses.append('period_key=?')
            params.append(period_key)
        return clauses, params

    def list_readings(self, tenant_id, *, alert_level=None, site_label=None,
                      monitor_label=None, period=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant readings deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period)
        query = (
            f'SELECT * FROM {NOISE_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_alerts(self, tenant_id, *, alert_level=None, site_label=None,
                    monitor_label=None, period=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List warning/critical own-tenant readings deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(
                alert_level, include_normal=False)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period)
        clauses.append("alert_level IN ('warning','critical')")
        query = (
            f'SELECT * FROM {NOISE_READINGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reading_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def rollup_readings(self, tenant_id, *, group_by='period',
                        site_label=None, monitor_label=None, period=None,
                        alert_level=None):
        """Deterministically aggregate own-tenant db by period/site/monitor."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, site_label=site_label,
            monitor_label=monitor_label, period=period)
        query = (
            f'SELECT * FROM {NOISE_READINGS_TABLE} WHERE '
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
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable') from None
            groups = {}
            totals = {
                'count': 0,
                'db': Decimal('0'),
                'normal': 0,
                'warning': 0,
                'critical': 0,
            }
            for row in rows:
                key = row[group_key_column]
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': row[label_column],
                        'reading_count': 0,
                        'db': Decimal('0'),
                        'normal_count': 0,
                        'warning_count': 0,
                        'critical_count': 0,
                    }
                    groups[key] = group
                reading = Decimal(row['reading_db'])
                level = row['alert_level']
                group['reading_count'] += 1
                group['db'] += reading
                group[f'{level}_count'] += 1
                totals['count'] += 1
                totals['db'] += reading
                totals[f'{level}'] += 1
            public_groups = []
            for key in sorted(groups):
                group = groups[key]
                warning_count = group['warning_count']
                critical_count = group['critical_count']
                public_groups.append({
                    'group_key': group['group_key'],
                    'label': group['label'],
                    'reading_count': group['reading_count'],
                    'total_db': _format_decimal(group['db']),
                    'normal_count': group['normal_count'],
                    'warning_count': warning_count,
                    'critical_count': critical_count,
                    'alert_count': warning_count + critical_count,
                })
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_readings': totals['count'],
                'total_db': _format_decimal(totals['db']),
                'normal_count': totals['normal'],
                'warning_count': totals['warning'],
                'critical_count': totals['critical'],
                'alert_count': totals['warning'] + totals['critical'],
            }

    def period_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                      period=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='period', site_label=site_label,
            monitor_label=monitor_label, period=period, alert_level=alert_level)

    def site_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                    period=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='site', site_label=site_label,
            monitor_label=monitor_label, period=period, alert_level=alert_level)

    def monitor_rollup(self, tenant_id, *, site_label=None, monitor_label=None,
                     period=None, alert_level=None):
        return self.rollup_readings(
            tenant_id, group_by='monitor', site_label=site_label,
            monitor_label=monitor_label, period=period, alert_level=alert_level)

    def list_history(self, tenant_id, reading_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only usage events."""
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
            f'SELECT * FROM {NOISE_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise NoiseMonitoringStorageError(
                    'Noise monitoring registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    noise_history = list_history


NoiseMonitoringRegistry = PilotNoiseMonitoringRegistry
PilotNoiseMonitoringStore = PilotNoiseMonitoringRegistry
NoiseMonitoringStore = PilotNoiseMonitoringRegistry

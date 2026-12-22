"""Tenant-scoped pilot tyre management registry backend (A403, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_vibration_monitoring.py`` (A402) stores caller-supplied vibration
  readings (site/monitor/unit/period labels, ppv values/thresholds, rollups);
  it has no vehicle/wheel-position/tyre labels, tread-depth/pressure values
  with units, fitted/spare/removed status labels, fitted/removed dates or
  vehicle/position tyre rollups.
- ``pilot_noise_monitoring.py`` (A400) and ``pilot_water_usage.py`` (A397)
  store caller-supplied noise/water readings with thresholds/rollups;
  neither stores tyres or vehicle/position tyre records. ``pilot_vehicle_registry.py``
  (A358) stores tanker/vehicle metadata only; ``pilot_inspections.py`` (A367)
  stores asset inspections; ``pilot_permits.py`` (A373) stores permits.
  None stores tenant tyre records or tread/pressure alert state; no existing
  capability is duplicated or edited.

Honesty boundary: records are **caller-supplied labels and values only**.
This module never talks to a tyre sensor/TPMS, telematics feed, vehicle,
authority, workshop or external service, performs no live monitoring and
makes no external calls. It never claims regulatory compliance, roadworthiness,
tyre-condition verification or a real sensor reading. Every public record
carries ``caller_supplied_only=True``, ``live_telemetry_integration=False``,
``sensor_verified=False``, ``regulatory_compliance_claimed=False``,
``tyre_condition_verified=False``, the fixed ``caller_supplied_notice`` and
``external_calls=0``. Labels are bounded secret/PII-free strings; no personal/
customer/contact/price/cost/currency/free-text/secret columns exist.
Synthetic tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``TYRE_RECORDS_TABLE='pilot_tyre_records'``,
  ``TYRE_EVENTS_TABLE='pilot_tyre_record_events'``,
  ``RECORD_ID_PREFIX='tyr_'``, ``RECORD_ID_PATTERN=r'^tyr_[0-9a-f]{24}$'``,
  ``ALERT_LEVELS=('normal','warning','critical')``,
  ``ALERT_FILTER_LEVELS=('warning','critical')``,
  ``TYRE_STATUSES=('fitted','spare','removed')``,
  ``EVENT_ACTIONS=('created','alert_raised')``,
  ``GROUP_BYS=('vehicle','position')``,
  ``MAX_TREAD_DEPTH=Decimal('100')``, ``MAX_PRESSURE=Decimal('1000')``,
  ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_RECORDS_PER_TENANT=5000`` /
  ``HARD_MAX_RECORDS_PER_TENANT=10000``, label/unit/list bounds,
  ``CALLER_SUPPLIED_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotTyreRecordRegistry(path, *, now=None, id_generator=None,
  max_records_per_tenant=5000)`` (aliases ``TyreRecordRegistry``,
  ``PilotTyreRecordStore``, ``TyreRecordStore``) persists tables
  ``pilot_tyre_records`` and append-only ``pilot_tyre_record_events`` in
  private SQLite via ``prepare_private_sqlite`` (0600 file / 0700 directory;
  ``:memory:``; context manager; idempotent close; blank/invalid/directory/
  symlink paths rejected; closed stores refuse work). Callers may pass an
  isolated test path or the existing private ``pilot.sqlite3`` path for future
  wiring without adding a database file. Record ids default
  ``tyr_<24 lowercase hex>`` or optional ``id_generator(prefix)`` with bounded
  collision retry; explicit optional ``record_id`` must match the pattern.
  Identity is scoped by ``(tenant_id, tyre_record_id)``; same ids/labels may
  exist independently in another tenant. Records are immutable and retained:
  no update/delete method exists; schema has no price, cost, currency,
  customer, contact, email, phone, address, person/name, secret, token,
  password, notes, authority/feed or live-sensor/device columns.
- ``create_record(tenant_id, *, vehicle_label, wheel_position_label,
  tyre_label, tread_depth_value, tread_depth_unit_label, pressure_value,
  pressure_unit_label, status_label, fitted_date, removed_date=None,
  warning_tread_threshold, critical_tread_threshold=None, actor=None,
  at=None, record_id=None, **extra)`` validates clean bounded tenant;
  secret/PII-free bounded labels for vehicle, wheel position and tyre;
  bounded secret/PII-free unit labels (trimmed display, <=32 chars, casefold
  keys, no unit conversion); status in ``fitted``/``spare``/``removed``;
  strict calendar dates ``fitted_date`` and optional ``removed_date``
  (``YYYY-MM-DD`` or date; ``removed_date >= fitted_date``; required when
  status is ``removed``); bounded canonical non-negative decimals
  ``tread_depth_value`` (<=``MAX_TREAD_DEPTH``) and ``pressure_value``
  (<=``MAX_PRESSURE``) each <=6 fractional places; caller-supplied
  ``warning_tread_threshold`` and optional ``critical_tread_threshold``
  (<=``MAX_TREAD_DEPTH``, critical <= warning when supplied); actor (default
  ``system``; secret-like text stored ``[REDACTED]``); injected clock or
  explicit aware ``at``; extra keyword fields rejected fixed ``'Unsupported
  fields are not accepted'``. Deterministic alert flags from caller-supplied
  tread thresholds: ``critical`` when critical is set and tread <= critical;
  else ``warning`` when tread <= warning; else ``normal`` (exact boundaries
  inclusive; critical takes precedence). Creates one immutable record with
  UTC created metadata, per-tenant count cap, duplicate explicit record-id
  conflict ``'Tyre record already exists'``, and appends a ``created`` event
  atomically plus an ``alert_raised`` event when alert level is warning or
  critical; failures write neither record nor events.
- Public record keys: ``tyre_record_id``, ``tenant_id``, ``vehicle_label``,
  ``wheel_position_label``, ``tyre_label``, ``tread_depth_value``,
  ``tread_depth_unit_label``, ``pressure_value``, ``pressure_unit_label``,
  ``status_label``, ``is_fitted``, ``is_spare``, ``is_removed``,
  ``fitted_date``, ``removed_date``, ``warning_tread_threshold``,
  ``critical_tread_threshold`` (string or None), ``alert_level``,
  ``is_normal``, ``is_warning``, ``is_critical``, ``threshold_breached``,
  ``warning_breached``, ``critical_breached``, ``created_at``,
  ``created_by``, ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``live_telemetry_integration=False``,
  ``sensor_verified=False``, ``regulatory_compliance_claimed=False``,
  ``tyre_condition_verified=False``, fixed ``caller_supplied_notice`` and
  ``external_calls=0``.
- Reads: ``get_record(tenant_id, tyre_record_id)`` returns own-tenant public
  record or None for missing/foreign ids. ``list_records(tenant_id, *,
  alert_level=None, vehicle_label=None, wheel_position_label=None,
  tyre_label=None, status_label=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered deterministically ``created_at DESC,
  tyre_record_id ASC`` with validated alert-level/label/status filters and
  strict bounded pagination. ``list_alerts(tenant_id, *, alert_level=None,
  vehicle_label=None, wheel_position_label=None, tyre_label=None,
  status_label=None, limit=200, offset=0)`` returns the same envelope
  restricted to warning/critical records (optional exact warning/critical
  filter).
- Rollups: ``rollup_records(tenant_id, *, group_by='vehicle',
  vehicle_label=None, wheel_position_label=None, tyre_label=None,
  status_label=None, alert_level=None)`` validates ``group_by`` in
  ``vehicle``/``position``, applies optional filters, and groups own-tenant
  records by normalized key (display label from earliest created/id record
  in the group) into sorted groups with ``group_key``, ``label``,
  ``record_count``, ``total_tread_depth``, ``min_tread_depth``,
  ``max_tread_depth``, ``tread_depth_unit_labels``,
  ``pressure_unit_labels``, ``normal_count``, ``warning_count``,
  ``critical_count``, ``alert_count``, ``fitted_count``, ``spare_count``
  and ``removed_count`` plus overall totals ``tenant_id``, ``group_by``,
  ``groups``, ``group_count``, ``total_records``, ``total_tread_depth``,
  ``min_tread_depth``, ``max_tread_depth``, ``tread_depth_unit_labels``,
  ``pressure_unit_labels``, ``normal_count``, ``warning_count``,
  ``critical_count``, ``alert_count``, ``fitted_count``, ``spare_count`` and
  ``removed_count``. Sums/min/max use caller-supplied numeric values without
  unit conversion. Convenience wrappers ``vehicle_rollup`` and
  ``position_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, tyre_record_id=None, *,
  action=None, limit=200, offset=0)`` (aliases ``list_audit``/
  ``list_events``/``tyre_history``) returns chronological own-tenant
  append-only event rows with fixed keys ``event_id``, ``tenant_id``,
  ``tyre_record_id``, ``action``, ``actor``, ``at``, ``detail`` (safe
  structural created/alert detail only; no secrets/raw input echo). SQLite
  triggers reject record DELETE/UPDATE and event UPDATE/DELETE.
- All validation/secret/PII/notfound/conflict/limit/storage/clock/id-
  generator errors are fixed secret-free messages with status/code attributes
  and never echo raw inputs, labels, values, units, dates, ids or paths.
"""
from __future__ import annotations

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

TYRE_RECORDS_TABLE = 'pilot_tyre_records'
TYRE_EVENTS_TABLE = 'pilot_tyre_record_events'
RECORD_ID_PREFIX = 'tyr_'
RECORD_ID_PATTERN = r'^tyr_[0-9a-f]{24}$'
ALERT_LEVELS = ('normal', 'warning', 'critical')
ALERT_FILTER_LEVELS = ('warning', 'critical')
TYRE_STATUSES = ('fitted', 'spare', 'removed')
EVENT_ACTIONS = ('created', 'alert_raised')
GROUP_BYS = ('vehicle', 'position')
MAX_TREAD_DEPTH = Decimal('100')
MAX_PRESSURE = Decimal('1000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_RECORDS_PER_TENANT = 5000
HARD_MAX_RECORDS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_UNIT_CHARS = 32
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied tyre record labels and values only; not a live TPMS, '
    'telematics or tyre sensor measurement, not authority/roadworthiness '
    'compliance evidence, regulatory report or alerting service.'
)
_RECORD_ID_RE = re.compile(RECORD_ID_PATTERN)
_UNSIGNED_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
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
CREATE TABLE IF NOT EXISTS pilot_tyre_records (
    tenant_id TEXT NOT NULL,
    tyre_record_id TEXT NOT NULL,
    vehicle_label TEXT NOT NULL,
    vehicle_key TEXT NOT NULL,
    wheel_position_label TEXT NOT NULL,
    wheel_position_key TEXT NOT NULL,
    tyre_label TEXT NOT NULL,
    tyre_key TEXT NOT NULL,
    tread_depth_value TEXT NOT NULL,
    tread_depth_unit_label TEXT NOT NULL,
    tread_depth_unit_key TEXT NOT NULL,
    pressure_value TEXT NOT NULL,
    pressure_unit_label TEXT NOT NULL,
    pressure_unit_key TEXT NOT NULL,
    status_label TEXT NOT NULL CHECK(status_label IN (
        'fitted','spare','removed')),
    fitted_date TEXT NOT NULL,
    removed_date TEXT,
    warning_tread_threshold TEXT NOT NULL,
    critical_tread_threshold TEXT,
    alert_level TEXT NOT NULL CHECK(
        alert_level IN ('normal','warning','critical')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, tyre_record_id),
    CHECK(removed_date IS NULL OR removed_date >= fitted_date)
);
CREATE INDEX IF NOT EXISTS idx_pilot_tyre_records_tenant_created
    ON pilot_tyre_records(tenant_id, created_at DESC, tyre_record_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_tyre_records_tenant_filters
    ON pilot_tyre_records(
        tenant_id, vehicle_key, wheel_position_key, status_label, alert_level);
CREATE TABLE IF NOT EXISTS pilot_tyre_record_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    tyre_record_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','alert_raised')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_tyre_events_tenant
    ON pilot_tyre_record_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_tyre_records_no_delete
    BEFORE DELETE ON pilot_tyre_records
    BEGIN SELECT RAISE(ABORT, 'pilot tyre records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tyre_records_no_update
    BEFORE UPDATE ON pilot_tyre_records
    BEGIN SELECT RAISE(ABORT, 'pilot tyre records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tyre_events_no_update
    BEFORE UPDATE ON pilot_tyre_record_events
    BEGIN SELECT RAISE(ABORT, 'pilot tyre record events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tyre_events_no_delete
    BEFORE DELETE ON pilot_tyre_record_events
    BEGIN SELECT RAISE(ABORT, 'pilot tyre record events are append-only'); END;
"""


class TyreRecordError(ValueError):
    """Fixed, secret-free tyre-record error base."""

    status = 400
    code = 'tyre_record_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class TyreRecordValidationError(TyreRecordError):
    status = 422
    code = 'tyre_record_validation_error'


class TyreRecordSecretError(TyreRecordValidationError):
    code = 'tyre_record_secret_error'


class TyreRecordPIIError(TyreRecordValidationError):
    code = 'tyre_record_pii_error'


class TyreRecordNotFoundError(TyreRecordError):
    status = 404
    code = 'tyre_record_not_found'


class TyreRecordConflictError(TyreRecordError):
    status = 409
    code = 'tyre_record_conflict'


class TyreRecordLimitError(TyreRecordError):
    status = 409
    code = 'tyre_record_limit_reached'


class TyreRecordStorageError(TyreRecordError):
    status = 503
    code = 'tyre_record_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise TyreRecordValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise TyreRecordSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise TyreRecordValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise TyreRecordValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise TyreRecordValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise TyreRecordValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise TyreRecordSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise TyreRecordPIIError(label + ' must not contain personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise TyreRecordValidationError(label + ' is invalid')
    return cleaned, key


def _clean_unit_label(value, label):
    return _clean_label(value, label, max_chars=MAX_UNIT_CHARS)


def _clean_record_id(value):
    if not isinstance(value, str) or _RECORD_ID_RE.fullmatch(value) is None:
        raise TyreRecordValidationError('record_id is invalid')
    return value


def _clean_status(value):
    if value not in TYRE_STATUSES:
        raise TyreRecordValidationError(
            'status_label must be one of: ' + ', '.join(TYRE_STATUSES))
    return value


def _clean_date(value, label):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise TyreRecordValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise TyreRecordValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise TyreRecordValidationError(message) from None
    return parsed.isoformat()


def _format_decimal(parsed):
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    return text


def _canonical_decimal(value, label, maximum):
    if isinstance(value, bool) or value is None:
        raise TyreRecordValidationError(label + ' must be a bounded decimal')
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise TyreRecordValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if (not value or value != value.strip() or len(value) > 80
                or _UNSIGNED_DECIMAL_RE.fullmatch(value) is None):
            raise TyreRecordValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise TyreRecordValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise TyreRecordValidationError(label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise TyreRecordValidationError(
            label + ' must be a finite bounded decimal')
    if parsed < 0:
        raise TyreRecordValidationError(
            label + ' must be a zero-or-more bounded decimal')
    if parsed > maximum:
        raise TyreRecordValidationError(
            label + ' exceeds the configured bound')
    text = _format_decimal(parsed)
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise TyreRecordValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise TyreRecordValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise TyreRecordValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise TyreRecordValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise TyreRecordValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise TyreRecordValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise TyreRecordValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise TyreRecordValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TyreRecordValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise TyreRecordValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise TyreRecordValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise TyreRecordValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_alert_filter(value, *, include_normal=True):
    allowed = ALERT_LEVELS if include_normal else ALERT_FILTER_LEVELS
    if not isinstance(value, str) or value not in allowed:
        raise TyreRecordValidationError(
            'alert_level must be one of: ' + ', '.join(allowed))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise TyreRecordValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise TyreRecordValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _alert_flags(reading_text, warning_text, critical_text):
    reading = Decimal(reading_text)
    warning = Decimal(warning_text)
    critical = None if critical_text is None else Decimal(critical_text)
    warning_breached = reading <= warning
    critical_breached = critical is not None and reading <= critical
    if critical_breached:
        level = 'critical'
    elif warning_breached:
        level = 'warning'
    else:
        level = 'normal'
    return {
        'alert_level': level,
        'is_normal': level == 'normal',
        'is_warning': level == 'warning',
        'is_critical': level == 'critical',
        'threshold_breached': level != 'normal',
        'warning_breached': warning_breached,
        'critical_breached': critical_breached,
    }


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotTyreRecordRegistry:
    """Private SQLite-backed tenant tyre records, alerts and rollups."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT):
        if now is not None and not callable(now):
            raise TyreRecordValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise TyreRecordValidationError('id_generator must be callable')
        if (type(max_records_per_tenant) is not int
                or not 1 <= max_records_per_tenant
                <= HARD_MAX_RECORDS_PER_TENANT):
            raise TyreRecordValidationError(
                'max_records_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RECORDS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_records_per_tenant = max_records_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path).strip() or self.path.is_symlink()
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
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable') from None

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
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable')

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
            raise TyreRecordValidationError(
                'Tyre record registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Tyre record registry clock')
        except TyreRecordValidationError:
            raise TyreRecordValidationError(
                'Tyre record registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = RECORD_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(RECORD_ID_PREFIX)
                except Exception:
                    raise TyreRecordValidationError(
                        'Tyre record id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _RECORD_ID_RE.fullmatch(candidate) is None):
                    raise TyreRecordValidationError(
                        'Tyre record id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {TYRE_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND tyre_record_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise TyreRecordStorageError('Could not allocate tyre record id')

    def _fetch_locked(self, tenant_id, tyre_record_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {TYRE_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND tyre_record_id=?',
                (tenant_id, tyre_record_id)).fetchone()
        except sqlite3.Error:
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable') from None

    @staticmethod
    def _public(row):
        try:
            flags = _alert_flags(
                row['tread_depth_value'], row['warning_tread_threshold'],
                row['critical_tread_threshold'])
        except (InvalidOperation, ValueError, TypeError):
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable') from None
        status = row['status_label']
        return {
            'tyre_record_id': row['tyre_record_id'],
            'tenant_id': row['tenant_id'],
            'vehicle_label': row['vehicle_label'],
            'wheel_position_label': row['wheel_position_label'],
            'tyre_label': row['tyre_label'],
            'tread_depth_value': row['tread_depth_value'],
            'tread_depth_unit_label': row['tread_depth_unit_label'],
            'pressure_value': row['pressure_value'],
            'pressure_unit_label': row['pressure_unit_label'],
            'status_label': status,
            'is_fitted': status == 'fitted',
            'is_spare': status == 'spare',
            'is_removed': status == 'removed',
            'fitted_date': row['fitted_date'],
            'removed_date': row['removed_date'],
            'warning_tread_threshold': row['warning_tread_threshold'],
            'critical_tread_threshold': row['critical_tread_threshold'],
            'alert_level': flags['alert_level'],
            'is_normal': flags['is_normal'],
            'is_warning': flags['is_warning'],
            'is_critical': flags['is_critical'],
            'threshold_breached': flags['threshold_breached'],
            'warning_breached': flags['warning_breached'],
            'critical_breached': flags['critical_breached'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_telemetry_integration': False,
            'sensor_verified': False,
            'regulatory_compliance_claimed': False,
            'tyre_condition_verified': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'tyre_record_id': row['tyre_record_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, tyre_record_id, action, actor,
                             at, detail):
        try:
            self._db.execute(
                f'INSERT INTO {TYRE_EVENTS_TABLE}'
                '(tenant_id, tyre_record_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, tyre_record_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise TyreRecordStorageError(
                'Tyre record registry storage unavailable') from None

    def create_record(
            self, tenant_id, *, vehicle_label, wheel_position_label,
            tyre_label, tread_depth_value, tread_depth_unit_label,
            pressure_value, pressure_unit_label, status_label, fitted_date,
            removed_date=None, warning_tread_threshold,
            critical_tread_threshold=None, actor=None, at=None,
            record_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant tyre record."""
        if extra:
            raise TyreRecordValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        vehicle_display, vehicle_key = _clean_label(
            vehicle_label, 'vehicle_label')
        position_display, position_key = _clean_label(
            wheel_position_label, 'wheel_position_label')
        tyre_display, tyre_key = _clean_label(tyre_label, 'tyre_label')
        tread_unit_display, tread_unit_key = _clean_unit_label(
            tread_depth_unit_label, 'tread_depth_unit_label')
        pressure_unit_display, pressure_unit_key = _clean_unit_label(
            pressure_unit_label, 'pressure_unit_label')
        status = _clean_status(status_label)
        fitted = _clean_date(fitted_date, 'fitted_date')
        removed = (None if removed_date is None
                   else _clean_date(removed_date, 'removed_date'))
        if status == 'removed' and removed is None:
            raise TyreRecordValidationError(
                'removed_date is required when status_label is removed')
        if removed is not None and removed < fitted:
            raise TyreRecordValidationError(
                'removed_date must not be before fitted_date')
        tread_text = _canonical_decimal(
            tread_depth_value, 'tread_depth_value', MAX_TREAD_DEPTH)
        pressure_text = _canonical_decimal(
            pressure_value, 'pressure_value', MAX_PRESSURE)
        warning_text = _canonical_decimal(
            warning_tread_threshold, 'warning_tread_threshold',
            MAX_TREAD_DEPTH)
        if critical_tread_threshold is None:
            critical_text = None
        else:
            critical_text = _canonical_decimal(
                critical_tread_threshold, 'critical_tread_threshold',
                MAX_TREAD_DEPTH)
            if Decimal(critical_text) > Decimal(warning_text):
                raise TyreRecordValidationError(
                    'critical_tread_threshold must be less than or equal '
                    'to warning_tread_threshold')
        flags = _alert_flags(tread_text, warning_text, critical_text)
        actor = _clean_actor(actor)
        explicit_id = (
            None if record_id is None else _clean_record_id(record_id))
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {TYRE_RECORDS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_records_per_tenant:
                    self._rollback_quietly()
                    raise TyreRecordLimitError(
                        'Tyre record limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {TYRE_RECORDS_TABLE}'
                        ' WHERE tenant_id=? AND tyre_record_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise TyreRecordConflictError(
                            'Tyre record already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {TYRE_RECORDS_TABLE}('
                    'tenant_id, tyre_record_id, vehicle_label, vehicle_key,'
                    ' wheel_position_label, wheel_position_key, tyre_label,'
                    ' tyre_key, tread_depth_value, tread_depth_unit_label,'
                    ' tread_depth_unit_key, pressure_value,'
                    ' pressure_unit_label, pressure_unit_key, status_label,'
                    ' fitted_date, removed_date, warning_tread_threshold,'
                    ' critical_tread_threshold, alert_level, created_at,'
                    ' created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, vehicle_display, vehicle_key,
                     position_display, position_key, tyre_display, tyre_key,
                     tread_text, tread_unit_display, tread_unit_key,
                     pressure_text, pressure_unit_display, pressure_unit_key,
                     status, fitted, removed, warning_text, critical_text,
                     flags['alert_level'], at_iso, actor))
                created_detail = {
                    'vehicle_label': vehicle_display,
                    'wheel_position_label': position_display,
                    'tyre_label': tyre_display,
                    'tread_depth_value': tread_text,
                    'tread_depth_unit_label': tread_unit_display,
                    'pressure_value': pressure_text,
                    'pressure_unit_label': pressure_unit_display,
                    'status_label': status,
                    'fitted_date': fitted,
                    'removed_date': removed,
                    'warning_tread_threshold': warning_text,
                    'critical_tread_threshold': critical_text,
                    'alert_level': flags['alert_level'],
                    'threshold_breached': flags['threshold_breached'],
                    'warning_breached': flags['warning_breached'],
                    'critical_breached': flags['critical_breached'],
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                if flags['alert_level'] != 'normal':
                    self._append_event_locked(
                        tenant_id, allocated_id, 'alert_raised', actor,
                        at_iso, {
                            'alert_level': flags['alert_level'],
                            'tread_depth_value': tread_text,
                            'tread_depth_unit_label': tread_unit_display,
                            'warning_tread_threshold': warning_text,
                            'critical_tread_threshold': critical_text,
                        })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except TyreRecordError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable') from None
            if row is None:
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable')
            return self._public(row)

    create_tyre_record = create_record

    def get_record(self, tenant_id, tyre_record_id):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        tyre_record_id = _clean_record_id(tyre_record_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, tyre_record_id)
            return None if row is None else self._public(row)

    def _query_filters(
            self, tenant_id, *, alert_level, vehicle_label,
            wheel_position_label, tyre_label, status_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if alert_level is not None:
            clauses.append('alert_level=?')
            params.append(alert_level)
        if vehicle_label is not None:
            _display, vehicle_key = _clean_label(
                vehicle_label, 'vehicle_label')
            clauses.append('vehicle_key=?')
            params.append(vehicle_key)
        if wheel_position_label is not None:
            _display, position_key = _clean_label(
                wheel_position_label, 'wheel_position_label')
            clauses.append('wheel_position_key=?')
            params.append(position_key)
        if tyre_label is not None:
            _display, tyre_key = _clean_label(tyre_label, 'tyre_label')
            clauses.append('tyre_key=?')
            params.append(tyre_key)
        if status_label is not None:
            clauses.append('status_label=?')
            params.append(status_label)
        return clauses, params

    def list_records(
            self, tenant_id, *, alert_level=None, vehicle_label=None,
            wheel_position_label=None, tyre_label=None, status_label=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant tyre records deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        if status_label is not None:
            status_label = _clean_status(status_label)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, vehicle_label=vehicle_label,
            wheel_position_label=wheel_position_label, tyre_label=tyre_label,
            status_label=status_label)
        query = (
            f'SELECT * FROM {TYRE_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, tyre_record_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_alerts(
            self, tenant_id, *, alert_level=None, vehicle_label=None,
            wheel_position_label=None, tyre_label=None, status_label=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        """List warning/critical own-tenant tyre records deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if alert_level is not None:
            alert_level = _clean_alert_filter(
                alert_level, include_normal=False)
        if status_label is not None:
            status_label = _clean_status(status_label)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, vehicle_label=vehicle_label,
            wheel_position_label=wheel_position_label, tyre_label=tyre_label,
            status_label=status_label)
        clauses.append("alert_level IN ('warning','critical')")
        query = (
            f'SELECT * FROM {TYRE_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, tyre_record_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def rollup_records(
            self, tenant_id, *, group_by='vehicle', vehicle_label=None,
            wheel_position_label=None, tyre_label=None, status_label=None,
            alert_level=None):
        """Deterministically aggregate own-tenant tyre records."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if alert_level is not None:
            alert_level = _clean_alert_filter(alert_level)
        if status_label is not None:
            status_label = _clean_status(status_label)
        clauses, params = self._query_filters(
            tenant_id, alert_level=alert_level, vehicle_label=vehicle_label,
            wheel_position_label=wheel_position_label, tyre_label=tyre_label,
            status_label=status_label)
        query = (
            f'SELECT * FROM {TYRE_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, tyre_record_id ASC')
        group_key_column = {
            'vehicle': 'vehicle_key',
            'position': 'wheel_position_key',
        }[group_by]
        label_column = {
            'vehicle': 'vehicle_label',
            'position': 'wheel_position_label',
        }[group_by]
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable') from None
            groups = {}

            def _new_group(key, label):
                return {
                    'group_key': key, 'label': label, 'count': 0,
                    'tread_total': Decimal('0'), 'tread_min': None,
                    'tread_max': None, 'tread_units': set(),
                    'pressure_units': set(), 'normal': 0, 'warning': 0,
                    'critical': 0, 'fitted': 0, 'spare': 0, 'removed': 0,
                }

            totals = _new_group(None, None)
            for row in rows:
                key = row[group_key_column]
                group = groups.get(key)
                if group is None:
                    group = _new_group(key, row[label_column])
                    groups[key] = group
                tread = Decimal(row['tread_depth_value'])
                level = row['alert_level']
                status = row['status_label']
                for target in (group, totals):
                    target['count'] += 1
                    target['tread_total'] += tread
                    target['tread_min'] = (
                        tread if target['tread_min'] is None
                        else min(target['tread_min'], tread))
                    target['tread_max'] = (
                        tread if target['tread_max'] is None
                        else max(target['tread_max'], tread))
                    target['tread_units'].add(
                        row['tread_depth_unit_label'])
                    target['pressure_units'].add(row['pressure_unit_label'])
                    target[f'{level}'] += 1
                    target[status] += 1

            def _public_group(source):
                warning_count = source['warning']
                critical_count = source['critical']
                return {
                    'record_count': source['count'],
                    'total_tread_depth': _format_decimal(
                        source['tread_total']),
                    'min_tread_depth': (
                        None if source['tread_min'] is None
                        else _format_decimal(source['tread_min'])),
                    'max_tread_depth': (
                        None if source['tread_max'] is None
                        else _format_decimal(source['tread_max'])),
                    'tread_depth_unit_labels': sorted(
                        source['tread_units']),
                    'pressure_unit_labels': sorted(
                        source['pressure_units']),
                    'normal_count': source['normal'],
                    'warning_count': warning_count,
                    'critical_count': critical_count,
                    'alert_count': warning_count + critical_count,
                    'fitted_count': source['fitted'],
                    'spare_count': source['spare'],
                    'removed_count': source['removed'],
                }

            public_groups = []
            for key in sorted(groups):
                group = groups[key]
                item = _public_group(group)
                item['group_key'] = group['group_key']
                item['label'] = group['label']
                public_groups.append(item)
            overall = _public_group(totals)
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_records': totals['count'],
                'total_tread_depth': overall['total_tread_depth'],
                'min_tread_depth': overall['min_tread_depth'],
                'max_tread_depth': overall['max_tread_depth'],
                'tread_depth_unit_labels': overall[
                    'tread_depth_unit_labels'],
                'pressure_unit_labels': overall['pressure_unit_labels'],
                'normal_count': overall['normal_count'],
                'warning_count': overall['warning_count'],
                'critical_count': overall['critical_count'],
                'alert_count': overall['alert_count'],
                'fitted_count': overall['fitted_count'],
                'spare_count': overall['spare_count'],
                'removed_count': overall['removed_count'],
            }

    def vehicle_rollup(
            self, tenant_id, *, vehicle_label=None,
            wheel_position_label=None, tyre_label=None, status_label=None,
            alert_level=None):
        return self.rollup_records(
            tenant_id, group_by='vehicle', vehicle_label=vehicle_label,
            wheel_position_label=wheel_position_label, tyre_label=tyre_label,
            status_label=status_label, alert_level=alert_level)

    def position_rollup(
            self, tenant_id, *, vehicle_label=None,
            wheel_position_label=None, tyre_label=None, status_label=None,
            alert_level=None):
        return self.rollup_records(
            tenant_id, group_by='position', vehicle_label=vehicle_label,
            wheel_position_label=wheel_position_label, tyre_label=tyre_label,
            status_label=status_label, alert_level=alert_level)

    wheel_position_rollup = position_rollup

    def list_history(self, tenant_id, tyre_record_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only tyre record events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if tyre_record_id is not None:
            clauses.append('tyre_record_id=?')
            params.append(_clean_record_id(tyre_record_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {TYRE_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TyreRecordStorageError(
                    'Tyre record registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    tyre_history = list_history


TyreRecordRegistry = PilotTyreRecordRegistry
PilotTyreRecordStore = PilotTyreRecordRegistry
TyreRecordStore = PilotTyreRecordRegistry

__all__ = [
    'TYRE_RECORDS_TABLE',
    'TYRE_EVENTS_TABLE',
    'RECORD_ID_PREFIX',
    'RECORD_ID_PATTERN',
    'ALERT_LEVELS',
    'ALERT_FILTER_LEVELS',
    'TYRE_STATUSES',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'MAX_TREAD_DEPTH',
    'MAX_PRESSURE',
    'MAX_DECIMAL_PLACES',
    'DEFAULT_MAX_RECORDS_PER_TENANT',
    'HARD_MAX_RECORDS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_UNIT_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'TyreRecordError',
    'TyreRecordValidationError',
    'TyreRecordSecretError',
    'TyreRecordPIIError',
    'TyreRecordNotFoundError',
    'TyreRecordConflictError',
    'TyreRecordLimitError',
    'TyreRecordStorageError',
    'PilotTyreRecordRegistry',
    'TyreRecordRegistry',
    'PilotTyreRecordStore',
    'TyreRecordStore',
]

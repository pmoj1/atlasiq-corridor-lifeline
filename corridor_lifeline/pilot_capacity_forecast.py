"""Tenant-scoped pilot capacity forecast backend (A457, stdlib only).

Audit of related existing modules before adding this module (2026-12-22):
- ``pilot_fuel_forecast.py`` (A353) stores daily fuel usage rows and projects
  fuel consumption with weekday factors, a descriptive variance band and
  existing ``fuel_ingestion.runway`` projection. It has no caller-supplied
  time-series ordinary-least-squares linear trend, caller-supplied capacity
  threshold projection, days-to-threshold from an injected instant, warning
  flags or append-only capacity forecast audit events. This module does not
  edit, import or duplicate A353 weekly-factor/runway logic.
- ``pilot_fuel_thresholds.py`` (A345) stores stateful fuel runway threshold
  alert rules with hysteresis/cooldown/escalation tiers; it is not a capacity
  usage-trend forecast or days-to-threshold projection.
- ``pilot_usage_metering.py`` (A307), ``pilot_usage_alerts.py`` (A320) and
  ``pilot_quota_policy.py`` (A337) count fixed API/document/export usage units
  and evaluate percentage quota states; none stores synthetic time-series
  samples or linearly projects usage to a caller-supplied capacity threshold.
- Existing private-SQLite, immutable-snapshot retention, append-only event,
  bounded list/count and fixed secret-free error patterns from sibling pilot
  modules are composed here. The paths ``corridor_lifeline/
  pilot_capacity_forecast.py`` and ``tests/test_pilot_capacity_forecast.py``
  were verified free on origin before coding. No existing files are edited.

Modelled/synthetic honesty boundary: all usage samples, thresholds and warning
windows are caller-supplied synthetic numbers only. Outputs are deterministic
ordinary-least-squares linear extrapolations (``model_kind=
'ordinary_least_squares_linear_trend'``, ``modelled_only=True``,
``synthetic_only=True``, ``record_source='caller_supplied_synthetic'``), not
measured real usage, not a calibrated forecast, not pricing/billing/customer
evidence. No real usage, customer, licence, price or capacity claims are
invented; no notifications/email are sent, no mail transport or external call
exists (``notification_sent=False``, ``email_sent=False``,
``external_calls=0``). **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``FORECASTS_TABLE='pilot_capacity_forecasts'``,
  ``EVENTS_TABLE='pilot_capacity_forecast_events'``,
  ``FORECAST_ID_PREFIX='pcf_'``,
  ``FORECAST_ID_PATTERN=r'^pcf_[0-9a-f]{24}$'``,
  ``FORECAST_STATUSES=('threshold_reached','projected_to_threshold',
  'not_projecting_to_threshold')``, ``WARNING_LEVELS=('ok','warning',
  'critical')``,
  ``WARNING_FLAGS=('threshold_reached',
  'threshold_within_critical_days','threshold_within_warning_days',
  'flat_or_declining_trend')``, ``EVENT_ACTIONS=('forecast_created',)``,
  ``MODEL_KIND='ordinary_least_squares_linear_trend'``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_DAYS=14``, ``DEFAULT_CRITICAL_DAYS=7``,
  ``MAX_WARNING_DAYS=3650``, ``MIN_SAMPLES=2``,
  ``MAX_SAMPLES_PER_FORECAST=200``,
  ``DEFAULT_MAX_FORECASTS_PER_TENANT=5000``,
  ``HARD_MAX_FORECASTS_PER_TENANT=20000``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``,
  ``MAX_LIST_OFFSET=100000``, ``REDACTED='[REDACTED]'``.
- ``PilotCapacityForecastStore(path, *, now=None, id_generator=None,
  max_forecasts_per_tenant=5000)`` (aliases ``PilotCapacityForecastRegistry``,
  ``CapacityForecastRegistry``, ``CapacityForecastStore``) uses private SQLite
  via ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse all work). Coordinated
  wiring may pass the existing private ``pilot.sqlite3`` path so backup sets
  include both new tables without another DB file. Tables:
  ``pilot_capacity_forecasts`` (immutable forecast snapshot per tenant +
  ``pcf_<24hex>`` id; triggers reject UPDATE/DELETE) and
  ``pilot_capacity_forecast_events`` (append-only audit events; triggers
  reject UPDATE/DELETE). No pricing, billing, currency, customer, contact,
  email, phone, password, token, secret or raw sample-value columns exist.
- Samples: a bounded list/tuple of 2..200 mappings with required
  timezone-aware ``observed_at`` and finite non-negative numeric ``value``
  (<= 1e15); optional ``tenant_id`` must equal the method tenant or a fixed
  ``'Sample scope does not match tenant_id'`` validation error is raised;
  unknown label fields are ignored and never stored/echoed. Timestamps are
  normalized UTC microseconds, must be distinct (duplicates raise fixed
  ``'Sample timestamps must be distinct'``) and must not be after the
  evaluation instant. Missing/malformed samples raise fixed secret-free 422
  errors.
- ``resource_label`` is a bounded secret/PII/URL-free label (default
  ``'synthetic_capacity'``; trimmed display + NFKC/whitespace/casefold key,
  max 120 chars). ``threshold`` is a finite positive number (<= 1e15).
  ``warning_days`` default 14 and ``critical_days`` default 7 are finite
  numbers with ``0 <= critical_days < warning_days <= 3650``; exact boundaries
  are inclusive. ``actor`` defaults ``system``; secret/PII/URL-like actor text
  is stored as ``'[REDACTED]'``. Extra keyword fields are rejected with fixed
  ``'Unsupported fields are not accepted'``.
- Deterministic arithmetic: ordinary least squares over sample timestamps in
  exact UTC microseconds converted to days with ``Decimal`` from sample value
  strings; slope is usage units per day, intercept is fitted usage at the
  first sample instant, projection at the injected/explicit aware UTC
  evaluation instant is ``intercept + slope * days_since_first_sample``.
  Comparisons use unrounded ``Decimal``; public numeric fields are display
  rounded to 6 decimal places (half-up) as JSON-safe floats.
- Evaluation fields (public forecast keys): ``forecast_id`` (``None`` for
  preview), ``tenant_id``, ``resource_label``, ``sample_count``,
  ``first_sample_at``, ``last_sample_at``, ``threshold``, ``warning_days``,
  ``critical_days``, ``evaluated_at``, ``slope_per_day``, ``intercept_usage``,
  ``projected_usage_at``, ``days_to_threshold``, ``status``,
  ``warning_level``, ``warning_flags`` (ordered list of active
  ``WARNING_FLAGS``), ``is_threshold_reached``, ``is_critical``,
  ``is_warning``, ``warning_or_critical``, ``latest_observed_usage``,
  ``mean_observed_usage``, ``span_days``, ``model_kind``, ``record_source``,
  ``modelled_only=True``, ``synthetic_only=True``,
  ``notification_sent=False``, ``email_sent=False``, ``external_calls=0``,
  ``recorded`` (bool), ``created_at``/``created_by`` (``None`` preview; UTC
  evaluation instant/actor when recorded). Rules at the evaluation instant:
    * ``projected_usage_at >= threshold`` -> ``status='threshold_reached'``,
      ``days_to_threshold=0.0``, ``warning_level='critical'``,
      ``warning_flags=['threshold_reached']``;
    * otherwise ``slope_per_day > 0`` -> ``status='projected_to_threshold'``
      and exact ``days_to_threshold = (threshold - projected) / slope``;
      ``<= critical_days`` -> level ``critical`` flag
      ``'threshold_within_critical_days'``; else ``<= warning_days`` -> level
      ``warning`` flag ``'threshold_within_warning_days'``; else level ``ok``
      no flags;
    * otherwise (projected below threshold and slope <= 0) ->
      ``status='not_projecting_to_threshold'``, ``days_to_threshold=None``,
      ``warning_level='ok'``, ``warning_flags=['flat_or_declining_trend']``.
- ``evaluate(tenant_id, *, samples, threshold, resource_label=...,
  warning_days=14, critical_days=7, at=None)`` is read-only (no forecast row,
  no event; ``recorded=False``, ``forecast_id=None``); it uses the injected
  clock or explicit aware ``at``. ``create_forecast`` (alias
  ``record_forecast``) with the same inputs plus optional ``forecast_id`` and
  ``actor`` validates and persists one immutable snapshot + one
  ``forecast_created`` audit event atomically inside ``BEGIN IMMEDIATE``;
  per-tenant forecast cap overflow rolls back all writes and raises fixed 409
  ``'Capacity forecast limit reached for this tenant'``; explicit duplicate id
  for the same tenant raises fixed 409 ``'Capacity forecast already exists'``;
  generated ids retry collisions within a fixed bound. Returned public record
  has ``recorded=True`` and its ``forecast_id``.
- Reads: ``get_forecast(tenant_id, forecast_id)`` returns own-tenant public
  snapshot or ``None`` for missing/foreign; ``list_forecasts(tenant_id, *,
  resource_label=None, warning_level=None, status=None, limit=200,
  offset=0)`` returns ``{'items','count'}`` newest evaluated_at first then
  ``forecast_id`` ascending with validated filters and strict bounded
  pagination. ``list_events(tenant_id, forecast_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_history``, ``list_audit``,
  ``forecast_history``) returns chronological own-tenant append-only events
  with fixed keys ``event_id``, ``tenant_id``, ``forecast_id``, ``action``,
  ``actor``, ``at``, ``detail``, ``record_source``,
  ``notification_sent=False``, ``email_sent=False``, ``external_calls=0``
  (detail is structural forecast summary only; no samples/secrets/labels).
- All tenant ids, labels, ids, filters/pagination, timestamps, numbers,
  clocks and generators are validated with fixed secret-free non-echoing
  messages and status/code attributes. Strict tenant isolation applies to
  forecasts/list/get/events; same labels/ids/samples across tenants are
  independent. Synthetic tests only; no network, provider, deployment,
  package installs, email, notification or buyer/customer contact exists.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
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

FORECASTS_TABLE = 'pilot_capacity_forecasts'
EVENTS_TABLE = 'pilot_capacity_forecast_events'
FORECAST_ID_PREFIX = 'pcf_'
FORECAST_ID_PATTERN = r'^pcf_[0-9a-f]{24}$'
FORECAST_STATUSES = (
    'threshold_reached', 'projected_to_threshold',
    'not_projecting_to_threshold',
)
WARNING_LEVELS = ('ok', 'warning', 'critical')
WARNING_FLAGS = (
    'threshold_reached',
    'threshold_within_critical_days',
    'threshold_within_warning_days',
    'flat_or_declining_trend',
)
EVENT_ACTIONS = ('forecast_created',)
MODEL_KIND = 'ordinary_least_squares_linear_trend'
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_DAYS = 14
DEFAULT_CRITICAL_DAYS = 7
MAX_WARNING_DAYS = 3650
MIN_SAMPLES = 2
MAX_SAMPLES_PER_FORECAST = 200
MAX_VALUE = Decimal('1000000000000000')
DEFAULT_MAX_FORECASTS_PER_TENANT = 5000
HARD_MAX_FORECASTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_RESOURCE_LABEL_CHARS = 120
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_MICROSECONDS_PER_DAY = Decimal(86400000000)
_ROUND_QUANTUM = Decimal('0.000001')

_FORECAST_ID_RE = re.compile(FORECAST_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)'
    r'(?:atlasiq_pilot_session|atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_capacity_forecasts (
    tenant_id TEXT NOT NULL,
    forecast_id TEXT NOT NULL,
    resource_label TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    threshold REAL NOT NULL CHECK(threshold > 0),
    warning_days REAL NOT NULL CHECK(warning_days > 0),
    critical_days REAL NOT NULL CHECK(critical_days >= 0),
    sample_count INTEGER NOT NULL CHECK(sample_count >= 2),
    first_sample_at TEXT NOT NULL,
    last_sample_at TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    slope_per_day REAL NOT NULL,
    intercept_usage REAL NOT NULL,
    projected_usage_at REAL NOT NULL,
    days_to_threshold REAL,
    status TEXT NOT NULL CHECK(status IN (
        'threshold_reached', 'projected_to_threshold',
        'not_projecting_to_threshold')),
    warning_level TEXT NOT NULL CHECK(warning_level IN (
        'ok', 'warning', 'critical')),
    warning_flags_json TEXT NOT NULL,
    latest_observed_usage REAL NOT NULL,
    mean_observed_usage REAL NOT NULL,
    span_days REAL NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, forecast_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_capacity_forecasts_tenant_time
    ON pilot_capacity_forecasts(tenant_id, evaluated_at DESC, forecast_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_capacity_forecasts_tenant_resource
    ON pilot_capacity_forecasts(tenant_id, resource_key, evaluated_at DESC);
CREATE TABLE IF NOT EXISTS pilot_capacity_forecast_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    forecast_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('forecast_created')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_capacity_forecast_events_tenant
    ON pilot_capacity_forecast_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_capacity_forecasts_no_update
    BEFORE UPDATE ON pilot_capacity_forecasts
    BEGIN SELECT RAISE(ABORT, 'pilot capacity forecasts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_capacity_forecasts_no_delete
    BEFORE DELETE ON pilot_capacity_forecasts
    BEGIN SELECT RAISE(ABORT, 'pilot capacity forecasts are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_capacity_forecast_events_no_update
    BEFORE UPDATE ON pilot_capacity_forecast_events
    BEGIN SELECT RAISE(ABORT, 'pilot capacity forecast events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_capacity_forecast_events_no_delete
    BEFORE DELETE ON pilot_capacity_forecast_events
    BEGIN SELECT RAISE(ABORT, 'pilot capacity forecast events are append-only'); END;
"""


class CapacityForecastError(ValueError):
    """Fixed, secret-free capacity forecast error base."""

    status = 400
    code = 'capacity_forecast_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class CapacityForecastValidationError(CapacityForecastError):
    status = 422
    code = 'capacity_forecast_validation_error'


class CapacityForecastNotFoundError(CapacityForecastError):
    status = 404
    code = 'capacity_forecast_not_found'


class CapacityForecastConflictError(CapacityForecastError):
    status = 409
    code = 'capacity_forecast_conflict'


class CapacityForecastLimitError(CapacityForecastError):
    status = 409
    code = 'capacity_forecast_limit_reached'


class CapacityForecastStorageError(CapacityForecastError):
    status = 503
    code = 'capacity_forecast_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(
        _SECRET_TEXT.search(value)
        or _EMAIL_RE.search(value)
        or _PHONE_RE.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise CapacityForecastValidationError(
            'A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise CapacityForecastValidationError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_resource_label(value):
    if not isinstance(value, str):
        raise CapacityForecastValidationError(
            'resource_label must be a string')
    if not _valid_utf8(value) or _has_control(value):
        raise CapacityForecastValidationError('resource_label is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise CapacityForecastValidationError(
            'resource_label must not be empty')
    if len(cleaned) > MAX_RESOURCE_LABEL_CHARS:
        raise CapacityForecastValidationError(
            'resource_label must be at most '
            f'{MAX_RESOURCE_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise CapacityForecastValidationError(
            'resource_label must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_RESOURCE_LABEL_CHARS:
        raise CapacityForecastValidationError('resource_label is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise CapacityForecastValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise CapacityForecastValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise CapacityForecastValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_forecast_id(value):
    if (not isinstance(value, str)
            or _FORECAST_ID_RE.fullmatch(value) is None):
        raise CapacityForecastValidationError('forecast_id is invalid')
    return value


def _clean_filter(value, allowlist, label):
    if not isinstance(value, str) or value not in allowlist:
        raise CapacityForecastValidationError(
            label + ' must be one of: ' + ', '.join(allowlist))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise CapacityForecastValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise CapacityForecastValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise CapacityForecastValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise CapacityForecastValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise CapacityForecastValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise CapacityForecastValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise CapacityForecastValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise CapacityForecastValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CapacityForecastValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.year < 1 or parsed.year > 9999:
        raise CapacityForecastValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise CapacityForecastValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _to_decimal(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if isinstance(value, float) and not math.isfinite(value):
            return None
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None
    return parsed if parsed.is_finite() else None


def _parse_number(value, message, *, positive=False, non_negative=False,
                  maximum=None):
    parsed = _to_decimal(value)
    if parsed is None:
        raise CapacityForecastValidationError(message)
    if positive and parsed <= 0:
        raise CapacityForecastValidationError(message)
    if non_negative and parsed < 0:
        raise CapacityForecastValidationError(message)
    if maximum is not None and parsed > maximum:
        raise CapacityForecastValidationError(message)
    return parsed


def _parse_threshold(value):
    return _parse_number(
        value, 'threshold must be a finite positive number',
        positive=True, maximum=MAX_VALUE)


def _parse_warning_days(value, label):
    parsed = _parse_number(
        value,
        f'{label} must be a finite number from 0 to {MAX_WARNING_DAYS} days',
        non_negative=True, maximum=Decimal(MAX_WARNING_DAYS))
    if label == 'warning_days' and parsed <= 0:
        raise CapacityForecastValidationError(
            f'{label} must be a finite number from 0 to '
            f'{MAX_WARNING_DAYS} days')
    return parsed


def _round_display(value):
    if value is None:
        return None
    quantized = value.quantize(_ROUND_QUANTUM, rounding=ROUND_HALF_UP)
    if quantized == 0:
        quantized = Decimal(0)
    return float(quantized)


def _parse_samples(tenant_id, samples, moment):
    if not isinstance(samples, (list, tuple)):
        raise CapacityForecastValidationError(
            'samples must be a list or tuple')
    if len(samples) < MIN_SAMPLES:
        raise CapacityForecastValidationError(
            'At least two samples are required')
    if len(samples) > MAX_SAMPLES_PER_FORECAST:
        raise CapacityForecastValidationError(
            f'At most {MAX_SAMPLES_PER_FORECAST} samples are accepted')
    parsed = []
    seen = set()
    for sample in samples:
        if not isinstance(sample, Mapping):
            raise CapacityForecastValidationError(
                'Sample must be a mapping')
        if 'tenant_id' in sample and sample['tenant_id'] is not None:
            if sample['tenant_id'] != tenant_id:
                raise CapacityForecastValidationError(
                    'Sample scope does not match tenant_id')
        observed = _coerce_instant(
            sample.get('observed_at'), 'observed_at')
        if observed > moment:
            raise CapacityForecastValidationError(
                'Sample observed_at must not be after the evaluation time')
        if observed in seen:
            raise CapacityForecastValidationError(
                'Sample timestamps must be distinct')
        seen.add(observed)
        value = _parse_number(
            sample.get('value'),
            'Sample value must be a finite non-negative number',
            non_negative=True, maximum=MAX_VALUE)
        parsed.append((observed, value))
    parsed.sort(key=lambda item: item[0])
    return parsed


def _project(tenant_id, resource_label, samples, threshold, warning_days,
             critical_days, moment):
    first_at, _first_value = samples[0]
    last_at, last_value = samples[-1]
    n = len(samples)
    xs = []
    ys = []
    for observed, value in samples:
        micros = (
            (observed - first_at).days * 86400000000
            + (observed - first_at).seconds * 1000000
            + (observed - first_at).microseconds)
        xs.append(Decimal(micros) / _MICROSECONDS_PER_DAY)
        ys.append(value)
    mean_x = sum(xs) / Decimal(n)
    mean_y = sum(ys) / Decimal(n)
    denominator = sum(
        (x - mean_x) * (x - mean_x) for x in xs)
    if denominator == 0:
        # Defensive fallback; distinct timestamps make this unreachable.
        raise CapacityForecastValidationError(
            'Sample timestamps must be distinct')
    slope = sum(
        (x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)
    ) / denominator
    intercept = mean_y - slope * mean_x
    now_delta = moment - first_at
    now_micros = (
        now_delta.days * 86400000000
        + now_delta.seconds * 1000000
        + now_delta.microseconds)
    now_x = Decimal(now_micros) / _MICROSECONDS_PER_DAY
    projected = intercept + slope * now_x

    if projected >= threshold:
        status = 'threshold_reached'
        days_to_threshold = Decimal(0)
        warning_level = 'critical'
        warning_flags = ['threshold_reached']
    elif slope > 0:
        status = 'projected_to_threshold'
        days_to_threshold = (threshold - projected) / slope
        if days_to_threshold <= critical_days:
            warning_level = 'critical'
            warning_flags = ['threshold_within_critical_days']
        elif days_to_threshold <= warning_days:
            warning_level = 'warning'
            warning_flags = ['threshold_within_warning_days']
        else:
            warning_level = 'ok'
            warning_flags = []
    else:
        status = 'not_projecting_to_threshold'
        days_to_threshold = None
        warning_level = 'ok'
        warning_flags = ['flat_or_declining_trend']

    span_delta = last_at - first_at
    span_days = (
        Decimal(span_delta.days * 86400000000
                + span_delta.seconds * 1000000
                + span_delta.microseconds) / _MICROSECONDS_PER_DAY)
    return {
        'tenant_id': tenant_id,
        'resource_label': resource_label,
        'sample_count': n,
        'first_sample_at': _iso(first_at),
        'last_sample_at': _iso(last_at),
        'threshold': _round_display(threshold),
        'warning_days': _round_display(warning_days),
        'critical_days': _round_display(critical_days),
        'evaluated_at': _iso(moment),
        'slope_per_day': _round_display(slope),
        'intercept_usage': _round_display(intercept),
        'projected_usage_at': _round_display(projected),
        'days_to_threshold': _round_display(days_to_threshold),
        'status': status,
        'warning_level': warning_level,
        'warning_flags': warning_flags,
        'is_threshold_reached': status == 'threshold_reached',
        'is_critical': warning_level == 'critical',
        'is_warning': warning_level == 'warning',
        'warning_or_critical': warning_level in ('warning', 'critical'),
        'latest_observed_usage': _round_display(last_value),
        'mean_observed_usage': _round_display(mean_y),
        'span_days': _round_display(span_days),
        'model_kind': MODEL_KIND,
        'record_source': RECORD_SOURCE,
        'modelled_only': True,
        'synthetic_only': True,
        'notification_sent': False,
        'email_sent': False,
        'external_calls': 0,
    }


class PilotCapacityForecastStore:
    """Private SQLite-backed tenant capacity forecast + append-only events."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_forecasts_per_tenant=DEFAULT_MAX_FORECASTS_PER_TENANT):
        if now is not None and not callable(now):
            raise CapacityForecastValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise CapacityForecastValidationError(
                'id_generator must be callable')
        if (type(max_forecasts_per_tenant) is not int
                or not 1 <= max_forecasts_per_tenant
                <= HARD_MAX_FORECASTS_PER_TENANT):
            raise CapacityForecastValidationError(
                'max_forecasts_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_FORECASTS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_forecasts_per_tenant = max_forecasts_per_tenant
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
            except Exception:
                pass
            self._db = None
            self._closed = True
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable') from None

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
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable')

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
            raise CapacityForecastValidationError(
                'Capacity forecast clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Capacity forecast clock')
        except CapacityForecastValidationError:
            raise CapacityForecastValidationError(
                'Capacity forecast clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_forecast_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = FORECAST_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(FORECAST_ID_PREFIX)
                except Exception:
                    raise CapacityForecastValidationError(
                        'Capacity forecast id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _FORECAST_ID_RE.fullmatch(candidate) is None):
                    raise CapacityForecastValidationError(
                        'Capacity forecast id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {FORECASTS_TABLE}'
                ' WHERE tenant_id=? AND forecast_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise CapacityForecastStorageError(
            'Could not allocate capacity forecast id')

    def _validate_inputs(self, tenant_id, samples, threshold, resource_label,
                         warning_days, critical_days, moment):
        cleaned_label, label_key = _clean_resource_label(resource_label)
        threshold_value = _parse_threshold(threshold)
        warning_value = _parse_warning_days(warning_days, 'warning_days')
        critical_value = _parse_warning_days(critical_days, 'critical_days')
        if critical_value >= warning_value:
            raise CapacityForecastValidationError(
                'critical_days must be less than warning_days')
        parsed_samples = _parse_samples(tenant_id, samples, moment)
        projection = _project(
            tenant_id, cleaned_label, parsed_samples, threshold_value,
            warning_value, critical_value, moment)
        return projection, label_key, (threshold_value, warning_value,
                                       critical_value)

    def evaluate(self, tenant_id, *, samples, threshold,
                 resource_label='synthetic_capacity',
                 warning_days=DEFAULT_WARNING_DAYS,
                 critical_days=DEFAULT_CRITICAL_DAYS, at=None, **extra):
        """Read-only deterministic linear projection (no row/event written)."""
        if extra:
            raise CapacityForecastValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            projection, _key, _values = self._validate_inputs(
                tenant_id, samples, threshold, resource_label,
                warning_days, critical_days, moment)
            result = {'forecast_id': None}
            result.update(projection)
            result.update({
                'recorded': False,
                'created_at': None,
                'created_by': None,
            })
            return result

    def create_forecast(self, tenant_id, *, samples, threshold,
                        resource_label='synthetic_capacity',
                        warning_days=DEFAULT_WARNING_DAYS,
                        critical_days=DEFAULT_CRITICAL_DAYS,
                        actor=None, at=None, forecast_id=None, **extra):
        """Persist immutable forecast snapshot + append-only audit event."""
        if extra:
            raise CapacityForecastValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        explicit_id = (
            None if forecast_id is None else _clean_forecast_id(forecast_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            projection, label_key, (_threshold, _warning, _critical) = (
                self._validate_inputs(
                    tenant_id, samples, threshold, resource_label,
                    warning_days, critical_days, moment))
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {FORECASTS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_forecasts_per_tenant:
                    self._rollback_quietly()
                    raise CapacityForecastLimitError(
                        'Capacity forecast limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {FORECASTS_TABLE}'
                        ' WHERE tenant_id=? AND forecast_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise CapacityForecastConflictError(
                            'Capacity forecast already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_forecast_id_locked(tenant_id)
                flags_json = json.dumps(
                    projection['warning_flags'], separators=(',', ':'),
                    ensure_ascii=False)
                self._db.execute(
                    f'INSERT INTO {FORECASTS_TABLE}('
                    ' tenant_id, forecast_id, resource_label, resource_key,'
                    ' threshold, warning_days, critical_days, sample_count,'
                    ' first_sample_at, last_sample_at, evaluated_at,'
                    ' slope_per_day, intercept_usage, projected_usage_at,'
                    ' days_to_threshold, status, warning_level,'
                    ' warning_flags_json, latest_observed_usage,'
                    ' mean_observed_usage, span_days, created_at,'
                    ' created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id,
                     projection['resource_label'], label_key,
                     projection['threshold'], projection['warning_days'],
                     projection['critical_days'], projection['sample_count'],
                     projection['first_sample_at'],
                     projection['last_sample_at'],
                     projection['evaluated_at'], projection['slope_per_day'],
                     projection['intercept_usage'],
                     projection['projected_usage_at'],
                     projection['days_to_threshold'], projection['status'],
                     projection['warning_level'], flags_json,
                     projection['latest_observed_usage'],
                     projection['mean_observed_usage'],
                     projection['span_days'], stamp, actor))
                detail = {
                    'threshold': projection['threshold'],
                    'warning_days': projection['warning_days'],
                    'critical_days': projection['critical_days'],
                    'sample_count': projection['sample_count'],
                    'projected_usage_at':
                        projection['projected_usage_at'],
                    'days_to_threshold': projection['days_to_threshold'],
                    'status': projection['status'],
                    'warning_level': projection['warning_level'],
                    'warning_flags': projection['warning_flags'],
                    'notification_sent': False,
                }
                self._db.execute(
                    f'INSERT INTO {EVENTS_TABLE}('
                    ' tenant_id, forecast_id, action, actor, at, detail)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, allocated_id, 'forecast_created', actor,
                     stamp, json.dumps(
                         detail, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False)))
                self._db.commit()
            except CapacityForecastError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise CapacityForecastConflictError(
                    'Capacity forecast already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise CapacityForecastStorageError(
                    'Capacity forecast storage unavailable') from None
            result = {'forecast_id': allocated_id}
            result.update(projection)
            result.update({
                'recorded': True,
                'created_at': stamp,
                'created_by': actor,
            })
            return result

    record_forecast = create_forecast
    preview_forecast = evaluate

    @staticmethod
    def _forecast_public(row):
        try:
            flags = json.loads(row['warning_flags_json'])
        except (TypeError, ValueError):
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable') from None
        if not isinstance(flags, list) or any(
                not isinstance(flag, str) or flag not in WARNING_FLAGS
                for flag in flags):
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable')
        status = row['status']
        warning_level = row['warning_level']
        if status not in FORECAST_STATUSES or warning_level not in WARNING_LEVELS:
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable')
        return {
            'forecast_id': row['forecast_id'],
            'tenant_id': row['tenant_id'],
            'resource_label': row['resource_label'],
            'sample_count': int(row['sample_count']),
            'first_sample_at': row['first_sample_at'],
            'last_sample_at': row['last_sample_at'],
            'threshold': float(row['threshold']),
            'warning_days': float(row['warning_days']),
            'critical_days': float(row['critical_days']),
            'evaluated_at': row['evaluated_at'],
            'slope_per_day': float(row['slope_per_day']),
            'intercept_usage': float(row['intercept_usage']),
            'projected_usage_at': float(row['projected_usage_at']),
            'days_to_threshold': (
                None if row['days_to_threshold'] is None
                else float(row['days_to_threshold'])),
            'status': status,
            'warning_level': warning_level,
            'warning_flags': flags,
            'is_threshold_reached': status == 'threshold_reached',
            'is_critical': warning_level == 'critical',
            'is_warning': warning_level == 'warning',
            'warning_or_critical': warning_level in ('warning', 'critical'),
            'latest_observed_usage': float(row['latest_observed_usage']),
            'mean_observed_usage': float(row['mean_observed_usage']),
            'span_days': float(row['span_days']),
            'model_kind': MODEL_KIND,
            'record_source': RECORD_SOURCE,
            'modelled_only': True,
            'synthetic_only': True,
            'notification_sent': False,
            'email_sent': False,
            'external_calls': 0,
            'recorded': True,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }

    def get_forecast(self, tenant_id, forecast_id):
        """Return one own-tenant immutable forecast snapshot or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        forecast_id = _clean_forecast_id(forecast_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {FORECASTS_TABLE}'
                    ' WHERE tenant_id=? AND forecast_id=?',
                    (tenant_id, forecast_id)).fetchone()
            except sqlite3.Error:
                raise CapacityForecastStorageError(
                    'Capacity forecast storage unavailable') from None
            return None if row is None else self._forecast_public(row)

    def list_forecasts(self, tenant_id, *, resource_label=None,
                       warning_level=None, status=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant forecasts newest-first with bounded pagination."""
        tenant_id = _clean_tenant_id(tenant_id)
        resource_key = None
        if resource_label is not None:
            _display, resource_key = _clean_resource_label(resource_label)
        if warning_level is not None:
            warning_level = _clean_filter(
                warning_level, WARNING_LEVELS, 'warning_level')
        if status is not None:
            status = _clean_filter(status, FORECAST_STATUSES, 'status')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if resource_key is not None:
            clauses.append('resource_key=?')
            params.append(resource_key)
        if warning_level is not None:
            clauses.append('warning_level=?')
            params.append(warning_level)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {FORECASTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY evaluated_at DESC, forecast_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise CapacityForecastStorageError(
                    'Capacity forecast storage unavailable') from None
            items = [self._forecast_public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable') from None
        if not isinstance(detail, dict):
            raise CapacityForecastStorageError(
                'Capacity forecast storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'forecast_id': row['forecast_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
            'record_source': RECORD_SOURCE,
            'notification_sent': False,
            'email_sent': False,
            'external_calls': 0,
        }

    def list_events(self, tenant_id, forecast_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if forecast_id is not None:
            clauses.append('forecast_id=?')
            params.append(_clean_forecast_id(forecast_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_filter(action, EVENT_ACTIONS, 'action'))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise CapacityForecastStorageError(
                    'Capacity forecast storage unavailable') from None
            return [self._event_public(row) for row in rows]

    list_history = list_events
    list_audit = list_events
    forecast_history = list_events


PilotCapacityForecastRegistry = PilotCapacityForecastStore
CapacityForecastRegistry = PilotCapacityForecastStore
CapacityForecastStore = PilotCapacityForecastStore

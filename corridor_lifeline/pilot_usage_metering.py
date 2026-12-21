"""Tenant-scoped pilot usage metering backend (A307, stdlib only).

Audit of existing capabilities before this module (2026-12-21):
- Persistence stores already enforce tenant-scoped *storage* limits
  (``PilotStore`` row/byte caps, ``FeedbackStore`` row/byte caps,
  ``PilotDocumentStore`` upload/payload caps, ``TenantAuditLog`` record caps)
  and duplicate/identity rules, but none counts usage events per tenant over a
  calendar period or evaluates warning/exceeded usage thresholds.
- ``mining_server.limited`` is an in-memory per-minute request rate limiter
  (reset on restart, generic 429 only); it is not a durable period usage
  counter and does not track documents or exports as usage units.
- ``pilot_data``/``tenant_audit``/``tenant_export_bundle`` record domain
  operations/audit rows for their own purposes; there is no quota/usage
  counter API and no idempotent usage-event ledger.
- No pricing/billing/cost model exists anywhere in this backend; this module
  deliberately records operational unit counts only and makes **no pricing,
  currency, billing or commercial-value claims**.

Public contract:
- ``period_bucket(occurred_at, period)`` buckets a timezone-aware instant into
  UTC calendar ``day`` (``YYYY-MM-DD``) or ``month`` (``YYYY-MM``) bounds.
- ``UsageMeteringStore(path, period=..., warning_percent=..., now=...)`` stores
  a private SQLite usage event ledger and period counters; callers choose an
  isolated path in tests or the existing private ``pilot.sqlite3`` path for
  wiring so existing backup/restore snapshots include the tables. Only the
  standard library is used; file creation uses the existing 0600
  ``prepare_private_sqlite`` rules.
- ``record_event(tenant_id, metric, event_id=None, quantity=1, occurred_at=None)``
  records one ``api_calls``, ``documents`` or ``exports`` unit event. The
  ledger is idempotent per ``(tenant_id, event_id)``: an exact replay returns
  the original event with ``recorded: False``/``idempotent_replay: True`` and
  does not increment counters; reusing an event id for different metric,
  quantity or instant raises ``UsageEventConflict`` and changes nothing.
- ``get_usage(tenant_id, period=..., at=...)`` returns own-tenant counters for
  all metrics (zeros when unused) for the UTC bucket containing ``at``.
- ``evaluate_quota(tenant_id, limits=None, period=..., at=..., warning_percent=...)``
  evaluates counters against caller-supplied (or default operational) limits
  and returns per-metric ``ok``/``warning``/``exceeded`` states plus an overall
  status. ``exceeded`` means usage has reached/exceeded the configured limit;
  ``warning`` means usage has reached the configured warning percentage of
  the limit but is still below it; unset/``None`` limits are unlimited.
- Every read/write is scoped by the caller-supplied ``tenant_id``; there is no
  cross-tenant event lookup, counter aggregation or quota leakage.

This module does not edit ``mining_server.py`` or other lane files; exact
HTTP/CLI wiring points are listed in the A307 DONE evidence. Synthetic,
temporary SQLite tests only; no email, network, deployment, secrets, spending,
provider calls or package installs. Pilot readiness remains **NOT YET READY
FOR PILOTS**.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

USAGE_METRICS = ('api_calls', 'documents', 'exports')
SUPPORTED_PERIODS = ('day', 'month')
DEFAULT_PERIOD = 'month'
DEFAULT_WARNING_PERCENT = 80
DEFAULT_QUOTA_LIMITS = {
    'api_calls': 1000,
    'documents': 100,
    'exports': 100,
}
QUOTA_STATES = ('ok', 'warning', 'exceeded')
MAX_ID_LENGTH = 200
MAX_QUANTITY = 1_000_000

_EVENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_usage_events (
    tenant_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    metric TEXT NOT NULL CHECK(metric IN ('api_calls', 'documents', 'exports')),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_usage_events_tenant_time
    ON pilot_usage_events(tenant_id, occurred_at);
CREATE TABLE IF NOT EXISTS pilot_usage_counters (
    tenant_id TEXT NOT NULL,
    metric TEXT NOT NULL CHECK(metric IN ('api_calls', 'documents', 'exports')),
    period_kind TEXT NOT NULL CHECK(period_kind IN ('day', 'month')),
    period_key TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity >= 0),
    event_count INTEGER NOT NULL CHECK(event_count >= 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, metric, period_kind, period_key)
);
"""


class UsageMeteringError(ValueError):
    """Safe validation/refusal error for usage metering operations."""


class UsageEventConflict(UsageMeteringError):
    """An event id was reused for different tenant-scoped usage details."""


def _clean_identifier(value, label):
    if not isinstance(value, str) or not value:
        raise UsageMeteringError(f'{label} is required')
    if (len(value) > MAX_ID_LENGTH or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)):
        raise UsageMeteringError(f'{label} is invalid')
    return value


def _validate_metric(metric):
    if not isinstance(metric, str) or metric not in USAGE_METRICS:
        raise UsageMeteringError(
            'metric must be one of: ' + ', '.join(USAGE_METRICS))
    return metric


def _validate_quantity(quantity):
    if (type(quantity) is not int or quantity < 1
            or quantity > MAX_QUANTITY):
        raise UsageMeteringError(
            f'quantity must be an integer from 1 to {MAX_QUANTITY}')
    return quantity


def _validate_period(period):
    if not isinstance(period, str) or period not in SUPPORTED_PERIODS:
        raise UsageMeteringError(
            'period must be one of: ' + ', '.join(SUPPORTED_PERIODS))
    return period


def _validate_warning_percent(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise UsageMeteringError('warning_percent must be an integer from 1 to 100')
    return value


def _coerce_instant(value, label='timestamp'):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError(label) from None
    else:
        raise ValueError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(label) from None


def period_bucket(occurred_at, period=DEFAULT_PERIOD):
    """Return UTC calendar bucket bounds/key for one timezone-aware instant."""
    try:
        period = _validate_period(period)
        instant = _coerce_instant(occurred_at, 'occurred_at must be timezone-aware')
    except UsageMeteringError:
        raise
    except ValueError:
        raise UsageMeteringError(
            'occurred_at must be a timezone-aware timestamp') from None
    try:
        if period == 'day':
            start = instant.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=1)
            key = start.strftime('%Y-%m-%d')
        else:
            start = instant.replace(day=1, hour=0, minute=0, second=0,
                                    microsecond=0)
            if start.month == 12:
                end = start.replace(year=start.year + 1, month=1)
            else:
                end = start.replace(month=start.month + 1)
            key = start.strftime('%Y-%m')
    except (ValueError, OverflowError):
        raise UsageMeteringError('occurred_at is out of range') from None
    return {
        'period': period,
        'key': key,
        'start': start.isoformat(timespec='microseconds'),
        'end': end.isoformat(timespec='microseconds'),
    }


def validate_quota_limits(limits):
    """Validate and normalize a metric->limit mapping (None means unlimited)."""
    if limits is None:
        limits = DEFAULT_QUOTA_LIMITS
    if not isinstance(limits, dict):
        raise UsageMeteringError('limits must be an object')
    for key in limits:
        if key not in USAGE_METRICS:
            raise UsageMeteringError('limits contains an unknown usage metric')
    normalized = {}
    for metric in USAGE_METRICS:
        value = limits.get(metric)
        if value is None:
            normalized[metric] = None
        elif type(value) is not int or value < 0:
            raise UsageMeteringError(
                'quota limit must be a non-negative integer or null')
        else:
            normalized[metric] = value
    return normalized


def quota_state(used, limit, warning_percent=DEFAULT_WARNING_PERCENT):
    """Return ok/warning/exceeded for one used/limit pair."""
    if type(used) is not int or used < 0:
        raise UsageMeteringError('usage counters must be non-negative integers')
    validation = _validate_warning_percent(warning_percent)
    if limit is None:
        return 'ok'
    if type(limit) is not int or limit < 0:
        raise UsageMeteringError(
            'quota limit must be a non-negative integer or null')
    if used >= limit:
        return 'exceeded'
    if used * 100 >= limit * validation:
        return 'warning'
    return 'ok'


def evaluate_quota_states(counters, limits=None, *,
                          warning_percent=DEFAULT_WARNING_PERCENT):
    """Evaluate usage counters against limits; returns states, no pricing."""
    if not isinstance(counters, dict):
        raise UsageMeteringError('usage counters must be an object')
    for key in counters:
        if key not in USAGE_METRICS:
            raise UsageMeteringError('usage counters contain an unknown metric')
    normalized_limits = validate_quota_limits(limits)
    warning = _validate_warning_percent(warning_percent)
    used_by_metric = {}
    for metric in USAGE_METRICS:
        value = counters.get(metric, 0)
        if type(value) is not int or value < 0:
            raise UsageMeteringError('usage counters must be non-negative integers')
        used_by_metric[metric] = value
    quotas = {}
    warning_metrics = []
    exceeded_metrics = []
    for metric in USAGE_METRICS:
        used = used_by_metric[metric]
        limit = normalized_limits[metric]
        state = quota_state(used, limit, warning)
        quotas[metric] = {
            'used': used,
            'limit': limit,
            'remaining': None if limit is None else max(limit - used, 0),
            'state': state,
        }
        if state == 'exceeded':
            exceeded_metrics.append(metric)
        elif state == 'warning':
            warning_metrics.append(metric)
    status = ('exceeded' if exceeded_metrics
              else 'warning' if warning_metrics else 'ok')
    return {
        'status': status,
        'warning_percent': warning,
        'counters': used_by_metric,
        'quotas': quotas,
        'warning_metrics': warning_metrics,
        'exceeded_metrics': exceeded_metrics,
    }


class UsageMeteringStore:
    """SQLite-backed idempotent tenant-scoped usage ledger and counters."""

    def __init__(self, path, *, period=DEFAULT_PERIOD,
                 warning_percent=DEFAULT_WARNING_PERCENT, now=None):
        self.period = _validate_period(period)
        self.warning_percent = _validate_warning_percent(warning_percent)
        if now is not None and not callable(now):
            raise UsageMeteringError('now must be callable')
        self._now = time.time if now is None else now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA busy_timeout=5000')
        with self._lock:
            self._db.executescript(_EVENT_SCHEMA)
            self._db.commit()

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
            self._db.close()

    def _require_open(self):
        if self._closed:
            raise UsageMeteringError('Usage metering store is closed')

    def _clock_instant(self, label='clock'):
        try:
            return _coerce_instant(self._now(), label)
        except (TypeError, ValueError, OverflowError):
            raise UsageMeteringError('Usage metering clock is invalid') from None

    @staticmethod
    def _event_result(row, *, recorded, idempotent_replay):
        buckets = {
            kind: period_bucket(row['occurred_at'], kind)
            for kind in SUPPORTED_PERIODS
        }
        return {
            'event_id': row['event_id'],
            'tenant_id': row['tenant_id'],
            'metric': row['metric'],
            'quantity': int(row['quantity']),
            'occurred_at': row['occurred_at'],
            'recorded_at': row['recorded_at'],
            'recorded': recorded,
            'idempotent_replay': idempotent_replay,
            'buckets': buckets,
        }

    def record_event(self, tenant_id, metric, event_id=None, quantity=1, *,
                     occurred_at=None):
        """Record one usage event idempotently within the caller's tenant."""
        tenant_id = _clean_identifier(tenant_id, 'tenant_id')
        metric = _validate_metric(metric)
        if event_id is None:
            event_id = 'evt_' + secrets.token_hex(12)
        else:
            event_id = _clean_identifier(event_id, 'event_id')
        quantity = _validate_quantity(quantity)
        now_dt = self._clock_instant()
        if occurred_at is None:
            instant = now_dt
        else:
            try:
                instant = _coerce_instant(occurred_at, 'occurred_at')
            except ValueError:
                raise UsageMeteringError(
                    'occurred_at must be a timezone-aware timestamp') from None
        occurred_iso = instant.isoformat(timespec='microseconds')
        recorded_iso = now_dt.isoformat(timespec='microseconds')
        buckets = {
            kind: period_bucket(instant, kind) for kind in SUPPORTED_PERIODS
        }
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT * FROM pilot_usage_events WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
                if existing is not None:
                    same = (existing['metric'] == metric
                            and int(existing['quantity']) == quantity
                            and existing['occurred_at'] == occurred_iso)
                    self._db.rollback()
                    if not same:
                        raise UsageEventConflict(
                            'event_id already recorded with different usage details')
                    return self._event_result(
                        existing, recorded=False, idempotent_replay=True)
                self._db.execute(
                    'INSERT INTO pilot_usage_events'
                    '(tenant_id, event_id, metric, quantity, occurred_at, recorded_at)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, event_id, metric, quantity, occurred_iso,
                     recorded_iso))
                for kind, bucket in buckets.items():
                    self._db.execute(
                        'INSERT INTO pilot_usage_counters'
                        '(tenant_id, metric, period_kind, period_key, period_start,'
                        ' period_end, quantity, event_count, updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?)'
                        ' ON CONFLICT(tenant_id, metric, period_kind, period_key)'
                        ' DO UPDATE SET'
                        ' quantity=pilot_usage_counters.quantity+excluded.quantity,'
                        ' event_count=pilot_usage_counters.event_count+1,'
                        ' updated_at=excluded.updated_at',
                        (tenant_id, metric, kind, bucket['key'],
                         bucket['start'], bucket['end'], quantity, 1,
                         recorded_iso))
                self._db.commit()
            except UsageEventConflict:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            created_row = {
                'tenant_id': tenant_id, 'event_id': event_id,
                'metric': metric, 'quantity': quantity,
                'occurred_at': occurred_iso, 'recorded_at': recorded_iso,
            }
        return self._event_result(
            created_row, recorded=True, idempotent_replay=False)

    record_usage = record_event

    def get_event(self, tenant_id, event_id):
        """Return one own-tenant event or None for missing/foreign ids."""
        tenant_id = _clean_identifier(tenant_id, 'tenant_id')
        if not isinstance(event_id, str) or not event_id:
            return None
        try:
            event_id = _clean_identifier(event_id, 'event_id')
        except UsageMeteringError:
            return None
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT tenant_id, event_id, metric, quantity, occurred_at,'
                ' recorded_at FROM pilot_usage_events'
                ' WHERE tenant_id=? AND event_id=?',
                (tenant_id, event_id)).fetchone()
        if row is None:
            return None
        return {
            'tenant_id': row['tenant_id'], 'event_id': row['event_id'],
            'metric': row['metric'], 'quantity': int(row['quantity']),
            'occurred_at': row['occurred_at'],
            'recorded_at': row['recorded_at'],
        }

    def get_usage(self, tenant_id, *, period=None, at=None):
        """Return own-tenant counters for one UTC period bucket (all metrics)."""
        tenant_id = _clean_identifier(tenant_id, 'tenant_id')
        period = self.period if period is None else _validate_period(period)
        if at is None:
            instant = self._clock_instant()
        else:
            try:
                instant = _coerce_instant(at, 'at')
            except ValueError:
                raise UsageMeteringError(
                    'at must be a timezone-aware timestamp') from None
        bucket = period_bucket(instant, period)
        counters = {metric: 0 for metric in USAGE_METRICS}
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT metric, quantity FROM pilot_usage_counters'
                ' WHERE tenant_id=? AND period_kind=? AND period_key=?',
                (tenant_id, period, bucket['key'])).fetchall()
        for row in rows:
            if row['metric'] in counters:
                counters[row['metric']] = int(row['quantity'])
        return {
            'tenant_id': tenant_id,
            'period': period,
            'period_key': bucket['key'],
            'period_start': bucket['start'],
            'period_end': bucket['end'],
            'counters': counters,
        }

    usage = get_usage

    def evaluate_quota(self, tenant_id, limits=None, *, period=None, at=None,
                       warning_percent=None):
        """Evaluate own-tenant counters against limits with ok/warning/exceeded."""
        warning = (self.warning_percent if warning_percent is None
                   else _validate_warning_percent(warning_percent))
        usage = self.get_usage(tenant_id, period=period, at=at)
        evaluation = evaluate_quota_states(
            usage['counters'], limits, warning_percent=warning)
        return {
            'tenant_id': tenant_id,
            'period': usage['period'],
            'period_key': usage['period_key'],
            'period_start': usage['period_start'],
            'period_end': usage['period_end'],
            **evaluation,
        }

    quota_status = evaluate_quota


PilotUsageMeteringStore = UsageMeteringStore
UsageMeter = UsageMeteringStore

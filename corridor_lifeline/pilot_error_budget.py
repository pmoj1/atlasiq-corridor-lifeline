"""Tenant-scoped pilot error-budget sample ledger and burn-rate evaluation (A328).

Audit of related existing modules before this module (2026-12-21):
- ``pilot_availability.py`` (A325) stores tenant-scoped synthetic uptime/
  incident *interval windows* in ``pilot_availability_windows`` and computes a
  single-period availability report plus static ``compute_error_budget``
  (allowed/consumed/remaining units, exceeded/within_target) for a caller-
  supplied target. It has no per-tenant point-sample availability ledger, no
  rolling-window burn-rate calculation, no multi-window burn-rate breach flags
  and no configurable window-policy object. This module reuses A325's exact
  Decimal budget arithmetic (unit-agnostic integer units passed as sample
  counts) rather than reimplementing it, and uses a distinct table
  ``pilot_availability_samples`` so interval windows and point samples coexist.
- ``pilot_usage_metering.py`` (A307) and ``pilot_usage_alerts.py`` (A320)
  count/alert on usage units (API calls/documents/exports) and quota limits,
  not availability samples, error-budget burn rate or rolling time windows.
- ``pilot_incidents.py`` (A321) tracks incident state machines and escalation
  timers, not probe samples or availability ratios; ``pilot_readiness_checks.py``
  (A308) performs point-in-time dependency probes with no time-series sample
  storage or burn-rate windows; ``pilot_diagnostics.py`` (A315) and
  ``pilot_report_digest.py`` (A322) are snapshots/plans, not budget tracking.
No existing sample-based rolling error-budget/burn-rate capability was found.

Public contract (stdlib + existing A325 math only; no I/O beyond private
SQLite, no network, email, provider, deployment or external calls):
- ``BurnRateWindow(name, duration_seconds, burn_rate_threshold)`` and
  ``ErrorBudgetPolicy(target_percent, windows, label='caller_supplied_configuration',
  example_only=False)`` validate bounded lowercase window names, positive
  integer durations, finite non-negative thresholds, a caller-supplied finite
  target in closed 0..100 and a safe label. No target, window or threshold is
  silently invented; callers must supply a policy or explicitly opt into
  ``example_error_budget_policy()`` whose result is labelled
  ``example_only: True`` with an example-only notice. Policy inputs are
  mathematical thresholds only, never a customer commitment.
- ``PilotErrorBudgetStore(path, *, now=None)`` persists synthetic probe samples
  (``sample_id``, ``tenant_id``, ``observed_at``, ``available`` bool,
  ``recorded_at``) in private SQLite via ``prepare_private_sqlite`` (0600 file /
  0700 directory; ``:memory:`` supported; context manager; idempotent close;
  alias ``PilotErrorBudget``). Callers may use an isolated test path or the
  existing private ``pilot.sqlite3`` path for future wiring so existing backup
  sets include the new table without adding a database file. Every write/read
  is scoped by caller-supplied ``tenant_id``; duplicate sample ids conflict per
  tenant only, the same id may exist independently under another tenant, and
  foreign/missing ``get_sample`` ids return ``None``.
- ``evaluate_error_budget(tenant_id, samples, *, policy=None, at)`` is pure and
  deterministic (also exposed on the store as ``evaluate(tenant_id, policy=None,
  at=None)`` using all own-tenant samples and the injected store clock when
  ``at`` is omitted). Samples may be mappings with bounded known fields
  (``sample_id``/``observed_at``/``available``/``recorded_at`` optional plus
  optional own ``tenant_id``; foreign tenant-tagged samples are refused with
  ``ErrorBudgetScopeError``); input order never changes results and input is
  never mutated. For each window, samples with ``window_start < observed_at <=
  at`` (exclusive start, inclusive end; future samples excluded) are counted.
  A window with no samples reports ``status='no_data'``, null rate/budget/burn
  fields and no breach flags (no invented availability or breach).
- Per-window results include ``total_samples``/``available_samples``/
  ``unavailable_samples``, ``availability_percent``/``error_rate_percent``,
  ``error_budget`` (``allowed_unavailable_samples``, ``consumed_unavailable_samples``,
  ``remaining_samples``, ``exceeded``, ``within_target`` via A325
  ``compute_error_budget``), ``burn_rate`` = ``(unavailable/total) /
  ((100-target)/100)`` using Decimal arithmetic, ``burn_rate_threshold``,
  ``burn_rate_breached`` (strictly greater than threshold; target 100 with any
  unavailable sample reports ``burn_rate_infinite: True`` and breach without an
  infinite JSON value), ``budget_exceeded``, canonical ``breach_flags``
  (``burn_rate_threshold_exceeded`` and/or ``error_budget_exceeded``),
  ``breached`` and ``status`` (``no_data``/``ok``/``breached``). Top-level
  result has deterministic ``policy`` metadata (including ``example_only``,
  ``label`` and a no-customer-commitment notice), all ``windows``, aggregate
  ``breached``/``breach_flags``, ``data_sufficient`` (all windows have at least
  one sample) and ``status``.

This module does not edit ``mining_server.py``, ``pilot_availability.py``,
``scripts/atlasiq`` or any other lane's files; exact wiring points are listed
in the A328 DONE entry. Synthetic temporary SQLite tests only; no real customer
data, secrets, commercial terms or invented customer commitments.
**NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_availability import (
    AvailabilityValidationError, compute_error_budget,
)
from .tenant_auth import prepare_private_sqlite

REPORT_FORMAT = 'atlasiq-pilot-error-budget-report'
REPORT_VERSION = 1
BREACH_FLAGS = (
    'burn_rate_threshold_exceeded',
    'error_budget_exceeded',
)
DEFAULT_POLICY_LABEL = 'caller_supplied_configuration'
EXAMPLE_POLICY_LABEL = (
    'configurable_example_thresholds_not_a_customer_commitment'
)
EXAMPLE_TARGET_PERCENT = 99.9
EXAMPLE_WINDOWS = (
    ('one_hour', 3600, 14.4),
    ('six_hours', 6 * 3600, 6.0),
    ('one_day', 24 * 3600, 1.0),
)
NOTICE_EXAMPLE = (
    'Configurable example thresholds only; not a customer commitment.'
)
NOTICE_CALLER = (
    'Caller-supplied thresholds; mathematical evaluation only, not a customer '
    'commitment.'
)
MAX_TENANT_ID_LENGTH = 200
MAX_SAMPLE_ID_LENGTH = 128
MAX_LABEL_LENGTH = 120
MAX_WINDOWS = 16
MAX_WINDOW_SECONDS = 10 * 365 * 24 * 3600
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_SAMPLE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_WINDOW_NAME_RE = re.compile(r'^[a-z][a-z0-9_]{0,31}$')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_availability_samples (
    tenant_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    available INTEGER NOT NULL CHECK(available IN (0, 1)),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, sample_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_availability_samples_tenant_time
    ON pilot_availability_samples(tenant_id, observed_at, sample_id);
"""


class ErrorBudgetError(ValueError):
    """Base safe error for error-budget sample/evaluation operations."""


class ErrorBudgetValidationError(ErrorBudgetError):
    """Invalid sample, window policy, clock or evaluation input."""


class ErrorBudgetConflict(ErrorBudgetError):
    """A sample id already exists in the caller tenant."""


class ErrorBudgetScopeError(ErrorBudgetError):
    """A sample/request is not scoped to the requested tenant."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise ErrorBudgetValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise ErrorBudgetValidationError('tenant_id is invalid')
    return tenant_id


def _clean_sample_id(sample_id):
    if (not isinstance(sample_id, str) or not sample_id
            or len(sample_id) > MAX_SAMPLE_ID_LENGTH
            or _SAMPLE_ID_RE.fullmatch(sample_id) is None):
        raise ErrorBudgetValidationError('sample_id is invalid')
    return sample_id


def _clean_label(label, default=None):
    if label is None and default is not None:
        return default
    if not isinstance(label, str):
        raise ErrorBudgetValidationError('label is invalid')
    cleaned = label.strip()
    if (not cleaned or len(cleaned) > MAX_LABEL_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise ErrorBudgetValidationError('label is invalid')
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ErrorBudgetValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ErrorBudgetValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ErrorBudgetValidationError(label) from None
    else:
        raise ErrorBudgetValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ErrorBudgetValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _resolve_now(value, label):
    if callable(value):
        try:
            value = value()
        except Exception:
            raise ErrorBudgetValidationError(label) from None
    return _coerce_instant(value, label)


def _decimal_number(value, label, *, minimum=None, maximum=None,
                    exclusive_minimum=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ErrorBudgetValidationError(label)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ErrorBudgetValidationError(label)
        number = value
    else:
        if not math.isfinite(float(value)):
            raise ErrorBudgetValidationError(label)
        number = Decimal(str(value))
    if minimum is not None:
        if exclusive_minimum and number <= minimum:
            raise ErrorBudgetValidationError(label)
        if number < minimum:
            raise ErrorBudgetValidationError(label)
    if maximum is not None and number > maximum:
        raise ErrorBudgetValidationError(label)
    return number


def _json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


@dataclass(frozen=True)
class BurnRateWindow:
    """One rolling window and its caller-supplied burn-rate threshold."""

    name: str
    duration_seconds: int
    burn_rate_threshold: object

    def __post_init__(self):
        if (not isinstance(self.name, str)
                or _WINDOW_NAME_RE.fullmatch(self.name) is None):
            raise ErrorBudgetValidationError('window name is invalid')
        if (type(self.duration_seconds) is not int
                or not 1 <= self.duration_seconds <= MAX_WINDOW_SECONDS):
            raise ErrorBudgetValidationError(
                'window duration_seconds must be a positive integer')
        threshold = _decimal_number(
            self.burn_rate_threshold, 'burn_rate_threshold',
            minimum=Decimal(0))
        object.__setattr__(self, 'burn_rate_threshold', threshold)


@dataclass(frozen=True)
class ErrorBudgetPolicy:
    """Caller-supplied or explicitly example-labelled budget evaluation policy."""

    target_percent: object
    windows: tuple
    label: str = DEFAULT_POLICY_LABEL
    example_only: bool = False

    def __post_init__(self):
        target = _decimal_number(
            self.target_percent, 'target_percent',
            minimum=Decimal(0), maximum=Decimal(100))
        if isinstance(self.target_percent, float):
            object.__setattr__(self, 'target_percent', self.target_percent)
        if isinstance(self.windows, (str, bytes)) or self.windows is None:
            raise ErrorBudgetValidationError(
                'windows must be a non-empty list of BurnRateWindow')
        try:
            windows = tuple(self.windows)
        except TypeError:
            raise ErrorBudgetValidationError(
                'windows must be a non-empty list of BurnRateWindow') from None
        if not windows or len(windows) > MAX_WINDOWS:
            raise ErrorBudgetValidationError(
                f'windows must contain 1 to {MAX_WINDOWS} windows')
        seen = set()
        for window in windows:
            if not isinstance(window, BurnRateWindow):
                raise ErrorBudgetValidationError(
                    'windows must contain BurnRateWindow objects')
            if window.name in seen:
                raise ErrorBudgetValidationError('window names must be unique')
            seen.add(window.name)
        object.__setattr__(self, 'windows', windows)
        object.__setattr__(self, 'label',
                           _clean_label(self.label, DEFAULT_POLICY_LABEL))
        if type(self.example_only) is not bool:
            raise ErrorBudgetValidationError('example_only must be a boolean')
        object.__setattr__(self, '_target_decimal', target)

    @property
    def target_decimal(self):
        return self._target_decimal


def example_error_budget_policy(*, target_percent=EXAMPLE_TARGET_PERCENT,
                                windows=None,
                                label=EXAMPLE_POLICY_LABEL):
    """Return a clearly labelled configurable example policy (not a commitment)."""
    if windows is None:
        windows = tuple(
            BurnRateWindow(name, duration, threshold)
            for name, duration, threshold in EXAMPLE_WINDOWS)
    return ErrorBudgetPolicy(
        target_percent=target_percent, windows=windows,
        label=label, example_only=True)


def _require_policy(policy):
    if policy is None:
        return example_error_budget_policy()
    if not isinstance(policy, ErrorBudgetPolicy):
        raise ErrorBudgetValidationError(
            'policy must be an ErrorBudgetPolicy')
    return policy


def _sample_budget(total_samples, unavailable_samples, target_percent):
    try:
        base = compute_error_budget(
            total_samples, unavailable_samples,
            target_percent=_json_number(target_percent))
    except AvailabilityValidationError as exc:
        raise ErrorBudgetValidationError(str(exc)) from None
    return {
        'target_percent': base['target_percent'],
        'allowed_unavailable_samples': base[
            'allowed_downtime_microseconds'],
        'consumed_unavailable_samples': base[
            'consumed_downtime_microseconds'],
        'remaining_samples': base['remaining_microseconds'],
        'exceeded': base['exceeded'],
        'within_target': base['within_target'],
    }


def _normalise_pure_samples(tenant_id, samples):
    if isinstance(samples, (str, bytes, Mapping)) or samples is None:
        raise ErrorBudgetValidationError(
            'samples must be an iterable of sample mappings')
    try:
        items = list(samples)
    except TypeError:
        raise ErrorBudgetValidationError(
            'samples must be an iterable of sample mappings') from None
    normalised = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ErrorBudgetValidationError('each sample must be an object')
        unknown = set(item) - {
            'sample_id', 'tenant_id', 'observed_at', 'available', 'recorded_at'}
        if unknown:
            raise ErrorBudgetValidationError('sample contains unknown fields')
        if 'tenant_id' in item and item['tenant_id'] is not None:
            other_tenant = item['tenant_id']
            if other_tenant != tenant_id:
                raise ErrorBudgetScopeError(
                    'sample is not scoped to the requested tenant')
        available = item.get('available')
        if type(available) is not bool:
            raise ErrorBudgetValidationError(
                'sample available must be a boolean')
        if 'observed_at' not in item:
            raise ErrorBudgetValidationError(
                'sample observed_at must be a timezone-aware timestamp')
        observed = _coerce_instant(
            item['observed_at'],
            'sample observed_at must be a timezone-aware timestamp')
        if 'sample_id' in item and item['sample_id'] is not None:
            _clean_sample_id(item['sample_id'])
        if 'recorded_at' in item and item['recorded_at'] is not None:
            _coerce_instant(
                item['recorded_at'],
                'sample recorded_at must be a timezone-aware timestamp')
        normalised.append((observed, available))
    normalised.sort(key=lambda pair: (pair[0], pair[1]))
    return normalised


def _empty_window_result(window):
    threshold = _json_number(
        _decimal_number(window.burn_rate_threshold,
                        'burn_rate_threshold',
                        minimum=Decimal(0)))
    return {
        'name': window.name,
        'duration_seconds': window.duration_seconds,
        'burn_rate_threshold': threshold,
        'window_start': None,
        'window_end': None,
        'total_samples': 0,
        'available_samples': 0,
        'unavailable_samples': 0,
        'data_sufficient': False,
        'availability_percent': None,
        'error_rate_percent': None,
        'error_budget': None,
        'budget_remaining_samples': None,
        'burn_rate': None,
        'burn_rate_infinite': False,
        'burn_rate_breached': False,
        'budget_exceeded': False,
        'breach_flags': [],
        'breached': False,
        'status': 'no_data',
    }


def evaluate_error_budget(tenant_id, samples, *, policy=None, at):
    """Pure deterministic sample-window error-budget/burn-rate evaluation."""
    tenant_id = _clean_tenant_id(tenant_id)
    policy = _require_policy(policy)
    if at is None:
        raise ErrorBudgetValidationError(
            'at must be a timezone-aware timestamp')
    instant = _resolve_now(at, 'at must be a timezone-aware timestamp')
    normalised_samples = _normalise_pure_samples(tenant_id, samples)
    target = policy.target_decimal
    allowed_fraction = (Decimal(100) - target) / Decimal(100)
    windows = []
    overall_flags = set()
    for window in policy.windows:
        window_start = instant - timedelta(seconds=window.duration_seconds)
        selected = [
            available for observed, available in normalised_samples
            if window_start < observed <= instant
        ]
        total = len(selected)
        if total == 0:
            result = _empty_window_result(window)
            result['window_start'] = _iso(window_start)
            result['window_end'] = _iso(instant)
            windows.append(result)
            continue
        available_count = sum(1 for value in selected if value)
        unavailable = total - available_count
        budget = _sample_budget(total, unavailable, target)
        availability_percent = float(
            Decimal(available_count) * Decimal(100) / Decimal(total))
        error_rate_percent = float(
            Decimal(unavailable) * Decimal(100) / Decimal(total))
        threshold = _decimal_number(
            window.burn_rate_threshold, 'burn_rate_threshold',
            minimum=Decimal(0))
        burn_rate_infinite = False
        if allowed_fraction == 0:
            if unavailable > 0:
                burn_rate_decimal = None
                burn_rate_infinite = True
                burn_rate = None
                burn_rate_breached = True
            else:
                burn_rate_decimal = Decimal(0)
                burn_rate = 0
                burn_rate_breached = False
        else:
            burn_rate_decimal = (
                Decimal(unavailable) / Decimal(total) / allowed_fraction)
            burn_rate = _json_number(burn_rate_decimal)
            burn_rate_breached = burn_rate_decimal > threshold
        budget_exceeded = bool(budget['exceeded'])
        flags = []
        if burn_rate_breached:
            flags.append('burn_rate_threshold_exceeded')
        if budget_exceeded:
            flags.append('error_budget_exceeded')
        overall_flags.update(flags)
        windows.append({
            'name': window.name,
            'duration_seconds': window.duration_seconds,
            'burn_rate_threshold': _json_number(threshold),
            'window_start': _iso(window_start),
            'window_end': _iso(instant),
            'total_samples': total,
            'available_samples': available_count,
            'unavailable_samples': unavailable,
            'data_sufficient': True,
            'availability_percent': availability_percent,
            'error_rate_percent': error_rate_percent,
            'error_budget': budget,
            'budget_remaining_samples': budget['remaining_samples'],
            'burn_rate': burn_rate,
            'burn_rate_infinite': burn_rate_infinite,
            'burn_rate_breached': burn_rate_breached,
            'budget_exceeded': budget_exceeded,
            'breach_flags': flags,
            'breached': bool(flags),
            'status': 'breached' if flags else 'ok',
        })
    ordered_flags = [flag for flag in BREACH_FLAGS if flag in overall_flags]
    any_data = any(item['total_samples'] > 0 for item in windows)
    data_sufficient = all(item['total_samples'] > 0 for item in windows)
    if ordered_flags:
        status = 'breached'
    elif not any_data:
        status = 'no_data'
    else:
        status = 'ok'
    return {
        'format': REPORT_FORMAT,
        'version': REPORT_VERSION,
        'tenant_id': tenant_id,
        'evaluated_at': _iso(instant),
        'policy': {
            'target_percent': _json_number(target),
            'label': policy.label,
            'example_only': policy.example_only,
            'notice': NOTICE_EXAMPLE if policy.example_only else NOTICE_CALLER,
            'windows': [{
                'name': window.name,
                'duration_seconds': window.duration_seconds,
                'burn_rate_threshold': _json_number(
                    _decimal_number(window.burn_rate_threshold,
                                    'burn_rate_threshold',
                                    minimum=Decimal(0))),
            } for window in policy.windows],
        },
        'windows': windows,
        'breached': bool(ordered_flags),
        'breach_flags': ordered_flags,
        'data_sufficient': data_sufficient,
        'status': status,
    }


class PilotErrorBudgetStore:
    """SQLite-backed tenant-scoped synthetic availability sample store."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise ErrorBudgetValidationError('now must be callable')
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
            self._db.executescript(_SCHEMA)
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
            raise ErrorBudgetError('Error budget store is closed')

    def _clock_now(self):
        try:
            return _resolve_now(self._now, 'clock is invalid')
        except ErrorBudgetValidationError:
            raise ErrorBudgetError('Error budget clock is invalid') from None

    @staticmethod
    def _sample_dict(row):
        return {
            'sample_id': row['sample_id'],
            'tenant_id': row['tenant_id'],
            'observed_at': row['observed_at'],
            'available': bool(row['available']),
            'recorded_at': row['recorded_at'],
        }

    def record_sample(self, tenant_id, available, *, observed_at=None,
                      sample_id=None, recorded_at=None):
        """Record one own-tenant synthetic availability probe sample."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(available) is not bool:
            raise ErrorBudgetValidationError('available must be a boolean')
        if sample_id is None:
            sample_id = 'smp_' + secrets.token_hex(12)
        else:
            sample_id = _clean_sample_id(sample_id)
        now_value = None
        if observed_at is None or recorded_at is None:
            now_value = self._clock_now()
        observed = (
            now_value if observed_at is None else _coerce_instant(
                observed_at,
                'observed_at must be a timezone-aware timestamp'))
        recorded = (
            now_value if recorded_at is None else _coerce_instant(
                recorded_at,
                'recorded_at must be a timezone-aware timestamp'))
        observed_iso = _iso(observed)
        recorded_iso = _iso(recorded)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_availability_samples'
                    ' WHERE tenant_id=? AND sample_id=?',
                    (tenant_id, sample_id)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise ErrorBudgetConflict('Sample already exists')
                self._db.execute(
                    'INSERT INTO pilot_availability_samples'
                    '(tenant_id, sample_id, observed_at, available, recorded_at)'
                    ' VALUES(?,?,?,?,?)',
                    (tenant_id, sample_id, observed_iso,
                     1 if available else 0, recorded_iso))
                self._db.commit()
            except ErrorBudgetConflict:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'sample_id': sample_id,
            'tenant_id': tenant_id,
            'observed_at': observed_iso,
            'available': available,
            'recorded_at': recorded_iso,
        }

    def get_sample(self, tenant_id, sample_id):
        """Return one own-tenant sample, or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        sample_id = _clean_sample_id(sample_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT sample_id, tenant_id, observed_at, available,'
                ' recorded_at FROM pilot_availability_samples'
                ' WHERE tenant_id=? AND sample_id=?',
                (tenant_id, sample_id)).fetchone()
        return self._sample_dict(row) if row is not None else None

    def list_samples(self, tenant_id, *, start=None, end=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant samples chronologically with optional time bounds."""
        tenant_id = _clean_tenant_id(tenant_id)
        start_iso = None
        end_iso = None
        if start is not None:
            start_iso = _iso(_coerce_instant(
                start, 'start must be a timezone-aware timestamp'))
        if end is not None:
            end_iso = _iso(_coerce_instant(
                end, 'end must be a timezone-aware timestamp'))
        if start_iso is not None and end_iso is not None and end_iso <= start_iso:
            raise ErrorBudgetValidationError('end must be after start')
        if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
            raise ErrorBudgetValidationError(
                f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
        if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
            raise ErrorBudgetValidationError(
                f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if start_iso is not None:
            clauses.append('observed_at>=?')
            params.append(start_iso)
        if end_iso is not None:
            clauses.append('observed_at<?')
            params.append(end_iso)
        params.extend([limit, offset])
        query = (
            'SELECT sample_id, tenant_id, observed_at, available, recorded_at'
            ' FROM pilot_availability_samples WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY observed_at ASC, sample_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            rows = self._db.execute(query, params).fetchall()
        return [self._sample_dict(row) for row in rows]

    def evaluate(self, tenant_id, policy=None, *, at=None):
        """Read-only own-tenant sample error-budget/burn-rate evaluation."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy = _require_policy(policy)
        instant = self._clock_now() if at is None else _resolve_now(
            at, 'at must be a timezone-aware timestamp')
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT sample_id, tenant_id, observed_at, available,'
                ' recorded_at FROM pilot_availability_samples'
                ' WHERE tenant_id=? ORDER BY observed_at ASC, sample_id ASC',
                (tenant_id,)).fetchall()
        samples = [self._sample_dict(row) for row in rows]
        return evaluate_error_budget(
            tenant_id, samples, policy=policy, at=instant)

    report = evaluate


PilotErrorBudget = PilotErrorBudgetStore
evaluate_burn_rate = evaluate_error_budget

__all__ = [
    'REPORT_FORMAT',
    'REPORT_VERSION',
    'BREACH_FLAGS',
    'DEFAULT_POLICY_LABEL',
    'EXAMPLE_POLICY_LABEL',
    'EXAMPLE_TARGET_PERCENT',
    'EXAMPLE_WINDOWS',
    'NOTICE_EXAMPLE',
    'NOTICE_CALLER',
    'BurnRateWindow',
    'ErrorBudgetPolicy',
    'PilotErrorBudgetStore',
    'PilotErrorBudget',
    'ErrorBudgetError',
    'ErrorBudgetValidationError',
    'ErrorBudgetConflict',
    'ErrorBudgetScopeError',
    'example_error_budget_policy',
    'evaluate_error_budget',
    'evaluate_burn_rate',
]

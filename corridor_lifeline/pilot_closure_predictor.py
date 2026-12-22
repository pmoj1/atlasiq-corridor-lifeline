"""Tenant-scoped pilot closure-duration/breach predictor backend (A502, stdlib only).

Audit of related existing modules before adding this module (2026-12-23):
- ``engine.py`` is a versioned explainable rule heuristic (rainfall/warning/
  rail points -> 0..100 score with UNKNOWN handling). Its docstring and dashboard
  surfaces state explicitly that it is a heuristic, not a probability or a
  calibrated closure forecast. It exposes no historical event sample, closure
  duration quantile, breach-probability or backtest/calibration method.
- ``fuel_ingestion.py`` owns deterministic single-reading runway arithmetic
  (``runway``): hours to reserve / empty from fuel level, burn, reserve,
  capacity, timestamp and optional confirmed delivery, with explicit unknown
  results for invalid/missing data. It has no historical closure durations,
  probability estimate, calibration or backtest.
- ``pilot_options.py`` computes deterministic runway-first decisions
  (do nothing, bring delivery forward, top-up, burn curtailment, combined) from
  one reading. Its ``CLOSURE_TIMING_NOTE`` states that corridor/road closure
  status and actual transport timing are not modelled; it has no closure
  duration, probability or calibration surface.
- ``historical_replays.py`` returns immutable saved research summaries for two
  illustrative cases; it is not an estimator, probability model, calibration
  harness or backtest engine and stores no tenant records.
- Sibling ``pilot_fuel_forecast.py`` (A353) forecasts daily consumption bands
  via trailing averages/weekday factors; ``pilot_capacity_forecast.py`` (A457)
  projects caller-supplied linear trends to a capacity threshold; neither
  estimates closure durations, breach probability vs runway hours or
  probability/duration calibration from historical closure events.
No existing tenant-scoped closure-duration/P50-P80/breach/backtest capability
was found, so A502 adds ONE new standalone stdlib module + NEW tests without
editing ``engine.py``, ``fuel_ingestion.py``, ``pilot_options.py``,
``historical_replays.py``, ``mining_server.py``, ``scripts/atlasiq``, OpenAPI,
frontend/UI/styles/templates/website/dashboard_assets or sibling files/rows.

Honesty boundary (caller-supplied synthetic/modelled data only):
- Every historical closure event, duration, corridor label, source label,
  prediction snapshot, outcome and backtest case is caller-supplied synthetic
  or operator-supplied data. Nothing here fetches live road/weather/provider
  feeds, verifies a real closure, claims an accuracy level or claims a
  calibrated probability of closure. P50/P80 are descriptive sample quantiles
  (deterministic type-7 linear interpolation). Breach probabilities are
  empirical frequencies inside the supplied sample only (count of durations
  strictly greater than runway hours divided by sample count). Uncertainty is
  descriptive sample spread (min/max/IQR/p50-p80 gap), never a confidence or
  predictive interval. Sparse-data thresholds (20 recommended samples, <5 very
  sparse) set explicit honesty flags. The calibration/backtest harness reports
  descriptive Brier score, bin gaps/ECE and P80 empirical coverage against
  supplied cases only; ``calibrated_probability=False`` and
  ``accuracy_claimed=False`` are carried on results and snapshots. Synthetic
  temp SQLite/in-memory tests only; no network, provider, deployment, package
  installs, email, notification or buyer/customer contact exists.
  **NOT YET READY FOR PILOTS** retained.

Public pure functions (no database, deterministic, stdlib only):
- ``estimate_closure_duration(event_records)`` -> descriptive P50/P80 closure
  duration estimate. ``event_records`` is a list/tuple of either positive
  numeric duration hours or mappings with ``duration_hours`` (positive finite
  hours, <= MAX_DURATION_HOURS) or aware ``started_at``/``ended_at`` pair
  (ended_at strictly after started_at; if duration_hours also supplied it must
  match within 0.001 h). Returns ``status='ok'`` with ``sample_count``,
  ``p50_hours``, ``p80_hours``, ``p25_hours``, ``p75_hours``, ``mean_hours``,
  ``min_hours``, ``max_hours``, ``iqr_hours``, ``p50_p80_gap_hours``,
  ``estimator='empirical_linear_interpolation_type7'``, descriptive
  ``uncertainty`` dict, ``sparse_data`` bool, ``honesty_flags`` and fixed
  honesty fields (false calibration/accuracy claims, external_calls=0). Empty
  records return ``status='insufficient_data'`` with all numeric estimates
  None and flags ['insufficient_data','no_historical_event_records'].
- ``empirical_breach_probability(event_records, runway_hours)`` -> empirical
  frequency of historical durations strictly greater than non-negative finite
  ``runway_hours``. Empty records -> ``insufficient_data`` with probability
  None. Returns ``probability``, ``breach_count``, ``sample_count``,
  ``empirical_quantum`` (1/n rounded), strict breach definition, sparse flags
  and fixed honesty fields.
- ``breach_probability_vs_runway(event_records, *, hours_to_reserve,
  hours_to_empty=None, reserve_hours=0.0)`` -> empirical breach frequency
  against usable reserve runway (``max(0, hours_to_reserve - reserve_hours)``)
  and, when supplied, usable empty runway (``max(0, hours_to_empty -
  reserve_hours)``). ``hours_to_empty`` must be >= ``hours_to_reserve``.
  Returns flat ``breach_probability_vs_reserve`` /
  ``breach_probability_vs_empty`` plus nested ``details``.
- ``breach_probability_for_reading(event_records, reading, *,
  reserve_hours=0.0)`` composes existing ``fuel_ingestion.runway(reading)``
  (no runway arithmetic is duplicated) and the above; unknown runway returns
  ``status='runway_unknown'`` with probabilities None.
- ``run_backtest(cases, *, bin_count=10)`` -> descriptive calibration/backtest
  harness for caller-supplied cases with required ``predicted_probability``
  (finite 0..1) and ``actual_breach`` (bool/0/1); optional ``case_id`` and
  optional all-together duration fields ``predicted_p50_hours``,
  ``predicted_p80_hours``, ``actual_duration_hours`` (positive finite, P80 >=
  P50). Returns Brier score (plus base-rate reference/skill), mean predicted
  vs observed breach rate, occupied calibration bins, descriptive ECE/max gap,
  duration backtest (median/mean absolute P50 error, empirical P80 coverage),
  sparse-case honesty flags, and explicit no-calibration/no-accuracy-claim
  fields. Empty cases -> ``insufficient_data`` with all metrics None.

Public tenant store (private SQLite via ``prepare_private_sqlite``):
- ``PilotClosurePredictorStore(path, *, now=None, id_generator=None,
  max_events_per_tenant=5000, max_predictions_per_tenant=5000)`` (aliases
  ``PilotClosurePredictorRegistry``, ``ClosurePredictorStore``,
  ``ClosurePredictorRegistry``) persists four private-SQLite tables:
  ``pilot_closure_events`` (immutable historical event records; ids
  ``cle_<24hex>``; triggers reject UPDATE/DELETE),
  ``pilot_closure_predictions`` (immutable prediction snapshots; ids
  ``clp_<24hex>``; triggers reject UPDATE/DELETE),
  ``pilot_closure_prediction_outcomes`` (append-only actual outcomes per
  prediction; triggers reject UPDATE/DELETE) and
  ``pilot_closure_predictor_events`` (append-only audit events; triggers reject
  UPDATE/DELETE). No delete method exists. File mode 0600 / directory 0700 via
  existing helper, ``:memory:`` supported, context manager, idempotent close,
  fixed secret-free errors with status/code attributes.
- ``create_historical_event(tenant_id, *, corridor_label, duration_hours=None,
  started_at=None, ended_at=None, source_label=DEFAULT_SOURCE_LABEL,
  actor=None, at=None, event_id=None)`` validates tenant/labels/actor/time,
  derives or validates duration, rejects future event timestamps relative to
  the recording instant, enforces per-tenant cap and explicit-id uniqueness,
  persists one event + one ``event_recorded`` audit event atomically.
  ``get_historical_event(tenant_id, event_id)`` returns own tenant record or
  None; ``list_historical_events(tenant_id, *, corridor_label=None,
  limit=200, offset=0)`` lists own records newest-first with strict bounded
  pagination and normalized corridor filter.
- ``estimate_duration_for_tenant(tenant_id, *, corridor_label=None)``,
  ``estimate_breach_probability_for_tenant(tenant_id, *, corridor_label=None,
  runway_hours=...)`` and ``breach_probability_vs_runway_for_tenant(...)`` are
  read-only, strictly tenant-scoped wrappers around the pure estimators (no
  audit write). Same labels/ids across tenants are independent; foreign reads
  return None/empty/generic not-found.
- ``create_prediction_snapshot(tenant_id, *, corridor_label,
  hours_to_reserve=None, hours_to_empty=None, reserve_hours=0.0,
  runway_hours=None, actor=None, at=None, prediction_id=None)`` computes the
  estimate and breach frequency from own-tenant events for that corridor,
  requires at least one own event, persists an immutable snapshot + one
  ``prediction_recorded`` audit event atomically. Provide either
  ``hours_to_reserve`` (with optional ``hours_to_empty``/``reserve_hours``) or
  ``runway_hours`` (not both). ``get_prediction(tenant_id, prediction_id)``
  returns own snapshot or None; ``list_predictions(tenant_id, *,
  corridor_label=None, limit=200, offset=0)`` returns own snapshots
  newest-first.
- ``record_prediction_outcome(tenant_id, prediction_id, *, actual_breach,
  actual_duration_hours=None, breach_basis=None, actor=None, at=None)`` stores
  one append-only actual outcome per own prediction (foreign/missing ->
  generic ``Prediction not found``; repeat -> conflict). Default
  ``breach_basis`` is the snapshot's runway probability if present, else
  reserve, else empty; an explicit basis must exist on the snapshot. Appends
  one ``outcome_recorded`` audit event atomically.
- ``run_calibration(tenant_id, *, corridor_label=None, bin_count=10)`` joins
  own predictions with own recorded outcomes and runs the pure backtest
  harness on them (read-only; no audit write), returning the backtest result
  plus ``tenant_id``, optional ``corridor_label``, ``predictions_considered``
  and ``outcomes_matched``.
- ``list_events(tenant_id, *, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant append-only
  audit events with structural detail only and strict bounded pagination.
"""
from __future__ import annotations

from collections.abc import Mapping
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

from .fuel_ingestion import runway as _fuel_runway
from .tenant_auth import prepare_private_sqlite

PREDICTOR_FORMAT = 'atlasiq-pilot-closure-predictor'
PREDICTOR_VERSION = 1
ESTIMATOR = 'empirical_linear_interpolation_type7'
DURATION_QUANTILES = (0.5, 0.8)
DEFAULT_SOURCE_LABEL = 'caller_supplied_synthetic'
RECORD_SOURCE = 'caller_supplied_synthetic'
MIN_RECOMMENDED_SAMPLES = 20
VERY_SPARSE_SAMPLES = 5
DEFAULT_BACKTEST_BINS = 10
MIN_BACKTEST_BINS = 1
MAX_BACKTEST_BINS = 20
MAX_DURATION_HOURS = 876000.0
MAX_RUNWAY_HOURS = 876000.0
MAX_EVENT_RECORDS = 2000
MAX_BACKTEST_CASES = 2000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_CASE_ID_CHARS = 128
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_EVENTS_PER_TENANT = 5000
HARD_MAX_EVENTS_PER_TENANT = 20000
DEFAULT_MAX_PREDICTIONS_PER_TENANT = 5000
HARD_MAX_PREDICTIONS_PER_TENANT = 20000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

EVENTS_TABLE = 'pilot_closure_events'
PREDICTIONS_TABLE = 'pilot_closure_predictions'
OUTCOMES_TABLE = 'pilot_closure_prediction_outcomes'
AUDIT_TABLE = 'pilot_closure_predictor_events'
EVENT_ID_PREFIX = 'cle_'
EVENT_ID_PATTERN = r'^cle_[0-9a-f]{24}$'
PREDICTION_ID_PREFIX = 'clp_'
PREDICTION_ID_PATTERN = r'^clp_[0-9a-f]{24}$'
AUDIT_ACTIONS = ('event_recorded', 'prediction_recorded', 'outcome_recorded')
BREACH_BASES = ('runway', 'reserve', 'empty')
LIFECYCLE_NOTE = 'caller-supplied synthetic records only; not a real closure observation or forecast'

DURATION_NOTICE = (
    'Descriptive P50/P80 sample quantiles of caller-supplied synthetic '
    'historical event records only; not a calibrated closure probability, '
    'not an accuracy claim and not a real operational forecast.'
)
BREACH_NOTICE = (
    'Empirical frequency inside the supplied synthetic historical sample only '
    '(count of durations strictly greater than runway hours / sample count); '
    'not a calibrated probability, not a confidence interval and not an '
    'accuracy claim.'
)
BACKTEST_NOTICE = (
    'Descriptive calibration/backtest on caller-supplied synthetic cases '
    'only; scores and coverage describe this sample only, are not a '
    'calibrated probability, not an accuracy claim and not evidence of '
    'future performance.'
)
PREDICTION_NOTICE = (
    'Immutable snapshot computed from caller-supplied synthetic records in '
    'this tenant only; descriptive sample statistics and empirical frequency, '
    'not a calibrated closure probability, not an accuracy claim and not a '
    'real operational forecast.'
)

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
_EVENT_ID_RE = re.compile(EVENT_ID_PATTERN)
_PREDICTION_ID_RE = re.compile(PREDICTION_ID_PATTERN)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    tenant_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    corridor_label TEXT NOT NULL,
    corridor_key TEXT NOT NULL,
    duration_hours REAL NOT NULL CHECK(duration_hours > 0),
    started_at TEXT,
    ended_at TEXT,
    source_label TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    record_source TEXT NOT NULL,
    PRIMARY KEY(tenant_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_closure_events_tenant_corridor
    ON {EVENTS_TABLE}(tenant_id, corridor_key, recorded_at DESC, event_id ASC);
CREATE TABLE IF NOT EXISTS {PREDICTIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    prediction_id TEXT NOT NULL,
    corridor_label TEXT NOT NULL,
    corridor_key TEXT NOT NULL,
    runway_hours REAL,
    hours_to_reserve REAL,
    hours_to_empty REAL,
    reserve_hours REAL NOT NULL,
    sample_count INTEGER NOT NULL CHECK(sample_count >= 1),
    p50_hours REAL NOT NULL,
    p80_hours REAL NOT NULL,
    breach_probability_vs_runway REAL,
    breach_probability_vs_reserve REAL,
    breach_probability_vs_empty REAL,
    sparse_data INTEGER NOT NULL CHECK(sparse_data IN (0, 1)),
    honesty_flags_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, prediction_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_closure_predictions_tenant_time
    ON {PREDICTIONS_TABLE}(tenant_id, created_at DESC, prediction_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_closure_predictions_tenant_corridor
    ON {PREDICTIONS_TABLE}(tenant_id, corridor_key, created_at DESC);
CREATE TABLE IF NOT EXISTS {OUTCOMES_TABLE} (
    tenant_id TEXT NOT NULL,
    prediction_id TEXT NOT NULL,
    breach_basis TEXT NOT NULL CHECK(breach_basis IN ('runway','reserve','empty')),
    actual_breach INTEGER NOT NULL CHECK(actual_breach IN (0, 1)),
    actual_duration_hours REAL CHECK(actual_duration_hours IS NULL OR actual_duration_hours > 0),
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, prediction_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_closure_outcomes_tenant
    ON {OUTCOMES_TABLE}(tenant_id, prediction_id);
CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('event_recorded','prediction_recorded','outcome_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_closure_predictor_events_tenant
    ON {AUDIT_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure events are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure events are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_predictions_no_update
    BEFORE UPDATE ON {PREDICTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure predictions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_predictions_no_delete
    BEFORE DELETE ON {PREDICTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure predictions are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_outcomes_no_update
    BEFORE UPDATE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure outcomes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_outcomes_no_delete
    BEFORE DELETE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure outcomes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_predictor_events_no_update
    BEFORE UPDATE ON {AUDIT_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure predictor audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_closure_predictor_events_no_delete
    BEFORE DELETE ON {AUDIT_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot closure predictor audit is append-only'); END;
"""


class ClosurePredictorError(ValueError):
    """Fixed, secret-free closure predictor error base."""

    status = 400
    code = 'closure_predictor_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ClosurePredictorValidationError(ClosurePredictorError):
    status = 422
    code = 'closure_predictor_validation_error'


class ClosurePredictorNotFoundError(ClosurePredictorError):
    status = 404
    code = 'closure_predictor_not_found'


class ClosurePredictorConflictError(ClosurePredictorError):
    status = 409
    code = 'closure_predictor_conflict'


class ClosurePredictorLimitError(ClosurePredictorError):
    status = 409
    code = 'closure_predictor_limit_reached'


class ClosurePredictorStorageError(ClosurePredictorError):
    status = 503
    code = 'closure_predictor_storage_unavailable'


def _round6(value):
    if value is None:
        return None
    rounded = round(float(value), 6)
    return 0.0 if rounded == 0 else rounded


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
        raise ClosurePredictorValidationError(
            'A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise ClosurePredictorValidationError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, field):
    if not isinstance(value, str):
        raise ClosurePredictorValidationError(field + ' must be a string')
    if not _valid_utf8(value) or _has_control(value):
        raise ClosurePredictorValidationError(field + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ClosurePredictorValidationError(
            field + ' must not be empty')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise ClosurePredictorValidationError(
            field + f' must be at most {MAX_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise ClosurePredictorValidationError(
            field + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_LABEL_CHARS:
        raise ClosurePredictorValidationError(field + ' is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ClosurePredictorValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ClosurePredictorValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ClosurePredictorValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_case_id(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_CASE_ID_CHARS
        or value != value.strip()
        or not _valid_utf8(value)
        or _has_control(value)
        or _contains_sensitive(value)
    ):
        raise ClosurePredictorValidationError('case_id is invalid')
    return value


def _clean_event_id(value):
    if (not isinstance(value, str)
            or _EVENT_ID_RE.fullmatch(value) is None):
        raise ClosurePredictorValidationError('event_id is invalid')
    return value


def _clean_prediction_id(value):
    if (not isinstance(value, str)
            or _PREDICTION_ID_RE.fullmatch(value) is None):
        raise ClosurePredictorValidationError('prediction_id is invalid')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ClosurePredictorValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ClosurePredictorValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ClosurePredictorValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ClosurePredictorValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ClosurePredictorValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise ClosurePredictorValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ClosurePredictorValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise ClosurePredictorValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ClosurePredictorValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.year < 1 or parsed.year > 9999:
        raise ClosurePredictorValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise ClosurePredictorValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _parse_duration_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClosurePredictorValidationError(
            'duration_hours must be a positive finite number')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ClosurePredictorValidationError(
            'duration_hours must be a positive finite number') from None
    if (not math.isfinite(number) or number <= 0
            or number > MAX_DURATION_HOURS):
        raise ClosurePredictorValidationError(
            'duration_hours must be a positive finite number')
    return number


def _parse_interval(started_at, ended_at):
    start = _coerce_instant(started_at, 'started_at')
    end = _coerce_instant(ended_at, 'ended_at')
    if end <= start:
        raise ClosurePredictorValidationError(
            'ended_at must be after started_at')
    hours = (end - start).total_seconds() / 3600.0
    if (not math.isfinite(hours) or hours <= 0
            or hours > MAX_DURATION_HOURS):
        raise ClosurePredictorValidationError(
            'duration_hours must be a positive finite number')
    return hours, start, end


def _event_record_duration(record):
    if isinstance(record, Mapping):
        started = record.get('started_at')
        ended = record.get('ended_at')
        duration = record.get('duration_hours')
        if duration is not None:
            hours = _parse_duration_value(duration)
            if started is not None or ended is not None:
                if started is None or ended is None:
                    raise ClosurePredictorValidationError(
                        'started_at and ended_at must be supplied together')
                derived, _start, _end = _parse_interval(started, ended)
                if abs(derived - hours) > 0.001:
                    raise ClosurePredictorValidationError(
                        'duration_hours must match ended_at minus started_at')
            return hours
        if started is not None and ended is not None:
            hours, _start, _end = _parse_interval(started, ended)
            return hours
        raise ClosurePredictorValidationError(
            'Historical event record needs duration_hours or started_at/ended_at')
    if isinstance(record, bool) or not isinstance(record, (int, float)):
        raise ClosurePredictorValidationError(
            'Historical event records are invalid')
    return _parse_duration_value(record)


def _parse_event_records(records):
    if (isinstance(records, (str, bytes, Mapping))
            or not isinstance(records, (list, tuple))):
        raise ClosurePredictorValidationError(
            'Historical event records must be a list of event records')
    if len(records) > MAX_EVENT_RECORDS:
        raise ClosurePredictorValidationError(
            f'Historical event records must contain at most {MAX_EVENT_RECORDS} items')
    return [_event_record_duration(record) for record in records]


def _quantile(sorted_values, q):
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]
    position = (n - 1) * q
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return (sorted_values[lower]
            + (sorted_values[upper] - sorted_values[lower]) * fraction)


def _sparse_flags(n):
    flags = []
    if n < MIN_RECOMMENDED_SAMPLES:
        flags.append('sparse_sample')
    if n < VERY_SPARSE_SAMPLES:
        flags.append('very_sparse_sample')
    if n == 1:
        flags.append('single_event_only')
    return flags


def _duration_honesty():
    return {
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
    }


def _empty_uncertainty():
    return {
        'method': 'descriptive_sample_spread_no_confidence_interval',
        'description': (
            'sample min/max and IQR describe the supplied records only; no '
            'confidence interval or predictive interval is estimated'),
        'sample_min_hours': None,
        'sample_max_hours': None,
        'sample_iqr_hours': None,
        'p50_to_p80_gap_hours': None,
        'confidence_interval_claimed': False,
    }


def _empty_duration_result(reason='no_historical_event_records'):
    result = {
        'status': 'insufficient_data',
        'reason': reason,
        'sample_count': 0,
        'p50_hours': None,
        'p80_hours': None,
        'p25_hours': None,
        'p75_hours': None,
        'mean_hours': None,
        'min_hours': None,
        'max_hours': None,
        'iqr_hours': None,
        'p50_p80_gap_hours': None,
        'estimator': ESTIMATOR,
        'quantile_method': 'linear_interpolation_type7',
        'quantiles': {'p50': 0.5, 'p80': 0.8},
        'uncertainty': _empty_uncertainty(),
        'sparse_data': True,
        'sparse_sample_threshold': MIN_RECOMMENDED_SAMPLES,
        'very_sparse_sample_threshold': VERY_SPARSE_SAMPLES,
        'honesty_flags': ['insufficient_data', reason],
        'notice': DURATION_NOTICE,
    }
    result.update(_duration_honesty())
    return result


def estimate_closure_duration(event_records):
    """Deterministic descriptive P50/P80 closure-duration estimate."""
    durations = _parse_event_records(event_records)
    if not durations:
        return _empty_duration_result()
    ordered = sorted(durations)
    n = len(ordered)
    p25 = _quantile(ordered, 0.25)
    p50 = _quantile(ordered, 0.50)
    p75 = _quantile(ordered, 0.75)
    p80 = _quantile(ordered, 0.80)
    mean = math.fsum(ordered) / n
    iqr = p75 - p25
    gap = p80 - p50
    flags = _sparse_flags(n)
    if _round6(p50) == _round6(p80):
        flags.append('p50_p80_collapsed')
    if _round6(ordered[0]) == _round6(ordered[-1]):
        flags.append('zero_sample_spread')
    result = {
        'status': 'ok',
        'reason': None,
        'sample_count': n,
        'p50_hours': _round6(p50),
        'p80_hours': _round6(p80),
        'p25_hours': _round6(p25),
        'p75_hours': _round6(p75),
        'mean_hours': _round6(mean),
        'min_hours': _round6(ordered[0]),
        'max_hours': _round6(ordered[-1]),
        'iqr_hours': _round6(iqr),
        'p50_p80_gap_hours': _round6(gap),
        'estimator': ESTIMATOR,
        'quantile_method': 'linear_interpolation_type7',
        'quantiles': {'p50': 0.5, 'p80': 0.8},
        'uncertainty': {
            'method': 'descriptive_sample_spread_no_confidence_interval',
            'description': (
                'sample min/max and IQR describe the supplied records only; '
                'no confidence interval or predictive interval is estimated'),
            'sample_min_hours': _round6(ordered[0]),
            'sample_max_hours': _round6(ordered[-1]),
            'sample_iqr_hours': _round6(iqr),
            'p50_to_p80_gap_hours': _round6(gap),
            'confidence_interval_claimed': False,
        },
        'sparse_data': n < MIN_RECOMMENDED_SAMPLES,
        'sparse_sample_threshold': MIN_RECOMMENDED_SAMPLES,
        'very_sparse_sample_threshold': VERY_SPARSE_SAMPLES,
        'honesty_flags': flags,
        'notice': DURATION_NOTICE,
    }
    result.update(_duration_honesty())
    return result


def _parse_runway_hours(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClosurePredictorValidationError(
            label + ' must be a finite number zero or more')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ClosurePredictorValidationError(
            label + ' must be a finite number zero or more') from None
    if (not math.isfinite(number) or number < 0
            or number > MAX_RUNWAY_HOURS):
        raise ClosurePredictorValidationError(
            label + ' must be a finite number zero or more')
    return number


def _empty_breach_result(runway_hours):
    return {
        'status': 'insufficient_data',
        'reason': 'no_historical_event_records',
        'runway_hours': _round6(runway_hours),
        'sample_count': 0,
        'breach_count': None,
        'not_breach_count': None,
        'probability': None,
        'empirical_quantum': None,
        'breach_definition': 'historical_duration_hours_strictly_greater_than_runway_hours',
        'probability_type': 'empirical_historical_frequency_in_supplied_sample',
        'sparse_data': True,
        'honesty_flags': [
            'insufficient_data', 'no_historical_event_records',
            'empirical_frequency_only',
        ],
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'distribution_assumption_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
        'notice': BREACH_NOTICE,
    }


def empirical_breach_probability(event_records, runway_hours):
    """Empirical fraction of supplied durations strictly > runway_hours."""
    runway_value = _parse_runway_hours(runway_hours, 'runway_hours')
    durations = _parse_event_records(event_records)
    if not durations:
        return _empty_breach_result(runway_value)
    n = len(durations)
    breach_count = sum(1 for duration in durations if duration > runway_value)
    not_breach = n - breach_count
    flags = _sparse_flags(n)
    flags.append('empirical_frequency_only')
    if breach_count in (0, n):
        flags.append('zero_or_full_empirical_frequency')
    return {
        'status': 'ok',
        'reason': None,
        'runway_hours': _round6(runway_value),
        'sample_count': n,
        'breach_count': breach_count,
        'not_breach_count': not_breach,
        'probability': _round6(breach_count / n),
        'empirical_quantum': _round6(1.0 / n),
        'breach_definition': 'historical_duration_hours_strictly_greater_than_runway_hours',
        'probability_type': 'empirical_historical_frequency_in_supplied_sample',
        'sparse_data': n < MIN_RECOMMENDED_SAMPLES,
        'sparse_sample_threshold': MIN_RECOMMENDED_SAMPLES,
        'very_sparse_sample_threshold': VERY_SPARSE_SAMPLES,
        'honesty_flags': flags,
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'distribution_assumption_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
        'notice': BREACH_NOTICE,
    }


def breach_probability_vs_runway(event_records, *, hours_to_reserve,
                                 hours_to_empty=None, reserve_hours=0.0):
    """Empirical breach frequency vs reserve/empty runway hours."""
    reserve_value = _parse_runway_hours(hours_to_reserve, 'hours_to_reserve')
    empty_value = None
    if hours_to_empty is not None:
        empty_value = _parse_runway_hours(hours_to_empty, 'hours_to_empty')
        if empty_value < reserve_value:
            raise ClosurePredictorValidationError(
                'hours_to_empty must be greater than or equal to hours_to_reserve')
    buffer_value = _parse_runway_hours(reserve_hours, 'reserve_hours')
    usable_reserve = max(0.0, reserve_value - buffer_value)
    usable_empty = (
        None if empty_value is None
        else max(0.0, empty_value - buffer_value))
    reserve_result = empirical_breach_probability(event_records, usable_reserve)
    empty_result = (
        None if usable_empty is None
        else empirical_breach_probability(event_records, usable_empty))
    flags = list(reserve_result['honesty_flags'])
    if empty_result is not None:
        for flag in empty_result['honesty_flags']:
            if flag not in flags:
                flags.append(flag)
    return {
        'status': reserve_result['status'],
        'reason': reserve_result.get('reason'),
        'sample_count': reserve_result['sample_count'],
        'hours_to_reserve': _round6(reserve_value),
        'hours_to_empty': _round6(empty_value),
        'reserve_hours': _round6(buffer_value),
        'usable_hours_to_reserve': _round6(usable_reserve),
        'usable_hours_to_empty': _round6(usable_empty),
        'breach_probability_vs_reserve': reserve_result['probability'],
        'breach_probability_vs_empty': (
            None if empty_result is None else empty_result['probability']),
        'empirical_quantum': reserve_result['empirical_quantum'],
        'breach_definition': reserve_result['breach_definition'],
        'probability_type': reserve_result['probability_type'],
        'details': {
            'vs_reserve': reserve_result,
            'vs_empty': empty_result,
        },
        'sparse_data': bool(reserve_result['sparse_data']),
        'honesty_flags': flags,
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'distribution_assumption_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
        'notice': BREACH_NOTICE,
    }


def breach_probability_for_reading(event_records, reading, *, reserve_hours=0.0):
    """Compose fuel_ingestion.runway(reading) with breach probability."""
    durations = _parse_event_records(event_records)
    runway_result = _fuel_runway(reading if isinstance(reading, dict) else {})
    if not isinstance(runway_result, dict) or runway_result.get('unknown'):
        reason = (
            runway_result.get('reason')
            if isinstance(runway_result, dict) else 'reading is invalid for runway arithmetic')
        if not isinstance(reason, str) or not reason or len(reason) > 200:
            reason = 'runway unavailable'
        flags = _sparse_flags(len(durations))
        flags.insert(0, 'runway_unknown')
        return {
            'status': 'runway_unknown',
            'reason': reason,
            'runway_unknown_reason': reason,
            'sample_count': len(durations),
            'hours_to_reserve': None,
            'hours_to_empty': None,
            'reserve_hours': _round6(
                _parse_runway_hours(reserve_hours, 'reserve_hours')),
            'usable_hours_to_reserve': None,
            'usable_hours_to_empty': None,
            'breach_probability_vs_reserve': None,
            'breach_probability_vs_empty': None,
            'empirical_quantum': None,
            'breach_definition': 'historical_duration_hours_strictly_greater_than_runway_hours',
            'probability_type': 'empirical_historical_frequency_in_supplied_sample',
            'details': None,
            'sparse_data': len(durations) < MIN_RECOMMENDED_SAMPLES,
            'honesty_flags': flags,
            'runway_source': 'fuel_ingestion.runway(reading)',
            'reading_measured_at': (
                reading.get('measured_at')
                if isinstance(reading, dict) and isinstance(reading.get('measured_at'), str)
                else None),
            'calibrated_probability': False,
            'accuracy_claimed': False,
            'distribution_assumption_claimed': False,
            'modelled_only': True,
            'synthetic_only': True,
            'record_source': RECORD_SOURCE,
            'external_calls': 0,
            'notice': BREACH_NOTICE,
        }
    result = breach_probability_vs_runway(
        event_records,
        hours_to_reserve=runway_result['hours_to_reserve'],
        hours_to_empty=runway_result.get('hours_to_empty'),
        reserve_hours=reserve_hours)
    result['runway_source'] = 'fuel_ingestion.runway(reading)'
    result['reading_measured_at'] = (
        reading.get('measured_at')
        if isinstance(reading, dict) and isinstance(reading.get('measured_at'), str)
        else None)
    result['runway_assumptions'] = runway_result.get('assumptions')
    return result


_BACKTEST_KEYS = {
    'case_id', 'predicted_probability', 'actual_breach',
    'predicted_p50_hours', 'predicted_p80_hours', 'actual_duration_hours',
}


def _parse_probability(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClosurePredictorValidationError(
            'predicted_probability must be a finite number from 0 to 1')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ClosurePredictorValidationError(
            'predicted_probability must be a finite number from 0 to 1') from None
    if not math.isfinite(number) or number < 0 or number > 1:
        raise ClosurePredictorValidationError(
            'predicted_probability must be a finite number from 0 to 1')
    return number


def _parse_actual_breach(value):
    if isinstance(value, bool):
        return 1 if value else 0
    if type(value) is int and value in (0, 1):
        return int(value)
    raise ClosurePredictorValidationError(
        'actual_breach must be a boolean or 0/1')


def _parse_backtest_cases(cases):
    if (isinstance(cases, (str, bytes, Mapping))
            or not isinstance(cases, (list, tuple))):
        raise ClosurePredictorValidationError(
            'Backtest cases must be a list of case mappings')
    if len(cases) > MAX_BACKTEST_CASES:
        raise ClosurePredictorValidationError(
            f'Backtest cases must contain at most {MAX_BACKTEST_CASES} items')
    parsed = []
    for case in cases:
        if not isinstance(case, Mapping):
            raise ClosurePredictorValidationError(
                'Backtest cases must be a list of case mappings')
        if set(case) - _BACKTEST_KEYS:
            raise ClosurePredictorValidationError(
                'Unsupported backtest case fields are not accepted')
        if 'predicted_probability' not in case or 'actual_breach' not in case:
            raise ClosurePredictorValidationError(
                'Backtest case requires predicted_probability and actual_breach')
        if 'case_id' in case and case['case_id'] is not None:
            _clean_case_id(case['case_id'])
        probability = _parse_probability(case['predicted_probability'])
        actual = _parse_actual_breach(case['actual_breach'])
        duration_keys = (
            'predicted_p50_hours', 'predicted_p80_hours',
            'actual_duration_hours')
        supplied = [
            key for key in duration_keys
            if key in case and case[key] is not None]
        p50 = p80 = actual_duration = None
        if supplied:
            if len(supplied) != len(duration_keys):
                raise ClosurePredictorValidationError(
                    'Duration backtest fields must be supplied together')
            p50 = _parse_duration_value(case['predicted_p50_hours'])
            p80 = _parse_duration_value(case['predicted_p80_hours'])
            actual_duration = _parse_duration_value(case['actual_duration_hours'])
            if p80 < p50:
                raise ClosurePredictorValidationError(
                    'predicted_p80_hours must be greater than or equal to predicted_p50_hours')
        parsed.append({
            'probability': probability,
            'actual': actual,
            'p50': p50,
            'p80': p80,
            'actual_duration': actual_duration,
        })
    return parsed


def _empty_backtest_result(bin_count):
    return {
        'status': 'insufficient_data',
        'reason': 'no_backtest_cases',
        'case_count': 0,
        'bin_count': bin_count,
        'mean_predicted_probability': None,
        'observed_breach_rate': None,
        'mean_signed_calibration_gap': None,
        'brier_score': None,
        'brier_reference_base_rate': None,
        'brier_skill_vs_base_rate': None,
        'expected_calibration_error': None,
        'max_calibration_gap': None,
        'calibration_bins': [],
        'duration_backtest': {
            'duration_case_count': 0,
            'median_absolute_error_p50_hours': None,
            'mean_absolute_error_p50_hours': None,
            'p80_empirical_coverage': None,
            'p80_covered_count': None,
            'p80_miss_count': None,
            'note': (
                'descriptive coverage against supplied cases only; not a '
                'guarantee or accuracy claim'),
        },
        'sparse_data': True,
        'honesty_flags': ['insufficient_data', 'no_backtest_cases'],
        'calibration_claimed': False,
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
        'notice': BACKTEST_NOTICE,
    }


def run_backtest(cases, *, bin_count=DEFAULT_BACKTEST_BINS):
    """Descriptive calibration/backtest harness over supplied cases."""
    if (type(bin_count) is not int
            or not MIN_BACKTEST_BINS <= bin_count <= MAX_BACKTEST_BINS):
        raise ClosurePredictorValidationError(
            f'bin_count must be an integer from {MIN_BACKTEST_BINS} to {MAX_BACKTEST_BINS}')
    parsed = _parse_backtest_cases(cases)
    n = len(parsed)
    if n == 0:
        return _empty_backtest_result(bin_count)
    mean_predicted = math.fsum(
        case['probability'] for case in parsed) / n
    observed_rate = math.fsum(case['actual'] for case in parsed) / n
    brier = math.fsum(
        (case['probability'] - case['actual']) ** 2 for case in parsed) / n
    reference = observed_rate * (1.0 - observed_rate)
    skill = None if reference == 0 else 1.0 - (brier / reference)
    bins = {}
    for case in parsed:
        index = int(case['probability'] * bin_count)
        index = max(0, min(bin_count - 1, index))
        bucket = bins.setdefault(index, [0, 0.0, 0.0])
        bucket[0] += 1
        bucket[1] += case['probability']
        bucket[2] += case['actual']
    calibration_bins = []
    ece = 0.0
    max_gap = 0.0
    for index in sorted(bins):
        count, predicted_sum, actual_sum = bins[index]
        mean_bin_predicted = predicted_sum / count
        mean_bin_actual = actual_sum / count
        signed_gap = mean_bin_actual - mean_bin_predicted
        absolute_gap = abs(signed_gap)
        ece += (count / n) * absolute_gap
        max_gap = max(max_gap, absolute_gap)
        calibration_bins.append({
            'bin_lower': _round6(index / bin_count),
            'bin_upper': _round6((index + 1) / bin_count),
            'count': count,
            'mean_predicted_probability': _round6(mean_bin_predicted),
            'observed_breach_rate': _round6(mean_bin_actual),
            'signed_gap': _round6(signed_gap),
            'absolute_gap': _round6(absolute_gap),
        })
    duration_cases = [
        case for case in parsed
        if case['p50'] is not None]
    duration_count = len(duration_cases)
    if duration_count:
        abs_errors = sorted(
            abs(case['p50'] - case['actual_duration'])
            for case in duration_cases)
        median_abs = _quantile(abs_errors, 0.5)
        mean_abs = math.fsum(abs_errors) / duration_count
        covered = sum(
            1 for case in duration_cases
            if case['actual_duration'] <= case['p80'])
        duration_backtest = {
            'duration_case_count': duration_count,
            'median_absolute_error_p50_hours': _round6(median_abs),
            'mean_absolute_error_p50_hours': _round6(mean_abs),
            'p80_empirical_coverage': _round6(covered / duration_count),
            'p80_covered_count': covered,
            'p80_miss_count': duration_count - covered,
            'note': (
                'descriptive coverage against supplied cases only; not a '
                'guarantee or accuracy claim'),
        }
    else:
        duration_backtest = {
            'duration_case_count': 0,
            'median_absolute_error_p50_hours': None,
            'mean_absolute_error_p50_hours': None,
            'p80_empirical_coverage': None,
            'p80_covered_count': None,
            'p80_miss_count': None,
            'note': (
                'descriptive coverage against supplied cases only; not a '
                'guarantee or accuracy claim'),
        }
    flags = _sparse_flags(n)
    if reference == 0:
        flags.append('zero_brier_reference')
    if duration_count == 0:
        flags.append('no_duration_backtest_cases')
    elif duration_count < MIN_RECOMMENDED_SAMPLES:
        flags.append('sparse_duration_backtest')
    return {
        'status': 'ok',
        'reason': None,
        'case_count': n,
        'bin_count': bin_count,
        'mean_predicted_probability': _round6(mean_predicted),
        'observed_breach_rate': _round6(observed_rate),
        'mean_signed_calibration_gap': _round6(observed_rate - mean_predicted),
        'brier_score': _round6(brier),
        'brier_reference_base_rate': _round6(reference),
        'brier_skill_vs_base_rate': _round6(skill),
        'expected_calibration_error': _round6(ece),
        'max_calibration_gap': _round6(max_gap),
        'calibration_bins': calibration_bins,
        'duration_backtest': duration_backtest,
        'sparse_data': n < MIN_RECOMMENDED_SAMPLES,
        'sparse_sample_threshold': MIN_RECOMMENDED_SAMPLES,
        'very_sparse_sample_threshold': VERY_SPARSE_SAMPLES,
        'honesty_flags': flags,
        'calibration_claimed': False,
        'calibrated_probability': False,
        'accuracy_claimed': False,
        'modelled_only': True,
        'synthetic_only': True,
        'record_source': RECORD_SOURCE,
        'external_calls': 0,
        'notice': BACKTEST_NOTICE,
    }


class PilotClosurePredictorStore:
    """Private SQLite tenant-scoped closure predictor records + audit."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_events_per_tenant=DEFAULT_MAX_EVENTS_PER_TENANT,
                 max_predictions_per_tenant=DEFAULT_MAX_PREDICTIONS_PER_TENANT):
        if now is not None and not callable(now):
            raise ClosurePredictorValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ClosurePredictorValidationError(
                'id_generator must be callable')
        if (type(max_events_per_tenant) is not int
                or not 1 <= max_events_per_tenant <= HARD_MAX_EVENTS_PER_TENANT):
            raise ClosurePredictorValidationError(
                'max_events_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_EVENTS_PER_TENANT}')
        if (type(max_predictions_per_tenant) is not int
                or not 1 <= max_predictions_per_tenant
                <= HARD_MAX_PREDICTIONS_PER_TENANT):
            raise ClosurePredictorValidationError(
                'max_predictions_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PREDICTIONS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_events_per_tenant = max_events_per_tenant
        self.max_predictions_per_tenant = max_predictions_per_tenant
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
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable') from None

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
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable')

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
            raise ClosurePredictorValidationError(
                'Closure predictor clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Closure predictor clock')
        except ClosurePredictorValidationError:
            raise ClosurePredictorValidationError(
                'Closure predictor clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id, prefix, pattern, table, column):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = prefix + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(prefix)
                except Exception:
                    raise ClosurePredictorValidationError(
                        'Closure predictor id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or pattern.fullmatch(candidate) is None):
                    raise ClosurePredictorValidationError(
                        'Closure predictor id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {table} WHERE tenant_id=? AND {column}=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise ClosurePredictorStorageError(
            'Could not allocate closure predictor id')

    def _append_audit_locked(self, tenant_id, subject_id, action, actor,
                             stamp, detail):
        self._db.execute(
            f'INSERT INTO {AUDIT_TABLE}('
            ' tenant_id, subject_id, action, actor, at, detail_json)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, subject_id, action, actor, stamp,
             json.dumps(detail, sort_keys=True, separators=(',', ':'),
                        ensure_ascii=False, allow_nan=False)))

    @staticmethod
    def _event_public(row):
        return {
            'event_id': row['event_id'],
            'tenant_id': row['tenant_id'],
            'corridor_label': row['corridor_label'],
            'duration_hours': _round6(float(row['duration_hours'])),
            'started_at': row['started_at'],
            'ended_at': row['ended_at'],
            'source_label': row['source_label'],
            'recorded_by': row['recorded_by'],
            'recorded_at': row['recorded_at'],
            'record_source': row['record_source'],
            'caller_supplied_only': True,
            'real_event_verified': False,
            'modelled_only': True,
            'external_calls': 0,
            'notice': LIFECYCLE_NOTE,
        }

    def create_historical_event(self, tenant_id, *, corridor_label,
                                duration_hours=None, started_at=None,
                                ended_at=None,
                                source_label=DEFAULT_SOURCE_LABEL,
                                actor=None, at=None, event_id=None, **extra):
        """Persist one immutable tenant-scoped historical closure event."""
        if extra:
            raise ClosurePredictorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        label, label_key = _clean_label(corridor_label, 'corridor_label')
        source_label, _source_key = _clean_label(source_label, 'source_label')
        actor = _clean_actor(actor)
        explicit_id = (
            None if event_id is None else _clean_event_id(event_id))
        started_iso = ended_iso = None
        start_dt = end_dt = None
        if duration_hours is None:
            if started_at is None or ended_at is None:
                raise ClosurePredictorValidationError(
                    'Provide duration_hours or started_at and ended_at')
            duration, start_dt, end_dt = _parse_interval(started_at, ended_at)
            started_iso, ended_iso = _iso(start_dt), _iso(end_dt)
        else:
            duration = _parse_duration_value(duration_hours)
            if (started_at is None) != (ended_at is None):
                raise ClosurePredictorValidationError(
                    'started_at and ended_at must be supplied together')
            if started_at is not None:
                derived, start_dt, end_dt = _parse_interval(started_at, ended_at)
                if abs(derived - duration) > 0.001:
                    raise ClosurePredictorValidationError(
                        'duration_hours must match ended_at minus started_at')
                started_iso, ended_iso = _iso(start_dt), _iso(end_dt)
        moment = self._resolve_at(at)
        if end_dt is not None and end_dt > moment:
            raise ClosurePredictorValidationError(
                'Historical event timestamps must not be after the recording instant')
        stamp = _iso(moment)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {EVENTS_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_events_per_tenant:
                    self._rollback_quietly()
                    raise ClosurePredictorLimitError(
                        'Historical event record limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {EVENTS_TABLE}'
                        ' WHERE tenant_id=? AND event_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise ClosurePredictorConflictError(
                            'Historical event record already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(
                        tenant_id, EVENT_ID_PREFIX, _EVENT_ID_RE,
                        EVENTS_TABLE, 'event_id')
                self._db.execute(
                    f'INSERT INTO {EVENTS_TABLE}('
                    ' tenant_id, event_id, corridor_label, corridor_key,'
                    ' duration_hours, started_at, ended_at, source_label,'
                    ' recorded_by, recorded_at, record_source)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, label, label_key,
                     _round6(duration), started_iso, ended_iso, source_label,
                     actor, stamp, RECORD_SOURCE))
                detail = {
                    'event_id': allocated_id,
                    'corridor_label': label,
                    'duration_hours': _round6(duration),
                    'source_label': source_label,
                    'recorded_at': stamp,
                }
                self._append_audit_locked(
                    tenant_id, allocated_id, 'event_recorded', actor, stamp,
                    detail)
                self._db.commit()
            except ClosurePredictorError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise ClosurePredictorConflictError(
                    'Historical event record already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            return self._event_public({
                'event_id': allocated_id,
                'tenant_id': tenant_id,
                'corridor_label': label,
                'duration_hours': _round6(duration),
                'started_at': started_iso,
                'ended_at': ended_iso,
                'source_label': source_label,
                'recorded_by': actor,
                'recorded_at': stamp,
                'record_source': RECORD_SOURCE,
            })

    def get_historical_event(self, tenant_id, event_id):
        tenant_id = _clean_tenant_id(tenant_id)
        event_id = _clean_event_id(event_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE}'
                    ' WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            return None if row is None else self._event_public(row)

    def list_historical_events(self, tenant_id, *, corridor_label=None,
                               limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        corridor_key = None
        if corridor_label is not None:
            _display, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if corridor_key is not None:
            clauses.append('corridor_key=?')
            params.append(corridor_key)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY recorded_at DESC, event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            items = [self._event_public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def _load_tenant_durations(self, tenant_id, corridor_key=None):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if corridor_key is not None:
            clauses.append('corridor_key=?')
            params.append(corridor_key)
        query = (
            f'SELECT duration_hours FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY recorded_at ASC, event_id ASC')
        rows = self._db.execute(query, params).fetchall()
        return [float(row['duration_hours']) for row in rows]

    def estimate_duration_for_tenant(self, tenant_id, *, corridor_label=None):
        tenant_id = _clean_tenant_id(tenant_id)
        label = None
        corridor_key = None
        if corridor_label is not None:
            label, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        with self._lock:
            self._require_open()
            try:
                durations = self._load_tenant_durations(
                    tenant_id, corridor_key)
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            result = estimate_closure_duration(durations)
        result['tenant_id'] = tenant_id
        result['corridor_label'] = label
        result['source'] = 'tenant_scoped_pilot_closure_events'
        return result

    def estimate_breach_probability_for_tenant(self, tenant_id, *,
                                               corridor_label=None,
                                               runway_hours):
        tenant_id = _clean_tenant_id(tenant_id)
        label = None
        corridor_key = None
        if corridor_label is not None:
            label, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        with self._lock:
            self._require_open()
            try:
                durations = self._load_tenant_durations(
                    tenant_id, corridor_key)
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            result = empirical_breach_probability(durations, runway_hours)
        result['tenant_id'] = tenant_id
        result['corridor_label'] = label
        result['source'] = 'tenant_scoped_pilot_closure_events'
        return result

    def breach_probability_vs_runway_for_tenant(
            self, tenant_id, *, corridor_label=None, hours_to_reserve,
            hours_to_empty=None, reserve_hours=0.0):
        tenant_id = _clean_tenant_id(tenant_id)
        label = None
        corridor_key = None
        if corridor_label is not None:
            label, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        with self._lock:
            self._require_open()
            try:
                durations = self._load_tenant_durations(
                    tenant_id, corridor_key)
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            result = breach_probability_vs_runway(
                durations, hours_to_reserve=hours_to_reserve,
                hours_to_empty=hours_to_empty,
                reserve_hours=reserve_hours)
        result['tenant_id'] = tenant_id
        result['corridor_label'] = label
        result['source'] = 'tenant_scoped_pilot_closure_events'
        return result

    @staticmethod
    def _prediction_payload(row):
        try:
            payload = json.loads(row['payload_json'])
            flags = json.loads(row['honesty_flags_json'])
        except (TypeError, ValueError):
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable') from None
        if (not isinstance(payload, dict) or not isinstance(flags, list)
                or not isinstance(payload.get('estimate'), dict)
                or not isinstance(payload.get('breach'), dict)):
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable')
        result = {
            'prediction_id': row['prediction_id'],
            'tenant_id': row['tenant_id'],
            'corridor_label': row['corridor_label'],
            'recorded': True,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }
        result.update(payload)
        result['honesty_flags'] = flags
        result['sample_count'] = int(row['sample_count'])
        result['p50_hours'] = (
            None if row['p50_hours'] is None else float(row['p50_hours']))
        result['p80_hours'] = (
            None if row['p80_hours'] is None else float(row['p80_hours']))
        result['breach_probability_vs_runway'] = (
            None if row['breach_probability_vs_runway'] is None
            else float(row['breach_probability_vs_runway']))
        result['breach_probability_vs_reserve'] = (
            None if row['breach_probability_vs_reserve'] is None
            else float(row['breach_probability_vs_reserve']))
        result['breach_probability_vs_empty'] = (
            None if row['breach_probability_vs_empty'] is None
            else float(row['breach_probability_vs_empty']))
        result['sparse_data'] = bool(row['sparse_data'])
        return result

    def create_prediction_snapshot(self, tenant_id, *, corridor_label,
                                   hours_to_reserve=None, hours_to_empty=None,
                                   reserve_hours=0.0, runway_hours=None,
                                   actor=None, at=None, prediction_id=None,
                                   **extra):
        """Persist an immutable prediction snapshot from own-tenant events."""
        if extra:
            raise ClosurePredictorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        label, label_key = _clean_label(corridor_label, 'corridor_label')
        actor = _clean_actor(actor)
        explicit_id = (
            None if prediction_id is None
            else _clean_prediction_id(prediction_id))
        if runway_hours is not None and hours_to_reserve is not None:
            raise ClosurePredictorValidationError(
                'Provide either runway_hours or hours_to_reserve, not both')
        if runway_hours is None and hours_to_reserve is None:
            raise ClosurePredictorValidationError(
                'Provide hours_to_reserve or runway_hours')
        if runway_hours is not None:
            if hours_to_empty is not None:
                raise ClosurePredictorValidationError(
                    'hours_to_empty is only valid with hours_to_reserve')
            if _round6(_parse_runway_hours(reserve_hours, 'reserve_hours')) != 0.0:
                raise ClosurePredictorValidationError(
                    'reserve_hours is only valid with hours_to_reserve')
            runway_value = _parse_runway_hours(runway_hours, 'runway_hours')
            reserve_value = 0.0
            hours_reserve_value = None
            hours_empty_value = None
        else:
            hours_reserve_value = _parse_runway_hours(
                hours_to_reserve, 'hours_to_reserve')
            hours_empty_value = None
            if hours_to_empty is not None:
                hours_empty_value = _parse_runway_hours(
                    hours_to_empty, 'hours_to_empty')
                if hours_empty_value < hours_reserve_value:
                    raise ClosurePredictorValidationError(
                        'hours_to_empty must be greater than or equal to hours_to_reserve')
            reserve_value = _parse_runway_hours(reserve_hours, 'reserve_hours')
            runway_value = None
        moment = self._resolve_at(at)
        stamp = _iso(moment)
        with self._lock:
            self._require_open()
            try:
                durations = self._load_tenant_durations(tenant_id, label_key)
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            if not durations:
                raise ClosurePredictorValidationError(
                    'No historical event records available for this corridor')
            estimate = estimate_closure_duration(durations)
            if runway_value is not None:
                breach = empirical_breach_probability(durations, runway_value)
                prob_runway = breach['probability']
                prob_reserve = None
                prob_empty = None
            else:
                breach = breach_probability_vs_runway(
                    durations, hours_to_reserve=hours_reserve_value,
                    hours_to_empty=hours_empty_value,
                    reserve_hours=reserve_value)
                prob_runway = None
                prob_reserve = breach['breach_probability_vs_reserve']
                prob_empty = breach['breach_probability_vs_empty']
            flags = list(estimate['honesty_flags'])
            for flag in breach['honesty_flags']:
                if flag not in flags:
                    flags.append(flag)
            sparse = bool(
                estimate['sparse_data'] or breach['sparse_data'])
            payload = {
                'estimate': estimate,
                'breach': breach,
                'honesty_flags': flags,
                'sparse_data': sparse,
                'calibration_claimed': False,
                'calibrated_probability': False,
                'accuracy_claimed': False,
                'modelled_only': True,
                'synthetic_only': True,
                'record_source': RECORD_SOURCE,
                'external_calls': 0,
                'notice': PREDICTION_NOTICE,
            }
            payload_json = json.dumps(
                payload, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False, allow_nan=False)
            flags_json = json.dumps(
                flags, separators=(',', ':'), ensure_ascii=False)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {PREDICTIONS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_predictions_per_tenant:
                    self._rollback_quietly()
                    raise ClosurePredictorLimitError(
                        'Prediction limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {PREDICTIONS_TABLE}'
                        ' WHERE tenant_id=? AND prediction_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise ClosurePredictorConflictError(
                            'Prediction already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(
                        tenant_id, PREDICTION_ID_PREFIX, _PREDICTION_ID_RE,
                        PREDICTIONS_TABLE, 'prediction_id')
                self._db.execute(
                    f'INSERT INTO {PREDICTIONS_TABLE}('
                    ' tenant_id, prediction_id, corridor_label, corridor_key,'
                    ' runway_hours, hours_to_reserve, hours_to_empty,'
                    ' reserve_hours, sample_count, p50_hours, p80_hours,'
                    ' breach_probability_vs_runway,'
                    ' breach_probability_vs_reserve,'
                    ' breach_probability_vs_empty, sparse_data,'
                    ' honesty_flags_json, payload_json, created_at,'
                    ' created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, label, label_key,
                     _round6(runway_value) if runway_value is not None else None,
                     _round6(hours_reserve_value)
                     if hours_reserve_value is not None else None,
                     _round6(hours_empty_value)
                     if hours_empty_value is not None else None,
                     _round6(reserve_value), int(estimate['sample_count']),
                     estimate['p50_hours'], estimate['p80_hours'],
                     prob_runway, prob_reserve, prob_empty,
                     1 if sparse else 0, flags_json, payload_json,
                     stamp, actor))
                detail = {
                    'prediction_id': allocated_id,
                    'corridor_label': label,
                    'sample_count': int(estimate['sample_count']),
                    'p50_hours': estimate['p50_hours'],
                    'p80_hours': estimate['p80_hours'],
                    'breach_probability_vs_runway': prob_runway,
                    'breach_probability_vs_reserve': prob_reserve,
                    'breach_probability_vs_empty': prob_empty,
                    'sparse_data': sparse,
                    'honesty_flags': flags,
                }
                self._append_audit_locked(
                    tenant_id, allocated_id, 'prediction_recorded', actor,
                    stamp, detail)
                self._db.commit()
            except ClosurePredictorError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise ClosurePredictorConflictError(
                    'Prediction already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            result = {
                'prediction_id': allocated_id,
                'tenant_id': tenant_id,
                'corridor_label': label,
                'recorded': True,
                'created_at': stamp,
                'created_by': actor,
            }
            result.update(payload)
            result['sample_count'] = int(estimate['sample_count'])
            result['p50_hours'] = estimate['p50_hours']
            result['p80_hours'] = estimate['p80_hours']
            result['breach_probability_vs_runway'] = prob_runway
            result['breach_probability_vs_reserve'] = prob_reserve
            result['breach_probability_vs_empty'] = prob_empty
            return result

    def get_prediction(self, tenant_id, prediction_id):
        tenant_id = _clean_tenant_id(tenant_id)
        prediction_id = _clean_prediction_id(prediction_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {PREDICTIONS_TABLE}'
                    ' WHERE tenant_id=? AND prediction_id=?',
                    (tenant_id, prediction_id)).fetchone()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            return None if row is None else self._prediction_payload(row)

    def list_predictions(self, tenant_id, *, corridor_label=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        corridor_key = None
        if corridor_label is not None:
            _display, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if corridor_key is not None:
            clauses.append('corridor_key=?')
            params.append(corridor_key)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {PREDICTIONS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, prediction_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            items = [self._prediction_payload(row) for row in rows]
            return {'items': items, 'count': len(items)}

    @staticmethod
    def _outcome_public(row):
        return {
            'tenant_id': row['tenant_id'],
            'prediction_id': row['prediction_id'],
            'breach_basis': row['breach_basis'],
            'actual_breach': bool(row['actual_breach']),
            'actual_duration_hours': (
                None if row['actual_duration_hours'] is None
                else _round6(float(row['actual_duration_hours']))),
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
            'record_source': RECORD_SOURCE,
            'caller_supplied_only': True,
            'real_outcome_verified': False,
            'external_calls': 0,
        }

    def record_prediction_outcome(self, tenant_id, prediction_id, *,
                                  actual_breach, actual_duration_hours=None,
                                  breach_basis=None, actor=None, at=None,
                                  **extra):
        """Append one actual outcome for an own-tenant prediction snapshot."""
        if extra:
            raise ClosurePredictorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        prediction_id = _clean_prediction_id(prediction_id)
        actual_value = _parse_actual_breach(actual_breach)
        duration_value = None
        if actual_duration_hours is not None:
            duration_value = _parse_duration_value(actual_duration_hours)
        if breach_basis is not None:
            if (not isinstance(breach_basis, str)
                    or breach_basis not in BREACH_BASES):
                raise ClosurePredictorValidationError(
                    'breach_basis must be one of: ' + ', '.join(BREACH_BASES))
        actor = _clean_actor(actor)
        moment = self._resolve_at(at)
        stamp = _iso(moment)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                prediction_row = self._db.execute(
                    f'SELECT * FROM {PREDICTIONS_TABLE}'
                    ' WHERE tenant_id=? AND prediction_id=?',
                    (tenant_id, prediction_id)).fetchone()
                if prediction_row is None:
                    self._rollback_quietly()
                    raise ClosurePredictorNotFoundError(
                        'Prediction not found')
                existing = self._db.execute(
                    f'SELECT 1 FROM {OUTCOMES_TABLE}'
                    ' WHERE tenant_id=? AND prediction_id=?',
                    (tenant_id, prediction_id)).fetchone()
                if existing is not None:
                    self._rollback_quietly()
                    raise ClosurePredictorConflictError(
                        'Prediction outcome already recorded')
                payload = self._prediction_payload(prediction_row)
                probability_keys = {
                    'runway': 'breach_probability_vs_runway',
                    'reserve': 'breach_probability_vs_reserve',
                    'empty': 'breach_probability_vs_empty',
                }
                available = [
                    basis for basis in ('runway', 'reserve', 'empty')
                    if payload.get(probability_keys[basis]) is not None]
                if not available:
                    self._rollback_quietly()
                    raise ClosurePredictorStorageError(
                        'Closure predictor storage unavailable')
                basis = breach_basis if breach_basis is not None else available[0]
                if basis not in available:
                    self._rollback_quietly()
                    raise ClosurePredictorValidationError(
                        'breach_basis is not available for this prediction')
                self._db.execute(
                    f'INSERT INTO {OUTCOMES_TABLE}('
                    ' tenant_id, prediction_id, breach_basis, actual_breach,'
                    ' actual_duration_hours, recorded_at, recorded_by)'
                    ' VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, prediction_id, basis, actual_value,
                     None if duration_value is None else _round6(duration_value),
                     stamp, actor))
                detail = {
                    'prediction_id': prediction_id,
                    'breach_basis': basis,
                    'actual_breach': bool(actual_value),
                    'actual_duration_hours': (
                        None if duration_value is None
                        else _round6(duration_value)),
                }
                self._append_audit_locked(
                    tenant_id, prediction_id, 'outcome_recorded', actor,
                    stamp, detail)
                self._db.commit()
            except ClosurePredictorError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise ClosurePredictorConflictError(
                    'Prediction outcome already recorded') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            return {
                'tenant_id': tenant_id,
                'prediction_id': prediction_id,
                'breach_basis': basis,
                'actual_breach': bool(actual_value),
                'actual_duration_hours': (
                    None if duration_value is None
                    else _round6(duration_value)),
                'recorded_at': stamp,
                'recorded_by': actor,
                'record_source': RECORD_SOURCE,
                'caller_supplied_only': True,
                'real_outcome_verified': False,
                'external_calls': 0,
            }

    def run_calibration(self, tenant_id, *, corridor_label=None,
                        bin_count=DEFAULT_BACKTEST_BINS):
        """Read-only calibration/backtest over own predictions + outcomes."""
        tenant_id = _clean_tenant_id(tenant_id)
        label = None
        corridor_key = None
        if corridor_label is not None:
            label, corridor_key = _clean_label(
                corridor_label, 'corridor_label')
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if corridor_key is not None:
            clauses.append('corridor_key=?')
            params.append(corridor_key)
        query = (
            f'SELECT * FROM {PREDICTIONS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, prediction_id ASC')
        with self._lock:
            self._require_open()
            try:
                prediction_rows = self._db.execute(query, params).fetchall()
                outcome_rows = self._db.execute(
                    f'SELECT * FROM {OUTCOMES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            outcomes = {
                row['prediction_id']: row for row in outcome_rows}
            probability_keys = {
                'runway': 'breach_probability_vs_runway',
                'reserve': 'breach_probability_vs_reserve',
                'empty': 'breach_probability_vs_empty',
            }
            cases = []
            for row in prediction_rows:
                outcome = outcomes.get(row['prediction_id'])
                if outcome is None:
                    continue
                payload = self._prediction_payload(row)
                basis = outcome['breach_basis']
                probability = payload.get(probability_keys[basis])
                if probability is None:
                    raise ClosurePredictorStorageError(
                        'Closure predictor storage unavailable')
                case = {
                    'case_id': row['prediction_id'],
                    'predicted_probability': probability,
                    'actual_breach': bool(outcome['actual_breach']),
                }
                actual_duration = outcome['actual_duration_hours']
                if (payload.get('p50_hours') is not None
                        and payload.get('p80_hours') is not None
                        and actual_duration is not None):
                    case['predicted_p50_hours'] = payload['p50_hours']
                    case['predicted_p80_hours'] = payload['p80_hours']
                    case['actual_duration_hours'] = float(actual_duration)
                cases.append(case)
            result = run_backtest(cases, bin_count=bin_count)
        result['tenant_id'] = tenant_id
        result['corridor_label'] = label
        result['predictions_considered'] = len(prediction_rows)
        result['outcomes_matched'] = len(cases)
        result['source'] = 'tenant_scoped_predictions_and_outcomes'
        return result

    @staticmethod
    def _audit_public(row):
        try:
            detail = json.loads(row['detail_json'])
        except (TypeError, ValueError):
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable') from None
        if not isinstance(detail, dict):
            raise ClosurePredictorStorageError(
                'Closure predictor storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'subject_id': row['subject_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
            'record_source': RECORD_SOURCE,
            'external_calls': 0,
        }

    def list_events(self, tenant_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Chronological own-tenant append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if action is not None:
            if not isinstance(action, str) or action not in AUDIT_ACTIONS:
                raise ClosurePredictorValidationError(
                    'action must be one of: ' + ', '.join(AUDIT_ACTIONS))
            clauses.append('action=?')
            params.append(action)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {AUDIT_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ClosurePredictorStorageError(
                    'Closure predictor storage unavailable') from None
            items = [self._audit_public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    list_history = list_events
    list_audit = list_events


PilotClosurePredictorRegistry = PilotClosurePredictorStore
ClosurePredictorStore = PilotClosurePredictorStore
ClosurePredictorRegistry = PilotClosurePredictorStore

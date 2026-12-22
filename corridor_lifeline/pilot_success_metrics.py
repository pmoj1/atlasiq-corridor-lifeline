"""Tenant-scoped pilot success/health metrics backend (A451, stdlib only).

Audit of existing capabilities before adding this module (2026-12-22):
- ``pilot_usage_metering.py`` (A307) stores tenant-scoped usage event/counter
  records for ``api_calls``, ``documents`` and ``exports`` and evaluates quota
  states, but has no pilot health/success metrics snapshot, input labelling,
  scoring policy or support/freshness rollup. This module imports
  ``USAGE_METRICS`` and ``period_bucket`` rather than duplicating usage
  primitives.
- ``pilot_usage_alerts.py`` (A320) plans usage-threshold warning/critical alert
  transitions in memory; it does not record acknowledgements or compute pilot
  success metrics. This module imports ``ALERT_LEVELS`` for optional alert
  record validation only.
- ``pilot_readiness_checks.py`` (A308) composes dependency/readiness checks
  and a ready/degraded/not_ready verdict for runtime readiness; it does not
  compute tenant activity/runway/alert/freshness/support metrics or persist
  snapshots.
- ``pilot_integration_health.py`` (A312) records integration endpoint checks;
  it does not compute pilot success metrics from caller-supplied records.
- ``pilot_support_tickets.py`` (A446) stores support ticket ranges, statuses,
  comments and ticket rollups; it does not compute pilot success metrics.
  This module imports its ``STATUSES`` tuple to classify open/closed tickets
  rather than duplicating the ticket status list.
- ``fuel_ingestion.runway`` is the existing deterministic runway primitive
  (A13/A14 lineage). This module imports and calls it for caller-supplied
  ``runway_checks`` readings rather than reimplementing fuel arithmetic.
- Repo-wide search found no ``pilot_success_metrics.py``,
  ``tests/test_pilot_success_metrics.py`` or existing success-metric
  snapshot/scoring module; both target paths were free on origin.

Honesty boundary (no invented benchmarks, customer claims or telemetry):
- Inputs are **caller-supplied records** passed directly to
  ``create_snapshot``; each of the five inputs must carry an explicit source
  label of ``synthetic``, ``observed`` or ``unavailable``. Missing/null input
  or an explicit ``{'source': 'unavailable', 'items': []}`` wrapper is
  labelled ``unavailable``. There is no hidden sample data, synthetic default
  metric, benchmark target, industry norm, customer expectation or SLA claim.
- ``active_days`` counts distinct UTC calendar days from caller-supplied dates/
  timestamps within the caller-supplied inclusive reporting window via the
  imported ``pilot_usage_metering.period_bucket``.
- ``runway_checks`` counts caller-supplied readings evaluated with the
  imported ``fuel_ingestion.runway`` primitive; ``detail`` records only
  known/unknown counts (never raw reading values or secrets). Unknown readings
  are counted as unknown, never invented.
- ``alerts_acknowledged`` counts caller-supplied alert records whose strict
  boolean ``acknowledged`` is true; optional ``metric``/``level`` fields are
  validated against imported usage alert constants, and optional
  ``acknowledged_at`` must be timezone-aware. No alert is sent or delivered.
- ``data_freshness`` is the deterministic age in seconds (rounded to 3 decimal
  places) between the snapshot's resolved injected/aware-UTC ``at`` instant and
  the newest caller-supplied ``observed_at`` timestamp; a future
  ``observed_at`` is rejected rather than clamped. Lower age means fresher; no
  freshness threshold is invented here.
- ``support_tickets`` counts caller-supplied ticket statuses in the imported
  support-ticket registry status set: ``resolved``/``closed`` are counted as
  ``closed_count``; ``open``/``triaged``/``in_progress``/``waiting`` are
  counted as ``open_count``. The component numeric ``value`` is ``open_count``
  and ``detail`` carries ``open_count``, ``closed_count`` and ``total_count``.
- Deterministic scoring happens **only** from a caller-supplied ``policy``
  mapping (component -> weight/target/direction). With no policy, ``score`` is
  ``None`` and ``score_status`` is ``unavailable`` (no invented benchmark).
  Each scored component is normalized to a 0..1 ratio against the caller's
  target (higher_better: value/target capped at 1; lower_better: target/value
  capped at 1, target 0 -> ratio 1 only when value <= 0), rounded to 6 decimal
  places; the overall score is ``round(100 * weighted_ratio_sum /
  weight_sum, 2)`` using only scored components. Every component is either in
  ``score_components`` or in ``unscored_components`` with reason
  ``input_unavailable`` or ``policy_missing``. Scores are descriptive of the
  caller's explicit policy and inputs only; they are not a guarantee, rating,
  benchmark comparison, customer outcome or compliance finding.
- Every snapshot carries explicit metadata: components/input_labels for all
  five inputs, ``record_source='caller_supplied_records'``,
  ``caller_supplied_only=True``, ``no_invented_benchmarks=True``,
  ``customer_claims_made=False``, ``external_calls=0`` and a fixed notice.
- No frontend/UI, server, OpenAPI, CLI, network, provider, email, deployment,
  secret, spending, signup or package-install action exists in this module.
  **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``COMPONENT_NAMES``/``METRIC_NAMES``, ``INPUT_LABELS``,
  ``SCORE_DIRECTIONS``, ``SCORE_STATUSES``, ``INPUT_COVERAGES``,
  ``SNAPSHOTS_TABLE='pilot_success_metrics_snapshots'``,
  ``EVENTS_TABLE='pilot_success_metrics_events'``,
  ``SNAPSHOT_ID_PREFIX='psm_'``, ``SNAPSHOT_ID_PATTERN=r'^psm_[0-9a-f]{24}$'``,
  ``EVENT_ACTIONS=('snapshot_created',)``, open/closed ticket status tuples
  derived from the imported support-ticket registry statuses, caps
  (1000 default / 5000 hard snapshots per tenant, 5000 records per component,
  3660-day window, weight <=1000, list bounds), ``REDACTED='[REDACTED]'`` and
  ``SUCCESS_METRICS_NOTICE``.
- ``PilotSuccessMetricsRegistry(path, *, now=None, id_generator=None,
  max_snapshots_per_tenant=1000)`` (aliases ``SuccessMetricsRegistry``,
  ``PilotSuccessMetricsStore``, ``SuccessMetricsStore``) persists immutable
  snapshots and append-only events in private SQLite tables via
  ``prepare_private_sqlite`` (0600 file/0700 directory; ``:memory:``; context
  manager/idempotent close; invalid/empty/directory/symlink paths rejected
  before touching parents; closed stores refuse work). Callers may pass a
  private ``pilot.sqlite3`` path for future coordinated wiring so backup
  snapshots include both tables without another DB file.
- ``create_snapshot(tenant_id, *, records, window_start, window_end,
  policy=None, actor=None, at=None, snapshot_id=None, **extra)`` rejects extra
  fields fixed ``'Unsupported fields are not accepted'``, validates strict
  inclusive calendar dates (start <= end, max span 3660 days), tenant/actor/
  IDs, record wrappers/labels/items and optional policy before writing;
  resolves one aware UTC instant from the injected clock or explicit aware
  ``at``; creates an immutable snapshot (``psm_<24 lowercase hex>`` generated
  or validated explicit id; per-tenant cap; same-tenant duplicate conflict,
  same id allowed independently across tenants) and one ``snapshot_created``
  event atomically; failures write neither snapshot nor event. Public snapshot
  contains ``snapshot_id``, ``tenant_id``, ``window_start``, ``window_end``,
  ``evaluated_at``, ``created_at``, ``created_by``, ``components``,
  ``input_labels``, ``input_coverage``, ``score``, ``score_status``,
  ``score_basis``, ``policy``, ``score_components``, ``unscored_components``,
  honesty fields and fixed ``notice``.
- ``get_snapshot(tenant_id, snapshot_id)`` returns own-tenant snapshot or None
  for missing/foreign ids; ``list_snapshots(tenant_id, *, window_start=None,
  window_end=None, score_status=None, input_coverage=None,
  limit=200, offset=0)`` returns ``{'items','count'}`` ordered
  ``created_at DESC, snapshot_id ASC`` with strict filters/pagination;
  ``latest_snapshot(tenant_id)`` returns the newest own snapshot or None;
  ``list_events(tenant_id, *, snapshot_id=None, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``) returns
  chronological own-tenant append-only event rows with fixed keys
  ``event_id/tenant_id/snapshot_id/action/actor/at/detail``.
- Strict tenant isolation applies to reads, writes, list filters and events.
  All validation/conflict/limit/storage/clock/id-generator errors are fixed
  secret-free subclasses with ``status``/``code`` attributes and never echo raw
  inputs, record values, secrets, PII or paths. No delete/update API exists;
  SQLite triggers reject DELETE/UPDATE on snapshots and events.
"""
from __future__ import annotations

from datetime import date as Date, datetime, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .fuel_ingestion import runway as compute_runway
from .pilot_support_tickets import STATUSES as SUPPORT_TICKET_STATUSES
from .pilot_usage_alerts import ALERT_LEVELS
from .pilot_usage_metering import USAGE_METRICS, period_bucket
from .tenant_auth import prepare_private_sqlite

COMPONENT_NAMES = (
    'active_days', 'runway_checks', 'alerts_acknowledged',
    'data_freshness', 'support_tickets',
)
METRIC_NAMES = COMPONENT_NAMES
INPUT_LABELS = ('synthetic', 'observed', 'unavailable')
SCORE_DIRECTIONS = ('higher_better', 'lower_better')
SCORE_STATUSES = ('complete', 'partial', 'unavailable')
INPUT_COVERAGES = ('complete', 'partial', 'unavailable')
SNAPSHOTS_TABLE = 'pilot_success_metrics_snapshots'
EVENTS_TABLE = 'pilot_success_metrics_events'
SNAPSHOT_ID_PREFIX = 'psm_'
SNAPSHOT_ID_PATTERN = r'^psm_[0-9a-f]{24}$'
EVENT_ACTIONS = ('snapshot_created',)
TICKET_CLOSED_STATUSES = ('resolved', 'closed')
TICKET_OPEN_STATUSES = tuple(
    status for status in SUPPORT_TICKET_STATUSES
    if status not in TICKET_CLOSED_STATUSES
)
DEFAULT_MAX_SNAPSHOTS_PER_TENANT = 1000
HARD_MAX_SNAPSHOTS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
MAX_RECORDS_PER_COMPONENT = 5000
MAX_WINDOW_DAYS = 3660
MAX_POLICY_WEIGHT = 1000
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
SUCCESS_METRICS_NOTICE = (
    'Caller-supplied synthetic/observed/unavailable pilot health inputs only; '
    'deterministic scoring uses only a caller-supplied policy and makes no '
    'benchmark, customer, outcome, safety or compliance claim.'
)

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SNAPSHOT_ID_RE = re.compile(SNAPSHOT_ID_PATTERN)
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
_RUNWAY_READING_FIELDS = frozenset({
    'fuel_level_l', 'burn_lph', 'reserve_l', 'tank_capacity_l',
    'measured_at', 'next_delivery_at', 'next_delivery_l',
    'delivery_confirmed',
})
_ALERT_FIELDS = frozenset({
    'acknowledged', 'acknowledged_at', 'metric', 'level',
})

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SNAPSHOTS_TABLE} (
    tenant_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    score REAL CHECK(score IS NULL OR (score >= 0.0 AND score <= 100.0)),
    score_status TEXT NOT NULL CHECK(
        score_status IN ('complete','partial','unavailable')),
    input_coverage TEXT NOT NULL CHECK(
        input_coverage IN ('complete','partial','unavailable')),
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_success_metrics_tenant_created
    ON {SNAPSHOTS_TABLE}(tenant_id, created_at DESC, snapshot_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_success_metrics_tenant_filters
    ON {SNAPSHOTS_TABLE}(
        tenant_id, window_start, window_end, score_status, input_coverage);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('snapshot_created')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_success_metrics_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_success_metrics_snapshots_no_delete
    BEFORE DELETE ON {SNAPSHOTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot success metrics snapshots are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_success_metrics_snapshots_immutable
    BEFORE UPDATE ON {SNAPSHOTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot success metrics snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_success_metrics_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot success metrics events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_success_metrics_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot success metrics events are append-only'); END;
"""


class SuccessMetricsError(ValueError):
    """Fixed, secret-free success metrics error base."""

    status = 400
    code = 'success_metrics_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SuccessMetricsValidationError(SuccessMetricsError):
    status = 422
    code = 'success_metrics_validation_error'


class SuccessMetricsNotFoundError(SuccessMetricsError):
    status = 404
    code = 'success_metrics_not_found'


class SuccessMetricsConflictError(SuccessMetricsError):
    status = 409
    code = 'success_metrics_conflict'


class SuccessMetricsLimitError(SuccessMetricsError):
    status = 409
    code = 'success_metrics_limit'


class SuccessMetricsStorageError(SuccessMetricsError):
    status = 503
    code = 'success_metrics_storage_unavailable'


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


def _is_finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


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
        or not _valid_utf8(tenant_id)
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise SuccessMetricsValidationError(
            'A valid tenant_id is required')
    return tenant_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SuccessMetricsValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SuccessMetricsValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SuccessMetricsValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _clean_snapshot_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _SNAPSHOT_ID_RE.fullmatch(value) is None
    ):
        raise SuccessMetricsValidationError('snapshot_id is invalid')
    return value


def _clean_date(value, field):
    message = f'{field} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise SuccessMetricsValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise SuccessMetricsValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise SuccessMetricsValidationError(message) from None


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SuccessMetricsValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SuccessMetricsValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_score_status_filter(value):
    if not isinstance(value, str) or value not in SCORE_STATUSES:
        raise SuccessMetricsValidationError(
            'score_status must be one of: ' + ', '.join(SCORE_STATUSES))
    return value


def _clean_input_coverage_filter(value):
    if not isinstance(value, str) or value not in INPUT_COVERAGES:
        raise SuccessMetricsValidationError(
            'input_coverage must be one of: ' + ', '.join(INPUT_COVERAGES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise SuccessMetricsValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, field='at'):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise SuccessMetricsValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise SuccessMetricsValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SuccessMetricsValidationError(message) from None
        if not math.isfinite(number):
            raise SuccessMetricsValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SuccessMetricsValidationError(message) from None
    else:
        raise SuccessMetricsValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SuccessMetricsValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SuccessMetricsValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(
        timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _empty_component():
    return {
        'label': 'unavailable', 'available': False, 'value': None,
        'detail': {},
    }


def _coerce_active_day(value):
    message = 'active_days item is invalid'
    if isinstance(value, datetime):
        instant = _coerce_instant(value, 'active_days item')
        try:
            return Date.fromisoformat(period_bucket(instant, 'day')['key'])
        except (ValueError, TypeError, OverflowError):
            raise SuccessMetricsValidationError(message) from None
    if isinstance(value, Date):
        return value
    if isinstance(value, str):
        if _DATE_RE.fullmatch(value):
            try:
                return Date.fromisoformat(value)
            except (TypeError, ValueError, OverflowError):
                raise SuccessMetricsValidationError(message) from None
        instant = _coerce_instant(value, 'active_days item')
        try:
            return Date.fromisoformat(period_bucket(instant, 'day')['key'])
        except (ValueError, TypeError, OverflowError):
            raise SuccessMetricsValidationError(message) from None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        instant = _coerce_instant(value, 'active_days item')
        try:
            return Date.fromisoformat(period_bucket(instant, 'day')['key'])
        except (ValueError, TypeError, OverflowError):
            raise SuccessMetricsValidationError(message) from None
    raise SuccessMetricsValidationError(message)


def _clean_policy(policy):
    if policy is None:
        return None
    if not isinstance(policy, dict) or not policy:
        raise SuccessMetricsValidationError(
            'policy must be a non-empty mapping or None')
    if set(policy) - set(COMPONENT_NAMES):
        raise SuccessMetricsValidationError(
            'Unsupported policy components are not accepted')
    cleaned = {}
    for name in COMPONENT_NAMES:
        if name not in policy:
            continue
        rule = policy[name]
        if not isinstance(rule, dict) or set(rule) != {
                'weight', 'target', 'direction'}:
            raise SuccessMetricsValidationError(
                'Each policy component must include only weight, target '
                'and direction')
        weight = rule['weight']
        target = rule['target']
        direction = rule['direction']
        if (
            not _is_finite_number(weight)
            or weight <= 0
            or weight > MAX_POLICY_WEIGHT
        ):
            raise SuccessMetricsValidationError(
                'policy weight must be a positive finite number up to '
                f'{MAX_POLICY_WEIGHT}')
        if not _is_finite_number(target) or target < 0:
            raise SuccessMetricsValidationError(
                'policy target must be a non-negative finite number')
        if not isinstance(direction, str) or direction not in SCORE_DIRECTIONS:
            raise SuccessMetricsValidationError(
                'policy direction must be higher_better or lower_better')
        if direction == 'higher_better' and target <= 0:
            raise SuccessMetricsValidationError(
                'policy target must be positive for higher_better')
        cleaned[name] = {
            'weight': weight, 'target': target, 'direction': direction,
        }
    return cleaned


def _evaluate_component(name, raw, window_start, window_end, moment):
    if raw is None:
        return _empty_component()
    if not isinstance(raw, dict):
        raise SuccessMetricsValidationError(
            'Component input must be a mapping with source and items')
    if set(raw) != {'source', 'items'}:
        raise SuccessMetricsValidationError(
            'Component input must include only source and items')
    source = raw['source']
    items = raw['items']
    if not isinstance(source, str) or source not in INPUT_LABELS:
        raise SuccessMetricsValidationError(
            'Component source must be synthetic, observed or unavailable')
    if not isinstance(items, list):
        raise SuccessMetricsValidationError(
            'Component items must be a list')
    if source == 'unavailable':
        if items:
            raise SuccessMetricsValidationError(
                'Unavailable component items must be empty')
        return _empty_component()
    if not items or len(items) > MAX_RECORDS_PER_COMPONENT:
        raise SuccessMetricsValidationError(
            'Synthetic or observed component items must contain between 1 '
            f'and {MAX_RECORDS_PER_COMPONENT} records')

    if name == 'active_days':
        days = set()
        for item in items:
            day = _coerce_active_day(item)
            if day < window_start or day > window_end:
                raise SuccessMetricsValidationError(
                    'active_days dates must be within the reporting window')
            days.add(day.isoformat())
        return {
            'label': source, 'available': True, 'value': len(days),
            'detail': {'record_count': len(items)},
        }

    if name == 'runway_checks':
        known = 0
        unknown = 0
        for item in items:
            if not isinstance(item, dict):
                raise SuccessMetricsValidationError(
                    'runway_checks items must be readings')
            if set(item) - _RUNWAY_READING_FIELDS:
                raise SuccessMetricsValidationError(
                    'Unsupported runway_checks fields are not accepted')
            try:
                result = compute_runway(item)
            except Exception:
                result = {}
            hours = result.get('hours_to_reserve') if isinstance(
                result, dict) else None
            if (
                isinstance(result, dict)
                and not result.get('unknown')
                and _is_finite_number(hours)
            ):
                known += 1
            else:
                unknown += 1
        return {
            'label': source, 'available': True, 'value': len(items),
            'detail': {
                'known_checks': known, 'unknown_checks': unknown,
            },
        }

    if name == 'alerts_acknowledged':
        acknowledged = 0
        for item in items:
            if not isinstance(item, dict):
                raise SuccessMetricsValidationError(
                    'alerts_acknowledged items must be alert records')
            if set(item) - _ALERT_FIELDS:
                raise SuccessMetricsValidationError(
                    'Unsupported alerts_acknowledged fields are not accepted')
            if (
                'acknowledged' not in item
                or type(item['acknowledged']) is not bool
            ):
                raise SuccessMetricsValidationError(
                    'acknowledged must be a boolean')
            acknowledged_at = item.get('acknowledged_at')
            if acknowledged_at is not None:
                _coerce_instant(acknowledged_at, 'acknowledged_at')
                if item['acknowledged'] is not True:
                    raise SuccessMetricsValidationError(
                        'acknowledged_at requires acknowledged=true')
            metric = item.get('metric')
            if metric is not None and (
                not isinstance(metric, str) or metric not in USAGE_METRICS
            ):
                raise SuccessMetricsValidationError(
                    'Invalid usage alert metric')
            level = item.get('level')
            if level is not None and (
                not isinstance(level, str) or level not in ALERT_LEVELS
            ):
                raise SuccessMetricsValidationError(
                    'Invalid usage alert level')
            if item['acknowledged']:
                acknowledged += 1
        return {
            'label': source, 'available': True, 'value': acknowledged,
            'detail': {
                'total_alerts': len(items),
                'unacknowledged_count': len(items) - acknowledged,
            },
        }

    if name == 'data_freshness':
        latest = None
        for item in items:
            if not isinstance(item, dict):
                raise SuccessMetricsValidationError(
                    'data_freshness items must be observations')
            if set(item) != {'observed_at'}:
                raise SuccessMetricsValidationError(
                    'data_freshness items must include only observed_at')
            observed = _coerce_instant(item['observed_at'], 'observed_at')
            if observed > moment:
                raise SuccessMetricsValidationError(
                    'data_freshness observed_at must not be after evaluated '
                    'time')
            if latest is None or observed > latest:
                latest = observed
        age_seconds = round((moment - latest).total_seconds(), 3)
        return {
            'label': source, 'available': True, 'value': age_seconds,
            'detail': {
                'latest_observed_at': _iso(latest),
                'observation_count': len(items),
            },
        }

    if name == 'support_tickets':
        open_count = 0
        closed_count = 0
        for item in items:
            if not isinstance(item, dict):
                raise SuccessMetricsValidationError(
                    'support_tickets items must be ticket records')
            if set(item) != {'status'}:
                raise SuccessMetricsValidationError(
                    'support_tickets items must include only status')
            status = item['status']
            if (
                not isinstance(status, str)
                or status not in SUPPORT_TICKET_STATUSES
            ):
                raise SuccessMetricsValidationError(
                    'support_tickets status is invalid')
            if status in TICKET_CLOSED_STATUSES:
                closed_count += 1
            else:
                open_count += 1
        return {
            'label': source, 'available': True, 'value': open_count,
            'detail': {
                'open_count': open_count,
                'closed_count': closed_count,
                'total_count': len(items),
            },
        }

    raise SuccessMetricsValidationError('Unsupported record component')


def _score_components(components, policy):
    scored = []
    unscored = {}
    total_weight = 0
    weighted_sum = 0.0
    for name in COMPONENT_NAMES:
        component = components[name]
        if not component['available']:
            unscored[name] = 'input_unavailable'
            continue
        if policy is None or name not in policy:
            unscored[name] = 'policy_missing'
            continue
        rule = policy[name]
        value = component['value']
        target = rule['target']
        direction = rule['direction']
        if direction == 'higher_better':
            if value >= target:
                raw_ratio = 1.0
            elif value <= 0:
                raw_ratio = 0.0
            else:
                raw_ratio = value / target
        else:
            if value <= target:
                raw_ratio = 1.0
            elif target == 0:
                raw_ratio = 0.0
            else:
                raw_ratio = target / value
        raw_ratio = max(0.0, min(1.0, float(raw_ratio)))
        ratio = round(raw_ratio, 6)
        contribution = round(rule['weight'] * ratio, 6)
        scored.append({
            'component': name,
            'label': component['label'],
            'value': value,
            'weight': rule['weight'],
            'target': target,
            'direction': direction,
            'ratio': ratio,
            'contribution': contribution,
        })
        total_weight += rule['weight']
        weighted_sum += rule['weight'] * ratio
    if scored and total_weight > 0:
        score = round(100.0 * weighted_sum / total_weight, 2)
        status = (
            'complete' if len(scored) == len(COMPONENT_NAMES) else 'partial')
    else:
        score = None
        status = 'unavailable'
    return {
        'score': score,
        'status': status,
        'components': scored,
        'unscored': unscored,
        'basis': 'caller_supplied_policy' if policy is not None else 'none',
    }


def _evaluate_metrics(records, window_start, window_end, policy, moment):
    if not isinstance(records, dict):
        raise SuccessMetricsValidationError(
            'records must be a mapping of component inputs')
    if set(records) - set(COMPONENT_NAMES):
        raise SuccessMetricsValidationError(
            'Unsupported record components are not accepted')
    cleaned_policy = _clean_policy(policy)
    components = {
        name: _evaluate_component(
            name, records.get(name), window_start, window_end, moment)
        for name in COMPONENT_NAMES
    }
    labels = {
        name: components[name]['label'] for name in COMPONENT_NAMES
    }
    available_count = sum(
        1 for name in COMPONENT_NAMES if components[name]['available'])
    if available_count == len(COMPONENT_NAMES):
        coverage = 'complete'
    elif available_count == 0:
        coverage = 'unavailable'
    else:
        coverage = 'partial'
    scoring = _score_components(components, cleaned_policy)
    return {
        'components': components,
        'input_labels': labels,
        'input_coverage': coverage,
        'policy': cleaned_policy,
        'score': scoring['score'],
        'score_status': scoring['status'],
        'score_basis': scoring['basis'],
        'score_components': scoring['components'],
        'unscored_components': scoring['unscored'],
    }


class PilotSuccessMetricsRegistry:
    """Private SQLite-backed tenant pilot success metrics snapshots."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_snapshots_per_tenant=DEFAULT_MAX_SNAPSHOTS_PER_TENANT):
        if now is not None and not callable(now):
            raise SuccessMetricsValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SuccessMetricsValidationError(
                'id_generator must be callable')
        if (
            type(max_snapshots_per_tenant) is not int
            or not 1 <= max_snapshots_per_tenant
            <= HARD_MAX_SNAPSHOTS_PER_TENANT
        ):
            raise SuccessMetricsValidationError(
                'max_snapshots_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SNAPSHOTS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_snapshots_per_tenant = max_snapshots_per_tenant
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
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable') from None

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
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable')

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
            raise SuccessMetricsValidationError(
                'Success metrics registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Success metrics registry clock')
        except SuccessMetricsValidationError:
            raise SuccessMetricsValidationError(
                'Success metrics registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = SNAPSHOT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(SNAPSHOT_ID_PREFIX)
                except Exception:
                    raise SuccessMetricsValidationError(
                        'Success metrics id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _SNAPSHOT_ID_RE.fullmatch(candidate) is None
                ):
                    raise SuccessMetricsValidationError(
                        'Success metrics id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {SNAPSHOTS_TABLE}'
                    ' WHERE tenant_id=? AND snapshot_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise SuccessMetricsStorageError(
                    'Success metrics registry storage unavailable') from None
            if existing is None:
                return candidate
        raise SuccessMetricsStorageError(
            'Could not allocate success metrics snapshot id')

    def _fetch_locked(self, tenant_id, snapshot_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {SNAPSHOTS_TABLE}'
                ' WHERE tenant_id=? AND snapshot_id=?',
                (tenant_id, snapshot_id),
            ).fetchone()
        except sqlite3.Error:
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable') from None

    @staticmethod
    def _snapshot_record(row):
        try:
            payload = json.loads(row['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable') from None
        if not isinstance(payload, dict):
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable')
        return payload

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'snapshot_id': row['snapshot_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, snapshot_id, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,snapshot_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, snapshot_id, 'snapshot_created', actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise SuccessMetricsStorageError(
                'Success metrics registry storage unavailable') from None

    def create_snapshot(self, tenant_id, *, records, window_start,
                        window_end, policy=None, actor=None, at=None,
                        snapshot_id=None, **extra):
        if extra:
            raise SuccessMetricsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        window_start_date = _clean_date(window_start, 'window_start')
        window_end_date = _clean_date(window_end, 'window_end')
        if window_start_date > window_end_date:
            raise SuccessMetricsValidationError(
                'window_start must not be after window_end')
        if (window_end_date - window_start_date).days + 1 > MAX_WINDOW_DAYS:
            raise SuccessMetricsValidationError(
                f'window range must be at most {MAX_WINDOW_DAYS} days')
        actor = _clean_actor(actor)
        explicit_id = (
            None if snapshot_id is None
            else _clean_snapshot_id(snapshot_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            evaluated = _evaluate_metrics(
                records, window_start_date, window_end_date, policy, moment)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {SNAPSHOTS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_snapshots_per_tenant:
                    self._rollback_quietly()
                    raise SuccessMetricsLimitError(
                        'Success metrics snapshot limit reached for this '
                        'tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {SNAPSHOTS_TABLE}'
                        ' WHERE tenant_id=? AND snapshot_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise SuccessMetricsConflictError(
                            'Success metrics snapshot already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                payload = {
                    'snapshot_id': allocated_id,
                    'tenant_id': tenant_id,
                    'window_start': window_start_date.isoformat(),
                    'window_end': window_end_date.isoformat(),
                    'evaluated_at': at_iso,
                    'created_at': at_iso,
                    'created_by': actor,
                    **evaluated,
                    'record_source': 'caller_supplied_records',
                    'caller_supplied_only': True,
                    'no_invented_benchmarks': True,
                    'customer_claims_made': False,
                    'external_calls': 0,
                    'notice': SUCCESS_METRICS_NOTICE,
                }
                self._db.execute(
                    f'INSERT INTO {SNAPSHOTS_TABLE}('
                    'tenant_id,snapshot_id,window_start,window_end,'
                    ' evaluated_at,created_at,created_by,score,score_status,'
                    ' input_coverage,payload_json)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id,
                        payload['window_start'], payload['window_end'],
                        at_iso, at_iso, actor, payload['score'],
                        payload['score_status'], payload['input_coverage'],
                        _canonical_json(payload),
                    ),
                )
                event_detail = {
                    'window_start': payload['window_start'],
                    'window_end': payload['window_end'],
                    'input_coverage': payload['input_coverage'],
                    'input_labels': payload['input_labels'],
                    'score': payload['score'],
                    'score_status': payload['score_status'],
                }
                self._append_event_locked(
                    tenant_id, allocated_id, actor, at_iso, event_detail)
                self._db.commit()
            except SuccessMetricsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SuccessMetricsStorageError(
                    'Success metrics registry storage unavailable') from None
        return payload

    def get_snapshot(self, tenant_id, snapshot_id):
        tenant_id = _clean_tenant_id(tenant_id)
        snapshot_id = _clean_snapshot_id(snapshot_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, snapshot_id)
            return None if row is None else self._snapshot_record(row)

    get = get_snapshot

    def list_snapshots(self, tenant_id, *, window_start=None,
                       window_end=None, score_status=None,
                       input_coverage=None, limit=DEFAULT_LIST_LIMIT,
                       offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if window_start is not None:
            clauses.append('window_start=?')
            params.append(
                _clean_date(window_start, 'window_start').isoformat())
        if window_end is not None:
            clauses.append('window_end=?')
            params.append(
                _clean_date(window_end, 'window_end').isoformat())
        if score_status is not None:
            clauses.append('score_status=?')
            params.append(_clean_score_status_filter(score_status))
        if input_coverage is not None:
            clauses.append('input_coverage=?')
            params.append(_clean_input_coverage_filter(input_coverage))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {SNAPSHOTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, snapshot_id ASC'
            + ' LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SuccessMetricsStorageError(
                    'Success metrics registry storage unavailable') from None
            items = [self._snapshot_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def latest_snapshot(self, tenant_id):
        items = self.list_snapshots(tenant_id, limit=1)['items']
        return items[0] if items else None

    latest = latest_snapshot

    def list_events(self, tenant_id, *, snapshot_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if snapshot_id is not None:
            clauses.append('snapshot_id=?')
            params.append(_clean_snapshot_id(snapshot_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SuccessMetricsStorageError(
                    'Success metrics registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


SuccessMetricsRegistry = PilotSuccessMetricsRegistry
PilotSuccessMetricsStore = PilotSuccessMetricsRegistry
SuccessMetricsStore = PilotSuccessMetricsRegistry

__all__ = [
    'COMPONENT_NAMES', 'METRIC_NAMES', 'INPUT_LABELS', 'SCORE_DIRECTIONS',
    'SCORE_STATUSES', 'INPUT_COVERAGES', 'SNAPSHOTS_TABLE', 'EVENTS_TABLE',
    'SNAPSHOT_ID_PREFIX', 'SNAPSHOT_ID_PATTERN', 'EVENT_ACTIONS',
    'TICKET_CLOSED_STATUSES', 'TICKET_OPEN_STATUSES',
    'DEFAULT_MAX_SNAPSHOTS_PER_TENANT', 'HARD_MAX_SNAPSHOTS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH', 'MAX_ACTOR_CHARS', 'MAX_RECORDS_PER_COMPONENT',
    'MAX_WINDOW_DAYS', 'MAX_POLICY_WEIGHT', 'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT', 'MAX_LIST_OFFSET', 'ID_ALLOCATION_ATTEMPTS',
    'REDACTED', 'SUCCESS_METRICS_NOTICE', 'USAGE_METRICS', 'ALERT_LEVELS',
    'SUPPORT_TICKET_STATUSES',
    'SuccessMetricsError', 'SuccessMetricsValidationError',
    'SuccessMetricsNotFoundError', 'SuccessMetricsConflictError',
    'SuccessMetricsLimitError', 'SuccessMetricsStorageError',
    'PilotSuccessMetricsRegistry', 'SuccessMetricsRegistry',
    'PilotSuccessMetricsStore', 'SuccessMetricsStore',
]

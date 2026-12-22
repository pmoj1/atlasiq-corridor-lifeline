"""Tenant-scoped 2am decision briefs, decision lifecycle, outcomes + savings ledger (A501).

Audit of existing modules before adding this standalone backend module
(read-only; none edited):
- ``alerts.py`` only formats deterministic plain-English copy and a draft
  ``EmailMessage`` byte payload for a legacy corridor risk result; it has no
  tenant scope, P50/P80 forecast, ranked moves, latest-safe-dispatch deadline,
  approval lifecycle, storage or outcome logging, and performs no sending.
- ``pilot_report_digest.py`` plans scheduled daily/weekly report digests for
  an authenticated tenant (cadence section summaries, no sending, no state);
  it does not compose decision briefs, rank modelled moves, gate approval or
  log outcomes/savings.
- ``pilot_options.py`` computes deterministic runway options from one pilot
  fuel reading (baseline hours to reserve, bring delivery forward, emergency
  top-up, reduce burn, combined option) with explicit
  ``cost/feasibility not modelled`` notes; it has no P50/P80 forecast input,
  move cost/lead-time fields, decision record lifecycle, persistence or
  outcome/savings ledger. Future wiring may feed its ``hours_to_reserve`` /
  ``measured_at`` values into this module's caller-supplied runway input.
- ``pilot_success_metrics.py`` stores tenant-scoped caller-supplied pilot
  health snapshots with optional caller-policy scoring and append-only events;
  it has no decision brief composer, approval/execution lifecycle, predicted
  vs actual outcome record or modelled/measured savings ledger.
- ``feedback_loop.py`` stores tenant-scoped customer feedback items and
  status transitions (``new -> triaged -> actioned -> closed``) plus summary
  counts; it has no decision/outcome/savings capability.

This module therefore adds ONE new standalone stdlib-only backend module and
its synthetic tests. It is NOT wired into ``mining_server.py``, the CLI,
OpenAPI, diagnostics, backup or notification code. No sending, email, network,
provider, deployment or external call exists here.

Public contract:
- ``compose_decision_brief(tenant_id, *, signal, forecast, runway, moves,
  at=None, brief_id=None)`` is a pure deterministic composer returning:
  * ``signal`` (code/label/site_id/observed_at/severity/source label);
  * ``forecast`` (caller-supplied modelled ``p50_hours`` <= ``p80_hours``,
    never claimed as a validated prediction);
  * ``runway`` (``measured_at``, ``hours_to_reserve``, computed
    ``runway_breach_at``, safety buffer and deterministic comparison to
    P50/P80 as ``within_p50`` / ``between_p50_and_p80`` / ``after_p80``);
  * ``ranked_moves`` (deterministic rank by modelled hours gained desc, then
    modelled cost asc, then modelled lead time asc, then code asc; every
    move marks cost/lead-time/hours as ``modelled`` and carries its own
    lead-time-adjusted ``latest_safe_dispatch_at``);
  * ``latest_safe_dispatch`` (runway breach minus caller-supplied safety
    buffer, with ``passed`` flag relative to the brief instant);
  * ``approval_required: True`` with explicit pending human-approval metadata;
  * canonical ``brief_sha256``, honesty flags and ``no_sending: True``.
  All numbers are caller-supplied synthetic/modelled inputs and arithmetic
  only; no supplier, price, lead-time, savings, customer, licence or
  prediction claim is invented.
- ``PilotDecisionBriefsRegistry(path, *, now=None, id_generator=None,
  max_decisions_per_tenant=1000)`` (aliases ``DecisionBriefsRegistry``,
  ``PilotDecisionBriefsStore``, ``DecisionBriefsStore``) persists decisions,
  outcomes, savings ledger rows and audit events in private SQLite tables via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close). A caller may pass the existing private
  ``pilot.sqlite3`` path in future wiring so existing backup snapshots cover
  the new tables without another database file.
- Decision lifecycle: ``proposed`` -> ``approved`` or ``rejected``;
  ``approved`` -> ``executed``; ``rejected`` and ``executed`` are terminal.
  ``approve_decision`` / ``reject_decision`` / ``execute_decision`` require
  an explicit actor and monotonic aware UTC timestamp, append one audit event
  atomically and never execute or send anything externally.
- ``log_outcome`` is allowed once for an ``executed`` own-tenant decision. It
  stores ``predicted`` (labelled ``modelled``) and ``actual`` (labelled
  ``measured``) values, their computed delta, and optional caller-supplied
  savings rows in the append-only ledger under strictly separate
  ``modelled`` and ``measured`` bases. ``savings_summary`` returns separate
  per-basis/per-unit totals and never a combined total.
- Strict tenant isolation: every read/write/transition/outcome/ledger/event
  query filters by ``tenant_id``; foreign/missing decisions return None on
  reads and fixed not-found errors on writes; same IDs may exist independently
  across tenants; validation/state/conflict/storage errors are fixed,
  secret-free subclasses with ``status``/``code`` attributes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

BRIEF_FORMAT = 'atlasiq-pilot-decision-brief'
BRIEF_VERSION = 1
DECISION_STATUSES = ('proposed', 'approved', 'rejected', 'executed')
SAVINGS_BASES = ('modelled', 'measured')
SEVERITIES = ('low', 'medium', 'high', 'critical')
SIGNAL_SOURCES = ('synthetic', 'modelled', 'observed')
EVENT_ACTIONS = (
    'decision_proposed',
    'decision_approved',
    'decision_rejected',
    'decision_executed',
    'outcome_logged',
)

DECISIONS_TABLE = 'pilot_decision_briefs'
OUTCOMES_TABLE = 'pilot_decision_outcomes'
LEDGER_TABLE = 'pilot_decision_savings_ledger'
EVENTS_TABLE = 'pilot_decision_events'

DECISION_ID_PREFIX = 'dec_'
OUTCOME_ID_PREFIX = 'out_'
LEDGER_ID_PREFIX = 'sl_'
DECISION_ID_PATTERN = r'^dec_[0-9a-f]{24}$'
OUTCOME_ID_PATTERN = r'^out_[0-9a-f]{24}$'

DEFAULT_MAX_DECISIONS_PER_TENANT = 1000
HARD_MAX_DECISIONS_PER_TENANT = 5000
MAX_MOVES = 64
MAX_LABEL_CHARS = 160
MAX_ID_CHARS = 128
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
MAX_MODEL_CHARS = 64
MAX_UNIT_CHARS = 64
MAX_HOURS = 87600.0
MAX_AMOUNT = 1e15
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

BRIEF_NOTICE = (
    'Decision support only: signal, P50/P80, runway arithmetic, ranked moves '
    'cost/lead-time and latest safe dispatch are caller-supplied synthetic or '
    'modelled inputs; no validated prediction, supplier confirmation, '
    'operational instruction, sending or external action is made.'
)
DECISION_NOTICE = (
    'Tenant-scoped decision record; lifecycle transitions record human '
    'approval/rejection/execution status only. Nothing was executed, sent or '
    'called externally.'
)
OUTCOME_NOTICE = (
    'Caller-supplied predicted (modelled) vs actual (measured) values; actual '
    'measurement is not independently verified and modelled and measured '
    'values are kept strictly separate.'
)
LEDGER_NOTICE = (
    'Caller-supplied synthetic savings entry; modelled and measured bases are '
    'kept strictly separate and are never summed together.'
)
LEDGER_SUMMARY_NOTICE = (
    'Savings totals are grouped strictly by basis (modelled or measured) and '
    'unit; no combined modelled+measured total is produced.'
)

_DATE_TOKEN = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_UNIT_TOKEN = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_SITE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_DECISION_ID_RE = re.compile(DECISION_ID_PATTERN)
_OUTCOME_ID_RE = re.compile(OUTCOME_ID_PATTERN)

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
CREATE TABLE IF NOT EXISTS {DECISIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(
        status IN ('proposed','approved','rejected','executed')),
    site_id TEXT NOT NULL,
    signal_code TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    rejected_at TEXT,
    rejected_by TEXT,
    executed_at TEXT,
    executed_by TEXT,
    outcome_logged INTEGER NOT NULL DEFAULT 0 CHECK(
        outcome_logged IN (0,1)),
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, decision_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_decision_briefs_tenant_created
    ON {DECISIONS_TABLE}(tenant_id, created_at DESC, decision_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_decision_briefs_tenant_filters
    ON {DECISIONS_TABLE}(tenant_id, status, site_id, signal_code);
CREATE TABLE IF NOT EXISTS {OUTCOMES_TABLE} (
    tenant_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    outcome_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, decision_id),
    UNIQUE(tenant_id, outcome_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_decision_outcomes_tenant
    ON {OUTCOMES_TABLE}(tenant_id, recorded_at DESC, decision_id ASC);
CREATE TABLE IF NOT EXISTS {LEDGER_TABLE} (
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    outcome_id TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(basis IN ('modelled','measured')),
    amount REAL NOT NULL,
    unit_label TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, entry_id),
    UNIQUE(tenant_id, decision_id, basis)
);
CREATE INDEX IF NOT EXISTS idx_pilot_decision_savings_ledger_tenant
    ON {LEDGER_TABLE}(tenant_id, basis, recorded_at DESC, entry_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'decision_proposed','decision_approved','decision_rejected',
        'decision_executed','outcome_logged')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_decision_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_no_delete
    BEFORE DELETE ON {DECISIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision briefs are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_immutable
    BEFORE UPDATE ON {DECISIONS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.decision_id IS NOT OLD.decision_id
      OR NEW.site_id IS NOT OLD.site_id
      OR NEW.signal_code IS NOT OLD.signal_code
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.payload_json IS NOT OLD.payload_json
    BEGIN SELECT RAISE(ABORT, 'pilot decision brief identity and payload are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_legal_status
    BEFORE UPDATE ON {DECISIONS_TABLE}
    WHEN NOT (
        (OLD.status='proposed' AND NEW.status IN ('proposed','approved','rejected'))
        OR (OLD.status='approved' AND NEW.status IN ('approved','executed'))
        OR (OLD.status IN ('rejected','executed') AND NEW.status = OLD.status)
    )
    BEGIN SELECT RAISE(ABORT, 'illegal pilot decision status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_outcome_flag
    BEFORE UPDATE ON {DECISIONS_TABLE}
    WHEN NEW.outcome_logged < OLD.outcome_logged
      OR (NEW.outcome_logged = 1 AND NEW.status != 'executed')
    BEGIN SELECT RAISE(ABORT, 'pilot decision outcome flag is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_timestamps_stable
    BEFORE UPDATE ON {DECISIONS_TABLE}
    WHEN (OLD.approved_at IS NOT NULL AND NEW.approved_at IS NOT OLD.approved_at)
      OR (OLD.approved_by IS NOT NULL AND NEW.approved_by IS NOT OLD.approved_by)
      OR (OLD.rejected_at IS NOT NULL AND NEW.rejected_at IS NOT OLD.rejected_at)
      OR (OLD.rejected_by IS NOT NULL AND NEW.rejected_by IS NOT OLD.rejected_by)
      OR (OLD.executed_at IS NOT NULL AND NEW.executed_at IS NOT OLD.executed_at)
      OR (OLD.executed_by IS NOT NULL AND NEW.executed_by IS NOT OLD.executed_by)
    BEGIN SELECT RAISE(ABORT, 'pilot decision lifecycle timestamps are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_briefs_status_fields
    BEFORE UPDATE ON {DECISIONS_TABLE}
    WHEN NOT (
        (NEW.status='proposed' AND NEW.approved_at IS NULL
            AND NEW.rejected_at IS NULL AND NEW.executed_at IS NULL)
        OR (NEW.status='approved' AND NEW.approved_at IS NOT NULL
            AND NEW.approved_by IS NOT NULL AND NEW.rejected_at IS NULL
            AND NEW.executed_at IS NULL)
        OR (NEW.status='rejected' AND NEW.rejected_at IS NOT NULL
            AND NEW.rejected_by IS NOT NULL AND NEW.approved_at IS NULL
            AND NEW.executed_at IS NULL)
        OR (NEW.status='executed' AND NEW.approved_at IS NOT NULL
            AND NEW.approved_by IS NOT NULL AND NEW.executed_at IS NOT NULL
            AND NEW.executed_by IS NOT NULL AND NEW.rejected_at IS NULL)
    )
    BEGIN SELECT RAISE(ABORT, 'pilot decision status fields are inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_outcomes_no_delete
    BEFORE DELETE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision outcomes are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_outcomes_immutable
    BEFORE UPDATE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision outcomes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_savings_no_delete
    BEFORE DELETE ON {LEDGER_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision savings ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_savings_no_update
    BEFORE UPDATE ON {LEDGER_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision savings ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_decision_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot decision events are append-only'); END;
"""


class DecisionBriefsError(ValueError):
    """Fixed, secret-free decision briefs error base."""

    status = 400
    code = 'decision_briefs_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DecisionBriefsValidationError(DecisionBriefsError):
    status = 422
    code = 'decision_briefs_validation_error'


class DecisionBriefsNotFoundError(DecisionBriefsError):
    status = 404
    code = 'decision_briefs_not_found'


class DecisionBriefsConflictError(DecisionBriefsError):
    status = 409
    code = 'decision_briefs_conflict'


class DecisionBriefsStateError(DecisionBriefsError):
    status = 409
    code = 'decision_briefs_state_conflict'


class DecisionBriefsLimitError(DecisionBriefsError):
    status = 409
    code = 'decision_briefs_limit'


class DecisionBriefsStorageError(DecisionBriefsError):
    status = 503
    code = 'decision_briefs_storage_unavailable'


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
        raise DecisionBriefsValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor) or _has_control(actor):
        raise DecisionBriefsValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DecisionBriefsValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _require_actor(actor):
    if actor is None:
        raise DecisionBriefsValidationError('actor is required')
    return _clean_actor(actor)


def _clean_label(value, field):
    if not isinstance(value, str) or not _valid_utf8(value):
        raise DecisionBriefsValidationError(f'{field} is invalid')
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_LABEL_CHARS
        or _has_control(cleaned)
        or _contains_secret(cleaned)
        or _contains_pii(cleaned)
    ):
        raise DecisionBriefsValidationError(f'{field} is invalid')
    return cleaned


def _clean_site_id(value, field='signal.site_id'):
    if (
        not isinstance(value, str)
        or not _valid_utf8(value)
        or len(value) > MAX_ID_CHARS
        or _SITE_ID_RE.fullmatch(value) is None
        or _contains_secret(value)
        or _contains_pii(value)
    ):
        raise DecisionBriefsValidationError(f'{field} is invalid')
    return value


def _clean_token(value, field, pattern=_DATE_TOKEN, max_len=MAX_MODEL_CHARS):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > max_len
        or pattern.fullmatch(value) is None
        or _contains_secret(value)
        or _contains_pii(value)
    ):
        raise DecisionBriefsValidationError(f'{field} is invalid')
    return value


def _clean_severity(value):
    if not isinstance(value, str) or value not in SEVERITIES:
        raise DecisionBriefsValidationError(
            'signal.severity must be one of: ' + ', '.join(SEVERITIES))
    return value


def _clean_source_label(value):
    if not isinstance(value, str) or value not in SIGNAL_SOURCES:
        raise DecisionBriefsValidationError(
            'signal.source_label must be one of: ' + ', '.join(SIGNAL_SOURCES))
    return value


def _clean_decision_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _DECISION_ID_RE.fullmatch(value) is None
    ):
        raise DecisionBriefsValidationError('decision_id is invalid')
    return value


def _clean_outcome_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _OUTCOME_ID_RE.fullmatch(value) is None
    ):
        raise DecisionBriefsValidationError('outcome_id is invalid')
    return value


def _clean_hours(value, field):
    if not _is_finite_number(value):
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between 0 and {MAX_HOURS:g}')
    number = float(value)
    if number < 0.0 or number > MAX_HOURS:
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between 0 and {MAX_HOURS:g}')
    return number


def _clean_signed_hours(value, field):
    if not _is_finite_number(value):
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between -{MAX_HOURS:g} and {MAX_HOURS:g}')
    number = float(value)
    if number < -MAX_HOURS or number > MAX_HOURS:
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between -{MAX_HOURS:g} and {MAX_HOURS:g}')
    return number


def _clean_cost(value, field):
    if not _is_finite_number(value):
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between 0 and {MAX_AMOUNT:g}')
    number = float(value)
    if number < 0.0 or number > MAX_AMOUNT:
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number between 0 and {MAX_AMOUNT:g}')
    return number


def _clean_amount(value, field):
    if not _is_finite_number(value):
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number within +/-{MAX_AMOUNT:g}')
    number = float(value)
    if number < -MAX_AMOUNT or number > MAX_AMOUNT:
        raise DecisionBriefsValidationError(
            f'{field} must be a finite number within +/-{MAX_AMOUNT:g}')
    return number


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DecisionBriefsValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DecisionBriefsValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, field='at'):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise DecisionBriefsValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise DecisionBriefsValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DecisionBriefsValidationError(message) from None
        if not math.isfinite(number):
            raise DecisionBriefsValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DecisionBriefsValidationError(message) from None
    else:
        raise DecisionBriefsValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DecisionBriefsValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DecisionBriefsValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _add_hours(instant, hours, field='runway'):
    try:
        return instant + timedelta(hours=float(hours))
    except (OverflowError, ValueError):
        raise DecisionBriefsValidationError(f'{field} time range is invalid') from None


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=True)


def _require_mapping_keys(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise DecisionBriefsValidationError(f'{field} must be an object')
    allowed = set(required) | set(optional)
    if set(value) - allowed:
        raise DecisionBriefsValidationError(
            'Unsupported fields are not accepted')
    if not set(required).issubset(value):
        raise DecisionBriefsValidationError(f'{field} is missing required fields')


def _normalize_signal(signal):
    _require_mapping_keys(
        signal, 'signal',
        ('code', 'label', 'site_id', 'observed_at', 'severity'),
        optional=('source_label',))
    return {
        'code': _clean_token(signal['code'], 'signal.code'),
        'label': _clean_label(signal['label'], 'signal.label'),
        'site_id': _clean_site_id(signal['site_id']),
        'observed_at': _iso(_coerce_instant(
            signal['observed_at'], 'signal.observed_at')),
        'severity': _clean_severity(signal['severity']),
        'source_label': _clean_source_label(
            signal.get('source_label', 'synthetic')),
        'caller_supplied': True,
        'externally_verified': False,
    }


def _normalize_forecast(forecast):
    _require_mapping_keys(
        forecast, 'forecast', ('model_label', 'p50_hours', 'p80_hours'))
    p50 = _clean_hours(forecast['p50_hours'], 'forecast.p50_hours')
    p80 = _clean_hours(forecast['p80_hours'], 'forecast.p80_hours')
    if p50 > p80:
        raise DecisionBriefsValidationError(
            'forecast.p50_hours must not exceed forecast.p80_hours')
    return {
        'model_label': _clean_token(
            forecast['model_label'], 'forecast.model_label'),
        'p50_hours': p50,
        'p80_hours': p80,
        'basis_label': 'modelled_caller_supplied',
        'validated_prediction': False,
        'caller_supplied': True,
    }


def _normalize_runway(runway, forecast, moment):
    _require_mapping_keys(
        runway, 'runway', ('measured_at', 'hours_to_reserve'),
        optional=('safety_buffer_hours',))
    measured = _coerce_instant(runway['measured_at'], 'runway.measured_at')
    hours = _clean_hours(runway['hours_to_reserve'], 'runway.hours_to_reserve')
    buffer_supplied = 'safety_buffer_hours' in runway
    buffer_hours = (
        _clean_hours(runway['safety_buffer_hours'], 'runway.safety_buffer_hours')
        if buffer_supplied else 0.0)
    breach_at = _add_hours(measured, hours)
    within_p50 = hours <= forecast['p50_hours']
    within_p80 = hours <= forecast['p80_hours']
    if within_p50:
        timing = 'within_p50'
    elif within_p80:
        timing = 'between_p50_and_p80'
    else:
        timing = 'after_p80'
    return {
        'measured_at': _iso(measured),
        'hours_to_reserve': hours,
        'runway_breach_at': _iso(breach_at),
        'safety_buffer_hours': buffer_hours,
        'safety_buffer_supplied': buffer_supplied,
        'breach_at_or_before_p50': within_p50,
        'breach_at_or_before_p80': within_p80,
        'breach_timing_vs_forecast': timing,
        'basis': 'caller_supplied_hours_to_reserve_arithmetic',
        '_breach_dt': breach_at,
    }


def _normalize_and_rank_moves(moves, runway, moment):
    if not isinstance(moves, list):
        raise DecisionBriefsValidationError('moves must be a list')
    if not 1 <= len(moves) <= MAX_MOVES:
        raise DecisionBriefsValidationError(
            f'moves must contain between 1 and {MAX_MOVES} items')
    normalized = []
    seen_codes = set()
    breach_dt = runway['breach_dt']
    buffer_hours = runway['safety_buffer_hours']
    hours_to_reserve = runway['hours_to_reserve']
    for move in moves:
        _require_mapping_keys(
            move, 'moves item',
            ('code', 'label', 'modelled_cost',
             'modelled_lead_time_hours', 'modelled_hours_gained'),
            optional=('cost_unit_label',))
        code = _clean_token(move['code'], 'moves.code')
        if code in seen_codes:
            raise DecisionBriefsValidationError('moves.code must be unique')
        seen_codes.add(code)
        label = _clean_label(move['label'], 'moves.label')
        cost = _clean_cost(move['modelled_cost'], 'moves.modelled_cost')
        lead_time = _clean_hours(
            move['modelled_lead_time_hours'],
            'moves.modelled_lead_time_hours')
        hours_gained = _clean_hours(
            move['modelled_hours_gained'], 'moves.modelled_hours_gained')
        unit_label = (
            _clean_token(
                move['cost_unit_label'], 'moves.cost_unit_label',
                pattern=_UNIT_TOKEN, max_len=MAX_UNIT_CHARS)
            if 'cost_unit_label' in move else 'synthetic_units')
        latest_dispatch_dt = _add_hours(
            breach_dt, -(buffer_hours + lead_time), 'moves.latest_safe_dispatch_at')
        normalized.append({
            'code': code,
            'label': label,
            'modelled_cost': cost,
            'cost_basis': 'modelled',
            'cost_unit_label': unit_label,
            'modelled_lead_time_hours': lead_time,
            'lead_time_basis': 'modelled',
            'modelled_hours_gained': hours_gained,
            'hours_gained_basis': 'modelled',
            'latest_safe_dispatch_at': _iso(latest_dispatch_dt),
            'latest_safe_dispatch_passed': latest_dispatch_dt < moment,
            'lead_time_within_runway': (
                lead_time + buffer_hours <= hours_to_reserve),
            'modelled_not_measured': True,
            'source': 'caller_supplied_synthetic',
        })
    normalized.sort(key=lambda item: (
        -item['modelled_hours_gained'],
        item['modelled_cost'],
        item['modelled_lead_time_hours'],
        item['code']))
    ranked = []
    for index, item in enumerate(normalized, start=1):
        ranked.append({'rank': index, **item})
    return ranked


def _compose_brief_payload(tenant_id, signal, forecast, runway, moves,
                           moment, brief_id):
    signal_payload = _normalize_signal(signal)
    forecast_payload = _normalize_forecast(forecast)
    runway_payload = _normalize_runway(runway, forecast_payload, moment)
    breach_dt = runway_payload.pop('_breach_dt')
    ranked_moves = _normalize_and_rank_moves(moves, {
        'breach_dt': breach_dt,
        'safety_buffer_hours': runway_payload['safety_buffer_hours'],
        'hours_to_reserve': runway_payload['hours_to_reserve'],
    }, moment)
    buffer_hours = runway_payload['safety_buffer_hours']
    latest_dispatch_dt = _add_hours(
        breach_dt, -buffer_hours, 'latest_safe_dispatch')
    brief = {
        'format': BRIEF_FORMAT,
        'version': BRIEF_VERSION,
        'brief_id': brief_id,
        'tenant_id': tenant_id,
        'generated_at': _iso(moment),
        'signal': signal_payload,
        'forecast': forecast_payload,
        'runway': runway_payload,
        'ranked_moves': ranked_moves,
        'latest_safe_dispatch': {
            'at': _iso(latest_dispatch_dt),
            'passed': latest_dispatch_dt < moment,
            'basis': 'runway_breach_at_minus_safety_buffer_hours',
            'safety_buffer_hours': buffer_hours,
            'timing_basis': 'caller_supplied_arithmetic',
            'note': (
                'Latest dispatch time for a zero-lead-time response; see each '
                'move for lead-time-adjusted latest dispatch. Deterministic '
                'arithmetic, not an operational instruction.'
            ),
        },
        'approval_required': True,
        'approval': {
            'required': True,
            'human_approval_required': True,
            'state': 'pending_human_approval',
            'autonomous_execution_allowed': False,
            'sending': False,
            'notice': (
                'Consequential moves require explicit human approval recorded '
                'through the decision lifecycle; no action was taken or sent.'
            ),
        },
        'record_source': 'caller_supplied_synthetic',
        'caller_supplied_inputs_only': True,
        'modelled_values_labeled': True,
        'validated_prediction': False,
        'operational_instruction': False,
        'no_sending': True,
        'external_calls': 0,
        'notice': BRIEF_NOTICE,
    }
    brief['brief_sha256'] = hashlib.sha256(
        _canonical_json(brief).encode('utf-8')).hexdigest()
    return brief


def compose_decision_brief(tenant_id, *, signal, forecast, runway, moves,
                           at=None, brief_id=None, **extra):
    """Compose a deterministic 2am decision brief without persisting or sending."""
    if extra:
        raise DecisionBriefsValidationError(
            'Unsupported fields are not accepted')
    tenant_id = _clean_tenant_id(tenant_id)
    if brief_id is not None:
        brief_id = _clean_decision_id(brief_id)
    moment = (
        _coerce_instant(at, 'at') if at is not None
        else datetime.now(timezone.utc))
    return _compose_brief_payload(
        tenant_id, signal, forecast, runway, moves, moment, brief_id)


def _normalize_predicted_or_actual(value, field):
    _require_mapping_keys(value, field, ('hours_gained', 'cost'))
    return {
        'hours_gained': _clean_signed_hours(
            value['hours_gained'], f'{field}.hours_gained'),
        'cost': _clean_cost(value['cost'], f'{field}.cost'),
    }


def _normalize_savings(savings):
    if savings is None:
        return {}
    if not isinstance(savings, dict):
        raise DecisionBriefsValidationError('savings must be an object')
    if set(savings) - set(SAVINGS_BASES):
        raise DecisionBriefsValidationError(
            'Unsupported fields are not accepted')
    if not savings:
        raise DecisionBriefsValidationError(
            'savings must include modelled or measured')
    normalized = {}
    for basis in SAVINGS_BASES:
        if basis not in savings:
            continue
        entry = savings[basis]
        _require_mapping_keys(
            entry, f'savings.{basis}', ('amount', 'unit_label'))
        normalized[basis] = {
            'amount': _clean_amount(entry['amount'], f'savings.{basis}.amount'),
            'unit_label': _clean_token(
                entry['unit_label'], f'savings.{basis}.unit_label',
                pattern=_UNIT_TOKEN, max_len=MAX_UNIT_CHARS),
        }
    return normalized


def _ledger_entry_id(tenant_id, decision_id, basis):
    raw = f'{tenant_id}\x00{decision_id}\x00{basis}'.encode('utf-8')
    return LEDGER_ID_PREFIX + hashlib.sha256(raw).hexdigest()[:24]


class PilotDecisionBriefsRegistry:
    """Private SQLite tenant-scoped decision briefs, lifecycle, outcomes and ledger."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_decisions_per_tenant=DEFAULT_MAX_DECISIONS_PER_TENANT):
        if now is not None and not callable(now):
            raise DecisionBriefsValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise DecisionBriefsValidationError(
                'id_generator must be callable')
        if (
            type(max_decisions_per_tenant) is not int
            or not 1 <= max_decisions_per_tenant
            <= HARD_MAX_DECISIONS_PER_TENANT
        ):
            raise DecisionBriefsValidationError(
                'max_decisions_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_DECISIONS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_decisions_per_tenant = max_decisions_per_tenant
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
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None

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
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable')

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
            raise DecisionBriefsValidationError(
                'Decision briefs registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Decision briefs registry clock')
        except DecisionBriefsValidationError:
            raise DecisionBriefsValidationError(
                'Decision briefs registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id, prefix, pattern, table, column):
        compiled = re.compile(pattern)
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = prefix + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(prefix)
                except Exception:
                    raise DecisionBriefsValidationError(
                        'Decision briefs id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or compiled.fullmatch(candidate) is None
                ):
                    raise DecisionBriefsValidationError(
                        'Decision briefs id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {table} WHERE tenant_id=? AND {column}=?',
                    (tenant_id, candidate)).fetchone()
            except sqlite3.Error:
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            if existing is None:
                return candidate
        raise DecisionBriefsStorageError(
            'Could not allocate a decision briefs identifier')

    def _fetch_decision_locked(self, tenant_id, decision_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {DECISIONS_TABLE}'
                ' WHERE tenant_id=? AND decision_id=?',
                (tenant_id, decision_id)).fetchone()
        except sqlite3.Error:
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None

    @staticmethod
    def _parse_payload(row):
        try:
            payload = json.loads(row['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None
        if not isinstance(payload, dict):
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable')
        return payload

    @classmethod
    def _decision_record(cls, row):
        brief = cls._parse_payload(row)
        return {
            'decision_id': row['decision_id'],
            'tenant_id': row['tenant_id'],
            'status': row['status'],
            'site_id': row['site_id'],
            'signal_code': row['signal_code'],
            'brief': brief,
            'brief_sha256': brief.get('brief_sha256'),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'approved_at': row['approved_at'],
            'approved_by': row['approved_by'],
            'rejected_at': row['rejected_at'],
            'rejected_by': row['rejected_by'],
            'executed_at': row['executed_at'],
            'executed_by': row['executed_by'],
            'outcome_logged': bool(row['outcome_logged']),
            'approval_required': True,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'external_execution_performed': False,
            'no_sending': True,
            'external_calls': 0,
            'notice': DECISION_NOTICE,
        }

    @classmethod
    def _outcome_record(cls, row):
        return cls._parse_payload(row)

    @classmethod
    def _ledger_record(cls, row):
        return cls._parse_payload(row)

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'decision_id': row['decision_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, decision_id, action, actor,
                             at_iso, detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,decision_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, decision_id, action, actor, at_iso,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None

    @staticmethod
    def _stored_instant(value, field):
        try:
            return _coerce_instant(value, field)
        except DecisionBriefsValidationError:
            raise DecisionBriefsStorageError(
                'Decision briefs registry storage unavailable') from None

    def propose_decision(self, tenant_id, *, signal, forecast, runway, moves,
                         actor=None, at=None, decision_id=None, **extra):
        """Compose and persist one proposed decision brief (no sending)."""
        if extra:
            raise DecisionBriefsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        explicit_id = (
            None if decision_id is None
            else _clean_decision_id(decision_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {DECISIONS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_decisions_per_tenant:
                    self._rollback_quietly()
                    raise DecisionBriefsLimitError(
                        'Decision brief limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._fetch_decision_locked(
                        tenant_id, explicit_id)
                    if existing is not None:
                        self._rollback_quietly()
                        raise DecisionBriefsConflictError(
                            'Decision already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(
                        tenant_id, DECISION_ID_PREFIX, DECISION_ID_PATTERN,
                        DECISIONS_TABLE, 'decision_id')
                brief = _compose_brief_payload(
                    tenant_id, signal, forecast, runway, moves, moment,
                    allocated_id)
                at_iso = _iso(moment)
                try:
                    self._db.execute(
                        f'INSERT INTO {DECISIONS_TABLE}('
                        'tenant_id,decision_id,status,site_id,signal_code,'
                        'created_at,created_by,updated_at,updated_by,'
                        'approved_at,approved_by,rejected_at,rejected_by,'
                        'executed_at,executed_by,outcome_logged,payload_json)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (
                            tenant_id, allocated_id, 'proposed',
                            brief['signal']['site_id'],
                            brief['signal']['code'],
                            at_iso, actor, at_iso, actor,
                            None, None, None, None, None, None, 0,
                            _canonical_json(brief),
                        ))
                except sqlite3.Error:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable') from None
                self._append_event_locked(
                    tenant_id, allocated_id, 'decision_proposed', actor,
                    at_iso, {
                        'status': 'proposed',
                        'site_id': brief['signal']['site_id'],
                        'signal_code': brief['signal']['code'],
                        'brief_sha256': brief['brief_sha256'],
                        'approval_required': True,
                    })
                row = self._fetch_decision_locked(tenant_id, allocated_id)
                if row is None:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable')
                record = self._decision_record(row)
                self._db.commit()
            except DecisionBriefsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
        return record

    compose_brief = propose_decision
    create_decision = propose_decision
    create_brief = propose_decision

    def get_decision(self, tenant_id, decision_id):
        tenant_id = _clean_tenant_id(tenant_id)
        decision_id = _clean_decision_id(decision_id)
        with self._lock:
            self._require_open()
            row = self._fetch_decision_locked(tenant_id, decision_id)
            return None if row is None else self._decision_record(row)

    get = get_decision

    def list_decisions(self, tenant_id, *, status=None, site_id=None,
                       signal_code=None, limit=DEFAULT_LIST_LIMIT,
                       offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            if not isinstance(status, str) or status not in DECISION_STATUSES:
                raise DecisionBriefsValidationError(
                    'status must be one of: ' + ', '.join(DECISION_STATUSES))
            clauses.append('status=?')
            params.append(status)
        if site_id is not None:
            clauses.append('site_id=?')
            params.append(_clean_site_id(site_id, 'site_id'))
        if signal_code is not None:
            clauses.append('signal_code=?')
            params.append(_clean_token(signal_code, 'signal_code'))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {DECISIONS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, decision_id ASC'
            + ' LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            items = [self._decision_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def _transition(self, tenant_id, decision_id, *, actor, at, target,
                    allowed_previous, extra):
        if extra:
            raise DecisionBriefsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        decision_id = _clean_decision_id(decision_id)
        actor = _require_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_decision_locked(tenant_id, decision_id)
                if row is None:
                    self._rollback_quietly()
                    raise DecisionBriefsNotFoundError('Decision not found')
                current = row['status']
                if current != allowed_previous:
                    self._rollback_quietly()
                    raise DecisionBriefsStateError(
                        'Invalid decision status transition')
                if target == 'executed':
                    reference = self._stored_instant(
                        row['approved_at'], 'approved_at')
                else:
                    reference = self._stored_instant(
                        row['created_at'], 'created_at')
                if moment < reference:
                    self._rollback_quietly()
                    raise DecisionBriefsValidationError(
                        'Decision time must not precede the previous decision timestamp')
                at_iso = _iso(moment)
                if target == 'approved':
                    assignments = 'status=?, approved_at=?, approved_by=?, updated_at=?, updated_by=?'
                    values = (target, at_iso, actor, at_iso, actor)
                    action = 'decision_approved'
                elif target == 'rejected':
                    assignments = 'status=?, rejected_at=?, rejected_by=?, updated_at=?, updated_by=?'
                    values = (target, at_iso, actor, at_iso, actor)
                    action = 'decision_rejected'
                else:
                    assignments = 'status=?, executed_at=?, executed_by=?, updated_at=?, updated_by=?'
                    values = (target, at_iso, actor, at_iso, actor)
                    action = 'decision_executed'
                try:
                    cursor = self._db.execute(
                        f'UPDATE {DECISIONS_TABLE} SET {assignments}'
                        ' WHERE tenant_id=? AND decision_id=? AND status=?',
                        values + (tenant_id, decision_id, current))
                except sqlite3.Error:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable') from None
                if cursor.rowcount != 1:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable')
                detail = {
                    'status': target,
                    'previous_status': current,
                }
                if target == 'executed':
                    detail['executed_recorded_only'] = True
                    detail['external_execution_performed'] = False
                self._append_event_locked(
                    tenant_id, decision_id, action, actor, at_iso, detail)
                updated = self._fetch_decision_locked(tenant_id, decision_id)
                if updated is None:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable')
                record = self._decision_record(updated)
                self._db.commit()
            except DecisionBriefsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
        return record

    def approve_decision(self, tenant_id, decision_id, *, actor, at=None,
                         **extra):
        return self._transition(
            tenant_id, decision_id, actor=actor, at=at, target='approved',
            allowed_previous='proposed', extra=extra)

    approve = approve_decision

    def reject_decision(self, tenant_id, decision_id, *, actor, at=None,
                        **extra):
        return self._transition(
            tenant_id, decision_id, actor=actor, at=at, target='rejected',
            allowed_previous='proposed', extra=extra)

    reject = reject_decision

    def execute_decision(self, tenant_id, decision_id, *, actor, at=None,
                         **extra):
        return self._transition(
            tenant_id, decision_id, actor=actor, at=at, target='executed',
            allowed_previous='approved', extra=extra)

    execute = execute_decision

    def log_outcome(self, tenant_id, decision_id, *, predicted, actual,
                    savings=None, actor, at=None, outcome_id=None, **extra):
        """Log predicted (modelled) vs actual (measured) once for an executed decision."""
        if extra:
            raise DecisionBriefsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        decision_id = _clean_decision_id(decision_id)
        actor = _require_actor(actor)
        explicit_outcome_id = (
            None if outcome_id is None
            else _clean_outcome_id(outcome_id))
        predicted_norm = _normalize_predicted_or_actual(
            predicted, 'predicted')
        actual_norm = _normalize_predicted_or_actual(actual, 'actual')
        savings_norm = _normalize_savings(savings)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_decision_locked(tenant_id, decision_id)
                if row is None:
                    self._rollback_quietly()
                    raise DecisionBriefsNotFoundError('Decision not found')
                if row['status'] != 'executed':
                    self._rollback_quietly()
                    raise DecisionBriefsStateError(
                        'Outcome can only be logged for an executed decision')
                existing_outcome = self._db.execute(
                    f'SELECT 1 FROM {OUTCOMES_TABLE}'
                    ' WHERE tenant_id=? AND decision_id=?',
                    (tenant_id, decision_id)).fetchone()
                if existing_outcome is not None or bool(row['outcome_logged']):
                    self._rollback_quietly()
                    raise DecisionBriefsConflictError('Outcome already logged')
                executed_at = self._stored_instant(
                    row['executed_at'], 'executed_at')
                if moment < executed_at:
                    self._rollback_quietly()
                    raise DecisionBriefsValidationError(
                        'Outcome time must not precede execution time')
                at_iso = _iso(moment)
                if explicit_outcome_id is not None:
                    duplicate_outcome_id = self._db.execute(
                        f'SELECT 1 FROM {OUTCOMES_TABLE}'
                        ' WHERE tenant_id=? AND outcome_id=?',
                        (tenant_id, explicit_outcome_id)).fetchone()
                    if duplicate_outcome_id is not None:
                        self._rollback_quietly()
                        raise DecisionBriefsConflictError(
                            'Outcome already exists')
                    allocated_outcome_id = explicit_outcome_id
                else:
                    allocated_outcome_id = self._new_id_locked(
                        tenant_id, OUTCOME_ID_PREFIX, OUTCOME_ID_PATTERN,
                        OUTCOMES_TABLE, 'outcome_id')
                ledger_entries = []
                entry_ids = {basis: None for basis in SAVINGS_BASES}
                bases_recorded = []
                for basis in SAVINGS_BASES:
                    if basis not in savings_norm:
                        continue
                    saving = savings_norm[basis]
                    entry_id = _ledger_entry_id(
                        tenant_id, decision_id, basis)
                    entry = {
                        'entry_id': entry_id,
                        'tenant_id': tenant_id,
                        'decision_id': decision_id,
                        'outcome_id': allocated_outcome_id,
                        'basis': basis,
                        'basis_label': basis,
                        'amount': saving['amount'],
                        'unit_label': saving['unit_label'],
                        'recorded_at': at_iso,
                        'recorded_by': actor,
                        'record_source': 'caller_supplied_synthetic',
                        'caller_supplied_amount': True,
                        'independently_verified': False,
                        'external_calls': 0,
                        'notice': LEDGER_NOTICE,
                    }
                    ledger_entries.append(entry)
                    entry_ids[basis] = entry_id
                    bases_recorded.append(basis)
                predicted_block = {
                    'hours_gained': predicted_norm['hours_gained'],
                    'cost': predicted_norm['cost'],
                    'basis': 'modelled',
                    'label': 'modelled',
                }
                actual_block = {
                    'hours_gained': actual_norm['hours_gained'],
                    'cost': actual_norm['cost'],
                    'basis': 'measured',
                    'label': 'measured',
                }
                delta = {
                    'hours_gained': round(
                        actual_norm['hours_gained']
                        - predicted_norm['hours_gained'], 6),
                    'cost': round(
                        actual_norm['cost'] - predicted_norm['cost'], 6),
                }
                outcome = {
                    'outcome_id': allocated_outcome_id,
                    'tenant_id': tenant_id,
                    'decision_id': decision_id,
                    'predicted': predicted_block,
                    'actual': actual_block,
                    'delta': delta,
                    'savings_entry_ids': entry_ids,
                    'savings_bases_recorded': bases_recorded,
                    'recorded_at': at_iso,
                    'recorded_by': actor,
                    'record_source': 'caller_supplied_synthetic',
                    'predicted_label': 'modelled',
                    'actual_label': 'measured',
                    'modelled_and_measured_strictly_separated': True,
                    'measurement_verified': False,
                    'caller_supplied_actual': True,
                    'external_calls': 0,
                    'no_sending': True,
                    'notice': OUTCOME_NOTICE,
                }
                try:
                    self._db.execute(
                        f'INSERT INTO {OUTCOMES_TABLE}('
                        'tenant_id,decision_id,outcome_id,recorded_at,'
                        'recorded_by,payload_json) VALUES(?,?,?,?,?,?)',
                        (tenant_id, decision_id, allocated_outcome_id,
                         at_iso, actor, _canonical_json(outcome)))
                    for entry in ledger_entries:
                        self._db.execute(
                            f'INSERT INTO {LEDGER_TABLE}('
                            'tenant_id,entry_id,decision_id,outcome_id,basis,'
                            'amount,unit_label,recorded_at,recorded_by,'
                            'payload_json) VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (
                                tenant_id, entry['entry_id'], decision_id,
                                allocated_outcome_id, entry['basis'],
                                entry['amount'], entry['unit_label'], at_iso,
                                actor, _canonical_json(entry),
                            ))
                    cursor = self._db.execute(
                        f'UPDATE {DECISIONS_TABLE}'
                        ' SET outcome_logged=1, updated_at=?, updated_by=?'
                        ' WHERE tenant_id=? AND decision_id=?'
                        ' AND status=? AND outcome_logged=0',
                        (at_iso, actor, tenant_id, decision_id, 'executed'))
                except sqlite3.Error:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable') from None
                if cursor.rowcount != 1:
                    raise DecisionBriefsStorageError(
                        'Decision briefs registry storage unavailable')
                self._append_event_locked(
                    tenant_id, decision_id, 'outcome_logged', actor, at_iso, {
                        'outcome_id': allocated_outcome_id,
                        'predicted': {
                            'hours_gained': predicted_norm['hours_gained'],
                            'cost': predicted_norm['cost'],
                            'basis': 'modelled',
                        },
                        'actual': {
                            'hours_gained': actual_norm['hours_gained'],
                            'cost': actual_norm['cost'],
                            'basis': 'measured',
                        },
                        'delta': delta,
                        'savings_entry_ids': entry_ids,
                        'savings_bases_recorded': bases_recorded,
                        'strictly_separated': True,
                    })
                self._db.commit()
            except DecisionBriefsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
        return outcome

    def get_outcome(self, tenant_id, decision_id):
        tenant_id = _clean_tenant_id(tenant_id)
        decision_id = _clean_decision_id(decision_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {OUTCOMES_TABLE}'
                    ' WHERE tenant_id=? AND decision_id=?',
                    (tenant_id, decision_id)).fetchone()
            except sqlite3.Error:
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            return None if row is None else self._outcome_record(row)

    get_outcome_for_decision = get_outcome

    def list_savings_ledger(self, tenant_id, *, decision_id=None, basis=None,
                            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if decision_id is not None:
            clauses.append('decision_id=?')
            params.append(_clean_decision_id(decision_id))
        if basis is not None:
            if not isinstance(basis, str) or basis not in SAVINGS_BASES:
                raise DecisionBriefsValidationError(
                    'basis must be one of: ' + ', '.join(SAVINGS_BASES))
            clauses.append('basis=?')
            params.append(basis)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {LEDGER_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY recorded_at DESC, entry_id ASC'
            + ' LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            items = [self._ledger_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    savings_ledger = list_savings_ledger
    list_ledger = list_savings_ledger

    def savings_summary(self, tenant_id, *, decision_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if decision_id is not None:
            decision_id = _clean_decision_id(decision_id)
            clauses.append('decision_id=?')
            params.append(decision_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT basis, amount, unit_label FROM {LEDGER_TABLE}'
                    ' WHERE ' + ' AND '.join(clauses), params).fetchall()
            except sqlite3.Error:
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            grouped = {basis: {} for basis in SAVINGS_BASES}
            counts = {basis: 0 for basis in SAVINGS_BASES}
            for row in rows:
                basis = row['basis']
                unit = row['unit_label']
                if basis not in grouped:
                    continue
                grouped[basis].setdefault(unit, []).append(float(row['amount']))
                counts[basis] += 1
            result = {
                'tenant_id': tenant_id,
                'decision_id': decision_id,
                'modelled': {
                    'entry_count': counts['modelled'],
                    'by_unit': {
                        unit: {
                            'entry_count': len(amounts),
                            'total': round(math.fsum(amounts), 6),
                        }
                        for unit, amounts in sorted(grouped['modelled'].items())
                    },
                },
                'measured': {
                    'entry_count': counts['measured'],
                    'by_unit': {
                        unit: {
                            'entry_count': len(amounts),
                            'total': round(math.fsum(amounts), 6),
                        }
                        for unit, amounts in sorted(grouped['measured'].items())
                    },
                },
                'strictly_separated': True,
                'combined_total_returned': False,
                'notice': LEDGER_SUMMARY_NOTICE,
            }
            return result

    ledger_summary = savings_summary

    def list_events(self, tenant_id, *, decision_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if decision_id is not None:
            clauses.append('decision_id=?')
            params.append(_clean_decision_id(decision_id))
        if action is not None:
            if not isinstance(action, str) or action not in EVENT_ACTIONS:
                raise DecisionBriefsValidationError(
                    'action must be one of: ' + ', '.join(EVENT_ACTIONS))
            clauses.append('action=?')
            params.append(action)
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
                raise DecisionBriefsStorageError(
                    'Decision briefs registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


DecisionBriefsRegistry = PilotDecisionBriefsRegistry
PilotDecisionBriefsStore = PilotDecisionBriefsRegistry
DecisionBriefsStore = PilotDecisionBriefsRegistry

__all__ = [
    'BRIEF_FORMAT', 'BRIEF_VERSION', 'DECISION_STATUSES', 'SAVINGS_BASES',
    'SEVERITIES', 'SIGNAL_SOURCES', 'EVENT_ACTIONS',
    'DECISIONS_TABLE', 'OUTCOMES_TABLE', 'LEDGER_TABLE', 'EVENTS_TABLE',
    'DECISION_ID_PREFIX', 'OUTCOME_ID_PREFIX', 'LEDGER_ID_PREFIX',
    'DECISION_ID_PATTERN', 'OUTCOME_ID_PATTERN',
    'DEFAULT_MAX_DECISIONS_PER_TENANT', 'HARD_MAX_DECISIONS_PER_TENANT',
    'MAX_MOVES', 'MAX_LABEL_CHARS', 'MAX_ID_CHARS',
    'MAX_TENANT_ID_LENGTH', 'MAX_ACTOR_CHARS', 'MAX_HOURS', 'MAX_AMOUNT',
    'DEFAULT_LIST_LIMIT', 'MAX_LIST_LIMIT', 'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS', 'REDACTED',
    'BRIEF_NOTICE', 'DECISION_NOTICE', 'OUTCOME_NOTICE', 'LEDGER_NOTICE',
    'LEDGER_SUMMARY_NOTICE',
    'DecisionBriefsError', 'DecisionBriefsValidationError',
    'DecisionBriefsNotFoundError', 'DecisionBriefsConflictError',
    'DecisionBriefsStateError', 'DecisionBriefsLimitError',
    'DecisionBriefsStorageError',
    'compose_decision_brief',
    'PilotDecisionBriefsRegistry', 'DecisionBriefsRegistry',
    'PilotDecisionBriefsStore', 'DecisionBriefsStore',
]

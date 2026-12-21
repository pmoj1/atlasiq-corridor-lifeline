"""Tenant-scoped pilot SLA target policy backend (A349).

Audit of existing calculation modules before adding this module (2026-12-21):
- ``pilot_availability.py`` (A325) computes exact UTC window availability
  reports and caller-target error-budget maths (``evaluate_availability`` /
  ``compute_error_budget``). It has no tenant-stored SLA target policy or
  severity response-time bands, so this module calls A325 directly and embeds
  its report/error budget rather than reimplementing interval or budget maths.
- ``pilot_error_budget.py`` (A328) evaluates synthetic availability sample
  rolling-window error-budget/burn-rate reports (``evaluate_error_budget`` /
  ``PilotErrorBudgetStore``). It has no SLA target policy or incident response
  bands, so this module composes A328's report for optional sample inputs
  rather than duplicating burn-rate/remaining-sample calculations.
- ``pilot_incidents.py`` (A321) stores incident state/timers; its public
  severity allowlist is reused here for response-time bands, without editing
  incident storage or duplicating incident execution.
- ``pilot_readiness_checks.py``/``pilot_diagnostics.py`` cover point readiness
  and redacted support snapshots, not SLA target policy.
No existing tenant SLA policy capability was found, so A349 adds ONE new
standalone module and tests without editing any existing file.

Public contract:
- ``SlaPolicy(availability_target_percent, response_time_bands, label=...)``
  is a validated immutable target policy: caller-supplied finite availability
  target in closed 0..100 plus response-time bands mapping every severity in
  ``pilot_incidents.SEVERITIES`` (low, medium, high, critical) to a finite
  non-negative seconds limit; safe bounded label; no defaults or customer
  commitments are invented. ``to_dict()`` returns JSON-safe numerics/bands.
- Pure ``evaluate_sla(tenant_id, policy, *, period_start, period_end=None,
  uptime_windows=None, incident_windows=(), incidents=(),
  availability_samples=None, error_budget_policy=None, at=None, clock=None,
  policy_id=None)`` deterministically:
  * calls A325 ``evaluate_availability`` with the policy's availability target
    and resolved evaluation instant (explicit ``at`` or injected ``clock``
    callable/value; UTC normalized) and embeds that report unchanged; marks
    ``availability_target_missed`` from A325's exact error-budget
    ``exceeded``/``within_target`` result (no float or duplicate labour);
  * evaluates synthetic incident records (mapping fields: optional
    ``incident_id``/``id``, required ``severity``, ``opened_at``/``created_at``,
    optional ``responded_at``/``acknowledged_at``, optional own ``tenant_id``)
    against the caller-supplied severity response band: response duration from
    opened to responded, or opened to evaluation instant when unresponded,
    breaches only when strictly greater than the band (equality is within
    band); future timestamps relative to the evaluation instant and
    responded-before-opened are refused with static errors; results sorted
    deterministically by opened instant/incident id;
  * composes A328 ``evaluate_error_budget`` when ``availability_samples`` or
    ``error_budget_policy`` is supplied (default A328 example-labelled policy
    target = policy availability target, clearly labelled ``example_only``)
    and includes a compact consumption summary plus nested A328
    ``error_budget`` results without recalculating burn/budget maths;
  * returns ``error_budget`` with A325 availability budget consumption and
    optional A328 sample consumption summary, canonical ``breach_flags``
    (``availability_target_missed``/``response_time_band_exceeded``/
    ``error_budget_breached``), ``breached`` and ``status``. No pricing or
    customer commitment fields are produced.
- ``PilotSlaPolicyStore(path, *, now=None, max_policies_per_tenant=50,
  max_history_per_tenant=5000)`` (aliases ``PilotSlaPolicyRegistry``/
  ``SlaPolicyStore``) stores own-tenant policies in private SQLite
  ``pilot_sla_policies`` and append-only change snapshots in
  ``pilot_sla_policy_history`` (triggers abort UPDATE/DELETE) via
  ``prepare_private_sqlite`` (0600/0700, ``:memory:``, context manager,
  idempotent close). ``set_policy(tenant_id, policy, *, policy_id='default',
  actor_role, actor_id, at=None)`` creates/updates own-tenant policy and
  records before/after history snapshot (same values no-op without redundant
  history; deleted ids never reused); ``get_policy``/``list_policies``/
  ``delete_policy``/``list_history``/``get_history`` are tenant-scoped with
  generic not-found for foreign/missing ids; ``evaluate(tenant_id, ...,
  policy_id='default')`` uses the stored own-tenant policy and injected store
  clock when ``at`` omitted. Actor/label/id/response-band validation is static,
  secret-free and never echoes raw secret-like values. Per-tenant policy and
  history caps are enforced transactionally. No network, email, provider,
  deployment, package or external calls occur; synthetic tests only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_availability import (
    AvailabilityError, AvailabilityScopeError, AvailabilityValidationError,
    evaluate_availability,
)
from .pilot_error_budget import (
    ErrorBudgetError, ErrorBudgetPolicy, ErrorBudgetScopeError,
    ErrorBudgetValidationError, evaluate_error_budget,
    example_error_budget_policy,
)
from .pilot_incidents import SEVERITIES as INCIDENT_SEVERITIES
from .tenant_auth import prepare_private_sqlite

SLA_REPORT_FORMAT = 'atlasiq-pilot-sla-policy-report'
SLA_REPORT_VERSION = 1
SLA_POLICY_FORMAT = 'atlasiq-pilot-sla-policy'
SLA_POLICY_VERSION = 1
DEFAULT_POLICY_LABEL = 'caller_supplied_policy'
POLICY_NOTICE = (
    'Caller-supplied target policy; deterministic mathematical evaluation only, '
    'not a customer commitment.'
)
BREACH_FLAGS = (
    'availability_target_missed',
    'response_time_band_exceeded',
    'error_budget_breached',
)
HISTORY_ACTIONS = ('created', 'updated', 'deleted')
ACTOR_ROLES = ('admin', 'member')
DEFAULT_POLICY_ID = 'default'
MAX_TENANT_ID_LENGTH = 200
MAX_POLICY_ID_LENGTH = 128
MAX_HISTORY_ID_LENGTH = 128
MAX_ACTOR_ID_LENGTH = 200
MAX_LABEL_LENGTH = 120
MAX_INCIDENT_ID_LENGTH = 128
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_POLICIES_PER_TENANT = 50
DEFAULT_MAX_HISTORY_PER_TENANT = 5000
_POLICY_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_INCIDENT_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_INCIDENT_KEYS = frozenset({
    'incident_id', 'id', 'tenant_id', 'severity', 'opened_at', 'created_at',
    'responded_at', 'acknowledged_at',
})
_POLICY_NOTICE_DICT = {'notice': POLICY_NOTICE}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_sla_policies (
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    availability_target_percent TEXT NOT NULL,
    response_time_bands_json TEXT NOT NULL,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_role TEXT NOT NULL,
    created_by_id TEXT NOT NULL,
    updated_by_role TEXT NOT NULL,
    updated_by_id TEXT NOT NULL,
    PRIMARY KEY(tenant_id, policy_id)
);
CREATE TABLE IF NOT EXISTS pilot_sla_policy_history (
    tenant_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated','deleted')),
    changed_at TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    PRIMARY KEY(tenant_id, history_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_sla_policy_history_tenant
    ON pilot_sla_policy_history(tenant_id, changed_at);
CREATE INDEX IF NOT EXISTS idx_pilot_sla_policy_history_policy
    ON pilot_sla_policy_history(tenant_id, policy_id, changed_at);
CREATE TRIGGER IF NOT EXISTS trg_pilot_sla_policy_history_no_update
    BEFORE UPDATE ON pilot_sla_policy_history
    BEGIN SELECT RAISE(ABORT, 'pilot SLA policy history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sla_policy_history_no_delete
    BEFORE DELETE ON pilot_sla_policy_history
    BEGIN SELECT RAISE(ABORT, 'pilot SLA policy history is append-only'); END;
"""


class SlaPolicyError(ValueError):
    """Base safe error for SLA policy operations."""


class SlaPolicyValidationError(SlaPolicyError):
    """Invalid tenant/policy/target/band/incident/clock/query input."""


class SlaPolicyNotFound(SlaPolicyError):
    """Own-tenant policy or history record was not found."""


class SlaPolicyConflict(SlaPolicyError):
    """Duplicate policy id or history conflict."""


class SlaPolicyQuotaExceeded(SlaPolicyError):
    """Tenant SLA policy or history cap would be exceeded."""


class SlaPolicyScopeError(SlaPolicyError):
    """Input or record is not scoped to the requested tenant."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise SlaPolicyValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise SlaPolicyValidationError('tenant_id is invalid')
    return tenant_id


def _clean_policy_id(policy_id):
    if (not isinstance(policy_id, str) or not policy_id
            or len(policy_id) > MAX_POLICY_ID_LENGTH
            or _POLICY_ID_RE.fullmatch(policy_id) is None):
        raise SlaPolicyValidationError('policy_id is invalid')
    return policy_id


def _clean_history_id(history_id):
    if (not isinstance(history_id, str) or not history_id
            or len(history_id) > MAX_HISTORY_ID_LENGTH
            or _POLICY_ID_RE.fullmatch(history_id) is None):
        raise SlaPolicyValidationError('history_id is invalid')
    return history_id


def _clean_label(label):
    if label is None:
        return DEFAULT_POLICY_LABEL
    if not isinstance(label, str) or not label:
        raise SlaPolicyValidationError('label is required')
    if len(label) > MAX_LABEL_LENGTH:
        raise SlaPolicyValidationError('label is too long')
    if label != label.strip():
        raise SlaPolicyValidationError(
            'label must not have leading or trailing whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in label):
        raise SlaPolicyValidationError('label contains control characters')
    if _SECRET_TEXT.search(label):
        raise SlaPolicyValidationError(
            'label must not contain secret-like values')
    return label


def _clean_actor_role(actor_role):
    if not isinstance(actor_role, str) or actor_role not in ACTOR_ROLES:
        raise SlaPolicyValidationError(
            'actor_role must be one of: ' + ', '.join(ACTOR_ROLES))
    return actor_role


def _clean_actor_id(actor_id):
    if not isinstance(actor_id, str) or not actor_id:
        raise SlaPolicyValidationError('actor_id is required')
    if (len(actor_id) > MAX_ACTOR_ID_LENGTH
            or actor_id != actor_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in actor_id)):
        raise SlaPolicyValidationError('actor_id is invalid')
    if _SECRET_TEXT.search(actor_id):
        raise SlaPolicyValidationError(
            'actor_id must not contain secret-like values')
    return actor_id


def _clean_incident_id(value, index):
    if value is None:
        return f'incident_{index}'
    if (not isinstance(value, str) or not value
            or len(value) > MAX_INCIDENT_ID_LENGTH
            or _INCIDENT_ID_RE.fullmatch(value) is None):
        raise SlaPolicyValidationError('incident_id is invalid')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SlaPolicyValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SlaPolicyValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')


def _decimal_number(value, label, *, minimum=None, maximum=None):
    if (isinstance(value, bool)
            or not isinstance(value, (int, float, Decimal))):
        raise SlaPolicyValidationError(label)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise SlaPolicyValidationError(label)
        number = value
    else:
        try:
            number_float = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SlaPolicyValidationError(label) from None
        if not math.isfinite(number_float):
            raise SlaPolicyValidationError(label)
        try:
            number = Decimal(str(value))
        except Exception:
            raise SlaPolicyValidationError(label) from None
    if minimum is not None and number < minimum:
        raise SlaPolicyValidationError(label)
    if maximum is not None and number > maximum:
        raise SlaPolicyValidationError(label)
    return number


def _json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SlaPolicyValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SlaPolicyValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SlaPolicyValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise SlaPolicyValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SlaPolicyValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _delta_us(start, end):
    delta = end - start
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


def _resolve_moment(at, clock):
    if at is not None:
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock
    if callable(clock):
        try:
            value = clock()
        except Exception:
            raise SlaPolicyValidationError('clock is invalid') from None
    return _coerce_instant(value, 'clock must return a timezone-aware timestamp')


@dataclass(frozen=True)
class SlaPolicy:
    """Caller-supplied availability target + severity response-time bands."""

    availability_target_percent: object
    response_time_bands: object
    label: str = DEFAULT_POLICY_LABEL

    def __post_init__(self):
        target_decimal = _decimal_number(
            self.availability_target_percent,
            'availability_target_percent must be a finite number from 0 to 100',
            minimum=Decimal(0), maximum=Decimal(100))
        object.__setattr__(
            self, 'availability_target_percent',
            _json_number(target_decimal))
        object.__setattr__(self, '_target_decimal', target_decimal)
        if not isinstance(self.response_time_bands, Mapping):
            raise SlaPolicyValidationError(
                'response_time_bands must be a mapping by severity')
        if set(self.response_time_bands) != set(INCIDENT_SEVERITIES):
            raise SlaPolicyValidationError(
                'response_time_bands must define low, medium, high and critical')
        bands_decimal = {}
        bands_public = {}
        for severity in INCIDENT_SEVERITIES:
            band = _decimal_number(
                self.response_time_bands.get(severity),
                'response_time_bands values must be finite non-negative seconds',
                minimum=Decimal(0))
            bands_decimal[severity] = band
            bands_public[severity] = _json_number(band)
        object.__setattr__(self, '_bands_decimal', bands_decimal)
        object.__setattr__(self, 'response_time_bands', bands_public)
        object.__setattr__(self, 'label', _clean_label(self.label))

    @property
    def target_decimal(self):
        return self._target_decimal

    def band_decimal(self, severity):
        return self._bands_decimal[severity]

    def to_dict(self):
        return {
            'availability_target_percent': _json_number(self._target_decimal),
            'response_time_bands': {
                severity: _json_number(self._bands_decimal[severity])
                for severity in INCIDENT_SEVERITIES
            },
            'label': self.label,
        }


def _evaluate_incidents(tenant_id, incidents, policy, moment):
    if incidents is None:
        incidents = ()
    if (isinstance(incidents, (str, bytes, Mapping))
            or not hasattr(incidents, '__iter__')):
        raise SlaPolicyValidationError(
            'incidents must be an iterable of incident records')
    rows = []
    seen_ids = set()
    for index, item in enumerate(incidents, 1):
        if not isinstance(item, Mapping):
            raise SlaPolicyValidationError('each incident must be an object')
        unknown = set(item) - _INCIDENT_KEYS
        if unknown:
            raise SlaPolicyValidationError(
                'incident contains an unknown field')
        if 'tenant_id' in item and item.get('tenant_id') is not None:
            supplied_tenant = item.get('tenant_id')
            if not isinstance(supplied_tenant, str) or supplied_tenant != tenant_id:
                raise SlaPolicyScopeError(
                    'incident belongs to another tenant; refused')
        raw_id = item.get('incident_id')
        alias_id = item.get('id')
        if (raw_id is not None and alias_id is not None
                and raw_id != alias_id):
            raise SlaPolicyValidationError(
                'incident incident_id conflicts with id')
        incident_id = _clean_incident_id(
            raw_id if raw_id is not None else alias_id, index)
        if incident_id in seen_ids:
            raise SlaPolicyValidationError(
                'incident_id values must be unique')
        seen_ids.add(incident_id)
        severity = item.get('severity')
        if not isinstance(severity, str) or severity not in INCIDENT_SEVERITIES:
            raise SlaPolicyValidationError(
                'incident severity must be one of: '
                + ', '.join(INCIDENT_SEVERITIES))
        raw_opened = (item.get('opened_at')
                      if item.get('opened_at') is not None
                      else item.get('created_at'))
        if raw_opened is None:
            raise SlaPolicyValidationError('incident opened_at is required')
        opened = _coerce_instant(
            raw_opened, 'incident opened_at must be a timezone-aware timestamp')
        raw_responded = (item.get('responded_at')
                         if item.get('responded_at') is not None
                         else item.get('acknowledged_at'))
        if raw_responded is not None:
            responded = _coerce_instant(
                raw_responded,
                'incident responded_at must be a timezone-aware timestamp')
            if responded < opened:
                raise SlaPolicyValidationError(
                    'incident responded_at must not be before opened_at')
            if responded > moment:
                raise SlaPolicyValidationError(
                    'incident responded_at cannot be after evaluation time')
            status = 'responded'
            elapsed_us = _delta_us(opened, responded)
            responded_iso = _iso(responded)
        else:
            if opened > moment:
                raise SlaPolicyValidationError(
                    'unresponded incident opened_at cannot be after evaluation time')
            status = 'unresponded'
            elapsed_us = _delta_us(opened, moment)
            responded_iso = None
        band = policy.band_decimal(severity)
        threshold_us = band * Decimal(1_000_000)
        breached = Decimal(elapsed_us) > threshold_us
        result = {
            'incident_id': incident_id,
            'severity': severity,
            'status': status,
            'opened_at': _iso(opened),
            'responded_at': responded_iso,
            'response_time_microseconds': elapsed_us,
            'response_time_seconds': _json_number(
                Decimal(elapsed_us) / Decimal(1_000_000)),
            'band_max_seconds': _json_number(band),
            'within_band': not breached,
            'response_time_breached': breached,
        }
        rows.append((opened, incident_id, result))
    rows.sort(key=lambda row: (row[0], row[1]))
    ordered = [row[2] for row in rows]
    by_severity = {
        severity: {
            'total': sum(1 for item in ordered if item['severity'] == severity),
            'breached': sum(1 for item in ordered
                            if item['severity'] == severity
                            and item['response_time_breached']),
        }
        for severity in INCIDENT_SEVERITIES
    }
    breached_ids = [item['incident_id'] for item in ordered
                    if item['response_time_breached']]
    summary = {
        'incidents_total': len(ordered),
        'incidents_responded': sum(
            1 for item in ordered if item['status'] == 'responded'),
        'incidents_unresponded': sum(
            1 for item in ordered if item['status'] == 'unresponded'),
        'incidents_breached': len(breached_ids),
        'breached_incident_ids': breached_ids,
        'by_severity': by_severity,
        'breached': bool(breached_ids),
    }
    return ordered, summary


def _summarise_sample_budget(report):
    return {
        'status': report['status'],
        'breached': report['breached'],
        'breach_flags': list(report['breach_flags']),
        'data_sufficient': report['data_sufficient'],
        'target_percent': report['policy']['target_percent'],
        'policy_label': report['policy']['label'],
        'example_only': report['policy']['example_only'],
        'notice': report['policy']['notice'],
        'windows': [{
            'name': window['name'],
            'duration_seconds': window['duration_seconds'],
            'status': window['status'],
            'total_samples': window['total_samples'],
            'available_samples': window['available_samples'],
            'unavailable_samples': window['unavailable_samples'],
            'availability_percent': window['availability_percent'],
            'error_budget': window['error_budget'],
            'remaining_samples': window['budget_remaining_samples'],
            'burn_rate': window['burn_rate'],
            'burn_rate_breached': window['burn_rate_breached'],
            'budget_exceeded': window['budget_exceeded'],
            'breach_flags': list(window['breach_flags']),
            'breached': window['breached'],
        } for window in report['windows']],
    }


def evaluate_sla(tenant_id, policy, *, period_start, period_end=None,
                 uptime_windows=None, incident_windows=(), incidents=(),
                 availability_samples=None, error_budget_policy=None,
                 at=None, clock=None, policy_id=None):
    """Deterministically evaluate a tenant SLA policy against synthetic inputs.

    Composes A325 availability/error-budget maths and optional A328 sample
    error-budget maths without reimplementing either calculation.
    """
    tenant_id = _clean_tenant_id(tenant_id)
    if not isinstance(policy, SlaPolicy):
        raise SlaPolicyValidationError('policy must be an SlaPolicy')
    if policy_id is not None:
        policy_id = _clean_policy_id(policy_id)
    moment = _resolve_moment(at, clock)
    try:
        availability_report = evaluate_availability(
            tenant_id, period_start=period_start, period_end=period_end,
            uptime_windows=uptime_windows, incident_windows=incident_windows,
            target_percent=policy.availability_target_percent, now=moment)
    except AvailabilityScopeError:
        raise SlaPolicyScopeError(
            'availability input is not scoped to the requested tenant') from None
    except AvailabilityError:
        raise SlaPolicyValidationError(
            'availability inputs are invalid') from None
    availability_budget = availability_report.get('error_budget')
    if not isinstance(availability_budget, Mapping):
        raise SlaPolicyValidationError(
            'availability error budget is unavailable')
    availability_breached = bool(availability_budget.get('exceeded'))

    ordered_incidents, response_summary = _evaluate_incidents(
        tenant_id, incidents, policy, moment)

    sample_summary = None
    if availability_samples is not None or error_budget_policy is not None:
        effective_policy = error_budget_policy
        if effective_policy is None:
            effective_policy = example_error_budget_policy(
                target_percent=policy.availability_target_percent)
        if not isinstance(effective_policy, ErrorBudgetPolicy):
            raise SlaPolicyValidationError(
                'error_budget_policy must be an ErrorBudgetPolicy')
        sample_input = () if availability_samples is None else availability_samples
        try:
            sample_report = evaluate_error_budget(
                tenant_id, sample_input, policy=effective_policy, at=moment)
        except ErrorBudgetScopeError:
            raise SlaPolicyScopeError(
                'availability sample is not scoped to the requested tenant'
            ) from None
        except ErrorBudgetError:
            raise SlaPolicyValidationError(
                'availability sample inputs are invalid') from None
        sample_summary = _summarise_sample_budget(sample_report)

    flags = []
    if availability_breached:
        flags.append('availability_target_missed')
    if response_summary['breached']:
        flags.append('response_time_band_exceeded')
    if sample_summary is not None and sample_summary['breached']:
        flags.append('error_budget_breached')
    return {
        'format': SLA_REPORT_FORMAT,
        'version': SLA_REPORT_VERSION,
        'tenant_id': tenant_id,
        'policy_id': policy_id,
        'evaluated_at': _iso(moment),
        'notice': POLICY_NOTICE,
        'policy': policy.to_dict(),
        'availability': availability_report,
        'availability_breached': availability_breached,
        'incidents': ordered_incidents,
        'response_time': response_summary,
        'error_budget': {
            'availability': dict(availability_budget),
            'samples': sample_summary,
        },
        'breach_flags': flags,
        'breached': bool(flags),
        'status': 'breached' if flags else 'ok',
    }


def _policy_from_row(row):
    return SlaPolicy(
        Decimal(row['availability_target_percent']),
        json.loads(row['response_time_bands_json']),
        label=row['label'])


def _row_to_policy(row):
    policy = _policy_from_row(row)
    return {
        'policy_id': row['policy_id'],
        'tenant_id': row['tenant_id'],
        'availability_target_percent': policy.availability_target_percent,
        'response_time_bands': dict(policy.response_time_bands),
        'label': policy.label,
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'created_by_role': row['created_by_role'],
        'created_by_id': row['created_by_id'],
        'updated_by_role': row['updated_by_role'],
        'updated_by_id': row['updated_by_id'],
    }


def _row_to_history(row):
    return {
        'history_id': row['history_id'],
        'tenant_id': row['tenant_id'],
        'policy_id': row['policy_id'],
        'action': row['action'],
        'changed_at': row['changed_at'],
        'actor_role': row['actor_role'],
        'actor_id': row['actor_id'],
        'before': (None if row['before_json'] is None
                   else json.loads(row['before_json'])),
        'after': (None if row['after_json'] is None
                  else json.loads(row['after_json'])),
    }


class PilotSlaPolicyStore:
    """SQLite-backed tenant-scoped SLA target policy store with history."""

    def __init__(self, path, *, now=None,
                 max_policies_per_tenant=DEFAULT_MAX_POLICIES_PER_TENANT,
                 max_history_per_tenant=DEFAULT_MAX_HISTORY_PER_TENANT):
        if now is not None and not callable(now):
            raise SlaPolicyValidationError('now must be callable')
        if (type(max_policies_per_tenant) is not int
                or max_policies_per_tenant < 1):
            raise SlaPolicyValidationError(
                'max_policies_per_tenant must be a positive integer')
        if (type(max_history_per_tenant) is not int
                or max_history_per_tenant < 1):
            raise SlaPolicyValidationError(
                'max_history_per_tenant must be a positive integer')
        self._now = time.time if now is None else now
        self.max_policies_per_tenant = max_policies_per_tenant
        self.max_history_per_tenant = max_history_per_tenant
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
            raise SlaPolicyError('SLA policy store is closed')

    def _clock_now(self):
        try:
            value = self._now()
        except Exception:
            raise SlaPolicyError('SLA policy clock is invalid') from None
        try:
            return _coerce_instant(value, 'clock')
        except SlaPolicyValidationError:
            raise SlaPolicyError('SLA policy clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, 'at')

    def _append_history_locked(self, tenant_id, policy_id, action, changed_at,
                               actor_role, actor_id, before, after):
        count = self._db.execute(
            'SELECT COUNT(*) FROM pilot_sla_policy_history'
            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
        if count + 1 > self.max_history_per_tenant:
            raise SlaPolicyQuotaExceeded(
                'SLA policy history quota reached; no change recorded')
        history_id = 'slh_' + secrets.token_hex(12)
        before_json = (None if before is None else json.dumps(
            before, sort_keys=True, allow_nan=False, separators=(',', ':')))
        after_json = (None if after is None else json.dumps(
            after, sort_keys=True, allow_nan=False, separators=(',', ':')))
        self._db.execute(
            'INSERT INTO pilot_sla_policy_history'
            '(tenant_id, history_id, policy_id, action, changed_at,'
            ' actor_role, actor_id, before_json, after_json)'
            ' VALUES(?,?,?,?,?,?,?,?,?)',
            (tenant_id, history_id, policy_id, action, changed_at,
             actor_role, actor_id, before_json, after_json))
        row = self._db.execute(
            'SELECT * FROM pilot_sla_policy_history'
            ' WHERE tenant_id=? AND history_id=?',
            (tenant_id, history_id)).fetchone()
        return _row_to_history(row)

    def set_policy(self, tenant_id, policy, *, policy_id=DEFAULT_POLICY_ID,
                   actor_role, actor_id, at=None):
        """Create or update one own-tenant SLA policy with history snapshot."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        if not isinstance(policy, SlaPolicy):
            raise SlaPolicyValidationError('policy must be an SlaPolicy')
        actor_role = _clean_actor_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        stamp = _iso(self._resolve_at(at))
        policy_dict = policy.to_dict()
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT * FROM pilot_sla_policies'
                    ' WHERE tenant_id=? AND policy_id=?',
                    (tenant_id, policy_id)).fetchone()
                if row is not None:
                    before = _row_to_policy(row)
                    if (before['availability_target_percent']
                            == policy_dict['availability_target_percent']
                            and before['response_time_bands']
                            == policy_dict['response_time_bands']
                            and before['label'] == policy_dict['label']):
                        self._db.rollback()
                        return before
                    record = {
                        'policy_id': policy_id,
                        'tenant_id': tenant_id,
                        **policy_dict,
                        'created_at': before['created_at'],
                        'updated_at': stamp,
                        'created_by_role': before['created_by_role'],
                        'created_by_id': before['created_by_id'],
                        'updated_by_role': actor_role,
                        'updated_by_id': actor_id,
                    }
                    self._db.execute(
                        'UPDATE pilot_sla_policies SET'
                        ' availability_target_percent=?, response_time_bands_json=?,'
                        ' label=?, updated_at=?, updated_by_role=?, updated_by_id=?'
                        ' WHERE tenant_id=? AND policy_id=?',
                        (str(policy.target_decimal),
                         json.dumps(policy.response_time_bands, sort_keys=True,
                                    separators=(',', ':')),
                         policy.label, stamp, actor_role, actor_id,
                         tenant_id, policy_id))
                    history = self._append_history_locked(
                        tenant_id, policy_id, 'updated', stamp, actor_role,
                        actor_id, before, record)
                    self._db.commit()
                else:
                    history_used = self._db.execute(
                        'SELECT 1 FROM pilot_sla_policy_history'
                        ' WHERE tenant_id=? AND policy_id=?',
                        (tenant_id, policy_id)).fetchone()
                    if history_used is not None:
                        self._db.rollback()
                        raise SlaPolicyConflict(
                            'SLA policy already exists or was deleted')
                    count = self._db.execute(
                        'SELECT COUNT(*) FROM pilot_sla_policies'
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                    if count + 1 > self.max_policies_per_tenant:
                        self._db.rollback()
                        raise SlaPolicyQuotaExceeded(
                            'Tenant SLA policy quota reached; nothing created')
                    record = {
                        'policy_id': policy_id,
                        'tenant_id': tenant_id,
                        **policy_dict,
                        'created_at': stamp,
                        'updated_at': stamp,
                        'created_by_role': actor_role,
                        'created_by_id': actor_id,
                        'updated_by_role': actor_role,
                        'updated_by_id': actor_id,
                    }
                    self._db.execute(
                        'INSERT INTO pilot_sla_policies'
                        '(tenant_id, policy_id, availability_target_percent,'
                        ' response_time_bands_json, label, created_at, updated_at,'
                        ' created_by_role, created_by_id, updated_by_role,'
                        ' updated_by_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, policy_id, str(policy.target_decimal),
                         json.dumps(policy.response_time_bands, sort_keys=True,
                                    separators=(',', ':')),
                         policy.label, stamp, stamp, actor_role, actor_id,
                         actor_role, actor_id))
                    self._append_history_locked(
                        tenant_id, policy_id, 'created', stamp, actor_role,
                        actor_id, None, record)
                    self._db.commit()
            except (SlaPolicyConflict, SlaPolicyQuotaExceeded):
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return record

    save_policy = set_policy
    update_policy = set_policy

    def get_policy(self, tenant_id, policy_id=DEFAULT_POLICY_ID):
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_sla_policies'
                ' WHERE tenant_id=? AND policy_id=?',
                (tenant_id, policy_id)).fetchone()
        return _row_to_policy(row) if row is not None else None

    def list_policies(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_sla_policies WHERE tenant_id=?'
                ' ORDER BY policy_id ASC LIMIT ? OFFSET ?',
                (tenant_id, limit, offset)).fetchall()
        return [_row_to_policy(row) for row in rows]

    def delete_policy(self, tenant_id, policy_id=DEFAULT_POLICY_ID, *,
                      actor_role, actor_id, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        actor_role = _clean_actor_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT * FROM pilot_sla_policies'
                    ' WHERE tenant_id=? AND policy_id=?',
                    (tenant_id, policy_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise SlaPolicyNotFound('SLA policy not found')
                before = _row_to_policy(row)
                self._db.execute(
                    'DELETE FROM pilot_sla_policies'
                    ' WHERE tenant_id=? AND policy_id=?',
                    (tenant_id, policy_id))
                history = self._append_history_locked(
                    tenant_id, policy_id, 'deleted', stamp, actor_role,
                    actor_id, before, None)
                self._db.commit()
            except SlaPolicyNotFound:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {'policy': before, 'history': history, 'deleted': True}

    def list_history(self, tenant_id, *, policy_id=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if policy_id is not None:
            policy_id = _clean_policy_id(policy_id)
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if policy_id is not None:
            clauses.append('policy_id=?')
            params.append(policy_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_sla_policy_history WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY changed_at ASC, rowid ASC LIMIT ? OFFSET ?',
                params).fetchall()
        return [_row_to_history(row) for row in rows]

    list_change_history = list_history

    def get_history(self, tenant_id, history_id):
        tenant_id = _clean_tenant_id(tenant_id)
        history_id = _clean_history_id(history_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_sla_policy_history'
                ' WHERE tenant_id=? AND history_id=?',
                (tenant_id, history_id)).fetchone()
        return _row_to_history(row) if row is not None else None

    def evaluate(self, tenant_id, *, policy_id=DEFAULT_POLICY_ID,
                 period_start, period_end=None, uptime_windows=None,
                 incident_windows=(), incidents=(),
                 availability_samples=None, error_budget_policy=None,
                 at=None):
        """Read-only own-tenant SLA evaluation using the stored target policy."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        moment = self._resolve_at(at)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_sla_policies'
                ' WHERE tenant_id=? AND policy_id=?',
                (tenant_id, policy_id)).fetchone()
        if row is None:
            raise SlaPolicyNotFound('SLA policy not found')
        policy = _policy_from_row(row)
        return evaluate_sla(
            tenant_id, policy, policy_id=policy_id, period_start=period_start,
            period_end=period_end, uptime_windows=uptime_windows,
            incident_windows=incident_windows, incidents=incidents,
            availability_samples=availability_samples,
            error_budget_policy=error_budget_policy, at=moment)


PilotSlaPolicyRegistry = PilotSlaPolicyStore
SlaPolicyStore = PilotSlaPolicyStore
evaluate_sla_policy = evaluate_sla

__all__ = [
    'SLA_REPORT_FORMAT',
    'SLA_REPORT_VERSION',
    'SLA_POLICY_FORMAT',
    'SLA_POLICY_VERSION',
    'DEFAULT_POLICY_LABEL',
    'POLICY_NOTICE',
    'BREACH_FLAGS',
    'HISTORY_ACTIONS',
    'ACTOR_ROLES',
    'DEFAULT_POLICY_ID',
    'MAX_TENANT_ID_LENGTH',
    'MAX_POLICY_ID_LENGTH',
    'MAX_HISTORY_ID_LENGTH',
    'MAX_ACTOR_ID_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_INCIDENT_ID_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_MAX_POLICIES_PER_TENANT',
    'DEFAULT_MAX_HISTORY_PER_TENANT',
    'SlaPolicyError',
    'SlaPolicyValidationError',
    'SlaPolicyNotFound',
    'SlaPolicyConflict',
    'SlaPolicyQuotaExceeded',
    'SlaPolicyScopeError',
    'SlaPolicy',
    'evaluate_sla',
    'evaluate_sla_policy',
    'PilotSlaPolicyStore',
    'PilotSlaPolicyRegistry',
    'SlaPolicyStore',
]

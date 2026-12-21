"""Tenant-scoped pilot scheduled-report digest planning backend (A322).

Audit of existing report/digest/cadence/sending-related code before this
module (2026-12-21):
- ``alerts.py`` only drafts deterministic plain-English copy and an
  ``email.message.EmailMessage`` byte payload for a legacy corridor risk
  result; it is not a tenant-scoped digest plan, has no cadence/timezone
  schedule or section selection, and performs no sending.
- ``feedback_loop.py`` stores tenant-scoped feedback and provides
  ``summary(tenant_id)`` aggregate counts; it has no report/digest or cadence
  capability.
- ``pilot_usage_alerts.py`` (A320) / ``pilot_usage_metering.py`` (A307) provide
  tenant usage alert planning and usage ledger/counters; they are not
  scheduled report digest planning. ``pilot_diagnostics.py`` (A315) is a
  redacted support snapshot; ``pilot_event_outbox.py``/``pilot_webhook_delivery.py``
  are event delivery ledgers (injected transport, not report planning);
  ``pilot_readiness_checks.py`` is service readiness composition and
  ``pilot_data_quality.py`` is reading quality evaluation. No scheduled-report
  digest planning module/cadence/timezone schedule capability exists.
A322 therefore adds ONE new standalone backend module + tests without editing
``alerts.py``, ``feedback_loop.py``, ``mining_server.py``, ``scripts/atlasiq``
or any other lane's files.

Public contract (pure stdlib, no I/O, no network, **no sending of any kind**):
- ``DigestSchedule(cadence='daily', timezone='UTC', local_time='09:00',
  weekday=None)``: explicit cadence ``daily``/``weekly``, valid IANA timezone
  (``zoneinfo.ZoneInfo``), normalized ``HH:MM`` local time, and required
  Monday=0..Sunday=6 ``weekday`` for weekly (must be None for daily).
- ``next_run_for_schedule(schedule, now=None)``: deterministic timezone-aware
  next-run calculation. ``now`` is an injected clock value (timezone-aware
  datetime, aware ISO timestamp, or callable returning one; defaults to
  current UTC only when omitted); the next occurrence is strictly after
  ``now`` in UTC (exactly-at-schedule-time advances to the next day/week), with
  both UTC and schedule-local ISO timestamps returned.
- ``build_report_digest_plan(principal, *, auth, schedule, sections=None,
  inputs=None, now=None)``: authenticated tenant-scoped plan builder.
  ``TenantAuthStore.require_tenant`` validates the principal before any input
  handling; tenant id is derived only from that validated principal and never
  accepted as a caller argument. ``sections`` optionally selects a subset of
  canonical ``runway``/``alerts``/``incidents``/``usage`` sections (default all
  four in canonical order; unknown/duplicate/empty selection raises a clear
  validation error). ``inputs`` is a mapping of section -> strict allow-listed
  tenant-scoped summary input:
  * runway: ``{'sites': [...], 'tenant_id': optional own id}`` where each site
    has required bounded ``site_id`` plus optional ``status`` (token, default
    ``unknown``), ``hours_to_reserve`` (non-negative finite number or null),
    ``stale`` (bool, default False), optional own ``tenant_id`` and no unknown
    keys; duplicate site ids are rejected; output sites sorted by site_id with
    status/stale counts.
  * alerts / incidents: ``{'items': [...], ...}`` where each item has required
    bounded ``id`` plus optional ``severity``/``status`` tokens and optional
    ``code`` token (defaults ``unknown``/``unknown``/empty), optional own
    ``tenant_id`` and no unknown keys; duplicate ids rejected; output items
    sorted by id with severity/status counts.
  * usage: ``{'metrics': {...}, 'tenant_id': optional own id}`` where metrics
    is a bounded mapping of token names to non-negative finite numbers; output
    sorted metrics and metric count.
  Any ``tenant_id`` present anywhere in a section input or item MUST equal the
  authenticated tenant id, otherwise ``DigestScopeError`` is raised without
  echoing the foreign id/value; inputs are never echoed except allow-listed
  normalized fields (no free-form text/email/recipient/secrets). Provided
  sections not selected are still structurally/tenant validated then omitted
  from the plan. Requested sections with no input are listed in
  ``skipped_sections`` with fixed reason ``input_not_provided``. Every plan is
  deterministic for the same tenant/schedule/sections/inputs/now, includes a
  canonical ``plan_sha256`` over all other fields, and explicitly reports
  ``delivery: {'send': False, 'external_calls': False, ...}``; the module
  imports no email/webhook/network/process libraries and performs no I/O,
  queuing or delivery. No generated report is sent or scheduled in any
  external system — this is a plan object only.

Wiring points (this lane changes no existing files; exact current locations are
listed in the A322 DONE entry): a future authenticated service method beside
``pilot_audit``/``pilot_export`` in ``mining_server.py`` can call
``build_report_digest_plan(principal, auth=self.auth, schedule=..., sections=...,
inputs=<own-tenant summaries assembled from existing services>, now=None)``
under the existing read rate limit and expose read-only GET/POST plan routes
without any sending side effect; a future scheduler/worker (A318 and other
lanes) can persist plans and decide whether a separate approved sender lane is
needed. CLI wiring belongs in ``scripts/atlasiq`` as a read-only own-tenant
plan command with no tenant_id argument and no send command/action. No HTTP/CLI/
service/scheduler wiring or sending is performed by this module. Synthetic
tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
import math
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PLAN_FORMAT = 'atlasiq-pilot-report-digest-plan'
PLAN_VERSION = 1
SECTION_ORDER = ('runway', 'alerts', 'incidents', 'usage')
SECTION_KEYS = {
    'runway': 'sites',
    'alerts': 'items',
    'incidents': 'items',
    'usage': 'metrics',
}
CADENCES = ('daily', 'weekly')
MAX_SITES = 500
MAX_ITEMS = 1000
MAX_METRICS = 50
MAX_ID_LENGTH = 128
MAX_TOKEN_LENGTH = 64
MAX_TENANT_ID_LENGTH = 200
_LOCAL_TIME_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')
_TOKEN_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,31}$')
_CODE_RE = re.compile(r'^[a-z0-9][a-z0-9_.:-]{0,63}$')
_METRIC_RE = re.compile(r'^[a-z][a-z0-9_]{0,31}$')


class DigestError(ValueError):
    """Base safe error for report digest planning."""


class DigestValidationError(DigestError):
    """Invalid schedule, sections or section inputs (never echoes raw data)."""


class DigestScopeError(DigestError):
    """Input or principal is not scoped to the authenticated tenant."""


def _clean_tenant_id(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_TENANT_ID_LENGTH
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    return value


def _clean_text_id(value, label):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_ID_LENGTH
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise DigestValidationError(f'{label} must be a bounded identifier')
    return value


def _clean_token(value, label, *, pattern=_TOKEN_RE, default=None):
    if value is None:
        if default is not None:
            return default
        raise DigestValidationError(f'{label} is invalid')
    if (not isinstance(value, str) or not value
            or len(value) > MAX_TOKEN_LENGTH or not pattern.match(value)):
        raise DigestValidationError(f'{label} is invalid')
    return value


def _finite_nonnegative(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DigestValidationError(f'{label} must be a non-negative finite number')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise DigestValidationError(
            f'{label} must be a non-negative finite number') from None
    if not math.isfinite(number) or number < 0:
        raise DigestValidationError(f'{label} must be a non-negative finite number')
    return value


def _normalize_now(now):
    if callable(now):
        try:
            now = now()
        except Exception:
            raise DigestValidationError(
                'now clock callable failed to return a timezone-aware datetime') from None
    if now is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        parsed = now
    elif isinstance(now, str):
        if not now or len(now) > 80:
            raise DigestValidationError(
                'now must be a timezone-aware datetime')
        try:
            parsed = datetime.fromisoformat(now.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DigestValidationError(
                'now must be a timezone-aware datetime') from None
    else:
        raise DigestValidationError('now must be a timezone-aware datetime')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DigestValidationError('now must be a timezone-aware datetime')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DigestValidationError('now must be a timezone-aware datetime') from None


def _format_utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


@dataclass(frozen=True)
class DigestSchedule:
    """Explicit daily/weekly schedule in a valid IANA timezone."""

    cadence: str = 'daily'
    timezone: str = 'UTC'
    local_time: str = '09:00'
    weekday: int | None = None

    def __post_init__(self):
        if not isinstance(self.cadence, str):
            raise DigestValidationError('cadence must be daily or weekly')
        cadence = self.cadence.strip().lower()
        if cadence not in CADENCES:
            raise DigestValidationError('cadence must be daily or weekly')
        object.__setattr__(self, 'cadence', cadence)
        if (not isinstance(self.timezone, str) or not self.timezone
                or self.timezone != self.timezone.strip()
                or len(self.timezone) > 80):
            raise DigestValidationError('timezone must be a valid IANA timezone')
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
            raise DigestValidationError(
                'timezone must be a valid IANA timezone') from None
        if not isinstance(self.local_time, str):
            raise DigestValidationError('local_time must be HH:MM')
        match = _LOCAL_TIME_RE.match(self.local_time)
        if not match:
            raise DigestValidationError('local_time must be HH:MM')
        hour, minute = int(match.group(1)), int(match.group(2))
        object.__setattr__(self, 'local_time', f'{hour:02d}:{minute:02d}')
        if cadence == 'daily':
            if self.weekday is not None:
                raise DigestValidationError(
                    'weekday must be null for daily cadence')
        else:
            if (type(self.weekday) is not int
                    or not 0 <= self.weekday <= 6):
                raise DigestValidationError(
                    'weekday must be a whole number from 0 (Monday) to 6 (Sunday) '
                    'for weekly cadence')
            object.__setattr__(self, 'weekday', int(self.weekday))

    def _time(self):
        hour_text, minute_text = self.local_time.split(':')
        return time(int(hour_text), int(minute_text))

    def to_dict(self):
        return {
            'cadence': self.cadence,
            'timezone': self.timezone,
            'local_time': self.local_time,
            'weekday': self.weekday,
        }


def next_run_for_schedule(schedule, now=None):
    """Return the deterministic next UTC/local occurrence strictly after now."""
    if not isinstance(schedule, DigestSchedule):
        raise DigestValidationError('schedule must be a DigestSchedule')
    now_utc = _normalize_now(now)
    zone = ZoneInfo(schedule.timezone)
    now_local = now_utc.astimezone(zone)
    if schedule.cadence == 'daily':
        target_date = now_local.date()
        candidate = datetime.combine(
            target_date, schedule._time(), tzinfo=zone)
        while candidate.astimezone(timezone.utc) <= now_utc:
            target_date = target_date + timedelta(days=1)
            candidate = datetime.combine(
                target_date, schedule._time(), tzinfo=zone)
    else:
        days_ahead = (schedule.weekday - now_local.weekday()) % 7
        target_date = now_local.date() + timedelta(days=days_ahead)
        candidate = datetime.combine(
            target_date, schedule._time(), tzinfo=zone)
        while candidate.astimezone(timezone.utc) <= now_utc:
            target_date = target_date + timedelta(days=7)
            candidate = datetime.combine(
                target_date, schedule._time(), tzinfo=zone)
    candidate_utc = candidate.astimezone(timezone.utc)
    return {
        'cadence': schedule.cadence,
        'timezone': schedule.timezone,
        'local_time': schedule.local_time,
        'weekday': schedule.weekday,
        'next_run_utc': _format_utc(candidate_utc),
        'next_run_local': candidate.isoformat(timespec='microseconds'),
    }


def _require_auth_tenant(principal, auth):
    if auth is None or not hasattr(auth, 'require_tenant'):
        raise ValueError('auth TenantAuthStore is required for digest planning')
    requested = principal.get('tenant_id') if isinstance(principal, dict) else None
    validated = auth.require_tenant(principal, requested)
    tenant_id = validated.get('tenant_id') if isinstance(validated, dict) else None
    if _clean_tenant_id(tenant_id) is None:
        raise DigestScopeError(
            'Authenticated tenant principal is required for digest planning')
    return tenant_id


def _check_tenant_field(container, tenant_id):
    if 'tenant_id' in container:
        value = container['tenant_id']
        if not isinstance(value, str) or value != tenant_id:
            raise DigestScopeError(
                'Digest inputs are not scoped to the authenticated tenant')


def _normalize_schedule_sections(sections):
    if sections is None:
        return list(SECTION_ORDER)
    if isinstance(sections, (str, bytes)) or sections is None:
        raise DigestValidationError(
            'sections must be a non-empty list of allowed section names')
    try:
        supplied = list(sections)
    except TypeError:
        raise DigestValidationError(
            'sections must be a non-empty list of allowed section names') from None
    if not supplied:
        raise DigestValidationError(
            'sections must be a non-empty list of allowed section names')
    requested = set()
    for section in supplied:
        if not isinstance(section, str) or section not in SECTION_ORDER:
            raise DigestValidationError('Unknown digest section')
        if section in requested:
            raise DigestValidationError('Duplicate digest section')
        requested.add(section)
    return [section for section in SECTION_ORDER if section in requested]


def _require_section_mapping(section_input, section):
    if not isinstance(section_input, dict):
        raise DigestValidationError(f'{section} input must be an object')
    allowed = {'tenant_id', SECTION_KEYS[section]}
    for key in section_input:
        if key not in allowed:
            raise DigestValidationError(f'Unknown {section} input field')
    return section_input


def _normalize_runway(section_input, tenant_id):
    container = _require_section_mapping(section_input, 'runway')
    _check_tenant_field(container, tenant_id)
    if 'sites' not in container:
        raise DigestValidationError('runway sites must be a list')
    sites = container['sites']
    if not isinstance(sites, list) or len(sites) > MAX_SITES:
        raise DigestValidationError('runway sites must be a list')
    normalized = []
    seen_ids = set()
    for site in sites:
        if not isinstance(site, dict):
            raise DigestValidationError('runway site must be an object')
        allowed = {'tenant_id', 'site_id', 'status', 'hours_to_reserve', 'stale'}
        for key in site:
            if key not in allowed:
                raise DigestValidationError('Unknown runway site field')
        _check_tenant_field(site, tenant_id)
        site_id = _clean_text_id(site.get('site_id'), 'runway site_id')
        if site_id in seen_ids:
            raise DigestValidationError('Duplicate runway site_id')
        seen_ids.add(site_id)
        status = _clean_token(
            site.get('status'), 'runway status', default='unknown')
        hours = site.get('hours_to_reserve')
        if hours is not None:
            hours = _finite_nonnegative(hours, 'runway hours_to_reserve')
        stale = site.get('stale', False)
        if not isinstance(stale, bool):
            raise DigestValidationError('runway stale must be boolean')
        normalized.append({
            'site_id': site_id,
            'status': status,
            'hours_to_reserve': hours,
            'stale': stale,
        })
    normalized.sort(key=lambda item: item['site_id'])
    by_status = {}
    for item in normalized:
        by_status[item['status']] = by_status.get(item['status'], 0) + 1
    return {
        'sites': normalized,
        'counts': {
            'total': len(normalized),
            'stale': sum(1 for item in normalized if item['stale']),
            'by_status': {key: by_status[key] for key in sorted(by_status)},
        },
    }


def _normalize_items(section_input, tenant_id, section):
    container = _require_section_mapping(section_input, section)
    _check_tenant_field(container, tenant_id)
    if 'items' not in container:
        raise DigestValidationError(f'{section} items must be a list')
    items = container['items']
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise DigestValidationError(f'{section} items must be a list')
    normalized = []
    seen_ids = set()
    for item in items:
        if not isinstance(item, dict):
            raise DigestValidationError(f'{section} item must be an object')
        allowed = {'tenant_id', 'id', 'severity', 'status', 'code'}
        for key in item:
            if key not in allowed:
                raise DigestValidationError(f'Unknown {section} item field')
        _check_tenant_field(item, tenant_id)
        item_id = _clean_text_id(item.get('id'), f'{section} item id')
        if item_id in seen_ids:
            raise DigestValidationError(f'Duplicate {section} item id')
        seen_ids.add(item_id)
        severity = _clean_token(
            item.get('severity'), f'{section} severity', default='unknown')
        status = _clean_token(
            item.get('status'), f'{section} status', default='unknown')
        raw_code = item.get('code', '')
        if raw_code is None or raw_code == '':
            code = ''
        else:
            code = _clean_token(
                raw_code, f'{section} code', pattern=_CODE_RE)
        normalized.append({
            'id': item_id,
            'severity': severity,
            'status': status,
            'code': code,
        })
    normalized.sort(key=lambda item: item['id'])
    by_severity = {}
    by_status = {}
    for item in normalized:
        by_severity[item['severity']] = by_severity.get(item['severity'], 0) + 1
        by_status[item['status']] = by_status.get(item['status'], 0) + 1
    return {
        'items': normalized,
        'counts': {
            'total': len(normalized),
            'by_severity': {key: by_severity[key] for key in sorted(by_severity)},
            'by_status': {key: by_status[key] for key in sorted(by_status)},
        },
    }


def _normalize_usage(section_input, tenant_id):
    container = _require_section_mapping(section_input, 'usage')
    _check_tenant_field(container, tenant_id)
    if 'metrics' not in container:
        raise DigestValidationError('usage metrics must be an object')
    metrics = container['metrics']
    if not isinstance(metrics, dict) or len(metrics) > MAX_METRICS:
        raise DigestValidationError('usage metrics must be an object')
    normalized = {}
    for name, value in metrics.items():
        if not isinstance(name, str) or not _METRIC_RE.match(name):
            raise DigestValidationError('usage metric name is invalid')
        normalized[name] = _finite_nonnegative(value, 'usage metric value')
    normalized = {name: normalized[name] for name in sorted(normalized)}
    return {
        'metrics': normalized,
        'counts': {'metric_count': len(normalized)},
    }


def _normalize_section(section, section_input, tenant_id):
    if section == 'runway':
        return _normalize_runway(section_input, tenant_id)
    if section in ('alerts', 'incidents'):
        return _normalize_items(section_input, tenant_id, section)
    return _normalize_usage(section_input, tenant_id)


def _plan_digest(body):
    raw = json.dumps(
        body, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
        allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def build_report_digest_plan(principal, *, auth, schedule, sections=None,
                              inputs=None, now=None):
    """Build a deterministic own-tenant report digest plan; never sends."""
    if not isinstance(schedule, DigestSchedule):
        raise DigestValidationError('schedule must be a DigestSchedule')
    now_utc = _normalize_now(now)
    tenant_id = _require_auth_tenant(principal, auth)
    requested = _normalize_schedule_sections(sections)
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict):
        raise DigestValidationError('inputs must be an object of section inputs')
    normalized_inputs = {}
    for section_name in inputs:
        if section_name not in SECTION_ORDER:
            raise DigestValidationError('Unknown digest section')
    # Validate every provided input (structure + tenant scope), then select.
    for section_name in SECTION_ORDER:
        if section_name not in inputs or inputs[section_name] is None:
            continue
        normalized_inputs[section_name] = _normalize_section(
            section_name, inputs[section_name], tenant_id)

    sections_payload = []
    selected_sections = []
    skipped_sections = []
    for section_name in requested:
        if section_name in normalized_inputs:
            sections_payload.append({
                'section': section_name,
                'input_provided': True,
                'summary': normalized_inputs[section_name],
            })
            selected_sections.append(section_name)
        else:
            skipped_sections.append({
                'section': section_name,
                'reason': 'input_not_provided',
            })
    next_run = next_run_for_schedule(schedule, now_utc)
    plan = {
        'format': PLAN_FORMAT,
        'version': PLAN_VERSION,
        'tenant_id': tenant_id,
        'generated_at': _format_utc(now_utc),
        'schedule': schedule.to_dict(),
        'next_run': next_run,
        'requested_sections': requested,
        'selected_sections': selected_sections,
        'skipped_sections': skipped_sections,
        'sections': sections_payload,
        'delivery': {
            'send': False,
            'external_calls': False,
            'channel': 'none',
            'notice': (
                'Plan only; no report was sent, queued or delivered, and no '
                'external call was made.'
            ),
        },
    }
    plan['plan_sha256'] = _plan_digest(plan)
    return plan


__all__ = [
    'PLAN_FORMAT',
    'PLAN_VERSION',
    'SECTION_ORDER',
    'SECTION_KEYS',
    'CADENCES',
    'MAX_SITES',
    'MAX_ITEMS',
    'MAX_METRICS',
    'MAX_ID_LENGTH',
    'MAX_TOKEN_LENGTH',
    'MAX_TENANT_ID_LENGTH',
    'DigestError',
    'DigestValidationError',
    'DigestScopeError',
    'DigestSchedule',
    'next_run_for_schedule',
    'build_report_digest_plan',
]

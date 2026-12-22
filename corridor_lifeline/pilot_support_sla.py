"""Tenant-scoped pilot support-ticket SLA escalation backend (A449, stdlib only).

Builds on the A446 support-ticket registry and A349 SLA policy patterns without
editing or importing either module. Audit of related existing modules first
(2026-12-22):
- ``pilot_support_tickets.py`` (A446) stores tenant support tickets with a
  priority (low/normal/high/urgent), status lifecycle, append-only events/
  comments and a simple single ``sla_due_at`` timestamp with ``sla_state``
  computed from one due instant. It has no per-priority first-response +
  resolution SLA policy store, business-hours calendar, at-risk threshold,
  breach/at-risk escalation evaluation or append-only escalation event ledger.
  Ticket-shaped mappings can be passed into this module; no A446 edits or
  imports are made.
- ``pilot_sla_policy.py`` (A349) stores availability target / incident
  severity response-band policies with change history for availability and
  incident maths. It has no support-ticket priority first-response + resolution
  targets, weekly business-hours/holiday calendar or ticket breach/at-risk
  escalation events. This module does not edit, call or duplicate A349's
  availability/error-budget evaluation.
- ``pilot_support_access.py`` (A324) manages time-boxed support-operator access
  grants; it is not a ticket SLA policy or escalation ledger.
- Existing private-SQLite, trigger-protected retention, append-only event,
  fixed secret-free error and redacted-actor patterns from sibling pilot modules
  are composed here. The suggested paths ``corridor_lifeline/
  pilot_support_sla.py`` and ``tests/test_pilot_support_sla.py`` were verified
  free on origin before coding.

Backend-only honesty boundary: caller-supplied synthetic policy values and
ticket-shaped records only. No notifications, email, pages, messages, customer/
buyer contact, mail transport, network/provider calls or external actions are
sent or made (notification_sent=False, email_sent=False, external_calls=0).
Business calendars are explicit fixed-offset weekly schedules with holiday
dates (no DST/IANA database lookup and no invented customer commitments;
omitting a calendar means a 24x7 UTC calendar). **NOT YET READY FOR PILOTS**
retained.

Public contract:
- Constants: ``POLICIES_TABLE='pilot_support_sla_policies'``,
  ``ESCALATIONS_TABLE='pilot_support_sla_escalations'``,
  ``POLICY_ID_PREFIX='sla_'``, ``POLICY_ID_PATTERN=r'^sla_[0-9a-f]{24}$'``,
  ``TICKET_PRIORITIES=('low','normal','high','urgent')``,
  ``TICKET_STATUSES=('open','triaged','in_progress','waiting','resolved',
  'closed')``, ``TERMINAL_STATUSES=('resolved','closed')``,
  ``TRACKS=('first_response','resolution')``,
  ``ESCALATION_STATES=('at_risk','breached')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_EVENTS_PER_TENANT=5000``,
  ``HARD_MAX_EVENTS_PER_TENANT=20000``,
  ``MAX_TARGET_SECONDS=31536000``, ``DEFAULT_LIST_LIMIT=200``,
  ``MAX_LIST_LIMIT=500``, ``MAX_LIST_OFFSET=100000``,
  ``REDACTED='[REDACTED]'``.
- ``BusinessCalendar(weekly_hours=None, *, utc_offset_minutes=0,
  holidays=())`` validates a fixed-offset weekly schedule. ``weekly_hours`` is
  a mapping of weekday 0..6 (Monday=0) to up to 8 non-overlapping
  ``[start,end]``/``{'start','end'}`` intervals in local ``HH:MM`` time with
  optional end ``24:00``; omitted weekdays are closed; at least one weekly
  interval is required. ``holidays`` is a bounded iterable of unique local
  ``YYYY-MM-DD`` dates. ``None`` weekly hours means all seven days
  ``00:00-24:00``. ``to_dict()`` returns canonical JSON-safe keys
  ``utc_offset_minutes``, ``weekly_hours`` mapped by ``'0'..'6'`` to sorted
  ``{'start','end'}`` lists and sorted ``holidays``. Zero/negative/too-large
  offsets, malformed times/dates, overlaps and unknown keys raise fixed
  secret-free validation errors.
- ``PilotSupportSlaStore(path, *, now=None, id_generator=None,
  max_events_per_tenant=5000)`` (aliases ``PilotSupportSlaRegistry``,
  ``SupportSlaRegistry``, ``SupportSlaStore``) stores policies in private
  SQLite table ``pilot_support_sla_policies`` and append-only escalation events
  in ``pilot_support_sla_escalations`` via ``prepare_private_sqlite`` (0600
  file / 0700 directory, ``:memory:``, context manager, idempotent close;
  invalid/empty/directory/symlink/blocker paths rejected before touching
  parents; closed stores refuse work). Existing private ``pilot.sqlite3`` may
  be passed in coordinated wiring so backup/restore sets include both tables
  without another DB file. SQLite triggers retain policies (no delete API),
  protect immutable policy identity/created fields and require revision + 1 per
  update, and reject escalation UPDATE/DELETE.
- ``set_policy(tenant_id, priority, *, first_response_target_seconds,
  resolution_target_seconds, calendar=None, at_risk_seconds=None, actor=None,
  actor_role='admin', at=None, policy_id=None, **extra)``: admin-gated
  (``actor_role`` in admin/member; member raises fixed 403
  ``'Admin role is required'``), validates clean tenant/priority/positive
  integer targets (resolution >= first response, both <= one year), optional
  non-negative ``at_risk_seconds`` <= min target (default
  ``min(first, resolution) // 5``), bounded calendar (``BusinessCalendar``,
  mapping or ``None``), bounded actor (default ``system``; secret/PII/URL-like
  actor stored ``'[REDACTED]'``), injected clock or explicit aware UTC ``at``,
  optional deterministic ``sla_<24hex>`` policy id and rejects extra fields
  ``'Unsupported fields are not accepted'``. Upserts one policy per
  tenant+priority: unchanged config is an idempotent no-op (no revision bump);
  changes bump revision/update metadata; explicit policy-id collisions raise
  fixed 409 ``'Policy already exists'``. Policies carry fixed keys
  ``policy_id``, ``tenant_id``, ``priority``,
  ``first_response_target_seconds``, ``resolution_target_seconds``,
  ``at_risk_seconds``, ``calendar``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``revision``, ``record_source``,
  ``notification_sent=False``, ``email_sent=False``, ``external_calls=0``.
  ``get_policy(tenant_id, priority)`` returns public policy or ``None`` for
  missing/foreign; ``list_policies(tenant_id, *, limit=200, offset=0)`` lists
  own-tenant policies in priority order bounded by validated pagination.
- Ticket-shaped records passed to evaluation are mappings with required
  ``ticket_id`` (safe bounded identifier; A446 ``tkt_...`` accepted),
  ``priority``, ``status`` and timezone-aware ``created_at``; optional own
  ``tenant_id`` (must equal the method tenant), optional
  ``first_response_at``/``responded_at`` and optional ``resolved_at``/
  ``closed_at``. Unknown/label fields are ignored and never echoed/stored.
  Malformed, foreign-tenant, conflicting, future or reversed timestamps raise
  fixed non-echoing 422 errors.
- Pure deterministic evaluation at one explicit aware UTC ``at`` or injected
  clock instant: deadlines are computed by adding target seconds of business
  time from ``created_at`` across the policy calendar (holidays/weekly closed
  periods skipped; exact boundaries preserved). For each track
  (``first_response`` then ``resolution``):
  * completed timestamp: state ``met`` if completion <= due instant, else
    ``breached`` (strictly past due instant; equality met);
  * active ticket with no completion: state ``breached`` if evaluation instant
    > due instant, ``at_risk`` if evaluation instant is at/before due and
    remaining business microseconds <= ``at_risk_seconds`` (including exact
    due instant with zero remaining), else ``on_track``;
  * terminal (resolved/closed) ticket with no timestamp for that track:
    ``not_tracked`` (no invented completion).
  Public track keys: ``target_seconds``, ``at_risk_seconds``, ``due_at``,
  ``completed_at``, ``is_completed``, ``elapsed_business_seconds``,
  ``remaining_business_seconds`` (whole seconds floored; state comparisons use
  exact microseconds), ``state``, ``is_on_track``, ``is_at_risk``,
  ``is_breached``, ``is_met``, ``is_not_tracked`` and
  ``escalation_recommended``. Public ticket evaluation keys: ``tenant_id``,
  ``ticket_id``, ``priority``, ``status``, ``policy_id``,
  ``policy_revision``, ``created_at``, ``evaluated_at``, ``first_response``,
  ``resolution``, ``overall_state`` (breached > at_risk > met > on_track >
  not_tracked), ``is_breached``, ``is_at_risk``, ``is_on_track``, ``is_met``,
  ``is_not_tracked``, ``escalation_required``, ``escalation_tracks`` (ordered
  track/state summaries), ``record_source``, ``notification_sent=False``,
  ``email_sent=False``, ``external_calls=0``.
- ``evaluate_ticket(tenant_id, ticket, *, at=None)`` returns one public
  evaluation; ``evaluate_tickets(tenant_id, tickets, *, at=None)`` accepts a
  bounded list/tuple (<=500 unique tickets), uses one evaluated instant,
  returns ``{'items','count','evaluated_at','summary','record_source',
  'notification_sent': False,'email_sent': False,'external_calls': 0}`` with
  items sorted by ``ticket_id`` and summary totals for overall states,
  breached, at_risk and escalation_required. Missing/foreign priority policy
  raises fixed 404 ``'SLA policy not found'``. Evaluation is read-only.
- ``record_escalations(tenant_id, tickets, *, actor=None, at=None)`` performs
  the same evaluation and atomically appends one immutable escalation event per
  breached/at-risk track (evaluated instant, due/completed instants, policy
  id/revision, priority, track, state, redacted actor and fixed structural
  detail only; never ticket labels/comments/secrets) inside ``BEGIN IMMEDIATE``.
  Per-tenant event cap is enforced transactionally (overflow rolls back all
  writes and raises fixed 409 ``'SLA escalation limit reached for this
  tenant'``). Returns evaluation fields plus ``events`` and
  ``recorded_count``; zero escalations append nothing.
- ``list_escalations(tenant_id, *, ticket_id=None, track=None, state=None,
  priority=None, limit=200, offset=0)`` (aliases ``list_events``,
  ``list_history``, ``list_audit``, ``escalation_history``) returns own-tenant
  chronological append-only events with fixed keys ``event_id``, ``tenant_id``,
  ``policy_id``, ``ticket_id``, ``priority``, ``track``, ``state``,
  ``evaluated_at``, ``due_at``, ``completed_at``, ``policy_revision``,
  ``actor``, ``detail``, ``record_source``, ``notification_sent=False``,
  ``email_sent=False`` and ``external_calls=0``. Strict tenant isolation;
  foreign/missing policies are not visible; no notification/email/mail
  transport, scheduler, provider or external call exists.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time as dt_time, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

POLICIES_TABLE = 'pilot_support_sla_policies'
ESCALATIONS_TABLE = 'pilot_support_sla_escalations'
POLICY_ID_PREFIX = 'sla_'
POLICY_ID_PATTERN = r'^sla_[0-9a-f]{24}$'
TICKET_PRIORITIES = ('low', 'normal', 'high', 'urgent')
TICKET_STATUSES = ('open', 'triaged', 'in_progress', 'waiting', 'resolved',
                   'closed')
TERMINAL_STATUSES = ('resolved', 'closed')
TRACKS = ('first_response', 'resolution')
ESCALATION_STATES = ('at_risk', 'breached')
OVERALL_STATES = ('on_track', 'at_risk', 'breached', 'met', 'not_tracked')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_EVENTS_PER_TENANT = 5000
HARD_MAX_EVENTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
MAX_TICKET_ID_CHARS = 128
MAX_TARGET_SECONDS = 31536000  # 365 days of business seconds
MAX_CALENDAR_SCAN_DAYS = 3660  # ten-year deterministic bound
MAX_INTERVALS_PER_DAY = 8
MAX_HOLIDAYS = 1000
MIN_UTC_OFFSET_MINUTES = -720
MAX_UTC_OFFSET_MINUTES = 840
MAX_TICKETS_PER_EVALUATION = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_POLICY_ID_RE = re.compile(POLICY_ID_PATTERN)
_TICKET_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_TIME_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_support_sla_policies (
    tenant_id TEXT NOT NULL,
    priority TEXT NOT NULL
        CHECK(priority IN ('low','normal','high','urgent')),
    policy_id TEXT NOT NULL,
    first_response_target_seconds INTEGER NOT NULL
        CHECK(first_response_target_seconds >= 1),
    resolution_target_seconds INTEGER NOT NULL
        CHECK(resolution_target_seconds >= first_response_target_seconds),
    at_risk_seconds INTEGER NOT NULL CHECK(at_risk_seconds >= 0),
    calendar_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, priority),
    UNIQUE(tenant_id, policy_id)
);
CREATE TABLE IF NOT EXISTS pilot_support_sla_escalations (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    priority TEXT NOT NULL
        CHECK(priority IN ('low','normal','high','urgent')),
    track TEXT NOT NULL
        CHECK(track IN ('first_response','resolution')),
    state TEXT NOT NULL CHECK(state IN ('at_risk','breached')),
    evaluated_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    completed_at TEXT,
    policy_revision INTEGER NOT NULL CHECK(policy_revision >= 1),
    actor TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_sla_escalations_tenant
    ON pilot_support_sla_escalations(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_support_sla_escalations_ticket
    ON pilot_support_sla_escalations(tenant_id, ticket_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_sla_policies_no_delete
    BEFORE DELETE ON pilot_support_sla_policies
    BEGIN SELECT RAISE(ABORT, 'pilot support SLA policies are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_sla_policies_immutable
    BEFORE UPDATE ON pilot_support_sla_policies
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.priority IS NOT OLD.priority
      OR NEW.policy_id IS NOT OLD.policy_id
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot support SLA policy identity is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_sla_escalations_no_update
    BEFORE UPDATE ON pilot_support_sla_escalations
    BEGIN SELECT RAISE(ABORT, 'pilot support SLA escalation events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_sla_escalations_no_delete
    BEFORE DELETE ON pilot_support_sla_escalations
    BEGIN SELECT RAISE(ABORT, 'pilot support SLA escalation events are append-only'); END;
"""


class SupportSlaError(ValueError):
    """Fixed, secret-free support SLA error base."""

    status = 400
    code = 'support_sla_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SupportSlaValidationError(SupportSlaError):
    status = 422
    code = 'support_sla_validation_error'


class SupportSlaAuthorizationError(SupportSlaError):
    status = 403
    code = 'support_sla_admin_required'


class SupportSlaNotFoundError(SupportSlaError):
    status = 404
    code = 'support_sla_not_found'


class SupportSlaConflictError(SupportSlaError):
    status = 409
    code = 'support_sla_conflict'


class SupportSlaLimitError(SupportSlaError):
    status = 409
    code = 'support_sla_limit_reached'


class SupportSlaStorageError(SupportSlaError):
    status = 503
    code = 'support_sla_storage_unavailable'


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
        raise SupportSlaValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise SupportSlaValidationError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SupportSlaValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SupportSlaValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SupportSlaValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_priority(value):
    if not isinstance(value, str) or value not in TICKET_PRIORITIES:
        raise SupportSlaValidationError(
            'priority must be one of: ' + ', '.join(TICKET_PRIORITIES))
    return value


def _clean_ticket_status(value):
    if not isinstance(value, str) or value not in TICKET_STATUSES:
        raise SupportSlaValidationError(
            'status must be one of: ' + ', '.join(TICKET_STATUSES))
    return value


def _clean_policy_id(value):
    if not isinstance(value, str) or _POLICY_ID_RE.fullmatch(value) is None:
        raise SupportSlaValidationError('policy_id is invalid')
    return value


def _clean_ticket_id(value):
    if (not isinstance(value, str)
            or len(value) > MAX_TICKET_ID_CHARS
            or _TICKET_ID_RE.fullmatch(value) is None
            or _contains_sensitive(value)):
        raise SupportSlaValidationError('ticket_id is invalid')
    return value


def _clean_actor_role(value):
    if value not in ('admin', 'member') or not isinstance(value, str):
        raise SupportSlaValidationError(
            'actor_role must be one of: admin, member')
    return value


def _require_admin(actor_role):
    actor_role = _clean_actor_role(actor_role)
    if actor_role != 'admin':
        raise SupportSlaAuthorizationError('Admin role is required')
    return actor_role


def _clean_target(value, label):
    if type(value) is not int or not 1 <= value <= MAX_TARGET_SECONDS:
        raise SupportSlaValidationError(
            f'{label} must be an integer from 1 to {MAX_TARGET_SECONDS}')
    return value


def _clean_at_risk(value, first_response, resolution):
    limit = min(first_response, resolution)
    if value is None:
        return limit // 5
    if type(value) is not int or not 0 <= value <= limit:
        raise SupportSlaValidationError(
            f'at_risk_seconds must be an integer from 0 to {limit}')
    return value


def _clean_filter(value, allowlist, label):
    if not isinstance(value, str) or value not in allowlist:
        raise SupportSlaValidationError(
            label + ' must be one of: ' + ', '.join(allowlist))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SupportSlaValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SupportSlaValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SupportSlaValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SupportSlaValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SupportSlaValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise SupportSlaValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SupportSlaValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise SupportSlaValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SupportSlaValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SupportSlaValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _parse_time(value, *, allow_end_24):
    if not isinstance(value, str):
        raise SupportSlaValidationError(
            'calendar business interval is invalid')
    if value == '24:00' and allow_end_24:
        return 1440
    match = _TIME_RE.fullmatch(value)
    if match is None:
        raise SupportSlaValidationError(
            'calendar business interval is invalid')
    return int(match.group(1)) * 60 + int(match.group(2))


def _format_time(minutes):
    if minutes == 1440:
        return '24:00'
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def _clean_weekday(value):
    if type(value) is int and 0 <= value <= 6:
        return value
    if isinstance(value, str) and value in tuple(str(i) for i in range(7)):
        return int(value)
    raise SupportSlaValidationError('calendar weekday is invalid')


def _normalise_interval(interval):
    if isinstance(interval, Mapping):
        if set(interval) != {'start', 'end'}:
            raise SupportSlaValidationError(
                'calendar business interval is invalid')
        start_raw, end_raw = interval['start'], interval['end']
    elif isinstance(interval, (list, tuple)) and len(interval) == 2:
        start_raw, end_raw = interval
    else:
        raise SupportSlaValidationError(
            'calendar business interval is invalid')
    start = _parse_time(start_raw, allow_end_24=False)
    end = _parse_time(end_raw, allow_end_24=True)
    if end <= start:
        raise SupportSlaValidationError(
            'calendar business interval is invalid')
    return start, end


def _normalise_weekly(weekly_hours):
    days = [[] for _ in range(7)]
    if weekly_hours is None:
        return tuple(((0, 1440),) for _ in range(7))
    if not isinstance(weekly_hours, Mapping):
        raise SupportSlaValidationError('calendar weekly_hours is invalid')
    seen = set()
    for raw_day, raw_intervals in weekly_hours.items():
        day = _clean_weekday(raw_day)
        if day in seen:
            raise SupportSlaValidationError('calendar weekday is duplicated')
        seen.add(day)
        if not isinstance(raw_intervals, (list, tuple)):
            raise SupportSlaValidationError(
                'calendar weekly_hours is invalid')
        if len(raw_intervals) > MAX_INTERVALS_PER_DAY:
            raise SupportSlaValidationError(
                'calendar has too many intervals for one weekday')
        intervals = sorted(
            _normalise_interval(item) for item in raw_intervals)
        for previous, current in zip(intervals, intervals[1:]):
            if current[0] < previous[1]:
                raise SupportSlaValidationError(
                    'calendar business intervals overlap')
        days[day] = intervals
    if not any(days):
        raise SupportSlaValidationError(
            'Business calendar must include at least one weekly business '
            'interval')
    return tuple(tuple(intervals) for intervals in days)


def _normalise_holidays(holidays):
    if holidays is None:
        return ()
    if isinstance(holidays, (str, bytes)) or not isinstance(
            holidays, (list, tuple, set, frozenset)):
        raise SupportSlaValidationError('calendar holidays are invalid')
    if len(holidays) > MAX_HOLIDAYS:
        raise SupportSlaValidationError('calendar has too many holidays')
    cleaned = set()
    for value in holidays:
        if (not isinstance(value, str)
                or _DATE_RE.fullmatch(value) is None):
            raise SupportSlaValidationError('calendar holidays are invalid')
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError, OverflowError):
            raise SupportSlaValidationError(
                'calendar holidays are invalid') from None
        if parsed.isoformat() != value:
            raise SupportSlaValidationError('calendar holidays are invalid')
        cleaned.add(parsed)
    return tuple(sorted(cleaned))


class BusinessCalendar:
    """Validated fixed-offset weekly business-hours calendar."""

    def __init__(self, weekly_hours=None, *, utc_offset_minutes=0,
                 holidays=()):
        if (type(utc_offset_minutes) is not int
                or not MIN_UTC_OFFSET_MINUTES <= utc_offset_minutes
                <= MAX_UTC_OFFSET_MINUTES):
            raise SupportSlaValidationError(
                'calendar utc_offset_minutes must be an integer from '
                f'{MIN_UTC_OFFSET_MINUTES} to {MAX_UTC_OFFSET_MINUTES}')
        self.utc_offset_minutes = utc_offset_minutes
        self._weekly = _normalise_weekly(weekly_hours)
        self._holidays = frozenset(_normalise_holidays(holidays))

    @property
    def weekly_hours(self):
        return {
            str(day): [
                {'start': _format_time(start), 'end': _format_time(end)}
                for start, end in self._weekly[day]
            ]
            for day in range(7)
        }

    @property
    def holidays(self):
        return [day.isoformat() for day in sorted(self._holidays)]

    def to_dict(self):
        return {
            'utc_offset_minutes': self.utc_offset_minutes,
            'weekly_hours': self.weekly_hours,
            'holidays': self.holidays,
        }

    def _tz(self):
        return timezone(timedelta(minutes=self.utc_offset_minutes))


def _coerce_calendar(value):
    if value is None:
        return BusinessCalendar()
    if isinstance(value, BusinessCalendar):
        return value
    if not isinstance(value, Mapping):
        raise SupportSlaValidationError('calendar is invalid')
    unknown = set(value) - {
        'utc_offset_minutes', 'weekly_hours', 'holidays'}
    if unknown:
        raise SupportSlaValidationError('calendar contains unsupported keys')
    return BusinessCalendar(
        value.get('weekly_hours'),
        utc_offset_minutes=value.get('utc_offset_minutes', 0),
        holidays=value.get('holidays', ()))


def _us(delta):
    return ((delta.days * 86400 + delta.seconds) * 1000000
            + delta.microseconds)


def _calendar_windows(calendar, start, end):
    """Yield (window_start, window_end) UTC overlaps for <= horizon range."""
    if end <= start:
        return
    tz = calendar._tz()
    local_start = start.astimezone(tz).date()
    local_end = end.astimezone(tz).date()
    if (local_end - local_start).days > MAX_CALENDAR_SCAN_DAYS:
        raise SupportSlaValidationError(
            'Timestamp range exceeds supported calendar horizon')
    day = local_start
    while day <= local_end:
        if day not in calendar._holidays:
            midnight_local = datetime.combine(
                day, dt_time(0, 0, 0), tzinfo=tz)
            midnight_utc = midnight_local.astimezone(timezone.utc)
            for start_min, end_min in calendar._weekly[day.weekday()]:
                window_start = midnight_utc + timedelta(minutes=start_min)
                window_end = midnight_utc + timedelta(minutes=end_min)
                low = max(start, window_start)
                high = min(end, window_end)
                if high > low:
                    yield low, high
        day += timedelta(days=1)


def _business_us_between(start, end, calendar):
    if end <= start:
        return 0
    total = 0
    for low, high in _calendar_windows(calendar, start, end):
        total += _us(high - low)
    return total


def _add_business_seconds(start, seconds, calendar):
    remaining = seconds * 1000000
    tz = calendar._tz()
    day = start.astimezone(tz).date()
    for _ in range(MAX_CALENDAR_SCAN_DAYS + 1):
        if day not in calendar._holidays:
            midnight_local = datetime.combine(
                day, dt_time(0, 0, 0), tzinfo=tz)
            midnight_utc = midnight_local.astimezone(timezone.utc)
            for start_min, end_min in calendar._weekly[day.weekday()]:
                window_start = midnight_utc + timedelta(minutes=start_min)
                window_end = midnight_utc + timedelta(minutes=end_min)
                if window_end <= start:
                    continue
                cursor = max(start, window_start)
                available = _us(window_end - cursor)
                if available <= 0:
                    continue
                if remaining <= available:
                    return cursor + timedelta(microseconds=remaining)
                remaining -= available
        day += timedelta(days=1)
    raise SupportSlaValidationError(
        'Business calendar cannot satisfy target within supported horizon')


def _clean_ticket(tenant_id, ticket, moment):
    if not isinstance(ticket, Mapping):
        raise SupportSlaValidationError('ticket must be a mapping')
    if 'tenant_id' in ticket and ticket['tenant_id'] is not None:
        if ticket['tenant_id'] != tenant_id:
            raise SupportSlaValidationError(
                'Ticket tenant does not match tenant_id')
    ticket_id = _clean_ticket_id(ticket.get('ticket_id'))
    priority = _clean_priority(ticket.get('priority'))
    status = _clean_ticket_status(ticket.get('status'))
    created = _coerce_instant(ticket.get('created_at'), 'created_at')
    if created > moment:
        raise SupportSlaValidationError(
            'created_at must not be after the evaluation time')

    first_values = []
    for key in ('first_response_at', 'responded_at'):
        if key in ticket and ticket[key] is not None:
            first_values.append(
                _coerce_instant(ticket[key], 'first_response_at'))
    if len(first_values) == 2 and first_values[0] != first_values[1]:
        raise SupportSlaValidationError(
            'First response timestamps conflict')
    first_response = first_values[0] if first_values else None
    if first_response is not None:
        if first_response < created:
            raise SupportSlaValidationError(
                'first_response_at must not be before created_at')
        if first_response > moment:
            raise SupportSlaValidationError(
                'first_response_at must not be after the evaluation time')

    resolved = None
    closed = None
    if 'resolved_at' in ticket and ticket['resolved_at'] is not None:
        resolved = _coerce_instant(ticket['resolved_at'], 'resolved_at')
    if 'closed_at' in ticket and ticket['closed_at'] is not None:
        closed = _coerce_instant(ticket['closed_at'], 'closed_at')
    if resolved is not None:
        if resolved < created:
            raise SupportSlaValidationError(
                'resolved_at must not be before created_at')
        if resolved > moment:
            raise SupportSlaValidationError(
                'resolved_at must not be after the evaluation time')
    if closed is not None:
        if closed < created:
            raise SupportSlaValidationError(
                'closed_at must not be before created_at')
        if closed > moment:
            raise SupportSlaValidationError(
                'closed_at must not be after the evaluation time')
    if (resolved is not None and closed is not None
            and closed < resolved):
        raise SupportSlaValidationError(
            'closed_at must not be before resolved_at')
    completion = resolved if resolved is not None else closed
    return {
        'ticket_id': ticket_id,
        'priority': priority,
        'status': status,
        'created': created,
        'first_response': first_response,
        'completion': completion,
    }


def _evaluate_track(created, completed, state_override, *, target_seconds,
                    at_risk_seconds, moment, calendar):
    due_at = _add_business_seconds(created, target_seconds, calendar)
    if completed is not None:
        elapsed_us = _business_us_between(created, completed, calendar)
        state = 'breached' if completed > due_at else 'met'
        remaining_us = 0
    elif state_override == 'not_tracked':
        elapsed_us = 0
        remaining_us = 0
        state = 'not_tracked'
    else:
        elapsed_us = _business_us_between(created, moment, calendar)
        if moment > due_at:
            remaining_us = 0
            state = 'breached'
        elif moment == due_at:
            remaining_us = 0
            state = 'at_risk'
        else:
            remaining_us = _business_us_between(moment, due_at, calendar)
            if remaining_us <= at_risk_seconds * 1000000:
                state = 'at_risk'
            else:
                state = 'on_track'
    return {
        'target_seconds': target_seconds,
        'at_risk_seconds': at_risk_seconds,
        'due_at': _iso(due_at),
        'completed_at': (
            None if completed is None else _iso(completed)),
        'is_completed': completed is not None,
        'elapsed_business_seconds': int(elapsed_us // 1000000),
        'remaining_business_seconds': int(remaining_us // 1000000),
        'state': state,
        'is_on_track': state == 'on_track',
        'is_at_risk': state == 'at_risk',
        'is_breached': state == 'breached',
        'is_met': state == 'met',
        'is_not_tracked': state == 'not_tracked',
        'escalation_recommended': state in ESCALATION_STATES,
    }


def _evaluate_one(tenant_id, parsed, policy, moment):
    calendar = policy['_calendar_obj']
    terminal = parsed['status'] in TERMINAL_STATUSES
    first_override = 'not_tracked' if (
        parsed['first_response'] is None and terminal) else None
    first = _evaluate_track(
        parsed['created'], parsed['first_response'], first_override,
        target_seconds=policy['first_response_target_seconds'],
        at_risk_seconds=policy['at_risk_seconds'], moment=moment,
        calendar=calendar)
    resolution_override = 'not_tracked' if (
        parsed['completion'] is None and terminal) else None
    resolution = _evaluate_track(
        parsed['created'], parsed['completion'], resolution_override,
        target_seconds=policy['resolution_target_seconds'],
        at_risk_seconds=policy['at_risk_seconds'], moment=moment,
        calendar=calendar)
    states = (first['state'], resolution['state'])
    if 'breached' in states:
        overall = 'breached'
    elif 'at_risk' in states:
        overall = 'at_risk'
    elif all(state in ('met', 'not_tracked') for state in states) and any(
            state == 'met' for state in states):
        overall = 'met'
    elif 'on_track' in states:
        overall = 'on_track'
    else:
        overall = 'not_tracked'
    escalation_tracks = []
    for name, track in (('first_response', first), ('resolution', resolution)):
        if track['escalation_recommended']:
            escalation_tracks.append({
                'track': name,
                'state': track['state'],
                'due_at': track['due_at'],
                'completed_at': track['completed_at'],
            })
    return {
        'tenant_id': tenant_id,
        'ticket_id': parsed['ticket_id'],
        'priority': parsed['priority'],
        'status': parsed['status'],
        'policy_id': policy['policy_id'],
        'policy_revision': policy['revision'],
        'created_at': _iso(parsed['created']),
        'evaluated_at': _iso(moment),
        'first_response': first,
        'resolution': resolution,
        'overall_state': overall,
        'is_breached': overall == 'breached',
        'is_at_risk': overall == 'at_risk',
        'is_on_track': overall == 'on_track',
        'is_met': overall == 'met',
        'is_not_tracked': overall == 'not_tracked',
        'escalation_required': bool(escalation_tracks),
        'escalation_tracks': escalation_tracks,
        'record_source': RECORD_SOURCE,
        'notification_sent': False,
        'email_sent': False,
        'external_calls': 0,
    }


def _summary(items):
    by_state = {state: 0 for state in OVERALL_STATES}
    for item in items:
        by_state[item['overall_state']] += 1
    return {
        'total': len(items),
        'by_state': by_state,
        'breached': sum(1 for item in items if item['is_breached']),
        'at_risk': sum(1 for item in items if item['is_at_risk']),
        'escalation_required': sum(
            1 for item in items if item['escalation_required']),
    }


class PilotSupportSlaStore:
    """Private SQLite-backed tenant support-ticket SLA policy/escalation store."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_events_per_tenant=DEFAULT_MAX_EVENTS_PER_TENANT):
        if now is not None and not callable(now):
            raise SupportSlaValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SupportSlaValidationError('id_generator must be callable')
        if (type(max_events_per_tenant) is not int
                or not 1 <= max_events_per_tenant
                <= HARD_MAX_EVENTS_PER_TENANT):
            raise SupportSlaValidationError(
                'max_events_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_EVENTS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_events_per_tenant = max_events_per_tenant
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
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None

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
            raise SupportSlaStorageError('SLA registry storage unavailable')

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
            raise SupportSlaValidationError(
                'SLA registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'SLA registry clock')
        except SupportSlaValidationError:
            raise SupportSlaValidationError(
                'SLA registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_policy_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = POLICY_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(POLICY_ID_PREFIX)
                except Exception:
                    raise SupportSlaValidationError(
                        'SLA policy id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _POLICY_ID_RE.fullmatch(candidate) is None):
                    raise SupportSlaValidationError(
                        'SLA policy id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {POLICIES_TABLE}'
                ' WHERE tenant_id=? AND policy_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise SupportSlaStorageError('Could not allocate SLA policy id')

    def _fetch_policy_row_locked(self, tenant_id, priority):
        try:
            return self._db.execute(
                f'SELECT * FROM {POLICIES_TABLE}'
                ' WHERE tenant_id=? AND priority=?',
                (tenant_id, priority)).fetchone()
        except sqlite3.Error:
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None

    def _fetch_policy_rows_locked(self, tenant_id):
        try:
            rows = self._db.execute(
                f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                (tenant_id,)).fetchall()
            rows_by_priority = {}
            for row in rows:
                public = self._policy_public(row)
                public['_calendar_obj'] = _coerce_calendar(public['calendar'])
                rows_by_priority[row['priority']] = public
            return rows_by_priority
        except SupportSlaError:
            raise
        except sqlite3.Error:
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None

    @staticmethod
    def _policy_public(row):
        try:
            calendar = json.loads(row['calendar_json'])
        except (TypeError, ValueError):
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None
        if not isinstance(calendar, dict):
            raise SupportSlaStorageError(
                'SLA registry storage unavailable')
        return {
            'policy_id': row['policy_id'],
            'tenant_id': row['tenant_id'],
            'priority': row['priority'],
            'first_response_target_seconds': int(
                row['first_response_target_seconds']),
            'resolution_target_seconds': int(
                row['resolution_target_seconds']),
            'at_risk_seconds': int(row['at_risk_seconds']),
            'calendar': calendar,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'notification_sent': False,
            'email_sent': False,
            'external_calls': 0,
        }

    def set_policy(self, tenant_id, priority, *,
                   first_response_target_seconds,
                   resolution_target_seconds, calendar=None,
                   at_risk_seconds=None, actor=None, actor_role='admin',
                   at=None, policy_id=None, **extra):
        """Create/update one tenant priority SLA policy (admin gated)."""
        if extra:
            raise SupportSlaValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        priority = _clean_priority(priority)
        first = _clean_target(
            first_response_target_seconds,
            'first_response_target_seconds')
        resolution = _clean_target(
            resolution_target_seconds, 'resolution_target_seconds')
        if resolution < first:
            raise SupportSlaValidationError(
                'resolution_target_seconds must be greater than or equal to '
                'first_response_target_seconds')
        at_risk = _clean_at_risk(at_risk_seconds, first, resolution)
        calendar_obj = _coerce_calendar(calendar)
        calendar_dict = calendar_obj.to_dict()
        calendar_json = _canonical_json(calendar_dict)
        _require_admin(actor_role)
        actor = _clean_actor(actor)
        explicit_id = (
            None if policy_id is None else _clean_policy_id(policy_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_policy_row_locked(tenant_id, priority)
                if existing is not None:
                    if (explicit_id is not None
                            and explicit_id != existing['policy_id']):
                        self._rollback_quietly()
                        raise SupportSlaConflictError(
                            'Policy already exists')
                    unchanged = (
                        int(existing['first_response_target_seconds']) == first
                        and int(existing['resolution_target_seconds'])
                        == resolution
                        and int(existing['at_risk_seconds']) == at_risk
                        and existing['calendar_json'] == calendar_json)
                    if unchanged:
                        self._rollback_quietly()
                        return self._policy_public(existing)
                    revision = int(existing['revision']) + 1
                    self._db.execute(
                        f'UPDATE {POLICIES_TABLE} SET'
                        ' first_response_target_seconds=?,'
                        ' resolution_target_seconds=?, at_risk_seconds=?,'
                        ' calendar_json=?, updated_at=?, updated_by=?,'
                        ' revision=? WHERE tenant_id=? AND priority=?',
                        (first, resolution, at_risk, calendar_json, at_iso,
                         actor, revision, tenant_id, priority))
                    row = self._fetch_policy_row_locked(tenant_id, priority)
                    self._db.commit()
                else:
                    if explicit_id is not None:
                        collision = self._db.execute(
                            f'SELECT 1 FROM {POLICIES_TABLE}'
                            ' WHERE tenant_id=? AND policy_id=?',
                            (tenant_id, explicit_id)).fetchone()
                        if collision is not None:
                            self._rollback_quietly()
                            raise SupportSlaConflictError(
                                'Policy already exists')
                        allocated_id = explicit_id
                    else:
                        allocated_id = self._new_policy_id_locked(tenant_id)
                    self._db.execute(
                        f'INSERT INTO {POLICIES_TABLE}('
                        ' tenant_id, priority, policy_id,'
                        ' first_response_target_seconds,'
                        ' resolution_target_seconds, at_risk_seconds,'
                        ' calendar_json, created_at, created_by, updated_at,'
                        ' updated_by, revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,1)',
                        (tenant_id, priority, allocated_id, first, resolution,
                         at_risk, calendar_json, at_iso, actor, at_iso, actor))
                    row = self._fetch_policy_row_locked(tenant_id, priority)
                    self._db.commit()
            except SupportSlaError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportSlaStorageError(
                    'SLA registry storage unavailable') from None
            if row is None:
                raise SupportSlaStorageError(
                    'SLA registry storage unavailable')
            return self._policy_public(row)

    def get_policy(self, tenant_id, priority):
        """Return one own-tenant priority policy or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        priority = _clean_priority(priority)
        with self._lock:
            self._require_open()
            row = self._fetch_policy_row_locked(tenant_id, priority)
            return None if row is None else self._policy_public(row)

    def list_policies(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant policies in priority order with pagination."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        rank = {name: index for index, name in enumerate(TICKET_PRIORITIES)}
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SupportSlaStorageError(
                    'SLA registry storage unavailable') from None
            ordered = sorted(rows, key=lambda row: rank[row['priority']])
            page = ordered[offset:offset + limit]
            items = [self._policy_public(row) for row in page]
            return {'items': items, 'count': len(items)}

    def _evaluate_locked(self, tenant_id, tickets, moment):
        if not isinstance(tickets, (list, tuple)):
            raise SupportSlaValidationError(
                'tickets must be a list or tuple')
        if len(tickets) > MAX_TICKETS_PER_EVALUATION:
            raise SupportSlaValidationError(
                'tickets must contain at most '
                f'{MAX_TICKETS_PER_EVALUATION} records')
        policies = self._fetch_policy_rows_locked(tenant_id)
        parsed_tickets = []
        seen = set()
        for ticket in tickets:
            parsed = _clean_ticket(tenant_id, ticket, moment)
            if parsed['ticket_id'] in seen:
                raise SupportSlaValidationError(
                    'Duplicate ticket_id in tickets')
            seen.add(parsed['ticket_id'])
            parsed_tickets.append(parsed)
        for parsed in parsed_tickets:
            if parsed['priority'] not in policies:
                raise SupportSlaNotFoundError('SLA policy not found')
        items = []
        for parsed in sorted(parsed_tickets, key=lambda row: row['ticket_id']):
            items.append(_evaluate_one(
                tenant_id, parsed, policies[parsed['priority']], moment))
        return items

    def evaluate_ticket(self, tenant_id, ticket, *, at=None):
        """Evaluate one ticket-shaped record against own policy (read-only)."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            items = self._evaluate_locked(tenant_id, [ticket], moment)
            return items[0]

    def evaluate_tickets(self, tenant_id, tickets, *, at=None):
        """Evaluate bounded ticket-shaped records at one instant (read-only)."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            items = self._evaluate_locked(tenant_id, tickets, moment)
            return {
                'items': items,
                'count': len(items),
                'evaluated_at': _iso(moment),
                'summary': _summary(items),
                'record_source': RECORD_SOURCE,
                'notification_sent': False,
                'email_sent': False,
                'external_calls': 0,
            }

    def _append_escalations_locked(self, tenant_id, items, actor, moment):
        try:
            existing_row = self._db.execute(
                f'SELECT COUNT(*) FROM {ESCALATIONS_TABLE}'
                ' WHERE tenant_id=?', (tenant_id,)).fetchone()
            existing = int(existing_row[0])
            planned = [
                (item, track)
                for item in items
                for track in item['escalation_tracks']
            ]
            if existing + len(planned) > self.max_events_per_tenant:
                raise SupportSlaLimitError(
                    'SLA escalation limit reached for this tenant')
            event_iso = _iso(moment)
            events = []
            for item, track_summary in planned:
                track_name = track_summary['track']
                track = item[track_name]
                detail = {
                    'policy_revision': item['policy_revision'],
                    'target_seconds': track['target_seconds'],
                    'at_risk_seconds': track['at_risk_seconds'],
                    'state': track_summary['state'],
                    'notification_sent': False,
                }
                cursor = self._db.execute(
                    f'INSERT INTO {ESCALATIONS_TABLE}('
                    ' tenant_id, policy_id, ticket_id, priority, track,'
                    ' state, evaluated_at, due_at, completed_at,'
                    ' policy_revision, actor, detail)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (item['tenant_id'], item['policy_id'], item['ticket_id'],
                     item['priority'], track_name, track_summary['state'],
                     event_iso, track['due_at'], track['completed_at'],
                     item['policy_revision'], actor, _canonical_json(detail)))
                events.append({
                    'event_id': int(cursor.lastrowid),
                    'tenant_id': item['tenant_id'],
                    'policy_id': item['policy_id'],
                    'ticket_id': item['ticket_id'],
                    'priority': item['priority'],
                    'track': track_name,
                    'state': track_summary['state'],
                    'evaluated_at': event_iso,
                    'due_at': track['due_at'],
                    'completed_at': track['completed_at'],
                    'policy_revision': item['policy_revision'],
                    'actor': actor,
                    'detail': detail,
                    'record_source': RECORD_SOURCE,
                    'notification_sent': False,
                    'email_sent': False,
                    'external_calls': 0,
                })
            return events
        except SupportSlaError:
            raise
        except sqlite3.Error:
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None

    def record_escalations(self, tenant_id, tickets, *, actor=None, at=None):
        """Atomically append escalation events for breached/at-risk tracks."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                items = self._evaluate_locked(tenant_id, tickets, moment)
                events = self._append_escalations_locked(
                    tenant_id, items, actor, moment)
                self._db.commit()
            except SupportSlaError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportSlaStorageError(
                    'SLA registry storage unavailable') from None
            return {
                'items': items,
                'count': len(items),
                'events': events,
                'recorded_count': len(events),
                'evaluated_at': _iso(moment),
                'summary': _summary(items),
                'record_source': RECORD_SOURCE,
                'notification_sent': False,
                'email_sent': False,
                'external_calls': 0,
            }

    @staticmethod
    def _escalation_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SupportSlaStorageError(
                'SLA registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SupportSlaStorageError(
                'SLA registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'policy_id': row['policy_id'],
            'ticket_id': row['ticket_id'],
            'priority': row['priority'],
            'track': row['track'],
            'state': row['state'],
            'evaluated_at': row['evaluated_at'],
            'due_at': row['due_at'],
            'completed_at': row['completed_at'],
            'policy_revision': int(row['policy_revision']),
            'actor': row['actor'],
            'detail': detail,
            'record_source': RECORD_SOURCE,
            'notification_sent': False,
            'email_sent': False,
            'external_calls': 0,
        }

    def list_escalations(self, tenant_id, *, ticket_id=None, track=None,
                         state=None, priority=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only escalation events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if ticket_id is not None:
            clauses.append('ticket_id=?')
            params.append(_clean_ticket_id(ticket_id))
        if track is not None:
            clauses.append('track=?')
            params.append(_clean_filter(track, TRACKS, 'track'))
        if state is not None:
            clauses.append('state=?')
            params.append(_clean_filter(
                state, ESCALATION_STATES, 'state'))
        if priority is not None:
            clauses.append('priority=?')
            params.append(_clean_priority(priority))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {ESCALATIONS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SupportSlaStorageError(
                    'SLA registry storage unavailable') from None
            return [self._escalation_public(row) for row in rows]

    list_events = list_escalations
    list_history = list_escalations
    list_audit = list_escalations
    escalation_history = list_escalations


PilotSupportSlaRegistry = PilotSupportSlaStore
SupportSlaRegistry = PilotSupportSlaStore
SupportSlaStore = PilotSupportSlaStore

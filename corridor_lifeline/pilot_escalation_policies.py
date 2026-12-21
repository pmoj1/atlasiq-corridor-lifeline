"""Tenant-scoped pilot escalation policy registry backend (A381).

Audit of existing notification/alert/outbox code before adding this module
(2026-12-21):
- ``pilot_notification_prefs.py`` (A338) stores per-user channel toggles,
  severity floor and quiet-hours dry-run notification decisions. It has no
  tenant escalation policy records, trigger labels, ordered role/delay steps,
  enabled/disabled policy lifecycle or opened-at next-step-due calculation.
  This module composes its ``SEVERITY_LEVELS`` allowlist (re-exported as
  ``SEVERITY_THRESHOLD_LABELS``) rather than duplicating severity levels.
- ``pilot_usage_alerts.py`` (A320) is a pure usage-count threshold alert
  evaluator/planner with dedupe/cooldown state; it stores no escalation
  policy registry, no ordered human role steps/delay minutes and no
  next-step-due schedule. No usage-alert/cooldown logic is duplicated here.
- ``pilot_event_outbox.py`` (A306) is an append-only delivery queue with
  retry/backoff/status transitions; it has no policy definitions, role step
  schedules, enabled/disabled policy lifecycle or opened-at due computation.
  This module queues/sends nothing and performs no notification or paging
  delivery; a future approved sender lane must consume policy data explicitly.
- ``pilot_incidents.py`` (A321) and ``pilot_incident_downtime.py`` (A376) are
  incident records/timers, ``pilot_fuel_thresholds.py``/``pilot_integration_
  health.py`` embed alert escalation counters/flags, and ``pilot_shift_
  roster.py`` stores shifts; none is a tenant escalation-policy step registry.
Repo-wide grep found no existing escalation policy registry and the suggested
paths ``corridor_lifeline/pilot_escalation_policies.py`` +
``tests/test_pilot_escalation_policies.py`` were free on origin. A381 adds ONE
new standalone module + NEW tests only; no existing file is edited.

Public contract (labels only; synthetic/local use; no real paging/delivery):
- Constants: ``ESCALATION_POLICY_FORMAT='atlasiq-pilot-escalation-policy'``,
  ``ESCALATION_POLICY_VERSION=1``, ``POLICY_ID_PREFIX='esp_'``,
  ``SEVERITY_THRESHOLD_LABELS=('debug','info','warning','critical')``
  (imported A338 ``SEVERITY_LEVELS``), ``EVENT_ACTIONS=('policy_created',
  'policy_enabled','policy_disabled')``, ``MAX_STEPS=20``,
  ``MAX_DELAY_MINUTES=43200``.
- ``PilotEscalationPolicyRegistry(path, *, now=None, id_generator=None)``
  (aliases ``EscalationPolicyRegistry``/``EscalationPolicyStore``) stores
  own-tenant policies in private SQLite tables (0600 file / 0700 directory
  via ``prepare_private_sqlite``; ``:memory:`` supported; context manager;
  idempotent close; wiring should pass the existing private ``pilot.sqlite3``
  path so backup/restore snapshots cover it without adding a database file):
  - ``pilot_escalation_policies``: composite key ``(tenant_id, policy_id)``,
    unique natural key ``(tenant_id, trigger_label_key, severity_threshold)``,
    bounded label-only ``trigger_label``, allowlisted
    ``severity_threshold_label``, strict boolean ``enabled`` lifecycle as 0/1,
    monotonic positive integer ``revision`` and created/updated timestamp/actor
    metadata. No customer/contact/email/phone/recipient/message/note/title/
    description/pricing/cost columns exist. SQLite triggers reject DELETE and
    every UPDATE except the enabled/disabled lifecycle toggle preserving all
    immutable identity/configuration fields and incrementing revision by one.
  - ``pilot_escalation_policy_steps``: ordered immutable steps per
    ``(tenant_id, policy_id, step_order)`` with label-only ``role_label`` and
    non-negative integer ``delay_minutes`` from ``opened_at``; definitions are
    immutable after creation (no-UPDATE/no-DELETE triggers), and duplicate
    role labels are allowed while delay minutes must be nondecreasing in step
    order.
  - ``pilot_escalation_policy_events``: append-only chronological audit history
    (no-UPDATE/no-DELETE triggers) for ``policy_created``, ``policy_enabled``
    and ``policy_disabled`` with tenant/policy/action/actor/at and safe
    structural JSON detail (configuration summary/steps or enabled/revision).
- ``create_policy(tenant_id, *, trigger_label, severity_threshold_label,
  steps, enabled=True, actor=None, policy_id=None, at=None)`` validates
  clean bounded secret-free labels, allowlisted severity threshold label,
  strict boolean enabled, optional actor (default ``system``) and aware ``at``
  (default injected clock). ``steps`` must be a non-empty list/tuple of 1..
  ``MAX_STEPS`` mappings with exact keys ``role_label`` (bounded label
  syntax) and ``delay_minutes`` (strict integer 0..``MAX_DELAY_MINUTES``,
  nondecreasing in order); unsupported extra keys are rejected with fixed
  secret-free errors and labels are never invented. Generates ``esp_`` + 24
  hex ids (optional deterministic ``id_generator(prefix)`` with 5-attempt
  collision retry) and appends a ``policy_created`` event atomically. Initial
  ``revision`` is 1; duplicate natural trigger+severity-threshold combination
  or explicit duplicate policy id in the same tenant raises
  ``EscalationPolicyConflictError`` with no mutation; same labels/ids can
  exist independently in another tenant.
- ``get_policy(tenant_id, policy_id)`` returns own-tenant public policy or
  ``None`` (foreign/missing). Public keys are ``policy_id``, ``tenant_id``,
  ``trigger_label``, ``severity_threshold_label``, ``enabled``, ``revision``,
  ``step_count``, ``steps`` (ordered list of ``step_order``/``role_label``/
  ``delay_minutes``), ``created_at``, ``created_by``, ``updated_at``,
  ``updated_by``. ``list_policies(tenant_id, *, trigger_label=None,
  severity_threshold_label=None, enabled=None, limit=200, offset=0)`` returns
  own-tenant policies ordered ``trigger_label_key ASC,
  severity_threshold ASC, policy_id ASC`` with validated optional filters and
  strict bounded pagination (``{'items': [...], 'count': n}``).
- ``set_policy_enabled(tenant_id, policy_id, enabled, *, actor=None,
  at=None)`` (wrappers ``enable_policy``/``disable_policy``) validates strict
  boolean enabled/tenant/policy/actor/time, transitions enabled <-> disabled
  at revision + 1 with an append-only ``policy_enabled`` or
  ``policy_disabled`` event atomically, and returns
  ``{'policy': <public>, 'changed': True, 'event': <event>}``; setting the
  already-current state is an idempotent no-op returning ``changed: False``
  and ``event: None`` with no row/event/timestamp mutation. Missing/foreign
  ids raise generic ``EscalationPolicyNotFoundError('Escalation policy not
  found')``. Policies are never deleted; policy definitions/steps are
  immutable (only the enabled/disabled lifecycle changes).
- ``next_step_due(tenant_id, policy_id, opened_at, *, at=None)`` (alias
  ``evaluate_policy_schedule``) is the deterministic schedule calculation from
  a caller-supplied timezone-aware ``opened_at`` timestamp and explicit ``at``
  or injected clock:
  * Each step's absolute ``due_at = opened_at + delay_minutes`` (UTC
    microsecond ISO). For an enabled policy each step has ``is_due = at >=
    due_at`` and ``minutes_until_due`` = 0 when due or exact ceiling whole
    minutes when future; for a disabled policy steps retain computed
    ``due_at`` but ``is_due`` is False and ``minutes_until_due`` is None while
    current/next due fields are None/0 (no step is considered active).
  * ``current_step`` is the latest due step (None if none due yet or disabled);
    ``next_step`` is the earliest not-yet-due step (None if all due or
    disabled); ``next_step_due_at`` and ``minutes_until_next_step`` describe
    that next step; ``due_step_count``/``total_step_count``/``all_steps_due``
    report counts. Public schedule keys are ``tenant_id``, ``policy_id``,
    ``trigger_label``, ``severity_threshold_label``, ``enabled``,
    ``opened_at``, ``evaluated_at``, ``steps``, ``current_step``,
    ``next_step``, ``next_step_due_at``, ``minutes_until_next_step``,
    ``due_step_count``, ``total_step_count`` and ``all_steps_due``. Schedule
    evaluation is read-only and missing/foreign policies raise generic
    not-found.
- ``list_events(tenant_id, *, policy_id=None, action=None, limit=200,
  offset=0)`` (alias ``list_history``) returns own-tenant chronological
  append-only audit events with optional validated policy/action filters and
  strict bounded pagination; event keys are ``event_id``, ``tenant_id``,
  ``policy_id``, ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every policy/step/event query, lifecycle toggle and
  schedule evaluation filters by tenant_id; same labels/ids can exist
  independently across tenants; foreign/missing reads return
  ``None``/empty/generic not-found; all validation/conflict/notfound/storage/
  clock/id-generator errors are fixed bounded secret-free messages that never
  echo raw inputs. Injected clock accepts aware datetime/ISO-8601/epoch seconds
  normalized to UTC microseconds; bad clocks fail closed. Only stdlib plus
  existing A338 ``SEVERITY_LEVELS`` and ``prepare_private_sqlite`` are
  imported. Labels only; no real paging, notification delivery, email,
  webhook, provider, deployment or external call is performed. Synthetic tests
  only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_notification_prefs import SEVERITY_LEVELS
from .tenant_auth import prepare_private_sqlite

ESCALATION_POLICY_FORMAT = 'atlasiq-pilot-escalation-policy'
ESCALATION_POLICY_VERSION = 1
POLICIES_TABLE = 'pilot_escalation_policies'
STEPS_TABLE = 'pilot_escalation_policy_steps'
EVENTS_TABLE = 'pilot_escalation_policy_events'
POLICY_ID_PREFIX = 'esp_'
POLICY_ID_BYTES = 12
POLICY_ID_PATTERN = r'^esp_[0-9a-f]{24}$'
_POLICY_ID_RE = re.compile(POLICY_ID_PATTERN)
SEVERITY_THRESHOLD_LABELS = SEVERITY_LEVELS
LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
_LABEL_RE = re.compile(LABEL_PATTERN)
EVENT_ACTIONS = ('policy_created', 'policy_enabled', 'policy_disabled')
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_LABEL_LENGTH = 128
MAX_STEPS = 20
MAX_DELAY_MINUTES = 43_200
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5
SECONDS_PER_MINUTE = 60
_MICROSECONDS_PER_MINUTE = 60_000_000
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {POLICIES_TABLE} (
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    trigger_label TEXT NOT NULL,
    trigger_label_key TEXT NOT NULL,
    severity_threshold TEXT NOT NULL CHECK(severity_threshold IN ('debug','info','warning','critical')),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, policy_id),
    UNIQUE(tenant_id, trigger_label_key, severity_threshold)
);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_policies_tenant
    ON {POLICIES_TABLE}(tenant_id, trigger_label_key, severity_threshold,
                        policy_id);
CREATE TABLE IF NOT EXISTS {STEPS_TABLE} (
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    step_order INTEGER NOT NULL CHECK(step_order >= 1),
    role_label TEXT NOT NULL,
    delay_minutes INTEGER NOT NULL CHECK(delay_minutes >= 0),
    PRIMARY KEY(tenant_id, policy_id, step_order),
    FOREIGN KEY(tenant_id, policy_id)
        REFERENCES {POLICIES_TABLE}(tenant_id, policy_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_steps_tenant
    ON {STEPS_TABLE}(tenant_id, policy_id, step_order);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'policy_created', 'policy_enabled', 'policy_disabled')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_policies_enabled_only
    BEFORE UPDATE ON {POLICIES_TABLE}
    WHEN NOT (
        NEW.tenant_id IS OLD.tenant_id
        AND NEW.policy_id IS OLD.policy_id
        AND NEW.trigger_label IS OLD.trigger_label
        AND NEW.trigger_label_key IS OLD.trigger_label_key
        AND NEW.severity_threshold IS OLD.severity_threshold
        AND NEW.enabled IN (0,1)
        AND NEW.enabled != OLD.enabled
        AND NEW.revision = OLD.revision + 1
        AND NEW.created_at IS OLD.created_at
        AND NEW.created_by IS OLD.created_by
    )
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policies only allow enabled/disabled lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_policies_no_delete
    BEFORE DELETE ON {POLICIES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policies are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_steps_no_update
    BEFORE UPDATE ON {STEPS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policy steps are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_steps_no_delete
    BEFORE DELETE ON {STEPS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policy steps are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policy events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot escalation policy events are append-only'); END;
"""


class EscalationPolicyError(ValueError):
    """Safe base error for escalation policy registry operations."""


class EscalationPolicyValidationError(EscalationPolicyError):
    """Invalid identifier/label/severity/steps/enabled/time/query input."""


class EscalationPolicyNotFoundError(EscalationPolicyError):
    """Generic own-tenant policy-not-found error (foreign/missing alike)."""


class EscalationPolicyConflictError(EscalationPolicyError):
    """Duplicate policy id or natural trigger+severity policy in tenant."""


class EscalationPolicyStorageError(EscalationPolicyError):
    """Private escalation-policy storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise EscalationPolicyValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise EscalationPolicyValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    value = _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)
    if _SECRET_TEXT.search(value):
        raise EscalationPolicyValidationError(
            'tenant_id must not contain secret-like values')
    return value


def _clean_actor(value):
    if value is None:
        return 'system'
    value = _clean_text(value, 'actor', MAX_ACTOR_LENGTH)
    if _SECRET_TEXT.search(value):
        raise EscalationPolicyValidationError(
            'actor must not contain secret-like values')
    return value


def _clean_policy_id(value):
    if (not isinstance(value, str)
            or not _POLICY_ID_RE.fullmatch(value)):
        raise EscalationPolicyValidationError('policy_id is invalid')
    return value


def _clean_label(value, label):
    if (not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH
            or not _LABEL_RE.fullmatch(value)):
        raise EscalationPolicyValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise EscalationPolicyValidationError(
            label + ' must not contain secret-like values')
    return value


def _clean_severity_threshold(value):
    if (not isinstance(value, str)
            or value not in SEVERITY_THRESHOLD_LABELS):
        raise EscalationPolicyValidationError(
            'severity_threshold_label must be one of: '
            + ', '.join(SEVERITY_THRESHOLD_LABELS))
    return value


def _clean_enabled(value):
    if type(value) is not bool:
        raise EscalationPolicyValidationError('enabled must be a boolean')
    return value


def _clean_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise EscalationPolicyValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise EscalationPolicyValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise EscalationPolicyValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
    return limit, offset


def _clean_steps(steps):
    if not isinstance(steps, (list, tuple)):
        raise EscalationPolicyValidationError(
            'steps must contain between 1 and %d steps' % MAX_STEPS)
    if not 1 <= len(steps) <= MAX_STEPS:
        raise EscalationPolicyValidationError(
            'steps must contain between 1 and %d steps' % MAX_STEPS)
    cleaned = []
    previous_delay = -1
    for position, step in enumerate(steps, start=1):
        if not isinstance(step, dict) or set(step) != {
                'role_label', 'delay_minutes'}:
            raise EscalationPolicyValidationError(
                'steps contain an invalid step')
        role_label = _clean_label(step['role_label'], 'role_label')
        delay = step['delay_minutes']
        if (type(delay) is not int or not 0 <= delay <= MAX_DELAY_MINUTES):
            raise EscalationPolicyValidationError(
                'step delay_minutes must be an integer from 0 to %d'
                % MAX_DELAY_MINUTES)
        if delay < previous_delay:
            raise EscalationPolicyValidationError(
                'step delay_minutes must be nondecreasing')
        previous_delay = delay
        cleaned.append({
            'step_order': position,
            'role_label': role_label,
            'delay_minutes': delay,
        })
    return cleaned


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _coerce_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise EscalationPolicyValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _ceil_minutes(delta):
    if delta <= timedelta(0):
        return 0
    total_microseconds = (
        (delta.days * 86400 + delta.seconds) * 1_000_000
        + delta.microseconds)
    return ((total_microseconds + _MICROSECONDS_PER_MINUTE - 1)
            // _MICROSECONDS_PER_MINUTE)


class PilotEscalationPolicyRegistry:
    """Private SQLite-backed tenant-scoped escalation policy registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise EscalationPolicyValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise EscalationPolicyValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise EscalationPolicyValidationError(
                'id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.execute('PRAGMA foreign_keys=ON')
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
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_moment(self, at):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise EscalationPolicyError(
                    'Escalation policy clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise EscalationPolicyError(
                    'Escalation policy clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise EscalationPolicyValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_policy_id(self):
        if self._id_generator is None:
            return POLICY_ID_PREFIX + secrets.token_hex(POLICY_ID_BYTES)
        try:
            value = self._id_generator(POLICY_ID_PREFIX)
        except Exception:
            raise EscalationPolicyError(
                'Escalation policy id generator is invalid') from None
        if (not isinstance(value, str)
                or not _POLICY_ID_RE.fullmatch(value)):
            raise EscalationPolicyError(
                'Escalation policy id generator is invalid')
        return value

    @staticmethod
    def _fetch_policy_locked(db, tenant_id, policy_id):
        try:
            return db.execute(
                'SELECT * FROM ' + POLICIES_TABLE +
                ' WHERE tenant_id=? AND policy_id=?',
                (tenant_id, policy_id)).fetchone()
        except sqlite3.Error:
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None

    @staticmethod
    def _fetch_by_natural_locked(db, tenant_id, trigger_label_key,
                                 severity_threshold):
        try:
            return db.execute(
                'SELECT * FROM ' + POLICIES_TABLE +
                ' WHERE tenant_id=? AND trigger_label_key=?'
                ' AND severity_threshold=?',
                (tenant_id, trigger_label_key,
                 severity_threshold)).fetchone()
        except sqlite3.Error:
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None

    @staticmethod
    def _fetch_steps_locked(db, tenant_id, policy_id):
        try:
            return db.execute(
                'SELECT * FROM ' + STEPS_TABLE +
                ' WHERE tenant_id=? AND policy_id=? ORDER BY step_order ASC',
                (tenant_id, policy_id)).fetchall()
        except sqlite3.Error:
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, policy_id, action, actor, at,
                             detail):
        try:
            cursor = db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,policy_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, policy_id, action, actor, at,
                 _canonical_json(detail)))
            row = db.execute(
                'SELECT * FROM ' + EVENTS_TABLE + ' WHERE event_id=?',
                (cursor.lastrowid,)).fetchone()
        except sqlite3.Error:
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None
        return PilotEscalationPolicyRegistry._event_record(row)

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable') from None
        if not isinstance(detail, dict):
            raise EscalationPolicyStorageError(
                'Escalation policy storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'policy_id': row['policy_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _public_step(row):
        return {
            'step_order': int(row['step_order']),
            'role_label': row['role_label'],
            'delay_minutes': int(row['delay_minutes']),
        }

    @classmethod
    def _public_policy(cls, row, step_rows):
        steps = [cls._public_step(step) for step in step_rows]
        return {
            'policy_id': row['policy_id'],
            'tenant_id': row['tenant_id'],
            'trigger_label': row['trigger_label'],
            'severity_threshold_label': row['severity_threshold'],
            'enabled': bool(row['enabled']),
            'revision': int(row['revision']),
            'step_count': len(steps),
            'steps': steps,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
        }

    def create_policy(self, tenant_id, *, trigger_label,
                      severity_threshold_label, steps, enabled=True,
                      actor=None, policy_id=None, at=None):
        """Create one immutable own-tenant escalation policy definition."""
        tenant_id = _clean_tenant_id(tenant_id)
        trigger_label = _clean_label(trigger_label, 'trigger_label')
        severity_threshold_label = _clean_severity_threshold(
            severity_threshold_label)
        cleaned_steps = _clean_steps(steps)
        enabled = _clean_enabled(enabled)
        actor = _clean_actor(actor)
        explicit_id = policy_id is not None
        if explicit_id:
            policy_id = _clean_policy_id(policy_id)
        trigger_key = trigger_label.casefold()
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (policy_id if explicit_id
                             else self._new_policy_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    duplicate = self._fetch_by_natural_locked(
                        self._db, tenant_id, trigger_key,
                        severity_threshold_label)
                    if duplicate is not None:
                        self._db.rollback()
                        raise EscalationPolicyConflictError(
                            'An escalation policy already exists for this trigger and severity threshold')
                    existing = self._fetch_policy_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise EscalationPolicyConflictError(
                                'Escalation policy already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + POLICIES_TABLE +
                        '(tenant_id,policy_id,trigger_label,trigger_label_key,'
                        'severity_threshold,enabled,revision,created_at,'
                        'created_by,updated_at,updated_by)'
                        ' VALUES(?,?,?,?,?,?,1,?,?,?,?)',
                        (tenant_id, candidate, trigger_label, trigger_key,
                         severity_threshold_label, 1 if enabled else 0,
                         stamp, actor, stamp, actor))
                    for step in cleaned_steps:
                        self._db.execute(
                            'INSERT INTO ' + STEPS_TABLE +
                            '(tenant_id,policy_id,step_order,role_label,'
                            'delay_minutes) VALUES(?,?,?,?,?)',
                            (tenant_id, candidate, step['step_order'],
                             step['role_label'], step['delay_minutes']))
                    detail = {
                        'trigger_label': trigger_label,
                        'severity_threshold_label':
                            severity_threshold_label,
                        'enabled': enabled,
                        'revision': 1,
                        'step_count': len(cleaned_steps),
                        'steps': cleaned_steps,
                    }
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'policy_created',
                        actor, stamp, detail)
                    row = self._fetch_policy_locked(
                        self._db, tenant_id, candidate)
                    step_rows = self._fetch_steps_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    return self._public_policy(row, step_rows)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise EscalationPolicyConflictError(
                            'Escalation policy already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise EscalationPolicyStorageError(
                        'Escalation policy storage unavailable') from None
                except EscalationPolicyError:
                    self._rollback_quietly()
                    raise
            raise EscalationPolicyStorageError(
                'Could not allocate escalation policy id')

    def get_policy(self, tenant_id, policy_id):
        """Return one own-tenant public policy or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        with self._lock:
            self._require_open()
            row = self._fetch_policy_locked(self._db, tenant_id, policy_id)
            if row is None:
                return None
            step_rows = self._fetch_steps_locked(
                self._db, tenant_id, policy_id)
            return self._public_policy(row, step_rows)

    def list_policies(self, tenant_id, *, trigger_label=None,
                      severity_threshold_label=None, enabled=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant policies ordered trigger key/severity/policy id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if trigger_label is not None:
            trigger_label = _clean_label(trigger_label, 'trigger_label')
            trigger_key = trigger_label.casefold()
        else:
            trigger_key = None
        if severity_threshold_label is not None:
            severity_threshold_label = _clean_severity_threshold(
                severity_threshold_label)
        if enabled is not None:
            enabled = _clean_enabled(enabled)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if trigger_key is not None:
            clauses.append('trigger_label_key=?')
            params.append(trigger_key)
        if severity_threshold_label is not None:
            clauses.append('severity_threshold=?')
            params.append(severity_threshold_label)
        if enabled is not None:
            clauses.append('enabled=?')
            params.append(1 if enabled else 0)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + POLICIES_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY trigger_label_key ASC, severity_threshold ASC,'
                    ' policy_id ASC LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise EscalationPolicyStorageError(
                    'Escalation policy storage unavailable') from None
            items = []
            for row in rows:
                step_rows = self._fetch_steps_locked(
                    self._db, tenant_id, row['policy_id'])
                items.append(self._public_policy(row, step_rows))
            return {'items': items, 'count': len(items)}

    def set_policy_enabled(self, tenant_id, policy_id, enabled, *, actor=None,
                           at=None):
        """Toggle own-tenant policy enabled/disabled with append-only history."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        enabled = _clean_enabled(enabled)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_policy_locked(
                    self._db, tenant_id, policy_id)
                if row is None:
                    self._db.rollback()
                    raise EscalationPolicyNotFoundError(
                        'Escalation policy not found')
                if bool(row['enabled']) == enabled:
                    self._db.rollback()
                    step_rows = self._fetch_steps_locked(
                        self._db, tenant_id, policy_id)
                    return {
                        'policy': self._public_policy(row, step_rows),
                        'changed': False,
                        'event': None,
                    }
                new_revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + POLICIES_TABLE +
                    ' SET enabled=?, revision=?, updated_at=?, updated_by=?'
                    ' WHERE tenant_id=? AND policy_id=?',
                    (1 if enabled else 0, new_revision, stamp, actor,
                     tenant_id, policy_id))
                if cursor.rowcount != 1:
                    raise EscalationPolicyStorageError(
                        'Escalation policy storage unavailable')
                action = 'policy_enabled' if enabled else 'policy_disabled'
                event = self._append_event_locked(
                    self._db, tenant_id, policy_id, action, actor, stamp, {
                        'enabled': enabled,
                        'revision': new_revision,
                    })
                updated = self._fetch_policy_locked(
                    self._db, tenant_id, policy_id)
                step_rows = self._fetch_steps_locked(
                    self._db, tenant_id, policy_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise EscalationPolicyStorageError(
                    'Escalation policy storage unavailable') from None
            except EscalationPolicyError:
                self._rollback_quietly()
                raise
            return {
                'policy': self._public_policy(updated, step_rows),
                'changed': True,
                'event': event,
            }

    def enable_policy(self, tenant_id, policy_id, *, actor=None, at=None):
        return self.set_policy_enabled(
            tenant_id, policy_id, True, actor=actor, at=at)

    def disable_policy(self, tenant_id, policy_id, *, actor=None, at=None):
        return self.set_policy_enabled(
            tenant_id, policy_id, False, actor=actor, at=at)

    def next_step_due(self, tenant_id, policy_id, opened_at, *, at=None):
        """Return deterministic opened-at escalation step schedule/due view."""
        tenant_id = _clean_tenant_id(tenant_id)
        policy_id = _clean_policy_id(policy_id)
        opened = _coerce_instant(
            opened_at, 'opened_at must be a timezone-aware timestamp')
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_policy_locked(self._db, tenant_id, policy_id)
            if row is None:
                raise EscalationPolicyNotFoundError(
                    'Escalation policy not found')
            step_rows = self._fetch_steps_locked(
                self._db, tenant_id, policy_id)
        enabled = bool(row['enabled'])
        steps = []
        current_step = None
        next_step = None
        for step_row in step_rows:
            delay = int(step_row['delay_minutes'])
            try:
                due = opened + timedelta(minutes=delay)
            except (OverflowError, ValueError):
                raise EscalationPolicyValidationError(
                    'opened_at is out of range') from None
            due_iso = _iso(due)
            if not enabled:
                is_due = False
                minutes_until = None
            else:
                is_due = moment >= due
                minutes_until = (0 if is_due
                                 else _ceil_minutes(due - moment))
            item = {
                'step_order': int(step_row['step_order']),
                'role_label': step_row['role_label'],
                'delay_minutes': delay,
                'due_at': due_iso,
                'is_due': is_due,
                'minutes_until_due': minutes_until,
            }
            steps.append(item)
            if enabled:
                if is_due:
                    current_step = item
                elif next_step is None:
                    next_step = item
        due_step_count = sum(1 for item in steps if item['is_due'])
        return {
            'tenant_id': tenant_id,
            'policy_id': policy_id,
            'trigger_label': row['trigger_label'],
            'severity_threshold_label': row['severity_threshold'],
            'enabled': enabled,
            'opened_at': _iso(opened),
            'evaluated_at': _iso(moment),
            'steps': steps,
            'current_step': current_step,
            'next_step': next_step,
            'next_step_due_at': (
                None if next_step is None else next_step['due_at']),
            'minutes_until_next_step': (
                None if next_step is None
                else next_step['minutes_until_due']),
            'due_step_count': due_step_count,
            'total_step_count': len(steps),
            'all_steps_due': enabled and due_step_count == len(steps),
        }

    evaluate_policy_schedule = next_step_due

    def list_events(self, tenant_id, *, policy_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only policy audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if policy_id is not None:
            policy_id = _clean_policy_id(policy_id)
        if action is not None:
            action = _clean_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if policy_id is not None:
            clauses.append('policy_id=?')
            params.append(policy_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise EscalationPolicyStorageError(
                    'Escalation policy storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events


EscalationPolicyRegistry = PilotEscalationPolicyRegistry
EscalationPolicyStore = PilotEscalationPolicyRegistry

__all__ = [
    'DEFAULT_QUERY_LIMIT',
    'ESCALATION_POLICY_FORMAT',
    'ESCALATION_POLICY_VERSION',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'EscalationPolicyConflictError',
    'EscalationPolicyError',
    'EscalationPolicyNotFoundError',
    'EscalationPolicyRegistry',
    'EscalationPolicyStorageError',
    'EscalationPolicyStore',
    'EscalationPolicyValidationError',
    'LABEL_PATTERN',
    'MAX_ACTOR_LENGTH',
    'MAX_DELAY_MINUTES',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_STEPS',
    'MAX_TENANT_ID_LENGTH',
    'POLICIES_TABLE',
    'POLICY_ID_BYTES',
    'POLICY_ID_PATTERN',
    'POLICY_ID_PREFIX',
    'PilotEscalationPolicyRegistry',
    'SEVERITY_THRESHOLD_LABELS',
    'STEPS_TABLE',
]

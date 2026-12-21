"""Tenant-scoped pilot onboarding checklist progress backend (A332, stdlib only).

Audit of existing onboarding/provisioning/state-machine code before this
module (2026-12-21):
- ``pilot_tenant_provisioning.py`` (A296) creates one tenant + first admin
  with a one-time credential and stores ``tenant_provisioning`` /
  ``tenant_access_state`` metadata; it has no onboarding checklist steps,
  dependency ordering, progress percentage, blocked escalation or audit trail.
- ``pilot_admin.py`` is a create/reset/disable/enable CLI; onboarding documents
  (``docs/pilot-onboarding-backend-checklist.md``,
  ``docs/agent-team/pilot-readiness-gate-onboarding-checklist.md``,
  ``docs/agent-team/pilot-onboarding-rehearsal.md``) are operator checklists/
  runbooks, not a persisted tenant state machine.
- ``pilot_maintenance_jobs.py`` (A318), ``pilot_incidents.py`` (A321),
  ``pilot_deletion_requests.py`` (A326), ``pilot_export_requests.py`` (A330),
  ``pilot_invitations.py`` (A316), ``pilot_api_keys.py`` (A311) and
  ``pilot_credential_rotation.py`` (A301) own maintenance/invitation/incident/
  request/API-key/credential state; none is an onboarding checklist progress
  state machine or dependency-ordered completion tracker.
- ``pilot_readiness_checks.py`` (A308) evaluates point-in-time service
  dependency checks; ``pilot_diagnostics.py`` (A315) is a support snapshot;
  ``tenant_audit.py``/pilot/auth audit tables are append-only event logs.
No tenant onboarding checklist progress/state-machine capability was found, so
this module adds ONE new standalone stdlib-only backend module and tests without
editing ``pilot_tenant_provisioning.py``, ``mining_server.py``,
``scripts/atlasiq`` or any other lane's files.

Public contract:
- ``PilotOnboardingProgressStore(path, *, now=None)`` stores records in private
  SQLite via ``prepare_private_sqlite`` (0600 file / 0700 dir; ``:memory:``
  supported); callers may pass the existing private ``pilot.sqlite3`` path for
  future wiring so existing backup sets include the tables without adding a
  database file. Every operation requires a clean tenant_id and every query
  filters by it; foreign/missing ids are indistinguishable and never leak.
- Tables: ``pilot_onboarding_steps`` keyed ``(tenant_id, step_key)`` (label,
  position, canonical sorted ``depends_on`` JSON, status, reason, escalation
  flag, blocked_at, created_at/updated_at/status_changed_at/completed_at,
  created_by/updated_by); append-only ``pilot_onboarding_audit`` fixed rows
  (id, at, tenant_id, step_key, actor, action, from_status, to_status, reason)
  with UPDATE/DELETE abort triggers. Labels/reasons/actors are bounded and
  secret-like values are rejected without echo; audit rows carry validated
  actor/action/status/reason only (no arbitrary metadata/secrets).
- ``create_checklist(tenant_id, steps, *, actor=None)`` creates one tenant's
  non-empty checklist from bounded step objects (allowed keys key/label/
  depends_on/position; unique lowercase step keys; all dependencies must exist,
  no self/cycle dependencies; dependency ordering is validated by topological
  sort), starts every step ``pending`` and returns the deterministic checklist
  view. Duplicate tenant checklist raises ``OnboardingConflict``.
  ``add_step(tenant_id, step_key, *, label='', depends_on=(), position=None,
  actor=None)`` adds one pending step to an existing/empty own-tenant checklist
  with existing-step dependency checks; returns public step metadata.
- State machine statuses: ``pending``, ``in_progress``, ``blocked``, ``done``,
  ``skipped``. Allowed transitions:
  pending -> in_progress | blocked | skipped;
  in_progress -> pending | done | blocked | skipped;
  blocked -> pending | in_progress | skipped;
  done and skipped are terminal. ``blocked`` and ``skipped`` require a
  non-empty bounded secret-free reason; other statuses accept an optional
  reason (reason may be updated while staying blocked/in_progress/skipped).
  Transitions to ``in_progress`` or ``done`` require every prerequisite in
  ``depends_on`` to be ``done`` or ``skipped`` (otherwise
  ``OnboardingDependencyError``). Same-status repeats with no reason change are
  idempotent no-ops with no audit row. Entering ``blocked`` sets the step
  escalation flag/blocked_at/reason; leaving blocked clears flag and blocked_at.
  ``done`` sets completed_at and is terminal. ``update_step(tenant_id, step_key,
  status, *, reason=None, actor=None, at=None)`` applies one transition
  atomically (appending one append-only audit row on change) and returns
  ``{'step', 'checklist', 'audit', 'changed'}``; missing/foreign steps raise
  generic ``OnboardingNotFound`` without writes.
- Injected clock: constructor ``now=time.time`` callable (or deterministic
  aware datetime/ISO/epoch or explicit per-call ``at``) sets UTC microsecond
  timestamps; invalid/naive/non-finite/raising clocks fail safely. ``get_step``
  and ``get_checklist`` accept optional ``at`` for deterministic read-only
  blocked-age evaluation; timestamps/audit use the injected clock.
- Deterministic checklist view from ``get_checklist(tenant_id, *, at=None)``:
  steps returned in dependency topological order (prerequisites before
  dependents; ties by position then step_key), with tenant_id, generated_at,
  total/counts per status, done/skipped/actionable counts, completion_percentage
  (0.0 for empty checklist; 100.0 when all steps are done/skipped; otherwise
  rounded 2-decimal 100*done/(total-skipped)), is_complete (non-empty and every
  step done or skipped), blocked_escalation_flag (true iff any blocked step),
  blocked_step_keys sorted, blocked_age_hours per blocked step using checked
  clock, and public step fields. Read-only; no writes/audit rows/network/email/
  provider/deployment/external calls and no actual reminder sent. Synthetic
  tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import heapq
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

STEP_STATUSES = ('pending', 'in_progress', 'blocked', 'done', 'skipped')
ALLOWED_TRANSITIONS = {
    'pending': frozenset({'in_progress', 'blocked', 'skipped'}),
    'in_progress': frozenset({'pending', 'done', 'blocked', 'skipped'}),
    'blocked': frozenset({'pending', 'in_progress', 'skipped'}),
    'done': frozenset(),
    'skipped': frozenset(),
}
REASON_REQUIRED_STATUSES = ('blocked', 'skipped')
MAX_TENANT_ID_LENGTH = 200
MAX_STEP_KEY_LENGTH = 64
MAX_LABEL_LENGTH = 200
MAX_REASON_LENGTH = 500
MAX_ACTOR_LENGTH = 254
MAX_STEPS = 100
MAX_POSITION = 100000
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
_STEP_KEY_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_onboarding_steps (
    tenant_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    label TEXT NOT NULL,
    position INTEGER NOT NULL CHECK(position >= 0),
    depends_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','in_progress','blocked','done','skipped')),
    reason TEXT NOT NULL,
    escalation_flag INTEGER NOT NULL DEFAULT 0 CHECK(escalation_flag IN (0,1)),
    blocked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    completed_at TEXT,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_onboarding_steps_tenant
    ON pilot_onboarding_steps(tenant_id, position, step_key);
CREATE TABLE IF NOT EXISTS pilot_onboarding_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_onboarding_audit_tenant
    ON pilot_onboarding_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_onboarding_audit_no_update
    BEFORE UPDATE ON pilot_onboarding_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_onboarding_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_onboarding_audit_no_delete
    BEFORE DELETE ON pilot_onboarding_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_onboarding_audit is append-only'); END;
"""


class OnboardingError(ValueError):
    """Safe base error for onboarding progress operations."""


class OnboardingValidationError(OnboardingError):
    """Invalid input/query/clock value (never echoes secrets)."""


class OnboardingNotFound(OnboardingError):
    """Own-tenant onboarding step not found (foreign/missing alike)."""


class OnboardingConflict(OnboardingError):
    """Checklist/step already exists in this tenant."""


class OnboardingStateError(OnboardingError):
    """Invalid step status transition or same-status change."""


class OnboardingDependencyError(OnboardingError):
    """Missing/cyclic dependency or unsatisfied transition prerequisite."""


class OnboardingStorageError(OnboardingError):
    """Private SQLite onboarding storage is unavailable."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise OnboardingValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise OnboardingValidationError('tenant_id is invalid')
    return tenant_id


def _clean_step_key(step_key, label='step_key'):
    if (not isinstance(step_key, str) or not step_key
            or len(step_key) > MAX_STEP_KEY_LENGTH
            or not _STEP_KEY_RE.match(step_key)):
        raise OnboardingValidationError(f'{label} is invalid')
    return step_key


def _reject_secret_text(value, label):
    if _SECRET_TEXT.search(value):
        raise OnboardingValidationError(
            f'{label} must not contain secret values')


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise OnboardingValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise OnboardingValidationError('actor is invalid')
    _reject_secret_text(cleaned, 'actor')
    return cleaned


def _clean_label(label):
    if label is None:
        return ''
    if not isinstance(label, str):
        raise OnboardingValidationError('label is invalid')
    cleaned = label.strip()
    if len(cleaned) > MAX_LABEL_LENGTH:
        raise OnboardingValidationError('label is too long')
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise OnboardingValidationError('label is invalid')
    _reject_secret_text(cleaned, 'label')
    return cleaned


def _clean_reason(reason, *, required=False, status=None):
    if reason is None:
        if required:
            raise OnboardingValidationError(
                f'A reason is required for {status} status')
        return ''
    if not isinstance(reason, str):
        raise OnboardingValidationError('reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        if required:
            raise OnboardingValidationError(
                f'A reason is required for {status} status')
        return ''
    if len(cleaned) > MAX_REASON_LENGTH:
        raise OnboardingValidationError('reason is too long')
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise OnboardingValidationError('reason is invalid')
    _reject_secret_text(cleaned, 'reason')
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise OnboardingValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise OnboardingValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise OnboardingValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise OnboardingValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise OnboardingValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise OnboardingValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise OnboardingValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise OnboardingValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clamp_limit(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_offset(value, maximum):
    try:
        return max(0, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotOnboardingProgressStore:
    """Private SQLite-backed tenant-scoped onboarding checklist state machine."""

    def __init__(self, path, *, now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise OnboardingStorageError(
                'Onboarding progress storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise OnboardingStorageError('Onboarding progress storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Onboarding clock')
        except Exception:
            raise OnboardingValidationError('Onboarding clock is invalid') from None

    def _resolve_at(self, value, label='at'):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _load_deps(row):
        try:
            deps = json.loads(row['depends_on'])
        except (TypeError, ValueError):
            raise OnboardingStorageError(
                'Onboarding progress storage unavailable') from None
        if not isinstance(deps, list) or any(
                not isinstance(item, str) for item in deps):
            raise OnboardingStorageError(
                'Onboarding progress storage unavailable')
        return deps

    def _step_dict(self, row, checked):
        deps = self._load_deps(row)
        blocked_age = None
        if row['status'] == 'blocked' and row['blocked_at'] is not None:
            blocked_dt = _coerce_instant(row['blocked_at'], 'blocked_at')
            blocked_age = (checked - blocked_dt).total_seconds() / 3600.0
        return {
            'tenant_id': row['tenant_id'],
            'step_key': row['step_key'],
            'label': row['label'],
            'position': int(row['position']),
            'depends_on': deps,
            'status': row['status'],
            'reason': row['reason'],
            'escalation_flag': bool(row['escalation_flag']),
            'blocked_at': row['blocked_at'],
            'blocked_age_hours': blocked_age,
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'status_changed_at': row['status_changed_at'],
            'completed_at': row['completed_at'],
            'created_by': row['created_by'],
            'updated_by': row['updated_by'],
        }

    @staticmethod
    def _audit_dict(row):
        return {
            'id': row['id'],
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'step_key': row['step_key'],
            'actor': row['actor'],
            'action': row['action'],
            'from_status': row['from_status'],
            'to_status': row['to_status'],
            'reason': row['reason'],
        }

    def _append_audit_locked(self, at, tenant_id, step_key, actor, action,
                             from_status, to_status, reason):
        cursor = self._db.execute(
            'INSERT INTO pilot_onboarding_audit('
            'at, tenant_id, step_key, actor, action, from_status, to_status,'
            ' reason) VALUES(?,?,?,?,?,?,?,?)',
            (at, tenant_id, step_key, actor, action, from_status, to_status,
             reason))
        row = self._db.execute(
            'SELECT id, at, tenant_id, step_key, actor, action, from_status,'
            ' to_status, reason FROM pilot_onboarding_audit WHERE id=?',
            (cursor.lastrowid,)).fetchone()
        return self._audit_dict(row)

    def _fetch_step_locked(self, tenant_id, step_key):
        return self._db.execute(
            'SELECT * FROM pilot_onboarding_steps'
            ' WHERE tenant_id=? AND step_key=?',
            (tenant_id, step_key)).fetchone()

    def _validate_step_definitions(self, steps):
        if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
            raise OnboardingValidationError(
                'steps must be a non-empty list of step definitions')
        definitions = {}
        for index, raw in enumerate(steps):
            if not isinstance(raw, dict):
                raise OnboardingValidationError('Each step must be an object')
            allowed = {'key', 'label', 'depends_on', 'position'}
            for field in raw:
                if field not in allowed:
                    raise OnboardingValidationError('Unknown step field')
            key = _clean_step_key(raw.get('key'))
            if key in definitions:
                raise OnboardingValidationError('Duplicate step key')
            label = _clean_label(raw.get('label', ''))
            position = raw.get('position', index)
            if (type(position) is not bool and type(position) is not int):
                raise OnboardingValidationError(
                    'position must be a non-negative whole number')
            if type(position) is not int or not 0 <= position <= MAX_POSITION:
                raise OnboardingValidationError(
                    'position must be a non-negative whole number')
            raw_deps = raw.get('depends_on', [])
            if isinstance(raw_deps, (str, bytes)) or raw_deps is None:
                raise OnboardingValidationError(
                    'depends_on must be a list of step keys')
            try:
                deps_list = list(raw_deps)
            except TypeError:
                raise OnboardingValidationError(
                    'depends_on must be a list of step keys') from None
            deps = []
            for dep in deps_list:
                dep_key = _clean_step_key(dep, 'dependency step key')
                if dep_key == key:
                    raise OnboardingDependencyError(
                        'A step cannot depend on itself')
                if dep_key in deps:
                    raise OnboardingDependencyError(
                        'Duplicate dependency entry')
                deps.append(dep_key)
            definitions[key] = {
                'key': key,
                'label': label,
                'position': position,
                'depends_on': sorted(deps),
            }
        for key, definition in definitions.items():
            for dep in definition['depends_on']:
                if dep not in definitions:
                    raise OnboardingDependencyError(
                        'Unknown dependency: ' + dep)
        self._topological_order(definitions, definitions)
        return definitions

    @staticmethod
    def _topological_order(definitions, lookup):
        """Return step keys in dependency order, tie-break (position, key)."""
        indegree = {key: 0 for key in definitions}
        dependents = {key: [] for key in definitions}
        for key, definition in definitions.items():
            for dep in definition['depends_on']:
                if dep not in definitions:
                    raise OnboardingDependencyError(
                        'Unknown dependency: ' + dep)
                indegree[key] += 1
                dependents[dep].append(key)
        heap = []
        for key, degree in indegree.items():
            if degree == 0:
                definition = definitions[key]
                heapq.heappush(
                    heap, (definition['position'], key))
        order = []
        while heap:
            _position, key = heapq.heappop(heap)
            order.append(key)
            for dependent in dependents[key]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    heapq.heappush(
                        heap, (definitions[dependent]['position'], dependent))
        if len(order) != len(definitions):
            raise OnboardingDependencyError(
                'Step dependencies contain a cycle')
        return order

    def create_checklist(self, tenant_id, steps, *, actor=None):
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        definitions = self._validate_step_definitions(steps)
        with self._lock:
            self._require_open()
            now = self._clock_instant()
            stamp = _iso(now)
            order = self._topological_order(definitions, definitions)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_onboarding_steps WHERE tenant_id=?',
                    (tenant_id,)).fetchone()
                if existing is not None:
                    self._rollback_quietly()
                    raise OnboardingConflict(
                        'Onboarding checklist already exists for tenant')
                for key in sorted(definitions):
                    definition = definitions[key]
                    self._db.execute(
                        'INSERT INTO pilot_onboarding_steps('
                        'tenant_id, step_key, label, position, depends_on,'
                        ' status, reason, escalation_flag, blocked_at,'
                        ' created_at, updated_at, status_changed_at,'
                        ' completed_at, created_by, updated_by)'
                        " VALUES(?,?,?,?,?,'pending','',0,NULL,?,?,?,NULL,?,?)",
                        (tenant_id, key, definition['label'],
                         definition['position'],
                         json.dumps(definition['depends_on'],
                                    separators=(',', ':')),
                         stamp, stamp, stamp, actor, actor))
                    self._append_audit_locked(
                        stamp, tenant_id, key, actor, 'step_registered',
                        None, 'pending', '')
                self._db.commit()
            except OnboardingConflict:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None
            return self._checklist_view_locked(tenant_id, now, order=order)

    def add_step(self, tenant_id, step_key, *, label='', depends_on=(),
                 position=None, actor=None):
        tenant_id = _clean_tenant_id(tenant_id)
        step_key = _clean_step_key(step_key)
        label = _clean_label(label)
        actor = _clean_actor(actor)
        if isinstance(depends_on, (str, bytes)) or depends_on is None:
            raise OnboardingValidationError(
                'depends_on must be a list of step keys')
        try:
            deps_list = list(depends_on)
        except TypeError:
            raise OnboardingValidationError(
                'depends_on must be a list of step keys') from None
        deps = []
        for dep in deps_list:
            dep_key = _clean_step_key(dep, 'dependency step key')
            if dep_key == step_key:
                raise OnboardingDependencyError('A step cannot depend on itself')
            if dep_key in deps:
                raise OnboardingDependencyError('Duplicate dependency entry')
            deps.append(dep_key)
        deps = sorted(deps)
        with self._lock:
            self._require_open()
            now = self._clock_instant()
            stamp = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._fetch_step_locked(tenant_id, step_key) is not None:
                    self._rollback_quietly()
                    raise OnboardingConflict('Onboarding step already exists')
                existing_rows = self._db.execute(
                    'SELECT * FROM pilot_onboarding_steps WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
                existing_defs = {
                    row['step_key']: {
                        'key': row['step_key'],
                        'position': int(row['position']),
                        'depends_on': self._load_deps(row),
                    } for row in existing_rows
                }
                for dep in deps:
                    if dep not in existing_defs:
                        self._rollback_quietly()
                        raise OnboardingDependencyError(
                            'Unknown dependency: ' + dep)
                if position is None:
                    position = (max((int(row['position']) for row in existing_rows),
                                    default=-1) + 1)
                if type(position) is not int or not 0 <= position <= MAX_POSITION:
                    self._rollback_quietly()
                    raise OnboardingValidationError(
                        'position must be a non-negative whole number')
                existing_defs[step_key] = {
                    'key': step_key, 'position': position,
                    'depends_on': deps,
                }
                self._topological_order(existing_defs, existing_defs)
                self._db.execute(
                    'INSERT INTO pilot_onboarding_steps('
                    'tenant_id, step_key, label, position, depends_on, status,'
                    ' reason, escalation_flag, blocked_at, created_at,'
                    ' updated_at, status_changed_at, completed_at, created_by,'
                    ' updated_by)'
                    " VALUES(?,?,?,?,?,'pending','',0,NULL,?,?,?,NULL,?,?)",
                    (tenant_id, step_key, label, position,
                     json.dumps(deps, separators=(',', ':')),
                     stamp, stamp, stamp, actor, actor))
                self._append_audit_locked(
                    stamp, tenant_id, step_key, actor, 'step_registered',
                    None, 'pending', '')
                self._db.commit()
            except (OnboardingConflict, OnboardingDependencyError,
                    OnboardingValidationError):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None
            row = self._fetch_step_locked(tenant_id, step_key)
            return self._step_dict(row, now)

    def update_step(self, tenant_id, step_key, status, *, reason=None,
                    actor=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        step_key = _clean_step_key(step_key)
        if not isinstance(status, str) or status not in STEP_STATUSES:
            raise OnboardingValidationError(
                'status must be one of: ' + ', '.join(STEP_STATUSES))
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            when = self._resolve_at(at, 'at')
            stamp = _iso(when)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_step_locked(tenant_id, step_key)
                if row is None:
                    self._rollback_quietly()
                    raise OnboardingNotFound('Onboarding step not found')
                current = row['status']
                current_reason = row['reason'] or ''
                if status == current:
                    if reason is None:
                        self._rollback_quietly()
                        return {
                            'step': self._step_dict(row, when),
                            'checklist': self._checklist_view_locked(
                                tenant_id, when),
                            'audit': None,
                            'changed': False,
                        }
                    normalized = _clean_reason(
                        reason, required=status in REASON_REQUIRED_STATUSES,
                        status=status)
                    if normalized == current_reason:
                        self._rollback_quietly()
                        return {
                            'step': self._step_dict(row, when),
                            'checklist': self._checklist_view_locked(
                                tenant_id, when),
                            'audit': None,
                            'changed': False,
                        }
                    if status not in ('blocked', 'in_progress', 'skipped'):
                        self._rollback_quietly()
                        raise OnboardingStateError(
                            f'Step reason cannot be changed in status {status}')
                    self._db.execute(
                        'UPDATE pilot_onboarding_steps SET reason=?,'
                        ' updated_at=?, updated_by=?'
                        ' WHERE tenant_id=? AND step_key=?',
                        (normalized, stamp, actor, tenant_id, step_key))
                    audit = self._append_audit_locked(
                        stamp, tenant_id, step_key, actor,
                        'step_status_changed', status, status, normalized)
                    updated = self._fetch_step_locked(tenant_id, step_key)
                    self._db.commit()
                    return {
                        'step': self._step_dict(updated, when),
                        'checklist': self._checklist_view_locked(
                            tenant_id, when),
                        'audit': audit,
                        'changed': True,
                    }
                if status not in ALLOWED_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise OnboardingStateError(
                        f'Invalid step status transition: {current} -> {status}')
                if status in ('in_progress', 'done'):
                    deps = self._load_deps(row)
                    if deps:
                        placeholders = ','.join('?' for _ in deps)
                        dep_rows = self._db.execute(
                            'SELECT step_key, status FROM pilot_onboarding_steps'
                            ' WHERE tenant_id=? AND step_key IN (' + placeholders + ')',
                            [tenant_id] + deps).fetchall()
                        dep_status = {item['step_key']: item['status']
                                      for item in dep_rows}
                        unsatisfied = [
                            dep for dep in deps
                            if dep_status.get(dep) not in ('done', 'skipped')
                        ]
                        if unsatisfied:
                            self._rollback_quietly()
                            raise OnboardingDependencyError(
                                'Step dependencies are not satisfied: '
                                + ', '.join(sorted(unsatisfied)))
                normalized = _clean_reason(
                    reason, required=status in REASON_REQUIRED_STATUSES,
                    status=status)
                escalation = 1 if status == 'blocked' else 0
                blocked_at = stamp if status == 'blocked' else None
                completed_at = (stamp if status == 'done'
                                else row['completed_at'])
                self._db.execute(
                    'UPDATE pilot_onboarding_steps SET status=?, reason=?,'
                    ' escalation_flag=?, blocked_at=?, updated_at=?,'
                    ' status_changed_at=?, completed_at=?, updated_by=?'
                    ' WHERE tenant_id=? AND step_key=?',
                    (status, normalized, escalation, blocked_at, stamp,
                     stamp, completed_at, actor, tenant_id, step_key))
                audit = self._append_audit_locked(
                    stamp, tenant_id, step_key, actor, 'step_status_changed',
                    current, status, normalized)
                updated = self._fetch_step_locked(tenant_id, step_key)
                self._db.commit()
            except (OnboardingNotFound, OnboardingStateError,
                    OnboardingDependencyError, OnboardingValidationError):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None
            return {
                'step': self._step_dict(updated, when),
                'checklist': self._checklist_view_locked(tenant_id, when),
                'audit': audit,
                'changed': True,
            }

    def get_step(self, tenant_id, step_key, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        step_key = _clean_step_key(step_key)
        with self._lock:
            self._require_open()
            checked = self._resolve_at(at, 'at')
            try:
                row = self._fetch_step_locked(tenant_id, step_key)
            except sqlite3.Error:
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None
            return self._step_dict(row, checked) if row is not None else None

    def _checklist_view_locked(self, tenant_id, checked, *, order=None):
        rows = self._db.execute(
            'SELECT * FROM pilot_onboarding_steps WHERE tenant_id=?'
            ' ORDER BY position ASC, step_key ASC', (tenant_id,)).fetchall()
        definitions = {
            row['step_key']: {
                'key': row['step_key'],
                'position': int(row['position']),
                'depends_on': self._load_deps(row),
            } for row in rows
        }
        row_by_key = {row['step_key']: row for row in rows}
        if order is None:
            order = self._topological_order(definitions, definitions)
        steps = [self._step_dict(row_by_key[key], checked) for key in order]
        counts = {status: 0 for status in STEP_STATUSES}
        for item in steps:
            counts[item['status']] += 1
        total = len(steps)
        skipped = counts['skipped']
        done = counts['done']
        actionable = total - skipped
        if total == 0:
            percentage = 0.0
            is_complete = False
        else:
            is_complete = (done + skipped) == total
            if actionable == 0:
                percentage = 100.0
            else:
                percentage = round(100.0 * done / actionable, 2)
        blocked_keys = sorted(
            item['step_key'] for item in steps if item['status'] == 'blocked')
        blocked_flag = any(
            item['status'] == 'blocked' and item['escalation_flag']
            for item in steps)
        return {
            'tenant_id': tenant_id,
            'generated_at': _iso(checked),
            'total_steps': total,
            'actionable_steps': actionable,
            'counts': dict(counts),
            'pending_steps': counts['pending'],
            'in_progress_steps': counts['in_progress'],
            'blocked_steps': counts['blocked'],
            'done_steps': done,
            'skipped_steps': skipped,
            'completion_percentage': percentage,
            'is_complete': is_complete,
            'blocked_escalation_flag': blocked_flag,
            'blocked_step_keys': blocked_keys,
            'order': list(order),
            'steps': steps,
        }

    def get_checklist(self, tenant_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            checked = self._resolve_at(at, 'at')
            try:
                return self._checklist_view_locked(tenant_id, checked)
            except OnboardingStorageError:
                raise
            except sqlite3.Error:
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None

    def list_audit(self, tenant_id, step_key=None, *, limit=DEFAULT_AUDIT_LIMIT,
                   offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if step_key is not None:
            step_key = _clean_step_key(step_key)
        limit = _clamp_limit(limit, DEFAULT_AUDIT_LIMIT, MAX_AUDIT_LIMIT)
        offset = _clamp_offset(offset, MAX_AUDIT_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if step_key is not None:
            clauses.append('step_key=?')
            params.append(step_key)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT id, at, tenant_id, step_key, actor, action,'
                    ' from_status, to_status, reason FROM pilot_onboarding_audit'
                    ' WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY id DESC LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise OnboardingStorageError(
                    'Onboarding progress storage unavailable') from None
            return [self._audit_dict(row) for row in rows]


__all__ = [
    'STEP_STATUSES',
    'ALLOWED_TRANSITIONS',
    'REASON_REQUIRED_STATUSES',
    'MAX_TENANT_ID_LENGTH',
    'MAX_STEP_KEY_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_REASON_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_STEPS',
    'MAX_POSITION',
    'DEFAULT_AUDIT_LIMIT',
    'MAX_AUDIT_LIMIT',
    'MAX_AUDIT_OFFSET',
    'OnboardingError',
    'OnboardingValidationError',
    'OnboardingNotFound',
    'OnboardingConflict',
    'OnboardingStateError',
    'OnboardingDependencyError',
    'OnboardingStorageError',
    'PilotOnboardingProgressStore',
]

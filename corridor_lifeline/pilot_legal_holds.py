"""Tenant-scoped pilot legal-hold registry backend (A342, stdlib only).

Audit of existing legal-hold/retention/deletion code before this module
(2026-12-21):
- ``pilot_deletion_requests.py`` (A326) owns a request workflow with a
  request-level ``legal_hold`` boolean and per-request place/release methods
  on one ``(tenant_id, request_id)`` record. That state blocks approval/
  scheduling/execution of that single deletion request only; it is not a
  reusable tenant-scoped legal-hold registry over arbitrary scopes/resource
  types, has no hold-id/role/reason-code allowlist, no generic deletion/export-
  request hold check, and no hold-confirmation release contract. A342 does not
  duplicate or edit that request-level state.
- ``pilot_retention.py`` (A304) covers retention policy evaluation, per-site/
  feedback/document deletion plans and append-only retention audit event
  payloads; it protects audit/auth categories but has no legal-hold records or
  hold checks.
- ``pilot_export_requests.py`` (A330) and ``pilot_deletion_requests.py`` (A326)
  are tenant-scoped request registries; ``pilot_maintenance_jobs.py`` (A318),
  ``pilot_onboarding_progress.py`` (A332), ``pilot_backup_verification.py``
  (A327), ``pilot_incidents.py`` (A321), ``tenant_audit.py`` and other lane
  stores are unrelated registries/event logs. ``pilot-retention-export-
  deletion-checklist.md`` notes legal-hold decisions are OPEN and no legal-hold
  registry exists in the running product.
No general tenant-scoped legal-hold registry/common hold-check capability was
found, so A342 adds ONE new standalone stdlib backend module + tests without
editing ``pilot_retention.py``, ``pilot_deletion_requests.py``,
``pilot_export_requests.py``, ``mining_server.py``, ``scripts/atlasiq`` or any
other lane's files.

Public contract:
- ``PilotLegalHoldStore(path, *, now=None)`` stores records in private SQLite
  via ``prepare_private_sqlite`` (0600 file / 0700 dir; ``:memory:`` supported)
  so callers can pass the existing private ``pilot.sqlite3`` path for future
  wiring without adding a database file. Every operation requires a clean
  tenant_id and filters by it; foreign/missing ids are indistinguishable and no
  cross-tenant hold/audit/check visibility exists.
- Allow-lists: ``HOLD_SCOPES`` (scope/resource types) = ``tenant``, ``site``,
  ``readings``, ``feedback``, ``documents``, ``export_requests``,
  ``deletion_requests``; ``HOLD_REASON_CODES`` = ``litigation``,
  ``regulatory_investigation``, ``external_audit``, ``dispute``,
  ``law_enforcement``, ``contractual_obligation``; ``HOLD_ROLES`` =
  ``legal_admin``, ``compliance_officer``, ``tenant_admin``;
  ``BLOCKED_ACTIONS`` = ``deletion``, ``deletion_request``, ``export``,
  ``export_request``, ``retention_deletion``. ``resource_id`` is optional for
  non-tenant scopes (None means whole resource type) and must be None for
  ``tenant`` scope; bounded identifier validation applies. Actors are optional
  bounded identifiers; secret-like values in actor/resource/id are rejected
  with fixed non-echoing errors.
- ``place_hold(tenant_id, *, scope, reason_code, role, resource_id=None,
  actor=None, hold_id=None, at=None)`` validates allow-listed scope/reason code/
  role, optional own-tenant unique hold id (or generates public ``lgh_<16hex>``),
  records placed_at from the injected clock or aware ``at``, status active, and
  appends one fixed-metadata ``hold_placed`` audit row; returns
  ``{'hold': public_record, 'audit': audit_row}``. Duplicate own-tenant hold id
  raises ``LegalHoldConflict``; same id/scope in another tenant is independent.
- ``release_hold(tenant_id, hold_id, *, role, confirm, actor=None, at=None)``
  requires an allow-listed role and a **distinct** confirmation field: ``confirm``
  must be the exact hold id string (wrong/missing confirmation raises fixed
  ``Release confirmation must match the hold id`` without mutation). Missing/
  foreign hold raises generic ``LegalHoldNotFound('Legal hold not found')``;
  already released raises ``LegalHoldStateError('Legal hold is already
  released')``; successful release records released_at/by role/actor preserving
  placement fields, keeps the record in history as status released, and appends
  a ``hold_released`` audit row. Returns ``{'hold': public_record, 'audit':
  audit_row}``.
- ``get_hold``/``list_holds(active_only=False, scope=None, limit, offset)`` are
  own-tenant public reads (newest placed_at DESC, hold_id ASC; clamped bounded
  pagination; foreign/missing get returns None; same id per tenant independent).
- ``list_audit(tenant_id, hold_id=None, *, limit, offset)`` returns own-tenant
  newest-first fixed audit rows (id, at, tenant_id, hold_id, action, scope,
  resource_id, reason_code, role, actor); SQLite triggers abort UPDATE/DELETE on
  ``pilot_legal_hold_audit``. No arbitrary notes/free text/secrets are stored.
- ``check_action_allowed(tenant_id, *, action, scope=None, resource_id=None,
  at=None)`` is a read-only deterministic hold check for deletion/export-request
  style actions. Action must be in ``BLOCKED_ACTIONS``; scope/resource_id (when
  given) follow the allow-list rules. Matching active (unreleased) own-tenant
  holds: for a tenant-wide target (``scope=None``) any active hold matches; for
  a scope target with ``resource_id=None`` any active hold of that scope
  (including resource-specific holds) matches; for a specific resource target
  tenant-wide holds, whole-scope holds, and same-scope/same-resource_id holds
  match. Returns ``{'tenant_id', 'checked_at', 'action', 'scope',
  'resource_id', 'allowed', 'blocked', 'reason': 'legal_hold'|'no_active_hold',
  'active_hold_ids', 'active_holds'}`` with sorted own-tenant matched public
  hold records. ``assert_action_allowed`` returns the allowed decision or raises
  ``LegalHoldBlockedError`` (status 409, code ``legal_hold_active``, fixed
  message ``Action is blocked by an active legal hold``, decision attribute)
  without mutation. Checks never release holds, write audit rows, call external
  services, send email/webhooks or delete/export data.
- Injected clock: constructor ``now=time.time`` callable (aware datetime/ISO/
  epoch or explicit per-call aware ``at``); naive/non-finite/raising clocks fail
  safely; timestamps are UTC microsecond ISO strings. Synthetic tests only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

HOLD_SCOPES = (
    'tenant', 'site', 'readings', 'feedback', 'documents',
    'export_requests', 'deletion_requests',
)
HOLD_REASON_CODES = (
    'litigation', 'regulatory_investigation', 'external_audit', 'dispute',
    'law_enforcement', 'contractual_obligation',
)
HOLD_ROLES = ('legal_admin', 'compliance_officer', 'tenant_admin')
BLOCKED_ACTIONS = (
    'deletion', 'deletion_request', 'export', 'export_request',
    'retention_deletion',
)
MAX_TENANT_ID_LENGTH = 200
MAX_HOLD_ID_LENGTH = 128
MAX_RESOURCE_ID_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
_HOLD_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_RESOURCE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_legal_holds (
    tenant_id TEXT NOT NULL,
    hold_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('tenant','site','readings','feedback',
                                        'documents','export_requests','deletion_requests')),
    resource_id TEXT,
    reason_code TEXT NOT NULL CHECK(reason_code IN ('litigation',
        'regulatory_investigation','external_audit','dispute','law_enforcement',
        'contractual_obligation')),
    placed_at TEXT NOT NULL,
    placed_by_role TEXT NOT NULL CHECK(placed_by_role IN ('legal_admin',
        'compliance_officer','tenant_admin')),
    placed_by_actor TEXT NOT NULL,
    released_at TEXT,
    released_by_role TEXT,
    released_by_actor TEXT,
    PRIMARY KEY(tenant_id, hold_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_legal_holds_tenant_scope
    ON pilot_legal_holds(tenant_id, scope, resource_id, placed_at);
CREATE TABLE IF NOT EXISTS pilot_legal_hold_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    hold_id TEXT NOT NULL,
    action TEXT NOT NULL,
    scope TEXT NOT NULL,
    resource_id TEXT,
    reason_code TEXT NOT NULL,
    role TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_legal_hold_audit_tenant
    ON pilot_legal_hold_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_legal_hold_audit_no_update
    BEFORE UPDATE ON pilot_legal_hold_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_legal_hold_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_legal_hold_audit_no_delete
    BEFORE DELETE ON pilot_legal_hold_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_legal_hold_audit is append-only'); END;
"""


class LegalHoldError(ValueError):
    """Base safe error for tenant legal-hold operations."""

    status = 400
    code = 'legal_hold_error'


class LegalHoldValidationError(LegalHoldError):
    """Invalid input/query/clock value (never echoes secret values)."""

    status = 422
    code = 'legal_hold_validation_error'


class LegalHoldNotFound(LegalHoldError):
    """Own-tenant legal hold not found (missing/foreign indistinguishable)."""

    status = 404
    code = 'legal_hold_not_found'


class LegalHoldConflict(LegalHoldError):
    """Legal hold id already exists in this tenant."""

    status = 409
    code = 'legal_hold_conflict'


class LegalHoldStateError(LegalHoldError):
    """Requested legal-hold state transition is not allowed."""

    status = 409
    code = 'legal_hold_state_error'


class LegalHoldBlockedError(LegalHoldError):
    """An action is blocked by an active legal hold for this tenant/scope."""

    status = 409
    code = 'legal_hold_active'

    def __init__(self, decision):
        self.decision = decision
        super().__init__('Action is blocked by an active legal hold')


class LegalHoldStorageError(LegalHoldError):
    """Private SQLite legal-hold storage is unavailable."""

    status = 503
    code = 'legal_hold_storage_unavailable'


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise LegalHoldValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise LegalHoldValidationError('tenant_id is invalid')
    return tenant_id


def _clean_hold_id(hold_id, *, allow_none=False):
    if hold_id is None and allow_none:
        return None
    if (not isinstance(hold_id, str) or not hold_id
            or len(hold_id) > MAX_HOLD_ID_LENGTH
            or not _HOLD_ID_RE.match(hold_id)):
        raise LegalHoldValidationError('hold_id is invalid')
    return hold_id


def _clean_scope(scope):
    if not isinstance(scope, str) or scope not in HOLD_SCOPES:
        raise LegalHoldValidationError(
            'scope must be one of: ' + ', '.join(HOLD_SCOPES))
    return scope


def _clean_reason_code(reason_code):
    if not isinstance(reason_code, str) or reason_code not in HOLD_REASON_CODES:
        raise LegalHoldValidationError(
            'reason_code must be one of: ' + ', '.join(HOLD_REASON_CODES))
    return reason_code


def _clean_role(role):
    if not isinstance(role, str) or role not in HOLD_ROLES:
        raise LegalHoldValidationError(
            'role must be one of: ' + ', '.join(HOLD_ROLES))
    return role


def _clean_resource_id(resource_id, scope):
    if resource_id is None:
        return None
    if (not isinstance(resource_id, str) or not resource_id
            or len(resource_id) > MAX_RESOURCE_ID_LENGTH
            or not _RESOURCE_ID_RE.match(resource_id)):
        raise LegalHoldValidationError('resource_id is invalid')
    if scope == 'tenant':
        raise LegalHoldValidationError(
            'resource_id must be null for tenant scope')
    return resource_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise LegalHoldValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise LegalHoldValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise LegalHoldValidationError('actor must not contain secret values')
    return cleaned


def _clean_action(action):
    if not isinstance(action, str) or action not in BLOCKED_ACTIONS:
        raise LegalHoldValidationError(
            'action must be one of: ' + ', '.join(BLOCKED_ACTIONS))
    return action


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise LegalHoldValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise LegalHoldValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise LegalHoldValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise LegalHoldValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise LegalHoldValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise LegalHoldValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise LegalHoldValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise LegalHoldValidationError(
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


class PilotLegalHoldStore:
    """Private SQLite-backed tenant-scoped legal-hold registry."""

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
            raise LegalHoldStorageError(
                'Legal hold storage unavailable') from None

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
            raise LegalHoldStorageError('Legal hold storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Legal hold clock')
        except Exception:
            raise LegalHoldValidationError(
                'Legal hold clock is invalid') from None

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
    def _hold_dict(row):
        return {
            'hold_id': row['hold_id'],
            'tenant_id': row['tenant_id'],
            'scope': row['scope'],
            'resource_id': row['resource_id'],
            'reason_code': row['reason_code'],
            'status': 'active' if row['released_at'] is None else 'released',
            'placed_at': row['placed_at'],
            'placed_by_role': row['placed_by_role'],
            'placed_by_actor': row['placed_by_actor'],
            'released_at': row['released_at'],
            'released_by_role': row['released_by_role'],
            'released_by_actor': row['released_by_actor'],
        }

    @staticmethod
    def _audit_dict(row):
        return {
            'id': row['id'],
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'hold_id': row['hold_id'],
            'action': row['action'],
            'scope': row['scope'],
            'resource_id': row['resource_id'],
            'reason_code': row['reason_code'],
            'role': row['role'],
            'actor': row['actor'],
        }

    def _append_audit_locked(self, at, tenant_id, hold_id, action, scope,
                             resource_id, reason_code, role, actor):
        cursor = self._db.execute(
            'INSERT INTO pilot_legal_hold_audit('
            'at, tenant_id, hold_id, action, scope, resource_id, reason_code,'
            ' role, actor) VALUES(?,?,?,?,?,?,?,?,?)',
            (at, tenant_id, hold_id, action, scope, resource_id, reason_code,
             role, actor))
        row = self._db.execute(
            'SELECT id, at, tenant_id, hold_id, action, scope, resource_id,'
            ' reason_code, role, actor FROM pilot_legal_hold_audit WHERE id=?',
            (cursor.lastrowid,)).fetchone()
        return self._audit_dict(row)

    def _fetch_hold_locked(self, tenant_id, hold_id):
        return self._db.execute(
            'SELECT * FROM pilot_legal_holds WHERE tenant_id=? AND hold_id=?',
            (tenant_id, hold_id)).fetchone()

    def place_hold(self, tenant_id, *, scope, reason_code, role,
                   resource_id=None, actor=None, hold_id=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        scope = _clean_scope(scope)
        resource_id = _clean_resource_id(resource_id, scope)
        reason_code = _clean_reason_code(reason_code)
        role = _clean_role(role)
        actor = _clean_actor(actor)
        hold_id = _clean_hold_id(hold_id, allow_none=True)
        if hold_id is None:
            hold_id = 'lgh_' + secrets.token_hex(8)
        with self._lock:
            self._require_open()
            placed = self._resolve_at(at, 'at')
            stamp = _iso(placed)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._fetch_hold_locked(tenant_id, hold_id) is not None:
                    self._rollback_quietly()
                    raise LegalHoldConflict('Legal hold already exists')
                self._db.execute(
                    'INSERT INTO pilot_legal_holds('
                    'tenant_id, hold_id, scope, resource_id, reason_code,'
                    ' placed_at, placed_by_role, placed_by_actor, released_at,'
                    ' released_by_role, released_by_actor)'
                    ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL)',
                    (tenant_id, hold_id, scope, resource_id, reason_code,
                     stamp, role, actor))
                audit = self._append_audit_locked(
                    stamp, tenant_id, hold_id, 'hold_placed', scope,
                    resource_id, reason_code, role, actor)
                row = self._fetch_hold_locked(tenant_id, hold_id)
                self._db.commit()
            except LegalHoldConflict:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
            return {'hold': self._hold_dict(row), 'audit': audit}

    def release_hold(self, tenant_id, hold_id, *, role, confirm, actor=None,
                     at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        hold_id = _clean_hold_id(hold_id)
        role = _clean_role(role)
        if not isinstance(confirm, str) or confirm != hold_id:
            raise LegalHoldValidationError(
                'Release confirmation must match the hold id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            released = self._resolve_at(at, 'at')
            stamp = _iso(released)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_hold_locked(tenant_id, hold_id)
                if row is None:
                    self._rollback_quietly()
                    raise LegalHoldNotFound('Legal hold not found')
                if row['released_at'] is not None:
                    self._rollback_quietly()
                    raise LegalHoldStateError('Legal hold is already released')
                self._db.execute(
                    'UPDATE pilot_legal_holds SET released_at=?,'
                    ' released_by_role=?, released_by_actor=?'
                    ' WHERE tenant_id=? AND hold_id=? AND released_at IS NULL',
                    (stamp, role, actor, tenant_id, hold_id))
                audit = self._append_audit_locked(
                    stamp, tenant_id, hold_id, 'hold_released', row['scope'],
                    row['resource_id'], row['reason_code'], role, actor)
                updated = self._fetch_hold_locked(tenant_id, hold_id)
                self._db.commit()
            except (LegalHoldNotFound, LegalHoldStateError):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
            return {'hold': self._hold_dict(updated), 'audit': audit}

    def get_hold(self, tenant_id, hold_id):
        tenant_id = _clean_tenant_id(tenant_id)
        hold_id = _clean_hold_id(hold_id)
        with self._lock:
            self._require_open()
            try:
                row = self._fetch_hold_locked(tenant_id, hold_id)
            except sqlite3.Error:
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
            return self._hold_dict(row) if row is not None else None

    def list_holds(self, tenant_id, *, active_only=False, scope=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(active_only, bool):
            raise LegalHoldValidationError('active_only must be boolean')
        if scope is not None:
            scope = _clean_scope(scope)
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset, MAX_LIST_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if active_only:
            clauses.append('released_at IS NULL')
        if scope is not None:
            clauses.append('scope=?')
            params.append(scope)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_legal_holds WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY placed_at DESC, hold_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
            return [self._hold_dict(row) for row in rows]

    def list_audit(self, tenant_id, hold_id=None, *, limit=DEFAULT_AUDIT_LIMIT,
                   offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if hold_id is not None:
            hold_id = _clean_hold_id(hold_id)
        limit = _clamp_limit(limit, DEFAULT_AUDIT_LIMIT, MAX_AUDIT_LIMIT)
        offset = _clamp_offset(offset, MAX_AUDIT_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if hold_id is not None:
            clauses.append('hold_id=?')
            params.append(hold_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT id, at, tenant_id, hold_id, action, scope,'
                    ' resource_id, reason_code, role, actor'
                    ' FROM pilot_legal_hold_audit WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY id DESC LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
            return [self._audit_dict(row) for row in rows]

    def check_action_allowed(self, tenant_id, *, action, scope=None,
                             resource_id=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        action = _clean_action(action)
        if scope is not None:
            scope = _clean_scope(scope)
        resource_id = _clean_resource_id(resource_id, scope)
        if resource_id is not None and scope is None:
            raise LegalHoldValidationError(
                'resource_id requires scope')
        with self._lock:
            self._require_open()
            checked = self._resolve_at(at, 'at')
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_legal_holds'
                    ' WHERE tenant_id=? AND released_at IS NULL'
                    ' ORDER BY hold_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise LegalHoldStorageError(
                    'Legal hold storage unavailable') from None
        matched = []
        for row in rows:
            hold_scope = row['scope']
            hold_resource = row['resource_id']
            if scope is None:
                matched.append(row)
            elif hold_scope == 'tenant':
                matched.append(row)
            elif hold_scope == scope:
                if resource_id is None:
                    matched.append(row)
                elif hold_resource is None or hold_resource == resource_id:
                    matched.append(row)
        holds = [self._hold_dict(row) for row in matched]
        hold_ids = sorted(hold['hold_id'] for hold in holds)
        blocked = bool(hold_ids)
        return {
            'tenant_id': tenant_id,
            'checked_at': _iso(checked),
            'action': action,
            'scope': scope,
            'resource_id': resource_id,
            'allowed': not blocked,
            'blocked': blocked,
            'reason': 'legal_hold' if blocked else 'no_active_hold',
            'active_hold_ids': hold_ids,
            'active_holds': sorted(holds, key=lambda item: item['hold_id']),
        }

    def assert_action_allowed(self, tenant_id, *, action, scope=None,
                              resource_id=None, at=None):
        decision = self.check_action_allowed(
            tenant_id, action=action, scope=scope, resource_id=resource_id,
            at=at)
        if decision['blocked']:
            raise LegalHoldBlockedError(decision)
        return decision


__all__ = [
    'HOLD_SCOPES',
    'HOLD_REASON_CODES',
    'HOLD_ROLES',
    'BLOCKED_ACTIONS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_HOLD_ID_LENGTH',
    'MAX_RESOURCE_ID_LENGTH',
    'MAX_ACTOR_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_AUDIT_LIMIT',
    'MAX_AUDIT_LIMIT',
    'MAX_AUDIT_OFFSET',
    'LegalHoldError',
    'LegalHoldValidationError',
    'LegalHoldNotFound',
    'LegalHoldConflict',
    'LegalHoldStateError',
    'LegalHoldBlockedError',
    'LegalHoldStorageError',
    'PilotLegalHoldStore',
]

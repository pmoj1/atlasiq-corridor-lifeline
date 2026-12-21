"""Tenant feature-flag / pilot configuration backend (A314, stdlib only).

Audit of existing capabilities before this module (2026-12-21):
- ``runtime_config.py`` only validates a public HTTPS origin; ``cloud_server``
  ``load_config`` validates deployment environment variables; neither is a
  per-tenant flag/override store or allowlisted configuration evaluator.
- ``mining_server.py`` has per-instance settings/constants and the pilot-only
  deployment gate, but no tenant-scoped feature flags, defaults/overrides,
  deterministic per-tenant evaluation or unknown-flag fail-closed behavior.
- ``tenant_audit.py`` provides a generic append-only security audit trail for
  events, but there is no feature-flag registry/override/change-audit facility;
  ``TenantAuthStore``/``PilotStore`` and other recent modules hold tenant data
  or lifecycle metadata, not per-tenant feature flags.
- ``pilot_rate_limit.py``/``pilot_usage_metering.py``/``pilot_readiness_checks``
  are operational modules without tenant feature configuration.
No existing feature-flag capability was found, so this module adds ONE new
standalone backend module and tests without editing ``mining_server.py``,
``pilot_admin.py``, ``scripts/atlasiq`` or any other lane's files.

Public contract:
- ``DEFAULT_FLAG_DEFAULTS`` is the built-in allowlist of boolean pilot feature
  flags and their fail-safe defaults. ``FeatureFlagStore(path, *, definitions=None,
  now=None)`` validates a caller-supplied mapping (or uses the built-in
  allowlist): every flag name matches the bounded lowercase pattern, every
  default and stored override is a strict boolean, and unknown flag names are
  rejected on writes. No non-boolean/config-secret value type is accepted.
- ``evaluate(tenant_id, flag_name)`` deterministically resolves one flag from
  the caller tenant's override or the allowlist default. Unknown/malformed flag
  names **fail closed**: the result has ``known: False``, ``enabled/value:
  False``, ``default: None``, ``source: "unknown_fail_closed"`` and
  ``fail_closed: True``; they are never looked up as overrides.
  ``evaluate_all(tenant_id)`` returns all allowlisted flags sorted by name with
  no timestamps/randomness; ``is_enabled`` is a boolean convenience.
- ``set_flag(tenant_id, flag_name, enabled, *, actor=None)`` stores a per-tenant
  boolean override and records a change audit row in the same SQLite
  transaction only when the effective stored state actually changes. Setting
  the same value again is an idempotent no-op with no audit row. ``clear_flag``
  removes one own-tenant override; ``reset_tenant`` removes all own-tenant
  overrides. All three validate the allowlist and strict boolean type before
  writing.
- Change audit rows are tenant-scoped, append-only SQLite rows (UPDATE/DELETE
  triggers abort) with only bounded metadata: id, at, tenant_id, actor, action,
  flag_name, previous_value, new_value (booleans). No free-form detail, config
  strings, passwords, tokens, cookies or secret values are stored; actor text
  matching secret-like patterns is replaced with ``[REDACTED]``. ``list_audit``
  returns only the caller tenant's rows newest-first with bounded pagination;
  ``list_overrides`` returns only own-tenant overrides.
- Storage is private SQLite following ``prepare_private_sqlite`` (0600 file /
  0700 directory; ``:memory:`` supported); callers may pass the existing private
  ``pilot.sqlite3`` path for wiring so existing backup sets include the two
  new tables without adding a database file. Context-manager/close semantics
  are idempotent and closed stores refuse operations.

This module does not edit ``mining_server.py`` or other lane files; exact
synthetic/wiring points are listed in the A314 DONE evidence. Synthetic,
temporary SQLite tests only; no email, network, deployment, secrets, spending,
provider calls or package installs. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

DEFAULT_FLAG_DEFAULTS = {
    'pilot.audit_export': False,
    'pilot.document_ingestion': False,
    'pilot.export_bundle': False,
    'pilot.feedback_loop': True,
    'pilot.maintenance_banner': False,
    'pilot.rate_limits': True,
    'pilot.usage_metering': True,
    'pilot.webhook_delivery': False,
}
FLAG_NAME_PATTERN = r'^[a-z][a-z0-9_.-]{0,63}$'
_FLAG_NAME = re.compile(FLAG_NAME_PATTERN)
MAX_FLAG_NAME_LENGTH = 64
MAX_DEFINITIONS = 256
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
AUDIT_ACTIONS = ('flag_set', 'flag_cleared')
REDACTED = '[REDACTED]'
_SECRET_ACTOR = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_feature_flags (
    tenant_id TEXT NOT NULL,
    flag_name TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, flag_name)
);
CREATE INDEX IF NOT EXISTS idx_pilot_feature_flags_tenant
    ON pilot_feature_flags(tenant_id, flag_name);
CREATE TABLE IF NOT EXISTS pilot_feature_flag_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    flag_name TEXT NOT NULL,
    previous_value INTEGER NOT NULL CHECK(previous_value IN (0, 1)),
    new_value INTEGER NOT NULL CHECK(new_value IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_pilot_feature_flag_audit_tenant
    ON pilot_feature_flag_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_feature_flag_audit_no_update
    BEFORE UPDATE ON pilot_feature_flag_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_feature_flag_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feature_flag_audit_no_delete
    BEFORE DELETE ON pilot_feature_flag_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_feature_flag_audit is append-only'); END;
"""


class FeatureFlagError(ValueError):
    """Safe validation/refusal/storage error for tenant feature flags."""


class UnknownFlagError(FeatureFlagError):
    """Flag name is not in the configured allowlist (writes/clears rejected)."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise FeatureFlagError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise FeatureFlagError('tenant_id is invalid')
    return tenant_id


def _valid_flag_name(flag_name):
    return (isinstance(flag_name, str)
            and _FLAG_NAME.fullmatch(flag_name) is not None)


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FeatureFlagError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise FeatureFlagError('actor is invalid')
    if _SECRET_ACTOR.search(cleaned):
        return REDACTED
    return cleaned


def _validate_definitions(definitions):
    source = DEFAULT_FLAG_DEFAULTS if definitions is None else definitions
    if not isinstance(source, Mapping) or not source:
        raise FeatureFlagError(
            'definitions must be a non-empty mapping of flag names to boolean defaults')
    if len(source) > MAX_DEFINITIONS:
        raise FeatureFlagError(
            f'definitions must contain no more than {MAX_DEFINITIONS} flags')
    normalized = {}
    for flag_name, default in source.items():
        if not _valid_flag_name(flag_name):
            raise FeatureFlagError('invalid feature flag name in definitions')
        if type(default) is not bool:
            raise FeatureFlagError('feature flag defaults must be booleans')
        normalized[flag_name] = default
    return normalized


def _coerce_now(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FeatureFlagError('Feature flag clock is invalid') from None
    else:
        raise FeatureFlagError('Feature flag clock is invalid')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FeatureFlagError('Feature flag clock is invalid') from None


class FeatureFlagStore:
    """SQLite-backed tenant-scoped feature flags, defaults and change audit."""

    def __init__(self, path, *, definitions=None, now=None):
        self._definitions = _validate_definitions(definitions)
        if now is not None and not callable(now):
            raise FeatureFlagError('now must be callable')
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

    @property
    def allowlist(self):
        return tuple(sorted(self._definitions))

    @property
    def defaults(self):
        return dict(self._definitions)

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
            raise FeatureFlagError('Feature flag store is closed')

    def _stamp(self):
        return _coerce_now(self._now()).isoformat(timespec='microseconds')

    def _unknown_result(self, tenant_id, flag_name):
        safe_flag = None
        if (isinstance(flag_name, str) and 0 < len(flag_name) <= MAX_FLAG_NAME_LENGTH
                and all(32 <= ord(char) < 127 for char in flag_name)):
            safe_flag = flag_name
        return {
            'tenant_id': tenant_id,
            'flag': safe_flag,
            'known': False,
            'enabled': False,
            'value': False,
            'default': None,
            'source': 'unknown_fail_closed',
            'overridden': False,
            'fail_closed': True,
        }

    def _known_result(self, tenant_id, flag_name, override):
        default = self._definitions[flag_name]
        if override is None:
            return {
                'tenant_id': tenant_id,
                'flag': flag_name,
                'known': True,
                'enabled': default,
                'value': default,
                'default': default,
                'source': 'default',
                'overridden': False,
                'fail_closed': False,
            }
        return {
            'tenant_id': tenant_id,
            'flag': flag_name,
            'known': True,
            'enabled': override,
            'value': override,
            'default': default,
            'source': 'tenant_override',
            'overridden': True,
            'fail_closed': False,
        }

    def _require_allowed_flag(self, flag_name):
        if not _valid_flag_name(flag_name) or flag_name not in self._definitions:
            raise UnknownFlagError('Unknown feature flag')
        return flag_name

    @staticmethod
    def _audit_row(row):
        return {
            'id': int(row['id']),
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'actor': row['actor'],
            'action': row['action'],
            'flag_name': row['flag_name'],
            'previous_value': bool(row['previous_value']),
            'new_value': bool(row['new_value']),
        }

    def _append_audit_locked(self, at, tenant_id, actor, action,
                             flag_name, previous_value, new_value):
        cursor = self._db.execute(
            'INSERT INTO pilot_feature_flag_audit'
            '(at, tenant_id, actor, action, flag_name, previous_value, new_value)'
            ' VALUES(?,?,?,?,?,?,?)',
            (at, tenant_id, actor, action, flag_name,
             1 if previous_value else 0, 1 if new_value else 0))
        row = self._db.execute(
            'SELECT id, at, tenant_id, actor, action, flag_name,'
            ' previous_value, new_value FROM pilot_feature_flag_audit WHERE id=?',
            (cursor.lastrowid,)).fetchone()
        return self._audit_row(row)

    def evaluate(self, tenant_id, flag_name):
        """Deterministically resolve one flag; unknown names fail closed."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not _valid_flag_name(flag_name) or flag_name not in self._definitions:
            return self._unknown_result(tenant_id, flag_name)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT enabled FROM pilot_feature_flags'
                ' WHERE tenant_id=? AND flag_name=?',
                (tenant_id, flag_name)).fetchone()
        override = None if row is None else bool(row['enabled'])
        return self._known_result(tenant_id, flag_name, override)

    get_flag = evaluate

    def evaluate_all(self, tenant_id):
        """Return all allowlisted flags sorted by name with deterministic values."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT flag_name, enabled FROM pilot_feature_flags'
                ' WHERE tenant_id=? ORDER BY flag_name', (tenant_id,)).fetchall()
        overrides = {
            row['flag_name']: bool(row['enabled'])
            for row in rows
            if row['flag_name'] in self._definitions
        }
        flags = {}
        for flag_name in sorted(self._definitions):
            flags[flag_name] = self._known_result(
                tenant_id, flag_name, overrides.get(flag_name))
        return {'tenant_id': tenant_id, 'flags': flags}

    all_flags = evaluate_all

    def is_enabled(self, tenant_id, flag_name):
        return bool(self.evaluate(tenant_id, flag_name)['enabled'])

    def set_flag(self, tenant_id, flag_name, enabled, *, actor=None):
        """Set one allowlisted per-tenant boolean override with change audit."""
        tenant_id = _clean_tenant_id(tenant_id)
        flag_name = self._require_allowed_flag(flag_name)
        if type(enabled) is not bool:
            raise FeatureFlagError('enabled must be a boolean')
        actor = _clean_actor(actor)
        default = self._definitions[flag_name]
        stamp = self._stamp()
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT enabled FROM pilot_feature_flags'
                    ' WHERE tenant_id=? AND flag_name=?',
                    (tenant_id, flag_name)).fetchone()
                if row is not None and bool(row['enabled']) == enabled:
                    self._db.rollback()
                    result = self._known_result(tenant_id, flag_name, enabled)
                    result.update(changed=False, audit=None)
                    return result
                if row is None and enabled == default:
                    self._db.rollback()
                    result = self._known_result(tenant_id, flag_name, None)
                    result.update(changed=False, audit=None)
                    return result
                previous = (bool(row['enabled']) if row is not None else default)
                self._db.execute(
                    'INSERT INTO pilot_feature_flags'
                    '(tenant_id, flag_name, enabled, updated_at, updated_by)'
                    ' VALUES(?,?,?,?,?)'
                    ' ON CONFLICT(tenant_id, flag_name) DO UPDATE SET'
                    ' enabled=excluded.enabled, updated_at=excluded.updated_at,'
                    ' updated_by=excluded.updated_by',
                    (tenant_id, flag_name, 1 if enabled else 0, stamp, actor))
                audit = self._append_audit_locked(
                    stamp, tenant_id, actor, 'flag_set', flag_name,
                    previous, enabled)
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        result = self._known_result(tenant_id, flag_name, enabled)
        result.update(changed=True, audit=audit)
        return result

    def clear_flag(self, tenant_id, flag_name, *, actor=None):
        """Remove one own-tenant override, reverting to allowlist default."""
        tenant_id = _clean_tenant_id(tenant_id)
        flag_name = self._require_allowed_flag(flag_name)
        actor = _clean_actor(actor)
        default = self._definitions[flag_name]
        stamp = self._stamp()
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    'SELECT enabled FROM pilot_feature_flags'
                    ' WHERE tenant_id=? AND flag_name=?',
                    (tenant_id, flag_name)).fetchone()
                if row is None:
                    self._db.rollback()
                    result = self._known_result(tenant_id, flag_name, None)
                    result.update(changed=False, audit=None)
                    return result
                previous = bool(row['enabled'])
                self._db.execute(
                    'DELETE FROM pilot_feature_flags'
                    ' WHERE tenant_id=? AND flag_name=?',
                    (tenant_id, flag_name))
                audit = self._append_audit_locked(
                    stamp, tenant_id, actor, 'flag_cleared', flag_name,
                    previous, default)
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        result = self._known_result(tenant_id, flag_name, None)
        result.update(changed=True, audit=audit)
        return result

    def reset_tenant(self, tenant_id, *, actor=None):
        """Clear all own-tenant overrides with one audit row per cleared flag."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        stamp = self._stamp()
        audits = []
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                rows = self._db.execute(
                    'SELECT flag_name, enabled FROM pilot_feature_flags'
                    ' WHERE tenant_id=? ORDER BY flag_name',
                    (tenant_id,)).fetchall()
                for row in rows:
                    flag_name = row['flag_name']
                    if flag_name not in self._definitions:
                        continue
                    previous = bool(row['enabled'])
                    default = self._definitions[flag_name]
                    self._db.execute(
                        'DELETE FROM pilot_feature_flags'
                        ' WHERE tenant_id=? AND flag_name=?',
                        (tenant_id, flag_name))
                    audits.append(self._append_audit_locked(
                        stamp, tenant_id, actor, 'flag_cleared', flag_name,
                        previous, default))
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'tenant_id': tenant_id,
            'changed_count': len(audits),
            'audits': audits,
        }

    def list_overrides(self, tenant_id):
        """Return own-tenant overrides only, sorted by flag name."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT flag_name, enabled, updated_at, updated_by'
                ' FROM pilot_feature_flags WHERE tenant_id=? ORDER BY flag_name',
                (tenant_id,)).fetchall()
        result = []
        for row in rows:
            if row['flag_name'] not in self._definitions:
                continue
            result.append({
                'tenant_id': tenant_id,
                'flag': row['flag_name'],
                'enabled': bool(row['enabled']),
                'updated_at': row['updated_at'],
                'updated_by': row['updated_by'],
            })
        return result

    def list_audit(self, tenant_id, *, limit=DEFAULT_AUDIT_LIMIT,
                   offset=0):
        """Return own-tenant change audit rows newest first (no secret values)."""
        tenant_id = _clean_tenant_id(tenant_id)
        try:
            limit = max(1, min(int(limit), MAX_AUDIT_LIMIT))
        except (TypeError, ValueError, OverflowError):
            limit = DEFAULT_AUDIT_LIMIT
        try:
            offset = max(0, min(int(offset), MAX_AUDIT_OFFSET))
        except (TypeError, ValueError, OverflowError):
            offset = 0
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT id, at, tenant_id, actor, action, flag_name,'
                ' previous_value, new_value FROM pilot_feature_flag_audit'
                ' WHERE tenant_id=? ORDER BY id DESC LIMIT ? OFFSET ?',
                (tenant_id, limit, offset)).fetchall()
        return [self._audit_row(row) for row in rows]


FeatureFlags = FeatureFlagStore

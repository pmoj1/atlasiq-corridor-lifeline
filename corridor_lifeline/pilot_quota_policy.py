"""Tenant-scoped pilot quota policy registry backend (A337, stdlib only).

Audit of existing quota/usage/rate-limit/policy code before this module
(2026-12-21):
- ``pilot_usage_metering.py`` (A307) records an idempotent usage-event ledger
  for fixed metrics ``api_calls``/``documents``/``exports`` over global
  ``day``/``month`` periods and evaluates transient caller-supplied limits via
  ``quota_state``/``evaluate_quota`` (states ``ok``/``warning``/``exceeded``).
  It is a usage event ledger/evaluator, NOT a tenant-scoped policy registry:
  it stores no per-tenant policy records, no configurable resource-name/
  limit/window policy objects, no policy create/update APIs and no append-only
  policy change history. This module never records or reads usage events; it
  accepts only caller-supplied synthetic usage counts.
- ``pilot_usage_alerts.py`` (A320) is pure threshold alert planning over
  A307-style usage inputs with cooldown/dedupe state, not a stored quota policy
  registry or change history.
- ``pilot_rate_limit.py`` (A305) provides token-bucket/sliding-window request
  rate limiters, not tenant quota limit/window policies.
- ``pilot_feature_flags.py`` (A314) stores per-tenant boolean flag overrides
  with change audit; flags are not quota limits/windows and it evaluates no
  usage counts. ``pilot_config_changes.py`` (A329) is a generic config-change
  proposal/approval/rollback lifecycle; ``pilot_session_policy.py`` (A317) is
  session TTL/cap policy; ``pilot_export_requests.py`` (A330) is an export
  request lifecycle; none is a tenant quota policy registry.
- ``tenant_auth.py``/``tenant_audit.py`` are auth/generic audit stores and
  ``mining_server.limited`` is an in-memory per-minute rate limiter. Repo-wide
  grep found no existing tenant quota policy registry/change-history module
  and no ``pilot_quota_policy.py``. A337 therefore adds ONE new standalone
  stdlib module + NEW tests only without editing ``mining_server.py``,
  ``pilot_usage_metering.py``, ``pilot_usage_alerts.py``,
  ``pilot_feature_flags.py`` or any other lane file.

Limits and windows are caller-configured operational unit-count examples only:
there are no default quota tiers, no pricing/currency/billing/cost fields, no
commercial commitments and no invented customer/licence values. Nothing here
performs enforcement of real traffic, records real usage, exports data, sends
email/webhooks or calls a network/provider/external service.

``PilotQuotaPolicyRegistry(path, *, now=None, id_generator=None)`` uses a
caller-supplied private SQLite file prepared via ``prepare_private_sqlite``
(0600 file / 0700 parent; ``:memory:`` supported; wiring should pass the
existing private ``pilot.sqlite3`` so the existing backup/restore set covers
it) with two tables:
- ``pilot_quota_policies``: one current policy per ``(tenant_id,
  resource_name)`` with a stable generated ``policy_id`` (``qpl_`` + 24 hex,
  optional deterministic ``id_generator`` with collision retry), non-negative
  integer ``limit``, window in ``hour``/``day``/``week``/``month``, monotonic
  integer ``revision``, created/updated timestamps and actors.
- ``pilot_quota_policy_history``: append-only chronological policy change
  history (SQLite no-update/no-delete triggers) with tenant/policy/resource,
  action ``created``/``updated``, revision, previous limit/window (``None`` on
  create), new limit/window, actor and ``changed_at``. No free-text reason or
  secret fields exist.

Public API:
- ``set_policy(tenant_id, resource_name, *, limit, window, actor)`` validates
  identifiers, ``limit`` (non-negative whole number up to
  ``MAX_QUOTA_LIMIT``; ``0`` is a zero-quota policy where any non-negative usage
  is exceeded), ``window`` and ``actor``, creates the policy at revision 1
  with a ``created`` history row, or updates limit/window at revision + 1 with
  an ``updated`` history row recording previous and new values. Setting the
  same limit and window again is an idempotent no-op with ``changed: False``,
  no new history row and no timestamp/actor mutation. Returns
  ``{'policy': <public record>, 'changed': bool, 'history': <history record or
  None>}``.
- ``get_policy(tenant_id, resource_name)`` returns own-tenant public policy
  metadata or ``None`` for missing/foreign targets (no existence leak).
- ``list_policies(tenant_id, *, window=None, limit=200, offset=0)`` returns
  own-tenant policies sorted by ``resource_name`` ascending with optional
  window filter and bounded pagination (``{'items': [...], 'count': n}``).
- ``evaluate_quota_usage(limit, used, *, warning_percent=80)`` is a pure,
  deterministic evaluation of supplied synthetic counts: ``used >= limit`` ->
  ``exceeded`` (zero limit always exceeded); otherwise
  ``used * 100 >= limit * warning_percent`` -> ``near_limit``; otherwise
  ``allowed``. Returns limit/used/remaining/warning_percent/result plus
  ``within_limit`` (result is allowed or near_limit), ``is_near_limit`` and
  ``is_exceeded`` flags. No clock, I/O, policy lookup or mutation.
- ``check_usage(tenant_id, resource_name, used, *,
  warning_percent=80)`` looks up the own-tenant current policy and returns its
  public policy identity (``policy_id``/``policy_revision``/``window``/limit)
  with the pure evaluation fields, ``checked_at`` from the injected clock and
  the exact result name ``allowed``/``near_limit``/``exceeded``. Missing or
  foreign-tenant policy raises the same generic
  ``QuotaPolicyNotFoundError("Quota policy not found")`` without echoing the
  tenant/resource/actor. Checks are read-only: they store no usage count, no
  event and mutate no policy/history.
- ``list_history(tenant_id, *, resource_name=None, limit=200, offset=0)``
  returns own-tenant chronological append-only policy change history with
  optional resource filter and bounded pagination.

Strict tenant isolation: every policy and history row is keyed/filtered by
``tenant_id``; same resource names and same generated policy ids may exist
independently in different tenants, and cross-tenant lookups/checks/lists
cannot see or mutate another tenant's policy or history. All input validation
errors are fixed generic messages that never echo invalid raw input or
secret-like values; unknown keyword arguments are rejected by Python signatures
and never stored. No credentials, passwords, tokens, cookies, secrets or
free-text notes are accepted, generated, stored, logged or echoed. Storage
errors, closed stores, invalid clocks and invalid id generators fail closed
with fixed secret-free errors. Synthetic tests only; **NOT YET READY FOR
PILOTS** retained.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

POLICIES_TABLE = 'pilot_quota_policies'
HISTORY_TABLE = 'pilot_quota_policy_history'
POLICY_ID_PREFIX = 'qpl_'
POLICY_ID_BYTES = 12
POLICY_ID_PATTERN = r'^qpl_[0-9a-f]{24}$'
_POLICY_ID_RE = re.compile(POLICY_ID_PATTERN)
RESOURCE_NAME_PATTERN = r'^[a-z][a-z0-9_.-]{0,63}$'
_RESOURCE_NAME_RE = re.compile(RESOURCE_NAME_PATTERN)
SUPPORTED_WINDOWS = ('hour', 'day', 'week', 'month')
HISTORY_ACTIONS = ('created', 'updated')
QUOTA_RESULTS = ('allowed', 'near_limit', 'exceeded')
DEFAULT_WARNING_PERCENT = 80
MAX_QUOTA_LIMIT = 1_000_000_000_000
MAX_USAGE_COUNT = 1_000_000_000_000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {POLICIES_TABLE} (
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    resource_name TEXT NOT NULL,
    limit_value INTEGER NOT NULL CHECK(limit_value >= 0),
    window_name TEXT NOT NULL CHECK(window_name IN ('hour','day','week','month')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, policy_id),
    UNIQUE(tenant_id, resource_name)
);
CREATE INDEX IF NOT EXISTS idx_pilot_quota_policies_tenant
    ON {POLICIES_TABLE}(tenant_id, resource_name);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    resource_name TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    previous_limit INTEGER,
    previous_window TEXT,
    new_limit INTEGER NOT NULL,
    new_window TEXT NOT NULL,
    actor TEXT NOT NULL,
    changed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_quota_policy_history_tenant
    ON {HISTORY_TABLE}(tenant_id, history_id);
CREATE INDEX IF NOT EXISTS idx_pilot_quota_policy_history_resource
    ON {HISTORY_TABLE}(tenant_id, resource_name, history_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_quota_policy_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot quota policy history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_quota_policy_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot quota policy history is append-only'); END;
"""


class QuotaPolicyError(ValueError):
    """Safe base error for pilot quota policy registry operations."""


class QuotaPolicyValidationError(QuotaPolicyError):
    """Invalid identifier/resource/limit/window/count input (never echoes values)."""


class QuotaPolicyNotFoundError(QuotaPolicyError):
    """Generic own-tenant policy-not-found error (foreign and missing alike)."""


class QuotaPolicyStorageError(QuotaPolicyError):
    """Private quota policy storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise QuotaPolicyValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise QuotaPolicyValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_resource_name(value):
    if (not isinstance(value, str) or len(value) > 64
            or not _RESOURCE_NAME_RE.fullmatch(value)):
        raise QuotaPolicyValidationError("resource_name is invalid")
    return value


def _clean_limit(value):
    if (type(value) is not int or value < 0
            or value > MAX_QUOTA_LIMIT):
        raise QuotaPolicyValidationError(
            "limit must be an integer from 0 to %d" % MAX_QUOTA_LIMIT)
    return value


def _clean_used(value):
    if (type(value) is not int or value < 0
            or value > MAX_USAGE_COUNT):
        raise QuotaPolicyValidationError(
            "used must be an integer from 0 to %d" % MAX_USAGE_COUNT)
    return value


def _clean_warning_percent(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise QuotaPolicyValidationError(
            "warning_percent must be an integer from 1 to 100")
    return value


def _clean_window(value):
    if not isinstance(value, str) or value not in SUPPORTED_WINDOWS:
        raise QuotaPolicyValidationError(
            "window must be one of: " + ", ".join(SUPPORTED_WINDOWS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise QuotaPolicyValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise QuotaPolicyValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise QuotaPolicyError("Quota policy clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise QuotaPolicyError("Quota policy clock is invalid") from None
    if not math.isfinite(number):
        raise QuotaPolicyError("Quota policy clock is invalid")
    return number


def evaluate_quota_usage(limit, used, *,
                         warning_percent=DEFAULT_WARNING_PERCENT):
    """Pure deterministic allowed/near_limit/exceeded evaluation of counts."""
    limit = _clean_limit(limit)
    used = _clean_used(used)
    warning_percent = _clean_warning_percent(warning_percent)
    remaining = limit - used if used < limit else 0
    if used >= limit:
        result = 'exceeded'
    elif used * 100 >= limit * warning_percent:
        result = 'near_limit'
    else:
        result = 'allowed'
    return {
        'limit': limit,
        'used': used,
        'remaining': remaining,
        'warning_percent': warning_percent,
        'result': result,
        'within_limit': result != 'exceeded',
        'is_near_limit': result == 'near_limit',
        'is_exceeded': result == 'exceeded',
    }


class PilotQuotaPolicyRegistry:
    """Private SQLite-backed tenant-scoped quota policy registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise QuotaPolicyValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise QuotaPolicyValidationError(
                'id_generator must be callable')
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
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise QuotaPolicyStorageError(
                'Quota policy storage unavailable') from None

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
            raise QuotaPolicyStorageError(
                'Quota policy storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise QuotaPolicyError("Quota policy clock is invalid") from None
        return _coerce_clock(value)

    def _new_policy_id(self):
        if self._id_generator is None:
            return POLICY_ID_PREFIX + secrets.token_hex(POLICY_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise QuotaPolicyError(
                "Quota policy id generator is invalid") from None
        if not isinstance(value, str) or not _POLICY_ID_RE.fullmatch(value):
            raise QuotaPolicyError(
                "Quota policy id generator is invalid")
        return value

    @staticmethod
    def _public_policy(row):
        return {
            'policy_id': row['policy_id'],
            'tenant_id': row['tenant_id'],
            'resource_name': row['resource_name'],
            'limit': int(row['limit_value']),
            'window': row['window_name'],
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
        }

    @staticmethod
    def _public_history(row):
        return {
            'history_id': int(row['history_id']),
            'tenant_id': row['tenant_id'],
            'policy_id': row['policy_id'],
            'resource_name': row['resource_name'],
            'action': row['action'],
            'revision': int(row['revision']),
            'previous_limit': row['previous_limit'],
            'previous_window': row['previous_window'],
            'new_limit': int(row['new_limit']),
            'new_window': row['new_window'],
            'actor': row['actor'],
            'changed_at': row['changed_at'],
        }

    def _fetch_policy_locked(self, tenant_id, resource_name):
        try:
            return self._db.execute(
                "SELECT * FROM " + POLICIES_TABLE +
                " WHERE tenant_id=? AND resource_name=?",
                (tenant_id, resource_name)).fetchone()
        except sqlite3.Error:
            raise QuotaPolicyStorageError(
                'Quota policy storage unavailable') from None

    def _fetch_history_locked(self, tenant_id, history_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + HISTORY_TABLE +
                " WHERE tenant_id=? AND history_id=?",
                (tenant_id, history_id)).fetchone()
        except sqlite3.Error:
            raise QuotaPolicyStorageError(
                'Quota policy storage unavailable') from None

    def _append_history_locked(self, tenant_id, policy_id, resource_name,
                               action, revision, previous_limit,
                               previous_window, new_limit, new_window, actor,
                               changed_at):
        try:
            cursor = self._db.execute(
                "INSERT INTO " + HISTORY_TABLE +
                "(tenant_id,policy_id,resource_name,action,revision,"
                "previous_limit,previous_window,new_limit,new_window,actor,"
                "changed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (tenant_id, policy_id, resource_name, action, revision,
                 previous_limit, previous_window, new_limit, new_window,
                 actor, changed_at))
            row = self._fetch_history_locked(tenant_id, cursor.lastrowid)
        except sqlite3.Error:
            raise QuotaPolicyStorageError(
                'Quota policy storage unavailable') from None
        return self._public_history(row)

    def set_policy(self, tenant_id, resource_name, *, limit, window, actor):
        """Create or update one own-tenant quota policy; log append-only history."""
        tenant_id = _clean_tenant_id(tenant_id)
        resource_name = _clean_resource_name(resource_name)
        limit = _clean_limit(limit)
        window = _clean_window(window)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            existing = self._fetch_policy_locked(tenant_id, resource_name)
            if existing is not None:
                if (int(existing['limit_value']) == limit
                        and existing['window_name'] == window):
                    return {'policy': self._public_policy(existing),
                            'changed': False, 'history': None}
                new_revision = int(existing['revision']) + 1
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "UPDATE " + POLICIES_TABLE +
                        " SET limit_value=?, window_name=?, revision=?,"
                        " updated_at=?, updated_by=?"
                        " WHERE tenant_id=? AND resource_name=?",
                        (limit, window, new_revision, now, actor,
                         tenant_id, resource_name))
                    history = self._append_history_locked(
                        tenant_id, existing['policy_id'], resource_name,
                        'updated', new_revision,
                        int(existing['limit_value']),
                        existing['window_name'], limit, window, actor, now)
                    updated = self._fetch_policy_locked(
                        tenant_id, resource_name)
                    self._db.commit()
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise QuotaPolicyStorageError(
                        'Quota policy storage unavailable') from None
                return {'policy': self._public_policy(updated),
                        'changed': True, 'history': history}
            for _attempt in range(5):
                policy_id = self._new_policy_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + POLICIES_TABLE +
                        "(tenant_id,policy_id,resource_name,limit_value,"
                        "window_name,revision,created_at,created_by,"
                        "updated_at,updated_by)"
                        " VALUES(?,?,?,?,?,1,?,?,?,?)",
                        (tenant_id, policy_id, resource_name, limit, window,
                         now, actor, now, actor))
                    history = self._append_history_locked(
                        tenant_id, policy_id, resource_name, 'created', 1,
                        None, None, limit, window, actor, now)
                    row = self._fetch_policy_locked(tenant_id, resource_name)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise QuotaPolicyStorageError(
                        'Quota policy storage unavailable') from None
                return {'policy': self._public_policy(row),
                        'changed': True, 'history': history}
        raise QuotaPolicyStorageError(
            'Could not allocate quota policy id')

    def get_policy(self, tenant_id, resource_name):
        """Return own-tenant public policy metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        resource_name = _clean_resource_name(resource_name)
        with self._lock:
            self._require_open()
            row = self._fetch_policy_locked(tenant_id, resource_name)
            return None if row is None else self._public_policy(row)

    def list_policies(self, tenant_id, *, window=None, limit=DEFAULT_QUERY_LIMIT,
                      offset=0):
        """List own-tenant policies sorted by resource_name ascending."""
        tenant_id = _clean_tenant_id(tenant_id)
        if window is not None:
            window = _clean_window(window)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if window is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + POLICIES_TABLE +
                        " WHERE tenant_id=? ORDER BY resource_name ASC",
                        (tenant_id,)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + POLICIES_TABLE +
                        " WHERE tenant_id=? AND window_name=?"
                        " ORDER BY resource_name ASC",
                        (tenant_id, window)).fetchall()
            except sqlite3.Error:
                raise QuotaPolicyStorageError(
                    'Quota policy storage unavailable') from None
            items = [self._public_policy(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_history(self, tenant_id, *, resource_name=None,
                     limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only policy change history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if resource_name is not None:
            resource_name = _clean_resource_name(resource_name)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if resource_name is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + HISTORY_TABLE +
                        " WHERE tenant_id=? ORDER BY history_id ASC"
                        " LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + HISTORY_TABLE +
                        " WHERE tenant_id=? AND resource_name=?"
                        " ORDER BY history_id ASC LIMIT ? OFFSET ?",
                        (tenant_id, resource_name, limit, offset)).fetchall()
            except sqlite3.Error:
                raise QuotaPolicyStorageError(
                    'Quota policy storage unavailable') from None
            return {'items': [self._public_history(row) for row in rows],
                    'count': len(rows)}

    def check_usage(self, tenant_id, resource_name, used, *,
                    warning_percent=DEFAULT_WARNING_PERCENT):
        """Evaluate supplied usage count against the own-tenant current policy."""
        tenant_id = _clean_tenant_id(tenant_id)
        resource_name = _clean_resource_name(resource_name)
        _clean_used(used)
        _clean_warning_percent(warning_percent)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_policy_locked(tenant_id, resource_name)
            if row is None:
                raise QuotaPolicyNotFoundError("Quota policy not found")
            evaluation = evaluate_quota_usage(
                int(row['limit_value']), used,
                warning_percent=warning_percent)
            return {
                'tenant_id': tenant_id,
                'resource_name': resource_name,
                'policy_id': row['policy_id'],
                'policy_revision': int(row['revision']),
                'window': row['window_name'],
                **evaluation,
                'checked_at': now,
            }


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "DEFAULT_WARNING_PERCENT",
    "HISTORY_ACTIONS",
    "HISTORY_TABLE",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_QUOTA_LIMIT",
    "MAX_USAGE_COUNT",
    "POLICIES_TABLE",
    "POLICY_ID_PATTERN",
    "PilotQuotaPolicyRegistry",
    "QUOTA_RESULTS",
    "QuotaPolicyError",
    "QuotaPolicyNotFoundError",
    "QuotaPolicyStorageError",
    "QuotaPolicyValidationError",
    "RESOURCE_NAME_PATTERN",
    "SUPPORTED_WINDOWS",
    "evaluate_quota_usage",
]

"""Tenant-scoped time-boxed operator support-access grants (A324, stdlib only).

Audit of existing tenant/auth/audit/invitation code before this module
(2026-12-21):
- ``tenant_auth.py`` owns private ``auth.sqlite3`` tenants/users/sessions and
  hash-chained auth audit; user roles are only ``admin``/``member`` metadata
  and there is no support-operator access grant, approval, expiry, revoke or
  read-only/write scope concept.
- ``tenant_audit.py`` (A293) is a tenant-scoped append-only generic security
  audit trail; it records audit events but does not manage support-access
  grant objects or approval lifecycle.
- ``pilot_invitations.py`` (A316) manages tenant user invitation tokens with
  hashed single-use tokens/expiry/revoke; it is an invitation facility, not an
  operator support-access grant. No support-access/impersonation/delegation
  capability exists in code (grep found none), so this module adds ONE new
  standalone backend module + tests without editing ``tenant_auth.py``,
  ``tenant_audit.py``, ``pilot_invitations.py``, ``mining_server.py`` or any
  other lane file.

``SupportAccessStore(data_dir, *, now=None, id_generator=None)`` adds two
tables inside the existing private ``auth.sqlite3`` file (so existing
backup/restore snapshots include them; no new database file):
``pilot_support_access_grants`` and append-only
``pilot_support_access_events`` (SQLite no-update/no-delete triggers). The
store uses only existing private-directory/SQLite helpers from
``tenant_auth`` and stores only grant identifiers, tenant/operator/requester/
approver/revoker identifiers, scope, duration, lifecycle timestamps/state and
safe structural audit detail — **no credentials, passwords, tokens, cookies,
secrets or free-text notes are accepted, generated, stored or logged**. This
module performs no logging, no network/provider/external calls, no email/
webhook sending, no deployment or persistence beyond its local SQLite tables.
A caller-supplied deterministic clock (``now``) controls expiry; tests use an
injected clock and optional id generator for deterministic synthetic records.

Public lifecycle:
- ``request_grant(tenant_id, *, operator_id, scope, requested_by,
  duration_seconds)``: validates an existing active tenant (``tenants`` and
  optional ``tenant_access_state`` as in invitations), identifiers, scope in
  ``read_only``/``write`` and duration as a positive whole number of seconds
  up to ``MAX_GRANT_DURATION_SECONDS`` (30 days safety cap; caller selects the
  actual duration, no default is invented). Creates a ``requested`` grant and
  append-only ``requested`` audit event; returns public metadata with no
  secret fields.
- ``approve_grant(tenant_id, grant_id, *, approver)`` / ``deny_grant(...,
  approver=...)``: only a ``requested`` own-tenant grant can be decided;
  approval requires an active tenant and ``approver != requested_by`` (no
  self-approval), sets ``approved_at = now`` and ``expires_at = now +
  duration_seconds`` (the grant becomes ``active`` until that instant);
  denial records ``denied_at``/``decided_by``. Foreign/missing grants raise
  the same generic ``SupportAccessNotFoundError``.
- ``revoke_grant(tenant_id, grant_id, *, actor)``: own-tenant only; requested
  or approved/active/expired grants become ``revoked`` (idempotent repeat
  returns the original record with no new event); denied grants cannot be
  revoked; foreign/missing ids raise generic not-found.
- ``get_grant``/``list_grants``: own-tenant public-only reads with computed
  status ``requested``/``denied``/``revoked``/``active``/``expired`` (expired
  when ``now >= expires_at``); foreign/missing get returns ``None`` and never
  leaks another tenant's grant.
- ``require_active_grant(tenant_id, grant_id, *, required_scope,
  operator_id=None)``: returns public metadata only for an own-tenant active
  (approved, unexpired, unrevoked) grant whose stored scope permits
  ``required_scope`` (``write`` allows read_only/write; ``read_only`` allows
  only read_only) and whose operator matches when supplied; every failure —
  foreign/missing/requested/denied/revoked/expired/wrong operator/insufficient
  scope — raises the same generic ``SupportAccessDeniedError``.
- ``list_events(tenant_id, *, limit=..., offset=...)``: own-tenant chronological
  append-only audit records (``requested``/``approved``/``denied``/``revoked``)
  containing tenant/grant/action/actor/at and safe structural detail only.
- ``scope_allows(grant_scope, required_scope)``: pure scope-level check.

Wiring points are listed in the A324 DONE entry; this module is not wired into
``mining_server.py`` or CLI and implements no transport/sending. Synthetic
tests only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_directory, prepare_private_sqlite

GRANTS_TABLE = "pilot_support_access_grants"
EVENTS_TABLE = "pilot_support_access_events"
GRANT_ID_PREFIX = "sag_"
GRANT_ID_BYTES = 12
GRANT_ID_PATTERN = r"^sag_[0-9a-f]{24}$"
_GRANT_ID_RE = re.compile(GRANT_ID_PATTERN)
SCOPES = ("read_only", "write")
RAW_STATES = ("requested", "approved", "denied", "revoked")
STATUS_VALUES = ("requested", "active", "expired", "denied", "revoked")
EVENT_ACTIONS = ("requested", "approved", "denied", "revoked")
MAX_GRANT_DURATION_SECONDS = 30 * 24 * 3600
MAX_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {GRANTS_TABLE} (
    grant_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    operator_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('read_only','write')),
    requested_by TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
    requested_at REAL NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('requested','approved','denied','revoked')),
    approved_at REAL,
    expires_at REAL,
    denied_at REAL,
    decided_by TEXT,
    revoked_at REAL,
    revoked_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_grants_tenant
    ON {GRANTS_TABLE}(tenant_id, requested_at DESC, grant_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('requested','approved','denied','revoked')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot support access events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot support access events are append-only'); END;
"""


class SupportAccessError(ValueError):
    """Safe base error for pilot support-access grant operations."""


class SupportAccessValidationError(SupportAccessError):
    """Invalid identifier/scope/duration/query input (never echoes raw values)."""


class SupportAccessNotFoundError(SupportAccessError):
    """Generic own-tenant grant-not-found error (foreign and missing alike)."""


class SupportAccessStateError(SupportAccessError):
    """Requested lifecycle transition is not allowed for the current state."""


class SupportAccessDeniedError(SupportAccessError):
    """Generic active-grant denial (foreign/missing/state/scope/operator all alike)."""


class SupportAccessStorageError(SupportAccessError):
    """Private support-access storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise SupportAccessValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise SupportAccessValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_ID_LENGTH)


def _clean_operator_id(value):
    return _clean_text(value, "operator_id", MAX_ID_LENGTH)


def _clean_actor(value, label):
    return _clean_text(value, label, MAX_ACTOR_LENGTH)


def _clean_grant_id(value):
    if not isinstance(value, str) or not _GRANT_ID_RE.fullmatch(value):
        raise SupportAccessValidationError("grant_id is invalid")
    return value


def _clean_scope(value, label="scope"):
    if not isinstance(value, str) or value not in SCOPES:
        raise SupportAccessValidationError(label + " must be one of: " + ", ".join(SCOPES))
    return value


def _clean_duration(value):
    if (type(value) is not int or value < 1
            or value > MAX_GRANT_DURATION_SECONDS):
        raise SupportAccessValidationError(
            "duration_seconds must be an integer from 1 to %d"
            % MAX_GRANT_DURATION_SECONDS)
    return value


def _clean_limit_offset(limit, offset):
    if (type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT):
        raise SupportAccessValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if (type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET):
        raise SupportAccessValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SupportAccessError("Support access clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SupportAccessError("Support access clock is invalid") from None
    if not math.isfinite(number):
        raise SupportAccessError("Support access clock is invalid")
    return number


def scope_allows(grant_scope, required_scope):
    """Return True only when a grant scope permits the required access scope."""
    grant = _clean_scope(grant_scope, "grant_scope")
    required = _clean_scope(required_scope, "required_scope")
    return grant == "write" or (grant == "read_only" and required == "read_only")


class SupportAccessStore:
    """Private SQLite-backed tenant-scoped support-access grant store."""

    def __init__(self, data_dir, *, now=None, id_generator=None):
        self.data_dir = prepare_private_directory(Path(data_dir))
        self.db_path = self.data_dir / "auth.sqlite3"
        prepare_private_sqlite(self.db_path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError("now must be callable")
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError("id_generator must be callable")
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                str(self.db_path), timeout=5, check_same_thread=False)
            os.chmod(self.db_path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise SupportAccessStorageError("Support access storage unavailable") from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, "_db", None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, "_db", None) is None:
            raise SupportAccessStorageError("Support access storage unavailable")

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise SupportAccessError("Support access clock is invalid") from None
        return _coerce_clock(value)

    def _new_grant_id(self):
        if self._id_generator is None:
            return GRANT_ID_PREFIX + secrets.token_hex(GRANT_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise SupportAccessError("Support access grant id generator is invalid") from None
        if not isinstance(value, str) or not _GRANT_ID_RE.fullmatch(value):
            raise SupportAccessError("Support access grant id generator is invalid")
        return value

    def _tenant_active_locked(self, tenant_id):
        try:
            tenant = self._db.execute(
                "SELECT id FROM tenants WHERE id=?", (tenant_id,)).fetchone()
        except sqlite3.Error:
            raise SupportAccessStorageError("Support access storage unavailable") from None
        if tenant is None:
            raise SupportAccessError("Tenant not found")
        try:
            table = self._db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='tenant_access_state'").fetchone()
            if table is not None:
                state = self._db.execute(
                    "SELECT status FROM tenant_access_state WHERE tenant_id=?",
                    (tenant_id,)).fetchone()
                if state is not None and state["status"] != "active":
                    raise SupportAccessError("Tenant is not active")
        except sqlite3.Error:
            raise SupportAccessStorageError("Support access storage unavailable") from None

    @staticmethod
    def _public_record(row, now):
        raw_state = row["state"]
        if raw_state == "approved":
            if row["expires_at"] is not None and now >= row["expires_at"]:
                status = "expired"
            else:
                status = "active"
        else:
            status = raw_state
        if status not in STATUS_VALUES:
            raise SupportAccessStorageError("Support access storage unavailable")
        active = status == "active"
        return {
            "grant_id": row["grant_id"],
            "tenant_id": row["tenant_id"],
            "operator_id": row["operator_id"],
            "scope": row["scope"],
            "status": status,
            "is_active": active,
            "active_scope": row["scope"] if active else None,
            "requested_by": row["requested_by"],
            "duration_seconds": int(row["duration_seconds"]),
            "requested_at": row["requested_at"],
            "approved_at": row["approved_at"],
            "expires_at": row["expires_at"],
            "denied_at": row["denied_at"],
            "decided_by": row["decided_by"],
            "revoked_at": row["revoked_at"],
            "revoked_by": row["revoked_by"],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row["detail"])
        except (TypeError, ValueError):
            raise SupportAccessStorageError("Support access storage unavailable") from None
        return {
            "event_id": int(row["event_id"]),
            "tenant_id": row["tenant_id"],
            "grant_id": row["grant_id"],
            "action": row["action"],
            "actor": row["actor"],
            "at": row["at"],
            "detail": detail,
        }

    def _append_event_locked(self, tenant_id, grant_id, action, actor, at, detail):
        encoded = json.dumps(detail, sort_keys=True, separators=(",", ":"), allow_nan=False)
        self._db.execute(
            "INSERT INTO " + EVENTS_TABLE +
            "(tenant_id,grant_id,action,actor,at,detail) VALUES(?,?,?,?,?,?)",
            (tenant_id, grant_id, action, actor, at, encoded))

    def _fetch_grant_locked(self, tenant_id, grant_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + GRANTS_TABLE +
                " WHERE tenant_id=? AND grant_id=?", (tenant_id, grant_id)).fetchone()
        except sqlite3.Error:
            raise SupportAccessStorageError("Support access storage unavailable") from None

    def request_grant(self, tenant_id, *, operator_id, scope, requested_by,
                      duration_seconds):
        """Create one requested support-access grant (no secret material)."""
        tenant_id = _clean_tenant_id(tenant_id)
        operator_id = _clean_operator_id(operator_id)
        requested_by = _clean_actor(requested_by, "requested_by")
        scope = _clean_scope(scope)
        duration = _clean_duration(duration_seconds)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            self._tenant_active_locked(tenant_id)
            for _attempt in range(5):
                grant_id = self._new_grant_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + GRANTS_TABLE +
                        "(grant_id,tenant_id,operator_id,scope,requested_by,"
                        "duration_seconds,requested_at,state,approved_at,expires_at,"
                        "denied_at,decided_by,revoked_at,revoked_by)"
                        " VALUES(?,?,?,?,?,?,?,'requested',NULL,NULL,NULL,NULL,NULL,NULL)",
                        (grant_id, tenant_id, operator_id, scope, requested_by,
                         duration, now))
                    self._append_event_locked(
                        tenant_id, grant_id, "requested", requested_by, now,
                        {"scope": scope, "duration_seconds": duration})
                    row = self._fetch_grant_locked(tenant_id, grant_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise SupportAccessStorageError(
                        "Support access storage unavailable") from None
                return self._public_record(row, now)
        raise SupportAccessStorageError("Could not allocate support access grant id")

    def get_grant(self, tenant_id, grant_id):
        """Return own-tenant public grant metadata or None (foreign/missing alike)."""
        tenant_id = _clean_tenant_id(tenant_id)
        grant_id = _clean_grant_id(grant_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_grant_locked(tenant_id, grant_id)
            return None if row is None else self._public_record(row, now)

    def list_grants(self, tenant_id, *, status=None, scope=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant public grant records newest-first."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and (not isinstance(status, str) or status not in STATUS_VALUES):
            raise SupportAccessValidationError(
                "status must be one of: " + ", ".join(STATUS_VALUES))
        if scope is not None:
            scope = _clean_scope(scope)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + GRANTS_TABLE +
                    " WHERE tenant_id=? ORDER BY requested_at DESC, grant_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SupportAccessStorageError("Support access storage unavailable") from None
            records = [self._public_record(row, now) for row in rows]
            if status is not None:
                records = [item for item in records if item["status"] == status]
            if scope is not None:
                records = [item for item in records if item["scope"] == scope]
            page = records[offset:offset + limit]
            return {"items": page, "count": len(page)}

    def list_events(self, tenant_id, *, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant append-only support-access audit events chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + EVENTS_TABLE +
                    " WHERE tenant_id=? ORDER BY event_id ASC LIMIT ? OFFSET ?",
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise SupportAccessStorageError("Support access storage unavailable") from None
            return {"items": [self._event_record(row) for row in rows],
                    "count": len(rows)}

    def approve_grant(self, tenant_id, grant_id, *, approver):
        """Approve one requested own-tenant grant; sets active expiry from now."""
        tenant_id = _clean_tenant_id(tenant_id)
        grant_id = _clean_grant_id(grant_id)
        approver = _clean_actor(approver, "approver")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_grant_locked(tenant_id, grant_id)
            if row is None:
                raise SupportAccessNotFoundError("Support access grant not found")
            if row["state"] != "requested":
                raise SupportAccessStateError("Support access grant is not awaiting approval")
            if approver == row["requested_by"]:
                raise SupportAccessStateError(
                    "Support access grant must be approved by a different actor")
            self._tenant_active_locked(tenant_id)
            expires_at = now + int(row["duration_seconds"])
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + GRANTS_TABLE +
                    " SET state='approved', approved_at=?, expires_at=?, decided_by=?"
                    " WHERE tenant_id=? AND grant_id=? AND state='requested'",
                    (now, expires_at, approver, tenant_id, grant_id))
                self._append_event_locked(
                    tenant_id, grant_id, "approved", approver, now,
                    {"scope": row["scope"],
                     "duration_seconds": int(row["duration_seconds"]),
                     "expires_at": expires_at})
                updated = self._fetch_grant_locked(tenant_id, grant_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportAccessStorageError("Support access storage unavailable") from None
            return self._public_record(updated, now)

    def deny_grant(self, tenant_id, grant_id, *, approver):
        """Deny one requested own-tenant grant."""
        tenant_id = _clean_tenant_id(tenant_id)
        grant_id = _clean_grant_id(grant_id)
        approver = _clean_actor(approver, "approver")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_grant_locked(tenant_id, grant_id)
            if row is None:
                raise SupportAccessNotFoundError("Support access grant not found")
            if row["state"] != "requested":
                raise SupportAccessStateError("Support access grant is not awaiting a decision")
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + GRANTS_TABLE +
                    " SET state='denied', denied_at=?, decided_by=?"
                    " WHERE tenant_id=? AND grant_id=? AND state='requested'",
                    (now, approver, tenant_id, grant_id))
                self._append_event_locked(
                    tenant_id, grant_id, "denied", approver, now,
                    {"scope": row["scope"],
                     "duration_seconds": int(row["duration_seconds"])})
                updated = self._fetch_grant_locked(tenant_id, grant_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportAccessStorageError("Support access storage unavailable") from None
            return self._public_record(updated, now)

    def revoke_grant(self, tenant_id, grant_id, *, actor):
        """Revoke an own-tenant requested/approved grant; idempotent once revoked."""
        tenant_id = _clean_tenant_id(tenant_id)
        grant_id = _clean_grant_id(grant_id)
        actor = _clean_actor(actor, "actor")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_grant_locked(tenant_id, grant_id)
            if row is None:
                raise SupportAccessNotFoundError("Support access grant not found")
            if row["state"] == "denied":
                raise SupportAccessStateError("Denied support access grant cannot be revoked")
            if row["state"] == "revoked":
                return self._public_record(row, now)
            previous = self._public_record(row, now)
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + GRANTS_TABLE +
                    " SET state='revoked', revoked_at=?, revoked_by=?"
                    " WHERE tenant_id=? AND grant_id=? AND state=?",
                    (now, actor, tenant_id, grant_id, row["state"]))
                self._append_event_locked(
                    tenant_id, grant_id, "revoked", actor, now,
                    {"scope": row["scope"],
                     "previous_state": row["state"],
                     "previous_status": previous["status"]})
                updated = self._fetch_grant_locked(tenant_id, grant_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportAccessStorageError("Support access storage unavailable") from None
            return self._public_record(updated, now)

    def require_active_grant(self, tenant_id, grant_id, *, required_scope, operator_id=None):
        """Return public grant metadata only if active and scope/operator permit it."""
        tenant_id = _clean_tenant_id(tenant_id)
        grant_id = _clean_grant_id(grant_id)
        required_scope = _clean_scope(required_scope, "required_scope")
        if operator_id is not None:
            operator_id = _clean_operator_id(operator_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_grant_locked(tenant_id, grant_id)
            if row is None:
                raise SupportAccessDeniedError("Support access grant is not active")
            record = self._public_record(row, now)
            if (record["status"] != "active"
                    or (operator_id is not None and row["operator_id"] != operator_id)
                    or not scope_allows(row["scope"], required_scope)):
                raise SupportAccessDeniedError("Support access grant is not active")
            return record


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "GRANTS_TABLE",
    "GRANT_ID_PATTERN",
    "MAX_GRANT_DURATION_SECONDS",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "RAW_STATES",
    "SCOPES",
    "STATUS_VALUES",
    "SupportAccessDeniedError",
    "SupportAccessError",
    "SupportAccessNotFoundError",
    "SupportAccessStateError",
    "SupportAccessStorageError",
    "SupportAccessStore",
    "SupportAccessValidationError",
    "scope_allows",
]

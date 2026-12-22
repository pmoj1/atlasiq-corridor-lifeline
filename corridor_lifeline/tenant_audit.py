"""Tenant-scoped, append-only security audit trail.

Audit of existing capabilities before adding this module (2026-12-21):
- ``TenantAuthStore.auth_audit`` (``corridor_lifeline/tenant_auth.py``) records
  login success/failure/locked, tenant/user creation, password reset,
  disable/enable, session revocation and tenant-access denials in a local
  SHA-256 hash chain, with tenant-scoped ``audit_for_tenant``. Admin/lifecycle
  rows identify the affected user but do not carry a separate operator actor.
- ``PilotStore.pilot_audit`` (``corridor_lifeline/pilot_data.py``) records
  reading manual/CSV imports, duplicate skips, exports, deletions and
  rejections with actor/action/at/tenant_id/entity_id/detail and a hash chain;
  ``list_audit`` is tenant-scoped. ``GET /api/pilot/audit`` merges own-tenant
  pilot items with own-tenant auth entries.
- The merged feedback backend (``feedback_loop.py``) owns tenant-scoped
  feedback/status workflows; its HTTP call site
  ``mining_server.pilot_update_feedback_status`` already appends a
  ``feedback_status_changed`` row to ``pilot_audit`` via ``_audit_feedback``
  with the new status (no previous status). This module's
  ``record_feedback_status_change`` helper is ready for that hook/previous+new
  status wiring without editing merged feedback files. Existing live records
  remain in the two domain-specific tables; this module adds the reusable
  generic security audit trail (with explicit actor, action, UTC timestamp and
  tenant id, secret redaction, append-only SQLite triggers and a tenant-only
  query) for wiring at the exact call sites listed in the A293 handoff without
  mutating existing auth/pilot/feedback files.

Stdlib only. Follows the existing private-SQLite + SHA-256 chain patterns
(``prepare_private_sqlite``/``audit_entry_hash``/``verify_chain_rows``). It is
local tamper-evidence and application/DB append-only enforcement, not an
external WORM log, log shipping or a retention/redaction policy.
"""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import (
    AUDIT_GENESIS,
    audit_entry_hash,
    prepare_private_sqlite,
    verify_chain_rows,
)

DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
DEFAULT_MAX_RECORDS_PER_TENANT = 20000
DEFAULT_MAX_DETAIL_CHARS = 4096
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_ENTITY_ID_LENGTH = 200
MAX_ACTION_LENGTH = 64

ACTION_LOGIN_SUCCEEDED = "login_succeeded"
ACTION_LOGIN_FAILED = "login_failed"
ACTION_DATA_IMPORT = "data_import"
ACTION_FEEDBACK_STATUS_CHANGED = "feedback_status_changed"
ACTION_TENANT_CREATED = "tenant_created"
ACTION_USER_CREATED = "user_created"
ACTION_PASSWORD_RESET = "password_reset"
ACTION_USER_DISABLED = "user_disabled"
ACTION_USER_ENABLED = "user_enabled"

_ACTION = re.compile(r"^[a-z][a-z0-9_.:-]{0,63}$")
_SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|passcode|secret|token|cookie|authorization|"
    r"credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)"
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|credential|csrf)\s*[:=])|"
    r"^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)="
)
_PII_TEXT = re.compile(
    r"(?i)(?:\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b|"
    r"\+\d[\d\s().\-]{7,}\d|\b0\d{2,3}[\s-]?\d{3}[\s-]?\d{3}\b|"
    r"\b\d{9,}\b|\b(?:https?|ftp)://\S+|"
    r"\b(?:email|e[_-]?mail|phone|mobile|contact|address)\s*[:=])"
)
_PII_KEY = re.compile(
    r"(?i)(?:^|_)(?:email|e[_-]?mail|phone|mobile|contact|address)(?:$|_)"
)
REDACTED = "[REDACTED]"


class TenantAuditQuotaExceeded(Exception):
    """A tenant's audit record cap would be exceeded; nothing was written."""


def _bounded_text(value, label, max_length, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    if not value and not allow_empty:
        raise ValueError(f"{label} is required")
    if len(value) > max_length:
        raise ValueError(f"{label} is too long")
    if value != value.strip():
        raise ValueError(f"{label} must not have leading or trailing whitespace")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{label} contains control characters")
    return value


def _validate_action(action):
    if not isinstance(action, str) or not _ACTION.fullmatch(action):
        raise ValueError(
            "action must be 1-64 characters of lowercase letters, digits, _, ., : or -")
    return action


def _sanitize(value, depth=0):
    if depth > 6:
        raise ValueError("detail is nested too deeply")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return REDACTED if (
            _SECRET_TEXT.search(value) or _PII_TEXT.search(value)) else value
    if isinstance(value, int):
        if value.bit_length() > 1024:
            raise ValueError("detail contains an out-of-range integer")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("detail must contain finite JSON-safe values")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > 200:
            raise ValueError("detail list is too long")
        return [_sanitize(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("detail object has too many fields")
        cleaned = {}
        for key, item in value.items():
            if (not isinstance(key, str) or not key or len(key) > 100
                    or any(ord(char) < 32 or ord(char) == 127 for char in key)):
                raise ValueError("detail keys must be bounded JSON text")
            cleaned[key] = REDACTED if (
                _SENSITIVE_KEY.search(key) or _PII_KEY.search(key)
            ) else _sanitize(item, depth + 1)
        return cleaned
    raise ValueError("detail must contain finite JSON-safe values")


def sanitize_audit_detail(detail):
    """Return a secret/PII-redacted copy of an audit detail mapping."""
    if detail is None:
        return {}
    if not isinstance(detail, dict):
        raise ValueError("detail must be an object")
    return _sanitize(detail)


def _normalize_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError(f"{label} must be a timezone-aware ISO timestamp")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError, OverflowError):
            raise ValueError(f"{label} must be a timezone-aware ISO timestamp") from None
    else:
        raise ValueError(f"{label} must be a timezone-aware ISO timestamp")
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"{label} must be a timezone-aware ISO timestamp")
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be a timezone-aware ISO timestamp") from None


class TenantAuditLog:
    """SQLite-backed append-only security audit trail with tenant-only queries."""

    def __init__(self, path, *, now=None, max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT,
                 max_detail_chars=DEFAULT_MAX_DETAIL_CHARS):
        if type(max_records_per_tenant) is not int or max_records_per_tenant < 1:
            raise ValueError("max_records_per_tenant must be a positive integer")
        if type(max_detail_chars) is not int or not 64 <= max_detail_chars <= 65536:
            raise ValueError("max_detail_chars must be between 64 and 65536")
        self.path = Path(path)
        self._memory = str(path) == ":memory:"
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError("now must be callable")
        self.max_records_per_tenant = max_records_per_tenant
        self.max_detail_chars = max_detail_chars
        self._lock = threading.RLock()
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._db = sqlite3.connect(
            ":memory:" if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        if not self._memory:
            os.chmod(self.path, 0o600)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS tenant_audit_log (
                    id INTEGER PRIMARY KEY,
                    at TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entity_id TEXT,
                    detail TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tenant_audit_log_tenant
                    ON tenant_audit_log(tenant_id, id);
                CREATE TRIGGER IF NOT EXISTS trg_tenant_audit_log_no_update
                    BEFORE UPDATE ON tenant_audit_log
                    BEGIN SELECT RAISE(ABORT, 'tenant_audit_log is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_tenant_audit_log_no_delete
                    BEFORE DELETE ON tenant_audit_log
                    BEGIN SELECT RAISE(ABORT, 'tenant_audit_log is append-only'); END;
            """)
            self._db.commit()

    @staticmethod
    def _fields(row_id, at, tenant_id, actor, action, entity_id, detail_json):
        return [row_id, at, tenant_id, actor, action, entity_id, detail_json]

    def _timestamp(self):
        value = self._now()
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("clock must return a timezone-aware datetime")
            parsed = value.astimezone(timezone.utc)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError
                parsed = datetime.fromtimestamp(number, timezone.utc)
            except (ValueError, OverflowError, OSError):
                raise ValueError("clock returned an invalid timestamp") from None
        else:
            raise ValueError("clock must return a datetime or numeric epoch timestamp")
        return parsed.isoformat(timespec="microseconds")

    def _detail_json(self, detail):
        cleaned = sanitize_audit_detail(detail)
        try:
            encoded = json.dumps(cleaned, sort_keys=True, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("detail must contain finite JSON-safe values") from None
        if len(encoded) > self.max_detail_chars:
            raise ValueError("detail is too large")
        return encoded

    def append(self, tenant_id, actor, action, *, entity_id=None, detail=None):
        """Append one security-relevant action; returns the stored public row."""
        tenant_id = _bounded_text(tenant_id, "tenant_id", MAX_TENANT_ID_LENGTH)
        actor = _bounded_text(actor, "actor", MAX_ACTOR_LENGTH)
        if _SECRET_TEXT.search(actor):
            raise ValueError("actor must be a non-secret identifier")
        action = _validate_action(action)
        if entity_id is not None:
            entity_id = _bounded_text(entity_id, "entity_id", MAX_ENTITY_ID_LENGTH, allow_empty=True)
            if _SECRET_TEXT.search(entity_id):
                raise ValueError("entity_id must not contain secret values")
        detail_json = self._detail_json(detail)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                count = self._db.execute(
                    "SELECT COUNT(*) FROM tenant_audit_log WHERE tenant_id=?",
                    (tenant_id,)).fetchone()[0]
                if count + 1 > self.max_records_per_tenant:
                    raise TenantAuditQuotaExceeded(
                        "Tenant audit quota reached; nothing recorded")
                last = self._db.execute(
                    "SELECT id, entry_hash FROM tenant_audit_log ORDER BY id DESC LIMIT 1").fetchone()
                next_id = (last["id"] + 1) if last else 1
                prev = last["entry_hash"] if last and last["entry_hash"] else AUDIT_GENESIS
                at = self._timestamp()
                fields = self._fields(next_id, at, tenant_id, actor, action, entity_id, detail_json)
                entry_hash = audit_entry_hash(prev, fields)
                self._db.execute(
                    "INSERT INTO tenant_audit_log"
                    "(id,at,tenant_id,actor,action,entity_id,detail,prev_hash,entry_hash)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (next_id, at, tenant_id, actor, action, entity_id, detail_json, prev, entry_hash))
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return {
            "id": next_id, "at": at, "tenant_id": tenant_id, "actor": actor,
            "action": action, "entity_id": entity_id, "detail": json.loads(detail_json),
        }

    def record_login_success(self, tenant_id, actor, *, entity_id=None, detail=None):
        return self.append(tenant_id, actor, ACTION_LOGIN_SUCCEEDED,
                           entity_id=entity_id, detail=detail)

    def record_login_failure(self, tenant_id, actor, *, entity_id=None, detail=None):
        return self.append(tenant_id, actor, ACTION_LOGIN_FAILED,
                           entity_id=entity_id, detail=detail)

    def record_data_import(self, tenant_id, actor, *, entity_id=None, source=None,
                           row_count=None, detail=None):
        payload = {} if detail is None else detail
        if isinstance(payload, dict):
            payload = dict(payload)
            if source is not None:
                payload.setdefault("source", source)
            if row_count is not None:
                payload.setdefault("row_count", row_count)
        return self.append(tenant_id, actor, ACTION_DATA_IMPORT,
                           entity_id=entity_id, detail=payload)

    def record_feedback_status_change(self, tenant_id, actor, *, entity_id=None,
                                      previous_status=None, status=None, detail=None):
        payload = {} if detail is None else detail
        if isinstance(payload, dict):
            payload = dict(payload)
            if previous_status is not None:
                payload.setdefault("previous_status", previous_status)
            if status is not None:
                payload.setdefault("status", status)
        return self.append(tenant_id, actor, ACTION_FEEDBACK_STATUS_CHANGED,
                           entity_id=entity_id, detail=payload)

    def record_admin_action(self, tenant_id, actor, action, *, entity_id=None, detail=None):
        return self.append(tenant_id, actor, action, entity_id=entity_id, detail=detail)

    def query(self, tenant_id, *, actor=None, action=None, since=None, until=None,
              limit=DEFAULT_QUERY_LIMIT, offset=0):
        """Return only ``tenant_id``'s rows, newest first, with optional filters."""
        tenant_id = _bounded_text(tenant_id, "tenant_id", MAX_TENANT_ID_LENGTH)
        if actor is not None:
            actor = _bounded_text(actor, "actor", MAX_ACTOR_LENGTH)
        if action is not None:
            action = _validate_action(action)
        since_at = _normalize_instant(since, "since") if since is not None else None
        until_at = _normalize_instant(until, "until") if until is not None else None
        if since_at is not None and until_at is not None and since_at > until_at:
            return []
        try:
            limit = max(1, min(int(limit), MAX_QUERY_LIMIT))
        except (TypeError, ValueError, OverflowError):
            limit = DEFAULT_QUERY_LIMIT
        try:
            offset = max(0, min(int(offset), MAX_QUERY_OFFSET))
        except (TypeError, ValueError, OverflowError):
            offset = 0
        clauses = ["tenant_id=?"]
        params = [tenant_id]
        if actor is not None:
            clauses.append("actor=?")
            params.append(actor)
        if action is not None:
            clauses.append("action=?")
            params.append(action)
        if since_at is not None:
            clauses.append("at>=?")
            params.append(since_at)
        if until_at is not None:
            clauses.append("at<=?")
            params.append(until_at)
        sql = ("SELECT id,at,tenant_id,actor,action,entity_id,detail FROM tenant_audit_log"
               " WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT ? OFFSET ?")
        params.extend([limit, offset])
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [{
            "id": row["id"], "at": row["at"], "tenant_id": row["tenant_id"],
            "actor": row["actor"], "action": row["action"],
            "entity_id": row["entity_id"], "detail": json.loads(row["detail"]),
        } for row in rows]

    def verify_chain(self):
        """Verify the full local hash chain; returns only ok/checked/broken_at/reason."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id,at,tenant_id,actor,action,entity_id,detail,prev_hash,entry_hash"
                " FROM tenant_audit_log ORDER BY id ASC").fetchall()
        tuples = [(row["id"], row["prev_hash"], row["entry_hash"],
                   self._fields(row["id"], row["at"], row["tenant_id"], row["actor"],
                                row["action"], row["entity_id"], row["detail"]))
                  for row in rows]
        return verify_chain_rows(tuples)

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

"""Tenant-scoped pilot session policy backend (A317).

Audit of existing code before this module (2026-12-21):
- ``corridor_lifeline/tenant_auth.py`` ``TenantAuthStore`` stores PBKDF2
  password hashes, SHA-256 session token hashes and an ``auth_audit`` chain.
  Its ``sessions`` table (``:204-206``) has only a fixed 12-hour absolute
  ``expires_at`` (``_SESSION_TTL:29``), a boolean ``revoked`` flag, and
  reset/disable revocation helpers (``:325-329``). ``authenticate`` inserts a
  session unconditionally (``:495-498``), ``resolve_session`` (``:515-525``)
  checks absolute expiry/revocation but never touches an idle timestamp, and
  there is no concurrent-session cap, configurable/idle timeout, or
  tenant-scoped revocation-list API. Existing tests
  (``tests/test_auth_hardening.py``, ``tests/test_pilot_session_expiry.py``)
  prove fixed 12h expiry, logout revocation, token hashing and cookie safety.
- ``pilot_credential_rotation.py`` and ``pilot_tenant_provisioning.py`` call
  those auth-store lifecycle methods; ``mining_server.py`` handles login/logout
  cookies and calls ``resolve_session``. No existing module implements idle
  timeout, per-tenant/per-user concurrent caps, tenant-scoped revocation lists
  or a reusable policy store, so this is a new standalone backend module; no
  existing live module or call site is edited.

Module summary (stdlib only):
- ``PilotSessionPolicy(path, *, absolute_ttl_seconds=43200, idle_timeout_seconds=1800,
  max_sessions_per_tenant=None, max_sessions_per_user=None,
  on_cap='evict_oldest', now=None)`` uses a private SQLite file (``0600`` via
  ``prepare_private_sqlite``; ``:memory:`` supported, context manager/idempotent
  close) holding ``pilot_sessions`` and optional per-tenant ``pilot_session_policies``
  overrides. Sessions are retained (SQLite triggers reject DELETE, immutable
  session-field UPDATE and un-revoking/re-revocation edits) as revocation
  evidence.
- ``issue_session(tenant_id, user_id, *, token=None, now=None)`` validates
  bounded tenant/user ids, hashes the opaque 43-char URL-safe token with SHA-256
  and stores only the digest (raw token appears only in the issue return value;
  it is never stored, logged, included in errors, or exposed by list/get/
  validate/revoke calls). Absolute expiry ``created_at + absolute_ttl_seconds``
  is fixed; idle timeout is ``last_seen_at + idle_timeout_seconds``. Per-tenant
  and per-user concurrent active-session caps apply: ``on_cap='evict_oldest'``
  revokes oldest active sessions in scope (reason ``evicted_tenant_cap`` /
  ``evicted_user_cap``) to make room, while ``on_cap='reject'`` raises a
  generic ``SessionCapError`` and creates nothing. Expired/idle/revoked sessions
  do not count toward caps.
- ``validate_session(token, *, tenant_id=None, user_id=None, touch=True, now=None)``
  returns a status dict (``active``/``expired``/``idle_timeout``/``revoked``/
  ``unknown``) and touches ``last_seen_at`` only for an active session when
  ``touch=True`` at a later clock value. Exact boundaries reject: ``now >=
  expires_at`` is expired and ``now - last_seen_at >= idle_timeout_seconds`` is
  idle timeout. Rejected/unknown validation never creates or revives rows.
- Revocation list APIs are tenant-scoped: ``revoke_session(token, ...)``
  (idempotent; existing revocation timestamp/reason immutable),
  ``revoke_session_by_id(tenant_id, session_id, ...)``,
  ``revoke_user_sessions(tenant_id, user_id, ...)``,
  ``revoke_tenant_sessions(tenant_id, ...)``, ``is_revoked(token, tenant_id=...)``,
  ``list_revocations(tenant_id, ...)`` and ``list_sessions(tenant_id, ...)``.
  All queries validate and filter tenant_id and never return raw tokens.
- Deterministic injectable clock (``now`` callable plus optional explicit
  ``now``), finite/positive policy validation, fixed non-echoing safe errors,
  no logging/prints/wall-clock sleeps/threads/network. Synthetic/local only;
  ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

DEFAULT_ABSOLUTE_TTL_SECONDS = 12 * 3600.0
DEFAULT_IDLE_TIMEOUT_SECONDS = 30 * 60.0
CAP_POLICIES = ('evict_oldest', 'reject')
SESSION_STATUSES = ('active', 'idle_timeout', 'expired', 'revoked')
MAX_ID_LENGTH = 200
MAX_SESSION_ID_LENGTH = 64
MAX_REASON_LENGTH = 64
MAX_QUERY_LIMIT = 500
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_OFFSET = 100000
MAX_CAP = 100000
TOKEN_PATTERN = re.compile(r'^[A-Za-z0-9_-]{43}$')
_REASON_PATTERN = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_UNSET = object()
_SESSIONS_TABLE = 'pilot_sessions'
_POLICIES_TABLE = 'pilot_session_policies'
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {_POLICIES_TABLE} (
    tenant_id TEXT PRIMARY KEY,
    absolute_ttl_seconds REAL NOT NULL,
    idle_timeout_seconds REAL NOT NULL,
    max_sessions_per_tenant INTEGER,
    max_sessions_per_user INTEGER,
    on_cap TEXT NOT NULL CHECK(on_cap IN ('evict_oldest','reject'))
);
CREATE TABLE IF NOT EXISTS {_SESSIONS_TABLE} (
    token_hash TEXT PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    idle_timeout_seconds REAL NOT NULL,
    revoked_at REAL,
    revoke_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_pilot_sessions_tenant_user
    ON {_SESSIONS_TABLE}(tenant_id, user_id, created_at, session_id);
CREATE INDEX IF NOT EXISTS idx_pilot_sessions_tenant_revoked
    ON {_SESSIONS_TABLE}(tenant_id, revoked_at, session_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_sessions_no_delete
    BEFORE DELETE ON {_SESSIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot sessions are retained for revocation records'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sessions_immutable
    BEFORE UPDATE ON {_SESSIONS_TABLE}
    WHEN NEW.token_hash IS NOT OLD.token_hash
      OR NEW.session_id IS NOT OLD.session_id
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.user_id IS NOT OLD.user_id
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.expires_at IS NOT OLD.expires_at
      OR NEW.idle_timeout_seconds IS NOT OLD.idle_timeout_seconds
      OR (OLD.revoked_at IS NOT NULL
          AND (NEW.revoked_at IS NOT OLD.revoked_at
               OR NEW.revoke_reason IS NOT OLD.revoke_reason))
    BEGIN SELECT RAISE(ABORT, 'pilot session immutable fields'); END;
"""


class SessionPolicyError(ValueError):
    """Safe, secret-free session policy error base."""


class SessionValidationError(SessionPolicyError):
    """Invalid tenant/user/token/policy/reason/query input."""


class SessionCapError(SessionPolicyError):
    """Concurrent active session cap reached under reject policy."""


class SessionConflictError(SessionPolicyError):
    """Opaque session token already exists (generic, non-leaking)."""


class SessionStorageError(SessionPolicyError):
    """Private SQLite session policy storage unavailable or failed safely."""


@dataclass(frozen=True)
class TenantSessionPolicy:
    """Effective policy for one tenant; contains no secret material."""

    tenant_id: str
    absolute_ttl_seconds: float
    idle_timeout_seconds: float
    max_sessions_per_tenant: int | None
    max_sessions_per_user: int | None
    on_cap: str

    def public(self):
        return {
            'tenant_id': self.tenant_id,
            'absolute_ttl_seconds': self.absolute_ttl_seconds,
            'idle_timeout_seconds': self.idle_timeout_seconds,
            'max_sessions_per_tenant': self.max_sessions_per_tenant,
            'max_sessions_per_user': self.max_sessions_per_user,
            'on_cap': self.on_cap,
        }


def _clean_identifier(value, label, max_length=MAX_ID_LENGTH):
    if not isinstance(value, str) or not value:
        raise SessionValidationError(f'{label} is required')
    if len(value) > max_length:
        raise SessionValidationError(f'{label} is too long')
    if value != value.strip():
        raise SessionValidationError(f'{label} must not have surrounding whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SessionValidationError(f'{label} contains control characters')
    return value


def _clean_tenant_id(tenant_id):
    return _clean_identifier(tenant_id, 'Tenant id')


def _clean_user_id(user_id):
    return _clean_identifier(user_id, 'User id')


def _clean_session_id(session_id):
    return _clean_identifier(session_id, 'Session id', MAX_SESSION_ID_LENGTH)


def _clean_token(token):
    if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
        raise SessionValidationError('session token is invalid')
    return token


def _token_digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _clean_reason(reason):
    if not isinstance(reason, str) or not _REASON_PATTERN.fullmatch(reason):
        raise SessionValidationError(
            'reason must be 1-64 lowercase letters, digits, _, ., : or -')
    return reason


def _clean_timeout(value, label):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(float(value))):
        raise SessionValidationError(f'{label} must be a positive finite number')
    number = float(value)
    if number <= 0:
        raise SessionValidationError(f'{label} must be a positive finite number')
    return number


def _clean_cap(value, label):
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MAX_CAP:
        raise SessionValidationError(
            f'{label} must be an integer from 1 to {MAX_CAP} or None')
    return value


def _clean_on_cap(value):
    if value not in CAP_POLICIES:
        raise SessionValidationError(
            "on_cap must be 'evict_oldest' or 'reject'")
    return value


def _validate_policy_values(absolute_ttl_seconds, idle_timeout_seconds,
                            max_sessions_per_tenant, max_sessions_per_user,
                            on_cap):
    return (
        _clean_timeout(absolute_ttl_seconds, 'absolute_ttl_seconds'),
        _clean_timeout(idle_timeout_seconds, 'idle_timeout_seconds'),
        _clean_cap(max_sessions_per_tenant, 'max_sessions_per_tenant'),
        _clean_cap(max_sessions_per_user, 'max_sessions_per_user'),
        _clean_on_cap(on_cap),
    )


def _clean_limit(limit):
    try:
        return max(1, min(int(limit), MAX_QUERY_LIMIT))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_QUERY_LIMIT


def _clean_offset(offset):
    try:
        return max(0, min(int(offset), MAX_QUERY_OFFSET))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotSessionPolicy:
    """Tenant-scoped session expiry/idle/cap/revocation policy store."""

    def __init__(self, path, *, absolute_ttl_seconds=DEFAULT_ABSOLUTE_TTL_SECONDS,
                 idle_timeout_seconds=DEFAULT_IDLE_TIMEOUT_SECONDS,
                 max_sessions_per_tenant=None, max_sessions_per_user=None,
                 on_cap='evict_oldest', now=None):
        (ttl, idle, tenant_cap, user_cap,
         clean_on_cap) = _validate_policy_values(
            absolute_ttl_seconds, idle_timeout_seconds,
            max_sessions_per_tenant, max_sessions_per_user, on_cap)
        if now is not None and not callable(now):
            raise SessionValidationError('now must be callable')
        self._defaults = {
            'absolute_ttl_seconds': ttl,
            'idle_timeout_seconds': idle,
            'max_sessions_per_tenant': tenant_cap,
            'max_sessions_per_user': user_cap,
            'on_cap': clean_on_cap,
        }
        self._now = time.time if now is None else now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            raise SessionStorageError('Session policy storage unavailable') from None

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def _require_open_locked(self):
        if self._closed:
            raise SessionStorageError('Session policy storage unavailable')

    def _timestamp(self, now=None):
        raw = self._now() if now is None else now
        if (isinstance(raw, bool) or not isinstance(raw, (int, float))
                or not math.isfinite(float(raw))):
            raise SessionStorageError('Session clock is invalid')
        return float(raw)

    @staticmethod
    def _status(row, moment):
        if row['revoked_at'] is not None:
            return 'revoked'
        if moment >= row['expires_at']:
            return 'expired'
        if moment - row['last_seen_at'] >= row['idle_timeout_seconds']:
            return 'idle_timeout'
        return 'active'

    def _public(self, row, moment):
        return {
            'session_id': row['session_id'],
            'tenant_id': row['tenant_id'],
            'user_id': row['user_id'],
            'created_at': row['created_at'],
            'last_seen_at': row['last_seen_at'],
            'expires_at': row['expires_at'],
            'idle_timeout_seconds': row['idle_timeout_seconds'],
            'idle_expires_at': (row['last_seen_at']
                                + row['idle_timeout_seconds']),
            'status': self._status(row, moment),
            'revoked_at': row['revoked_at'],
            'revoke_reason': row['revoke_reason'],
        }

    def _effective_policy_locked(self, tenant_id):
        row = self._db.execute(
            f'SELECT * FROM {_POLICIES_TABLE} WHERE tenant_id=?',
            (tenant_id,)).fetchone()
        values = dict(self._defaults)
        if row is not None:
            values = {
                'absolute_ttl_seconds': row['absolute_ttl_seconds'],
                'idle_timeout_seconds': row['idle_timeout_seconds'],
                'max_sessions_per_tenant': row['max_sessions_per_tenant'],
                'max_sessions_per_user': row['max_sessions_per_user'],
                'on_cap': row['on_cap'],
            }
        return TenantSessionPolicy(tenant_id=tenant_id, **values)

    def get_tenant_policy(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open_locked()
            try:
                return self._effective_policy_locked(tenant_id).public()
            except sqlite3.Error:
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def set_tenant_policy(self, tenant_id, *, absolute_ttl_seconds=_UNSET,
                          idle_timeout_seconds=_UNSET,
                          max_sessions_per_tenant=_UNSET,
                          max_sessions_per_user=_UNSET, on_cap=_UNSET):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                current = self._effective_policy_locked(tenant_id).public()
                updated = dict(current)
                if absolute_ttl_seconds is not _UNSET:
                    updated['absolute_ttl_seconds'] = _clean_timeout(
                        absolute_ttl_seconds, 'absolute_ttl_seconds')
                if idle_timeout_seconds is not _UNSET:
                    updated['idle_timeout_seconds'] = _clean_timeout(
                        idle_timeout_seconds, 'idle_timeout_seconds')
                if max_sessions_per_tenant is not _UNSET:
                    updated['max_sessions_per_tenant'] = _clean_cap(
                        max_sessions_per_tenant, 'max_sessions_per_tenant')
                if max_sessions_per_user is not _UNSET:
                    updated['max_sessions_per_user'] = _clean_cap(
                        max_sessions_per_user, 'max_sessions_per_user')
                if on_cap is not _UNSET:
                    updated['on_cap'] = _clean_on_cap(on_cap)
                self._db.execute(
                    f'INSERT INTO {_POLICIES_TABLE}'
                    '(tenant_id,absolute_ttl_seconds,idle_timeout_seconds,'
                    ' max_sessions_per_tenant,max_sessions_per_user,on_cap)'
                    ' VALUES(?,?,?,?,?,?)'
                    f' ON CONFLICT(tenant_id) DO UPDATE SET'
                    ' absolute_ttl_seconds=excluded.absolute_ttl_seconds,'
                    ' idle_timeout_seconds=excluded.idle_timeout_seconds,'
                    ' max_sessions_per_tenant=excluded.max_sessions_per_tenant,'
                    ' max_sessions_per_user=excluded.max_sessions_per_user,'
                    ' on_cap=excluded.on_cap',
                    (tenant_id, updated['absolute_ttl_seconds'],
                     updated['idle_timeout_seconds'],
                     updated['max_sessions_per_tenant'],
                     updated['max_sessions_per_user'], updated['on_cap']))
                self._db.commit()
                return updated
            except SessionPolicyError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def reset_tenant_policy(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                self._db.execute(
                    f'DELETE FROM {_POLICIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,))
                self._db.commit()
                return self._effective_policy_locked(tenant_id).public()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def _evictions_locked(self, tenant_id, user_id, policy, moment):
        rows = self._db.execute(
            f'SELECT * FROM {_SESSIONS_TABLE}'
            ' WHERE tenant_id=? AND revoked_at IS NULL',
            (tenant_id,)).fetchall()
        active = [row for row in rows if self._status(row, moment) == 'active']
        tenant_cap = policy['max_sessions_per_tenant']
        user_cap = policy['max_sessions_per_user']
        if policy['on_cap'] == 'reject':
            user_active = [row for row in active if row['user_id'] == user_id]
            if ((tenant_cap is not None and len(active) >= tenant_cap)
                    or (user_cap is not None
                        and len(user_active) >= user_cap)):
                raise SessionCapError('Concurrent session limit reached')
            return []
        evictions = []
        evicted_ids = set()
        need = 0 if tenant_cap is None else max(0, len(active) + 1 - tenant_cap)
        for row in sorted(active, key=lambda item: (
                item['created_at'], item['session_id'])):
            if need <= 0:
                break
            evictions.append((row, 'evicted_tenant_cap'))
            evicted_ids.add(row['session_id'])
            need -= 1
        user_active = [row for row in active
                       if row['user_id'] == user_id
                       and row['session_id'] not in evicted_ids]
        need = 0 if user_cap is None else max(
            0, len(user_active) + 1 - user_cap)
        for row in sorted(user_active, key=lambda item: (
                item['created_at'], item['session_id'])):
            if need <= 0:
                break
            evictions.append((row, 'evicted_user_cap'))
            need -= 1
        return evictions

    def issue_session(self, tenant_id, user_id, *, token=None, now=None):
        """Issue a hashed session token; enforce tenant/user active caps."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        if token is not None:
            token = _clean_token(token)
        moment = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                policy = self._effective_policy_locked(tenant_id).public()
                evictions = self._evictions_locked(
                    tenant_id, user_id, policy, moment)
                evicted_public = []
                for row, reason in evictions:
                    self._db.execute(
                        f'UPDATE {_SESSIONS_TABLE} SET revoked_at=?, revoke_reason=?'
                        ' WHERE token_hash=? AND tenant_id=? AND revoked_at IS NULL',
                        (moment, reason, row['token_hash'], tenant_id))
                    changed = dict(row)
                    changed['revoked_at'] = moment
                    changed['revoke_reason'] = reason
                    evicted_public.append(self._public(changed, moment))
                if token is None:
                    token = secrets.token_urlsafe(32)
                digest = _token_digest(token)
                session_id = 'ses_' + secrets.token_hex(12)
                expires_at = moment + policy['absolute_ttl_seconds']
                self._db.execute(
                    f'INSERT INTO {_SESSIONS_TABLE}'
                    '(token_hash,session_id,tenant_id,user_id,created_at,'
                    ' last_seen_at,expires_at,idle_timeout_seconds,'
                    ' revoked_at,revoke_reason)'
                    ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL)',
                    (digest, session_id, tenant_id, user_id, moment, moment,
                     expires_at, policy['idle_timeout_seconds']))
                self._db.commit()
                row = self._db.execute(
                    f'SELECT * FROM {_SESSIONS_TABLE} WHERE token_hash=?',
                    (digest,)).fetchone()
                return {
                    'token': token,
                    'session': self._public(row, moment),
                    'evicted_sessions': evicted_public,
                }
            except SessionPolicyError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.IntegrityError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionConflictError('session already exists') from None
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def validate_session(self, token, *, tenant_id=None, user_id=None,
                         touch=True, now=None):
        """Validate an opaque token; touch last_seen only for active sessions."""
        if tenant_id is not None:
            tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        moment = self._timestamp(now)
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            return {'allowed': False, 'status': 'unknown', 'session': None}
        digest = _token_digest(token)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {_SESSIONS_TABLE} WHERE token_hash=?',
                    (digest,)).fetchone()
                if (row is None
                        or (tenant_id is not None
                            and row['tenant_id'] != tenant_id)
                        or (user_id is not None
                            and row['user_id'] != user_id)):
                    return {'allowed': False, 'status': 'unknown',
                            'session': None}
                status = self._status(row, moment)
                if status != 'active':
                    return {'allowed': False, 'status': status,
                            'session': self._public(row, moment)}
                if touch and moment > row['last_seen_at']:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'UPDATE {_SESSIONS_TABLE} SET last_seen_at=?'
                        ' WHERE token_hash=? AND revoked_at IS NULL',
                        (moment, digest))
                    self._db.commit()
                    row = self._db.execute(
                        f'SELECT * FROM {_SESSIONS_TABLE} WHERE token_hash=?',
                        (digest,)).fetchone()
                return {'allowed': True, 'status': 'active',
                        'session': self._public(row, moment)}
            except SessionPolicyError:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def get_session(self, tenant_id, session_id, *, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        session_id = _clean_session_id(session_id)
        moment = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {_SESSIONS_TABLE}'
                    ' WHERE tenant_id=? AND session_id=?',
                    (tenant_id, session_id)).fetchone()
            except sqlite3.Error:
                raise SessionStorageError(
                    'Session policy storage unavailable') from None
        return self._public(row, moment) if row is not None else None

    def list_sessions(self, tenant_id, *, user_id=None, status=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        if status is not None and status not in SESSION_STATUSES:
            raise SessionValidationError('Unknown session status')
        limit = _clean_limit(limit)
        offset = _clean_offset(offset)
        moment = self._timestamp(now)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if user_id is not None:
            clauses.append('user_id=?')
            params.append(user_id)
        query = (f'SELECT * FROM {_SESSIONS_TABLE} WHERE '
                 + ' AND '.join(clauses)
                 + ' ORDER BY created_at ASC, session_id ASC')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SessionStorageError(
                    'Session policy storage unavailable') from None
        public = [self._public(row, moment) for row in rows]
        if status is not None:
            public = [item for item in public if item['status'] == status]
        return public[offset:offset + limit]

    def list_revocations(self, tenant_id, *, user_id=None,
                         limit=DEFAULT_QUERY_LIMIT, offset=0, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        limit = _clean_limit(limit)
        offset = _clean_offset(offset)
        moment = self._timestamp(now)
        clauses = ['tenant_id=?', 'revoked_at IS NOT NULL']
        params = [tenant_id]
        if user_id is not None:
            clauses.append('user_id=?')
            params.append(user_id)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {_SESSIONS_TABLE} WHERE '
                 + ' AND '.join(clauses)
                 + ' ORDER BY revoked_at DESC, session_id ASC'
                 ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SessionStorageError(
                    'Session policy storage unavailable') from None
        return [self._public(row, moment) for row in rows]

    def _revoke_row_locked(self, row, reason, moment):
        if row['revoked_at'] is not None:
            return self._public(row, moment)
        self._db.execute(
            f'UPDATE {_SESSIONS_TABLE} SET revoked_at=?, revoke_reason=?'
            ' WHERE token_hash=? AND tenant_id=? AND revoked_at IS NULL',
            (moment, reason, row['token_hash'], row['tenant_id']))
        changed = dict(row)
        changed['revoked_at'] = moment
        changed['revoke_reason'] = reason
        return self._public(changed, moment)

    def revoke_session(self, token, *, reason='manual', now=None):
        reason = _clean_reason(reason)
        moment = self._timestamp(now)
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            return None
        digest = _token_digest(token)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    f'SELECT * FROM {_SESSIONS_TABLE} WHERE token_hash=?',
                    (digest,)).fetchone()
                if row is None:
                    self._db.rollback()
                    return None
                result = self._revoke_row_locked(row, reason, moment)
                self._db.commit()
                return result
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def revoke_session_by_id(self, tenant_id, session_id, *, reason='manual',
                             now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        session_id = _clean_session_id(session_id)
        reason = _clean_reason(reason)
        moment = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    f'SELECT * FROM {_SESSIONS_TABLE}'
                    ' WHERE tenant_id=? AND session_id=?',
                    (tenant_id, session_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    return None
                result = self._revoke_row_locked(row, reason, moment)
                self._db.commit()
                return result
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def revoke_user_sessions(self, tenant_id, user_id, *, reason='user_policy',
                             now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        reason = _clean_reason(reason)
        moment = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                cursor = self._db.execute(
                    f'UPDATE {_SESSIONS_TABLE} SET revoked_at=?, revoke_reason=?'
                    ' WHERE tenant_id=? AND user_id=? AND revoked_at IS NULL',
                    (moment, reason, tenant_id, user_id))
                count = cursor.rowcount
                self._db.commit()
                return int(count)
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def revoke_tenant_sessions(self, tenant_id, *, reason='tenant_policy',
                               now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        reason = _clean_reason(reason)
        moment = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                cursor = self._db.execute(
                    f'UPDATE {_SESSIONS_TABLE} SET revoked_at=?, revoke_reason=?'
                    ' WHERE tenant_id=? AND revoked_at IS NULL',
                    (moment, reason, tenant_id))
                count = cursor.rowcount
                self._db.commit()
                return int(count)
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise SessionStorageError(
                    'Session policy storage unavailable') from None

    def is_revoked(self, token, *, tenant_id=None):
        if tenant_id is not None:
            tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            return False
        digest = _token_digest(token)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT tenant_id, revoked_at FROM {_SESSIONS_TABLE}'
                    ' WHERE token_hash=?', (digest,)).fetchone()
            except sqlite3.Error:
                raise SessionStorageError(
                    'Session policy storage unavailable') from None
        if row is None or row['revoked_at'] is None:
            return False
        if tenant_id is not None and row['tenant_id'] != tenant_id:
            return False
        return True

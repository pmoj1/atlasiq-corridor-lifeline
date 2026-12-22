"""Tenant-scoped pilot invitation backend (A316, stdlib only).

Audit of existing tenant/auth/provisioning code before this module
(2026-12-21):
- ``TenantAuthStore`` (``tenant_auth.py``) owns private ``auth.sqlite3`` tables
  ``tenants``, ``users``, ``sessions`` and hash-chained ``auth_audit``; its
  ``create_user(tenant_id, email, password, role)`` accepts only ``admin`` or
  ``member`` roles and stores PBKDF2 password hashes, but it has no invitation
  table, hashed invite token, expiry/single-use/revoke or invitation role
  binding. There is no email sender anywhere in the product.
- ``pilot_tenant_provisioning.py`` (A296) creates one tenant plus its first
  admin directly (one-time password returned once; no invite flow) and stores
  ``tenant_access_state`` active/disabled metadata; ``pilot_admin.py`` exposes
  tenant/user lifecycle only (no invitation command).
- ``pilot_credential_rotation.py`` (A301) stores forced-rotation flags only;
  ``pilot_api_keys.py`` (A311) manages tenant API keys (hashed secrets/scopes/
  expiry/last-used) and is not an invitation facility.
- Existing onboarding/offboarding/checklist docs describe operator setup and
  personal account actions; no tenant invitation backend exists in code.
No existing invitation capability was found, so this module adds ONE new
standalone backend module + tests without editing ``tenant_auth.py``,
``mining_server.py``, ``scripts/atlasiq``, provisioning/admin/API-key modules
or any other lane's files.

``TenantInvitationStore(data_dir, *, now=None)`` adds one metadata table
``tenant_invitations`` inside the existing private ``auth.sqlite3`` file
(0700 directory / 0600 file through ``prepare_private_directory`` and
``prepare_private_sqlite``; no new database file), so existing backup/restore
sets include it. The table stores **only a SHA-256 hash of a high-entropy
invitation token**; there is no plaintext token column. Public metadata never
includes the token or hash, and this module performs no logging, printing or
actual email sending (raw invite tokens are returned only by issue once for
the caller to deliver through an approved channel).

Public lifecycle and safety semantics:
- ``issue_invitation(tenant_id, *, email, role='member', expires_at=None,
  expires_in_days=None, actor=None)`` validates an existing active tenant,
  normalized bounded email, explicit role ``admin``/``member``, and optional
  future expiry (aware datetime/ISO string/epoch seconds, or positive whole
  days 1..36500; no default TTL is invented and no expiry is allowed only when
  explicitly omitted). It generates a 256-bit random invitation id + secret
  token ``atli_inv_<24hex>.<43-urlsafe-secret>``, stores only its SHA-256 hash,
  and returns ``{'invite_token': <one-time plaintext>, 'invitation': <public>}``
  exactly once; no email is sent.
- ``verify_invitation(invite_token)`` is read-only: validates token format,
  constant-time hash match, not revoked/not accepted/not expired/tenant active,
  then returns public invitation metadata; invalid/unknown/wrong/revoked/
  accepted/expired/disabled-tenant tokens all raise the same generic
  ``InvitationAuthError('Invalid or expired invitation')``. It never consumes
  the token.
- ``accept_invitation(invite_token, *, password=None, auth=None)`` is atomic
  single-use: inside ``BEGIN IMMEDIATE`` it verifies the hashed token,
  active/unused/unexpired state and active tenant, then marks ``accepted_at``
  (one concurrent/sequential accept can succeed; every later attempt fails
  generically). When an existing ``TenantAuthStore`` and password are supplied
  it creates the bound account through ``auth.create_user(tenant_id, email,
  password, role)`` using the invitation's bound tenant/email/role — callers
  cannot override those fields — and records ``accepted_user_id``; password
  shape is checked before consuming and an existing email is rejected before
  consuming, while a later auth-store failure still leaves the invitation
  consumed so a token cannot be replayed (documented handoff limit). Both
  ``password`` and ``auth`` must be supplied together or omitted together.
- ``revoke_invitation(tenant_id, invite_id, *, actor=None)`` is tenant-scoped:
  missing/foreign ids return ``None`` exactly like missing; active/expired
  unaccepted invitation is marked revoked once (idempotent repeat leaves the
  original revoked_at/revoked_by); accepted invitations are refused with a
  safe state error so account closure is not implied.
- ``get_invitation``/``list_invitations`` are own-tenant public-only reads with
  computed ``status`` of ``active``, ``expired``, ``accepted`` or ``revoked``;
  foreign/missing ids are indistinguishable and no other tenant's invite is
  ever returned.

Wiring points (this lane changes no existing files; exact locations are listed
in the A316 DONE entry): future service methods/routes in ``mining_server.py``
should require an authenticated tenant admin principal before issue/list/get/
revoke, derive tenant_id from ``self.auth.require_tenant`` and actor from the
session, return the one-time invite token only in the issue response delivered
through an approved non-email-sending channel for now, authenticate accept via
the token path and call ``accept_invitation`` with the existing
``TenantAuthStore`` and a validated password (never role/email from the
request), and map validation/auth/state/storage errors to fixed safe responses
without logging tokens. CLI wiring belongs in ``scripts/atlasiq`` with explicit
one-time issue output and no automatic email/network action. No HTTP/CLI/server
wiring, no email sending, no provider/package/deployment action and no real
credentials are done by this module. Synthetic tests only.
**NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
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

TABLE_NAME = 'tenant_invitations'
INVITE_PREFIX = 'atli_'
INVITE_ID_PREFIX = 'inv_'
INVITE_ID_BYTES = 12
SECRET_BYTES = 32
MAX_EMAIL_LENGTH = 254
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_EXPIRY_DAYS = 36500
MAX_TOKEN_LENGTH = 256
ALLOWED_ROLES = ('admin', 'member')
INVITE_ID_PATTERN = r'^inv_[0-9a-f]{24}$'
SECRET_PATTERN = r'^[A-Za-z0-9_-]{43}$'
FAILED_ATTEMPT_LIMIT = 20
FAILED_ATTEMPT_WINDOW_SECONDS = 60
FAILED_ATTEMPT_RATE_MESSAGE = 'Too many invitation attempts; wait one minute'
_KEY_ID_RE = re.compile(INVITE_ID_PATTERN)
_TOKEN_RE = re.compile(
    r'^' + re.escape(INVITE_PREFIX) + INVITE_ID_PATTERN[1:-1]
    + r'\.' + SECRET_PATTERN[1:-1] + r'$')
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_DUMMY_HASH = hashlib.sha256(b'synthetic-dummy-invitation-timing').hexdigest()
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    invite_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','member')),
    token_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    created_by TEXT,
    expires_at REAL,
    accepted_at REAL,
    accepted_user_id TEXT,
    revoked_at REAL,
    revoked_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_tenant_invitations_tenant
    ON {TABLE_NAME}(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tenant_invitations_tenant_invite
    ON {TABLE_NAME}(tenant_id, invite_id);
"""


class InvitationError(ValueError):
    """Base safe error for tenant invitation operations."""


class InvitationValidationError(InvitationError):
    """Invalid invitation issue/accept input (never echoes tokens)."""


class InvitationAuthError(InvitationError):
    """Generic invitation-token failure (unknown/wrong/revoked/used/expired)."""


class InvitationRateLimitError(InvitationError):
    """Fixed generic failed-invitation-guess throttle error."""

    status = 429


class InvitationStateError(InvitationError):
    """Requested invitation lifecycle transition is not allowed."""


class InvitationStorageError(InvitationError):
    """Private invitation storage is unavailable or unreadable."""


def _coerce_timestamp(value, message):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise InvitationValidationError(message)
        try:
            return value.timestamp()
        except (ValueError, OverflowError, OSError):
            raise InvitationValidationError(message) from None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise InvitationValidationError(message) from None
        if not math.isfinite(number):
            raise InvitationValidationError(message)
        return number
    if isinstance(value, str):
        if not value or len(value) > 80:
            raise InvitationValidationError(message)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise InvitationValidationError(message) from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise InvitationValidationError(message)
        try:
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            raise InvitationValidationError(message) from None
    raise InvitationValidationError(message)


def _clean_text(value, label, max_length):
    if (not isinstance(value, str) or not value or len(value) > max_length
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise InvitationValidationError(f'{label} is invalid')
    return value


def _clean_tenant_id(value):
    return _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_optional_actor(actor):
    if actor is None:
        return None
    return _clean_text(actor, 'actor', MAX_ACTOR_LENGTH)


def _clean_email(email):
    if not isinstance(email, str):
        raise InvitationValidationError('A valid email is required')
    if len(email) > MAX_EMAIL_LENGTH:
        raise InvitationValidationError('A valid email is required')
    cleaned = email.strip().lower()
    if (not cleaned or len(cleaned) > MAX_EMAIL_LENGTH
            or not _EMAIL_RE.match(cleaned)
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise InvitationValidationError('A valid email is required')
    return cleaned


def _clean_role(role):
    if not isinstance(role, str) or role not in ALLOWED_ROLES:
        raise InvitationValidationError(
            'role must be admin or member')
    return role


def _expiry_epoch(expires_at, expires_in_days, now):
    if expires_at is not None and expires_in_days is not None:
        raise InvitationValidationError(
            'Specify expires_at or expires_in_days, not both')
    if expires_in_days is not None:
        if (type(expires_in_days) is not int
                or not 1 <= expires_in_days <= MAX_EXPIRY_DAYS):
            raise InvitationValidationError(
                f'expires_in_days must be a whole number from 1 to {MAX_EXPIRY_DAYS}')
        return now + expires_in_days * 86400.0
    if expires_at is None:
        return None
    expiry = _coerce_timestamp(
        expires_at, 'expires_at must be a timezone-aware time or epoch seconds')
    if expiry <= now:
        raise InvitationValidationError('expires_at must be in the future')
    return expiry


def _validate_password_shape(password):
    try:
        encoded = password.encode('utf-8')
    except (UnicodeError, AttributeError):
        raise InvitationValidationError(
            'Password must be 12 characters or more') from None
    if not isinstance(password, str) or len(password) < 12 or len(encoded) > 4096:
        raise InvitationValidationError(
            'Password must be 12 characters or more')


def _hash_token(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _new_token():
    invite_id = INVITE_ID_PREFIX + secrets.token_hex(INVITE_ID_BYTES)
    secret = secrets.token_urlsafe(SECRET_BYTES)
    return invite_id, INVITE_PREFIX + invite_id + '.' + secret


class TenantInvitationStore:
    """Private SQLite-backed tenant-scoped invitation manager."""

    def __init__(self, data_dir, *, now=None):
        self.data_dir = prepare_private_directory(Path(data_dir))
        self.db_path = self.data_dir / 'auth.sqlite3'
        prepare_private_sqlite(self.db_path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._failed_attempts = []
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                str(self.db_path), timeout=5, check_same_thread=False)
            os.chmod(self.db_path, 0o600)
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
            raise InvitationStorageError('Invitation storage unavailable') from None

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
            raise InvitationStorageError('Invitation storage unavailable')

    def _now_epoch(self):
        try:
            return _coerce_timestamp(self._now(), 'Invitation clock is invalid')
        except InvitationValidationError:
            raise InvitationError('Invitation clock is invalid') from None

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _record_failed_attempt_locked(self, now):
        cutoff = now - FAILED_ATTEMPT_WINDOW_SECONDS
        self._failed_attempts = [
            value for value in self._failed_attempts if value > cutoff
        ]
        if len(self._failed_attempts) >= FAILED_ATTEMPT_LIMIT:
            raise InvitationRateLimitError(FAILED_ATTEMPT_RATE_MESSAGE)
        self._failed_attempts.append(now)

    def _tenant_active_locked(self, tenant_id):
        try:
            table = self._db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='tenant_access_state'").fetchone()
            if table is None:
                return True
            row = self._db.execute(
                'SELECT status FROM tenant_access_state WHERE tenant_id=?',
                (tenant_id,)).fetchone()
        except sqlite3.Error:
            raise InvitationStorageError('Invitation storage unavailable') from None
        if row is None:
            return True
        return row['status'] == 'active'

    @staticmethod
    def _public_record(row, now):
        if row['revoked_at'] is not None:
            status = 'revoked'
        elif row['accepted_at'] is not None:
            status = 'accepted'
        elif row['expires_at'] is not None and now >= row['expires_at']:
            status = 'expired'
        else:
            status = 'active'
        return {
            'invite_id': row['invite_id'],
            'tenant_id': row['tenant_id'],
            'email': row['email'],
            'role': row['role'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'expires_at': row['expires_at'],
            'accepted_at': row['accepted_at'],
            'accepted_user_id': row['accepted_user_id'],
            'revoked_at': row['revoked_at'],
            'revoked_by': row['revoked_by'],
            'status': status,
        }

    def _validate_token_syntax(self, invite_token):
        if (not isinstance(invite_token, str)
                or len(invite_token) > MAX_TOKEN_LENGTH
                or not _TOKEN_RE.match(invite_token)):
            return None
        return invite_token[len(INVITE_PREFIX):].split('.', 1)[0]

    def issue_invitation(self, tenant_id, *, email, role='member',
                         expires_at=None, expires_in_days=None, actor=None):
        """Create one invitation; return the plaintext token only in this result."""
        tenant_id = _clean_tenant_id(tenant_id)
        email = _clean_email(email)
        role = _clean_role(role)
        actor = _clean_optional_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            expiry = _expiry_epoch(expires_at, expires_in_days, now)
            try:
                tenant = self._db.execute(
                    'SELECT id FROM tenants WHERE id=?', (tenant_id,)).fetchone()
            except sqlite3.Error:
                raise InvitationStorageError('Invitation storage unavailable') from None
            if tenant is None:
                raise InvitationError('Tenant not found')
            if not self._tenant_active_locked(tenant_id):
                raise InvitationError('Tenant is not active')
            for _attempt in range(5):
                invite_id, token = _new_token()
                token_hash = _hash_token(token)
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'INSERT INTO {TABLE_NAME}('
                        'invite_id,tenant_id,email,role,token_hash,created_at,'
                        'created_by,expires_at,accepted_at,accepted_user_id,'
                        'revoked_at,revoked_by)'
                        ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL)',
                        (invite_id, tenant_id, email, role, token_hash, now,
                         actor, expiry))
                    row = self._db.execute(
                        f'SELECT * FROM {TABLE_NAME} WHERE invite_id=? AND tenant_id=?',
                        (invite_id, tenant_id)).fetchone()
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise InvitationStorageError('Invitation storage unavailable') from None
                return {
                    'invite_token': token,
                    'invitation': self._public_record(row, now),
                }
            raise InvitationStorageError('Invitation storage unavailable')

    def get_invitation(self, tenant_id, invite_id):
        """Return own-tenant public metadata, or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(invite_id, str) or not _KEY_ID_RE.match(invite_id):
            return None
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE invite_id=? AND tenant_id=?',
                    (invite_id, tenant_id)).fetchone()
            except sqlite3.Error:
                raise InvitationStorageError('Invitation storage unavailable') from None
            return self._public_record(row, now) if row is not None else None

    def list_invitations(self, tenant_id):
        """List own-tenant public invitation metadata ordered by creation/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE tenant_id=?'
                    ' ORDER BY created_at ASC, invite_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise InvitationStorageError('Invitation storage unavailable') from None
            return [self._public_record(row, now) for row in rows]

    def revoke_invitation(self, tenant_id, invite_id, *, actor=None):
        """Revoke one own-tenant unaccepted invitation idempotently."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_optional_actor(actor)
        if not isinstance(invite_id, str) or not _KEY_ID_RE.match(invite_id):
            return None
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE invite_id=? AND tenant_id=?',
                    (invite_id, tenant_id)).fetchone()
                if existing is None:
                    self._rollback_quietly()
                    return None
                if existing['accepted_at'] is not None:
                    self._rollback_quietly()
                    raise InvitationStateError(
                        'Accepted invitation cannot be revoked')
                if existing['revoked_at'] is None:
                    self._db.execute(
                        f'UPDATE {TABLE_NAME} SET revoked_at=?, revoked_by=?'
                        ' WHERE invite_id=? AND tenant_id=? AND revoked_at IS NULL',
                        (now, actor, invite_id, tenant_id))
                    row = self._db.execute(
                        f'SELECT * FROM {TABLE_NAME}'
                        ' WHERE invite_id=? AND tenant_id=?',
                        (invite_id, tenant_id)).fetchone()
                else:
                    row = existing
                self._db.commit()
            except InvitationStateError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise InvitationStorageError('Invitation storage unavailable') from None
            return self._public_record(row, now)

    def verify_invitation(self, invite_token):
        """Read-only active-token check returning public invitation metadata."""
        invite_id = self._validate_token_syntax(invite_token)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            if invite_id is None:
                self._record_failed_attempt_locked(now)
                raise InvitationAuthError('Invalid or expired invitation')
            candidate_hash = _hash_token(invite_token)
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE invite_id=?',
                    (invite_id,)).fetchone()
            except sqlite3.Error:
                raise InvitationStorageError('Invitation storage unavailable') from None
            if row is None:
                hmac.compare_digest(_DUMMY_HASH, candidate_hash)
                self._record_failed_attempt_locked(now)
                raise InvitationAuthError('Invalid or expired invitation')
            if not hmac.compare_digest(row['token_hash'], candidate_hash):
                self._record_failed_attempt_locked(now)
                raise InvitationAuthError('Invalid or expired invitation')
            if row['revoked_at'] is not None or row['accepted_at'] is not None:
                raise InvitationAuthError('Invalid or expired invitation')
            if row['expires_at'] is not None and now >= row['expires_at']:
                raise InvitationAuthError('Invalid or expired invitation')
            if not self._tenant_active_locked(row['tenant_id']):
                raise InvitationAuthError('Invalid or expired invitation')
            return self._public_record(row, now)

    def _accept_locked(self, invite_token, now, *, check_existing_user=False):
        invite_id = self._validate_token_syntax(invite_token)
        if invite_id is None:
            self._record_failed_attempt_locked(now)
            raise InvitationAuthError('Invalid or expired invitation')
        candidate_hash = _hash_token(invite_token)
        try:
            self._db.execute('BEGIN IMMEDIATE')
            row = self._db.execute(
                f'SELECT * FROM {TABLE_NAME} WHERE invite_id=?',
                (invite_id,)).fetchone()
            if row is None:
                hmac.compare_digest(_DUMMY_HASH, candidate_hash)
                self._rollback_quietly()
                self._record_failed_attempt_locked(now)
                raise InvitationAuthError('Invalid or expired invitation')
            if not hmac.compare_digest(row['token_hash'], candidate_hash):
                self._rollback_quietly()
                self._record_failed_attempt_locked(now)
                raise InvitationAuthError('Invalid or expired invitation')
            if row['revoked_at'] is not None or row['accepted_at'] is not None:
                self._rollback_quietly()
                raise InvitationAuthError('Invalid or expired invitation')
            if row['expires_at'] is not None and now >= row['expires_at']:
                self._rollback_quietly()
                raise InvitationAuthError('Invalid or expired invitation')
            if not self._tenant_active_locked(row['tenant_id']):
                self._rollback_quietly()
                raise InvitationAuthError('Invalid or expired invitation')
            if check_existing_user:
                existing_user = self._db.execute(
                    'SELECT 1 FROM users WHERE email=?',
                    (row['email'],)).fetchone()
                if existing_user is not None:
                    self._rollback_quietly()
                    raise InvitationError(
                        'An account with that email already exists')
            cursor = self._db.execute(
                f'UPDATE {TABLE_NAME} SET accepted_at=?'
                ' WHERE invite_id=? AND tenant_id=?'
                ' AND accepted_at IS NULL AND revoked_at IS NULL',
                (now, invite_id, row['tenant_id']))
            if cursor.rowcount != 1:
                self._rollback_quietly()
                raise InvitationAuthError('Invalid or expired invitation')
            updated = self._db.execute(
                f'SELECT * FROM {TABLE_NAME} WHERE invite_id=? AND tenant_id=?',
                (invite_id, row['tenant_id'])).fetchone()
            self._db.commit()
            return updated
        except InvitationError:
            self._rollback_quietly()
            raise
        except sqlite3.Error:
            self._rollback_quietly()
            raise InvitationStorageError('Invitation storage unavailable') from None

    def accept_invitation(self, invite_token, *, password=None, auth=None):
        """Atomically consume one active invitation; optionally create bound user.

        The plaintext token is never returned/logged/echoed. Passing ``auth``
        (an existing private ``TenantAuthStore`` sharing this ``auth.sqlite3``)
        together with a password creates the bound account via
        ``auth.create_user`` using only the invitation's stored tenant/email/
        role. The single-use token is consumed before user creation; if the
        auth store later refuses creation, the invitation stays consumed and a
        fresh invitation must be issued (never replay the token).
        """
        if (password is None) != (auth is None):
            raise InvitationValidationError(
                'Provide both password and auth to create the account, or neither')
        if auth is not None:
            if not callable(getattr(auth, 'create_user', None)):
                raise InvitationValidationError(
                    'auth must provide create_user for invitation acceptance')
            if not isinstance(password, str):
                raise InvitationValidationError(
                    'Password must be 12 characters or more')
            _validate_password_shape(password)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            updated = self._accept_locked(
                invite_token, now, check_existing_user=auth is not None)
            if auth is None:
                return self._public_record(updated, now)
            user_id = auth.create_user(
                updated['tenant_id'], updated['email'], password,
                updated['role'])
            try:
                self._db.execute('BEGIN IMMEDIATE')
                self._db.execute(
                    f'UPDATE {TABLE_NAME} SET accepted_user_id=?'
                    ' WHERE invite_id=? AND tenant_id=?',
                    (user_id, updated['invite_id'], updated['tenant_id']))
                row = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE invite_id=? AND tenant_id=?',
                    (updated['invite_id'], updated['tenant_id'])).fetchone()
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise InvitationStorageError(
                    'Invitation storage unavailable') from None
            return self._public_record(row, now)


__all__ = [
    'TABLE_NAME',
    'INVITE_PREFIX',
    'INVITE_ID_PREFIX',
    'INVITE_ID_BYTES',
    'SECRET_BYTES',
    'MAX_EMAIL_LENGTH',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_EXPIRY_DAYS',
    'MAX_TOKEN_LENGTH',
    'ALLOWED_ROLES',
    'INVITE_ID_PATTERN',
    'SECRET_PATTERN',
    'InvitationError',
    'InvitationValidationError',
    'InvitationAuthError',
    'InvitationRateLimitError',
    'InvitationStateError',
    'InvitationStorageError',
    'TenantInvitationStore',
]

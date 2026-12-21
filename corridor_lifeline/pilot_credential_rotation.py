"""Forced first-login credential rotation backend (A301, stdlib only).

Audit of the existing code before this module (2026-12-21):
- ``TenantAuthStore`` (``corridor_lifeline/tenant_auth.py``) stores PBKDF2
  password hashes and SHA-256 session token hashes, revokes sessions in
  ``reset_password``/``disable_user``, and writes hash-chained auth audit rows.
  Its ``authenticate`` path (``:437``) issues a session immediately on a valid
  password and its schema has no per-user must-rotate flag.
- ``pilot_tenant_provisioning.py`` (A296) creates the first admin with a
  cryptographically generated one-time credential and documents the boundary
  explicitly (``:35-38``): the credential remains valid until an operator reset
  because no forced-rotation state exists.
This module closes that gap without editing ``tenant_auth.py``,
``mining_server.py`` or the provisioning module: a tenant-scoped metadata table
``tenant_credential_rotation`` lives inside the existing private
``auth.sqlite3`` file (so existing backup sets include it and no new database is
added). It stores only flags/timestamps, never credential material or hashes.

API summary:
- ``flag_must_rotate(tenant_id, user_id)`` marks a provisioned credential
  must-rotate (tenant/user membership checked; wrong-tenant target gets the
  same generic ``User not found`` error).
- ``rotate_credential(tenant_id, email, current_credential, new_credential)``
  requires the current credential, rejects invalid/same new credentials before
  verifying, changes the hash through ``TenantAuthStore.reset_password``
  (PBKDF2 at rest, all sessions revoked), then clears must-rotate and records
  ``rotated_at``. No credential is returned, logged or included in errors.
- ``authenticate(email, credential)`` wraps the auth store; when the account is
  flagged it revokes the just-issued session and returns
  ``{'status': 'rotation_required', 'rotation_required': True, ...}`` with no
  token. Unflagged accounts get ``{'status': 'authenticated', ...}`` with
  token/principal so wiring can preserve normal login behavior.
- ``rotation_status(tenant_id, user_id)``/``is_rotation_required`` are
  tenant-scoped reads backed by a users join; wrong-tenant queries return
  ``None``/``False``, never another tenant's state.
Wiring points (this lane changes no existing files): A296 provisioning after
``create_user``/metadata insert (``pilot_tenant_provisioning.py:329-344``) calls
``flag_must_rotate(tenant_id, user_id)``; login wiring
(``pilot_login``/route ``mining_server.py:660/:1592`` or
``TenantProvisioner.authenticate`` ``pilot_tenant_provisioning.py:543-563``)
uses this module's ``authenticate`` and handles ``rotation_required`` without
issuing a cookie; a rotation route calls ``rotate_credential`` with the current
and new credentials and returns no credential material. Existing live auth
behavior is untouched until those call sites are wired.

Synthetic/local tests only. ``NOT YET READY FOR PILOTS`` retained; local
hash/flag metadata is not external WORM logging or a retention policy.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import AuthError, TenantAuthStore

ROTATION_TABLE = 'tenant_credential_rotation'
MAX_ID_LENGTH = 200
MAX_EMAIL_LENGTH = 254
MIN_CREDENTIAL_CHARS = 12
MAX_CREDENTIAL_BYTES = 4096
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ROTATION_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ROTATION_TABLE} (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    must_rotate INTEGER NOT NULL CHECK(must_rotate IN (0, 1)),
    flagged_at REAL,
    rotated_at REAL,
    PRIMARY KEY(tenant_id, user_id)
);
"""


class CredentialRotationError(ValueError):
    """Safe, secret-free forced-rotation error."""


def _is_bounded_identifier(value):
    return (isinstance(value, str) and bool(value) and len(value) <= MAX_ID_LENGTH
            and value == value.strip()
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def _clean_identifier(value, label):
    if not _is_bounded_identifier(value):
        raise CredentialRotationError(f'{label} is required')
    return value


def _clean_email(email):
    if not isinstance(email, str):
        raise CredentialRotationError('A valid email is required')
    cleaned = email.strip().lower()
    if (not cleaned or len(cleaned) > MAX_EMAIL_LENGTH
            or not _EMAIL.match(cleaned)
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise CredentialRotationError('A valid email is required')
    return cleaned


def _validate_new_credential(credential):
    if not isinstance(credential, str):
        raise CredentialRotationError(
            'New credential must be 12 characters or more and at most 4096 bytes')
    try:
        encoded = credential.encode('utf-8')
    except UnicodeError:
        raise CredentialRotationError(
            'New credential must be 12 characters or more and at most 4096 bytes') from None
    if len(credential) < MIN_CREDENTIAL_CHARS or len(encoded) > MAX_CREDENTIAL_BYTES:
        raise CredentialRotationError(
            'New credential must be 12 characters or more and at most 4096 bytes')


class CredentialRotationStore:
    """Tenant-scoped forced first-login credential rotation state manager."""

    def __init__(self, data_dir, *, auth_iterations=None, now=None):
        self.data_dir = Path(data_dir)
        self.auth_path = self.data_dir / 'auth.sqlite3'
        self.auth_iterations = auth_iterations
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._auth = None
        self._meta = None
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if self._meta is not None:
                try:
                    self._meta.close()
                except sqlite3.Error:
                    pass
                self._meta = None
            if self._auth is not None:
                try:
                    self._auth.close()
                except sqlite3.Error:
                    pass
                self._auth = None

    def _timestamp(self):
        try:
            value = float(self._now())
        except (TypeError, ValueError, OverflowError):
            raise CredentialRotationError('Credential rotation clock is invalid') from None
        if not math.isfinite(value):
            raise CredentialRotationError('Credential rotation clock is invalid')
        return value

    def _open(self):
        if self._closed:
            raise CredentialRotationError('Credential rotation store is closed')
        if self._auth is not None and self._meta is not None:
            return
        auth = self._auth
        if auth is None:
            kwargs = ({} if self.auth_iterations is None
                      else {'iterations': int(self.auth_iterations)})
            try:
                auth = TenantAuthStore(str(self.auth_path), **kwargs)
            except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            self._auth = auth
        meta = None
        try:
            meta = sqlite3.connect(str(self.auth_path), timeout=5,
                                   check_same_thread=False)
            meta.row_factory = sqlite3.Row
            meta.execute('PRAGMA busy_timeout=5000')
            meta.executescript(_ROTATION_SCHEMA)
            meta.commit()
        except (OSError, sqlite3.Error):
            if meta is not None:
                try:
                    meta.close()
                except sqlite3.Error:
                    pass
            try:
                auth.close()
            except sqlite3.Error:
                pass
            self._auth = None
            self._meta = None
            raise CredentialRotationError(
                'Credential rotation storage unavailable') from None
        self._meta = meta

    def _lookup_status_locked(self, tenant_id, user_id):
        row = self._meta.execute(
            f"SELECT r.tenant_id, r.user_id, r.must_rotate, r.flagged_at, r.rotated_at"
            f" FROM {ROTATION_TABLE} r JOIN users u"
            " ON u.id=r.user_id AND u.tenant_id=r.tenant_id"
            " WHERE r.tenant_id=? AND r.user_id=?",
            (tenant_id, user_id)).fetchone()
        if row is None:
            return None
        return {
            'tenant_id': row['tenant_id'], 'user_id': row['user_id'],
            'must_rotate': bool(row['must_rotate']),
            'flagged_at': row['flagged_at'], 'rotated_at': row['rotated_at'],
        }

    def flag_must_rotate(self, tenant_id, user_id):
        """Flag a provisioned credential as must-rotate for this tenant/user."""
        tenant_id = _clean_identifier(tenant_id, 'Tenant id')
        user_id = _clean_identifier(user_id, 'User id')
        with self._lock:
            self._open()
            try:
                user = self._meta.execute(
                    'SELECT id FROM users WHERE id=? AND tenant_id=?',
                    (user_id, tenant_id)).fetchone()
            except sqlite3.Error:
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            if user is None:
                raise CredentialRotationError('User not found')
            now = self._timestamp()
            try:
                self._meta.execute('BEGIN IMMEDIATE')
                existing = self._meta.execute(
                    f'SELECT flagged_at, rotated_at FROM {ROTATION_TABLE}'
                    ' WHERE tenant_id=? AND user_id=?',
                    (tenant_id, user_id)).fetchone()
                flagged_at = (existing['flagged_at']
                              if existing is not None and existing['flagged_at'] is not None
                              else now)
                rotated_at = existing['rotated_at'] if existing is not None else None
                self._meta.execute(
                    f'INSERT INTO {ROTATION_TABLE}'
                    '(tenant_id,user_id,must_rotate,flagged_at,rotated_at)'
                    ' VALUES(?,?,1,?,?)'
                    ' ON CONFLICT(tenant_id,user_id) DO UPDATE SET'
                    ' must_rotate=1,'
                    ' flagged_at=COALESCE(tenant_credential_rotation.flagged_at,'
                    ' excluded.flagged_at)',
                    (tenant_id, user_id, flagged_at, rotated_at))
                self._meta.commit()
            except sqlite3.Error:
                try:
                    self._meta.rollback()
                except sqlite3.Error:
                    pass
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            return {'tenant_id': tenant_id, 'user_id': user_id,
                    'must_rotate': True, 'flagged_at': flagged_at,
                    'rotated_at': rotated_at}

    def flag_provisioned_credential(self, tenant_id, user_id):
        """Alias for provisioning wiring: a new one-time credential must rotate."""
        return self.flag_must_rotate(tenant_id, user_id)

    def rotation_status(self, tenant_id, user_id):
        """Return this tenant/user's rotation state, else None (tenant-scoped)."""
        if not _is_bounded_identifier(tenant_id) or not _is_bounded_identifier(user_id):
            return None
        if not self.auth_path.exists():
            return None
        with self._lock:
            self._open()
            try:
                return self._lookup_status_locked(tenant_id, user_id)
            except sqlite3.Error:
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None

    def is_rotation_required(self, tenant_id, user_id):
        status = self.rotation_status(tenant_id, user_id)
        return bool(status and status['must_rotate'])

    def authenticate(self, email, credential):
        """Authenticate through the auth store, blocking flagged sessions.

        Returns ``status='rotation_required'`` with no token (the freshly
        created session is revoked) while rotation is pending; otherwise
        returns ``status='authenticated'`` with token/principal.
        """
        if not isinstance(email, str) or not isinstance(credential, str):
            raise AuthError('Invalid email or password')
        with self._lock:
            self._open()
            try:
                token, principal = self._auth.authenticate(email, credential)
            except AuthError:
                raise
            except sqlite3.Error:
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            try:
                status = self._lookup_status_locked(
                    principal['tenant_id'], principal['user_id'])
            except sqlite3.Error:
                try:
                    self._auth.revoke_session(token)
                except (AuthError, sqlite3.Error):
                    pass
                raise CredentialRotationError(
                    'Credential rotation state unavailable') from None
            if status is not None and status['must_rotate']:
                try:
                    self._auth.revoke_session(token)
                except (AuthError, sqlite3.Error):
                    raise CredentialRotationError(
                        'Credential rotation state unavailable') from None
                return {
                    'status': 'rotation_required', 'rotation_required': True,
                    'user_id': principal['user_id'],
                    'tenant_id': principal['tenant_id'],
                    'email': principal['email'], 'role': principal['role'],
                }
            return {'status': 'authenticated', 'rotation_required': False,
                    'token': token, 'principal': principal}

    def rotate_credential(self, tenant_id, email, current_credential,
                          new_credential):
        """Rotate only with the current credential; return no credential material."""
        tenant_id = _clean_identifier(tenant_id, 'Tenant id')
        email = _clean_email(email)
        _validate_new_credential(new_credential)
        if not isinstance(current_credential, str) or not current_credential:
            raise CredentialRotationError('Current credential is not valid')
        if current_credential == new_credential:
            raise CredentialRotationError(
                'New credential must differ from the current credential')
        with self._lock:
            self._open()
            try:
                target = self._meta.execute(
                    'SELECT id FROM users WHERE tenant_id=? AND email=?',
                    (tenant_id, email)).fetchone()
            except sqlite3.Error:
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            if target is None:
                raise CredentialRotationError('User not found')
            user_id = target['id']
            try:
                token, principal = self._auth.authenticate(email, current_credential)
            except AuthError:
                raise CredentialRotationError(
                    'Current credential is not valid') from None
            except sqlite3.Error:
                raise CredentialRotationError(
                    'Credential rotation storage unavailable') from None
            if principal.get('tenant_id') != tenant_id or principal.get('user_id') != user_id:
                try:
                    self._auth.revoke_session(token)
                except (AuthError, sqlite3.Error):
                    pass
                raise CredentialRotationError('User not found')
            try:
                outcome = self._auth.reset_password(
                    tenant_id, email, new_credential)
            except (AuthError, ValueError, OSError, sqlite3.Error):
                try:
                    self._auth.revoke_session(token)
                except (AuthError, sqlite3.Error):
                    pass
                raise CredentialRotationError(
                    'Credential rotation could not be completed') from None
            now = self._timestamp()
            try:
                self._meta.execute('BEGIN IMMEDIATE')
                existing = self._meta.execute(
                    f'SELECT flagged_at FROM {ROTATION_TABLE}'
                    ' WHERE tenant_id=? AND user_id=?',
                    (tenant_id, user_id)).fetchone()
                flagged_at = existing['flagged_at'] if existing is not None else None
                self._meta.execute(
                    f'INSERT INTO {ROTATION_TABLE}'
                    '(tenant_id,user_id,must_rotate,flagged_at,rotated_at)'
                    ' VALUES(?,?,0,?,?)'
                    ' ON CONFLICT(tenant_id,user_id) DO UPDATE SET'
                    ' must_rotate=0, rotated_at=excluded.rotated_at',
                    (tenant_id, user_id, flagged_at, now))
                self._meta.commit()
            except sqlite3.Error:
                try:
                    self._meta.rollback()
                except sqlite3.Error:
                    pass
                raise CredentialRotationError(
                    'Credential rotation state could not be recorded') from None
            return {
                'status': 'rotated', 'rotation_required': False,
                'tenant_id': tenant_id, 'user_id': user_id, 'email': email,
                'sessions_revoked': int(outcome.get('sessions_revoked', 0)),
                'rotated_at': now,
            }

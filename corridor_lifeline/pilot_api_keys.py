"""Tenant-scoped pilot API-key management backend (A311, stdlib only).

Audit of existing authentication/credential code before this module
(2026-12-21):
- ``TenantAuthStore`` (``tenant_auth.py``) stores PBKDF2 password hashes and
  SHA-256 session token hashes in private ``auth.sqlite3`` tables
  (``tenants``, ``users``, ``sessions``, hash-chained ``auth_audit``). It has
  no API-key table, issuance, scoped-permission, expiry or last-used concept.
- ``pilot_credential_rotation.py`` (A301) stores only forced-rotation flags
  and timestamps in an ``auth.sqlite3`` metadata table, never credential
  material.
- ``pilot_tenant_provisioning.py`` (A296) creates one-time admin passwords
  (hashed through ``TenantAuthStore``) and stores tenant active/disabled state
  in ``tenant_access_state``; it has no API-key management.
- ``mining_credentials.py`` only stores an operator/model provider key in a
  separate local credentials file for the demo AI connection; it is not a
  tenant API-key facility.
- ``pilot_admin.py`` and ``tenant_auth.py`` expose tenant/user lifecycle only.
No existing tenant API-key capability was found, so this module adds ONE new
standalone backend module and tests without editing ``tenant_auth.py``,
``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

``TenantAPIKeyStore(data_dir, *, now=None)`` adds one metadata table
``tenant_api_keys`` inside the existing private ``auth.sqlite3`` file (same
0200/0600 private-SQLite pattern as ``TenantAuthStore`` and A301/A295), so the
existing backup/restore set includes it and no new database file is added.
The table stores **only a SHA-256 hash of each high-entropy API credential**
(never plaintext); a credential is a 256-bit random secret with a public
``key_...`` id. Public metadata never includes the secret or hash.

Lifecycle and safety semantics:
- ``issue_key(tenant_id, *, name, scopes, expires_at=None, expires_in_days=None,
  actor=None)`` validates tenant existence/active state, bounded name, explicit
  allow-listed non-empty scopes and optional future expiry (or integer positive
  expiry days), stores only the hash, and returns
  ``{'api_key': <one-time plaintext credential>, 'key': <public metadata>}``.
  The plaintext credential is returned only by this issue call (and by the
  replacement issue in ``rotate_key``); it is never stored, logged, included
  in errors, returned by get/list/verify/revoke or persisted in plaintext.
- ``rotate_key(tenant_id, key_id, *, scopes=None, expires_at=_UNSET,
  expires_in_days=None, actor=None)`` generates a new secret for the same
  key id, replaces the stored hash, optionally updates scopes/expiry, records
  ``rotated_at``/``rotated_by``, resets last-used counters, refuses revoked
  keys, and returns the new one-time credential + public metadata. The old
  credential immediately fails verification.
- ``revoke_key(tenant_id, key_id, *, actor=None)`` marks an own-tenant key
  revoked once (idempotent repeat returns the unchanged record) and never
  reveals secret material; missing/foreign key ids return ``None`` exactly like
  a missing key.
- ``verify_key(api_key, *, required_scope=None)`` accepts only the one-time
  plaintext credential format, looks up the public key id, verifies the
  SHA-256 hash with constant-time comparison, rejects unknown/revoked/expired
  keys and disabled tenants with the same generic ``APIKeyAuthError``, checks
  the explicit required scope, then atomically updates ``last_used_at`` and
  ``use_count`` and returns public metadata. Failed verification and missing
  scope do not update last-used state.
- ``get_key``/``list_keys`` are tenant-scoped reads (foreign/missing ids are
  indistinguishable and never leak) returning public metadata only with a
  computed ``status`` of ``active``, ``expired`` or ``revoked``.
- Optional ``tenant_access_state`` integration honors A296 disabled tenants;
  if that table is absent, tenant active state defaults to active (the
  existing ``tenants`` row is still required for issuance).

Wiring points (this lane changes no existing files; exact locations are listed
in the A311 DONE entry): future service methods near ``pilot_login``/session
handling and routes in ``mining_server.py`` should derive tenant id from the
authenticated principal, call issue/rotate/revoke with tenant-scoped roles,
authenticate API requests via ``verify_key(..., required_scope=...)`` before
service logic, never log/return ``api_key`` after the single issuance response,
and optionally record lifecycle audit events. CLI wiring belongs in
``scripts/atlasiq`` without printing secrets except explicit one-time issue
output. No HTTP/CLI/server wiring, no provider/package/deployment action and no
real credentials are done by this module. Synthetic tests only.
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

from .tenant_auth import (
    prepare_private_directory,
    prepare_private_sqlite,
)

TABLE_NAME = 'tenant_api_keys'
API_KEY_PREFIX = 'atlk_'
KEY_ID_PREFIX = 'key_'
KEY_ID_BYTES = 12
SECRET_BYTES = 32
MAX_NAME_LENGTH = 100
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_SCOPES_PER_KEY = 32
MAX_EXPIRY_DAYS = 36500
MAX_CREDENTIAL_LENGTH = 256
KEY_ID_PATTERN = r'^key_[0-9a-f]{24}$'
SECRET_PATTERN = r'^[A-Za-z0-9_-]{43}$'
_KEY_ID_RE = re.compile(KEY_ID_PATTERN)
_KEY_CREDENTIAL_RE = re.compile(
    r'^' + re.escape(API_KEY_PREFIX) + KEY_ID_PATTERN[1:-1]
    + r'\.' + SECRET_PATTERN[1:-1] + r'$')
ALLOWED_SCOPES = (
    'read:readings',
    'write:readings',
    'export:readings',
    'read:feedback',
    'write:feedback',
    'read:documents',
    'write:documents',
    'read:audit',
    'manage:keys',
)
_ALLOWED_SCOPE_SET = frozenset(ALLOWED_SCOPES)
_UNSET = object()
_DUMMY_HASH = hashlib.sha256(b'synthetic-dummy-api-key-timing').hexdigest()
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    key_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    secret_hash TEXT NOT NULL UNIQUE,
    scopes TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT,
    expires_at REAL,
    rotated_at REAL,
    rotated_by TEXT,
    revoked_at REAL,
    revoked_by TEXT,
    last_used_at REAL,
    use_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tenant_api_keys_tenant
    ON {TABLE_NAME}(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tenant_api_keys_tenant_key
    ON {TABLE_NAME}(tenant_id, key_id);
"""


class APIKeyError(ValueError):
    """Base safe error for tenant API-key management."""


class APIKeyValidationError(APIKeyError):
    """Invalid API-key issue/rotate/filter input (never echoes secrets)."""


class APIKeyAuthError(APIKeyError):
    """Generic API-key authentication failure (unknown/revoked/expired/invalid)."""


class APIKeyPermissionError(APIKeyError):
    """API key does not carry the required explicit scope."""


class APIKeyNotFoundError(APIKeyError):
    """Own-tenant API key was not found (missing/foreign are indistinguishable)."""


class APIKeyStateError(APIKeyError):
    """Requested API-key lifecycle transition is not allowed."""


class APIKeyStorageError(APIKeyError):
    """Private API-key storage is unavailable or unreadable."""


def _coerce_timestamp(value, message):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise APIKeyValidationError(message)
        try:
            return value.timestamp()
        except (ValueError, OverflowError, OSError):
            raise APIKeyValidationError(message) from None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise APIKeyValidationError(message) from None
        if not math.isfinite(number):
            raise APIKeyValidationError(message)
        return number
    if isinstance(value, str):
        if not value or len(value) > 80:
            raise APIKeyValidationError(message)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise APIKeyValidationError(message) from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise APIKeyValidationError(message)
        try:
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            raise APIKeyValidationError(message) from None
    raise APIKeyValidationError(message)


def _clean_text(value, label, max_length):
    if (not isinstance(value, str) or not value or len(value) > max_length
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise APIKeyValidationError(f'{label} is invalid')
    return value


def _clean_tenant_id(value):
    return _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_optional_actor(actor):
    if actor is None:
        return None
    return _clean_text(actor, 'actor', MAX_ACTOR_LENGTH)


def _clean_name(name):
    return _clean_text(name, 'name', MAX_NAME_LENGTH)


def _clean_scopes(scopes):
    if isinstance(scopes, (str, bytes)) or scopes is None:
        raise APIKeyValidationError(
            'scopes must be a non-empty list of allowed API key scopes')
    try:
        supplied = list(scopes)
    except TypeError:
        raise APIKeyValidationError(
            'scopes must be a non-empty list of allowed API key scopes') from None
    if not supplied or len(supplied) > MAX_SCOPES_PER_KEY:
        raise APIKeyValidationError(
            'scopes must be a non-empty list of allowed API key scopes')
    cleaned = set()
    for scope in supplied:
        if not isinstance(scope, str) or scope not in _ALLOWED_SCOPE_SET:
            raise APIKeyValidationError('Unknown API key scope')
        cleaned.add(scope)
    return tuple(sorted(cleaned))


def _clean_required_scope(required_scope):
    if required_scope is None:
        return None
    if not isinstance(required_scope, str) or required_scope not in _ALLOWED_SCOPE_SET:
        raise APIKeyValidationError('Unknown API key scope')
    return required_scope


def _expiry_epoch(expires_at, expires_in_days, now):
    if expires_at is not None and expires_in_days is not None:
        raise APIKeyValidationError(
            'Specify expires_at or expires_in_days, not both')
    if expires_in_days is not None:
        if (type(expires_in_days) is not int
                or not 1 <= expires_in_days <= MAX_EXPIRY_DAYS):
            raise APIKeyValidationError(
                f'expires_in_days must be a whole number from 1 to {MAX_EXPIRY_DAYS}')
        return now + expires_in_days * 86400.0
    if expires_at is None:
        return None
    expiry = _coerce_timestamp(
        expires_at, 'expires_at must be a timezone-aware time or epoch seconds')
    if expiry <= now:
        raise APIKeyValidationError('expires_at must be in the future')
    return expiry


def _hash_credential(credential):
    return hashlib.sha256(credential.encode('utf-8')).hexdigest()


def _new_credential():
    key_id = KEY_ID_PREFIX + secrets.token_hex(KEY_ID_BYTES)
    secret = secrets.token_urlsafe(SECRET_BYTES)
    return key_id, API_KEY_PREFIX + key_id + '.' + secret


class TenantAPIKeyStore:
    """Private SQLite-backed tenant-scoped API-key manager."""

    def __init__(self, data_dir, *, now=None):
        self.data_dir = prepare_private_directory(Path(data_dir))
        self.db_path = self.data_dir / 'auth.sqlite3'
        prepare_private_sqlite(self.db_path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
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
                if hasattr(self, '_db') and self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise APIKeyStorageError('API key storage unavailable') from None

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
            raise APIKeyStorageError('API key storage unavailable')

    def _now_epoch(self):
        try:
            return _coerce_timestamp(self._now(), 'API key clock is invalid')
        except APIKeyValidationError:
            raise APIKeyError('API key clock is invalid') from None

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _scopes_text(scopes):
        return json.dumps(list(scopes), separators=(',', ':'))

    @staticmethod
    def _load_scopes(row):
        try:
            scopes = json.loads(row['scopes'])
        except (TypeError, ValueError):
            raise APIKeyStorageError('API key storage unavailable') from None
        if not isinstance(scopes, list):
            raise APIKeyStorageError('API key storage unavailable')
        return scopes

    @staticmethod
    def _public_record(row, now):
        scopes = TenantAPIKeyStore._load_scopes(row)
        if row['revoked_at'] is not None:
            status = 'revoked'
        elif row['expires_at'] is not None and now >= row['expires_at']:
            status = 'expired'
        else:
            status = 'active'
        return {
            'key_id': row['key_id'],
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'scopes': scopes,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'expires_at': row['expires_at'],
            'rotated_at': row['rotated_at'],
            'rotated_by': row['rotated_by'],
            'revoked_at': row['revoked_at'],
            'revoked_by': row['revoked_by'],
            'last_used_at': row['last_used_at'],
            'use_count': int(row['use_count']),
            'status': status,
        }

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
            raise APIKeyStorageError('API key storage unavailable') from None
        if row is None:
            return True
        return row['status'] == 'active'

    def issue_key(self, tenant_id, *, name, scopes, expires_at=None,
                  expires_in_days=None, actor=None):
        """Issue one key; the plaintext ``api_key`` is returned only in this result."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        scopes = _clean_scopes(scopes)
        actor = _clean_optional_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            expiry = _expiry_epoch(expires_at, expires_in_days, now)
            try:
                tenant = self._db.execute(
                    'SELECT id FROM tenants WHERE id=?', (tenant_id,)).fetchone()
            except sqlite3.Error:
                raise APIKeyStorageError('API key storage unavailable') from None
            if tenant is None:
                raise APIKeyError('Tenant not found')
            if not self._tenant_active_locked(tenant_id):
                raise APIKeyError('Tenant is not active')
            scopes_json = self._scopes_text(scopes)
            for _attempt in range(5):
                key_id, credential = _new_credential()
                secret_hash = _hash_credential(credential)
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'INSERT INTO {TABLE_NAME}('
                        'key_id,tenant_id,name,secret_hash,scopes,created_at,'
                        'created_by,expires_at,rotated_at,rotated_by,revoked_at,'
                        'revoked_by,last_used_at,use_count)'
                        ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL,0)',
                        (key_id, tenant_id, name, secret_hash, scopes_json,
                         now, actor, expiry))
                    row = self._db.execute(
                        f'SELECT * FROM {TABLE_NAME} WHERE key_id=? AND tenant_id=?',
                        (key_id, tenant_id)).fetchone()
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise APIKeyStorageError('API key storage unavailable') from None
                return {
                    'api_key': credential,
                    'key': self._public_record(row, now),
                }
            raise APIKeyStorageError('API key storage unavailable')

    def rotate_key(self, tenant_id, key_id, *, scopes=None, expires_at=_UNSET,
                   expires_in_days=None, actor=None):
        """Replace a key's secret, returning the new plaintext credential once."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(key_id, str) or not _KEY_ID_RE.match(key_id):
            raise APIKeyNotFoundError('API key not found')
        new_scopes = None if scopes is None else _clean_scopes(scopes)
        actor = _clean_optional_actor(actor)
        if expires_at is not _UNSET and expires_in_days is not None:
            raise APIKeyValidationError(
                'Specify expires_at or expires_in_days, not both')
        if expires_in_days is not None and (
                type(expires_in_days) is not int
                or not 1 <= expires_in_days <= MAX_EXPIRY_DAYS):
            raise APIKeyValidationError(
                f'expires_in_days must be a whole number from 1 to {MAX_EXPIRY_DAYS}')
        if expires_at is not _UNSET and expires_at is None:
            raise APIKeyValidationError(
                'expires_at must be a timezone-aware time or epoch seconds')
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            expiry_override = None
            expiry_specified = expires_at is not _UNSET or expires_in_days is not None
            if expiry_specified:
                expiry_override = _expiry_epoch(
                    None if expires_at is _UNSET else expires_at,
                    expires_in_days, now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE key_id=? AND tenant_id=?',
                    (key_id, tenant_id)).fetchone()
                if existing is None:
                    self._rollback_quietly()
                    raise APIKeyNotFoundError('API key not found')
                if existing['revoked_at'] is not None:
                    self._rollback_quietly()
                    raise APIKeyStateError('Revoked API key cannot be rotated')
                final_scopes = (new_scopes if new_scopes is not None
                                else tuple(self._load_scopes(existing)))
                final_expiry = (expiry_override if expiry_specified
                                else existing['expires_at'])
                scopes_json = self._scopes_text(final_scopes)
                _new_key_id, credential = _new_credential()
                # Keep the same public key id; only the secret changes.
                credential = (API_KEY_PREFIX + key_id + '.'
                              + credential.split('.', 1)[1])
                secret_hash = _hash_credential(credential)
                try:
                    self._db.execute(
                        f'UPDATE {TABLE_NAME} SET secret_hash=?, scopes=?,'
                        ' expires_at=?, rotated_at=?, rotated_by=?,'
                        ' last_used_at=NULL, use_count=0'
                        ' WHERE key_id=? AND tenant_id=? AND revoked_at IS NULL',
                        (secret_hash, scopes_json, final_expiry, now, actor,
                         key_id, tenant_id))
                    row = self._db.execute(
                        f'SELECT * FROM {TABLE_NAME}'
                        ' WHERE key_id=? AND tenant_id=?',
                        (key_id, tenant_id)).fetchone()
                    self._db.commit()
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise APIKeyStorageError('API key storage unavailable') from None
                return {
                    'api_key': credential,
                    'key': self._public_record(row, now),
                }
            except (APIKeyNotFoundError, APIKeyStateError, APIKeyStorageError):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise APIKeyStorageError('API key storage unavailable') from None

    def revoke_key(self, tenant_id, key_id, *, actor=None):
        """Revoke one own-tenant key idempotently; missing/foreign returns None."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_optional_actor(actor)
        if not isinstance(key_id, str) or not _KEY_ID_RE.match(key_id):
            return None
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE key_id=? AND tenant_id=?',
                    (key_id, tenant_id)).fetchone()
                if existing is None:
                    self._rollback_quietly()
                    return None
                if existing['revoked_at'] is None:
                    self._db.execute(
                        f'UPDATE {TABLE_NAME} SET revoked_at=?, revoked_by=?'
                        ' WHERE key_id=? AND tenant_id=? AND revoked_at IS NULL',
                        (now, actor, key_id, tenant_id))
                    row = self._db.execute(
                        f'SELECT * FROM {TABLE_NAME}'
                        ' WHERE key_id=? AND tenant_id=?',
                        (key_id, tenant_id)).fetchone()
                else:
                    row = existing
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise APIKeyStorageError('API key storage unavailable') from None
            return self._public_record(row, now)

    def get_key(self, tenant_id, key_id):
        """Return own-tenant public key metadata, or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(key_id, str) or not _KEY_ID_RE.match(key_id):
            return None
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE key_id=? AND tenant_id=?',
                    (key_id, tenant_id)).fetchone()
            except sqlite3.Error:
                raise APIKeyStorageError('API key storage unavailable') from None
            return self._public_record(row, now) if row is not None else None

    def list_keys(self, tenant_id):
        """List own-tenant public key metadata ordered by creation/key id."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE tenant_id=?'
                    ' ORDER BY created_at ASC, key_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise APIKeyStorageError('API key storage unavailable') from None
            return [self._public_record(row, now) for row in rows]

    def verify_key(self, api_key, *, required_scope=None):
        """Authenticate an API key, enforce scope, and update last-used state."""
        required_scope = _clean_required_scope(required_scope)
        if (not isinstance(api_key, str) or len(api_key) > MAX_CREDENTIAL_LENGTH
                or not _KEY_CREDENTIAL_RE.match(api_key)):
            raise APIKeyAuthError('Invalid API key')
        key_id = api_key[len(API_KEY_PREFIX):].split('.', 1)[0]
        candidate_hash = _hash_credential(api_key)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE key_id=?', (key_id,)).fetchone()
                if row is None:
                    hmac.compare_digest(_DUMMY_HASH, candidate_hash)
                    self._rollback_quietly()
                    raise APIKeyAuthError('Invalid API key')
                stored_hash = row['secret_hash']
                if not hmac.compare_digest(stored_hash, candidate_hash):
                    self._rollback_quietly()
                    raise APIKeyAuthError('Invalid API key')
                if row['revoked_at'] is not None:
                    self._rollback_quietly()
                    raise APIKeyAuthError('Invalid API key')
                if row['expires_at'] is not None and now >= row['expires_at']:
                    self._rollback_quietly()
                    raise APIKeyAuthError('Invalid API key')
                if not self._tenant_active_locked(row['tenant_id']):
                    self._rollback_quietly()
                    raise APIKeyAuthError('Invalid API key')
                scopes = self._load_scopes(row)
                if required_scope is not None and required_scope not in scopes:
                    self._rollback_quietly()
                    raise APIKeyPermissionError(
                        'API key does not have the required scope')
                self._db.execute(
                    f'UPDATE {TABLE_NAME} SET last_used_at=?, use_count=use_count+1'
                    ' WHERE key_id=? AND tenant_id=?',
                    (now, key_id, row['tenant_id']))
                updated = self._db.execute(
                    f'SELECT * FROM {TABLE_NAME} WHERE key_id=? AND tenant_id=?',
                    (key_id, row['tenant_id'])).fetchone()
                self._db.commit()
            except (APIKeyAuthError, APIKeyPermissionError, APIKeyStorageError):
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise APIKeyStorageError('API key storage unavailable') from None
            return self._public_record(updated, now)


__all__ = [
    'TABLE_NAME',
    'API_KEY_PREFIX',
    'KEY_ID_PREFIX',
    'KEY_ID_BYTES',
    'SECRET_BYTES',
    'MAX_NAME_LENGTH',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_SCOPES_PER_KEY',
    'MAX_EXPIRY_DAYS',
    'MAX_CREDENTIAL_LENGTH',
    'KEY_ID_PATTERN',
    'SECRET_PATTERN',
    'ALLOWED_SCOPES',
    'APIKeyError',
    'APIKeyValidationError',
    'APIKeyAuthError',
    'APIKeyPermissionError',
    'APIKeyNotFoundError',
    'APIKeyStateError',
    'APIKeyStorageError',
    'TenantAPIKeyStore',
]

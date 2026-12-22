"""Tenant- and user-scoped pilot MFA TOTP backend (A445, stdlib only).

Audit of existing authentication code before this module (2026-12-22):
- ``tenant_auth.py`` (``TenantAuthStore``) stores PBKDF2 password hashes,
  SHA-256 session token hashes and a hash-chained ``auth_audit`` table. It has
  no TOTP/MFA enrolment, secret, replay-counter or recovery-code facility.
- ``pilot_credential_rotation.py`` (A301) stores only forced-rotation flags;
  ``pilot_api_keys.py`` (A311) manages hashed API keys; ``pilot_invites.py``
  (A439) manages tenant invites; ``pilot_session_policy.py`` (A317) manages
  session revocation/idle policy. None provides RFC 6238 TOTP enrolment,
  verification with replay protection, or single-use recovery codes.
- No existing file named ``pilot_mfa_totp.py``, TOTP/MFA module or MFA table
  existed. This lane adds ONLY this new standalone backend module and its new
  test file; no existing module, route, CLI, OpenAPI, frontend or other lane's
  file is edited. HTTP/CLI wiring remains for an approved integration lane.

Security/privacy boundary (synthetic/local use only):
- A cryptographically random 20-byte TOTP secret is generated server-side by
  ``secrets`` (or an injected deterministic test generator) and stored ONLY in
  the private SQLite enrolment row (0600 file / 0700 directory via
  ``prepare_private_sqlite``). The base32 secret is returned once by
  ``enrol`` so an authenticator can be provisioned; it is never included in
  public metadata, audit events, logs, error messages or recovery-code rows.
- RFC 6238 TOTP uses stdlib ``hmac``/``hashlib``/``base64`` (HMAC-SHA1,
  6 digits, 30-second steps, 8-byte big-endian counter). Verification accepts
  only the bounded time-step window around the injected clock
  (``window_steps`` default 1, hard maximum 2). A code is accepted at most
  once: successful confirmation/verification atomically advances
  ``last_accepted_counter`` and only strictly higher counters can be
  accepted later, so replay and backward-window reuse fail generically.
- ``confirm_enrolment`` verifies a pending enrolment's first TOTP code, marks
  it active, consumes that code's counter, and returns one set of single-use
  recovery codes exactly once. Only SHA-256 hex digests of recovery codes are
  stored; each consumed digest is marked ``used_at`` once inside
  ``BEGIN IMMEDIATE``. Disabling or re-enrolling invalidates prior recovery
  batches without deleting history.
- Every operation requires a validated ``tenant_id`` and ``user_id`` (or a
  tenant-wide list) and all queries filter by tenant. Same user ids in
  different tenants are independent; foreign/missing records are
  indistinguishable. Audit events are append-only per tenant/user with fixed
  structural detail only; SQLite triggers reject event UPDATE/DELETE and
  enrolment DELETE/immutable-field changes. Recovery-code and audit records
  are retained.
- Errors are fixed secret-free messages with status/code attributes and never
  echo secrets, codes, recovery material, hashes, inputs, ids or paths.
  Deterministic synthetic fixtures only; no network, mail, provider,
  deployment, background thread or external call occurs. **NOT YET READY FOR
  PILOTS** retained.

Public contract (stdlib only):
- Constants: ``ENROLMENTS_TABLE='pilot_mfa_totp'``,
  ``RECOVERY_CODES_TABLE='pilot_mfa_recovery_codes'``,
  ``EVENTS_TABLE='pilot_mfa_events'``,
  ``ENROLMENT_STATUSES=('pending','active','disabled')``,
  ``EVENT_ACTIONS=('enrolment_started','enrolment_confirmed',
  'enrolment_disabled','totp_verified','recovery_code_used')``,
  ``TOTP_ALGORITHM='SHA1'``, ``TOTP_DIGITS=6``,
  ``TOTP_PERIOD_SECONDS=30``, ``TOTP_SECRET_BYTES=20``,
  ``DEFAULT_WINDOW_STEPS=1``, ``MAX_WINDOW_STEPS=2``,
  ``DEFAULT_RECOVERY_CODE_COUNT=10``, ``MAX_RECOVERY_CODE_COUNT=20``,
  ``DEFAULT_MAX_ENROLMENTS_PER_TENANT=5000`` /
  ``HARD_MAX_ENROLMENTS_PER_TENANT=20000``, list bounds, ``REDACTED``,
  ``INVALID_CODE_MESSAGE='Invalid or expired verification code'``.
- ``PilotMFATOTPStore(path, *, now=None, window_steps=1,
  recovery_code_count=10, max_enrolments_per_tenant=5000,
  secret_generator=None, recovery_code_generator=None)`` (aliases
  ``TenantMFATOTPStore``, ``PilotMFATOTPRegistry``) opens private SQLite
  (``:memory:`` supported; context manager; idempotent close; invalid, empty,
  directory or symlink paths rejected before touching database contents;
  closed stores refuse work). ``totp_code(secret, at)`` is a pure helper for
  a validated base32 secret and explicit aware UTC timestamp.
- ``enrol(tenant_id, user_id, *, actor=None, at=None, **extra)`` starts a
  pending enrolment (or re-enrols a disabled one) and returns
  ``{'secret': <base32 once>, 'enrolment': <public metadata>}``. Pending or
  active duplicate enrolment raises conflict; bounded per-tenant limit applies
  to new users; unsupported extra fields are rejected. No secret appears in
  the public record/audit event.
- ``confirm_enrolment(tenant_id, user_id, code, *, actor=None, at=None)``
  accepts only a pending enrolment and a valid bounded-window TOTP code;
  atomically activates it, consumes that counter and returns
  ``{'enrolment': <public active>, 'recovery_codes': [<plaintext codes once>]}``.
  Invalid/missing/mismatched codes roll back without consuming anything.
- ``disable_enrolment(tenant_id, user_id, *, actor=None, at=None)`` disables
  an own-tenant pending/active enrolment once with one ``enrolment_disabled``
  event; repeat is idempotent no-op. Missing/foreign raises generic not-found.
- ``get_enrolment(tenant_id, user_id)`` returns public metadata or ``None``;
  ``list_enrolments(tenant_id, *, status=None, limit=200, offset=0)`` and
  ``status_summary(tenant_id)`` are tenant-scoped and secret-free.
- ``verify_totp(tenant_id, user_id, code, *, at=None, actor=None)`` (aliases
  ``verify_code`` / ``verify``) verifies an active enrolment, accepts only a
  bounded-window code with counter strictly greater than
  ``last_accepted_counter``, atomically advances the counter + revision and
  appends ``totp_verified``; failures raise ``MFATOTPVerificationError`` with
  the fixed generic message and mutate nothing.
- ``verify_recovery_code(tenant_id, user_id, recovery_code, *, at=None,
  actor=None)`` (alias ``consume_recovery_code``) normalizes case/whitespace,
  hashes with SHA-256, atomically marks one unused active-batch code used
  exactly once, appends ``recovery_code_used`` without the code/hash, and
  returns public metadata. Wrong, used, old-batch, other-user/tenant or
  malformed codes fail with the same fixed generic error.
- ``list_events(tenant_id, user_id=None, *, action=None, limit=200,
  offset=0)`` (aliases ``list_history`` / ``list_audit``) returns chronological
  append-only own-tenant events with fixed keys ``event_id``, ``tenant_id``,
  ``user_id``, ``action``, ``actor``, ``at``, ``detail``.
"""
from __future__ import annotations

import base64
import binascii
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

from .tenant_auth import prepare_private_sqlite

ENROLMENTS_TABLE = 'pilot_mfa_totp'
RECOVERY_CODES_TABLE = 'pilot_mfa_recovery_codes'
EVENTS_TABLE = 'pilot_mfa_events'
ENROLMENT_STATUSES = ('pending', 'active', 'disabled')
EVENT_ACTIONS = (
    'enrolment_started',
    'enrolment_confirmed',
    'enrolment_disabled',
    'totp_verified',
    'recovery_code_used',
)
TOTP_ALGORITHM = 'SHA1'
TOTP_DIGITS = 6
TOTP_PERIOD_SECONDS = 30
TOTP_SECRET_BYTES = 20
DEFAULT_WINDOW_STEPS = 1
MAX_WINDOW_STEPS = 2
DEFAULT_RECOVERY_CODE_COUNT = 10
MAX_RECOVERY_CODE_COUNT = 20
RECOVERY_CODE_HASH_ALGORITHM = 'sha256'
DEFAULT_MAX_ENROLMENTS_PER_TENANT = 5000
HARD_MAX_ENROLMENTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_USER_ID_LENGTH = 128
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
INVALID_CODE_MESSAGE = 'Invalid or expired verification code'

_SECRET_RE = re.compile(r'^[A-Z2-7]{16,128}$')
_USER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.@:+-]{0,127}$')
_RECOVERY_CODE_RE = re.compile(r'^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$')
_RECOVERY_INPUT_RE = re.compile(
    r'^[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}$')
_SENSITIVE_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|totp|mfa|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r'|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b'
    r'|\b(?:https?|ftp)://\S+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ENROLMENTS_TABLE} (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','active','disabled')),
    totp_secret TEXT NOT NULL,
    algorithm TEXT NOT NULL CHECK(algorithm='SHA1'),
    digits INTEGER NOT NULL CHECK(digits=6),
    period_seconds INTEGER NOT NULL CHECK(period_seconds=30),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    confirmed_at TEXT,
    confirmed_by TEXT,
    disabled_at TEXT,
    disabled_by TEXT,
    last_accepted_counter INTEGER CHECK(
        last_accepted_counter IS NULL OR last_accepted_counter >= 0),
    recovery_batch_revision INTEGER NOT NULL DEFAULT 0 CHECK(
        recovery_batch_revision >= 0),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_mfa_totp_tenant_created
    ON {ENROLMENTS_TABLE}(tenant_id, created_at DESC, user_id ASC);
CREATE TABLE IF NOT EXISTS {RECOVERY_CODES_TABLE} (
    code_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    batch_revision INTEGER NOT NULL CHECK(batch_revision >= 1),
    code_index INTEGER NOT NULL CHECK(code_index >= 0),
    code_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT,
    UNIQUE(tenant_id, user_id, batch_revision, code_index),
    UNIQUE(tenant_id, user_id, code_hash)
);
CREATE INDEX IF NOT EXISTS idx_pilot_mfa_recovery_tenant_user_batch
    ON {RECOVERY_CODES_TABLE}(tenant_id, user_id, batch_revision);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'enrolment_started','enrolment_confirmed','enrolment_disabled',
        'totp_verified','recovery_code_used')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_mfa_events_tenant_event
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_mfa_events_tenant_user_event
    ON {EVENTS_TABLE}(tenant_id, user_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_totp_no_delete
    BEFORE DELETE ON {ENROLMENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot MFA enrolments are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_totp_immutable
    BEFORE UPDATE ON {ENROLMENTS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.user_id IS NOT OLD.user_id
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.algorithm IS NOT OLD.algorithm
      OR NEW.digits IS NOT OLD.digits
      OR NEW.period_seconds IS NOT OLD.period_seconds
      OR NEW.revision != OLD.revision + 1
      OR (NEW.totp_secret IS NOT OLD.totp_secret
          AND NOT (OLD.status='disabled' AND NEW.status='pending'))
      OR NOT (
          NEW.status IS OLD.status
          OR (OLD.status='pending' AND NEW.status='active')
          OR (OLD.status IN ('pending','active') AND NEW.status='disabled')
          OR (OLD.status='disabled' AND NEW.status='pending')
      )
    BEGIN SELECT RAISE(ABORT, 'pilot MFA enrolment immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_recovery_no_delete
    BEFORE DELETE ON {RECOVERY_CODES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot MFA recovery codes are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_recovery_immutable
    BEFORE UPDATE ON {RECOVERY_CODES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.user_id IS NOT OLD.user_id
      OR NEW.batch_revision IS NOT OLD.batch_revision
      OR NEW.code_index IS NOT OLD.code_index
      OR NEW.code_hash IS NOT OLD.code_hash
      OR NEW.created_at IS NOT OLD.created_at
      OR (OLD.used_at IS NOT NULL AND NEW.used_at IS NOT OLD.used_at)
      OR (OLD.used_at IS NULL AND NEW.used_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot MFA recovery codes are single-use and protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot MFA events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_mfa_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot MFA events are append-only'); END;
"""


class MFATOTPError(ValueError):
    """Fixed, secret-free MFA TOTP error base."""

    status = 400
    code = 'pilot_mfa_totp_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class MFATOTPValidationError(MFATOTPError):
    status = 422
    code = 'pilot_mfa_totp_validation_error'


class MFATOTPConflictError(MFATOTPError):
    status = 409
    code = 'pilot_mfa_totp_conflict'


class MFATOTPNotFoundError(MFATOTPError):
    status = 404
    code = 'pilot_mfa_totp_not_found'


class MFATOTPStateError(MFATOTPError):
    status = 409
    code = 'pilot_mfa_totp_state_error'


class MFATOTPVerificationError(MFATOTPError):
    status = 401
    code = 'pilot_mfa_totp_invalid_code'


class MFATOTPLimitError(MFATOTPError):
    status = 409
    code = 'pilot_mfa_totp_limit_reached'


class MFATOTPStorageError(MFATOTPError):
    status = 503
    code = 'pilot_mfa_totp_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or not _valid_utf8(tenant_id)
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise MFATOTPValidationError('A valid tenant_id is required')
    if _SENSITIVE_TEXT.search(tenant_id):
        raise MFATOTPValidationError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_user_id(user_id):
    if (
        not isinstance(user_id, str)
        or len(user_id) > MAX_USER_ID_LENGTH
        or not _valid_utf8(user_id)
        or _USER_ID_RE.fullmatch(user_id) is None
    ):
        raise MFATOTPValidationError('User id is invalid')
    return user_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise MFATOTPValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise MFATOTPValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise MFATOTPValidationError('actor is invalid')
    if _SENSITIVE_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise MFATOTPValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise MFATOTPValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise MFATOTPValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise MFATOTPValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise MFATOTPValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise MFATOTPValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MFATOTPValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise MFATOTPValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise MFATOTPValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise MFATOTPValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in ENROLMENT_STATUSES:
        raise MFATOTPValidationError(
            'status must be one of: ' + ', '.join(ENROLMENT_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise MFATOTPValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _default_secret():
    return base64.b32encode(
        secrets.token_bytes(TOTP_SECRET_BYTES)).decode('ascii').rstrip('=')


def _default_recovery_code():
    raw = secrets.token_hex(8).upper()
    return '-'.join(raw[index:index + 4] for index in range(0, 16, 4))


def _decode_secret(secret):
    if (
        not isinstance(secret, str)
        or not secret
        or len(secret) > 256
        or _SECRET_RE.fullmatch(secret) is None
    ):
        raise ValueError('invalid secret')
    padded = secret + '=' * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=False)
    if not key:
        raise ValueError('invalid secret')
    return key


def _totp_for_counter(key, counter, digits=TOTP_DIGITS):
    message = int(counter).to_bytes(8, 'big')
    digest = hmac.new(key, message, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = int.from_bytes(digest[offset:offset + 4], 'big') & 0x7FFFFFFF
    return str(truncated % (10 ** digits)).zfill(digits)


def totp_code(secret, at):
    """Return the RFC 6238 SHA-1 6-digit code for a base32 secret and time."""
    try:
        key = _decode_secret(secret)
    except (ValueError, TypeError, binascii.Error, UnicodeError):
        raise MFATOTPValidationError('TOTP secret is invalid') from None
    moment = _coerce_instant(at, 'at')
    counter = int(math.floor(moment.timestamp() / TOTP_PERIOD_SECONDS))
    if counter < 0:
        raise MFATOTPValidationError(
            'at must be after the Unix epoch')
    return _totp_for_counter(key, counter)


def _valid_code_format(code):
    return (
        isinstance(code, str)
        and len(code) == TOTP_DIGITS
        and all('0' <= char <= '9' for char in code)
    )


def _normalize_recovery_code(raw):
    if not isinstance(raw, str) or len(raw) > 64:
        return None
    candidate = raw.strip().upper()
    if _RECOVERY_INPUT_RE.fullmatch(candidate) is None:
        return None
    return candidate


def _hash_recovery_code(code):
    return hashlib.sha256(code.encode('ascii')).hexdigest()


class PilotMFATOTPStore:
    """Private SQLite-backed tenant/user MFA TOTP enrolment store."""

    def __init__(
        self,
        path,
        *,
        now=None,
        window_steps=DEFAULT_WINDOW_STEPS,
        recovery_code_count=DEFAULT_RECOVERY_CODE_COUNT,
        max_enrolments_per_tenant=DEFAULT_MAX_ENROLMENTS_PER_TENANT,
        secret_generator=None,
        recovery_code_generator=None,
    ):
        if now is not None and not callable(now):
            raise MFATOTPValidationError('now must be callable')
        if (
            type(window_steps) is not int
            or not 0 <= window_steps <= MAX_WINDOW_STEPS
        ):
            raise MFATOTPValidationError(
                f'window_steps must be an integer from 0 to {MAX_WINDOW_STEPS}')
        if (
            type(recovery_code_count) is not int
            or not 1 <= recovery_code_count <= MAX_RECOVERY_CODE_COUNT
        ):
            raise MFATOTPValidationError(
                'recovery_code_count must be an integer from 1 to '
                f'{MAX_RECOVERY_CODE_COUNT}')
        if (
            type(max_enrolments_per_tenant) is not int
            or not 1 <= max_enrolments_per_tenant
            <= HARD_MAX_ENROLMENTS_PER_TENANT
        ):
            raise MFATOTPValidationError(
                'max_enrolments_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ENROLMENTS_PER_TENANT}')
        if secret_generator is not None and not callable(secret_generator):
            raise MFATOTPValidationError('secret_generator must be callable')
        if (
            recovery_code_generator is not None
            and not callable(recovery_code_generator)
        ):
            raise MFATOTPValidationError(
                'recovery_code_generator must be callable')
        self._now = time.time if now is None else now
        self.window_steps = window_steps
        self.recovery_code_count = recovery_code_count
        self.max_enrolments_per_tenant = max_enrolments_per_tenant
        self._secret_generator = secret_generator
        self._recovery_code_generator = recovery_code_generator
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (
                    not str(path)
                    or self.path.is_symlink()
                    or self.path.is_dir()
                ):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise MFATOTPStorageError('MFA TOTP storage unavailable') from None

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
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or self._db is None:
            raise MFATOTPStorageError('MFA TOTP storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise MFATOTPValidationError(
                'MFA TOTP clock is invalid') from None
        try:
            return _coerce_instant(raw, 'MFA TOTP clock')
        except MFATOTPValidationError:
            raise MFATOTPValidationError(
                'MFA TOTP clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _fetch_locked(self, tenant_id, user_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ENROLMENTS_TABLE}'
                ' WHERE tenant_id=? AND user_id=?',
                (tenant_id, user_id)).fetchone()
        except sqlite3.Error:
            raise MFATOTPStorageError('MFA TOTP storage unavailable') from None

    def _call_secret_generator(self):
        if self._secret_generator is None:
            candidate = _default_secret()
        else:
            try:
                candidate = self._secret_generator()
            except Exception:
                raise MFATOTPValidationError(
                    'MFA secret generator is invalid') from None
            if (
                not isinstance(candidate, str)
                or _SECRET_RE.fullmatch(candidate) is None
            ):
                raise MFATOTPValidationError(
                    'MFA secret generator is invalid')
        try:
            _decode_secret(candidate)
        except (ValueError, TypeError, binascii.Error, UnicodeError):
            raise MFATOTPValidationError(
                'MFA secret generator is invalid') from None
        return candidate

    def _call_recovery_code_generator(self):
        if self._recovery_code_generator is None:
            return _default_recovery_code()
        try:
            candidate = self._recovery_code_generator()
        except Exception:
            raise MFATOTPValidationError(
                'MFA recovery code generator is invalid') from None
        if (
            not isinstance(candidate, str)
            or _RECOVERY_CODE_RE.fullmatch(candidate) is None
        ):
            raise MFATOTPValidationError(
                'MFA recovery code generator is invalid')
        return candidate

    def _new_recovery_codes_locked(
            self, tenant_id, user_id, revision, at_iso):
        codes = []
        rows = []
        seen = set()
        for index in range(self.recovery_code_count):
            allocated = None
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = self._call_recovery_code_generator()
                if candidate in seen:
                    continue
                digest = _hash_recovery_code(candidate)
                existing = self._db.execute(
                    f'SELECT 1 FROM {RECOVERY_CODES_TABLE}'
                    ' WHERE tenant_id=? AND user_id=? AND code_hash=?',
                    (tenant_id, user_id, digest)).fetchone()
                if existing is not None:
                    continue
                allocated = (candidate, digest)
                break
            if allocated is None:
                raise MFATOTPStorageError('Could not allocate recovery codes')
            candidate, digest = allocated
            seen.add(candidate)
            codes.append(candidate)
            rows.append((index, digest))
        return codes, rows

    def _remaining_recovery_codes(self, row):
        if row['status'] != 'active':
            return 0
        try:
            count_row = self._db.execute(
                f'SELECT COUNT(*) FROM {RECOVERY_CODES_TABLE}'
                ' WHERE tenant_id=? AND user_id=? AND batch_revision=?'
                ' AND used_at IS NULL',
                (row['tenant_id'], row['user_id'],
                 row['recovery_batch_revision'])).fetchone()
        except sqlite3.Error:
            raise MFATOTPStorageError('MFA TOTP storage unavailable') from None
        return int(count_row[0]) if count_row is not None else 0

    def _public(self, row):
        status = row['status']
        return {
            'tenant_id': row['tenant_id'],
            'user_id': row['user_id'],
            'status': status,
            'is_pending': status == 'pending',
            'is_active': status == 'active',
            'is_disabled': status == 'disabled',
            'algorithm': row['algorithm'],
            'digits': int(row['digits']),
            'period_seconds': int(row['period_seconds']),
            'window_steps': self.window_steps,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'confirmed_at': row['confirmed_at'],
            'confirmed_by': row['confirmed_by'],
            'disabled_at': row['disabled_at'],
            'disabled_by': row['disabled_by'],
            'last_accepted_counter': row['last_accepted_counter'],
            'recovery_codes_remaining': self._remaining_recovery_codes(row),
            'revision': int(row['revision']),
            'secret_material_included': False,
            'secret_storage': 'private_sqlite',
            'recovery_code_hash_algorithm': RECOVERY_CODE_HASH_ALGORITHM,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise MFATOTPStorageError(
                'MFA TOTP storage unavailable') from None
        if not isinstance(detail, dict):
            raise MFATOTPStorageError('MFA TOTP storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'user_id': row['user_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(
            self, tenant_id, user_id, action, actor, at_iso, detail):
        try:
            cursor = self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, user_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, user_id, action, actor, at_iso,
                 _canonical_json(detail)))
            return int(cursor.lastrowid)
        except (TypeError, ValueError, sqlite3.Error):
            raise MFATOTPStorageError('MFA TOTP storage unavailable') from None

    @staticmethod
    def _matched_counter(
            key, code, epoch_seconds, last_accepted_counter, window):
        if not _valid_code_format(code):
            return None
        current = int(math.floor(epoch_seconds / TOTP_PERIOD_SECONDS))
        if current < 0:
            return None
        for offset in range(-window, window + 1):
            counter = current + offset
            if counter < 0:
                continue
            if (
                last_accepted_counter is not None
                and counter <= int(last_accepted_counter)
            ):
                continue
            expected = _totp_for_counter(key, counter)
            if hmac.compare_digest(expected, code):
                return counter
        return None

    def enrol(self, tenant_id, user_id, *, actor=None, at=None, **extra):
        """Start a pending enrolment and return the server-generated secret once."""
        if extra:
            raise MFATOTPValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_locked(tenant_id, user_id)
                if existing is not None:
                    if existing['status'] == 'pending':
                        self._rollback_quietly()
                        raise MFATOTPConflictError(
                            'MFA enrolment already pending')
                    if existing['status'] == 'active':
                        self._rollback_quietly()
                        raise MFATOTPConflictError(
                            'MFA enrolment already active')
                    secret = self._call_secret_generator()
                    revision = int(existing['revision']) + 1
                    self._db.execute(
                        f'UPDATE {ENROLMENTS_TABLE} SET status=\'pending\','
                        ' totp_secret=?, confirmed_at=NULL, confirmed_by=NULL,'
                        ' disabled_at=NULL, disabled_by=NULL,'
                        ' last_accepted_counter=NULL,'
                        ' recovery_batch_revision=0, updated_at=?,'
                        ' updated_by=?, revision=?'
                        ' WHERE tenant_id=? AND user_id=? AND status=\'disabled\'',
                        (secret, at_iso, actor, revision, tenant_id, user_id))
                    re_enrolment = True
                else:
                    count_row = self._db.execute(
                        f'SELECT COUNT(*) FROM {ENROLMENTS_TABLE}'
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if (int(count_row[0])
                            >= self.max_enrolments_per_tenant):
                        self._rollback_quietly()
                        raise MFATOTPLimitError(
                            'MFA enrolment limit reached for this tenant')
                    secret = self._call_secret_generator()
                    revision = 1
                    self._db.execute(
                        f'INSERT INTO {ENROLMENTS_TABLE}('
                        'tenant_id,user_id,status,totp_secret,algorithm,'
                        'digits,period_seconds,created_at,created_by,'
                        'updated_at,updated_by,confirmed_at,confirmed_by,'
                        'disabled_at,disabled_by,last_accepted_counter,'
                        'recovery_batch_revision,revision)'
                        ' VALUES(?,?,\'pending\',?,?,?,?,?,?,?,?,'
                        ' NULL,NULL,NULL,NULL,NULL,0,?)',
                        (tenant_id, user_id, secret, TOTP_ALGORITHM,
                         TOTP_DIGITS, TOTP_PERIOD_SECONDS, at_iso, actor,
                         at_iso, actor, revision))
                    re_enrolment = False
                self._append_event_locked(
                    tenant_id, user_id, 'enrolment_started', actor, at_iso, {
                        'revision': revision,
                        'status': 'pending',
                        're_enrolment': re_enrolment,
                    })
                updated = self._fetch_locked(tenant_id, user_id)
                self._db.commit()
            except MFATOTPError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            if updated is None:
                raise MFATOTPStorageError('MFA TOTP storage unavailable')
            return {
                'secret': secret,
                'enrolment': self._public(updated),
            }

    def confirm_enrolment(
            self, tenant_id, user_id, code, *, actor=None, at=None):
        """Confirm a pending enrolment with a TOTP code; return recovery codes once."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                epoch_seconds = moment.timestamp()
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, user_id)
                if row is None or row['status'] != 'pending':
                    self._rollback_quietly()
                    raise MFATOTPStateError('MFA enrolment is not pending')
                try:
                    key = _decode_secret(row['totp_secret'])
                except (ValueError, TypeError, binascii.Error, UnicodeError):
                    raise MFATOTPStorageError(
                        'MFA TOTP storage unavailable') from None
                matched = self._matched_counter(
                    key, code, epoch_seconds,
                    row['last_accepted_counter'], self.window_steps)
                if matched is None:
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                revision = int(row['revision']) + 1
                codes, recovery_rows = self._new_recovery_codes_locked(
                    tenant_id, user_id, revision, at_iso)
                cursor = self._db.execute(
                    f'UPDATE {ENROLMENTS_TABLE} SET status=\'active\','
                    ' confirmed_at=?, confirmed_by=?, updated_at=?,'
                    ' updated_by=?, last_accepted_counter=?,'
                    ' recovery_batch_revision=?, revision=?'
                    ' WHERE tenant_id=? AND user_id=? AND status=\'pending\'',
                    (at_iso, actor, at_iso, actor, matched, revision,
                     revision, tenant_id, user_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise MFATOTPStateError('MFA enrolment is not pending')
                for index, digest in recovery_rows:
                    self._db.execute(
                        f'INSERT INTO {RECOVERY_CODES_TABLE}('
                        'tenant_id,user_id,batch_revision,code_index,'
                        'code_hash,created_at,used_at)'
                        ' VALUES(?,?,?,?,?,?,NULL)',
                        (tenant_id, user_id, revision, index, digest,
                         at_iso))
                self._append_event_locked(
                    tenant_id, user_id, 'enrolment_confirmed', actor, at_iso, {
                        'revision': revision,
                        'recovery_codes_issued': len(codes),
                        'window_steps': self.window_steps,
                    })
                updated = self._fetch_locked(tenant_id, user_id)
                self._db.commit()
            except MFATOTPError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            if updated is None:
                raise MFATOTPStorageError('MFA TOTP storage unavailable')
            return {
                'enrolment': self._public(updated),
                'recovery_codes': codes,
            }

    def disable_enrolment(self, tenant_id, user_id, *, actor=None, at=None):
        """Disable an own-tenant enrolment; repeat is idempotent no-op."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, user_id)
                if row is None:
                    self._rollback_quietly()
                    raise MFATOTPNotFoundError('MFA enrolment not found')
                if row['status'] == 'disabled':
                    self._rollback_quietly()
                    return self._public(row)
                previous_status = row['status']
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {ENROLMENTS_TABLE} SET status=\'disabled\','
                    ' disabled_at=?, disabled_by=?, updated_at=?,'
                    ' updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND user_id=?',
                    (at_iso, actor, at_iso, actor, revision, tenant_id,
                     user_id))
                self._append_event_locked(
                    tenant_id, user_id, 'enrolment_disabled', actor, at_iso, {
                        'revision': revision,
                        'previous_status': previous_status,
                    })
                updated = self._fetch_locked(tenant_id, user_id)
                self._db.commit()
            except MFATOTPError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            if updated is None:
                raise MFATOTPStorageError('MFA TOTP storage unavailable')
            return self._public(updated)

    def verify_totp(self, tenant_id, user_id, code, *, at=None, actor=None):
        """Verify one active TOTP code in the bounded window with replay guard."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                epoch_seconds = moment.timestamp()
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, user_id)
                if row is None or row['status'] != 'active':
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                try:
                    key = _decode_secret(row['totp_secret'])
                except (ValueError, TypeError, binascii.Error, UnicodeError):
                    raise MFATOTPStorageError(
                        'MFA TOTP storage unavailable') from None
                matched = self._matched_counter(
                    key, code, epoch_seconds,
                    row['last_accepted_counter'], self.window_steps)
                if matched is None:
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    f'UPDATE {ENROLMENTS_TABLE} SET last_accepted_counter=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND user_id=? AND status=\'active\''
                    ' AND (last_accepted_counter IS NULL'
                    ' OR last_accepted_counter < ?)',
                    (matched, at_iso, actor, revision, tenant_id, user_id,
                     matched))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                self._append_event_locked(
                    tenant_id, user_id, 'totp_verified', actor, at_iso, {
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, user_id)
                self._db.commit()
            except MFATOTPError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            if updated is None:
                raise MFATOTPStorageError('MFA TOTP storage unavailable')
            return self._public(updated)

    verify_code = verify_totp
    verify = verify_totp

    def verify_recovery_code(
            self, tenant_id, user_id, recovery_code, *, at=None, actor=None):
        """Consume one active-batch recovery code atomically exactly once."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        actor = _clean_actor(actor)
        canonical = _normalize_recovery_code(recovery_code)
        if canonical is None:
            raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
        digest = _hash_recovery_code(canonical)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, user_id)
                if row is None or row['status'] != 'active':
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                code_row = self._db.execute(
                    f'SELECT * FROM {RECOVERY_CODES_TABLE}'
                    ' WHERE tenant_id=? AND user_id=? AND batch_revision=?'
                    ' AND code_hash=? AND used_at IS NULL',
                    (tenant_id, user_id, row['recovery_batch_revision'],
                     digest)).fetchone()
                if code_row is None:
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                cursor = self._db.execute(
                    f'UPDATE {RECOVERY_CODES_TABLE} SET used_at=?'
                    ' WHERE code_id=? AND tenant_id=? AND user_id=?'
                    ' AND used_at IS NULL',
                    (at_iso, code_row['code_id'], tenant_id, user_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise MFATOTPVerificationError(INVALID_CODE_MESSAGE)
                self._append_event_locked(
                    tenant_id, user_id, 'recovery_code_used', actor, at_iso, {
                        'revision': int(row['revision']),
                        'code_index': int(code_row['code_index']),
                    })
                updated = self._fetch_locked(tenant_id, user_id)
                self._db.commit()
            except MFATOTPError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            if updated is None:
                raise MFATOTPStorageError('MFA TOTP storage unavailable')
            return self._public(updated)

    consume_recovery_code = verify_recovery_code

    def get_enrolment(self, tenant_id, user_id):
        """Return own-tenant public enrolment metadata or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, user_id)
            return None if row is None else self._public(row)

    def list_enrolments(
            self, tenant_id, *, status=None, limit=DEFAULT_LIST_LIMIT,
            offset=0):
        """List own-tenant enrolments with bounded pagination."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {ENROLMENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, user_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def status_summary(self, tenant_id):
        """Return deterministic own-tenant enrolment status counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT status, COUNT(*) AS total FROM {ENROLMENTS_TABLE}'
                    ' WHERE tenant_id=? GROUP BY status', (tenant_id,)
                ).fetchall()
            except sqlite3.Error:
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            counts = {name: 0 for name in ENROLMENT_STATUSES}
            for row in rows:
                counts[row['status']] = int(row['total'])
            return {
                'tenant_id': tenant_id,
                'total': sum(counts.values()),
                'pending': counts['pending'],
                'active': counts['active'],
                'disabled': counts['disabled'],
            }

    def list_events(
            self, tenant_id, user_id=None, *, action=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only MFA audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if user_id is not None:
            clauses.append('user_id=?')
            params.append(_clean_user_id(user_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise MFATOTPStorageError(
                    'MFA TOTP storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


TenantMFATOTPStore = PilotMFATOTPStore
PilotMFATOTPRegistry = PilotMFATOTPStore

"""Tenant-scoped pilot invite backend (A439, stdlib only).

Audit of existing auth/invitation code before this module (2026-12-22):
- ``pilot_invitations.py`` (A316) stores tenant invitations inside the
  existing private ``auth.sqlite3`` via ``TenantInvitationStore(data_dir)``.
  It requires an active tenant in ``TenantAuthStore``, supports configurable
  caller expiry (no fixed default TTL), verify/accept/revoke/get/list and
  account creation through an optional auth store, but has no resend action,
  no token rotation/expiry extension, no standalone per-invite append-only
  audit event log and no `pilot.sqlite3` storage path input. This module adds
  ONLY the standalone tenant invite registry requested by the frontend-backend
  link auth gap with fixed 7-day expiry, resend with token rotation, atomic
  exactly-once accept, append-only audit events and private SQLite storage
  compatible with the pilot backup set; A316 is not edited, imported or
  duplicated. No email sending/mail transport exists in either module.
- ``pilot_api_keys.py`` (A311) manages hashed API keys; ``pilot_tenant_
  provisioning.py`` (A296) creates first admins; ``pilot_credential_rotation.py``
  (A301) stores rotation flags; none is a standalone invite lifecycle with
  resend/revoke/accept and invite audit events. No file ``pilot_invites.py``
  existed. No existing files are edited.

Security/privacy boundary: an invite is created by an admin-role caller for
one bounded role label (``admin`` or ``member``). A high-entropy single-use
token is returned **raw exactly once** in the create/resend result for the
caller to deliver through an approved future channel; only its SHA-256 hex
digest is stored. The raw token is never stored, logged, included in public
metadata or included in audit events/errors. Tokens are **never** emailed or
sent by this module (mail transport is a founder gate): public records carry
``email_sent=False`` and ``external_calls=0``. Strict tenant isolation applies
to admin reads/mutations; acceptance resolves tenant/role only from the stored
token-hash record. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``INVITES_TABLE='pilot_invites'``,
  ``EVENTS_TABLE='pilot_invite_events'``, ``INVITE_ID_PREFIX='inv_'``,
  ``INVITE_ID_PATTERN=r'^inv_[0-9a-f]{24}$'``,
  ``TOKEN_PREFIX='ati_'``, ``TOKEN_PATTERN`` for ``ati_<24hex>.<43urlsafe>``,
  ``INVITE_ROLES=('admin','member')``,
  ``INVITE_STATUSES=('active','expired','accepted','revoked')``,
  ``EVENT_ACTIONS=('created','resent','revoked','accepted')``,
  ``INVITE_TOKEN_TTL_DAYS=7``, ``INVITE_TOKEN_TTL_SECONDS=604800``,
  ``TOKEN_HASH_ALGORITHM='sha256'``,
  ``DEFAULT_MAX_INVITES_PER_TENANT=5000`` /
  ``HARD_MAX_INVITES_PER_TENANT=20000``, label/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotInviteRegistry(path, *, now=None, id_generator=None,
  token_generator=None, max_invites_per_tenant=5000)`` (aliases
  ``TenantInviteRegistry``, ``PilotInviteStore``, ``TenantInviteStore``)
  persists tables ``pilot_invites`` and append-only
  ``pilot_invite_events`` in private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:``; context manager; idempotent
  close; invalid/empty/directory/symlink paths rejected before touching
  parents; closed stores refuse work). Pass an isolated test path or the
  existing private ``pilot.sqlite3`` path for coordinated wiring so existing
  backup/restore snapshots include both tables without a new database file.
  Invite ids default ``inv_<24 lowercase hex>``; tokens default
  ``ati_<24 hex>.<43 urlsafe>``; optional ``id_generator(prefix)`` and
  ``token_generator()`` are validated with bounded collision retry.
  Schema has no plaintext-token, email-body, customer, contact, price/cost/
  currency, authority, secret-password or free-text-note columns; only
  ``token_hash`` stores a digest.
- ``hash_invite_token(raw_token)`` validates token syntax and returns its
  SHA-256 hex digest; invalid syntax raises generic
  ``TenantInviteTokenError('Invalid or expired invite')`` without echo.
- ``create_invite(tenant_id, *, role, actor=None, actor_role='admin',
  at=None, invite_id=None, **extra)`` validates clean bounded tenant, role in
  ``INVITE_ROLES``, ``actor_role`` in roles with admin required (403
  ``'Admin role is required'`` otherwise), actor (default ``system``;
  secret/PII-like text stored ``[REDACTED]``), optional explicit valid
  ``invite_id``, injected clock or explicit aware UTC ``at``; rejects extra
  fields fixed ``'Unsupported fields are not accepted'``. Creates one active
  invite with ``expires_at = at + 7 days``, revision 1, bounded per-tenant
  count, duplicate explicit id conflict ``'Invite already exists'``, records
  a ``created`` event (no token/hash) atomically, and returns
  ``{'invite_token': <raw token once>, 'invite': <public metadata>}``.
  Failures write neither invite nor event. No email is sent.
- Computed status at injected clock or explicit aware ``at`` on every read/
  mutation: ``accepted`` if accepted_at set; else ``revoked`` if revoked_at
  set; else ``expired`` if ``instant >= expires_at`` (exact 7-day boundary is
  expired); else ``active``. Public invite keys: ``invite_id``,
  ``tenant_id``, ``role``, ``status``, ``is_active``, ``is_expired``,
  ``is_accepted``, ``is_revoked``, ``expires_at``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``accepted_at``,
  ``accepted_by``, ``revoked_at``, ``revoked_by``, ``resend_count``,
  ``last_resent_at``, ``evaluated_at``, ``revision``,
  ``token_plaintext_stored=False``, ``token_hash_algorithm='sha256'``,
  ``email_sent=False``, ``external_calls=0``. Never includes token or hash.
- ``resend_invite(tenant_id, invite_id, *, actor=None, actor_role='admin',
  at=None)`` (alias ``rotate_invite_token``): admin/own-tenant; missing or
  foreign raises generic ``'Invite not found'``; accepted/revoked raises
  state errors; active or expired pending invite gets a new single-use token
  (old token immediately invalid), new ``expires_at = at + 7 days``,
  resend_count +1, revision +1, last_resent_at/updated metadata and one
  ``resent`` event atomically; returns ``{'invite_token': <new raw once>,
  'invite': <public>}``. No email is sent.
- ``revoke_invite(tenant_id, invite_id, *, actor=None, actor_role='admin',
  at=None)``: admin/own-tenant; accepted refused fixed state error; missing/
  foreign generic not found; pending active/expired marked revoked once with
  actor/timestamp/revision and one ``revoked`` event; repeat is idempotent
  no-op with no event/revision churn.
- ``accept_invite(invite_token, *, actor=None, at=None)``: validates token
  syntax/hash; unknown, malformed, expired, revoked or already accepted all
  raise the same fixed ``TenantInviteTokenError('Invalid or expired invite')``
  with no token echo. Active token atomically consumes exactly once inside
  ``BEGIN IMMEDIATE``: accepted_at/by, updated metadata, revision +1 and one
  ``accepted`` event; returns public invite with stored tenant_id/role (no
  caller override). Concurrent/sequential replay fails generically.
  ``verify_invite(invite_token, *, at=None)`` is read-only and returns public
  metadata only for an active token (same generic failure otherwise), never
  consuming it.
- Reads: ``get_invite(tenant_id, invite_id, *, at=None)`` returns public
  metadata or None for missing/foreign ids. ``list_invites(tenant_id, *,
  status=None, role=None, limit=200, offset=0, at=None)`` returns
  ``{'items','count','evaluated_at'}`` ordered ``created_at DESC, invite_id
  ASC`` with validated computed-status/role filters and strict bounded
  pagination. ``status_summary(tenant_id, *, at=None)`` returns
  ``{'tenant_id','evaluated_at','total','active','expired','accepted',
  'revoked'}``.
- History: ``list_events(tenant_id, invite_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``/
  ``invite_history``) returns chronological own-tenant append-only events
  with fixed keys ``event_id``, ``tenant_id``, ``invite_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural only; no token/hash).
  Records are retained: no delete/update methods exist; SQLite triggers
  reject invite DELETE, immutable/terminal-state updates, illegal revision/
  resend-count/token changes, and event UPDATE/DELETE.
- All validation/authorization/token/notfound/conflict/state/limit/storage/
  clock/generator errors are fixed secret-free messages with status/code
  attributes and never echo raw tokens, hashes, inputs, ids or paths. No
  network, email, buyer/supplier contact, mail transport, provider,
  deployment, background thread or external call occurs; synthetic local
  SQLite fixtures only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

INVITES_TABLE = 'pilot_invites'
EVENTS_TABLE = 'pilot_invite_events'
INVITE_ID_PREFIX = 'inv_'
INVITE_ID_PATTERN = r'^inv_[0-9a-f]{24}$'
TOKEN_PREFIX = 'ati_'
TOKEN_PATTERN = r'^ati_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$'
INVITE_ROLES = ('admin', 'member')
INVITE_STATUSES = ('active', 'expired', 'accepted', 'revoked')
EVENT_ACTIONS = ('created', 'resent', 'revoked', 'accepted')
INVITE_TOKEN_TTL_DAYS = 7
INVITE_TOKEN_TTL_SECONDS = INVITE_TOKEN_TTL_DAYS * 24 * 60 * 60
TOKEN_HASH_ALGORITHM = 'sha256'
DEFAULT_MAX_INVITES_PER_TENANT = 5000
HARD_MAX_INVITES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
INVALID_TOKEN_MESSAGE = 'Invalid or expired invite'
FAILED_ATTEMPT_LIMIT = 20
FAILED_ATTEMPT_WINDOW_SECONDS = 60
FAILED_ATTEMPT_RATE_MESSAGE = 'Too many invite attempts; wait one minute'

_INVITE_ID_RE = re.compile(INVITE_ID_PATTERN)
_TOKEN_RE = re.compile(TOKEN_PATTERN)
_SENSITIVE_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_invites (
    tenant_id TEXT NOT NULL,
    invite_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','member')),
    token_hash TEXT NOT NULL UNIQUE,
    resend_count INTEGER NOT NULL DEFAULT 0 CHECK(resend_count >= 0),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_resent_at TEXT,
    accepted_at TEXT,
    accepted_by TEXT,
    revoked_at TEXT,
    revoked_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, invite_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_invites_tenant_created
    ON pilot_invites(tenant_id, created_at DESC, invite_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_invites_tenant_role
    ON pilot_invites(tenant_id, role);
CREATE TABLE IF NOT EXISTS pilot_invite_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    invite_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(
        action IN ('created','resent','revoked','accepted')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_invite_events_tenant
    ON pilot_invite_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_invites_no_delete
    BEFORE DELETE ON pilot_invites
    BEGIN SELECT RAISE(ABORT, 'pilot invites are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invites_immutable
    BEFORE UPDATE ON pilot_invites
    WHEN OLD.accepted_at IS NOT NULL
      OR OLD.revoked_at IS NOT NULL
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.invite_id IS NOT OLD.invite_id
      OR NEW.role IS NOT OLD.role
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.resend_count < OLD.resend_count
      OR (NEW.resend_count > OLD.resend_count
          AND NEW.resend_count != OLD.resend_count + 1)
      OR (NEW.token_hash IS NOT OLD.token_hash
          AND NEW.resend_count != OLD.resend_count + 1)
      OR (NEW.accepted_at IS NOT NULL AND NEW.revoked_at IS NOT NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot invite immutable fields or terminal states are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invite_events_no_update
    BEFORE UPDATE ON pilot_invite_events
    BEGIN SELECT RAISE(ABORT, 'pilot invite events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invite_events_no_delete
    BEFORE DELETE ON pilot_invite_events
    BEGIN SELECT RAISE(ABORT, 'pilot invite events are append-only'); END;
"""


class TenantInviteError(ValueError):
    """Fixed, secret-free tenant invite error base."""

    status = 400
    code = 'tenant_invite_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class TenantInviteValidationError(TenantInviteError):
    status = 422
    code = 'tenant_invite_validation_error'


class TenantInviteAuthorizationError(TenantInviteError):
    status = 403
    code = 'tenant_invite_admin_required'


class TenantInviteTokenError(TenantInviteError):
    status = 401
    code = 'tenant_invite_invalid_token'


class TenantInviteRateLimitError(TenantInviteError):
    status = 429
    code = 'tenant_invite_rate_limited'


class TenantInviteNotFoundError(TenantInviteError):
    status = 404
    code = 'tenant_invite_not_found'


class TenantInviteConflictError(TenantInviteError):
    status = 409
    code = 'tenant_invite_conflict'


class TenantInviteStateError(TenantInviteError):
    status = 409
    code = 'tenant_invite_state_error'


class TenantInviteLimitError(TenantInviteError):
    status = 409
    code = 'tenant_invite_limit_reached'


class TenantInviteStorageError(TenantInviteError):
    status = 503
    code = 'tenant_invite_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise TenantInviteValidationError('A valid tenant_id is required')
    if _SENSITIVE_TEXT.search(tenant_id):
        raise TenantInviteValidationError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_role(value, label='role'):
    if not isinstance(value, str) or value not in INVITE_ROLES:
        raise TenantInviteValidationError(
            label + ' must be one of: ' + ', '.join(INVITE_ROLES))
    return value


def _require_admin(actor_role):
    actor_role = _clean_role(actor_role, 'actor_role')
    if actor_role != 'admin':
        raise TenantInviteAuthorizationError('Admin role is required')
    return actor_role


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise TenantInviteValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise TenantInviteValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise TenantInviteValidationError('actor is invalid')
    if _SENSITIVE_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_invite_id(value):
    if not isinstance(value, str) or _INVITE_ID_RE.fullmatch(value) is None:
        raise TenantInviteValidationError('invite_id is invalid')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise TenantInviteValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise TenantInviteValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise TenantInviteValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise TenantInviteValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise TenantInviteValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise TenantInviteValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TenantInviteValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise TenantInviteValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise TenantInviteValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise TenantInviteValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in INVITE_STATUSES:
        raise TenantInviteValidationError(
            'status must be one of: ' + ', '.join(INVITE_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise TenantInviteValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _token_digest(raw_token):
    return hashlib.sha256(raw_token.encode('ascii')).hexdigest()


def hash_invite_token(raw_token):
    """Validate token syntax and return its SHA-256 hex digest."""
    if (not isinstance(raw_token, str)
            or len(raw_token) > 256
            or _TOKEN_RE.fullmatch(raw_token) is None):
        raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE)
    try:
        return _token_digest(raw_token)
    except (UnicodeEncodeError, ValueError, TypeError):
        raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE) from None


class PilotInviteRegistry:
    """Private SQLite-backed tenant invite registry + append-only history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 token_generator=None,
                 max_invites_per_tenant=DEFAULT_MAX_INVITES_PER_TENANT):
        if now is not None and not callable(now):
            raise TenantInviteValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise TenantInviteValidationError('id_generator must be callable')
        if token_generator is not None and not callable(token_generator):
            raise TenantInviteValidationError(
                'token_generator must be callable')
        if (type(max_invites_per_tenant) is not int
                or not 1 <= max_invites_per_tenant
                <= HARD_MAX_INVITES_PER_TENANT):
            raise TenantInviteValidationError(
                'max_invites_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_INVITES_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self._token_generator = token_generator
        self.max_invites_per_tenant = max_invites_per_tenant
        self._lock = threading.RLock()
        self._failed_attempts = []
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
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
            raise TenantInviteStorageError(
                'Invite registry storage unavailable') from None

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
            raise TenantInviteStorageError(
                'Invite registry storage unavailable')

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
            raise TenantInviteValidationError(
                'Invite registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Invite registry clock')
        except TenantInviteValidationError:
            raise TenantInviteValidationError(
                'Invite registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _record_failed_attempt_locked(self, moment):
        stamp = moment.timestamp()
        cutoff = stamp - FAILED_ATTEMPT_WINDOW_SECONDS
        self._failed_attempts = [
            value for value in self._failed_attempts if value > cutoff
        ]
        if len(self._failed_attempts) >= FAILED_ATTEMPT_LIMIT:
            raise TenantInviteRateLimitError(FAILED_ATTEMPT_RATE_MESSAGE)
        self._failed_attempts.append(stamp)

    def _new_invite_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = INVITE_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(INVITE_ID_PREFIX)
                except Exception:
                    raise TenantInviteValidationError(
                        'Invite id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _INVITE_ID_RE.fullmatch(candidate) is None):
                    raise TenantInviteValidationError(
                        'Invite id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {INVITES_TABLE}'
                ' WHERE tenant_id=? AND invite_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise TenantInviteStorageError('Could not allocate invite id')

    def _new_token_locked(self):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._token_generator is None:
                candidate = (
                    TOKEN_PREFIX + secrets.token_hex(12) + '.'
                    + secrets.token_urlsafe(32))
            else:
                try:
                    candidate = self._token_generator()
                except Exception:
                    raise TenantInviteValidationError(
                        'Invite token generator is invalid') from None
                if (not isinstance(candidate, str)
                        or len(candidate) > 256
                        or _TOKEN_RE.fullmatch(candidate) is None):
                    raise TenantInviteValidationError(
                        'Invite token generator is invalid')
            try:
                digest = _token_digest(candidate)
            except (UnicodeEncodeError, ValueError, TypeError):
                raise TenantInviteValidationError(
                    'Invite token generator is invalid') from None
            existing = self._db.execute(
                f'SELECT 1 FROM {INVITES_TABLE} WHERE token_hash=?',
                (digest,)).fetchone()
            if existing is None:
                return candidate, digest
        raise TenantInviteStorageError('Could not allocate invite token')

    def _fetch_locked(self, tenant_id, invite_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {INVITES_TABLE}'
                ' WHERE tenant_id=? AND invite_id=?',
                (tenant_id, invite_id)).fetchone()
        except sqlite3.Error:
            raise TenantInviteStorageError(
                'Invite registry storage unavailable') from None

    @staticmethod
    def _public(row, instant_iso):
        if row['accepted_at'] is not None:
            status = 'accepted'
        elif row['revoked_at'] is not None:
            status = 'revoked'
        elif instant_iso >= row['expires_at']:
            status = 'expired'
        else:
            status = 'active'
        return {
            'invite_id': row['invite_id'],
            'tenant_id': row['tenant_id'],
            'role': row['role'],
            'status': status,
            'is_active': status == 'active',
            'is_expired': status == 'expired',
            'is_accepted': status == 'accepted',
            'is_revoked': status == 'revoked',
            'expires_at': row['expires_at'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'accepted_at': row['accepted_at'],
            'accepted_by': row['accepted_by'],
            'revoked_at': row['revoked_at'],
            'revoked_by': row['revoked_by'],
            'resend_count': int(row['resend_count']),
            'last_resent_at': row['last_resent_at'],
            'evaluated_at': instant_iso,
            'revision': int(row['revision']),
            'token_plaintext_stored': False,
            'token_hash_algorithm': TOKEN_HASH_ALGORITHM,
            'email_sent': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise TenantInviteStorageError(
                'Invite registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise TenantInviteStorageError(
                'Invite registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'invite_id': row['invite_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, invite_id, action, actor, at,
                             detail):
        try:
            cursor = self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, invite_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, invite_id, action, actor, at,
                 _canonical_json(detail)))
            return int(cursor.lastrowid)
        except (TypeError, ValueError, sqlite3.Error):
            raise TenantInviteStorageError(
                'Invite registry storage unavailable') from None

    def create_invite(self, tenant_id, *, role, actor=None, actor_role='admin',
                      at=None, invite_id=None, **extra):
        """Create one tenant invite and return its raw token exactly once."""
        if extra:
            raise TenantInviteValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        role = _clean_role(role)
        _require_admin(actor_role)
        actor = _clean_actor(actor)
        explicit_id = (
            None if invite_id is None else _clean_invite_id(invite_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                expires_iso = _iso(moment + timedelta(days=INVITE_TOKEN_TTL_DAYS))
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {INVITES_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_invites_per_tenant:
                    self._rollback_quietly()
                    raise TenantInviteLimitError(
                        'Invite limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {INVITES_TABLE}'
                        ' WHERE tenant_id=? AND invite_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise TenantInviteConflictError('Invite already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_invite_id_locked(tenant_id)
                raw_token, token_hash = self._new_token_locked()
                self._db.execute(
                    f'INSERT INTO {INVITES_TABLE}('
                    'tenant_id, invite_id, role, token_hash, resend_count,'
                    ' created_at, created_by, updated_at, updated_by,'
                    ' expires_at, revision)'
                    ' VALUES(?,?,?,?,0,?,?,?,?,?,1)',
                    (tenant_id, allocated_id, role, token_hash, at_iso, actor,
                     at_iso, actor, expires_iso))
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'role': role,
                        'expires_at': expires_iso,
                        'ttl_days': INVITE_TOKEN_TTL_DAYS,
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except TenantInviteError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            if row is None:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable')
            return {
                'invite_token': raw_token,
                'invite': self._public(row, at_iso),
            }

    def get_invite(self, tenant_id, invite_id, *, at=None):
        """Return one own-tenant invite public record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        invite_id = _clean_invite_id(invite_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            row = self._fetch_locked(tenant_id, invite_id)
            return None if row is None else self._public(row, _iso(moment))

    def list_invites(self, tenant_id, *, status=None, role=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant invites with computed status/role filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if role is not None:
            role = _clean_role(role)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if role is not None:
            clauses.append('role=?')
            params.append(role)
        query = (
            f'SELECT * FROM {INVITES_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, invite_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            items = [self._public(row, instant_iso) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': instant_iso}

    def status_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant invite status counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {INVITES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            counts = {name: 0 for name in INVITE_STATUSES}
            for row in rows:
                counts[self._public(row, instant_iso)['status']] += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'total': len(rows),
                'active': counts['active'],
                'expired': counts['expired'],
                'accepted': counts['accepted'],
                'revoked': counts['revoked'],
            }

    def resend_invite(self, tenant_id, invite_id, *, actor=None,
                      actor_role='admin', at=None):
        """Rotate token/expiry for a pending invite and return raw token once."""
        tenant_id = _clean_tenant_id(tenant_id)
        invite_id = _clean_invite_id(invite_id)
        _require_admin(actor_role)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, invite_id)
                if row is None:
                    self._rollback_quietly()
                    raise TenantInviteNotFoundError('Invite not found')
                if row['accepted_at'] is not None:
                    self._rollback_quietly()
                    raise TenantInviteStateError(
                        'Accepted invite cannot be resent')
                if row['revoked_at'] is not None:
                    self._rollback_quietly()
                    raise TenantInviteStateError(
                        'Revoked invite cannot be resent')
                expires_iso = _iso(
                    moment + timedelta(days=INVITE_TOKEN_TTL_DAYS))
                raw_token, token_hash = self._new_token_locked()
                resend_count = int(row['resend_count']) + 1
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {INVITES_TABLE} SET token_hash=?,'
                    ' resend_count=?, expires_at=?, last_resent_at=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND invite_id=?',
                    (token_hash, resend_count, expires_iso, at_iso, at_iso,
                     actor, revision, tenant_id, invite_id))
                self._append_event_locked(
                    tenant_id, invite_id, 'resent', actor, at_iso, {
                        'resend_count': resend_count,
                        'expires_at': expires_iso,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, invite_id)
                self._db.commit()
            except TenantInviteError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            if updated is None:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable')
            return {
                'invite_token': raw_token,
                'invite': self._public(updated, at_iso),
            }

    rotate_invite_token = resend_invite

    def revoke_invite(self, tenant_id, invite_id, *, actor=None,
                      actor_role='admin', at=None):
        """Revoke one pending own-tenant invite; repeat is idempotent."""
        tenant_id = _clean_tenant_id(tenant_id)
        invite_id = _clean_invite_id(invite_id)
        _require_admin(actor_role)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, invite_id)
                if row is None:
                    self._rollback_quietly()
                    raise TenantInviteNotFoundError('Invite not found')
                if row['accepted_at'] is not None:
                    self._rollback_quietly()
                    raise TenantInviteStateError(
                        'Accepted invite cannot be revoked')
                if row['revoked_at'] is not None:
                    self._rollback_quietly()
                    return self._public(row, at_iso)
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {INVITES_TABLE} SET revoked_at=?, revoked_by=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND invite_id=?',
                    (at_iso, actor, at_iso, actor, revision, tenant_id,
                     invite_id))
                self._append_event_locked(
                    tenant_id, invite_id, 'revoked', actor, at_iso, {
                        'revoked_by': actor,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, invite_id)
                self._db.commit()
            except TenantInviteError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            if updated is None:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable')
            return self._public(updated, at_iso)

    def accept_invite(self, invite_token, *, actor=None, at=None):
        """Atomically consume one active raw invite token exactly once."""
        try:
            token_hash = hash_invite_token(invite_token)
        except TenantInviteTokenError:
            with self._lock:
                self._require_open()
                moment = self._resolve_instant(at)
                self._record_failed_attempt_locked(moment)
            raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE) from None
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                try:
                    row = self._db.execute(
                        f'SELECT * FROM {INVITES_TABLE} WHERE token_hash=?',
                        (token_hash,)).fetchone()
                except sqlite3.Error:
                    raise TenantInviteStorageError(
                        'Invite registry storage unavailable') from None
                if row is None:
                    self._rollback_quietly()
                    self._record_failed_attempt_locked(moment)
                    raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE)
                if (row['accepted_at'] is not None
                        or row['revoked_at'] is not None
                        or at_iso >= row['expires_at']):
                    self._rollback_quietly()
                    raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE)
                tenant_id = row['tenant_id']
                invite_id = row['invite_id']
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {INVITES_TABLE} SET accepted_at=?, accepted_by=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND invite_id=?',
                    (at_iso, actor, at_iso, actor, revision, tenant_id,
                     invite_id))
                self._append_event_locked(
                    tenant_id, invite_id, 'accepted', actor, at_iso, {
                        'role': row['role'],
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, invite_id)
                self._db.commit()
            except TenantInviteError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            if updated is None:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable')
            return self._public(updated, at_iso)

    def verify_invite(self, invite_token, *, at=None):
        """Read-only active-token check; never consumes the invite."""
        try:
            token_hash = hash_invite_token(invite_token)
        except TenantInviteTokenError:
            with self._lock:
                self._require_open()
                moment = self._resolve_instant(at)
                self._record_failed_attempt_locked(moment)
            raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE) from None
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                row = self._db.execute(
                    f'SELECT * FROM {INVITES_TABLE} WHERE token_hash=?',
                    (token_hash,)).fetchone()
            except sqlite3.Error:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            if row is None:
                self._record_failed_attempt_locked(moment)
                raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE)
            if (row['accepted_at'] is not None
                    or row['revoked_at'] is not None
                    or instant_iso >= row['expires_at']):
                raise TenantInviteTokenError(INVALID_TOKEN_MESSAGE)
            return self._public(row, instant_iso)

    def list_events(self, tenant_id, invite_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only invite events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if invite_id is not None:
            clauses.append('invite_id=?')
            params.append(_clean_invite_id(invite_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise TenantInviteStorageError(
                    'Invite registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events
    invite_history = list_events


TenantInviteRegistry = PilotInviteRegistry
PilotInviteStore = PilotInviteRegistry
TenantInviteStore = PilotInviteRegistry

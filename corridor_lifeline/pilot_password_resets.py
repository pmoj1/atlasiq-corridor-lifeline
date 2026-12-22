"""Tenant-scoped pilot password-reset token backend (A444, stdlib only).

Audit of existing auth/invitation code before this module (2026-12-22):
- ``tenant_auth.py`` implements a 6-digit emailed verification/reset code flow:
  ``request_password_reset_code`` requires a configured ``mail_sender`` and
  emails a PBKDF2-hashed 6-digit code with 10-minute TTL, 60-second cooldown,
  5 attempts and 3 issues per 15 minutes per user; ``confirm_password_reset_
  code`` verifies the code and calls ``reset_password``. It has no standalone
  high-entropy raw-once reset token registry with SHA-256 at-rest storage,
  tenant+account-label request rate bounds, explicit request/consume/revoke
  lifecycle, token verification without consumption or append-only reset audit
  events, and it is not edited here.
- ``pilot_invites.py`` (A439) stores high-entropy invite tokens hashed with
  SHA-256, 7-day expiry, resend/revoke/accept lifecycle and invite audit events.
  It has no password-reset token concept, short fixed expiry, per-tenant+
  account-label request rate limiting, invalidate-previous-on-request behavior
  or consume/revoke/request audit actions. Its token-hash/error/trigger
  security patterns are composed here without editing or duplicating it.
- ``pilot_credential_rotation.py``/``pilot_admin.py`` call operator password
  reset through ``TenantAuthStore.reset_password`` and do not issue or redeem
  reset tokens. ``pilot_api_keys.py`` manages API keys, not password resets.
  No ``pilot_password_resets.py`` or standalone reset-token registry existed.
  No existing files are edited.

Security/privacy boundary: a reset request takes only a tenant id and a
bounded caller-supplied opaque account label (no account/user existence
lookup, no email/PII labels, no email sending or mail transport). A
high-entropy single-use token is returned **raw exactly once** in the request
result for the caller to deliver through an approved future channel; only its
SHA-256 hex digest is stored. The raw token is never stored, logged, included
in public metadata, audit events or errors. Consume/verify failures for
malformed, unknown, expired, revoked or already-consumed tokens are all the
same fixed generic error, and request rate limits are per tenant + normalized
account label without checking whether any account exists. Request results are
rate-limited by fixed window/cooldown with no account-existence side channel;
no email is sent (mail transport remains a founder gate). Public records carry
``email_sent=False``, ``account_lookup_performed=False`` and
``external_calls=0``. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``RESETS_TABLE='pilot_password_resets'``,
  ``EVENTS_TABLE='pilot_password_reset_events'``,
  ``RESET_ID_PREFIX='rst_'``, ``RESET_ID_PATTERN=r'^rst_[0-9a-f]{24}$'``,
  ``RESET_TOKEN_PREFIX='atpr_'``, ``RESET_TOKEN_PATTERN`` for
  ``atpr_<24hex>.<43urlsafe>``,
  ``RESET_STATUSES=('active','expired','consumed','revoked')``,
  ``EVENT_ACTIONS=('requested','consumed','revoked')``,
  ``RESET_TOKEN_TTL_SECONDS=900`` (15-minute fixed short expiry),
  ``TOKEN_HASH_ALGORITHM='sha256'``,
  ``RATE_LIMIT_WINDOW_SECONDS=900``,
  ``MAX_REQUESTS_PER_WINDOW=3``, ``REQUEST_COOLDOWN_SECONDS=60``,
  ``DEFAULT_MAX_RESETS_PER_TENANT=5000`` /
  ``HARD_MAX_RESETS_PER_TENANT=20000``, label/list bounds,
  ``INVALID_TOKEN_MESSAGE='Invalid or expired reset token'``,
  ``REDACTED='[REDACTED]'``.
- ``PilotPasswordResetRegistry(path, *, now=None, id_generator=None,
  token_generator=None, max_resets_per_tenant=5000)`` (aliases
  ``PasswordResetRegistry``, ``PilotPasswordResetStore``,
  ``PasswordResetStore``) persists tables ``pilot_password_resets`` and
  append-only ``pilot_password_reset_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Pass an
  isolated test path or the existing private ``pilot.sqlite3`` path for
  coordinated wiring so existing backup/restore sets include both tables
  without a new database file. Reset ids default ``rst_<24 lowercase hex>``;
  tokens default ``atpr_<24 hex>.<43 urlsafe>``; optional deterministic
  ``id_generator(prefix)`` and ``token_generator()`` are validated with
  bounded collision retry. Schema stores only ``token_hash`` (no plaintext
  token, email, password, customer/contact, price/cost/currency or notes
  columns).
- ``hash_reset_token(raw_token)`` validates token syntax and returns its
  SHA-256 hex digest; invalid syntax raises generic
  ``PasswordResetTokenError('Invalid or expired reset token')`` without echo.
- ``request_reset(tenant_id, *, account_label, actor=None, at=None,
  reset_id=None, **extra)`` validates clean bounded tenant, non-empty bounded
  UTF-8/control-free secret/PII/URL-free ``account_label`` (trimmed display;
  NFKC/whitespace/casefold key for rate/grouping), actor (default ``system``;
  secret/PII/URL-like actor redacted), optional valid explicit ``reset_id``,
  injected clock or explicit aware UTC ``at``; rejects extra fields fixed
  ``'Unsupported fields are not accepted'``. No account existence lookup is
  performed and no email is sent. Enforces request rate bounds per
  tenant+normalized account label: at most ``MAX_REQUESTS_PER_WINDOW`` (3)
  requests in the trailing 900-second window (requests at or before the
  window cutoff do not count) and at least ``REQUEST_COOLDOWN_SECONDS`` (60s)
  between requests; violations raise fixed
  ``PasswordResetRateLimitError('Too many reset requests; try again later')``
  with no mutation/token. On success, invalidates/supersedes any previous
  pending (unconsumed/unrevoked) reset tokens for the same tenant+account
  (revoked with audit reason ``superseded``), creates one active reset token
  with ``expires_at = at + 900 seconds``, bounded per-tenant total count and
  duplicate-id conflict ``'Reset request already exists'``, appends a
  ``requested`` event (no token/hash) atomically, and returns
  ``{'reset_token': <raw token once>, 'reset': <public metadata>}``.
- Computed status at injected clock or explicit aware ``at`` on every read/
  mutation: ``consumed`` if consumed_at set; else ``revoked`` if revoked_at
  set; else ``expired`` if ``instant >= expires_at`` (exact 15-minute
  boundary expired); else ``active``. Public reset keys: ``reset_id``,
  ``tenant_id``, ``account_label``, ``status``, ``is_active``, ``is_expired``,
  ``is_consumed``, ``is_revoked``, ``expires_at``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``consumed_at``,
  ``consumed_by``, ``revoked_at``, ``revoked_by``, ``revision``,
  ``evaluated_at``, ``token_plaintext_stored=False``,
  ``token_hash_algorithm='sha256'``, ``email_sent=False``,
  ``account_lookup_performed=False``, ``external_calls=0``. Never includes
  token or hash.
- ``consume_reset(reset_token, *, actor=None, at=None)``: validates raw-token
  syntax/hash; malformed, unknown, expired, revoked or already-consumed tokens
  all raise the same fixed generic
  ``PasswordResetTokenError('Invalid or expired reset token')`` with no token
  echo. An active token is atomically consumed exactly once inside
  ``BEGIN IMMEDIATE`` (accepted/consumed timestamp/by, updated metadata,
  revision +1 and one ``consumed`` event); concurrent/sequential replay fails
  generically. ``verify_reset(reset_token, *, at=None)`` is read-only and
  returns public metadata only for an active token (same generic failure
  otherwise), never consuming it.
- ``revoke_reset(tenant_id, reset_id, *, actor=None, actor_role='admin',
  at=None)``: admin/own-tenant; missing/foreign generic
  ``PasswordResetNotFoundError('Reset request not found')``; consumed refused
  fixed state error; pending active/expired marked revoked once with actor/
  timestamp/revision and one ``revoked`` event; repeat is idempotent no-op
  with no event/revision churn.
- Reads: ``get_reset(tenant_id, reset_id, *, at=None)`` returns public
  metadata or None for missing/foreign ids. ``list_resets(tenant_id, *,
  status=None, account_label=None, limit=200, offset=0, at=None)`` returns
  ``{'items','count','evaluated_at'}`` ordered ``created_at DESC, reset_id
  ASC`` with validated computed-status/normalized account-label filters and
  strict bounded pagination. ``status_summary(tenant_id, *, at=None)`` returns
  ``{'tenant_id','evaluated_at','total','active','expired','consumed',
  'revoked'}``.
- History: ``list_events(tenant_id, reset_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``/
  ``reset_history``) returns chronological own-tenant append-only event rows
  with fixed keys ``event_id``, ``tenant_id``, ``reset_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural reason/revision/expiry only;
  no token/hash). Records are retained: no delete/update methods exist; SQLite
  triggers reject reset DELETE, immutable/terminal-state updates, illegal
  revision/token changes and event UPDATE/DELETE.
- All validation/authorization/token/rate/notfound/conflict/state/limit/
  storage/clock/generator errors are fixed secret-free messages with status/
  code attributes and never echo raw tokens, hashes, account labels, inputs,
  ids or paths. No network, email, buyer/supplier contact, mail transport,
  account existence lookup, provider, deployment, background thread or
  external call occurs; synthetic local SQLite fixtures only.
  **NOT YET READY FOR PILOTS** retained.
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

RESETS_TABLE = 'pilot_password_resets'
EVENTS_TABLE = 'pilot_password_reset_events'
RESET_ID_PREFIX = 'rst_'
RESET_ID_PATTERN = r'^rst_[0-9a-f]{24}$'
RESET_TOKEN_PREFIX = 'atpr_'
RESET_TOKEN_PATTERN = r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$'
RESET_STATUSES = ('active', 'expired', 'consumed', 'revoked')
EVENT_ACTIONS = ('requested', 'consumed', 'revoked')
RESET_TOKEN_TTL_SECONDS = 900
RESET_TOKEN_TTL_MINUTES = 15
TOKEN_HASH_ALGORITHM = 'sha256'
RATE_LIMIT_WINDOW_SECONDS = 900
MAX_REQUESTS_PER_WINDOW = 3
REQUEST_COOLDOWN_SECONDS = 60
DEFAULT_MAX_RESETS_PER_TENANT = 5000
HARD_MAX_RESETS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_ACCOUNT_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
INVALID_TOKEN_MESSAGE = 'Invalid or expired reset token'
FAILED_ATTEMPT_LIMIT = 20
FAILED_ATTEMPT_WINDOW_SECONDS = 60
FAILED_ATTEMPT_RATE_MESSAGE = 'Too many reset attempts; wait one minute'

_RESET_ID_RE = re.compile(RESET_ID_PATTERN)
_TOKEN_RE = re.compile(RESET_TOKEN_PATTERN)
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
    r'atli_inv_|atpr_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r'|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b'
    r'|\b(?:https?|ftp)://\S+'
    r')')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_password_resets (
    tenant_id TEXT NOT NULL,
    reset_id TEXT NOT NULL,
    account_label TEXT NOT NULL,
    account_label_key TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    consumed_by TEXT,
    revoked_at TEXT,
    revoked_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, reset_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_password_resets_tenant_created
    ON pilot_password_resets(tenant_id, created_at DESC, reset_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_password_resets_tenant_account
    ON pilot_password_resets(tenant_id, account_label_key, created_at);
CREATE TABLE IF NOT EXISTS pilot_password_reset_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    reset_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(
        action IN ('requested','consumed','revoked')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_password_reset_events_tenant
    ON pilot_password_reset_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_password_resets_no_delete
    BEFORE DELETE ON pilot_password_resets
    BEGIN SELECT RAISE(ABORT, 'pilot password resets are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_password_resets_immutable
    BEFORE UPDATE ON pilot_password_resets
    WHEN OLD.consumed_at IS NOT NULL
      OR OLD.revoked_at IS NOT NULL
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.reset_id IS NOT OLD.reset_id
      OR NEW.account_label IS NOT OLD.account_label
      OR NEW.account_label_key IS NOT OLD.account_label_key
      OR NEW.token_hash IS NOT OLD.token_hash
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.expires_at IS NOT OLD.expires_at
      OR NEW.revision != OLD.revision + 1
      OR (NEW.consumed_at IS NOT NULL AND NEW.revoked_at IS NOT NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot password reset immutable fields or terminal states are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_password_reset_events_no_update
    BEFORE UPDATE ON pilot_password_reset_events
    BEGIN SELECT RAISE(ABORT, 'pilot password reset events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_password_reset_events_no_delete
    BEFORE DELETE ON pilot_password_reset_events
    BEGIN SELECT RAISE(ABORT, 'pilot password reset events are append-only'); END;
"""


class PasswordResetError(ValueError):
    """Fixed, secret-free password reset error base."""

    status = 400
    code = 'password_reset_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PasswordResetValidationError(PasswordResetError):
    status = 422
    code = 'password_reset_validation_error'


class PasswordResetAuthorizationError(PasswordResetError):
    status = 403
    code = 'password_reset_admin_required'


class PasswordResetRateLimitError(PasswordResetError):
    status = 429
    code = 'password_reset_rate_limited'


class PasswordResetTokenError(PasswordResetError):
    status = 401
    code = 'password_reset_invalid_token'


class PasswordResetNotFoundError(PasswordResetError):
    status = 404
    code = 'password_reset_not_found'


class PasswordResetConflictError(PasswordResetError):
    status = 409
    code = 'password_reset_conflict'


class PasswordResetStateError(PasswordResetError):
    status = 409
    code = 'password_reset_state_error'


class PasswordResetLimitError(PasswordResetError):
    status = 409
    code = 'password_reset_limit_reached'


class PasswordResetStorageError(PasswordResetError):
    status = 503
    code = 'password_reset_storage_unavailable'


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
        raise PasswordResetValidationError('A valid tenant_id is required')
    if _SENSITIVE_TEXT.search(tenant_id):
        raise PasswordResetValidationError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_account_label(value):
    if not isinstance(value, str):
        raise PasswordResetValidationError('account_label is required')
    if not _valid_utf8(value) or _has_control(value):
        raise PasswordResetValidationError('account_label is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise PasswordResetValidationError('account_label is required')
    if _SENSITIVE_TEXT.search(cleaned):
        raise PasswordResetValidationError(
            'account_label must not contain secret or personal data')
    if len(cleaned) > MAX_ACCOUNT_LABEL_CHARS:
        raise PasswordResetValidationError(
            f'account_label must be at most {MAX_ACCOUNT_LABEL_CHARS} characters')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_ACCOUNT_LABEL_CHARS:
        raise PasswordResetValidationError('account_label is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise PasswordResetValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise PasswordResetValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise PasswordResetValidationError('actor is invalid')
    if _SENSITIVE_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reset_id(value):
    if not isinstance(value, str) or _RESET_ID_RE.fullmatch(value) is None:
        raise PasswordResetValidationError('reset_id is invalid')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise PasswordResetValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise PasswordResetValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise PasswordResetValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise PasswordResetValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise PasswordResetValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise PasswordResetValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PasswordResetValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PasswordResetValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise PasswordResetValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise PasswordResetValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in RESET_STATUSES:
        raise PasswordResetValidationError(
            'status must be one of: ' + ', '.join(RESET_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise PasswordResetValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_role(value):
    if not isinstance(value, str) or value not in ('admin', 'member'):
        raise PasswordResetValidationError(
            'actor_role must be one of: admin, member')
    return value


def _require_admin(actor_role):
    actor_role = _clean_role(actor_role)
    if actor_role != 'admin':
        raise PasswordResetAuthorizationError('Admin role is required')
    return actor_role


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _token_digest(raw_token):
    return hashlib.sha256(raw_token.encode('ascii')).hexdigest()


def hash_reset_token(raw_token):
    """Validate token syntax and return its SHA-256 hex digest."""
    if (not isinstance(raw_token, str)
            or len(raw_token) > 256
            or _TOKEN_RE.fullmatch(raw_token) is None):
        raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE)
    try:
        return _token_digest(raw_token)
    except (UnicodeEncodeError, ValueError, TypeError):
        raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE) from None


class PilotPasswordResetRegistry:
    """Private SQLite-backed tenant password-reset token registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 token_generator=None,
                 max_resets_per_tenant=DEFAULT_MAX_RESETS_PER_TENANT):
        if now is not None and not callable(now):
            raise PasswordResetValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise PasswordResetValidationError('id_generator must be callable')
        if token_generator is not None and not callable(token_generator):
            raise PasswordResetValidationError(
                'token_generator must be callable')
        if (type(max_resets_per_tenant) is not int
                or not 1 <= max_resets_per_tenant
                <= HARD_MAX_RESETS_PER_TENANT):
            raise PasswordResetValidationError(
                'max_resets_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RESETS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self._token_generator = token_generator
        self.max_resets_per_tenant = max_resets_per_tenant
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
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable') from None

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
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable')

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
            raise PasswordResetValidationError(
                'Password reset registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Password reset registry clock')
        except PasswordResetValidationError:
            raise PasswordResetValidationError(
                'Password reset registry clock is invalid') from None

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
            raise PasswordResetRateLimitError(FAILED_ATTEMPT_RATE_MESSAGE)
        self._failed_attempts.append(stamp)

    def _new_reset_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = RESET_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(RESET_ID_PREFIX)
                except Exception:
                    raise PasswordResetValidationError(
                        'Password reset id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _RESET_ID_RE.fullmatch(candidate) is None):
                    raise PasswordResetValidationError(
                        'Password reset id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {RESETS_TABLE}'
                ' WHERE tenant_id=? AND reset_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise PasswordResetStorageError('Could not allocate reset id')

    def _new_token_locked(self):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._token_generator is None:
                candidate = (
                    RESET_TOKEN_PREFIX + secrets.token_hex(12) + '.'
                    + secrets.token_urlsafe(32))
            else:
                try:
                    candidate = self._token_generator()
                except Exception:
                    raise PasswordResetValidationError(
                        'Password reset token generator is invalid') from None
                if (not isinstance(candidate, str)
                        or len(candidate) > 256
                        or _TOKEN_RE.fullmatch(candidate) is None):
                    raise PasswordResetValidationError(
                        'Password reset token generator is invalid')
            try:
                digest = _token_digest(candidate)
            except (UnicodeEncodeError, ValueError, TypeError):
                raise PasswordResetValidationError(
                    'Password reset token generator is invalid') from None
            existing = self._db.execute(
                f'SELECT 1 FROM {RESETS_TABLE} WHERE token_hash=?',
                (digest,)).fetchone()
            if existing is None:
                return candidate, digest
        raise PasswordResetStorageError('Could not allocate reset token')

    def _fetch_locked(self, tenant_id, reset_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {RESETS_TABLE}'
                ' WHERE tenant_id=? AND reset_id=?',
                (tenant_id, reset_id)).fetchone()
        except sqlite3.Error:
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable') from None

    @staticmethod
    def _public(row, instant_iso):
        if row['consumed_at'] is not None:
            status = 'consumed'
        elif row['revoked_at'] is not None:
            status = 'revoked'
        elif instant_iso >= row['expires_at']:
            status = 'expired'
        else:
            status = 'active'
        return {
            'reset_id': row['reset_id'],
            'tenant_id': row['tenant_id'],
            'account_label': row['account_label'],
            'status': status,
            'is_active': status == 'active',
            'is_expired': status == 'expired',
            'is_consumed': status == 'consumed',
            'is_revoked': status == 'revoked',
            'expires_at': row['expires_at'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'consumed_at': row['consumed_at'],
            'consumed_by': row['consumed_by'],
            'revoked_at': row['revoked_at'],
            'revoked_by': row['revoked_by'],
            'revision': int(row['revision']),
            'evaluated_at': instant_iso,
            'token_plaintext_stored': False,
            'token_hash_algorithm': TOKEN_HASH_ALGORITHM,
            'email_sent': False,
            'account_lookup_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'reset_id': row['reset_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, reset_id, action, actor, at,
                             detail):
        try:
            cursor = self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, reset_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, reset_id, action, actor, at,
                 _canonical_json(detail)))
            return int(cursor.lastrowid)
        except (TypeError, ValueError, sqlite3.Error):
            raise PasswordResetStorageError(
                'Password reset registry storage unavailable') from None

    def request_reset(self, tenant_id, *, account_label, actor=None, at=None,
                      reset_id=None, **extra):
        """Request one reset token; returns raw token exactly once."""
        if extra:
            raise PasswordResetValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        account_display, account_key = _clean_account_label(account_label)
        actor = _clean_actor(actor)
        explicit_id = (
            None if reset_id is None else _clean_reset_id(reset_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                window_cutoff = _iso(
                    moment - timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS))
                self._db.execute('BEGIN IMMEDIATE')
                total_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {RESETS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(total_row[0]) >= self.max_resets_per_tenant:
                    self._rollback_quietly()
                    raise PasswordResetLimitError(
                        'Password reset request limit reached for this tenant')
                recent_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {RESETS_TABLE}'
                    ' WHERE tenant_id=? AND account_label_key=?'
                    ' AND created_at>?',
                    (tenant_id, account_key, window_cutoff)).fetchone()
                last_row = self._db.execute(
                    f'SELECT created_at FROM {RESETS_TABLE}'
                    ' WHERE tenant_id=? AND account_label_key=?'
                    ' ORDER BY created_at DESC, reset_id DESC LIMIT 1',
                    (tenant_id, account_key)).fetchone()
                if int(recent_row[0]) >= MAX_REQUESTS_PER_WINDOW:
                    self._rollback_quietly()
                    raise PasswordResetRateLimitError(
                        'Too many reset requests; try again later')
                if last_row is not None:
                    try:
                        last_created = datetime.fromisoformat(
                            last_row['created_at'])
                    except (TypeError, ValueError):
                        raise PasswordResetStorageError(
                            'Password reset registry storage unavailable') from None
                    if moment < last_created + timedelta(
                            seconds=REQUEST_COOLDOWN_SECONDS):
                        self._rollback_quietly()
                        raise PasswordResetRateLimitError(
                            'Too many reset requests; try again later')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {RESETS_TABLE}'
                        ' WHERE tenant_id=? AND reset_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise PasswordResetConflictError(
                            'Reset request already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_reset_id_locked(tenant_id)
                pending = self._db.execute(
                    f'SELECT * FROM {RESETS_TABLE}'
                    ' WHERE tenant_id=? AND account_label_key=?'
                    ' AND consumed_at IS NULL AND revoked_at IS NULL'
                    ' ORDER BY created_at ASC, reset_id ASC',
                    (tenant_id, account_key)).fetchall()
                for old in pending:
                    old_revision = int(old['revision']) + 1
                    self._db.execute(
                        f'UPDATE {RESETS_TABLE} SET revoked_at=?,'
                        ' revoked_by=?, updated_at=?, updated_by=?,'
                        ' revision=? WHERE tenant_id=? AND reset_id=?',
                        (at_iso, actor, at_iso, actor, old_revision,
                         tenant_id, old['reset_id']))
                    self._append_event_locked(
                        tenant_id, old['reset_id'], 'revoked', actor, at_iso, {
                            'reason': 'superseded',
                            'revision': old_revision,
                        })
                raw_token, token_hash = self._new_token_locked()
                expires_iso = _iso(moment + timedelta(
                    seconds=RESET_TOKEN_TTL_SECONDS))
                self._db.execute(
                    f'INSERT INTO {RESETS_TABLE}('
                    'tenant_id, reset_id, account_label, account_label_key,'
                    ' token_hash, created_at, created_by, updated_at,'
                    ' updated_by, expires_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,1)',
                    (tenant_id, allocated_id, account_display, account_key,
                     token_hash, at_iso, actor, at_iso, actor, expires_iso))
                self._append_event_locked(
                    tenant_id, allocated_id, 'requested', actor, at_iso, {
                        'expires_at': expires_iso,
                        'ttl_seconds': RESET_TOKEN_TTL_SECONDS,
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except PasswordResetError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            if row is None:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable')
            return {
                'reset_token': raw_token,
                'reset': self._public(row, at_iso),
            }

    def consume_reset(self, reset_token, *, actor=None, at=None):
        """Atomically consume one active raw reset token exactly once."""
        try:
            token_hash = hash_reset_token(reset_token)
        except PasswordResetTokenError:
            with self._lock:
                self._require_open()
                moment = self._resolve_instant(at)
                self._record_failed_attempt_locked(moment)
            raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE) from None
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                try:
                    row = self._db.execute(
                        f'SELECT * FROM {RESETS_TABLE} WHERE token_hash=?',
                        (token_hash,)).fetchone()
                except sqlite3.Error:
                    raise PasswordResetStorageError(
                        'Password reset registry storage unavailable') from None
                if row is None:
                    self._rollback_quietly()
                    self._record_failed_attempt_locked(moment)
                    raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE)
                if (row['consumed_at'] is not None
                        or row['revoked_at'] is not None
                        or at_iso >= row['expires_at']):
                    self._rollback_quietly()
                    raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE)
                tenant_id = row['tenant_id']
                reset_id = row['reset_id']
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {RESETS_TABLE} SET consumed_at=?, consumed_by=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND reset_id=?',
                    (at_iso, actor, at_iso, actor, revision, tenant_id,
                     reset_id))
                self._append_event_locked(
                    tenant_id, reset_id, 'consumed', actor, at_iso, {
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, reset_id)
                self._db.commit()
            except PasswordResetError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            if updated is None:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable')
            return self._public(updated, at_iso)

    def verify_reset(self, reset_token, *, at=None):
        """Read-only active-token check; never consumes the reset token."""
        try:
            token_hash = hash_reset_token(reset_token)
        except PasswordResetTokenError:
            with self._lock:
                self._require_open()
                moment = self._resolve_instant(at)
                self._record_failed_attempt_locked(moment)
            raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE) from None
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                row = self._db.execute(
                    f'SELECT * FROM {RESETS_TABLE} WHERE token_hash=?',
                    (token_hash,)).fetchone()
            except sqlite3.Error:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            if row is None:
                self._record_failed_attempt_locked(moment)
                raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE)
            if (row['consumed_at'] is not None
                    or row['revoked_at'] is not None
                    or instant_iso >= row['expires_at']):
                raise PasswordResetTokenError(INVALID_TOKEN_MESSAGE)
            return self._public(row, instant_iso)

    def revoke_reset(self, tenant_id, reset_id, *, actor=None,
                     actor_role='admin', at=None):
        """Revoke one pending own-tenant reset request; repeat idempotent."""
        tenant_id = _clean_tenant_id(tenant_id)
        reset_id = _clean_reset_id(reset_id)
        _require_admin(actor_role)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, reset_id)
                if row is None:
                    self._rollback_quietly()
                    raise PasswordResetNotFoundError(
                        'Reset request not found')
                if row['consumed_at'] is not None:
                    self._rollback_quietly()
                    raise PasswordResetStateError(
                        'Consumed reset cannot be revoked')
                if row['revoked_at'] is not None:
                    self._rollback_quietly()
                    return self._public(row, at_iso)
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {RESETS_TABLE} SET revoked_at=?, revoked_by=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND reset_id=?',
                    (at_iso, actor, at_iso, actor, revision, tenant_id,
                     reset_id))
                self._append_event_locked(
                    tenant_id, reset_id, 'revoked', actor, at_iso, {
                        'reason': 'manual',
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, reset_id)
                self._db.commit()
            except PasswordResetError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            if updated is None:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable')
            return self._public(updated, at_iso)

    def get_reset(self, tenant_id, reset_id, *, at=None):
        """Return one own-tenant reset public record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        reset_id = _clean_reset_id(reset_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            row = self._fetch_locked(tenant_id, reset_id)
            return None if row is None else self._public(row, _iso(moment))

    def list_resets(self, tenant_id, *, status=None, account_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant reset requests with computed status/account filter."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        account_key = None
        if account_label is not None:
            _display, account_key = _clean_account_label(account_label)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if account_key is not None:
            clauses.append('account_label_key=?')
            params.append(account_key)
        query = (
            f'SELECT * FROM {RESETS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, reset_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            items = [self._public(row, instant_iso) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': instant_iso}

    def status_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant reset status counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {RESETS_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            counts = {name: 0 for name in RESET_STATUSES}
            for row in rows:
                counts[self._public(row, instant_iso)['status']] += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'total': len(rows),
                'active': counts['active'],
                'expired': counts['expired'],
                'consumed': counts['consumed'],
                'revoked': counts['revoked'],
            }

    def list_events(self, tenant_id, reset_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only reset audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if reset_id is not None:
            clauses.append('reset_id=?')
            params.append(_clean_reset_id(reset_id))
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
                raise PasswordResetStorageError(
                    'Password reset registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events
    reset_history = list_events


PasswordResetRegistry = PilotPasswordResetRegistry
PilotPasswordResetStore = PilotPasswordResetRegistry
PasswordResetStore = PilotPasswordResetRegistry

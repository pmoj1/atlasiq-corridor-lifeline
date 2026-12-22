"""Tenant+user-scoped pilot device session registry backend (A453, stdlib only).

Audit of existing code before adding this module (2026-12-22):
- ``tenant_auth.py`` stores auth sessions in ``auth.sqlite3`` with a fixed
  12-hour absolute expiry, SHA-256 token hash, revoked flag and reset/lockout
  helpers; no device label, last-seen touch, idle timeout or append-only
  device-session audit registry.
- ``pilot_session_policy.py`` implements tenant session policy, absolute/idle
  expiry, caps, revocation lists and token-hash revocation for live auth
  sessions; it is not a device-session registry with device labels,
  register/list/revoke/revoke-all lifecycle and append-only session audit
  events. Its token-hash, clock boundary, non-decreasing last-seen and
  private-SQLite patterns are composed here without importing/editing it.
- ``pilot_api_keys.py``, ``pilot_password_resets.py``, ``pilot_invites.py``
  and ``pilot_credential_rotation.py`` cover API keys, reset codes/tokens,
  invitations and password rotation, not device sessions. No
  ``pilot_device_sessions.py`` capability existed; paths were free on
  ``origin/main``. No existing module/file is edited.

Honesty/privacy boundary (caller-supplied synthetic labels only; no real
device, IP address, geolocation, fingerprint, user-agent, customer, contact,
licence, price or secret claims): ``device_label`` is optional bounded
caller-supplied opaque demo text (e.g. "Synthetic Tablet A"). No IP address,
geolocation, MAC/IMEI/serial/hardware fingerprint, user-agent, customer,
email, phone, address, price/cost/currency or free-text note columns exist.
Public records carry ``record_source='caller_supplied_synthetic'``,
``session_id_stored_hashed_only=True``, ``raw_session_id_stored=False``,
``ip_or_geolocation_collected=False``,
``real_device_identity_claimed=False``, ``external_calls=0`` and a fixed
synthetic label-only notice. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``SESSIONS_TABLE='pilot_device_sessions'``,
  ``EVENTS_TABLE='pilot_device_session_events'``,
  ``SESSION_ID_PREFIX='dss_'``,
  ``SESSION_ID_PATTERN=r'^dss_[A-Za-z0-9_-]{43}$'``,
  ``SESSION_REF_PREFIX='dsr_'``,
  ``SESSION_REF_PATTERN=r'^dsr_[0-9a-f]{24}$'``,
  ``SESSION_STATUSES=('active','idle_timeout','expired','revoked')``,
  ``EVENT_ACTIONS=('registered','last_seen_updated','revoked')``,
  ``DEFAULT_ABSOLUTE_TTL_SECONDS=12*3600.0``,
  ``DEFAULT_IDLE_TIMEOUT_SECONDS=30*60.0``, ``TOKEN_HASH_ALGORITHM='sha256'``,
  bounds and ``REDACTED='[REDACTED]'``.
- ``PilotDeviceSessionRegistry(path, *, absolute_ttl_seconds=43200,
  idle_timeout_seconds=1800, now=None)`` (aliases ``PilotDeviceSessionStore``,
  ``DeviceSessionRegistry``, ``DeviceSessionStore``) persists own-tenant/user
  device sessions and append-only audit events in private SQLite tables
  ``pilot_device_sessions`` and ``pilot_device_session_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 parent; ``:memory:``; context
  manager; idempotent close; invalid/empty/directory/symlink paths rejected
  before touching parents; closed stores refuse work). Existing private
  ``pilot.sqlite3`` may be passed by future wiring so backup snapshots cover
  both tables without another DB file.
- ``register_session(tenant_id, user_id, *, device_label=None, session_id=None,
  actor=None, at=None, **extra)`` validates clean bounded tenant/user ids,
  optional UTF-8/control/secret/PII/URL-free device label (trimmed display max
  160; NFKC/whitespace/casefold key for filtering; ``None`` means unlabeled),
  bounded actor (default ``system``; sensitive actor redacted), injected clock
  or explicit aware UTC ``at``, rejects unsupported extra fields (including
  IP/geolocation/device fingerprint/customer/contact/price/licence/secret
  names) with fixed ``'Unsupported fields are not accepted'``, validates an
  optional explicit raw ``session_id`` matching the opaque URL-safe pattern or
  generates a fresh 256-bit opaque ``dss_<43 URL-safe>`` id. Only its SHA-256
  hex digest is stored (``session_hash`` primary key); the raw id is returned
  exactly once as ``{'session_id': raw, 'session': public_record}`` and is
  never stored, logged, in events or in public/list records/errors. Duplicate
  explicit id raises fixed ``DeviceSessionConflictError('Device session
  already exists')`` with no mutation/event. Creates active revision-1 record
  with ``expires_at = at + absolute_ttl_seconds`` and ``last_seen_at = at``,
  plus one ``registered`` event atomically; failures write neither.
- Computed status at one resolved instant: revoked if ``revoked_at`` set; else
  expired if ``instant >= expires_at``; else idle_timeout if ``instant -
  last_seen_at >= idle_timeout_seconds``; else active. Exact boundaries
  expired/idle; revoked takes precedence. Public record keys: ``session_ref``
  (``dsr_<24hex>`` derived from hash, safe non-credential reference),
  ``tenant_id``, ``user_id``, ``device_label``, ``created_at``, ``created_by``,
  ``last_seen_at``, ``expires_at``, ``idle_timeout_seconds``,
  ``idle_expires_at``, ``status``, ``is_active``, ``is_idle_timeout``,
  ``is_expired``, ``is_revoked``, ``revoked_at``, ``revoke_reason``,
  ``revoked_by``, ``revision``, ``evaluated_at``, ``record_source``,
  ``session_id_stored_hashed_only``, ``raw_session_id_stored``,
  ``session_id_hash_algorithm``, ``ip_or_geolocation_collected``,
  ``real_device_identity_claimed``, ``external_calls``, ``notice``. Never
  includes raw session id or stored hash.
- ``validate_session(session_id, *, tenant_id=None, user_id=None, touch=True,
  at=None)`` hashes the raw opaque id, returns ``{'allowed','status',
  'session'}``; malformed/unknown/foreign/wrong-user ids all return generic
  unknown without echo; non-active status returns allowed false and public
  record; active with ``touch=True`` and later instant atomically advances
  ``last_seen_at``/revision and appends one ``last_seen_updated`` event,
  while an earlier/equal instant never moves ``last_seen_at`` backward (no
  update/event). ``touch_session(...)`` wrapper raises fixed state error when
  not active. ``get_session(tenant_id, session_ref_or_id, *, user_id=None,
  at=None)`` returns own-tenant public record or None (foreign/missing alike).
- ``revoke_session(tenant_id, session_ref_or_id, *, user_id=None,
  reason='manual', actor=None, at=None)`` revokes own-tenant active/expired/
  idle unrevoked record once (sets revoked metadata, revision +1, appends one
  ``revoked`` event); already-revoked replay is idempotent with no extra event;
  missing/foreign/wrong-user returns None without leaking existence.
  ``revoke_all_sessions(tenant_id, user_id=None, *, reason='revoke_all',
  actor=None, at=None)`` (alias ``revoke_all``) revokes every unrevoked row
  for the tenant (and optional user), appends one ``revoked`` event per row
  with bulk marker, and returns ``{'tenant_id','user_id','revoked_count',
  'session_refs','evaluated_at'}``. SQLite triggers reject DELETE and all
  updates except allowed non-decreasing last_seen/once-only revocation
  transitions preserving identity/labels/created/expiry fields and exact
  revision +1; event triggers reject UPDATE/DELETE.
- ``list_sessions(tenant_id, *, user_id=None, status=None, device_label=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','total',
  'evaluated_at'}`` with validated computed-status/normalized-device-label
  filters, deterministic order ``created_at DESC, session_hash ASC`` and
  strict pagination bounds. ``list_events(tenant_id, *, session_ref=None,
  user_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant
  append-only events with fixed keys ``event_id``, ``tenant_id``,
  ``session_ref``, ``user_id``, ``action``, ``actor``, ``at``, ``detail``.
  Strict tenant/user isolation, fixed secret-free errors, no network, email,
  SMS, telemetry, provider, wall-clock write, thread or external call.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import unicodedata

from .tenant_auth import prepare_private_sqlite

SESSIONS_TABLE = 'pilot_device_sessions'
EVENTS_TABLE = 'pilot_device_session_events'
SESSION_ID_PREFIX = 'dss_'
SESSION_ID_PATTERN = r'^dss_[A-Za-z0-9_-]{43}$'
SESSION_REF_PREFIX = 'dsr_'
SESSION_REF_PATTERN = r'^dsr_[0-9a-f]{24}$'
SESSION_STATUSES = ('active', 'idle_timeout', 'expired', 'revoked')
EVENT_ACTIONS = ('registered', 'last_seen_updated', 'revoked')
DEFAULT_ABSOLUTE_TTL_SECONDS = 12 * 3600.0
DEFAULT_IDLE_TIMEOUT_SECONDS = 30 * 60.0
TOKEN_HASH_ALGORITHM = 'sha256'
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_ID_LENGTH = 200
MAX_DEVICE_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 64
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
REDACTED = '[REDACTED]'
UNSUPPORTED_FIELDS_MESSAGE = 'Unsupported fields are not accepted'
SESSION_NOTICE = (
    'Caller-supplied synthetic device session metadata only; session id is '
    'stored as a SHA-256 hash and returned once, device_label is an opaque '
    'demo label, and no real device fingerprint, IP address, geolocation, '
    'user-agent, customer or contact identity is collected or claimed.')

_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)
_SESSION_REF_RE = re.compile(SESSION_REF_PATTERN)
_REASON_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SESSIONS_TABLE} (
    session_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    device_label TEXT,
    device_key TEXT,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    idle_timeout_seconds REAL NOT NULL CHECK(idle_timeout_seconds > 0),
    revoked_at TEXT,
    revoke_reason TEXT,
    revoked_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1)
);
CREATE INDEX IF NOT EXISTS idx_pilot_device_sessions_tenant_created
    ON {SESSIONS_TABLE}(tenant_id, created_at DESC, session_hash ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_device_sessions_tenant_user
    ON {SESSIONS_TABLE}(tenant_id, user_id, created_at DESC, session_hash ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_device_sessions_tenant_revoked
    ON {SESSIONS_TABLE}(tenant_id, revoked_at, session_hash);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    session_ref TEXT NOT NULL,
    user_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('registered','last_seen_updated','revoked')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_device_session_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_device_session_events_ref
    ON {EVENTS_TABLE}(tenant_id, session_ref, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_device_sessions_no_delete
    BEFORE DELETE ON {SESSIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot device sessions are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_device_sessions_immutable
    BEFORE UPDATE ON {SESSIONS_TABLE}
    WHEN NEW.session_hash IS NOT OLD.session_hash
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.user_id IS NOT OLD.user_id
      OR NEW.device_label IS NOT OLD.device_label
      OR NEW.device_key IS NOT OLD.device_key
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.expires_at IS NOT OLD.expires_at
      OR NEW.idle_timeout_seconds IS NOT OLD.idle_timeout_seconds
      OR NEW.revision != OLD.revision + 1
      OR NEW.last_seen_at < OLD.last_seen_at
      OR (OLD.revoked_at IS NOT NULL
          AND (NEW.revoked_at IS NOT OLD.revoked_at
               OR NEW.revoke_reason IS NOT OLD.revoke_reason
               OR NEW.revoked_by IS NOT OLD.revoked_by))
      OR (NEW.last_seen_at IS NOT OLD.last_seen_at
          AND NEW.revoked_at IS NOT OLD.revoked_at)
      OR (NEW.last_seen_at IS OLD.last_seen_at
          AND NEW.revoked_at IS OLD.revoked_at)
    BEGIN SELECT RAISE(ABORT, 'pilot device session immutable fields or transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_device_session_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot device session events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_device_session_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot device session events are append-only'); END;
"""


class DeviceSessionError(ValueError):
    """Fixed, secret-free device session registry error base."""

    status = 400
    code = 'device_session_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DeviceSessionValidationError(DeviceSessionError):
    status = 422
    code = 'device_session_validation_error'


class DeviceSessionConflictError(DeviceSessionError):
    status = 409
    code = 'device_session_conflict'


class DeviceSessionStateError(DeviceSessionError):
    status = 409
    code = 'device_session_state_error'


class DeviceSessionStorageError(DeviceSessionError):
    status = 503
    code = 'device_session_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(_SECRET_TEXT.search(value) or _EMAIL_RE.search(value)
                or _PHONE_RE.search(value) or _URL_RE.search(value))


def _clean_identifier(value, label, max_length=MAX_ID_LENGTH):
    if (not isinstance(value, str) or not value
            or len(value) > max_length
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)):
        raise DeviceSessionValidationError(f'A valid {label} is required')
    if _contains_sensitive(value):
        raise DeviceSessionValidationError(
            f'{label} must not contain secret or personal data')
    return value


def _clean_tenant_id(tenant_id):
    return _clean_identifier(tenant_id, 'tenant_id')


def _clean_user_id(user_id):
    return _clean_identifier(user_id, 'user_id')


def _clean_device_label(value):
    if value is None:
        return None, None
    if (not isinstance(value, str) or not _valid_utf8(value)
            or _has_control(value)):
        raise DeviceSessionValidationError('device_label is invalid')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_DEVICE_LABEL_CHARS:
        raise DeviceSessionValidationError(
            'device_label must be 1-160 characters')
    if _contains_sensitive(cleaned):
        raise DeviceSessionValidationError(
            'device_label must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_DEVICE_LABEL_CHARS:
        raise DeviceSessionValidationError('device_label is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor) or _has_control(actor):
        raise DeviceSessionValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DeviceSessionValidationError('actor is invalid')
    return REDACTED if _contains_sensitive(cleaned) else cleaned


def _clean_reason(reason):
    if not isinstance(reason, str) or not _REASON_RE.fullmatch(reason):
        raise DeviceSessionValidationError(
            'reason must be 1-64 lowercase letters, digits, _, ., : or -')
    if _contains_sensitive(reason):
        raise DeviceSessionValidationError('reason is invalid')
    return reason


def _clean_session_id(value):
    if not isinstance(value, str) or not _SESSION_ID_RE.fullmatch(value):
        raise DeviceSessionValidationError('session_id is invalid')
    return value


def _clean_session_ref(value):
    if not isinstance(value, str) or not _SESSION_REF_RE.fullmatch(value):
        raise DeviceSessionValidationError('session_ref is invalid')
    return value


def _clean_timeout(value, label):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(float(value)) or float(value) <= 0):
        raise DeviceSessionValidationError(
            f'{label} must be a positive finite number')
    return float(value)


def _coerce_instant(value, label='at'):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or 'T' not in value:
            raise DeviceSessionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DeviceSessionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DeviceSessionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise DeviceSessionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DeviceSessionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise DeviceSessionValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DeviceSessionValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DeviceSessionValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _parse_iso(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise DeviceSessionStorageError('Device session storage unavailable') from None


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DeviceSessionValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DeviceSessionValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _hash_session_id(session_id):
    session_id = _clean_session_id(session_id)
    return hashlib.sha256(session_id.encode('utf-8')).hexdigest()


def hash_session_id(session_id):
    """Return SHA-256 hex digest of a valid opaque device session id."""
    return _hash_session_id(session_id)


def _session_ref(session_hash):
    return SESSION_REF_PREFIX + session_hash[:24]


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False, ensure_ascii=False)


class PilotDeviceSessionRegistry:
    """Private SQLite tenant+user-scoped device session registry + audit."""

    def __init__(self, path, *,
                 absolute_ttl_seconds=DEFAULT_ABSOLUTE_TTL_SECONDS,
                 idle_timeout_seconds=DEFAULT_IDLE_TIMEOUT_SECONDS,
                 now=None):
        self.absolute_ttl_seconds = _clean_timeout(
            absolute_ttl_seconds, 'absolute_ttl_seconds')
        self.idle_timeout_seconds = _clean_timeout(
            idle_timeout_seconds, 'idle_timeout_seconds')
        if now is not None and not callable(now):
            raise DeviceSessionValidationError('now must be callable')
        self._now = now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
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
            except Exception:
                pass
            self._db = None
            self._closed = True
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable') from None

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
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        if self._now is None:
            return datetime.now(timezone.utc)
        try:
            value = self._now()
        except Exception:
            raise DeviceSessionValidationError(
                'Device session registry clock is invalid') from None
        try:
            return _coerce_instant(value, 'Device session registry clock is invalid')
        except DeviceSessionValidationError:
            raise DeviceSessionValidationError(
                'Device session registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(at, 'at')
        return self._clock_instant()

    def _fetch_by_hash_locked(self, session_hash):
        try:
            return self._db.execute(
                f'SELECT * FROM {SESSIONS_TABLE} WHERE session_hash=?',
                (session_hash,)).fetchone()
        except sqlite3.Error:
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable') from None

    def _find_locked(self, tenant_id, identifier, user_id=None):
        if isinstance(identifier, str) and _SESSION_ID_RE.fullmatch(identifier):
            row = self._fetch_by_hash_locked(_hash_session_id(identifier))
            if row is not None and row['tenant_id'] == tenant_id:
                if user_id is None or row['user_id'] == user_id:
                    return row
            return None
        session_ref = _clean_session_ref(identifier)
        try:
            rows = self._db.execute(
                f'SELECT * FROM {SESSIONS_TABLE} WHERE tenant_id=?'
                ' AND substr(session_hash,1,24)=? ORDER BY session_hash',
                (tenant_id, session_ref[len(SESSION_REF_PREFIX):])).fetchall()
        except sqlite3.Error:
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable') from None
        for row in rows:
            if user_id is None or row['user_id'] == user_id:
                return row
        return None

    @staticmethod
    def _status(row, moment):
        if row['revoked_at'] is not None:
            return 'revoked'
        if moment >= _parse_iso(row['expires_at']):
            return 'expired'
        if (moment - _parse_iso(row['last_seen_at'])).total_seconds() >= float(
                row['idle_timeout_seconds']):
            return 'idle_timeout'
        return 'active'

    def _public(self, row, moment):
        status = self._status(row, moment)
        last_seen = _parse_iso(row['last_seen_at'])
        idle_expires = last_seen + timedelta(
            seconds=float(row['idle_timeout_seconds']))
        return {
            'session_ref': _session_ref(row['session_hash']),
            'tenant_id': row['tenant_id'],
            'user_id': row['user_id'],
            'device_label': row['device_label'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'last_seen_at': row['last_seen_at'],
            'expires_at': row['expires_at'],
            'idle_timeout_seconds': float(row['idle_timeout_seconds']),
            'idle_expires_at': _iso(idle_expires),
            'status': status,
            'is_active': status == 'active',
            'is_idle_timeout': status == 'idle_timeout',
            'is_expired': status == 'expired',
            'is_revoked': status == 'revoked',
            'revoked_at': row['revoked_at'],
            'revoke_reason': row['revoke_reason'],
            'revoked_by': row['revoked_by'],
            'revision': int(row['revision']),
            'evaluated_at': _iso(moment),
            'record_source': RECORD_SOURCE,
            'session_id_stored_hashed_only': True,
            'raw_session_id_stored': False,
            'session_id_hash_algorithm': TOKEN_HASH_ALGORITHM,
            'ip_or_geolocation_collected': False,
            'real_device_identity_claimed': False,
            'external_calls': 0,
            'notice': SESSION_NOTICE,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'session_ref': row['session_ref'],
            'user_id': row['user_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, session_hash, user_id, action,
                             actor, at, detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,session_ref,user_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?,?)',
                (tenant_id, _session_ref(session_hash), user_id, action, actor,
                 at, _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise DeviceSessionStorageError(
                'Device session registry storage unavailable') from None

    def register_session(self, tenant_id, user_id, *, device_label=None,
                         session_id=None, actor=None, at=None, **extra):
        """Register one opaque device session id, returning raw id once."""
        if extra:
            raise DeviceSessionValidationError(UNSUPPORTED_FIELDS_MESSAGE)
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        device_display, device_key = _clean_device_label(device_label)
        actor = _clean_actor(actor)
        if session_id is not None:
            session_id = _clean_session_id(session_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            if session_id is None:
                session_id = SESSION_ID_PREFIX + secrets.token_urlsafe(32)
                session_id = _clean_session_id(session_id)
            session_hash = _hash_session_id(session_id)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_by_hash_locked(session_hash)
                if existing is not None:
                    raise DeviceSessionConflictError(
                        'Device session already exists')
                expires_at = _iso(moment + timedelta(
                    seconds=self.absolute_ttl_seconds))
                self._db.execute(
                    f'INSERT INTO {SESSIONS_TABLE}'
                    '(session_hash,tenant_id,user_id,device_label,device_key,'
                    ' created_at,created_by,last_seen_at,expires_at,'
                    ' idle_timeout_seconds,revoked_at,revoke_reason,revoked_by,'
                    ' revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,1)',
                    (session_hash, tenant_id, user_id, device_display,
                     device_key, stamp, actor, stamp, expires_at,
                     self.idle_timeout_seconds))
                self._append_event_locked(
                    tenant_id, session_hash, user_id, 'registered', actor, stamp, {
                        'device_label': device_display,
                        'expires_at': expires_at,
                        'idle_timeout_seconds': self.idle_timeout_seconds,
                        'revision': 1,
                    })
                row = self._fetch_by_hash_locked(session_hash)
                self._db.commit()
            except DeviceSessionError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise DeviceSessionConflictError(
                    'Device session already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None
            if row is None:
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable')
            return {'session_id': session_id, 'session': self._public(row, moment)}

    def get_session(self, tenant_id, identifier, *, user_id=None, at=None):
        """Return own-tenant public session by session_ref or raw id, else None."""
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                row = self._find_locked(tenant_id, identifier, user_id)
            except DeviceSessionValidationError:
                raise
            return None if row is None else self._public(row, moment)

    def validate_session(self, session_id, *, tenant_id=None, user_id=None,
                         touch=True, at=None):
        """Validate raw opaque session id; monotonically touch last_seen."""
        if tenant_id is not None:
            tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        if type(touch) is not bool:
            raise DeviceSessionValidationError('touch must be a boolean')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
                return {'allowed': False, 'status': 'unknown', 'session': None}
            session_hash = _hash_session_id(session_id)
            try:
                row = self._fetch_by_hash_locked(session_hash)
                if (row is None
                        or (tenant_id is not None and row['tenant_id'] != tenant_id)
                        or (user_id is not None and row['user_id'] != user_id)):
                    return {'allowed': False, 'status': 'unknown', 'session': None}
                status = self._status(row, moment)
                if status != 'active':
                    return {'allowed': False, 'status': status,
                            'session': self._public(row, moment)}
                previous = _parse_iso(row['last_seen_at'])
                if touch and moment > previous:
                    stamp = _iso(moment)
                    revision = int(row['revision']) + 1
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'UPDATE {SESSIONS_TABLE} SET last_seen_at=?, revision=?'
                        ' WHERE session_hash=? AND tenant_id=? AND user_id=?'
                        ' AND revoked_at IS NULL AND revision=?',
                        (stamp, revision, session_hash, row['tenant_id'],
                         row['user_id'], int(row['revision'])))
                    self._append_event_locked(
                        row['tenant_id'], session_hash, row['user_id'],
                        'last_seen_updated', row['user_id'], stamp, {
                            'previous_last_seen_at': row['last_seen_at'],
                            'last_seen_at': stamp,
                            'revision': revision,
                        })
                    row = self._fetch_by_hash_locked(session_hash)
                    self._db.commit()
                return {'allowed': True, 'status': 'active',
                        'session': self._public(row, moment)}
            except DeviceSessionError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None

    def touch_session(self, session_id, *, tenant_id=None, user_id=None,
                      at=None):
        """Touch an active session; fixed state error when not active."""
        result = self.validate_session(
            session_id, tenant_id=tenant_id, user_id=user_id, touch=True, at=at)
        if not result['allowed']:
            raise DeviceSessionStateError('Device session is not active')
        return result['session']

    def revoke_session(self, tenant_id, identifier, *, user_id=None,
                       reason='manual', actor=None, at=None):
        """Revoke one own-tenant session once; idempotent on replay."""
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        reason = _clean_reason(reason)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._find_locked(tenant_id, identifier, user_id)
                if row is None:
                    self._db.rollback()
                    return None
                if row['revoked_at'] is not None:
                    self._db.rollback()
                    return self._public(row, moment)
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {SESSIONS_TABLE} SET revoked_at=?, revoke_reason=?,'
                    ' revoked_by=?, revision=?'
                    ' WHERE session_hash=? AND tenant_id=? AND revoked_at IS NULL'
                    ' AND revision=?',
                    (stamp, reason, actor, revision, row['session_hash'],
                     tenant_id, int(row['revision'])))
                self._append_event_locked(
                    tenant_id, row['session_hash'], row['user_id'], 'revoked',
                    actor, stamp, {
                        'reason': reason,
                        'bulk': False,
                        'revision': revision,
                    })
                row = self._fetch_by_hash_locked(row['session_hash'])
                self._db.commit()
            except DeviceSessionError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None
            if row is None:
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable')
            return self._public(row, moment)

    def revoke_all_sessions(self, tenant_id, user_id=None, *,
                            reason='revoke_all', actor=None, at=None):
        """Revoke all unrevoked own-tenant (optionally user) sessions once."""
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        reason = _clean_reason(reason)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                clauses = ['tenant_id=?', 'revoked_at IS NULL']
                params = [tenant_id]
                if user_id is not None:
                    clauses.append('user_id=?')
                    params.append(user_id)
                rows = self._db.execute(
                    f'SELECT * FROM {SESSIONS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at ASC, session_hash ASC',
                    params).fetchall()
                refs = []
                for row in rows:
                    revision = int(row['revision']) + 1
                    self._db.execute(
                        f'UPDATE {SESSIONS_TABLE} SET revoked_at=?,'
                        ' revoke_reason=?, revoked_by=?, revision=?'
                        ' WHERE session_hash=? AND tenant_id=?'
                        ' AND revoked_at IS NULL AND revision=?',
                        (stamp, reason, actor, revision, row['session_hash'],
                         tenant_id, int(row['revision'])))
                    self._append_event_locked(
                        tenant_id, row['session_hash'], row['user_id'], 'revoked',
                        actor, stamp, {
                            'reason': reason,
                            'bulk': True,
                            'revision': revision,
                        })
                    refs.append(_session_ref(row['session_hash']))
                self._db.commit()
            except DeviceSessionError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None
            return {
                'tenant_id': tenant_id,
                'user_id': user_id,
                'revoked_count': len(refs),
                'session_refs': refs,
                'evaluated_at': _iso(moment),
            }

    revoke_all = revoke_all_sessions

    def list_sessions(self, tenant_id, *, user_id=None, status=None,
                      device_label=None, limit=DEFAULT_LIST_LIMIT, offset=0,
                      at=None):
        """List own-tenant device sessions with computed filters/pagination."""
        tenant_id = _clean_tenant_id(tenant_id)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        if status is not None and status not in SESSION_STATUSES:
            raise DeviceSessionValidationError(
                'status must be one of: ' + ', '.join(SESSION_STATUSES))
        device_key = None
        if device_label is not None:
            _display, device_key = _clean_device_label(device_label)
            if device_key is None:
                raise DeviceSessionValidationError('device_label is invalid')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            clauses = ['tenant_id=?']
            params = [tenant_id]
            if user_id is not None:
                clauses.append('user_id=?')
                params.append(user_id)
            if device_key is not None:
                clauses.append('device_key=?')
                params.append(device_key)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {SESSIONS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, session_hash ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'total': len(items),
                'evaluated_at': _iso(moment),
            }

    def list_events(self, tenant_id, *, session_ref=None, user_id=None,
                    action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only session events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if session_ref is not None:
            session_ref = _clean_session_ref(session_ref)
        if user_id is not None:
            user_id = _clean_user_id(user_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise DeviceSessionValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if session_ref is not None:
            clauses.append('session_ref=?')
            params.append(session_ref)
        if user_id is not None:
            clauses.append('user_id=?')
            params.append(user_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise DeviceSessionStorageError(
                    'Device session registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotDeviceSessionStore = PilotDeviceSessionRegistry
DeviceSessionRegistry = PilotDeviceSessionRegistry
DeviceSessionStore = PilotDeviceSessionRegistry

__all__ = [
    'SESSIONS_TABLE', 'EVENTS_TABLE', 'SESSION_ID_PREFIX',
    'SESSION_ID_PATTERN', 'SESSION_REF_PREFIX', 'SESSION_REF_PATTERN',
    'SESSION_STATUSES', 'EVENT_ACTIONS', 'DEFAULT_ABSOLUTE_TTL_SECONDS',
    'DEFAULT_IDLE_TIMEOUT_SECONDS', 'TOKEN_HASH_ALGORITHM', 'RECORD_SOURCE',
    'MAX_ID_LENGTH', 'MAX_DEVICE_LABEL_CHARS', 'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS', 'DEFAULT_LIST_LIMIT', 'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET', 'REDACTED', 'SESSION_NOTICE',
    'UNSUPPORTED_FIELDS_MESSAGE', 'DeviceSessionError',
    'DeviceSessionValidationError', 'DeviceSessionConflictError',
    'DeviceSessionStateError', 'DeviceSessionStorageError',
    'hash_session_id', 'PilotDeviceSessionRegistry',
    'PilotDeviceSessionStore', 'DeviceSessionRegistry', 'DeviceSessionStore',
]

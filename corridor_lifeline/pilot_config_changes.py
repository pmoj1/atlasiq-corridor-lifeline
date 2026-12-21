"""Tenant-scoped config-change approvals with separation of duties (A329).

Audit of related existing modules before this module (2026-12-21):
- ``pilot_feature_flags.py`` (A314) stores per-tenant boolean flag overrides
  with an allowlist and append-only change audit, but has no proposal,
  approval/denial, separation-of-duties, expiry or rollback lifecycle.
- ``pilot_support_access.py`` (A324) has an approval lifecycle
  (``requested``/approved/denied/revoked, ``approver != requested_by``, expiry,
  append-only events) for time-boxed operator support grants. That is a
  different domain/state machine and tables; it does not manage config-change
  proposals, config values or rollback records.
- ``workflow_engine.py`` has workflow-scoped pending approval nodes tied to one
  workflow execution; it is not a tenant config-change approval store.
  ``tenant_audit.py`` is a generic append-only security audit log, and
  ``pilot_credential_rotation.py``/``pilot_retention.py`` are credential/retention
  workflows, not config-change approvals. No config-change proposal/approval/
  rollback capability exists, so this is a new standalone backend module; no
  existing live module, ``mining_server.py``, CLI or other lane file is edited.

Public contract (stdlib only):
- ``PilotConfigChangeStore(path, *, default_expiry_seconds=86400, now=None,
  id_generator=None)`` uses a private SQLite file (``0600`` via
  ``prepare_private_sqlite``; ``:memory:`` supported, context manager/idempotent
  close) with:
    * ``pilot_config_change_requests``: immutable request identity/config values
      plus lifecycle state (``pending`` -> ``approved``/``denied``; ``approved``
      -> ``rolled_back``), decision/rollback metadata and expiry.
    * ``pilot_config_change_rollbacks``: append-only one-per-change rollback
      records storing the restored previous value and reverted proposed value.
    * ``pilot_config_change_events``: append-only chronological audit events
      (``proposed``/``approved``/``denied``/``rolled_back``) with tenant id,
      change id, actor, timestamp and safe structural detail.
  SQLite triggers reject deleting requests, immutable-field/illegal-transition
  request updates and any UPDATE/DELETE on rollback or event rows.
- ``propose_change(tenant_id, config_key, previous_value, proposed_value, *,
  proposed_by, expires_in_seconds=None)`` validates bounded tenant/config
  key/actors, JSON-safe bounded non-secret values (no sensitive keys or
  password/Bearer/cookie/private-key-style secret text; no-op changes rejected)
  and a positive whole expiry window (default 24h; maximum 30 days). Returns a
  public request record with state ``pending`` and ``expires_at = now +
  expiry``; appends a ``proposed`` event in the same transaction.
- ``approve_change`` / ``deny_change(tenant_id, change_id, *, approver)``:
  own-tenant pending, unexpired requests only. Exact expiry boundary rejects:
  ``now >= expires_at`` raises ``ConfigChangeExpiredError`` and computed status
  is ``expired``. Separation of duties: the cleaned actor identity (casefolded)
  must differ from ``proposed_by``; the proposer cannot approve or deny their
  own change. Approved/denied decisions are final; expired/foreign/missing
  requests never mutate and foreign/missing ids raise the same generic
  ``ConfigChangeNotFoundError``.
- ``rollback_change(tenant_id, change_id, *, rolled_back_by)``: only an
  ``approved`` own-tenant request can be rolled back. Creates an append-only
  rollback record (``rollback_id``, restored previous value, reverted proposed
  value, actor/timestamp), marks the request ``rolled_back`` and appends a
  ``rolled_back`` event atomically. Repeating rollback on an already
  rolled-back own-tenant request is idempotent and returns the original
  rollback record without a new event. Pending/denied requests cannot be
  rolled back; foreign/missing ids raise generic not-found.
- Reads are tenant-filtered: ``get_change``/``get_rollback`` return public
  metadata or None (foreign/missing alike); ``list_changes`` supports status/
  config-key filters and bounded pagination; ``list_rollbacks`` and
  ``list_events`` return own-tenant tuples newest/chronological with bounded
  pagination. Public records never include internal SQLite rows/secrets.
- No external calls, network, email/webhook, deployment or provider operation;
  no logging/prints; no secret values stored. Actor text matching secret-like
  patterns is stored as ``[REDACTED]``; config keys/values containing secrets
  are rejected with fixed secret-free errors that never echo inputs. Expiry and
  timestamps come from the injected deterministic clock; optional
  ``id_generator(prefix)`` enables deterministic synthetic ids in tests.

Synthetic/local only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

REQUESTS_TABLE = 'pilot_config_change_requests'
ROLLBACKS_TABLE = 'pilot_config_change_rollbacks'
EVENTS_TABLE = 'pilot_config_change_events'
CHANGE_ID_PREFIX = 'chg_'
ROLLBACK_ID_PREFIX = 'rbl_'
ID_BYTES = 12
CHANGE_ID_PATTERN = r'^chg_[0-9a-f]{24}$'
ROLLBACK_ID_PATTERN = r'^rbl_[0-9a-f]{24}$'
_CHANGE_ID_RE = re.compile(CHANGE_ID_PATTERN)
_ROLLBACK_ID_RE = re.compile(ROLLBACK_ID_PATTERN)
_CONFIG_KEY_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,127}$')
RAW_STATES = ('pending', 'approved', 'denied', 'rolled_back')
STATUS_VALUES = ('pending', 'expired', 'approved', 'denied', 'rolled_back')
EVENT_ACTIONS = ('proposed', 'approved', 'denied', 'rolled_back')
DEFAULT_EXPIRY_SECONDS = 24 * 3600
MAX_EXPIRY_SECONDS = 30 * 24 * 3600
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_CONFIG_KEY_LENGTH = 128
MAX_VALUE_BYTES = 4096
MAX_VALUE_DEPTH = 4
MAX_STRING_BYTES = 2048
MAX_LIST_ITEMS = 100
MAX_DICT_ITEMS = 50
MAX_VALUE_KEY_LENGTH = 100
MAX_INT_BITS = 1024
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
REDACTED = '[REDACTED]'
_SENSITIVE_KEY = re.compile(
    r'(?i)(password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\bwhsec_[A-Za-z0-9_]+)')
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {REQUESTS_TABLE} (
    change_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    config_key TEXT NOT NULL,
    previous_value TEXT NOT NULL,
    proposed_value TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    proposed_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','approved','denied','rolled_back')),
    decided_by TEXT,
    decided_at REAL,
    rolled_back_by TEXT,
    rolled_back_at REAL,
    rollback_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_pilot_config_changes_tenant
    ON {REQUESTS_TABLE}(tenant_id, proposed_at DESC, change_id);
CREATE TABLE IF NOT EXISTS {ROLLBACKS_TABLE} (
    rollback_id TEXT PRIMARY KEY,
    change_id TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL,
    config_key TEXT NOT NULL,
    restored_value TEXT NOT NULL,
    reverted_value TEXT NOT NULL,
    rolled_back_by TEXT NOT NULL,
    rolled_back_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_config_change_rollbacks_tenant
    ON {ROLLBACKS_TABLE}(tenant_id, rolled_back_at DESC, rollback_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('proposed','approved','denied','rolled_back')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_config_change_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_requests_no_delete
    BEFORE DELETE ON {REQUESTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot config change requests are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_requests_immutable
    BEFORE UPDATE ON {REQUESTS_TABLE}
    WHEN NEW.change_id IS NOT OLD.change_id
      OR NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.config_key IS NOT OLD.config_key
      OR NEW.previous_value IS NOT OLD.previous_value
      OR NEW.proposed_value IS NOT OLD.proposed_value
      OR NEW.proposed_by IS NOT OLD.proposed_by
      OR NEW.proposed_at IS NOT OLD.proposed_at
      OR NEW.expires_at IS NOT OLD.expires_at
      OR OLD.state IN ('denied','rolled_back')
      OR (OLD.state = 'pending'
          AND NEW.state NOT IN ('pending','approved','denied'))
      OR (OLD.state = 'approved'
          AND NEW.state NOT IN ('approved','rolled_back'))
    BEGIN SELECT RAISE(ABORT, 'pilot config change request update is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_rollbacks_no_update
    BEFORE UPDATE ON {ROLLBACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot config change rollbacks are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_rollbacks_no_delete
    BEFORE DELETE ON {ROLLBACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot config change rollbacks are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot config change events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_config_change_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot config change events are append-only'); END;
"""


class ConfigChangeError(ValueError):
    """Safe base error for tenant config-change approval operations."""


class ConfigChangeValidationError(ConfigChangeError):
    """Invalid identifier/key/value/expiry/query input (no input echo)."""


class ConfigChangeSecretError(ConfigChangeValidationError):
    """Config key/value looks secret-bearing and is refused."""


class ConfigChangeNotFoundError(ConfigChangeError):
    """Generic own-tenant change/rollback not-found error (foreign/missing)."""


class ConfigChangeStateError(ConfigChangeError):
    """Requested lifecycle transition is not allowed for the current state."""


class ConfigChangeExpiredError(ConfigChangeStateError):
    """Pending config-change request expired before a decision."""


class ConfigChangeSeparationError(ConfigChangeStateError):
    """Separation-of-duties refusal (proposer cannot decide own change)."""


class ConfigChangeStorageError(ConfigChangeError):
    """Private config-change storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ConfigChangeValidationError(f'{label} is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise ConfigChangeValidationError(f'{label} is invalid')
    return value


def _clean_tenant_id(value):
    return _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value, label):
    if not isinstance(value, str):
        raise ConfigChangeValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise ConfigChangeValidationError(f'{label} is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_config_key(value):
    if not isinstance(value, str) or not _CONFIG_KEY_RE.fullmatch(value):
        raise ConfigChangeValidationError('config_key is invalid')
    if _SENSITIVE_KEY.search(value):
        raise ConfigChangeSecretError('config_key must not name a secret')
    return value


def _clean_change_id(value):
    if not isinstance(value, str) or not _CHANGE_ID_RE.fullmatch(value):
        raise ConfigChangeValidationError('change_id is invalid')
    return value


def _clean_rollback_id(value):
    if not isinstance(value, str) or not _ROLLBACK_ID_RE.fullmatch(value):
        raise ConfigChangeValidationError('rollback_id is invalid')
    return value


def _clean_expiry(value):
    if (type(value) is not int or value < 1
            or value > MAX_EXPIRY_SECONDS):
        raise ConfigChangeValidationError(
            f'expires_in_seconds must be an integer from 1 to {MAX_EXPIRY_SECONDS}')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ConfigChangeValidationError(
            f'limit must be an integer from 1 to {MAX_QUERY_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ConfigChangeValidationError(
            f'offset must be an integer from 0 to {MAX_QUERY_OFFSET}')
    return limit, offset


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigChangeError('Config change clock is invalid')
    number = float(value)
    if not math.isfinite(number):
        raise ConfigChangeError('Config change clock is invalid')
    return number


def _validate_value(value, depth=0):
    if depth > MAX_VALUE_DEPTH:
        raise ConfigChangeValidationError(
            'config change value is nested too deeply')
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if value.bit_length() > MAX_INT_BITS:
            raise ConfigChangeValidationError(
                'config change value contains an out-of-range integer')
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigChangeValidationError(
                'config change value must contain finite values')
        return
    if isinstance(value, str):
        if _SECRET_TEXT.search(value):
            raise ConfigChangeSecretError(
                'config change values must not contain secret values')
        if len(value.encode('utf-8')) > MAX_STRING_BYTES:
            raise ConfigChangeValidationError(
                'config change value exceeds size limit')
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ConfigChangeValidationError(
                'config change value contains control characters')
        return
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_LIST_ITEMS:
            raise ConfigChangeValidationError(
                'config change value list is too long')
        for item in value:
            _validate_value(item, depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > MAX_DICT_ITEMS:
            raise ConfigChangeValidationError(
                'config change value object has too many fields')
        for key, item in value.items():
            if (not isinstance(key, str) or not key
                    or len(key) > MAX_VALUE_KEY_LENGTH
                    or any(ord(char) < 32 or ord(char) == 127 for char in key)):
                raise ConfigChangeValidationError(
                    'config change value keys must be bounded JSON text')
            if _SENSITIVE_KEY.search(key):
                raise ConfigChangeSecretError(
                    'config change values must not contain secret values')
            _validate_value(item, depth + 1)
        return
    raise ConfigChangeValidationError(
        'config change value must contain finite JSON-safe values')


def _canonical_value(value):
    _validate_value(value)
    try:
        encoded = json.dumps(
            value, sort_keys=True, ensure_ascii=False, allow_nan=False,
            separators=(',', ':'))
    except (TypeError, ValueError, OverflowError):
        raise ConfigChangeValidationError(
            'config change value must contain finite JSON-safe values') from None
    if len(encoded.encode('utf-8')) > MAX_VALUE_BYTES:
        raise ConfigChangeValidationError(
            'config change value exceeds size limit')
    return encoded


class PilotConfigChangeStore:
    """Private SQLite-backed tenant-scoped config-change approval store."""

    def __init__(self, path, *, default_expiry_seconds=DEFAULT_EXPIRY_SECONDS,
                 now=None, id_generator=None):
        if (type(default_expiry_seconds) is not int
                or not 1 <= default_expiry_seconds <= MAX_EXPIRY_SECONDS):
            raise ConfigChangeValidationError(
                f'default_expiry_seconds must be an integer from 1 to {MAX_EXPIRY_SECONDS}')
        if now is not None and not callable(now):
            raise ConfigChangeValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ConfigChangeValidationError('id_generator must be callable')
        self.default_expiry_seconds = default_expiry_seconds
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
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
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            raise ConfigChangeStorageError(
                'Config change storage unavailable') from None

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
            raise ConfigChangeStorageError(
                'Config change storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise ConfigChangeError('Config change clock is invalid') from None
        return _coerce_clock(value)

    def _new_id(self, prefix, pattern):
        if self._id_generator is None:
            return prefix + secrets.token_hex(ID_BYTES)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise ConfigChangeError(
                'Config change id generator is invalid') from None
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ConfigChangeError(
                'Config change id generator is invalid')
        return value

    @staticmethod
    def _decode_value(raw):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            raise ConfigChangeStorageError(
                'Config change storage unavailable') from None

    @staticmethod
    def _public_change(row, now):
        state = row['state']
        if state == 'pending' and now >= row['expires_at']:
            status = 'expired'
        else:
            status = state
        return {
            'change_id': row['change_id'],
            'tenant_id': row['tenant_id'],
            'config_key': row['config_key'],
            'previous_value': PilotConfigChangeStore._decode_value(
                row['previous_value']),
            'proposed_value': PilotConfigChangeStore._decode_value(
                row['proposed_value']),
            'proposed_by': row['proposed_by'],
            'proposed_at': row['proposed_at'],
            'expires_at': row['expires_at'],
            'status': status,
            'is_pending': status == 'pending',
            'is_approved': status == 'approved',
            'is_expired': status == 'expired',
            'decided_by': row['decided_by'],
            'decided_at': row['decided_at'],
            'rolled_back_by': row['rolled_back_by'],
            'rolled_back_at': row['rolled_back_at'],
            'rollback_id': row['rollback_id'],
        }

    @staticmethod
    def _public_rollback(row):
        return {
            'rollback_id': row['rollback_id'],
            'change_id': row['change_id'],
            'tenant_id': row['tenant_id'],
            'config_key': row['config_key'],
            'restored_value': PilotConfigChangeStore._decode_value(
                row['restored_value']),
            'reverted_value': PilotConfigChangeStore._decode_value(
                row['reverted_value']),
            'rolled_back_by': row['rolled_back_by'],
            'rolled_back_at': row['rolled_back_at'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ConfigChangeStorageError(
                'Config change storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'change_id': row['change_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, change_id, action, actor, at,
                             detail):
        encoded = json.dumps(
            detail, sort_keys=True, separators=(',', ':'), allow_nan=False)
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id,change_id,action,actor,at,detail) VALUES(?,?,?,?,?,?)',
            (tenant_id, change_id, action, actor, at, encoded))

    def _fetch_change_locked(self, tenant_id, change_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {REQUESTS_TABLE}'
                ' WHERE tenant_id=? AND change_id=?',
                (tenant_id, change_id)).fetchone()
        except sqlite3.Error:
            raise ConfigChangeStorageError(
                'Config change storage unavailable') from None

    def _fetch_rollback_locked(self, tenant_id, rollback_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ROLLBACKS_TABLE}'
                ' WHERE tenant_id=? AND rollback_id=?',
                (tenant_id, rollback_id)).fetchone()
        except sqlite3.Error:
            raise ConfigChangeStorageError(
                'Config change storage unavailable') from None

    def propose_change(self, tenant_id, config_key, previous_value,
                       proposed_value, *, proposed_by,
                       expires_in_seconds=None):
        """Propose a tenant-scoped config change pending another actor's decision."""
        tenant_id = _clean_tenant_id(tenant_id)
        config_key = _clean_config_key(config_key)
        previous_encoded = _canonical_value(previous_value)
        proposed_encoded = _canonical_value(proposed_value)
        if previous_encoded == proposed_encoded:
            raise ConfigChangeValidationError(
                'proposed_value must differ from previous_value')
        proposed_by = _clean_actor(proposed_by, 'proposed_by')
        expiry = (self.default_expiry_seconds if expires_in_seconds is None
                  else _clean_expiry(expires_in_seconds))
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            expires_at = now + expiry
            for _attempt in range(5):
                change_id = self._new_id(CHANGE_ID_PREFIX, _CHANGE_ID_RE)
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'INSERT INTO {REQUESTS_TABLE}'
                        '(change_id,tenant_id,config_key,previous_value,'
                        ' proposed_value,proposed_by,proposed_at,expires_at,'
                        ' state,decided_by,decided_at,rolled_back_by,'
                        ' rolled_back_at,rollback_id)'
                        " VALUES(?,?,?,?,?,?,?,?,'pending',NULL,NULL,NULL,NULL,NULL)",
                        (change_id, tenant_id, config_key, previous_encoded,
                         proposed_encoded, proposed_by, now, expires_at))
                    self._append_event_locked(
                        tenant_id, change_id, 'proposed', proposed_by, now,
                        {'config_key': config_key, 'expires_at': expires_at,
                         'status': 'pending'})
                    row = self._fetch_change_locked(tenant_id, change_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except ConfigChangeError:
                    self._rollback_quietly()
                    raise
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ConfigChangeStorageError(
                        'Config change storage unavailable') from None
                return self._public_change(row, now)
        raise ConfigChangeStorageError('Could not allocate config change id')

    def get_change(self, tenant_id, change_id):
        """Return own-tenant public change metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        change_id = _clean_change_id(change_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_change_locked(tenant_id, change_id)
            return None if row is None else self._public_change(row, now)

    def list_changes(self, tenant_id, *, status=None, config_key=None,
                     limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant public change requests newest-first."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and (not isinstance(status, str)
                                   or status not in STATUS_VALUES):
            raise ConfigChangeValidationError(
                'status must be one of: ' + ', '.join(STATUS_VALUES))
        if config_key is not None:
            config_key = _clean_config_key(config_key)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {REQUESTS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY proposed_at DESC, change_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ConfigChangeStorageError(
                    'Config change storage unavailable') from None
            records = [self._public_change(row, now) for row in rows]
            if status is not None:
                records = [item for item in records
                           if item['status'] == status]
            if config_key is not None:
                records = [item for item in records
                           if item['config_key'] == config_key]
            page = records[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def approve_change(self, tenant_id, change_id, *, approver):
        """Approve one pending own-tenant request; proposer cannot approve own."""
        tenant_id = _clean_tenant_id(tenant_id)
        change_id = _clean_change_id(change_id)
        approver = _clean_actor(approver, 'approver')
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_change_locked(tenant_id, change_id)
            if row is None:
                raise ConfigChangeNotFoundError('Config change request not found')
            if row['state'] != 'pending':
                raise ConfigChangeStateError(
                    'Config change request is not awaiting approval')
            if now >= row['expires_at']:
                raise ConfigChangeExpiredError(
                    'Config change request has expired')
            if approver.casefold() == row['proposed_by'].casefold():
                raise ConfigChangeSeparationError(
                    'Proposer cannot approve their own change')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                cursor = self._db.execute(
                    f'UPDATE {REQUESTS_TABLE}'
                    " SET state='approved', decided_by=?, decided_at=?"
                    " WHERE tenant_id=? AND change_id=? AND state='pending'",
                    (approver, now, tenant_id, change_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise ConfigChangeStateError(
                        'Config change request is not awaiting approval')
                self._append_event_locked(
                    tenant_id, change_id, 'approved', approver, now,
                    {'config_key': row['config_key'], 'status': 'approved'})
                updated = self._fetch_change_locked(tenant_id, change_id)
                self._db.commit()
            except ConfigChangeError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConfigChangeStorageError(
                    'Config change storage unavailable') from None
            return self._public_change(updated, now)

    def deny_change(self, tenant_id, change_id, *, approver):
        """Deny one pending own-tenant request; proposer cannot deny own."""
        tenant_id = _clean_tenant_id(tenant_id)
        change_id = _clean_change_id(change_id)
        approver = _clean_actor(approver, 'approver')
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_change_locked(tenant_id, change_id)
            if row is None:
                raise ConfigChangeNotFoundError('Config change request not found')
            if row['state'] != 'pending':
                raise ConfigChangeStateError(
                    'Config change request is not awaiting a decision')
            if now >= row['expires_at']:
                raise ConfigChangeExpiredError(
                    'Config change request has expired')
            if approver.casefold() == row['proposed_by'].casefold():
                raise ConfigChangeSeparationError(
                    'Proposer cannot deny their own change')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                cursor = self._db.execute(
                    f'UPDATE {REQUESTS_TABLE}'
                    " SET state='denied', decided_by=?, decided_at=?"
                    " WHERE tenant_id=? AND change_id=? AND state='pending'",
                    (approver, now, tenant_id, change_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise ConfigChangeStateError(
                        'Config change request is not awaiting a decision')
                self._append_event_locked(
                    tenant_id, change_id, 'denied', approver, now,
                    {'config_key': row['config_key'], 'status': 'denied'})
                updated = self._fetch_change_locked(tenant_id, change_id)
                self._db.commit()
            except ConfigChangeError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConfigChangeStorageError(
                    'Config change storage unavailable') from None
            return self._public_change(updated, now)

    def rollback_change(self, tenant_id, change_id, *, rolled_back_by):
        """Create an append-only rollback record for an approved own-tenant change."""
        tenant_id = _clean_tenant_id(tenant_id)
        change_id = _clean_change_id(change_id)
        rolled_back_by = _clean_actor(rolled_back_by, 'rolled_back_by')
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_change_locked(tenant_id, change_id)
            if row is None:
                raise ConfigChangeNotFoundError('Config change request not found')
            if row['state'] == 'rolled_back':
                try:
                    existing = self._db.execute(
                        f'SELECT * FROM {ROLLBACKS_TABLE}'
                        ' WHERE tenant_id=? AND change_id=?',
                        (tenant_id, change_id)).fetchone()
                except sqlite3.Error:
                    raise ConfigChangeStorageError(
                        'Config change storage unavailable') from None
                if existing is None:
                    raise ConfigChangeStateError(
                        'Config change request is not approved')
                return self._public_rollback(existing)
            if row['state'] != 'approved':
                raise ConfigChangeStateError(
                    'Only approved config changes can be rolled back')
            for _attempt in range(5):
                rollback_id = self._new_id(
                    ROLLBACK_ID_PREFIX, _ROLLBACK_ID_RE)
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute(
                        f'INSERT INTO {ROLLBACKS_TABLE}'
                        '(rollback_id,change_id,tenant_id,config_key,'
                        ' restored_value,reverted_value,rolled_back_by,'
                        ' rolled_back_at) VALUES(?,?,?,?,?,?,?,?)',
                        (rollback_id, change_id, tenant_id, row['config_key'],
                         row['previous_value'], row['proposed_value'],
                         rolled_back_by, now))
                    cursor = self._db.execute(
                        f'UPDATE {REQUESTS_TABLE}'
                        " SET state='rolled_back', rolled_back_by=?,"
                        ' rolled_back_at=?, rollback_id=?'
                        " WHERE tenant_id=? AND change_id=? AND state='approved'",
                        (rolled_back_by, now, rollback_id, tenant_id,
                         change_id))
                    if cursor.rowcount != 1:
                        self._rollback_quietly()
                        raise ConfigChangeStateError(
                            'Only approved config changes can be rolled back')
                    self._append_event_locked(
                        tenant_id, change_id, 'rolled_back', rolled_back_by,
                        now, {'config_key': row['config_key'],
                              'rollback_id': rollback_id,
                              'status': 'rolled_back'})
                    rollback_row = self._fetch_rollback_locked(
                        tenant_id, rollback_id)
                    self._db.commit()
                except ConfigChangeError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ConfigChangeStorageError(
                        'Config change storage unavailable') from None
                return self._public_rollback(rollback_row)
        raise ConfigChangeStorageError('Could not allocate rollback id')

    def get_rollback(self, tenant_id, rollback_id):
        """Return own-tenant public rollback record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        rollback_id = _clean_rollback_id(rollback_id)
        with self._lock:
            self._require_open()
            row = self._fetch_rollback_locked(tenant_id, rollback_id)
            return None if row is None else self._public_rollback(row)

    def list_rollbacks(self, tenant_id, *, limit=DEFAULT_QUERY_LIMIT,
                       offset=0):
        """List own-tenant append-only rollback records newest-first."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ROLLBACKS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY rolled_back_at DESC, rollback_id ASC'
                    ' LIMIT ? OFFSET ?',
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ConfigChangeStorageError(
                    'Config change storage unavailable') from None
            return {'items': [self._public_rollback(row) for row in rows],
                    'count': len(rows)}

    def list_events(self, tenant_id, *, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant append-only change audit events chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ConfigChangeStorageError(
                    'Config change storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

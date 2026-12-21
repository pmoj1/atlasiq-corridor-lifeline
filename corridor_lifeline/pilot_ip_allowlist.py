"""Tenant-scoped pilot IP-allowlist policy backend (A339, stdlib only).

Audit of related existing modules before this module (2026-12-21):
- ``pilot_rate_limit.py`` (A305) implements per-tenant/route token and
  sliding-window throttling with hashed bucket keys; it stores no IP/CIDR
  allowlist entries, no change history and makes no allow/deny client-address
  policy decision. ``mining_server.py`` uses the socket ``client_address`` only
  for transient shared rate buckets and explicitly does not trust
  ``X-Forwarded-For`` to select a bucket; it has no tenant IP allowlist or
  policy-change audit.
- ``runtime_config.py`` imports ``ipaddress`` only to validate a deployment
  public-origin hostname; it is not a tenant-scoped address/CIDR registry.
- ``pilot_feature_flags.py`` (A314), ``pilot_data_residency.py`` (A334),
  ``pilot_config_changes.py`` (A329), ``pilot_quota_policy.py`` (A337),
  ``pilot_support_access.py`` (A324), ``pilot_api_keys.py`` (A311),
  ``pilot_session_policy.py`` and generic ``tenant_audit.py`` cover other
  policy/approval/credential/audit domains and have no IP-address/CIDR
  allowlist or client-IP access check.
No existing tenant IP-allowlist capability was found, so this module adds ONE
new standalone backend module + tests without editing ``mining_server.py``,
``scripts/atlasiq`` or any other lane's files.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ENTRY_ID_PREFIX='ipa_'``,
  ``DEFAULT_MAX_ENTRIES_PER_TENANT=256``, ``HARD_MAX_ENTRIES_PER_TENANT=1000``,
  ``MAX_LABEL_LENGTH=128``, ``AUDIT_ACTIONS=('added','removed','enabled',
  'disabled')``, ``ACCESS_DECISIONS=('allowed','denied')``,
  ``DENIAL_REASONS=('no_policy','no_enabled_entries','not_allowlisted')``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``.
- ``IpAllowlistStore(path, *, now=None, max_entries_per_tenant=...,
  id_generator=None)`` (alias ``PilotIpAllowlist``) persists two tables in
  private SQLite via ``prepare_private_sqlite`` (0600 file / 0700 directory;
  ``:memory:`` supported; context manager; idempotent close; closed stores
  refuse work). Optional zero-argument ``id_generator()`` enables deterministic
  synthetic ``ipa_`` ids in tests. Callers may pass an isolated test path or
  the existing private ``pilot.sqlite3`` path for future wiring so existing
  backup sets include these tables without a new database file.
- ``pilot_ip_allowlist_entries`` stores tenant id, generated ``ipa_`` entry id,
  canonical network text (`address/prefix`), IP version (4/6), prefix length,
  bounded label, strict boolean enabled flag and UTC ISO timestamps. Entries
  are keyed ``(tenant_id, entry_id)`` and unique per tenant by canonical
  network; the same network may be configured independently by another tenant.
  Only safe metadata is stored: there are no credential/secret/token/detail
  columns, and callers cannot supply credential-like extra fields.
- ``pilot_ip_allowlist_events`` is an append-only audit ledger (SQLite UPDATE
  and DELETE triggers abort) recording ``added``/``removed``/``enabled``/
  ``disabled`` with tenant id, entry id, actor, full safe entry snapshot
  (network/version/prefix/label/enabled) and timestamp. Immutable entry
  identity fields are protected by an UPDATE trigger; ``removed`` snapshots
  remain queryable after an entry is deleted. Secrets are never accepted in
  labels and secret-like actor text is stored as ``[REDACTED]``.
- ``add_entry(tenant_id, network, label, *, enabled=True, actor=None)``
  validates a clean bounded tenant, an IPv4/IPv6 address or CIDR via stdlib
  ``ipaddress.ip_network(..., strict=True)`` (addresses become /32 or /128;
  CIDR host bits must be zero; zone ids, whitespace, controls, netmask
  notation and non-CIDR prefixes are rejected), a bounded printable label, a
  strict boolean enabled flag and an actor. Network is stored canonically and
  duplicate canonical networks conflict per tenant. Entry count is bounded per
  tenant (configurable 1..``HARD_MAX_ENTRIES_PER_TENANT``, default 256);
  conflict/limit/validation failures write neither entry nor event.
- ``get_entry(tenant_id, entry_id)`` returns own-tenant metadata or ``None``
  for missing/foreign ids. ``list_entries(tenant_id, *, enabled=None)`` returns
  own-tenant entries deterministically sorted (optional strict-boolean filter).
- ``remove_entry(tenant_id, entry_id, *, actor=None)``,
  ``enable_entry``/``disable_entry`` and ``set_entry_enabled`` mutate only
  own-tenant entries and append the corresponding audit event atomically.
  Enable/disable of an already matching state is an idempotent no-op returning
  the unchanged record with no extra event. Missing and foreign entry ids
  raise the same generic ``IpAllowlistNotFoundError('Allowlist entry not
  found')`` and never mutate. ``list_events``/``list_audit`` return only
  own-tenant audit rows chronologically with bounded pagination.
- ``check_access(tenant_id, client_ip, *, at=None)`` deterministically checks
  a supplied synthetic client IPv4/IPv6 address (a single address, never a
  CIDR/port/zone) against own-tenant entries and the injected clock/explicit
  timezone-aware ``at``. Semantics are fail-closed:
    * unknown/missing tenant or zero entries -> ``allowed=False``,
      ``decision='denied'``, ``reason='no_policy'``;
    * entries exist but none are enabled -> denied, ``no_enabled_entries``;
    * enabled entries exist but none match -> denied, ``not_allowlisted``;
    * an enabled entry matches -> ``allowed=True``, ``decision='allowed'``,
      ``reason='matched_entry'`` with deterministic most-specific-prefix match
      (then canonical network, then entry id). Disabled entries never allow.
  IPv4 and IPv6 versions must match exactly (no implicit IPv4-mapped fallback).
  The result includes canonical client IP/version, counts, matched safe entry
  metadata, ``evaluated_at`` and ``fail_closed=True``. ``is_allowed`` is a
  boolean convenience. Access checks are read-only and add no audit event.
- This module parses no HTTP headers (including ``X-Forwarded-For``) and trusts
  no client-supplied forwarding metadata: a future wiring point must pass an
  already-trusted synthetic/observed client address. All validation/parse
  errors are fixed, secret-free and never echo raw invalid input. No network,
  DNS, provider, email, deployment, background-thread or external call is made.

Synthetic/local only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

ENTRIES_TABLE = 'pilot_ip_allowlist_entries'
EVENTS_TABLE = 'pilot_ip_allowlist_events'
ENTRY_ID_PREFIX = 'ipa_'
ID_BYTES = 12
ENTRY_ID_PATTERN = r'^ipa_[0-9a-f]{24}$'
_ENTRY_ID_RE = re.compile(ENTRY_ID_PATTERN)
AUDIT_ACTIONS = ('added', 'removed', 'enabled', 'disabled')
ACCESS_DECISIONS = ('allowed', 'denied')
DENIAL_REASONS = ('no_policy', 'no_enabled_entries', 'not_allowlisted')
DEFAULT_MAX_ENTRIES_PER_TENANT = 256
HARD_MAX_ENTRIES_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_NETWORK_LENGTH = 64
MAX_CLIENT_IP_LENGTH = 64
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ENTRIES_TABLE} (
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    network TEXT NOT NULL,
    ip_version INTEGER NOT NULL CHECK(ip_version IN (4, 6)),
    prefix_length INTEGER NOT NULL CHECK(prefix_length >= 0),
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, entry_id),
    UNIQUE(tenant_id, network)
);
CREATE INDEX IF NOT EXISTS idx_pilot_ip_allowlist_entries_tenant
    ON {ENTRIES_TABLE}(tenant_id, network);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('added','removed','enabled','disabled')),
    actor TEXT NOT NULL,
    network TEXT NOT NULL,
    ip_version INTEGER NOT NULL CHECK(ip_version IN (4, 6)),
    prefix_length INTEGER NOT NULL CHECK(prefix_length >= 0),
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_ip_allowlist_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_ip_allowlist_entries_immutable
    BEFORE UPDATE ON {ENTRIES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.entry_id IS NOT OLD.entry_id
      OR NEW.network IS NOT OLD.network
      OR NEW.ip_version IS NOT OLD.ip_version
      OR NEW.prefix_length IS NOT OLD.prefix_length
      OR NEW.label IS NOT OLD.label
      OR NEW.created_at IS NOT OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot_ip_allowlist_entries fields are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ip_allowlist_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot_ip_allowlist_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ip_allowlist_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot_ip_allowlist_events is append-only'); END;
"""


class IpAllowlistError(ValueError):
    """Safe secret-free base error for IP allowlist operations."""


class IpAllowlistValidationError(IpAllowlistError):
    """Invalid tenant/network/label/enabled/actor/id/query input (no echo)."""


class IpAllowlistSecretError(IpAllowlistValidationError):
    """Label looks secret-bearing and is refused without echoing input."""


class IpAllowlistConflictError(IpAllowlistError):
    """Canonical network already exists for the caller tenant."""


class IpAllowlistNotFoundError(IpAllowlistError):
    """Generic own-tenant entry not-found error (foreign/missing alike)."""


class IpAllowlistLimitError(IpAllowlistError):
    """Tenant allowlist entry count limit reached."""


class IpAllowlistStorageError(IpAllowlistError):
    """Private SQLite storage unavailable/closed/no entry id allocatable."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise IpAllowlistValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise IpAllowlistValidationError('tenant_id is invalid')
    return tenant_id


def _clean_label(label):
    if not isinstance(label, str):
        raise IpAllowlistValidationError('label is invalid')
    cleaned = label.strip()
    if (not cleaned or len(cleaned) > MAX_LABEL_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise IpAllowlistValidationError('label is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise IpAllowlistSecretError('label must not contain secret-like values')
    return cleaned


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise IpAllowlistValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise IpAllowlistValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_entry_id(entry_id):
    if (not isinstance(entry_id, str)
            or _ENTRY_ID_RE.fullmatch(entry_id) is None):
        raise IpAllowlistValidationError('entry_id is invalid')
    return entry_id


def _parse_network(value):
    message = 'network must be a valid IPv4 or IPv6 address or CIDR'
    if (not isinstance(value, str) or not value
            or len(value) > MAX_NETWORK_LENGTH):
        raise IpAllowlistValidationError(message)
    if any(ord(char) <= 32 or ord(char) >= 127 or char == '%'
           for char in value):
        raise IpAllowlistValidationError(message)
    address_part, separator, prefix_part = value.partition('/')
    if (not address_part
            or (separator and (
                not prefix_part or not prefix_part.isascii()
                or not prefix_part.isdigit() or len(prefix_part) > 3))):
        raise IpAllowlistValidationError(message)
    try:
        return ipaddress.ip_network(value, strict=True)
    except ValueError:
        raise IpAllowlistValidationError(message) from None


def _parse_client_ip(value):
    message = 'client_ip must be a valid IPv4 or IPv6 address'
    if (not isinstance(value, str) or not value
            or len(value) > MAX_CLIENT_IP_LENGTH):
        raise IpAllowlistValidationError(message)
    if any(ord(char) <= 32 or ord(char) >= 127 or char == '%'
           for char in value):
        raise IpAllowlistValidationError(message)
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        raise IpAllowlistValidationError(message) from None


def _validate_enabled(enabled, *, allow_none=False):
    if allow_none and enabled is None:
        return None
    if type(enabled) is not bool:
        raise IpAllowlistValidationError('enabled must be a boolean')
    return enabled


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise IpAllowlistValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise IpAllowlistValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise IpAllowlistValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise IpAllowlistValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise IpAllowlistValidationError(label) from None
    else:
        raise IpAllowlistValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise IpAllowlistValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class IpAllowlistStore:
    """Private SQLite-backed tenant-scoped IP allowlist registry and audit."""

    def __init__(self, path, *, now=None,
                 max_entries_per_tenant=DEFAULT_MAX_ENTRIES_PER_TENANT,
                 id_generator=None):
        if (type(max_entries_per_tenant) is not int
                or not 1 <= max_entries_per_tenant
                <= HARD_MAX_ENTRIES_PER_TENANT):
            raise IpAllowlistValidationError(
                'max_entries_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ENTRIES_PER_TENANT}')
        if now is not None and not callable(now):
            raise IpAllowlistValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise IpAllowlistValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self.max_entries_per_tenant = max_entries_per_tenant
        self._id_generator = id_generator
        self._lock = threading.RLock()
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
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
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
            raise IpAllowlistStorageError(
                'IP allowlist storage unavailable') from None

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
            raise IpAllowlistStorageError('IP allowlist storage is closed')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_iso(self):
        try:
            raw = self._now()
        except Exception:
            raise IpAllowlistError('IP allowlist clock is invalid') from None
        try:
            return _iso(_coerce_instant(raw, 'IP allowlist clock is invalid'))
        except IpAllowlistValidationError:
            raise IpAllowlistError('IP allowlist clock is invalid') from None

    def _resolve_at_iso(self, at):
        if at is None:
            return self._now_iso()
        return _iso(_coerce_instant(
            at, 'at must be a timezone-aware timestamp'))

    @staticmethod
    def _public_entry(row):
        return {
            'tenant_id': row['tenant_id'],
            'entry_id': row['entry_id'],
            'network': row['network'],
            'ip_version': int(row['ip_version']),
            'prefix_length': int(row['prefix_length']),
            'label': row['label'],
            'enabled': bool(row['enabled']),
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    @staticmethod
    def _public_event(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'entry_id': row['entry_id'],
            'action': row['action'],
            'actor': row['actor'],
            'network': row['network'],
            'ip_version': int(row['ip_version']),
            'prefix_length': int(row['prefix_length']),
            'label': row['label'],
            'enabled': bool(row['enabled']),
            'at': row['at'],
        }

    def _fetch_entry_locked(self, tenant_id, entry_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ENTRIES_TABLE}'
                ' WHERE tenant_id=? AND entry_id=?',
                (tenant_id, entry_id)).fetchone()
        except sqlite3.Error:
            raise IpAllowlistStorageError(
                'IP allowlist storage unavailable') from None

    def _append_event_locked(self, tenant_id, entry_id, action, actor,
                             network, ip_version, prefix_length, label,
                             enabled, at):
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, entry_id, action, actor, network, ip_version,'
            ' prefix_length, label, enabled, at)'
            ' VALUES(?,?,?,?,?,?,?,?,?,?)',
            (tenant_id, entry_id, action, actor, network, int(ip_version),
             int(prefix_length), label, 1 if enabled else 0, at))

    def _allocate_entry_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = ENTRY_ID_PREFIX + secrets.token_hex(ID_BYTES)
            else:
                try:
                    candidate = self._id_generator()
                except Exception:
                    raise IpAllowlistError(
                        'IP allowlist id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _ENTRY_ID_RE.fullmatch(candidate) is None):
                    raise IpAllowlistError(
                        'IP allowlist id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {ENTRIES_TABLE}'
                ' WHERE tenant_id=? AND entry_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise IpAllowlistStorageError(
            'Could not allocate allowlist entry id')

    def add_entry(self, tenant_id, network, label, *, enabled=True,
                  actor=None, **extra):
        """Add one own-tenant IPv4/IPv6 address or CIDR allowlist entry."""
        if extra:
            raise IpAllowlistValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        parsed_network = _parse_network(network)
        label = _clean_label(label)
        enabled = _validate_enabled(enabled)
        actor = _clean_actor(actor)
        canonical_network = str(parsed_network)
        ip_version = parsed_network.version
        prefix_length = parsed_network.prefixlen
        with self._lock:
            self._require_open()
            try:
                at = self._now_iso()
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND network=?',
                    (tenant_id, canonical_network)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise IpAllowlistConflictError(
                        'Allowlist entry already exists')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_entries_per_tenant:
                    self._rollback_quietly()
                    raise IpAllowlistLimitError(
                        'Allowlist entry limit reached')
                entry_id = self._allocate_entry_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {ENTRIES_TABLE}'
                    '(tenant_id, entry_id, network, ip_version,'
                    ' prefix_length, label, enabled, created_at, updated_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?)',
                    (tenant_id, entry_id, canonical_network, ip_version,
                     prefix_length, label, 1 if enabled else 0, at, at))
                self._append_event_locked(
                    tenant_id, entry_id, 'added', actor, canonical_network,
                    ip_version, prefix_length, label, enabled, at)
                self._db.commit()
            except IpAllowlistError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
        return {
            'tenant_id': tenant_id,
            'entry_id': entry_id,
            'network': canonical_network,
            'ip_version': ip_version,
            'prefix_length': prefix_length,
            'label': label,
            'enabled': enabled,
            'created_at': at,
            'updated_at': at,
        }

    def get_entry(self, tenant_id, entry_id):
        """Return own-tenant entry metadata or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_entry_id(entry_id)
        with self._lock:
            self._require_open()
            row = self._fetch_entry_locked(tenant_id, entry_id)
            return None if row is None else self._public_entry(row)

    def list_entries(self, tenant_id, *, enabled=None):
        """List own-tenant entries deterministically, optionally by enabled."""
        tenant_id = _clean_tenant_id(tenant_id)
        enabled = _validate_enabled(enabled, allow_none=True)
        query = (f'SELECT * FROM {ENTRIES_TABLE} WHERE tenant_id=?')
        params = [tenant_id]
        if enabled is not None:
            query += ' AND enabled=?'
            params.append(1 if enabled else 0)
        query += (' ORDER BY ip_version ASC, network ASC,'
                  ' prefix_length ASC, entry_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
        return [self._public_entry(row) for row in rows]

    def remove_entry(self, tenant_id, entry_id, *, actor=None, **extra):
        """Remove one own-tenant entry and append a removed audit snapshot."""
        if extra:
            raise IpAllowlistValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_entry_id(entry_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_entry_locked(tenant_id, entry_id)
                if row is None:
                    self._rollback_quietly()
                    raise IpAllowlistNotFoundError(
                        'Allowlist entry not found')
                at = self._now_iso()
                cursor = self._db.execute(
                    f'DELETE FROM {ENTRIES_TABLE}'
                    ' WHERE tenant_id=? AND entry_id=?',
                    (tenant_id, entry_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise IpAllowlistNotFoundError(
                        'Allowlist entry not found')
                self._append_event_locked(
                    tenant_id, entry_id, 'removed', actor, row['network'],
                    int(row['ip_version']), int(row['prefix_length']),
                    row['label'], bool(row['enabled']), at)
                self._db.commit()
            except IpAllowlistError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
            return self._public_entry(row)

    def set_entry_enabled(self, tenant_id, entry_id, enabled, *,
                          actor=None, **extra):
        """Enable/disable own-tenant entry; same-state calls are idempotent."""
        if extra:
            raise IpAllowlistValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_entry_id(entry_id)
        enabled = _validate_enabled(enabled)
        actor = _clean_actor(actor)
        return self._set_entry_enabled(
            tenant_id, entry_id, enabled, actor)

    def _set_entry_enabled(self, tenant_id, entry_id, enabled, actor):
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_entry_locked(tenant_id, entry_id)
                if row is None:
                    self._rollback_quietly()
                    raise IpAllowlistNotFoundError(
                        'Allowlist entry not found')
                if bool(row['enabled']) == enabled:
                    self._rollback_quietly()
                    return self._public_entry(row)
                at = self._now_iso()
                cursor = self._db.execute(
                    f'UPDATE {ENTRIES_TABLE}'
                    ' SET enabled=?, updated_at=?'
                    ' WHERE tenant_id=? AND entry_id=?',
                    (1 if enabled else 0, at, tenant_id, entry_id))
                if cursor.rowcount != 1:
                    self._rollback_quietly()
                    raise IpAllowlistNotFoundError(
                        'Allowlist entry not found')
                action = 'enabled' if enabled else 'disabled'
                self._append_event_locked(
                    tenant_id, entry_id, action, actor, row['network'],
                    int(row['ip_version']), int(row['prefix_length']),
                    row['label'], enabled, at)
                self._db.commit()
            except IpAllowlistError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
        updated = self._public_entry(row)
        updated['enabled'] = enabled
        updated['updated_at'] = at
        return updated

    def enable_entry(self, tenant_id, entry_id, *, actor=None, **extra):
        """Enable one own-tenant entry, returning unchanged record if already on."""
        if extra:
            raise IpAllowlistValidationError(
                'Unsupported fields are not accepted')
        return self.set_entry_enabled(
            tenant_id, entry_id, True, actor=actor)

    def disable_entry(self, tenant_id, entry_id, *, actor=None, **extra):
        """Disable one own-tenant entry, returning unchanged record if already off."""
        if extra:
            raise IpAllowlistValidationError(
                'Unsupported fields are not accepted')
        return self.set_entry_enabled(
            tenant_id, entry_id, False, actor=actor)

    def list_events(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only allowlist audit events chronologically."""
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
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
        return [self._public_event(row) for row in rows]

    def list_audit(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_events`` (chronological own-tenant audit history)."""
        return self.list_events(tenant_id, limit=limit, offset=offset)

    def check_access(self, tenant_id, client_ip, *, at=None):
        """Deterministically check a synthetic client IP; fail closed on no policy."""
        tenant_id = _clean_tenant_id(tenant_id)
        address = _parse_client_ip(client_ip)
        explicit_at = None if at is None else _iso(_coerce_instant(
            at, 'at must be a timezone-aware timestamp'))
        with self._lock:
            self._require_open()
            evaluated_at = (self._now_iso() if explicit_at is None
                            else explicit_at)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ENTRIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise IpAllowlistStorageError(
                    'IP allowlist storage unavailable') from None
            total_count = len(rows)
            enabled_rows = [row for row in rows if bool(row['enabled'])]
            matched = None
            if enabled_rows:
                candidates = []
                for row in enabled_rows:
                    if int(row['ip_version']) != address.version:
                        continue
                    try:
                        network = ipaddress.ip_network(
                            row['network'], strict=True)
                    except ValueError:
                        raise IpAllowlistStorageError(
                            'IP allowlist storage unavailable') from None
                    if address in network:
                        candidates.append(row)
                if candidates:
                    candidates.sort(key=lambda row: (
                        -int(row['prefix_length']), row['network'],
                        row['entry_id']))
                    matched = candidates[0]
            allowed = matched is not None
            if allowed:
                reason = 'matched_entry'
            elif total_count == 0:
                reason = 'no_policy'
            elif not enabled_rows:
                reason = 'no_enabled_entries'
            else:
                reason = 'not_allowlisted'
            return {
                'tenant_id': tenant_id,
                'client_ip': str(address),
                'ip_version': address.version,
                'allowed': allowed,
                'decision': 'allowed' if allowed else 'denied',
                'reason': reason,
                'fail_closed': True,
                'matched_entry_id': (None if matched is None
                                     else matched['entry_id']),
                'matched_network': (None if matched is None
                                    else matched['network']),
                'matched_label': None if matched is None else matched['label'],
                'enabled_entry_count': len(enabled_rows),
                'total_entry_count': total_count,
                'evaluated_at': evaluated_at,
            }

    def is_allowed(self, tenant_id, client_ip, *, at=None):
        """Return only the fail-closed allow/deny boolean for one client IP."""
        return bool(self.check_access(
            tenant_id, client_ip, at=at)['allowed'])


PilotIpAllowlist = IpAllowlistStore
PilotIPAllowlist = IpAllowlistStore

"""Tenant-scoped pilot SSO configuration metadata registry (A455, stdlib only).

Audit of existing authentication/configuration code before this module
(2026-12-22):
- ``tenant_auth.py`` stores password hashes, session tokens and a hash-chained
  auth audit; it has no SSO/SAML/OIDC configuration metadata, provider
  lifecycle, attribute-mapping labels or SSO config audit events.
- ``pilot_mfa_totp.py`` (A445) stores per-user TOTP enrolments, recovery-code
  hashes and verification events; it is an authenticator factor, not tenant
  SSO provider configuration metadata.
- ``pilot_config_changes.py`` (A329) manages generic config-change approval/
  denial/rollback proposals; it is not an SSO config registry and is not
  duplicated here.
- ``pilot_invites.py`` (A439), ``pilot_password_resets.py`` (A444),
  ``pilot_api_keys.py`` (A311) and ``pilot_credential_rotation.py`` (A301)
  cover invitations, resets, API keys and rotation flags respectively; none
  holds SSO provider labels, issuer/entity labels or attribute mappings.
- Repo-wide search found no existing ``pilot_sso_config.py``, SSO/SAML/OIDC
  metadata registry or tests; the two target paths were free on origin.

Honesty / metadata-only boundary (metadata labels only):
- This module stores **opaque caller-supplied metadata labels only**. A
  ``provider_label`` must be exactly ``saml`` or ``oidc``. ``issuer_label``
  is a bounded opaque display/filter label, **not** a verified issuer URL or
  entity ID. ``attribute_mappings`` maps bounded opaque attribute labels to
  bounded opaque claim labels; values are never real user claims, emails,
  phone numbers, URLs, certificates, keys or secrets.
- **NO certificates, signing/encryption keys, client secrets, passwords,
  tokens, private keys or secret material exist in the schema or API.**
  Extra fields (for example certificate/private_key/client_secret/metadata_url/
  idp_url/signing_key) are rejected with fixed secret-free errors. Labels
  matching secret-like or PII/URL patterns are rejected, and attribute-mapping
  keys referencing certificates/keys/secrets are rejected.
- **NO real identity-provider call, network request, SAML assertion, OIDC
  discovery, token exchange, login, session, email or SSO validation occurs.**
  Creating or enabling a configuration metadata record does **not** enable
  real SSO and does **not** claim SSO compliance, authentication or
  verification. Every public record carries explicit honesty fields:
  ``record_source='caller_supplied_synthetic'``, ``metadata_only=True``,
  ``labels_only=True``, ``certificates_stored=False``,
  ``secret_material_stored=False``, ``real_idp_calls=0``,
  ``real_sso_claimed=False``, ``external_calls=0`` and a fixed notice.
- No frontend/UI, server, OpenAPI, CLI, deployment, provider, email or
  spending action exists here. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``CONFIGS_TABLE='pilot_sso_configs'``,
  ``EVENTS_TABLE='pilot_sso_config_events'``, ``CONFIG_ID_PREFIX='sso_'``,
  ``CONFIG_ID_PATTERN=r'^sso_[0-9a-f]{24}$'``,
  ``PROVIDER_LABELS=('saml','oidc')``, ``STATUSES=('enabled','disabled')``,
  ``LEGAL_TRANSITIONS={'disabled':('enabled',), 'enabled':('disabled',)}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``, per-tenant caps (1000 default
  / 5000 hard), label/mapping/list bounds, ``REDACTED='[REDACTED]'`` and
  ``SSO_CONFIG_NOTICE``.
- ``PilotSSOConfigRegistry(path, *, now=None, id_generator=None,
  max_configs_per_tenant=1000)`` (aliases ``SSOConfigRegistry``,
  ``PilotSSOConfigStore``, ``SSOConfigStore``) persists tenant configs and
  append-only events in private SQLite table ``pilot_sso_configs`` and
  ``pilot_sso_config_events`` via ``prepare_private_sqlite`` (0600 file/0700
  directory; ``:memory:``; context manager/idempotent close; invalid/empty/
  directory/symlink paths rejected before touching parents; closed stores
  refuse work). Callers may pass a private ``pilot.sqlite3`` path in a future
  wiring lane so backup snapshots include both tables without another DB file.
- ``create_config(tenant_id, *, provider_label, issuer_label,
  attribute_mappings=None, actor=None, at=None, config_id=None, **extra)``
  rejects extra fields fixed ``'Unsupported fields are not accepted'``;
  validates tenant/actor/ids, provider label ``saml``/``oidc``, bounded
  secret/PII-free issuer label (trimmed display + NFKC/casefold filter key),
  bounded mapping labels (optional, default empty; max 64 entries, max key 80
  chars, max value 160 chars; duplicate normalized keys rejected; keys
  referencing certificates/keys/secrets rejected), and one resolved aware UTC
  instant from injected clock or explicit ``at``. Creates an immutable
  ``disabled`` metadata config revision 1 with generated ``sso_<24 hex>`` id
  (8-attempt collision retry) or validated explicit id (same-tenant duplicate
  conflict; same id allowed independently across tenants), per-tenant cap,
  and one ``created`` event atomically. Failures write neither config nor
  event. Public keys: ``config_id``, ``tenant_id``, ``provider_label``,
  ``issuer_label``, ``attribute_mappings``, ``attribute_mapping_count``,
  ``status``, ``is_enabled``, ``is_disabled``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``enabled_at``,
  ``disabled_at``, ``revision``, honesty fields and ``notice``.
- Enabled/disabled lifecycle: initial status is fail-closed ``disabled``.
  ``set_status(tenant_id, config_id, status, *, actor=None, at=None)`` (alias
  ``update_status``) plus ``enable_config``/``disable_config`` validate target/
  actor/time; same current status is an idempotent no-op returning unchanged
  record with no event/revision/timestamp churn; ``disabled -> enabled`` and
  ``enabled -> disabled`` are legal and bump revision, update updated/
  status-changed metadata, set ``enabled_at`` on enable and ``disabled_at`` on
  disable while preserving the prior timestamp for the other state, and
  append one ``status_changed`` event atomically. Invalid targets raise fixed
  validation errors; missing/foreign ids raise generic
  ``SSOConfigNotFoundError('SSO configuration not found')``. Provider/issuer/
  attribute-mapping metadata is immutable after create; SQLite triggers reject
  config DELETE/immutable metadata/no-op-update/non-transition updates and
  event UPDATE/DELETE.
- Reads: ``get_config(tenant_id, config_id)`` (alias ``get``) returns public
  metadata or None for missing/foreign ids; ``list_configs(tenant_id, *,
  provider_label=None, status=None, enabled=None, issuer_label=None,
  limit=200, offset=0)`` (alias ``list``) returns ``{'items','count'}``
  ordered ``created_at DESC, config_id ASC`` with validated provider/status/
  strict-bool enabled/issuer-label filters and strict pagination;
  ``list_events(tenant_id, config_id=None, *, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only events with fixed keys
  ``event_id/tenant_id/config_id/action/actor/at/detail``.
- Strict tenant isolation applies to reads/writes/filters/events. All
  validation/conflict/limit/storage/clock/id-generator errors are fixed
  secret-free subclasses with ``status``/``code`` and never echo raw inputs,
  labels, secrets, PII, URLs or paths. No real IdP/provider/network/email/file
  upload/logging action exists.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

CONFIGS_TABLE = 'pilot_sso_configs'
EVENTS_TABLE = 'pilot_sso_config_events'
CONFIG_ID_PREFIX = 'sso_'
CONFIG_ID_PATTERN = r'^sso_[0-9a-f]{24}$'
PROVIDER_LABELS = ('saml', 'oidc')
STATUSES = ('enabled', 'disabled')
LEGAL_TRANSITIONS = {
    'disabled': ('enabled',),
    'enabled': ('disabled',),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_CONFIGS_PER_TENANT = 1000
HARD_MAX_CONFIGS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_ISSUER_LABEL_CHARS = 160
MAX_ATTRIBUTE_MAPPINGS = 64
MAX_ATTRIBUTE_KEY_CHARS = 80
MAX_ATTRIBUTE_VALUE_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
SSO_CONFIG_NOTICE = (
    'Caller-supplied SSO metadata labels only; no certificate, key, secret, '
    'real identity-provider connection, authentication, SSO validation or '
    'compliance claim.'
)

_CONFIG_ID_RE = re.compile(CONFIG_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'client[_-]?secret|signing[_-]?key|encryption[_-]?key|session|csrf|otp|'
    r'bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE)-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')'
)
_PII_TEXT = re.compile(
    r'(?i)(?:'
    r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}'
    r'|https?://|www\.'
    r'|\b\d{9,}\b'
    r'|\+\d[\d(). -]{7,}\d'
    r'|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}'
    r')'
)
_FORBIDDEN_ATTRIBUTE_PARTS = frozenset({
    'secret', 'password', 'passwd', 'token', 'certificate', 'cert',
    'credential', 'credentials', 'cookie',
})
_FORBIDDEN_ATTRIBUTE_SUBSTRINGS = (
    'private_key', 'privatekey', 'public_key', 'publickey', 'signing_key',
    'signingkey', 'encryption_key', 'encryptionkey', 'api_key', 'apikey',
    'client_secret', 'clientsecret', 'access_key', 'accesskey',
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {CONFIGS_TABLE} (
    tenant_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    provider_label TEXT NOT NULL CHECK(provider_label IN ('saml','oidc')),
    issuer_label TEXT NOT NULL,
    issuer_key TEXT NOT NULL,
    attribute_mappings_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('enabled','disabled')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    enabled_at TEXT,
    disabled_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, config_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_sso_configs_tenant_created
    ON {CONFIGS_TABLE}(tenant_id, created_at DESC, config_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_sso_configs_tenant_filters
    ON {CONFIGS_TABLE}(
        tenant_id, provider_label, status, issuer_key);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_sso_config_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_sso_configs_no_delete
    BEFORE DELETE ON {CONFIGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SSO configurations are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sso_configs_immutable
    BEFORE UPDATE ON {CONFIGS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.config_id IS NOT OLD.config_id
      OR NEW.provider_label IS NOT OLD.provider_label
      OR NEW.issuer_label IS NOT OLD.issuer_label
      OR NEW.issuer_key IS NOT OLD.issuer_key
      OR NEW.attribute_mappings_json IS NOT OLD.attribute_mappings_json
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
    BEGIN SELECT RAISE(ABORT, 'pilot SSO configuration metadata is protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sso_config_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SSO config events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sso_config_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SSO config events are append-only'); END;
"""


class SSOConfigError(ValueError):
    """Fixed, secret-free SSO metadata registry error base."""

    status = 400
    code = 'sso_config_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SSOConfigValidationError(SSOConfigError):
    status = 422
    code = 'sso_config_validation_error'


class SSOConfigNotFoundError(SSOConfigError):
    status = 404
    code = 'sso_config_not_found'


class SSOConfigConflictError(SSOConfigError):
    status = 409
    code = 'sso_config_conflict'


class SSOConfigLimitError(SSOConfigError):
    status = 409
    code = 'sso_config_limit'


class SSOConfigStorageError(SSOConfigError):
    status = 503
    code = 'sso_config_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _contains_secret(value):
    return _SECRET_TEXT.search(value) is not None


def _contains_pii(value):
    return _PII_TEXT.search(value) is not None


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    return ' '.join(normalized.split()).casefold()


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in tenant_id
        )
        or not _valid_utf8(tenant_id)
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise SSOConfigValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SSOConfigValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SSOConfigValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SSOConfigValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _clean_config_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _CONFIG_ID_RE.fullmatch(value) is None
    ):
        raise SSOConfigValidationError('config_id is invalid')
    return value


def _clean_provider_label(value):
    if not isinstance(value, str) or value not in PROVIDER_LABELS:
        raise SSOConfigValidationError(
            'provider_label must be saml or oidc')
    return value


def _clean_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise SSOConfigValidationError(
            'status must be enabled or disabled')
    return value


def _clean_label(value, field, max_chars):
    if not isinstance(value, str) or not value.strip():
        raise SSOConfigValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise SSOConfigValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise SSOConfigValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise SSOConfigValidationError(
            'Labels must not contain secret-like values')
    if _contains_pii(cleaned):
        raise SSOConfigValidationError(
            'Labels must not contain personal or URL-like values')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise SSOConfigValidationError(field + ' is invalid')
    return cleaned, key


def _clean_issuer(value):
    return _clean_label(value, 'issuer_label', MAX_ISSUER_LABEL_CHARS)


def _forbidden_mapping_key(key):
    compact = re.sub(r'[^a-z0-9]+', '_', key).strip('_')
    parts = set(compact.split('_'))
    if parts & _FORBIDDEN_ATTRIBUTE_PARTS:
        return True
    if compact == 'key':
        return True
    return any(token in compact for token in _FORBIDDEN_ATTRIBUTE_SUBSTRINGS)


def _clean_attribute_mappings(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SSOConfigValidationError(
            'attribute_mappings must be a mapping of labels')
    if len(value) > MAX_ATTRIBUTE_MAPPINGS:
        raise SSOConfigValidationError(
            'attribute_mappings must contain at most '
            f'{MAX_ATTRIBUTE_MAPPINGS} entries')
    entries = []
    seen = set()
    for raw_key, raw_value in value.items():
        key_display, key_key = _clean_label(
            raw_key, 'attribute mapping key', MAX_ATTRIBUTE_KEY_CHARS)
        value_display, _value_key = _clean_label(
            raw_value, 'attribute mapping value', MAX_ATTRIBUTE_VALUE_CHARS)
        if _forbidden_mapping_key(key_key):
            raise SSOConfigValidationError(
                'Attribute mapping keys must not reference certificates, '
                'keys or secrets')
        if key_key in seen:
            raise SSOConfigValidationError(
                'attribute_mappings keys must be unique')
        seen.add(key_key)
        entries.append((key_key, key_display, value_display))
    entries.sort(key=lambda item: item[0])
    return {
        key_display: value_display
        for _key_key, key_display, value_display in entries
    }


def _clean_bool_filter(value):
    if type(value) is not bool:
        raise SSOConfigValidationError('enabled must be a boolean')
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise SSOConfigValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SSOConfigValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SSOConfigValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, field='at'):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise SSOConfigValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise SSOConfigValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SSOConfigValidationError(message) from None
        if not math.isfinite(number):
            raise SSOConfigValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SSOConfigValidationError(message) from None
    else:
        raise SSOConfigValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SSOConfigValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SSOConfigValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(
        timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotSSOConfigRegistry:
    """Private SQLite-backed tenant SSO configuration metadata registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_configs_per_tenant=DEFAULT_MAX_CONFIGS_PER_TENANT):
        if now is not None and not callable(now):
            raise SSOConfigValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SSOConfigValidationError('id_generator must be callable')
        if (
            type(max_configs_per_tenant) is not int
            or not 1 <= max_configs_per_tenant
            <= HARD_MAX_CONFIGS_PER_TENANT
        ):
            raise SSOConfigValidationError(
                'max_configs_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CONFIGS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_configs_per_tenant = max_configs_per_tenant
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
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable') from None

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
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable')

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
            raise SSOConfigValidationError(
                'SSO config registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'SSO config registry clock')
        except SSOConfigValidationError:
            raise SSOConfigValidationError(
                'SSO config registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = CONFIG_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(CONFIG_ID_PREFIX)
                except Exception:
                    raise SSOConfigValidationError(
                        'SSO config id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _CONFIG_ID_RE.fullmatch(candidate) is None
                ):
                    raise SSOConfigValidationError(
                        'SSO config id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {CONFIGS_TABLE}'
                    ' WHERE tenant_id=? AND config_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise SSOConfigStorageError(
                    'SSO config registry storage unavailable') from None
            if existing is None:
                return candidate
        raise SSOConfigStorageError(
            'Could not allocate SSO configuration id')

    def _fetch_locked(self, tenant_id, config_id):
        try:
            row = self._db.execute(
                f'SELECT * FROM {CONFIGS_TABLE}'
                ' WHERE tenant_id=? AND config_id=?',
                (tenant_id, config_id)).fetchone()
        except sqlite3.Error:
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable') from None
        return row

    @staticmethod
    def _public(row):
        try:
            mappings = json.loads(row['attribute_mappings_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable') from None
        if not isinstance(mappings, dict):
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable')
        status = row['status']
        return {
            'config_id': row['config_id'],
            'tenant_id': row['tenant_id'],
            'provider_label': row['provider_label'],
            'issuer_label': row['issuer_label'],
            'attribute_mappings': mappings,
            'attribute_mapping_count': len(mappings),
            'status': status,
            'is_enabled': status == 'enabled',
            'is_disabled': status == 'disabled',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'enabled_at': row['enabled_at'],
            'disabled_at': row['disabled_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'metadata_only': True,
            'labels_only': True,
            'certificates_stored': False,
            'secret_material_stored': False,
            'real_idp_calls': 0,
            'real_sso_claimed': False,
            'external_calls': 0,
            'notice': SSO_CONFIG_NOTICE,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'config_id': row['config_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, config_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,config_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, config_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise SSOConfigStorageError(
                'SSO config registry storage unavailable') from None

    def create_config(self, tenant_id, *, provider_label, issuer_label,
                      attribute_mappings=None, actor=None, at=None,
                      config_id=None, **extra):
        if extra:
            raise SSOConfigValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        provider_label = _clean_provider_label(provider_label)
        issuer_display, issuer_key = _clean_issuer(issuer_label)
        mappings = _clean_attribute_mappings(attribute_mappings)
        mappings_json = _canonical_json(mappings)
        actor = _clean_actor(actor)
        explicit_id = (
            None if config_id is None else _clean_config_id(config_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {CONFIGS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_configs_per_tenant:
                    self._rollback_quietly()
                    raise SSOConfigLimitError(
                        'SSO configuration limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {CONFIGS_TABLE}'
                        ' WHERE tenant_id=? AND config_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise SSOConfigConflictError(
                            'SSO configuration already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {CONFIGS_TABLE}('
                    'tenant_id, config_id, provider_label, issuer_label, '
                    'issuer_key, attribute_mappings_json, status, created_at, '
                    'created_by, updated_at, updated_by, status_changed_at, '
                    'enabled_at, disabled_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, provider_label, issuer_display,
                        issuer_key, mappings_json, 'disabled', at_iso, actor,
                        at_iso, actor, at_iso, None, None, 1,
                    ),
                )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'provider_label': provider_label,
                        'issuer_label': issuer_display,
                        'attribute_mappings': mappings,
                        'status': 'disabled',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise SSOConfigStorageError(
                        'SSO config registry storage unavailable')
                self._db.commit()
            except SSOConfigError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SSOConfigStorageError(
                    'SSO config registry storage unavailable') from None
            return self._public(row)

    def set_status(self, tenant_id, config_id, status, *, actor=None,
                   at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        config_id = _clean_config_id(config_id)
        target = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, config_id)
                if row is None:
                    self._rollback_quietly()
                    raise SSOConfigNotFoundError(
                        'SSO configuration not found')
                current = row['status']
                if current == target:
                    self._rollback_quietly()
                    return self._public(row)
                revision = int(row['revision']) + 1
                enabled_at = (
                    at_iso if target == 'enabled' else row['enabled_at'])
                disabled_at = (
                    at_iso if target == 'disabled' else row['disabled_at'])
                self._db.execute(
                    f'UPDATE {CONFIGS_TABLE} SET status=?, revision=?, '
                    'updated_at=?, updated_by=?, status_changed_at=?, '
                    'enabled_at=?, disabled_at=? '
                    'WHERE tenant_id=? AND config_id=? AND status=?',
                    (
                        target, revision, at_iso, actor, at_iso, enabled_at,
                        disabled_at, tenant_id, config_id, current,
                    ),
                )
                self._append_event_locked(
                    tenant_id, config_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': target,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, config_id)
                if updated is None:
                    raise SSOConfigStorageError(
                        'SSO config registry storage unavailable')
                self._db.commit()
            except SSOConfigError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SSOConfigStorageError(
                    'SSO config registry storage unavailable') from None
            return self._public(updated)

    update_status = set_status

    def enable_config(self, tenant_id, config_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, config_id, 'enabled', actor=actor, at=at)

    def disable_config(self, tenant_id, config_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, config_id, 'disabled', actor=actor, at=at)

    def get_config(self, tenant_id, config_id):
        tenant_id = _clean_tenant_id(tenant_id)
        config_id = _clean_config_id(config_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, config_id)
            return None if row is None else self._public(row)

    get = get_config

    def list_configs(self, tenant_id, *, provider_label=None, status=None,
                     enabled=None, issuer_label=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if provider_label is not None:
            clauses.append('provider_label=?')
            params.append(_clean_provider_label(provider_label))
        if status is not None:
            clauses.append('status=?')
            params.append(_clean_status(status))
        if enabled is not None:
            enabled = _clean_bool_filter(enabled)
            clauses.append('status=?')
            params.append('enabled' if enabled else 'disabled')
        if issuer_label is not None:
            _display, issuer_key = _clean_issuer(issuer_label)
            clauses.append('issuer_key=?')
            params.append(issuer_key)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {CONFIGS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, config_id ASC LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SSOConfigStorageError(
                    'SSO config registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    list = list_configs

    def list_events(self, tenant_id, config_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if config_id is not None:
            clauses.append('config_id=?')
            params.append(_clean_config_id(config_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SSOConfigStorageError(
                    'SSO config registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


SSOConfigRegistry = PilotSSOConfigRegistry
PilotSSOConfigStore = PilotSSOConfigRegistry
SSOConfigStore = PilotSSOConfigRegistry

__all__ = [
    'CONFIGS_TABLE', 'EVENTS_TABLE', 'CONFIG_ID_PREFIX', 'CONFIG_ID_PATTERN',
    'PROVIDER_LABELS', 'STATUSES', 'LEGAL_TRANSITIONS', 'EVENT_ACTIONS',
    'RECORD_SOURCE', 'DEFAULT_MAX_CONFIGS_PER_TENANT',
    'HARD_MAX_CONFIGS_PER_TENANT', 'MAX_TENANT_ID_LENGTH',
    'MAX_ISSUER_LABEL_CHARS', 'MAX_ATTRIBUTE_MAPPINGS',
    'MAX_ATTRIBUTE_KEY_CHARS', 'MAX_ATTRIBUTE_VALUE_CHARS', 'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT', 'MAX_LIST_LIMIT', 'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS', 'REDACTED', 'SSO_CONFIG_NOTICE',
    'SSOConfigError', 'SSOConfigValidationError', 'SSOConfigNotFoundError',
    'SSOConfigConflictError', 'SSOConfigLimitError',
    'SSOConfigStorageError', 'PilotSSOConfigRegistry', 'SSOConfigRegistry',
    'PilotSSOConfigStore', 'SSOConfigStore',
]

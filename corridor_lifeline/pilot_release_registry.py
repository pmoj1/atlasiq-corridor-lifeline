"""Tenant-scoped pilot release registry backend (A456, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_feature_flags.py`` (A314) stores per-tenant boolean flag overrides
  with an allowlist and append-only change audit; no release version/channel
  records or draft/approved/rolled_back lifecycle with rollback target.
- ``pilot_config_changes.py`` (A329) stores config-key/value change proposals
  with approval and rollback; it is a config-value workflow, not a release
  registry with version/channel labels, notes label and rollback-target
  version label.
- ``pilot_env_promotion.py`` (A343) stores sandbox/staging/production
  environment-promotion approvals with checklist attestations; it is not a
  release-version/channel registry and duplicates no deployment action.
- ``pilot_api_versioning.py`` (A323) tracks API version deprecation/sunset and
  compatibility headers, not tenant release drafts/approvals/rollbacks.
- ``tenant_audit.py`` (A293), ``pilot_deletion_requests.py`` (A326),
  ``pilot_export_requests.py`` (A330), ``pilot_legal_holds.py`` (A342) and the
  recent tenant registry modules share established private-SQLite 0600/0700
  patterns, bounded secret/PII-free labels, injected UTC timestamps, append-only
  audit events and fixed secret-free errors. Repo-wide grep found no release
  registry capability and suggested NEW paths
  ``corridor_lifeline/pilot_release_registry.py`` and
  ``tests/test_pilot_release_registry.py`` were absent. A456 adds ONE new
  standalone module + NEW synthetic tests; no ``mining_server.py``, OpenAPI,
  CLI, sibling module/file/row or frontend/UI/styles/templates is edited.

Honesty boundary (labels only; no deployment performed or claimed):
Every version/channel/notes/rollback-target label, actor and timestamp is
caller-supplied synthetic input. This module stores label-only release
metadata and local deterministic lifecycle/audit state only. It NEVER deploys,
publishes, rolls back, builds, uploads, signs, promotes environments, contacts
providers, reads secrets or makes external calls. There are no customer,
contact, email, phone, address, price, cost, currency, licence, credential,
free-text-note or secret columns; ``notes_label`` is a bounded opaque label,
not free text. Every public record carries ``record_source=
'caller_supplied_synthetic'``, ``labels_only=True``, ``deployment_performed=
False``, ``deployment_claimed=False``, ``real_release_verified=False`` and
``external_calls=0``. Synthetic local SQLite fixtures only. **NOT YET READY
FOR PILOTS** retained.

Public contract:
- Constants: ``RECORDS_TABLE='pilot_release_registry'``,
  ``EVENTS_TABLE='pilot_release_events'``,
  ``RELEASE_ID_PREFIX='rel_'``, ``RELEASE_ID_PATTERN=r'^rel_[0-9a-f]{24}$'``,
  ``CHANNELS=('internal','pilot','production')``,
  ``STATUSES=('draft','approved','rolled_back')``,
  ``LEGAL_TRANSITIONS={'draft':('approved',),'approved':('rolled_back',),
  'rolled_back':()}``,
  ``EVENT_ACTIONS=('created','approved','rolled_back')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_RELEASES_PER_TENANT=5000``,
  ``HARD_MAX_RELEASES_PER_TENANT=20000``, label/actor/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotReleaseRegistry(path, *, now=None, id_generator=None,
  max_releases_per_tenant=5000)`` (aliases ``ReleaseRegistry``,
  ``PilotReleaseStore``, ``ReleaseStore``) stores own-tenant release records
  and append-only audit events in private SQLite tables
  ``pilot_release_registry`` and ``pilot_release_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Future
  coordinated wiring should pass the existing private ``pilot.sqlite3`` path
  so existing backup/restore snapshots include both tables without a new DB.
  SQLite triggers reject DELETE and every record UPDATE except legal status
  transitions preserving immutable identity/version/channel/notes/created
  fields with revision +1 and nondecreasing updated/status-change timestamps;
  event rows reject UPDATE/DELETE (append-only immutable/retained).
- ``create_release(tenant_id, *, version_label, channel, notes_label, actor=
  None, at=None, release_id=None, **extra)`` validates clean trimmed UTF-8/
  control-free secret/PII-free bounded labels (max 160; email/phone/URL/secret
  patterns rejected), strict ``channel`` in ``internal``/``pilot``/``production``,
  bounded actor (default ``system``; secret/PII/URL-like actor stored
  ``[REDACTED]``), injected clock/explicit aware ``at`` and optional explicit
  ``rel_<24hex>`` id. Extra fields are rejected with fixed ``Unsupported fields
  are not accepted``. Generates ``rel_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry.
  Same-tenant duplicate release id or ``(channel, version_label)`` raises
  ``ReleaseConflictError`` with no mutation; same version/channel labels may
  exist independently across tenants; per-tenant total cap enforced
  transactionally. Atomically creates one ``draft`` record (revision 1) plus
  one ``created`` event; failures write neither record nor event. Public keys:
  ``release_id``, ``tenant_id``, ``version_label``, ``channel``, ``status``,
  ``is_draft``, ``is_approved``, ``is_rolled_back``, ``notes_label``,
  ``rollback_target_version_label``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``approved_at``,
  ``approved_by``, ``rolled_back_at``, ``rolled_back_by``, ``revision``,
  ``record_source``, ``labels_only=True``, ``deployment_performed=False``,
  ``deployment_claimed=False``, ``real_release_verified=False`` and
  ``external_calls=0``.
- Lifecycle: initial ``draft``; legal transitions only ``draft -> approved``
  (``approve_release(tenant_id, release_id, *, actor=None, at=None, **extra)``)
  and ``approved -> rolled_back`` (``rollback_release(tenant_id, release_id,
  *, rollback_target_version_label, actor=None, at=None, **extra)``), where
  rollback requires a bounded secret/PII-free caller-supplied target version
  label. ``rolled_back`` is terminal; same/illegal transitions raise fixed
  ``ReleaseStateError('Invalid release status transition')`` with no mutation;
  update timestamps before previous updated/status_changed raise fixed
  ``ReleaseStateError('Release update time cannot precede the previous update')``.
  Each transition increments revision, updates updated/status-changed and
  approved/rolled-back metadata, stores rollback target version label/key on
  rollback and atomically appends one ``approved``/``rolled_back`` event.
  Missing/foreign ids raise generic ``ReleaseNotFoundError('Release record not
  found')``.
- Queries/history: ``get_release(tenant_id, release_id)`` returns own public
  record or ``None`` foreign/missing. ``list_releases(tenant_id, *, status=
  None, channel=None, version_label=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered ``created_at DESC, release_id ASC`` with
  validated filters and strict bounded pagination. ``rollups(tenant_id)``
  returns deterministic tenant_id/total/by_status/by_channel/
  by_channel_status/rolled_back_with_target counts; wrappers ``status_rollup``
  and ``channel_rollup`` expose subsets. ``list_events(tenant_id, *,
  release_id=None, action=None, limit=200, offset=0)`` (aliases ``list_history``
  and ``list_audit``) returns chronological own-tenant append-only events
  ``event_id/tenant_id/release_id/action/actor/at/detail`` with strict
  filters/pagination; detail is structural labels/status/revision only.
- Strict tenant isolation and fixed secret-free errors for validation/secret/
  PII/conflict/notfound/state/limit/storage/clock/id-generator cases; never
  echoes raw inputs, ids, labels, secrets or paths. Imports only stdlib plus
  existing ``tenant_auth.prepare_private_sqlite``; no network, deployment,
  DNS, email, provider, secret or external call occurs. Synthetic data only;
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .tenant_auth import prepare_private_sqlite

RECORDS_TABLE = 'pilot_release_registry'
EVENTS_TABLE = 'pilot_release_events'
RELEASE_ID_PREFIX = 'rel_'
RELEASE_ID_PATTERN = r'^rel_[0-9a-f]{24}$'
CHANNELS = ('internal', 'pilot', 'production')
STATUSES = ('draft', 'approved', 'rolled_back')
LEGAL_TRANSITIONS = {
    'draft': ('approved',),
    'approved': ('rolled_back',),
    'rolled_back': (),
}
EVENT_ACTIONS = ('created', 'approved', 'rolled_back')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_RELEASES_PER_TENANT = 5000
HARD_MAX_RELEASES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied release version/channel/notes/rollback-target '
    'labels only; not a real deployment, publication, rollback, build, '
    'promotion, certification, approval or operational release.'
)

_RELEASE_ID_RE = re.compile(RELEASE_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|'
    r'(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d(?:[\s().-]*\d){8,}'
    r'|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_release_registry (
    tenant_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    version_label TEXT NOT NULL,
    version_key TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('internal','pilot','production')),
    notes_label TEXT NOT NULL,
    notes_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','approved','rolled_back')),
    rollback_target_version_label TEXT,
    rollback_target_version_key TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    approved_by TEXT,
    approved_at TEXT,
    rolled_back_by TEXT,
    rolled_back_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, release_id),
    UNIQUE(tenant_id, channel, version_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_release_registry_tenant_created
    ON pilot_release_registry(tenant_id, created_at DESC, release_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_release_registry_tenant_channel
    ON pilot_release_registry(tenant_id, channel, status, release_id);
CREATE TABLE IF NOT EXISTS pilot_release_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','approved','rolled_back')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_release_events_tenant
    ON pilot_release_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_release_registry_no_delete
    BEFORE DELETE ON pilot_release_registry
    BEGIN SELECT RAISE(ABORT, 'pilot release records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_release_registry_lifecycle_only
    BEFORE UPDATE ON pilot_release_registry
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.release_id = OLD.release_id
        AND NEW.version_label = OLD.version_label
        AND NEW.version_key = OLD.version_key
        AND NEW.channel = OLD.channel
        AND NEW.notes_label = OLD.notes_label
        AND NEW.notes_key = OLD.notes_key
        AND NEW.created_by = OLD.created_by
        AND NEW.created_at = OLD.created_at
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'draft'
             AND NEW.status = 'approved'
             AND NEW.approved_at IS NOT NULL
             AND NEW.approved_by IS NOT NULL
             AND NEW.rolled_back_at IS NULL
             AND NEW.rolled_back_by IS NULL
             AND NEW.rollback_target_version_label IS NULL
             AND NEW.rollback_target_version_key IS NULL)
            OR
            (OLD.status = 'approved'
             AND NEW.status = 'rolled_back'
             AND NEW.approved_at = OLD.approved_at
             AND NEW.approved_by = OLD.approved_by
             AND NEW.rolled_back_at IS NOT NULL
             AND NEW.rolled_back_by IS NOT NULL
             AND NEW.rollback_target_version_label IS NOT NULL
             AND NEW.rollback_target_version_key IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot release records only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_release_events_no_update
    BEFORE UPDATE ON pilot_release_events
    BEGIN SELECT RAISE(ABORT, 'pilot release events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_release_events_no_delete
    BEFORE DELETE ON pilot_release_events
    BEGIN SELECT RAISE(ABORT, 'pilot release events are append-only'); END;
"""


class ReleaseRegistryError(ValueError):
    """Fixed, secret-free release registry error base."""

    status = 400
    code = 'release_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ReleaseValidationError(ReleaseRegistryError):
    status = 422
    code = 'release_validation_error'


class ReleaseSecretError(ReleaseValidationError):
    code = 'release_secret_error'


class ReleasePIIError(ReleaseValidationError):
    code = 'release_pii_error'


class ReleaseNotFoundError(ReleaseRegistryError):
    status = 404
    code = 'release_not_found'


class ReleaseConflictError(ReleaseRegistryError):
    status = 409
    code = 'release_conflict'


class ReleaseStateError(ReleaseRegistryError):
    status = 409
    code = 'release_state_error'


class ReleaseLimitError(ReleaseRegistryError):
    status = 409
    code = 'release_limit_error'


class ReleaseStorageError(ReleaseRegistryError):
    status = 503
    code = 'release_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(
        _SECRET_TEXT.search(value)
        or _PII_TEXT.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise ReleaseValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ReleaseSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise ReleasePIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ReleaseValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ReleaseValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ReleaseValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ReleaseValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise ReleaseSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise ReleasePIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise ReleaseValidationError(label + ' is invalid')
    return cleaned, key


def _clean_release_id(release_id):
    if (not isinstance(release_id, str)
            or _RELEASE_ID_RE.fullmatch(release_id) is None):
        raise ReleaseValidationError('release_id is invalid')
    return release_id


def _validate_channel(value):
    if not isinstance(value, str) or value not in CHANNELS:
        raise ReleaseValidationError(
            'channel must be one of: ' + ', '.join(CHANNELS))
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ReleaseValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ReleaseValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ReleaseValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ReleaseValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ReleaseValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ReleaseValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ReleaseValidationError(
            'offset must be an integer from 0 to %d' % MAX_LIST_OFFSET)
    return limit, offset


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotReleaseRegistry:
    """Private SQLite-backed tenant release registry with append-only audit."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_releases_per_tenant=DEFAULT_MAX_RELEASES_PER_TENANT):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ReleaseValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ReleaseValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ReleaseValidationError('id_generator must be callable')
        if (type(max_releases_per_tenant) is not int
                or not 1 <= max_releases_per_tenant
                <= HARD_MAX_RELEASES_PER_TENANT):
            raise ReleaseValidationError(
                'max_releases_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_RELEASES_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_releases_per_tenant = max_releases_per_tenant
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
            raise ReleaseStorageError(
                'Release registry storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ReleaseStorageError('Release registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_moment(self, at):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise ReleaseRegistryError('Release clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ReleaseRegistryError('Release clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise ReleaseValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_release_id(self):
        if self._id_generator is None:
            return RELEASE_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(RELEASE_ID_PREFIX)
        except Exception:
            raise ReleaseRegistryError(
                'Release id generator is invalid') from None
        if (not isinstance(value, str)
                or _RELEASE_ID_RE.fullmatch(value) is None):
            raise ReleaseRegistryError('Release id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, release_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND release_id=?',
                (tenant_id, release_id)).fetchone()
        except sqlite3.Error:
            raise ReleaseStorageError(
                'Release registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, release_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,release_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, release_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ReleaseStorageError(
                'Release registry storage unavailable') from None

    @staticmethod
    def _public_record(row):
        status = row['status']
        if status not in STATUSES:
            raise ReleaseStorageError('Release registry storage unavailable')
        return {
            'release_id': row['release_id'],
            'tenant_id': row['tenant_id'],
            'version_label': row['version_label'],
            'channel': row['channel'],
            'status': status,
            'is_draft': status == 'draft',
            'is_approved': status == 'approved',
            'is_rolled_back': status == 'rolled_back',
            'notes_label': row['notes_label'],
            'rollback_target_version_label':
                row['rollback_target_version_label'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'approved_at': row['approved_at'],
            'approved_by': row['approved_by'],
            'rolled_back_at': row['rolled_back_at'],
            'rolled_back_by': row['rolled_back_by'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'deployment_performed': False,
            'deployment_claimed': False,
            'real_release_verified': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ReleaseStorageError(
                'Release registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ReleaseStorageError(
                'Release registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'release_id': row['release_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_release(self, tenant_id, *, version_label, channel,
                       notes_label, actor=None, at=None, release_id=None,
                       **extra):
        """Create one own-tenant draft release record + created event."""
        if extra:
            raise ReleaseValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        version_label, version_key = _clean_label(
            version_label, 'version_label')
        channel = _validate_channel(channel)
        notes_label, notes_key = _clean_label(notes_label, 'notes_label')
        actor = _clean_actor(actor)
        explicit_id = release_id is not None
        if explicit_id:
            release_id = _clean_release_id(release_id)
        detail = {
            'version_label': version_label,
            'channel': channel,
            'notes_label': notes_label,
            'status': 'draft',
            'revision': 1,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (release_id if explicit_id
                             else self._new_release_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) + 1 > self.max_releases_per_tenant:
                        raise ReleaseLimitError(
                            'Release record limit reached for this tenant')
                    existing = self._fetch_locked(self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ReleaseConflictError(
                                'Release record already exists')
                        continue
                    duplicate = self._db.execute(
                        'SELECT 1 FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=? AND channel=? AND version_key=?',
                        (tenant_id, channel, version_key)).fetchone()
                    if duplicate is not None:
                        raise ReleaseConflictError(
                            'Release version already exists for this channel')
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,release_id,version_label,version_key,'
                        'channel,notes_label,notes_key,status,'
                        'rollback_target_version_label,'
                        'rollback_target_version_key,created_by,created_at,'
                        'updated_by,updated_at,status_changed_at,approved_by,'
                        'approved_at,rolled_back_by,rolled_back_at,revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,?,?,?,?,?,NULL,NULL,'
                        'NULL,NULL,1)',
                        (tenant_id, candidate, version_label, version_key,
                         channel, notes_label, notes_key, 'draft', actor,
                         stamp, actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise ReleaseStorageError(
                            'Release registry storage unavailable')
                    return self._public_record(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ReleaseConflictError(
                            'Release record already exists') from None
                    raise ReleaseConflictError(
                        'Release version already exists for this channel') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ReleaseStorageError(
                        'Release registry storage unavailable') from None
                except ReleaseRegistryError:
                    self._rollback_quietly()
                    raise
            raise ReleaseStorageError('Could not allocate release id')

    def get_release(self, tenant_id, release_id):
        """Return one own-tenant public release or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        release_id = _clean_release_id(release_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, release_id)
            return None if row is None else self._public_record(row)

    def approve_release(self, tenant_id, release_id, *, actor=None, at=None,
                        **extra):
        """Apply draft -> approved and append one approved event."""
        if extra:
            raise ReleaseValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        release_id = _clean_release_id(release_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, release_id)
                if row is None:
                    raise ReleaseNotFoundError('Release record not found')
                old_status = row['status']
                new_status = 'approved'
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ReleaseStateError(
                        'Invalid release status transition')
                if stamp < row['updated_at'] or stamp < row['status_changed_at']:
                    raise ReleaseStateError(
                        'Release update time cannot precede the previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' approved_at=?, approved_by=?'
                    ' WHERE tenant_id=? AND release_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, stamp, actor,
                     tenant_id, release_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ReleaseStorageError(
                        'Release registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, release_id, 'approved', actor, stamp,
                    {'from_status': old_status, 'to_status': new_status,
                     'revision': revision})
                updated = self._fetch_locked(self._db, tenant_id, release_id)
                self._db.commit()
                if updated is None:
                    raise ReleaseStorageError(
                        'Release registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ReleaseStorageError(
                    'Release registry storage unavailable') from None
            except ReleaseRegistryError:
                self._rollback_quietly()
                raise

    def rollback_release(self, tenant_id, release_id, *,
                         rollback_target_version_label, actor=None, at=None,
                         **extra):
        """Apply approved -> rolled_back with a required target version label."""
        if extra:
            raise ReleaseValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        release_id = _clean_release_id(release_id)
        target_label, target_key = _clean_label(
            rollback_target_version_label, 'rollback_target_version_label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, release_id)
                if row is None:
                    raise ReleaseNotFoundError('Release record not found')
                old_status = row['status']
                new_status = 'rolled_back'
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ReleaseStateError(
                        'Invalid release status transition')
                if stamp < row['updated_at'] or stamp < row['status_changed_at']:
                    raise ReleaseStateError(
                        'Release update time cannot precede the previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' rolled_back_at=?, rolled_back_by=?,'
                    ' rollback_target_version_label=?,'
                    ' rollback_target_version_key=?'
                    ' WHERE tenant_id=? AND release_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, stamp, actor,
                     target_label, target_key, tenant_id, release_id,
                     old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ReleaseStorageError(
                        'Release registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, release_id, 'rolled_back', actor,
                    stamp, {'from_status': old_status, 'to_status': new_status,
                            'rollback_target_version_label': target_label,
                            'revision': revision})
                updated = self._fetch_locked(self._db, tenant_id, release_id)
                self._db.commit()
                if updated is None:
                    raise ReleaseStorageError(
                        'Release registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ReleaseStorageError(
                    'Release registry storage unavailable') from None
            except ReleaseRegistryError:
                self._rollback_quietly()
                raise

    def list_releases(self, tenant_id, *, status=None, channel=None,
                      version_label=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant releases newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        if channel is not None:
            channel = _validate_channel(channel)
        version_key = None
        if version_label is not None:
            version_key = _clean_label(version_label, 'version_label')[1]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('channel', channel),
                ('version_key', version_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, release_id ASC LIMIT ? OFFSET ?',
                    params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise ReleaseStorageError(
                    'Release registry storage unavailable') from None
            cards = [self._public_record(row) for row in rows]
            return {'items': cards, 'count': len(cards)}

    def rollups(self, tenant_id):
        """Return deterministic status/channel rollups for one tenant."""
        tenant_id = _clean_tenant_id(tenant_id)
        by_status = {name: 0 for name in STATUSES}
        by_channel = {name: 0 for name in CHANNELS}
        by_channel_status = {
            channel: {status: 0 for status in STATUSES}
            for channel in CHANNELS
        }
        rolled_back_with_target = 0
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT channel, status, rollback_target_version_label'
                    ' FROM ' + RECORDS_TABLE + ' WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ReleaseStorageError(
                    'Release registry storage unavailable') from None
            total = 0
            for row in rows:
                status = row['status']
                channel = row['channel']
                if status not in by_status or channel not in by_channel:
                    raise ReleaseStorageError(
                        'Release registry storage unavailable')
                total += 1
                by_status[status] += 1
                by_channel[channel] += 1
                by_channel_status[channel][status] += 1
                if (status == 'rolled_back'
                        and row['rollback_target_version_label'] is not None):
                    rolled_back_with_target += 1
            return {
                'tenant_id': tenant_id,
                'total': total,
                'by_status': by_status,
                'by_channel': by_channel,
                'by_channel_status': by_channel_status,
                'rolled_back_with_target': rolled_back_with_target,
            }

    def status_rollup(self, tenant_id):
        result = self.rollups(tenant_id)
        return {
            'tenant_id': result['tenant_id'],
            'total': result['total'],
            'by_status': result['by_status'],
            'rolled_back_with_target': result['rolled_back_with_target'],
        }

    def channel_rollup(self, tenant_id):
        result = self.rollups(tenant_id)
        return {
            'tenant_id': result['tenant_id'],
            'total': result['total'],
            'by_channel': result['by_channel'],
            'by_channel_status': result['by_channel_status'],
        }

    def list_events(self, tenant_id, *, release_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only release events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if release_id is not None:
            release_id = _clean_release_id(release_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if release_id is not None:
            clauses.append('release_id=?')
            params.append(release_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise ReleaseStorageError(
                    'Release registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ReleaseRegistry = PilotReleaseRegistry
PilotReleaseStore = PilotReleaseRegistry
ReleaseStore = PilotReleaseRegistry

__all__ = [
    'CHANNELS',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_RELEASES_PER_TENANT',
    'EVENT_ACTIONS',
    'EVENTS_TABLE',
    'HARD_MAX_RELEASES_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'PilotReleaseRegistry',
    'PilotReleaseStore',
    'RECORDS_TABLE',
    'RECORD_SOURCE',
    'REDACTED',
    'RELEASE_ID_PATTERN',
    'RELEASE_ID_PREFIX',
    'ReleaseConflictError',
    'ReleaseLimitError',
    'ReleaseNotFoundError',
    'ReleasePIIError',
    'ReleaseRegistry',
    'ReleaseRegistryError',
    'ReleaseSecretError',
    'ReleaseStateError',
    'ReleaseStorageError',
    'ReleaseStore',
    'ReleaseValidationError',
    'STATUSES',
]

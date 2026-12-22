"""Tenant-scoped pilot change-freeze registry backend (A458, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_maintenance_windows.py`` (A340) stores tenant-wide recurring/one-off
  UTC maintenance windows (weekday/minute schedules, enabled flag, overlap and
  next-window evaluation). It has no change-freeze start/end UTC window labels,
  reason label, scheduled/active/lifted lifecycle, lifted-window handling or
  is-frozen-at-instant query.
- ``pilot_config_changes.py`` (A329) stores config-key/value change proposals
  with approvals and rollback; it is a config-value approval workflow, not a
  change-freeze window calendar.
- ``pilot_release_registry.py`` (A456) stores release version/channel records
  with draft/approved/rolled_back lifecycle; it is not a freeze-window registry
  and has no time-window overlap or is-frozen query.
- ``pilot_business_calendar.py`` (A378), ``pilot_delivery_windows.py`` (A352)
  and ``pilot_shift_roster.py`` (A371) cover business calendars, recurring
  delivery windows and driver/site shift intervals respectively; none stores
  tenant change-freeze windows or their reason/lifecycle/audit state.
- Repo-wide grep found no change-freeze registry, freeze window lifecycle or
  ``pilot_change_freeze.py``/``pilot_change_freeze`` capability. This module
  is therefore ONE new standalone stdlib module + NEW tests only; it imports
  only ``prepare_private_sqlite`` from ``tenant_auth`` and edits no existing
  file (including ``mining_server.py``, OpenAPI, CLI, workflow or frontend).
  Established private-SQLite 0600/0700, bounded secret/PII-free labels,
  injected UTC clock, append-only audit and fixed secret-free error patterns
  are composed, not duplicated.

Honesty boundary (labels only; no real deployment/change-freeze enforcement):
Every start/end timestamp, reason label, actor and timestamp is caller-supplied
synthetic input. This module stores label-only change-freeze windows and local
deterministic lifecycle/audit state only. It NEVER deploys, releases, approves,
blocks or enforces a real operational/personnel change freeze, edits config,
runs a scheduler, sends email, contacts providers, reads secrets or makes any
external call. There are no customer, contact, email, phone, address, price,
cost, currency, licence, credential, free-text-note or secret columns;
``reason_label`` is a bounded opaque label, not free text. Every public record
carries ``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``change_freeze_enforced=False``, ``deployment_performed=False``,
``real_change_verified=False`` and ``external_calls=0``. Synthetic local SQLite
fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``RECORDS_TABLE='pilot_change_freeze'``,
  ``EVENTS_TABLE='pilot_change_freeze_events'``,
  ``FREEZE_ID_PREFIX='cfz_'``, ``FREEZE_ID_PATTERN=r'^cfz_[0-9a-f]{24}$'``,
  ``STATUSES=('scheduled','active','lifted')``,
  ``LEGAL_TRANSITIONS={'scheduled':('active','lifted'),'active':('lifted',),
  'lifted':()}``, ``EVENT_ACTIONS=('created','activated','lifted')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_FREEZES_PER_TENANT=5000``,
  ``HARD_MAX_FREEZES_PER_TENANT=20000``, ``MAX_TENANT_ID_LENGTH=200``,
  ``MAX_LABEL_CHARS=160``, ``MAX_ACTOR_CHARS=254``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``,
  ``MAX_LIST_OFFSET=100000``, ``ID_ALLOCATION_ATTEMPTS=8``,
  ``REDACTED='[REDACTED]'`` and ``LABEL_ONLY_NOTICE=...``.
- ``PilotChangeFreezeRegistry(path, *, now=None, id_generator=None,
  max_freezes_per_tenant=5000)`` (aliases ``ChangeFreezeRegistry``,
  ``PilotChangeFreezeStore``, ``ChangeFreezeStore``) stores own-tenant freeze
  windows and append-only audit events in private SQLite tables
  ``pilot_change_freeze`` and ``pilot_change_freeze_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Future
  coordinated wiring should pass the existing private ``pilot.sqlite3`` path
  so existing backup/restore snapshots include both tables without a new DB.
  SQLite triggers reject DELETE and every record UPDATE except legal status
  transitions preserving immutable identity/window/reason/created fields with
  revision +1 and nondecreasing updated/status-change/activated/lifted
  timestamps; event rows reject UPDATE/DELETE (append-only immutable/retained).
- ``create_freeze(tenant_id, *, start_at, end_at, reason_label, actor=None,
  at=None, freeze_id=None, **extra)`` validates caller-supplied timezone-aware
  UTC ``start_at``/``end_at`` (canonical UTC microsecond ISO stored; ``end_at``
  must be strictly after ``start_at``), clean trimmed UTF-8/control-free
  secret/PII/URL-free bounded ``reason_label`` (max 160 chars), bounded actor
  (default ``system``; secret/PII/URL-like actor stored ``[REDACTED]``),
  injected clock/explicit aware ``at`` and optional explicit ``cfz_<24hex>``
  id. Extra fields are rejected with fixed ``Unsupported fields are not
  accepted``. Generates ``cfz_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry.
  Same-tenant duplicate id raises ``ChangeFreezeConflictError`` with no
  mutation. Per-tenant overlap detection rejects any candidate half-open
  interval ``[start_at, end_at)`` overlapping an existing own-tenant
  ``scheduled``/``active`` window (``existing.start_at < candidate.end_at``
  and ``existing.end_at > candidate.start_at``) with fixed
  ``ChangeFreezeConflictError('Change freeze window overlaps an existing
  window for this tenant')`` and no mutation; touching endpoints do not
  overlap and ``lifted`` windows do not block; different tenants may overlap
  freely. Per-tenant total cap is enforced transactionally. Atomically
  creates one ``scheduled`` record (revision 1) plus one ``created`` event;
  failures write neither record nor event. Public keys: ``freeze_id``,
  ``tenant_id``, ``start_at``, ``end_at``, ``reason_label``, ``status``,
  ``is_scheduled``, ``is_active``, ``is_lifted``, ``activated_at``,
  ``activated_by``, ``lifted_at``, ``lifted_by``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``revision``, ``record_source``, ``labels_only=True``,
  ``change_freeze_enforced=False``, ``deployment_performed=False``,
  ``real_change_verified=False`` and ``external_calls=0``.
- Lifecycle: initial ``scheduled``; legal transitions only ``scheduled ->
  active`` (``activate_freeze(tenant_id, freeze_id, *, actor=None, at=None,
  **extra)``) and ``scheduled|active -> lifted`` (``lift_freeze(tenant_id,
  freeze_id, *, actor=None, at=None, **extra)``). ``lifted`` is terminal;
  same/illegal transitions raise fixed ``ChangeFreezeStateError('Invalid
  change freeze status transition')`` with no mutation; update timestamps
  before the previous updated/status_changed raise fixed
  ``ChangeFreezeStateError('Change freeze update time cannot precede the
  previous update')``. Each transition increments revision, updates
  updated/status-changed and activated/lifted metadata (lifting a scheduled
  window leaves activated metadata NULL), and atomically appends one
  ``activated``/``lifted`` event. Missing/foreign ids raise generic
  ``ChangeFreezeNotFoundError('Change freeze window not found')``.
- Queries/history: ``get_freeze(tenant_id, freeze_id)`` returns own public
  record or ``None`` foreign/missing. ``list_freezes(tenant_id, *, status=
  None, limit=200, offset=0)`` returns ``{'items','count'}`` ordered
  ``start_at ASC, freeze_id ASC`` with validated status filter and strict
  bounded pagination. ``find_overlaps(tenant_id, *, start_at, end_at)``
  returns ``{'items','count'}`` of own-tenant non-lifted windows overlapping
  the validated candidate half-open interval ordered ``start_at ASC,
  freeze_id ASC``; pure ``freeze_windows_overlap(window_a, window_b)``
  compares validated mapping records (different tenant or either ``lifted``
  is non-overlapping; touching endpoints do not overlap).
  ``is_frozen_at(tenant_id, *, at=None) -> bool`` deterministically evaluates
  the injected clock (or explicit aware ``at``): true iff any own-tenant
  ``scheduled``/``active`` window covers ``[start_at, end_at)`` such that
  ``start_at <= instant < end_at``; ``lifted`` windows never apply and the
  end boundary is exclusive. Optional ``active_only=True`` narrows the query
  to ``active`` windows only. ``list_events(tenant_id, *, freeze_id=None,
  action=None, limit=200, offset=0)`` (aliases ``list_history`` and
  ``list_audit``) returns chronological own-tenant append-only events
  ``event_id/tenant_id/freeze_id/action/actor/at/detail`` with strict
  filters/pagination; detail is structural labels/status/revision only.
- Strict tenant isolation and fixed secret-free errors for validation/secret/
  PII/conflict/notfound/state/limit/storage/clock/id-generator cases; never
  echoes raw inputs, ids, labels, secrets or paths. Imports only stdlib plus
  existing ``tenant_auth.prepare_private_sqlite``; no network, deployment,
  DNS, email, provider, secret or external call occurs. Synthetic data only;
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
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

RECORDS_TABLE = 'pilot_change_freeze'
EVENTS_TABLE = 'pilot_change_freeze_events'
FREEZE_ID_PREFIX = 'cfz_'
FREEZE_ID_PATTERN = r'^cfz_[0-9a-f]{24}$'
STATUSES = ('scheduled', 'active', 'lifted')
LEGAL_TRANSITIONS = {
    'scheduled': ('active', 'lifted'),
    'active': ('lifted',),
    'lifted': (),
}
EVENT_ACTIONS = ('created', 'activated', 'lifted')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_FREEZES_PER_TENANT = 5000
HARD_MAX_FREEZES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied change-freeze start/end/reason labels only; '
    'not a real deployment, release, change approval, operational freeze, '
    'enforcement action or personnel restriction.'
)

_FREEZE_ID_RE = re.compile(FREEZE_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_change_freeze (
    tenant_id TEXT NOT NULL,
    freeze_id TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    reason_label TEXT NOT NULL,
    reason_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('scheduled','active','lifted')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    activated_by TEXT,
    activated_at TEXT,
    lifted_by TEXT,
    lifted_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, freeze_id),
    CHECK(end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_pilot_change_freeze_tenant_window
    ON pilot_change_freeze(tenant_id, status, start_at, end_at);
CREATE INDEX IF NOT EXISTS idx_pilot_change_freeze_tenant_created
    ON pilot_change_freeze(tenant_id, created_at DESC, freeze_id ASC);
CREATE TABLE IF NOT EXISTS pilot_change_freeze_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    freeze_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','activated','lifted')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_change_freeze_events_tenant
    ON pilot_change_freeze_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_change_freeze_no_delete
    BEFORE DELETE ON pilot_change_freeze
    BEGIN SELECT RAISE(ABORT, 'change freeze windows are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_change_freeze_lifecycle_only
    BEFORE UPDATE ON pilot_change_freeze
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.freeze_id = OLD.freeze_id
        AND NEW.start_at = OLD.start_at
        AND NEW.end_at = OLD.end_at
        AND NEW.reason_label = OLD.reason_label
        AND NEW.reason_key = OLD.reason_key
        AND NEW.created_by = OLD.created_by
        AND NEW.created_at = OLD.created_at
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'scheduled'
             AND NEW.status = 'active'
             AND NEW.activated_at = NEW.status_changed_at
             AND NEW.activated_at >= NEW.created_at
             AND NEW.activated_at >= OLD.updated_at
             AND NEW.activated_by IS NOT NULL
             AND NEW.lifted_at IS NULL
             AND NEW.lifted_by IS NULL)
            OR
            (OLD.status = 'scheduled'
             AND NEW.status = 'lifted'
             AND NEW.activated_at IS NULL
             AND NEW.activated_by IS NULL
             AND NEW.lifted_at = NEW.status_changed_at
             AND NEW.lifted_at >= NEW.created_at
             AND NEW.lifted_at >= OLD.updated_at
             AND NEW.lifted_by IS NOT NULL)
            OR
            (OLD.status = 'active'
             AND NEW.status = 'lifted'
             AND NEW.activated_at = OLD.activated_at
             AND NEW.activated_by = OLD.activated_by
             AND NEW.lifted_at = NEW.status_changed_at
             AND NEW.lifted_at >= OLD.updated_at
             AND NEW.lifted_by IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'change freeze windows only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_change_freeze_events_no_update
    BEFORE UPDATE ON pilot_change_freeze_events
    BEGIN SELECT RAISE(ABORT, 'change freeze events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_change_freeze_events_no_delete
    BEFORE DELETE ON pilot_change_freeze_events
    BEGIN SELECT RAISE(ABORT, 'change freeze events are append-only'); END;
"""


class ChangeFreezeError(ValueError):
    """Fixed, secret-free change-freeze registry error base."""

    status = 400
    code = 'change_freeze_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ChangeFreezeValidationError(ChangeFreezeError):
    status = 422
    code = 'change_freeze_validation_error'


class ChangeFreezeSecretError(ChangeFreezeValidationError):
    code = 'change_freeze_secret_error'


class ChangeFreezePIIError(ChangeFreezeValidationError):
    code = 'change_freeze_pii_error'


class ChangeFreezeNotFoundError(ChangeFreezeError):
    status = 404
    code = 'change_freeze_not_found'


class ChangeFreezeConflictError(ChangeFreezeError):
    status = 409
    code = 'change_freeze_conflict'


class ChangeFreezeStateError(ChangeFreezeError):
    status = 409
    code = 'change_freeze_state_error'


class ChangeFreezeLimitError(ChangeFreezeError):
    status = 409
    code = 'change_freeze_limit_error'


class ChangeFreezeStorageError(ChangeFreezeError):
    status = 503
    code = 'change_freeze_storage_unavailable'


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
        raise ChangeFreezeValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ChangeFreezeSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise ChangeFreezePIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ChangeFreezeValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ChangeFreezeValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ChangeFreezeValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ChangeFreezeValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise ChangeFreezeSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise ChangeFreezePIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise ChangeFreezeValidationError(label + ' is invalid')
    return cleaned, key


def _clean_freeze_id(freeze_id):
    if (not isinstance(freeze_id, str)
            or _FREEZE_ID_RE.fullmatch(freeze_id) is None):
        raise ChangeFreezeValidationError('freeze_id is invalid')
    return freeze_id


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ChangeFreezeValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ChangeFreezeValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ChangeFreezeValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ChangeFreezeValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ChangeFreezeValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ChangeFreezeValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ChangeFreezeValidationError(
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


def _parse_window_bound(value, label):
    try:
        return _iso(_parse_instant(value))
    except ValueError:
        raise ChangeFreezeValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _parse_window_bounds(start_at, end_at):
    start_iso = _parse_window_bound(start_at, 'start_at')
    end_iso = _parse_window_bound(end_at, 'end_at')
    if end_iso <= start_iso:
        raise ChangeFreezeValidationError(
            'end_at must be after start_at')
    return start_iso, end_iso


def _ranges_overlap(start_a, end_a, start_b, end_b):
    return start_a < end_b and start_b < end_a


def _normalise_overlap_spec(window, label):
    if not isinstance(window, Mapping):
        raise ChangeFreezeValidationError(
            label + ' must be a mapping')
    try:
        tenant_id = _clean_tenant_id(window['tenant_id'])
        start_at = window['start_at']
        end_at = window['end_at']
    except KeyError:
        raise ChangeFreezeValidationError(label + ' is invalid') from None
    status = window.get('status', 'scheduled')
    status = _validate_status(status)
    start_iso, end_iso = _parse_window_bounds(start_at, end_at)
    return {
        'tenant_id': tenant_id,
        'start_at': start_iso,
        'end_at': end_iso,
        'status': status,
    }


def freeze_windows_overlap(window_a, window_b):
    """Return whether two validated freeze windows overlap for one tenant."""
    spec_a = _normalise_overlap_spec(window_a, 'window_a')
    spec_b = _normalise_overlap_spec(window_b, 'window_b')
    if spec_a['tenant_id'] != spec_b['tenant_id']:
        return False
    if spec_a['status'] == 'lifted' or spec_b['status'] == 'lifted':
        return False
    return _ranges_overlap(
        spec_a['start_at'], spec_a['end_at'],
        spec_b['start_at'], spec_b['end_at'])


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotChangeFreezeRegistry:
    """Private SQLite-backed tenant change-freeze registry with audit events."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_freezes_per_tenant=DEFAULT_MAX_FREEZES_PER_TENANT):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ChangeFreezeValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ChangeFreezeValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ChangeFreezeValidationError('id_generator must be callable')
        if (type(max_freezes_per_tenant) is not int
                or not 1 <= max_freezes_per_tenant
                <= HARD_MAX_FREEZES_PER_TENANT):
            raise ChangeFreezeValidationError(
                'max_freezes_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_FREEZES_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_freezes_per_tenant = max_freezes_per_tenant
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
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable') from None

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
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable')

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
                raise ChangeFreezeError(
                    'Change freeze clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ChangeFreezeError(
                    'Change freeze clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise ChangeFreezeValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_freeze_id(self):
        if self._id_generator is None:
            return FREEZE_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(FREEZE_ID_PREFIX)
        except Exception:
            raise ChangeFreezeError(
                'Change freeze id generator is invalid') from None
        if (not isinstance(value, str)
                or _FREEZE_ID_RE.fullmatch(value) is None):
            raise ChangeFreezeError(
                'Change freeze id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, freeze_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND freeze_id=?',
                (tenant_id, freeze_id)).fetchone()
        except sqlite3.Error:
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, freeze_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,freeze_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, freeze_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable') from None

    @staticmethod
    def _public_record(row):
        status = row['status']
        if status not in STATUSES:
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable')
        return {
            'freeze_id': row['freeze_id'],
            'tenant_id': row['tenant_id'],
            'start_at': row['start_at'],
            'end_at': row['end_at'],
            'reason_label': row['reason_label'],
            'status': status,
            'is_scheduled': status == 'scheduled',
            'is_active': status == 'active',
            'is_lifted': status == 'lifted',
            'activated_at': row['activated_at'],
            'activated_by': row['activated_by'],
            'lifted_at': row['lifted_at'],
            'lifted_by': row['lifted_by'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'change_freeze_enforced': False,
            'deployment_performed': False,
            'real_change_verified': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ChangeFreezeStorageError(
                'Change freeze registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'freeze_id': row['freeze_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_freeze(self, tenant_id, *, start_at, end_at, reason_label,
                      actor=None, at=None, freeze_id=None, **extra):
        """Create one scheduled own-tenant freeze window + created event."""
        if extra:
            raise ChangeFreezeValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        start_iso, end_iso = _parse_window_bounds(start_at, end_at)
        reason_label, reason_key = _clean_label(reason_label, 'reason_label')
        actor = _clean_actor(actor)
        explicit_id = freeze_id is not None
        if explicit_id:
            freeze_id = _clean_freeze_id(freeze_id)
        detail = {
            'start_at': start_iso,
            'end_at': end_iso,
            'reason_label': reason_label,
            'status': 'scheduled',
            'revision': 1,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (freeze_id if explicit_id
                             else self._new_freeze_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if (int(count_row[0]) + 1
                            > self.max_freezes_per_tenant):
                        raise ChangeFreezeLimitError(
                            'Change freeze window limit reached for this '
                            'tenant')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ChangeFreezeConflictError(
                                'Change freeze window already exists')
                        continue
                    overlap = self._db.execute(
                        'SELECT 1 FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?'
                        " AND status IN ('scheduled','active')"
                        ' AND start_at < ? AND end_at > ? LIMIT 1',
                        (tenant_id, end_iso, start_iso)).fetchone()
                    if overlap is not None:
                        raise ChangeFreezeConflictError(
                            'Change freeze window overlaps an existing '
                            'window for this tenant')
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,freeze_id,start_at,end_at,reason_label,'
                        'reason_key,status,created_by,created_at,updated_by,'
                        'updated_at,status_changed_at,activated_by,'
                        'activated_at,lifted_by,lifted_at,revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,'
                        '1)',
                        (tenant_id, candidate, start_iso, end_iso,
                         reason_label, reason_key, 'scheduled', actor,
                         stamp, actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise ChangeFreezeStorageError(
                            'Change freeze registry storage unavailable')
                    return self._public_record(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ChangeFreezeConflictError(
                            'Change freeze window already exists') from None
                    raise ChangeFreezeConflictError(
                        'Change freeze window could not be created') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ChangeFreezeStorageError(
                        'Change freeze registry storage unavailable') from None
                except ChangeFreezeError:
                    self._rollback_quietly()
                    raise
            raise ChangeFreezeStorageError(
                'Could not allocate change freeze id')

    def get_freeze(self, tenant_id, freeze_id):
        """Return one own-tenant public freeze window or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        freeze_id = _clean_freeze_id(freeze_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, freeze_id)
            return None if row is None else self._public_record(row)

    def activate_freeze(self, tenant_id, freeze_id, *, actor=None, at=None,
                        **extra):
        """Apply scheduled -> active and append one activated event."""
        if extra:
            raise ChangeFreezeValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        freeze_id = _clean_freeze_id(freeze_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, freeze_id)
                if row is None:
                    raise ChangeFreezeNotFoundError(
                        'Change freeze window not found')
                old_status = row['status']
                new_status = 'active'
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ChangeFreezeStateError(
                        'Invalid change freeze status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise ChangeFreezeStateError(
                        'Change freeze update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' activated_at=?, activated_by=?'
                    ' WHERE tenant_id=? AND freeze_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, stamp, actor,
                     tenant_id, freeze_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ChangeFreezeStorageError(
                        'Change freeze registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, freeze_id, 'activated', actor, stamp,
                    {'from_status': old_status, 'to_status': new_status,
                     'revision': revision})
                updated = self._fetch_locked(self._db, tenant_id, freeze_id)
                self._db.commit()
                if updated is None:
                    raise ChangeFreezeStorageError(
                        'Change freeze registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            except ChangeFreezeError:
                self._rollback_quietly()
                raise

    def lift_freeze(self, tenant_id, freeze_id, *, actor=None, at=None,
                    **extra):
        """Apply scheduled|active -> lifted and append one lifted event."""
        if extra:
            raise ChangeFreezeValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        freeze_id = _clean_freeze_id(freeze_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, freeze_id)
                if row is None:
                    raise ChangeFreezeNotFoundError(
                        'Change freeze window not found')
                old_status = row['status']
                new_status = 'lifted'
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ChangeFreezeStateError(
                        'Invalid change freeze status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise ChangeFreezeStateError(
                        'Change freeze update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' lifted_at=?, lifted_by=?'
                    ' WHERE tenant_id=? AND freeze_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, stamp, actor,
                     tenant_id, freeze_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ChangeFreezeStorageError(
                        'Change freeze registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, freeze_id, 'lifted', actor, stamp,
                    {'from_status': old_status, 'to_status': new_status,
                     'revision': revision})
                updated = self._fetch_locked(self._db, tenant_id, freeze_id)
                self._db.commit()
                if updated is None:
                    raise ChangeFreezeStorageError(
                        'Change freeze registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            except ChangeFreezeError:
                self._rollback_quietly()
                raise

    def list_freezes(self, tenant_id, *, status=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant freeze windows by start time then freeze id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY start_at ASC, freeze_id ASC'
                    ' LIMIT ? OFFSET ?',
                    params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            items = [self._public_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def find_overlaps(self, tenant_id, *, start_at, end_at):
        """Return own-tenant non-lifted windows overlapping candidate range."""
        tenant_id = _clean_tenant_id(tenant_id)
        start_iso, end_iso = _parse_window_bounds(start_at, end_at)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE +
                    ' WHERE tenant_id=?'
                    " AND status IN ('scheduled','active')"
                    ' AND start_at < ? AND end_at > ?'
                    ' ORDER BY start_at ASC, freeze_id ASC',
                    (tenant_id, end_iso, start_iso)).fetchall()
            except sqlite3.Error:
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            items = [self._public_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def is_frozen_at(self, tenant_id, *, at=None, active_only=False):
        """Return whether an own-tenant freeze window covers the instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(active_only) is not bool:
            raise ChangeFreezeValidationError(
                'active_only must be a boolean')
        moment = self._resolve_moment(at)
        stamp = _iso(moment)
        statuses = "('active')" if active_only else "('scheduled','active')"
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    'SELECT 1 FROM ' + RECORDS_TABLE +
                    ' WHERE tenant_id=? AND status IN ' + statuses +
                    ' AND start_at <= ? AND end_at > ? LIMIT 1',
                    (tenant_id, stamp, stamp)).fetchone()
            except sqlite3.Error:
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            return row is not None

    def list_events(self, tenant_id, *, freeze_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only freeze events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if freeze_id is not None:
            freeze_id = _clean_freeze_id(freeze_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if freeze_id is not None:
            clauses.append('freeze_id=?')
            params.append(freeze_id)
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
                raise ChangeFreezeStorageError(
                    'Change freeze registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ChangeFreezeRegistry = PilotChangeFreezeRegistry
PilotChangeFreezeStore = PilotChangeFreezeRegistry
ChangeFreezeStore = PilotChangeFreezeRegistry

__all__ = [
    'ChangeFreezeConflictError',
    'ChangeFreezeError',
    'ChangeFreezeLimitError',
    'ChangeFreezeNotFoundError',
    'ChangeFreezePIIError',
    'ChangeFreezeRegistry',
    'ChangeFreezeSecretError',
    'ChangeFreezeStateError',
    'ChangeFreezeStorageError',
    'ChangeFreezeStore',
    'ChangeFreezeValidationError',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_FREEZES_PER_TENANT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'FREEZE_ID_PATTERN',
    'FREEZE_ID_PREFIX',
    'HARD_MAX_FREEZES_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'PilotChangeFreezeRegistry',
    'PilotChangeFreezeStore',
    'RECORDS_TABLE',
    'RECORD_SOURCE',
    'REDACTED',
    'STATUSES',
    'freeze_windows_overlap',
]

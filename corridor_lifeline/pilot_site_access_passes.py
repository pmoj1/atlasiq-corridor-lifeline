"""Tenant-scoped pilot site access pass registry backend (A392, stdlib only).

Audit of existing permit/training/access-review/identity/site/vehicle/geofence
code before this module (2026-12-22):
- ``pilot_permits.py`` (A373) stores tenant permit type/subject labels with
  issued/expiry calendar dates and an active/suspended/expired/revoked
  lifecycle; it has no site access passes, holder role/pass type labels,
  valid-from/valid-to UTC instants, issued->active activation, entry/exit
  event log or check-in state. Not duplicated here.
- ``pilot_training_records.py`` (A383) stores person/course/issuer label
  records with expiry and renewal/status lifecycle; it has no site access
  pass, role-only holder label, validity instant window or entry/exit log.
- ``pilot_access_reviews.py`` (A348) stores campaign/subject review snapshots
  and approve/revoke decisions; ``pilot_support_access.py`` (A324) stores
  operator support-access grants with request/approve/deny/revoke/expiry.
  Neither is a tenant site access pass registry with pass validity and
  entry/exit log. ``pilot_site_registry.py`` (A346) stores site metadata only;
  ``pilot_geofences.py`` (A387) stores geofence definitions and coordinates
  entry/exit events for geofence definitions, not site access pass records or
  pass check-in/out events. ``pilot_employee_registry``/driver registries do
  not exist as general site-access credentials; no repo-wide site access pass
  capability or ``pilot_site_access_passes.py`` was found. This module adds
  ONE new standalone backend module + tests without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or any other lane's files.

Honesty and privacy boundary: passes are **caller-supplied label-only
operational metadata**. Only opaque site, holder role and pass type labels are
stored — never holder names, emails, phone numbers, addresses, identity/
licence/passport numbers, biometrics, photos, credentials, customer/contact
details, prices or free-text notes. Labels are validated to reject secret-like
content and personal-data-like patterns (email/phone/long digit identifiers);
extra personal/commercial fields are rejected. Every public pass carries
``caller_supplied_only=True``, ``real_identity_verified=False``, the fixed
``label_only_notice`` and ``external_calls=0``. No real identity, credential,
background check, access-control system, turnstile, badge reader or external
feed is claimed or called. Synthetic tests only. **NOT YET READY FOR PILOTS**
retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``PASSES_TABLE='pilot_site_access_passes'``,
  ``EVENTS_TABLE='pilot_site_access_pass_events'``,
  ``PASS_ID_PREFIX='sap_'``, ``PASS_ID_PATTERN=r'^sap_[0-9a-f]{24}$'``,
  ``RAW_STATUSES=('issued','active','suspended','revoked')``,
  ``PASS_STATUSES=('issued','active','suspended','expired','revoked')``,
  ``LEGAL_TRANSITIONS={'issued':('active','revoked'),
  'active':('suspended','revoked'),'suspended':('active','revoked'),
  'revoked':()}``, ``EVENT_ACTIONS=('created','status_changed','entry',
  'exit')``, ``ENTRY_EXIT_ACTIONS=('entry','exit')``,
  ``DEFAULT_MAX_PASSES_PER_TENANT=1000``,
  ``HARD_MAX_PASSES_PER_TENANT=5000``, label/list bounds,
  ``LABEL_ONLY_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotSiteAccessPassRegistry(path, *, now=None, id_generator=None,
  max_passes_per_tenant=1000)`` (aliases ``SiteAccessPassRegistry``,
  ``PilotSiteAccessPassStore``, ``SiteAccessPassStore``) persists tables
  ``pilot_site_access_passes`` and append-only
  ``pilot_site_access_pass_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without a new database file. Pass ids default ``sap_<24 lowercase hex>`` or
  optional ``id_generator(prefix)`` with bounded collision retry; explicit
  optional ``pass_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, pass_id)``; the same ids/labels may exist independently in
  another tenant. Schema has no name/email/phone/address/identity/licence/
  passport/biometric/photo/customer/contact/price/cost/currency/secret/token/
  password/notes columns.
- ``create_pass(tenant_id, *, site_label, holder_role_label,
  pass_type_label, valid_from, valid_to, actor=None, at=None, pass_id=None,
  **extra)`` validates clean bounded tenant, strict secret/PII-free bounded
  UTF-8/control-free display labels for ``site_label``,
  ``holder_role_label`` (role label only — e.g. synthetic role text, never a
  person/name/id/contact) and ``pass_type_label`` (trimmed display; NFKC/
  whitespace/casefold keys for filters), aware UTC timestamps
  ``valid_from``/``valid_to`` (aware datetime, ISO-8601 with offset/Z or finite
  epoch seconds normalized UTC microseconds; ``valid_to`` strictly after
  ``valid_from``), actor (default ``system``; secret-like text stored
  ``[REDACTED]``), and injected clock or explicit aware ``at``. Extra keyword
  fields (holder_name/email/phone/address/employee_id/person_label/licence/
  price/cost/customer/contact/secret/etc.) are rejected with fixed
  ``'Unsupported fields are not accepted'``. Creates raw ``issued`` pass
  revision 1 with UTC created/updated/status_changed timestamps, bounded
  per-tenant count, duplicate explicit pass id conflict
  ``'Site access pass already exists'``, and one ``created`` event atomically;
  failures write neither pass nor event.
- Computed lifecycle status uses the injected clock or explicit aware ``at``'s
  UTC instant on every read/mutation:
    * raw ``issued``/``active``/``suspended`` with current instant strictly
      after ``valid_to`` -> computed ``expired``; at ``valid_to`` or earlier
      the raw status is returned (exact boundary still valid);
    * raw ``revoked`` -> computed ``revoked`` regardless of dates (manual
      revocation precedence).
  Public pass keys: ``pass_id``, ``tenant_id``, ``site_label``,
  ``holder_role_label``, ``pass_type_label``, ``valid_from``, ``valid_to``,
  ``status``, ``is_issued``, ``is_active``, ``is_suspended``, ``is_expired``,
  ``is_revoked``, ``is_within_validity`` (``valid_from <= instant <=
  valid_to``), ``is_not_yet_valid`` (``instant < valid_from``), ``is_usable``
  (computed ``active`` within validity), ``is_checked_in``,
  ``last_entry_at``, ``evaluated_at``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``activated_at``,
  ``suspended_at``, ``revoked_at``, ``revision``,
  ``caller_supplied_only=True``, ``real_identity_verified=False``, fixed
  ``label_only_notice`` and ``external_calls=0``.
- ``set_status(tenant_id, pass_id, status, *, actor=None, at=None)`` plus
  convenience wrappers ``activate_pass``, ``suspend_pass``, ``revoke_pass``
  validate raw target status (``issued``/``active``/``suspended``/``revoked``;
  target ``expired`` is refused ``'Expired status is derived from valid_to'``)
  and apply only legal transitions issued->active/revoked, active->suspended/
  revoked, suspended->active/revoked; same computed raw status for issued/
  active/suspended/revoked is an idempotent no-op returning the public record
  unchanged without event/revision/timestamp churn; computed expired is
  terminal (``'Expired access pass cannot change status'``) and revoked is
  terminal for changes (``'Revoked access pass cannot change status'``);
  illegal moves raise ``SiteAccessPassStateError`` with fixed controlled-
  status message. Legal transitions increment revision, update updated/
  status-change metadata and the matching activated/suspended/revoked
  timestamp (preserving earlier timestamps), and append one ``status_changed``
  event atomically. Missing/foreign passes raise generic
  ``SiteAccessPassNotFoundError('Site access pass not found')``.
- Entry/exit log: ``record_entry(tenant_id, pass_id, *, actor=None, at=None)``
  (alias ``log_entry``) requires an own-tenant computed ``active`` pass, an
  instant within inclusive ``[valid_from, valid_to]`` and no currently open
  entry, then appends one ``entry`` event atomically (no pass revision
  change). ``record_exit(tenant_id, pass_id, *, actor=None, at=None)`` (alias
  ``log_exit``) requires a currently open entry and an exit instant not
  earlier than the open entry instant (exit is allowed even if the pass was
  later suspended/expired/revoked, closing the visit), then appends one
  ``exit`` event atomically. Errors are fixed secret-free state errors with
  no mutation.
- Reads: ``get_pass(tenant_id, pass_id, *, at=None)`` returns one own-tenant
  public pass or None for missing/foreign ids. ``list_passes(tenant_id, *,
  status=None, site_label=None, holder_role_label=None, pass_type_label=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count',
  'evaluated_at'}`` ordered deterministically ``created_at DESC, pass_id
  ASC`` with validated computed-status filter (all ``PASS_STATUSES``),
  normalized label filters, strict bounded pagination and one consistent
  instant for every row. ``status_summary(tenant_id, *, at=None)`` returns
  deterministic counts ``{'tenant_id','evaluated_at','total','issued',
  'active','suspended','expired','revoked','checked_in'}``.
- History/log: ``list_history(tenant_id, pass_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``pass_history``) returns chronological own-tenant append-only events with
  fixed keys ``event_id``, ``tenant_id``, ``pass_id``, ``action``, ``actor``,
  ``at``, ``detail``. ``list_entry_exit_events(tenant_id, pass_id=None, *,
  event=None, limit=200, offset=0)`` (aliases ``entry_exit_log``/
  ``list_entry_exit_log``/``list_access_log``) filters actions to ``entry``/
  ``exit`` with optional strict ``event`` filter and pagination. Records are
  retained: no delete method exists; SQLite triggers reject pass DELETE,
  immutable identity/label/window/created fields, revision not increasing by
  exactly one, illegal raw status transitions, and event UPDATE/DELETE.
- All validation/secret/PII/notfound/conflict/state/limit/storage/clock/id-
  generator errors are fixed secret-free messages with status/code attributes
  and never echo raw inputs, labels, timestamps, ids or paths. No network,
  email, buyer/supplier contact, credential validation, identity lookup,
  access-control device, live feed, payment, provider, deployment, background
  thread or external call occurs. Synthetic local fixtures only.
  **NOT YET READY FOR PILOTS** retained.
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

PASSES_TABLE = 'pilot_site_access_passes'
EVENTS_TABLE = 'pilot_site_access_pass_events'
PASS_ID_PREFIX = 'sap_'
PASS_ID_PATTERN = r'^sap_[0-9a-f]{24}$'
RAW_STATUSES = ('issued', 'active', 'suspended', 'revoked')
PASS_STATUSES = ('issued', 'active', 'suspended', 'expired', 'revoked')
LEGAL_TRANSITIONS = {
    'issued': ('active', 'revoked'),
    'active': ('suspended', 'revoked'),
    'suspended': ('active', 'revoked'),
    'revoked': (),
}
EVENT_ACTIONS = ('created', 'status_changed', 'entry', 'exit')
ENTRY_EXIT_ACTIONS = ('entry', 'exit')
DEFAULT_MAX_PASSES_PER_TENANT = 1000
HARD_MAX_PASSES_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Caller-supplied site/role/pass-type labels only; not a verified identity, '
    'credential, background check or real site access authorization.'
)

_PASS_ID_RE = re.compile(PASS_ID_PATTERN)
_SECRET_TEXT = re.compile(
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
    r')')
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_site_access_passes (
    tenant_id TEXT NOT NULL,
    pass_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    holder_role_label TEXT NOT NULL,
    holder_role_key TEXT NOT NULL,
    pass_type_label TEXT NOT NULL,
    pass_type_key TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    raw_status TEXT NOT NULL CHECK(
        raw_status IN ('issued','active','suspended','revoked')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    activated_at TEXT,
    suspended_at TEXT,
    revoked_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, pass_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_site_access_passes_tenant_created
    ON pilot_site_access_passes(tenant_id, created_at DESC, pass_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_site_access_passes_tenant_status
    ON pilot_site_access_passes(tenant_id, raw_status);
CREATE TABLE IF NOT EXISTS pilot_site_access_pass_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    pass_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(
        action IN ('created','status_changed','entry','exit')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_site_access_pass_events_tenant
    ON pilot_site_access_pass_events(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_site_access_pass_events_pass
    ON pilot_site_access_pass_events(tenant_id, pass_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_access_passes_no_delete
    BEFORE DELETE ON pilot_site_access_passes
    BEGIN SELECT RAISE(ABORT, 'pilot site access passes are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_access_passes_immutable
    BEFORE UPDATE ON pilot_site_access_passes
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.pass_id IS NOT OLD.pass_id
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.holder_role_label IS NOT OLD.holder_role_label
      OR NEW.holder_role_key IS NOT OLD.holder_role_key
      OR NEW.pass_type_label IS NOT OLD.pass_type_label
      OR NEW.pass_type_key IS NOT OLD.pass_type_key
      OR NEW.valid_from IS NOT OLD.valid_from
      OR NEW.valid_to IS NOT OLD.valid_to
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot site access pass immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_access_passes_status_transition
    BEFORE UPDATE OF raw_status ON pilot_site_access_passes
    WHEN NOT (
        (OLD.raw_status = 'issued' AND NEW.raw_status IN ('active','revoked'))
        OR (OLD.raw_status = 'active' AND NEW.raw_status IN ('suspended','revoked'))
        OR (OLD.raw_status = 'suspended' AND NEW.raw_status IN ('active','revoked'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot site access pass invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_access_pass_events_no_update
    BEFORE UPDATE ON pilot_site_access_pass_events
    BEGIN SELECT RAISE(ABORT, 'pilot site access pass events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_access_pass_events_no_delete
    BEFORE DELETE ON pilot_site_access_pass_events
    BEGIN SELECT RAISE(ABORT, 'pilot site access pass events are append-only'); END;
"""


class SiteAccessPassError(ValueError):
    """Fixed, secret-free site access pass error base."""

    status = 400
    code = 'site_access_pass_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


AccessPassError = SiteAccessPassError


class SiteAccessPassValidationError(SiteAccessPassError):
    status = 422
    code = 'site_access_pass_validation_error'


class SiteAccessPassSecretError(SiteAccessPassValidationError):
    code = 'site_access_pass_secret_error'


class SiteAccessPassPIIError(SiteAccessPassValidationError):
    code = 'site_access_pass_pii_error'


class SiteAccessPassNotFoundError(SiteAccessPassError):
    status = 404
    code = 'site_access_pass_not_found'


class SiteAccessPassConflictError(SiteAccessPassError):
    status = 409
    code = 'site_access_pass_conflict'


class SiteAccessPassStateError(SiteAccessPassError):
    status = 409
    code = 'site_access_pass_state_error'


class SiteAccessPassLimitError(SiteAccessPassError):
    status = 409
    code = 'site_access_pass_limit_reached'


class SiteAccessPassStorageError(SiteAccessPassError):
    status = 503
    code = 'site_access_pass_storage_unavailable'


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
        raise SiteAccessPassValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise SiteAccessPassSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise SiteAccessPassValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise SiteAccessPassValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise SiteAccessPassValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise SiteAccessPassValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise SiteAccessPassSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise SiteAccessPassPIIError(label + ' must not contain personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise SiteAccessPassValidationError(label + ' is invalid')
    return cleaned, key


def _clean_pass_id(value):
    if not isinstance(value, str) or _PASS_ID_RE.fullmatch(value) is None:
        raise SiteAccessPassValidationError('pass_id is invalid')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SiteAccessPassValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SiteAccessPassValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SiteAccessPassValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SiteAccessPassValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SiteAccessPassValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SiteAccessPassValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise SiteAccessPassValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SiteAccessPassValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise SiteAccessPassValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SiteAccessPassValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SiteAccessPassValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SiteAccessPassValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SiteAccessPassValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in PASS_STATUSES:
        raise SiteAccessPassValidationError(
            'status must be one of: ' + ', '.join(PASS_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise SiteAccessPassValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_event_filter(value):
    if not isinstance(value, str) or value not in ENTRY_EXIT_ACTIONS:
        raise SiteAccessPassValidationError(
            'event must be one of: ' + ', '.join(ENTRY_EXIT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotSiteAccessPassRegistry:
    """Private SQLite-backed tenant site access pass registry + event log."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_passes_per_tenant=DEFAULT_MAX_PASSES_PER_TENANT):
        if now is not None and not callable(now):
            raise SiteAccessPassValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SiteAccessPassValidationError(
                'id_generator must be callable')
        if (type(max_passes_per_tenant) is not int
                or not 1 <= max_passes_per_tenant
                <= HARD_MAX_PASSES_PER_TENANT):
            raise SiteAccessPassValidationError(
                'max_passes_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PASSES_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_passes_per_tenant = max_passes_per_tenant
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
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None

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
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable')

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
            raise SiteAccessPassValidationError(
                'Site access pass registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Site access pass registry clock')
        except SiteAccessPassValidationError:
            raise SiteAccessPassValidationError(
                'Site access pass registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PASS_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PASS_ID_PREFIX)
                except Exception:
                    raise SiteAccessPassValidationError(
                        'Site access pass id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _PASS_ID_RE.fullmatch(candidate) is None):
                    raise SiteAccessPassValidationError(
                        'Site access pass id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {PASSES_TABLE}'
                ' WHERE tenant_id=? AND pass_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise SiteAccessPassStorageError(
            'Could not allocate site access pass id')

    def _fetch_locked(self, tenant_id, pass_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {PASSES_TABLE}'
                ' WHERE tenant_id=? AND pass_id=?',
                (tenant_id, pass_id)).fetchone()
        except sqlite3.Error:
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None

    def _visit_state_locked(self, tenant_id, pass_id):
        try:
            row = self._db.execute(
                f'SELECT action, at FROM {EVENTS_TABLE}'
                " WHERE tenant_id=? AND pass_id=?"
                " AND action IN ('entry','exit')"
                ' ORDER BY event_id DESC LIMIT 1',
                (tenant_id, pass_id)).fetchone()
        except sqlite3.Error:
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None
        if row is not None and row['action'] == 'entry':
            return True, row['at']
        return False, None

    def _visit_states_locked(self, tenant_id):
        try:
            rows = self._db.execute(
                f'SELECT pass_id, action, at FROM {EVENTS_TABLE}'
                " WHERE tenant_id=? AND action IN ('entry','exit')"
                ' ORDER BY event_id ASC', (tenant_id,)).fetchall()
        except sqlite3.Error:
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None
        states = {}
        for row in rows:
            if row['action'] == 'entry':
                states[row['pass_id']] = (True, row['at'])
            else:
                states[row['pass_id']] = (False, None)
        return states

    @staticmethod
    def _computed_status(raw_status, valid_to, instant_iso):
        if raw_status != 'revoked' and instant_iso > valid_to:
            return 'expired'
        return raw_status

    @staticmethod
    def _public(row, instant_iso, checked_in=False, last_entry_at=None):
        status = PilotSiteAccessPassRegistry._computed_status(
            row['raw_status'], row['valid_to'], instant_iso)
        within = row['valid_from'] <= instant_iso <= row['valid_to']
        not_yet = instant_iso < row['valid_from']
        return {
            'pass_id': row['pass_id'],
            'tenant_id': row['tenant_id'],
            'site_label': row['site_label'],
            'holder_role_label': row['holder_role_label'],
            'pass_type_label': row['pass_type_label'],
            'valid_from': row['valid_from'],
            'valid_to': row['valid_to'],
            'status': status,
            'is_issued': status == 'issued',
            'is_active': status == 'active',
            'is_suspended': status == 'suspended',
            'is_expired': status == 'expired',
            'is_revoked': status == 'revoked',
            'is_within_validity': within,
            'is_not_yet_valid': not_yet,
            'is_usable': status == 'active' and within,
            'is_checked_in': checked_in,
            'last_entry_at': last_entry_at,
            'evaluated_at': instant_iso,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'activated_at': row['activated_at'],
            'suspended_at': row['suspended_at'],
            'revoked_at': row['revoked_at'],
            'revision': int(row['revision']),
            'caller_supplied_only': True,
            'real_identity_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'pass_id': row['pass_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, pass_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, pass_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, pass_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise SiteAccessPassStorageError(
                'Site access pass registry storage unavailable') from None

    def create_pass(
            self, tenant_id, *, site_label, holder_role_label,
            pass_type_label, valid_from, valid_to, actor=None, at=None,
            pass_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant site access pass."""
        if extra:
            raise SiteAccessPassValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(site_label, 'site_label')
        role_display, role_key = _clean_label(
            holder_role_label, 'holder_role_label')
        type_display, type_key = _clean_label(
            pass_type_label, 'pass_type_label')
        from_instant = _coerce_instant(valid_from, 'valid_from')
        to_instant = _coerce_instant(valid_to, 'valid_to')
        if to_instant <= from_instant:
            raise SiteAccessPassValidationError(
                'valid_to must be after valid_from')
        from_iso = _iso(from_instant)
        to_iso = _iso(to_instant)
        actor = _clean_actor(actor)
        explicit_id = None if pass_id is None else _clean_pass_id(pass_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {PASSES_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_passes_per_tenant:
                    self._rollback_quietly()
                    raise SiteAccessPassLimitError(
                        'Site access pass limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {PASSES_TABLE}'
                        ' WHERE tenant_id=? AND pass_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise SiteAccessPassConflictError(
                            'Site access pass already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {PASSES_TABLE}('
                    'tenant_id, pass_id, site_label, site_key,'
                    ' holder_role_label, holder_role_key, pass_type_label,'
                    ' pass_type_key, valid_from, valid_to, raw_status,'
                    ' created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, site_display, site_key,
                     role_display, role_key, type_display, type_key,
                     from_iso, to_iso, 'issued', at_iso, actor, at_iso,
                     actor, at_iso, 1))
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'site_label': site_display,
                        'holder_role_label': role_display,
                        'pass_type_label': type_display,
                        'valid_from': from_iso,
                        'valid_to': to_iso,
                        'raw_status': 'issued',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except SiteAccessPassError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            if row is None:
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable')
            return self._public(row, at_iso, False, None)

    def get_pass(self, tenant_id, pass_id, *, at=None):
        """Return one own-tenant public pass or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        pass_id = _clean_pass_id(pass_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            row = self._fetch_locked(tenant_id, pass_id)
            if row is None:
                return None
            checked_in, last_entry_at = self._visit_state_locked(
                tenant_id, pass_id)
            return self._public(
                row, instant_iso, checked_in, last_entry_at)

    def set_status(self, tenant_id, pass_id, status, *, actor=None, at=None):
        """Apply one idempotent or legal raw lifecycle transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        pass_id = _clean_pass_id(pass_id)
        if status == 'expired':
            raise SiteAccessPassValidationError(
                'Expired status is derived from valid_to')
        if not isinstance(status, str) or status not in RAW_STATUSES:
            raise SiteAccessPassValidationError(
                'status must be one of: ' + ', '.join(RAW_STATUSES))
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                instant_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, pass_id)
                if row is None:
                    self._rollback_quietly()
                    raise SiteAccessPassNotFoundError(
                        'Site access pass not found')
                current = self._computed_status(
                    row['raw_status'], row['valid_to'], instant_iso)
                if current == status:
                    self._rollback_quietly()
                    checked_in, last_entry_at = self._visit_state_locked(
                        tenant_id, pass_id)
                    return self._public(
                        row, instant_iso, checked_in, last_entry_at)
                if current == 'expired':
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Expired access pass cannot change status')
                if current == 'revoked':
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Revoked access pass cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Invalid access pass status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                activated_at = (
                    instant_iso if status == 'active'
                    else row['activated_at'])
                suspended_at = (
                    instant_iso if status == 'suspended'
                    else row['suspended_at'])
                revoked_at = (
                    instant_iso if status == 'revoked'
                    else row['revoked_at'])
                self._db.execute(
                    f'UPDATE {PASSES_TABLE} SET raw_status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' activated_at=?, suspended_at=?, revoked_at=?'
                    ' WHERE tenant_id=? AND pass_id=? AND raw_status=?',
                    (status, revision, instant_iso, actor, instant_iso,
                     activated_at, suspended_at, revoked_at, tenant_id,
                     pass_id, row['raw_status']))
                self._append_event_locked(
                    tenant_id, pass_id, 'status_changed', actor, instant_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, pass_id)
                self._db.commit()
            except SiteAccessPassError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            if updated is None:
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable')
            checked_in, last_entry_at = self._visit_state_locked(
                tenant_id, pass_id)
            return self._public(
                updated, instant_iso, checked_in, last_entry_at)

    def activate_pass(self, tenant_id, pass_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, pass_id, 'active', actor=actor, at=at)

    def suspend_pass(self, tenant_id, pass_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, pass_id, 'suspended', actor=actor, at=at)

    def revoke_pass(self, tenant_id, pass_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, pass_id, 'revoked', actor=actor, at=at)

    def record_entry(self, tenant_id, pass_id, *, actor=None, at=None):
        """Append one entry event for an active valid pass with no open visit."""
        tenant_id = _clean_tenant_id(tenant_id)
        pass_id = _clean_pass_id(pass_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                instant_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, pass_id)
                if row is None:
                    self._rollback_quietly()
                    raise SiteAccessPassNotFoundError(
                        'Site access pass not found')
                status = self._computed_status(
                    row['raw_status'], row['valid_to'], instant_iso)
                if status == 'expired':
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Expired access pass cannot record entry')
                if status != 'active':
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Access pass must be active to record entry')
                if instant_iso < row['valid_from']:
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Access pass is not valid yet')
                if instant_iso > row['valid_to']:
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Expired access pass cannot record entry')
                checked_in, _last = self._visit_state_locked(
                    tenant_id, pass_id)
                if checked_in:
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Access pass already has an open entry')
                self._append_event_locked(
                    tenant_id, pass_id, 'entry', actor, instant_iso, {
                        'site_label': row['site_label'],
                        'holder_role_label': row['holder_role_label'],
                        'pass_type_label': row['pass_type_label'],
                        'valid_from': row['valid_from'],
                        'valid_to': row['valid_to'],
                    })
                self._db.commit()
            except SiteAccessPassError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            return self._public(row, instant_iso, True, instant_iso)

    def record_exit(self, tenant_id, pass_id, *, actor=None, at=None):
        """Append one exit event closing the currently open entry."""
        tenant_id = _clean_tenant_id(tenant_id)
        pass_id = _clean_pass_id(pass_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                instant_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, pass_id)
                if row is None:
                    self._rollback_quietly()
                    raise SiteAccessPassNotFoundError(
                        'Site access pass not found')
                try:
                    open_row = self._db.execute(
                        f'SELECT action, at FROM {EVENTS_TABLE}'
                        ' WHERE tenant_id=? AND pass_id=?'
                        " AND action IN ('entry','exit')"
                        ' ORDER BY event_id DESC LIMIT 1',
                        (tenant_id, pass_id)).fetchone()
                except sqlite3.Error:
                    raise SiteAccessPassStorageError(
                        'Site access pass registry storage unavailable') from None
                if open_row is None or open_row['action'] != 'entry':
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Access pass has no open entry')
                entry_at = open_row['at']
                if instant_iso < entry_at:
                    self._rollback_quietly()
                    raise SiteAccessPassStateError(
                        'Exit timestamp must not precede the open entry')
                self._append_event_locked(
                    tenant_id, pass_id, 'exit', actor, instant_iso, {
                        'entry_at': entry_at,
                        'site_label': row['site_label'],
                        'holder_role_label': row['holder_role_label'],
                        'pass_type_label': row['pass_type_label'],
                    })
                self._db.commit()
            except SiteAccessPassError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            return self._public(row, instant_iso, False, None)

    log_entry = record_entry
    log_exit = record_exit

    def list_passes(self, tenant_id, *, status=None, site_label=None,
                    holder_role_label=None, pass_type_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant passes deterministically with computed status."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        role_key = None
        if holder_role_label is not None:
            _display, role_key = _clean_label(
                holder_role_label, 'holder_role_label')
        type_key = None
        if pass_type_label is not None:
            _display, type_key = _clean_label(
                pass_type_label, 'pass_type_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        if role_key is not None:
            clauses.append('holder_role_key=?')
            params.append(role_key)
        if type_key is not None:
            clauses.append('pass_type_key=?')
            params.append(type_key)
        query = (
            f'SELECT * FROM {PASSES_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, pass_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            states = self._visit_states_locked(tenant_id)
            items = []
            for row in rows:
                checked_in, last_entry_at = states.get(
                    row['pass_id'], (False, None))
                item = self._public(
                    row, instant_iso, checked_in, last_entry_at)
                if status is not None and item['status'] != status:
                    continue
                items.append(item)
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': instant_iso}

    def status_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant computed-status/check-in counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {PASSES_TABLE} WHERE tenant_id=?'
                    ' ORDER BY created_at DESC, pass_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            states = self._visit_states_locked(tenant_id)
            counts = {name: 0 for name in PASS_STATUSES}
            checked_in = 0
            for row in rows:
                is_in, last_entry_at = states.get(
                    row['pass_id'], (False, None))
                item = self._public(row, instant_iso, is_in, last_entry_at)
                counts[item['status']] += 1
                if item['is_checked_in']:
                    checked_in += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'total': len(rows),
                'issued': counts['issued'],
                'active': counts['active'],
                'suspended': counts['suspended'],
                'expired': counts['expired'],
                'revoked': counts['revoked'],
                'checked_in': checked_in,
            }

    def list_history(self, tenant_id, pass_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only pass events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if pass_id is not None:
            clauses.append('pass_id=?')
            params.append(_clean_pass_id(pass_id))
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
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    def list_entry_exit_events(self, tenant_id, pass_id=None, *, event=None,
                               limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological entry/exit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?', "action IN ('entry','exit')"]
        params = [tenant_id]
        if pass_id is not None:
            clauses.append('pass_id=?')
            params.append(_clean_pass_id(pass_id))
        if event is not None:
            clauses.append('action=?')
            params.append(_clean_event_filter(event))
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
                raise SiteAccessPassStorageError(
                    'Site access pass registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    pass_history = list_history
    entry_exit_log = list_entry_exit_events
    list_entry_exit_log = list_entry_exit_events
    list_access_log = list_entry_exit_events



SiteAccessPassRegistry = PilotSiteAccessPassRegistry
PilotSiteAccessPassStore = PilotSiteAccessPassRegistry
SiteAccessPassStore = PilotSiteAccessPassRegistry

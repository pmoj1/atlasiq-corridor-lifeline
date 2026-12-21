"""Tenant-scoped pilot permit/label registry backend (A373, stdlib only).

Audit of existing contract/inspection/driver/vehicle/site code before this
module (2026-12-21):
- ``pilot_driver_registry.py`` (A363) stores tenant-scoped driver/operator
  records with a synthetic licence label/class, licence expiry date,
  active/suspended/inactive status and read-only licence-expiry warnings. It
  has no general permit records (permit type label, site/vehicle/driver subject
  kind + label, issued+expiry dates, active/suspended/expired/revoked permit
  lifecycle). This module composes driver labels only as opaque safe labels and
  does not duplicate driver records, licence numbers or driver-expiry logic.
- ``pilot_contracts.py`` (A354) stores contract terms, renewal notice days and
  draft/active/expired/terminated contract lifecycle with document-reference
  labels; it is not a permit registry with issued/expiry dates, subject
  site/vehicle/driver labels, suspension/revocation lifecycle or expiry-due
  permit listing. It is not duplicated here.
- ``pilot_inspections.py`` (A367) stores asset inspection due/completed dates,
  pass/fail/conditional results and overdue queries; ``pilot_vehicle_registry.py``
  (A358), ``pilot_tank_registry.py`` (A365), ``pilot_site_registry.py`` (A346)
  and ``pilot_driver_registry.py`` (A363) are distinct asset/site/entity
  registries. ``pilot_legal_holds.py`` / ``pilot_consent_registry.py`` /
  ``pilot_access_reviews.py`` are unrelated hold/consent/review state machines.
- Repo-wide grep found no tenant-scoped permit registry or expiry-due permit
  capability and no ``pilot_permits.py``. This module therefore adds ONE new
  standalone backend module + tests without editing ``mining_server.py``,
  ``scripts/atlasiq`` or any other lane's files.

Important honesty boundary: records are synthetic **label-only operational
metadata**. Entering a permit type/subject label and dates NEVER claims or
proves that a real licence, permit, authority approval or legal permission is
held, issued, valid or verified. No authority/jurisdiction names, permit or
licence numbers, fees, prices, customers or external verification calls are
accepted, stored or generated; every public record explicitly carries
``labels_only=True``, ``real_permit_verified=False`` and the fixed
``label_only_notice``. Synthetic tests only. **NOT YET READY FOR PILOTS**
retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``PERMIT_ID_PREFIX='pmt_'`,
  ``SUBJECT_KINDS=('site','vehicle','driver')``,
  ``PERMIT_STATUSES=('active','suspended','expired','revoked')``,
  ``RAW_STATUSES=('active','suspended','revoked')``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``DEFAULT_MAX_PERMITS_PER_TENANT=500`` and
  ``HARD_MAX_PERMITS_PER_TENANT=1000``.
- ``PilotPermitRegistry(path, *, now=None, id_generator=None,
  max_permits_per_tenant=500)`` (aliases ``PermitRegistry``,
  ``PilotPermitStore``) persists tables ``pilot_permits`` and append-only
  ``pilot_permit_events`` in private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:``; context manager; idempotent
  close; invalid/empty/directory/symlink paths rejected before touching
  parents; closed stores refuse work). Callers may pass an isolated test path
  or the existing private ``pilot.sqlite3`` path for future wiring so existing
  backup sets include both tables without a new database file. Permit ids are
  generated ``pmt_<24 lowercase hex>`` by default or via optional
  ``id_generator(prefix)`` with bounded collision retry; identity is scoped by
  ``(tenant_id, permit_id)`` and the same ids/labels may exist independently in
  another tenant. Schema has no authority, jurisdiction, licence/permit
  number, fee, price, cost, currency, customer, contact, email, phone,
  address, secret, token, password or free-text-note columns.
- ``create_permit(tenant_id, *, permit_type_label, subject_kind, subject_label,
  issued_date, expiry_date, actor=None, at=None)`` validates clean bounded
  tenant, non-empty bounded UTF-8/control-free/secret-free permit type label
  (<=160 chars) and subject label (<=160 chars), ``subject_kind`` in
  ``SUBJECT_KINDS`` (site/vehicle/driver label category only; no foreign key or
  duplicate site/vehicle/driver registry), valid calendar ``issued_date`` and
  ``expiry_date`` (``date`` or strict ``YYYY-MM-DD``; equal allowed, expiry
  before issued rejected fixed ``expiry_date must not be before issued_date``),
  actor (default ``system``; secret-like actor text stored ``[REDACTED]``), and
  injected clock or explicit aware ``at``. Creates one ``active`` raw permit
  at revision 1 with UTC timestamps, enforces bounded per-tenant permit count,
  appends a ``created`` history event atomically; validation/limit failures
  write neither record nor event. Extra fields (authority/jurisdiction/permit
  number/licence number/fee/price/customer/contact etc.) are rejected static
  ``Unsupported fields are not accepted`` and never echoed.
- Computed lifecycle status uses the injected clock or explicit aware ``at``'s
  UTC calendar date on every read/mutation:
    * raw ``active`` with current UTC date strictly after ``expiry_date`` ->
      computed ``expired``; otherwise ``active`` (expiry day is still active,
      exact next UTC date is expired);
    * raw ``suspended`` -> computed ``suspended``; raw ``revoked`` -> computed
      ``revoked`` (manual suspension/revocation state takes precedence over
      date; item-level expiry-due listing still reports past dates honestly).
- ``set_status(tenant_id, permit_id, status, *, actor=None, reason=None,
  at=None)`` plus convenience ``suspend_permit``, ``activate_permit`` (alias
  ``reactivate_permit``) and ``revoke_permit`` only mutate own-tenant permits:
    * target ``expired`` is refused with ``PermitTransitionError('Expired
      status is derived from expiry date')`` — expiry is computed, never
      manually assigned;
    * same computed status for ``active``/``suspended``/``revoked`` is an
      idempotent no-op returning the current public record unchanged with no
      new event/revision/timestamp churn;
    * legal transitions: active -> suspended/revoked; suspended -> active (only
      when current UTC date is not after expiry date; otherwise
      ``PermitTransitionError('Expired permit cannot be reactivated')``) or
      revoked; revoked -> terminal (any different target raises
      ``PermitTransitionError('Revoked permit cannot change status')``);
      computed-expired active permits are terminal for status mutation (any
      target raises ``PermitTransitionError('Expired permit cannot change
      status')``);
    * legal status changes increment revision, update updated_by/at and
      status_changed_by/at, and append a ``status_changed`` event with
      previous/status/reason/revision; missing/foreign promotions raise generic
      ``PermitNotFoundError('Permit not found')`` without mutation.
- ``get_permit(tenant_id, permit_id, *, at=None)`` returns own-tenant public
  metadata evaluated at the resolved instant or ``None`` for missing/foreign
  ids. ``list_permits(tenant_id, *, status=None, subject_kind=None,
  subject_label=None, permit_type_label=None, limit=200, offset=0, at=None)``
  returns own-tenant records ordered ``(expiry_date ASC, permit_id ASC)`` with
  validated computed-status/subject-kind/label filters and strict bounded
  pagination; all rows are evaluated at one instant. Public record fields are
  tenant/permit ids, permit type label, subject kind/label, issued/expiry
  dates, computed ``status`` and ``is_active``/``is_suspended``/``is_expired``/
  ``is_revoked`` booleans, ``days_until_expiry`` (expiry minus current UTC date
  in days; negative when past, 0 on expiry day), ``evaluated_at``, revision,
  created/updated/status-change actor+UTC timestamp metadata, honesty fields
  ``labels_only=True``, ``real_permit_verified=False``, fixed
  ``label_only_notice`` and ``external_calls=0``.
- ``expiry_due_permits(tenant_id, *, warning_days=30, include_suspended=False,
  limit=200, offset=0, at=None)`` (alias ``expiry_due``) is a deterministic
  read-only expiry-due listing with ``warning_days`` integer 0..3650,
  strict boolean ``include_suspended`` and strict pagination. Considered
  permits are raw-active permits (including those already past expiry) plus
  raw-suspended permits only when ``include_suspended=True``; revoked permits
  are always excluded. Considered permits with ``expiry_date <= as_of_date +
  warning_days`` appear in ``items`` ordered ``(expiry_date ASC, permit_id
  ASC)``; each item has ``permit`` public record, ``days_until_expiry``
  (negative expired, 0 expiry day, positive upcoming), ``is_expired_expiry``
  boolean (True only when expiry date is before current UTC date) and
  ``warning`` in ``('expired','expiring_soon')``. Result has tenant_id,
  as_of_date, horizon_date, warning_days, checked_at, include_suspended,
  considered_count, total_due, expired_count, expiring_soon_count, items and
  count. The query never mutates records/events and never sends reminders.
- ``list_history``/``list_audit(tenant_id, permit_id=None, *, action=None,
  limit=200, offset=0)`` return own-tenant chronological append-only rows with
  optional permit/action filters and strict pagination. SQLite triggers reject
  permit DELETE, protect immutable identity/type/subject/issued/expiry/created
  fields and revision decreases, allow only legal raw status transitions, and
  reject any UPDATE/DELETE of event rows. Records are retained (no delete API).
- All validation/secret/notfound/transition/state/limit/storage errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, ids, dates, reasons or paths. No network, email, authority
  enquiry, notification sending, payment, provider, deployment, background
  thread or external action occurs. Litre-free metadata only; no fees/prices/
  customers/permits claimed. Synthetic tests only. **NOT YET READY FOR PILOTS**
  retained.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

PERMITS_TABLE = 'pilot_permits'
EVENTS_TABLE = 'pilot_permit_events'
PERMIT_ID_PREFIX = 'pmt_'
PERMIT_ID_PATTERN = r'^pmt_[0-9a-f]{24}$'
_PERMIT_ID_RE = re.compile(PERMIT_ID_PATTERN)
SUBJECT_KINDS = ('site', 'vehicle', 'driver')
PERMIT_STATUSES = ('active', 'suspended', 'expired', 'revoked')
RAW_STATUSES = ('active', 'suspended', 'revoked')
EVENT_ACTIONS = ('created', 'status_changed')
RAW_TRANSITIONS = {
    'active': ('suspended', 'revoked'),
    'suspended': ('active', 'revoked'),
    'revoked': (),
}
LABEL_ONLY_NOTICE = (
    'Synthetic label-only permit records; not evidence that a real licence or '
    'permit is held, issued, valid or verified.'
)
DEFAULT_MAX_PERMITS_PER_TENANT = 500
HARD_MAX_PERMITS_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_WARNING_DAYS = 3650
DEFAULT_WARNING_DAYS = 30
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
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
CREATE TABLE IF NOT EXISTS {PERMITS_TABLE} (
    tenant_id TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    permit_type_label TEXT NOT NULL,
    subject_kind TEXT NOT NULL CHECK(subject_kind IN ('site','vehicle','driver')),
    subject_label TEXT NOT NULL,
    issued_date TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    raw_status TEXT NOT NULL CHECK(raw_status IN (
        'active','suspended','revoked')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    PRIMARY KEY(tenant_id, permit_id),
    CHECK(expiry_date >= issued_date)
);
CREATE INDEX IF NOT EXISTS idx_pilot_permits_tenant_expiry
    ON {PERMITS_TABLE}(tenant_id, expiry_date, permit_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_permit_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_permits_no_delete
    BEFORE DELETE ON {PERMITS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot permit records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_permits_immutable
    BEFORE UPDATE ON {PERMITS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.permit_id IS NOT OLD.permit_id
      OR NEW.permit_type_label IS NOT OLD.permit_type_label
      OR NEW.subject_kind IS NOT OLD.subject_kind
      OR NEW.subject_label IS NOT OLD.subject_label
      OR NEW.issued_date IS NOT OLD.issued_date
      OR NEW.expiry_date IS NOT OLD.expiry_date
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot permit immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_permits_status_transition
    BEFORE UPDATE OF raw_status ON {PERMITS_TABLE}
    WHEN NOT (
        (OLD.raw_status = 'active' AND NEW.raw_status IN ('suspended','revoked'))
        OR (OLD.raw_status = 'suspended' AND NEW.raw_status IN ('active','revoked'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot permit invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_permit_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot permit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_permit_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot permit events are append-only'); END;
"""


class PermitRegistryError(ValueError):
    """Fixed, secret-free permit-registry error base."""

    status = 400
    code = 'permit_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PermitValidationError(PermitRegistryError):
    status = 422
    code = 'permit_validation_error'


class PermitSecretError(PermitValidationError):
    code = 'permit_secret_error'


class PermitNotFoundError(PermitRegistryError):
    status = 404
    code = 'permit_not_found'


class PermitStateError(PermitRegistryError):
    status = 409
    code = 'permit_state_error'


class PermitTransitionError(PermitStateError):
    code = 'permit_transition_error'


class PermitLimitError(PermitRegistryError):
    status = 409
    code = 'permit_limit_reached'


class PermitStorageError(PermitRegistryError):
    status = 503
    code = 'permit_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise PermitValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_permit_id(permit_id):
    if (not isinstance(permit_id, str) or not permit_id
            or len(permit_id) > MAX_ID_LENGTH
            or permit_id != permit_id.strip()
            or _has_control(permit_id)
            or _PERMIT_ID_RE.fullmatch(permit_id) is None):
        raise PermitValidationError('Permit id is invalid')
    return permit_id


def _clean_label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise PermitValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise PermitValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise PermitValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise PermitSecretError(
            f'{label} must not contain secret-like values')
    return cleaned


def _clean_subject_kind(subject_kind):
    if subject_kind not in SUBJECT_KINDS:
        raise PermitValidationError(
            'subject_kind must be one of: ' + ', '.join(SUBJECT_KINDS))
    return subject_kind


def _clean_status(value):
    if value not in PERMIT_STATUSES:
        raise PermitValidationError(
            'status must be one of: ' + ', '.join(PERMIT_STATUSES))
    return value


def _clean_date(value, label):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise PermitValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise PermitValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise PermitValidationError(message) from None
    return parsed.isoformat()


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise PermitValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise PermitValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise PermitValidationError('Reason is invalid')
    if _has_control(reason):
        raise PermitValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise PermitValidationError('Reason is invalid')
    return cleaned


def _clean_warning_days(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_DAYS:
        raise PermitValidationError(
            f'warning_days must be an integer from 0 to {MAX_WARNING_DAYS}')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise PermitValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise PermitValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise PermitValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise PermitValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise PermitValidationError(label) from None
    else:
        raise PermitValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PermitValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotPermitRegistry:
    """Private SQLite-backed tenant-scoped permit label registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_permits_per_tenant=DEFAULT_MAX_PERMITS_PER_TENANT):
        if (type(max_permits_per_tenant) is not int
                or not 1 <= max_permits_per_tenant
                <= HARD_MAX_PERMITS_PER_TENANT):
            raise PermitValidationError(
                'max_permits_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PERMITS_PER_TENANT}')
        if now is not None and not callable(now):
            raise PermitValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise PermitValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_permits_per_tenant = max_permits_per_tenant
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
            raise PermitStorageError(
                'Permit registry storage unavailable') from None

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
            raise PermitStorageError('Permit registry storage is closed')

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
            raise PermitValidationError(
                'Permit registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Permit registry clock is invalid')
        except PermitValidationError:
            raise PermitValidationError(
                'Permit registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_permit_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PERMIT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PERMIT_ID_PREFIX)
                except Exception:
                    raise PermitValidationError(
                        'Permit registry id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _PERMIT_ID_RE.fullmatch(candidate) is None):
                    raise PermitValidationError(
                        'Permit registry id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {PERMITS_TABLE}'
                ' WHERE tenant_id=? AND permit_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise PermitStorageError('Could not allocate permit id')

    @staticmethod
    def _computed_status(raw_status, expiry_date, today):
        if raw_status == 'active':
            try:
                expiry = date.fromisoformat(expiry_date)
            except (TypeError, ValueError):
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None
            if today > expiry:
                return 'expired'
        return raw_status

    @staticmethod
    def _days_until_expiry(expiry_date, today):
        try:
            expiry = date.fromisoformat(expiry_date)
        except (TypeError, ValueError):
            raise PermitStorageError(
                'Permit registry storage unavailable') from None
        return (expiry - today).days

    def _public_permit(self, row, instant):
        today = instant.date()
        status = self._computed_status(
            row['raw_status'], row['expiry_date'], today)
        days_until = self._days_until_expiry(row['expiry_date'], today)
        return {
            'tenant_id': row['tenant_id'],
            'permit_id': row['permit_id'],
            'permit_type_label': row['permit_type_label'],
            'subject_kind': row['subject_kind'],
            'subject_label': row['subject_label'],
            'issued_date': row['issued_date'],
            'expiry_date': row['expiry_date'],
            'status': status,
            'is_active': status == 'active',
            'is_suspended': status == 'suspended',
            'is_expired': status == 'expired',
            'is_revoked': status == 'revoked',
            'days_until_expiry': days_until,
            'evaluated_at': _iso(instant),
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'labels_only': True,
            'real_permit_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise PermitStorageError(
                'Permit registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise PermitStorageError(
                'Permit registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'permit_id': row['permit_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_permit_locked(self, tenant_id, permit_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {PERMITS_TABLE}'
                ' WHERE tenant_id=? AND permit_id=?',
                (tenant_id, permit_id)).fetchone()
        except sqlite3.Error:
            raise PermitStorageError(
                'Permit registry storage unavailable') from None

    def _append_history_locked(self, tenant_id, permit_id, action, actor, at,
                               detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError):
            raise PermitStorageError(
                'Permit registry storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, permit_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, permit_id, action, actor, at, encoded))

    def create_permit(self, tenant_id, *, permit_type_label, subject_kind,
                      subject_label, issued_date, expiry_date, actor=None,
                      at=None, **extra):
        """Create one label-only permit record with computed expiry lifecycle."""
        if extra:
            raise PermitValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        permit_type_label = _clean_label(
            permit_type_label, 'Permit type label')
        subject_kind = _clean_subject_kind(subject_kind)
        subject_label = _clean_label(subject_label, 'Subject label')
        issued_date = _clean_date(issued_date, 'issued_date')
        expiry_date = _clean_date(expiry_date, 'expiry_date')
        if expiry_date < issued_date:
            raise PermitValidationError(
                'expiry_date must not be before issued_date')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {PERMITS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_permits_per_tenant:
                    self._rollback_quietly()
                    raise PermitLimitError(
                        'Permit limit reached for this tenant')
                permit_id = self._new_permit_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {PERMITS_TABLE}'
                    '(tenant_id, permit_id, permit_type_label, subject_kind,'
                    ' subject_label, issued_date, expiry_date, raw_status,'
                    ' revision, created_by, created_at, updated_by, updated_at,'
                    ' status_changed_by, status_changed_at)'
                    " VALUES(?,?,?,?,?,?,?,'active',1,?,?,?,?,NULL,NULL)",
                    (tenant_id, permit_id, permit_type_label, subject_kind,
                     subject_label, issued_date, expiry_date, actor, at_iso,
                     actor, at_iso))
                computed = self._computed_status(
                    'active', expiry_date, instant.date())
                self._append_history_locked(
                    tenant_id, permit_id, 'created', actor, at_iso, {
                        'permit_type_label': permit_type_label,
                        'subject_kind': subject_kind,
                        'subject_label': subject_label,
                        'issued_date': issued_date,
                        'expiry_date': expiry_date,
                        'status': computed,
                        'revision': 1,
                    })
                self._db.commit()
                row = self._fetch_permit_locked(tenant_id, permit_id)
                if row is None:
                    raise PermitStorageError(
                        'Permit registry storage unavailable')
                return self._public_permit(row, instant)
            except PermitRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None

    def get_permit(self, tenant_id, permit_id, *, at=None):
        """Return own-tenant public permit metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        permit_id = _clean_permit_id(permit_id)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            row = self._fetch_permit_locked(tenant_id, permit_id)
            return None if row is None else self._public_permit(row, instant)

    def list_permits(self, tenant_id, *, status=None, subject_kind=None,
                     subject_label=None, permit_type_label=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant permits deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        if subject_kind is not None:
            subject_kind = _clean_subject_kind(subject_kind)
        if subject_label is not None:
            subject_label = _clean_label(subject_label, 'Subject label')
        if permit_type_label is not None:
            permit_type_label = _clean_label(
                permit_type_label, 'Permit type label')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {PERMITS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY expiry_date ASC, permit_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None
            records = [self._public_permit(row, instant) for row in rows]
            if status is not None:
                records = [item for item in records
                           if item['status'] == status]
            if subject_kind is not None:
                records = [item for item in records
                           if item['subject_kind'] == subject_kind]
            if subject_label is not None:
                records = [item for item in records
                           if item['subject_label'] == subject_label]
            if permit_type_label is not None:
                records = [item for item in records
                           if item['permit_type_label'] == permit_type_label]
            return records[offset:offset + limit]

    def set_status(self, tenant_id, permit_id, status, *, actor=None,
                   reason=None, at=None, **extra):
        """Apply legal own-tenant permit lifecycle status transition."""
        if extra:
            raise PermitValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        permit_id = _clean_permit_id(permit_id)
        status = _clean_status(status)
        if status == 'expired':
            raise PermitTransitionError(
                'Expired status is derived from expiry date')
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                today = instant.date()
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_permit_locked(tenant_id, permit_id)
                if row is None:
                    self._rollback_quietly()
                    raise PermitNotFoundError('Permit not found')
                raw_status = row['raw_status']
                previous = self._computed_status(
                    raw_status, row['expiry_date'], today)
                if previous == 'revoked':
                    self._rollback_quietly()
                    if status == 'revoked':
                        return self._public_permit(row, instant)
                    raise PermitTransitionError(
                        'Revoked permit cannot change status')
                if previous == 'expired':
                    self._rollback_quietly()
                    raise PermitTransitionError(
                        'Expired permit cannot change status')
                if status == previous:
                    self._rollback_quietly()
                    return self._public_permit(row, instant)
                if (previous == 'suspended' and status == 'active'
                        and today > date.fromisoformat(row['expiry_date'])):
                    self._rollback_quietly()
                    raise PermitTransitionError(
                        'Expired permit cannot be reactivated')
                if status not in RAW_TRANSITIONS[raw_status]:
                    self._rollback_quietly()
                    raise PermitTransitionError(
                        'Invalid permit status transition from '
                        f'{previous} to {status}')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {PERMITS_TABLE} SET raw_status=?, revision=?,'
                    ' updated_by=?, updated_at=?, status_changed_by=?,'
                    ' status_changed_at=? WHERE tenant_id=? AND permit_id=?',
                    (status, revision, actor, at_iso, actor, at_iso,
                     tenant_id, permit_id))
                new_status = self._computed_status(
                    status, row['expiry_date'], today)
                self._append_history_locked(
                    tenant_id, permit_id, 'status_changed', actor, at_iso, {
                        'previous_status': previous,
                        'status': new_status,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_permit_locked(tenant_id, permit_id)
                if updated is None:
                    raise PermitStorageError(
                        'Permit registry storage unavailable')
                return self._public_permit(updated, instant)
            except PermitRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None

    def suspend_permit(self, tenant_id, permit_id, *, actor=None, reason=None,
                       at=None, **extra):
        """Suspend one own-tenant active unexpired permit."""
        if extra:
            raise PermitValidationError(
                'Unsupported fields are not accepted')
        return self.set_status(
            tenant_id, permit_id, 'suspended', actor=actor, reason=reason,
            at=at)

    def activate_permit(self, tenant_id, permit_id, *, actor=None, reason=None,
                        at=None, **extra):
        """Reactivate one own-tenant suspended unexpired permit."""
        if extra:
            raise PermitValidationError(
                'Unsupported fields are not accepted')
        return self.set_status(
            tenant_id, permit_id, 'active', actor=actor, reason=reason, at=at)

    reactivate_permit = activate_permit

    def revoke_permit(self, tenant_id, permit_id, *, actor=None, reason=None,
                      at=None, **extra):
        """Revoke one own-tenant active/suspended unexpired permit."""
        if extra:
            raise PermitValidationError(
                'Unsupported fields are not accepted')
        return self.set_status(
            tenant_id, permit_id, 'revoked', actor=actor, reason=reason,
            at=at)

    def expiry_due_permits(self, tenant_id, *, warning_days=DEFAULT_WARNING_DAYS,
                           include_suspended=False, limit=DEFAULT_LIST_LIMIT,
                           offset=0, at=None):
        """Read-only expiry-due listing for own-tenant active/suspended permits."""
        tenant_id = _clean_tenant_id(tenant_id)
        warning_days = _clean_warning_days(warning_days)
        if type(include_suspended) is not bool:
            raise PermitValidationError('include_suspended must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            today = instant.date()
            horizon = today + timedelta(days=warning_days)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {PERMITS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY expiry_date ASC, permit_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None
            considered = []
            for row in rows:
                raw_status = row['raw_status']
                if raw_status == 'active':
                    considered.append(row)
                elif raw_status == 'suspended' and include_suspended:
                    considered.append(row)
            matched = []
            for row in considered:
                expiry = date.fromisoformat(row['expiry_date'])
                if expiry <= horizon:
                    matched.append(row)
            expired_count = 0
            expiring_soon_count = 0
            items = []
            for row in matched:
                expiry = date.fromisoformat(row['expiry_date'])
                days_until = (expiry - today).days
                is_expired_expiry = days_until < 0
                if is_expired_expiry:
                    expired_count += 1
                else:
                    expiring_soon_count += 1
                items.append({
                    'permit': self._public_permit(row, instant),
                    'days_until_expiry': days_until,
                    'is_expired_expiry': is_expired_expiry,
                    'warning': (
                        'expired' if is_expired_expiry else 'expiring_soon'),
                })
            page = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'as_of_date': today.isoformat(),
                'horizon_date': horizon.isoformat(),
                'warning_days': warning_days,
                'checked_at': _iso(instant),
                'include_suspended': include_suspended,
                'considered_count': len(considered),
                'total_due': len(matched),
                'expired_count': expired_count,
                'expiring_soon_count': expiring_soon_count,
                'items': page,
                'count': len(page),
            }

    expiry_due = expiry_due_permits

    def list_history(self, tenant_id, permit_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only permit history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if permit_id is not None:
            permit_id = _clean_permit_id(permit_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise PermitValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if permit_id is not None:
            query += ' AND permit_id=?'
            params.append(permit_id)
        if action is not None:
            query += ' AND action=?'
            params.append(action)
        query += ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise PermitStorageError(
                    'Permit registry storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, permit_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant audit rows)."""
        return self.list_history(
            tenant_id, permit_id, action=action, limit=limit, offset=offset)


PermitRegistry = PilotPermitRegistry
PilotPermitStore = PilotPermitRegistry

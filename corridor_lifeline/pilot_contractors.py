"""Tenant-scoped pilot contractor registry backend (A393, stdlib only).

Audit of neighbouring pilot modules before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores consignment/load labels, mass/volume,
  carrier/vehicle labels and booked/in-transit/delivered/cancelled lifecycle;
  it has no contractor company/trade/site records, engagement window,
  invited/active/suspended/closed contractor lifecycle or compliance label.
- ``pilot_driver_registry.py`` (A363) and ``pilot_vehicle_registry.py`` (A358)
  store driver/licence and vehicle/tanker records; ``pilot_inspections.py``
  (A367) stores asset inspection due/completed dates and results;
  ``pilot_permits.py`` (A373) stores label-only permits with issued/expiry
  dates; ``pilot_shift_handovers.py`` (A382) stores operator shift handovers;
  ``pilot_chain_of_responsibility.py`` (A391) stores party responsibility
  labels and pending/acknowledged/revoked lifecycle. None stores tenant
  contractor company/trade/site records, engagement windows, an
  invited->active->suspended/closed lifecycle and a caller-supplied compliance
  label. Existing modules are audited, not edited or duplicated.

Honesty boundary (caller-supplied labels only): every record is synthetic
label metadata. The compliance label is caller-supplied and unverified; it is
NOT evidence of real company identity, licence, insurance, permit,
qualification or a contractual engagement, and no verification/network call
is made. Every public record carries ``labels_only=True``,
``compliance_verified=False``, ``identity_verified=False``,
``licence_verified=False``, the fixed ``label_only_notice`` and
``external_calls=0``. No secrets, contact/PII fields or prices are stored.
Synthetic temp SQLite fixtures only; **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``CONTRACTOR_ID_PREFIX='ctr_'``,
  ``CONTRACTOR_ID_PATTERN=r'^ctr_[0-9a-f]{24}$'``,
  ``CONTRACTOR_STATUSES=('invited','active','suspended','closed')``,
  ``LEGAL_TRANSITIONS={'invited':('active',),
  'active':('suspended','closed'),
  'suspended':('active','closed'),'closed':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``.
- ``PilotContractorRegistry(path, *, now=None, id_generator=None,
  max_contractors_per_tenant=500)`` (aliases ``PilotContractorStore``/
  ``ContractorRegistry``/``ContractorStore``) persists private SQLite tables
  ``pilot_contractors`` and append-only ``pilot_contractor_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; blank/invalid/directory/symlink paths
  rejected; closed/invalid storage raises fixed 503 error). Callers may pass
  the existing private ``pilot.sqlite3`` path for future coordinated wiring
  without a new database file. Contractor ids default ``ctr_<24 lowercase
  hex>`` or optional callable ``id_generator(prefix)`` with bounded collision
  retry; identity is scoped by ``(tenant_id, contractor_id)`` and same ids/
  labels may exist independently in another tenant.
- ``create_contractor(tenant_id, *, company_label, trade_label, site_label,
  compliance_label, engagement_start, engagement_end, actor=None, at=None)``
  validates clean bounded secret/PII-free labels (company/trade/site/
  compliance <=160 chars; trimmed display, NFKC/whitespace/casefold filter
  keys), timezone-aware engagement window (aware datetime/ISO-8601/finite
  epoch seconds normalized UTC microseconds; strict ``engagement_end >
  engagement_start``), actor (default ``system``; secret-like actor stored
  ``[REDACTED]``), injected clock/explicit aware ``at``, and rejects
  unsupported extra fields. Creates one ``invited`` revision-1 record and
  appends a ``created`` event atomically; per-tenant total cap is enforced
  transactionally; failures write neither record nor event.
- ``set_status(tenant_id, contractor_id, status, *, actor=None, reason=None,
  at=None)`` plus convenience ``activate_contractor``,
  ``suspend_contractor`` and ``close_contractor`` enforce status in
  ``CONTRACTOR_STATUSES``: same status is an idempotent no-op with no event/
  revision/timestamp churn; closed is terminal; legal transitions are
  invited->active, active->suspended/closed and suspended->active/closed;
  illegal transitions raise fixed transition errors. Legal changes increment
  revision, update updated/status-changed metadata and append a
  ``status_changed`` event with previous/status/reason/revision detail
  atomically; missing/foreign ids raise generic ``ContractorNotFoundError(
  'Contractor not found')`` without mutation/events; all failures roll back.
- Read-only ``get_contractor(tenant_id, contractor_id)`` returns own-tenant
  public metadata or ``None`` for missing/foreign ids. ``list_contractors(
  tenant_id, *, status=None, company_label=None, trade_label=None,
  site_label=None, limit=200, offset=0)`` returns own-tenant records ordered
  ``(company_key ASC, contractor_id ASC)`` with validated status/label
  filters and strict bounded pagination. ``list_history(tenant_id,
  contractor_id=None, *, action=None, limit=200, offset=0)`` (aliases
  ``list_events``/``list_audit``) and ``get_history(tenant_id,
  contractor_id, *, action=None, limit=200, offset=0)`` return chronological
  append-only events with ``event_id, tenant_id, contractor_id, action, actor,
  at, detail``. SQLite triggers retain records (no DELETE), protect immutable
  identity/company/trade/site/compliance/engagement/created fields and
  increasing revision, reject updates after closed, enforce legal status
  transitions and metadata, and reject event UPDATE/DELETE.
- All validation/secret/not-found/state/transition/limit/storage errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, ids, reasons or paths.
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

CONTRACTORS_TABLE = 'pilot_contractors'
CONTRACTOR_EVENTS_TABLE = 'pilot_contractor_events'
CONTRACTOR_ID_PREFIX = 'ctr_'
CONTRACTOR_ID_PATTERN = r'^ctr_[0-9a-f]{24}$'
_CONTRACTOR_ID_RE = re.compile(CONTRACTOR_ID_PATTERN)
CONTRACTOR_STATUSES = ('invited', 'active', 'suspended', 'closed')
LEGAL_TRANSITIONS = {
    'invited': ('active',),
    'active': ('suspended', 'closed'),
    'suspended': ('active', 'closed'),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
LABEL_ONLY_NOTICE = (
    'Synthetic contractor label record only; compliance label is '
    'caller-supplied and unverified, not evidence of real company identity, '
    'licence, insurance, permit, qualification or contractual engagement.'
)
DEFAULT_MAX_CONTRACTORS_PER_TENANT = 500
HARD_MAX_CONTRACTORS_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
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
_PII_TEXT = re.compile(
    r'(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_PHONE_CANDIDATE = re.compile(r'(?<!\d)\+?\d[\d().\-\s]{7,}\d(?!\d)')


def _has_pii(value):
    if _PII_TEXT.search(value):
        return True
    return any(
        sum(char.isdigit() for char in match.group(0)) >= 10
        for match in _PHONE_CANDIDATE.finditer(value))


_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {CONTRACTORS_TABLE} (
    tenant_id TEXT NOT NULL,
    contractor_id TEXT NOT NULL,
    company_label TEXT NOT NULL,
    company_key TEXT NOT NULL,
    trade_label TEXT NOT NULL,
    trade_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    compliance_label TEXT NOT NULL,
    engagement_start TEXT NOT NULL,
    engagement_end TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'invited','active','suspended','closed')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    PRIMARY KEY(tenant_id, contractor_id),
    CHECK(engagement_end > engagement_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_contractors_tenant_company
    ON {CONTRACTORS_TABLE}(tenant_id, company_key, contractor_id);
CREATE TABLE IF NOT EXISTS {CONTRACTOR_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    contractor_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_contractor_events_tenant
    ON {CONTRACTOR_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractors_no_delete
    BEFORE DELETE ON {CONTRACTORS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contractor records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractors_immutable
    BEFORE UPDATE ON {CONTRACTORS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.contractor_id IS NOT OLD.contractor_id
      OR NEW.company_label IS NOT OLD.company_label
      OR NEW.company_key IS NOT OLD.company_key
      OR NEW.trade_label IS NOT OLD.trade_label
      OR NEW.trade_key IS NOT OLD.trade_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.compliance_label IS NOT OLD.compliance_label
      OR NEW.engagement_start IS NOT OLD.engagement_start
      OR NEW.engagement_end IS NOT OLD.engagement_end
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot contractor immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractors_closed_terminal
    BEFORE UPDATE ON {CONTRACTORS_TABLE}
    WHEN OLD.status = 'closed'
    BEGIN SELECT RAISE(ABORT, 'pilot contractor record is closed and immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractors_status_transition
    BEFORE UPDATE OF status ON {CONTRACTORS_TABLE}
    WHEN NEW.status IS NOT OLD.status
      AND NOT (
        (OLD.status = 'invited' AND NEW.status = 'active')
        OR (OLD.status = 'active' AND NEW.status IN ('suspended','closed'))
        OR (OLD.status = 'suspended' AND NEW.status IN ('active','closed'))
      )
    BEGIN SELECT RAISE(ABORT, 'pilot contractor invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractors_status_metadata
    BEFORE UPDATE ON {CONTRACTORS_TABLE}
    WHEN NEW.status = OLD.status
      OR NEW.status_changed_by IS NULL
      OR NEW.status_changed_at IS NULL
    BEGIN SELECT RAISE(ABORT, 'pilot contractor lifecycle metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractor_events_no_update
    BEFORE UPDATE ON {CONTRACTOR_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contractor events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contractor_events_no_delete
    BEFORE DELETE ON {CONTRACTOR_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contractor events are append-only'); END;
"""


class ContractorRegistryError(ValueError):
    """Fixed, secret-free contractor-registry error base."""

    status = 400
    code = 'contractor_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ContractorValidationError(ContractorRegistryError):
    status = 422
    code = 'contractor_validation_error'


class ContractorSecretError(ContractorValidationError):
    code = 'contractor_secret_error'


class ContractorNotFoundError(ContractorRegistryError):
    status = 404
    code = 'contractor_not_found'


class ContractorStateError(ContractorRegistryError):
    status = 409
    code = 'contractor_state_error'


class ContractorTransitionError(ContractorStateError):
    code = 'contractor_transition_error'


class ContractorLimitError(ContractorRegistryError):
    status = 409
    code = 'contractor_limit_reached'


class ContractorStorageError(ContractorRegistryError):
    status = 503
    code = 'contractor_storage_unavailable'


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
        raise ContractorValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_contractor_id(contractor_id):
    if (not isinstance(contractor_id, str) or not contractor_id
            or len(contractor_id) > MAX_ID_LENGTH
            or contractor_id != contractor_id.strip()
            or _has_control(contractor_id)
            or _CONTRACTOR_ID_RE.fullmatch(contractor_id) is None):
        raise ContractorValidationError('Contractor id is invalid')
    return contractor_id


def _clean_label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ContractorValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ContractorValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise ContractorValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise ContractorSecretError(
            f'{label} must not contain secret-like values')
    if _has_pii(cleaned):
        raise ContractorValidationError(
            f'{label} must not contain contact or personal data')
    return cleaned


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    collapsed = ' '.join(normalized.split())
    return collapsed.casefold()


def _clean_status(status):
    if status not in CONTRACTOR_STATUSES:
        raise ContractorValidationError(
            'status must be one of: ' + ', '.join(CONTRACTOR_STATUSES))
    return status


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise ContractorValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise ContractorValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise ContractorValidationError('Reason is invalid')
    if _has_control(reason):
        raise ContractorValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise ContractorValidationError('Reason is invalid')
    if _has_pii(cleaned):
        raise ContractorValidationError('Reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ContractorValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ContractorValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ContractorValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ContractorValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ContractorValidationError(label) from None
    else:
        raise ContractorValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ContractorValidationError(label) from None


def _clean_engagement_start(value):
    return _coerce_instant(value, 'engagement_start must be a timezone-aware '
                                 'timestamp')


def _clean_engagement_end(value):
    return _coerce_instant(value, 'engagement_end must be a timezone-aware '
                                 'timestamp')


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotContractorRegistry:
    """Private SQLite-backed tenant-scoped contractor registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_contractors_per_tenant=DEFAULT_MAX_CONTRACTORS_PER_TENANT):
        if (type(max_contractors_per_tenant) is not int
                or not 1 <= max_contractors_per_tenant
                <= HARD_MAX_CONTRACTORS_PER_TENANT):
            raise ContractorValidationError(
                'max_contractors_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CONTRACTORS_PER_TENANT}')
        if now is not None and not callable(now):
            raise ContractorValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ContractorValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_contractors_per_tenant = max_contractors_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path).strip() or self.path.is_symlink()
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
            raise ContractorStorageError(
                'Contractor registry storage unavailable') from None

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
            raise ContractorStorageError(
                'Contractor registry storage is closed')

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
            raise ContractorValidationError(
                'Contractor registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Contractor registry clock is invalid')
        except ContractorValidationError:
            raise ContractorValidationError(
                'Contractor registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_contractor_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = CONTRACTOR_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(CONTRACTOR_ID_PREFIX)
                except Exception:
                    raise ContractorValidationError(
                        'Contractor registry id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _CONTRACTOR_ID_RE.fullmatch(candidate) is None):
                    raise ContractorValidationError(
                        'Contractor registry id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {CONTRACTORS_TABLE}'
                ' WHERE tenant_id=? AND contractor_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise ContractorStorageError('Could not allocate contractor id')

    def _public_contractor(self, row):
        return {
            'tenant_id': row['tenant_id'],
            'contractor_id': row['contractor_id'],
            'company_label': row['company_label'],
            'trade_label': row['trade_label'],
            'site_label': row['site_label'],
            'compliance_label': row['compliance_label'],
            'engagement_start': row['engagement_start'],
            'engagement_end': row['engagement_end'],
            'status': row['status'],
            'is_invited': row['status'] == 'invited',
            'is_active': row['status'] == 'active',
            'is_suspended': row['status'] == 'suspended',
            'is_closed': row['status'] == 'closed',
            'revision': row['revision'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'labels_only': True,
            'compliance_verified': False,
            'identity_verified': False,
            'licence_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            detail = {}
        return {
            'event_id': row['event_id'],
            'tenant_id': row['tenant_id'],
            'contractor_id': row['contractor_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_contractor_locked(self, tenant_id, contractor_id):
        return self._db.execute(
            f'SELECT * FROM {CONTRACTORS_TABLE}'
            ' WHERE tenant_id=? AND contractor_id=?',
            (tenant_id, contractor_id)).fetchone()

    def _append_history_locked(self, tenant_id, contractor_id, action,
                               actor, at, detail):
        self._db.execute(
            f'INSERT INTO {CONTRACTOR_EVENTS_TABLE}'
            ' (tenant_id, contractor_id, action, actor, at, detail)'
            ' VALUES (?,?,?,?,?,?)',
            (tenant_id, contractor_id, action, actor, at,
             json.dumps(detail, sort_keys=True, separators=(',', ':'),
                        allow_nan=False)))

    def create_contractor(
            self, tenant_id, *, company_label, trade_label, site_label,
            compliance_label, engagement_start, engagement_end, actor=None,
            at=None, **extra):
        if extra:
            raise ContractorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        company = _clean_label(company_label, 'Company label')
        trade = _clean_label(trade_label, 'Trade label')
        site = _clean_label(site_label, 'Site label')
        compliance = _clean_label(compliance_label, 'Compliance label')
        start = _clean_engagement_start(engagement_start)
        end = _clean_engagement_end(engagement_end)
        if end <= start:
            raise ContractorValidationError(
                'engagement_end must be after engagement_start')
        cleaned_actor = _clean_actor(actor)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        company_key = _label_key(company)
        trade_key = _label_key(trade)
        site_key = _label_key(site)
        start_iso = _iso(start)
        end_iso = _iso(end)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count = self._db.execute(
                    f'SELECT COUNT(*) FROM {CONTRACTORS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count >= self.max_contractors_per_tenant:
                    self._rollback_quietly()
                    raise ContractorLimitError(
                        'Contractor limit reached for this tenant')
                contractor_id = self._new_contractor_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {CONTRACTORS_TABLE}'
                    ' (tenant_id, contractor_id, company_label, company_key,'
                    ' trade_label, trade_key, site_label, site_key,'
                    ' compliance_label, engagement_start, engagement_end,'
                    ' status, revision, created_by, created_at, updated_by,'
                    ' updated_at, status_changed_by, status_changed_at)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, contractor_id, company, company_key, trade,
                     trade_key, site, site_key, compliance, start_iso,
                     end_iso, 'invited', 1, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, None, None))
                self._append_history_locked(
                    tenant_id, contractor_id, 'created', cleaned_actor,
                    timestamp,
                    {'company_label': company, 'trade_label': trade,
                     'site_label': site, 'compliance_label': compliance,
                     'engagement_start': start_iso,
                     'engagement_end': end_iso, 'status': 'invited',
                     'revision': 1})
                self._db.commit()
            except ContractorRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ContractorStorageError(
                    'Contractor registry storage unavailable') from None
            row = self._fetch_contractor_locked(tenant_id, contractor_id)
            if row is None:
                raise ContractorStorageError(
                    'Contractor registry storage unavailable')
            return self._public_contractor(row)

    create_record = create_contractor

    def get_contractor(self, tenant_id, contractor_id):
        tenant_id = _clean_tenant_id(tenant_id)
        contractor_id = _clean_contractor_id(contractor_id)
        self._require_open()
        with self._lock:
            try:
                row = self._fetch_contractor_locked(tenant_id, contractor_id)
            except sqlite3.Error:
                raise ContractorStorageError(
                    'Contractor registry storage unavailable') from None
        if row is None:
            return None
        return self._public_contractor(row)

    get_record = get_contractor

    def list_contractors(
            self, tenant_id, *, status=None, company_label=None,
            trade_label=None, site_label=None, limit=DEFAULT_LIST_LIMIT,
            offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        company_key = (_label_key(_clean_label(company_label, 'Company label'))
                       if company_label is not None else None)
        trade_key = (_label_key(_clean_label(trade_label, 'Trade label'))
                     if trade_label is not None else None)
        site_key = (_label_key(_clean_label(site_label, 'Site label'))
                    if site_label is not None else None)
        limit, offset = _clean_limit_offset(limit, offset)
        self._require_open()
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if company_key is not None:
            clauses.append('company_key=?')
            params.append(company_key)
        if trade_key is not None:
            clauses.append('trade_key=?')
            params.append(trade_key)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        query = (f'SELECT * FROM {CONTRACTORS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY company_key ASC, contractor_id ASC'
                 ' LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ContractorStorageError(
                    'Contractor registry storage unavailable') from None
        return [self._public_contractor(row) for row in rows]

    list_records = list_contractors

    def set_status(
            self, tenant_id, contractor_id, status, *, actor=None, reason=None,
            at=None, **extra):
        if extra:
            raise ContractorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        contractor_id = _clean_contractor_id(contractor_id)
        status = _clean_status(status)
        cleaned_actor = _clean_actor(actor)
        cleaned_reason = _clean_reason(reason)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_contractor_locked(tenant_id, contractor_id)
                if row is None:
                    self._rollback_quietly()
                    raise ContractorNotFoundError('Contractor not found')
                old_status = row['status']
                if old_status == status:
                    self._rollback_quietly()
                    return self._public_contractor(row)
                if old_status == 'closed':
                    self._rollback_quietly()
                    raise ContractorStateError(
                        'Closed contractor cannot change status')
                if status not in LEGAL_TRANSITIONS[old_status]:
                    self._rollback_quietly()
                    raise ContractorTransitionError(
                        'Contractor status transition is not allowed')
                revision = row['revision'] + 1
                self._db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET status=?, revision=?,'
                    ' updated_by=?, updated_at=?, status_changed_by=?,'
                    ' status_changed_at=?'
                    ' WHERE tenant_id=? AND contractor_id=?',
                    (status, revision, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, tenant_id, contractor_id))
                self._append_history_locked(
                    tenant_id, contractor_id, 'status_changed', cleaned_actor,
                    timestamp,
                    {'previous_status': old_status, 'status': status,
                     'reason': cleaned_reason, 'revision': revision})
                self._db.commit()
                updated = self._fetch_contractor_locked(
                    tenant_id, contractor_id)
            except ContractorRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ContractorStorageError(
                    'Contractor registry storage unavailable') from None
            if updated is None:
                raise ContractorStorageError(
                    'Contractor registry storage unavailable')
            return self._public_contractor(updated)

    def activate_contractor(self, tenant_id, contractor_id, *, actor=None,
                            reason=None, at=None):
        return self.set_status(
            tenant_id, contractor_id, 'active', actor=actor, reason=reason,
            at=at)

    def suspend_contractor(self, tenant_id, contractor_id, *, actor=None,
                           reason=None, at=None):
        return self.set_status(
            tenant_id, contractor_id, 'suspended', actor=actor, reason=reason,
            at=at)

    def close_contractor(self, tenant_id, contractor_id, *, actor=None,
                         reason=None, at=None):
        return self.set_status(
            tenant_id, contractor_id, 'closed', actor=actor, reason=reason,
            at=at)

    def list_history(
            self, tenant_id, contractor_id=None, *, action=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if contractor_id is not None:
            contractor_id = _clean_contractor_id(contractor_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise ContractorValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if contractor_id is not None:
            clauses.append('contractor_id=?')
            params.append(contractor_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        query = (f'SELECT * FROM {CONTRACTOR_EVENTS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        self._require_open()
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ContractorStorageError(
                    'Contractor registry storage unavailable') from None
        return [self._history_record(row) for row in rows]

    def list_events(self, tenant_id, contractor_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, contractor_id, action=action, limit=limit,
            offset=offset)

    def list_audit(self, tenant_id, contractor_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, contractor_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, contractor_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, contractor_id, action=action, limit=limit,
            offset=offset)


PilotContractorStore = PilotContractorRegistry
ContractorRegistry = PilotContractorRegistry
ContractorStore = PilotContractorRegistry

__all__ = [
    'CONTRACTORS_TABLE',
    'CONTRACTOR_EVENTS_TABLE',
    'CONTRACTOR_ID_PREFIX',
    'CONTRACTOR_ID_PATTERN',
    'CONTRACTOR_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'LABEL_ONLY_NOTICE',
    'DEFAULT_MAX_CONTRACTORS_PER_TENANT',
    'HARD_MAX_CONTRACTORS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'ContractorRegistryError',
    'ContractorValidationError',
    'ContractorSecretError',
    'ContractorNotFoundError',
    'ContractorStateError',
    'ContractorTransitionError',
    'ContractorLimitError',
    'ContractorStorageError',
    'PilotContractorRegistry',
    'PilotContractorStore',
    'ContractorRegistry',
    'ContractorStore',
]

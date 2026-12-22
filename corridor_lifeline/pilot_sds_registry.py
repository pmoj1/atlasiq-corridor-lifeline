"""Tenant-scoped pilot safety data sheet (SDS) registry backend (A425, stdlib only).

Audit of related pilot document/chemical/safety modules before adding this
module (2026-12-22):
- ``pilot_document_store.py`` (A295) stores validated document-upload metadata,
  extraction summaries and column-mapping/review state (no raw file bytes or
  SDS domain records); ``pilot_document_ingestion.py`` (A289) is the upload
  validation/extraction/mapping pipeline, not an SDS registry with chemical/
  supplier/site labels, revision/review-due dates, warning windows, active/
  superseded/archived lifecycle or due/rollup queries. This module does not
  import or edit either.
- ``pilot_dangerous_goods.py`` (A389) stores dangerous-goods declaration
  metadata (UN number/class/packing group/quantity/unit/packaging labels) with
  a draft/declared/accepted/rejected/closed lifecycle; it does not store SDS
  records, supplier labels, revision dates, review-due windows or document
  lifecycle. ``pilot_waste_manifests.py`` (A395) stores waste manifest
  labels/quantities/lifecycle; ``pilot_tank_registry.py`` (A365) stores tank
  inventory metrics; ``pilot_pressure_vessels.py`` (A412), spill kits (A418),
  fire equipment (A399), gas detectors (A414), lifting equipment (A405) and
  inspections (A367) store equipment/vessel/inspection assets. None is an SDS
  registry.
- ``pilot_toolbox_talks.py`` (A398), ``pilot_training_records.py`` (A383) and
  ``pilot_permits.py`` (A373) store talks/training/permit labels and dates,
  not SDS records. Repo-wide grep found no SDS/safety-data-sheet registry or
  ``corridor_lifeline/pilot_sds_registry.py`` / ``tests/
  test_pilot_sds_registry.py``; both target paths were free on origin. No
  existing capability was found to extend or duplicate; this module adds ONE
  new standalone stdlib backend module + synthetic tests and edits no existing
  file (including ``mining_server.py``, ``scripts/atlasiq`` or OpenAPI).

Honesty boundary (caller-supplied labels/values/dates only; no real SDS
content, chemical safety, hazard classification, regulatory/legal compliance
or certification claim):
- Every record is synthetic caller-supplied metadata only. ``chemical_label``,
  ``supplier_label`` and ``site_label`` are opaque bounded display/filter
  labels, not verified chemicals, suppliers, sites, hazard statements or
  regulatory identifiers. ``revision_date`` and ``review_due_date`` are
  caller-supplied local calendar dates used only for deterministic due/overdue
  flags and queries. This module does not fetch, store or validate any actual
  safety data sheet, chemical hazard, GHS/classification, exposure limit,
  first-aid or handling instruction, and does not provide chemical safety,
  medical, legal, regulatory or compliance advice/certification.
- Every public record carries ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``real_sds_content_retrieved=False``,
  ``chemical_hazard_classification_performed=False``,
  ``safety_advice_provided=False``, ``regulatory_compliance_claimed=False``,
  ``certification_claimed=False``, fixed ``caller_supplied_notice`` and
  ``external_calls=0``. No customer, contact, email, phone, address, licence,
  price, cost, currency, free-text notes, SDS body/attachment or secret fields
  exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``SDS_RECORDS_TABLE='pilot_sds_records'``,
  ``SDS_EVENTS_TABLE='pilot_sds_record_events'``,
  ``SDS_ID_PREFIX='sds_'``, ``SDS_ID_PATTERN=r'^sds_[0-9a-f]{24}$'``,
  ``STATUSES=('active','superseded','archived')``,
  ``ACTIVE_STATUSES=('active',)``,
  ``LEGAL_TRANSITIONS={'active':('superseded','archived'),
  'superseded':('archived',),'archived':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``GROUP_BYS=('site','supplier','status')``,
  ``DUE_STATES=('inactive','not_due','due_soon','due_today','overdue')``,
  ``DEFAULT_WARNING_WINDOW_DAYS=30``,
  ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_SDS_PER_TENANT=2000`` /
  ``HARD_MAX_SDS_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotSdsRegistry(path, *, now=None, id_generator=None,
  max_sds_per_tenant=2000)`` (aliases ``SdsRegistry``, ``PilotSdsStore``,
  ``SdsStore``) persists private SQLite tables ``pilot_sds_records`` and
  append-only ``pilot_sds_record_events`` via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:``; context manager/idempotent close;
  invalid/empty/directory/symlink paths rejected before touching parents;
  closed stores refuse work). Callers may pass an isolated test path or
  existing private ``pilot.sqlite3`` path for future coordinated wiring so
  backup/restore snapshots include both tables without another DB file. SDS
  ids default ``sds_<24 lowercase hex>`` or optional deterministic
  ``id_generator(prefix)`` with 8-attempt collision retry; explicit optional
  ``sds_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, sds_id)``; same ids/labels may exist independently across
  tenants. Schema has no customer/contact/email/phone/address/person/licence/
  price/cost/currency/secret/token/password/attachment/body/notes/device/feed
  columns.
- ``create_sds(tenant_id, *, chemical_label, supplier_label, site_label,
  revision_date, review_due_date,
  warning_window_days=DEFAULT_WARNING_WINDOW_DAYS, actor=None, at=None,
  sds_id=None, **extra)`` (alias ``create_record``) rejects unsupported extra
  fields fixed ``'Unsupported fields are not accepted'``; validates clean
  bounded tenant; bounded UTF-8/control-free secret/PII-free opaque labels
  ``chemical_label``/``supplier_label``/``site_label`` (<=160 chars; NFKC/
  whitespace/casefold filter keys); strict calendar dates ``revision_date``
  and ``review_due_date`` (date objects or strict ``YYYY-MM-DD`` strings;
  datetime rejected) with ``review_due_date >= revision_date`` (fixed error
  otherwise); integer ``warning_window_days`` 0..3650 (no bool/float/string;
  default 30); bounded actor (default ``system``; secret/PII-like text stored
  ``[REDACTED]``); injected clock or explicit aware UTC ``at``. Creates an
  immutable ``active`` revision-1 record with UTC created/updated/status-
  changed metadata, duplicate own-tenant explicit-id conflict ``'SDS record
  already exists'``, transactional per-tenant cap and one ``created`` event
  atomically; failures write neither record nor event.
- Deterministic due evaluation on every read/mutation at one resolved aware
  UTC instant/calendar date (``evaluated_at``/``evaluated_date``):
  ``days_until_due = (review_due_date - evaluated_date).days``; only
  ``active`` records are active for due flags (``superseded``/``archived``
  report all due flags False and ``due_state='inactive'`` while retaining the
  integer ``days_until_due``):
    * ``is_overdue = is_active and days_until_due < 0`` (strictly past due;
      due date itself is not overdue);
    * ``is_due_today = is_active and days_until_due == 0``;
    * ``is_in_warning_window = is_active and 0 <= days_until_due <=
      warning_window_days`` (inclusive both boundaries);
    * ``is_due = is_active and days_until_due <= warning_window_days``
      (warning-window or overdue active records);
    * ``due_state`` in ``('inactive','not_due','due_soon','due_today',
      'overdue')`` with precedence inactive, overdue, due_today, due_soon,
      not_due.
- Lifecycle: initial ``active``; legal transitions only ``active ->
  superseded | archived`` and ``superseded -> archived``; ``archived``
  terminal. ``set_status(tenant_id, sds_id, status, *, actor=None, at=None)``
  (alias ``update_status``) plus ``supersede_sds`` and ``archive_sds``
  validate target/actor/time; same current status is an idempotent no-op
  returning unchanged public record without event/revision/timestamp churn;
  archived/invalid transitions raise fixed ``SdsStateError``; legal transitions
  increment revision, update updated/status-changed metadata and matching
  superseded/archived timestamp preserving earlier timestamps, and append one
  ``status_changed`` event atomically. Missing/foreign ids raise generic
  ``SdsNotFoundError('SDS record not found')``. SQLite triggers reject DELETE
  and every UPDATE that is not a legal status transition preserving immutable
  identity/labels/revision-date/review-due-date/window/created fields and
  requiring revision +1 and valid status metadata; event rows reject UPDATE/
  DELETE.
- Read-only queries: ``get_sds(tenant_id, sds_id, *, at=None)`` (alias
  ``get_record``) returns one own-tenant public record or None (foreign/
  missing). ``list_sds(tenant_id, *, status=None, chemical_label=None,
  supplier_label=None, site_label=None, due=None, overdue=None, limit=200,
  offset=0, at=None)`` (alias ``list_records``) returns ``{'items','count',
  'evaluated_at','evaluated_date'}`` ordered ``created_at DESC, sds_id ASC``
  with validated optional status/label filters, strict-boolean due/overdue
  filters and strict pagination (limit 1..500, offset 0..100000).
  ``due_sds(tenant_id, *, include_overdue=True, status=None,
  chemical_label=None, supplier_label=None, site_label=None, limit=200,
  offset=0, at=None)`` (aliases ``list_due_sds``/``review_due``) returns active
  warning-window records plus overdue records when ``include_overdue=True``
  ordered ``review_due_date ASC, sds_id ASC`` with the same envelope.
  ``overdue_sds(tenant_id, *, status=None, chemical_label=None,
  supplier_label=None, site_label=None, limit=200, offset=0, at=None)``
  (alias ``list_overdue_sds``) returns active overdue records ordered the same
  way.
- Deterministic rollups: ``rollup_sds(tenant_id, *, group_by='site',
  status=None, chemical_label=None, supplier_label=None, site_label=None,
  due=None, overdue=None, at=None)`` validates ``group_by`` in site/supplier/
  status and optional filters, groups own-tenant records by normalized key
  (display label deterministically from earliest created/id record), sorted by
  ``group_key``; each group has ``group_key``, ``label``, ``sds_count``,
  ``active_count``, ``superseded_count``, ``archived_count``,
  ``in_warning_window_count``, ``due_count`` and ``overdue_count``; overall
  result has ``tenant_id``, ``evaluated_at``, ``evaluated_date``, ``group_by``,
  ``groups``, ``group_count``, ``total_sds`` and the same status/due counts.
  Wrappers ``site_rollup``, ``supplier_rollup`` and ``status_rollup``
  delegate to the same computation.
- Audit history: ``list_history(tenant_id, sds_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``sds_history``/``record_history``) returns chronological own-tenant
  append-only rows with fixed keys ``event_id, tenant_id, sds_id, action,
  actor, at, detail`` (safe structural created/status detail only; no secrets/
  raw input echo) and strict filters/pagination.
- All validation/secret/PII/not-found/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free subclasses with status/code
  attributes and never echo raw inputs, labels, dates, ids, secrets or paths.
  No logging, network, email, provider, document/SDS feed, deployment or
  external calls exist. Synthetic local fixtures only; **NOT YET READY FOR
  PILOTS** retained.
"""
from __future__ import annotations

from datetime import date as Date, datetime, timezone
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

SDS_RECORDS_TABLE = 'pilot_sds_records'
SDS_EVENTS_TABLE = 'pilot_sds_record_events'
SDS_ID_PREFIX = 'sds_'
SDS_ID_PATTERN = r'^sds_[0-9a-f]{24}$'
STATUSES = ('active', 'superseded', 'archived')
ACTIVE_STATUSES = ('active',)
LEGAL_TRANSITIONS = {
    'active': ('superseded', 'archived'),
    'superseded': ('archived',),
    'archived': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('site', 'supplier', 'status')
DUE_STATES = ('inactive', 'not_due', 'due_soon', 'due_today', 'overdue')
DEFAULT_WARNING_WINDOW_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_SDS_PER_TENANT = 2000
HARD_MAX_SDS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied safety-data-sheet record labels and dates only; not real '
    'SDS content, chemical hazard classification, safety advice, regulatory or '
    'legal compliance or certification evidence and not a live document feed.'
)

_SDS_ID_RE = re.compile(SDS_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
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

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SDS_RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    sds_id TEXT NOT NULL,
    chemical_label TEXT NOT NULL,
    chemical_key TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    supplier_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    revision_date TEXT NOT NULL,
    review_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL CHECK(
        status IN ('active','superseded','archived')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    superseded_at TEXT,
    archived_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, sds_id),
    CHECK(review_due_date >= revision_date),
    CHECK(
        (status = 'active' AND superseded_at IS NULL AND archived_at IS NULL)
        OR (status = 'superseded' AND superseded_at IS NOT NULL
            AND archived_at IS NULL)
        OR (status = 'archived' AND archived_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_pilot_sds_records_tenant_created
    ON {SDS_RECORDS_TABLE}(tenant_id, created_at DESC, sds_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_sds_records_tenant_filters
    ON {SDS_RECORDS_TABLE}(
        tenant_id, status, site_key, supplier_key, chemical_key,
        review_due_date);
CREATE TABLE IF NOT EXISTS {SDS_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    sds_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_sds_record_events_tenant
    ON {SDS_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_sds_records_no_delete
    BEFORE DELETE ON {SDS_RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SDS records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sds_records_immutable
    BEFORE UPDATE ON {SDS_RECORDS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.sds_id IS NOT OLD.sds_id
      OR NEW.chemical_label IS NOT OLD.chemical_label
      OR NEW.chemical_key IS NOT OLD.chemical_key
      OR NEW.supplier_label IS NOT OLD.supplier_label
      OR NEW.supplier_key IS NOT OLD.supplier_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.revision_date IS NOT OLD.revision_date
      OR NEW.review_due_date IS NOT OLD.review_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
      OR (NEW.status = 'active'
          AND (NEW.superseded_at IS NOT NULL OR NEW.archived_at IS NOT NULL))
      OR (NEW.status = 'superseded'
          AND (NEW.superseded_at IS NULL OR NEW.archived_at IS NOT NULL))
      OR (NEW.status = 'archived' AND NEW.archived_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot SDS record immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sds_records_status_transition
    BEFORE UPDATE OF status ON {SDS_RECORDS_TABLE}
    WHEN NOT (
        (OLD.status = 'active'
         AND NEW.status IN ('superseded','archived'))
        OR (OLD.status = 'superseded' AND NEW.status = 'archived')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot SDS record invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sds_record_events_no_update
    BEFORE UPDATE ON {SDS_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SDS record events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_sds_record_events_no_delete
    BEFORE DELETE ON {SDS_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot SDS record events are append-only'); END;
"""


class SdsError(ValueError):
    """Fixed, secret-free SDS registry error base."""

    status = 400
    code = 'sds_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SdsValidationError(SdsError):
    status = 422
    code = 'sds_validation_error'


class SdsSecretError(SdsValidationError):
    code = 'sds_secret_error'


class SdsPIIError(SdsValidationError):
    code = 'sds_pii_error'


class SdsNotFoundError(SdsError):
    status = 404
    code = 'sds_not_found'


class SdsConflictError(SdsError):
    status = 409
    code = 'sds_conflict'


class SdsStateError(SdsError):
    status = 409
    code = 'sds_state_error'


class SdsLimitError(SdsError):
    status = 409
    code = 'sds_limit'


class SdsStorageError(SdsError):
    status = 503
    code = 'sds_storage_unavailable'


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
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise SdsValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, field, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise SdsValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise SdsValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise SdsValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise SdsSecretError(
            field + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise SdsPIIError(field + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise SdsValidationError(field + ' is invalid')
    return cleaned, key


def _clean_sds_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _SDS_ID_RE.fullmatch(value) is None
    ):
        raise SdsValidationError('sds_id is invalid')
    return value


def _clean_date(value, field):
    message = f'{field} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise SdsValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise SdsValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise SdsValidationError(message) from None


def _clean_warning_window(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_WINDOW_DAYS:
        raise SdsValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SdsValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SdsValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SdsValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, field):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise SdsValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise SdsValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SdsValidationError(message) from None
        if not math.isfinite(number):
            raise SdsValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SdsValidationError(message) from None
    else:
        raise SdsValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SdsValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SdsValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SdsValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SdsValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise SdsValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise SdsValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise SdsValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_bool_filter(value, field):
    if type(value) is not bool:
        raise SdsValidationError(field + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotSdsRegistry:
    """Private SQLite-backed tenant SDS record registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_sds_per_tenant=DEFAULT_MAX_SDS_PER_TENANT):
        if now is not None and not callable(now):
            raise SdsValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SdsValidationError('id_generator must be callable')
        if (
            type(max_sds_per_tenant) is not int
            or not 1 <= max_sds_per_tenant <= HARD_MAX_SDS_PER_TENANT
        ):
            raise SdsValidationError(
                'max_sds_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SDS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_sds_per_tenant = max_sds_per_tenant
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
            raise SdsStorageError(
                'SDS registry storage unavailable') from None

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
            raise SdsStorageError('SDS registry storage unavailable')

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
            raise SdsValidationError(
                'SDS registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'SDS registry clock')
        except SdsValidationError:
            raise SdsValidationError(
                'SDS registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = SDS_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(SDS_ID_PREFIX)
                except Exception:
                    raise SdsValidationError(
                        'SDS id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _SDS_ID_RE.fullmatch(candidate) is None
                ):
                    raise SdsValidationError('SDS id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {SDS_RECORDS_TABLE}'
                    ' WHERE tenant_id=? AND sds_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            if existing is None:
                return candidate
        raise SdsStorageError('Could not allocate SDS id')

    def _fetch_locked(self, tenant_id, sds_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {SDS_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND sds_id=?',
                (tenant_id, sds_id),
            ).fetchone()
        except sqlite3.Error:
            raise SdsStorageError(
                'SDS registry storage unavailable') from None

    @staticmethod
    def _public(row, moment):
        try:
            due_date = Date.fromisoformat(row['review_due_date'])
        except (TypeError, ValueError):
            raise SdsStorageError('SDS registry storage unavailable') from None
        status = row['status']
        active = status in ACTIVE_STATUSES
        today = moment.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        due_today = active and days_until_due == 0
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        if not active:
            due_state = 'inactive'
        elif overdue:
            due_state = 'overdue'
        elif due_today:
            due_state = 'due_today'
        elif in_warning:
            due_state = 'due_soon'
        else:
            due_state = 'not_due'
        return {
            'sds_id': row['sds_id'],
            'tenant_id': row['tenant_id'],
            'chemical_label': row['chemical_label'],
            'supplier_label': row['supplier_label'],
            'site_label': row['site_label'],
            'revision_date': row['revision_date'],
            'review_due_date': row['review_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_active': active,
            'is_superseded': status == 'superseded',
            'is_archived': status == 'archived',
            'evaluated_at': _iso(moment),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due_today': due_today,
            'is_due': due,
            'is_overdue': overdue,
            'due_state': due_state,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'superseded_at': row['superseded_at'],
            'archived_at': row['archived_at'],
            'revision': int(row['revision']),
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'real_sds_content_retrieved': False,
            'chemical_hazard_classification_performed': False,
            'safety_advice_provided': False,
            'regulatory_compliance_claimed': False,
            'certification_claimed': False,
            'live_document_feed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise SdsStorageError(
                'SDS registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SdsStorageError('SDS registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'sds_id': row['sds_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, sds_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {SDS_EVENTS_TABLE}'
                '(tenant_id,sds_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, sds_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise SdsStorageError(
                'SDS registry storage unavailable') from None

    def create_sds(self, tenant_id, *, chemical_label, supplier_label,
                   site_label, revision_date, review_due_date,
                   warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
                   actor=None, at=None, sds_id=None, **extra):
        """Create one immutable caller-supplied own-tenant SDS record."""
        if extra:
            raise SdsValidationError('Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chemical_display, chemical_key = _clean_label(
            chemical_label, 'chemical_label')
        supplier_display, supplier_key = _clean_label(
            supplier_label, 'supplier_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        revision = _clean_date(revision_date, 'revision_date')
        review_due = _clean_date(review_due_date, 'review_due_date')
        if review_due < revision:
            raise SdsValidationError(
                'review_due_date must be on or after revision_date')
        revision_iso = revision.isoformat()
        due_iso = review_due.isoformat()
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = None if sds_id is None else _clean_sds_id(sds_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {SDS_RECORDS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_sds_per_tenant:
                    self._rollback_quietly()
                    raise SdsLimitError(
                        'SDS record limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {SDS_RECORDS_TABLE}'
                        ' WHERE tenant_id=? AND sds_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise SdsConflictError('SDS record already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {SDS_RECORDS_TABLE}('
                    'tenant_id, sds_id, chemical_label, chemical_key,'
                    ' supplier_label, supplier_key, site_label, site_key,'
                    ' revision_date, review_due_date, warning_window_days,'
                    ' status, created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, chemical_display,
                        chemical_key, supplier_display, supplier_key,
                        site_display, site_key, revision_iso, due_iso,
                        warning_window, 'active', at_iso, actor, at_iso, actor,
                        at_iso, 1,
                    ),
                )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'chemical_label': chemical_display,
                        'supplier_label': supplier_display,
                        'site_label': site_display,
                        'revision_date': revision_iso,
                        'review_due_date': due_iso,
                        'warning_window_days': warning_window,
                        'status': 'active',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise SdsStorageError(
                        'SDS registry storage unavailable')
                self._db.commit()
            except SdsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            return self._public(row, moment)

    create_record = create_sds

    def get_sds(self, tenant_id, sds_id, *, at=None):
        """Return one own-tenant public SDS record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        sds_id = _clean_sds_id(sds_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, sds_id)
            return None if row is None else self._public(row, moment)

    get_record = get_sds

    def set_status(self, tenant_id, sds_id, status, *, actor=None, at=None):
        """Apply one idempotent or legal SDS record status transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        sds_id = _clean_sds_id(sds_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, sds_id)
                if row is None:
                    self._rollback_quietly()
                    raise SdsNotFoundError('SDS record not found')
                current = row['status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row, moment)
                if current == 'archived':
                    self._rollback_quietly()
                    raise SdsStateError(
                        'Archived SDS record cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise SdsStateError(
                        'Invalid SDS record status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                superseded_at = (
                    at_iso if status == 'superseded'
                    else row['superseded_at'])
                archived_at = (
                    at_iso if status == 'archived' else row['archived_at'])
                self._db.execute(
                    f'UPDATE {SDS_RECORDS_TABLE} SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' superseded_at=?, archived_at=?'
                    ' WHERE tenant_id=? AND sds_id=? AND status=?',
                    (status, revision, at_iso, actor, at_iso, superseded_at,
                     archived_at, tenant_id, sds_id, current))
                self._append_event_locked(
                    tenant_id, sds_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, sds_id)
                if updated is None:
                    raise SdsStorageError(
                        'SDS registry storage unavailable')
                self._db.commit()
            except SdsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            return self._public(updated, moment)

    update_status = set_status

    def supersede_sds(self, tenant_id, sds_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, sds_id, 'superseded', actor=actor, at=at)

    def archive_sds(self, tenant_id, sds_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, sds_id, 'archived', actor=actor, at=at)

    def _query_filters(self, tenant_id, *, status, chemical_label,
                       supplier_label, site_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if chemical_label is not None:
            _display, chemical_key = _clean_label(
                chemical_label, 'chemical_label')
            clauses.append('chemical_key=?')
            params.append(chemical_key)
        if supplier_label is not None:
            _display, supplier_key = _clean_label(
                supplier_label, 'supplier_label')
            clauses.append('supplier_key=?')
            params.append(supplier_key)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        return clauses, params

    def list_sds(self, tenant_id, *, status=None, chemical_label=None,
                 supplier_label=None, site_label=None, due=None, overdue=None,
                 limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant SDS records deterministically with due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, chemical_label=chemical_label,
            supplier_label=supplier_label, site_label=site_label)
        query = (
            f'SELECT * FROM {SDS_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, sds_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items if item['is_due'] is due]
            if overdue is not None:
                items = [
                    item for item in items if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_records = list_sds

    def due_sds(self, tenant_id, *, include_overdue=True, status=None,
                chemical_label=None, supplier_label=None, site_label=None,
                limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active own-tenant SDS records in warning window or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(
            include_overdue, 'include_overdue')
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, chemical_label=chemical_label,
            supplier_label=supplier_label, site_label=site_label)
        query = (
            f'SELECT * FROM {SDS_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            selected = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])
            ]
            selected.sort(key=lambda item: (
                item['review_due_date'], item['sds_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_due_sds = due_sds
    review_due = due_sds

    def overdue_sds(self, tenant_id, *, status=None, chemical_label=None,
                    supplier_label=None, site_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active overdue own-tenant SDS records deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, chemical_label=chemical_label,
            supplier_label=supplier_label, site_label=site_label)
        query = (
            f'SELECT * FROM {SDS_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            selected = []
            for row in rows:
                item = self._public(row, moment)
                if item['is_overdue']:
                    selected.append(item)
            selected.sort(key=lambda item: (
                item['review_due_date'], item['sds_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_overdue_sds = overdue_sds

    def rollup_sds(self, tenant_id, *, group_by='site', status=None,
                   chemical_label=None, supplier_label=None, site_label=None,
                   due=None, overdue=None, at=None):
        """Deterministically roll up own-tenant SDS record counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        clauses, params = self._query_filters(
            tenant_id, status=status, chemical_label=chemical_label,
            supplier_label=supplier_label, site_label=site_label)
        query = (
            f'SELECT * FROM {SDS_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, sds_id ASC')
        key_column = {
            'site': 'site_key',
            'supplier': 'supplier_key',
            'status': 'status',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'supplier': 'supplier_label',
            'status': 'status',
        }[group_by]
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            groups = {}
            totals = {
                'records': 0, 'active': 0, 'superseded': 0, 'archived': 0,
                'in_warning': 0, 'due': 0, 'overdue': 0,
            }
            for row in rows:
                item = self._public(row, moment)
                if due is not None and item['is_due'] is not due:
                    continue
                if overdue is not None and item['is_overdue'] is not overdue:
                    continue
                key = row[key_column]
                label = row[label_column]
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': label,
                        'sds_count': 0,
                        'active_count': 0,
                        'superseded_count': 0,
                        'archived_count': 0,
                        'in_warning_window_count': 0,
                        'due_count': 0,
                        'overdue_count': 0,
                    }
                    groups[key] = group
                group['sds_count'] += 1
                group[f"{item['status']}_count"] += 1
                totals['records'] += 1
                totals[item['status']] += 1
                if item['is_in_warning_window']:
                    group['in_warning_window_count'] += 1
                    totals['in_warning'] += 1
                if item['is_due']:
                    group['due_count'] += 1
                    totals['due'] += 1
                if item['is_overdue']:
                    group['overdue_count'] += 1
                    totals['overdue'] += 1
            public_groups = [groups[key] for key in sorted(groups)]
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_sds': totals['records'],
                'active_count': totals['active'],
                'superseded_count': totals['superseded'],
                'archived_count': totals['archived'],
                'in_warning_window_count': totals['in_warning'],
                'due_count': totals['due'],
                'overdue_count': totals['overdue'],
            }

    def site_rollup(self, tenant_id, *, status=None, chemical_label=None,
                    supplier_label=None, site_label=None, due=None,
                    overdue=None, at=None):
        return self.rollup_sds(
            tenant_id, group_by='site', status=status,
            chemical_label=chemical_label, supplier_label=supplier_label,
            site_label=site_label, due=due, overdue=overdue, at=at)

    def supplier_rollup(self, tenant_id, *, status=None, chemical_label=None,
                        supplier_label=None, site_label=None, due=None,
                        overdue=None, at=None):
        return self.rollup_sds(
            tenant_id, group_by='supplier', status=status,
            chemical_label=chemical_label, supplier_label=supplier_label,
            site_label=site_label, due=due, overdue=overdue, at=at)

    def status_rollup(self, tenant_id, *, status=None, chemical_label=None,
                      supplier_label=None, site_label=None, due=None,
                      overdue=None, at=None):
        return self.rollup_sds(
            tenant_id, group_by='status', status=status,
            chemical_label=chemical_label, supplier_label=supplier_label,
            site_label=site_label, due=due, overdue=overdue, at=at)

    def list_history(self, tenant_id, sds_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only SDS audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if sds_id is not None:
            clauses.append('sds_id=?')
            params.append(_clean_sds_id(sds_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {SDS_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SdsStorageError(
                    'SDS registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    sds_history = list_history
    record_history = list_history


SdsRegistry = PilotSdsRegistry
PilotSdsStore = PilotSdsRegistry
SdsStore = PilotSdsRegistry

__all__ = [
    'SDS_RECORDS_TABLE',
    'SDS_EVENTS_TABLE',
    'SDS_ID_PREFIX',
    'SDS_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DUE_STATES',
    'DEFAULT_WARNING_WINDOW_DAYS',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_SDS_PER_TENANT',
    'HARD_MAX_SDS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'SdsError',
    'SdsValidationError',
    'SdsSecretError',
    'SdsPIIError',
    'SdsNotFoundError',
    'SdsConflictError',
    'SdsStateError',
    'SdsLimitError',
    'SdsStorageError',
    'PilotSdsRegistry',
    'SdsRegistry',
    'PilotSdsStore',
    'SdsStore',
]

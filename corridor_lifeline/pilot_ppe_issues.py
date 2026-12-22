"""Tenant-scoped pilot PPE issue registry backend (A416, stdlib only).

Audit of related pilot registries before adding this module (2026-12-22):
- ``pilot_equipment_hire.py`` (A394, ``PilotEquipmentHireRegistry:509``)
  stores tenant equipment hire labels, hire windows, rates and
  booked/on_hire/returned/overdue/closed lifecycle; it has no PPE item/size
  labels, opaque holder/wearer labels, integer issue quantities or
  issued/returned/damaged/retired PPE issue lifecycle.
- ``pilot_lifting_equipment.py`` (A405, ``PilotLiftingEquipmentRegistry:617``)
  and ``pilot_cranes.py`` (A410, ``PilotCraneRegistry:193``) store lifting/
  crane asset capacity, inspection due dates and in_service/quarantined/retired
  statuses; ``pilot_fire_equipment.py`` (A399,
  ``PilotFireEquipmentRegistry:529``) stores fire equipment metadata;
  ``pilot_vehicle_registry.py`` (A358) stores vehicle labels/capacity; none
  stores PPE issue records to an opaque holder label with return/damage/retire
  lifecycle or site/item issue rollups.
- ``pilot_inspections.py`` (A367, ``PilotInspectionRegistry:463``),
  ``pilot_permits.py`` (A373, ``PilotPermitRegistry:476``),
  ``pilot_toolbox_talks.py`` (A398, ``PilotToolboxTalkRegistry:557``) and
  ``pilot_training_records.py`` (A383) store inspection/permit/briefing/
  training metadata, not PPE issuance. ``pilot_incidents.py`` (A321,
  ``PilotIncidentStore:293``) stores incident state, not PPE issuance.
  Repo-wide grep found no PPE issue registry capability and the paths
  ``corridor_lifeline/pilot_ppe_issues.py`` and
  ``tests/test_pilot_ppe_issues.py`` were free on origin. A416 adds ONE new
  standalone stdlib module + NEW synthetic tests only; no existing file is
  edited, imported or duplicated.

Honesty boundary (caller-supplied labels/values only):
- Every PPE item, holder/wearer, site and size label is a bounded opaque
  caller-supplied synthetic label; no real person/employee names, personal
  data, contacts, emails, phone numbers, addresses, medical/fit-test data,
  certificates, standards, customer/supplier names, prices, costs, currencies,
  secrets or free-text notes are accepted, stored, generated or echoed.
- A PPE issue record is synthetic bookkeeping metadata only (item label,
  opaque holder label, site label, optional size label, positive integer
  quantity and status lifecycle). It is NOT a real PPE issuance, fit test,
  medical clearance, safety certification, compliance/regulatory advice or
  verification and no external/authority/provider/telemetry call occurs.
  Public records carry ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``real_ppe_certification_verified=False``,
  ``fit_test_or_medical_claim=False``,
  ``compliance_or_regulatory_claim=False`` and ``external_calls=0``.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ISSUES_TABLE='pilot_ppe_issues'``,
  ``EVENTS_TABLE='pilot_ppe_issue_events'``,
  ``ISSUE_ID_PREFIX='ppe_'``, ``ISSUE_ID_PATTERN=r'^ppe_[0-9a-f]{24}$'``,
  ``PPE_ISSUE_STATUSES=('issued','returned','damaged','retired')``,
  ``LEGAL_TRANSITIONS={'issued':('returned','damaged','retired'),
  'damaged':('retired',),'returned':(),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``ISSUE_SOURCE='caller_supplied_synthetic'``,
  ``MIN_QUANTITY=1``, ``MAX_QUANTITY=1000``,
  ``DEFAULT_MAX_ISSUES_PER_TENANT=5000`` /
  ``HARD_MAX_ISSUES_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotPPEIssueRegistry(path, *, now=None, id_generator=None,
  max_issues_per_tenant=5000)`` (aliases ``PPEIssueRegistry``,
  ``PilotPPEIssueStore``, ``PPEIssueStore``) persists tables
  ``pilot_ppe_issues`` and append-only ``pilot_ppe_issue_events`` in private
  SQLite via ``prepare_private_sqlite`` (0600 file / 0700 directory;
  ``:memory:``; context manager/idempotent close; invalid/empty/directory/
  symlink paths rejected before touching parents; closed stores refuse work).
  Callers may pass an isolated test path or the existing private
  ``pilot.sqlite3`` path for future coordinated wiring so existing backup/
  restore snapshots cover both tables without adding a database file. Issue
  ids are generated ``ppe_<24 lowercase hex>`` by default or via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry;
  optional explicit ``issue_id`` must match the same pattern. Identity is
  scoped by ``(tenant_id, issue_id)`` and same ids/labels may exist
  independently in another tenant. Schema has no real-person name, contact,
  email, phone, address, medical/fit-test, certificate, standard, customer,
  price, cost, currency, secret or free-text-note columns.
- ``create_issue(tenant_id, *, ppe_label, holder_label, site_label,
  size_label=None, quantity=1, issued_at=None, actor=None, at=None,
  issue_id=None, **extra)`` validates clean bounded tenant, non-empty bounded
  UTF-8/control-free secret/PII-free trimmed ``ppe_label``/``holder_label``/
  ``site_label`` and optional ``size_label`` (NFKC/whitespace/casefold keys
  for filtering), strict non-boolean integer ``quantity`` 1..1000 (no
  Boolean/float/negative/zero/invented quantity), bounded secret/PII-free
  actor (default ``system``), injected clock or explicit aware ``at``
  normalized UTC microseconds for created/updated/status-change metadata,
  optional aware ``issued_at`` (default creation moment; explicit future
  values after creation moment rejected fixed), and bounded per-tenant count.
  Extra keyword fields (medical/fit-test/certificate/customer/contact/email/
  phone/price/cost/currency/notes/etc.) are rejected with fixed secret-free
  ``'Unsupported fields are not accepted'``. Creates an immutable ``issued``
  revision 1 record and one ``created`` event atomically; explicit duplicate
  same-tenant id raises ``PPEIssueConflictError('PPE issue record already
  exists')``; failures write neither record nor event.
- ``update_status(tenant_id, issue_id, status, *, actor=None, at=None,
  **extra)`` plus wrappers ``mark_returned`` (alias ``return_ppe``),
  ``mark_damaged`` (alias ``report_damage``) and ``mark_retired`` (alias
  ``retire_ppe``) validate target status/actor/time and apply ONLY legal
  own-tenant transitions: ``issued -> returned|damaged|retired``, ``damaged
  -> retired``; ``returned`` and ``retired`` are terminal. Same/illegal
  transitions raise fixed ``PPEIssueStateError('Invalid PPE issue status
  transition from ... to ...')`` with no mutation; status-change time must be
  aware UTC and not precede stored ``status_changed_at`` (fixed state error
  otherwise). Legal transitions increment revision, update updated/status-
  change metadata and matching ``returned_at``/``damaged_at``/``retired_at``
  (earlier timestamps preserved), and append one ``status_changed`` event
  atomically. Missing/foreign ids raise generic
  ``PPEIssueNotFoundError('PPE issue record not found')``.
- SQLite triggers retain issue rows (block DELETE), protect immutable
  identity/labels/keys/size/quantity/issued/created fields, require revision
  to increase by exactly one and updated_at not to decrease, restrict status
  updates to legal transitions, and block event UPDATE/DELETE.
- ``get_issue(tenant_id, issue_id)`` returns own-tenant public record or
  ``None`` for missing/foreign ids. ``list_issues(tenant_id, *, status=None,
  ppe_label=None, holder_label=None, site_label=None, limit=200, offset=0)``
  returns ``{'items','count'}`` ordered ``created_at DESC, issue_id ASC``
  with validated optional status/status-filter/normalized label filters and
  strict bounded pagination (limit 1..500, offset 0..100000). Public keys:
  ``issue_id``, ``tenant_id``, ``ppe_label``, ``holder_label``,
  ``site_label``, ``size_label``, ``quantity``, ``status``, ``is_issued``,
  ``is_returned``, ``is_damaged``, ``is_retired``, ``revision``,
  ``issued_at``, ``issued_by``, ``created_at``, ``created_by``, ``updated_at``,
  ``updated_by``, ``status_changed_at``, ``status_changed_by``,
  ``returned_at``, ``damaged_at``, ``retired_at``, ``record_source``,
  ``caller_supplied_only``, ``real_ppe_certification_verified``,
  ``fit_test_or_medical_claim``, ``compliance_or_regulatory_claim`` and
  ``external_calls``.
- ``summary(tenant_id)`` returns deterministic own-tenant counts:
  ``{'tenant_id','total','status_counts','quantity_total','by_site',
  'by_ppe'}`` where ``status_counts`` has all four statuses, and sorted
  ``by_site``/``by_ppe`` entries each have ``issue_count``,
  ``quantity_total`` and all-status ``status_counts``.
- ``list_events(tenant_id, *, issue_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only audit events with fixed keys ``event_id``,
  ``tenant_id``, ``issue_id``, ``action``, ``actor``, ``at``, ``detail``
  (structural created snapshot or status transition summary only) and strict
  bounded pagination.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/quantities may exist independently across tenants; foreign/
  missing reads return None/empty/generic not-found. All validation/secret/
  PII/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, secrets, contact data or paths. No logging, network, email,
  webhook, provider, deployment, medical/telemetry or external calls exist.
  Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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

ISSUES_TABLE = 'pilot_ppe_issues'
EVENTS_TABLE = 'pilot_ppe_issue_events'
ISSUE_ID_PREFIX = 'ppe_'
ISSUE_ID_BYTES = 12
ISSUE_ID_PATTERN = r'^ppe_[0-9a-f]{24}$'
_ISSUE_ID_RE = re.compile(ISSUE_ID_PATTERN)
PPE_ISSUE_STATUSES = ('issued', 'returned', 'damaged', 'retired')
LEGAL_TRANSITIONS = {
    'issued': ('returned', 'damaged', 'retired'),
    'damaged': ('retired',),
    'returned': (),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
ISSUE_SOURCE = 'caller_supplied_synthetic'
MIN_QUANTITY = 1
MAX_QUANTITY = 1000
DEFAULT_MAX_ISSUES_PER_TENANT = 5000
HARD_MAX_ISSUES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_SIZE_LABEL_CHARS = 64
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|'
    r'authorization|credential|csrf|api[_-]?key|apikey|private[_-]?key|'
    r'access[_-]?key)\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:'
    r'atlasiq_pilot_session|atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)
_EMAIL_RE = re.compile(
    r'(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_PHONE_CANDIDATE_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:\+?\d[\d()\-. ]{6,}\d)(?![A-Za-z0-9])')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ISSUES_TABLE} (
    tenant_id TEXT NOT NULL,
    issue_id TEXT NOT NULL,
    ppe_label TEXT NOT NULL,
    ppe_key TEXT NOT NULL,
    holder_label TEXT NOT NULL,
    holder_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    size_label TEXT,
    size_key TEXT,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 1000),
    status TEXT NOT NULL CHECK(status IN (
        'issued','returned','damaged','retired')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    issued_at TEXT NOT NULL,
    issued_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    status_changed_by TEXT NOT NULL,
    returned_at TEXT,
    damaged_at TEXT,
    retired_at TEXT,
    PRIMARY KEY(tenant_id, issue_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_ppe_issues_tenant_created
    ON {ISSUES_TABLE}(tenant_id, created_at DESC, issue_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_ppe_issues_tenant_status
    ON {ISSUES_TABLE}(tenant_id, status, created_at DESC, issue_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    issue_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_ppe_issue_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_ppe_issues_no_delete
    BEFORE DELETE ON {ISSUES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot PPE issue records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ppe_issues_immutable
    BEFORE UPDATE ON {ISSUES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.issue_id IS NOT OLD.issue_id
      OR NEW.ppe_label IS NOT OLD.ppe_label
      OR NEW.ppe_key IS NOT OLD.ppe_key
      OR NEW.holder_label IS NOT OLD.holder_label
      OR NEW.holder_key IS NOT OLD.holder_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.size_label IS NOT OLD.size_label
      OR NEW.size_key IS NOT OLD.size_key
      OR NEW.quantity IS NOT OLD.quantity
      OR NEW.issued_at IS NOT OLD.issued_at
      OR NEW.issued_by IS NOT OLD.issued_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision IS NOT OLD.revision + 1
      OR NEW.updated_at < OLD.updated_at
      OR NEW.status_changed_at IS NULL
      OR NEW.status_changed_at < OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot PPE issue immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ppe_issues_status_transition
    BEFORE UPDATE OF status ON {ISSUES_TABLE}
    WHEN NOT (
        (OLD.status = 'issued'
            AND NEW.status IN ('returned','damaged','retired'))
        OR (OLD.status = 'damaged' AND NEW.status = 'retired')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot PPE issue invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ppe_issue_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot PPE issue events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_ppe_issue_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot PPE issue events are append-only'); END;
"""


class PPEIssueError(ValueError):
    """Fixed, secret-free PPE issue registry error base."""

    status = 400
    code = 'ppe_issue_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PPEIssueValidationError(PPEIssueError):
    status = 422
    code = 'ppe_issue_validation_error'


class PPEIssueSecretError(PPEIssueValidationError):
    code = 'ppe_issue_secret_error'


class PPEIssuePIIError(PPEIssueValidationError):
    code = 'ppe_issue_pii_error'


class PPEIssueNotFoundError(PPEIssueError):
    status = 404
    code = 'ppe_issue_not_found'


class PPEIssueConflictError(PPEIssueError):
    status = 409
    code = 'ppe_issue_conflict'


class PPEIssueStateError(PPEIssueError):
    status = 409
    code = 'ppe_issue_state_error'


class PPEIssueLimitError(PPEIssueError):
    status = 409
    code = 'ppe_issue_limit_reached'


class PPEIssueStorageError(PPEIssueError):
    status = 503
    code = 'ppe_issue_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_pii(value):
    if _EMAIL_RE.search(value):
        return True
    for match in _PHONE_CANDIDATE_RE.finditer(value):
        if sum(char.isdigit() for char in match.group(0)) >= 9:
            return True
    return False


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise PPEIssueValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise PPEIssueSecretError(
            'tenant_id must not contain secret-like values')
    if _contains_pii(tenant_id):
        raise PPEIssuePIIError(
            'tenant_id must not contain personal or contact data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise PPEIssueValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise PPEIssueValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise PPEIssueValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise PPEIssueValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise PPEIssueSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise PPEIssuePIIError(
            label + ' must not contain personal or contact data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise PPEIssueValidationError(label + ' is invalid')
    return cleaned, key


def _clean_optional_label(value, label, max_chars=MAX_LABEL_CHARS):
    if value is None:
        return None, None
    return _clean_label(value, label, max_chars)


def _clean_issue_id(value):
    if (not isinstance(value, str)
            or _ISSUE_ID_RE.fullmatch(value) is None):
        raise PPEIssueValidationError('issue_id is invalid')
    return value


def _clean_quantity(value):
    if (type(value) is not int
            or not MIN_QUANTITY <= value <= MAX_QUANTITY):
        raise PPEIssueValidationError(
            f'quantity must be an integer from {MIN_QUANTITY} to '
            f'{MAX_QUANTITY}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise PPEIssueValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise PPEIssueValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise PPEIssueValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise PPEIssueSecretError(
            'actor must not contain secret-like values')
    if _contains_pii(cleaned):
        raise PPEIssuePIIError(
            'actor must not contain personal or contact data')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise PPEIssueValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise PPEIssueValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in PPE_ISSUE_STATUSES:
        raise PPEIssueValidationError(
            'status must be one of: ' + ', '.join(PPE_ISSUE_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise PPEIssueValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise PPEIssueValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise PPEIssueValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise PPEIssueValidationError(label) from None
    else:
        raise PPEIssueValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PPEIssueValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PPEIssueValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotPPEIssueRegistry:
    """Private SQLite-backed tenant PPE issue registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_issues_per_tenant=DEFAULT_MAX_ISSUES_PER_TENANT):
        if now is not None and not callable(now):
            raise PPEIssueValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise PPEIssueValidationError('id_generator must be callable')
        if (type(max_issues_per_tenant) is not int
                or not 1 <= max_issues_per_tenant
                <= HARD_MAX_ISSUES_PER_TENANT):
            raise PPEIssueValidationError(
                'max_issues_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ISSUES_PER_TENANT}')
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise PPEIssueValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_issues_per_tenant = max_issues_per_tenant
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
            except Exception:
                pass
            self._db = None
            self._closed = True
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable') from None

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
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            value = self._now()
        except Exception:
            raise PPEIssueValidationError(
                'PPE issue registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'PPE issue registry clock is invalid')
        except PPEIssueValidationError:
            raise PPEIssueValidationError(
                'PPE issue registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    @staticmethod
    def _fetch_locked(db, tenant_id, issue_id):
        try:
            return db.execute(
                'SELECT * FROM ' + ISSUES_TABLE +
                ' WHERE tenant_id=? AND issue_id=?',
                (tenant_id, issue_id)).fetchone()
        except sqlite3.Error:
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable') from None

    @staticmethod
    def _parse_stored_instant(value):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable') from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable')
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _public(row):
        status = row['status']
        if status not in PPE_ISSUE_STATUSES:
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable')
        return {
            'issue_id': row['issue_id'],
            'tenant_id': row['tenant_id'],
            'ppe_label': row['ppe_label'],
            'holder_label': row['holder_label'],
            'site_label': row['site_label'],
            'size_label': row['size_label'],
            'quantity': int(row['quantity']),
            'status': status,
            'is_issued': status == 'issued',
            'is_returned': status == 'returned',
            'is_damaged': status == 'damaged',
            'is_retired': status == 'retired',
            'revision': int(row['revision']),
            'issued_at': row['issued_at'],
            'issued_by': row['issued_by'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'status_changed_by': row['status_changed_by'],
            'returned_at': row['returned_at'],
            'damaged_at': row['damaged_at'],
            'retired_at': row['retired_at'],
            'record_source': ISSUE_SOURCE,
            'caller_supplied_only': True,
            'real_ppe_certification_verified': False,
            'fit_test_or_medical_claim': False,
            'compliance_or_regulatory_claim': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'issue_id': row['issue_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _append_event_locked(db, tenant_id, issue_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,issue_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, issue_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise PPEIssueStorageError(
                'PPE issue registry storage unavailable') from None

    def _new_id(self):
        if self._id_generator is None:
            return ISSUE_ID_PREFIX + secrets.token_hex(ISSUE_ID_BYTES)
        try:
            candidate = self._id_generator(ISSUE_ID_PREFIX)
        except Exception:
            raise PPEIssueValidationError(
                'PPE issue id generator is invalid') from None
        if (not isinstance(candidate, str)
                or _ISSUE_ID_RE.fullmatch(candidate) is None):
            raise PPEIssueValidationError(
                'PPE issue id generator is invalid')
        return candidate

    def create_issue(self, tenant_id, *, ppe_label, holder_label, site_label,
                     size_label=None, quantity=MIN_QUANTITY, issued_at=None,
                     actor=None, at=None, issue_id=None, **extra):
        """Create one immutable own-tenant PPE issue record."""
        if extra:
            raise PPEIssueValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        ppe_label, ppe_key = _clean_label(ppe_label, 'ppe_label')
        holder_label, holder_key = _clean_label(holder_label, 'holder_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        size_label, size_key = _clean_optional_label(
            size_label, 'size_label', MAX_SIZE_LABEL_CHARS)
        quantity = _clean_quantity(quantity)
        actor = _clean_actor(actor)
        explicit_id = issue_id is not None
        if explicit_id:
            issue_id = _clean_issue_id(issue_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                created_iso = _iso(moment)
                if issued_at is None:
                    issued_iso = created_iso
                else:
                    issued = _coerce_instant(
                        issued_at,
                        'issued_at must be a timezone-aware timestamp')
                    if issued > moment:
                        raise PPEIssueValidationError(
                            'issued_at must not be after creation time')
                    issued_iso = _iso(issued)
                detail = {
                    'ppe_label': ppe_label,
                    'holder_label': holder_label,
                    'site_label': site_label,
                    'size_label': size_label,
                    'quantity': quantity,
                    'issued_at': issued_iso,
                    'status': 'issued',
                    'revision': 1,
                }
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = (issue_id if explicit_id else self._new_id())
                    try:
                        self._db.execute('BEGIN IMMEDIATE')
                        existing = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        if existing is not None:
                            self._db.rollback()
                            if explicit_id:
                                raise PPEIssueConflictError(
                                    'PPE issue record already exists')
                            continue
                        count = self._db.execute(
                            'SELECT COUNT(*) FROM ' + ISSUES_TABLE +
                            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                        if int(count) >= self.max_issues_per_tenant:
                            self._db.rollback()
                            raise PPEIssueLimitError(
                                'PPE issue record limit reached')
                        self._db.execute(
                            'INSERT INTO ' + ISSUES_TABLE +
                            '(tenant_id,issue_id,ppe_label,ppe_key,'
                            'holder_label,holder_key,site_label,site_key,'
                            'size_label,size_key,quantity,status,revision,'
                            'issued_at,issued_by,created_at,created_by,'
                            'updated_at,updated_by,status_changed_at,'
                            'status_changed_by,returned_at,damaged_at,'
                            'retired_at)'
                            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                            '?,?,NULL,NULL,NULL)',
                            (tenant_id, candidate, ppe_label, ppe_key,
                             holder_label, holder_key, site_label, site_key,
                             size_label, size_key, quantity, 'issued', 1,
                             issued_iso, actor, created_iso, actor,
                             created_iso, actor, created_iso, actor))
                        self._append_event_locked(
                            self._db, tenant_id, candidate, 'created', actor,
                            created_iso, detail)
                        row = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        self._db.commit()
                        return self._public(row)
                    except sqlite3.IntegrityError:
                        self._rollback_quietly()
                        if explicit_id:
                            raise PPEIssueConflictError(
                                'PPE issue record already exists') from None
                        continue
                    except sqlite3.Error:
                        self._rollback_quietly()
                        raise PPEIssueStorageError(
                            'PPE issue registry storage unavailable'
                        ) from None
                    except PPEIssueError:
                        self._rollback_quietly()
                        raise
                raise PPEIssueStorageError(
                    'Could not allocate PPE issue id')
            except PPEIssueError:
                self._rollback_quietly()
                raise

    def get_issue(self, tenant_id, issue_id):
        """Return own-tenant public PPE issue record or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        issue_id = _clean_issue_id(issue_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, issue_id)
            return None if row is None else self._public(row)

    def update_status(self, tenant_id, issue_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append an audit event."""
        if extra:
            raise PPEIssueValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        issue_id = _clean_issue_id(issue_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, issue_id)
                if row is None:
                    self._db.rollback()
                    raise PPEIssueNotFoundError('PPE issue record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    self._db.rollback()
                    raise PPEIssueStateError(
                        'Invalid PPE issue status transition from '
                        f'{old_status} to {new_status}')
                previous = self._parse_stored_instant(row['status_changed_at'])
                if moment < previous:
                    self._db.rollback()
                    raise PPEIssueStateError(
                        'Status change time cannot precede the previous '
                        'status timestamp')
                revision = int(row['revision']) + 1
                returned_at = (
                    at_iso if new_status == 'returned'
                    else row['returned_at'])
                damaged_at = (
                    at_iso if new_status == 'damaged'
                    else row['damaged_at'])
                retired_at = (
                    at_iso if new_status == 'retired'
                    else row['retired_at'])
                cursor = self._db.execute(
                    'UPDATE ' + ISSUES_TABLE +
                    ' SET status=?, revision=?, updated_at=?, updated_by=?,'
                    ' status_changed_at=?, status_changed_by=?,'
                    ' returned_at=?, damaged_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND issue_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso, actor,
                     returned_at, damaged_at, retired_at, tenant_id, issue_id,
                     old_status))
                if cursor.rowcount != 1:
                    raise PPEIssueStorageError(
                        'PPE issue registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, issue_id, 'status_changed', actor,
                    at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(self._db, tenant_id, issue_id)
                if updated is None:
                    raise PPEIssueStorageError(
                        'PPE issue registry storage unavailable')
                self._db.commit()
                return self._public(updated)
            except PPEIssueError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PPEIssueStorageError(
                    'PPE issue registry storage unavailable') from None

    def mark_returned(self, tenant_id, issue_id, *, actor=None, at=None,
                      **extra):
        return self.update_status(
            tenant_id, issue_id, 'returned', actor=actor, at=at, **extra)

    def mark_damaged(self, tenant_id, issue_id, *, actor=None, at=None,
                     **extra):
        return self.update_status(
            tenant_id, issue_id, 'damaged', actor=actor, at=at, **extra)

    def mark_retired(self, tenant_id, issue_id, *, actor=None, at=None,
                     **extra):
        return self.update_status(
            tenant_id, issue_id, 'retired', actor=actor, at=at, **extra)

    return_ppe = mark_returned
    report_damage = mark_damaged
    retire_ppe = mark_retired

    def list_issues(self, tenant_id, *, status=None, ppe_label=None,
                    holder_label=None, site_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant PPE issues newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        ppe_key = None
        if ppe_label is not None:
            _display, ppe_key = _clean_label(ppe_label, 'ppe_label')
        holder_key = None
        if holder_label is not None:
            _display, holder_key = _clean_label(holder_label, 'holder_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('ppe_key', ppe_key),
                ('holder_key', holder_key),
                ('site_key', site_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + ISSUES_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, issue_id ASC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise PPEIssueStorageError(
                    'PPE issue registry storage unavailable') from None
            return {'items': [self._public(row) for row in rows],
                    'count': len(rows)}

    def summary(self, tenant_id):
        """Return deterministic own-tenant site/PPE/status issue rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + ISSUES_TABLE +
                    ' WHERE tenant_id=? ORDER BY issue_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise PPEIssueStorageError(
                    'PPE issue registry storage unavailable') from None
        status_counts = {status: 0 for status in PPE_ISSUE_STATUSES}
        by_site = {}
        by_ppe = {}
        quantity_total = 0

        def ensure(map_, key):
            entry = map_.get(key)
            if entry is None:
                entry = {
                    'issue_count': 0,
                    'quantity_total': 0,
                    'status_counts': {
                        status: 0 for status in PPE_ISSUE_STATUSES},
                }
                map_[key] = entry
            return entry

        for row in rows:
            status = row['status']
            quantity = int(row['quantity'])
            status_counts[status] += 1
            quantity_total += quantity
            for map_, key in ((by_site, row['site_label']),
                              (by_ppe, row['ppe_label'])):
                entry = ensure(map_, key)
                entry['issue_count'] += 1
                entry['quantity_total'] += quantity
                entry['status_counts'][status] += 1
        return {
            'tenant_id': tenant_id,
            'total': len(rows),
            'status_counts': status_counts,
            'quantity_total': quantity_total,
            'by_site': {key: by_site[key] for key in sorted(by_site)},
            'by_ppe': {key: by_ppe[key] for key in sorted(by_ppe)},
        }

    def list_events(self, tenant_id, *, issue_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only PPE issue audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if issue_id is not None:
            issue_id = _clean_issue_id(issue_id)
        if action is not None:
            action = _clean_action_filter(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if issue_id is not None:
            clauses.append('issue_id=?')
            params.append(issue_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise PPEIssueStorageError(
                    'PPE issue registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


PPEIssueRegistry = PilotPPEIssueRegistry
PilotPPEIssueStore = PilotPPEIssueRegistry
PPEIssueStore = PilotPPEIssueRegistry

__all__ = [
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_ISSUES_PER_TENANT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_ISSUES_PER_TENANT',
    'ISSUES_TABLE',
    'ISSUE_ID_BYTES',
    'ISSUE_ID_PATTERN',
    'ISSUE_ID_PREFIX',
    'ISSUE_SOURCE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_QUANTITY',
    'MAX_SIZE_LABEL_CHARS',
    'MAX_TENANT_ID_LENGTH',
    'MIN_QUANTITY',
    'PPE_ISSUE_STATUSES',
    'PPEIssueConflictError',
    'PPEIssueError',
    'PPEIssueLimitError',
    'PPEIssueNotFoundError',
    'PPEIssuePIIError',
    'PPEIssueRegistry',
    'PPEIssueSecretError',
    'PPEIssueStateError',
    'PPEIssueStorageError',
    'PPEIssueStore',
    'PPEIssueValidationError',
    'PilotPPEIssueRegistry',
    'PilotPPEIssueStore',
    'REDACTED',
]

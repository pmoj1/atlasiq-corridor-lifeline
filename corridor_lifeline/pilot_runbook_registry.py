"""Tenant-scoped pilot runbook registry backend (A463, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_document_store.py`` (A295) stores document-upload metadata,
  extraction summaries and human review state (never raw file bytes/contents);
  ``pilot_document_ingestion.py`` (A289) validates/uploads/extracts/maps
  document files; neither is a tenant runbook registry with runbook/category
  labels, ordered caller-supplied step labels, draft/approved/archived
  lifecycle, version counter, append-only revision snapshots or keyword
  search over labels.
- ``pilot_onboarding_progress.py`` (A332) tracks onboarding checklist step
  status across tenants; ``pilot_toolbox_talks.py`` (A398) stores scheduled/
  held/cancelled talks with a topic label; ``pilot_training_records.py``
  (A383) stores training records with validity dates; ``pilot_sds_registry.py``
  (A425) stores SDS labels/due dates; ``pilot_import_mappings.py`` (A300+)
  stores CSV template mappings; ``pilot_readiness_checks.py`` runs live
  readiness probes. None stores runbook procedures, ordered step labels,
  draft/approved/archived version history or deterministic label search.
  Repo-wide grep found no runbook registry capability and both target paths
  ``corridor_lifeline/pilot_runbook_registry.py`` and
  ``tests/test_pilot_runbook_registry.py`` were free on origin. This module
  adds ONE standalone stdlib module + NEW tests only, imports only existing
  ``prepare_private_sqlite`` and edits no existing file (including
  ``mining_server.py``, scripts, OpenAPI or sibling lanes).

Honesty/privacy boundary (synthetic caller-supplied labels only; no real
procedures/customers claimed):
- Runbook labels, category labels and ordered step labels are bounded opaque
  caller-supplied synthetic labels only. No actual operational procedure,
  SOP, safety instruction, legal/regulatory advice, approval, certification
  or training content is provided or verified; no customer, contact, email,
  phone, address, licence, price/cost/currency, free-text notes, attachment,
  body or secret fields exist.
- Every public record, revision snapshot and event carries
  ``record_source='caller_supplied_synthetic'``; public records explicitly
  carry ``labels_only=True``, ``real_procedure_claimed=False``,
  ``operational_instruction_claimed=False``, ``safety_compliance_claimed=False``,
  ``customer_data_stored=False``, ``external_calls=0`` and fixed notice.
  Synthetic local tests only; **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only):
- Constants: ``RUNBOOKS_TABLE='pilot_runbooks'``,
  ``REVISIONS_TABLE='pilot_runbook_revisions'``,
  ``EVENTS_TABLE='pilot_runbook_events'``,
  ``RUNBOOK_ID_PREFIX='rbk_'``,
  ``RUNBOOK_ID_PATTERN=r'^rbk_[0-9a-f]{24}$'``,
  ``STATUSES=('draft','approved','archived')``,
  ``LEGAL_TRANSITIONS={'draft':('approved','archived'),
  'approved':('archived',),'archived':()}``,
  ``EVENT_ACTIONS=('created','revised','approved','archived')``,
  ``REVISION_ACTIONS=('created','revised')``,
  ``DEFAULT_MAX_RUNBOOKS_PER_TENANT=1000`` /
  ``HARD_MAX_RUNBOOKS_PER_TENANT=5000``, ``MAX_STEPS_PER_RUNBOOK=100``,
  ``MAX_LABEL_CHARS=160``, list bounds, ``RUNBOOK_NOTICE`` and
  ``REDACTED='[REDACTED]'``.
- ``PilotRunbookRegistry(path, *, now=None, id_generator=None,
  max_runbooks_per_tenant=1000)`` (aliases ``PilotRunbookStore``,
  ``RunbookRegistry``, ``RunbookStore``) persists private SQLite tables
  ``pilot_runbooks``, append-only ``pilot_runbook_revisions`` and append-only
  ``pilot_runbook_events`` via ``prepare_private_sqlite`` (0600 file / 0700
  parent; ``:memory:``; context manager; idempotent close; invalid/empty/
  directory/symlink paths rejected before touching parents; closed stores
  refuse work). Existing private ``pilot.sqlite3`` may be passed by future
  coordinated wiring so existing backup/restore sets cover both tables without
  another DB file.
- ``create_runbook(tenant_id, *, runbook_label, category_label, steps=(),
  actor=None, at=None, runbook_id=None, **extra)`` (alias ``create``) rejects
  unsupported extra fields fixed ``'Unsupported fields are not accepted'``;
  validates bounded clean tenant/runbook/category/step labels (UTF-8,
  control-free, trimmed, secret/PII/email/phone/URL-pattern rejected, display
  max 160 chars; NFKC/whitespace/casefold keys for category/search), ordered
  ``steps`` list/tuple of 0..100 opaque step labels (order preserved; each
  label validated; strings/dicts rejected), bounded actor (default ``system``;
  sensitive actor redacted), injected clock or explicit aware UTC ``at``,
  optional explicit ``runbook_id`` matching ``rbk_<24 lowercase hex>`` or
  generated id (optional deterministic ``id_generator(prefix)`` with bounded
  collision retry). Enforces per-tenant cap default 1000/hard 5000 atomically;
  duplicate own-tenant explicit id raises fixed 409 ``RunbookConflictError``
  with no mutation. Creates ``draft`` version 1 current row, revision-1
  ``created`` snapshot and ``created`` audit event atomically; failures write
  nothing. Same ids/labels/steps may exist independently in another tenant.
- ``revise_runbook(tenant_id, runbook_id, *, runbook_label=None,
  category_label=None, steps=None, actor=None, at=None, **extra)`` (alias
  ``update_runbook``/``new_version``) requires at least one content field,
  only own-tenant ``draft`` records (approved/archived immutable fixed 409
  ``RunbookStateError``), revision timestamp not before current ``updated_at``
  (fixed 422), increments ``version`` by exactly 1, updates current row and
  appends one ``revised`` snapshot to append-only revision history + one
  ``revised`` audit event atomically. Missing/foreign id raises fixed 404
  ``RunbookNotFoundError('Runbook not found')``.
- Lifecycle: initial ``draft``; legal transitions only ``draft -> approved``,
  ``draft -> archived`` and ``approved -> archived``; ``archived`` terminal.
  ``set_status(tenant_id, runbook_id, status, *, actor=None, at=None)`` plus
  wrappers ``approve_runbook``/``archive_runbook``: same-status call is an
  idempotent no-op (no event/timestamp churn); illegal transition raises fixed
  409 ``RunbookStateError('Invalid runbook status transition')``; legal
  transition updates status/updated/status-changed/approved/archived metadata
  (version unchanged) and appends one ``approved``/``archived`` event.
- Public current keys: ``runbook_id``, ``tenant_id``, ``runbook_label``,
  ``category_label``, ``steps`` (ordered list), ``status``, ``is_draft``,
  ``is_approved``, ``is_archived``, ``version``, ``step_count``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``approved_at``, ``approved_by``, ``archived_at``, ``archived_by``,
  ``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
  ``real_procedure_claimed=False``, ``operational_instruction_claimed=False``,
  ``safety_compliance_claimed=False``, ``customer_data_stored=False``,
  ``external_calls=0`` and fixed ``notice``. Never exposes raw SQLite rows or
  free-text fields.
- Reads: ``get_runbook(tenant_id, runbook_id)`` returns public record or None
  foreign/missing; ``list_runbooks(tenant_id, *, status=None, category_label=None,
  limit=200, offset=0)`` returns ``{'items','count','total'}`` ordered
  ``updated_at DESC, runbook_id ASC``. ``search_runbooks(tenant_id, *, query=None,
  keyword=None, category_label=None, status=None, limit=200, offset=0)``
  (``keyword`` alias for query; not both) deterministically filters own-tenant
  records by normalized category key and keyword tokens over runbook label,
  category label and ordered step labels (NFKC/casefold/collapsed whitespace;
  all query tokens must be substrings of the combined normalized labels;
  empty query returns all matching category/status rows), returning
  ``{'items','count','total','query','category_label','status'}`` in the same
  deterministic order. Invalid/duplicate filters/pagination raise fixed 422
  secret-free errors; foreign tenant rows never match.
- History/audit: ``list_revisions(tenant_id, runbook_id=None, *, limit=200,
  offset=0)`` (alias ``revision_history``) returns ``{'items','count','total'}``
  chronological append-only revision snapshots with exact keys ``history_id``,
  ``tenant_id``, ``runbook_id``, ``version``, ``action``, ``runbook_label``,
  ``category_label``, ``steps``, ``status``, ``actor``, ``at``,
  ``record_source``, ``labels_only``; ``get_revision(tenant_id, history_id)``
  returns own-tenant snapshot or None. ``list_events(tenant_id, *,
  runbook_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns ``{'items','count','total'}``
  chronological append-only audit events with exact keys ``event_id``,
  ``tenant_id``, ``runbook_id``, ``action``, ``actor``, ``at``, ``detail``.
  Strict tenant isolation; SQLite triggers reject runbook DELETE, immutable
  identity/created fields, content edits without version+1, version changes
  outside draft, illegal status transitions, decreasing updated timestamps,
  and UPDATE/DELETE on revision/event history. No network, email, provider,
  telemetry, customer or external call occurs. **NOT YET READY FOR PILOTS**
  retained.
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

RUNBOOKS_TABLE = 'pilot_runbooks'
REVISIONS_TABLE = 'pilot_runbook_revisions'
EVENTS_TABLE = 'pilot_runbook_events'
RUNBOOK_ID_PREFIX = 'rbk_'
RUNBOOK_ID_PATTERN = r'^rbk_[0-9a-f]{24}$'
STATUSES = ('draft', 'approved', 'archived')
LEGAL_TRANSITIONS = {
    'draft': ('approved', 'archived'),
    'approved': ('archived',),
    'archived': (),
}
EVENT_ACTIONS = ('created', 'revised', 'approved', 'archived')
REVISION_ACTIONS = ('created', 'revised')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_RUNBOOKS_PER_TENANT = 1000
HARD_MAX_RUNBOOKS_PER_TENANT = 5000
MAX_STEPS_PER_RUNBOOK = 100
MAX_LABEL_CHARS = 160
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
MAX_VERSION = 100000
REDACTED = '[REDACTED]'
UNSUPPORTED_FIELDS_MESSAGE = 'Unsupported fields are not accepted'
RUNBOOK_NOTICE = (
    'Caller-supplied synthetic runbook labels and ordered step labels only; '
    'not a real procedure, approved SOP, operational instruction, safety '
    'advice, certification or customer record. No real procedures or '
    'customers are claimed.')

_RUNBOOK_ID_RE = re.compile(RUNBOOK_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RUNBOOKS_TABLE} (
    tenant_id TEXT NOT NULL,
    runbook_id TEXT NOT NULL,
    runbook_label TEXT NOT NULL,
    runbook_key TEXT NOT NULL,
    category_label TEXT NOT NULL,
    category_key TEXT NOT NULL,
    steps TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','approved','archived')),
    version INTEGER NOT NULL CHECK(version >= 1),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    archived_at TEXT,
    archived_by TEXT,
    PRIMARY KEY(tenant_id, runbook_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_runbooks_tenant_updated
    ON {RUNBOOKS_TABLE}(tenant_id, updated_at DESC, runbook_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_runbooks_tenant_category
    ON {RUNBOOKS_TABLE}(tenant_id, category_key, updated_at DESC, runbook_id ASC);
CREATE TABLE IF NOT EXISTS {REVISIONS_TABLE} (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    runbook_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    action TEXT NOT NULL CHECK(action IN ('created','revised')),
    runbook_label TEXT NOT NULL,
    category_label TEXT NOT NULL,
    steps TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','approved','archived')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    UNIQUE(tenant_id, runbook_id, version)
);
CREATE INDEX IF NOT EXISTS idx_pilot_runbook_revisions_tenant
    ON {REVISIONS_TABLE}(tenant_id, history_id);
CREATE INDEX IF NOT EXISTS idx_pilot_runbook_revisions_runbook
    ON {REVISIONS_TABLE}(tenant_id, runbook_id, version, history_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    runbook_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','revised','approved','archived')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_runbook_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_runbook_events_runbook
    ON {EVENTS_TABLE}(tenant_id, runbook_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbooks_no_delete
    BEFORE DELETE ON {RUNBOOKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot runbooks are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbooks_immutable
    BEFORE UPDATE ON {RUNBOOKS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.runbook_id IS NOT OLD.runbook_id
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.version < OLD.version
      OR NEW.version > OLD.version + 1
      OR (NEW.version = OLD.version
          AND NEW.status IS OLD.status)
      OR (NEW.version = OLD.version
          AND (NEW.runbook_label IS NOT OLD.runbook_label
               OR NEW.runbook_key IS NOT OLD.runbook_key
               OR NEW.category_label IS NOT OLD.category_label
               OR NEW.category_key IS NOT OLD.category_key
               OR NEW.steps IS NOT OLD.steps))
      OR (NEW.version = OLD.version + 1
          AND (OLD.status != 'draft' OR NEW.status != 'draft'))
      OR (NEW.version = OLD.version + 1
          AND NEW.status != OLD.status)
      OR (NEW.status IS NOT OLD.status
          AND NEW.version != OLD.version)
      OR (NEW.status IS NOT OLD.status
          AND NOT ((OLD.status = 'draft' AND NEW.status IN ('approved','archived'))
                   OR (OLD.status = 'approved' AND NEW.status = 'archived')))
      OR NEW.updated_at < OLD.updated_at
      OR (OLD.approved_at IS NOT NULL AND NEW.approved_at IS NOT OLD.approved_at)
      OR (OLD.archived_at IS NOT NULL AND NEW.archived_at IS NOT OLD.archived_at)
      OR (NEW.status = 'approved' AND OLD.status != 'approved'
          AND NEW.approved_at IS NULL)
      OR (NEW.status = 'archived' AND OLD.status != 'archived'
          AND NEW.archived_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot runbook immutable fields or transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbook_revisions_no_update
    BEFORE UPDATE ON {REVISIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot runbook revision history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbook_revisions_no_delete
    BEFORE DELETE ON {REVISIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot runbook revision history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbook_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot runbook audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_runbook_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot runbook audit events are append-only'); END;
"""


class RunbookError(ValueError):
    """Fixed, secret-free runbook registry error base."""

    status = 400
    code = 'runbook_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class RunbookValidationError(RunbookError):
    status = 422
    code = 'runbook_validation_error'


class RunbookSensitiveError(RunbookValidationError):
    code = 'runbook_sensitive_error'


class RunbookNotFoundError(RunbookError):
    status = 404
    code = 'runbook_not_found'


class RunbookConflictError(RunbookError):
    status = 409
    code = 'runbook_conflict'


class RunbookStateError(RunbookError):
    status = 409
    code = 'runbook_state_error'


class RunbookLimitError(RunbookError):
    status = 409
    code = 'runbook_limit_reached'


class RunbookStorageError(RunbookError):
    status = 503
    code = 'runbook_storage_unavailable'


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
        _SECRET_TEXT.search(value) or _EMAIL_RE.search(value)
        or _PHONE_RE.search(value) or _URL_RE.search(value))


def _normalise(value):
    return ' '.join(
        unicodedata.normalize('NFKC', value).split()).casefold()


def _clean_identifier(value, label, max_length=MAX_TENANT_ID_LENGTH):
    if (not isinstance(value, str) or not value or len(value) > max_length
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)):
        raise RunbookValidationError(f'A valid {label} is required')
    if _contains_sensitive(value):
        raise RunbookSensitiveError(
            f'{label} must not contain secret or personal data')
    return value


def _clean_tenant_id(tenant_id):
    return _clean_identifier(tenant_id, 'tenant_id')


def _clean_runbook_id(value):
    if (not isinstance(value, str)
            or not _RUNBOOK_ID_RE.fullmatch(value)):
        raise RunbookValidationError('runbook_id is invalid')
    return value


def _clean_label(value, label):
    if not isinstance(value, str):
        raise RunbookValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise RunbookValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise RunbookValidationError(f'{label} is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise RunbookValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise RunbookSensitiveError(
            f'{label} must not contain secret or personal data')
    key = _normalise(cleaned)
    if not key or len(key) > MAX_LABEL_CHARS:
        raise RunbookValidationError(f'{label} is invalid')
    return cleaned, key


def _clean_steps(steps):
    if not isinstance(steps, (list, tuple)):
        raise RunbookValidationError('steps must be a list or tuple of labels')
    if len(steps) > MAX_STEPS_PER_RUNBOOK:
        raise RunbookValidationError(
            f'steps must contain at most {MAX_STEPS_PER_RUNBOOK} labels')
    result = []
    for step in steps:
        cleaned, _key = _clean_label(step, 'steps')
        result.append(cleaned)
    return result


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if (not isinstance(actor, str) or not _valid_utf8(actor)
            or _has_control(actor)):
        raise RunbookValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise RunbookValidationError('actor is invalid')
    return REDACTED if _contains_sensitive(cleaned) else cleaned


def _clean_status(status):
    if not isinstance(status, str) or status not in STATUSES:
        raise RunbookValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return status


def _clean_search_query(value):
    if value is None:
        return None
    if not isinstance(value, str) or not _valid_utf8(value) or _has_control(value):
        raise RunbookValidationError('query is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise RunbookValidationError('query must not be empty')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise RunbookValidationError(
            f'query must be at most {MAX_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise RunbookSensitiveError(
            'query must not contain secret or personal data')
    return _normalise(cleaned)


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise RunbookValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise RunbookValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label='at'):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or 'T' not in value:
            raise RunbookValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise RunbookValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise RunbookValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise RunbookValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise RunbookValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise RunbookValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RunbookValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise RunbookValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _parse_iso(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise RunbookStorageError('Runbook registry storage unavailable') from None


def _canonical_steps(steps):
    return json.dumps(list(steps), sort_keys=False, separators=(',', ':'),
                      allow_nan=False, ensure_ascii=False)


def _decode_steps(raw):
    try:
        steps = json.loads(raw)
    except (TypeError, ValueError):
        raise RunbookStorageError('Runbook registry storage unavailable') from None
    if not isinstance(steps, list) or any(
            not isinstance(step, str) for step in steps):
        raise RunbookStorageError('Runbook registry storage unavailable')
    return steps


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False, ensure_ascii=False)


class PilotRunbookRegistry:
    """Private SQLite tenant runbook registry + version history + audit."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_runbooks_per_tenant=DEFAULT_MAX_RUNBOOKS_PER_TENANT):
        if now is not None and not callable(now):
            raise RunbookValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise RunbookValidationError('id_generator must be callable')
        if (type(max_runbooks_per_tenant) is not int
                or not 1 <= max_runbooks_per_tenant
                <= HARD_MAX_RUNBOOKS_PER_TENANT):
            raise RunbookValidationError(
                'max_runbooks_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RUNBOOKS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = datetime.now(timezone.utc) if now is None else now
        self._id_generator = id_generator
        self.max_runbooks_per_tenant = max_runbooks_per_tenant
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
            raise RunbookStorageError(
                'Runbook registry storage unavailable') from None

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
            raise RunbookStorageError(
                'Runbook registry storage unavailable')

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
            raise RunbookValidationError(
                'Runbook registry clock is invalid') from None
        try:
            return _coerce_instant(value, 'Runbook registry clock is invalid')
        except RunbookValidationError:
            raise RunbookValidationError(
                'Runbook registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(at, 'at')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = RUNBOOK_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(RUNBOOK_ID_PREFIX)
                except Exception:
                    raise RunbookValidationError(
                        'Runbook id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or not _RUNBOOK_ID_RE.fullmatch(candidate)):
                    raise RunbookValidationError(
                        'Runbook id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {RUNBOOKS_TABLE}'
                ' WHERE tenant_id=? AND runbook_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise RunbookStorageError('Could not allocate runbook id')

    def _fetch_locked(self, tenant_id, runbook_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {RUNBOOKS_TABLE}'
                ' WHERE tenant_id=? AND runbook_id=?',
                (tenant_id, runbook_id)).fetchone()
        except sqlite3.Error:
            raise RunbookStorageError(
                'Runbook registry storage unavailable') from None

    @staticmethod
    def _public(row):
        steps = _decode_steps(row['steps'])
        status = row['status']
        return {
            'runbook_id': row['runbook_id'],
            'tenant_id': row['tenant_id'],
            'runbook_label': row['runbook_label'],
            'category_label': row['category_label'],
            'steps': steps,
            'status': status,
            'is_draft': status == 'draft',
            'is_approved': status == 'approved',
            'is_archived': status == 'archived',
            'version': int(row['version']),
            'step_count': len(steps),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'approved_at': row['approved_at'],
            'approved_by': row['approved_by'],
            'archived_at': row['archived_at'],
            'archived_by': row['archived_by'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'real_procedure_claimed': False,
            'operational_instruction_claimed': False,
            'safety_compliance_claimed': False,
            'customer_data_stored': False,
            'external_calls': 0,
            'notice': RUNBOOK_NOTICE,
        }

    @staticmethod
    def _revision_record(row):
        return {
            'history_id': int(row['history_id']),
            'tenant_id': row['tenant_id'],
            'runbook_id': row['runbook_id'],
            'version': int(row['version']),
            'action': row['action'],
            'runbook_label': row['runbook_label'],
            'category_label': row['category_label'],
            'steps': _decode_steps(row['steps']),
            'status': row['status'],
            'actor': row['actor'],
            'at': row['at'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise RunbookStorageError(
                'Runbook registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise RunbookStorageError(
                'Runbook registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'runbook_id': row['runbook_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _insert_revision_locked(self, tenant_id, runbook_id, version, action,
                                runbook_label, category_label, steps, status,
                                actor, stamp):
        try:
            self._db.execute(
                f'INSERT INTO {REVISIONS_TABLE}'
                '(tenant_id,runbook_id,version,action,runbook_label,'
                ' category_label,steps,status,actor,at)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                (tenant_id, runbook_id, int(version), action, runbook_label,
                 category_label, _canonical_steps(steps), status, actor, stamp))
        except (TypeError, ValueError, sqlite3.Error):
            raise RunbookStorageError(
                'Runbook registry storage unavailable') from None

    def _append_event_locked(self, tenant_id, runbook_id, action, actor,
                             stamp, detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,runbook_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, runbook_id, action, actor, stamp,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise RunbookStorageError(
                'Runbook registry storage unavailable') from None

    def create_runbook(self, tenant_id, *, runbook_label, category_label,
                       steps=(), actor=None, at=None, runbook_id=None,
                       **extra):
        """Create one synthetic draft runbook version 1 with history/event."""
        if extra:
            raise RunbookValidationError(UNSUPPORTED_FIELDS_MESSAGE)
        tenant_id = _clean_tenant_id(tenant_id)
        runbook_display, runbook_key = _clean_label(
            runbook_label, 'runbook_label')
        category_display, category_key = _clean_label(
            category_label, 'category_label')
        clean_steps = _clean_steps(steps)
        actor = _clean_actor(actor)
        if runbook_id is not None:
            runbook_id = _clean_runbook_id(runbook_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {RUNBOOKS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_runbooks_per_tenant:
                    raise RunbookLimitError(
                        'Runbook record limit reached for this tenant')
                if runbook_id is None:
                    did = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, runbook_id) is not None:
                        raise RunbookConflictError(
                            'Runbook id already exists')
                    did = runbook_id
                self._db.execute(
                    f'INSERT INTO {RUNBOOKS_TABLE}'
                    '(tenant_id,runbook_id,runbook_label,runbook_key,'
                    ' category_label,category_key,steps,status,version,'
                    ' created_at,created_by,updated_at,updated_by,'
                    ' status_changed_at,approved_at,approved_by,archived_at,'
                    ' archived_by)'
                    " VALUES(?,?,?,?,?,?,?,'draft',1,?,?,?,?,?,NULL,NULL,NULL,NULL)",
                    (tenant_id, did, runbook_display, runbook_key,
                     category_display, category_key,
                     _canonical_steps(clean_steps), stamp, actor, stamp, actor,
                     stamp))
                self._insert_revision_locked(
                    tenant_id, did, 1, 'created', runbook_display,
                    category_display, clean_steps, 'draft', actor, stamp)
                self._append_event_locked(
                    tenant_id, did, 'created', actor, stamp, {
                        'version': 1,
                        'status': 'draft',
                        'step_count': len(clean_steps),
                        'category_label': category_display,
                    })
                row = self._fetch_locked(tenant_id, did)
                self._db.commit()
            except RunbookError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise RunbookConflictError('Runbook id already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            if row is None:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable')
            return self._public(row)

    create = create_runbook

    def revise_runbook(self, tenant_id, runbook_id, *, runbook_label=None,
                       category_label=None, steps=None, actor=None, at=None,
                       **extra):
        """Create next draft version; append revision snapshot and event."""
        if extra:
            raise RunbookValidationError(UNSUPPORTED_FIELDS_MESSAGE)
        tenant_id = _clean_tenant_id(tenant_id)
        runbook_id = _clean_runbook_id(runbook_id)
        if runbook_label is None and category_label is None and steps is None:
            raise RunbookValidationError(
                'Provide at least one of runbook_label, category_label or steps')
        if runbook_label is not None:
            new_runbook_display, new_runbook_key = _clean_label(
                runbook_label, 'runbook_label')
        else:
            new_runbook_display = new_runbook_key = None
        if category_label is not None:
            new_category_display, new_category_key = _clean_label(
                category_label, 'category_label')
        else:
            new_category_display = new_category_key = None
        new_steps = None if steps is None else _clean_steps(steps)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, runbook_id)
                if row is None:
                    raise RunbookNotFoundError('Runbook not found')
                if row['status'] != 'draft':
                    raise RunbookStateError(
                        'Runbook content can only be revised in draft status')
                if moment < _parse_iso(row['updated_at']):
                    raise RunbookValidationError(
                        'Runbook update time cannot precede current updated_at')
                version = int(row['version']) + 1
                if version > MAX_VERSION:
                    raise RunbookLimitError('Runbook version limit reached')
                runbook_display = (
                    row['runbook_label'] if new_runbook_display is None
                    else new_runbook_display)
                runbook_key = (
                    row['runbook_key'] if new_runbook_key is None
                    else new_runbook_key)
                category_display = (
                    row['category_label'] if new_category_display is None
                    else new_category_display)
                category_key = (
                    row['category_key'] if new_category_key is None
                    else new_category_key)
                clean_steps = (
                    _decode_steps(row['steps']) if new_steps is None
                    else new_steps)
                self._db.execute(
                    f'UPDATE {RUNBOOKS_TABLE} SET runbook_label=?,'
                    ' runbook_key=?, category_label=?, category_key=?,'
                    ' steps=?, version=?, updated_at=?, updated_by=?'
                    ' WHERE tenant_id=? AND runbook_id=?',
                    (runbook_display, runbook_key, category_display,
                     category_key, _canonical_steps(clean_steps), version,
                     stamp, actor, tenant_id, runbook_id))
                self._insert_revision_locked(
                    tenant_id, runbook_id, version, 'revised', runbook_display,
                    category_display, clean_steps, 'draft', actor, stamp)
                self._append_event_locked(
                    tenant_id, runbook_id, 'revised', actor, stamp, {
                        'version': version,
                        'status': 'draft',
                        'step_count': len(clean_steps),
                        'category_label': category_display,
                    })
                row = self._fetch_locked(tenant_id, runbook_id)
                self._db.commit()
            except RunbookError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            if row is None:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable')
            return self._public(row)

    update_runbook = revise_runbook
    new_version = revise_runbook

    def set_status(self, tenant_id, runbook_id, status, *, actor=None,
                   at=None, **extra):
        """Apply legal draft/approved/archived lifecycle; same status no-op."""
        if extra:
            raise RunbookValidationError(UNSUPPORTED_FIELDS_MESSAGE)
        tenant_id = _clean_tenant_id(tenant_id)
        runbook_id = _clean_runbook_id(runbook_id)
        new_status = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, runbook_id)
                if row is None:
                    raise RunbookNotFoundError('Runbook not found')
                old_status = row['status']
                if new_status == old_status:
                    self._db.rollback()
                    return self._public(row)
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise RunbookStateError(
                        'Invalid runbook status transition')
                if moment < _parse_iso(row['updated_at']):
                    raise RunbookValidationError(
                        'Runbook update time cannot precede current updated_at')
                approved_at = row['approved_at']
                approved_by = row['approved_by']
                archived_at = row['archived_at']
                archived_by = row['archived_by']
                if new_status == 'approved':
                    approved_at = stamp
                    approved_by = actor
                if new_status == 'archived':
                    archived_at = stamp
                    archived_by = actor
                self._db.execute(
                    f'UPDATE {RUNBOOKS_TABLE} SET status=?, updated_at=?,'
                    ' updated_by=?, status_changed_at=?, approved_at=?,'
                    ' approved_by=?, archived_at=?, archived_by=?'
                    ' WHERE tenant_id=? AND runbook_id=?',
                    (new_status, stamp, actor, stamp, approved_at,
                     approved_by, archived_at, archived_by, tenant_id,
                     runbook_id))
                self._append_event_locked(
                    tenant_id, runbook_id, new_status, actor, stamp, {
                        'version': int(row['version']),
                        'from_status': old_status,
                        'to_status': new_status,
                    })
                row = self._fetch_locked(tenant_id, runbook_id)
                self._db.commit()
            except RunbookError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            if row is None:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable')
            return self._public(row)

    def approve_runbook(self, tenant_id, runbook_id, *, actor=None, at=None,
                        **extra):
        return self.set_status(tenant_id, runbook_id, 'approved', actor=actor,
                               at=at, **extra)

    def archive_runbook(self, tenant_id, runbook_id, *, actor=None, at=None,
                        **extra):
        return self.set_status(tenant_id, runbook_id, 'archived', actor=actor,
                               at=at, **extra)

    def get_runbook(self, tenant_id, runbook_id):
        """Return own-tenant public runbook or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        runbook_id = _clean_runbook_id(runbook_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, runbook_id)
            return None if row is None else self._public(row)

    get = get_runbook

    def list_runbooks(self, tenant_id, *, status=None, category_label=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant runbooks in deterministic updated/runbook order."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        category_key = None
        if category_label is not None:
            _display, category_key = _clean_label(
                category_label, 'category_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if category_key is not None:
            clauses.append('category_key=?')
            params.append(category_key)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {RUNBOOKS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY updated_at DESC, runbook_id ASC', params
                ).fetchall()
            except sqlite3.Error:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page), 'total': len(items)}

    def search_runbooks(self, tenant_id, *, query=None, keyword=None,
                        category_label=None, status=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0):
        """Deterministic own-tenant category/keyword search over labels."""
        tenant_id = _clean_tenant_id(tenant_id)
        if query is not None and keyword is not None:
            raise RunbookValidationError('Use query or keyword, not both')
        raw_query = query if query is not None else keyword
        normalized_query = _clean_search_query(raw_query)
        if status is not None:
            status = _clean_status(status)
        category_display = None
        category_key = None
        if category_label is not None:
            category_display, category_key = _clean_label(
                category_label, 'category_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if category_key is not None:
            clauses.append('category_key=?')
            params.append(category_key)
        tokens = normalized_query.split() if normalized_query else []
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {RUNBOOKS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY updated_at DESC, runbook_id ASC', params
                ).fetchall()
            except sqlite3.Error:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            matched = []
            for row in rows:
                public = self._public(row)
                if tokens:
                    haystack = _normalise(' '.join(
                        [public['runbook_label'], public['category_label']]
                        + public['steps']))
                    if any(token not in haystack for token in tokens):
                        continue
                matched.append(public)
            page = matched[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'total': len(matched),
                'query': normalized_query,
                'category_label': category_display,
                'status': status,
            }

    def list_revisions(self, tenant_id, runbook_id=None, *,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant append-only runbook version snapshots."""
        tenant_id = _clean_tenant_id(tenant_id)
        if runbook_id is not None:
            runbook_id = _clean_runbook_id(runbook_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if runbook_id is not None:
            clauses.append('runbook_id=?')
            params.append(runbook_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {REVISIONS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY history_id ASC', params).fetchall()
            except sqlite3.Error:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            items = [self._revision_record(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page), 'total': len(items)}

    revision_history = list_revisions

    def get_revision(self, tenant_id, history_id):
        """Return one own-tenant revision snapshot or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(history_id) is not int or history_id < 1:
            raise RunbookValidationError('history_id is invalid')
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {REVISIONS_TABLE}'
                    ' WHERE tenant_id=? AND history_id=?',
                    (tenant_id, history_id)).fetchone()
            except sqlite3.Error:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            return None if row is None else self._revision_record(row)

    def list_events(self, tenant_id, *, runbook_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if runbook_id is not None:
            runbook_id = _clean_runbook_id(runbook_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise RunbookValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if runbook_id is not None:
            clauses.append('runbook_id=?')
            params.append(runbook_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise RunbookStorageError(
                    'Runbook registry storage unavailable') from None
            items = [self._event_record(row) for row in rows]
            return {'items': items, 'count': len(items)}

    list_history = list_events
    list_audit = list_events


PilotRunbookStore = PilotRunbookRegistry
RunbookRegistry = PilotRunbookRegistry
RunbookStore = PilotRunbookRegistry

__all__ = [
    'RUNBOOKS_TABLE', 'REVISIONS_TABLE', 'EVENTS_TABLE',
    'RUNBOOK_ID_PREFIX', 'RUNBOOK_ID_PATTERN', 'STATUSES',
    'LEGAL_TRANSITIONS', 'EVENT_ACTIONS', 'REVISION_ACTIONS',
    'RECORD_SOURCE', 'DEFAULT_MAX_RUNBOOKS_PER_TENANT',
    'HARD_MAX_RUNBOOKS_PER_TENANT', 'MAX_STEPS_PER_RUNBOOK',
    'MAX_LABEL_CHARS', 'MAX_TENANT_ID_LENGTH', 'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT', 'MAX_LIST_LIMIT', 'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS', 'MAX_VERSION', 'REDACTED',
    'UNSUPPORTED_FIELDS_MESSAGE', 'RUNBOOK_NOTICE', 'RunbookError',
    'RunbookValidationError', 'RunbookSensitiveError',
    'RunbookNotFoundError', 'RunbookConflictError', 'RunbookStateError',
    'RunbookLimitError', 'RunbookStorageError', 'PilotRunbookRegistry',
    'PilotRunbookStore', 'RunbookRegistry', 'RunbookStore',
]

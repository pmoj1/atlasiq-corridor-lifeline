"""Tenant-scoped pilot supplier ETA/docket chaser backend (A503, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-23):
- ``pilot_supplier_registry.py`` (A351) stores tenant-scoped fuel supplier
  directory records (name, service-area allowlist, role-label-only contacts,
  daily capacity, active/suspended lifecycle and append-only history). It has
  no ETA/docket chase queue, docket reference, chase due/escalation timers,
  draft chase messages, human-approval record, supplier response/ETA recording
  or exception states.
- ``pilot_delivery_confirmations.py`` (A347) stores one-off expected vs
  confirmed delivery litres, tolerance/variance and timing state for a
  delivery window. It is not a supplier chase/timer queue, stores no docket
  reference or draft message approval, and has no escalation/exception
  lifecycle for chasing a supplier response.
- ``pilot_purchase_orders.py`` (A359) stores purchase orders, integer ordered/
  received litres, approval/cancel/receipt lifecycle and requested delivery
  date overdue computation. It has no supplier ETA/docket chase queue, draft
  messages, response recording or exception states; it also uses opaque labels
  only, not supplier registry ids.
- ``pilot_consignments.py`` (A384) stores consignment/load records with booked/
  in_transit/delivered/cancelled transitions and computed due-date overdue.
  It has no docket chase timers, supplier ETA response history, draft chase
  messages, human approval or exception workflow.
- ``pilot_escalation_policies.py`` (A381) stores label-only escalation policy
  definitions and computes ordered role/delay step schedules from a supplied
  opened_at timestamp. It stores no chase items, supplier/docket references,
  draft messages or supplier responses; this module is a chase queue, not a
  policy registry, and does not invoke or deliver any escalation action.
No existing module provides a supplier ETA/docket chase queue or draft-message
human-approval workflow, so A503 adds ONE standalone backend module + NEW
synthetic tests without editing ``mining_server.py``, OpenAPI, ``scripts``,
frontend/UI/styles/templates/dashboard_assets or any other module/tests.

Public contract (stdlib only; synthetic/local use; NO sending/network):
- Constants: ``CHASE_STATUSES=('open','escalated','responded','exception',
  'closed','cancelled')``, ``ACTIVE_STATUSES=('open','escalated')``,
  ``TIMER_STATES=('scheduled','due','overdue','inactive')``,
  ``DRAFT_STATUSES=('pending_approval','approved','rejected')``,
  ``RESPONSE_STATUSES=('eta_confirmed','eta_revised','docket_provided',
  'delay_notified','no_response')``, ``EXCEPTION_CODES=('docket_missing',
  'eta_missing','supplier_unreachable','quantity_dispute',
  'documentation_mismatch','other')``, ``EVENT_ACTIONS=('chase_created',
  'draft_created','draft_approved','draft_rejected','response_recorded',
  'escalated','exception_raised','exception_resolved','closed','cancelled')``,
  id prefixes/patterns ``chs_``/``drf_``/``rsp_`` + 24 lowercase hex,
  existing supplier registry id pattern ``sup_`` + 24 lowercase hex,
  ``DEFAULT_MAX_CHASES_PER_TENANT=2000``, ``HARD_MAX_CHASES_PER_TENANT=10000``,
  ``MAX_BODY_CHARS=2000`` and bounded label/note/actor/query limits.
- ``PilotSupplierChaserStore(path, *, now=None, id_generator=None,
  max_chases_per_tenant=2000)`` (aliases ``SupplierChaserStore``,
  ``SupplierChaserRegistry``, ``PilotSupplierChaser``) persists own-tenant
  records in private SQLite via ``prepare_private_sqlite`` (0600 file / 0700
  directory; ``:memory:``; context manager; idempotent close; invalid/empty/
  directory/symlink paths rejected before touching parents; closed stores
  refuse work). Callers may pass an isolated test path or the existing private
  ``pilot.sqlite3`` path for future coordinated wiring so backup/restore
  snapshots include all four tables without a new database file. Tables:
  ``pilot_supplier_chase_items``, ``pilot_supplier_chase_drafts``,
  ``pilot_supplier_chase_responses`` and append-only
  ``pilot_supplier_chase_events``; triggers reject item DELETE, protect
  immutable identity/labels/due timers/create fields, enforce revision +1 and
  legal lifecycle transitions, reject draft DELETE and non-decision updates,
  and reject UPDATE/DELETE of responses/events. Schema stores no customer/
  contact/email/phone/address/price/cost/currency/recipient/tracking/secret
  columns. No network, email, SMS, webhook, provider, telematics or sending
  call exists or occurs.
- ``create_chase(tenant_id, *, supplier_id, supplier_label, docket_reference,
  subject_label, chase_due_at, escalation_due_at, eta_at=None, actor=None,
  at=None, chase_id=None)`` validates clean bounded tenant, supplier id
  (existing ``sup_<24hex>`` format; no cross-store lookup/FK), trimmed
  secret-free labels, timezone-aware timestamps with ``chase_due_at <=
  escalation_due_at``, optional initial/known ``eta_at``, actor (default
  ``system``; secret-like actor stored ``[REDACTED]``) and injected clock or
  explicit aware ``at``. Creates an ``open`` own-tenant chase at revision 1,
  enforces per-tenant count limit and id/uniqueness atomically, appends one
  ``chase_created`` audit event and returns ``{'chase', 'event'}``.
  Extra keyword fields (email/phone/price/customer/contact etc.) are rejected
  with fixed secret-free errors. Missing/foreign/implicit duplicate ids raise
  fixed errors and write nothing.
- Timer evaluation is read-only from the injected clock or explicit ``at``:
  for active chases (``open``/``escalated``) ``timer_state`` is ``scheduled``
  before ``chase_due_at``, ``due`` from ``chase_due_at`` inclusive until
  ``escalation_due_at``, and ``overdue`` at/after ``escalation_due_at``
  inclusive, with ``is_chase_due``, ``is_escalation_overdue``,
  ``minutes_until_chase_due`` and ``minutes_until_escalation_due`` (0 when
  due/overdue, exact ceiling whole minutes when future). Non-active statuses
  report ``timer_state='inactive'``, False flags and None minutes. Reads never
  mutate state or append audit; no background timer/thread is started.
- Queries: ``get_chase(tenant_id, chase_id, *, at=None)`` returns own-tenant
  public record or ``None`` for missing/foreign ids; ``list_chases(tenant_id,
  *, status=None, timer_state=None, supplier_id=None, exception_code=None,
  limit=200, offset=0, at=None)`` returns own-tenant records ordered
  ``chase_due_at ASC, chase_id ASC`` with validated filters/pagination and
  ``{'tenant_id', 'evaluated_at', 'items', 'count'}``; ``chase_queue(tenant_id,
  *, at=None, limit=200, offset=0)`` lists active chases; ``due_chases(...)``
  lists active chases at/after ``chase_due_at``; ``overdue_escalations(...)``
  lists active chases at/after ``escalation_due_at``; ``list_exceptions(...)``
  lists own-tenant ``exception`` status chases; ``status_summary(tenant_id,
  *, at=None)`` returns deterministic status and active-timer counts.
- ``record_response(tenant_id, chase_id, *, response_status, eta_at=None,
  note=None, actor=None, at=None, idempotency_key=None)`` appends one
  immutable response row (``eta_confirmed``/``eta_revised`` require aware
  ``eta_at``; all response statuses are fixed allowlist labels), moves an
  ``open``/``escalated``/``responded`` chase to ``responded`` (revision +1),
  records latest ETA/response metadata, appends one ``response_recorded``
  event and returns ``{'chase', 'response', 'event', 'changed': True}``.
  Optional per-tenant idempotency key replay with identical chase/status/ETA/
  note returns ``changed: False``, ``event: None`` and no duplicate response/
  audit; reuse with a different payload/order conflicts without mutation.
  ``exception``/terminal chases reject responses until resolved/reopened per
  contract. ``list_responses(tenant_id, chase_id=None, *, limit=200, offset=0)``
  returns own-tenant chronological response records.
- Draft chase messages are manual-copy only: ``create_draft(tenant_id,
  chase_id, *, body, actor=None, at=None)`` stores a bounded secret-free
  plain-text body as ``pending_approval`` for a non-terminal own-tenant chase
  with ``sent=False``, ``external_calls=0`` and no recipient/contact fields.
  ``approve_draft(tenant_id, draft_id, *, approved_by, at=None)`` and
  ``reject_draft(tenant_id, draft_id, *, rejected_by, at=None)`` require an
  explicit non-``system`` human actor label, transition only from
  ``pending_approval`` once, append ``draft_approved``/``draft_rejected`` and
  never send anything. No send/network method exists; approval only marks the
  draft human-approved for a human to copy/use outside this module.
  ``get_draft``/``list_drafts(tenant_id, *, chase_id=None, status=None,
  limit=200, offset=0)`` read own-tenant drafts.
- Exception states: ``raise_exception(tenant_id, chase_id, *,
  exception_code, note=None, actor=None, at=None)`` moves an ``open``/
  ``escalated``/``responded`` chase to ``exception`` with allowlisted code,
  revision +1 and ``exception_raised`` event; ``resolve_exception(tenant_id,
  chase_id, *, actor=None, at=None)`` moves ``exception`` back to
  ``responded`` when a response exists else ``open``, clears the exception and
  appends ``exception_resolved``. Illegal/repeat transitions raise fixed
  ``SupplierChaserStateError`` without mutation. ``escalate_chase`` moves
  ``open`` -> ``escalated``; ``close_chase``/``cancel_chase`` move any
  non-terminal own-tenant chase to terminal ``closed``/``cancelled`` and append
  audit. Terminal records are retained and immutable.
- Audit: ``list_events(tenant_id, *, chase_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only events with structural safe JSON detail only (no
  draft body, free-text note, secrets or raw invalid input echoed).
- Strict tenant isolation: every table query/mutation filters by own
  ``tenant_id`` (composite keys); same ids/keys/labels may exist independently
  in another tenant; foreign/missing reads are None/empty and mutations raise
  fixed generic not-found/state/conflict errors that never echo raw inputs or
  secrets. All validation/secret/notfound/conflict/state/limit/storage/id-
  generator/clock errors are fixed secret-free messages with status/code
  attributes. Synthetic tests/temp SQLite/injected clocks only; human approval
  is recorded metadata only and no message is ever sent. **NOT YET READY FOR
  PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
from .tenant_audit import sanitize_audit_detail

ITEMS_TABLE = 'pilot_supplier_chase_items'
DRAFTS_TABLE = 'pilot_supplier_chase_drafts'
RESPONSES_TABLE = 'pilot_supplier_chase_responses'
EVENTS_TABLE = 'pilot_supplier_chase_events'
CHASE_ID_PREFIX = 'chs_'
DRAFT_ID_PREFIX = 'drf_'
RESPONSE_ID_PREFIX = 'rsp_'
CHASE_ID_PATTERN = r'^chs_[0-9a-f]{24}$'
DRAFT_ID_PATTERN = r'^drf_[0-9a-f]{24}$'
RESPONSE_ID_PATTERN = r'^rsp_[0-9a-f]{24}$'
SUPPLIER_ID_PATTERN = r'^sup_[0-9a-f]{24}$'
_CHASE_ID_RE = re.compile(CHASE_ID_PATTERN)
_DRAFT_ID_RE = re.compile(DRAFT_ID_PATTERN)
_RESPONSE_ID_RE = re.compile(RESPONSE_ID_PATTERN)
_SUPPLIER_ID_RE = re.compile(SUPPLIER_ID_PATTERN)
_IDEMPOTENCY_KEY_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')

CHASE_STATUSES = (
    'open', 'escalated', 'responded', 'exception', 'closed', 'cancelled',
)
ACTIVE_STATUSES = ('open', 'escalated')
TIMER_STATES = ('scheduled', 'due', 'overdue', 'inactive')
DRAFT_STATUSES = ('pending_approval', 'approved', 'rejected')
RESPONSE_STATUSES = (
    'eta_confirmed', 'eta_revised', 'docket_provided', 'delay_notified',
    'no_response',
)
RESPONSE_REQUIRES_ETA = ('eta_confirmed', 'eta_revised')
EXCEPTION_CODES = (
    'docket_missing', 'eta_missing', 'supplier_unreachable',
    'quantity_dispute', 'documentation_mismatch', 'other',
)
EVENT_ACTIONS = (
    'chase_created', 'draft_created', 'draft_approved', 'draft_rejected',
    'response_recorded', 'escalated', 'exception_raised',
    'exception_resolved', 'closed', 'cancelled',
)
DEFAULT_MAX_CHASES_PER_TENANT = 2000
HARD_MAX_CHASES_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_BODY_CHARS = 2000
MAX_NOTE_CHARS = 500
MAX_ACTOR_CHARS = 254
MAX_IDEMPOTENCY_KEY_CHARS = 128
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_MICROSECONDS_PER_MINUTE = 60_000_000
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
CREATE TABLE IF NOT EXISTS {ITEMS_TABLE} (
    tenant_id TEXT NOT NULL,
    chase_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    docket_reference TEXT NOT NULL,
    subject_label TEXT NOT NULL,
    initial_eta_at TEXT,
    latest_eta_at TEXT,
    chase_due_at TEXT NOT NULL,
    escalation_due_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'open','escalated','responded','exception','closed','cancelled')),
    exception_code TEXT,
    exception_note TEXT,
    last_response_status TEXT,
    latest_response_id TEXT,
    response_recorded_at TEXT,
    response_recorded_by TEXT,
    escalated_at TEXT,
    escalated_by TEXT,
    closed_at TEXT,
    closed_by TEXT,
    cancelled_at TEXT,
    cancelled_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, chase_id),
    CHECK(escalation_due_at >= chase_due_at)
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_chase_items_due
    ON {ITEMS_TABLE}(tenant_id, status, chase_due_at, chase_id);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_chase_items_supplier
    ON {ITEMS_TABLE}(tenant_id, supplier_id, chase_id);
CREATE TABLE IF NOT EXISTS {DRAFTS_TABLE} (
    tenant_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    chase_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending_approval','approved','rejected')),
    body TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    reviewed_by TEXT,
    reviewed_at TEXT,
    PRIMARY KEY(tenant_id, draft_id),
    FOREIGN KEY(tenant_id, chase_id)
        REFERENCES {ITEMS_TABLE}(tenant_id, chase_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_chase_drafts_chase
    ON {DRAFTS_TABLE}(tenant_id, chase_id, draft_id);
CREATE TABLE IF NOT EXISTS {RESPONSES_TABLE} (
    tenant_id TEXT NOT NULL,
    response_id TEXT NOT NULL,
    chase_id TEXT NOT NULL,
    response_status TEXT NOT NULL CHECK(response_status IN (
        'eta_confirmed','eta_revised','docket_provided','delay_notified',
        'no_response')),
    eta_at TEXT,
    note TEXT,
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    idempotency_key TEXT,
    PRIMARY KEY(tenant_id, response_id),
    FOREIGN KEY(tenant_id, chase_id)
        REFERENCES {ITEMS_TABLE}(tenant_id, chase_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_chase_responses_chase
    ON {RESPONSES_TABLE}(tenant_id, chase_id, response_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_supplier_chase_responses_key
    ON {RESPONSES_TABLE}(tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    chase_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'chase_created','draft_created','draft_approved','draft_rejected',
        'response_recorded','escalated','exception_raised',
        'exception_resolved','closed','cancelled')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_chase_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_items_no_delete
    BEFORE DELETE ON {ITEMS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase items are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_items_guarded
    BEFORE UPDATE ON {ITEMS_TABLE}
    WHEN NOT (
        NEW.tenant_id IS OLD.tenant_id
        AND NEW.chase_id IS OLD.chase_id
        AND NEW.supplier_id IS OLD.supplier_id
        AND NEW.supplier_label IS OLD.supplier_label
        AND NEW.docket_reference IS OLD.docket_reference
        AND NEW.subject_label IS OLD.subject_label
        AND NEW.initial_eta_at IS OLD.initial_eta_at
        AND NEW.chase_due_at IS OLD.chase_due_at
        AND NEW.escalation_due_at IS OLD.escalation_due_at
        AND NEW.created_by IS OLD.created_by
        AND NEW.created_at IS OLD.created_at
        AND NEW.revision = OLD.revision + 1
        AND OLD.status IN ('open','escalated','responded','exception')
        AND (
            NEW.status = OLD.status
            OR (OLD.status = 'open' AND NEW.status IN (
                'escalated','responded','exception','closed','cancelled'))
            OR (OLD.status = 'escalated' AND NEW.status IN (
                'responded','exception','closed','cancelled'))
            OR (OLD.status = 'responded' AND NEW.status IN (
                'exception','closed','cancelled'))
            OR (OLD.status = 'exception' AND NEW.status IN (
                'open','responded','closed','cancelled'))
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase item update is not allowed'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_drafts_no_delete
    BEFORE DELETE ON {DRAFTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase drafts are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_drafts_review_only
    BEFORE UPDATE ON {DRAFTS_TABLE}
    WHEN NOT (
        OLD.status = 'pending_approval'
        AND NEW.status IN ('approved','rejected')
        AND NEW.tenant_id IS OLD.tenant_id
        AND NEW.draft_id IS OLD.draft_id
        AND NEW.chase_id IS OLD.chase_id
        AND NEW.body IS OLD.body
        AND NEW.created_by IS OLD.created_by
        AND NEW.created_at IS OLD.created_at
        AND NEW.reviewed_by IS NOT NULL
        AND NEW.reviewed_at IS NOT NULL
    )
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase draft is immutable except one review decision'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_responses_no_update
    BEFORE UPDATE ON {RESPONSES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase responses are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_responses_no_delete
    BEFORE DELETE ON {RESPONSES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase responses are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_chase_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier chase events are append-only'); END;
"""


class SupplierChaserError(ValueError):
    """Fixed, secret-free supplier chaser error base."""

    status = 400
    code = 'supplier_chaser_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SupplierChaserValidationError(SupplierChaserError):
    status = 422
    code = 'supplier_chaser_validation_error'


class SupplierChaserSecretError(SupplierChaserValidationError):
    code = 'supplier_chaser_secret_error'


class SupplierChaserNotFoundError(SupplierChaserError):
    status = 404
    code = 'supplier_chase_not_found'


class SupplierChaserConflictError(SupplierChaserError):
    status = 409
    code = 'supplier_chase_conflict'


class SupplierChaserStateError(SupplierChaserError):
    status = 409
    code = 'supplier_chase_state_error'


class SupplierChaserLimitError(SupplierChaserError):
    status = 409
    code = 'supplier_chase_limit_reached'


class SupplierChaserStorageError(SupplierChaserError):
    status = 503
    code = 'supplier_chaser_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise SupplierChaserValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise SupplierChaserSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_id(value, regex, label):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_ID_LENGTH or _has_control(value)
            or regex.fullmatch(value) is None):
        raise SupplierChaserValidationError(label + ' is invalid')
    return value


def _clean_supplier_id(supplier_id):
    if (not isinstance(supplier_id, str) or not supplier_id
            or len(supplier_id) > MAX_ID_LENGTH or _has_control(supplier_id)
            or _SUPPLIER_ID_RE.fullmatch(supplier_id) is None):
        raise SupplierChaserValidationError('supplier_id is invalid')
    return supplier_id


def _clean_text(value, label, max_chars, *, allow_newlines=False):
    if not isinstance(value, str) or not _valid_utf8(value):
        raise SupplierChaserValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_chars:
        raise SupplierChaserValidationError(label + ' is invalid')
    for char in cleaned:
        code = ord(char)
        if code == 127 or code < 32:
            if allow_newlines and char in '\n\t':
                continue
            raise SupplierChaserValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise SupplierChaserSecretError(
            label + ' must not contain secret-like values')
    return cleaned


def _clean_body(body):
    cleaned = _clean_text(body, 'body', MAX_BODY_CHARS, allow_newlines=True)
    if not unicodedata.normalize('NFKC', cleaned).strip():
        raise SupplierChaserValidationError('body is invalid')
    return cleaned


def _clean_note(note):
    if note is None:
        return None
    return _clean_text(note, 'note', MAX_NOTE_CHARS)


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if (not isinstance(actor, str) or not _valid_utf8(actor)):
        raise SupplierChaserValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise SupplierChaserValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_human_actor(value, label):
    if (not isinstance(value, str) or not _valid_utf8(value)):
        raise SupplierChaserValidationError(label + ' is required')
    cleaned = value.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise SupplierChaserValidationError(label + ' is required')
    if _SECRET_TEXT.search(cleaned):
        raise SupplierChaserSecretError(
            label + ' must not contain secret-like values')
    if cleaned.casefold() == 'system' or cleaned == REDACTED:
        raise SupplierChaserValidationError(
            label + ' must identify a human reviewer')
    return cleaned


def _clean_idempotency_key(key):
    if key is None:
        return None
    if (not isinstance(key, str) or not key
            or len(key) > MAX_IDEMPOTENCY_KEY_CHARS
            or _IDEMPOTENCY_KEY_RE.fullmatch(key) is None):
        raise SupplierChaserValidationError('idempotency_key is invalid')
    if _SECRET_TEXT.search(key):
        raise SupplierChaserSecretError(
            'idempotency_key must not contain secret-like values')
    return key


def _clean_choice(value, choices, label):
    if not isinstance(value, str) or value not in choices:
        raise SupplierChaserValidationError(
            label + ' must be one of: ' + ', '.join(choices))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SupplierChaserValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SupplierChaserValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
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


def _coerce_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise SupplierChaserValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _ceil_minutes(delta):
    if delta <= timedelta(0):
        return 0
    total_microseconds = (
        (delta.days * 86400 + delta.seconds) * 1_000_000
        + delta.microseconds)
    return ((total_microseconds + _MICROSECONDS_PER_MINUTE - 1)
            // _MICROSECONDS_PER_MINUTE)


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotSupplierChaserStore:
    """Private SQLite-backed tenant-scoped supplier ETA/docket chase queue."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_chases_per_tenant=DEFAULT_MAX_CHASES_PER_TENANT):
        if (type(max_chases_per_tenant) is not int
                or not 1 <= max_chases_per_tenant
                <= HARD_MAX_CHASES_PER_TENANT):
            raise SupplierChaserValidationError(
                'max_chases_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CHASES_PER_TENANT}')
        if now is not None and not callable(now):
            raise SupplierChaserValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SupplierChaserValidationError(
                'id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_chases_per_tenant = max_chases_per_tenant
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise SupplierChaserValidationError('path is invalid') from None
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
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.execute('PRAGMA foreign_keys=ON')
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
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None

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
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable')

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
                raise SupplierChaserError(
                    'Supplier chaser clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise SupplierChaserError(
                    'Supplier chaser clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise SupplierChaserValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_id(self, prefix, regex):
        if self._id_generator is None:
            return prefix + secrets.token_hex(12)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise SupplierChaserError('Supplier chaser id generator is invalid') from None
        if (not isinstance(value, str) or len(value) > MAX_ID_LENGTH
                or regex.fullmatch(value) is None):
            raise SupplierChaserError('Supplier chaser id generator is invalid')
        return value

    @staticmethod
    def _fetch_item_locked(db, tenant_id, chase_id):
        try:
            return db.execute(
                'SELECT * FROM ' + ITEMS_TABLE +
                ' WHERE tenant_id=? AND chase_id=?',
                (tenant_id, chase_id)).fetchone()
        except sqlite3.Error:
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None

    @staticmethod
    def _fetch_draft_locked(db, tenant_id, draft_id):
        try:
            return db.execute(
                'SELECT * FROM ' + DRAFTS_TABLE +
                ' WHERE tenant_id=? AND draft_id=?',
                (tenant_id, draft_id)).fetchone()
        except sqlite3.Error:
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None

    @staticmethod
    def _fetch_response_locked(db, tenant_id, response_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RESPONSES_TABLE +
                ' WHERE tenant_id=? AND response_id=?',
                (tenant_id, response_id)).fetchone()
        except sqlite3.Error:
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None

    @staticmethod
    def _fetch_response_by_key_locked(db, tenant_id, key):
        try:
            return db.execute(
                'SELECT * FROM ' + RESPONSES_TABLE +
                ' WHERE tenant_id=? AND idempotency_key=?',
                (tenant_id, key)).fetchone()
        except sqlite3.Error:
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, chase_id, action, actor, at,
                             detail):
        try:
            detail = sanitize_audit_detail(detail)
            cursor = db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id, chase_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, chase_id, action, actor, at,
                 _canonical_json(detail)))
            row = db.execute(
                'SELECT * FROM ' + EVENTS_TABLE + ' WHERE event_id=?',
                (cursor.lastrowid,)).fetchone()
        except (sqlite3.Error, TypeError, ValueError):
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None
        return PilotSupplierChaserStore._event_record(row)

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None
        if not isinstance(detail, dict):
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'chase_id': row['chase_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _public_draft(row):
        return {
            'draft_id': row['draft_id'],
            'tenant_id': row['tenant_id'],
            'chase_id': row['chase_id'],
            'status': row['status'],
            'body': row['body'],
            'human_approved': row['status'] == 'approved',
            'rejected': row['status'] == 'rejected',
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'reviewed_by': row['reviewed_by'],
            'reviewed_at': row['reviewed_at'],
            'requires_human_approval': True,
            'sent': False,
            'external_calls': 0,
        }

    @staticmethod
    def _public_response(row):
        return {
            'response_id': row['response_id'],
            'tenant_id': row['tenant_id'],
            'chase_id': row['chase_id'],
            'response_status': row['response_status'],
            'eta_at': row['eta_at'],
            'note': row['note'],
            'actor': row['actor'],
            'at': row['at'],
            'idempotency_key': row['idempotency_key'],
        }

    @staticmethod
    def _public_chase(row, moment):
        status = row['status']
        chase_due = _parse_instant(row['chase_due_at'])
        escalation_due = _parse_instant(row['escalation_due_at'])
        if status in ACTIVE_STATUSES:
            if moment < chase_due:
                timer_state = 'scheduled'
                is_chase_due = False
                is_overdue = False
                minutes_to_chase = _ceil_minutes(chase_due - moment)
                minutes_to_escalation = _ceil_minutes(escalation_due - moment)
            elif moment < escalation_due:
                timer_state = 'due'
                is_chase_due = True
                is_overdue = False
                minutes_to_chase = 0
                minutes_to_escalation = _ceil_minutes(escalation_due - moment)
            else:
                timer_state = 'overdue'
                is_chase_due = True
                is_overdue = True
                minutes_to_chase = 0
                minutes_to_escalation = 0
        else:
            timer_state = 'inactive'
            is_chase_due = False
            is_overdue = False
            minutes_to_chase = None
            minutes_to_escalation = None
        return {
            'chase_id': row['chase_id'],
            'tenant_id': row['tenant_id'],
            'supplier_id': row['supplier_id'],
            'supplier_label': row['supplier_label'],
            'docket_reference': row['docket_reference'],
            'subject_label': row['subject_label'],
            'initial_eta_at': row['initial_eta_at'],
            'latest_eta_at': row['latest_eta_at'],
            'chase_due_at': row['chase_due_at'],
            'escalation_due_at': row['escalation_due_at'],
            'status': status,
            'is_open': status == 'open',
            'is_escalated': status == 'escalated',
            'is_responded': status == 'responded',
            'is_exception': status == 'exception',
            'is_closed': status == 'closed',
            'is_cancelled': status == 'cancelled',
            'exception_code': row['exception_code'],
            'exception_note': row['exception_note'],
            'last_response_status': row['last_response_status'],
            'latest_response_id': row['latest_response_id'],
            'has_response': row['response_recorded_at'] is not None,
            'response_recorded_at': row['response_recorded_at'],
            'response_recorded_by': row['response_recorded_by'],
            'escalated_at': row['escalated_at'],
            'escalated_by': row['escalated_by'],
            'closed_at': row['closed_at'],
            'closed_by': row['closed_by'],
            'cancelled_at': row['cancelled_at'],
            'cancelled_by': row['cancelled_by'],
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'evaluated_at': _iso(moment),
            'timer_state': timer_state,
            'is_chase_due': is_chase_due,
            'is_escalation_overdue': is_overdue,
            'minutes_until_chase_due': minutes_to_chase,
            'minutes_until_escalation_due': minutes_to_escalation,
            'draft_approval_only': True,
            'sending_enabled': False,
            'external_calls': 0,
        }

    def create_chase(self, tenant_id, *, supplier_id, supplier_label,
                     docket_reference, subject_label, chase_due_at,
                     escalation_due_at, eta_at=None, actor=None, at=None,
                     chase_id=None, **extra):
        """Create one open own-tenant supplier ETA/docket chase item."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        supplier_id = _clean_supplier_id(supplier_id)
        supplier_label = _clean_text(
            supplier_label, 'supplier_label', MAX_LABEL_CHARS)
        docket_reference = _clean_text(
            docket_reference, 'docket_reference', MAX_LABEL_CHARS)
        subject_label = _clean_text(
            subject_label, 'subject_label', MAX_LABEL_CHARS)
        chase_due = _coerce_instant(
            chase_due_at, 'chase_due_at must be a timezone-aware timestamp')
        escalation_due = _coerce_instant(
            escalation_due_at,
            'escalation_due_at must be a timezone-aware timestamp')
        if escalation_due < chase_due:
            raise SupplierChaserValidationError(
                'escalation_due_at must not be before chase_due_at')
        initial_eta = None
        if eta_at is not None:
            initial_eta = _iso(_coerce_instant(
                eta_at, 'eta_at must be a timezone-aware timestamp'))
        actor = _clean_actor(actor)
        explicit_id = chase_id is not None
        if explicit_id:
            chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            chase_due_iso = _iso(chase_due)
            escalation_due_iso = _iso(escalation_due)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (chase_id if explicit_id
                             else self._new_id(CHASE_ID_PREFIX, _CHASE_ID_RE))
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    if self._fetch_item_locked(
                            self._db, tenant_id, candidate) is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise SupplierChaserConflictError(
                                'Supplier chase already exists')
                        continue
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + ITEMS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) >= self.max_chases_per_tenant:
                        self._db.rollback()
                        raise SupplierChaserLimitError(
                            'Supplier chase limit reached for this tenant')
                    self._db.execute(
                        'INSERT INTO ' + ITEMS_TABLE +
                        '(tenant_id, chase_id, supplier_id, supplier_label,'
                        ' docket_reference, subject_label, initial_eta_at,'
                        ' latest_eta_at, chase_due_at, escalation_due_at,'
                        ' status, exception_code, exception_note,'
                        ' last_response_status, latest_response_id,'
                        ' response_recorded_at, response_recorded_by,'
                        ' escalated_at, escalated_by, closed_at, closed_by,'
                        ' cancelled_at, cancelled_by, revision, created_by,'
                        ' created_at, updated_by, updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,'"'open'"
                        ',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'
                        'NULL,NULL,NULL,NULL,1,?,?,?,?)',
                        (tenant_id, candidate, supplier_id, supplier_label,
                         docket_reference, subject_label, initial_eta,
                         initial_eta, chase_due_iso, escalation_due_iso,
                         actor, stamp, actor, stamp))
                    event = self._append_event_locked(
                        self._db, tenant_id, candidate, 'chase_created',
                        actor, stamp, {
                            'supplier_id': supplier_id,
                            'docket_reference': docket_reference,
                            'subject_label': subject_label,
                            'initial_eta_at': initial_eta,
                            'chase_due_at': chase_due_iso,
                            'escalation_due_at': escalation_due_iso,
                            'status': 'open',
                            'revision': 1,
                            'sending_enabled': False,
                        })
                    row = self._fetch_item_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    return {
                        'chase': self._public_chase(row, moment),
                        'event': event,
                    }
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise SupplierChaserConflictError(
                            'Supplier chase already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise SupplierChaserStorageError(
                        'Supplier chaser storage unavailable') from None
                except SupplierChaserError:
                    self._rollback_quietly()
                    raise
            raise SupplierChaserStorageError(
                'Could not allocate supplier chase id')

    def get_chase(self, tenant_id, chase_id, *, at=None):
        """Return one own-tenant chase evaluated at the clock/at or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_item_locked(self._db, tenant_id, chase_id)
            if row is None:
                return None
            return self._public_chase(row, moment)

    def _list_chases_locked(self, tenant_id, moment, *, statuses=None,
                            timer_state=None, supplier_id=None,
                            exception_code=None, limit=DEFAULT_LIST_LIMIT,
                            offset=0):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if statuses is not None:
            if len(statuses) == 1:
                clauses.append('status=?')
                params.append(statuses[0])
            else:
                clauses.append(
                    'status IN (' + ','.join('?' for _ in statuses) + ')')
                params.extend(statuses)
        if supplier_id is not None:
            clauses.append('supplier_id=?')
            params.append(supplier_id)
        if exception_code is not None:
            clauses.append('exception_code=?')
            params.append(exception_code)
        try:
            rows = self._db.execute(
                'SELECT * FROM ' + ITEMS_TABLE + ' WHERE '
                + ' AND '.join(clauses) +
                ' ORDER BY chase_due_at ASC, chase_id ASC', params).fetchall()
        except sqlite3.Error:
            raise SupplierChaserStorageError(
                'Supplier chaser storage unavailable') from None
        items = [self._public_chase(row, moment) for row in rows]
        if timer_state is not None:
            items = [item for item in items
                     if item['timer_state'] == timer_state]
        items = items[offset:offset + limit]
        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'items': items,
            'count': len(items),
        }

    def list_chases(self, tenant_id, *, status=None, timer_state=None,
                    supplier_id=None, exception_code=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant chases with validated filters and timers."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_choice(status, CHASE_STATUSES, 'status')
        if timer_state is not None:
            timer_state = _clean_choice(
                timer_state, TIMER_STATES, 'timer_state')
        if supplier_id is not None:
            supplier_id = _clean_supplier_id(supplier_id)
        if exception_code is not None:
            exception_code = _clean_choice(
                exception_code, EXCEPTION_CODES, 'exception_code')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            statuses = None if status is None else (status,)
            return self._list_chases_locked(
                tenant_id, moment, statuses=statuses,
                timer_state=timer_state, supplier_id=supplier_id,
                exception_code=exception_code, limit=limit, offset=offset)

    def chase_queue(self, tenant_id, *, at=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """Return active own-tenant chases ordered by due timestamp/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            return self._list_chases_locked(
                tenant_id, moment, statuses=ACTIVE_STATUSES,
                limit=limit, offset=offset)

    def _timer_filtered(self, tenant_id, *, flag, at, limit, offset):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            clauses = ['tenant_id=?', "status IN ('open','escalated')"]
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + ITEMS_TABLE + ' WHERE '
                    + ' AND '.join(clauses) +
                    ' ORDER BY chase_due_at ASC, chase_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            items = [self._public_chase(row, moment) for row in rows]
            items = [item for item in items if item[flag]]
            items = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'items': items,
                'count': len(items),
            }

    def due_chases(self, tenant_id, *, at=None, limit=DEFAULT_LIST_LIMIT,
                   offset=0):
        """Return active chases at/after chase_due_at."""
        return self._timer_filtered(
            tenant_id, flag='is_chase_due', at=at, limit=limit, offset=offset)

    def overdue_escalations(self, tenant_id, *, at=None,
                            limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return active chases at/after escalation_due_at."""
        return self._timer_filtered(
            tenant_id, flag='is_escalation_overdue', at=at, limit=limit,
            offset=offset)

    def list_exceptions(self, tenant_id, *, at=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant chases currently in exception status."""
        return self.list_chases(
            tenant_id, status='exception', at=at, limit=limit, offset=offset)

    def status_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant status and active-timer counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + ITEMS_TABLE + ' WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            items = [self._public_chase(row, moment) for row in rows]
            summary = {'tenant_id': tenant_id, 'evaluated_at': _iso(moment),
                       'total': len(items)}
            for status in CHASE_STATUSES:
                summary[status] = sum(
                    1 for item in items if item['status'] == status)
            active = [item for item in items
                      if item['status'] in ACTIVE_STATUSES]
            summary['scheduled'] = sum(
                1 for item in active if item['timer_state'] == 'scheduled')
            summary['due'] = sum(
                1 for item in active if item['timer_state'] == 'due')
            summary['overdue'] = sum(
                1 for item in active if item['timer_state'] == 'overdue')
            return summary

    def _transition_chase(self, tenant_id, chase_id, *, allowed_from,
                          new_status, action, actor, moment, extra_set=None,
                          extra_params=(), detail=None):
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_item_locked(self._db, tenant_id, chase_id)
                if row is None:
                    self._db.rollback()
                    raise SupplierChaserNotFoundError('Supplier chase not found')
                old_status = row['status']
                if old_status not in allowed_from:
                    self._db.rollback()
                    raise SupplierChaserStateError(
                        'Supplier chase cannot transition from its current status')
                revision = int(row['revision']) + 1
                set_parts = [
                    'status=?', 'updated_by=?', 'updated_at=?', 'revision=?']
                params = [new_status, actor, stamp, revision]
                if extra_set:
                    set_parts.extend(extra_set)
                    params.extend(extra_params)
                params.extend([tenant_id, chase_id])
                self._db.execute(
                    'UPDATE ' + ITEMS_TABLE + ' SET ' + ', '.join(set_parts) +
                    ' WHERE tenant_id=? AND chase_id=?', params)
                event_detail = {
                    'from_status': old_status,
                    'to_status': new_status,
                    'revision': revision,
                }
                if detail:
                    event_detail.update(detail)
                event = self._append_event_locked(
                    self._db, tenant_id, chase_id, action, actor, stamp,
                    event_detail)
                updated = self._fetch_item_locked(
                    self._db, tenant_id, chase_id)
                self._db.commit()
                return {
                    'chase': self._public_chase(updated, moment),
                    'event': event,
                    'changed': True,
                }
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            except SupplierChaserError:
                self._rollback_quietly()
                raise

    def escalate_chase(self, tenant_id, chase_id, *, actor=None, at=None,
                       **extra):
        """Record explicit escalation of an open own-tenant chase."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
        stamp = _iso(moment)
        return self._transition_chase(
            tenant_id, chase_id, allowed_from=('open',),
            new_status='escalated', action='escalated', actor=actor,
            moment=moment,
            extra_set=['escalated_at=?', 'escalated_by=?'],
            extra_params=(stamp, actor))

    def close_chase(self, tenant_id, chase_id, *, actor=None, at=None,
                    **extra):
        """Close any non-terminal own-tenant chase (audited)."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_item_locked(self._db, tenant_id, chase_id)
            if row is not None and row['status'] in ('closed', 'cancelled'):
                raise SupplierChaserStateError(
                    'Supplier chase is already closed or cancelled')
        stamp = _iso(moment)
        return self._transition_chase(
            tenant_id, chase_id,
            allowed_from=('open', 'escalated', 'responded', 'exception'),
            new_status='closed', action='closed', actor=actor, moment=moment,
            extra_set=['closed_at=?', 'closed_by=?'],
            extra_params=(stamp, actor))

    def cancel_chase(self, tenant_id, chase_id, *, actor=None, at=None,
                     **extra):
        """Cancel any non-terminal own-tenant chase (audited)."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_item_locked(self._db, tenant_id, chase_id)
            if row is not None and row['status'] in ('closed', 'cancelled'):
                raise SupplierChaserStateError(
                    'Supplier chase is already closed or cancelled')
        stamp = _iso(moment)
        return self._transition_chase(
            tenant_id, chase_id,
            allowed_from=('open', 'escalated', 'responded', 'exception'),
            new_status='cancelled', action='cancelled', actor=actor,
            moment=moment,
            extra_set=['cancelled_at=?', 'cancelled_by=?'],
            extra_params=(stamp, actor))

    def raise_exception(self, tenant_id, chase_id, *, exception_code,
                        note=None, actor=None, at=None, **extra):
        """Move an own-tenant active/responded chase into exception state."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        exception_code = _clean_choice(
            exception_code, EXCEPTION_CODES, 'exception_code')
        note = _clean_note(note)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
        return self._transition_chase(
            tenant_id, chase_id,
            allowed_from=('open', 'escalated', 'responded'),
            new_status='exception', action='exception_raised', actor=actor,
            moment=moment,
            extra_set=['exception_code=?', 'exception_note=?'],
            extra_params=(exception_code, note),
            detail={'exception_code': exception_code,
                    'has_note': note is not None})

    def resolve_exception(self, tenant_id, chase_id, *, actor=None, at=None,
                          **extra):
        """Resolve an exception, returning to responded or open."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_item_locked(self._db, tenant_id, chase_id)
            if row is None:
                raise SupplierChaserNotFoundError('Supplier chase not found')
            if row['status'] != 'exception':
                raise SupplierChaserStateError(
                    'Supplier chase has no active exception')
            old_code = row['exception_code']
            target = ('responded' if row['response_recorded_at'] is not None
                      else 'open')
        return self._transition_chase(
            tenant_id, chase_id, allowed_from=('exception',),
            new_status=target, action='exception_resolved', actor=actor,
            moment=moment,
            extra_set=['exception_code=NULL', 'exception_note=NULL'],
            detail={'resolved_exception_code': old_code})

    def record_response(self, tenant_id, chase_id, *, response_status,
                        eta_at=None, note=None, actor=None, at=None,
                        idempotency_key=None, **extra):
        """Append one supplier response/ETA record and update chase state."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        response_status = _clean_choice(
            response_status, RESPONSE_STATUSES, 'response_status')
        if response_status in RESPONSE_REQUIRES_ETA and eta_at is None:
            raise SupplierChaserValidationError(
                'eta_at is required for this response_status')
        eta_iso = None
        if eta_at is not None:
            eta_iso = _iso(_coerce_instant(
                eta_at, 'eta_at must be a timezone-aware timestamp'))
        note = _clean_note(note)
        actor = _clean_actor(actor)
        key = _clean_idempotency_key(idempotency_key)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_item_locked(self._db, tenant_id, chase_id)
                if row is None:
                    self._db.rollback()
                    raise SupplierChaserNotFoundError('Supplier chase not found')
                if key is not None:
                    existing = self._fetch_response_by_key_locked(
                        self._db, tenant_id, key)
                    if existing is not None:
                        matches = (
                            existing['chase_id'] == chase_id
                            and existing['response_status'] == response_status
                            and existing['eta_at'] == eta_iso
                            and existing['note'] == note)
                        if not matches:
                            self._db.rollback()
                            raise SupplierChaserConflictError(
                                'Idempotency key already used for a different response')
                        self._db.rollback()
                        return {
                            'chase': self._public_chase(row, moment),
                            'response': self._public_response(existing),
                            'event': None,
                            'changed': False,
                        }
                if row['status'] not in ('open', 'escalated', 'responded'):
                    self._db.rollback()
                    raise SupplierChaserStateError(
                        'Response cannot be recorded from the current chase status')
                response_row = None
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = self._new_id(
                        RESPONSE_ID_PREFIX, _RESPONSE_ID_RE)
                    if self._fetch_response_locked(
                            self._db, tenant_id, candidate) is None:
                        self._db.execute(
                            'INSERT INTO ' + RESPONSES_TABLE +
                            '(tenant_id, response_id, chase_id,'
                            ' response_status, eta_at, note, actor, at,'
                            ' idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)',
                            (tenant_id, candidate, chase_id, response_status,
                             eta_iso, note, actor, stamp, key))
                        response_row = self._fetch_response_locked(
                            self._db, tenant_id, candidate)
                        break
                if response_row is None:
                    self._db.rollback()
                    raise SupplierChaserStorageError(
                        'Could not allocate supplier response id')
                revision = int(row['revision']) + 1
                latest_eta = (eta_iso if eta_iso is not None
                              else row['latest_eta_at'])
                self._db.execute(
                    'UPDATE ' + ITEMS_TABLE + ' SET status=?,'
                    ' last_response_status=?, latest_response_id=?,'
                    ' latest_eta_at=?, response_recorded_at=?,'
                    ' response_recorded_by=?, updated_by=?, updated_at=?,'
                    ' revision=? WHERE tenant_id=? AND chase_id=?',
                    ('responded', response_status, response_row['response_id'],
                     latest_eta, stamp, actor, actor, stamp, revision,
                     tenant_id, chase_id))
                event = self._append_event_locked(
                    self._db, tenant_id, chase_id, 'response_recorded',
                    actor, stamp, {
                        'response_id': response_row['response_id'],
                        'response_status': response_status,
                        'eta_at': eta_iso,
                        'has_note': note is not None,
                        'revision': revision,
                    })
                updated = self._fetch_item_locked(
                    self._db, tenant_id, chase_id)
                self._db.commit()
                return {
                    'chase': self._public_chase(updated, moment),
                    'response': self._public_response(response_row),
                    'event': event,
                    'changed': True,
                }
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                if key is not None:
                    raise SupplierChaserConflictError(
                        'Idempotency key already used for a different response') from None
                raise SupplierChaserConflictError(
                    'Supplier response conflict') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            except SupplierChaserError:
                self._rollback_quietly()
                raise

    def create_draft(self, tenant_id, chase_id, *, body, actor=None, at=None,
                     **extra):
        """Store one pending-approval manual-copy draft (never sent)."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        body = _clean_body(body)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                item = self._fetch_item_locked(
                    self._db, tenant_id, chase_id)
                if item is None:
                    self._db.rollback()
                    raise SupplierChaserNotFoundError('Supplier chase not found')
                if item['status'] in ('closed', 'cancelled'):
                    self._db.rollback()
                    raise SupplierChaserStateError(
                        'Draft cannot be created for a closed or cancelled chase')
                draft_row = None
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = self._new_id(
                        DRAFT_ID_PREFIX, _DRAFT_ID_RE)
                    if self._fetch_draft_locked(
                            self._db, tenant_id, candidate) is None:
                        self._db.execute(
                            'INSERT INTO ' + DRAFTS_TABLE +
                            '(tenant_id, draft_id, chase_id, status, body,'
                            ' created_by, created_at, reviewed_by,'
                            ' reviewed_at)'
                            " VALUES(?,?,?,'pending_approval',?,?,?,NULL,NULL)",
                            (tenant_id, candidate, chase_id, body, actor,
                             stamp))
                        draft_row = self._fetch_draft_locked(
                            self._db, tenant_id, candidate)
                        break
                if draft_row is None:
                    self._db.rollback()
                    raise SupplierChaserStorageError(
                        'Could not allocate supplier chase draft id')
                event = self._append_event_locked(
                    self._db, tenant_id, chase_id, 'draft_created', actor,
                    stamp, {
                        'draft_id': draft_row['draft_id'],
                        'status': 'pending_approval',
                        'sending_enabled': False,
                    })
                self._db.commit()
                return {
                    'draft': self._public_draft(draft_row),
                    'event': event,
                }
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            except SupplierChaserError:
                self._rollback_quietly()
                raise

    def _review_draft(self, tenant_id, draft_id, *, reviewer, at,
                      new_status, action, field_name):
        reviewer = _clean_human_actor(reviewer, field_name)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                draft = self._fetch_draft_locked(
                    self._db, tenant_id, draft_id)
                if draft is None:
                    self._db.rollback()
                    raise SupplierChaserNotFoundError('Supplier chase draft not found')
                if draft['status'] != 'pending_approval':
                    self._db.rollback()
                    raise SupplierChaserStateError(
                        'Supplier chase draft has already been reviewed')
                self._db.execute(
                    'UPDATE ' + DRAFTS_TABLE +
                    ' SET status=?, reviewed_by=?, reviewed_at=?'
                    ' WHERE tenant_id=? AND draft_id=? AND status=?',
                    (new_status, reviewer, stamp, tenant_id, draft_id,
                     'pending_approval'))
                updated = self._fetch_draft_locked(
                    self._db, tenant_id, draft_id)
                event = self._append_event_locked(
                    self._db, tenant_id, draft['chase_id'], action, reviewer,
                    stamp, {
                        'draft_id': draft_id,
                        'status': new_status,
                        'sending_enabled': False,
                    })
                self._db.commit()
                return {
                    'draft': self._public_draft(updated),
                    'event': event,
                    'changed': True,
                }
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            except SupplierChaserError:
                self._rollback_quietly()
                raise

    def approve_draft(self, tenant_id, draft_id, *, approved_by, at=None,
                      **extra):
        """Record explicit human approval metadata; never sends anything."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        draft_id = _clean_id(draft_id, _DRAFT_ID_RE, 'draft_id')
        return self._review_draft(
            tenant_id, draft_id, reviewer=approved_by, at=at,
            new_status='approved', action='draft_approved',
            field_name='approved_by')

    def reject_draft(self, tenant_id, draft_id, *, rejected_by, at=None,
                     **extra):
        """Record explicit human rejection metadata (no sending)."""
        if extra:
            raise SupplierChaserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        draft_id = _clean_id(draft_id, _DRAFT_ID_RE, 'draft_id')
        return self._review_draft(
            tenant_id, draft_id, reviewer=rejected_by, at=at,
            new_status='rejected', action='draft_rejected',
            field_name='rejected_by')

    def get_draft(self, tenant_id, draft_id):
        """Return one own-tenant draft or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        draft_id = _clean_id(draft_id, _DRAFT_ID_RE, 'draft_id')
        with self._lock:
            self._require_open()
            row = self._fetch_draft_locked(self._db, tenant_id, draft_id)
            return None if row is None else self._public_draft(row)

    def list_drafts(self, tenant_id, *, chase_id=None, status=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant draft messages chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if chase_id is not None:
            chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        if status is not None:
            status = _clean_choice(status, DRAFT_STATUSES, 'status')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if chase_id is not None:
            clauses.append('chase_id=?')
            params.append(chase_id)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + DRAFTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses) +
                    ' ORDER BY created_at ASC, draft_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            return {
                'items': [self._public_draft(row) for row in rows],
                'count': len(rows),
            }

    def list_responses(self, tenant_id, chase_id=None, *,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only supplier responses chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if chase_id is not None:
            chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if chase_id is not None:
            clauses.append('chase_id=?')
            params.append(chase_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RESPONSES_TABLE + ' WHERE '
                    + ' AND '.join(clauses) +
                    ' ORDER BY at ASC, response_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            return {
                'items': [self._public_response(row) for row in rows],
                'count': len(rows),
            }

    def list_events(self, tenant_id, *, chase_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only chase audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if chase_id is not None:
            chase_id = _clean_id(chase_id, _CHASE_ID_RE, 'chase_id')
        if action is not None:
            action = _clean_choice(action, EVENT_ACTIONS, 'action')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if chase_id is not None:
            clauses.append('chase_id=?')
            params.append(chase_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses) +
                    ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise SupplierChaserStorageError(
                    'Supplier chaser storage unavailable') from None
            return {
                'items': [self._event_record(row) for row in rows],
                'count': len(rows),
            }

    list_history = list_events
    list_audit = list_events


SupplierChaserStore = PilotSupplierChaserStore
SupplierChaserRegistry = PilotSupplierChaserStore
PilotSupplierChaser = PilotSupplierChaserStore

__all__ = [
    'ACTIVE_STATUSES',
    'CHASE_ID_PATTERN',
    'CHASE_ID_PREFIX',
    'CHASE_STATUSES',
    'CHASE_ID_PATTERN',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_CHASES_PER_TENANT',
    'DRAFT_ID_PATTERN',
    'DRAFT_ID_PREFIX',
    'DRAFT_STATUSES',
    'DRAFTS_TABLE',
    'EVENT_ACTIONS',
    'EVENTS_TABLE',
    'EXCEPTION_CODES',
    'HARD_MAX_CHASES_PER_TENANT',
    'ITEMS_TABLE',
    'MAX_BODY_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_NOTE_CHARS',
    'PilotSupplierChaser',
    'PilotSupplierChaserStore',
    'RESPONSES_TABLE',
    'RESPONSE_ID_PATTERN',
    'RESPONSE_ID_PREFIX',
    'RESPONSE_REQUIRES_ETA',
    'RESPONSE_STATUSES',
    'SUPPLIER_ID_PATTERN',
    'SupplierChaserConflictError',
    'SupplierChaserError',
    'SupplierChaserLimitError',
    'SupplierChaserNotFoundError',
    'SupplierChaserRegistry',
    'SupplierChaserSecretError',
    'SupplierChaserStateError',
    'SupplierChaserStorageError',
    'SupplierChaserStore',
    'SupplierChaserValidationError',
    'TIMER_STATES',
]

"""Tenant-scoped pilot support ticket registry backend (A446, stdlib only).

Audit of related existing pilot modules before adding this module (2026-12-22):
- ``pilot_support_access.py`` (A324) manages time-boxed tenant support-operator
  access grants (approval/expiry/revoke/scopes), not support tickets, ticket
  lifecycles, comments, assignment labels or SLA due evaluation.
- ``pilot_sla_policy.py`` (A349) stores configurable SLA target policies and
  response-time bands for availability/incident calculations; it has no
  ticket records, statuses, assignments, comment history or per-ticket SLA due
  evaluation. This module does not edit or duplicate policy storage.
- ``pilot_incidents.py`` (A321) and ``pilot_incident_downtime.py`` (A376)
  store incident escalation/downtime records with severity/downtime semantics;
  they are not support tickets and do not store open/triaged/in_progress/
  waiting/resolved/closed ticket lifecycles, assignment labels or comment
  histories.
- ``pilot_event_outbox.py`` (A306) is an append-only notification outbox; this
  module never queues, sends or claims any email/notification delivery.
  ``pilot_inspections.py`` (A367), ``pilot_permits.py`` (A373),
  ``pilot_weighbridge_tickets.py`` (A386) and other pilot_* registries cover
  unrelated domains. Repo-wide search found no support ticket/helpdesk
  registry and the suggested paths ``corridor_lifeline/pilot_support_tickets.py``
  and ``tests/test_pilot_support_tickets.py`` were absent.

Honesty boundary: caller-supplied synthetic labels/text only. This module
never sends email, notifications, pages or messages, never contacts a customer
or provider, makes no network/off-box call and stores no secret, PII or free-
form unvalidated content. Every public record carries
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``email_sent=False``, ``notification_sent=False`` and ``external_calls=0``.
Synthetic data only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``TICKET_ID_PREFIX='tkt_'``,
  ``TICKET_ID_PATTERN=r'^tkt_[0-9a-f]{24}$'``,
  ``STATUSES=('open','triaged','in_progress','waiting','resolved','closed')``,
  ``PRIORITIES=('low','normal','high','urgent')``,
  ``LEGAL_TRANSITIONS={'open':('triaged','in_progress','closed'),
  'triaged':('in_progress','waiting','closed'),
  'in_progress':('waiting','resolved','closed'),
  'waiting':('in_progress','resolved','closed'),
  'resolved':('closed',),'closed':()}``,
  ``EVENT_ACTIONS=('created','status_changed','assigned','comment_added')``,
  ``MAX_SUBJECT_CHARS=160``, ``MAX_CATEGORY_CHARS=160``,
  ``MAX_ASSIGNMENT_CHARS=160``, ``MAX_COMMENT_LABEL_CHARS=160``,
  ``MAX_COMMENT_TEXT_CHARS=500``, default/hard tenant ticket caps
  5000/20000, list bounds and ``REDACTED='[REDACTED]'``.
- ``PilotSupportTicketRegistry(path, *, now=None, id_generator=None,
  max_tickets_per_tenant=5000)`` (aliases ``PilotSupportTicketStore``,
  ``SupportTicketRegistry``, ``SupportTicketStore``) stores own-tenant tickets,
  append-only events and append-only comments in private SQLite tables
  ``pilot_support_tickets``, ``pilot_support_ticket_events`` and
  ``pilot_support_ticket_comments`` via ``prepare_private_sqlite`` (0600
  file/0700 directory; ``:memory:``; context manager; idempotent close;
  invalid/empty/directory/symlink/blocker paths rejected before touching
  parents; closed stores refuse work). Existing private ``pilot.sqlite3`` may
  be passed for future coordinated wiring so backup snapshots include all
  three tables without another DB file.
- ``create_ticket(tenant_id, *, subject_label, category_label, priority,
  assignment_label=None, sla_due_at, actor=None, at=None, ticket_id=None)``
  validates clean bounded UTF-8/control-free secret/PII-pattern-free
  subject/category/assignment labels (trimmed display max 160; NFKC/
  whitespace/casefold keys), allowlisted priority in ``PRIORITIES``, optional
  assignment label, required timezone-aware ``sla_due_at`` (datetime/ISO-8601/
  finite epoch seconds normalized UTC microseconds), bounded actor (default
  ``system``; secret/PII-like actor text stored ``[REDACTED]``), injected clock
  or explicit aware ``at`` and optional validated explicit id. Extra keyword
  fields (email/phone/contact/customer/price/etc.) are rejected with fixed
  secret-free errors. Creates an immutable identity ticket with initial status
  ``open`` (generated ``tkt_<24hex>`` id or explicit id; transactional
  per-tenant cap; duplicate explicit id conflict no mutation) revision 1 +
  one ``created`` event atomically; failures write neither ticket nor event.
- Public ticket keys: ``ticket_id``, ``tenant_id``, ``subject_label``,
  ``category_label``, ``priority``, ``status``, ``is_open``, ``is_triaged``,
  ``is_in_progress``, ``is_waiting``, ``is_resolved``, ``is_closed``,
  ``assignment_label``, ``is_assigned``, ``sla_due_at``, ``evaluated_at``,
  ``is_sla_due``, ``is_sla_overdue``, ``sla_state``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``resolved_at``, ``closed_at``, ``revision``, ``record_source``,
  ``labels_only``, ``email_sent``, ``notification_sent`` and
  ``external_calls``.
- Deterministic SLA evaluation at one resolved explicit/injected instant:
  active statuses are all except ``resolved`` and ``closed``. ``sla_state`` is
  ``on_track`` when active and instant < ``sla_due_at``, ``due`` when active and
  instant == ``sla_due_at``, ``overdue`` when active and instant >
  ``sla_due_at``, and ``inactive`` when resolved/closed. ``is_sla_due`` is
  active and instant >= due; ``is_sla_overdue`` is active and instant > due;
  resolved/closed always report false. Exact due instant is not overdue.
- Status lifecycle: initial ``open``; legal transitions only the
  ``LEGAL_TRANSITIONS`` graph above; ``closed`` terminal. ``update_status(
  tenant_id, ticket_id, status, *, actor=None, at=None)`` plus wrappers
  ``triage_ticket``/``start_ticket``/``wait_ticket``/``resolve_ticket``/
  ``close_ticket`` validate target/actor/time, bump revision, update updated/
  status-changed and set ``resolved_at`` when resolved and ``closed_at`` when
  closed, appending one ``status_changed`` event atomically. Illegal/same
  transitions raise ``SupportTicketStateError('Invalid support ticket status
  transition')`` 409 no mutation; missing/foreign id raises generic
  ``SupportTicketNotFoundError('Support ticket not found')`` 404.
- Assignment: ``assign_ticket(tenant_id, ticket_id, assignment_label, *,
  actor=None, at=None)`` validates bounded label/actor/time; closed tickets
  raise ``SupportTicketStateError('Closed tickets cannot be reassigned')``;
  same assignment is an idempotent no-op returning current public record with
  no revision/event churn; changes bump revision, update updated metadata and
  append one ``assigned`` event atomically.
- Append-only comments/events: ``add_comment(tenant_id, ticket_id,
  comment_label, comment_text, *, actor=None, at=None)`` validates own ticket,
  bounded secret/PII-free comment label (max 160) and bounded text (trimmed
  max 500; newlines/tabs allowed, other control chars and secret/email/phone/
  URL patterns rejected), actor/time, inserts immutable comment row and one
  ``comment_added`` event atomically; returns public comment keys ``comment_id``,
  ``tenant_id``, ``ticket_id``, ``comment_label``, ``comment_text``, ``actor``,
  ``at``, ``record_source``, ``labels_only``, ``email_sent=False``,
  ``notification_sent=False``, ``external_calls=0``. Comments/events are
  append-only (SQLite triggers reject UPDATE/DELETE). ``list_comments(
  tenant_id, ticket_id, *, limit=200, offset=0)`` returns chronological
  own-tenant comments (empty foreign/missing). ``list_events(tenant_id, *,
  ticket_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant events
  with fixed keys event_id/tenant_id/ticket_id/action/actor/at/detail
  (structural summaries only; comment_added detail carries comment_id/label,
  not raw comment text).
- Queries/rollups: ``get_ticket(tenant_id, ticket_id, *, at=None)`` returns
  public record or None foreign/missing; ``list_tickets(tenant_id, *,
  status=None, priority=None, category_label=None, assignment_label=None,
  assigned=None, sla_overdue=None, limit=200, offset=0, at=None)`` returns
  ``{'items','count','evaluated_at'}`` ordered ``created_at DESC, ticket_id
  ASC`` with validated filters/pagination; ``overdue_tickets(tenant_id, *,
  limit=200, offset=0, at=None)`` filters SLA-overdue records;
  ``rollups(tenant_id, *, at=None)`` returns deterministic tenant_id/
  evaluated_at/total/sla_due/sla_overdue/unassigned/by_status/by_priority and
  sorted by_category/by_assignee bucket lists (counts + sla_overdue; None
  assignment bucket sorted first). Strict tenant isolation permits same ids/
  labels/statuses independently; all errors fixed secret-free status/code;
  SQLite triggers protect ticket immutable identity fields/revision/closed
  rows and legal status transitions; no delete API.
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

TICKETS_TABLE = 'pilot_support_tickets'
EVENTS_TABLE = 'pilot_support_ticket_events'
COMMENTS_TABLE = 'pilot_support_ticket_comments'
TICKET_ID_PREFIX = 'tkt_'
TICKET_ID_PATTERN = r'^tkt_[0-9a-f]{24}$'
STATUSES = ('open', 'triaged', 'in_progress', 'waiting', 'resolved', 'closed')
PRIORITIES = ('low', 'normal', 'high', 'urgent')
LEGAL_TRANSITIONS = {
    'open': ('triaged', 'in_progress', 'closed'),
    'triaged': ('in_progress', 'waiting', 'closed'),
    'in_progress': ('waiting', 'resolved', 'closed'),
    'waiting': ('in_progress', 'resolved', 'closed'),
    'resolved': ('closed',),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed', 'assigned', 'comment_added')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_TICKETS_PER_TENANT = 5000
HARD_MAX_TICKETS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_SUBJECT_CHARS = 160
MAX_CATEGORY_CHARS = 160
MAX_ASSIGNMENT_CHARS = 160
MAX_COMMENT_LABEL_CHARS = 160
MAX_COMMENT_TEXT_CHARS = 500
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_TICKET_ID_RE = re.compile(TICKET_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_support_tickets (
    tenant_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    subject_label TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    category_label TEXT NOT NULL,
    category_key TEXT NOT NULL,
    priority TEXT NOT NULL
        CHECK(priority IN ('low','normal','high','urgent')),
    assignment_label TEXT,
    assignment_key TEXT,
    sla_due_at TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK(status IN ('open','triaged','in_progress','waiting','resolved','closed')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    resolved_at TEXT,
    closed_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, ticket_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_tickets_tenant_created
    ON pilot_support_tickets(tenant_id, created_at DESC, ticket_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_support_tickets_tenant_status
    ON pilot_support_tickets(tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_pilot_support_tickets_tenant_priority
    ON pilot_support_tickets(tenant_id, priority);
CREATE INDEX IF NOT EXISTS idx_pilot_support_tickets_tenant_category
    ON pilot_support_tickets(tenant_id, category_key);
CREATE INDEX IF NOT EXISTS idx_pilot_support_tickets_tenant_assignment
    ON pilot_support_tickets(tenant_id, assignment_key);
CREATE TABLE IF NOT EXISTS pilot_support_ticket_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    action TEXT NOT NULL
        CHECK(action IN ('created','status_changed','assigned','comment_added')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_ticket_events_tenant
    ON pilot_support_ticket_events(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_support_ticket_events_ticket
    ON pilot_support_ticket_events(tenant_id, ticket_id, event_id);
CREATE TABLE IF NOT EXISTS pilot_support_ticket_comments (
    comment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    comment_label TEXT NOT NULL,
    comment_text TEXT NOT NULL,
    actor TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_support_ticket_comments_tenant
    ON pilot_support_ticket_comments(tenant_id, ticket_id, comment_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_tickets_no_delete
    BEFORE DELETE ON pilot_support_tickets
    BEGIN SELECT RAISE(ABORT, 'pilot support tickets are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_tickets_immutable
    BEFORE UPDATE ON pilot_support_tickets
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.ticket_id IS NOT OLD.ticket_id
      OR NEW.subject_label IS NOT OLD.subject_label
      OR NEW.subject_key IS NOT OLD.subject_key
      OR NEW.category_label IS NOT OLD.category_label
      OR NEW.category_key IS NOT OLD.category_key
      OR NEW.priority IS NOT OLD.priority
      OR NEW.sla_due_at IS NOT OLD.sla_due_at
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_tickets_closed_immutable
    BEFORE UPDATE ON pilot_support_tickets
    WHEN OLD.status = 'closed'
    BEGIN SELECT RAISE(ABORT, 'closed pilot support tickets are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_tickets_status_transition
    BEFORE UPDATE OF status ON pilot_support_tickets
    WHEN NEW.status IS NOT OLD.status AND NOT (
        (OLD.status = 'open' AND NEW.status IN ('triaged','in_progress','closed'))
        OR (OLD.status = 'triaged' AND NEW.status IN ('in_progress','waiting','closed'))
        OR (OLD.status = 'in_progress' AND NEW.status IN ('waiting','resolved','closed'))
        OR (OLD.status = 'waiting' AND NEW.status IN ('in_progress','resolved','closed'))
        OR (OLD.status = 'resolved' AND NEW.status = 'closed')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_ticket_events_no_update
    BEFORE UPDATE ON pilot_support_ticket_events
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_ticket_events_no_delete
    BEFORE DELETE ON pilot_support_ticket_events
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_ticket_comments_no_update
    BEFORE UPDATE ON pilot_support_ticket_comments
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket comments are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_support_ticket_comments_no_delete
    BEFORE DELETE ON pilot_support_ticket_comments
    BEGIN SELECT RAISE(ABORT, 'pilot support ticket comments are append-only'); END;
"""


class SupportTicketError(ValueError):
    """Fixed, secret-free support ticket registry error base."""

    status = 400
    code = 'support_ticket_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SupportTicketValidationError(SupportTicketError):
    status = 422
    code = 'support_ticket_validation_error'


class SupportTicketSensitiveError(SupportTicketValidationError):
    code = 'support_ticket_sensitive_error'


class SupportTicketNotFoundError(SupportTicketError):
    status = 404
    code = 'support_ticket_not_found'


class SupportTicketConflictError(SupportTicketError):
    status = 409
    code = 'support_ticket_conflict'


class SupportTicketStateError(SupportTicketError):
    status = 409
    code = 'support_ticket_state_error'


class SupportTicketLimitError(SupportTicketError):
    status = 409
    code = 'support_ticket_limit_reached'


class SupportTicketStorageError(SupportTicketError):
    status = 503
    code = 'support_ticket_storage_unavailable'


def _has_control(value, *, allow_multiline=False):
    for char in value:
        code = ord(char)
        if code == 127:
            return True
        if code < 32 and not (allow_multiline and char in '\n\t'):
            return True
    return False


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(
        _SECRET_TEXT.search(value)
        or _EMAIL_RE.search(value)
        or _PHONE_RE.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise SupportTicketValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise SupportTicketSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_SUBJECT_CHARS):
    if not isinstance(value, str):
        raise SupportTicketValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise SupportTicketValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise SupportTicketValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise SupportTicketValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise SupportTicketSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise SupportTicketValidationError(label + ' is invalid')
    return cleaned, key


def _clean_comment_text(value):
    if not isinstance(value, str):
        raise SupportTicketValidationError('comment_text is required')
    if not _valid_utf8(value) or _has_control(value, allow_multiline=True):
        raise SupportTicketValidationError('comment_text is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise SupportTicketValidationError('comment_text is required')
    if len(cleaned) > MAX_COMMENT_TEXT_CHARS:
        raise SupportTicketValidationError(
            f'comment_text must be at most {MAX_COMMENT_TEXT_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise SupportTicketSensitiveError(
            'comment_text must not contain secret or personal data')
    return cleaned


def _clean_ticket_id(value):
    if (not isinstance(value, str)
            or _TICKET_ID_RE.fullmatch(value) is None):
        raise SupportTicketValidationError('ticket_id is invalid')
    return value


def _clean_priority(value):
    if not isinstance(value, str) or value not in PRIORITIES:
        raise SupportTicketValidationError(
            'priority must be one of: ' + ', '.join(PRIORITIES))
    return value


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise SupportTicketValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise SupportTicketValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_bool_filter(value, label):
    if type(value) is not bool:
        raise SupportTicketValidationError(label + ' must be a boolean')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SupportTicketValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SupportTicketValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SupportTicketValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SupportTicketValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SupportTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SupportTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise SupportTicketValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SupportTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise SupportTicketValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SupportTicketValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SupportTicketValidationError(
            label + ' must be a timezone-aware timestamp')


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SupportTicketValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SupportTicketValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotSupportTicketRegistry:
    """Private SQLite-backed tenant support ticket registry, comments, events."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_tickets_per_tenant=DEFAULT_MAX_TICKETS_PER_TENANT):
        if now is not None and not callable(now):
            raise SupportTicketValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SupportTicketValidationError('id_generator must be callable')
        if (type(max_tickets_per_tenant) is not int
                or not 1 <= max_tickets_per_tenant
                <= HARD_MAX_TICKETS_PER_TENANT):
            raise SupportTicketValidationError(
                'max_tickets_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_TICKETS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_tickets_per_tenant = max_tickets_per_tenant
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
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable') from None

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
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable')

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
            raise SupportTicketValidationError(
                'Support ticket registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Support ticket registry clock is invalid')
        except SupportTicketValidationError:
            raise SupportTicketValidationError(
                'Support ticket registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = TICKET_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(TICKET_ID_PREFIX)
                except Exception:
                    raise SupportTicketValidationError(
                        'Support ticket id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _TICKET_ID_RE.fullmatch(candidate) is None):
                    raise SupportTicketValidationError(
                        'Support ticket id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_support_tickets'
                ' WHERE tenant_id=? AND ticket_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise SupportTicketStorageError(
            'Could not allocate support ticket id')

    def _fetch_locked(self, tenant_id, ticket_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_support_tickets'
                ' WHERE tenant_id=? AND ticket_id=?',
                (tenant_id, ticket_id)).fetchone()
        except sqlite3.Error:
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        status = row['status']
        active = status not in ('resolved', 'closed')
        due = datetime.fromisoformat(row['sla_due_at'])
        if active and instant > due:
            sla_state = 'overdue'
        elif active and instant == due:
            sla_state = 'due'
        elif active:
            sla_state = 'on_track'
        else:
            sla_state = 'inactive'
        return {
            'ticket_id': row['ticket_id'],
            'tenant_id': row['tenant_id'],
            'subject_label': row['subject_label'],
            'category_label': row['category_label'],
            'priority': row['priority'],
            'status': status,
            'is_open': status == 'open',
            'is_triaged': status == 'triaged',
            'is_in_progress': status == 'in_progress',
            'is_waiting': status == 'waiting',
            'is_resolved': status == 'resolved',
            'is_closed': status == 'closed',
            'assignment_label': row['assignment_label'],
            'is_assigned': row['assignment_label'] is not None,
            'sla_due_at': row['sla_due_at'],
            'evaluated_at': _iso(instant),
            'is_sla_due': active and instant >= due,
            'is_sla_overdue': active and instant > due,
            'sla_state': sla_state,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'resolved_at': row['resolved_at'],
            'closed_at': row['closed_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'email_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'ticket_id': row['ticket_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _comment_record(row):
        return {
            'comment_id': int(row['comment_id']),
            'tenant_id': row['tenant_id'],
            'ticket_id': row['ticket_id'],
            'comment_label': row['comment_label'],
            'comment_text': row['comment_text'],
            'actor': row['actor'],
            'at': row['at'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'email_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        }

    def _append_event_locked(self, tenant_id, ticket_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_support_ticket_events('
                'tenant_id, ticket_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, ticket_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise SupportTicketStorageError(
                'Support ticket registry storage unavailable') from None

    def create_ticket(
            self, tenant_id, *, subject_label, category_label, priority,
            assignment_label=None, sla_due_at, actor=None, at=None,
            ticket_id=None, **extra):
        """Create one caller-supplied synthetic support ticket."""
        if extra:
            raise SupportTicketValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        subject_display, subject_key = _clean_label(
            subject_label, 'subject_label', MAX_SUBJECT_CHARS)
        category_display, category_key = _clean_label(
            category_label, 'category_label', MAX_CATEGORY_CHARS)
        priority = _clean_priority(priority)
        assignment_display = None
        assignment_key = None
        if assignment_label is not None:
            assignment_display, assignment_key = _clean_label(
                assignment_label, 'assignment_label', MAX_ASSIGNMENT_CHARS)
        due_moment = _coerce_instant(
            sla_due_at, 'sla_due_at must be a timezone-aware timestamp')
        due_iso = _iso(due_moment)
        actor = _clean_actor(actor)
        if ticket_id is not None:
            ticket_id = _clean_ticket_id(ticket_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_support_tickets'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_tickets_per_tenant:
                    raise SupportTicketLimitError(
                        'Support ticket limit reached for this tenant')
                if ticket_id is None:
                    tid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, ticket_id) is not None:
                        raise SupportTicketConflictError(
                            'Support ticket id already exists')
                    tid = ticket_id
                self._db.execute(
                    'INSERT INTO pilot_support_tickets('
                    'tenant_id, ticket_id, subject_label, subject_key,'
                    ' category_label, category_key, priority, assignment_label,'
                    ' assignment_key, sla_due_at, status, created_at,'
                    ' created_by, updated_at, updated_by, status_changed_at,'
                    ' resolved_at, closed_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'open',?,?,?,?,?,"
                    'NULL,NULL,1)',
                    (tenant_id, tid, subject_display, subject_key,
                     category_display, category_key, priority,
                     assignment_display, assignment_key, due_iso, stamp,
                     actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, tid, 'created', actor, stamp, {
                        'subject_label': subject_display,
                        'category_label': category_display,
                        'priority': priority,
                        'assignment_label': assignment_display,
                        'sla_due_at': due_iso,
                        'status': 'open',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'email_sent': False,
                        'notification_sent': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, tid)
                self._db.commit()
            except SupportTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            if row is None:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable')
            return self._public(row, moment)

    def get_ticket(self, tenant_id, ticket_id, *, at=None):
        """Return one own-tenant public ticket or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, ticket_id)
            return None if row is None else self._public(row, moment)

    def update_status(self, tenant_id, ticket_id, status, *, actor=None,
                      at=None):
        """Apply one legal status transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, ticket_id)
                if row is None:
                    raise SupportTicketNotFoundError(
                        'Support ticket not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise SupportTicketStateError(
                        'Invalid support ticket status transition')
                revision = int(row['revision']) + 1
                resolved_at = (
                    stamp if new_status == 'resolved'
                    else row['resolved_at'])
                closed_at = (
                    stamp if new_status == 'closed' else row['closed_at'])
                self._db.execute(
                    'UPDATE pilot_support_tickets SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' resolved_at=?, closed_at=?'
                    ' WHERE tenant_id=? AND ticket_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp, resolved_at,
                     closed_at, tenant_id, ticket_id, old_status))
                self._append_event_locked(
                    tenant_id, ticket_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, ticket_id)
                self._db.commit()
            except SupportTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            if row is None:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable')
            return self._public(row, moment)

    def triage_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'triaged', actor=actor, at=at)

    def start_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'in_progress', actor=actor, at=at)

    def wait_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'waiting', actor=actor, at=at)

    def resolve_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'resolved', actor=actor, at=at)

    def close_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'closed', actor=actor, at=at)

    def assign_ticket(self, tenant_id, ticket_id, assignment_label, *,
                      actor=None, at=None):
        """Assign or reassign a non-closed own-tenant ticket."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        display, key = _clean_label(
            assignment_label, 'assignment_label', MAX_ASSIGNMENT_CHARS)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, ticket_id)
                if row is None:
                    raise SupportTicketNotFoundError(
                        'Support ticket not found')
                if row['status'] == 'closed':
                    raise SupportTicketStateError(
                        'Closed tickets cannot be reassigned')
                if row['assignment_key'] == key:
                    self._rollback_quietly()
                    return self._public(row, moment)
                revision = int(row['revision']) + 1
                self._db.execute(
                    'UPDATE pilot_support_tickets SET assignment_label=?,'
                    ' assignment_key=?, revision=?, updated_at=?, updated_by=?'
                    ' WHERE tenant_id=? AND ticket_id=?',
                    (display, key, revision, stamp, actor, tenant_id,
                     ticket_id))
                self._append_event_locked(
                    tenant_id, ticket_id, 'assigned', actor, stamp, {
                        'from_assignment_label': row['assignment_label'],
                        'to_assignment_label': display,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, ticket_id)
                self._db.commit()
            except SupportTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            if row is None:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable')
            return self._public(row, moment)

    def add_comment(self, tenant_id, ticket_id, comment_label, comment_text,
                    *, actor=None, at=None, **extra):
        """Append one immutable comment and audit event for an own ticket."""
        if extra:
            raise SupportTicketValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        label_display, _label_key = _clean_label(
            comment_label, 'comment_label', MAX_COMMENT_LABEL_CHARS)
        text_display = _clean_comment_text(comment_text)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, ticket_id)
                if row is None:
                    raise SupportTicketNotFoundError(
                        'Support ticket not found')
                cursor = self._db.execute(
                    'INSERT INTO pilot_support_ticket_comments('
                    'tenant_id, ticket_id, comment_label, comment_text,'
                    ' actor, at) VALUES(?,?,?,?,?,?)',
                    (tenant_id, ticket_id, label_display, text_display, actor,
                     stamp))
                comment_id = int(cursor.lastrowid)
                self._append_event_locked(
                    tenant_id, ticket_id, 'comment_added', actor, stamp, {
                        'comment_id': comment_id,
                        'comment_label': label_display,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'email_sent': False,
                        'notification_sent': False,
                        'external_calls': 0,
                    })
                comment_row = self._db.execute(
                    'SELECT * FROM pilot_support_ticket_comments'
                    ' WHERE tenant_id=? AND comment_id=?',
                    (tenant_id, comment_id)).fetchone()
                self._db.commit()
            except SupportTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            if comment_row is None:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable')
            return self._comment_record(comment_row)

    def list_comments(self, tenant_id, ticket_id, *,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant ticket comments."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_support_ticket_comments'
                    ' WHERE tenant_id=? AND ticket_id=?'
                    ' ORDER BY comment_id ASC LIMIT ? OFFSET ?',
                    (tenant_id, ticket_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            return [self._comment_record(row) for row in rows]

    def list_tickets(
            self, tenant_id, *, status=None, priority=None,
            category_label=None, assignment_label=None, assigned=None,
            sla_overdue=None, limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant tickets deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if priority is not None:
            priority = _clean_priority(priority)
        category_key = None
        if category_label is not None:
            _display, category_key = _clean_label(
                category_label, 'category_label', MAX_CATEGORY_CHARS)
        assignment_key = None
        if assignment_label is not None:
            _display, assignment_key = _clean_label(
                assignment_label, 'assignment_label', MAX_ASSIGNMENT_CHARS)
        if assigned is not None:
            assigned = _clean_bool_filter(assigned, 'assigned')
        if sla_overdue is not None:
            sla_overdue = _clean_bool_filter(sla_overdue, 'sla_overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if priority is not None:
            clauses.append('priority=?')
            params.append(priority)
        if category_key is not None:
            clauses.append('category_key=?')
            params.append(category_key)
        if assignment_key is not None:
            clauses.append('assignment_key=?')
            params.append(assignment_key)
        if assigned is not None:
            clauses.append(
                'assignment_label IS NOT NULL' if assigned
                else 'assignment_label IS NULL')
        query = (
            'SELECT * FROM pilot_support_tickets WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, ticket_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if sla_overdue is not None:
                items = [item for item in items
                         if item['is_sla_overdue'] is sla_overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
            }

    def overdue_tickets(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT,
                        offset=0, at=None):
        """Return own-tenant active SLA-overdue tickets."""
        return self.list_tickets(
            tenant_id, sla_overdue=True, limit=limit, offset=offset, at=at)

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic own-tenant status/priority/category/assignee rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_support_tickets WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]

        by_status = {name: 0 for name in STATUSES}
        by_priority = {name: 0 for name in PRIORITIES}
        categories = {}
        assignees = {}
        total_due = 0
        total_overdue = 0
        unassigned = 0
        for item in items:
            by_status[item['status']] += 1
            by_priority[item['priority']] += 1
            if item['is_sla_due']:
                total_due += 1
            if item['is_sla_overdue']:
                total_overdue += 1
            if item['assignment_label'] is None:
                unassigned += 1
            cat = categories.setdefault(item['category_label'], {
                'category_label': item['category_label'],
                'total': 0, 'sla_overdue': 0})
            cat['total'] += 1
            if item['is_sla_overdue']:
                cat['sla_overdue'] += 1
            key = item['assignment_label']
            assignee = assignees.setdefault(key, {
                'assignment_label': key, 'total': 0, 'sla_overdue': 0})
            assignee['total'] += 1
            if item['is_sla_overdue']:
                assignee['sla_overdue'] += 1

        def ordered(buckets, label_name):
            return [
                dict(bucket) for bucket in sorted(
                    buckets.values(),
                    key=lambda bucket: (
                        (0, '') if bucket[label_name] is None
                        else (1, bucket[label_name].casefold(),
                              bucket[label_name])))
            ]

        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'total': len(items),
            'sla_due': total_due,
            'sla_overdue': total_overdue,
            'unassigned': unassigned,
            'by_status': by_status,
            'by_priority': by_priority,
            'by_category': sorted(
                categories.values(),
                key=lambda bucket: (bucket['category_label'].casefold(),
                                    bucket['category_label'])),
            'by_assignee': ordered(assignees, 'assignment_label'),
        }

    def list_events(self, tenant_id, *, ticket_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only ticket events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if ticket_id is not None:
            clauses.append('ticket_id=?')
            params.append(_clean_ticket_id(ticket_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_support_ticket_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SupportTicketStorageError(
                    'Support ticket registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events
    list_ticket_comments = list_comments


PilotSupportTicketStore = PilotSupportTicketRegistry
SupportTicketRegistry = PilotSupportTicketRegistry
SupportTicketStore = PilotSupportTicketRegistry

__all__ = [
    'TICKETS_TABLE',
    'EVENTS_TABLE',
    'COMMENTS_TABLE',
    'TICKET_ID_PREFIX',
    'TICKET_ID_PATTERN',
    'STATUSES',
    'PRIORITIES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'DEFAULT_MAX_TICKETS_PER_TENANT',
    'HARD_MAX_TICKETS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_SUBJECT_CHARS',
    'MAX_CATEGORY_CHARS',
    'MAX_ASSIGNMENT_CHARS',
    'MAX_COMMENT_LABEL_CHARS',
    'MAX_COMMENT_TEXT_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'SupportTicketError',
    'SupportTicketValidationError',
    'SupportTicketSensitiveError',
    'SupportTicketNotFoundError',
    'SupportTicketConflictError',
    'SupportTicketStateError',
    'SupportTicketLimitError',
    'SupportTicketStorageError',
    'PilotSupportTicketRegistry',
    'PilotSupportTicketStore',
    'SupportTicketRegistry',
    'SupportTicketStore',
]

"""Workflow chaser thread + queue/settings/role-capability service (W3+W5).

Backend-only implementation of lanes W3 (chaser thread + supplier reply) and
W5 (thin queue + workflow settings + role capability flags) from
``workflow-surface-spec-permit-approval-chaser-2026-12-24.md``. It composes
*above* the A503 supplier chaser (``pilot_supplier_chaser.py``) by opaque
``chase_id``/``case_id`` labels; it edits no other module and exposes no HTTP
surface (wiring into ``mining_server.py`` is a separate, later lane).

Safety contract (spec sections 5-6, lane W3/W5 acceptance):
- Supplier/carrier contacts never get accounts. Their access is a single
  thread-scoped reply token: the raw token is returned exactly once at
  issue/rotation, only its SHA-256 hash is stored, it expires
  (``reply_token_ttl_minutes``), can be revoked/rotated, and replies through
  it are rate-limited per thread. Invalid, expired, revoked and closed-thread
  tokens all fail with one fixed generic error.
- Draft approval gate: a chase draft cannot be queued for sending until a
  human with ``can_operate`` (or an approve capability) approves it. The only
  exception is the tenant-opt-in auto-send rule (spec section 6.8): routine
  ``eta_request``/``docket_request`` drafts from a pre-approved template to a
  pre-approved recipient may auto-queue when BOTH ``sending_enabled`` and
  ``auto_send_enabled`` are on. ``escalation`` and ``stand_down`` drafts
  always require human approval. Both switches default OFF.
- Kill switch: ``sending_enabled=False`` (the default) stops all outbound
  dispatch without losing drafts or queued deliveries; queued rows simply
  stay queued until a human re-enables sending.
- NO real sending exists in this module. The outbox is a fake provider:
  dispatch only flips rows to ``sent_fake`` with ``external_calls=0``. There
  is no network, email, SMS, webhook or provider call anywhere here.
- Timers/escalation: each active thread carries ``next_reminder_at`` and
  ``escalation_at`` derived from tenant settings. ``run_timer_sweep`` (the
  internal worker entry point; no background thread is started) fires each
  reminder/escalation once per cycle, creates a *pending-approval* draft for
  a human to approve, walks the tenant escalation roster, and is idempotent
  when re-run at the same instant. Silence never approves or sends anything.
- Role capabilities (spec section 1) are stored per tenant user:
  ``can_view``, ``can_operate``, ``can_approve_spend``,
  ``can_approve_dispatch``, ``can_approve_lodgement``, ``can_administer``.
  Viewer is read-only, enforced in this service (not just hidden UI).
  Settings, the kill switch and capability grants require
  ``can_administer``; the last administrator cannot be revoked. A tenant with
  no capability rows may ``bootstrap_admin`` exactly once.
- Tenant isolation on every table; contact PII is minimised to a label and a
  channel (no email/phone columns; ``@`` in a label is rejected); audit
  events are append-only and carry no draft body, note text or raw token.
  Synthetic data only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite
from .tenant_audit import sanitize_audit_detail

SETTINGS_TABLE = 'pilot_workflow_chaser_settings'
CAPABILITIES_TABLE = 'pilot_workflow_chaser_capabilities'
THREADS_TABLE = 'pilot_workflow_chaser_threads'
DRAFTS_TABLE = 'pilot_workflow_chaser_drafts'
OUTBOX_TABLE = 'pilot_workflow_chaser_outbox'
REPLIES_TABLE = 'pilot_workflow_chaser_replies'
EVENTS_TABLE = 'pilot_workflow_chaser_events'

CAPABILITIES = (
    'can_view', 'can_operate', 'can_approve_spend', 'can_approve_dispatch',
    'can_approve_lodgement', 'can_administer',
)
APPROVE_CAPABILITIES = (
    'can_approve_spend', 'can_approve_dispatch', 'can_approve_lodgement',
)
CHANNELS = ('email', 'sms', 'manual')
THREAD_STATUSES = (
    'awaiting_reply', 'responded', 'exception', 'escalated', 'closed',
)
TIMER_ACTIVE_STATUSES = ('awaiting_reply', 'exception', 'escalated')
TIMER_STATES = ('scheduled', 'reminder_due', 'escalation_due', 'inactive')
DRAFT_KINDS = ('eta_request', 'docket_request', 'escalation', 'stand_down')
AUTO_SEND_KINDS = ('eta_request', 'docket_request')
DRAFT_STATUSES = ('pending_approval', 'approved', 'rejected', 'queued',
                  'sent_fake')
DELIVERY_STATUSES = ('queued', 'sent_fake')
RESPONSE_STATUSES = (
    'eta_confirmed', 'eta_revised', 'docket_provided', 'delay_notified',
    'exception', 'no_response',
)
RESPONSE_REQUIRES_ETA = ('eta_confirmed', 'eta_revised')
EVENT_ACTIONS = (
    'admin_bootstrapped', 'capability_granted', 'capability_revoked',
    'settings_updated', 'thread_created', 'reply_token_rotated',
    'reply_token_revoked', 'draft_created', 'draft_approved',
    'draft_rejected', 'draft_auto_approved', 'delivery_queued',
    'delivery_dispatched_fake', 'dispatch_blocked_kill_switch',
    'reply_recorded', 'reminder_due', 'timer_escalated', 'thread_closed',
)
THREAD_ID_PATTERN = r'^thr_[0-9a-f]{24}$'
DRAFT_ID_PATTERN = r'^wdr_[0-9a-f]{24}$'
DELIVERY_ID_PATTERN = r'^dlv_[0-9a-f]{24}$'
REPLY_ID_PATTERN = r'^rpl_[0-9a-f]{24}$'
CHASE_ID_PATTERN = r'^chs_[0-9a-f]{24}$'
REPLY_TOKEN_PREFIX = 'atr_'
DEFAULT_REMINDER_MINUTES = 120
DEFAULT_ESCALATION_MINUTES = 480
DEFAULT_REPLY_TOKEN_TTL_MINUTES = 4320
DEFAULT_MAX_REPLIES_PER_HOUR = 20
DEFAULT_ESCALATION_ROSTER = ('operator', 'approver')
MAX_LABEL_CHARS = 160
MAX_BODY_CHARS = 2000
MAX_NOTE_CHARS = 500
MAX_LIST_LIMIT = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8

_OPAQUE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_IDEMPOTENCY_RE = _OPAQUE_RE
_TOKEN_RE = re.compile(r'^atr_[A-Za-z0-9_-]{32,128}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_|atr_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SETTINGS_TABLE} (
    tenant_id TEXT PRIMARY KEY,
    sending_enabled INTEGER NOT NULL DEFAULT 0 CHECK(sending_enabled IN (0,1)),
    auto_send_enabled INTEGER NOT NULL DEFAULT 0
        CHECK(auto_send_enabled IN (0,1)),
    reminder_minutes INTEGER NOT NULL,
    escalation_minutes INTEGER NOT NULL,
    reply_token_ttl_minutes INTEGER NOT NULL,
    max_replies_per_hour INTEGER NOT NULL,
    escalation_roster_json TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK(escalation_minutes > reminder_minutes)
);
CREATE TABLE IF NOT EXISTS {CAPABILITIES_TABLE} (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    capability TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, user_id, capability)
);
CREATE TABLE IF NOT EXISTS {THREADS_TABLE} (
    tenant_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    chase_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    supplier_contact_label TEXT NOT NULL,
    subject_label TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email','sms','manual')),
    status TEXT NOT NULL CHECK(status IN (
        'awaiting_reply','responded','exception','escalated','closed')),
    latest_safe_arrival_at TEXT,
    eta_at TEXT,
    next_reminder_at TEXT NOT NULL,
    escalation_at TEXT NOT NULL,
    reminder_fired_at TEXT,
    escalation_level INTEGER NOT NULL DEFAULT 0,
    escalated_to_label TEXT,
    recipient_preapproved INTEGER NOT NULL DEFAULT 0
        CHECK(recipient_preapproved IN (0,1)),
    reply_token_hash TEXT,
    reply_token_expires_at TEXT,
    reply_token_revoked_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    PRIMARY KEY(tenant_id, thread_id),
    UNIQUE(tenant_id, chase_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_workflow_chaser_token_hash
    ON {THREADS_TABLE}(reply_token_hash) WHERE reply_token_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_chaser_threads_queue
    ON {THREADS_TABLE}(tenant_id, status, escalation_at, thread_id);
CREATE TABLE IF NOT EXISTS {DRAFTS_TABLE} (
    tenant_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN (
        'eta_request','docket_request','escalation','stand_down')),
    body TEXT NOT NULL,
    template_label TEXT,
    template_preapproved INTEGER NOT NULL DEFAULT 0
        CHECK(template_preapproved IN (0,1)),
    status TEXT NOT NULL CHECK(status IN (
        'pending_approval','approved','rejected','queued','sent_fake')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    reviewed_by TEXT,
    reviewed_at TEXT,
    PRIMARY KEY(tenant_id, draft_id),
    FOREIGN KEY(tenant_id, thread_id)
        REFERENCES {THREADS_TABLE}(tenant_id, thread_id)
);
CREATE TABLE IF NOT EXISTS {OUTBOX_TABLE} (
    tenant_id TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    recipient_label TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','sent_fake')),
    provider TEXT NOT NULL DEFAULT 'fake' CHECK(provider = 'fake'),
    idempotency_key TEXT NOT NULL,
    queued_at TEXT NOT NULL,
    dispatched_at TEXT,
    PRIMARY KEY(tenant_id, delivery_id),
    UNIQUE(tenant_id, draft_id),
    UNIQUE(tenant_id, idempotency_key),
    FOREIGN KEY(tenant_id, thread_id)
        REFERENCES {THREADS_TABLE}(tenant_id, thread_id)
);
CREATE TABLE IF NOT EXISTS {REPLIES_TABLE} (
    tenant_id TEXT NOT NULL,
    reply_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('supplier_link','operator_manual')),
    response_status TEXT NOT NULL,
    eta_at TEXT,
    note TEXT,
    actor_label TEXT NOT NULL,
    at TEXT NOT NULL,
    idempotency_key TEXT,
    PRIMARY KEY(tenant_id, reply_id),
    FOREIGN KEY(tenant_id, thread_id)
        REFERENCES {THREADS_TABLE}(tenant_id, thread_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_workflow_chaser_reply_key
    ON {REPLIES_TABLE}(tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    thread_id TEXT,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_chaser_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_replies_no_update
    BEFORE UPDATE ON {REPLIES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser replies are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_replies_no_delete
    BEFORE DELETE ON {REPLIES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser replies are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_threads_no_delete
    BEFORE DELETE ON {THREADS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser threads are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_drafts_no_delete
    BEFORE DELETE ON {DRAFTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser drafts are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_chaser_outbox_no_delete
    BEFORE DELETE ON {OUTBOX_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow chaser outbox rows are retained'); END;
"""


class WorkflowChaserError(ValueError):
    status = 400
    code = 'workflow_chaser_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class WorkflowChaserValidationError(WorkflowChaserError):
    status = 422
    code = 'workflow_chaser_validation_error'


class WorkflowChaserSecretError(WorkflowChaserValidationError):
    code = 'workflow_chaser_secret_error'


class WorkflowChaserNotFoundError(WorkflowChaserError):
    status = 404
    code = 'workflow_chaser_not_found'


class WorkflowChaserConflictError(WorkflowChaserError):
    status = 409
    code = 'workflow_chaser_conflict'


class WorkflowChaserStateError(WorkflowChaserError):
    status = 409
    code = 'workflow_chaser_state_error'


class WorkflowChaserPermissionError(WorkflowChaserError):
    status = 403
    code = 'workflow_chaser_forbidden'


class WorkflowChaserTokenError(WorkflowChaserError):
    status = 410
    code = 'reply_link_invalid_or_expired'


class WorkflowChaserRateLimitError(WorkflowChaserError):
    status = 429
    code = 'reply_rate_limited'


class WorkflowChaserStorageError(WorkflowChaserError):
    status = 503
    code = 'workflow_chaser_storage_unavailable'


def _has_control(value):
    return any(ord(c) < 32 or ord(c) == 127 for c in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > 200 or tenant_id != tenant_id.strip()
            or any(ord(c) < 32 or ord(c) == 127 or c.isspace()
                   for c in tenant_id)):
        raise WorkflowChaserValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise WorkflowChaserSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_opaque(value, label):
    if (not isinstance(value, str) or _OPAQUE_RE.fullmatch(value) is None
            or _has_control(value)):
        raise WorkflowChaserValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise WorkflowChaserSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_id(value, pattern, label):
    if (not isinstance(value, str) or len(value) > 64
            or re.fullmatch(pattern, value) is None):
        raise WorkflowChaserValidationError(label + ' is invalid')
    return value


def _clean_text(value, label, max_chars, *, allow_newlines=False,
                forbid_at=False):
    if not isinstance(value, str):
        raise WorkflowChaserValidationError(label + ' is invalid')
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise WorkflowChaserValidationError(label + ' is invalid') from None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_chars:
        raise WorkflowChaserValidationError(label + ' is invalid')
    if forbid_at and '@' in cleaned:
        raise WorkflowChaserValidationError(
            label + ' must be a label, not an address')
    for char in cleaned:
        code = ord(char)
        if code == 127 or code < 32:
            if allow_newlines and char in '\n\t':
                continue
            raise WorkflowChaserValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise WorkflowChaserSecretError(
            label + ' must not contain secret-like values')
    return cleaned


def _clean_choice(value, choices, label):
    if not isinstance(value, str) or value not in choices:
        raise WorkflowChaserValidationError(
            label + ' must be one of: ' + ', '.join(choices))
    return value


def _clean_bool(value, label):
    if type(value) is not bool:
        raise WorkflowChaserValidationError(label + ' must be a boolean')
    return value


def _clean_int_range(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise WorkflowChaserValidationError(
            f'{label} must be an integer from {low} to {high}')
    return value


def _clean_limit_offset(limit, offset):
    _clean_int_range(limit, 'limit', 1, MAX_LIST_LIMIT)
    _clean_int_range(offset, 'offset', 0, MAX_LIST_OFFSET)
    return limit, offset


def _parse_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value and len(value) <= 80:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise WorkflowChaserValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(float(value)):
            raise WorkflowChaserValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(float(value), timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise WorkflowChaserValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise WorkflowChaserValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WorkflowChaserValidationError(
            label + ' must be a timezone-aware timestamp')
    return parsed.astimezone(timezone.utc)


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _token_hash(raw_token):
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


class PilotWorkflowChaserService:
    """Tenant-scoped W3 chaser threads + W5 queue/settings/capabilities."""

    def __init__(self, path, *, now=None, id_generator=None,
                 token_generator=None):
        for name, fn in (('now', now), ('id_generator', id_generator),
                         ('token_generator', token_generator)):
            if fn is not None and not callable(fn):
                raise WorkflowChaserValidationError(name + ' must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self._token_generator = token_generator
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise WorkflowChaserValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                if not str(path) or self.path.is_symlink() \
                        or self.path.is_dir():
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
            raise WorkflowChaserStorageError(
                'Workflow chaser storage unavailable') from None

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

    # -- internals ---------------------------------------------------------
    def _require_open(self):
        if self._closed or self._db is None:
            raise WorkflowChaserStorageError(
                'Workflow chaser storage unavailable')

    def _instant(self, at):
        if at is not None:
            return _parse_instant(at, 'at')
        try:
            return _parse_instant(self._now(), 'at')
        except WorkflowChaserValidationError:
            raise WorkflowChaserStorageError(
                'Workflow chaser clock unavailable') from None

    def _new_id(self, prefix):
        for _ in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is not None:
                candidate = self._id_generator(prefix)
            else:
                candidate = prefix + secrets.token_hex(12)
            if isinstance(candidate, str) and re.fullmatch(
                    re.escape(prefix) + r'[0-9a-f]{24}', candidate):
                return candidate
        raise WorkflowChaserStorageError('Workflow chaser id unavailable')

    def _new_token(self):
        if self._token_generator is not None:
            candidate = self._token_generator()
            if isinstance(candidate, str) and _TOKEN_RE.fullmatch(candidate):
                return candidate
            raise WorkflowChaserStorageError(
                'Workflow chaser token unavailable')
        return REPLY_TOKEN_PREFIX + secrets.token_urlsafe(32)

    def _event(self, tenant_id, thread_id, action, actor, at, detail=None):
        safe = sanitize_audit_detail(detail or {})
        cursor = self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            ' (tenant_id, thread_id, action, actor, at, detail)'
            ' VALUES (?,?,?,?,?,?)',
            (tenant_id, thread_id, action, actor, _iso(at),
             json.dumps(safe, sort_keys=True, separators=(',', ':'))))
        return {'event_id': cursor.lastrowid, 'tenant_id': tenant_id,
                'thread_id': thread_id, 'action': action, 'actor': actor,
                'at': _iso(at), 'detail': safe}

    def _settings_row(self, tenant_id, at):
        row = self._db.execute(
            f'SELECT * FROM {SETTINGS_TABLE} WHERE tenant_id=?',
            (tenant_id,)).fetchone()
        if row is None:
            self._db.execute(
                f'INSERT INTO {SETTINGS_TABLE} (tenant_id, sending_enabled,'
                ' auto_send_enabled, reminder_minutes, escalation_minutes,'
                ' reply_token_ttl_minutes, max_replies_per_hour,'
                ' escalation_roster_json, revision, updated_by, updated_at)'
                ' VALUES (?,0,0,?,?,?,?,?,1,?,?)',
                (tenant_id, DEFAULT_REMINDER_MINUTES,
                 DEFAULT_ESCALATION_MINUTES,
                 DEFAULT_REPLY_TOKEN_TTL_MINUTES,
                 DEFAULT_MAX_REPLIES_PER_HOUR,
                 json.dumps(list(DEFAULT_ESCALATION_ROSTER)),
                 'system', _iso(at)))
            row = self._db.execute(
                f'SELECT * FROM {SETTINGS_TABLE} WHERE tenant_id=?',
                (tenant_id,)).fetchone()
        return row

    @staticmethod
    def _public_settings(row):
        return {
            'tenant_id': row['tenant_id'],
            'sending_enabled': bool(row['sending_enabled']),
            'auto_send_enabled': bool(row['auto_send_enabled']),
            'reminder_minutes': row['reminder_minutes'],
            'escalation_minutes': row['escalation_minutes'],
            'reply_token_ttl_minutes': row['reply_token_ttl_minutes'],
            'max_replies_per_hour': row['max_replies_per_hour'],
            'escalation_roster': json.loads(row['escalation_roster_json']),
            'revision': row['revision'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'provider': 'fake',
            'external_calls': 0,
        }

    def _capabilities_of(self, tenant_id, user_id):
        rows = self._db.execute(
            f'SELECT capability FROM {CAPABILITIES_TABLE}'
            ' WHERE tenant_id=? AND user_id=?', (tenant_id, user_id)).fetchall()
        granted = {row['capability'] for row in rows}
        effective = set(granted)
        if 'can_administer' in granted:
            effective.update(CAPABILITIES)
        if granted & {'can_operate', *APPROVE_CAPABILITIES}:
            effective.add('can_view')
        return granted, effective

    def _require(self, tenant_id, actor, *capabilities):
        actor = _clean_opaque(actor, 'actor')
        _, effective = self._capabilities_of(tenant_id, actor)
        if not effective.intersection(capabilities):
            raise WorkflowChaserPermissionError(
                'actor does not hold a required capability')
        return actor

    def _thread_row(self, tenant_id, thread_id):
        return self._db.execute(
            f'SELECT * FROM {THREADS_TABLE}'
            ' WHERE tenant_id=? AND thread_id=?',
            (tenant_id, thread_id)).fetchone()

    def _require_thread(self, tenant_id, thread_id):
        thread_id = _clean_id(thread_id, THREAD_ID_PATTERN, 'thread_id')
        row = self._thread_row(tenant_id, thread_id)
        if row is None:
            raise WorkflowChaserNotFoundError('chase thread not found')
        return row

    @staticmethod
    def _timer_state(row, at):
        if row['status'] not in TIMER_ACTIVE_STATUSES:
            return 'inactive'
        if at >= _parse_instant(row['escalation_at'], 'escalation_at'):
            return 'escalation_due'
        if at >= _parse_instant(row['next_reminder_at'], 'next_reminder_at'):
            return 'reminder_due'
        return 'scheduled'

    def _public_thread(self, row, at):
        pending = self._db.execute(
            f'SELECT COUNT(*) AS n FROM {DRAFTS_TABLE}'
            " WHERE tenant_id=? AND thread_id=? AND status='pending_approval'",
            (row['tenant_id'], row['thread_id'])).fetchone()['n']
        return {
            'tenant_id': row['tenant_id'],
            'thread_id': row['thread_id'],
            'chase_id': row['chase_id'],
            'case_id': row['case_id'],
            'supplier_contact_label': row['supplier_contact_label'],
            'subject_label': row['subject_label'],
            'channel': row['channel'],
            'status': row['status'],
            'latest_safe_arrival_at': row['latest_safe_arrival_at'],
            'eta_at': row['eta_at'],
            'next_reminder_at': row['next_reminder_at'],
            'escalation_at': row['escalation_at'],
            'timer_state': self._timer_state(row, at),
            'escalation_level': row['escalation_level'],
            'escalated_to_label': row['escalated_to_label'],
            'recipient_preapproved': bool(row['recipient_preapproved']),
            'reply_token_expires_at': row['reply_token_expires_at'],
            'reply_token_revoked': row['reply_token_revoked_at'] is not None,
            'pending_draft_count': pending,
            'revision': row['revision'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'closed_at': row['closed_at'],
        }

    @staticmethod
    def _public_draft(row):
        return {
            'tenant_id': row['tenant_id'], 'draft_id': row['draft_id'],
            'thread_id': row['thread_id'], 'kind': row['kind'],
            'body': row['body'], 'template_label': row['template_label'],
            'template_preapproved': bool(row['template_preapproved']),
            'status': row['status'], 'created_by': row['created_by'],
            'created_at': row['created_at'],
            'reviewed_by': row['reviewed_by'],
            'reviewed_at': row['reviewed_at'], 'sent': False,
            'external_calls': 0,
        }

    @staticmethod
    def _public_delivery(row):
        return {
            'tenant_id': row['tenant_id'], 'delivery_id': row['delivery_id'],
            'thread_id': row['thread_id'], 'draft_id': row['draft_id'],
            'channel': row['channel'],
            'recipient_label': row['recipient_label'],
            'status': row['status'], 'provider': 'fake',
            'idempotency_key': row['idempotency_key'],
            'queued_at': row['queued_at'],
            'dispatched_at': row['dispatched_at'], 'external_calls': 0,
        }

    @staticmethod
    def _public_reply(row):
        return {
            'tenant_id': row['tenant_id'], 'reply_id': row['reply_id'],
            'thread_id': row['thread_id'], 'source': row['source'],
            'response_status': row['response_status'],
            'eta_at': row['eta_at'], 'note': row['note'],
            'actor_label': row['actor_label'], 'at': row['at'],
        }

    def _transact(self, work):
        self._require_open()
        with self._lock:
            try:
                result = work()
                self._db.commit()
                return result
            except WorkflowChaserError:
                self._db.rollback()
                raise
            except sqlite3.IntegrityError:
                self._db.rollback()
                raise WorkflowChaserConflictError(
                    'workflow chaser record conflicts with existing state'
                ) from None
            except sqlite3.Error:
                self._db.rollback()
                raise WorkflowChaserStorageError(
                    'Workflow chaser storage unavailable') from None

    # -- W5: capabilities --------------------------------------------------
    def bootstrap_admin(self, tenant_id, user_id, *, at=None):
        """Grant all capabilities to the first user of an empty tenant."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_opaque(user_id, 'user_id')
        instant = self._instant(at)

        def work():
            existing = self._db.execute(
                f'SELECT COUNT(*) AS n FROM {CAPABILITIES_TABLE}'
                ' WHERE tenant_id=?', (tenant_id,)).fetchone()['n']
            if existing:
                raise WorkflowChaserStateError(
                    'tenant capabilities are already bootstrapped')
            for capability in CAPABILITIES:
                self._db.execute(
                    f'INSERT INTO {CAPABILITIES_TABLE}'
                    ' (tenant_id, user_id, capability, granted_by, granted_at)'
                    ' VALUES (?,?,?,?,?)',
                    (tenant_id, user_id, capability, user_id, _iso(instant)))
            event = self._event(tenant_id, None, 'admin_bootstrapped',
                                user_id, instant, {'user_id': user_id})
            return {'tenant_id': tenant_id, 'user_id': user_id,
                    'capabilities': list(CAPABILITIES), 'event': event}
        return self._transact(work)

    def grant_capability(self, tenant_id, actor, user_id, capability, *,
                         at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_opaque(user_id, 'user_id')
        capability = _clean_choice(capability, CAPABILITIES, 'capability')
        instant = self._instant(at)

        def work():
            admin = self._require(tenant_id, actor, 'can_administer')
            cursor = self._db.execute(
                f'INSERT OR IGNORE INTO {CAPABILITIES_TABLE}'
                ' (tenant_id, user_id, capability, granted_by, granted_at)'
                ' VALUES (?,?,?,?,?)',
                (tenant_id, user_id, capability, admin, _iso(instant)))
            changed = cursor.rowcount == 1
            event = self._event(
                tenant_id, None, 'capability_granted', admin, instant,
                {'user_id': user_id, 'capability': capability}) \
                if changed else None
            return {'tenant_id': tenant_id, 'user_id': user_id,
                    'capability': capability, 'changed': changed,
                    'event': event}
        return self._transact(work)

    def revoke_capability(self, tenant_id, actor, user_id, capability, *,
                          at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_opaque(user_id, 'user_id')
        capability = _clean_choice(capability, CAPABILITIES, 'capability')
        instant = self._instant(at)

        def work():
            admin = self._require(tenant_id, actor, 'can_administer')
            if capability == 'can_administer':
                admins = self._db.execute(
                    f'SELECT COUNT(DISTINCT user_id) AS n'
                    f' FROM {CAPABILITIES_TABLE}'
                    " WHERE tenant_id=? AND capability='can_administer'",
                    (tenant_id,)).fetchone()['n']
                held = self._db.execute(
                    f'SELECT COUNT(*) AS n FROM {CAPABILITIES_TABLE}'
                    " WHERE tenant_id=? AND user_id=?"
                    " AND capability='can_administer'",
                    (tenant_id, user_id)).fetchone()['n']
                if held and admins <= 1:
                    raise WorkflowChaserStateError(
                        'the last administrator cannot be revoked')
            cursor = self._db.execute(
                f'DELETE FROM {CAPABILITIES_TABLE}'
                ' WHERE tenant_id=? AND user_id=? AND capability=?',
                (tenant_id, user_id, capability))
            changed = cursor.rowcount == 1
            event = self._event(
                tenant_id, None, 'capability_revoked', admin, instant,
                {'user_id': user_id, 'capability': capability}) \
                if changed else None
            return {'tenant_id': tenant_id, 'user_id': user_id,
                    'capability': capability, 'changed': changed,
                    'event': event}
        return self._transact(work)

    def capabilities_for(self, tenant_id, actor, user_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        target = _clean_opaque(user_id if user_id is not None else actor,
                               'user_id')
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            if target != actor:
                self._require(tenant_id, actor, 'can_administer')
            granted, effective = self._capabilities_of(tenant_id, target)
            return {'tenant_id': tenant_id, 'user_id': target,
                    'granted': sorted(granted),
                    'effective': sorted(effective)}

    def list_capabilities(self, tenant_id, actor):
        tenant_id = _clean_tenant_id(tenant_id)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_administer')
            rows = self._db.execute(
                f'SELECT user_id, capability FROM {CAPABILITIES_TABLE}'
                ' WHERE tenant_id=? ORDER BY user_id, capability',
                (tenant_id,)).fetchall()
            users = {}
            for row in rows:
                users.setdefault(row['user_id'], []).append(row['capability'])
            return {'tenant_id': tenant_id,
                    'users': [{'user_id': u, 'capabilities': caps}
                              for u, caps in sorted(users.items())]}

    # -- W5: settings + kill switch ----------------------------------------
    def get_settings(self, tenant_id, actor, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            self._require(tenant_id, actor, 'can_view')
            return self._public_settings(
                self._settings_row(tenant_id, instant))
        return self._transact(work)

    def update_settings(self, tenant_id, actor, *, at=None, **changes):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        allowed = {'sending_enabled', 'auto_send_enabled', 'reminder_minutes',
                   'escalation_minutes', 'reply_token_ttl_minutes',
                   'max_replies_per_hour', 'escalation_roster'}
        unknown = set(changes) - allowed
        if unknown or not changes:
            raise WorkflowChaserValidationError(
                'settings changes are invalid')
        cleaned = {}
        for key, value in changes.items():
            if key in ('sending_enabled', 'auto_send_enabled'):
                cleaned[key] = _clean_bool(value, key)
            elif key in ('reminder_minutes', 'escalation_minutes'):
                cleaned[key] = _clean_int_range(value, key, 1, 10080)
            elif key == 'reply_token_ttl_minutes':
                cleaned[key] = _clean_int_range(value, key, 5, 43200)
            elif key == 'max_replies_per_hour':
                cleaned[key] = _clean_int_range(value, key, 1, 1000)
            elif key == 'escalation_roster':
                if not isinstance(value, (list, tuple)) \
                        or not 1 <= len(value) <= 8:
                    raise WorkflowChaserValidationError(
                        'escalation_roster is invalid')
                cleaned[key] = [
                    _clean_text(item, 'escalation_roster entry',
                                MAX_LABEL_CHARS, forbid_at=True)
                    for item in value]

        def work():
            admin = self._require(tenant_id, actor, 'can_administer')
            row = self._settings_row(tenant_id, instant)
            merged = self._public_settings(row)
            merged.update(cleaned)
            if merged['escalation_minutes'] <= merged['reminder_minutes']:
                raise WorkflowChaserValidationError(
                    'escalation_minutes must exceed reminder_minutes')
            self._db.execute(
                f'UPDATE {SETTINGS_TABLE} SET sending_enabled=?,'
                ' auto_send_enabled=?, reminder_minutes=?,'
                ' escalation_minutes=?, reply_token_ttl_minutes=?,'
                ' max_replies_per_hour=?, escalation_roster_json=?,'
                ' revision=revision+1, updated_by=?, updated_at=?'
                ' WHERE tenant_id=?',
                (int(merged['sending_enabled']),
                 int(merged['auto_send_enabled']),
                 merged['reminder_minutes'], merged['escalation_minutes'],
                 merged['reply_token_ttl_minutes'],
                 merged['max_replies_per_hour'],
                 json.dumps(merged['escalation_roster']),
                 admin, _iso(instant), tenant_id))
            event = self._event(tenant_id, None, 'settings_updated', admin,
                                instant, {'changed': sorted(cleaned)})
            settings = self._public_settings(
                self._settings_row(tenant_id, instant))
            return {'settings': settings, 'event': event}
        return self._transact(work)

    def set_sending_enabled(self, tenant_id, actor, enabled, *, at=None):
        """Kill switch: False stops all outbound dispatch, drafts preserved."""
        return self.update_settings(tenant_id, actor, at=at,
                                    sending_enabled=enabled)

    # -- W3: thread link + reply token --------------------------------------
    def create_thread(self, tenant_id, actor, *, chase_id, case_id,
                      supplier_contact_label, subject_label, channel='email',
                      latest_safe_arrival_at=None,
                      recipient_preapproved=False, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        chase_id = _clean_id(chase_id, CHASE_ID_PATTERN, 'chase_id')
        case_id = _clean_opaque(case_id, 'case_id')
        contact = _clean_text(supplier_contact_label,
                              'supplier_contact_label', MAX_LABEL_CHARS,
                              forbid_at=True)
        subject = _clean_text(subject_label, 'subject_label',
                              MAX_LABEL_CHARS, forbid_at=True)
        channel = _clean_choice(channel, CHANNELS, 'channel')
        recipient_preapproved = _clean_bool(recipient_preapproved,
                                            'recipient_preapproved')
        latest_safe = None if latest_safe_arrival_at is None else _iso(
            _parse_instant(latest_safe_arrival_at, 'latest_safe_arrival_at'))
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            settings = self._settings_row(tenant_id, instant)
            thread_id = self._new_id('thr_')
            raw_token = self._new_token()
            expires = instant + timedelta(
                minutes=settings['reply_token_ttl_minutes'])
            try:
                self._db.execute(
                    f'INSERT INTO {THREADS_TABLE} (tenant_id, thread_id,'
                    ' chase_id, case_id, supplier_contact_label,'
                    ' subject_label, channel, status,'
                    ' latest_safe_arrival_at, eta_at, next_reminder_at,'
                    ' escalation_at, reminder_fired_at, escalation_level,'
                    ' escalated_to_label, recipient_preapproved,'
                    ' reply_token_hash, reply_token_expires_at,'
                    ' reply_token_revoked_at, revision, created_by,'
                    ' created_at, updated_by, updated_at, closed_at)'
                    " VALUES (?,?,?,?,?,?,?,'awaiting_reply',?,NULL,?,?,NULL,"
                    '0,NULL,?,?,?,NULL,1,?,?,?,?,NULL)',
                    (tenant_id, thread_id, chase_id, case_id, contact,
                     subject, channel, latest_safe,
                     _iso(instant + timedelta(
                         minutes=settings['reminder_minutes'])),
                     _iso(instant + timedelta(
                         minutes=settings['escalation_minutes'])),
                     int(recipient_preapproved), _token_hash(raw_token),
                     _iso(expires), operator, _iso(instant), operator,
                     _iso(instant)))
            except sqlite3.IntegrityError:
                raise WorkflowChaserConflictError(
                    'a thread already exists for this chase') from None
            event = self._event(tenant_id, thread_id, 'thread_created',
                                operator, instant,
                                {'chase_id': chase_id, 'case_id': case_id,
                                 'channel': channel})
            row = self._thread_row(tenant_id, thread_id)
            return {'thread': self._public_thread(row, instant),
                    'reply_token': raw_token,
                    'reply_token_expires_at': _iso(expires),
                    'event': event}
        return self._transact(work)

    def get_thread(self, tenant_id, actor, thread_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            row = self._thread_row(
                tenant_id,
                _clean_id(thread_id, THREAD_ID_PATTERN, 'thread_id'))
            return None if row is None else self._public_thread(row, instant)

    def rotate_reply_token(self, tenant_id, actor, thread_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            row = self._require_thread(tenant_id, thread_id)
            if row['status'] == 'closed':
                raise WorkflowChaserStateError('chase thread is closed')
            settings = self._settings_row(tenant_id, instant)
            raw_token = self._new_token()
            expires = instant + timedelta(
                minutes=settings['reply_token_ttl_minutes'])
            self._db.execute(
                f'UPDATE {THREADS_TABLE} SET reply_token_hash=?,'
                ' reply_token_expires_at=?, reply_token_revoked_at=NULL,'
                ' revision=revision+1, updated_by=?, updated_at=?'
                ' WHERE tenant_id=? AND thread_id=?',
                (_token_hash(raw_token), _iso(expires), operator,
                 _iso(instant), tenant_id, row['thread_id']))
            event = self._event(tenant_id, row['thread_id'],
                                'reply_token_rotated', operator, instant)
            return {'thread': self._public_thread(
                        self._thread_row(tenant_id, row['thread_id']),
                        instant),
                    'reply_token': raw_token,
                    'reply_token_expires_at': _iso(expires), 'event': event}
        return self._transact(work)

    def revoke_reply_token(self, tenant_id, actor, thread_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            row = self._require_thread(tenant_id, thread_id)
            if row['reply_token_revoked_at'] is not None:
                return {'thread': self._public_thread(row, instant),
                        'changed': False, 'event': None}
            self._db.execute(
                f'UPDATE {THREADS_TABLE} SET reply_token_revoked_at=?,'
                ' revision=revision+1, updated_by=?, updated_at=?'
                ' WHERE tenant_id=? AND thread_id=?',
                (_iso(instant), operator, _iso(instant), tenant_id,
                 row['thread_id']))
            event = self._event(tenant_id, row['thread_id'],
                                'reply_token_revoked', operator, instant)
            return {'thread': self._public_thread(
                        self._thread_row(tenant_id, row['thread_id']),
                        instant),
                    'changed': True, 'event': event}
        return self._transact(work)

    def _thread_for_token(self, raw_token, instant):
        if not isinstance(raw_token, str) \
                or _TOKEN_RE.fullmatch(raw_token) is None:
            raise WorkflowChaserTokenError(
                'reply link is invalid or expired')
        digest = _token_hash(raw_token)
        row = self._db.execute(
            f'SELECT * FROM {THREADS_TABLE} WHERE reply_token_hash=?',
            (digest,)).fetchone()
        if row is None or row['reply_token_hash'] is None \
                or not hmac.compare_digest(row['reply_token_hash'], digest) \
                or row['reply_token_revoked_at'] is not None \
                or row['status'] == 'closed' \
                or row['reply_token_expires_at'] is None \
                or instant >= _parse_instant(row['reply_token_expires_at'],
                                             'reply_token_expires_at'):
            raise WorkflowChaserTokenError(
                'reply link is invalid or expired')
        return row

    def get_reply_context(self, raw_token, *, at=None):
        """Minimal supplier-side view: own thread only, nothing else."""
        instant = self._instant(at)
        self._require_open()
        with self._lock:
            row = self._thread_for_token(raw_token, instant)
            return {
                'supplier_contact_label': row['supplier_contact_label'],
                'subject_label': row['subject_label'],
                'status': row['status'],
                'eta_at': row['eta_at'],
                'latest_safe_arrival_at': row['latest_safe_arrival_at'],
                'reply_token_expires_at': row['reply_token_expires_at'],
            }

    def _record_reply(self, row, *, source, response_status, eta_at, note,
                      actor_label, instant, idempotency_key):
        tenant_id, thread_id = row['tenant_id'], row['thread_id']
        if idempotency_key is not None:
            existing = self._db.execute(
                f'SELECT * FROM {REPLIES_TABLE}'
                ' WHERE tenant_id=? AND idempotency_key=?',
                (tenant_id, idempotency_key)).fetchone()
            if existing is not None:
                if existing['thread_id'] != thread_id \
                        or existing['response_status'] != response_status \
                        or existing['eta_at'] != eta_at \
                        or existing['note'] != note \
                        or existing['source'] != source:
                    raise WorkflowChaserConflictError(
                        'idempotency_key was already used differently')
                return {'thread': self._public_thread(row, instant),
                        'reply': self._public_reply(existing),
                        'eta_breach': False, 'changed': False, 'event': None}
        settings = self._settings_row(tenant_id, instant)
        if source == 'supplier_link':
            since = _iso(instant - timedelta(hours=1))
            recent = self._db.execute(
                f'SELECT COUNT(*) AS n FROM {REPLIES_TABLE}'
                " WHERE tenant_id=? AND thread_id=?"
                " AND source='supplier_link' AND at>?",
                (tenant_id, thread_id, since)).fetchone()['n']
            if recent >= settings['max_replies_per_hour']:
                raise WorkflowChaserRateLimitError(
                    'reply rate limit reached for this thread')
        eta_breach = bool(
            eta_at and row['latest_safe_arrival_at']
            and _parse_instant(eta_at, 'eta_at')
            > _parse_instant(row['latest_safe_arrival_at'],
                             'latest_safe_arrival_at'))
        if response_status in ('exception', 'delay_notified') or eta_breach:
            status = 'exception'
        elif response_status == 'no_response':
            status = row['status'] if row['status'] != 'closed' \
                else 'awaiting_reply'
        else:
            status = 'responded'
        reply_id = self._new_id('rpl_')
        self._db.execute(
            f'INSERT INTO {REPLIES_TABLE} (tenant_id, reply_id, thread_id,'
            ' source, response_status, eta_at, note, actor_label, at,'
            ' idempotency_key) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (tenant_id, reply_id, thread_id, source, response_status, eta_at,
             note, actor_label, _iso(instant), idempotency_key))
        self._db.execute(
            f'UPDATE {THREADS_TABLE} SET status=?,'
            ' eta_at=COALESCE(?, eta_at), next_reminder_at=?,'
            ' escalation_at=?, reminder_fired_at=NULL,'
            ' escalation_level=CASE WHEN ? THEN 0 ELSE escalation_level END,'
            ' revision=revision+1, updated_by=?, updated_at=?'
            ' WHERE tenant_id=? AND thread_id=?',
            (status, eta_at,
             _iso(instant + timedelta(
                 minutes=settings['reminder_minutes'])),
             _iso(instant + timedelta(
                 minutes=settings['escalation_minutes'])),
             1 if status == 'responded' else 0,
             actor_label, _iso(instant), tenant_id, thread_id))
        event = self._event(
            tenant_id, thread_id, 'reply_recorded', actor_label, instant,
            {'source': source, 'response_status': response_status,
             'eta_breach': eta_breach})
        reply = self._db.execute(
            f'SELECT * FROM {REPLIES_TABLE}'
            ' WHERE tenant_id=? AND reply_id=?',
            (tenant_id, reply_id)).fetchone()
        return {'thread': self._public_thread(
                    self._thread_row(tenant_id, thread_id), instant),
                'reply': self._public_reply(reply),
                'eta_breach': eta_breach, 'changed': True, 'event': event}

    @staticmethod
    def _clean_reply_fields(response_status, eta_at, note, idempotency_key):
        response_status = _clean_choice(response_status, RESPONSE_STATUSES,
                                        'response_status')
        eta_iso = None
        if eta_at is not None:
            eta_iso = _iso(_parse_instant(eta_at, 'eta_at'))
        elif response_status in RESPONSE_REQUIRES_ETA:
            raise WorkflowChaserValidationError(
                'eta_at is required for this response_status')
        note = None if note is None else _clean_text(
            note, 'note', MAX_NOTE_CHARS, allow_newlines=True)
        key = None if idempotency_key is None else _clean_opaque(
            idempotency_key, 'idempotency_key')
        return response_status, eta_iso, note, key

    def submit_reply(self, raw_token, *, response_status, eta_at=None,
                     note=None, idempotency_key=None, at=None):
        """Supplier reply via signed link; token scopes to one thread."""
        fields = self._clean_reply_fields(response_status, eta_at, note,
                                          idempotency_key)
        instant = self._instant(at)

        def work():
            row = self._thread_for_token(raw_token, instant)
            return self._record_reply(
                row, source='supplier_link', response_status=fields[0],
                eta_at=fields[1], note=fields[2],
                actor_label=row['supplier_contact_label'], instant=instant,
                idempotency_key=fields[3])
        return self._transact(work)

    def record_manual_reply(self, tenant_id, actor, thread_id, *,
                            response_status, eta_at=None, note=None,
                            idempotency_key=None, at=None):
        """Operator records a phone-call outcome into the thread."""
        tenant_id = _clean_tenant_id(tenant_id)
        fields = self._clean_reply_fields(response_status, eta_at, note,
                                          idempotency_key)
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            row = self._require_thread(tenant_id, thread_id)
            if row['status'] == 'closed':
                raise WorkflowChaserStateError('chase thread is closed')
            return self._record_reply(
                row, source='operator_manual', response_status=fields[0],
                eta_at=fields[1], note=fields[2], actor_label=operator,
                instant=instant, idempotency_key=fields[3])
        return self._transact(work)

    def list_replies(self, tenant_id, actor, thread_id, *, limit=DEFAULT_LIST_LIMIT,
                     offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        _clean_limit_offset(limit, offset)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            row = self._require_thread(tenant_id, thread_id)
            rows = self._db.execute(
                f'SELECT * FROM {REPLIES_TABLE}'
                ' WHERE tenant_id=? AND thread_id=? ORDER BY at, reply_id'
                ' LIMIT ? OFFSET ?',
                (tenant_id, row['thread_id'], limit, offset)).fetchall()
            return {'tenant_id': tenant_id, 'thread_id': row['thread_id'],
                    'items': [self._public_reply(r) for r in rows],
                    'count': len(rows)}

    def close_thread(self, tenant_id, actor, thread_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            row = self._require_thread(tenant_id, thread_id)
            if row['status'] == 'closed':
                return {'thread': self._public_thread(row, instant),
                        'changed': False, 'event': None}
            self._db.execute(
                f"UPDATE {THREADS_TABLE} SET status='closed', closed_at=?,"
                ' reply_token_revoked_at=COALESCE(reply_token_revoked_at, ?),'
                ' revision=revision+1, updated_by=?, updated_at=?'
                ' WHERE tenant_id=? AND thread_id=?',
                (_iso(instant), _iso(instant), operator, _iso(instant),
                 tenant_id, row['thread_id']))
            event = self._event(tenant_id, row['thread_id'], 'thread_closed',
                                operator, instant)
            return {'thread': self._public_thread(
                        self._thread_row(tenant_id, row['thread_id']),
                        instant),
                    'changed': True, 'event': event}
        return self._transact(work)

    # -- W3: drafts, approval gate, fake outbox -----------------------------
    def _insert_draft(self, tenant_id, thread_id, kind, body, created_by,
                      instant, template_label=None,
                      template_preapproved=False):
        draft_id = self._new_id('wdr_')
        self._db.execute(
            f'INSERT INTO {DRAFTS_TABLE} (tenant_id, draft_id, thread_id,'
            ' kind, body, template_label, template_preapproved, status,'
            ' created_by, created_at, reviewed_by, reviewed_at)'
            " VALUES (?,?,?,?,?,?,?,'pending_approval',?,?,NULL,NULL)",
            (tenant_id, draft_id, thread_id, kind, body, template_label,
             int(template_preapproved), created_by, _iso(instant)))
        return self._db.execute(
            f'SELECT * FROM {DRAFTS_TABLE}'
            ' WHERE tenant_id=? AND draft_id=?',
            (tenant_id, draft_id)).fetchone()

    def create_draft(self, tenant_id, actor, thread_id, *, kind, body,
                     template_label=None, template_preapproved=False, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        kind = _clean_choice(kind, DRAFT_KINDS, 'kind')
        body = _clean_text(body, 'body', MAX_BODY_CHARS, allow_newlines=True)
        template_label = None if template_label is None else _clean_text(
            template_label, 'template_label', MAX_LABEL_CHARS, forbid_at=True)
        template_preapproved = _clean_bool(template_preapproved,
                                           'template_preapproved')
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            row = self._require_thread(tenant_id, thread_id)
            if row['status'] == 'closed':
                raise WorkflowChaserStateError('chase thread is closed')
            draft = self._insert_draft(
                tenant_id, row['thread_id'], kind, body, operator, instant,
                template_label, template_preapproved)
            event = self._event(tenant_id, row['thread_id'], 'draft_created',
                                operator, instant,
                                {'draft_id': draft['draft_id'], 'kind': kind})
            return {'draft': self._public_draft(draft), 'event': event}
        return self._transact(work)

    def _draft_row(self, tenant_id, draft_id):
        draft_id = _clean_id(draft_id, DRAFT_ID_PATTERN, 'draft_id')
        row = self._db.execute(
            f'SELECT * FROM {DRAFTS_TABLE}'
            ' WHERE tenant_id=? AND draft_id=?',
            (tenant_id, draft_id)).fetchone()
        if row is None:
            raise WorkflowChaserNotFoundError('chase draft not found')
        return row

    def _review_draft(self, tenant_id, actor, draft_id, decision, instant):
        reviewer = self._require(tenant_id, actor, 'can_operate',
                                 *APPROVE_CAPABILITIES)
        row = self._draft_row(tenant_id, draft_id)
        if row['status'] != 'pending_approval':
            raise WorkflowChaserStateError(
                'draft has already been reviewed or queued')
        self._db.execute(
            f'UPDATE {DRAFTS_TABLE} SET status=?, reviewed_by=?,'
            ' reviewed_at=? WHERE tenant_id=? AND draft_id=?',
            (decision, reviewer, _iso(instant), tenant_id, row['draft_id']))
        event = self._event(
            tenant_id, row['thread_id'],
            'draft_approved' if decision == 'approved' else 'draft_rejected',
            reviewer, instant,
            {'draft_id': row['draft_id'], 'kind': row['kind']})
        return {'draft': self._public_draft(
                    self._draft_row(tenant_id, row['draft_id'])),
                'event': event}

    def approve_draft(self, tenant_id, actor, draft_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        return self._transact(lambda: self._review_draft(
            tenant_id, actor, draft_id, 'approved', instant))

    def reject_draft(self, tenant_id, actor, draft_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        return self._transact(lambda: self._review_draft(
            tenant_id, actor, draft_id, 'rejected', instant))

    def list_pending_drafts(self, tenant_id, actor, *,
                            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        _clean_limit_offset(limit, offset)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_operate',
                          *APPROVE_CAPABILITIES)
            rows = self._db.execute(
                f'SELECT * FROM {DRAFTS_TABLE}'
                " WHERE tenant_id=? AND status='pending_approval'"
                ' ORDER BY created_at, draft_id LIMIT ? OFFSET ?',
                (tenant_id, limit, offset)).fetchall()
            return {'tenant_id': tenant_id,
                    'items': [self._public_draft(r) for r in rows],
                    'count': len(rows)}

    def _queue_delivery(self, tenant_id, draft, thread, actor, instant,
                        idempotency_key):
        existing = self._db.execute(
            f'SELECT * FROM {OUTBOX_TABLE}'
            ' WHERE tenant_id=? AND draft_id=?',
            (tenant_id, draft['draft_id'])).fetchone()
        if existing is not None:
            return {'delivery': self._public_delivery(existing),
                    'draft': self._public_draft(draft), 'changed': False,
                    'event': None}
        key = idempotency_key or ('draft:' + draft['draft_id'])
        clash = self._db.execute(
            f'SELECT * FROM {OUTBOX_TABLE}'
            ' WHERE tenant_id=? AND idempotency_key=?',
            (tenant_id, key)).fetchone()
        if clash is not None:
            raise WorkflowChaserConflictError(
                'idempotency_key was already used differently')
        delivery_id = self._new_id('dlv_')
        self._db.execute(
            f'INSERT INTO {OUTBOX_TABLE} (tenant_id, delivery_id, thread_id,'
            ' draft_id, channel, recipient_label, status, provider,'
            ' idempotency_key, queued_at, dispatched_at)'
            " VALUES (?,?,?,?,?,?,'queued','fake',?,?,NULL)",
            (tenant_id, delivery_id, thread['thread_id'],
             draft['draft_id'], thread['channel'],
             thread['supplier_contact_label'], key, _iso(instant)))
        self._db.execute(
            f"UPDATE {DRAFTS_TABLE} SET status='queued'"
            ' WHERE tenant_id=? AND draft_id=?',
            (tenant_id, draft['draft_id']))
        event = self._event(
            tenant_id, thread['thread_id'], 'delivery_queued', actor, instant,
            {'draft_id': draft['draft_id'], 'delivery_id': delivery_id,
             'provider': 'fake'})
        delivery = self._db.execute(
            f'SELECT * FROM {OUTBOX_TABLE}'
            ' WHERE tenant_id=? AND delivery_id=?',
            (tenant_id, delivery_id)).fetchone()
        return {'delivery': self._public_delivery(delivery),
                'draft': self._public_draft(
                    self._draft_row(tenant_id, draft['draft_id'])),
                'changed': True, 'event': event}

    def enqueue_draft(self, tenant_id, actor, draft_id, *,
                      idempotency_key=None, at=None):
        """Queue an APPROVED draft into the fake outbox. Never sends."""
        tenant_id = _clean_tenant_id(tenant_id)
        key = None if idempotency_key is None else _clean_opaque(
            idempotency_key, 'idempotency_key')
        instant = self._instant(at)

        def work():
            operator = self._require(tenant_id, actor, 'can_operate')
            draft = self._draft_row(tenant_id, draft_id)
            if draft['status'] in ('queued', 'sent_fake'):
                thread = self._require_thread(tenant_id, draft['thread_id'])
                return self._queue_delivery(tenant_id, draft, thread,
                                            operator, instant, key)
            if draft['status'] != 'approved':
                raise WorkflowChaserStateError(
                    'draft must be approved before it can be queued')
            thread = self._require_thread(tenant_id, draft['thread_id'])
            if thread['status'] == 'closed':
                raise WorkflowChaserStateError('chase thread is closed')
            return self._queue_delivery(tenant_id, draft, thread, operator,
                                        instant, key)
        return self._transact(work)

    def auto_enqueue_draft(self, tenant_id, actor, draft_id, *, at=None):
        """Opt-in auto-send rule (spec 6.8); escalation/stand-down excluded."""
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            if actor != 'system':
                self._require(tenant_id, actor, 'can_operate')
            settings = self._settings_row(tenant_id, instant)
            if not settings['sending_enabled'] \
                    or not settings['auto_send_enabled']:
                raise WorkflowChaserStateError(
                    'auto-send is not enabled for this tenant')
            draft = self._draft_row(tenant_id, draft_id)
            if draft['kind'] not in AUTO_SEND_KINDS:
                raise WorkflowChaserStateError(
                    'this draft kind always requires human approval')
            if draft['status'] != 'pending_approval':
                raise WorkflowChaserStateError(
                    'draft is not pending approval')
            thread = self._require_thread(tenant_id, draft['thread_id'])
            if thread['status'] == 'closed':
                raise WorkflowChaserStateError('chase thread is closed')
            if not draft['template_preapproved'] \
                    or not thread['recipient_preapproved']:
                raise WorkflowChaserStateError(
                    'auto-send needs a pre-approved template and recipient')
            self._db.execute(
                f"UPDATE {DRAFTS_TABLE} SET status='approved',"
                " reviewed_by='auto_rule', reviewed_at=?"
                ' WHERE tenant_id=? AND draft_id=?',
                (_iso(instant), tenant_id, draft['draft_id']))
            self._event(tenant_id, thread['thread_id'],
                        'draft_auto_approved', 'auto_rule', instant,
                        {'draft_id': draft['draft_id'],
                         'kind': draft['kind']})
            draft = self._draft_row(tenant_id, draft['draft_id'])
            return self._queue_delivery(tenant_id, draft, thread,
                                        'auto_rule', instant, None)
        return self._transact(work)

    def dispatch_fake_outbox(self, tenant_id, actor='system', *, at=None,
                             limit=DEFAULT_LIST_LIMIT):
        """Fake provider dispatch. Kill switch blocks; nothing real is sent."""
        tenant_id = _clean_tenant_id(tenant_id)
        _clean_int_range(limit, 'limit', 1, MAX_LIST_LIMIT)
        instant = self._instant(at)

        def work():
            if actor != 'system':
                self._require(tenant_id, actor, 'can_operate')
            settings = self._settings_row(tenant_id, instant)
            queued = self._db.execute(
                f'SELECT * FROM {OUTBOX_TABLE}'
                " WHERE tenant_id=? AND status='queued'"
                ' ORDER BY queued_at, delivery_id LIMIT ?',
                (tenant_id, limit)).fetchall()
            if not settings['sending_enabled']:
                if queued:
                    self._event(
                        tenant_id, None, 'dispatch_blocked_kill_switch',
                        actor, instant, {'queued': len(queued)})
                return {'tenant_id': tenant_id, 'dispatched': 0,
                        'blocked_by_kill_switch': len(queued),
                        'provider': 'fake', 'external_calls': 0,
                        'items': []}
            items = []
            for delivery in queued:
                self._db.execute(
                    f"UPDATE {OUTBOX_TABLE} SET status='sent_fake',"
                    ' dispatched_at=? WHERE tenant_id=? AND delivery_id=?',
                    (_iso(instant), tenant_id, delivery['delivery_id']))
                self._db.execute(
                    f"UPDATE {DRAFTS_TABLE} SET status='sent_fake'"
                    ' WHERE tenant_id=? AND draft_id=?',
                    (tenant_id, delivery['draft_id']))
                thread = self._thread_row(tenant_id, delivery['thread_id'])
                if thread is not None and thread['status'] != 'closed':
                    self._db.execute(
                        f'UPDATE {THREADS_TABLE}'
                        " SET status=CASE WHEN status='responded'"
                        " THEN 'awaiting_reply' ELSE status END,"
                        ' next_reminder_at=?, escalation_at=?,'
                        ' reminder_fired_at=NULL, revision=revision+1,'
                        ' updated_by=?, updated_at=?'
                        ' WHERE tenant_id=? AND thread_id=?',
                        (_iso(instant + timedelta(
                            minutes=settings['reminder_minutes'])),
                         _iso(instant + timedelta(
                             minutes=settings['escalation_minutes'])),
                         actor, _iso(instant), tenant_id,
                         delivery['thread_id']))
                self._event(
                    tenant_id, delivery['thread_id'],
                    'delivery_dispatched_fake', actor, instant,
                    {'delivery_id': delivery['delivery_id'],
                     'provider': 'fake'})
                items.append(self._public_delivery(self._db.execute(
                    f'SELECT * FROM {OUTBOX_TABLE}'
                    ' WHERE tenant_id=? AND delivery_id=?',
                    (tenant_id, delivery['delivery_id'])).fetchone()))
            return {'tenant_id': tenant_id, 'dispatched': len(items),
                    'blocked_by_kill_switch': 0, 'provider': 'fake',
                    'external_calls': 0, 'items': items}
        return self._transact(work)

    def list_outbox(self, tenant_id, actor, *, status=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_choice(status, DELIVERY_STATUSES, 'status')
        _clean_limit_offset(limit, offset)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            sql = (f'SELECT * FROM {OUTBOX_TABLE} WHERE tenant_id=?')
            params = [tenant_id]
            if status is not None:
                sql += ' AND status=?'
                params.append(status)
            sql += ' ORDER BY queued_at, delivery_id LIMIT ? OFFSET ?'
            rows = self._db.execute(sql, (*params, limit, offset)).fetchall()
            return {'tenant_id': tenant_id,
                    'items': [self._public_delivery(r) for r in rows],
                    'count': len(rows)}

    # -- W3: timers / escalation --------------------------------------------
    def evaluate_timers(self, tenant_id, actor, *, at=None):
        """Read-only timer view; never mutates or sends."""
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            rows = self._db.execute(
                f'SELECT * FROM {THREADS_TABLE} WHERE tenant_id=?'
                " AND status != 'closed'"
                ' ORDER BY escalation_at, thread_id', (tenant_id,)).fetchall()
            items = []
            for row in rows:
                state = self._timer_state(row, instant)
                items.append({
                    'thread_id': row['thread_id'], 'status': row['status'],
                    'timer_state': state,
                    'next_reminder_at': row['next_reminder_at'],
                    'escalation_at': row['escalation_at'],
                    'escalation_level': row['escalation_level'],
                })
            return {'tenant_id': tenant_id, 'evaluated_at': _iso(instant),
                    'items': items, 'count': len(items)}

    def run_timer_sweep(self, tenant_id, actor='system', *, at=None):
        """Fire due reminders/escalations once per cycle (worker entry).

        Creates pending-approval drafts only; a human still approves before
        anything can queue, and the kill switch still gates dispatch.
        """
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)

        def work():
            if actor != 'system':
                self._require(tenant_id, actor, 'can_operate')
            settings = self._settings_row(tenant_id, instant)
            roster = json.loads(settings['escalation_roster_json'])
            rows = self._db.execute(
                f'SELECT * FROM {THREADS_TABLE} WHERE tenant_id=?'
                ' AND status IN (?,?,?) ORDER BY escalation_at, thread_id',
                (tenant_id, *TIMER_ACTIVE_STATUSES)).fetchall()
            actions = []
            for row in rows:
                state = self._timer_state(row, instant)
                if state == 'escalation_due':
                    level = row['escalation_level'] + 1
                    target = roster[min(level - 1, len(roster) - 1)] \
                        if roster else 'operator'
                    draft = self._insert_draft(
                        tenant_id, row['thread_id'], 'escalation',
                        'Escalation: no supplier reply recorded for '
                        + row['subject_label']
                        + '. Please confirm ETA or docket status.',
                        'system', instant,
                        template_label='timer_escalation')
                    self._db.execute(
                        f"UPDATE {THREADS_TABLE} SET status='escalated',"
                        ' escalation_level=?, escalated_to_label=?,'
                        ' next_reminder_at=?, escalation_at=?,'
                        ' reminder_fired_at=NULL, revision=revision+1,'
                        ' updated_by=?, updated_at=?'
                        ' WHERE tenant_id=? AND thread_id=?',
                        (level, target,
                         _iso(instant + timedelta(
                             minutes=settings['reminder_minutes'])),
                         _iso(instant + timedelta(
                             minutes=settings['escalation_minutes'])),
                         actor, _iso(instant), tenant_id, row['thread_id']))
                    event = self._event(
                        tenant_id, row['thread_id'], 'timer_escalated',
                        actor, instant,
                        {'escalation_level': level,
                         'escalated_to_label': target,
                         'draft_id': draft['draft_id']})
                    actions.append({'thread_id': row['thread_id'],
                                    'action': 'timer_escalated',
                                    'escalation_level': level,
                                    'escalated_to_label': target,
                                    'draft_id': draft['draft_id'],
                                    'event': event})
                elif state == 'reminder_due' \
                        and row['reminder_fired_at'] is None:
                    draft = self._insert_draft(
                        tenant_id, row['thread_id'], 'eta_request',
                        'Reminder: please confirm ETA for '
                        + row['subject_label'] + '.',
                        'system', instant, template_label='timer_reminder')
                    self._db.execute(
                        f'UPDATE {THREADS_TABLE} SET reminder_fired_at=?,'
                        ' revision=revision+1, updated_by=?, updated_at=?'
                        ' WHERE tenant_id=? AND thread_id=?',
                        (_iso(instant), actor, _iso(instant), tenant_id,
                         row['thread_id']))
                    event = self._event(
                        tenant_id, row['thread_id'], 'reminder_due', actor,
                        instant, {'draft_id': draft['draft_id']})
                    actions.append({'thread_id': row['thread_id'],
                                    'action': 'reminder_due',
                                    'draft_id': draft['draft_id'],
                                    'event': event})
            return {'tenant_id': tenant_id, 'evaluated_at': _iso(instant),
                    'actions': actions, 'count': len(actions),
                    'external_calls': 0}
        return self._transact(work)

    # -- W5: queue ------------------------------------------------------------
    def list_queue(self, tenant_id, actor, *, status=None,
                   overdue_only=False, limit=DEFAULT_LIST_LIMIT, offset=0,
                   at=None):
        """Work queue sorted by time-to-breach (latest-safe-arrival first)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_choice(status, THREAD_STATUSES, 'status')
        overdue_only = _clean_bool(overdue_only, 'overdue_only')
        _clean_limit_offset(limit, offset)
        instant = self._instant(at)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            sql = f'SELECT * FROM {THREADS_TABLE} WHERE tenant_id=?'
            params = [tenant_id]
            if status is not None:
                sql += ' AND status=?'
                params.append(status)
            else:
                sql += " AND status != 'closed'"
            sql += (' ORDER BY latest_safe_arrival_at IS NULL,'
                    ' latest_safe_arrival_at, escalation_at, thread_id')
            rows = self._db.execute(sql, params).fetchall()
            items = [self._public_thread(r, instant) for r in rows]
            if overdue_only:
                items = [i for i in items
                         if i['timer_state'] == 'escalation_due']
            page = items[offset:offset + limit]
            return {'tenant_id': tenant_id, 'evaluated_at': _iso(instant),
                    'items': page, 'count': len(page),
                    'total': len(items)}

    def queue_summary(self, tenant_id, actor, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._instant(at)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            settings = self._public_settings(
                self._settings_row(tenant_id, instant))
            self._db.commit()
            rows = self._db.execute(
                f'SELECT * FROM {THREADS_TABLE} WHERE tenant_id=?',
                (tenant_id,)).fetchall()
            by_status = {status: 0 for status in THREAD_STATUSES}
            overdue = 0
            for row in rows:
                by_status[row['status']] += 1
                if self._timer_state(row, instant) == 'escalation_due':
                    overdue += 1
            pending = self._db.execute(
                f'SELECT COUNT(*) AS n FROM {DRAFTS_TABLE}'
                " WHERE tenant_id=? AND status='pending_approval'",
                (tenant_id,)).fetchone()['n']
            queued = self._db.execute(
                f'SELECT COUNT(*) AS n FROM {OUTBOX_TABLE}'
                " WHERE tenant_id=? AND status='queued'",
                (tenant_id,)).fetchone()['n']
            return {'tenant_id': tenant_id, 'evaluated_at': _iso(instant),
                    'by_status': by_status, 'overdue_escalations': overdue,
                    'pending_draft_approvals': pending,
                    'queued_deliveries': queued,
                    'sending_enabled': settings['sending_enabled'],
                    'auto_send_enabled': settings['auto_send_enabled'],
                    'provider': 'fake', 'external_calls': 0}

    def list_events(self, tenant_id, actor, *, thread_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if action is not None:
            action = _clean_choice(action, EVENT_ACTIONS, 'action')
        if thread_id is not None:
            thread_id = _clean_id(thread_id, THREAD_ID_PATTERN, 'thread_id')
        _clean_limit_offset(limit, offset)
        self._require_open()
        with self._lock:
            self._require(tenant_id, actor, 'can_view')
            sql = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
            params = [tenant_id]
            if thread_id is not None:
                sql += ' AND thread_id=?'
                params.append(thread_id)
            if action is not None:
                sql += ' AND action=?'
                params.append(action)
            sql += ' ORDER BY event_id LIMIT ? OFFSET ?'
            rows = self._db.execute(sql, (*params, limit, offset)).fetchall()
            return {'tenant_id': tenant_id,
                    'items': [{'event_id': r['event_id'],
                               'thread_id': r['thread_id'],
                               'action': r['action'], 'actor': r['actor'],
                               'at': r['at'],
                               'detail': json.loads(r['detail'])}
                              for r in rows],
                    'count': len(rows)}


# Friendly aliases matching neighbouring module conventions.
WorkflowChaserService = PilotWorkflowChaserService
PilotWorkflowChaserStore = PilotWorkflowChaserService

__all__ = [
    'CAPABILITIES', 'APPROVE_CAPABILITIES', 'CHANNELS', 'THREAD_STATUSES',
    'TIMER_STATES', 'DRAFT_KINDS', 'AUTO_SEND_KINDS', 'DRAFT_STATUSES',
    'DELIVERY_STATUSES', 'RESPONSE_STATUSES', 'EVENT_ACTIONS',
    'PilotWorkflowChaserService', 'WorkflowChaserService',
    'PilotWorkflowChaserStore', 'WorkflowChaserError',
    'WorkflowChaserValidationError', 'WorkflowChaserSecretError',
    'WorkflowChaserNotFoundError', 'WorkflowChaserConflictError',
    'WorkflowChaserStateError', 'WorkflowChaserPermissionError',
    'WorkflowChaserTokenError', 'WorkflowChaserRateLimitError',
    'WorkflowChaserStorageError',
]

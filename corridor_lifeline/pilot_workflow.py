"""Backend-only workflow orchestration core + approval engine (W0-W1).

Implements sections W0-W1 of the 2026-12-24 workflow-surface spec
(permit pack + approval + chaser) as ONE standalone, stdlib-only module.
It composes nothing at import time and edits no other module: callers pass
structured, synthetic facts derived from the five agent modules (Watcher
signal reference/fingerprint, Predictor/Decision brief moves, Access
legality result) and this layer owns the threading record between them:

- ``workflow_case``: one case per signal/site, idempotent on duplicate
  signal fingerprint while active, strict tenant isolation.
- ``case_timeline_entry``: append-only (trigger-enforced) audit narrative;
  every mutation writes exactly its timeline entry/entries in the same
  transaction. Nothing happens off-timeline.
- ``approval_request``: three separately-granted gates (``spend`` /
  ``dispatch`` / ``lodgement``), payload-hash binding to the exact move,
  brief, legality and pack version approved, material-change voiding,
  staleness blocking at decision time (explicit logged override only),
  separation of duties for spend, per-approver dollar limits with
  auto-routing to an eligible higher approver, bounded snooze, and
  expiry that escalates to the next rostered approver or expires --
  silence/timeout NEVER auto-approves any gate.
- ``workflow_approver_grant`` / ``workflow_settings``: capability flags
  (``can_approve_<gate>`` as grant rows) with limits and escalation order,
  plus tenant thresholds. No new identity system: user ids are opaque
  labels the future HTTP layer must derive from the session, never from a
  request body.

Safety invariants: approving here authorises and records a human action;
it never dispatches a truck, lodges a permit, pays anyone, or sends a
message. No network/email/SMS/provider call exists. ``illegal`` legality
blocks dispatch and lodgement; ``unknown`` (or absent) legality blocks
lodgement; a payload declaring ``permit_required`` blocks dispatch until
legality is ``legal``/``conditional``. Money is integer cents; modelled
figures stay labelled by the caller in the brief payload and are never
summed here. Synthetic/local use only -- NOT YET READY FOR PILOTS.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading

from .tenant_auth import prepare_private_sqlite

CASES_TABLE = 'pilot_workflow_cases'
TIMELINE_TABLE = 'pilot_workflow_timeline'
APPROVALS_TABLE = 'pilot_workflow_approvals'
GRANTS_TABLE = 'pilot_workflow_approver_grants'
SETTINGS_TABLE = 'pilot_workflow_settings'

CASE_ID_PATTERN = r'^wfc_[0-9a-f]{24}$'
APPROVAL_ID_PATTERN = r'^apr_[0-9a-f]{24}$'
_CASE_RE = re.compile(CASE_ID_PATTERN)
_APPROVAL_RE = re.compile(APPROVAL_ID_PATTERN)
_TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')
_USER_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,253}$')
_CURRENCY_RE = re.compile(r'^[A-Z]{3}$')
_MOVE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')

GATES = ('spend', 'dispatch', 'lodgement')
CASE_STATUSES = (
    'open', 'monitoring', 'awaiting_approval', 'in_execution',
    'resolved', 'rejected', 'closed',
)
ACTIVE_CASE_STATUSES = (
    'open', 'monitoring', 'awaiting_approval', 'in_execution',
)
TERMINAL_CASE_STATUSES = ('resolved', 'rejected', 'closed')
APPROVAL_STATUSES = ('pending', 'approved', 'rejected', 'expired', 'voided')
LEGALITY_RESULTS = ('legal', 'conditional', 'illegal', 'unknown')
SEVERITIES = ('low', 'medium', 'high', 'critical')
TIMELINE_KINDS = (
    'case_opened', 'brief_recorded', 'move_selected', 'access_recorded',
    'data_refreshed', 'approval_requested', 'approval_approved',
    'approval_rejected', 'approval_snoozed', 'approval_expired',
    'approval_escalated', 'approval_voided', 'case_monitoring',
    'case_rejected', 'case_resolved', 'case_closed', 'case_stood_down',
    'settings_updated', 'grant_updated', 'note',
)
DEFAULT_SETTINGS = {
    'sod_threshold_cents': 500_000,          # A$5,000
    'approval_expiry_minutes': 240,
    'snooze_max': 2,
    'snooze_minutes': 30,
    'signal_stale_minutes': 120,
    'reading_stale_minutes': 240,
    'legality_stale_minutes': 240,
    'allow_self_approve_below_threshold': False,
}
MAX_CASES_PER_TENANT = 5000
MAX_LABEL_CHARS = 160
MAX_REASON_CHARS = 500
MAX_MOVES = 8
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]|^\s*bearer\s+\S+'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SETTINGS_TABLE} (
    tenant_id TEXT PRIMARY KEY,
    sod_threshold_cents INTEGER NOT NULL CHECK(sod_threshold_cents >= 0),
    approval_expiry_minutes INTEGER NOT NULL
        CHECK(approval_expiry_minutes BETWEEN 5 AND 10080),
    snooze_max INTEGER NOT NULL CHECK(snooze_max BETWEEN 0 AND 5),
    snooze_minutes INTEGER NOT NULL CHECK(snooze_minutes BETWEEN 1 AND 1440),
    signal_stale_minutes INTEGER NOT NULL
        CHECK(signal_stale_minutes BETWEEN 1 AND 10080),
    reading_stale_minutes INTEGER NOT NULL
        CHECK(reading_stale_minutes BETWEEN 1 AND 10080),
    legality_stale_minutes INTEGER NOT NULL
        CHECK(legality_stale_minutes BETWEEN 1 AND 10080),
    allow_self_approve_below_threshold INTEGER NOT NULL
        CHECK(allow_self_approve_below_threshold IN (0,1)),
    updated_by TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS {GRANTS_TABLE} (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL,
    gate TEXT NOT NULL CHECK(gate IN ('spend','dispatch','lodgement')),
    limit_cents INTEGER CHECK(limit_cents IS NULL OR limit_cents >= 0),
    escalation_order INTEGER NOT NULL DEFAULT 0
        CHECK(escalation_order BETWEEN 0 AND 1000),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    updated_by TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, user_id, gate)
);
CREATE TABLE IF NOT EXISTS {CASES_TABLE} (
    tenant_id TEXT NOT NULL, case_id TEXT NOT NULL,
    site_id TEXT NOT NULL, site_label TEXT NOT NULL,
    corridor_label TEXT NOT NULL,
    signal_ref TEXT, signal_fingerprint TEXT,
    severity TEXT NOT NULL CHECK(severity IN
        ('low','medium','high','critical')),
    status TEXT NOT NULL CHECK(status IN ('open','monitoring',
        'awaiting_approval','in_execution','resolved','rejected','closed')),
    decision_ref TEXT, selected_move_id TEXT,
    brief_json TEXT, brief_hash TEXT,
    legality TEXT CHECK(legality IS NULL OR legality IN
        ('legal','conditional','illegal','unknown')),
    legality_conditions_json TEXT NOT NULL DEFAULT '[]',
    pack_version TEXT,
    signal_observed_at TEXT, reading_at TEXT, legality_evaluated_at TEXT,
    opened_by TEXT NOT NULL, opened_at TEXT NOT NULL,
    closed_at TEXT, close_reason TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_by TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, case_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_workflow_case_dedupe
    ON {CASES_TABLE}(tenant_id, site_id, signal_fingerprint)
    WHERE signal_fingerprint IS NOT NULL
      AND status IN ('open','monitoring','awaiting_approval','in_execution');
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_cases_queue
    ON {CASES_TABLE}(tenant_id, status, opened_at, case_id);
CREATE TABLE IF NOT EXISTS {APPROVALS_TABLE} (
    tenant_id TEXT NOT NULL, approval_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    gate TEXT NOT NULL CHECK(gate IN ('spend','dispatch','lodgement')),
    amount_cents INTEGER CHECK(amount_cents IS NULL OR amount_cents > 0),
    currency TEXT NOT NULL,
    payload_json TEXT NOT NULL, bound_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    requested_by TEXT NOT NULL, approver_user_id TEXT,
    attempted_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL CHECK(status IN
        ('pending','approved','rejected','expired','voided')),
    expires_at TEXT NOT NULL, snooze_count INTEGER NOT NULL DEFAULT 0,
    decided_by TEXT, decided_at TEXT, decision_reason TEXT,
    stale_override_reason TEXT, supersedes_id TEXT,
    created_at TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, approval_id),
    FOREIGN KEY(tenant_id, case_id) REFERENCES {CASES_TABLE}(tenant_id, case_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_approvals_queue
    ON {APPROVALS_TABLE}(tenant_id, status, approver_user_id, expires_at);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_approvals_case
    ON {APPROVALS_TABLE}(tenant_id, case_id, created_at, approval_id);
CREATE TABLE IF NOT EXISTS {TIMELINE_TABLE} (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL, case_id TEXT,
    kind TEXT NOT NULL, actor TEXT NOT NULL,
    summary TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_timeline_case
    ON {TIMELINE_TABLE}(tenant_id, case_id, entry_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_timeline_no_update
    BEFORE UPDATE ON {TIMELINE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow timeline is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_timeline_no_delete
    BEFORE DELETE ON {TIMELINE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow timeline is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_cases_no_delete
    BEFORE DELETE ON {CASES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow cases are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_approvals_no_delete
    BEFORE DELETE ON {APPROVALS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow approvals are retained'); END;
"""


class WorkflowError(ValueError):
    status = 400
    code = 'workflow_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class WorkflowValidationError(WorkflowError):
    status = 422
    code = 'workflow_validation_error'


class WorkflowSecretError(WorkflowValidationError):
    code = 'workflow_secret_error'


class WorkflowNotFoundError(WorkflowError):
    status = 404
    code = 'workflow_not_found'


class WorkflowConflictError(WorkflowError):
    status = 409
    code = 'workflow_conflict'


class WorkflowStateError(WorkflowError):
    status = 409
    code = 'workflow_state_error'


class WorkflowForbiddenError(WorkflowError):
    status = 403
    code = 'workflow_forbidden'


class WorkflowLimitError(WorkflowForbiddenError):
    code = 'workflow_approval_limit_exceeded'


class WorkflowStaleError(WorkflowStateError):
    code = 'workflow_stale_data'


class WorkflowStorageError(WorkflowError):
    status = 503
    code = 'workflow_storage_unavailable'


def _fail(message, exc=WorkflowValidationError):
    raise exc(message)


def _clean_tenant(value):
    if not isinstance(value, str) or not _TENANT_RE.match(value):
        _fail('tenant_id is invalid')
    return value


def _clean_user(value, label, *, allow_system=False):
    if (not isinstance(value, str) or not _USER_RE.match(value)
            or _SECRET_TEXT.search(value)):
        _fail(f'{label} is invalid')
    if value == 'system' and not allow_system:
        _fail(f'{label} must be a human user')
    return value


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        _fail(f'{label} is invalid')
    value = value.strip()
    if (not value or len(value) > max_chars
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        _fail(f'{label} is invalid')
    if _SECRET_TEXT.search(value):
        raise WorkflowSecretError(f'{label} must not contain secrets')
    return value


def _clean_optional_label(value, label, max_chars=MAX_LABEL_CHARS):
    return None if value is None else _clean_label(value, label, max_chars)


def _clean_choice(value, choices, label):
    if value not in choices:
        _fail(f'{label} is invalid')
    return value


def _clean_id(value, regex, label):
    if not isinstance(value, str) or not regex.match(value):
        _fail(f'{label} is invalid')
    return value


def _clean_int(value, label, *, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not minimum <= value <= maximum:
        _fail(f'{label} is invalid')
    return value


def _clean_limit_offset(limit, offset):
    return (_clean_int(limit, 'limit', minimum=1, maximum=MAX_LIST_LIMIT),
            _clean_int(offset, 'offset', minimum=0, maximum=100000))


def _parse_instant(value, label):
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, str):
        try:
            instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            _fail(f'{label} is invalid')
    else:
        _fail(f'{label} is invalid')
    if instant.tzinfo is None:
        _fail(f'{label} must be timezone-aware')
    return instant.astimezone(timezone.utc)


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False)


def _hash(value):
    return hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest()


def _clean_json(value, label, *, max_bytes=16384):
    """Bounded, secret-free JSON-safe dict (payloads/briefs)."""
    if not isinstance(value, dict):
        _fail(f'{label} must be an object')
    try:
        text = _canonical(value)
    except (TypeError, ValueError):
        _fail(f'{label} must be JSON-safe')
    if len(text.encode('utf-8')) > max_bytes:
        _fail(f'{label} is too large')
    if _SECRET_TEXT.search(text):
        raise WorkflowSecretError(f'{label} must not contain secrets')
    return json.loads(text)


class PilotWorkflowStore:
    """Tenant-scoped workflow cases, timeline and approval engine."""

    def __init__(self, path, *, now=None, id_generator=None):
        if path is None or (isinstance(path, str) and not path.strip()):
            _fail('workflow database path is invalid')
        self._path = ':memory:' if str(path) == ':memory:' else Path(path)
        self._now = now
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        try:
            prepared = prepare_private_sqlite(self._path)
            self._db = sqlite3.connect(str(prepared), timeout=30,
                                       check_same_thread=False,
                                       isolation_level=None)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys = ON')
            self._db.execute('PRAGMA busy_timeout = 30000')
            self._db.executescript(_SCHEMA)
        except WorkflowError:
            raise
        except Exception:
            raise WorkflowStorageError(
                'workflow storage is unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._db.close()

    # -- internals -----------------------------------------------------
    def _require_open(self):
        if self._closed:
            raise WorkflowStorageError('workflow store is closed')

    def _moment(self, at):
        if at is not None:
            return _parse_instant(at, 'at')
        if self._now is not None:
            return _parse_instant(self._now(), 'clock')
        return datetime.now(timezone.utc)

    def _new_id(self, prefix, regex):
        for _ in range(8):
            if self._id_generator is not None:
                candidate = self._id_generator(prefix)
            else:
                candidate = prefix + secrets.token_hex(12)
            if isinstance(candidate, str) and regex.match(candidate):
                return candidate
        raise WorkflowStorageError('workflow id allocation failed')

    def _write(self, work):
        """Run work(db) in one IMMEDIATE transaction; fixed errors only."""
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                result = work(self._db)
                self._db.execute('COMMIT')
                return result
            except WorkflowError:
                self._rollback()
                raise
            except sqlite3.IntegrityError:
                self._rollback()
                raise WorkflowConflictError(
                    'workflow record conflicts with existing state') from None
            except sqlite3.Error:
                self._rollback()
                raise WorkflowStorageError(
                    'workflow storage is unavailable') from None

    def _rollback(self):
        try:
            self._db.execute('ROLLBACK')
        except sqlite3.Error:
            pass

    def _read(self, work):
        self._require_open()
        with self._lock:
            try:
                return work(self._db)
            except WorkflowError:
                raise
            except sqlite3.Error:
                raise WorkflowStorageError(
                    'workflow storage is unavailable') from None

    @staticmethod
    def _timeline(db, tenant_id, case_id, kind, actor, summary, detail, at):
        cursor = db.execute(
            f'INSERT INTO {TIMELINE_TABLE} (tenant_id, case_id, kind, actor,'
            ' summary, detail_json, created_at) VALUES (?,?,?,?,?,?,?)',
            (tenant_id, case_id, kind, actor, summary,
             _canonical(detail), _iso(at)))
        return cursor.lastrowid

    @staticmethod
    def _settings_row(db, tenant_id):
        row = db.execute(
            f'SELECT * FROM {SETTINGS_TABLE} WHERE tenant_id = ?',
            (tenant_id,)).fetchone()
        if row is None:
            return dict(DEFAULT_SETTINGS)
        settings = {key: row[key] for key in DEFAULT_SETTINGS}
        settings['allow_self_approve_below_threshold'] = bool(
            settings['allow_self_approve_below_threshold'])
        return settings

    @staticmethod
    def _case_row(db, tenant_id, case_id):
        return db.execute(
            f'SELECT * FROM {CASES_TABLE} WHERE tenant_id = ? AND case_id = ?',
            (tenant_id, case_id)).fetchone()

    @staticmethod
    def _approval_row(db, tenant_id, approval_id):
        return db.execute(
            f'SELECT * FROM {APPROVALS_TABLE}'
            ' WHERE tenant_id = ? AND approval_id = ?',
            (tenant_id, approval_id)).fetchone()

    @staticmethod
    def _public_case(row):
        return {
            'case_id': row['case_id'], 'tenant_id': row['tenant_id'],
            'site_id': row['site_id'], 'site_label': row['site_label'],
            'corridor_label': row['corridor_label'],
            'signal_ref': row['signal_ref'],
            'signal_fingerprint': row['signal_fingerprint'],
            'severity': row['severity'], 'status': row['status'],
            'decision_ref': row['decision_ref'],
            'selected_move_id': row['selected_move_id'],
            'brief': (json.loads(row['brief_json'])
                      if row['brief_json'] else None),
            'brief_hash': row['brief_hash'],
            'legality': row['legality'],
            'legality_conditions': json.loads(
                row['legality_conditions_json']),
            'pack_version': row['pack_version'],
            'signal_observed_at': row['signal_observed_at'],
            'reading_at': row['reading_at'],
            'legality_evaluated_at': row['legality_evaluated_at'],
            'opened_by': row['opened_by'], 'opened_at': row['opened_at'],
            'closed_at': row['closed_at'], 'close_reason': row['close_reason'],
            'revision': row['revision'],
            'updated_by': row['updated_by'], 'updated_at': row['updated_at'],
            'external_calls': 0, 'auto_approval_enabled': False,
        }

    @staticmethod
    def _public_approval(row):
        return {
            'approval_id': row['approval_id'], 'tenant_id': row['tenant_id'],
            'case_id': row['case_id'], 'gate': row['gate'],
            'amount_cents': row['amount_cents'], 'currency': row['currency'],
            'payload': json.loads(row['payload_json']),
            'payload_hash': row['payload_hash'],
            'requested_by': row['requested_by'],
            'approver_user_id': row['approver_user_id'],
            'attempted_approvers': json.loads(row['attempted_json']),
            'status': row['status'], 'expires_at': row['expires_at'],
            'snooze_count': row['snooze_count'],
            'decided_by': row['decided_by'], 'decided_at': row['decided_at'],
            'decision_reason': row['decision_reason'],
            'stale_override_reason': row['stale_override_reason'],
            'supersedes_id': row['supersedes_id'],
            'created_at': row['created_at'], 'revision': row['revision'],
            'human_decision_required': True, 'auto_approved': False,
            'external_calls': 0,
        }

    @staticmethod
    def _public_entry(row):
        return {
            'entry_id': row['entry_id'], 'tenant_id': row['tenant_id'],
            'case_id': row['case_id'], 'kind': row['kind'],
            'actor': row['actor'], 'summary': row['summary'],
            'detail': json.loads(row['detail_json']),
            'created_at': row['created_at'],
        }

    def _require_case(self, db, tenant_id, case_id):
        row = self._case_row(db, tenant_id, case_id)
        if row is None:
            raise WorkflowNotFoundError('workflow case not found')
        return row

    def _require_active_case(self, db, tenant_id, case_id):
        row = self._require_case(db, tenant_id, case_id)
        if row['status'] in TERMINAL_CASE_STATUSES:
            raise WorkflowStateError('workflow case is closed')
        return row

    def _touch_case(self, db, tenant_id, case_id, actor, at, **fields):
        assignments = ', '.join(f'{key} = ?' for key in fields)
        db.execute(
            f'UPDATE {CASES_TABLE} SET {assignments}, revision = revision + 1,'
            ' updated_by = ?, updated_at = ?'
            ' WHERE tenant_id = ? AND case_id = ?',
            (*fields.values(), actor, _iso(at), tenant_id, case_id))
        return self._case_row(db, tenant_id, case_id)

    def _void_pending(self, db, tenant_id, case_id, actor, at, reason):
        """Void every pending approval on a case (material change)."""
        rows = db.execute(
            f'SELECT * FROM {APPROVALS_TABLE} WHERE tenant_id = ?'
            " AND case_id = ? AND status = 'pending'"
            ' ORDER BY created_at, approval_id',
            (tenant_id, case_id)).fetchall()
        voided = []
        for row in rows:
            db.execute(
                f"UPDATE {APPROVALS_TABLE} SET status = 'voided',"
                ' decided_by = ?, decided_at = ?, decision_reason = ?,'
                ' revision = revision + 1'
                ' WHERE tenant_id = ? AND approval_id = ?',
                (actor, _iso(at), reason, tenant_id, row['approval_id']))
            self._timeline(
                db, tenant_id, case_id, 'approval_voided', actor,
                f"{row['gate']} approval voided: {reason}",
                {'approval_id': row['approval_id'], 'gate': row['gate'],
                 'reason': reason}, at)
            voided.append(row['approval_id'])
        return voided

    def _sync_case_status(self, db, tenant_id, case_id, actor, at):
        row = self._case_row(db, tenant_id, case_id)
        if row['status'] in TERMINAL_CASE_STATUSES + ('monitoring',):
            return row
        pending = db.execute(
            f'SELECT COUNT(*) AS n FROM {APPROVALS_TABLE} WHERE tenant_id = ?'
            " AND case_id = ? AND status = 'pending'",
            (tenant_id, case_id)).fetchone()['n']
        dispatched = db.execute(
            f'SELECT COUNT(*) AS n FROM {APPROVALS_TABLE} WHERE tenant_id = ?'
            " AND case_id = ? AND gate = 'dispatch' AND status = 'approved'",
            (tenant_id, case_id)).fetchone()['n']
        status = ('awaiting_approval' if pending else
                  'in_execution' if dispatched else 'open')
        if status != row['status']:
            row = self._touch_case(db, tenant_id, case_id, actor, at,
                                   status=status)
        return row

    # -- settings & grants ---------------------------------------------
    def get_settings(self, tenant_id):
        tenant_id = _clean_tenant(tenant_id)
        return self._read(lambda db: {
            'tenant_id': tenant_id, **self._settings_row(db, tenant_id)})

    def update_settings(self, tenant_id, *, actor, at=None, **changes):
        tenant_id = _clean_tenant(tenant_id)
        actor = _clean_user(actor, 'actor')
        moment = self._moment(at)
        unknown = set(changes) - set(DEFAULT_SETTINGS)
        if unknown or not changes:
            _fail('settings changes are invalid')
        ranges = {
            'sod_threshold_cents': (0, 10**12),
            'approval_expiry_minutes': (5, 10080), 'snooze_max': (0, 5),
            'snooze_minutes': (1, 1440), 'signal_stale_minutes': (1, 10080),
            'reading_stale_minutes': (1, 10080),
            'legality_stale_minutes': (1, 10080),
        }
        for key, value in changes.items():
            if key == 'allow_self_approve_below_threshold':
                if not isinstance(value, bool):
                    _fail(f'{key} is invalid')
            else:
                _clean_int(value, key, minimum=ranges[key][0],
                           maximum=ranges[key][1])

        def work(db):
            merged = {**self._settings_row(db, tenant_id), **changes}
            db.execute(
                f'INSERT INTO {SETTINGS_TABLE} VALUES (?,?,?,?,?,?,?,?,?,?,?)'
                ' ON CONFLICT(tenant_id) DO UPDATE SET'
                ' sod_threshold_cents = excluded.sod_threshold_cents,'
                ' approval_expiry_minutes = excluded.approval_expiry_minutes,'
                ' snooze_max = excluded.snooze_max,'
                ' snooze_minutes = excluded.snooze_minutes,'
                ' signal_stale_minutes = excluded.signal_stale_minutes,'
                ' reading_stale_minutes = excluded.reading_stale_minutes,'
                ' legality_stale_minutes = excluded.legality_stale_minutes,'
                ' allow_self_approve_below_threshold ='
                ' excluded.allow_self_approve_below_threshold,'
                ' updated_by = excluded.updated_by,'
                ' updated_at = excluded.updated_at',
                (tenant_id, merged['sod_threshold_cents'],
                 merged['approval_expiry_minutes'], merged['snooze_max'],
                 merged['snooze_minutes'], merged['signal_stale_minutes'],
                 merged['reading_stale_minutes'],
                 merged['legality_stale_minutes'],
                 int(merged['allow_self_approve_below_threshold']),
                 actor, _iso(moment)))
            self._timeline(db, tenant_id, None, 'settings_updated', actor,
                           'workflow settings updated',
                           {'changed': sorted(changes)}, moment)
            return {'tenant_id': tenant_id, **merged}
        return self._write(work)

    def grant_approver(self, tenant_id, *, user_id, gate, actor,
                       limit_cents=None, escalation_order=0, active=True,
                       at=None):
        """Grant/revoke one capability: can_approve_<gate> with a limit."""
        tenant_id = _clean_tenant(tenant_id)
        user_id = _clean_user(user_id, 'user_id')
        gate = _clean_choice(gate, GATES, 'gate')
        actor = _clean_user(actor, 'actor')
        if limit_cents is not None:
            _clean_int(limit_cents, 'limit_cents', minimum=0, maximum=10**12)
        _clean_int(escalation_order, 'escalation_order',
                   minimum=0, maximum=1000)
        if not isinstance(active, bool):
            _fail('active is invalid')
        moment = self._moment(at)

        def work(db):
            db.execute(
                f'INSERT INTO {GRANTS_TABLE} VALUES (?,?,?,?,?,?,?,?)'
                ' ON CONFLICT(tenant_id, user_id, gate) DO UPDATE SET'
                ' limit_cents = excluded.limit_cents,'
                ' escalation_order = excluded.escalation_order,'
                ' active = excluded.active,'
                ' updated_by = excluded.updated_by,'
                ' updated_at = excluded.updated_at',
                (tenant_id, user_id, gate, limit_cents, escalation_order,
                 int(active), actor, _iso(moment)))
            self._timeline(
                db, tenant_id, None, 'grant_updated', actor,
                f'approver grant {"set" if active else "revoked"}: {gate}',
                {'user_id': user_id, 'gate': gate,
                 'limit_cents': limit_cents, 'active': active}, moment)
            return {'tenant_id': tenant_id, 'user_id': user_id, 'gate': gate,
                    'capability': f'can_approve_{gate}',
                    'limit_cents': limit_cents,
                    'escalation_order': escalation_order, 'active': active}
        return self._write(work)

    def list_grants(self, tenant_id, *, gate=None):
        tenant_id = _clean_tenant(tenant_id)
        if gate is not None:
            gate = _clean_choice(gate, GATES, 'gate')

        def work(db):
            sql = f'SELECT * FROM {GRANTS_TABLE} WHERE tenant_id = ?'
            params = [tenant_id]
            if gate:
                sql += ' AND gate = ?'
                params.append(gate)
            sql += ' ORDER BY gate, escalation_order, user_id'
            return {'tenant_id': tenant_id, 'items': [{
                'user_id': r['user_id'], 'gate': r['gate'],
                'capability': f"can_approve_{r['gate']}",
                'limit_cents': r['limit_cents'],
                'escalation_order': r['escalation_order'],
                'active': bool(r['active']),
            } for r in db.execute(sql, params).fetchall()]}
        return self._read(work)

    # -- cases (W0) ------------------------------------------------------
    def open_case(self, tenant_id, *, site_id, site_label, corridor_label,
                  actor, signal_ref=None, signal_fingerprint=None,
                  severity='medium', signal_observed_at=None,
                  reading_at=None, at=None, case_id=None):
        """Open a case; duplicate active signal fingerprint is idempotent."""
        tenant_id = _clean_tenant(tenant_id)
        site_id = _clean_label(site_id, 'site_id', 64)
        site_label = _clean_label(site_label, 'site_label')
        corridor_label = _clean_label(corridor_label, 'corridor_label')
        actor = _clean_user(actor, 'actor', allow_system=True)
        signal_ref = _clean_optional_label(signal_ref, 'signal_ref', 128)
        signal_fingerprint = _clean_optional_label(
            signal_fingerprint, 'signal_fingerprint', 128)
        severity = _clean_choice(severity, SEVERITIES, 'severity')
        moment = self._moment(at)
        observed = (_iso(_parse_instant(signal_observed_at,
                                        'signal_observed_at'))
                    if signal_observed_at is not None else None)
        reading = (_iso(_parse_instant(reading_at, 'reading_at'))
                   if reading_at is not None else None)
        new_id = (_clean_id(case_id, _CASE_RE, 'case_id') if case_id
                  else self._new_id('wfc_', _CASE_RE))

        def work(db):
            if signal_fingerprint is not None:
                existing = db.execute(
                    f'SELECT * FROM {CASES_TABLE} WHERE tenant_id = ?'
                    ' AND site_id = ? AND signal_fingerprint = ?'
                    " AND status IN ('open','monitoring','awaiting_approval',"
                    "'in_execution')",
                    (tenant_id, site_id, signal_fingerprint)).fetchone()
                if existing is not None:
                    return {'case': self._public_case(existing),
                            'created': False}
            count = db.execute(
                f'SELECT COUNT(*) AS n FROM {CASES_TABLE}'
                ' WHERE tenant_id = ?', (tenant_id,)).fetchone()['n']
            if count >= MAX_CASES_PER_TENANT:
                raise WorkflowLimitError('workflow case limit reached')
            db.execute(
                f'INSERT INTO {CASES_TABLE} (tenant_id, case_id, site_id,'
                ' site_label, corridor_label, signal_ref, signal_fingerprint,'
                ' severity, status, signal_observed_at, reading_at,'
                ' opened_by, opened_at, revision, updated_by, updated_at)'
                " VALUES (?,?,?,?,?,?,?,?, 'open', ?,?,?,?,1,?,?)",
                (tenant_id, new_id, site_id, site_label, corridor_label,
                 signal_ref, signal_fingerprint, severity, observed, reading,
                 actor, _iso(moment), actor, _iso(moment)))
            self._timeline(
                db, tenant_id, new_id, 'case_opened', actor,
                f'case opened for {site_label} ({severity})',
                {'site_id': site_id, 'severity': severity,
                 'signal_ref': signal_ref,
                 'has_fingerprint': signal_fingerprint is not None}, moment)
            return {'case': self._public_case(
                self._case_row(db, tenant_id, new_id)), 'created': True}
        return self._write(work)

    def get_case(self, tenant_id, case_id):
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        return self._read(lambda db: (
            self._public_case(row) if (row := self._case_row(
                db, tenant_id, case_id)) is not None else None))

    def list_cases(self, tenant_id, *, status=None, site_id=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant(tenant_id)
        if status is not None:
            status = _clean_choice(status, CASE_STATUSES, 'status')
        if site_id is not None:
            site_id = _clean_label(site_id, 'site_id', 64)
        limit, offset = _clean_limit_offset(limit, offset)

        def work(db):
            sql = f'SELECT * FROM {CASES_TABLE} WHERE tenant_id = ?'
            params = [tenant_id]
            if status:
                sql += ' AND status = ?'
                params.append(status)
            if site_id:
                sql += ' AND site_id = ?'
                params.append(site_id)
            rows = db.execute(
                sql + ' ORDER BY opened_at, case_id LIMIT ? OFFSET ?',
                (*params, limit, offset)).fetchall()
            items = [self._public_case(r) for r in rows]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items)}
        return self._read(work)

    def record_brief(self, tenant_id, case_id, *, brief, actor,
                     decision_ref=None, at=None):
        """Attach/replace the Decision brief; a changed brief voids approvals.

        ``brief`` = {'moves': [{'move_id', 'label', 'cost_cents'?,
        'cost_basis'?, ...}], ...honesty labels...}. Extra structured
        fields (runway, P50/P80, calibrated flags) pass through verbatim.
        """
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor', allow_system=True)
        decision_ref = _clean_optional_label(decision_ref, 'decision_ref', 128)
        brief = _clean_json(brief, 'brief')
        moves = brief.get('moves')
        if not isinstance(moves, list) or not 1 <= len(moves) <= MAX_MOVES:
            _fail('brief.moves is invalid')
        seen = set()
        for move in moves:
            if not isinstance(move, dict):
                _fail('brief.moves is invalid')
            move_id = move.get('move_id')
            if not isinstance(move_id, str) or not _MOVE_ID_RE.match(move_id) \
                    or move_id in seen:
                _fail('brief move_id is invalid')
            seen.add(move_id)
            _clean_label(move.get('label'), 'move label')
            if move.get('cost_cents') is not None:
                _clean_int(move['cost_cents'], 'cost_cents',
                           minimum=0, maximum=10**12)
        moment = self._moment(at)
        brief_hash = _hash(brief)

        def work(db):
            row = self._require_active_case(db, tenant_id, case_id)
            changed = row['brief_hash'] != brief_hash
            voided = (self._void_pending(db, tenant_id, case_id, actor,
                                         moment, 'brief_changed')
                      if changed and row['brief_hash'] is not None else [])
            selected = row['selected_move_id']
            if selected not in seen:
                selected = None
            row = self._touch_case(
                db, tenant_id, case_id, actor, moment,
                brief_json=_canonical(brief), brief_hash=brief_hash,
                selected_move_id=selected,
                decision_ref=decision_ref or row['decision_ref'])
            self._timeline(
                db, tenant_id, case_id, 'brief_recorded', actor,
                f'decision brief recorded ({len(moves)} ranked moves)',
                {'brief_hash': brief_hash, 'move_ids': sorted(seen),
                 'voided_approvals': voided}, moment)
            row = self._sync_case_status(db, tenant_id, case_id, actor, moment)
            return {'case': self._public_case(row),
                    'voided_approvals': voided}
        return self._write(work)

    def select_move(self, tenant_id, case_id, *, move_id, actor,
                    reason=None, at=None):
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor')
        reason = _clean_optional_label(reason, 'reason', MAX_REASON_CHARS)
        if not isinstance(move_id, str) or not _MOVE_ID_RE.match(move_id):
            _fail('move_id is invalid')
        moment = self._moment(at)

        def work(db):
            row = self._require_active_case(db, tenant_id, case_id)
            if not row['brief_json']:
                raise WorkflowStateError('no decision brief recorded')
            move_ids = [m['move_id']
                        for m in json.loads(row['brief_json'])['moves']]
            if move_id not in move_ids:
                raise WorkflowNotFoundError('move not found in brief')
            changed = row['selected_move_id'] not in (None, move_id)
            voided = (self._void_pending(db, tenant_id, case_id, actor,
                                         moment, 'move_changed')
                      if changed else [])
            row = self._touch_case(db, tenant_id, case_id, actor, moment,
                                   selected_move_id=move_id)
            self._timeline(
                db, tenant_id, case_id, 'move_selected', actor,
                f'move selected: {move_id}',
                {'move_id': move_id, 'reason': reason,
                 'voided_approvals': voided}, moment)
            row = self._sync_case_status(db, tenant_id, case_id, actor, moment)
            return {'case': self._public_case(row),
                    'voided_approvals': voided}
        return self._write(work)

    def record_access(self, tenant_id, case_id, *, legality, actor,
                      conditions=None, pack_version=None,
                      evaluated_at=None, at=None):
        """Record an Access legality result; a change voids approvals."""
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor', allow_system=True)
        legality = _clean_choice(legality, LEGALITY_RESULTS, 'legality')
        pack_version = _clean_optional_label(pack_version, 'pack_version', 64)
        if conditions is None:
            conditions = []
        if not isinstance(conditions, list) or len(conditions) > 32:
            _fail('conditions is invalid')
        conditions = [_clean_label(c, 'condition') for c in conditions]
        moment = self._moment(at)
        evaluated = (_iso(_parse_instant(evaluated_at, 'evaluated_at'))
                     if evaluated_at is not None else _iso(moment))

        def work(db):
            row = self._require_active_case(db, tenant_id, case_id)
            changed = (row['legality'] is not None
                       and (row['legality'] != legality
                            or row['pack_version'] != pack_version))
            voided = (self._void_pending(db, tenant_id, case_id, actor,
                                         moment, 'access_changed')
                      if changed else [])
            row = self._touch_case(
                db, tenant_id, case_id, actor, moment, legality=legality,
                legality_conditions_json=_canonical(conditions),
                pack_version=pack_version, legality_evaluated_at=evaluated)
            self._timeline(
                db, tenant_id, case_id, 'access_recorded', actor,
                f'access legality recorded: {legality}',
                {'legality': legality, 'conditions': conditions,
                 'pack_version': pack_version,
                 'voided_approvals': voided}, moment)
            row = self._sync_case_status(db, tenant_id, case_id, actor, moment)
            return {'case': self._public_case(row),
                    'voided_approvals': voided}
        return self._write(work)

    def refresh_data(self, tenant_id, case_id, *, actor,
                     signal_observed_at=None, reading_at=None,
                     legality_evaluated_at=None, at=None):
        """Record fresh observation timestamps (clears staleness blocks)."""
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor', allow_system=True)
        fields = {}
        for key, value in (('signal_observed_at', signal_observed_at),
                           ('reading_at', reading_at),
                           ('legality_evaluated_at', legality_evaluated_at)):
            if value is not None:
                fields[key] = _iso(_parse_instant(value, key))
        if not fields:
            _fail('no freshness fields supplied')
        moment = self._moment(at)

        def work(db):
            self._require_active_case(db, tenant_id, case_id)
            row = self._touch_case(db, tenant_id, case_id, actor, moment,
                                   **fields)
            self._timeline(db, tenant_id, case_id, 'data_refreshed', actor,
                           'case data refreshed',
                           {'fields': sorted(fields)}, moment)
            return {'case': self._public_case(row)}
        return self._write(work)


    # -- approval engine (W1) -------------------------------------------
    @staticmethod
    def _bound_snapshot(case_row, gate, amount_cents, currency, payload):
        return {
            'case_id': case_row['case_id'], 'gate': gate,
            'amount_cents': amount_cents, 'currency': currency,
            'selected_move_id': case_row['selected_move_id'],
            'brief_hash': case_row['brief_hash'],
            'legality': case_row['legality'],
            'pack_version': case_row['pack_version'],
            'payload': payload,
        }

    @staticmethod
    def _sod_blocked(settings, gate, amount_cents, requested_by, approver):
        """Separation of duties: own spend needs a second approver."""
        if gate != 'spend' or approver != requested_by:
            return False
        if amount_cents is not None \
                and amount_cents > settings['sod_threshold_cents']:
            return True
        return not settings['allow_self_approve_below_threshold']

    def _eligible_approvers(self, db, tenant_id, gate, amount_cents,
                            requested_by, settings, exclude=()):
        rows = db.execute(
            f'SELECT * FROM {GRANTS_TABLE} WHERE tenant_id = ? AND gate = ?'
            ' AND active = 1 ORDER BY escalation_order,'
            ' (limit_cents IS NULL), limit_cents, user_id',
            (tenant_id, gate)).fetchall()
        eligible = []
        for row in rows:
            if row['user_id'] in exclude:
                continue
            if amount_cents is not None and row['limit_cents'] is not None \
                    and amount_cents > row['limit_cents']:
                continue
            if self._sod_blocked(settings, gate, amount_cents,
                                 requested_by, row['user_id']):
                continue
            eligible.append(row['user_id'])
        return eligible, bool(rows)

    @staticmethod
    def _check_legality_gate(case_row, gate, payload):
        legality = case_row['legality']
        if legality == 'illegal' and gate in ('dispatch', 'lodgement'):
            raise WorkflowStateError(
                'illegal legality blocks this gate for the selected move')
        if gate == 'lodgement' and legality not in ('legal', 'conditional'):
            raise WorkflowStateError(
                'unknown legality blocks lodgement approval')
        if gate == 'dispatch' and payload.get('permit_required') \
                and legality not in ('legal', 'conditional'):
            raise WorkflowStateError(
                'permit-required dispatch needs legal/conditional legality')

    def request_approval(self, tenant_id, case_id, *, gate, requested_by,
                         amount_cents=None, currency='AUD', payload=None,
                         approver_user_id=None, expires_in_minutes=None,
                         at=None, approval_id=None):
        """Request one gate. Routes to an eligible approver within limit."""
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        gate = _clean_choice(gate, GATES, 'gate')
        requested_by = _clean_user(requested_by, 'requested_by')
        if approver_user_id is not None:
            approver_user_id = _clean_user(approver_user_id,
                                           'approver_user_id')
        if gate == 'spend' and amount_cents is None:
            _fail('spend approval requires amount_cents')
        if amount_cents is not None:
            _clean_int(amount_cents, 'amount_cents',
                       minimum=1, maximum=10**12)
        if not isinstance(currency, str) or not _CURRENCY_RE.match(currency):
            _fail('currency is invalid')
        payload = _clean_json(payload or {}, 'payload')
        if 'permit_required' in payload \
                and not isinstance(payload['permit_required'], bool):
            _fail('payload.permit_required is invalid')
        if expires_in_minutes is not None:
            _clean_int(expires_in_minutes, 'expires_in_minutes',
                       minimum=5, maximum=10080)
        moment = self._moment(at)
        new_id = (_clean_id(approval_id, _APPROVAL_RE, 'approval_id')
                  if approval_id else self._new_id('apr_', _APPROVAL_RE))

        def work(db):
            case = self._require_active_case(db, tenant_id, case_id)
            self._check_legality_gate(case, gate, payload)
            settings = self._settings_row(db, tenant_id)
            eligible, any_grants = self._eligible_approvers(
                db, tenant_id, gate, amount_cents, requested_by, settings)
            routed_from = None
            if approver_user_id is not None and approver_user_id in eligible:
                approver = approver_user_id
            elif eligible:
                approver = eligible[0]
                routed_from = approver_user_id
            elif any_grants:
                raise WorkflowLimitError(
                    'no eligible approver within limit for this gate; '
                    'route to a higher approver')
            else:
                approver = approver_user_id  # unassigned queue; grant
                # check still enforced at decision time
            bound = self._bound_snapshot(case, gate, amount_cents,
                                         currency, payload)
            expires = moment + timedelta(
                minutes=expires_in_minutes
                or settings['approval_expiry_minutes'])
            db.execute(
                f'INSERT INTO {APPROVALS_TABLE} (tenant_id, approval_id,'
                ' case_id, gate, amount_cents, currency, payload_json,'
                ' bound_json, payload_hash, requested_by, approver_user_id,'
                ' attempted_json, status, expires_at, created_at, revision)'
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,1)",
                (tenant_id, new_id, case_id, gate, amount_cents, currency,
                 _canonical(payload), _canonical(bound), _hash(bound),
                 requested_by, approver,
                 _canonical([approver] if approver else []),
                 _iso(expires), _iso(moment)))
            amount_text = (f' {currency} {amount_cents / 100:,.2f}'
                           if amount_cents is not None else '')
            self._timeline(
                db, tenant_id, case_id, 'approval_requested', requested_by,
                f'{gate} approval requested{amount_text}',
                {'approval_id': new_id, 'gate': gate,
                 'amount_cents': amount_cents, 'currency': currency,
                 'approver_user_id': approver, 'routed_from': routed_from,
                 'payload_hash': _hash(bound),
                 'expires_at': _iso(expires)}, moment)
            self._sync_case_status(db, tenant_id, case_id, requested_by,
                                   moment)
            return {'approval': self._public_approval(
                self._approval_row(db, tenant_id, new_id)),
                'routed_from': routed_from}
        return self._write(work)

    def get_approval(self, tenant_id, approval_id):
        tenant_id = _clean_tenant(tenant_id)
        approval_id = _clean_id(approval_id, _APPROVAL_RE, 'approval_id')
        return self._read(lambda db: (
            self._public_approval(row) if (row := self._approval_row(
                db, tenant_id, approval_id)) is not None else None))

    def list_approvals(self, tenant_id, *, case_id=None, status=None,
                       gate=None, awaiting_user=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant(tenant_id)
        if case_id is not None:
            case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        if status is not None:
            status = _clean_choice(status, APPROVAL_STATUSES, 'status')
        if gate is not None:
            gate = _clean_choice(gate, GATES, 'gate')
        if awaiting_user is not None:
            awaiting_user = _clean_user(awaiting_user, 'awaiting_user')
        limit, offset = _clean_limit_offset(limit, offset)

        def work(db):
            sql = f'SELECT * FROM {APPROVALS_TABLE} WHERE tenant_id = ?'
            params = [tenant_id]
            for column, value in (('case_id', case_id), ('status', status),
                                  ('gate', gate)):
                if value:
                    sql += f' AND {column} = ?'
                    params.append(value)
            if awaiting_user:
                sql += (" AND status = 'pending'"
                        ' AND (approver_user_id = ?'
                        ' OR approver_user_id IS NULL)')
                params.append(awaiting_user)
            rows = db.execute(
                sql + ' ORDER BY expires_at, approval_id LIMIT ? OFFSET ?',
                (*params, limit, offset)).fetchall()
            items = [self._public_approval(r) for r in rows]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items)}
        return self._read(work)

    def approval_card(self, tenant_id, approval_id, *, at=None):
        """Single-fetch mobile-card payload with honesty/staleness labels."""
        tenant_id = _clean_tenant(tenant_id)
        approval_id = _clean_id(approval_id, _APPROVAL_RE, 'approval_id')
        moment = self._moment(at)

        def work(db):
            row = self._approval_row(db, tenant_id, approval_id)
            if row is None:
                raise WorkflowNotFoundError('approval not found')
            case = self._case_row(db, tenant_id, row['case_id'])
            settings = self._settings_row(db, tenant_id)
            stale = self._stale_fields(case, row['gate'], settings, moment)
            brief = (json.loads(case['brief_json'])
                     if case['brief_json'] else {})
            moves = brief.get('moves', [])
            selected = next(
                (m for m in moves
                 if m.get('move_id') == case['selected_move_id']), None)
            return {
                'approval': self._public_approval(row),
                'case': self._public_case(case),
                'gate_label': {
                    'spend': 'SPEND', 'dispatch': 'DISPATCH',
                    'lodgement': 'LODGE'}[row['gate']],
                'selected_move': selected,
                'alternatives': [m for m in moves if m is not selected],
                'legality': case['legality'],
                'legality_conditions': json.loads(
                    case['legality_conditions_json']),
                'stale_fields': stale, 'is_stale': bool(stale),
                'honesty': {
                    'calibrated_probability': brief.get(
                        'calibrated_probability', False),
                    'accuracy_claimed': brief.get('accuracy_claimed', False),
                    'savings_basis': brief.get('savings_basis'),
                    'legality_unknown': case['legality'] in (None, 'unknown'),
                },
                'evaluated_at': _iso(moment), 'external_calls': 0,
            }
        return self._read(work)

    @staticmethod
    def _stale_fields(case, gate, settings, moment):
        required = {
            'spend': (('signal', 'signal_observed_at',
                       'signal_stale_minutes'),
                      ('reading', 'reading_at', 'reading_stale_minutes')),
            'dispatch': (('signal', 'signal_observed_at',
                          'signal_stale_minutes'),
                         ('reading', 'reading_at', 'reading_stale_minutes')),
            'lodgement': (('signal', 'signal_observed_at',
                           'signal_stale_minutes'),
                          ('legality', 'legality_evaluated_at',
                           'legality_stale_minutes')),
        }[gate]
        if gate == 'dispatch' and case['legality'] is not None:
            required = required + (('legality', 'legality_evaluated_at',
                                    'legality_stale_minutes'),)
        stale = []
        for label, column, setting in required:
            raw = case[column]
            if raw is None:
                stale.append({'field': label, 'reason': 'missing'})
            elif moment - _parse_instant(raw, column) > timedelta(
                    minutes=settings[setting]):
                stale.append({'field': label, 'reason': 'too_old',
                              'observed_at': raw,
                              'threshold_minutes': settings[setting]})
        return stale

    def _expire_one(self, db, tenant_id, row, actor, moment):
        """Expire a pending approval; escalate to next approver if any.

        Never auto-approves. Returns (expired_id, escalated_approval|None).
        """
        db.execute(
            f"UPDATE {APPROVALS_TABLE} SET status = 'expired',"
            ' decided_by = ?, decided_at = ?,'
            " decision_reason = 'expired_without_decision',"
            ' revision = revision + 1'
            ' WHERE tenant_id = ? AND approval_id = ?',
            (actor, _iso(moment), tenant_id, row['approval_id']))
        self._timeline(
            db, tenant_id, row['case_id'], 'approval_expired', actor,
            f"{row['gate']} approval expired without a decision "
            '(not auto-approved)',
            {'approval_id': row['approval_id'], 'gate': row['gate']}, moment)
        settings = self._settings_row(db, tenant_id)
        attempted = json.loads(row['attempted_json'])
        eligible, _ = self._eligible_approvers(
            db, tenant_id, row['gate'], row['amount_cents'],
            row['requested_by'], settings, exclude=tuple(attempted))
        escalated = None
        case = self._case_row(db, tenant_id, row['case_id'])
        if eligible and case['status'] in ACTIVE_CASE_STATUSES:
            approver = eligible[0]
            new_id = self._new_id('apr_', _APPROVAL_RE)
            expires = moment + timedelta(
                minutes=settings['approval_expiry_minutes'])
            db.execute(
                f'INSERT INTO {APPROVALS_TABLE} (tenant_id, approval_id,'
                ' case_id, gate, amount_cents, currency, payload_json,'
                ' bound_json, payload_hash, requested_by, approver_user_id,'
                ' attempted_json, status, expires_at, supersedes_id,'
                " created_at, revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,"
                "'pending',?,?,?,1)",
                (tenant_id, new_id, row['case_id'], row['gate'],
                 row['amount_cents'], row['currency'], row['payload_json'],
                 row['bound_json'], row['payload_hash'], row['requested_by'],
                 approver, _canonical(attempted + [approver]),
                 _iso(expires), row['approval_id'], _iso(moment)))
            self._timeline(
                db, tenant_id, row['case_id'], 'approval_escalated', actor,
                f"{row['gate']} approval escalated to next approver",
                {'approval_id': new_id, 'supersedes_id': row['approval_id'],
                 'gate': row['gate'], 'approver_user_id': approver,
                 'expires_at': _iso(expires)}, moment)
            escalated = self._public_approval(
                self._approval_row(db, tenant_id, new_id))
        self._sync_case_status(db, tenant_id, row['case_id'], actor, moment)
        return row['approval_id'], escalated

    def expire_due(self, tenant_id, *, actor='system', at=None):
        """Sweep pending approvals past expiry. Escalates; never approves."""
        tenant_id = _clean_tenant(tenant_id)
        actor = _clean_user(actor, 'actor', allow_system=True)
        moment = self._moment(at)

        def work(db):
            rows = db.execute(
                f'SELECT * FROM {APPROVALS_TABLE} WHERE tenant_id = ?'
                " AND status = 'pending' AND expires_at <= ?"
                ' ORDER BY expires_at, approval_id',
                (tenant_id, _iso(moment))).fetchall()
            expired, escalated = [], []
            for row in rows:
                # Re-read: an earlier escalation in this sweep must not
                # make a fresh request instantly expirable.
                fresh = self._approval_row(db, tenant_id, row['approval_id'])
                if fresh['status'] != 'pending':
                    continue
                expired_id, new = self._expire_one(
                    db, tenant_id, fresh, actor, moment)
                expired.append(expired_id)
                if new:
                    escalated.append(new)
            return {'tenant_id': tenant_id, 'expired': expired,
                    'escalated': escalated, 'auto_approved': 0}
        return self._write(work)

    def snooze_approval(self, tenant_id, approval_id, *, actor, at=None):
        tenant_id = _clean_tenant(tenant_id)
        approval_id = _clean_id(approval_id, _APPROVAL_RE, 'approval_id')
        actor = _clean_user(actor, 'actor')
        moment = self._moment(at)

        def work(db):
            row = self._approval_row(db, tenant_id, approval_id)
            if row is None:
                raise WorkflowNotFoundError('approval not found')
            if row['status'] != 'pending':
                raise WorkflowStateError('approval is not pending')
            if moment >= _parse_instant(row['expires_at'], 'expires_at'):
                self._expire_one(db, tenant_id, row, 'system', moment)
                raise WorkflowStateError(
                    'approval expired without a decision (not auto-approved)')
            if row['approver_user_id'] not in (None, actor):
                raise WorkflowForbiddenError(
                    'approval is assigned to another approver')
            settings = self._settings_row(db, tenant_id)
            if row['snooze_count'] >= settings['snooze_max']:
                raise WorkflowStateError(
                    'snooze limit reached; decide or let it escalate')
            expires = max(
                _parse_instant(row['expires_at'], 'expires_at'),
                moment) + timedelta(minutes=settings['snooze_minutes'])
            db.execute(
                f'UPDATE {APPROVALS_TABLE} SET expires_at = ?,'
                ' snooze_count = snooze_count + 1, revision = revision + 1'
                ' WHERE tenant_id = ? AND approval_id = ?',
                (_iso(expires), tenant_id, approval_id))
            self._timeline(
                db, tenant_id, row['case_id'], 'approval_snoozed', actor,
                f"{row['gate']} approval snoozed",
                {'approval_id': approval_id, 'gate': row['gate'],
                 'snooze_count': row['snooze_count'] + 1,
                 'expires_at': _iso(expires)}, moment)
            return {'approval': self._public_approval(
                self._approval_row(db, tenant_id, approval_id))}
        return self._write(work)

    def decide_approval(self, tenant_id, approval_id, *, decision, actor,
                        reason=None, stale_override_reason=None, at=None):
        """Approve/reject one gate. All safety checks re-run at tap time."""
        tenant_id = _clean_tenant(tenant_id)
        approval_id = _clean_id(approval_id, _APPROVAL_RE, 'approval_id')
        decision = _clean_choice(decision, ('approved', 'rejected'),
                                 'decision')
        actor = _clean_user(actor, 'actor')
        reason = _clean_optional_label(reason, 'reason', MAX_REASON_CHARS)
        stale_override_reason = _clean_optional_label(
            stale_override_reason, 'stale_override_reason', MAX_REASON_CHARS)
        if decision == 'rejected' and not reason:
            _fail('rejecting an approval requires a reason')
        moment = self._moment(at)
        expired_first = []

        def work(db):
            row = self._approval_row(db, tenant_id, approval_id)
            if row is None:
                raise WorkflowNotFoundError('approval not found')
            if row['status'] != 'pending':
                raise WorkflowStateError('approval is not pending')
            if moment >= _parse_instant(row['expires_at'], 'expires_at'):
                self._expire_one(db, tenant_id, row, 'system', moment)
                expired_first.append(True)
                return None
            case = self._require_active_case(db, tenant_id, row['case_id'])
            settings = self._settings_row(db, tenant_id)
            grant = db.execute(
                f'SELECT * FROM {GRANTS_TABLE} WHERE tenant_id = ?'
                ' AND user_id = ? AND gate = ? AND active = 1',
                (tenant_id, actor, row['gate'])).fetchone()
            if grant is None:
                raise WorkflowForbiddenError(
                    f"actor lacks can_approve_{row['gate']}")
            if row['approver_user_id'] not in (None, actor):
                raise WorkflowForbiddenError(
                    'approval is assigned to another approver')
            if row['amount_cents'] is not None \
                    and grant['limit_cents'] is not None \
                    and row['amount_cents'] > grant['limit_cents']:
                raise WorkflowLimitError(
                    'amount exceeds approver limit; route higher')
            if self._sod_blocked(settings, row['gate'], row['amount_cents'],
                                 row['requested_by'], actor):
                raise WorkflowForbiddenError(
                    'separation of duties: requester cannot approve own '
                    'spend; a second approver is required')
            payload = json.loads(row['payload_json'])
            bound_now = self._bound_snapshot(
                case, row['gate'], row['amount_cents'], row['currency'],
                payload)
            if _hash(bound_now) != row['payload_hash']:
                self._void_pending(db, tenant_id, row['case_id'], 'system',
                                   moment, 'payload_changed')
                self._sync_case_status(db, tenant_id, row['case_id'],
                                       'system', moment)
                expired_first.append('voided')
                return None
            if decision == 'approved':
                self._check_legality_gate(case, row['gate'], payload)
                stale = self._stale_fields(case, row['gate'], settings,
                                           moment)
                if stale and not stale_override_reason:
                    raise WorkflowStaleError(
                        'stale data blocks approval: '
                        + ', '.join(s['field'] for s in stale))
            else:
                stale = []
            db.execute(
                f'UPDATE {APPROVALS_TABLE} SET status = ?, decided_by = ?,'
                ' decided_at = ?, decision_reason = ?,'
                ' stale_override_reason = ?, revision = revision + 1'
                ' WHERE tenant_id = ? AND approval_id = ?',
                (decision, actor, _iso(moment), reason,
                 stale_override_reason if stale else None,
                 tenant_id, approval_id))
            self._timeline(
                db, tenant_id, row['case_id'],
                f'approval_{decision}', actor,
                f"{row['gate']} approval {decision}",
                {'approval_id': approval_id, 'gate': row['gate'],
                 'amount_cents': row['amount_cents'],
                 'payload_hash': row['payload_hash'], 'reason': reason,
                 'stale_fields': [s['field'] for s in stale],
                 'stale_override_reason':
                     stale_override_reason if stale else None}, moment)
            self._sync_case_status(db, tenant_id, row['case_id'], actor,
                                   moment)
            return {'approval': self._public_approval(
                self._approval_row(db, tenant_id, approval_id)),
                'case': self._public_case(
                    self._case_row(db, tenant_id, row['case_id']))}

        result = self._write(work)
        if expired_first == [True]:
            raise WorkflowStateError(
                'approval expired without a decision (not auto-approved)')
        if expired_first == ['voided']:
            raise WorkflowStateError(
                'approved payload changed; approval voided, re-request')
        return result

    def approve(self, tenant_id, approval_id, **kwargs):
        return self.decide_approval(tenant_id, approval_id,
                                    decision='approved', **kwargs)

    def reject(self, tenant_id, approval_id, **kwargs):
        return self.decide_approval(tenant_id, approval_id,
                                    decision='rejected', **kwargs)

    # -- case lifecycle & timeline ---------------------------------------
    def _lifecycle(self, tenant_id, case_id, *, actor, reason, at,
                   status, kind, summary, void_reason=None,
                   require_reason=False):
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor')
        reason = _clean_optional_label(reason, 'reason', MAX_REASON_CHARS)
        if require_reason and not reason:
            _fail('a reason is required')
        moment = self._moment(at)

        def work(db):
            row = self._require_active_case(db, tenant_id, case_id)
            if status == row['status']:
                raise WorkflowStateError(f'case is already {status}')
            voided = (self._void_pending(db, tenant_id, case_id, actor,
                                         moment, void_reason)
                      if void_reason else [])
            fields = {'status': status}
            if status in TERMINAL_CASE_STATUSES:
                fields.update(closed_at=_iso(moment), close_reason=reason)
            row = self._touch_case(db, tenant_id, case_id, actor, moment,
                                   **fields)
            self._timeline(db, tenant_id, case_id, kind, actor, summary,
                           {'reason': reason, 'voided_approvals': voided},
                           moment)
            return {'case': self._public_case(row),
                    'voided_approvals': voided}
        return self._write(work)

    def mark_monitoring(self, tenant_id, case_id, *, actor, reason=None,
                        at=None):
        """Explicit do-nothing/monitor choice; approvals are voided."""
        return self._lifecycle(
            tenant_id, case_id, actor=actor, reason=reason, at=at,
            status='monitoring', kind='case_monitoring',
            summary='case set to do-nothing / monitor',
            void_reason='case_monitoring')

    def reject_case(self, tenant_id, case_id, *, actor, reason, at=None):
        return self._lifecycle(
            tenant_id, case_id, actor=actor, reason=reason, at=at,
            status='rejected', kind='case_rejected',
            summary='all moves rejected', void_reason='case_rejected',
            require_reason=True)

    def resolve_case(self, tenant_id, case_id, *, actor, reason=None,
                     at=None):
        return self._lifecycle(
            tenant_id, case_id, actor=actor, reason=reason, at=at,
            status='resolved', kind='case_resolved',
            summary='case resolved', void_reason='case_resolved')

    def stand_down(self, tenant_id, case_id, *, actor, reason=None, at=None):
        """Signal resolved itself: void unactioned approvals, resolve."""
        return self._lifecycle(
            tenant_id, case_id, actor=actor,
            reason=reason or 'signal_resolved', at=at, status='resolved',
            kind='case_stood_down',
            summary='stood down: signal resolved, approvals voided',
            void_reason='signal_resolved')

    def close_case(self, tenant_id, case_id, *, actor, reason=None, at=None):
        return self._lifecycle(
            tenant_id, case_id, actor=actor, reason=reason, at=at,
            status='closed', kind='case_closed', summary='case closed',
            void_reason='case_closed')

    def add_note(self, tenant_id, case_id, *, actor, summary, at=None):
        tenant_id = _clean_tenant(tenant_id)
        case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        actor = _clean_user(actor, 'actor')
        summary = _clean_label(summary, 'summary', MAX_REASON_CHARS)
        moment = self._moment(at)

        def work(db):
            self._require_case(db, tenant_id, case_id)
            entry_id = self._timeline(db, tenant_id, case_id, 'note', actor,
                                      summary, {}, moment)
            return {'entry_id': entry_id}
        return self._write(work)

    def list_timeline(self, tenant_id, case_id=None, *, kind=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant(tenant_id)
        if case_id is not None:
            case_id = _clean_id(case_id, _CASE_RE, 'case_id')
        if kind is not None:
            kind = _clean_choice(kind, TIMELINE_KINDS, 'kind')
        limit, offset = _clean_limit_offset(limit, offset)

        def work(db):
            if case_id is not None \
                    and self._case_row(db, tenant_id, case_id) is None:
                raise WorkflowNotFoundError('workflow case not found')
            sql = f'SELECT * FROM {TIMELINE_TABLE} WHERE tenant_id = ?'
            params = [tenant_id]
            if case_id:
                sql += ' AND case_id = ?'
                params.append(case_id)
            if kind:
                sql += ' AND kind = ?'
                params.append(kind)
            rows = db.execute(
                sql + ' ORDER BY entry_id LIMIT ? OFFSET ?',
                (*params, limit, offset)).fetchall()
            items = [self._public_entry(r) for r in rows]
            return {'tenant_id': tenant_id, 'case_id': case_id,
                    'items': items, 'count': len(items)}
        return self._read(work)


# Aliases matching sibling-module naming.
WorkflowStore = PilotWorkflowStore
PilotWorkflow = PilotWorkflowStore

__all__ = [
    'PilotWorkflowStore', 'WorkflowStore', 'PilotWorkflow',
    'WorkflowError', 'WorkflowValidationError', 'WorkflowSecretError',
    'WorkflowNotFoundError', 'WorkflowConflictError', 'WorkflowStateError',
    'WorkflowForbiddenError', 'WorkflowLimitError', 'WorkflowStaleError',
    'WorkflowStorageError', 'GATES', 'CASE_STATUSES', 'ACTIVE_CASE_STATUSES',
    'APPROVAL_STATUSES', 'LEGALITY_RESULTS', 'SEVERITIES', 'TIMELINE_KINDS',
    'DEFAULT_SETTINGS', 'CASES_TABLE', 'TIMELINE_TABLE', 'APPROVALS_TABLE',
    'GRANTS_TABLE', 'SETTINGS_TABLE',
]

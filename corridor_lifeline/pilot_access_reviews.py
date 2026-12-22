"""Tenant-scoped pilot periodic access-review campaign backend (A348, stdlib).

Audit of existing tenant/auth and support-access code before this module
(2026-12-21):
- ``tenant_auth.py`` owns private ``auth.sqlite3`` tenants/users/sessions/
  hash-chained auth_audit. Users have only ``admin``/``member`` role metadata,
  PBKDF2 password hashes and a ``disabled`` lifecycle flag; the store exposes
  create/disable/enable/reset/authenticate/session/require_tenant/audit
  helpers but NO periodic access-review campaign, reviewer assignment,
  subject user/role snapshot, approve/revoke subject decision, overdue
  detection or completion summary.
- ``pilot_support_access.py`` (A324) manages time-boxed operator support
  access grants (request/approve/deny/revoke/expiry/scope) with its own
  ``pilot_support_access_grants``/events tables; it is an operator grant state
  machine, not a periodic tenant user/role access-review campaign with
  subject snapshots and per-subject approve/revoke decisions.
- ``pilot_invitations.py`` (A316) manages single-use invitation tokens/expiry/
  revoke; ``pilot_config_changes.py``/``pilot_deletion_requests.py`` are other
  approval workflows; none reviews a snapshot of tenant users/roles.
- Repo-wide grep found no access-review campaign/attestation/reviewer-subject
  capability and no ``pilot_access_reviews.py``. A348 therefore adds ONE new
  standalone stdlib module + NEW tests only, importing only the existing
  ``prepare_private_sqlite`` helper from ``tenant_auth.py``; no
  ``mining_server.py``, CLI, ``tenant_auth.py``, ``pilot_support_access.py``
  or other lane file is edited.

``PilotAccessReviewRegistry(path, *, now=None, id_generator=None)`` stores
tenant-scoped campaigns in a caller-supplied private SQLite file prepared via
``prepare_private_sqlite`` (0600 file / 0700 parent; ``:memory:`` supported;
wiring should pass the existing private ``pilot.sqlite3`` so existing backup/
restore snapshots include the tables) with three tables:
- ``pilot_access_review_campaigns``: composite key ``(tenant_id,
  campaign_id)``, unique ``(tenant_id, name)``, generated campaign id ``acr_``
  + 24 hex (optional deterministic ``id_generator`` with collision retry),
  bounded lowercase name, designated clean ``reviewer`` actor, raw state in
  ``open``/``completed``, finite deadline ``due_at``, ``created_at``/
  ``created_by`` and completion metadata ``completed_at``/``completed_by``.
- ``pilot_access_review_items``: immutable per-campaign subject users/roles
  snapshot keyed ``(tenant_id, campaign_id, subject_id)`` with role restricted
  to the existing tenant_auth roles ``admin``/``member`` and nullable final
  decision in ``approve``/``revoke`` plus ``decided_by``/``decided_at``.
  SQLite triggers abort DELETE and abort any item UPDATE except setting a
  pending subject decision while subject/campaign/role identifiers stay
  identical, so snapshot identities/roles and final decisions are tamper-
  resistant and decisions are final.
- ``pilot_access_review_events``: append-only chronological audit history
  (SQLite no-update/no-delete triggers) with tenant/campaign/subject/action/
  actor/at and safe structural JSON detail for actions ``campaign_created``,
  ``subject_approved``, ``subject_revoked`` and ``campaign_completed``. No
  passwords, session tokens, emails, free-text notes or secret values are
  accepted, generated, stored, logged or echoed.

Public contract:
- ``create_campaign(tenant_id, name, *, reviewer, subjects, due_at, actor)``
  validates clean identifiers, lowercase name, non-empty ``subjects`` list/
  tuple of mappings containing exactly ``subject_id`` and ``role`` (unique
  subject_ids, role in ``admin``/``member``, bounded count), finite ``due_at``
  strictly after the injected-clock current time, and an explicit clean actor.
  It creates an ``open`` campaign at version-free stable identity, inserts the
  canonical subject/role snapshot sorted by subject_id data, appends a
  ``campaign_created`` event (counts/role_counts/due_at only) atomically and
  returns the public campaign record. Duplicate own-tenant campaign name
  raises generic ``AccessReviewConflictError`` without echoing the name.
- ``get_campaign(tenant_id, campaign_id)`` returns own-tenant public campaign
  metadata or ``None`` for missing/foreign targets (no existence/name leak).
- ``list_campaigns(tenant_id, *, status=None, limit=200, offset=0)`` returns
  own-tenant public campaigns ordered ``created_at DESC, name ASC,
  campaign_id ASC`` with optional computed-status filter in ``open``/
  ``overdue``/``completed`` and bounded pagination.
- ``list_subjects(tenant_id, campaign_id, *, decision=None, role=None,
  limit=200, offset=0)`` returns the own-tenant subject snapshot ordered
  subject_id ASC with optional decision filter in ``pending``/``approve``/
  ``revoke`` and optional role filter, bounded pagination; missing/foreign
  campaigns return an empty uniform page. ``get_subject(tenant_id,
  campaign_id, subject_id)`` returns one own-tenant subject item or ``None``.
  Public subject keys are ``tenant_id``, ``campaign_id``, ``subject_id``,
  ``role``, ``decision`` (``pending``/``approve``/``revoke``), ``is_decided``,
  ``decided_by``, ``decided_at``.
- ``decide_subject(tenant_id, campaign_id, subject_id, *, decision, actor)``
  validates ``decision`` in ``approve``/``revoke`` and requires ``actor`` to
  equal the campaign's designated ``reviewer`` (any other actor raises
  ``AccessReviewStateError(\"only the assigned reviewer may decide access
  reviews\")`` with no state change). Missing/foreign campaign or subject
  raises fixed generic ``AccessReviewNotFoundError`` without echoing ids/
  tenant/actor. A pending own-tenant subject gets ``decision``/
  ``decided_by=actor``/``decided_at=now`` and a ``subject_approved`` or
  ``subject_revoked`` event in one transaction; a repeated identical decision
  is an idempotent replay (``changed: False``, no new event/timestamp);
  changing an already-decided subject raises
  ``AccessReviewStateError(\"access review decision is final\")``; a completed
  campaign cannot accept pending decisions. When the last pending subject is
  decided, the campaign atomically transitions ``open -> completed`` with
  ``completed_at=now``/``completed_by=actor`` and appends a
  ``campaign_completed`` event. Returns
  ``{'subject': <public item>, 'campaign': <public campaign>, 'changed': bool,
  'campaign_completed': bool}`` where ``campaign_completed`` is True only when
  this call completed the campaign.
- Overdue detection uses the injected clock against the campaign deadline:
  public campaign ``status`` is ``completed`` when raw state is completed,
  otherwise ``overdue`` when ``now > due_at`` (exact ``now == due_at`` is still
  ``open``) and ``open`` before that. Public campaign fields also include
  ``is_overdue``/``is_completed``/``completed_late`` (completed_at > due_at)/
  ``subject_count``/``due_at``/``created_at``/``created_by``/``completed_at``/
  ``completed_by``/``reviewer``/``name``/``tenant_id``/``campaign_id``. No
  background job mutates overdue rows; expiry/overdue is computed on read
  from the injected clock.
- ``completion_summary(tenant_id, campaign_id)`` returns deterministic
  counts/metadata for an own-tenant campaign: total subjects, approved/
  revoked/pending/decided counts, deterministic ``completion_percent``
  (decided * 100.0 / total rounded to 2 decimals), role_counts and
  pending_role_counts with fixed ``admin``/``member`` keys, computed status/
  overdue/completed_late flags, due/created/completed timestamps and actors.
  Missing/foreign campaigns raise generic not-found without leaks.
- ``list_events(tenant_id, *, campaign_id=None, limit=200, offset=0)``
  returns own-tenant chronological append-only campaign history with optional
  campaign filter and bounded pagination; events contain only structural
  counts/roles/decisions/timestamps/actors, never subject PII or secrets.

Strict tenant isolation: every campaign/item/event query and mutation filters
by ``tenant_id``; same campaign names and same generated campaign ids may
exist independently in different tenants, foreign/missing reads return
``None``/empty/not-found generically, and all errors are fixed secret-free
messages that never echo raw input, ids, tenant, actor, subject, due dates or
other caller values. Unknown keyword arguments are rejected by Python
signatures and never stored. Clock/generator/storage failures fail closed with
fixed secret-free errors; files are private 0700/0600 and persist across
reopen. Synthetic tests only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

CAMPAIGNS_TABLE = 'pilot_access_review_campaigns'
ITEMS_TABLE = 'pilot_access_review_items'
EVENTS_TABLE = 'pilot_access_review_events'
CAMPAIGN_ID_PREFIX = 'acr_'
CAMPAIGN_ID_BYTES = 12
CAMPAIGN_ID_PATTERN = r'^acr_[0-9a-f]{24}$'
_CAMPAIGN_ID_RE = re.compile(CAMPAIGN_ID_PATTERN)
NAME_PATTERN = r'^[a-z][a-z0-9_.-]{0,63}$'
_NAME_RE = re.compile(NAME_PATTERN)
SUBJECT_ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$'
_SUBJECT_ID_RE = re.compile(SUBJECT_ID_PATTERN)
SUBJECT_ROLES = ('admin', 'member')
DECISIONS = ('approve', 'revoke')
DECISION_STATES = ('pending', 'approve', 'revoke')
CAMPAIGN_STATUSES = ('open', 'overdue', 'completed')
RAW_STATES = ('open', 'completed')
EVENT_ACTIONS = (
    'campaign_created', 'subject_approved', 'subject_revoked',
    'campaign_completed',
)
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_LENGTH = 64
MAX_ACTOR_LENGTH = 254
MAX_SUBJECT_ID_LENGTH = 128
MAX_SUBJECTS_PER_CAMPAIGN = 5000
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {CAMPAIGNS_TABLE} (
    tenant_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    name TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','completed')),
    due_at REAL NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    completed_at REAL,
    completed_by TEXT,
    PRIMARY KEY(tenant_id, campaign_id),
    UNIQUE(tenant_id, name)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_review_campaigns_tenant
    ON {CAMPAIGNS_TABLE}(tenant_id, created_at DESC, name ASC, campaign_id);
CREATE TABLE IF NOT EXISTS {ITEMS_TABLE} (
    tenant_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','member')),
    decision TEXT CHECK(decision IN ('approve','revoke')),
    decided_by TEXT,
    decided_at REAL,
    PRIMARY KEY(tenant_id, campaign_id, subject_id),
    FOREIGN KEY(tenant_id, campaign_id)
        REFERENCES {CAMPAIGNS_TABLE}(tenant_id, campaign_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_review_items_tenant
    ON {ITEMS_TABLE}(tenant_id, campaign_id, subject_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    subject_id TEXT,
    action TEXT NOT NULL CHECK(action IN (
        'campaign_created', 'subject_approved', 'subject_revoked',
        'campaign_completed')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_review_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_campaigns_no_delete
    BEFORE DELETE ON {CAMPAIGNS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'access review campaigns are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_campaigns_complete_only
    BEFORE UPDATE ON {CAMPAIGNS_TABLE}
    WHEN NOT (
        OLD.state = 'open' AND NEW.state = 'completed'
        AND NEW.tenant_id = OLD.tenant_id
        AND NEW.campaign_id = OLD.campaign_id
        AND NEW.name = OLD.name
        AND NEW.reviewer = OLD.reviewer
        AND NEW.due_at = OLD.due_at
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
    )
    BEGIN SELECT RAISE(ABORT, 'access review campaigns are immutable except completion'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_items_no_delete
    BEFORE DELETE ON {ITEMS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'access review subject snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_items_pending_only
    BEFORE UPDATE ON {ITEMS_TABLE}
    WHEN NOT (
        OLD.decision IS NULL AND NEW.decision IS NOT NULL
        AND NEW.tenant_id = OLD.tenant_id
        AND NEW.campaign_id = OLD.campaign_id
        AND NEW.subject_id = OLD.subject_id
        AND NEW.role = OLD.role
    )
    BEGIN SELECT RAISE(ABORT, 'access review subject snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'access review events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_review_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'access review events are append-only'); END;
"""


class AccessReviewError(ValueError):
    """Safe base error for pilot access-review campaign operations."""


class AccessReviewValidationError(AccessReviewError):
    """Invalid identifier/name/snapshot/deadline/query input (no raw echo)."""


class AccessReviewConflictError(AccessReviewValidationError):
    """Duplicate subject snapshot id or duplicate own-tenant campaign name."""


class AccessReviewNotFoundError(AccessReviewError):
    """Generic own-tenant campaign/subject not-found (foreign/missing alike)."""


class AccessReviewStateError(AccessReviewError):
    """Requested decision/completion transition is not allowed."""


class AccessReviewStorageError(AccessReviewError):
    """Private access-review storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise AccessReviewValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise AccessReviewValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value, label):
    return _clean_text(value, label, MAX_ACTOR_LENGTH)


def _clean_name(value):
    if (not isinstance(value, str) or len(value) > MAX_NAME_LENGTH
            or not _NAME_RE.fullmatch(value)):
        raise AccessReviewValidationError("name is invalid")
    return value


def _clean_campaign_id(value):
    if not isinstance(value, str) or not _CAMPAIGN_ID_RE.fullmatch(value):
        raise AccessReviewValidationError("campaign_id is invalid")
    return value


def _clean_subject_id(value):
    if (not isinstance(value, str) or len(value) > MAX_SUBJECT_ID_LENGTH
            or not _SUBJECT_ID_RE.fullmatch(value)):
        raise AccessReviewValidationError("subject_id is invalid")
    return value


def _clean_role(value):
    if not isinstance(value, str) or value not in SUBJECT_ROLES:
        raise AccessReviewValidationError(
            "role must be one of: " + ", ".join(SUBJECT_ROLES))
    return value


def _clean_decision(value):
    if not isinstance(value, str) or value not in DECISIONS:
        raise AccessReviewValidationError(
            "decision must be one of: " + ", ".join(DECISIONS))
    return value


def _clean_decision_filter(value):
    if not isinstance(value, str) or value not in DECISION_STATES:
        raise AccessReviewValidationError(
            "decision filter must be one of: " + ", ".join(DECISION_STATES))
    return value


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in CAMPAIGN_STATUSES:
        raise AccessReviewValidationError(
            "status must be one of: " + ", ".join(CAMPAIGN_STATUSES))
    return value


def _clean_due_at(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AccessReviewValidationError("due_at must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise AccessReviewValidationError(
            "due_at must be a finite number") from None
    if not math.isfinite(number):
        raise AccessReviewValidationError("due_at must be a finite number")
    return number


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise AccessReviewValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise AccessReviewValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _clean_subjects(subjects):
    if not isinstance(subjects, (list, tuple)) or not subjects:
        raise AccessReviewValidationError(
            "subjects must be a non-empty list of subject objects")
    if len(subjects) > MAX_SUBJECTS_PER_CAMPAIGN:
        raise AccessReviewValidationError(
            "subjects contains too many entries")
    cleaned = {}
    for entry in subjects:
        if (not isinstance(entry, Mapping)
                or set(entry.keys()) != {'subject_id', 'role'}):
            raise AccessReviewValidationError(
                "subjects entries must contain only subject_id and role")
        subject_id = _clean_subject_id(entry['subject_id'])
        role = _clean_role(entry['role'])
        if subject_id in cleaned:
            raise AccessReviewConflictError(
                "subjects contains duplicate subject_id entries")
        cleaned[subject_id] = role
    return [(subject_id, cleaned[subject_id])
            for subject_id in sorted(cleaned)]


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AccessReviewError("access review clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise AccessReviewError("access review clock is invalid") from None
    if not math.isfinite(number):
        raise AccessReviewError("access review clock is invalid")
    return number


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotAccessReviewRegistry:
    """Private SQLite-backed tenant-scoped access-review campaign registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise AccessReviewValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise AccessReviewValidationError(
                'id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise AccessReviewStorageError(
                'access review storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise AccessReviewStorageError(
                'access review storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise AccessReviewError(
                "access review clock is invalid") from None
        return _coerce_clock(value)

    def _new_campaign_id(self):
        if self._id_generator is None:
            return CAMPAIGN_ID_PREFIX + secrets.token_hex(CAMPAIGN_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise AccessReviewError(
                "access review id generator is invalid") from None
        if isinstance(value, bool) or not isinstance(value, str) or not _CAMPAIGN_ID_RE.fullmatch(value):
            raise AccessReviewError(
                "access review id generator is invalid")
        return value

    @staticmethod
    def _public_item(row):
        stored = row['decision']
        if stored not in (None, 'approve', 'revoke'):
            raise AccessReviewStorageError(
                'access review storage unavailable')
        decision = 'pending' if stored is None else stored
        if row['role'] not in SUBJECT_ROLES:
            raise AccessReviewStorageError(
                'access review storage unavailable')
        return {
            'tenant_id': row['tenant_id'],
            'campaign_id': row['campaign_id'],
            'subject_id': row['subject_id'],
            'role': row['role'],
            'decision': decision,
            'is_decided': stored is not None,
            'decided_by': row['decided_by'],
            'decided_at': row['decided_at'],
        }

    @staticmethod
    def _public_campaign(row, subject_count, now):
        if row['state'] not in RAW_STATES or row['state'] not in (
                'open', 'completed'):
            raise AccessReviewStorageError(
                'access review storage unavailable')
        if row['state'] == 'completed':
            status = 'completed'
        elif now > row['due_at']:
            status = 'overdue'
        else:
            status = 'open'
        completed_at = row['completed_at']
        completed_late = bool(
            row['state'] == 'completed' and completed_at is not None
            and completed_at > row['due_at'])
        return {
            'campaign_id': row['campaign_id'],
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'reviewer': row['reviewer'],
            'status': status,
            'is_overdue': status == 'overdue',
            'is_completed': status == 'completed',
            'completed_late': completed_late,
            'due_at': row['due_at'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'completed_at': completed_at,
            'completed_by': row['completed_by'],
            'subject_count': int(subject_count),
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise AccessReviewStorageError(
                'access review storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'campaign_id': row['campaign_id'],
            'subject_id': row['subject_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, campaign_id, subject_id, action,
                             actor, at, detail):
        try:
            self._db.execute(
                "INSERT INTO " + EVENTS_TABLE +
                "(tenant_id,campaign_id,subject_id,action,actor,at,detail)"
                " VALUES(?,?,?,?,?,?,?)",
                (tenant_id, campaign_id, subject_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise AccessReviewStorageError(
                'access review storage unavailable') from None

    def _fetch_campaign_locked(self, tenant_id, campaign_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + CAMPAIGNS_TABLE +
                " WHERE tenant_id=? AND campaign_id=?",
                (tenant_id, campaign_id)).fetchone()
        except sqlite3.Error:
            raise AccessReviewStorageError(
                'access review storage unavailable') from None

    def _fetch_item_locked(self, tenant_id, campaign_id, subject_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + ITEMS_TABLE +
                " WHERE tenant_id=? AND campaign_id=? AND subject_id=?",
                (tenant_id, campaign_id, subject_id)).fetchone()
        except sqlite3.Error:
            raise AccessReviewStorageError(
                'access review storage unavailable') from None

    def _subject_count_locked(self, tenant_id, campaign_id):
        try:
            row = self._db.execute(
                "SELECT COUNT(*) FROM " + ITEMS_TABLE +
                " WHERE tenant_id=? AND campaign_id=?",
                (tenant_id, campaign_id)).fetchone()
        except sqlite3.Error:
            raise AccessReviewStorageError(
                'access review storage unavailable') from None
        return int(row[0])

    def _summarise_items_locked(self, tenant_id, campaign_id):
        try:
            rows = self._db.execute(
                "SELECT role, decision, COUNT(*) AS n FROM " + ITEMS_TABLE +
                " WHERE tenant_id=? AND campaign_id=?"
                " GROUP BY role, decision", (tenant_id, campaign_id)).fetchall()
        except sqlite3.Error:
            raise AccessReviewStorageError(
                'access review storage unavailable') from None
        role_counts = {'admin': 0, 'member': 0}
        pending_role_counts = {'admin': 0, 'member': 0}
        approved = 0
        revoked = 0
        pending = 0
        total = 0
        for row in rows:
            role = row['role']
            if role not in SUBJECT_ROLES:
                raise AccessReviewStorageError(
                    'access review storage unavailable')
            count = int(row['n'])
            decision = row['decision']
            if decision not in (None, 'approve', 'revoke'):
                raise AccessReviewStorageError(
                    'access review storage unavailable')
            total += count
            role_counts[role] += count
            if decision == 'approve':
                approved += count
            elif decision == 'revoke':
                revoked += count
            elif decision is None:
                pending += count
                pending_role_counts[role] += count
        return {
            'total': total,
            'approved': approved,
            'revoked': revoked,
            'pending': pending,
            'role_counts': role_counts,
            'pending_role_counts': pending_role_counts,
        }

    def create_campaign(self, tenant_id, name, *, reviewer, subjects, due_at,
                        actor):
        """Create one own-tenant open access-review campaign + subject snapshot."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        reviewer = _clean_actor(reviewer, "reviewer")
        actor = _clean_actor(actor, "actor")
        snapshot = _clean_subjects(subjects)
        due = _clean_due_at(due_at)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            if due <= now:
                raise AccessReviewValidationError(
                    "due_at must be after current time")
            role_counts = {'admin': 0, 'member': 0}
            for _subject_id, role in snapshot:
                role_counts[role] += 1
            created_detail = {
                'subject_count': len(snapshot),
                'role_counts': role_counts,
                'due_at': due,
            }
            for _attempt in range(5):
                campaign_id = self._new_campaign_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    existing = self._db.execute(
                        "SELECT 1 FROM " + CAMPAIGNS_TABLE +
                        " WHERE tenant_id=? AND name=?", (tenant_id, name)
                    ).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise AccessReviewConflictError(
                            "access review campaign name already exists for this tenant")
                    self._db.execute(
                        "INSERT INTO " + CAMPAIGNS_TABLE +
                        "(tenant_id,campaign_id,name,reviewer,state,due_at,"
                        "created_at,created_by,completed_at,completed_by)"
                        " VALUES(?,?,?,?,'open',?,?,?,NULL,NULL)",
                        (tenant_id, campaign_id, name, reviewer, due, now,
                         actor))
                    for subject_id, role in snapshot:
                        self._db.execute(
                            "INSERT INTO " + ITEMS_TABLE +
                            "(tenant_id,campaign_id,subject_id,role,decision,"
                            "decided_by,decided_at) VALUES(?,?,?,?,NULL,NULL,NULL)",
                            (tenant_id, campaign_id, subject_id, role))
                    self._append_event_locked(
                        tenant_id, campaign_id, None, "campaign_created",
                        actor, now, created_detail)
                    row = self._fetch_campaign_locked(tenant_id, campaign_id)
                    self._db.commit()
                except AccessReviewConflictError:
                    raise
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise AccessReviewStorageError(
                        'access review storage unavailable') from None
                return self._public_campaign(row, len(snapshot), now)
        raise AccessReviewStorageError(
            'Could not allocate access review campaign id')

    def get_campaign(self, tenant_id, campaign_id):
        """Return own-tenant public campaign metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        campaign_id = _clean_campaign_id(campaign_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_campaign_locked(tenant_id, campaign_id)
            if row is None:
                return None
            count = self._subject_count_locked(tenant_id, campaign_id)
            return self._public_campaign(row, count, now)

    def list_campaigns(self, tenant_id, *, status=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant campaigns newest-first with computed status filter."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + CAMPAIGNS_TABLE +
                    " WHERE tenant_id=?"
                    " ORDER BY created_at DESC, name ASC, campaign_id ASC",
                    (tenant_id,)).fetchall()
                counts = {
                    row['campaign_id']: int(row['n']) for row in
                    self._db.execute(
                        "SELECT campaign_id, COUNT(*) AS n FROM " + ITEMS_TABLE +
                        " WHERE tenant_id=? GROUP BY campaign_id",
                        (tenant_id,)).fetchall()
                }
            except sqlite3.Error:
                raise AccessReviewStorageError(
                    'access review storage unavailable') from None
            items = [self._public_campaign(
                row, counts.get(row['campaign_id'], 0), now) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_subjects(self, tenant_id, campaign_id, *, decision=None, role=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant subject snapshot/decisions sorted subject_id ASC."""
        tenant_id = _clean_tenant_id(tenant_id)
        campaign_id = _clean_campaign_id(campaign_id)
        if decision is not None:
            decision = _clean_decision_filter(decision)
        if role is not None:
            role = _clean_role(role)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + ITEMS_TABLE +
                    " WHERE tenant_id=? AND campaign_id=?"
                    " ORDER BY subject_id ASC",
                    (tenant_id, campaign_id)).fetchall()
            except sqlite3.Error:
                raise AccessReviewStorageError(
                    'access review storage unavailable') from None
            items = [self._public_item(row) for row in rows]
            if decision is not None:
                items = [item for item in items
                         if item['decision'] == decision]
            if role is not None:
                items = [item for item in items if item['role'] == role]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def get_subject(self, tenant_id, campaign_id, subject_id):
        """Return one own-tenant subject snapshot item or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        campaign_id = _clean_campaign_id(campaign_id)
        subject_id = _clean_subject_id(subject_id)
        with self._lock:
            self._require_open()
            row = self._fetch_item_locked(tenant_id, campaign_id, subject_id)
            return None if row is None else self._public_item(row)

    def decide_subject(self, tenant_id, campaign_id, subject_id, *, decision,
                       actor):
        """Record reviewer's final approve/revoke decision for one subject."""
        tenant_id = _clean_tenant_id(tenant_id)
        campaign_id = _clean_campaign_id(campaign_id)
        subject_id = _clean_subject_id(subject_id)
        decision = _clean_decision(decision)
        actor = _clean_actor(actor, "actor")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                self._db.execute("BEGIN IMMEDIATE")
                campaign = self._fetch_campaign_locked(
                    tenant_id, campaign_id)
                if campaign is None:
                    raise AccessReviewNotFoundError(
                        "Access review campaign not found")
                if actor != campaign['reviewer']:
                    raise AccessReviewStateError(
                        "only the assigned reviewer may decide access reviews")
                item = self._fetch_item_locked(
                    tenant_id, campaign_id, subject_id)
                if item is None:
                    raise AccessReviewNotFoundError(
                        "Access review subject not found")
                count = self._subject_count_locked(tenant_id, campaign_id)
                if item['decision'] is not None:
                    if item['decision'] == decision:
                        self._rollback_quietly()
                        return {
                            'subject': self._public_item(item),
                            'campaign': self._public_campaign(
                                campaign, count, now),
                            'changed': False,
                            'campaign_completed': False,
                        }
                    raise AccessReviewStateError(
                        "access review decision is final")
                if campaign['state'] == 'completed':
                    raise AccessReviewStateError(
                        "access review campaign is already completed")
                event_action = ('subject_approved' if decision == 'approve'
                                else 'subject_revoked')
                cursor = self._db.execute(
                    "UPDATE " + ITEMS_TABLE +
                    " SET decision=?, decided_by=?, decided_at=?"
                    " WHERE tenant_id=? AND campaign_id=? AND subject_id=?"
                    " AND decision IS NULL",
                    (decision, actor, now, tenant_id, campaign_id, subject_id))
                if cursor.rowcount != 1:
                    raise AccessReviewStateError(
                        "access review decision is final")
                self._append_event_locked(
                    tenant_id, campaign_id, subject_id, event_action, actor,
                    now, {'role': item['role'], 'decision': decision})
                summary = self._summarise_items_locked(tenant_id, campaign_id)
                completed_now = False
                if summary['pending'] == 0:
                    completion = self._db.execute(
                        "UPDATE " + CAMPAIGNS_TABLE +
                        " SET state='completed', completed_at=?, completed_by=?"
                        " WHERE tenant_id=? AND campaign_id=? AND state='open'",
                        (now, actor, tenant_id, campaign_id))
                    if completion.rowcount == 1:
                        self._append_event_locked(
                            tenant_id, campaign_id, None, "campaign_completed",
                            actor, now,
                            {'total_subjects': summary['total'],
                             'approved_count': summary['approved'],
                             'revoked_count': summary['revoked']})
                        completed_now = True
                updated_item = self._fetch_item_locked(
                    tenant_id, campaign_id, subject_id)
                updated_campaign = self._fetch_campaign_locked(
                    tenant_id, campaign_id)
                self._db.commit()
            except AccessReviewError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AccessReviewStorageError(
                    'access review storage unavailable') from None
            return {
                'subject': self._public_item(updated_item),
                'campaign': self._public_campaign(
                    updated_campaign, summary['total'], now),
                'changed': True,
                'campaign_completed': completed_now,
            }

    def completion_summary(self, tenant_id, campaign_id):
        """Return deterministic counts/status completion summary for one campaign."""
        tenant_id = _clean_tenant_id(tenant_id)
        campaign_id = _clean_campaign_id(campaign_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            campaign = self._fetch_campaign_locked(tenant_id, campaign_id)
            if campaign is None:
                raise AccessReviewNotFoundError(
                    "Access review campaign not found")
            summary = self._summarise_items_locked(tenant_id, campaign_id)
            public = self._public_campaign(
                campaign, summary['total'], now)
            decided = summary['approved'] + summary['revoked']
            percent = (round(decided * 100.0 / summary['total'], 2)
                       if summary['total'] else 0.0)
            return {
                'tenant_id': tenant_id,
                'campaign_id': campaign_id,
                'name': campaign['name'],
                'reviewer': campaign['reviewer'],
                'status': public['status'],
                'is_overdue': public['is_overdue'],
                'is_completed': public['is_completed'],
                'completed_late': public['completed_late'],
                'total_subjects': summary['total'],
                'approved_count': summary['approved'],
                'revoked_count': summary['revoked'],
                'pending_count': summary['pending'],
                'decided_count': decided,
                'completion_percent': percent,
                'role_counts': summary['role_counts'],
                'pending_role_counts': summary['pending_role_counts'],
                'due_at': campaign['due_at'],
                'created_at': campaign['created_at'],
                'completed_at': campaign['completed_at'],
                'completed_by': campaign['completed_by'],
            }

    def list_events(self, tenant_id, *, campaign_id=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if campaign_id is not None:
            campaign_id = _clean_campaign_id(campaign_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if campaign_id is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? ORDER BY event_id ASC"
                        " LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? AND campaign_id=?"
                        " ORDER BY event_id ASC LIMIT ? OFFSET ?",
                        (tenant_id, campaign_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise AccessReviewStorageError(
                    'access review storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


__all__ = [
    "AccessReviewConflictError",
    "AccessReviewError",
    "AccessReviewNotFoundError",
    "AccessReviewStateError",
    "AccessReviewStorageError",
    "AccessReviewValidationError",
    "CAMPAIGNS_TABLE",
    "CAMPAIGN_ID_PATTERN",
    "CAMPAIGN_STATUSES",
    "DECISIONS",
    "DECISION_STATES",
    "DEFAULT_QUERY_LIMIT",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "ITEMS_TABLE",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_SUBJECTS_PER_CAMPAIGN",
    "NAME_PATTERN",
    "PilotAccessReviewRegistry",
    "RAW_STATES",
    "SUBJECT_ID_PATTERN",
    "SUBJECT_ROLES",
]

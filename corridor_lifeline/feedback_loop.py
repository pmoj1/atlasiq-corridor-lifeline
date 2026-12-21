"""Tenant-scoped customer feedback backend (A290).

This module holds the validation, status-workflow rules and SQLite storage for
customer feedback submitted from the pilot dashboard. It is deliberately
stdlib-only and tenant-scoped at every query boundary:

* ``tenant_id`` and ``actor`` are supplied by the service layer from the
  authenticated pilot session only; values in request bodies are ignored.
* every read/update query filters by the session ``tenant_id``, and missing
  and foreign identifiers return the same result so callers cannot probe
  another tenant's feedback.
* the matching ``pilot_feedback`` table lives in the existing private
  ``pilot.sqlite3`` database so existing backup/restore sets include feedback
  without adding a new file to the deployment surface.
* status changes only move forward through ``new -> triaged -> actioned ->
  closed`` (a non-closed item may also be closed directly); closed items are
  terminal.

Synthetic data only in tests; no network, email, provider or deployment work.
"""
from datetime import datetime, timezone
from pathlib import Path
import secrets
import sqlite3
import threading

from .tenant_auth import prepare_private_sqlite

FEEDBACK_STATUSES = ('new', 'triaged', 'actioned', 'closed')
FEEDBACK_CATEGORIES = ('bug', 'feature', 'improvement', 'question', 'other')
FEEDBACK_TRANSITIONS = {
    'new': frozenset({'triaged', 'closed'}),
    'triaged': frozenset({'actioned', 'closed'}),
    'actioned': frozenset({'closed'}),
    'closed': frozenset(),
}
MAX_FEEDBACK_MESSAGE = 4000
MAX_FEEDBACK_TITLE = 200
MAX_FEEDBACK_ID = 128
MAX_FEEDBACK_LIST_LIMIT = 500
MAX_FEEDBACK_LIST_OFFSET = 100000
DEFAULT_MAX_FEEDBACK_PER_TENANT = 5000
DEFAULT_MAX_FEEDBACK_BYTES_PER_TENANT = 8 * 1024 * 1024


class FeedbackQuotaExceeded(Exception):
    """A per-tenant feedback row/byte cap would be exceeded; nothing was written."""


class FeedbackInvalidTransition(Exception):
    """A requested status change is not allowed from the current status."""

    def __init__(self, current, requested):
        super().__init__(f'Invalid feedback status transition: {current} -> {requested}')
        self.current = current
        self.requested = requested


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _has_forbidden_control(value, *, allow_multiline):
    for char in value:
        code = ord(char)
        if code == 127:
            return True
        if code < 32 and not (allow_multiline and char in '\n\r\t'):
            return True
    return False


def validate_feedback_submission(body):
    """Validate a feedback submission and return ``(normalized, errors)``.

    Unknown fields (including caller-supplied ``tenant_id``, ``actor`` or
    ``status``) are intentionally ignored; the service always derives tenant,
    actor and initial status from trusted server state. Error messages are
    static and never echo submitted text.
    """
    errors = []
    if not isinstance(body, dict):
        return None, ['Request body must be a JSON object']

    category = body.get('category')
    if not isinstance(category, str) or category not in FEEDBACK_CATEGORIES:
        errors.append('category must be one of: ' + ', '.join(FEEDBACK_CATEGORIES))

    message = body.get('message')
    normalized_message = None
    if not isinstance(message, str):
        errors.append('message is required')
    else:
        normalized_message = message.strip()
        if not normalized_message:
            errors.append('message is required')
        elif len(normalized_message) > MAX_FEEDBACK_MESSAGE:
            errors.append(
                f'message must be {MAX_FEEDBACK_MESSAGE} characters or fewer')
        elif _has_forbidden_control(normalized_message, allow_multiline=True):
            errors.append('message contains unsupported control characters')

    title = body.get('title', '')
    normalized_title = ''
    if title is None:
        title = ''
    if not isinstance(title, str):
        errors.append('title must be a string')
    else:
        normalized_title = title.strip()
        if len(normalized_title) > MAX_FEEDBACK_TITLE:
            errors.append(
                f'title must be {MAX_FEEDBACK_TITLE} characters or fewer')
        elif _has_forbidden_control(normalized_title, allow_multiline=False):
            errors.append('title contains unsupported control characters')

    if errors:
        return None, errors
    return {
        'category': category,
        'title': normalized_title,
        'message': normalized_message,
    }, []


def validate_feedback_status(value):
    """Return a static validation error message for an invalid status, else None."""
    if not isinstance(value, str) or value not in FEEDBACK_STATUSES:
        return 'status must be one of: ' + ', '.join(FEEDBACK_STATUSES)
    return None


class FeedbackStore:
    """SQLite-backed tenant-scoped feedback storage.

    The path may be the existing ``pilot.sqlite3`` file (sharing the backup
    set) or ``:memory:`` for isolated unit tests.
    """

    def __init__(self, path, *,
                 max_feedback_per_tenant=DEFAULT_MAX_FEEDBACK_PER_TENANT,
                 max_bytes_per_tenant=DEFAULT_MAX_FEEDBACK_BYTES_PER_TENANT):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self.max_feedback_per_tenant = int(max_feedback_per_tenant)
        self.max_bytes_per_tenant = int(max_bytes_per_tenant)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        if not self._memory:
            self._db.execute('PRAGMA busy_timeout=5000')
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS pilot_feedback ("
                " id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,"
                " category TEXT NOT NULL, title TEXT NOT NULL,"
                " message TEXT NOT NULL, status TEXT NOT NULL,"
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
                " actor TEXT NOT NULL, updated_by TEXT NOT NULL);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_feedback_tenant"
                " ON pilot_feedback(tenant_id, created_at);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_feedback_tenant_status"
                " ON pilot_feedback(tenant_id, status, category);")
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _record(row):
        return {
            'id': row['id'],
            'tenant_id': row['tenant_id'],
            'category': row['category'],
            'title': row['title'],
            'message': row['message'],
            'status': row['status'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'actor': row['actor'],
            'updated_by': row['updated_by'],
        }

    def _usage_locked(self, tenant_id):
        row = self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(title) + LENGTH(message)), 0)"
            " FROM pilot_feedback WHERE tenant_id=?", (tenant_id,)).fetchone()
        return row[0], row[1]

    def create_feedback(self, tenant_id, feedback, *, actor):
        """Store one validated feedback item for the session tenant."""
        if not tenant_id or not actor:
            raise ValueError('Tenant and authenticated actor are required')
        if not isinstance(feedback, dict):
            raise ValueError('Validated feedback is required')
        category = feedback.get('category')
        title = feedback.get('title', '')
        message = feedback.get('message')
        if category not in FEEDBACK_CATEGORIES:
            raise ValueError('Invalid feedback category')
        if not isinstance(title, str) or len(title) > MAX_FEEDBACK_TITLE:
            raise ValueError('Invalid feedback title')
        if not isinstance(message, str) or not 0 < len(message) <= MAX_FEEDBACK_MESSAGE:
            raise ValueError('Invalid feedback message')
        feedback_id = 'fb_' + secrets.token_hex(12)
        now = _stamp()
        incoming_bytes = len(title) + len(message)
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count, used_bytes = self._usage_locked(tenant_id)
                if (count + 1 > self.max_feedback_per_tenant
                        or used_bytes + incoming_bytes > self.max_bytes_per_tenant):
                    raise FeedbackQuotaExceeded(
                        'Feedback storage quota reached; no feedback saved')
                self._db.execute(
                    "INSERT INTO pilot_feedback(id,tenant_id,category,title,message,"
                    " status,created_at,updated_at,actor,updated_by)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (feedback_id, tenant_id, category, title, message, 'new',
                     now, now, actor, actor))
                row = self._db.execute(
                    "SELECT * FROM pilot_feedback WHERE id=? AND tenant_id=?",
                    (feedback_id, tenant_id)).fetchone()
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return self._record(row)

    def get_feedback(self, tenant_id, feedback_id):
        """Return one own-tenant feedback item, or None for missing/foreign ids."""
        if not tenant_id or not isinstance(feedback_id, str) or not feedback_id:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM pilot_feedback WHERE id=? AND tenant_id=?",
                (feedback_id, tenant_id)).fetchone()
        return self._record(row) if row else None

    def list_feedback(self, tenant_id, *, status=None, category=None,
                      limit=100, offset=0):
        """List own-tenant feedback newest first with optional exact filters."""
        if status is not None and status not in FEEDBACK_STATUSES:
            raise ValueError('Invalid feedback status filter')
        if category is not None and category not in FEEDBACK_CATEGORIES:
            raise ValueError('Invalid feedback category filter')
        limit = max(1, min(int(limit), MAX_FEEDBACK_LIST_LIMIT))
        offset = max(0, min(int(offset), MAX_FEEDBACK_LIST_OFFSET))
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if category is not None:
            clauses.append('category=?')
            params.append(category)
        params.extend([limit, offset])
        query = ("SELECT * FROM pilot_feedback WHERE " + ' AND '.join(clauses)
                 + " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?")
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [self._record(row) for row in rows]

    def update_feedback_status(self, tenant_id, feedback_id, new_status, *, actor):
        """Advance own-tenant feedback status; None if missing/foreign.

        Raises ``ValueError`` for an unknown status value and
        ``FeedbackInvalidTransition`` for a disallowed workflow transition.
        The transaction rolls back so nothing changes on either rejection.
        """
        if not tenant_id or not actor:
            raise ValueError('Tenant and authenticated actor are required')
        if validate_feedback_status(new_status) is not None:
            raise ValueError('Invalid feedback status')
        if not isinstance(feedback_id, str) or not feedback_id:
            return None
        now = _stamp()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._db.execute(
                    "SELECT * FROM pilot_feedback WHERE id=? AND tenant_id=?",
                    (feedback_id, tenant_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    return None
                current = row['status']
                if new_status not in FEEDBACK_TRANSITIONS.get(current, frozenset()):
                    self._db.rollback()
                    raise FeedbackInvalidTransition(current, new_status)
                self._db.execute(
                    "UPDATE pilot_feedback SET status=?, updated_at=?, updated_by=?"
                    " WHERE id=? AND tenant_id=?",
                    (new_status, now, actor, feedback_id, tenant_id))
                updated = self._db.execute(
                    "SELECT * FROM pilot_feedback WHERE id=? AND tenant_id=?",
                    (feedback_id, tenant_id)).fetchone()
                self._db.commit()
            except FeedbackInvalidTransition:
                raise
            except Exception:
                self._db.rollback()
                raise
        return self._record(updated)

    def summary(self, tenant_id):
        """Aggregate own-tenant counts by status and category only.

        All status/category keys are always present (zero when unused) and no
        tenant identifier, message text or other tenant row is included.
        """
        by_status = {status: 0 for status in FEEDBACK_STATUSES}
        by_category = {category: 0 for category in FEEDBACK_CATEGORIES}
        with self._lock:
            rows = self._db.execute(
                "SELECT status, category, COUNT(*) AS total FROM pilot_feedback"
                " WHERE tenant_id=? GROUP BY status, category", (tenant_id,)).fetchall()
        total = 0
        for row in rows:
            count = int(row['total'])
            total += count
            if row['status'] in by_status:
                by_status[row['status']] += count
            if row['category'] in by_category:
                by_category[row['category']] += count
        return {'total': total, 'by_status': by_status, 'by_category': by_category}

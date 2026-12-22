"""Tenant-scoped pilot shift-handover registry backend (A382, stdlib only).

Audit of existing shift/incident code before adding this module (2026-12-22):
- ``pilot_shift_roster.py`` (A371) stores tenant-scoped synthetic roster shifts
  (driver/site/role labels, absolute start/end instants, same-driver overlap
  rejection, hours calculation and append-only shift-created events). It has
  no handover narrative, outgoing/incoming operator labels, open risks/actions
  list, fuel-status note, acknowledgement or draft/submitted/acknowledged
  lifecycle. This module does not duplicate roster storage, overlap detection
  or hours maths and does not edit A371.
- ``pilot_incidents.py`` (A321) stores tenant incident records with
  severity/state timers and acknowledgement/escalation logic for incidents,
  not operator shift handovers, shift windows, handover summaries/risks/fuel
  notes or incoming-operator acknowledgement. This module does not import or
  edit A321.
- ``pilot_incident_downtime.py`` (A376) stores label-only incident/downtime
  records and computes downtime summaries; it is not a shift handover ledger.
  This module follows its private-SQLite/append-only-trigger pattern without
  editing or duplicating A376.
- Repo-wide grep found no existing shift handover registry and the paths
  ``corridor_lifeline/pilot_shift_handovers.py`` and
  ``tests/test_pilot_shift_handovers.py`` were free on origin. A382 adds ONE
  new standalone module + NEW tests only; no existing file is edited.

Public contract (labels/text only; synthetic/local use; no external calls):
- Constants: ``SHIFT_HANDOVER_FORMAT='atlasiq-pilot-shift-handover'``,
  ``SHIFT_HANDOVER_VERSION=1``, ``RECORDS_TABLE='pilot_shift_handover_records'``,
  ``EVENTS_TABLE='pilot_shift_handover_events'``, ``HANDOVER_ID_PREFIX='hov_'``,
  ``HANDOVER_ID_PATTERN=r'^hov_[0-9a-f]{24}$'``,
  ``HANDOVER_STATUSES=('draft','submitted','acknowledged')`` and
  ``EVENT_ACTIONS=('handover_created','handover_submitted',
  'handover_acknowledged')``.
- ``PilotShiftHandoverRegistry(path, *, now=None, id_generator=None)``
  (aliases ``ShiftHandoverRegistry``/``ShiftHandoverStore``) stores own-tenant
  handovers in private SQLite prepared with ``prepare_private_sqlite`` (0600
  file / 0700 directory; ``:memory:`` supported; context manager; idempotent
  close; future wiring should pass the existing private ``pilot.sqlite3`` so
  existing backup/restore snapshots cover the two tables without adding a new
  database file):
  - ``pilot_shift_handover_records``: composite key
    ``(tenant_id, handover_id)`` with bounded clean labels
    ``outgoing_operator_label``/``incoming_operator_label``/``site_label``,
    UTC microsecond ISO ``shift_start``/``shift_end`` (``shift_end >
    shift_start``), bounded secret-free ``summary``, strict JSON list of
    bounded secret-free ``open_risks`` (open risks/actions notes), optional
    bounded secret-free ``fuel_status_note``, status CHECK
    ``draft``/``submitted``/``acknowledged``, creator/submitter/acknowledger
    actor labels and UTC timestamps, optional ``acknowledgement_note``.
    SQLite triggers reject DELETE and every UPDATE except the legal lifecycle
    transitions ``draft -> submitted`` (setting submitter/timestamp only) and
    ``submitted -> acknowledged`` (setting acknowledger/timestamp/note only)
    while preserving immutable handover content and rejecting backward/illegal
    updates. No pricing/commercial/customer/personal-data columns exist.
  - ``pilot_shift_handover_events``: append-only chronological audit history
    (SQLite no-update/no-delete triggers) for ``handover_created``,
    ``handover_submitted`` and ``handover_acknowledged`` with tenant/handover/
    action/actor/at and safe structural JSON detail only (no raw secret/free
    text echoed into audit detail beyond the validated structural summary).
- ``create_draft(tenant_id, *, outgoing_operator_label,
  incoming_operator_label, site_label, shift_start, shift_end, summary,
  open_risks=None, fuel_status_note=None, created_by=None, handover_id=None,
  at=None)`` validates every field strictly (no raw input echoed; clean
  labels only; bounded secret-free free text; finite timezone-aware shift
  window with ``shift_end > shift_start``; ``open_risks`` a list/tuple of at
  most ``MAX_OPEN_RISKS`` non-empty bounded secret-free strings), generates a
  ``hov_`` + 24 hex id (optional deterministic ``id_generator(prefix)`` with
  bounded collision retry; explicit duplicate in the same tenant raises
  ``ShiftHandoverConflictError`` with no mutation), and atomically inserts a
  ``draft`` record plus one ``handover_created`` event. Same ids/labels may
  exist independently in different tenants. No delete method exists.
- ``submit_handover(tenant_id, handover_id, *, submitted_by, at=None)``
  (alias ``submit``) accepts only an own-tenant ``draft`` record, requires the
  bounded secret-free ``submitted_by`` label to match the stored
  ``outgoing_operator_label`` after trim/casefold comparison (otherwise
  ``ShiftHandoverOperatorError('Submitting operator must match the outgoing
  operator')``), requires the submission timestamp not to precede
  ``created_at``, moves status to ``submitted`` with submitter/timestamp,
  increments nothing else and appends one ``handover_submitted`` event
  atomically. Repeated/illegal transitions raise fixed state errors with no
  mutation; foreign/missing ids raise the same generic
  ``ShiftHandoverNotFoundError('Shift handover not found')``.
- ``acknowledge_handover(tenant_id, handover_id, *, acknowledged_by,
  note=None, at=None)`` (alias ``acknowledge``) accepts only an own-tenant
  ``submitted`` record, requires the bounded secret-free ``acknowledged_by``
  label to match the stored ``incoming_operator_label`` after casefold
  comparison (otherwise ``ShiftHandoverOperatorError('Acknowledging operator
  must match the incoming operator')``), validates optional bounded
  secret-free ``note``, requires the acknowledgement timestamp not to precede
  ``submitted_at``, moves status to ``acknowledged`` with acknowledger/
  timestamp/note and appends one ``handover_acknowledged`` event atomically.
  Acknowledgement before submission raises a fixed state error; repeat
  acknowledgement raises a fixed state error; foreign/missing ids raise the
  generic not-found error; all failed attempts roll back with no mutation or
  event.
- ``get_handover(tenant_id, handover_id)`` returns the own-tenant public
  record or ``None`` for missing/foreign ids. Public keys are ``handover_id``,
  ``tenant_id``, ``outgoing_operator_label``, ``incoming_operator_label``,
  ``site_label``, ``shift_start``, ``shift_end``, ``summary``, ``open_risks``,
  ``fuel_status_note``, ``status``, ``created_by``, ``created_at``,
  ``submitted_by``, ``submitted_at``, ``acknowledged_by``,
  ``acknowledged_at``, ``acknowledgement_note``.
- ``list_handovers(tenant_id, *, site_label=None, status=None,
  outgoing_operator_label=None, incoming_operator_label=None, limit=200,
  offset=0)`` returns own-tenant records ordered ``created_at DESC,
  handover_id DESC`` with validated optional filters and strict pagination
  (``{'items': [...], 'count': n}``; limit 1..500, offset 0..100000).
- ``list_events(tenant_id, *, handover_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events with optional validated filters and
  strict pagination; event keys are ``event_id``, ``tenant_id``,
  ``handover_id``, ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every read/mutation/event query filters by
  ``tenant_id``; foreign/missing ids are indistinguishable; same ids/labels
  can exist independently across tenants; all validation/conflict/state/
  operator/not-found/storage/clock/id-generator errors are fixed bounded
  secret-free messages that never echo raw inputs, ids, tenant, labels, text,
  secrets, clock values or storage paths. Injected clock accepts aware
  datetime/ISO-8601/epoch seconds normalized to UTC microseconds; bad clocks
  fail closed. Imports only stdlib plus ``prepare_private_sqlite`` from
  ``tenant_auth.py``. No email, network, provider, payment, deployment or
  external calls are performed. Synthetic tests only; **NOT YET READY FOR
  PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

SHIFT_HANDOVER_FORMAT = 'atlasiq-pilot-shift-handover'
SHIFT_HANDOVER_VERSION = 1
RECORDS_TABLE = 'pilot_shift_handover_records'
EVENTS_TABLE = 'pilot_shift_handover_events'
HANDOVER_ID_PREFIX = 'hov_'
HANDOVER_ID_BYTES = 12
HANDOVER_ID_PATTERN = r'^hov_[0-9a-f]{24}$'
_HANDOVER_ID_RE = re.compile(HANDOVER_ID_PATTERN)
HANDOVER_STATUSES = ('draft', 'submitted', 'acknowledged')
EVENT_ACTIONS = (
    'handover_created',
    'handover_submitted',
    'handover_acknowledged',
)
MAX_TENANT_ID_LENGTH = 200
MAX_OPERATOR_LABEL_LENGTH = 128
MAX_SITE_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_SUMMARY_LENGTH = 2000
MAX_FUEL_STATUS_NOTE_LENGTH = 1000
MAX_ACK_NOTE_LENGTH = 1000
MAX_RISK_ITEM_LENGTH = 400
MAX_OPEN_RISKS = 20
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5

_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]*$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|'
    r'\bgh[pousr]_[A-Za-z0-9_-]{16,}\b|\bsk-[A-Za-z0-9_-]{16,}\b'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    handover_id TEXT NOT NULL,
    outgoing_operator_label TEXT NOT NULL,
    incoming_operator_label TEXT NOT NULL,
    site_label TEXT NOT NULL,
    shift_start TEXT NOT NULL,
    shift_end TEXT NOT NULL,
    summary TEXT NOT NULL,
    open_risks TEXT NOT NULL,
    fuel_status_note TEXT,
    status TEXT NOT NULL CHECK(status IN ('draft','submitted','acknowledged')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    submitted_by TEXT,
    submitted_at TEXT,
    acknowledged_by TEXT,
    acknowledged_at TEXT,
    acknowledgement_note TEXT,
    PRIMARY KEY(tenant_id, handover_id),
    CHECK(shift_end > shift_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_shift_handovers_tenant_created
    ON {RECORDS_TABLE}(tenant_id, created_at DESC, handover_id DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_shift_handovers_tenant_site
    ON {RECORDS_TABLE}(tenant_id, site_label, created_at DESC, handover_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    handover_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'handover_created', 'handover_submitted', 'handover_acknowledged')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_shift_handover_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_handovers_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot shift handover records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_handovers_lifecycle_only
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.handover_id = OLD.handover_id
        AND NEW.outgoing_operator_label = OLD.outgoing_operator_label
        AND NEW.incoming_operator_label = OLD.incoming_operator_label
        AND NEW.site_label = OLD.site_label
        AND NEW.shift_start = OLD.shift_start
        AND NEW.shift_end = OLD.shift_end
        AND NEW.summary = OLD.summary
        AND NEW.open_risks = OLD.open_risks
        AND NEW.fuel_status_note IS OLD.fuel_status_note
        AND NEW.created_by = OLD.created_by
        AND NEW.created_at = OLD.created_at
        AND (
            (OLD.status = 'draft' AND NEW.status = 'submitted'
             AND NEW.submitted_by IS NOT NULL
             AND NEW.submitted_at IS NOT NULL
             AND NEW.submitted_at >= OLD.created_at
             AND NEW.acknowledged_by IS NULL
             AND NEW.acknowledged_at IS NULL
             AND NEW.acknowledgement_note IS NULL)
            OR
            (OLD.status = 'submitted' AND NEW.status = 'acknowledged'
             AND NEW.submitted_by IS OLD.submitted_by
             AND NEW.submitted_at IS OLD.submitted_at
             AND NEW.acknowledged_by IS NOT NULL
             AND NEW.acknowledged_at IS NOT NULL
             AND NEW.acknowledged_at >= OLD.submitted_at)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot shift handover records only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_handover_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot shift handover events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_shift_handover_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot shift handover events are append-only'); END;
"""


class ShiftHandoverError(ValueError):
    """Safe base error for pilot shift handover registry operations."""


class ShiftHandoverValidationError(ShiftHandoverError):
    """Invalid identifier/label/text/window/query input (no raw echo)."""


class ShiftHandoverNotFoundError(ShiftHandoverError):
    """Generic own-tenant handover-not-found error (foreign/missing alike)."""


class ShiftHandoverConflictError(ShiftHandoverError):
    """Duplicate handover id in the caller tenant."""


class ShiftHandoverStateError(ShiftHandoverError):
    """Requested handover lifecycle transition or timestamp is not allowed."""


class ShiftHandoverOperatorError(ShiftHandoverStateError):
    """Submitter/acknowledger does not match the stored operator label."""


class ShiftHandoverStorageError(ShiftHandoverError):
    """Private handover storage is unavailable or failed safely."""


def _clean_label(value, label, max_length):
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise ShiftHandoverValidationError(label + ' is invalid')
    if not _LABEL_RE.fullmatch(value):
        raise ShiftHandoverValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise ShiftHandoverValidationError(
            label + ' must not contain secret-like values')
    return value


def _clean_tenant_id(value):
    return _clean_label(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    if value is None:
        return 'system'
    return _clean_label(value, 'actor', MAX_ACTOR_LENGTH)


def _clean_operator_label(value, label):
    return _clean_label(value, label, MAX_OPERATOR_LABEL_LENGTH)


def _clean_site_label(value):
    return _clean_label(value, 'site_label', MAX_SITE_LABEL_LENGTH)


def _clean_handover_id(value):
    if (not isinstance(value, str)
            or not _HANDOVER_ID_RE.fullmatch(value)):
        raise ShiftHandoverValidationError('handover_id is invalid')
    return value


def _clean_free_text(value, label, max_length, *, allow_empty=False):
    if not isinstance(value, str):
        raise ShiftHandoverValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise ShiftHandoverValidationError(label + ' is invalid')
    if len(cleaned) > max_length:
        raise ShiftHandoverValidationError(label + ' is invalid')
    for char in cleaned:
        code = ord(char)
        if code == 127 or (code < 32 and char not in '\n\r\t'):
            raise ShiftHandoverValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise ShiftHandoverValidationError(
            label + ' must not contain secret-like values')
    return cleaned


def _clean_open_risks(value):
    if value is None:
        return []
    if isinstance(value, (str, bytes, bytearray, dict, set, frozenset)):
        raise ShiftHandoverValidationError('open_risks is invalid')
    if not isinstance(value, (list, tuple)):
        raise ShiftHandoverValidationError('open_risks is invalid')
    if len(value) > MAX_OPEN_RISKS:
        raise ShiftHandoverValidationError(
            'open_risks must contain at most %d items' % MAX_OPEN_RISKS)
    cleaned = []
    for item in value:
        cleaned.append(_clean_free_text(
            item, 'open_risks', MAX_RISK_ITEM_LENGTH))
    return cleaned


def _clean_optional_note(value, label, max_length):
    if value is None:
        return None
    return _clean_free_text(value, label, max_length)


def _validate_status(value):
    if not isinstance(value, str) or value not in HANDOVER_STATUSES:
        raise ShiftHandoverValidationError(
            'status must be one of: ' + ', '.join(HANDOVER_STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ShiftHandoverValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ShiftHandoverValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ShiftHandoverValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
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
        raise ShiftHandoverValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotShiftHandoverRegistry:
    """Private SQLite-backed tenant-scoped pilot shift handover registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ShiftHandoverValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ShiftHandoverValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise ShiftHandoverValidationError(
                'id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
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
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable')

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
                raise ShiftHandoverError(
                    'Shift handover clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ShiftHandoverError(
                    'Shift handover clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise ShiftHandoverValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_handover_id(self):
        if self._id_generator is None:
            return HANDOVER_ID_PREFIX + secrets.token_hex(HANDOVER_ID_BYTES)
        try:
            value = self._id_generator(HANDOVER_ID_PREFIX)
        except Exception:
            raise ShiftHandoverError(
                'Shift handover id generator is invalid') from None
        if (not isinstance(value, str)
                or not _HANDOVER_ID_RE.fullmatch(value)):
            raise ShiftHandoverError(
                'Shift handover id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, handover_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND handover_id=?',
                (tenant_id, handover_id)).fetchone()
        except sqlite3.Error:
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, handover_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,handover_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, handover_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None

    @staticmethod
    def _parse_stored(value):
        try:
            return _parse_instant(value)
        except (ValueError, TypeError):
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None

    @staticmethod
    def _public_record(row):
        status = row['status']
        if status not in HANDOVER_STATUSES:
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable')
        try:
            open_risks = json.loads(row['open_risks'])
        except (TypeError, ValueError):
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None
        if (not isinstance(open_risks, list)
                or any(not isinstance(item, str) for item in open_risks)):
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable')
        return {
            'handover_id': row['handover_id'],
            'tenant_id': row['tenant_id'],
            'outgoing_operator_label': row['outgoing_operator_label'],
            'incoming_operator_label': row['incoming_operator_label'],
            'site_label': row['site_label'],
            'shift_start': row['shift_start'],
            'shift_end': row['shift_end'],
            'summary': row['summary'],
            'open_risks': list(open_risks),
            'fuel_status_note': row['fuel_status_note'],
            'status': status,
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'submitted_by': row['submitted_by'],
            'submitted_at': row['submitted_at'],
            'acknowledged_by': row['acknowledged_by'],
            'acknowledged_at': row['acknowledged_at'],
            'acknowledgement_note': row['acknowledgement_note'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable') from None
        if not isinstance(detail, dict):
            raise ShiftHandoverStorageError(
                'Shift handover storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'handover_id': row['handover_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_draft(self, tenant_id, *, outgoing_operator_label,
                     incoming_operator_label, site_label, shift_start,
                     shift_end, summary, open_risks=None,
                     fuel_status_note=None, created_by=None, handover_id=None,
                     at=None):
        """Create one own-tenant draft shift handover with initial event."""
        tenant_id = _clean_tenant_id(tenant_id)
        outgoing_operator_label = _clean_operator_label(
            outgoing_operator_label, 'outgoing_operator_label')
        incoming_operator_label = _clean_operator_label(
            incoming_operator_label, 'incoming_operator_label')
        site_label = _clean_site_label(site_label)
        start = _coerce_instant(
            shift_start, 'shift_start must be a timezone-aware timestamp')
        end = _coerce_instant(
            shift_end, 'shift_end must be a timezone-aware timestamp')
        if end <= start:
            raise ShiftHandoverValidationError(
                'shift_end must be after shift_start')
        summary = _clean_free_text(
            summary, 'summary', MAX_SUMMARY_LENGTH)
        open_risks = _clean_open_risks(open_risks)
        fuel_status_note = _clean_optional_note(
            fuel_status_note, 'fuel_status_note',
            MAX_FUEL_STATUS_NOTE_LENGTH)
        created_by = _clean_actor(created_by)
        explicit_id = handover_id is not None
        if explicit_id:
            handover_id = _clean_handover_id(handover_id)
        start_iso = _iso(start)
        end_iso = _iso(end)
        risks_json = _canonical_json(open_risks)
        detail = {
            'site_label': site_label,
            'outgoing_operator_label': outgoing_operator_label,
            'incoming_operator_label': incoming_operator_label,
            'shift_start': start_iso,
            'shift_end': end_iso,
            'open_risks_count': len(open_risks),
            'fuel_status_note_present': fuel_status_note is not None,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (handover_id if explicit_id
                             else self._new_handover_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ShiftHandoverConflictError(
                                'Shift handover already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,handover_id,outgoing_operator_label,'
                        'incoming_operator_label,site_label,shift_start,'
                        'shift_end,summary,open_risks,fuel_status_note,'
                        'status,created_by,created_at,submitted_by,'
                        'submitted_at,acknowledged_by,acknowledged_at,'
                        'acknowledgement_note)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,'
                        'NULL,NULL,NULL)',
                        (tenant_id, candidate, outgoing_operator_label,
                         incoming_operator_label, site_label, start_iso,
                         end_iso, summary, risks_json, fuel_status_note,
                         'draft', created_by, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'handover_created',
                        created_by, stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    return self._public_record(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ShiftHandoverConflictError(
                            'Shift handover already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ShiftHandoverStorageError(
                        'Shift handover storage unavailable') from None
                except ShiftHandoverError:
                    self._rollback_quietly()
                    raise
            raise ShiftHandoverStorageError(
                'Could not allocate handover id')

    def get_handover(self, tenant_id, handover_id):
        """Return own-tenant public handover record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        handover_id = _clean_handover_id(handover_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, handover_id)
            return None if row is None else self._public_record(row)

    def list_handovers(self, tenant_id, *, site_label=None, status=None,
                       outgoing_operator_label=None,
                       incoming_operator_label=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant handovers newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_label is not None:
            site_label = _clean_site_label(site_label)
        if status is not None:
            status = _validate_status(status)
        if outgoing_operator_label is not None:
            outgoing_operator_label = _clean_operator_label(
                outgoing_operator_label, 'outgoing_operator_label')
        if incoming_operator_label is not None:
            incoming_operator_label = _clean_operator_label(
                incoming_operator_label, 'incoming_operator_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('site_label', site_label),
                ('status', status),
                ('outgoing_operator_label', outgoing_operator_label),
                ('incoming_operator_label', incoming_operator_label)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, handover_id DESC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise ShiftHandoverStorageError(
                    'Shift handover storage unavailable') from None
            return {'items': [self._public_record(row) for row in rows],
                    'count': len(rows)}

    def submit_handover(self, tenant_id, handover_id, *, submitted_by,
                        at=None):
        """Move one own-tenant draft handover to submitted (outgoing operator)."""
        tenant_id = _clean_tenant_id(tenant_id)
        handover_id = _clean_handover_id(handover_id)
        submitted_by = _clean_label(
            submitted_by, 'submitted_by', MAX_ACTOR_LENGTH)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, handover_id)
                if row is None:
                    self._db.rollback()
                    raise ShiftHandoverNotFoundError(
                        'Shift handover not found')
                status = row['status']
                if status == 'acknowledged':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Acknowledged handovers cannot be submitted')
                if status == 'submitted':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Handover has already been submitted')
                if status != 'draft':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Handover cannot be submitted from this status')
                if (row['outgoing_operator_label'].casefold()
                        != submitted_by.casefold()):
                    self._db.rollback()
                    raise ShiftHandoverOperatorError(
                        'Submitting operator must match the outgoing operator')
                created = self._parse_stored(row['created_at'])
                if moment < created:
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Submission time cannot precede created_at')
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='submitted', submitted_by=?,"
                    ' submitted_at=? WHERE tenant_id=? AND handover_id=?'
                    " AND status='draft'",
                    (submitted_by, stamp, tenant_id, handover_id))
                if cursor.rowcount != 1:
                    raise ShiftHandoverStorageError(
                        'Shift handover storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, handover_id, 'handover_submitted',
                    submitted_by, stamp, {
                        'from_status': 'draft',
                        'to_status': 'submitted',
                        'submitted_by': submitted_by,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, handover_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ShiftHandoverStorageError(
                    'Shift handover storage unavailable') from None
            except ShiftHandoverError:
                self._rollback_quietly()
                raise
            return self._public_record(updated)

    def acknowledge_handover(self, tenant_id, handover_id, *,
                             acknowledged_by, note=None, at=None):
        """Move one own-tenant submitted handover to acknowledged (incoming)."""
        tenant_id = _clean_tenant_id(tenant_id)
        handover_id = _clean_handover_id(handover_id)
        acknowledged_by = _clean_label(
            acknowledged_by, 'acknowledged_by', MAX_ACTOR_LENGTH)
        note = _clean_optional_note(
            note, 'note', MAX_ACK_NOTE_LENGTH)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, handover_id)
                if row is None:
                    self._db.rollback()
                    raise ShiftHandoverNotFoundError(
                        'Shift handover not found')
                status = row['status']
                if status == 'draft':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Handover must be submitted before it can be acknowledged')
                if status == 'acknowledged':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Handover has already been acknowledged')
                if status != 'submitted':
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Handover cannot be acknowledged from this status')
                if (row['incoming_operator_label'].casefold()
                        != acknowledged_by.casefold()):
                    self._db.rollback()
                    raise ShiftHandoverOperatorError(
                        'Acknowledging operator must match the incoming operator')
                submitted = self._parse_stored(row['submitted_at'])
                if moment < submitted:
                    self._db.rollback()
                    raise ShiftHandoverStateError(
                        'Acknowledgement time cannot precede submitted_at')
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='acknowledged', acknowledged_by=?,"
                    ' acknowledged_at=?, acknowledgement_note=?'
                    ' WHERE tenant_id=? AND handover_id=?'
                    " AND status='submitted'",
                    (acknowledged_by, stamp, note, tenant_id, handover_id))
                if cursor.rowcount != 1:
                    raise ShiftHandoverStorageError(
                        'Shift handover storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, handover_id,
                    'handover_acknowledged', acknowledged_by, stamp, {
                        'from_status': 'submitted',
                        'to_status': 'acknowledged',
                        'acknowledged_by': acknowledged_by,
                        'acknowledgement_note_present': note is not None,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, handover_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ShiftHandoverStorageError(
                    'Shift handover storage unavailable') from None
            except ShiftHandoverError:
                self._rollback_quietly()
                raise
            return self._public_record(updated)

    submit = submit_handover
    acknowledge = acknowledge_handover

    def list_events(self, tenant_id, *, handover_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only handover audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if handover_id is not None:
            handover_id = _clean_handover_id(handover_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if handover_id is not None:
            clauses.append('handover_id=?')
            params.append(handover_id)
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
                    params).fetchall()
            except sqlite3.Error:
                raise ShiftHandoverStorageError(
                    'Shift handover storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ShiftHandoverRegistry = PilotShiftHandoverRegistry
ShiftHandoverStore = PilotShiftHandoverRegistry

__all__ = [
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HANDOVER_ID_BYTES',
    'HANDOVER_ID_PATTERN',
    'HANDOVER_ID_PREFIX',
    'HANDOVER_STATUSES',
    'MAX_ACK_NOTE_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_FUEL_STATUS_NOTE_LENGTH',
    'MAX_OPEN_RISKS',
    'MAX_OPERATOR_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_RISK_ITEM_LENGTH',
    'MAX_SITE_LABEL_LENGTH',
    'MAX_SUMMARY_LENGTH',
    'MAX_TENANT_ID_LENGTH',
    'PilotShiftHandoverRegistry',
    'RECORDS_TABLE',
    'SHIFT_HANDOVER_FORMAT',
    'SHIFT_HANDOVER_VERSION',
    'ShiftHandoverConflictError',
    'ShiftHandoverError',
    'ShiftHandoverNotFoundError',
    'ShiftHandoverOperatorError',
    'ShiftHandoverRegistry',
    'ShiftHandoverStateError',
    'ShiftHandoverStorageError',
    'ShiftHandoverStore',
    'ShiftHandoverValidationError',
]

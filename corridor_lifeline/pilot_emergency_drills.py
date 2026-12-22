"""Tenant-scoped pilot emergency drill registry backend (A417, stdlib only).

Audit of related pilot incident/toolbox/training/calendar/inspection modules
before this module (2026-12-22):
- ``pilot_incidents.py`` (A321) stores incident state machines and timers;
  ``pilot_toolbox_talks.py`` (A398) stores safety briefing records;
  ``pilot_training_records.py`` (A383) stores training/certification label
  records with expiry/renewal; ``pilot_business_calendar.py`` (A378) stores
  caller-supplied non-working dates; ``pilot_inspections.py`` (A367) stores
  asset inspections. None is an emergency drill registry with drill/site/type
  labels, planned calendar date, aggregate participant count/duration,
  planned->completed/cancelled lifecycle or drill status summary. No
  repo-wide emergency drill registry or ``pilot_emergency_drills.py`` existed.

Honesty boundary: records are **caller-supplied labels and aggregate counts
only**. This module never contacts an emergency service, evacuation system,
regulator, customer or external feed, performs no real drill verification and
makes no external calls. It never claims emergency-response compliance or a
real evacuation/regulatory record. Every public record carries
``caller_supplied_only=True``, ``real_drill_verified=False``, the fixed
``caller_supplied_notice`` and ``external_calls=0``. Labels are bounded
secret/PII-free labels; no personal/customer/contact/price/cost/currency/
free-text/secret columns exist. Synthetic tests only. **NOT YET READY FOR
PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``DRILLS_TABLE='pilot_emergency_drills'``,
  ``EVENTS_TABLE='pilot_emergency_drill_events'``,
  ``DRILL_ID_PREFIX='drl_'``, ``DRILL_ID_PATTERN=r'^drl_[0-9a-f]{24}$'``,
  ``STATUSES=('planned','completed','cancelled')``,
  ``LEGAL_TRANSITIONS={'planned':('completed','cancelled'),
  'completed':(),'cancelled':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``MAX_PARTICIPANTS=1000000``, ``MAX_DURATION_MINUTES=10080``,
  ``DEFAULT_MAX_DRILLS_PER_TENANT=1000`` /
  ``HARD_MAX_DRILLS_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotEmergencyDrillRegistry(path, *, now=None, id_generator=None,
  max_drills_per_tenant=1000)`` (aliases ``EmergencyDrillRegistry``,
  ``PilotEmergencyDrillStore``, ``EmergencyDrillStore``) persists tables
  ``pilot_emergency_drills`` and append-only
  ``pilot_emergency_drill_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without a new database file. Drill ids default ``drl_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; explicit
  optional ``drill_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, drill_id)``; the same ids/labels may exist independently in
  another tenant. Schema has no person/name/email/phone/address/customer/
  contact/price/cost/currency/secret/token/password/authority/notes/device/
  feed columns.
- ``create_drill(tenant_id, *, drill_label, site_label, drill_type_label,
  planned_date, participant_count=0, duration_minutes=0, actor=None, at=None,
  drill_id=None, **extra)`` validates clean bounded tenant; bounded UTF-8/
  control-free secret/PII-free labels ``drill_label``, ``site_label`` and
  ``drill_type_label`` (trimmed display; NFKC/whitespace/casefold keys);
  calendar date ``planned_date`` (``date`` or strict ``YYYY-MM-DD``;
  ``datetime`` rejected); strict integers ``participant_count`` 0..
  ``MAX_PARTICIPANTS`` and ``duration_minutes`` 0..``MAX_DURATION_MINUTES``
  (never bool/float/string); actor (default ``system``; secret-like text
  stored ``[REDACTED]``); injected clock or explicit aware ``at``. Extra
  keyword fields (price/cost/currency/customer/contact/email/phone/address/
  authority/secret/token/notes/etc.) are rejected fixed ``'Unsupported fields
  are not accepted'``. Creates an immutable ``planned`` drill at revision 1
  with UTC created/updated/status_changed metadata, bounded per-tenant count,
  duplicate explicit-id conflict ``'Emergency drill already exists'``, and
  appends one ``created`` event atomically; failures write neither record nor
  event.
- ``set_status(tenant_id, drill_id, status, *, actor=None, at=None)`` plus
  convenience wrappers ``complete_drill`` and ``cancel_drill`` validate target
  status in ``STATUSES`` and apply only legal transitions ``planned ->
  completed`` or ``planned -> cancelled``. Same raw status is an idempotent
  no-op returning the current public record unchanged with no new event/
  revision/timestamp churn; completed/cancelled records are terminal and
  raise ``EmergencyDrillStateError`` with fixed controlled-status messages.
  Legal changes increment revision, update updated/status_changed metadata,
  set ``completed_at`` or ``cancelled_at``, and append one ``status_changed``
  event atomically. Missing/foreign ids raise generic
  ``EmergencyDrillNotFoundError('Emergency drill not found')``.
- Public drill keys: ``drill_id``, ``tenant_id``, ``drill_label``,
  ``site_label``, ``drill_type_label``, ``planned_date``,
  ``participant_count``, ``duration_minutes``, ``status``, ``is_planned``,
  ``is_completed``, ``is_cancelled``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``completed_at``,
  ``cancelled_at``, ``revision``, ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``real_drill_verified=False``, fixed
  ``caller_supplied_notice`` and ``external_calls=0``.
- Reads: ``get_drill(tenant_id, drill_id)`` returns one own-tenant public
  drill or None for missing/foreign ids. ``list_drills(tenant_id, *,
  status=None, site_label=None, drill_type_label=None, limit=200, offset=0)``
  returns ``{'items','count'}`` ordered deterministically ``created_at DESC,
  drill_id ASC`` with validated status/normalized label filters and strict
  bounded pagination. ``status_summary(tenant_id)`` returns deterministic
  own-tenant counts ``{'tenant_id','total','planned','completed','cancelled',
  'total_participants','total_duration_minutes'}``.
- Audit history: ``list_history(tenant_id, drill_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``drill_history``) returns chronological own-tenant append-only rows with
  fixed keys ``event_id``, ``tenant_id``, ``drill_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural created/status detail only;
  no secrets/raw input echo). Records are retained: no delete/update method
  exists; SQLite triggers reject drill DELETE and immutable-field/status/
  revision updates except legal status transitions, and reject event UPDATE/
  DELETE.
- All validation/secret/PII/notfound/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free messages with status/code
  attributes and never echo raw inputs, labels, dates, counts, ids or paths.
  No network, email, buyer/supplier contact, emergency-service/authority
  lookup, payment, provider, deployment, background thread or external action
  occurs. Synthetic local fixtures only. **NOT YET READY FOR PILOTS** retained.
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

DRILLS_TABLE = 'pilot_emergency_drills'
EVENTS_TABLE = 'pilot_emergency_drill_events'
DRILL_ID_PREFIX = 'drl_'
DRILL_ID_PATTERN = r'^drl_[0-9a-f]{24}$'
STATUSES = ('planned', 'completed', 'cancelled')
LEGAL_TRANSITIONS = {
    'planned': ('completed', 'cancelled'),
    'completed': (),
    'cancelled': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
MAX_PARTICIPANTS = 1000000
MAX_DURATION_MINUTES = 10080
DEFAULT_MAX_DRILLS_PER_TENANT = 1000
HARD_MAX_DRILLS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied emergency drill labels, planned dates and aggregate counts '
    'only; not a real drill, evacuation, emergency service, compliance or '
    'regulatory record.'
)

_DRILL_ID_RE = re.compile(DRILL_ID_PATTERN)
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_emergency_drills (
    tenant_id TEXT NOT NULL,
    drill_id TEXT NOT NULL,
    drill_label TEXT NOT NULL,
    drill_label_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    drill_type_label TEXT NOT NULL,
    drill_type_key TEXT NOT NULL,
    planned_date TEXT NOT NULL,
    participant_count INTEGER NOT NULL CHECK(
        participant_count BETWEEN 0 AND 1000000),
    duration_minutes INTEGER NOT NULL CHECK(
        duration_minutes BETWEEN 0 AND 10080),
    raw_status TEXT NOT NULL CHECK(
        raw_status IN ('planned','completed','cancelled')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    completed_at TEXT,
    cancelled_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, drill_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_emergency_drills_tenant_created
    ON pilot_emergency_drills(tenant_id, created_at DESC, drill_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_emergency_drills_tenant_filters
    ON pilot_emergency_drills(
        tenant_id, raw_status, site_key, drill_type_key, planned_date);
CREATE TABLE IF NOT EXISTS pilot_emergency_drill_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    drill_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_emergency_drill_events_tenant
    ON pilot_emergency_drill_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_emergency_drills_no_delete
    BEFORE DELETE ON pilot_emergency_drills
    BEGIN SELECT RAISE(ABORT, 'pilot emergency drills are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_emergency_drills_immutable
    BEFORE UPDATE ON pilot_emergency_drills
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.drill_id IS NOT OLD.drill_id
      OR NEW.drill_label IS NOT OLD.drill_label
      OR NEW.drill_label_key IS NOT OLD.drill_label_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.drill_type_label IS NOT OLD.drill_type_label
      OR NEW.drill_type_key IS NOT OLD.drill_type_key
      OR NEW.planned_date IS NOT OLD.planned_date
      OR NEW.participant_count IS NOT OLD.participant_count
      OR NEW.duration_minutes IS NOT OLD.duration_minutes
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot emergency drill immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_emergency_drills_status_transition
    BEFORE UPDATE OF raw_status ON pilot_emergency_drills
    WHEN NOT (
        OLD.raw_status = 'planned'
        AND NEW.raw_status IN ('completed','cancelled')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot emergency drill invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_emergency_drill_events_no_update
    BEFORE UPDATE ON pilot_emergency_drill_events
    BEGIN SELECT RAISE(ABORT, 'pilot emergency drill events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_emergency_drill_events_no_delete
    BEFORE DELETE ON pilot_emergency_drill_events
    BEGIN SELECT RAISE(ABORT, 'pilot emergency drill events are append-only'); END;
"""


class EmergencyDrillError(ValueError):
    """Fixed, secret-free emergency drill error base."""

    status = 400
    code = 'emergency_drill_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class EmergencyDrillValidationError(EmergencyDrillError):
    status = 422
    code = 'emergency_drill_validation_error'


class EmergencyDrillSecretError(EmergencyDrillValidationError):
    code = 'emergency_drill_secret_error'


class EmergencyDrillPIIError(EmergencyDrillValidationError):
    code = 'emergency_drill_pii_error'


class EmergencyDrillNotFoundError(EmergencyDrillError):
    status = 404
    code = 'emergency_drill_not_found'


class EmergencyDrillConflictError(EmergencyDrillError):
    status = 409
    code = 'emergency_drill_conflict'


class EmergencyDrillStateError(EmergencyDrillError):
    status = 409
    code = 'emergency_drill_state_error'


class EmergencyDrillLimitError(EmergencyDrillError):
    status = 409
    code = 'emergency_drill_limit_reached'


class EmergencyDrillStorageError(EmergencyDrillError):
    status = 503
    code = 'emergency_drill_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise EmergencyDrillValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise EmergencyDrillSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise EmergencyDrillValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise EmergencyDrillValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise EmergencyDrillValidationError(label + ' is required')
    if _SECRET_TEXT.search(cleaned):
        raise EmergencyDrillSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise EmergencyDrillPIIError(label + ' must not contain personal data')
    if len(cleaned) > max_chars:
        raise EmergencyDrillValidationError(
            f'{label} must be at most {max_chars} characters')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise EmergencyDrillValidationError(label + ' is invalid')
    return cleaned, key


def _clean_drill_id(value):
    if not isinstance(value, str) or _DRILL_ID_RE.fullmatch(value) is None:
        raise EmergencyDrillValidationError('drill_id is invalid')
    return value


def _clean_date(value):
    message = 'planned_date must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise EmergencyDrillValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise EmergencyDrillValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise EmergencyDrillValidationError(message) from None


def _clean_count(value, label, max_value):
    if (type(value) is not int or not 0 <= value <= max_value):
        raise EmergencyDrillValidationError(
            f'{label} must be an integer from 0 to {max_value}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise EmergencyDrillValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise EmergencyDrillValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise EmergencyDrillValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise EmergencyDrillValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise EmergencyDrillValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise EmergencyDrillValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise EmergencyDrillValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise EmergencyDrillValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise EmergencyDrillValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EmergencyDrillValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise EmergencyDrillValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise EmergencyDrillValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise EmergencyDrillValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise EmergencyDrillValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise EmergencyDrillValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotEmergencyDrillRegistry:
    """Private SQLite-backed tenant emergency drill registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_drills_per_tenant=DEFAULT_MAX_DRILLS_PER_TENANT):
        if now is not None and not callable(now):
            raise EmergencyDrillValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise EmergencyDrillValidationError('id_generator must be callable')
        if (type(max_drills_per_tenant) is not int
                or not 1 <= max_drills_per_tenant
                <= HARD_MAX_DRILLS_PER_TENANT):
            raise EmergencyDrillValidationError(
                'max_drills_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_DRILLS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_drills_per_tenant = max_drills_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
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
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable') from None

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
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable')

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
            raise EmergencyDrillValidationError(
                'Emergency drill registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Emergency drill registry clock')
        except EmergencyDrillValidationError:
            raise EmergencyDrillValidationError(
                'Emergency drill registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = DRILL_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(DRILL_ID_PREFIX)
                except Exception:
                    raise EmergencyDrillValidationError(
                        'Emergency drill id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _DRILL_ID_RE.fullmatch(candidate) is None):
                    raise EmergencyDrillValidationError(
                        'Emergency drill id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {DRILLS_TABLE}'
                ' WHERE tenant_id=? AND drill_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise EmergencyDrillStorageError(
            'Could not allocate emergency drill id')

    def _fetch_locked(self, tenant_id, drill_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {DRILLS_TABLE}'
                ' WHERE tenant_id=? AND drill_id=?',
                (tenant_id, drill_id)).fetchone()
        except sqlite3.Error:
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable') from None

    @staticmethod
    def _public(row):
        status = row['raw_status']
        return {
            'drill_id': row['drill_id'],
            'tenant_id': row['tenant_id'],
            'drill_label': row['drill_label'],
            'site_label': row['site_label'],
            'drill_type_label': row['drill_type_label'],
            'planned_date': row['planned_date'],
            'participant_count': int(row['participant_count']),
            'duration_minutes': int(row['duration_minutes']),
            'status': status,
            'is_planned': status == 'planned',
            'is_completed': status == 'completed',
            'is_cancelled': status == 'cancelled',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'completed_at': row['completed_at'],
            'cancelled_at': row['cancelled_at'],
            'revision': int(row['revision']),
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'real_drill_verified': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'drill_id': row['drill_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, drill_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, drill_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, drill_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise EmergencyDrillStorageError(
                'Emergency drill registry storage unavailable') from None

    def create_drill(
            self, tenant_id, *, drill_label, site_label, drill_type_label,
            planned_date, participant_count=0, duration_minutes=0,
            actor=None, at=None, drill_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant emergency drill."""
        if extra:
            raise EmergencyDrillValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        drill_display, drill_key = _clean_label(drill_label, 'drill_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        type_display, type_key = _clean_label(
            drill_type_label, 'drill_type_label')
        planned_iso = _clean_date(planned_date).isoformat()
        participant_count = _clean_count(
            participant_count, 'participant_count', MAX_PARTICIPANTS)
        duration_minutes = _clean_count(
            duration_minutes, 'duration_minutes', MAX_DURATION_MINUTES)
        actor = _clean_actor(actor)
        explicit_id = None if drill_id is None else _clean_drill_id(drill_id)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {DRILLS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_drills_per_tenant:
                    self._rollback_quietly()
                    raise EmergencyDrillLimitError(
                        'Emergency drill limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {DRILLS_TABLE}'
                        ' WHERE tenant_id=? AND drill_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise EmergencyDrillConflictError(
                            'Emergency drill already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {DRILLS_TABLE}('
                    'tenant_id, drill_id, drill_label, drill_label_key,'
                    ' site_label, site_key, drill_type_label, drill_type_key,'
                    ' planned_date, participant_count, duration_minutes,'
                    ' raw_status, created_at, created_by, updated_at,'
                    ' updated_by, status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, drill_display, drill_key,
                     site_display, site_key, type_display, type_key,
                     planned_iso, participant_count, duration_minutes,
                     'planned', at_iso, actor, at_iso, actor, at_iso, 1))
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'drill_label': drill_display,
                        'site_label': site_display,
                        'drill_type_label': type_display,
                        'planned_date': planned_iso,
                        'participant_count': participant_count,
                        'duration_minutes': duration_minutes,
                        'raw_status': 'planned',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except EmergencyDrillError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable') from None
            if row is None:
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable')
            return self._public(row)

    def get_drill(self, tenant_id, drill_id):
        """Return one own-tenant public drill or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        drill_id = _clean_drill_id(drill_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, drill_id)
            return None if row is None else self._public(row)

    def list_drills(self, tenant_id, *, status=None, site_label=None,
                    drill_type_label=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """List own-tenant drills deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('raw_status=?')
            params.append(status)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        if drill_type_label is not None:
            _display, type_key = _clean_label(
                drill_type_label, 'drill_type_label')
            clauses.append('drill_type_key=?')
            params.append(type_key)
        query = (
            f'SELECT * FROM {DRILLS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, drill_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def status_summary(self, tenant_id):
        """Return deterministic own-tenant status/count/duration totals."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {DRILLS_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable') from None
            counts = {name: 0 for name in STATUSES}
            participants = 0
            duration = 0
            for row in rows:
                counts[row['raw_status']] += 1
                participants += int(row['participant_count'])
                duration += int(row['duration_minutes'])
            return {
                'tenant_id': tenant_id,
                'total': len(rows),
                'planned': counts['planned'],
                'completed': counts['completed'],
                'cancelled': counts['cancelled'],
                'total_participants': participants,
                'total_duration_minutes': duration,
            }

    def _transition_status(self, tenant_id, drill_id, status, actor, at):
        tenant_id = _clean_tenant_id(tenant_id)
        drill_id = _clean_drill_id(drill_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, drill_id)
                if row is None:
                    self._rollback_quietly()
                    raise EmergencyDrillNotFoundError(
                        'Emergency drill not found')
                current = row['raw_status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row)
                if current == 'completed':
                    self._rollback_quietly()
                    raise EmergencyDrillStateError(
                        'Completed emergency drill cannot change status')
                if current == 'cancelled':
                    self._rollback_quietly()
                    raise EmergencyDrillStateError(
                        'Cancelled emergency drill cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise EmergencyDrillStateError(
                        'Invalid emergency drill status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                completed_at = (
                    at_iso if status == 'completed'
                    else row['completed_at'])
                cancelled_at = (
                    at_iso if status == 'cancelled'
                    else row['cancelled_at'])
                self._db.execute(
                    f'UPDATE {DRILLS_TABLE} SET raw_status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' completed_at=?, cancelled_at=?'
                    ' WHERE tenant_id=? AND drill_id=? AND raw_status=?',
                    (status, revision, at_iso, actor, at_iso, completed_at,
                     cancelled_at, tenant_id, drill_id, current))
                self._append_event_locked(
                    tenant_id, drill_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, drill_id)
                self._db.commit()
            except EmergencyDrillError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable') from None
            if updated is None:
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable')
            return self._public(updated)

    def set_status(self, tenant_id, drill_id, status, *, actor=None, at=None):
        return self._transition_status(
            tenant_id, drill_id, status, actor, at)

    def complete_drill(self, tenant_id, drill_id, *, actor=None, at=None):
        return self._transition_status(
            tenant_id, drill_id, 'completed', actor, at)

    def cancel_drill(self, tenant_id, drill_id, *, actor=None, at=None):
        return self._transition_status(
            tenant_id, drill_id, 'cancelled', actor, at)

    def list_history(self, tenant_id, drill_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only drill events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if drill_id is not None:
            clauses.append('drill_id=?')
            params.append(_clean_drill_id(drill_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EmergencyDrillStorageError(
                    'Emergency drill registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    drill_history = list_history


EmergencyDrillRegistry = PilotEmergencyDrillRegistry
PilotEmergencyDrillStore = PilotEmergencyDrillRegistry
EmergencyDrillStore = PilotEmergencyDrillRegistry

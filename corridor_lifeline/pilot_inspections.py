"""Tenant-scoped pilot asset-inspection registry backend (A367, stdlib only).

Audit of existing maintenance/vehicle/tank code before this module (2026-12-21):
- ``pilot_maintenance_jobs.py`` (A318) is a tenant-scoped scheduled-job and
  claim registry: jobs have ``job_type`` labels, ``interval_seconds`` and
  drift-free ``compute_next_due_at``/``next_due_at`` scheduling, plus claims,
  leases, failure/backoff and due-job queries. It has no caller-labelled asset
  records (tank/vehicle/site), inspection type labels, calendar due/completed
  dates, pass/fail/conditional results, inspector labels, overdue inspection
  queries or interval-day next-due calculation. A367 neither imports nor
  duplicates job/claim/lease/backoff scheduling.
- ``pilot_vehicle_registry.py`` (A358) stores tenant-scoped vehicle/tanker
  metadata (registration, capacity, compartments, home-site label,
  active/maintenance/retired status and vehicle availability). It stores no
  inspection records, inspection types, due/completed dates, results,
  inspector labels, overdue queries or next-due calculation; A367 stores only a
  caller-supplied asset label and allowlisted ``asset_kind='vehicle'`` and has
  no vehicle capacity/registration/availability fields or registry FK.
- Tank-related code is split across reading/site/fuel modules: ``fuel_ingestion.py``
  and ``pilot_data.py`` validate/store reading tank capacity/level fields;
  ``pilot_site_registry.py`` (A346) stores site storage capacity/reserve floor
  metadata; ``pilot_fuel_batches.py`` (A364) stores fuel batches;
  ``pilot_fuel_thresholds.py``/``pilot_options.py`` evaluate fuel thresholds/
  runway. None stores tank asset inspections or any tenant asset inspection
  registry; A367 only accepts caller-supplied asset labels and allowlisted
  ``asset_kind='tank'``/``'site'`` without inventing tank/site/customer records.
- ``pilot_access_reviews.py``, ``pilot_invoices.py`` and ``pilot_incidents.py``
  compute overdue states for campaigns/invoices/incidents in unrelated domains;
  none is an asset-inspection registry. No existing tenant-scoped inspection
  capability was found, so A367 adds ONE standalone stdlib module + tests
  without editing ``pilot_maintenance_jobs.py``, ``pilot_vehicle_registry.py``,
  ``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Public contract (stdlib only; synthetic/local use; no invented assets/results):
- ``PilotInspectionRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``PilotInspectionRegistryStore``/``InspectionRegistry``) persists private
  SQLite tables ``pilot_inspections`` and append-only ``pilot_inspection_events``
  via ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; closed/invalid storage raises safe 503
  error) so callers may pass existing private ``pilot.sqlite3`` path for
  future wiring without a new DB file. Inspection ids default
  ``insp_<24 lowercase hex>`` or optional callable ``id_generator(prefix)``;
  identity is scoped by ``(tenant_id, inspection_id)`` and same ids/labels may
  exist independently in another tenant. No customer identity, contact/email,
  price, cost, supplier, coordinates, attachment or free-text note columns
  exist.
- Record fields: ``tenant_id``, ``inspection_id``, caller-supplied
  ``asset_label`` (trimmed display label preserving case/Unicode; NFKC +
  collapsed-whitespace + casefold filter key; valid UTF-8, control-free,
  nonempty <=160 chars, secret-like rejected), ``asset_kind`` in
  ``ASSET_KINDS=('tank','vehicle','site')``, caller-supplied
  ``inspection_type_label`` (same bounded label rules/filter key), strict UTC
  calendar ``due_date`` (``YYYY-MM-DD`` string or ``date``; no default
  invented), caller-supplied positive integer ``interval_days`` (1..3650;
  no default invented), lifecycle ``status`` in ``('pending','completed')``,
  optional ``completed_date`` (strict UTC date; no future date relative to
  injected clock/explicit aware ``at``), ``result`` in
  ``INSPECTION_RESULTS=('pass','fail','conditional')``, ``inspector_label``,
  revision, created/updated/completed actor + UTC microsecond ISO timestamp
  metadata and ``external_calls=0``. ``next_due_date`` is computed as
  ``completed_date + interval_days`` calendar days for completed records and
  is ``None`` for pending records; module helper ``compute_next_due_date(
  completed_date, interval_days)`` (alias ``calculate_next_due_date``) exposes
  the same pure calculation for caller-supplied values.
- ``create_inspection(tenant_id, *, asset_label, asset_kind,
  inspection_type_label, due_date, interval_days, completed_date=None,
  result=None, inspector_label=None, actor=None, at=None)`` validates all
  inputs (actor defaults ``system``), rejects unsupported extra fields, creates
  a pending inspection by default or an already-completed inspection when all
  three completion fields are supplied together (partial completion trio is a
  fixed validation error; completed dates after current UTC date are rejected),
  inserts revision 1, appends a ``created`` event with fixed safe snapshot
  detail, and returns public record. Multiple inspections for the same asset/
  type are allowed (no uniqueness requirement); each gets its own id/history.
- ``complete_inspection(tenant_id, inspection_id, *, completed_date, result,
  inspector_label, actor=None, at=None)`` atomically transitions one pending
  own-tenant inspection to completed terminal state: validates date/result/
  inspector/actor (completed date cannot be after current UTC date), computes
  ``next_due_date = completed_date + interval_days`` from the stored
  caller-supplied interval, records completed/updated metadata, increments
  revision, appends one ``completed`` event with fixed safe detail, and returns
  public record. Missing/foreign id raises generic
  ``InspectionNotFoundError('Inspection not found')``; already completed
  raises ``InspectionStateError('Inspection is already completed')``; all
  failures roll back with no writes/events. There is no delete/reopen/cancel/
  metadata-update API; completed records are retained terminal and pending
  records are only changed by completion.
- Read-only ``get_inspection(tenant_id, inspection_id, *, at=None)`` returns
  own-tenant public record evaluated at injected clock/explicit aware ``at`` or
  ``None`` for missing/foreign ids. Overdue semantics: pending inspection is
  overdue only when current UTC date > ``due_date`` (exact due date is not
  overdue); ``days_overdue = (today - due_date).days`` when overdue else ``0``;
  completed inspections are never overdue. ``list_inspections(tenant_id, *,
  status=None, asset_kind=None, asset_label=None, inspection_type_label=None,
  result=None, overdue=None, limit=200, offset=0, at=None)`` returns own-tenant
  records ordered ``due_date ASC, inspection_id ASC`` with validated optional
  filters (``overdue`` must be boolean; labels use normalized filter keys),
  strict bounded pagination 1..500 / offset 0..100000, and all rows evaluated
  at one resolved instant. ``overdue_inspections(tenant_id, *, limit=200,
  offset=0, at=None)`` is a read-only shortcut for pending overdue records in
  the same deterministic due-date order. Reads never write/audit/mutate and
  never send notifications.
- ``list_history(tenant_id, inspection_id=None, *, action=None, limit=200,
  offset=0)`` and aliases ``list_events``/``list_audit``/``get_history`` return
  chronological own-tenant append-only events (``event_id, tenant_id,
  inspection_id, action, actor, at, detail``) with optional inspection/action
  filters (actions ``created``/``completed``) and strict bounded pagination.
  SQLite triggers reject inspection DELETE and any UPDATE except a valid
  pending->completed transition with immutable asset/type/due/interval/
  created/revision fields preserved, and reject any UPDATE/DELETE of event
  rows. Injected clock accepts aware datetime/ISO/epoch or explicit aware
  ``at``; naive/non-finite/raising clocks fail safe. Validation/not-found/
  state/storage errors are fixed secret-free messages with status/code and
  never echo raw inputs, secrets or paths. No network, email, phone, webhook,
  provider, deployment, background thread or external action occurs. Synthetic
  temp SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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

INSPECTIONS_TABLE = 'pilot_inspections'
EVENTS_TABLE = 'pilot_inspection_events'
INSPECTION_ID_PREFIX = 'insp_'
INSPECTION_ID_PATTERN = r'^insp_[0-9a-f]{24}$'
_INSPECTION_ID_RE = re.compile(INSPECTION_ID_PATTERN)
ASSET_KINDS = ('tank', 'vehicle', 'site')
INSPECTION_STATUSES = ('pending', 'completed')
INSPECTION_RESULTS = ('pass', 'fail', 'conditional')
EVENT_ACTIONS = ('created', 'completed')
MAX_TENANT_ID_LENGTH = 200
MAX_INSPECTION_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_INTERVAL_DAYS = 3650
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_ID_ALLOCATION_ATTEMPTS = 5

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {INSPECTIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    inspection_id TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    asset_label_key TEXT NOT NULL,
    asset_kind TEXT NOT NULL CHECK(asset_kind IN ('tank','vehicle','site')),
    inspection_type_label TEXT NOT NULL,
    inspection_type_key TEXT NOT NULL,
    due_date TEXT NOT NULL,
    interval_days INTEGER NOT NULL CHECK(interval_days BETWEEN 1 AND 3650),
    status TEXT NOT NULL CHECK(status IN ('pending','completed')),
    completed_date TEXT,
    result TEXT CHECK(result IN ('pass','fail','conditional') OR result IS NULL),
    inspector_label TEXT,
    completed_at TEXT,
    completed_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, inspection_id),
    CHECK(
        (status = 'pending' AND completed_date IS NULL AND result IS NULL
         AND inspector_label IS NULL AND completed_at IS NULL
         AND completed_by IS NULL)
        OR
        (status = 'completed' AND completed_date IS NOT NULL
         AND result IS NOT NULL AND inspector_label IS NOT NULL
         AND completed_at IS NOT NULL AND completed_by IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_pilot_inspections_tenant_due
    ON {INSPECTIONS_TABLE}(tenant_id, status, due_date, inspection_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    inspection_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','completed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, inspection_id)
        REFERENCES {INSPECTIONS_TABLE}(tenant_id, inspection_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_inspection_events_inspection
    ON {EVENTS_TABLE}(tenant_id, inspection_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_inspections_no_delete
    BEFORE DELETE ON {INSPECTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot inspection records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_inspections_update_guard
    BEFORE UPDATE ON {INSPECTIONS_TABLE}
    WHEN NOT (
        OLD.status = 'pending' AND NEW.status = 'completed'
        AND NEW.tenant_id IS OLD.tenant_id
        AND NEW.inspection_id IS OLD.inspection_id
        AND NEW.asset_label IS OLD.asset_label
        AND NEW.asset_label_key IS OLD.asset_label_key
        AND NEW.asset_kind IS OLD.asset_kind
        AND NEW.inspection_type_label IS OLD.inspection_type_label
        AND NEW.inspection_type_key IS OLD.inspection_type_key
        AND NEW.due_date IS OLD.due_date
        AND NEW.interval_days IS OLD.interval_days
        AND NEW.created_at IS OLD.created_at
        AND NEW.created_by IS OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.completed_date IS NOT NULL
        AND NEW.result IN ('pass','fail','conditional')
        AND NEW.inspector_label IS NOT NULL
        AND NEW.completed_at IS NOT NULL
        AND NEW.completed_by IS NOT NULL
    )
    BEGIN SELECT RAISE(ABORT, 'pilot inspection records are retained and only pending->completed transitions are allowed'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_inspection_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot inspection events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_inspection_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot inspection events are append-only'); END;
"""


class InspectionRegistryError(ValueError):
    """Fixed, secret-free inspection-registry error base."""

    status = 400
    code = 'inspection_registry_error'


class InspectionValidationError(InspectionRegistryError):
    """Invalid input/query/clock/id-generator value (never echoes input)."""

    status = 422
    code = 'inspection_validation_error'


class InspectionNotFoundError(InspectionRegistryError):
    """Own-tenant inspection id not found (foreign/missing indistinguishable)."""

    status = 404
    code = 'inspection_not_found'


class InspectionStateError(InspectionRegistryError):
    """Requested inspection lifecycle transition is not allowed."""

    status = 409
    code = 'inspection_state_error'


class InspectionStorageError(InspectionRegistryError):
    """Private inspection registry SQLite storage is unavailable/closed."""

    status = 503
    code = 'inspection_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise InspectionValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise InspectionValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise InspectionValidationError('tenant_id must not contain secret values')
    return tenant_id


def _clean_inspection_id(inspection_id):
    if (not isinstance(inspection_id, str) or not inspection_id
            or len(inspection_id) > MAX_INSPECTION_ID_LENGTH
            or inspection_id != inspection_id.strip()
            or _has_control(inspection_id)
            or _INSPECTION_ID_RE.fullmatch(inspection_id) is None):
        raise InspectionValidationError('inspection_id is invalid')
    return inspection_id


def _clean_label(value, role, *, allow_none=False):
    if value is None:
        if allow_none:
            return None, None
        raise InspectionValidationError(f'{role} is required')
    if not isinstance(value, str):
        raise InspectionValidationError(f'{role} is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise InspectionValidationError(f'{role} is invalid')
    cleaned = value.strip()
    if not cleaned:
        if allow_none:
            raise InspectionValidationError(f'{role} is invalid')
        raise InspectionValidationError(f'{role} is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise InspectionValidationError(
            f'{role} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise InspectionValidationError(
            f'{role} must not contain secret values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise InspectionValidationError(f'{role} is invalid')
    return cleaned, key


def _clean_asset_kind(asset_kind):
    if not isinstance(asset_kind, str) or asset_kind not in ASSET_KINDS:
        raise InspectionValidationError(
            'asset_kind must be one of: ' + ', '.join(ASSET_KINDS))
    return asset_kind


def _clean_result(result):
    if not isinstance(result, str) or result not in INSPECTION_RESULTS:
        raise InspectionValidationError(
            'result must be one of: ' + ', '.join(INSPECTION_RESULTS))
    return result


def _clean_interval_days(interval_days):
    if (type(interval_days) is not int
            or not 1 <= interval_days <= MAX_INTERVAL_DAYS):
        raise InspectionValidationError(
            'interval_days must be an integer from 1 to '
            f'{MAX_INTERVAL_DAYS}')
    return interval_days


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise InspectionValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise InspectionValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format')
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise InspectionValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format') from None
    return parsed


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise InspectionValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise InspectionValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise InspectionValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise InspectionValidationError('actor must not contain secret values')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise InspectionValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise InspectionValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise InspectionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise InspectionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise InspectionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise InspectionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise InspectionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise InspectionValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InspectionValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise InspectionValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def compute_next_due_date(completed_date, interval_days):
    """Return completed_date + caller-supplied interval_days as YYYY-MM-DD."""
    parsed_date = _clean_date(completed_date, 'completed_date')
    interval = _clean_interval_days(interval_days)
    try:
        return (parsed_date + timedelta(days=interval)).isoformat()
    except (OverflowError, ValueError):
        raise InspectionValidationError(
            'next due date is out of range') from None


calculate_next_due_date = compute_next_due_date


class PilotInspectionRegistry:
    """Tenant-scoped asset inspection records + append-only event history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError('id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                self.path.chmod(0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise InspectionStorageError(
                'Inspection registry storage unavailable') from None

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
            raise InspectionStorageError(
                'Inspection registry storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Inspection registry clock')
        except Exception:
            raise InspectionValidationError(
                'Inspection registry clock is invalid') from None

    def _resolve_at(self, value):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, 'at')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id_locked(self, tenant_id):
        for _attempt in range(_ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = INSPECTION_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(INSPECTION_ID_PREFIX)
                except Exception:
                    raise InspectionValidationError(
                        'Inspection id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _INSPECTION_ID_RE.fullmatch(candidate) is None):
                    raise InspectionValidationError(
                        'Inspection id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {INSPECTIONS_TABLE}'
                ' WHERE tenant_id=? AND inspection_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise InspectionStorageError('Could not allocate inspection id')

    def _fetch_inspection_locked(self, tenant_id, inspection_id):
        return self._db.execute(
            f'SELECT * FROM {INSPECTIONS_TABLE}'
            ' WHERE tenant_id=? AND inspection_id=?',
            (tenant_id, inspection_id)).fetchone()

    @staticmethod
    def _next_due_from_row(row):
        if row['status'] != 'completed' or not row['completed_date']:
            return None
        parsed = date.fromisoformat(row['completed_date'])
        return (parsed + timedelta(days=int(row['interval_days']))).isoformat()

    @classmethod
    def _public_inspection(cls, row, instant_date):
        completed = row['status'] == 'completed'
        overdue = (
            not completed and instant_date > date.fromisoformat(row['due_date']))
        days_overdue = (
            (instant_date - date.fromisoformat(row['due_date'])).days
            if overdue else 0)
        return {
            'tenant_id': row['tenant_id'],
            'inspection_id': row['inspection_id'],
            'asset_label': row['asset_label'],
            'asset_kind': row['asset_kind'],
            'inspection_type_label': row['inspection_type_label'],
            'due_date': row['due_date'],
            'interval_days': int(row['interval_days']),
            'status': row['status'],
            'is_completed': completed,
            'is_overdue': overdue,
            'days_overdue': days_overdue,
            'completed_date': row['completed_date'],
            'result': row['result'],
            'inspector_label': row['inspector_label'],
            'next_due_date': cls._next_due_from_row(row),
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'completed_at': row['completed_at'],
            'completed_by': row['completed_by'],
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise InspectionStorageError(
                'Inspection registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise InspectionStorageError(
                'Inspection registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'inspection_id': row['inspection_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, inspection_id, action, actor, at,
                             detail):
        try:
            payload = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, inspection_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, inspection_id, action, actor, at, payload))
        except (TypeError, ValueError, sqlite3.Error):
            raise InspectionStorageError(
                'Inspection registry storage unavailable') from None

    def create_inspection(self, tenant_id, *, asset_label, asset_kind,
                          inspection_type_label, due_date, interval_days,
                          completed_date=None, result=None,
                          inspector_label=None, actor=None, at=None, **extra):
        """Create one pending or already-completed own-tenant inspection."""
        if extra:
            raise InspectionValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_clean, asset_key = _clean_label(asset_label, 'Asset label')
        asset_kind = _clean_asset_kind(asset_kind)
        type_clean, type_key = _clean_label(
            inspection_type_label, 'Inspection type label')
        due_clean = _clean_date(due_date, 'due_date').isoformat()
        interval_days = _clean_interval_days(interval_days)
        completion_values = (completed_date, result, inspector_label)
        completion_supplied = [value is not None for value in completion_values]
        if any(completion_supplied) and not all(completion_supplied):
            raise InspectionValidationError(
                'completed_date, result and inspector_label must be supplied '
                'together')
        completing = all(completion_supplied)
        completed_clean = None
        result_clean = None
        inspector_clean = None
        next_due = None
        if completing:
            completed_clean = _clean_date(
                completed_date, 'completed_date').isoformat()
            result_clean = _clean_result(result)
            inspector_clean, _inspector_key = _clean_label(
                inspector_label, 'Inspector label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            instant = self._resolve_at(at)
            stamp = _iso(instant)
            if completing:
                if date.fromisoformat(completed_clean) > instant.date():
                    raise InspectionValidationError(
                        'completed_date cannot be after the current UTC date')
                next_due = compute_next_due_date(completed_clean, interval_days)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                inspection_id = self._new_id_locked(tenant_id)
                status = 'completed' if completing else 'pending'
                self._db.execute(
                    f'INSERT INTO {INSPECTIONS_TABLE}('
                    'tenant_id, inspection_id, asset_label, asset_label_key,'
                    ' asset_kind, inspection_type_label, inspection_type_key,'
                    ' due_date, interval_days, status, completed_date, result,'
                    ' inspector_label, completed_at, completed_by, revision,'
                    ' created_at, created_by, updated_at, updated_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, inspection_id, asset_clean, asset_key,
                     asset_kind, type_clean, type_key, due_clean, interval_days,
                     status, completed_clean, result_clean, inspector_clean,
                     stamp if completing else None,
                     actor if completing else None,
                     1, stamp, actor, stamp, actor))
                self._append_event_locked(
                    tenant_id, inspection_id, 'created', actor, stamp, {
                        'asset_label': asset_clean,
                        'asset_kind': asset_kind,
                        'inspection_type_label': type_clean,
                        'due_date': due_clean,
                        'interval_days': interval_days,
                        'status': status,
                        'completed_date': completed_clean,
                        'result': result_clean,
                        'inspector_label': inspector_clean,
                        'next_due_date': next_due,
                        'revision': 1,
                    })
                row = self._fetch_inspection_locked(tenant_id, inspection_id)
                self._db.commit()
            except InspectionRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise InspectionStorageError(
                    'Inspection registry storage unavailable') from None
            return self._public_inspection(row, instant.date())

    def complete_inspection(self, tenant_id, inspection_id, *, completed_date,
                            result, inspector_label, actor=None, at=None,
                            **extra):
        """Transition one pending own-tenant inspection to completed terminal."""
        if extra:
            raise InspectionValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        inspection_id = _clean_inspection_id(inspection_id)
        completed_clean = _clean_date(
            completed_date, 'completed_date').isoformat()
        result_clean = _clean_result(result)
        inspector_clean, _inspector_key = _clean_label(
            inspector_label, 'Inspector label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            instant = self._resolve_at(at)
            stamp = _iso(instant)
            if date.fromisoformat(completed_clean) > instant.date():
                raise InspectionValidationError(
                    'completed_date cannot be after the current UTC date')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_inspection_locked(tenant_id, inspection_id)
                if row is None:
                    self._rollback_quietly()
                    raise InspectionNotFoundError('Inspection not found')
                if row['status'] == 'completed':
                    self._rollback_quietly()
                    raise InspectionStateError(
                        'Inspection is already completed')
                interval_days = int(row['interval_days'])
                next_due = compute_next_due_date(
                    completed_clean, interval_days)
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {INSPECTIONS_TABLE} SET status=?,'
                    ' completed_date=?, result=?, inspector_label=?,'
                    ' completed_at=?, completed_by=?, updated_at=?,'
                    ' updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND inspection_id=? AND status=?',
                    ('completed', completed_clean, result_clean,
                     inspector_clean, stamp, actor, stamp, actor, revision,
                     tenant_id, inspection_id, 'pending'))
                self._append_event_locked(
                    tenant_id, inspection_id, 'completed', actor, stamp, {
                        'completed_date': completed_clean,
                        'result': result_clean,
                        'inspector_label': inspector_clean,
                        'interval_days': interval_days,
                        'next_due_date': next_due,
                        'status': 'completed',
                        'revision': revision,
                    })
                updated = self._fetch_inspection_locked(tenant_id, inspection_id)
                self._db.commit()
            except InspectionRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise InspectionStorageError(
                    'Inspection registry storage unavailable') from None
            return self._public_inspection(updated, instant.date())

    def get_inspection(self, tenant_id, inspection_id, *, at=None):
        """Return own-tenant public record or None for missing/foreign id."""
        tenant_id = _clean_tenant_id(tenant_id)
        inspection_id = _clean_inspection_id(inspection_id)
        with self._lock:
            self._require_open()
            instant = self._resolve_at(at)
            try:
                row = self._fetch_inspection_locked(tenant_id, inspection_id)
            except sqlite3.Error:
                raise InspectionStorageError(
                    'Inspection registry storage unavailable') from None
            return (None if row is None
                    else self._public_inspection(row, instant.date()))

    def list_inspections(self, tenant_id, *, status=None, asset_kind=None,
                         asset_label=None, inspection_type_label=None,
                         result=None, overdue=None, limit=DEFAULT_LIST_LIMIT,
                         offset=0, at=None):
        """List own-tenant inspections deterministically due-date first."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in INSPECTION_STATUSES:
            raise InspectionValidationError(
                'status must be one of: ' + ', '.join(INSPECTION_STATUSES))
        if asset_kind is not None:
            asset_kind = _clean_asset_kind(asset_kind)
        asset_key = None
        if asset_label is not None:
            asset_key = _clean_label(asset_label, 'Asset label')[1]
        type_key = None
        if inspection_type_label is not None:
            type_key = _clean_label(
                inspection_type_label, 'Inspection type label')[1]
        if result is not None:
            result = _clean_result(result)
        if overdue is not None and not isinstance(overdue, bool):
            raise InspectionValidationError('overdue must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if asset_kind is not None:
            clauses.append('asset_kind=?')
            params.append(asset_kind)
        if asset_key is not None:
            clauses.append('asset_label_key=?')
            params.append(asset_key)
        if type_key is not None:
            clauses.append('inspection_type_key=?')
            params.append(type_key)
        if result is not None:
            clauses.append('result=?')
            params.append(result)
        with self._lock:
            self._require_open()
            instant = self._resolve_at(at)
            instant_date = instant.date()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {INSPECTIONS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY due_date ASC, inspection_id ASC',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise InspectionStorageError(
                    'Inspection registry storage unavailable') from None
            records = [
                self._public_inspection(row, instant_date) for row in rows
            ]
        if overdue is not None:
            records = [
                record for record in records
                if record['is_overdue'] is overdue
            ]
        return records[offset:offset + limit]

    def overdue_inspections(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT,
                            offset=0, at=None):
        """Return pending overdue own-tenant inspections due-date order."""
        return self.list_inspections(
            tenant_id, status='pending', overdue=True, limit=limit,
            offset=offset, at=at)

    def list_history(self, tenant_id, inspection_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only inspection events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if inspection_id is not None:
            inspection_id = _clean_inspection_id(inspection_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise InspectionValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if inspection_id is not None:
            clauses.append('inspection_id=?')
            params.append(inspection_id)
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
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise InspectionStorageError(
                    'Inspection registry storage unavailable') from None
            return [self._event_public(row) for row in rows]

    def list_events(self, tenant_id, inspection_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (chronological inspection events)."""
        return self.list_history(
            tenant_id, inspection_id=inspection_id, action=action,
            limit=limit, offset=offset)

    def list_audit(self, tenant_id, inspection_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (own-tenant audit-ready history)."""
        return self.list_history(
            tenant_id, inspection_id=inspection_id, action=action,
            limit=limit, offset=offset)

    def get_history(self, tenant_id, inspection_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological history for one own-tenant inspection id."""
        return self.list_history(
            tenant_id, inspection_id=inspection_id, action=action,
            limit=limit, offset=offset)


# Aliases for explicit store/registry naming.
PilotInspectionRegistryStore = PilotInspectionRegistry
InspectionRegistry = PilotInspectionRegistry

__all__ = [
    'INSPECTIONS_TABLE',
    'EVENTS_TABLE',
    'INSPECTION_ID_PREFIX',
    'INSPECTION_ID_PATTERN',
    'ASSET_KINDS',
    'INSPECTION_STATUSES',
    'INSPECTION_RESULTS',
    'EVENT_ACTIONS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_INSPECTION_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_INTERVAL_DAYS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'InspectionRegistryError',
    'InspectionValidationError',
    'InspectionNotFoundError',
    'InspectionStateError',
    'InspectionStorageError',
    'compute_next_due_date',
    'calculate_next_due_date',
    'PilotInspectionRegistry',
    'PilotInspectionRegistryStore',
    'InspectionRegistry',
]

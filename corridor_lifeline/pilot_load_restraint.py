"""Tenant-scoped pilot load restraint inspection registry backend (A390).

Audit of neighbouring pilot registries before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores tenant consignment/load records with
  origin/destination/cargo/carrier/vehicle labels, mass/volume fields and
  booked/in-transit/delivered/cancelled lifecycle; it has no load-restraint
  inspection records, restraint method/checker labels, pass/fail/rectified
  result lifecycle, bounded defect notes or re-inspection linkage.
- ``pilot_inspections.py`` (A367) stores generic asset inspections (asset
  kind/label, inspection type, due/completed dates, pass/fail/conditional
  results, overdue queries); it has no load-restraint-specific vehicle/load/
  restraint-method/checker records, fail->rectified lifecycle or explicit
  re-inspection linkage to a failed inspection.
- ``pilot_driver_registry.py`` (A363) and ``pilot_vehicle_registry.py`` (A358)
  store opaque driver/vehicle metadata (licence/expiry or registration/
  capacity/compartment/home-site lifecycle); neither stores load inspections,
  restraint methods, checker labels, defect notes or re-inspection links.
- ``pilot_permits.py`` (A373), ``pilot_shift_roster.py`` (A371) and
  ``pilot_shift_handover.py`` (A382) cover permits, shifts and handovers with
  label-only operational metadata; none is a load-restraint inspection
  registry. Repo-wide grep found no load-restraint inspection capability and
  the suggested paths were absent. No existing capability was found to extend
  or duplicate, so A390 adds ONE new standalone stdlib module + NEW synthetic
  tests without editing ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or
  any other lane's files.

Public contract (stdlib only; synthetic/local use; caller-supplied labels and
values only — no real freight tracking, compliance certification, live feed or
external call is claimed or performed):
- Constants: ``INSPECTION_ID_PREFIX='lri_'``,
  ``INSPECTION_ID_PATTERN=r'^lri_[0-9a-f]{24}$'``,
  ``RESULTS=('pass','fail','rectified')``,
  ``INITIAL_RESULTS=('pass','fail')``,
  ``LEGAL_TRANSITIONS={'pass':(), 'fail':('rectified',),
  'rectified':()}``, ``EVENT_ACTIONS=('created','result_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_INSPECTIONS_PER_TENANT=5000`` /
  ``HARD_MAX_INSPECTIONS_PER_TENANT=20000``, label/notes/list bounds.
- ``PilotLoadRestraintRegistry(path, *, now=None, id_generator=None,
  max_inspections_per_tenant=5000)`` (aliases
  ``PilotLoadRestraintInspectionRegistry``/``LoadRestraintRegistry``/
  ``LoadRestraintInspectionRegistry``) stores own-tenant records and
  append-only audit events in private SQLite tables
  ``pilot_load_restraint_inspections`` and ``pilot_load_restraint_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink/blocker
  paths rejected before touching parents; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3``
  path for future coordinated wiring so existing backup/restore snapshots
  include both tables without adding a database file. Schema has no customer/
  contact/email/phone/address/licence-number/price/cost/currency/secret/
  free-text-unbounded/live-feed/telematics columns.
- ``create_inspection(tenant_id, *, vehicle_label, load_label,
  restraint_method_label, checker_label, result, defect_notes=None,
  re_inspection_of=None, actor=None, at=None, inspection_id=None)`` validates
  clean bounded cached display labels (trimmed UTF-8/control-free/secret-PII
  pattern-free, max 160) for vehicle/load/restraint method/checker, strict
  initial ``result`` in ``pass``/``fail`` (``rectified`` is reached only via
  the legal fail->rectified transition), optional bounded ``defect_notes``
  (<=500 chars trimmed; secret/email/phone/URL patterns rejected; empty ->
  None), optional own-tenant ``re_inspection_of`` inspection id which must
  reference an existing own-tenant inspection whose result is ``fail`` (missing/
  foreign generic not-found, non-failed target state error; no mutation),
  bounded actor (default ``system``; secret-like actor stored ``[REDACTED]``)
  and injected clock/explicit aware ``at``. Extra keyword fields (price/
  customer/contact/licence/etc.) are rejected with fixed secret-free errors.
  Creates an immutable generated ``lri_<24hex>`` record (optional deterministic
  ``id_generator(prefix)`` or validated optional explicit id; per-tenant total
  cap enforced transactionally; duplicate explicit id conflict no mutation)
  with revision 1 and one ``created`` event atomically. Public keys:
  ``inspection_id``, ``tenant_id``, ``vehicle_label``, ``load_label``,
  ``restraint_method_label``, ``checker_label``, ``result``, ``is_pass``,
  ``is_fail``, ``is_rectified``, ``defect_notes``, ``re_inspection_of``,
  ``is_re_inspection``, ``created_at``, ``created_by``, ``updated_at``,
  ``updated_by``, ``result_changed_at``, ``rectified_at``, ``revision``,
  ``record_source='caller_supplied_synthetic'``,
  ``real_compliance_certification=False`` and ``external_calls=0``.
- Result lifecycle: ``pass`` and ``rectified`` are terminal; only ``fail ->
  rectified`` is legal. ``update_result(tenant_id, inspection_id, result, *,
  actor=None, at=None)`` (alias/helper ``rectify_inspection(tenant_id,
  inspection_id, *, actor=None, at=None)``) validates target is ``rectified``
  and current result is ``fail``, increments revision, updates updated/
  result-changed/rectified timestamps and appends one ``result_changed`` event
  atomically; any other same/other transition raises
  ``LoadRestraintStateError('Invalid load restraint inspection result
  transition')`` status 409 with no mutation; missing/foreign ids raise generic
  ``LoadRestraintNotFoundError('Load restraint inspection not found')`` status
  404. SQLite triggers reject DELETE and every UPDATE except fail->rectified
  preserving immutable identity/labels/notes/re-inspection-of/created fields and
  incrementing revision by exactly one; event rows reject UPDATE/DELETE.
- Reads/history: ``get_inspection(tenant_id, inspection_id)`` returns public
  record or None foreign/missing. ``list_inspections(tenant_id, *, result=None,
  vehicle_label=None, load_label=None, restraint_method_label=None,
  checker_label=None, re_inspection_of=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered ``created_at DESC, inspection_id ASC`` with
  validated optional result/boolean/label/re-inspection filters and strict
  bounded pagination. ``list_reinspections(tenant_id, inspection_id)`` returns
  own-tenant inspections whose ``re_inspection_of`` equals that id (empty if
  none/foreign). ``list_events(tenant_id, *, inspection_id=None, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``) returns
  chronological own-tenant append-only audit events with fixed keys
  ``event_id``, ``tenant_id``, ``inspection_id``, ``action``, ``actor``,
  ``at``, ``detail`` (structural created/result-transition summary only, no raw
  input echo).
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/results may exist independently across tenants; foreign/
  missing reads return None/empty/not-found generically. All validation/
  sensitive/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free status/code messages and never echo raw inputs/labels/
  notes/ids/paths. No network, email, buyer/supplier contact, GPS/telematics,
  live feed, certification body, provider, deployment or external call occurs;
  labels and caller-supplied values are synthetic only and
  ``real_compliance_certification=False`` is always exposed.
  **NOT YET READY FOR PILOTS** retained.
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

INSPECTIONS_TABLE = 'pilot_load_restraint_inspections'
EVENTS_TABLE = 'pilot_load_restraint_events'
INSPECTION_ID_PREFIX = 'lri_'
INSPECTION_ID_PATTERN = r'^lri_[0-9a-f]{24}$'
RESULTS = ('pass', 'fail', 'rectified')
INITIAL_RESULTS = ('pass', 'fail')
LEGAL_TRANSITIONS = {
    'pass': (),
    'fail': ('rectified',),
    'rectified': (),
}
EVENT_ACTIONS = ('created', 'result_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_INSPECTIONS_PER_TENANT = 5000
HARD_MAX_INSPECTIONS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_DEFECT_NOTES_CHARS = 500
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_INSPECTION_ID_RE = re.compile(INSPECTION_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_load_restraint_inspections (
    tenant_id TEXT NOT NULL,
    inspection_id TEXT NOT NULL,
    vehicle_label TEXT NOT NULL,
    vehicle_key TEXT NOT NULL,
    load_label TEXT NOT NULL,
    load_key TEXT NOT NULL,
    restraint_method_label TEXT NOT NULL,
    restraint_key TEXT NOT NULL,
    checker_label TEXT NOT NULL,
    checker_key TEXT NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('pass','fail','rectified')),
    defect_notes TEXT,
    re_inspection_of TEXT,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    result_changed_at TEXT NOT NULL,
    rectified_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, inspection_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_load_restraint_tenant_created
    ON pilot_load_restraint_inspections(tenant_id, created_at DESC, inspection_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_load_restraint_reinspection
    ON pilot_load_restraint_inspections(tenant_id, re_inspection_of);
CREATE TABLE IF NOT EXISTS pilot_load_restraint_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    inspection_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','result_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_load_restraint_events_tenant
    ON pilot_load_restraint_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_load_restraint_no_delete
    BEFORE DELETE ON pilot_load_restraint_inspections
    BEGIN SELECT RAISE(ABORT, 'pilot load restraint inspections are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_load_restraint_immutable
    BEFORE UPDATE ON pilot_load_restraint_inspections
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.inspection_id IS NOT OLD.inspection_id
      OR NEW.vehicle_label IS NOT OLD.vehicle_label
      OR NEW.vehicle_key IS NOT OLD.vehicle_key
      OR NEW.load_label IS NOT OLD.load_label
      OR NEW.load_key IS NOT OLD.load_key
      OR NEW.restraint_method_label IS NOT OLD.restraint_method_label
      OR NEW.restraint_key IS NOT OLD.restraint_key
      OR NEW.checker_label IS NOT OLD.checker_label
      OR NEW.checker_key IS NOT OLD.checker_key
      OR NEW.defect_notes IS NOT OLD.defect_notes
      OR NEW.re_inspection_of IS NOT OLD.re_inspection_of
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot load restraint immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_load_restraint_result_transition
    BEFORE UPDATE OF result ON pilot_load_restraint_inspections
    WHEN NOT (OLD.result = 'fail' AND NEW.result = 'rectified')
    BEGIN SELECT RAISE(ABORT, 'pilot load restraint invalid result transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_load_restraint_events_no_update
    BEFORE UPDATE ON pilot_load_restraint_events
    BEGIN SELECT RAISE(ABORT, 'pilot load restraint events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_load_restraint_events_no_delete
    BEFORE DELETE ON pilot_load_restraint_events
    BEGIN SELECT RAISE(ABORT, 'pilot load restraint events are append-only'); END;
"""


class LoadRestraintError(ValueError):
    """Fixed, secret-free load restraint registry error base."""

    status = 400
    code = 'load_restraint_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class LoadRestraintValidationError(LoadRestraintError):
    status = 422
    code = 'load_restraint_validation_error'


class LoadRestraintSensitiveError(LoadRestraintValidationError):
    code = 'load_restraint_sensitive_error'


class LoadRestraintNotFoundError(LoadRestraintError):
    status = 404
    code = 'load_restraint_not_found'


class LoadRestraintConflictError(LoadRestraintError):
    status = 409
    code = 'load_restraint_conflict'


class LoadRestraintStateError(LoadRestraintError):
    status = 409
    code = 'load_restraint_state_error'


class LoadRestraintLimitError(LoadRestraintError):
    status = 409
    code = 'load_restraint_limit_reached'


class LoadRestraintStorageError(LoadRestraintError):
    status = 503
    code = 'load_restraint_storage_unavailable'


def _has_control(value, *, allow_whitespace_controls=False):
    for char in value:
        code = ord(char)
        if code == 127 or (code < 32 and not (
                allow_whitespace_controls and char in '\n\t')):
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
        raise LoadRestraintValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise LoadRestraintSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise LoadRestraintValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise LoadRestraintValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise LoadRestraintValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise LoadRestraintValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise LoadRestraintSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise LoadRestraintValidationError(label + ' is invalid')
    return cleaned, key


def _clean_defect_notes(notes):
    if notes is None:
        return None
    if not isinstance(notes, str):
        raise LoadRestraintValidationError('defect_notes is invalid')
    if not _valid_utf8(notes) or _has_control(
            notes, allow_whitespace_controls=True):
        raise LoadRestraintValidationError('defect_notes is invalid')
    cleaned = notes.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DEFECT_NOTES_CHARS:
        raise LoadRestraintValidationError(
            f'defect_notes must be at most {MAX_DEFECT_NOTES_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise LoadRestraintSensitiveError(
            'defect_notes must not contain secret or personal data')
    return cleaned


def _clean_inspection_id(value):
    if (not isinstance(value, str)
            or _INSPECTION_ID_RE.fullmatch(value) is None):
        raise LoadRestraintValidationError('inspection_id is invalid')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise LoadRestraintValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise LoadRestraintValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise LoadRestraintValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise LoadRestraintValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise LoadRestraintValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise LoadRestraintValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise LoadRestraintValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise LoadRestraintValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise LoadRestraintValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise LoadRestraintValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise LoadRestraintValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise LoadRestraintValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise LoadRestraintValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_result_filter(value):
    if not isinstance(value, str) or value not in RESULTS:
        raise LoadRestraintValidationError(
            'result must be one of: ' + ', '.join(RESULTS))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise LoadRestraintValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotLoadRestraintRegistry:
    """Private SQLite-backed tenant load-restraint inspection registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_inspections_per_tenant=(
                     DEFAULT_MAX_INSPECTIONS_PER_TENANT)):
        if now is not None and not callable(now):
            raise LoadRestraintValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise LoadRestraintValidationError('id_generator must be callable')
        if (type(max_inspections_per_tenant) is not int
                or not 1 <= max_inspections_per_tenant
                <= HARD_MAX_INSPECTIONS_PER_TENANT):
            raise LoadRestraintValidationError(
                'max_inspections_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_INSPECTIONS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_inspections_per_tenant = max_inspections_per_tenant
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
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable') from None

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
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable')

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
            raise LoadRestraintValidationError(
                'Load restraint registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Load restraint registry clock is invalid')
        except LoadRestraintValidationError:
            raise LoadRestraintValidationError(
                'Load restraint registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = INSPECTION_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(INSPECTION_ID_PREFIX)
                except Exception:
                    raise LoadRestraintValidationError(
                        'Load restraint id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _INSPECTION_ID_RE.fullmatch(candidate) is None):
                    raise LoadRestraintValidationError(
                        'Load restraint id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_load_restraint_inspections'
                ' WHERE tenant_id=? AND inspection_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise LoadRestraintStorageError(
            'Could not allocate load restraint inspection id')

    def _fetch_locked(self, tenant_id, inspection_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_load_restraint_inspections'
                ' WHERE tenant_id=? AND inspection_id=?',
                (tenant_id, inspection_id)).fetchone()
        except sqlite3.Error:
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable') from None

    @staticmethod
    def _public(row):
        result = row['result']
        return {
            'inspection_id': row['inspection_id'],
            'tenant_id': row['tenant_id'],
            'vehicle_label': row['vehicle_label'],
            'load_label': row['load_label'],
            'restraint_method_label': row['restraint_method_label'],
            'checker_label': row['checker_label'],
            'result': result,
            'is_pass': result == 'pass',
            'is_fail': result == 'fail',
            'is_rectified': result == 'rectified',
            'defect_notes': row['defect_notes'],
            're_inspection_of': row['re_inspection_of'],
            'is_re_inspection': row['re_inspection_of'] is not None,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'result_changed_at': row['result_changed_at'],
            'rectified_at': row['rectified_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'real_compliance_certification': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'inspection_id': row['inspection_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, inspection_id, action, actor,
                             at, detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_load_restraint_events('
                'tenant_id, inspection_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, inspection_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise LoadRestraintStorageError(
                'Load restraint registry storage unavailable') from None

    def create_inspection(
            self, tenant_id, *, vehicle_label, load_label,
            restraint_method_label, checker_label, result, defect_notes=None,
            re_inspection_of=None, actor=None, at=None, inspection_id=None,
            **extra):
        """Create one caller-supplied synthetic load-restraint inspection."""
        if extra:
            raise LoadRestraintValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        vehicle_display, vehicle_key = _clean_label(
            vehicle_label, 'vehicle_label')
        load_display, load_key = _clean_label(load_label, 'load_label')
        restraint_display, restraint_key = _clean_label(
            restraint_method_label, 'restraint_method_label')
        checker_display, checker_key = _clean_label(
            checker_label, 'checker_label')
        if not isinstance(result, str) or result not in INITIAL_RESULTS:
            raise LoadRestraintValidationError(
                'result must be one of: ' + ', '.join(INITIAL_RESULTS))
        notes = _clean_defect_notes(defect_notes)
        previous_id = None
        if re_inspection_of is not None:
            previous_id = _clean_inspection_id(re_inspection_of)
        actor = _clean_actor(actor)
        if inspection_id is not None:
            inspection_id = _clean_inspection_id(inspection_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if previous_id is not None:
                    previous = self._fetch_locked(tenant_id, previous_id)
                    if previous is None:
                        raise LoadRestraintNotFoundError(
                            'Load restraint inspection not found')
                    if previous['result'] != 'fail':
                        raise LoadRestraintStateError(
                            'Re-inspection must reference a failed inspection')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_load_restraint_inspections'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_inspections_per_tenant:
                    raise LoadRestraintLimitError(
                        'Load restraint inspection limit reached for this '
                        'tenant')
                if inspection_id is None:
                    iid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, inspection_id) is not None:
                        raise LoadRestraintConflictError(
                            'Load restraint inspection id already exists')
                    iid = inspection_id
                rectified_at = None
                self._db.execute(
                    'INSERT INTO pilot_load_restraint_inspections('
                    'tenant_id, inspection_id, vehicle_label, vehicle_key,'
                    ' load_label, load_key, restraint_method_label,'
                    ' restraint_key, checker_label, checker_key, result,'
                    ' defect_notes, re_inspection_of, created_at, created_by,'
                    ' updated_at, updated_by, result_changed_at, rectified_at,'
                    ' revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)',
                    (tenant_id, iid, vehicle_display, vehicle_key,
                     load_display, load_key, restraint_display, restraint_key,
                     checker_display, checker_key, result, notes, previous_id,
                     stamp, actor, stamp, actor, stamp, rectified_at))
                detail = {
                    'result': result,
                    'vehicle_label': vehicle_display,
                    'load_label': load_display,
                    'restraint_method_label': restraint_display,
                    'checker_label': checker_display,
                    're_inspection_of': previous_id,
                    'revision': 1,
                    'record_source': RECORD_SOURCE,
                    'real_compliance_certification': False,
                    'external_calls': 0,
                }
                if notes is not None:
                    detail['defect_notes'] = notes
                self._append_event_locked(
                    tenant_id, iid, 'created', actor, stamp, detail)
                row = self._fetch_locked(tenant_id, iid)
                self._db.commit()
            except LoadRestraintError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable') from None
            if row is None:
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable')
            return self._public(row)

    def get_inspection(self, tenant_id, inspection_id):
        """Return one own-tenant public inspection or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        inspection_id = _clean_inspection_id(inspection_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, inspection_id)
            return None if row is None else self._public(row)

    def update_result(self, tenant_id, inspection_id, result, *,
                      actor=None, at=None):
        """Apply legal fail -> rectified transition and append audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        inspection_id = _clean_inspection_id(inspection_id)
        new_result = _clean_result_filter(result)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, inspection_id)
                if row is None:
                    raise LoadRestraintNotFoundError(
                        'Load restraint inspection not found')
                old_result = row['result']
                if new_result not in LEGAL_TRANSITIONS[old_result]:
                    raise LoadRestraintStateError(
                        'Invalid load restraint inspection result transition')
                revision = int(row['revision']) + 1
                rectified_at = (
                    stamp if new_result == 'rectified'
                    else row['rectified_at'])
                self._db.execute(
                    'UPDATE pilot_load_restraint_inspections SET result=?,'
                    ' revision=?, updated_at=?, updated_by=?,'
                    ' result_changed_at=?, rectified_at=?'
                    ' WHERE tenant_id=? AND inspection_id=? AND result=?',
                    (new_result, revision, stamp, actor, stamp, rectified_at,
                     tenant_id, inspection_id, old_result))
                self._append_event_locked(
                    tenant_id, inspection_id, 'result_changed', actor, stamp, {
                        'from_result': old_result,
                        'to_result': new_result,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, inspection_id)
                self._db.commit()
            except LoadRestraintError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable') from None
            if row is None:
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable')
            return self._public(row)

    def rectify_inspection(self, tenant_id, inspection_id, *, actor=None,
                           at=None):
        """Convenience wrapper for fail -> rectified transition."""
        return self.update_result(
            tenant_id, inspection_id, 'rectified', actor=actor, at=at)

    def list_inspections(
            self, tenant_id, *, result=None, vehicle_label=None,
            load_label=None, restraint_method_label=None, checker_label=None,
            re_inspection_of=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant inspections deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if result is not None:
            result = _clean_result_filter(result)
        vehicle_key = None
        if vehicle_label is not None:
            _display, vehicle_key = _clean_label(
                vehicle_label, 'vehicle_label')
        load_key = None
        if load_label is not None:
            _display, load_key = _clean_label(load_label, 'load_label')
        restraint_key = None
        if restraint_method_label is not None:
            _display, restraint_key = _clean_label(
                restraint_method_label, 'restraint_method_label')
        checker_key = None
        if checker_label is not None:
            _display, checker_key = _clean_label(
                checker_label, 'checker_label')
        previous_id = None
        if re_inspection_of is not None:
            previous_id = _clean_inspection_id(re_inspection_of)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if result is not None:
            clauses.append('result=?')
            params.append(result)
        if vehicle_key is not None:
            clauses.append('vehicle_key=?')
            params.append(vehicle_key)
        if load_key is not None:
            clauses.append('load_key=?')
            params.append(load_key)
        if restraint_key is not None:
            clauses.append('restraint_key=?')
            params.append(restraint_key)
        if checker_key is not None:
            clauses.append('checker_key=?')
            params.append(checker_key)
        if previous_id is not None:
            clauses.append('re_inspection_of=?')
            params.append(previous_id)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_load_restraint_inspections WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, inspection_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def list_reinspections(self, tenant_id, inspection_id):
        """Return own-tenant inspections linked as re-inspections of id."""
        return self.list_inspections(
            tenant_id, re_inspection_of=inspection_id,
            limit=MAX_LIST_LIMIT)['items']

    def list_events(self, tenant_id, *, inspection_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only inspection history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if inspection_id is not None:
            clauses.append('inspection_id=?')
            params.append(_clean_inspection_id(inspection_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_load_restraint_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise LoadRestraintStorageError(
                    'Load restraint registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotLoadRestraintInspectionRegistry = PilotLoadRestraintRegistry
LoadRestraintRegistry = PilotLoadRestraintRegistry
LoadRestraintInspectionRegistry = PilotLoadRestraintRegistry

__all__ = [
    'INSPECTIONS_TABLE',
    'EVENTS_TABLE',
    'INSPECTION_ID_PREFIX',
    'INSPECTION_ID_PATTERN',
    'RESULTS',
    'INITIAL_RESULTS',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'DEFAULT_MAX_INSPECTIONS_PER_TENANT',
    'HARD_MAX_INSPECTIONS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_DEFECT_NOTES_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'LoadRestraintError',
    'LoadRestraintValidationError',
    'LoadRestraintSensitiveError',
    'LoadRestraintNotFoundError',
    'LoadRestraintConflictError',
    'LoadRestraintStateError',
    'LoadRestraintLimitError',
    'LoadRestraintStorageError',
    'PilotLoadRestraintRegistry',
    'PilotLoadRestraintInspectionRegistry',
    'LoadRestraintRegistry',
    'LoadRestraintInspectionRegistry',
]

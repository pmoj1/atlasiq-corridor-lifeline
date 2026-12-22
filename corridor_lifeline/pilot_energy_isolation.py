"""Tenant-scoped pilot energy isolation (lockout/tagout-style) registry backend (A413, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_hot_work_permits.py`` (A409) stores hot work permit labels, status
  labels and expiry dates; it has no equipment/isolation-point/method labels,
  applied/verified/released/cancelled energy isolation lifecycle or equipment/
  status/method isolation rollups.
- ``pilot_confined_spaces.py`` (A408), ``pilot_fire_equipment.py`` (A399),
  ``pilot_lifting_equipment.py`` (A405), ``pilot_tyre_records.py`` (A403) and
  ``pilot_inspections.py`` (A367) store distinct asset/equipment records and
  inspection/due data; none is an energy-isolation record registry and no
  capability is duplicated or edited.

Honesty boundary: records are **caller-supplied labels only**. This module
never talks to a lockout/tagout device, energy system, plant, safety system,
SCADA/BMS, authority or external service, performs no isolation verification
and makes no external calls. It never claims real lockout/tagout, energy
isolation, safety-system verification, authority/compliance or regulatory
evidence. Every public record carries ``labels_only=True``,
``isolation_verified=False``, ``safety_system_integration=False``,
``regulatory_compliance_claimed=False``, the fixed ``label_only_notice`` and
``external_calls=0``. All labels are bounded secret/PII-free strings; no
personal/customer/contact/price/cost/currency/free-text/secret columns exist.
Synthetic tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ENERGY_ISOLATION_RECORDS_TABLE='pilot_energy_isolation_records'``,
  ``ENERGY_ISOLATION_EVENTS_TABLE='pilot_energy_isolation_events'``,
  ``RECORD_ID_PREFIX='eir_'``, ``RECORD_ID_PATTERN=r'^eir_[0-9a-f]{24}$'``,
  ``STATUSES=('applied','verified','released','cancelled')``,
  ``LEGAL_TRANSITIONS={'applied':('verified','released','cancelled'),
  'verified':('released','cancelled'),'released':(),'cancelled':()}``,
  ``TERMINAL_STATUSES=('released','cancelled')``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``GROUP_BYS=('equipment','status','method')``,
  ``DEFAULT_MAX_RECORDS_PER_TENANT=5000`` /
  ``HARD_MAX_RECORDS_PER_TENANT=10000``, label/list bounds,
  ``LABEL_ONLY_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotEnergyIsolationRegistry(path, *, now=None, id_generator=None,
  max_records_per_tenant=5000)`` (aliases ``EnergyIsolationRegistry``,
  ``PilotEnergyIsolationStore``, ``EnergyIsolationStore``) persists private
  SQLite tables ``pilot_energy_isolation_records`` and append-only
  ``pilot_energy_isolation_events`` via ``prepare_private_sqlite`` (0600 file
  / 0700 directory; ``:memory:``; context manager; idempotent close; blank/
  invalid/directory/symlink paths rejected; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without adding a database file. Record ids default ``eir_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; explicit
  optional ``record_id`` must match the pattern. Identity is scoped by
  ``(tenant_id, isolation_record_id)``; same ids/labels may exist independently
  in another tenant. Records are retained (no delete API); schema has no
  personal/contact/email/phone/address/customer/price/cost/currency/secret/
  free-text/lock-or-tag-device columns.
- ``create_record(tenant_id, *, isolation_label, equipment_label,
  isolation_point_label, method_label, actor=None, at=None, record_id=None,
  **extra)`` (alias ``create_isolation``) validates clean bounded tenant;
  non-empty bounded UTF-8/control-free secret/PII-free labels for isolation,
  equipment, isolation point and method (trimmed display, NFKC/whitespace/
  casefold keys); actor (default ``system``; secret-like text stored
  ``[REDACTED]``); injected clock or explicit aware ``at``; extra keyword
  fields rejected fixed ``'Unsupported fields are not accepted'``. Creates one
  immutable-content ``applied`` revision-1 record with UTC metadata, bounded
  per-tenant count, duplicate explicit id conflict ``'Energy isolation record
  already exists'`` and appends a ``created`` event atomically; failures write
  neither record nor event.
- ``set_status(tenant_id, isolation_record_id, status, *, actor=None,
  reason=None, at=None)`` plus convenience ``verify_isolation``,
  ``release_isolation``, ``cancel_isolation`` enforce legal lifecycle
  ``applied -> verified/released/cancelled``, ``verified -> released/
  cancelled``; ``released``/``cancelled`` are terminal. Same status is an
  idempotent no-op returning the unchanged public record with no event,
  revision or timestamp churn; illegal transitions raise fixed transition
  errors; terminal changes raise fixed state errors. Legal changes increment
  revision, update updated/status-changed metadata and append a
  ``status_changed`` event with previous/status/reason/revision atomically;
  missing/foreign ids raise generic ``EnergyIsolationNotFoundError('Energy
  isolation record not found')`` without mutation/events.
- Read-only ``get_record(tenant_id, isolation_record_id)`` returns own-tenant
  public metadata or ``None`` for missing/foreign ids. ``list_records(tenant_id,
  *, status=None, equipment_label=None, isolation_point_label=None,
  method_label=None, isolation_label=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered ``(isolation_key ASC, isolation_record_id ASC)``
  with validated filters and strict bounded pagination. ``rollup_records(
  tenant_id, *, group_by='equipment', status=None, equipment_label=None,
  isolation_point_label=None, method_label=None, isolation_label=None)``
  validates ``group_by`` in ``equipment``/``status``/``method`` and returns
  deterministic sorted groups with ``group_key``, ``label``, ``record_count``,
  ``applied_count``, ``verified_count``, ``released_count`` and
  ``cancelled_count`` plus overall ``tenant_id``, ``group_by``, ``groups``,
  ``group_count``, ``total_records`` and same status counts; wrappers
  ``equipment_rollup``, ``status_rollup`` and ``method_rollup`` delegate here.
- Audit history: ``list_history(tenant_id, isolation_record_id=None, *,
  action=None, limit=200, offset=0)`` (aliases ``list_audit``/
  ``list_events``/``isolation_history``/``energy_isolation_history``) returns
  chronological own-tenant append-only event rows with ``event_id``,
  ``tenant_id``, ``isolation_record_id``, ``action``, ``actor``, ``at``,
  ``detail``. SQLite triggers reject record DELETE and every non-legal status
  UPDATE or metadata change, enforce terminal states and reject event UPDATE/
  DELETE.
- All validation/secret/PII/notfound/conflict/state/transition/limit/storage/
  clock/id-generator errors are fixed secret-free messages with status/code
  attributes and never echo raw inputs, labels, ids, reasons or paths.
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

ENERGY_ISOLATION_RECORDS_TABLE = 'pilot_energy_isolation_records'
ENERGY_ISOLATION_EVENTS_TABLE = 'pilot_energy_isolation_events'
RECORD_ID_PREFIX = 'eir_'
RECORD_ID_PATTERN = r'^eir_[0-9a-f]{24}$'
STATUSES = ('applied', 'verified', 'released', 'cancelled')
LEGAL_TRANSITIONS = {
    'applied': ('verified', 'released', 'cancelled'),
    'verified': ('released', 'cancelled'),
    'released': (),
    'cancelled': (),
}
TERMINAL_STATUSES = ('released', 'cancelled')
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('equipment', 'status', 'method')
DEFAULT_MAX_RECORDS_PER_TENANT = 5000
HARD_MAX_RECORDS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic energy isolation label records only; callers supply all '
    'labels; not a real lockout/tagout or isolation verification, not a '
    'safety system check and not authority or compliance evidence.'
)
_RECORD_ID_RE = re.compile(RECORD_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_energy_isolation_records (
    tenant_id TEXT NOT NULL,
    isolation_record_id TEXT NOT NULL,
    isolation_label TEXT NOT NULL,
    isolation_key TEXT NOT NULL,
    equipment_label TEXT NOT NULL,
    equipment_key TEXT NOT NULL,
    isolation_point_label TEXT NOT NULL,
    isolation_point_key TEXT NOT NULL,
    method_label TEXT NOT NULL,
    method_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'applied','verified','released','cancelled')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    PRIMARY KEY(tenant_id, isolation_record_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_energy_isolation_tenant_label
    ON pilot_energy_isolation_records(
        tenant_id, isolation_key, isolation_record_id);
CREATE TABLE IF NOT EXISTS pilot_energy_isolation_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    isolation_record_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_energy_isolation_events_tenant
    ON pilot_energy_isolation_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_no_delete
    BEFORE DELETE ON pilot_energy_isolation_records
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_immutable
    BEFORE UPDATE ON pilot_energy_isolation_records
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.isolation_record_id IS NOT OLD.isolation_record_id
      OR NEW.isolation_label IS NOT OLD.isolation_label
      OR NEW.isolation_key IS NOT OLD.isolation_key
      OR NEW.equipment_label IS NOT OLD.equipment_label
      OR NEW.equipment_key IS NOT OLD.equipment_key
      OR NEW.isolation_point_label IS NOT OLD.isolation_point_label
      OR NEW.isolation_point_key IS NOT OLD.isolation_point_key
      OR NEW.method_label IS NOT OLD.method_label
      OR NEW.method_key IS NOT OLD.method_key
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_terminal
    BEFORE UPDATE ON pilot_energy_isolation_records
    WHEN OLD.status IN ('released','cancelled')
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation record is terminal'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_status_transition
    BEFORE UPDATE OF status ON pilot_energy_isolation_records
    WHEN NEW.status IS NOT OLD.status
      AND NOT (
        (OLD.status = 'applied' AND NEW.status IN ('verified','released','cancelled'))
        OR (OLD.status = 'verified' AND NEW.status IN ('released','cancelled'))
      )
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_same_status_block
    BEFORE UPDATE ON pilot_energy_isolation_records
    WHEN NEW.status = OLD.status
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation records only change through a legal status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_status_metadata
    BEFORE UPDATE ON pilot_energy_isolation_records
    WHEN NEW.status <> OLD.status
      AND (NEW.status_changed_by IS NULL OR NEW.status_changed_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation status metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_events_no_update
    BEFORE UPDATE ON pilot_energy_isolation_events
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_energy_isolation_events_no_delete
    BEFORE DELETE ON pilot_energy_isolation_events
    BEGIN SELECT RAISE(ABORT, 'pilot energy isolation events are append-only'); END;
"""


class EnergyIsolationError(ValueError):
    """Fixed, secret-free energy isolation registry error base."""

    status = 400
    code = 'energy_isolation_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class EnergyIsolationValidationError(EnergyIsolationError):
    status = 422
    code = 'energy_isolation_validation_error'


class EnergyIsolationSecretError(EnergyIsolationValidationError):
    code = 'energy_isolation_secret_error'


class EnergyIsolationPIIError(EnergyIsolationValidationError):
    code = 'energy_isolation_pii_error'


class EnergyIsolationNotFoundError(EnergyIsolationError):
    status = 404
    code = 'energy_isolation_not_found'


class EnergyIsolationConflictError(EnergyIsolationError):
    status = 409
    code = 'energy_isolation_conflict'


class EnergyIsolationStateError(EnergyIsolationError):
    status = 409
    code = 'energy_isolation_state_error'


class EnergyIsolationTransitionError(EnergyIsolationStateError):
    code = 'energy_isolation_transition_error'


class EnergyIsolationLimitError(EnergyIsolationError):
    status = 409
    code = 'energy_isolation_limit_reached'


class EnergyIsolationStorageError(EnergyIsolationError):
    status = 503
    code = 'energy_isolation_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise EnergyIsolationValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise EnergyIsolationSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_record_id(record_id):
    if (not isinstance(record_id, str) or not record_id
            or len(record_id) > 64
            or record_id != record_id.strip()
            or _has_control(record_id)
            or _RECORD_ID_RE.fullmatch(record_id) is None):
        raise EnergyIsolationValidationError('isolation record id is invalid')
    return record_id


def _clean_label(value, label):
    if not isinstance(value, str):
        raise EnergyIsolationValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise EnergyIsolationValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise EnergyIsolationValidationError(label + ' is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise EnergyIsolationValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise EnergyIsolationSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise EnergyIsolationPIIError(label + ' must not contain personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_LABEL_CHARS:
        raise EnergyIsolationValidationError(label + ' is invalid')
    return cleaned, key


def _clean_status(value):
    if value not in STATUSES:
        raise EnergyIsolationValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise EnergyIsolationValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise EnergyIsolationValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise EnergyIsolationValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise EnergyIsolationValidationError('reason is invalid')
    if _has_control(reason):
        raise EnergyIsolationValidationError('reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if (len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned)
            or _PII_TEXT.search(cleaned)):
        raise EnergyIsolationValidationError('reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise EnergyIsolationValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise EnergyIsolationValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise EnergyIsolationValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise EnergyIsolationValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise EnergyIsolationValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise EnergyIsolationValidationError(label) from None
    else:
        raise EnergyIsolationValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EnergyIsolationValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise EnergyIsolationValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotEnergyIsolationRegistry:
    """Private SQLite-backed tenant energy isolation records and audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT):
        if now is not None and not callable(now):
            raise EnergyIsolationValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise EnergyIsolationValidationError('id_generator must be callable')
        if (type(max_records_per_tenant) is not int
                or not 1 <= max_records_per_tenant
                <= HARD_MAX_RECORDS_PER_TENANT):
            raise EnergyIsolationValidationError(
                'max_records_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RECORDS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_records_per_tenant = max_records_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path).strip() or self.path.is_symlink()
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
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable') from None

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
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable')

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
            raise EnergyIsolationValidationError(
                'Energy isolation registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Energy isolation registry clock')
        except EnergyIsolationValidationError:
            raise EnergyIsolationValidationError(
                'Energy isolation registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = RECORD_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(RECORD_ID_PREFIX)
                except Exception:
                    raise EnergyIsolationValidationError(
                        'Energy isolation id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _RECORD_ID_RE.fullmatch(candidate) is None):
                    raise EnergyIsolationValidationError(
                        'Energy isolation id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {ENERGY_ISOLATION_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND isolation_record_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise EnergyIsolationStorageError(
            'Could not allocate energy isolation record id')

    def _fetch_locked(self, tenant_id, record_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ENERGY_ISOLATION_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND isolation_record_id=?',
                (tenant_id, record_id)).fetchone()
        except sqlite3.Error:
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable') from None

    @staticmethod
    def _public(row):
        status = row['status']
        return {
            'tenant_id': row['tenant_id'],
            'isolation_record_id': row['isolation_record_id'],
            'isolation_label': row['isolation_label'],
            'equipment_label': row['equipment_label'],
            'isolation_point_label': row['isolation_point_label'],
            'method_label': row['method_label'],
            'status': status,
            'is_applied': status == 'applied',
            'is_verified': status == 'verified',
            'is_released': status == 'released',
            'is_cancelled': status == 'cancelled',
            'revision': row['revision'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'labels_only': True,
            'isolation_verified': False,
            'safety_system_integration': False,
            'regulatory_compliance_claimed': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'isolation_record_id': row['isolation_record_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, record_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {ENERGY_ISOLATION_EVENTS_TABLE}'
                '(tenant_id, isolation_record_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, record_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise EnergyIsolationStorageError(
                'Energy isolation registry storage unavailable') from None

    def create_record(
            self, tenant_id, *, isolation_label, equipment_label,
            isolation_point_label, method_label, actor=None, at=None,
            record_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant isolation record."""
        if extra:
            raise EnergyIsolationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        isolation_display, isolation_key = _clean_label(
            isolation_label, 'isolation_label')
        equipment_display, equipment_key = _clean_label(
            equipment_label, 'equipment_label')
        point_display, point_key = _clean_label(
            isolation_point_label, 'isolation_point_label')
        method_display, method_key = _clean_label(
            method_label, 'method_label')
        actor = _clean_actor(actor)
        explicit_id = (
            None if record_id is None else _clean_record_id(record_id))
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {ENERGY_ISOLATION_RECORDS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_records_per_tenant:
                    self._rollback_quietly()
                    raise EnergyIsolationLimitError(
                        'Energy isolation record limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {ENERGY_ISOLATION_RECORDS_TABLE}'
                        ' WHERE tenant_id=? AND isolation_record_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise EnergyIsolationConflictError(
                            'Energy isolation record already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {ENERGY_ISOLATION_RECORDS_TABLE}('
                    'tenant_id, isolation_record_id, isolation_label,'
                    ' isolation_key, equipment_label, equipment_key,'
                    ' isolation_point_label, isolation_point_key,'
                    ' method_label, method_key, status, revision,'
                    ' created_by, created_at, updated_by, updated_at,'
                    ' status_changed_by, status_changed_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, isolation_display, isolation_key,
                     equipment_display, equipment_key, point_display, point_key,
                     method_display, method_key, 'applied', 1, actor, at_iso,
                     actor, at_iso, None, None))
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    {'isolation_label': isolation_display,
                     'equipment_label': equipment_display,
                     'isolation_point_label': point_display,
                     'method_label': method_display,
                     'status': 'applied', 'revision': 1})
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except EnergyIsolationError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable') from None
            if row is None:
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable')
            return self._public(row)

    create_isolation = create_record

    def get_record(self, tenant_id, record_id):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        record_id = _clean_record_id(record_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, record_id)
            return None if row is None else self._public(row)

    def _query_filters(
            self, tenant_id, *, status, equipment_label,
            isolation_point_label, method_label, isolation_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if equipment_label is not None:
            _display, equipment_key = _clean_label(
                equipment_label, 'equipment_label')
            clauses.append('equipment_key=?')
            params.append(equipment_key)
        if isolation_point_label is not None:
            _display, point_key = _clean_label(
                isolation_point_label, 'isolation_point_label')
            clauses.append('isolation_point_key=?')
            params.append(point_key)
        if method_label is not None:
            _display, method_key = _clean_label(method_label, 'method_label')
            clauses.append('method_key=?')
            params.append(method_key)
        if isolation_label is not None:
            _display, isolation_key = _clean_label(
                isolation_label, 'isolation_label')
            clauses.append('isolation_key=?')
            params.append(isolation_key)
        return clauses, params

    def list_records(
            self, tenant_id, *, status=None, equipment_label=None,
            isolation_point_label=None, method_label=None, isolation_label=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant isolation records deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, equipment_label=equipment_label,
            isolation_point_label=isolation_point_label,
            method_label=method_label, isolation_label=isolation_label)
        query = (
            f'SELECT * FROM {ENERGY_ISOLATION_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY isolation_key ASC, isolation_record_id ASC'
            + ' LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable') from None
        return {'items': [self._public(row) for row in rows],
                'count': len(rows)}

    list_isolations = list_records

    def set_status(
            self, tenant_id, record_id, status, *, actor=None, reason=None,
            at=None, **extra):
        if extra:
            raise EnergyIsolationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        record_id = _clean_record_id(record_id)
        status = _clean_status(status)
        cleaned_actor = _clean_actor(actor)
        cleaned_reason = _clean_reason(reason)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, record_id)
                if row is None:
                    self._rollback_quietly()
                    raise EnergyIsolationNotFoundError(
                        'Energy isolation record not found')
                old_status = row['status']
                if old_status == status:
                    self._rollback_quietly()
                    return self._public(row)
                if old_status in TERMINAL_STATUSES:
                    self._rollback_quietly()
                    label = 'Released' if old_status == 'released' else 'Cancelled'
                    raise EnergyIsolationStateError(
                        f'{label} energy isolation record cannot change status')
                if status not in LEGAL_TRANSITIONS[old_status]:
                    self._rollback_quietly()
                    raise EnergyIsolationTransitionError(
                        'Energy isolation status transition is not allowed')
                revision = row['revision'] + 1
                self._db.execute(
                    f'UPDATE {ENERGY_ISOLATION_RECORDS_TABLE} SET status=?,'
                    ' revision=?, updated_by=?, updated_at=?,'
                    ' status_changed_by=?, status_changed_at=?'
                    ' WHERE tenant_id=? AND isolation_record_id=?',
                    (status, revision, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, tenant_id, record_id))
                self._append_event_locked(
                    tenant_id, record_id, 'status_changed', cleaned_actor,
                    timestamp,
                    {'previous_status': old_status, 'status': status,
                     'reason': cleaned_reason, 'revision': revision})
                self._db.commit()
                updated = self._fetch_locked(tenant_id, record_id)
            except EnergyIsolationError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable') from None
            if updated is None:
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable')
            return self._public(updated)

    def verify_isolation(self, tenant_id, record_id, *, actor=None,
                         reason=None, at=None):
        return self.set_status(tenant_id, record_id, 'verified', actor=actor,
                               reason=reason, at=at)

    def release_isolation(self, tenant_id, record_id, *, actor=None,
                          reason=None, at=None):
        return self.set_status(tenant_id, record_id, 'released', actor=actor,
                               reason=reason, at=at)

    def cancel_isolation(self, tenant_id, record_id, *, actor=None,
                         reason=None, at=None):
        return self.set_status(tenant_id, record_id, 'cancelled', actor=actor,
                               reason=reason, at=at)

    def rollup_records(
            self, tenant_id, *, group_by='equipment', status=None,
            equipment_label=None, isolation_point_label=None,
            method_label=None, isolation_label=None):
        """Deterministically aggregate own-tenant records by equipment/status/method."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status(status)
        clauses, params = self._query_filters(
            tenant_id, status=status, equipment_label=equipment_label,
            isolation_point_label=isolation_point_label,
            method_label=method_label, isolation_label=isolation_label)
        query = (
            f'SELECT * FROM {ENERGY_ISOLATION_RECORDS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, isolation_record_id ASC')
        key_column = {
            'equipment': 'equipment_key',
            'status': 'status',
            'method': 'method_key',
        }[group_by]
        label_column = {
            'equipment': 'equipment_label',
            'status': 'status',
            'method': 'method_label',
        }[group_by]
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable') from None
            groups = {}
            totals = {'count': 0, 'applied': 0, 'verified': 0, 'released': 0,
                      'cancelled': 0}
            for row in rows:
                key = row[key_column]
                group = groups.get(key)
                if group is None:
                    group = {'group_key': key, 'label': row[label_column],
                             'count': 0, 'applied': 0, 'verified': 0,
                             'released': 0, 'cancelled': 0}
                    groups[key] = group
                row_status = row['status']
                for target in (group, totals):
                    target['count'] += 1
                    target[row_status] += 1
            public_groups = []
            for key in sorted(groups):
                group = groups[key]
                public_groups.append({
                    'group_key': group['group_key'],
                    'label': group['label'],
                    'record_count': group['count'],
                    'applied_count': group['applied'],
                    'verified_count': group['verified'],
                    'released_count': group['released'],
                    'cancelled_count': group['cancelled'],
                })
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_records': totals['count'],
                'applied_count': totals['applied'],
                'verified_count': totals['verified'],
                'released_count': totals['released'],
                'cancelled_count': totals['cancelled'],
            }

    def equipment_rollup(self, tenant_id, *, status=None,
                         equipment_label=None, isolation_point_label=None,
                         method_label=None, isolation_label=None):
        return self.rollup_records(
            tenant_id, group_by='equipment', status=status,
            equipment_label=equipment_label,
            isolation_point_label=isolation_point_label,
            method_label=method_label, isolation_label=isolation_label)

    def status_rollup(self, tenant_id, *, status=None, equipment_label=None,
                      isolation_point_label=None, method_label=None,
                      isolation_label=None):
        return self.rollup_records(
            tenant_id, group_by='status', status=status,
            equipment_label=equipment_label,
            isolation_point_label=isolation_point_label,
            method_label=method_label, isolation_label=isolation_label)

    def method_rollup(self, tenant_id, *, status=None, equipment_label=None,
                      isolation_point_label=None, method_label=None,
                      isolation_label=None):
        return self.rollup_records(
            tenant_id, group_by='method', status=status,
            equipment_label=equipment_label,
            isolation_point_label=isolation_point_label,
            method_label=method_label, isolation_label=isolation_label)

    def list_history(self, tenant_id, record_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only energy isolation events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if record_id is not None:
            clauses.append('isolation_record_id=?')
            params.append(_clean_record_id(record_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {ENERGY_ISOLATION_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EnergyIsolationStorageError(
                    'Energy isolation registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    isolation_history = list_history
    energy_isolation_history = list_history


EnergyIsolationRegistry = PilotEnergyIsolationRegistry
PilotEnergyIsolationStore = PilotEnergyIsolationRegistry
EnergyIsolationStore = PilotEnergyIsolationRegistry

__all__ = [
    'ENERGY_ISOLATION_RECORDS_TABLE',
    'ENERGY_ISOLATION_EVENTS_TABLE',
    'RECORD_ID_PREFIX',
    'RECORD_ID_PATTERN',
    'STATUSES',
    'LEGAL_TRANSITIONS',
    'TERMINAL_STATUSES',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DEFAULT_MAX_RECORDS_PER_TENANT',
    'HARD_MAX_RECORDS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'LABEL_ONLY_NOTICE',
    'EnergyIsolationError',
    'EnergyIsolationValidationError',
    'EnergyIsolationSecretError',
    'EnergyIsolationPIIError',
    'EnergyIsolationNotFoundError',
    'EnergyIsolationConflictError',
    'EnergyIsolationStateError',
    'EnergyIsolationTransitionError',
    'EnergyIsolationLimitError',
    'EnergyIsolationStorageError',
    'PilotEnergyIsolationRegistry',
    'EnergyIsolationRegistry',
    'PilotEnergyIsolationStore',
    'EnergyIsolationStore',
]

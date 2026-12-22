"""Tenant-scoped pilot dewatering pump registry backend (A431, stdlib only).

Audit of related pilot asset/inspection/fire/lifting/safety-harness/water/tank/
equipment-hire modules before this module (2026-12-22):
- ``pilot_lifting_equipment.py`` (A405), ``pilot_fire_equipment.py`` (A399)
  and ``pilot_safety_harnesses.py`` (A422) follow sibling asset-registry
  patterns for other equipment domains; none stores dewatering pump records,
  service-due windows, in_service/maintenance/retired lifecycle or pump
  flow-rate label histories. This module does not edit, import or duplicate
  those modules' data.
- ``pilot_inspections.py`` (A367) stores generic asset inspections with
  due/completed dates and pass/fail results; ``pilot_tank_registry.py`` (A365)
  stores storage tanks/levels; ``pilot_water_usage.py`` (A397) stores water
  usage readings/rollups; ``pilot_equipment_hire.py`` (A394) stores hire
  records; ``pilot_toolbox_talks.py`` (A398) stores safety briefing records.
  None is a tenant dewatering pump asset registry with caller-supplied
  service-due warning windows, pump lifecycle and flow-rate label history.
  Repo-wide search found no dewatering pump registry or
  ``pilot_dewatering_pumps.py``, so this module adds ONE new standalone
  backend module + tests without editing ``mining_server.py``,
  ``scripts/atlasiq``, OpenAPI or other lanes' files.

Honesty boundary (labels and caller-supplied values only; no real inspection,
pump test or safety/compliance claim): records are synthetic caller-supplied
operational labels and a caller-supplied calendar service-due date only. This
module does not perform, schedule, certify or record real pump inspections,
flow tests or certifications, does not validate pump types or flow-rate
measurements, does not provide safety, regulatory or legal advice, does not
assess compliance or certification and makes no external call.
``pump_label``, ``pump_type_label`` and ``site_label`` are opaque bounded
labels; ``service_due_date`` is merely a caller-supplied ISO calendar-date
label used for deterministic local flags; flow-rate labels are caller-supplied
opaque history labels, never live telemetry. Every public record carries
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``inspection_performed=False``,
``real_inspection_certification_claimed=False``,
``safety_compliance_claimed=False``, ``regulatory_advice=False``,
``live_pump_feed=False`` and ``external_calls=0``. No customer, contact,
email, phone, address, licence, price, cost, currency, free-text note or
secret fields exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``PUMP_ID_PREFIX='pmp_'``,
  ``PUMP_ID_PATTERN=r'^pmp_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','maintenance','retired')``,
  ``LEGAL_TRANSITIONS={'in_service':('maintenance','retired'),
  'maintenance':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_PUMPS_PER_TENANT=5000`` /
  ``HARD_MAX_PUMPS_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotDewateringPumpRegistry(path, *, now=None, id_generator=None,
  max_pumps_per_tenant=5000)`` (aliases ``PilotDewateringPumpStore``,
  ``DewateringPumpRegistry``, ``DewateringPumpStore``) stores own-tenant records
  and append-only audit events in private SQLite tables ``pilot_dewatering_pumps``
  and ``pilot_dewatering_pump_events`` via ``prepare_private_sqlite`` (0600
  file / 0700 directory; ``:memory:``; context manager; idempotent close;
  invalid/empty/directory/symlink/blocker paths rejected before touching
  parents; closed stores refuse work). Callers may pass an isolated test path
  or the existing private ``pilot.sqlite3`` path for future coordinated wiring
  so existing backup/restore snapshots include both tables without adding a
  database file.
- ``create_pump(tenant_id, *, pump_label, pump_type_label,
  site_label, service_due_date, warning_window_days, actor=None, at=None,
  pump_id=None)`` validates clean bounded UTF-8/control-free labels
  (trimmed display max 160 chars; NFKC/whitespace/casefold matching keys;
  secret-like, email, phone and URL patterns rejected) for
  ``pump_label``, ``pump_type_label`` and ``site_label``; strict
  ``YYYY-MM-DD`` calendar date (``date`` object or strict string; no default
  invented) for ``service_due_date``; caller-supplied integer
  ``warning_window_days`` from 0 to ``MAX_WARNING_WINDOW_DAYS`` inclusive (no
  bool/float/string coercion); bounded actor (default ``system``; secret/
  PII-like actor text stored ``[REDACTED]``); injected clock or explicit aware
  ``at``; and optional validated explicit ``pump_id``. Extra keyword
  fields (price/cost/customer/contact/email/phone/licence/regulator/
  certification/safety/compliance/tracking/etc.) are rejected with fixed
  secret-free errors. Creates an immutable ``in_service`` record with generated
  ``pmp_<24hex>`` id (optional deterministic ``id_generator(prefix)`` or
  validated optional explicit id; per-tenant total cap enforced
  transactionally; duplicate explicit id conflict no mutation), revision 1 and
  one ``created`` event atomically. Failures write neither record nor event.
  Public keys: ``pump_id``, ``tenant_id``, ``pump_label``,
  ``pump_type_label``, ``site_label``, ``service_due_date``,
  ``warning_window_days``, ``status``, ``is_in_service``, ``is_in_maintenance``,
  ``is_retired``, ``evaluated_at``, ``evaluated_date``, ``days_until_due``,
  ``is_in_warning_window``, ``is_due``, ``is_overdue``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``maintenance_at``, ``retired_at``, ``revision``, ``record_source``,
  ``labels_only``, ``inspection_performed``,
  ``real_inspection_certification_claimed``, ``safety_compliance_claimed``,
  ``regulatory_advice``, ``live_pump_feed`` and ``external_calls``.
- Deterministic due evaluation at an explicit/injected aware instant (UTC
  calendar date ``evaluated_date``): ``days_until_due =
  (service_due_date - evaluated_date).days`` (negative when past due). An
  active record is ``in_service`` or ``maintenance``; ``retired`` is inactive.
  ``is_overdue = active and days_until_due < 0`` (strict: the due date itself
  is not overdue); ``is_in_warning_window = active and 0 <= days_until_due <=
  warning_window_days`` (inclusive both boundaries); ``is_due = active and
  days_until_due <= warning_window_days`` (warning window or overdue).
  Retired records always report all three flags False while retaining the
  deterministic integer ``days_until_due``. Flags use one resolved instant
  per query; reads accept explicit ``at`` and otherwise use the injected clock.
- Lifecycle: initial ``in_service``; legal transitions only ``in_service ->
  maintenance | retired`` and ``maintenance -> in_service | retired``;
  ``retired`` is terminal. ``update_status(tenant_id, pump_id, status, *,
  actor=None, at=None)`` plus convenience wrappers ``start_maintenance``,
  ``return_to_service`` and ``retire_pump`` validate target status/actor/
  time, increment revision, update updated/status-change/maintenance/retired
  metadata and append one ``status_changed`` event atomically (a return to
  service preserves the historical ``maintenance_at`` value; retirement sets
  ``retired_at`` permanently). Same-status or any other transition raises
  ``DewateringPumpStateError('Invalid dewatering pump status transition')``
  status 409 with no mutation; missing/foreign ids raise generic
  ``DewateringPumpNotFoundError('Dewatering pump not found')`` status 404.
  SQLite triggers reject DELETE and every UPDATE except legal status
  transitions preserving all identity/labels/due-date/window/created fields
  and incrementing revision by exactly one; event rows reject UPDATE/DELETE.
- Deterministic queries/history: ``get_pump(tenant_id, pump_id, *,
  at=None)`` returns public record or None foreign/missing.
  ``list_pumps(tenant_id, *, status=None, pump_type_label=None,
  site_label=None, due=None, overdue=None, limit=200, offset=0, at=None)``
  returns ``{'items','count','evaluated_at','evaluated_date'}`` ordered
  ``created_at DESC, pump_id ASC`` with validated optional status/label
  filters and boolean ``due``/``overdue`` filters, strict bounded pagination
  and all rows/flags evaluated at one resolved instant. ``due_pumps(tenant_id,
  *, include_overdue=True, limit=200, offset=0, at=None)`` returns active
  own-tenant records in the warning window plus (when ``include_overdue`` is
  True) overdue records, ordered ``service_due_date ASC, pump_id ASC``
  with the same envelope. ``rollups(tenant_id, *, at=None)`` (alias
  ``site_type_status_rollups``) returns deterministic counts:
  ``{'tenant_id','evaluated_at','evaluated_date','total','due','overdue',
  'in_warning_window','by_status': {'in_service','maintenance','retired'},
  'by_site': [{'site_label','total','in_service','maintenance','retired',
  'due','overdue'}, ...], 'by_type': [{'pump_type_label','total',
  'in_service','maintenance','retired','due','overdue'}, ...]}`` with rollup
  entries sorted deterministically by normalized label then exact label.
  ``list_events(tenant_id, *, pump_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only audit events with fixed keys ``event_id``,
  ``tenant_id``, ``pump_id``, ``action``, ``actor``, ``at``, ``detail``
  (structural created/transition summary only, no raw input echo).
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/statuses may exist independently across tenants; foreign/
  missing reads return None/empty/not-found generically. All validation/
  sensitive/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free status/code messages and never echo raw inputs/labels/ids/
  paths. No network, email, buyer/supplier/regulator contact, GPS/telematics,
  inspection/certification record, safety/compliance assessment, live feed,
  provider, deployment or external call occurs; synthetic data only.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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

PUMPS_TABLE = 'pilot_dewatering_pumps'
EVENTS_TABLE = 'pilot_dewatering_pump_events'
PUMP_ID_PREFIX = 'pmp_'
PUMP_ID_PATTERN = r'^pmp_[0-9a-f]{24}$'
STATUSES = ('in_service', 'maintenance', 'retired')
ACTIVE_STATUSES = ('in_service', 'maintenance')
LEGAL_TRANSITIONS = {
    'in_service': ('maintenance', 'retired'),
    'maintenance': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed', 'flow_rate_recorded')
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_PUMPS_PER_TENANT = 5000
HARD_MAX_PUMPS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_PUMP_ID_RE = re.compile(PUMP_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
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
CREATE TABLE IF NOT EXISTS pilot_dewatering_pumps (
    tenant_id TEXT NOT NULL,
    pump_id TEXT NOT NULL,
    pump_label TEXT NOT NULL,
    pump_key TEXT NOT NULL,
    pump_type_label TEXT NOT NULL,
    pump_type_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    service_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL
        CHECK(warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL
        CHECK(status IN ('in_service','maintenance','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    maintenance_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, pump_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_dewatering_pumps_tenant_created
    ON pilot_dewatering_pumps(tenant_id, created_at DESC, pump_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_dewatering_pumps_tenant_due
    ON pilot_dewatering_pumps(tenant_id, status, service_due_date,
                            pump_id);
CREATE INDEX IF NOT EXISTS idx_pilot_dewatering_pumps_tenant_site
    ON pilot_dewatering_pumps(tenant_id, site_key);
CREATE INDEX IF NOT EXISTS idx_pilot_dewatering_pumps_tenant_type
    ON pilot_dewatering_pumps(tenant_id, pump_type_key);
CREATE TABLE IF NOT EXISTS pilot_dewatering_pump_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    pump_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed','flow_rate_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_dewatering_pump_events_tenant
    ON pilot_dewatering_pump_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_dewatering_pumps_no_delete
    BEFORE DELETE ON pilot_dewatering_pumps
    BEGIN SELECT RAISE(ABORT, 'pilot dewatering pump records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dewatering_pumps_immutable
    BEFORE UPDATE ON pilot_dewatering_pumps
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.pump_id IS NOT OLD.pump_id
      OR NEW.pump_label IS NOT OLD.pump_label
      OR NEW.pump_key IS NOT OLD.pump_key
      OR NEW.pump_type_label IS NOT OLD.pump_type_label
      OR NEW.pump_type_key IS NOT OLD.pump_type_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.service_due_date IS NOT OLD.service_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.status IS OLD.status
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot dewatering pump immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dewatering_pumps_status_transition
    BEFORE UPDATE OF status ON pilot_dewatering_pumps
    WHEN NOT (
        (OLD.status = 'in_service' AND NEW.status IN ('maintenance','retired'))
        OR (OLD.status = 'maintenance' AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot dewatering pump invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dewatering_pump_events_no_update
    BEFORE UPDATE ON pilot_dewatering_pump_events
    BEGIN SELECT RAISE(ABORT, 'pilot dewatering pump events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dewatering_pump_events_no_delete
    BEFORE DELETE ON pilot_dewatering_pump_events
    BEGIN SELECT RAISE(ABORT, 'pilot dewatering pump events are append-only'); END;
"""


class DewateringPumpError(ValueError):
    """Fixed, secret-free dewatering pump registry error base."""

    status = 400
    code = 'dewatering_pump_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DewateringPumpValidationError(DewateringPumpError):
    status = 422
    code = 'dewatering_pump_validation_error'


class DewateringPumpSensitiveError(DewateringPumpValidationError):
    code = 'dewatering_pump_sensitive_error'


class DewateringPumpNotFoundError(DewateringPumpError):
    status = 404
    code = 'dewatering_pump_not_found'


class DewateringPumpConflictError(DewateringPumpError):
    status = 409
    code = 'dewatering_pump_conflict'


class DewateringPumpStateError(DewateringPumpError):
    status = 409
    code = 'dewatering_pump_state_error'


class DewateringPumpLimitError(DewateringPumpError):
    status = 409
    code = 'dewatering_pump_limit_reached'


class DewateringPumpStorageError(DewateringPumpError):
    status = 503
    code = 'dewatering_pump_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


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
        raise DewateringPumpValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise DewateringPumpSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise DewateringPumpValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise DewateringPumpValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise DewateringPumpValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise DewateringPumpValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise DewateringPumpSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise DewateringPumpValidationError(label + ' is invalid')
    return cleaned, key


def _clean_pump_id(value):
    if (not isinstance(value, str)
            or _PUMP_ID_RE.fullmatch(value) is None):
        raise DewateringPumpValidationError('pump_id is invalid')
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise DewateringPumpValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    if isinstance(value, date):
        parsed = value
    elif isinstance(value, str):
        if _DATE_RE.fullmatch(value) is None:
            raise DewateringPumpValidationError(
                label + ' must be a YYYY-MM-DD calendar date')
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError, OverflowError):
            raise DewateringPumpValidationError(
                label + ' must be a YYYY-MM-DD calendar date') from None
    else:
        raise DewateringPumpValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise DewateringPumpValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise DewateringPumpValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise DewateringPumpValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DewateringPumpValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise DewateringPumpValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DewateringPumpValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DewateringPumpValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise DewateringPumpValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DewateringPumpValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise DewateringPumpValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DewateringPumpValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DewateringPumpValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DewateringPumpValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DewateringPumpValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise DewateringPumpValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise DewateringPumpValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_bool_filter(value, label):
    if type(value) is not bool:
        raise DewateringPumpValidationError(label + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotDewateringPumpRegistry:
    """Private SQLite-backed tenant dewatering pump registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_pumps_per_tenant=(
                     DEFAULT_MAX_PUMPS_PER_TENANT)):
        if now is not None and not callable(now):
            raise DewateringPumpValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise DewateringPumpValidationError(
                'id_generator must be callable')
        if (type(max_pumps_per_tenant) is not int
                or not 1 <= max_pumps_per_tenant
                <= HARD_MAX_PUMPS_PER_TENANT):
            raise DewateringPumpValidationError(
                'max_pumps_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PUMPS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_pumps_per_tenant = max_pumps_per_tenant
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
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable') from None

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
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable')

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
            raise DewateringPumpValidationError(
                'Dewatering pump registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Dewatering pump registry clock is invalid')
        except DewateringPumpValidationError:
            raise DewateringPumpValidationError(
                'Dewatering pump registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PUMP_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PUMP_ID_PREFIX)
                except Exception:
                    raise DewateringPumpValidationError(
                        'Dewatering pump id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _PUMP_ID_RE.fullmatch(candidate) is None):
                    raise DewateringPumpValidationError(
                        'Dewatering pump id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_dewatering_pumps'
                ' WHERE tenant_id=? AND pump_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise DewateringPumpStorageError(
            'Could not allocate dewatering pump id')

    def _fetch_locked(self, tenant_id, pump_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_dewatering_pumps'
                ' WHERE tenant_id=? AND pump_id=?',
                (tenant_id, pump_id)).fetchone()
        except sqlite3.Error:
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        status = row['status']
        active = status in ACTIVE_STATUSES
        due_date = date.fromisoformat(row['service_due_date'])
        today = instant.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        return {
            'pump_id': row['pump_id'],
            'tenant_id': row['tenant_id'],
            'pump_label': row['pump_label'],
            'pump_type_label': row['pump_type_label'],
            'site_label': row['site_label'],
            'service_due_date': row['service_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_in_maintenance': status == 'maintenance',
            'is_retired': status == 'retired',
            'evaluated_at': _iso(instant),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due': due,
            'is_overdue': overdue,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'maintenance_at': row['maintenance_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'inspection_performed': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'live_pump_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'pump_id': row['pump_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, pump_id, action, actor,
                             at, detail):
        try:
            cursor = self._db.execute(
                'INSERT INTO pilot_dewatering_pump_events('
                'tenant_id, pump_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, pump_id, action, actor, at,
                 _canonical_json(detail)))
            return int(cursor.lastrowid)
        except (TypeError, ValueError, sqlite3.Error):
            raise DewateringPumpStorageError(
                'Dewatering pump registry storage unavailable') from None

    def create_pump(
            self, tenant_id, *, pump_label, pump_type_label, site_label,
            service_due_date, warning_window_days, actor=None, at=None,
            pump_id=None, **extra):
        """Create one caller-supplied synthetic dewatering pump record."""
        if extra:
            raise DewateringPumpValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_display, pump_key = _clean_label(pump_label, 'pump_label')
        type_display, type_key = _clean_label(
            pump_type_label, 'pump_type_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        due_date = _clean_date(service_due_date, 'service_due_date')
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        if pump_id is not None:
            pump_id = _clean_pump_id(pump_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_dewatering_pumps'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_pumps_per_tenant:
                    raise DewateringPumpLimitError(
                        'Dewatering pump record limit reached for this tenant')
                if pump_id is None:
                    eid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, pump_id) is not None:
                        raise DewateringPumpConflictError(
                            'Dewatering pump id already exists')
                    eid = pump_id
                self._db.execute(
                    'INSERT INTO pilot_dewatering_pumps('
                    'tenant_id, pump_id, pump_label, pump_key,'
                    ' pump_type_label, pump_type_key, site_label,'
                    ' site_key, service_due_date, warning_window_days,'
                    ' status, created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, maintenance_at, retired_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'in_service',?,?,?,?,?,NULL,"
                    'NULL,1)',
                    (tenant_id, eid, asset_display, pump_key, type_display,
                     type_key, site_display, site_key, due_date,
                     warning_window, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, eid, 'created', actor, stamp, {
                        'pump_label': asset_display,
                        'pump_type_label': type_display,
                        'site_label': site_display,
                        'service_due_date': due_date,
                        'warning_window_days': warning_window,
                        'status': 'in_service',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'inspection_performed': False,
                        'real_inspection_certification_claimed': False,
                        'safety_compliance_claimed': False,
                        'regulatory_advice': False,
                        'live_pump_feed': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, eid)
                self._db.commit()
            except DewateringPumpError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            if row is None:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable')
            return self._public(row, moment)

    def get_pump(self, tenant_id, pump_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        pump_id = _clean_pump_id(pump_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, pump_id)
            return None if row is None else self._public(row, moment)

    def update_status(self, tenant_id, pump_id, status, *,
                      actor=None, at=None):
        """Apply one legal status transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        pump_id = _clean_pump_id(pump_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, pump_id)
                if row is None:
                    raise DewateringPumpNotFoundError(
                        'Dewatering pump not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise DewateringPumpStateError(
                        'Invalid dewatering pump status transition')
                revision = int(row['revision']) + 1
                maintenance_at = (
                    stamp if new_status == 'maintenance'
                    else row['maintenance_at'])
                retired_at = (
                    stamp if new_status == 'retired'
                    else row['retired_at'])
                self._db.execute(
                    'UPDATE pilot_dewatering_pumps SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' maintenance_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND pump_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp,
                     maintenance_at, retired_at, tenant_id, pump_id,
                     old_status))
                self._append_event_locked(
                    tenant_id, pump_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, pump_id)
                self._db.commit()
            except DewateringPumpError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            if row is None:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable')
            return self._public(row, moment)

    def start_maintenance(self, tenant_id, pump_id, *, actor=None,
                             at=None):
        return self.update_status(
            tenant_id, pump_id, 'maintenance', actor=actor, at=at)

    def return_to_service(self, tenant_id, pump_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, pump_id, 'in_service', actor=actor, at=at)

    def retire_pump(self, tenant_id, pump_id, *, actor=None,
                         at=None):
        return self.update_status(
            tenant_id, pump_id, 'retired', actor=actor, at=at)

    def list_pumps(
            self, tenant_id, *, status=None, pump_type_label=None,
            site_label=None, due=None, overdue=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant dewatering pump deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        type_key = None
        if pump_type_label is not None:
            _display, type_key = _clean_label(
                pump_type_label, 'pump_type_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if type_key is not None:
            clauses.append('pump_type_key=?')
            params.append(type_key)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        query = (
            'SELECT * FROM pilot_dewatering_pumps WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, pump_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items if item['is_due'] is due]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def due_pumps(self, tenant_id, *, include_overdue=True,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return active own-tenant records due within warning or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(include_overdue,
                                             'include_overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_dewatering_pumps'
                    ' WHERE tenant_id=? AND status IN (?,?)',
                    (tenant_id, 'in_service', 'maintenance')).fetchall()
            except sqlite3.Error:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            items = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])]
            items.sort(key=lambda item: (
                date.fromisoformat(item['service_due_date']),
                item['pump_id']))
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic own-tenant site/type/status due rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_dewatering_pumps WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]

        def empty_bucket(label_key, label_value):
            return {
                label_key: label_value,
                'total': 0,
                'in_service': 0,
                'maintenance': 0,
                'retired': 0,
                'due': 0,
                'overdue': 0,
            }

        by_status = {name: 0 for name in STATUSES}
        site_buckets = {}
        type_buckets = {}
        total_due = 0
        total_overdue = 0
        total_warning = 0
        for item in items:
            by_status[item['status']] += 1
            if item['is_due']:
                total_due += 1
            if item['is_overdue']:
                total_overdue += 1
            if item['is_in_warning_window']:
                total_warning += 1
            for buckets, label_key, label_value in (
                    (site_buckets, 'site_label', item['site_label']),
                    (type_buckets, 'pump_type_label',
                     item['pump_type_label'])):
                bucket = buckets.get(label_value)
                if bucket is None:
                    bucket = empty_bucket(label_key, label_value)
                    buckets[label_value] = bucket
                bucket['total'] += 1
                bucket[item['status']] += 1
                if item['is_due']:
                    bucket['due'] += 1
                if item['is_overdue']:
                    bucket['overdue'] += 1

        def ordered(buckets, label_name):
            result = []
            for bucket in sorted(
                    buckets.values(),
                    key=lambda item: (item[label_name].casefold(),
                                      item[label_name])):
                result.append({
                    label_name: bucket[label_name],
                    'total': bucket['total'],
                    'in_service': bucket['in_service'],
                    'maintenance': bucket['maintenance'],
                    'retired': bucket['retired'],
                    'due': bucket['due'],
                    'overdue': bucket['overdue'],
                })
            return result

        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'evaluated_date': moment.date().isoformat(),
            'total': len(items),
            'due': total_due,
            'overdue': total_overdue,
            'in_warning_window': total_warning,
            'by_status': by_status,
            'by_site': ordered(site_buckets, 'site_label'),
            'by_type': ordered(type_buckets, 'pump_type_label'),
        }

    site_type_status_rollups = rollups

    def record_flow_rate(self, tenant_id, pump_id, *, flow_rate_label,
                         actor=None, at=None):
        """Append one caller-supplied flow-rate label history event."""
        tenant_id = _clean_tenant_id(tenant_id)
        pump_id = _clean_pump_id(pump_id)
        flow_display, _flow_key = _clean_label(
            flow_rate_label, 'flow_rate_label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_at(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, pump_id)
                if row is None:
                    self._rollback_quietly()
                    raise DewateringPumpNotFoundError(
                        'Dewatering pump not found')
                event_id = self._append_event_locked(
                    tenant_id, pump_id, 'flow_rate_recorded', actor, at_iso, {
                        'pump_label': row['pump_label'],
                        'site_label': row['site_label'],
                        'flow_rate_label': flow_display,
                    })
                try:
                    event_row = self._db.execute(
                        f'SELECT * FROM {EVENTS_TABLE} WHERE event_id=?',
                        (event_id,)).fetchone()
                except sqlite3.Error:
                    raise DewateringPumpStorageError(
                        'Dewatering pump registry storage unavailable') from None
                self._db.commit()
            except DewateringPumpError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            if event_row is None:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable')
            return self._event_record(event_row)

    log_flow_rate = record_flow_rate

    def list_flow_rate_history(self, tenant_id, pump_id=None, *,
                               limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant caller-supplied flow-rate labels."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?', "action='flow_rate_recorded'"]
        params = [tenant_id]
        if pump_id is not None:
            clauses.append('pump_id=?')
            params.append(_clean_pump_id(pump_id))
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
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    flow_rate_history = list_flow_rate_history

    def list_events(self, tenant_id, *, pump_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only pump history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if pump_id is not None:
            clauses.append('pump_id=?')
            params.append(_clean_pump_id(pump_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_dewatering_pump_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise DewateringPumpStorageError(
                    'Dewatering pump registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotDewateringPumpStore = PilotDewateringPumpRegistry
DewateringPumpRegistry = PilotDewateringPumpRegistry
DewateringPumpStore = PilotDewateringPumpRegistry

__all__ = [
    'PUMPS_TABLE',
    'EVENTS_TABLE',
    'PUMP_ID_PREFIX',
    'PUMP_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_PUMPS_PER_TENANT',
    'HARD_MAX_PUMPS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'DewateringPumpError',
    'DewateringPumpValidationError',
    'DewateringPumpSensitiveError',
    'DewateringPumpNotFoundError',
    'DewateringPumpConflictError',
    'DewateringPumpStateError',
    'DewateringPumpLimitError',
    'DewateringPumpStorageError',
    'PilotDewateringPumpRegistry',
    'PilotDewateringPumpStore',
    'DewateringPumpRegistry',
    'DewateringPumpStore',
]

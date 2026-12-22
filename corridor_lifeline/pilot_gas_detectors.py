"""Tenant-scoped pilot gas detector registry backend (A414, stdlib only).

Audit of related existing pilot modules before adding this module (2026-12-22):
- ``pilot_rigging.py`` (A411), ``pilot_lifting_equipment.py`` (A405),
  ``pilot_cranes.py`` (A410), ``pilot_fire_equipment.py`` (A399),
  ``pilot_confined_spaces.py`` (A408), ``pilot_scaffolding.py`` (A406) and
  ``pilot_energy_isolation.py`` (A413) store distinct asset/equipment,
  isolation and inspection-due records; none is a gas detector registry with
  detector/detector-type/site labels, calibration-due date label, warning
  window flags, in_service/quarantined/retired lifecycle and site/type/status
  rollups.
- ``pilot_dust_monitoring.py``, ``pilot_noise_monitoring.py``,
  ``pilot_vibration_monitoring.py`` and ``pilot_water_usage.py`` store
  monitoring/usage observation rows, not detector asset records.
  ``pilot_cold_chain_logs.py`` stores cold-chain log entries.
  ``pilot_inspections.py`` (A367) stores generic asset inspections/dates/
  results. ``pilot_maintenance_jobs.py`` (A318) / ``pilot_maintenance_windows``
  schedule jobs/windows; ``pilot_equipment_hire.py`` (A394),
  ``pilot_toolbox_talks.py`` (A398), ``pilot_waste_manifests.py`` (A395),
  ``pilot_excavations.py`` (A407), ``pilot_hot_work_permits.py`` (A409),
  ``pilot_maintenance_jobs.py``, ``pilot_site_registry.py``,
  ``pilot_vehicle_registry.py``, ``pilot_tank_registry.py``,
  ``pilot_permits.py`` and ``pilot_incidents.py`` cover other domains. No
  existing gas detector registry capability or `pilot_gas_detectors.py` /
  `tests/test_pilot_gas_detectors.py` path existed.

Honesty boundary (labels and caller-supplied values only): records are
synthetic caller-supplied operational labels and a caller-supplied YYYY-MM-DD
calibration-due date label only. This module does not calibrate, inspect,
certify, monitor gas, connect to sensors/telemetry, validate detector
suitability, provide safety/regulatory/legal advice or claim compliance and
makes no external call. Every public record carries
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``calibration_performed=False``, ``gas_reading_performed=False``,
``monitoring_feed_connected=False``,
``real_calibration_certification_claimed=False``,
``safety_compliance_claimed=False``, ``regulatory_advice=False`` and
``external_calls=0``. No customer, contact, email, phone, address, licence,
price, cost, currency, certificate, serial, free-text note or secret fields
exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``DETECTOR_ID_PREFIX='gdt_'``,
  ``DETECTOR_ID_PATTERN=r'^gdt_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','quarantined','retired')``,
  ``ACTIVE_STATUSES=('in_service','quarantined')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``MAX_WARNING_WINDOW_DAYS=3650``, default/hard tenant caps 5000/20000,
  label/list bounds and ``REDACTED='[REDACTED]'``.
- ``PilotGasDetectorRegistry(path, *, now=None, id_generator=None,
  max_detectors_per_tenant=5000)`` (aliases ``PilotGasDetectorStore``,
  ``GasDetectorRegistry``, ``GasDetectorStore``) stores own-tenant records in
  private SQLite tables ``pilot_gas_detectors`` + ``pilot_gas_detector_events``
  via ``prepare_private_sqlite`` (0600 file/0700 directory; ``:memory:``;
  context manager; idempotent close; invalid paths rejected before touching
  parents; closed stores refuse work). Existing private ``pilot.sqlite3`` may
  be passed for future coordinated wiring so backup snapshots include both
  tables without another DB file.
- ``create_detector(tenant_id, *, detector_label, site_label,
  detector_type_label, calibration_due_date, warning_window_days, actor=None,
  at=None, detector_id=None)`` validates bounded UTF-8/control-free secret/PII-
  pattern-free labels (trimmed display max 160; NFKC/whitespace/casefold keys),
  strict YYYY-MM-DD calendar date (``date`` or strict string, no default),
  integer ``warning_window_days`` 0..3650, bounded actor (default ``system``;
  secret/PII-like text stored ``[REDACTED]``), injected clock/explicit aware
  ``at`` and optional explicit validated id. Extra keyword fields
  (price/cost/currency/customer/contact/email/phone/licence/regulator/
  calibration_certificate/gas_reading/sensor/safety/compliance/regulatory/
  tracking/notes/etc.) are rejected with fixed secret-free errors. Creates an
  immutable ``in_service`` record (generated ``gdt_<24hex>`` id or explicit id;
  transactional per-tenant cap; duplicate explicit id conflict no mutation)
  revision 1 + one ``created`` event atomically; failures write neither record
  nor event.
- Public keys: ``detector_id``, ``tenant_id``, ``detector_label``,
  ``site_label``, ``detector_type_label``, ``calibration_due_date``,
  ``warning_window_days``, ``status``, ``is_in_service``, ``is_quarantined``,
  ``is_retired``, ``evaluated_at``, ``evaluated_date``, ``days_until_due``,
  ``is_in_warning_window``, ``is_due``, ``is_overdue``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``quarantined_at``, ``retired_at``, ``revision``, ``record_source``,
  ``labels_only``, ``calibration_performed``, ``gas_reading_performed``,
  ``monitoring_feed_connected``,
  ``real_calibration_certification_claimed``, ``safety_compliance_claimed``,
  ``regulatory_advice`` and ``external_calls``.
- Deterministic due evaluation at one resolved instant (UTC
  ``evaluated_date``): ``days_until_due =
  (calibration_due_date - evaluated_date).days``; active statuses are
  ``in_service``/``quarantined``. ``is_overdue = active and days_until_due < 0``
  (due date itself not overdue); ``is_in_warning_window = active and 0 <=
  days_until_due <= warning_window_days`` (inclusive); ``is_due = active and
  days_until_due <= warning_window_days``. Retired records always report
  false flags while retaining integer days_until_due.
- Lifecycle: initial ``in_service``; legal transitions only ``in_service ->
  quarantined|retired`` and ``quarantined -> in_service|retired``; retired is
  terminal. ``update_status(tenant_id, detector_id, status, *, actor=None,
  at=None)`` plus wrappers ``quarantine_detector``, ``return_to_service`` and
  ``retire_detector`` bump revision, update timestamps/metadata and append one
  ``status_changed`` event atomically; same/illegal transitions raise
  ``GasDetectorStateError('Invalid gas detector status transition')`` 409 with
  no mutation; missing/foreign ids raise generic
  ``GasDetectorNotFoundError('Gas detector not found')`` 404. SQLite triggers
  reject DELETE and every UPDATE except legal status transitions preserving
  identity/labels/due date/window/created fields and revision increment;
  event rows reject UPDATE/DELETE.
- Queries/history: ``get_detector(tenant_id, detector_id, *, at=None)`` returns
  public record or None; ``list_detectors(tenant_id, *, status=None,
  detector_type_label=None, site_label=None, due=None, overdue=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','evaluated_at',
  'evaluated_date'}`` ordered ``created_at DESC, detector_id ASC`` with
  validated filters/pagination; ``due_detectors(tenant_id, *,
  include_overdue=True, limit=200, offset=0, at=None)`` returns active warning
  window plus optionally overdue, ordered ``calibration_due_date ASC,
  detector_id ASC``; ``rollups(tenant_id, *, at=None)`` (alias
  ``site_type_status_rollups``) returns deterministic ``tenant_id``,
  ``evaluated_at``, ``evaluated_date``, ``total``, ``due``, ``overdue``,
  ``in_warning_window``, ``by_status`` (in_service/quarantined/retired),
  sorted ``by_site`` and ``by_type`` bucket counts (total/in_service/
  quarantined/retired/due/overdue); ``list_events(tenant_id, *,
  detector_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant append-only
  events with fixed keys event_id/tenant_id/detector_id/action/actor/at/detail.
- Strict tenant isolation, fixed secret-free errors, stdlib-only imports and
  no network/email/provider/telemetry/GPS/external call. Synthetic data only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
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

DETECTORS_TABLE = 'pilot_gas_detectors'
EVENTS_TABLE = 'pilot_gas_detector_events'
DETECTOR_ID_PREFIX = 'gdt_'
DETECTOR_ID_PATTERN = r'^gdt_[0-9a-f]{24}$'
STATUSES = ('in_service', 'quarantined', 'retired')
ACTIVE_STATUSES = ('in_service', 'quarantined')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_DETECTORS_PER_TENANT = 5000
HARD_MAX_DETECTORS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_DETECTOR_ID_RE = re.compile(DETECTOR_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_gas_detectors (
    tenant_id TEXT NOT NULL,
    detector_id TEXT NOT NULL,
    detector_label TEXT NOT NULL,
    detector_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    detector_type_label TEXT NOT NULL,
    detector_type_key TEXT NOT NULL,
    calibration_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL
        CHECK(warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL
        CHECK(status IN ('in_service','quarantined','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    quarantined_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, detector_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_detectors_tenant_created
    ON pilot_gas_detectors(tenant_id, created_at DESC, detector_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_detectors_tenant_due
    ON pilot_gas_detectors(tenant_id, status, calibration_due_date, detector_id);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_detectors_tenant_site
    ON pilot_gas_detectors(tenant_id, site_key);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_detectors_tenant_type
    ON pilot_gas_detectors(tenant_id, detector_type_key);
CREATE TABLE IF NOT EXISTS pilot_gas_detector_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    detector_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_detector_events_tenant
    ON pilot_gas_detector_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_detectors_no_delete
    BEFORE DELETE ON pilot_gas_detectors
    BEGIN SELECT RAISE(ABORT, 'pilot gas detector records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_detectors_immutable
    BEFORE UPDATE ON pilot_gas_detectors
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.detector_id IS NOT OLD.detector_id
      OR NEW.detector_label IS NOT OLD.detector_label
      OR NEW.detector_key IS NOT OLD.detector_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.detector_type_label IS NOT OLD.detector_type_label
      OR NEW.detector_type_key IS NOT OLD.detector_type_key
      OR NEW.calibration_due_date IS NOT OLD.calibration_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.status IS OLD.status
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot gas detector immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_detectors_status_transition
    BEFORE UPDATE OF status ON pilot_gas_detectors
    WHEN NOT (
        (OLD.status = 'in_service' AND NEW.status IN ('quarantined','retired'))
        OR (OLD.status = 'quarantined' AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot gas detector invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_detector_events_no_update
    BEFORE UPDATE ON pilot_gas_detector_events
    BEGIN SELECT RAISE(ABORT, 'pilot gas detector events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_detector_events_no_delete
    BEFORE DELETE ON pilot_gas_detector_events
    BEGIN SELECT RAISE(ABORT, 'pilot gas detector events are append-only'); END;
"""


class GasDetectorError(ValueError):
    """Fixed, secret-free gas detector registry error base."""

    status = 400
    code = 'gas_detector_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class GasDetectorValidationError(GasDetectorError):
    status = 422
    code = 'gas_detector_validation_error'


class GasDetectorSensitiveError(GasDetectorValidationError):
    code = 'gas_detector_sensitive_error'


class GasDetectorNotFoundError(GasDetectorError):
    status = 404
    code = 'gas_detector_not_found'


class GasDetectorConflictError(GasDetectorError):
    status = 409
    code = 'gas_detector_conflict'


class GasDetectorStateError(GasDetectorError):
    status = 409
    code = 'gas_detector_state_error'


class GasDetectorLimitError(GasDetectorError):
    status = 409
    code = 'gas_detector_limit_reached'


class GasDetectorStorageError(GasDetectorError):
    status = 503
    code = 'gas_detector_storage_unavailable'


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
        raise GasDetectorValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise GasDetectorSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise GasDetectorValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise GasDetectorValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise GasDetectorValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise GasDetectorValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise GasDetectorSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise GasDetectorValidationError(label + ' is invalid')
    return cleaned, key


def _clean_detector_id(value):
    if (not isinstance(value, str)
            or _DETECTOR_ID_RE.fullmatch(value) is None):
        raise GasDetectorValidationError('detector_id is invalid')
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise GasDetectorValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    if isinstance(value, date):
        parsed = value
    elif isinstance(value, str):
        if _DATE_RE.fullmatch(value) is None:
            raise GasDetectorValidationError(
                label + ' must be a YYYY-MM-DD calendar date')
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError, OverflowError):
            raise GasDetectorValidationError(
                label + ' must be a YYYY-MM-DD calendar date') from None
    else:
        raise GasDetectorValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise GasDetectorValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise GasDetectorValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise GasDetectorValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise GasDetectorValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise GasDetectorValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise GasDetectorValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise GasDetectorValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise GasDetectorValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise GasDetectorValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise GasDetectorValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GasDetectorValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise GasDetectorValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise GasDetectorValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise GasDetectorValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise GasDetectorValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise GasDetectorValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_bool_filter(value, label):
    if type(value) is not bool:
        raise GasDetectorValidationError(label + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotGasDetectorRegistry:
    """Private SQLite-backed tenant gas detector registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_detectors_per_tenant=(
                     DEFAULT_MAX_DETECTORS_PER_TENANT)):
        if now is not None and not callable(now):
            raise GasDetectorValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise GasDetectorValidationError(
                'id_generator must be callable')
        if (type(max_detectors_per_tenant) is not int
                or not 1 <= max_detectors_per_tenant
                <= HARD_MAX_DETECTORS_PER_TENANT):
            raise GasDetectorValidationError(
                'max_detectors_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_DETECTORS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_detectors_per_tenant = max_detectors_per_tenant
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
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable') from None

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
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable')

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
            raise GasDetectorValidationError(
                'Gas detector registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Gas detector registry clock is invalid')
        except GasDetectorValidationError:
            raise GasDetectorValidationError(
                'Gas detector registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = DETECTOR_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(DETECTOR_ID_PREFIX)
                except Exception:
                    raise GasDetectorValidationError(
                        'Gas detector id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _DETECTOR_ID_RE.fullmatch(candidate) is None):
                    raise GasDetectorValidationError(
                        'Gas detector id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_gas_detectors'
                ' WHERE tenant_id=? AND detector_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise GasDetectorStorageError(
            'Could not allocate gas detector id')

    def _fetch_locked(self, tenant_id, detector_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_gas_detectors'
                ' WHERE tenant_id=? AND detector_id=?',
                (tenant_id, detector_id)).fetchone()
        except sqlite3.Error:
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        status = row['status']
        active = status in ACTIVE_STATUSES
        due_date = date.fromisoformat(row['calibration_due_date'])
        today = instant.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        return {
            'detector_id': row['detector_id'],
            'tenant_id': row['tenant_id'],
            'detector_label': row['detector_label'],
            'site_label': row['site_label'],
            'detector_type_label': row['detector_type_label'],
            'calibration_due_date': row['calibration_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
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
            'quarantined_at': row['quarantined_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'calibration_performed': False,
            'gas_reading_performed': False,
            'monitoring_feed_connected': False,
            'real_calibration_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'detector_id': row['detector_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, detector_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_gas_detector_events('
                'tenant_id, detector_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, detector_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise GasDetectorStorageError(
                'Gas detector registry storage unavailable') from None

    def create_detector(
            self, tenant_id, *, detector_label, site_label,
            detector_type_label, calibration_due_date, warning_window_days,
            actor=None, at=None, detector_id=None, **extra):
        """Create one caller-supplied synthetic gas detector record."""
        if extra:
            raise GasDetectorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        detector_display, detector_key = _clean_label(
            detector_label, 'detector_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        type_display, type_key = _clean_label(
            detector_type_label, 'detector_type_label')
        due_date = _clean_date(calibration_due_date, 'calibration_due_date')
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        if detector_id is not None:
            detector_id = _clean_detector_id(detector_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_gas_detectors'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_detectors_per_tenant:
                    raise GasDetectorLimitError(
                        'Gas detector record limit reached for this tenant')
                if detector_id is None:
                    did = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, detector_id) is not None:
                        raise GasDetectorConflictError(
                            'Gas detector id already exists')
                    did = detector_id
                self._db.execute(
                    'INSERT INTO pilot_gas_detectors('
                    'tenant_id, detector_id, detector_label, detector_key,'
                    ' site_label, site_key, detector_type_label,'
                    ' detector_type_key, calibration_due_date,'
                    ' warning_window_days, status, created_at, created_by,'
                    ' updated_at, updated_by, status_changed_at,'
                    ' quarantined_at, retired_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'in_service',?,?,?,?,?,"
                    'NULL,NULL,1)',
                    (tenant_id, did, detector_display, detector_key,
                     site_display, site_key, type_display, type_key, due_date,
                     warning_window, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, did, 'created', actor, stamp, {
                        'detector_label': detector_display,
                        'site_label': site_display,
                        'detector_type_label': type_display,
                        'calibration_due_date': due_date,
                        'warning_window_days': warning_window,
                        'status': 'in_service',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'calibration_performed': False,
                        'gas_reading_performed': False,
                        'monitoring_feed_connected': False,
                        'real_calibration_certification_claimed': False,
                        'safety_compliance_claimed': False,
                        'regulatory_advice': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, did)
                self._db.commit()
            except GasDetectorError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
            if row is None:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable')
            return self._public(row, moment)

    def get_detector(self, tenant_id, detector_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        detector_id = _clean_detector_id(detector_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, detector_id)
            return None if row is None else self._public(row, moment)

    def update_status(self, tenant_id, detector_id, status, *, actor=None,
                      at=None):
        """Apply one legal status transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        detector_id = _clean_detector_id(detector_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, detector_id)
                if row is None:
                    raise GasDetectorNotFoundError(
                        'Gas detector not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise GasDetectorStateError(
                        'Invalid gas detector status transition')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    stamp if new_status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    stamp if new_status == 'retired'
                    else row['retired_at'])
                self._db.execute(
                    'UPDATE pilot_gas_detectors SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND detector_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp,
                     quarantined_at, retired_at, tenant_id, detector_id,
                     old_status))
                self._append_event_locked(
                    tenant_id, detector_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, detector_id)
                self._db.commit()
            except GasDetectorError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
            if row is None:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable')
            return self._public(row, moment)

    def quarantine_detector(self, tenant_id, detector_id, *, actor=None,
                            at=None):
        return self.update_status(
            tenant_id, detector_id, 'quarantined', actor=actor, at=at)

    def return_to_service(self, tenant_id, detector_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, detector_id, 'in_service', actor=actor, at=at)

    def retire_detector(self, tenant_id, detector_id, *, actor=None,
                        at=None):
        return self.update_status(
            tenant_id, detector_id, 'retired', actor=actor, at=at)

    def list_detectors(
            self, tenant_id, *, status=None, detector_type_label=None,
            site_label=None, due=None, overdue=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant gas detectors deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        type_key = None
        if detector_type_label is not None:
            _display, type_key = _clean_label(
                detector_type_label, 'detector_type_label')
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
            clauses.append('detector_type_key=?')
            params.append(type_key)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        query = (
            'SELECT * FROM pilot_gas_detectors WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, detector_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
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

    def due_detectors(self, tenant_id, *, include_overdue=True,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return active own-tenant detectors due within warning or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(include_overdue,
                                             'include_overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_gas_detectors'
                    ' WHERE tenant_id=? AND status IN (?,?)',
                    (tenant_id, 'in_service', 'quarantined')).fetchall()
            except sqlite3.Error:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            items = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])]
            items.sort(key=lambda item: (
                date.fromisoformat(item['calibration_due_date']),
                item['detector_id']))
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
                    'SELECT * FROM pilot_gas_detectors WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]

        by_status = {name: 0 for name in STATUSES}
        site_buckets = {}
        type_buckets = {}
        total_due = 0
        total_overdue = 0
        total_warning = 0
        for item in items:
            status = item['status']
            by_status[status] += 1
            if item['is_due']:
                total_due += 1
            if item['is_overdue']:
                total_overdue += 1
            if item['is_in_warning_window']:
                total_warning += 1
            for buckets, label_name, label in (
                    (site_buckets, 'site_label', item['site_label']),
                    (type_buckets, 'detector_type_label',
                     item['detector_type_label'])):
                bucket = buckets.get(label)
                if bucket is None:
                    bucket = {
                        label_name: label,
                        'total': 0,
                        'in_service': 0,
                        'quarantined': 0,
                        'retired': 0,
                        'due': 0,
                        'overdue': 0,
                    }
                    buckets[label] = bucket
                bucket['total'] += 1
                bucket[status] += 1
                if item['is_due']:
                    bucket['due'] += 1
                if item['is_overdue']:
                    bucket['overdue'] += 1

        def ordered(buckets, label_name):
            return [
                dict(bucket) for bucket in sorted(
                    buckets.values(),
                    key=lambda item: (item[label_name].casefold(),
                                      item[label_name]))
            ]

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
            'by_type': ordered(type_buckets, 'detector_type_label'),
        }

    site_type_status_rollups = rollups

    def list_events(self, tenant_id, *, detector_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only detector history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if detector_id is not None:
            clauses.append('detector_id=?')
            params.append(_clean_detector_id(detector_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_gas_detector_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise GasDetectorStorageError(
                    'Gas detector registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotGasDetectorStore = PilotGasDetectorRegistry
GasDetectorRegistry = PilotGasDetectorRegistry
GasDetectorStore = PilotGasDetectorRegistry

__all__ = [
    'DETECTORS_TABLE',
    'EVENTS_TABLE',
    'DETECTOR_ID_PREFIX',
    'DETECTOR_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_DETECTORS_PER_TENANT',
    'HARD_MAX_DETECTORS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'GasDetectorError',
    'GasDetectorValidationError',
    'GasDetectorSensitiveError',
    'GasDetectorNotFoundError',
    'GasDetectorConflictError',
    'GasDetectorStateError',
    'GasDetectorLimitError',
    'GasDetectorStorageError',
    'PilotGasDetectorRegistry',
    'PilotGasDetectorStore',
    'GasDetectorRegistry',
    'GasDetectorStore',
]

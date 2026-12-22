"""Tenant-scoped pilot fuel bowser registry backend (A435, stdlib only).

Audit of related pilot fuel/asset modules before adding this module
(2026-12-22):
- ``pilot_fuel_batches.py`` (A364) stores fuel batch/lot labels, grade
  allowlist, received date/litres, quality lifecycle and per-batch remaining
  litre drawdown; it has no fuel bowser records, bowser/site/capacity labels,
  inspection-due date, warning window, bowser lifecycle or level-label
  history. Not duplicated here.
- ``pilot_tank_registry.py`` (A365) stores fixed storage tanks with site/tank
  labels, numeric capacity/current/ullage litres, active/maintenance/
  decommissioned lifecycle and low-level numeric queries; it has no mobile
  fuel bowser registry, capacity labels only, inspection-due windows or
  caller-supplied level-label history. Not duplicated here.
- ``pilot_fuel_thresholds.py`` (A345) stores hours-to-reserve rule policies
  and alert evaluation, ``pilot_fuel_forecast.py`` (A353) forecasts daily
  consumption, ``pilot_fuel_prices.py`` (A372) stores effective price
  intervals and ``pilot_fuel_cards.py`` (A370) stores fuel card cap/usage
  postings; ``pilot_stocktake.py`` (A361) reconciles recorded/physical litres.
  None is a fuel bowser asset registry with inspection-due flags and
  caller-supplied level labels.
- ``pilot_gas_cylinders.py`` (A427), ``pilot_pressure_vessels.py`` (A412),
  ``pilot_spill_kits.py`` (A418), ``pilot_lifting_equipment.py`` (A405),
  ``pilot_fire_equipment.py`` (A399), ``pilot_ground_equipment`` adjacent
  modules, ``pilot_vehicle_registry.py`` (A358) and ``pilot_inspections.py``
  (A367) cover other equipment/inspection assets. Repo-wide grep found no
  fuel-bowser registry or ``corridor_lifeline/pilot_fuel_bowsers.py`` /
  ``tests/test_pilot_fuel_bowsers.py``; both paths were free on origin. No
  existing capability was duplicated or edited.

Honesty boundary (caller-supplied labels/values/dates only; no real
inspection, fuel measurement, live telemetry, certification, safety or
regulatory compliance claim):
- Every record is synthetic caller-supplied metadata only. ``bowser_label``,
  ``site_label``, ``capacity_label`` and every ``level_label`` in the
  append-only level history are opaque bounded display/filter labels, not
  verified vehicles, tanks, capacities, litres, gauges, sensors or telemetry
  readings. ``inspection_due_date`` is a caller-supplied local calendar date
  used only for deterministic due/overdue flags and queries. This module never
  connects to a bowser, fuel meter, level sensor, GPS/telematics/SCADA feed,
  provider or authority, performs no fuel measurement and makes no external
  call.
- Every public bowser record and level-label entry carries explicit honesty
  flags: ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``inspection_performed=False``,
  ``fuel_measurement_performed=False``, ``live_telemetry_connected=False``,
  ``level_labels_only=True``, ``certification_claimed=False``,
  ``safety_compliance_claimed=False``, ``regulatory_compliance_claimed=False``,
  fixed ``caller_supplied_notice`` and ``external_calls=0``. No customer,
  contact, email, phone, address, licence, price, cost, currency, serial,
  free-text note, secret, sensor/telemetry payload, numeric fuel quantity or
  live meter column exists. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``BOWSERS_TABLE='pilot_fuel_bowsers'``,
  ``EVENTS_TABLE='pilot_fuel_bowser_events'``,
  ``BOWSER_ID_PREFIX='fbw_'``,
  ``BOWSER_ID_PATTERN=r'^fbw_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','maintenance','retired')``,
  ``ACTIVE_STATUSES=('in_service','maintenance')``,
  ``LEGAL_TRANSITIONS={'in_service':('maintenance','retired'),
  'maintenance':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed','level_recorded')``,
  ``GROUP_BYS=('site','status','capacity')``,
  ``DUE_STATES=('inactive','not_due','due_soon','due_today','overdue')``,
  ``DEFAULT_WARNING_WINDOW_DAYS=30``,
  ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_BOWSERS_PER_TENANT=2000`` /
  ``HARD_MAX_BOWSERS_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotFuelBowserRegistry(path, *, now=None, id_generator=None,
  max_bowsers_per_tenant=2000)`` (aliases ``FuelBowserRegistry``,
  ``PilotFuelBowserStore``, ``FuelBowserStore``) persists private SQLite
  tables ``pilot_fuel_bowsers`` and append-only ``pilot_fuel_bowser_events``
  via ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager/idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or existing private ``pilot.sqlite3`` path for
  future coordinated wiring so backup/restore snapshots include both tables
  without another DB file. Bowser ids default ``fbw_<24 lowercase hex>`` or
  optional deterministic ``id_generator(prefix)`` with 8-attempt collision
  retry; optional explicit ``bowser_id`` must match the same pattern.
  Identity is scoped by ``(tenant_id, bowser_id)``; same ids/labels may exist
  independently across tenants. Schema has no customer/contact/email/phone/
  address/person/licence/price/cost/currency/serial/notes/telemetry/gauge/
  sensor/live-feed/secret columns.
- ``create_bowser(tenant_id, *, bowser_label, site_label, capacity_label,
  inspection_due_date, warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
  actor=None, at=None, bowser_id=None, **extra)`` rejects unsupported extra
  fields fixed ``'Unsupported fields are not accepted'``; validates clean
  bounded tenant; bounded UTF-8/control-free secret/PII-free opaque labels
  ``bowser_label``/``site_label``/``capacity_label`` (<=160 chars; NFKC/
  whitespace/casefold filter keys; capacity is a label only, never a numeric
  quantity); strict calendar date ``inspection_due_date`` (date object or
  strict ``YYYY-MM-DD`` string; datetime rejected); integer
  ``warning_window_days`` 0..3650 (no bool/float/string; default 30); bounded
  actor (default ``system``; secret/PII-like text stored ``[REDACTED]``);
  injected clock or explicit aware UTC ``at``. Creates an immutable
  ``in_service`` revision-1 record with UTC created/updated/status-changed
  metadata, duplicate own-tenant explicit-id conflict ``'Fuel bowser already
  exists'``, transactional per-tenant cap and one ``created`` event atomically;
  failures write neither record nor event.
- Deterministic due evaluation on every read/mutation at one resolved aware
  UTC instant/calendar date (``evaluated_at``/``evaluated_date``):
  ``days_until_due = (inspection_due_date - evaluated_date).days``; active
  statuses are ``in_service``/``maintenance`` (``retired`` is inactive and
  reports ``is_active=False`` with all due/overdue flags False while retaining
  the integer ``days_until_due``):
    * ``is_overdue = is_active and days_until_due < 0`` (strictly past due;
      due date itself is not overdue);
    * ``is_due_today = is_active and days_until_due == 0``;
    * ``is_in_warning_window = is_active and 0 <= days_until_due <=
      warning_window_days`` (inclusive both boundaries);
    * ``is_due = is_active and days_until_due <= warning_window_days``
      (warning-window or overdue active records);
    * ``due_state`` in ``('inactive','not_due','due_soon','due_today',
      'overdue')`` with precedence inactive, overdue, due_today, due_soon,
      not_due.
- Lifecycle: initial ``in_service``; legal transitions only ``in_service ->
  maintenance | retired`` and ``maintenance -> in_service | retired``;
  ``retired`` terminal. ``set_status(tenant_id, bowser_id, status, *,
  actor=None, at=None)`` (alias ``update_status``) plus
  ``start_maintenance``, ``end_maintenance`` (alias ``return_to_service``) and
  ``retire_bowser`` validate target/actor/time; same current status is an
  idempotent no-op returning unchanged public record without event/revision/
  timestamp churn; retired/invalid transitions raise fixed
  ``FuelBowserStateError``; legal transitions increment revision, update
  updated/status-changed metadata and matching maintenance/retired timestamp
  preserving earlier timestamps, and append one ``status_changed`` event
  atomically. Missing/foreign ids raise generic
  ``FuelBowserNotFoundError('Fuel bowser not found')``. SQLite triggers reject
  DELETE and every UPDATE that is not a legal status transition preserving
  immutable identity/labels/due-date/window/created fields and requiring
  revision +1 and valid status metadata; event rows reject UPDATE/DELETE.
- Level-label history: ``record_level_label(tenant_id, bowser_id, level_label,
  *, actor=None, at=None, **extra)`` rejects extra fields fixed, validates an
  own-tenant non-retired bowser and a bounded secret/PII-free opaque
  ``level_label`` (<=160 chars; no numeric/gauge parsing, no unit conversion
  and no live telemetry), actor and aware timestamp, and appends one
  ``level_recorded`` event atomically with detail containing only
  ``level_label``, ``level_source='caller_supplied_label'``,
  ``live_telemetry_connected=False``, ``level_labels_only=True`` and
  ``external_calls=0``; no bowser main-record mutation/revision occurs.
  Missing/foreign ids raise generic ``FuelBowserNotFoundError``; retired
  bowser raises ``FuelBowserStateError('Retired fuel bowser cannot record
  level labels')``; failures roll back with no event. It returns the leveled
  public entry with keys ``event_id``, ``tenant_id``, ``bowser_id``,
  ``level_label``, ``recorded_at``, ``recorded_by``, ``level_source``,
  ``live_telemetry_connected``, ``level_labels_only`` and ``external_calls``.
  ``list_level_history(tenant_id, bowser_id=None, *, limit=200, offset=0)``
  returns chronological own-tenant level-label entries with those keys and
  strict pagination.
- Read-only queries: ``get_bowser(tenant_id, bowser_id, *, at=None)`` (alias
  ``get_record``) returns one own-tenant public record or None (foreign/
  missing). ``list_bowsers(tenant_id, *, status=None, bowser_label=None,
  site_label=None, capacity_label=None, due=None, overdue=None, limit=200,
  offset=0, at=None)`` (alias ``list_records``) returns ``{'items','count',
  'evaluated_at','evaluated_date'}`` ordered ``created_at DESC, bowser_id
  ASC`` with validated optional status/label filters, strict-boolean due/
  overdue filters and strict pagination (limit 1..500, offset 0..100000).
  ``due_bowsers(tenant_id, *, include_overdue=True, status=None,
  bowser_label=None, site_label=None, capacity_label=None, limit=200,
  offset=0, at=None)`` (aliases ``list_due_bowsers``/``inspection_due``)
  returns active warning-window records plus overdue records when
  ``include_overdue=True`` ordered ``inspection_due_date ASC, bowser_id ASC``
  with the same envelope. ``overdue_bowsers(tenant_id, *, status=None,
  bowser_label=None, site_label=None, capacity_label=None, limit=200,
  offset=0, at=None)`` (alias ``list_overdue_bowsers``) returns active overdue
  records ordered the same way.
- Deterministic rollups: ``rollup_bowsers(tenant_id, *, group_by='site',
  status=None, bowser_label=None, site_label=None, capacity_label=None,
  due=None, overdue=None, at=None)`` validates ``group_by`` in site/status/
  capacity and optional filters, groups own-tenant records by normalized key
  (display label deterministically from earliest created/id record), sorted by
  ``group_key``; each group has ``group_key``, ``label``, ``bowser_count``,
  ``in_service_count``, ``maintenance_count``, ``retired_count``,
  ``in_warning_window_count``, ``due_count`` and ``overdue_count``; overall
  result has ``tenant_id``, ``evaluated_at``, ``evaluated_date``, ``group_by``,
  ``groups``, ``group_count``, ``total_bowsers`` and the same status/due
  counts. Wrappers ``site_rollup``, ``status_rollup`` and
  ``capacity_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, bowser_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``bowser_history``/``fuel_bowser_history``) returns chronological own-tenant
  append-only rows with fixed keys ``event_id, tenant_id, bowser_id, action,
  actor, at, detail`` (safe structural created/status/level detail only; no
  secrets/raw input echo) and strict filters/pagination.
- All validation/secret/PII/not-found/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free subclasses with status/code
  attributes and never echo raw inputs, labels, dates, ids, secrets or paths.
  No logging, network, email, provider, telemetry/GPS/SCADA feed, deployment or
  external calls exist. Synthetic local fixtures only; **NOT YET READY FOR
  PILOTS** retained.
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

BOWSERS_TABLE = 'pilot_fuel_bowsers'
EVENTS_TABLE = 'pilot_fuel_bowser_events'
BOWSER_ID_PREFIX = 'fbw_'
BOWSER_ID_PATTERN = r'^fbw_[0-9a-f]{24}$'
STATUSES = ('in_service', 'maintenance', 'retired')
ACTIVE_STATUSES = ('in_service', 'maintenance')
LEGAL_TRANSITIONS = {
    'in_service': ('maintenance', 'retired'),
    'maintenance': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed', 'level_recorded')
GROUP_BYS = ('site', 'status', 'capacity')
DUE_STATES = ('inactive', 'not_due', 'due_soon', 'due_today', 'overdue')
DEFAULT_WARNING_WINDOW_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_BOWSERS_PER_TENANT = 2000
HARD_MAX_BOWSERS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied fuel bowser labels, capacity labels and inspection-due '
    'dates only; not a real inspection, fuel measurement, live telemetry, '
    'certification, safety or regulatory compliance record.'
)

_BOWSER_ID_RE = re.compile(BOWSER_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')'
)
_PII_TEXT = re.compile(
    r'(?i)(?:'
    r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}'
    r'|https?://|www\.'
    r'|\b\d{9,}\b'
    r'|\+\d[\d(). -]{7,}\d'
    r'|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}'
    r')'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {BOWSERS_TABLE} (
    tenant_id TEXT NOT NULL,
    bowser_id TEXT NOT NULL,
    bowser_label TEXT NOT NULL,
    bowser_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    capacity_label TEXT NOT NULL,
    capacity_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL CHECK(
        status IN ('in_service','maintenance','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    maintenance_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, bowser_id),
    CHECK(
        (status IN ('in_service','maintenance') AND retired_at IS NULL)
        OR (status = 'retired' AND retired_at IS NOT NULL)
    ),
    CHECK(status <> 'maintenance' OR maintenance_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_bowsers_tenant_created
    ON {BOWSERS_TABLE}(tenant_id, created_at DESC, bowser_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_bowsers_tenant_filters
    ON {BOWSERS_TABLE}(
        tenant_id, status, site_key, capacity_key, inspection_due_date);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    bowser_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','status_changed','level_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_bowser_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_bowsers_no_delete
    BEFORE DELETE ON {BOWSERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel bowser records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_bowsers_immutable
    BEFORE UPDATE ON {BOWSERS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.bowser_id IS NOT OLD.bowser_id
      OR NEW.bowser_label IS NOT OLD.bowser_label
      OR NEW.bowser_key IS NOT OLD.bowser_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.capacity_label IS NOT OLD.capacity_label
      OR NEW.capacity_key IS NOT OLD.capacity_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
      OR (NEW.status = 'maintenance' AND NEW.maintenance_at IS NULL)
      OR (NEW.status IN ('in_service','maintenance')
          AND NEW.retired_at IS NOT NULL)
      OR (NEW.status = 'retired' AND NEW.retired_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot fuel bowser immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_bowsers_status_transition
    BEFORE UPDATE OF status ON {BOWSERS_TABLE}
    WHEN NOT (
        (OLD.status = 'in_service'
         AND NEW.status IN ('maintenance','retired'))
        OR (OLD.status = 'maintenance'
            AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot fuel bowser invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_bowser_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel bowser events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_bowser_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel bowser events are append-only'); END;
"""


class FuelBowserError(ValueError):
    """Fixed, secret-free fuel bowser registry error base."""

    status = 400
    code = 'fuel_bowser_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FuelBowserValidationError(FuelBowserError):
    status = 422
    code = 'fuel_bowser_validation_error'


class FuelBowserSecretError(FuelBowserValidationError):
    code = 'fuel_bowser_secret_error'


class FuelBowserPIIError(FuelBowserValidationError):
    code = 'fuel_bowser_pii_error'


class FuelBowserNotFoundError(FuelBowserError):
    status = 404
    code = 'fuel_bowser_not_found'


class FuelBowserConflictError(FuelBowserError):
    status = 409
    code = 'fuel_bowser_conflict'


class FuelBowserStateError(FuelBowserError):
    status = 409
    code = 'fuel_bowser_state_error'


class FuelBowserLimitError(FuelBowserError):
    status = 409
    code = 'fuel_bowser_limit'


class FuelBowserStorageError(FuelBowserError):
    status = 503
    code = 'fuel_bowser_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _contains_secret(value):
    return _SECRET_TEXT.search(value) is not None


def _contains_pii(value):
    return _PII_TEXT.search(value) is not None


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    return ' '.join(normalized.split()).casefold()


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in tenant_id
        )
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise FuelBowserValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, field, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise FuelBowserValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelBowserValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise FuelBowserValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise FuelBowserSecretError(
            field + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise FuelBowserPIIError(
            field + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise FuelBowserValidationError(field + ' is invalid')
    return cleaned, key


def _clean_bowser_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _BOWSER_ID_RE.fullmatch(value) is None
    ):
        raise FuelBowserValidationError('bowser_id is invalid')
    return value


def _clean_date(value, field):
    message = f'{field} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise FuelBowserValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise FuelBowserValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise FuelBowserValidationError(message) from None


def _clean_warning_window(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_WINDOW_DAYS:
        raise FuelBowserValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FuelBowserValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise FuelBowserValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise FuelBowserValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, field):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise FuelBowserValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise FuelBowserValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise FuelBowserValidationError(message) from None
        if not math.isfinite(number):
            raise FuelBowserValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FuelBowserValidationError(message) from None
    else:
        raise FuelBowserValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FuelBowserValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FuelBowserValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FuelBowserValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FuelBowserValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise FuelBowserValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise FuelBowserValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise FuelBowserValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_bool_filter(value, field):
    if type(value) is not bool:
        raise FuelBowserValidationError(field + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotFuelBowserRegistry:
    """Private SQLite-backed tenant fuel bowser registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_bowsers_per_tenant=DEFAULT_MAX_BOWSERS_PER_TENANT):
        if now is not None and not callable(now):
            raise FuelBowserValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FuelBowserValidationError('id_generator must be callable')
        if (
            type(max_bowsers_per_tenant) is not int
            or not 1 <= max_bowsers_per_tenant
            <= HARD_MAX_BOWSERS_PER_TENANT
        ):
            raise FuelBowserValidationError(
                'max_bowsers_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_BOWSERS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_bowsers_per_tenant = max_bowsers_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (
                    not str(path)
                    or self.path.is_symlink()
                    or self.path.is_dir()
                ):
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
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None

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
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable')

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
            raise FuelBowserValidationError(
                'Fuel bowser registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Fuel bowser registry clock')
        except FuelBowserValidationError:
            raise FuelBowserValidationError(
                'Fuel bowser registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = BOWSER_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(BOWSER_ID_PREFIX)
                except Exception:
                    raise FuelBowserValidationError(
                        'Fuel bowser id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _BOWSER_ID_RE.fullmatch(candidate) is None
                ):
                    raise FuelBowserValidationError(
                        'Fuel bowser id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {BOWSERS_TABLE}'
                    ' WHERE tenant_id=? AND bowser_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            if existing is None:
                return candidate
        raise FuelBowserStorageError('Could not allocate fuel bowser id')

    def _fetch_locked(self, tenant_id, bowser_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {BOWSERS_TABLE}'
                ' WHERE tenant_id=? AND bowser_id=?',
                (tenant_id, bowser_id),
            ).fetchone()
        except sqlite3.Error:
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None

    @staticmethod
    def _public(row, moment):
        try:
            due_date = Date.fromisoformat(row['inspection_due_date'])
        except (TypeError, ValueError):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None
        status = row['status']
        active = status in ACTIVE_STATUSES
        today = moment.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        due_today = active and days_until_due == 0
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        if not active:
            due_state = 'inactive'
        elif overdue:
            due_state = 'overdue'
        elif due_today:
            due_state = 'due_today'
        elif in_warning:
            due_state = 'due_soon'
        else:
            due_state = 'not_due'
        return {
            'bowser_id': row['bowser_id'],
            'tenant_id': row['tenant_id'],
            'bowser_label': row['bowser_label'],
            'site_label': row['site_label'],
            'capacity_label': row['capacity_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_in_maintenance': status == 'maintenance',
            'is_retired': status == 'retired',
            'is_active': active,
            'evaluated_at': _iso(moment),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due_today': due_today,
            'is_due': due,
            'is_overdue': overdue,
            'due_state': due_state,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'maintenance_at': row['maintenance_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'inspection_performed': False,
            'fuel_measurement_performed': False,
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'bowser_id': row['bowser_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _level_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None
        if (
            row['action'] != 'level_recorded'
            or not isinstance(detail, dict)
            or not isinstance(detail.get('level_label'), str)
        ):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'bowser_id': row['bowser_id'],
            'level_label': detail['level_label'],
            'recorded_at': row['at'],
            'recorded_by': row['actor'],
            'level_source': 'caller_supplied_label',
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'external_calls': 0,
        }

    def _append_event_locked(self, tenant_id, bowser_id, action, actor, at,
                             detail):
        try:
            cursor = self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,bowser_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, bowser_id, action, actor, at,
                 _canonical_json(detail)),
            )
            return int(cursor.lastrowid)
        except (TypeError, ValueError, sqlite3.Error):
            raise FuelBowserStorageError(
                'Fuel bowser registry storage unavailable') from None

    def create_bowser(self, tenant_id, *, bowser_label, site_label,
                      capacity_label, inspection_due_date,
                      warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
                      actor=None, at=None, bowser_id=None, **extra):
        """Create one immutable caller-supplied own-tenant fuel bowser."""
        if extra:
            raise FuelBowserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        bowser_display, bowser_key = _clean_label(
            bowser_label, 'bowser_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        capacity_display, capacity_key = _clean_label(
            capacity_label, 'capacity_label')
        due_date = _clean_date(inspection_due_date, 'inspection_due_date')
        due_iso = due_date.isoformat()
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = (
            None if bowser_id is None else _clean_bowser_id(bowser_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {BOWSERS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_bowsers_per_tenant:
                    self._rollback_quietly()
                    raise FuelBowserLimitError(
                        'Fuel bowser limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {BOWSERS_TABLE}'
                        ' WHERE tenant_id=? AND bowser_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise FuelBowserConflictError(
                            'Fuel bowser already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {BOWSERS_TABLE}('
                    'tenant_id, bowser_id, bowser_label, bowser_key,'
                    ' site_label, site_key, capacity_label, capacity_key,'
                    ' inspection_due_date, warning_window_days, status,'
                    ' created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, bowser_display, bowser_key,
                        site_display, site_key, capacity_display,
                        capacity_key, due_iso, warning_window, 'in_service',
                        at_iso, actor, at_iso, actor, at_iso, 1,
                    ),
                )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'bowser_label': bowser_display,
                        'site_label': site_display,
                        'capacity_label': capacity_display,
                        'inspection_due_date': due_iso,
                        'warning_window_days': warning_window,
                        'status': 'in_service',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise FuelBowserStorageError(
                        'Fuel bowser registry storage unavailable')
                self._db.commit()
            except FuelBowserError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            return self._public(row, moment)

    def get_bowser(self, tenant_id, bowser_id, *, at=None):
        """Return one own-tenant public bowser or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        bowser_id = _clean_bowser_id(bowser_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, bowser_id)
            return None if row is None else self._public(row, moment)

    get_record = get_bowser

    def set_status(self, tenant_id, bowser_id, status, *, actor=None,
                   at=None):
        """Apply one idempotent or legal fuel bowser status transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        bowser_id = _clean_bowser_id(bowser_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, bowser_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelBowserNotFoundError('Fuel bowser not found')
                current = row['status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row, moment)
                if current == 'retired':
                    self._rollback_quietly()
                    raise FuelBowserStateError(
                        'Retired fuel bowser cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise FuelBowserStateError(
                        'Invalid fuel bowser status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                maintenance_at = (
                    at_iso if status == 'maintenance'
                    else row['maintenance_at'])
                retired_at = (
                    at_iso if status == 'retired' else row['retired_at'])
                self._db.execute(
                    f'UPDATE {BOWSERS_TABLE} SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' maintenance_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND bowser_id=? AND status=?',
                    (status, revision, at_iso, actor, at_iso, maintenance_at,
                     retired_at, tenant_id, bowser_id, current))
                self._append_event_locked(
                    tenant_id, bowser_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, bowser_id)
                if updated is None:
                    raise FuelBowserStorageError(
                        'Fuel bowser registry storage unavailable')
                self._db.commit()
            except FuelBowserError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            return self._public(updated, moment)

    update_status = set_status

    def start_maintenance(self, tenant_id, bowser_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, bowser_id, 'maintenance', actor=actor, at=at)

    def end_maintenance(self, tenant_id, bowser_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, bowser_id, 'in_service', actor=actor, at=at)

    return_to_service = end_maintenance

    def retire_bowser(self, tenant_id, bowser_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, bowser_id, 'retired', actor=actor, at=at)

    def record_level_label(self, tenant_id, bowser_id, level_label, *,
                           actor=None, at=None, **extra):
        """Append one caller-supplied opaque level label to bowser history."""
        if extra:
            raise FuelBowserValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        bowser_id = _clean_bowser_id(bowser_id)
        level_display, _level_key = _clean_label(level_label, 'level_label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, bowser_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelBowserNotFoundError('Fuel bowser not found')
                if row['status'] == 'retired':
                    self._rollback_quietly()
                    raise FuelBowserStateError(
                        'Retired fuel bowser cannot record level labels')
                event_id = self._append_event_locked(
                    tenant_id, bowser_id, 'level_recorded', actor, at_iso, {
                        'level_label': level_display,
                        'level_source': 'caller_supplied_label',
                        'live_telemetry_connected': False,
                        'level_labels_only': True,
                        'external_calls': 0,
                    })
                self._db.commit()
            except FuelBowserError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            return {
                'event_id': event_id,
                'tenant_id': tenant_id,
                'bowser_id': bowser_id,
                'level_label': level_display,
                'recorded_at': at_iso,
                'recorded_by': actor,
                'level_source': 'caller_supplied_label',
                'live_telemetry_connected': False,
                'level_labels_only': True,
                'external_calls': 0,
            }

    def list_level_history(self, tenant_id, bowser_id=None, *,
                           limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological caller-supplied level labels for own tenant."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?', "action='level_recorded'"]
        params = [tenant_id]
        if bowser_id is not None:
            clauses.append('bowser_id=?')
            params.append(_clean_bowser_id(bowser_id))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            return [self._level_record(row) for row in rows]

    def _query_filters(self, tenant_id, *, status, bowser_label, site_label,
                       capacity_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if bowser_label is not None:
            _display, bowser_key = _clean_label(
                bowser_label, 'bowser_label')
            clauses.append('bowser_key=?')
            params.append(bowser_key)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        if capacity_label is not None:
            _display, capacity_key = _clean_label(
                capacity_label, 'capacity_label')
            clauses.append('capacity_key=?')
            params.append(capacity_key)
        return clauses, params

    def list_bowsers(self, tenant_id, *, status=None, bowser_label=None,
                     site_label=None, capacity_label=None, due=None,
                     overdue=None, limit=DEFAULT_LIST_LIMIT, offset=0,
                     at=None):
        """List own-tenant bowsers deterministically with computed due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, bowser_label=bowser_label,
            site_label=site_label, capacity_label=capacity_label)
        query = (
            f'SELECT * FROM {BOWSERS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, bowser_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items if item['is_due'] is due]
            if overdue is not None:
                items = [
                    item for item in items if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_records = list_bowsers

    def due_bowsers(self, tenant_id, *, include_overdue=True, status=None,
                    bowser_label=None, site_label=None, capacity_label=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active own-tenant bowsers in warning window or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(
            include_overdue, 'include_overdue')
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, bowser_label=bowser_label,
            site_label=site_label, capacity_label=capacity_label)
        query = (
            f'SELECT * FROM {BOWSERS_TABLE} WHERE ' + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            selected = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])
            ]
            selected.sort(key=lambda item: (
                item['inspection_due_date'], item['bowser_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_due_bowsers = due_bowsers
    inspection_due = due_bowsers

    def overdue_bowsers(self, tenant_id, *, status=None, bowser_label=None,
                        site_label=None, capacity_label=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active overdue own-tenant bowsers deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, bowser_label=bowser_label,
            site_label=site_label, capacity_label=capacity_label)
        query = (
            f'SELECT * FROM {BOWSERS_TABLE} WHERE ' + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            selected = []
            for row in rows:
                item = self._public(row, moment)
                if item['is_overdue']:
                    selected.append(item)
            selected.sort(key=lambda item: (
                item['inspection_due_date'], item['bowser_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_overdue_bowsers = overdue_bowsers

    def rollup_bowsers(self, tenant_id, *, group_by='site', status=None,
                       bowser_label=None, site_label=None, capacity_label=None,
                       due=None, overdue=None, at=None):
        """Deterministically roll up own-tenant fuel bowser counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        clauses, params = self._query_filters(
            tenant_id, status=status, bowser_label=bowser_label,
            site_label=site_label, capacity_label=capacity_label)
        query = (
            f'SELECT * FROM {BOWSERS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, bowser_id ASC')
        key_column = {
            'site': 'site_key',
            'status': 'status',
            'capacity': 'capacity_key',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'status': 'status',
            'capacity': 'capacity_label',
        }[group_by]
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            groups = {}
            totals = {
                'bowsers': 0, 'in_service': 0, 'maintenance': 0,
                'retired': 0, 'in_warning': 0, 'due': 0, 'overdue': 0,
            }
            for row in rows:
                item = self._public(row, moment)
                if due is not None and item['is_due'] is not due:
                    continue
                if overdue is not None and item['is_overdue'] is not overdue:
                    continue
                key = row[key_column]
                label = row[label_column]
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': label,
                        'bowser_count': 0,
                        'in_service_count': 0,
                        'maintenance_count': 0,
                        'retired_count': 0,
                        'in_warning_window_count': 0,
                        'due_count': 0,
                        'overdue_count': 0,
                    }
                    groups[key] = group
                group['bowser_count'] += 1
                group[f"{item['status']}_count"] += 1
                totals['bowsers'] += 1
                totals[item['status']] += 1
                if item['is_in_warning_window']:
                    group['in_warning_window_count'] += 1
                    totals['in_warning'] += 1
                if item['is_due']:
                    group['due_count'] += 1
                    totals['due'] += 1
                if item['is_overdue']:
                    group['overdue_count'] += 1
                    totals['overdue'] += 1
            public_groups = [groups[key] for key in sorted(groups)]
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_bowsers': totals['bowsers'],
                'in_service_count': totals['in_service'],
                'maintenance_count': totals['maintenance'],
                'retired_count': totals['retired'],
                'in_warning_window_count': totals['in_warning'],
                'due_count': totals['due'],
                'overdue_count': totals['overdue'],
            }

    def site_rollup(self, tenant_id, *, status=None, bowser_label=None,
                    site_label=None, capacity_label=None, due=None,
                    overdue=None, at=None):
        return self.rollup_bowsers(
            tenant_id, group_by='site', status=status,
            bowser_label=bowser_label, site_label=site_label,
            capacity_label=capacity_label, due=due, overdue=overdue, at=at)

    def status_rollup(self, tenant_id, *, status=None, bowser_label=None,
                      site_label=None, capacity_label=None, due=None,
                      overdue=None, at=None):
        return self.rollup_bowsers(
            tenant_id, group_by='status', status=status,
            bowser_label=bowser_label, site_label=site_label,
            capacity_label=capacity_label, due=due, overdue=overdue, at=at)

    def capacity_rollup(self, tenant_id, *, status=None, bowser_label=None,
                        site_label=None, capacity_label=None, due=None,
                        overdue=None, at=None):
        return self.rollup_bowsers(
            tenant_id, group_by='capacity', status=status,
            bowser_label=bowser_label, site_label=site_label,
            capacity_label=capacity_label, due=due, overdue=overdue, at=at)

    def list_history(self, tenant_id, bowser_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only fuel bowser events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if bowser_id is not None:
            clauses.append('bowser_id=?')
            params.append(_clean_bowser_id(bowser_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelBowserStorageError(
                    'Fuel bowser registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    bowser_history = list_history
    fuel_bowser_history = list_history


FuelBowserRegistry = PilotFuelBowserRegistry
PilotFuelBowserStore = PilotFuelBowserRegistry
FuelBowserStore = PilotFuelBowserRegistry

__all__ = [
    'BOWSERS_TABLE',
    'EVENTS_TABLE',
    'BOWSER_ID_PREFIX',
    'BOWSER_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DUE_STATES',
    'DEFAULT_WARNING_WINDOW_DAYS',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_BOWSERS_PER_TENANT',
    'HARD_MAX_BOWSERS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'FuelBowserError',
    'FuelBowserValidationError',
    'FuelBowserSecretError',
    'FuelBowserPIIError',
    'FuelBowserNotFoundError',
    'FuelBowserConflictError',
    'FuelBowserStateError',
    'FuelBowserLimitError',
    'FuelBowserStorageError',
    'PilotFuelBowserRegistry',
    'FuelBowserRegistry',
    'PilotFuelBowserStore',
    'FuelBowserStore',
]

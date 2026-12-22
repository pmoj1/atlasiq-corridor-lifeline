"""Tenant-scoped pilot pressure vessel registry backend (A412, stdlib only).

Audit of related pilot equipment/inspection/asset modules before adding this
module (2026-12-22):
- ``pilot_lifting_equipment.py`` (A405) and ``pilot_fire_equipment.py`` (A399)
  store tenant equipment assets with type/site labels, due dates, warning
  days, in-service/quarantined/retired lifecycle and site/type/status rollups;
  neither stores pressure vessels, caller-supplied design pressure values/
  unit labels or vessel-specific inspection-due records. This module composes
  their private-SQLite/validation/lifecycle/due/rollup patterns without
  editing or duplicating them.
- ``pilot_inspections.py`` (A367) stores generic asset inspection records with
  asset kind/label, due/completed dates and pass/fail/conditional results; it
  has no pressure vessel design-pressure value/unit, vessel-type label,
  quarantine/retirement lifecycle or pressure-vessel rollups.
- ``pilot_equipment_hire.py`` (A394), ``pilot_tyre_management.py`` (A403),
  ``pilot_cold_chain_logs.py`` (A404), ``pilot_vibration_monitoring.py``
  (A402), ``pilot_dust_monitoring.py`` (A401) and ``pilot_noise_monitoring.py``
  (A400) cover hire/tyre/cold-chain/vibration/dust/noise domains; none is a
  tenant pressure vessel registry. ``pilot_permits.py`` (A373),
  ``pilot_training_records.py`` (A383), ``pilot_site_registry.py`` (A346),
  ``pilot_vehicle_registry.py`` (A358), ``pilot_tank_registry.py`` (A365) and
  ``pilot_maintenance_jobs.py``/``pilot_maintenance_windows.py`` cover other
  asset/permit/maintenance domains.
- Repo-wide grep found no pressure-vessel registry or
  ``corridor_lifeline/pilot_pressure_vessels.py`` / ``tests/
  test_pilot_pressure_vessels.py``; both target paths were free on origin. No
  existing capability was duplicated or edited, and ``mining_server.py``,
  ``scripts/atlasiq``, OpenAPI and all other lanes remain untouched.

Honesty boundary (caller-supplied labels/values only; no real inspection/
certification/compliance claim):
- Every record is synthetic caller-supplied operational metadata only.
  ``asset_label``, ``vessel_type_label``, ``site_label`` and
  ``pressure_unit_label`` are opaque bounded display/filter labels, not
  verified equipment, standards, personnel, contact or regulatory data.
  ``design_pressure_value`` and its unit label are caller-supplied raw values
  with no unit conversion, range validation against any code/standard, or
  engineering/regulatory meaning. ``inspection_due_date`` is merely a
  caller-supplied local calendar date used for deterministic due/overdue
  flags and queries.
- This module does not perform, schedule, certify, verify or record real
  inspections, pressure tests, certification, engineering assessment, or
  regulatory/legal/safety compliance, and makes no external call. Every
  public record carries ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``inspection_performed=False``,
  ``inspection_verified=False``, ``real_certification_claimed=False``,
  ``regulatory_compliance_claimed=False``, fixed ``caller_supplied_notice``
  and ``external_calls=0``. No customer, contact, email, phone, address,
  licence, price, cost, currency, free-text note, serial/certificate or
  secret fields exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``VESSELS_TABLE='pilot_pressure_vessels'``,
  ``EVENTS_TABLE='pilot_pressure_vessel_events'``,
  ``VESSEL_ID_PREFIX='pvs_'``,
  ``VESSEL_ID_PATTERN=r'^pvs_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','quarantined','retired')``,
  ``ACTIVE_STATUSES=('in_service','quarantined')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``GROUP_BYS=('site','vessel_type','status')``,
  ``DUE_STATES=('inactive','not_due','due_soon','due_today','overdue')``,
  ``MAX_DESIGN_PRESSURE=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_DAYS=3650``,
  ``DEFAULT_MAX_VESSELS_PER_TENANT=2000`` /
  ``HARD_MAX_VESSELS_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotPressureVesselRegistry(path, *, now=None, id_generator=None,
  max_vessels_per_tenant=2000)`` (aliases ``PressureVesselRegistry``,
  ``PilotPressureVesselStore``, ``PressureVesselStore``) uses private SQLite
  tables ``pilot_pressure_vessels`` and append-only
  ``pilot_pressure_vessel_events`` via ``prepare_private_sqlite`` (0600 file
  / 0700 directory; ``:memory:``; context manager; idempotent close; invalid/
  empty/directory/symlink paths rejected before touching parents; closed
  stores refuse work). Callers may pass an isolated test path or existing
  private ``pilot.sqlite3`` path for future wiring so backup/restore snapshots
  include both tables without a new DB file. Vessel ids default
  ``pvs_<24 lowercase hex>`` or optional deterministic
  ``id_generator(prefix)`` with 8-attempt collision retry; explicit optional
  ``vessel_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, vessel_id)`` and asset labels are unique per tenant after
  NFKC/whitespace/casefold keying; same ids/labels may exist in another
  tenant. Schema has no customer/contact/email/phone/address/person/licence/
  price/cost/currency/secret/token/password/serial/certificate/notes/
  device/feed columns.
- ``create_vessel(tenant_id, *, asset_label, vessel_type_label, site_label,
  design_pressure_value, pressure_unit_label, inspection_due_date,
  warning_days=DEFAULT_WARNING_DAYS, actor=None, at=None, vessel_id=None,
  **extra)`` rejects unsupported extra fields fixed ``'Unsupported fields are
  not accepted'``; validates clean bounded tenant; bounded UTF-8/control-free
  secret/PII-free opaque labels ``asset_label``/``vessel_type_label``/
  ``site_label`` (<=160 chars) and ``pressure_unit_label`` (<=40 chars; no
  conversion/allowlist/inference); strictly positive bounded plain Decimal
  ``design_pressure_value`` (Decimal/int/finite float/plain string, canonical
  plain string <=``MAX_DESIGN_PRESSURE`` with <=6 decimal places, never bool/
  NaN/inf/zero/negative); strict calendar date ``inspection_due_date`` (date
  object or strict ``YYYY-MM-DD`` string; datetime rejected); integer
  ``warning_days`` 0..3650 (no bool/float/string coercion; default 30);
  bounded actor (default ``system``; secret/PII-like text stored
  ``[REDACTED]``); injected clock or explicit aware UTC ``at``. Creates an
  immutable ``in_service`` revision-1 record with UTC created/updated/
  status-changed metadata, duplicate own-tenant asset/explicit-id conflict
  ``'Pressure vessel already exists'``, per-tenant cap enforced transactionally
  and one ``created`` event atomically; failures write neither record nor
  event.
- Deterministic due evaluation on every read/mutation at one resolved aware
  UTC instant/calendar date (``evaluated_at``/``evaluated_date``):
  ``days_until_due = (inspection_due_date - evaluated_date).days``;
  active statuses are ``in_service``/``quarantined`` (``retired`` is inactive
  and reports ``is_active=False`` with all due/overdue flags False while
  retaining the integer ``days_until_due``):
    * ``is_overdue = is_active and days_until_due < 0`` (strictly past due;
      due date itself is not overdue);
    * ``is_due_today = is_active and days_until_due == 0``;
    * ``is_in_warning_window = is_active and 0 <= days_until_due <=
      warning_days`` (inclusive both boundaries) and alias
      ``is_due_soon = is_in_warning_window``;
    * ``is_due = is_active and days_until_due <= warning_days`` (includes
      warning-window and overdue active vessels);
    * ``due_state`` in ``('inactive','not_due','due_soon','due_today',
      'overdue')`` with precedence inactive, overdue, due_today, due_soon,
      not_due.
- Lifecycle: initial ``in_service``; legal transitions only ``in_service ->
  quarantined | retired`` and ``quarantined -> in_service | retired``;
  ``retired`` terminal. ``set_status(tenant_id, vessel_id, status, *,
  actor=None, at=None)`` plus ``quarantine_vessel``, ``reinstate_vessel``
  (alias ``return_to_service``) and ``retire_vessel`` validate target/actor/
  time; same current status is an idempotent no-op returning unchanged public
  record without event/revision/timestamp churn; retired/invalid transitions
  raise fixed ``PressureVesselStateError``; legal transitions increment
  revision, update updated/status-changed metadata and matching quarantined/
  retired timestamp (preserving earlier timestamps), and append one
  ``status_changed`` event atomically. Missing/foreign ids raise generic
  ``PressureVesselNotFoundError('Pressure vessel not found')``. SQLite
  triggers reject DELETE and every UPDATE that does not perform a legal status
  transition preserving immutable identity/labels/design-pressure/unit/due/
  warning/created fields and requiring revision +1 and valid status metadata;
  event rows reject UPDATE/DELETE.
- Read-only queries: ``get_vessel(tenant_id, vessel_id, *, at=None)`` returns
  one own-tenant public record or None (foreign/missing).
  ``list_vessels(tenant_id, *, status=None, vessel_type_label=None,
  site_label=None, due=None, overdue=None, limit=200, offset=0, at=None)``
  returns ``{'items','count','evaluated_at','evaluated_date'}`` ordered
  ``created_at DESC, vessel_id ASC`` with validated optional status/label
  filters, strict-boolean due/overdue filters, and strict pagination (limit
  1..500, offset 0..100000). ``list_due_vessels(tenant_id, *,
  include_overdue=True, status=None, vessel_type_label=None, site_label=None,
  limit=200, offset=0, at=None)`` (aliases ``due_vessels``/``inspection_due``)
  returns active warning-window records plus overdue records when
  ``include_overdue=True``, ordered ``inspection_due_date ASC, vessel_id ASC``
  with the same envelope. ``list_overdue_vessels(tenant_id, *, status=None,
  vessel_type_label=None, site_label=None, limit=200, offset=0, at=None)``
  returns active overdue records ordered the same way.
- Deterministic rollups: ``rollup_vessels(tenant_id, *, group_by='site',
  status=None, vessel_type_label=None, site_label=None, due=None,
  overdue=None, at=None)`` validates ``group_by`` in site/vessel_type/status
  and optional filters, groups own-tenant records by normalized key (display
  label deterministically from earliest created/id record), sorted by
  ``group_key``; each group has ``group_key``, ``label``, ``vessel_count``,
  ``in_service_count``, ``quarantined_count``, ``retired_count``,
  ``in_warning_window_count``, ``due_count`` and ``overdue_count``; overall
  result has ``tenant_id``, ``evaluated_at``, ``evaluated_date``, ``group_by``,
  ``groups``, ``group_count``, ``total_vessels`` and the same status/due
  counts. Wrappers ``site_rollup``, ``type_rollup`` (alias
  ``vessel_type_rollup``) and ``status_rollup`` delegate to the same
  computation.
- Audit history: ``list_history(tenant_id, vessel_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``vessel_history``) returns chronological own-tenant append-only rows with
  fixed keys ``event_id, tenant_id, vessel_id, action, actor, at, detail``
  (safe structural created/status detail only; no secrets/raw input echo) and
  strict filters/pagination.
- All validation/secret/PII/not-found/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free subclasses with status/code
  attributes and never echo raw inputs, labels, pressure values, dates, ids,
  secrets or paths. No logging, network, email, provider, sensor/inspection
  feed, deployment or external calls exist. Synthetic local fixtures only;
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date as Date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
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

VESSELS_TABLE = 'pilot_pressure_vessels'
EVENTS_TABLE = 'pilot_pressure_vessel_events'
VESSEL_ID_PREFIX = 'pvs_'
VESSEL_ID_PATTERN = r'^pvs_[0-9a-f]{24}$'
STATUSES = ('in_service', 'quarantined', 'retired')
ACTIVE_STATUSES = ('in_service', 'quarantined')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('site', 'vessel_type', 'status')
DUE_STATES = ('inactive', 'not_due', 'due_soon', 'due_today', 'overdue')
MAX_DESIGN_PRESSURE = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_DAYS = 3650
DEFAULT_MAX_VESSELS_PER_TENANT = 2000
HARD_MAX_VESSELS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_UNIT_LABEL_CHARS = 40
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied pressure vessel labels, design-pressure values and '
    'inspection-due dates only; not a real inspection, pressure test, '
    'certification, engineering assessment, regulatory compliance or safety '
    'record.'
)

_VESSEL_ID_RE = re.compile(VESSEL_ID_PATTERN)
_UNSIGNED_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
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
CREATE TABLE IF NOT EXISTS {VESSELS_TABLE} (
    tenant_id TEXT NOT NULL,
    vessel_id TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    asset_key TEXT NOT NULL,
    vessel_type_label TEXT NOT NULL,
    vessel_type_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    design_pressure_value TEXT NOT NULL,
    pressure_unit_label TEXT NOT NULL,
    pressure_unit_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_days INTEGER NOT NULL CHECK(
        warning_days >= 0 AND warning_days <= 3650),
    status TEXT NOT NULL CHECK(
        status IN ('in_service','quarantined','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    quarantined_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, vessel_id),
    UNIQUE(tenant_id, asset_key),
    CHECK(
        (status IN ('in_service','quarantined') AND retired_at IS NULL)
        OR (status = 'retired' AND retired_at IS NOT NULL)
    ),
    CHECK(status <> 'quarantined' OR quarantined_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_pilot_pressure_vessels_tenant_created
    ON {VESSELS_TABLE}(tenant_id, created_at DESC, vessel_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_pressure_vessels_tenant_filters
    ON {VESSELS_TABLE}(
        tenant_id, status, site_key, vessel_type_key, inspection_due_date);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    vessel_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_pressure_vessel_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_pressure_vessels_no_delete
    BEFORE DELETE ON {VESSELS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot pressure vessel records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_pressure_vessels_immutable
    BEFORE UPDATE ON {VESSELS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.vessel_id IS NOT OLD.vessel_id
      OR NEW.asset_label IS NOT OLD.asset_label
      OR NEW.asset_key IS NOT OLD.asset_key
      OR NEW.vessel_type_label IS NOT OLD.vessel_type_label
      OR NEW.vessel_type_key IS NOT OLD.vessel_type_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.design_pressure_value IS NOT OLD.design_pressure_value
      OR NEW.pressure_unit_label IS NOT OLD.pressure_unit_label
      OR NEW.pressure_unit_key IS NOT OLD.pressure_unit_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_days IS NOT OLD.warning_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
      OR (NEW.status = 'quarantined' AND NEW.quarantined_at IS NULL)
      OR (NEW.status IN ('in_service','quarantined')
          AND NEW.retired_at IS NOT NULL)
      OR (NEW.status = 'retired' AND NEW.retired_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot pressure vessel immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_pressure_vessels_status_transition
    BEFORE UPDATE OF status ON {VESSELS_TABLE}
    WHEN NOT (
        (OLD.status = 'in_service'
         AND NEW.status IN ('quarantined','retired'))
        OR (OLD.status = 'quarantined'
            AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot pressure vessel invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_pressure_vessel_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot pressure vessel events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_pressure_vessel_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot pressure vessel events are append-only'); END;
"""


class PressureVesselError(ValueError):
    """Fixed, secret-free pressure vessel registry error base."""

    status = 400
    code = 'pressure_vessel_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PressureVesselValidationError(PressureVesselError):
    status = 422
    code = 'pressure_vessel_validation_error'


class PressureVesselSecretError(PressureVesselValidationError):
    code = 'pressure_vessel_secret_error'


class PressureVesselPIIError(PressureVesselValidationError):
    code = 'pressure_vessel_pii_error'


class PressureVesselNotFoundError(PressureVesselError):
    status = 404
    code = 'pressure_vessel_not_found'


class PressureVesselConflictError(PressureVesselError):
    status = 409
    code = 'pressure_vessel_conflict'


class PressureVesselStateError(PressureVesselError):
    status = 409
    code = 'pressure_vessel_state_error'


class PressureVesselLimitError(PressureVesselError):
    status = 409
    code = 'pressure_vessel_limit'


class PressureVesselStorageError(PressureVesselError):
    status = 503
    code = 'pressure_vessel_storage_unavailable'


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
        raise PressureVesselValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, field, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise PressureVesselValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise PressureVesselValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise PressureVesselValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise PressureVesselSecretError(
            field + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise PressureVesselPIIError(
            field + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise PressureVesselValidationError(field + ' is invalid')
    return cleaned, key


def _clean_vessel_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _VESSEL_ID_RE.fullmatch(value) is None
    ):
        raise PressureVesselValidationError('vessel_id is invalid')
    return value


def _clean_date(value, field='inspection_due_date'):
    message = f'{field} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise PressureVesselValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise PressureVesselValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise PressureVesselValidationError(message) from None


def _clean_warning_days(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_DAYS:
        raise PressureVesselValidationError(
            f'warning_days must be an integer from 0 to {MAX_WARNING_DAYS}')
    return value


def _format_decimal(parsed):
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    return text


def _canonical_design_pressure(value):
    field = 'design_pressure_value'
    if isinstance(value, bool) or value is None:
        raise PressureVesselValidationError(
            field + ' must be a bounded decimal')
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise PressureVesselValidationError(
                field + ' must be a finite bounded decimal')
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError, OverflowError):
            raise PressureVesselValidationError(
                field + ' must be a bounded decimal') from None
    elif isinstance(value, str):
        if (
            not value
            or value != value.strip()
            or len(value) > 80
            or _UNSIGNED_DECIMAL_RE.fullmatch(value) is None
        ):
            raise PressureVesselValidationError(
                field + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise PressureVesselValidationError(
                field + ' must be a plain bounded decimal string') from None
    else:
        raise PressureVesselValidationError(
            field + ' must be a bounded decimal')
    try:
        if not parsed.is_finite():
            raise PressureVesselValidationError(
                field + ' must be a finite bounded decimal')
        if parsed <= 0:
            raise PressureVesselValidationError(
                field + ' must be greater than zero')
        if parsed > MAX_DESIGN_PRESSURE:
            raise PressureVesselValidationError(
                field + ' exceeds the configured bound')
        text = _format_decimal(parsed)
    except PressureVesselValidationError:
        raise
    except (InvalidOperation, ValueError, OverflowError):
        raise PressureVesselValidationError(
            field + ' must be a bounded decimal') from None
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise PressureVesselValidationError(
            field + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise PressureVesselValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise PressureVesselValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise PressureVesselValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, field):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise PressureVesselValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise PressureVesselValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise PressureVesselValidationError(message) from None
        if not math.isfinite(number):
            raise PressureVesselValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise PressureVesselValidationError(message) from None
    else:
        raise PressureVesselValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PressureVesselValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PressureVesselValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise PressureVesselValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise PressureVesselValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise PressureVesselValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise PressureVesselValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise PressureVesselValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_bool_filter(value, field):
    if type(value) is not bool:
        raise PressureVesselValidationError(field + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotPressureVesselRegistry:
    """Private SQLite-backed tenant pressure vessel registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_vessels_per_tenant=DEFAULT_MAX_VESSELS_PER_TENANT):
        if now is not None and not callable(now):
            raise PressureVesselValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise PressureVesselValidationError(
                'id_generator must be callable')
        if (
            type(max_vessels_per_tenant) is not int
            or not 1 <= max_vessels_per_tenant
            <= HARD_MAX_VESSELS_PER_TENANT
        ):
            raise PressureVesselValidationError(
                'max_vessels_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_VESSELS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_vessels_per_tenant = max_vessels_per_tenant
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
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable') from None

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
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable')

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
            raise PressureVesselValidationError(
                'Pressure vessel registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Pressure vessel registry clock')
        except PressureVesselValidationError:
            raise PressureVesselValidationError(
                'Pressure vessel registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = VESSEL_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(VESSEL_ID_PREFIX)
                except Exception:
                    raise PressureVesselValidationError(
                        'Pressure vessel id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _VESSEL_ID_RE.fullmatch(candidate) is None
                ):
                    raise PressureVesselValidationError(
                        'Pressure vessel id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {VESSELS_TABLE}'
                    ' WHERE tenant_id=? AND vessel_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            if existing is None:
                return candidate
        raise PressureVesselStorageError(
            'Could not allocate pressure vessel id')

    def _fetch_locked(self, tenant_id, vessel_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {VESSELS_TABLE}'
                ' WHERE tenant_id=? AND vessel_id=?',
                (tenant_id, vessel_id),
            ).fetchone()
        except sqlite3.Error:
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable') from None

    @staticmethod
    def _public(row, moment):
        try:
            due_date = Date.fromisoformat(row['inspection_due_date'])
        except (TypeError, ValueError):
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable') from None
        status = row['status']
        active = status in ACTIVE_STATUSES
        today = moment.date()
        days_until_due = (due_date - today).days
        warning_days = int(row['warning_days'])
        in_warning = active and 0 <= days_until_due <= warning_days
        due_today = active and days_until_due == 0
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_days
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
            'vessel_id': row['vessel_id'],
            'tenant_id': row['tenant_id'],
            'asset_label': row['asset_label'],
            'vessel_type_label': row['vessel_type_label'],
            'site_label': row['site_label'],
            'design_pressure_value': row['design_pressure_value'],
            'pressure_unit_label': row['pressure_unit_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_days': warning_days,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
            'is_retired': status == 'retired',
            'is_active': active,
            'evaluated_at': _iso(moment),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due_soon': in_warning,
            'is_due_today': due_today,
            'is_due': due,
            'is_overdue': overdue,
            'due_state': due_state,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'quarantined_at': row['quarantined_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'inspection_performed': False,
            'inspection_verified': False,
            'real_certification_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_inspection_integration': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'vessel_id': row['vessel_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, vessel_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,vessel_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, vessel_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise PressureVesselStorageError(
                'Pressure vessel registry storage unavailable') from None

    def create_vessel(self, tenant_id, *, asset_label, vessel_type_label,
                      site_label, design_pressure_value,
                      pressure_unit_label, inspection_due_date,
                      warning_days=DEFAULT_WARNING_DAYS, actor=None, at=None,
                      vessel_id=None, **extra):
        """Create one immutable caller-supplied own-tenant pressure vessel."""
        if extra:
            raise PressureVesselValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_display, asset_key = _clean_label(asset_label, 'asset_label')
        type_display, type_key = _clean_label(
            vessel_type_label, 'vessel_type_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        pressure_text = _canonical_design_pressure(design_pressure_value)
        unit_display, unit_key = _clean_label(
            pressure_unit_label, 'pressure_unit_label',
            max_chars=MAX_UNIT_LABEL_CHARS)
        due_date = _clean_date(inspection_due_date)
        due_iso = due_date.isoformat()
        warning_days = _clean_warning_days(warning_days)
        actor = _clean_actor(actor)
        explicit_id = (
            None if vessel_id is None else _clean_vessel_id(vessel_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {VESSELS_TABLE}'
                    ' WHERE tenant_id=? AND asset_key=?',
                    (tenant_id, asset_key),
                ).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise PressureVesselConflictError(
                        'Pressure vessel already exists')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {VESSELS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_vessels_per_tenant:
                    self._rollback_quietly()
                    raise PressureVesselLimitError(
                        'Pressure vessel limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {VESSELS_TABLE}'
                        ' WHERE tenant_id=? AND vessel_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise PressureVesselConflictError(
                            'Pressure vessel already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {VESSELS_TABLE}('
                    'tenant_id, vessel_id, asset_label, asset_key,'
                    ' vessel_type_label, vessel_type_key, site_label,'
                    ' site_key, design_pressure_value, pressure_unit_label,'
                    ' pressure_unit_key, inspection_due_date, warning_days,'
                    ' status, created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, asset_display, asset_key,
                        type_display, type_key, site_display, site_key,
                        pressure_text, unit_display, unit_key, due_iso,
                        warning_days, 'in_service', at_iso, actor, at_iso,
                        actor, at_iso, 1,
                    ),
                )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'asset_label': asset_display,
                        'vessel_type_label': type_display,
                        'site_label': site_display,
                        'design_pressure_value': pressure_text,
                        'pressure_unit_label': unit_display,
                        'inspection_due_date': due_iso,
                        'warning_days': warning_days,
                        'status': 'in_service',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise PressureVesselStorageError(
                        'Pressure vessel registry storage unavailable')
                self._db.commit()
            except PressureVesselError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            return self._public(row, moment)

    def get_vessel(self, tenant_id, vessel_id, *, at=None):
        """Return one own-tenant public vessel or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        vessel_id = _clean_vessel_id(vessel_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, vessel_id)
            return None if row is None else self._public(row, moment)

    def set_status(self, tenant_id, vessel_id, status, *, actor=None, at=None):
        """Apply one idempotent or legal pressure vessel status transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        vessel_id = _clean_vessel_id(vessel_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, vessel_id)
                if row is None:
                    self._rollback_quietly()
                    raise PressureVesselNotFoundError(
                        'Pressure vessel not found')
                current = row['status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row, moment)
                if current == 'retired':
                    self._rollback_quietly()
                    raise PressureVesselStateError(
                        'Retired pressure vessel cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise PressureVesselStateError(
                        'Invalid pressure vessel status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    at_iso if status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    at_iso if status == 'retired' else row['retired_at'])
                self._db.execute(
                    f'UPDATE {VESSELS_TABLE} SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND vessel_id=? AND status=?',
                    (status, revision, at_iso, actor, at_iso, quarantined_at,
                     retired_at, tenant_id, vessel_id, current))
                self._append_event_locked(
                    tenant_id, vessel_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, vessel_id)
                if updated is None:
                    raise PressureVesselStorageError(
                        'Pressure vessel registry storage unavailable')
                self._db.commit()
            except PressureVesselError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            return self._public(updated, moment)

    def quarantine_vessel(self, tenant_id, vessel_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, vessel_id, 'quarantined', actor=actor, at=at)

    def reinstate_vessel(self, tenant_id, vessel_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, vessel_id, 'in_service', actor=actor, at=at)

    return_to_service = reinstate_vessel

    def retire_vessel(self, tenant_id, vessel_id, *, actor=None, at=None):
        return self.set_status(
            tenant_id, vessel_id, 'retired', actor=actor, at=at)

    def _query_filters(self, tenant_id, *, status, vessel_type_label,
                       site_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if vessel_type_label is not None:
            _display, type_key = _clean_label(
                vessel_type_label, 'vessel_type_label')
            clauses.append('vessel_type_key=?')
            params.append(type_key)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        return clauses, params

    def list_vessels(self, tenant_id, *, status=None, vessel_type_label=None,
                     site_label=None, due=None, overdue=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant vessels deterministically with computed due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, vessel_type_label=vessel_type_label,
            site_label=site_label)
        query = (
            f'SELECT * FROM {VESSELS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, vessel_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items
                         if item['is_due'] is due]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    def list_due_vessels(self, tenant_id, *, include_overdue=True,
                         status=None, vessel_type_label=None, site_label=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active own-tenant vessels in warning window or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(
            include_overdue, 'include_overdue')
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, vessel_type_label=vessel_type_label,
            site_label=site_label)
        query = (
            f'SELECT * FROM {VESSELS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            selected = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])
            ]
            selected.sort(key=lambda item: (
                item['inspection_due_date'], item['vessel_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    def list_overdue_vessels(self, tenant_id, *, status=None,
                             vessel_type_label=None, site_label=None,
                             limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active overdue own-tenant vessels deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, vessel_type_label=vessel_type_label,
            site_label=site_label)
        query = (
            f'SELECT * FROM {VESSELS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            selected = []
            for row in rows:
                item = self._public(row, moment)
                if item['is_overdue']:
                    selected.append(item)
            selected.sort(key=lambda item: (
                item['inspection_due_date'], item['vessel_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    due_vessels = list_due_vessels
    inspection_due = list_due_vessels
    overdue_vessels = list_overdue_vessels

    def rollup_vessels(self, tenant_id, *, group_by='site', status=None,
                       vessel_type_label=None, site_label=None, due=None,
                       overdue=None, at=None):
        """Deterministically roll up own-tenant vessel counts by dimension."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        clauses, params = self._query_filters(
            tenant_id, status=status, vessel_type_label=vessel_type_label,
            site_label=site_label)
        query = (
            f'SELECT * FROM {VESSELS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, vessel_id ASC')
        key_column = {
            'site': 'site_key',
            'vessel_type': 'vessel_type_key',
            'status': 'status',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'vessel_type': 'vessel_type_label',
            'status': 'status',
        }[group_by]
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            groups = {}
            totals = {
                'vessels': 0, 'in_service': 0, 'quarantined': 0,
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
                        'vessel_count': 0,
                        'in_service_count': 0,
                        'quarantined_count': 0,
                        'retired_count': 0,
                        'in_warning_window_count': 0,
                        'due_count': 0,
                        'overdue_count': 0,
                    }
                    groups[key] = group
                group['vessel_count'] += 1
                group[f"{item['status']}_count"] += 1
                totals['vessels'] += 1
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
                'total_vessels': totals['vessels'],
                'in_service_count': totals['in_service'],
                'quarantined_count': totals['quarantined'],
                'retired_count': totals['retired'],
                'in_warning_window_count': totals['in_warning'],
                'due_count': totals['due'],
                'overdue_count': totals['overdue'],
            }

    def site_rollup(self, tenant_id, *, status=None, vessel_type_label=None,
                    site_label=None, due=None, overdue=None, at=None):
        return self.rollup_vessels(
            tenant_id, group_by='site', status=status,
            vessel_type_label=vessel_type_label, site_label=site_label,
            due=due, overdue=overdue, at=at)

    def type_rollup(self, tenant_id, *, status=None,
                    vessel_type_label=None, site_label=None, due=None,
                    overdue=None, at=None):
        return self.rollup_vessels(
            tenant_id, group_by='vessel_type', status=status,
            vessel_type_label=vessel_type_label, site_label=site_label,
            due=due, overdue=overdue, at=at)

    vessel_type_rollup = type_rollup

    def status_rollup(self, tenant_id, *, status=None,
                      vessel_type_label=None, site_label=None, due=None,
                      overdue=None, at=None):
        return self.rollup_vessels(
            tenant_id, group_by='status', status=status,
            vessel_type_label=vessel_type_label, site_label=site_label,
            due=due, overdue=overdue, at=at)

    def list_history(self, tenant_id, vessel_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only vessel events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if vessel_id is not None:
            clauses.append('vessel_id=?')
            params.append(_clean_vessel_id(vessel_id))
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
                raise PressureVesselStorageError(
                    'Pressure vessel registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    vessel_history = list_history


PressureVesselRegistry = PilotPressureVesselRegistry
PilotPressureVesselStore = PilotPressureVesselRegistry
PressureVesselStore = PilotPressureVesselRegistry

__all__ = [
    'VESSELS_TABLE',
    'EVENTS_TABLE',
    'VESSEL_ID_PREFIX',
    'VESSEL_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DUE_STATES',
    'MAX_DESIGN_PRESSURE',
    'MAX_DECIMAL_PLACES',
    'DEFAULT_WARNING_DAYS',
    'MAX_WARNING_DAYS',
    'DEFAULT_MAX_VESSELS_PER_TENANT',
    'HARD_MAX_VESSELS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_UNIT_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'PressureVesselError',
    'PressureVesselValidationError',
    'PressureVesselSecretError',
    'PressureVesselPIIError',
    'PressureVesselNotFoundError',
    'PressureVesselConflictError',
    'PressureVesselStateError',
    'PressureVesselLimitError',
    'PressureVesselStorageError',
    'PilotPressureVesselRegistry',
    'PressureVesselRegistry',
    'PilotPressureVesselStore',
    'PressureVesselStore',
]

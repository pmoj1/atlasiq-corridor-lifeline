"""Tenant-scoped pilot lifting equipment registry backend (A405, stdlib only).

Audit of related pilot inspection/asset/permit/vehicle/tank/maintenance modules
before this module (2026-12-22):
- ``pilot_inspections.py`` (A367) stores asset-inspection records with
  caller-supplied asset labels/kind, due/completed dates, pass/fail/conditional
  results and overdue queries; it has no lifting equipment registry (asset
  label, equipment-type/site labels, positive bounded rated capacity + unit,
  in-service/quarantined/retired status lifecycle, per-asset warning-days
  window, site/type/status rollups). Not duplicated here.
- ``pilot_permits.py`` (A373) stores permit type/subject labels with
  issued/expiry dates; ``pilot_vehicle_registry.py`` (A358) stores tanker/
  vehicle labels/capacity/compartments; ``pilot_tank_registry.py`` (A365)
  stores storage tanks with levels/capacity/lifecycle; none stores lifting
  equipment assets, rated capacity units, inspection-due warning windows or
  quarantine/retire lifecycle with site/type/status rollups.
- ``pilot_maintenance_jobs.py`` (A318) schedules jobs with intervals/backoff;
  ``pilot_maintenance_windows.py`` (A340) stores maintenance windows for
  availability calculations; neither is a lifting equipment asset registry.
  ``pilot_toolbox_talks.py`` (A398) stores safety briefing records, not
  equipment assets. Repo-wide grep found no lifting-equipment registry or
  ``pilot_lifting_equipment.py``, so this module adds ONE new standalone
  backend module + tests without editing ``mining_server.py``,
  ``scripts/atlasiq``, OpenAPI or any other lane's files.

Honesty boundary: records are **caller-supplied labels and values only**.
This module never contacts an inspection body, certification authority,
load-test provider, equipment telematics/sensor feed or external register,
performs no real inspection/certification verification and makes no external
calls. Every public record carries ``caller_supplied_only=True``,
``real_inspection_verified=False``, ``live_equipment_integration=False``, the
fixed ``caller_supplied_notice`` and ``external_calls=0``. Site/type/asset/
unit labels are bounded secret/PII-free labels; no personal/customer/contact/
price/cost/currency/certificate/serial/free-text/secret columns exist.
Synthetic tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``EQUIPMENT_TABLE='pilot_lifting_equipment'``,
  ``EVENTS_TABLE='pilot_lifting_equipment_events'``,
  ``EQUIPMENT_ID_PREFIX='lft_'``,
  ``EQUIPMENT_ID_PATTERN=r'^lft_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','quarantined','retired')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``GROUP_BYS=('site','equipment_type','status')``,
  ``DUE_STATES=('not_due','due_soon','due_today','overdue')``,
  ``MAX_CAPACITY=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_DAYS=3650``,
  ``DEFAULT_MAX_EQUIPMENT_PER_TENANT=2000`` /
  ``HARD_MAX_EQUIPMENT_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotLiftingEquipmentRegistry(path, *, now=None, id_generator=None,
  max_equipment_per_tenant=2000)`` (aliases ``LiftingEquipmentRegistry``,
  ``PilotLiftingEquipmentStore``, ``LiftingEquipmentStore``) persists tables
  ``pilot_lifting_equipment`` and append-only
  ``pilot_lifting_equipment_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without a new database file. Equipment ids default ``lft_<24 lowercase
  hex>`` or optional ``id_generator(prefix)`` with bounded collision retry;
  explicit optional ``equipment_id`` must match the same pattern. Identity is
  scoped by ``(tenant_id, equipment_id)``; asset labels are unique per tenant
  after NFKC/whitespace/casefold keying; same ids/labels may exist in another
  tenant. Schema has no person/name/email/phone/address/customer/contact/
  price/cost/currency/secret/token/password/certificate/serial/authority/
  notes/device/feed columns.
- ``create_equipment(tenant_id, *, asset_label, equipment_type_label,
  site_label, rated_capacity_value, capacity_unit_label,
  inspection_due_date, warning_days=DEFAULT_WARNING_DAYS, actor=None,
  at=None, equipment_id=None, **extra)`` validates clean bounded tenant;
  non-empty bounded UTF-8/control-free secret/PII-free display labels
  ``asset_label``, ``equipment_type_label``, ``site_label`` (trimmed display;
  NFKC/whitespace/casefold keys) and ``capacity_unit_label`` (<=40 chars;
  caller-supplied unit label only — no conversion/validation against real
  standards); strictly positive bounded plain Decimal
  ``rated_capacity_value`` (Decimal/int/finite float/plain string, <=
  ``MAX_CAPACITY``, <=6 fractional decimal places, never bool/NaN/inf/
  non-positive); valid calendar date ``inspection_due_date`` (``date`` or
  strict ``YYYY-MM-DD``; ``datetime`` rejected); strict integer
  ``warning_days`` 0..3650 (not bool); actor (default ``system``;
  secret-like text stored ``[REDACTED]``); injected clock or explicit aware
  ``at``. Extra keyword fields (inspector/certificate/serial/registration/
  price/cost/currency/customer/contact/email/phone/address/authority/secret/
  token/notes/etc.) are rejected fixed ``'Unsupported fields are not
  accepted'``. Creates an immutable ``in_service`` asset at revision 1 with
  UTC created/updated/status_changed metadata, bounded per-tenant count,
  duplicate asset-label or explicit-id conflict ``'Lifting equipment already
  exists'``, and appends one ``created`` event atomically; failures write
  neither record nor event.
- Computed inspection-due flags on every read/mutation use the injected clock
  or explicit aware ``at``'s UTC calendar date (``today``) and the stored
  ``inspection_due_date``/``warning_days``:
    * ``days_until_due = (inspection_due_date - today).days`` (negative when
      overdue);
    * ``is_overdue = today > inspection_due_date`` (strictly after due date;
      due date itself is not overdue);
    * ``is_due_today = days_until_due == 0``;
    * ``is_due_soon = not is_overdue and days_until_due <= warning_days``
      (inclusive warning window including due today; ``warning_days=0`` covers
      today only);
    * ``is_due_or_overdue = is_overdue or is_due_soon``;
    * ``due_state`` in ``('not_due','due_soon','due_today','overdue')`` with
      precedence overdue, due_today, due_soon, not_due.
  Public equipment keys: ``equipment_id``, ``tenant_id``, ``asset_label``,
  ``equipment_type_label``, ``site_label``, ``rated_capacity_value``,
  ``capacity_unit_label``, ``inspection_due_date``, ``warning_days``,
  ``status``, ``is_in_service``, ``is_quarantined``, ``is_retired``,
  ``days_until_due``, ``is_overdue``, ``is_due_today``, ``is_due_soon``,
  ``is_due_or_overdue``, ``due_state``, ``evaluated_at``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``quarantined_at``, ``retired_at``, ``revision``,
  ``record_source='caller_supplied_synthetic'``, ``caller_supplied_only=True``,
  ``real_inspection_verified=False``, ``live_equipment_integration=False``,
  fixed ``caller_supplied_notice`` and ``external_calls=0``.
- ``set_status(tenant_id, equipment_id, status, *, actor=None, at=None)``
  plus convenience wrappers ``quarantine_equipment``,
  ``reinstate_equipment`` (alias ``return_to_service``) and
  ``retire_equipment`` validate target status in ``STATUSES`` and apply only
  legal transitions: in_service -> quarantined/retired, quarantined ->
  in_service/retired; retired is terminal. Same raw status is an idempotent
  no-op returning the current public record unchanged with no new
  event/revision/timestamp churn; retired or illegal transitions raise
  ``LiftingEquipmentStateError`` with fixed controlled-status messages.
  Legal changes increment revision, update updated/status_changed metadata,
  set ``quarantined_at`` or ``retired_at`` when entering those states
  (preserving earlier timestamps), and append one ``status_changed`` event
  atomically. Missing/foreign ids raise generic
  ``LiftingEquipmentNotFoundError('Lifting equipment not found')``.
- Reads: ``get_equipment(tenant_id, equipment_id, *, at=None)`` returns one
  own-tenant public equipment record evaluated at clock/``at`` or None for
  missing/foreign ids. ``list_equipment(tenant_id, *, status=None,
  equipment_type_label=None, site_label=None, due=None, limit=200, offset=0,
  at=None)`` returns ``{'items','count','evaluated_at'}`` ordered
  deterministically ``created_at DESC, equipment_id ASC`` with validated
  status/boolean ``due`` (filters ``is_due_or_overdue``)/normalized label
  filters and strict bounded pagination. ``list_due_equipment(tenant_id, *,
  overdue_only=False, include_retired=False, site_label=None,
  equipment_type_label=None, limit=200, offset=0, at=None)`` (aliases
  ``due_equipment``/``inspection_due``) lists due-soon-or-overdue own-tenant
  equipment (overdue only when ``overdue_only=True``), excluding retired
  unless ``include_retired=True``, ordered ``(days_until_due ASC,
  equipment_id ASC)`` with strict bounded pagination; ``list_overdue_equipment``
  is a convenience wrapper with ``overdue_only=True``.
- Deterministic rollups: ``rollup_equipment(tenant_id, *, group_by='site',
  status=None, equipment_type_label=None, site_label=None, due=None,
  at=None)`` validates ``group_by`` in ``site``/``equipment_type``/``status``
  and optional same filters, groups own-tenant records by normalized key
  (display label deterministically from earliest created/id record), sorted
  by ``group_key``; each group has ``group_key``, ``label``,
  ``equipment_count``, ``in_service_count``, ``quarantined_count``,
  ``retired_count``, ``due_soon_count``, ``overdue_count``, ``due_count``;
  overall result has ``tenant_id``, ``evaluated_at``, ``group_by``,
  ``groups``, ``group_count``, ``total_equipment``, ``in_service_count``,
  ``quarantined_count``, ``retired_count``, ``due_soon_count``,
  ``overdue_count``, ``due_count``. Wrappers ``site_rollup``,
  ``type_rollup`` and ``status_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, equipment_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``equipment_history``) returns chronological own-tenant append-only rows
  with fixed keys ``event_id``, ``tenant_id``, ``equipment_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural created/status detail only;
  no secrets/raw input echo). Records are retained: no delete/update method
  exists; SQLite triggers reject equipment DELETE and immutable-field/status/
  revision updates except legal status transitions, and reject event
  UPDATE/DELETE.
- All validation/secret/PII/notfound/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free messages with status/code
  attributes and never echo raw inputs, labels, capacity values, dates, ids,
  timestamps or paths. No network, email, buyer/supplier contact, inspection/
  certification lookup, load-test device, telemetry feed, payment, provider,
  deployment, background thread or external action occurs. Synthetic local
  fixtures only. **NOT YET READY FOR PILOTS** retained.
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

EQUIPMENT_TABLE = 'pilot_lifting_equipment'
EVENTS_TABLE = 'pilot_lifting_equipment_events'
EQUIPMENT_ID_PREFIX = 'lft_'
EQUIPMENT_ID_PATTERN = r'^lft_[0-9a-f]{24}$'
STATUSES = ('in_service', 'quarantined', 'retired')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('site', 'equipment_type', 'status')
DUE_STATES = ('not_due', 'due_soon', 'due_today', 'overdue')
MAX_CAPACITY = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_DAYS = 3650
DEFAULT_MAX_EQUIPMENT_PER_TENANT = 2000
HARD_MAX_EQUIPMENT_PER_TENANT = 5000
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
    'Caller-supplied lifting equipment labels, capacity values and inspection-'
    'due dates only; not a real inspection, certification, load test, '
    'authority compliance or regulatory record.'
)

_EQUIPMENT_ID_RE = re.compile(EQUIPMENT_ID_PATTERN)
_UNSIGNED_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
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
CREATE TABLE IF NOT EXISTS pilot_lifting_equipment (
    tenant_id TEXT NOT NULL,
    equipment_id TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    asset_key TEXT NOT NULL,
    equipment_type_label TEXT NOT NULL,
    equipment_type_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    rated_capacity_value TEXT NOT NULL,
    capacity_unit_label TEXT NOT NULL,
    capacity_unit_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_days INTEGER NOT NULL CHECK(warning_days BETWEEN 0 AND 3650),
    raw_status TEXT NOT NULL CHECK(
        raw_status IN ('in_service','quarantined','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    quarantined_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, equipment_id),
    UNIQUE(tenant_id, asset_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_lifting_equipment_tenant_created
    ON pilot_lifting_equipment(tenant_id, created_at DESC, equipment_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_lifting_equipment_tenant_filters
    ON pilot_lifting_equipment(
        tenant_id, raw_status, site_key, equipment_type_key,
        inspection_due_date);
CREATE TABLE IF NOT EXISTS pilot_lifting_equipment_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    equipment_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_lifting_equipment_events_tenant
    ON pilot_lifting_equipment_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_lifting_equipment_no_delete
    BEFORE DELETE ON pilot_lifting_equipment
    BEGIN SELECT RAISE(ABORT, 'pilot lifting equipment records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_lifting_equipment_immutable
    BEFORE UPDATE ON pilot_lifting_equipment
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.equipment_id IS NOT OLD.equipment_id
      OR NEW.asset_label IS NOT OLD.asset_label
      OR NEW.asset_key IS NOT OLD.asset_key
      OR NEW.equipment_type_label IS NOT OLD.equipment_type_label
      OR NEW.equipment_type_key IS NOT OLD.equipment_type_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.rated_capacity_value IS NOT OLD.rated_capacity_value
      OR NEW.capacity_unit_label IS NOT OLD.capacity_unit_label
      OR NEW.capacity_unit_key IS NOT OLD.capacity_unit_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_days IS NOT OLD.warning_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot lifting equipment immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_lifting_equipment_status_transition
    BEFORE UPDATE OF raw_status ON pilot_lifting_equipment
    WHEN NOT (
        (OLD.raw_status = 'in_service'
         AND NEW.raw_status IN ('quarantined','retired'))
        OR (OLD.raw_status = 'quarantined'
            AND NEW.raw_status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot lifting equipment invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_lifting_equipment_events_no_update
    BEFORE UPDATE ON pilot_lifting_equipment_events
    BEGIN SELECT RAISE(ABORT, 'pilot lifting equipment events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_lifting_equipment_events_no_delete
    BEFORE DELETE ON pilot_lifting_equipment_events
    BEGIN SELECT RAISE(ABORT, 'pilot lifting equipment events are append-only'); END;
"""


class LiftingEquipmentError(ValueError):
    """Fixed, secret-free lifting equipment error base."""

    status = 400
    code = 'lifting_equipment_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


LiftingError = LiftingEquipmentError


class LiftingEquipmentValidationError(LiftingEquipmentError):
    status = 422
    code = 'lifting_equipment_validation_error'


class LiftingEquipmentSecretError(LiftingEquipmentValidationError):
    code = 'lifting_equipment_secret_error'


class LiftingEquipmentPIIError(LiftingEquipmentValidationError):
    code = 'lifting_equipment_pii_error'


class LiftingEquipmentNotFoundError(LiftingEquipmentError):
    status = 404
    code = 'lifting_equipment_not_found'


class LiftingEquipmentConflictError(LiftingEquipmentError):
    status = 409
    code = 'lifting_equipment_conflict'


class LiftingEquipmentStateError(LiftingEquipmentError):
    status = 409
    code = 'lifting_equipment_state_error'


class LiftingEquipmentLimitError(LiftingEquipmentError):
    status = 409
    code = 'lifting_equipment_limit_reached'


class LiftingEquipmentStorageError(LiftingEquipmentError):
    status = 503
    code = 'lifting_equipment_storage_unavailable'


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
        raise LiftingEquipmentValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise LiftingEquipmentSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise LiftingEquipmentValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise LiftingEquipmentValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise LiftingEquipmentValidationError(label + ' is required')
    if _SECRET_TEXT.search(cleaned):
        raise LiftingEquipmentSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise LiftingEquipmentPIIError(label + ' must not contain personal data')
    if len(cleaned) > max_chars:
        raise LiftingEquipmentValidationError(
            f'{label} must be at most {max_chars} characters')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise LiftingEquipmentValidationError(label + ' is invalid')
    return cleaned, key


def _clean_equipment_id(value):
    if not isinstance(value, str) or _EQUIPMENT_ID_RE.fullmatch(value) is None:
        raise LiftingEquipmentValidationError('equipment_id is invalid')
    return value


def _clean_date(value):
    message = 'inspection_due_date must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise LiftingEquipmentValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise LiftingEquipmentValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise LiftingEquipmentValidationError(message) from None


def _clean_warning_days(value):
    if (type(value) is not int or not 0 <= value <= MAX_WARNING_DAYS):
        raise LiftingEquipmentValidationError(
            f'warning_days must be an integer from 0 to {MAX_WARNING_DAYS}')
    return value


def _format_decimal(parsed):
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    return text


def _canonical_capacity(value):
    label = 'rated_capacity_value'
    if isinstance(value, bool) or value is None:
        raise LiftingEquipmentValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise LiftingEquipmentValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if (not value or value != value.strip() or len(value) > 80
                or _UNSIGNED_DECIMAL_RE.fullmatch(value) is None):
            raise LiftingEquipmentValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise LiftingEquipmentValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise LiftingEquipmentValidationError(
            label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise LiftingEquipmentValidationError(
            label + ' must be a finite bounded decimal')
    if parsed <= 0:
        raise LiftingEquipmentValidationError(
            label + ' must be greater than zero')
    if parsed > MAX_CAPACITY:
        raise LiftingEquipmentValidationError(
            label + ' exceeds the configured bound')
    text = _format_decimal(parsed)
    parts = text.split('.', 1)
    if len(parts) == 2 and len(parts[1]) > MAX_DECIMAL_PLACES:
        raise LiftingEquipmentValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise LiftingEquipmentValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise LiftingEquipmentValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise LiftingEquipmentValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise LiftingEquipmentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise LiftingEquipmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise LiftingEquipmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise LiftingEquipmentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise LiftingEquipmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise LiftingEquipmentValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise LiftingEquipmentValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise LiftingEquipmentValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise LiftingEquipmentValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise LiftingEquipmentValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise LiftingEquipmentValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise LiftingEquipmentValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise LiftingEquipmentValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotLiftingEquipmentRegistry:
    """Private SQLite-backed tenant lifting equipment registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_equipment_per_tenant=DEFAULT_MAX_EQUIPMENT_PER_TENANT):
        if now is not None and not callable(now):
            raise LiftingEquipmentValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise LiftingEquipmentValidationError(
                'id_generator must be callable')
        if (type(max_equipment_per_tenant) is not int
                or not 1 <= max_equipment_per_tenant
                <= HARD_MAX_EQUIPMENT_PER_TENANT):
            raise LiftingEquipmentValidationError(
                'max_equipment_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_EQUIPMENT_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_equipment_per_tenant = max_equipment_per_tenant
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
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable') from None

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
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable')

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
            raise LiftingEquipmentValidationError(
                'Lifting equipment registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Lifting equipment registry clock')
        except LiftingEquipmentValidationError:
            raise LiftingEquipmentValidationError(
                'Lifting equipment registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = EQUIPMENT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(EQUIPMENT_ID_PREFIX)
                except Exception:
                    raise LiftingEquipmentValidationError(
                        'Lifting equipment id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _EQUIPMENT_ID_RE.fullmatch(candidate) is None):
                    raise LiftingEquipmentValidationError(
                        'Lifting equipment id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {EQUIPMENT_TABLE}'
                ' WHERE tenant_id=? AND equipment_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise LiftingEquipmentStorageError(
            'Could not allocate lifting equipment id')

    def _fetch_locked(self, tenant_id, equipment_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {EQUIPMENT_TABLE}'
                ' WHERE tenant_id=? AND equipment_id=?',
                (tenant_id, equipment_id)).fetchone()
        except sqlite3.Error:
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable') from None

    @staticmethod
    def _public(row, today, instant_iso):
        try:
            due_date = Date.fromisoformat(row['inspection_due_date'])
        except (TypeError, ValueError):
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable') from None
        days_until_due = (due_date - today).days
        is_overdue = today > due_date
        is_due_today = days_until_due == 0
        warning_days = int(row['warning_days'])
        is_due_soon = (not is_overdue) and days_until_due <= warning_days
        is_due_or_overdue = is_overdue or is_due_soon
        if is_overdue:
            due_state = 'overdue'
        elif is_due_today:
            due_state = 'due_today'
        elif is_due_soon:
            due_state = 'due_soon'
        else:
            due_state = 'not_due'
        status = row['raw_status']
        return {
            'equipment_id': row['equipment_id'],
            'tenant_id': row['tenant_id'],
            'asset_label': row['asset_label'],
            'equipment_type_label': row['equipment_type_label'],
            'site_label': row['site_label'],
            'rated_capacity_value': row['rated_capacity_value'],
            'capacity_unit_label': row['capacity_unit_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_days': warning_days,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
            'is_retired': status == 'retired',
            'days_until_due': days_until_due,
            'is_overdue': is_overdue,
            'is_due_today': is_due_today,
            'is_due_soon': is_due_soon,
            'is_due_or_overdue': is_due_or_overdue,
            'due_state': due_state,
            'evaluated_at': instant_iso,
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
            'real_inspection_verified': False,
            'live_equipment_integration': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'equipment_id': row['equipment_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, equipment_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, equipment_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, equipment_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise LiftingEquipmentStorageError(
                'Lifting equipment registry storage unavailable') from None

    def create_equipment(
            self, tenant_id, *, asset_label, equipment_type_label, site_label,
            rated_capacity_value, capacity_unit_label, inspection_due_date,
            warning_days=DEFAULT_WARNING_DAYS, actor=None, at=None,
            equipment_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant equipment record."""
        if extra:
            raise LiftingEquipmentValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_display, asset_key = _clean_label(asset_label, 'asset_label')
        type_display, type_key = _clean_label(
            equipment_type_label, 'equipment_type_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        capacity_text = _canonical_capacity(rated_capacity_value)
        unit_display, unit_key = _clean_label(
            capacity_unit_label, 'capacity_unit_label', MAX_UNIT_LABEL_CHARS)
        due_date = _clean_date(inspection_due_date)
        due_iso = due_date.isoformat()
        warning_days = _clean_warning_days(warning_days)
        actor = _clean_actor(actor)
        explicit_id = (
            None if equipment_id is None
            else _clean_equipment_id(equipment_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {EQUIPMENT_TABLE}'
                    ' WHERE tenant_id=? AND asset_key=?',
                    (tenant_id, asset_key)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise LiftingEquipmentConflictError(
                        'Lifting equipment already exists')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {EQUIPMENT_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_equipment_per_tenant:
                    self._rollback_quietly()
                    raise LiftingEquipmentLimitError(
                        'Lifting equipment limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {EQUIPMENT_TABLE}'
                        ' WHERE tenant_id=? AND equipment_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise LiftingEquipmentConflictError(
                            'Lifting equipment already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {EQUIPMENT_TABLE}('
                    'tenant_id, equipment_id, asset_label, asset_key,'
                    ' equipment_type_label, equipment_type_key, site_label,'
                    ' site_key, rated_capacity_value, capacity_unit_label,'
                    ' capacity_unit_key, inspection_due_date, warning_days,'
                    ' raw_status, created_at, created_by, updated_at,'
                    ' updated_by, status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, asset_display, asset_key,
                     type_display, type_key, site_display, site_key,
                     capacity_text, unit_display, unit_key, due_iso,
                     warning_days, 'in_service', at_iso, actor, at_iso, actor,
                     at_iso, 1))
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'asset_label': asset_display,
                        'equipment_type_label': type_display,
                        'site_label': site_display,
                        'rated_capacity_value': capacity_text,
                        'capacity_unit_label': unit_display,
                        'inspection_due_date': due_iso,
                        'warning_days': warning_days,
                        'raw_status': 'in_service',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except LiftingEquipmentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            if row is None:
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable')
            return self._public(row, moment.date(), at_iso)

    def get_equipment(self, tenant_id, equipment_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        equipment_id = _clean_equipment_id(equipment_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            row = self._fetch_locked(tenant_id, equipment_id)
            if row is None:
                return None
            return self._public(row, moment.date(), _iso(moment))

    def _query_filters(self, tenant_id, *, status, equipment_type_label,
                       site_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('raw_status=?')
            params.append(status)
        if equipment_type_label is not None:
            _display, type_key = _clean_label(
                equipment_type_label, 'equipment_type_label')
            clauses.append('equipment_type_key=?')
            params.append(type_key)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        return clauses, params

    def list_equipment(self, tenant_id, *, status=None,
                       equipment_type_label=None, site_label=None, due=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant equipment deterministically with computed due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None and type(due) is not bool:
            raise LiftingEquipmentValidationError('due must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status,
            equipment_type_label=equipment_type_label, site_label=site_label)
        query = (
            f'SELECT * FROM {EQUIPMENT_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, equipment_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            today = moment.date()
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            items = [self._public(row, today, instant_iso) for row in rows]
            if due is not None:
                items = [item for item in items
                         if item['is_due_or_overdue'] is due]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': instant_iso}

    def list_due_equipment(self, tenant_id, *, overdue_only=False,
                           include_retired=False, site_label=None,
                           equipment_type_label=None,
                           limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List due-soon/overdue own-tenant equipment deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(overdue_only) is not bool:
            raise LiftingEquipmentValidationError(
                'overdue_only must be a boolean')
        if type(include_retired) is not bool:
            raise LiftingEquipmentValidationError(
                'include_retired must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=None,
            equipment_type_label=equipment_type_label, site_label=site_label)
        query = (
            f'SELECT * FROM {EQUIPMENT_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            today = moment.date()
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            items = [self._public(row, today, instant_iso) for row in rows]
            selected = []
            for item in items:
                if not include_retired and item['is_retired']:
                    continue
                if overdue_only:
                    if not item['is_overdue']:
                        continue
                elif not item['is_due_or_overdue']:
                    continue
                selected.append(item)
            selected.sort(key=lambda item: (
                item['days_until_due'], item['equipment_id']))
            page = selected[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': instant_iso}

    def list_overdue_equipment(self, tenant_id, **kwargs):
        kwargs['overdue_only'] = True
        return self.list_due_equipment(tenant_id, **kwargs)

    due_equipment = list_due_equipment
    inspection_due = list_due_equipment

    def set_status(self, tenant_id, equipment_id, status, *, actor=None,
                   at=None):
        """Apply one idempotent or legal equipment status transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        equipment_id = _clean_equipment_id(equipment_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_instant(at)
                today = moment.date()
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, equipment_id)
                if row is None:
                    self._rollback_quietly()
                    raise LiftingEquipmentNotFoundError(
                        'Lifting equipment not found')
                current = row['raw_status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row, today, at_iso)
                if current == 'retired':
                    self._rollback_quietly()
                    raise LiftingEquipmentStateError(
                        'Retired lifting equipment cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise LiftingEquipmentStateError(
                        'Invalid lifting equipment status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    at_iso if status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    at_iso if status == 'retired' else row['retired_at'])
                self._db.execute(
                    f'UPDATE {EQUIPMENT_TABLE} SET raw_status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND equipment_id=? AND raw_status=?',
                    (status, revision, at_iso, actor, at_iso,
                     quarantined_at, retired_at, tenant_id, equipment_id,
                     current))
                self._append_event_locked(
                    tenant_id, equipment_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, equipment_id)
                self._db.commit()
            except LiftingEquipmentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            if updated is None:
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable')
            return self._public(updated, today, at_iso)

    def quarantine_equipment(self, tenant_id, equipment_id, *, actor=None,
                             at=None):
        return self.set_status(
            tenant_id, equipment_id, 'quarantined', actor=actor, at=at)

    def reinstate_equipment(self, tenant_id, equipment_id, *, actor=None,
                            at=None):
        return self.set_status(
            tenant_id, equipment_id, 'in_service', actor=actor, at=at)

    return_to_service = reinstate_equipment

    def retire_equipment(self, tenant_id, equipment_id, *, actor=None,
                         at=None):
        return self.set_status(
            tenant_id, equipment_id, 'retired', actor=actor, at=at)

    def rollup_equipment(self, tenant_id, *, group_by='site', status=None,
                         equipment_type_label=None, site_label=None,
                         due=None, at=None):
        """Deterministically roll up own-tenant equipment counts/status/due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None and type(due) is not bool:
            raise LiftingEquipmentValidationError('due must be a boolean')
        clauses, params = self._query_filters(
            tenant_id, status=status,
            equipment_type_label=equipment_type_label, site_label=site_label)
        query = (
            f'SELECT * FROM {EQUIPMENT_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, equipment_id ASC')
        key_column = {
            'site': 'site_key',
            'equipment_type': 'equipment_type_key',
            'status': 'raw_status',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'equipment_type': 'equipment_type_label',
            'status': 'raw_status',
        }[group_by]
        with self._lock:
            self._require_open()
            moment = self._resolve_instant(at)
            today = moment.date()
            instant_iso = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            groups = {}
            totals = {
                'equipment': 0, 'in_service': 0, 'quarantined': 0,
                'retired': 0, 'due_soon': 0, 'overdue': 0, 'due': 0,
            }
            combined = []
            for row in rows:
                item = self._public(row, today, instant_iso)
                if due is not None and item['is_due_or_overdue'] is not due:
                    continue
                combined.append((row[key_column], row[label_column], item))
            for key, label, item in combined:
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': label,
                        'equipment_count': 0,
                        'in_service_count': 0,
                        'quarantined_count': 0,
                        'retired_count': 0,
                        'due_soon_count': 0,
                        'overdue_count': 0,
                        'due_count': 0,
                    }
                    groups[key] = group
                group['equipment_count'] += 1
                group[f'{item["status"]}_count'] += 1
                if item['is_due_soon']:
                    group['due_soon_count'] += 1
                if item['is_overdue']:
                    group['overdue_count'] += 1
                if item['is_due_or_overdue']:
                    group['due_count'] += 1
                totals['equipment'] += 1
                totals[item['status']] += 1
                if item['is_due_soon']:
                    totals['due_soon'] += 1
                if item['is_overdue']:
                    totals['overdue'] += 1
                if item['is_due_or_overdue']:
                    totals['due'] += 1
            public_groups = [groups[key] for key in sorted(groups)]
            return {
                'tenant_id': tenant_id,
                'evaluated_at': instant_iso,
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_equipment': totals['equipment'],
                'in_service_count': totals['in_service'],
                'quarantined_count': totals['quarantined'],
                'retired_count': totals['retired'],
                'due_soon_count': totals['due_soon'],
                'overdue_count': totals['overdue'],
                'due_count': totals['due'],
            }

    def site_rollup(self, tenant_id, *, status=None,
                    equipment_type_label=None, site_label=None, due=None,
                    at=None):
        return self.rollup_equipment(
            tenant_id, group_by='site', status=status,
            equipment_type_label=equipment_type_label, site_label=site_label,
            due=due, at=at)

    def type_rollup(self, tenant_id, *, status=None,
                    equipment_type_label=None, site_label=None, due=None,
                    at=None):
        return self.rollup_equipment(
            tenant_id, group_by='equipment_type', status=status,
            equipment_type_label=equipment_type_label, site_label=site_label,
            due=due, at=at)

    def status_rollup(self, tenant_id, *, status=None,
                      equipment_type_label=None, site_label=None, due=None,
                      at=None):
        return self.rollup_equipment(
            tenant_id, group_by='status', status=status,
            equipment_type_label=equipment_type_label, site_label=site_label,
            due=due, at=at)

    def list_history(self, tenant_id, equipment_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only equipment events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if equipment_id is not None:
            clauses.append('equipment_id=?')
            params.append(_clean_equipment_id(equipment_id))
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
                raise LiftingEquipmentStorageError(
                    'Lifting equipment registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    equipment_history = list_history


LiftingEquipmentRegistry = PilotLiftingEquipmentRegistry
PilotLiftingEquipmentStore = PilotLiftingEquipmentRegistry
LiftingEquipmentStore = PilotLiftingEquipmentRegistry

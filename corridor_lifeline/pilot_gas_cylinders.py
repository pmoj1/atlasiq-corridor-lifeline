"""Tenant-scoped pilot gas cylinder registry backend (A427, stdlib only).

Audit of related pilot equipment/asset/gas modules before adding this module
(2026-12-22):
- ``pilot_gas_detectors.py`` (A414) stores detector labels, calibration-due
  dates, warning windows, in-service/quarantined/retired lifecycle and due/
  rollups for gas detectors; it has no gas cylinder records, gas-type labels,
  cylinder test-due dates or cylinder rollups. Not duplicated here.
- ``pilot_pressure_vessels.py`` (A412), ``pilot_spill_kits.py`` (A418),
  ``pilot_fire_equipment.py`` (A399), ``pilot_lifting_equipment.py`` (A405),
  ``pilot_first_aid_kits.py`` (A419), ``pilot_emergency_showers.py`` (A420),
  ``pilot_anchor_points.py`` (A421), ``pilot_safety_harnesses.py`` (A422) and
  ``pilot_inspections.py`` (A367) cover other equipment/vessel/kit assets and
  inspections. None stores gas cylinders with cylinder/site/gas-type/location
  labels, test-due date, warning window days and lifecycle/rollups.
- ``pilot_dangerous_goods.py`` (A389) stores dangerous-goods declaration
  metadata; ``pilot_waste_manifests.py`` (A395) stores waste labels/quantities;
  ``pilot_sds_registry.py`` (A425) stores SDS record labels/dates; storage
  tanks/cold-chain/monitoring modules cover other domains. Repo-wide grep found
  no gas-cylinder registry or ``corridor_lifeline/pilot_gas_cylinders.py`` /
  ``tests/test_pilot_gas_cylinders.py``; both paths were free on origin. No
  existing capability was duplicated or edited.

Honesty boundary (caller-supplied labels/values/dates only; no real
inspection, hydrostatic test, certification, safety/compliance or regulatory
claim):
- Every record is synthetic caller-supplied operational metadata only.
  ``cylinder_label``, ``site_label``, ``gas_type_label`` and optional
  ``location_label`` are opaque bounded display/filter labels, not verified
  cylinders, gases, sites, locations, pressure ratings, quantities or
  regulatory identifiers. ``test_due_date`` (also exposed as
  ``inspection_due_date`` alias) is a caller-supplied local calendar date used
  only for deterministic due/overdue flags/queries. No inspection, hydrostatic
  test, certification, filling/transport/storage safety determination or
  compliance assessment occurs.
- Every public record carries ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``inspection_performed=False``,
  ``hydrostatic_test_performed=False``, ``certification_claimed=False``,
  ``safety_compliance_claimed=False``, ``regulatory_compliance_claimed=False``,
  fixed ``caller_supplied_notice`` and ``external_calls=0``. No customer,
  contact, email, phone, address, licence, price, cost, currency, quantity,
  pressure rating, free-text note, serial or secret fields exist. **NOT YET
  READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``CYLINDERS_TABLE='pilot_gas_cylinders'``,
  ``EVENTS_TABLE='pilot_gas_cylinder_events'``,
  ``CYLINDER_ID_PREFIX='gcy_'``,
  ``CYLINDER_ID_PATTERN=r'^gcy_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','quarantined','retired')``,
  ``ACTIVE_STATUSES=('in_service','quarantined')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``GROUP_BYS=('site','gas_type','status')``,
  ``DUE_STATES=('inactive','not_due','due_soon','due_today','overdue')``,
  ``DEFAULT_WARNING_WINDOW_DAYS=30``,
  ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_CYLINDERS_PER_TENANT=2000`` /
  ``HARD_MAX_CYLINDERS_PER_TENANT=5000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotGasCylinderRegistry(path, *, now=None, id_generator=None,
  max_cylinders_per_tenant=2000)`` (aliases ``GasCylinderRegistry``,
  ``PilotGasCylinderStore``, ``GasCylinderStore``) uses private SQLite tables
  ``pilot_gas_cylinders`` and append-only ``pilot_gas_cylinder_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager/idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or existing private ``pilot.sqlite3`` path for
  future coordinated wiring so backup/restore snapshots include both tables
  without another DB file. Cylinder ids default ``gcy_<24 lowercase hex>`` or
  optional deterministic ``id_generator(prefix)`` with 8-attempt collision
  retry; optional explicit ``cylinder_id`` must match the same pattern.
  Identity is scoped by ``(tenant_id, cylinder_id)``; same ids/labels may exist
  independently across tenants. Schema has no customer/contact/email/phone/
  address/person/licence/price/cost/currency/serial/notes/pressure-rating/
  quantity/device/feed/secret columns.
- ``create_cylinder(tenant_id, *, cylinder_label, site_label, gas_type_label,
  test_due_date=None, inspection_due_date=None, location_label=None,
  warning_window_days=DEFAULT_WARNING_WINDOW_DAYS, actor=None, at=None,
  cylinder_id=None, **extra)`` rejects unsupported extra fields fixed
  ``'Unsupported fields are not accepted'``; validates clean bounded tenant;
  bounded UTF-8/control-free secret/PII-free opaque labels
  ``cylinder_label``/``site_label``/``gas_type_label`` (<=160 chars; NFKC/
  whitespace/casefold filter keys) and optional ``location_label`` (None
  allowed; same validation when supplied); exactly one of ``test_due_date``
  or its alias ``inspection_due_date`` must be supplied as a strict calendar
  date (date object or strict ``YYYY-MM-DD`` string; datetime rejected;
  supplying both or neither raises fixed validation error); integer
  ``warning_window_days`` 0..3650 (no bool/float/string; default 30); bounded
  actor (default ``system``; secret/PII-like text stored ``[REDACTED]``);
  injected clock or explicit aware UTC ``at``. Creates an immutable
  ``in_service`` revision-1 record with UTC created/updated/status-changed
  metadata, duplicate own-tenant explicit-id conflict ``'Gas cylinder already
  exists'``, transactional per-tenant cap and one ``created`` event atomically;
  failures write neither record nor event.
- Deterministic due evaluation on every read/mutation at one resolved aware
  UTC instant/calendar date (``evaluated_at``/``evaluated_date``):
  ``days_until_due = (test_due_date - evaluated_date).days``; active statuses
  are ``in_service``/``quarantined`` (``retired`` is inactive and reports
  ``is_active=False`` with all due/overdue flags False while retaining the
  integer ``days_until_due``):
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
  quarantined | retired`` and ``quarantined -> in_service | retired``;
  ``retired`` terminal. ``set_status(tenant_id, cylinder_id, status, *,
  actor=None, at=None)`` (alias ``update_status``) plus ``quarantine_cylinder``,
  ``reinstate_cylinder`` (alias ``return_to_service``) and ``retire_cylinder``
  validate target/actor/time; same current status is an idempotent no-op
  returning unchanged public record without event/revision/timestamp churn;
  retired/invalid transitions raise fixed ``GasCylinderStateError``; legal
  transitions increment revision, update updated/status-changed metadata and
  matching quarantined/retired timestamp preserving earlier timestamps, and
  append one ``status_changed`` event atomically. Missing/foreign ids raise
  generic ``GasCylinderNotFoundError('Gas cylinder not found')``. SQLite
  triggers reject DELETE and every UPDATE that is not a legal status
  transition preserving immutable identity/labels/test-due-date/window/created
  fields and requiring revision +1 and valid status metadata; event rows
  reject UPDATE/DELETE.
- Read-only queries: ``get_cylinder(tenant_id, cylinder_id, *, at=None)``
  (alias ``get_record``) returns one own-tenant public record or None
  (foreign/missing). ``list_cylinders(tenant_id, *, status=None,
  cylinder_label=None, site_label=None, gas_type_label=None,
  location_label=None, due=None, overdue=None, limit=200, offset=0,
  at=None)`` (alias ``list_records``) returns ``{'items','count',
  'evaluated_at','evaluated_date'}`` ordered ``created_at DESC,
  cylinder_id ASC`` with validated optional status/label filters,
  strict-boolean due/overdue filters and strict pagination (limit 1..500,
  offset 0..100000). ``due_cylinders(tenant_id, *, include_overdue=True,
  status=None, cylinder_label=None, site_label=None, gas_type_label=None,
  location_label=None, limit=200, offset=0, at=None)`` (aliases
  ``list_due_cylinders``/``test_due``) returns active warning-window records
  plus overdue records when ``include_overdue=True`` ordered
  ``test_due_date ASC, cylinder_id ASC`` with the same envelope.
  ``overdue_cylinders(tenant_id, *, status=None, cylinder_label=None,
  site_label=None, gas_type_label=None, location_label=None, limit=200,
  offset=0, at=None)`` (alias ``list_overdue_cylinders``) returns active
  overdue records ordered the same way.
- Deterministic rollups: ``rollup_cylinders(tenant_id, *, group_by='site',
  status=None, cylinder_label=None, site_label=None, gas_type_label=None,
  location_label=None, due=None, overdue=None, at=None)`` validates
  ``group_by`` in site/gas_type/status and optional filters, groups own-tenant
  records by normalized key (display label deterministically from earliest
  created/id record), sorted by ``group_key``; each group has ``group_key``,
  ``label``, ``cylinder_count``, ``in_service_count``, ``quarantined_count``,
  ``retired_count``, ``in_warning_window_count``, ``due_count`` and
  ``overdue_count``; overall result has ``tenant_id``, ``evaluated_at``,
  ``evaluated_date``, ``group_by``, ``groups``, ``group_count``,
  ``total_cylinders`` and the same status/due counts. Wrappers
  ``site_rollup``, ``gas_type_rollup`` (alias ``type_rollup``) and
  ``status_rollup`` delegate to the same computation.
- Audit history: ``list_history(tenant_id, cylinder_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``cylinder_history``/``gas_cylinder_history``) returns chronological
  own-tenant append-only rows with fixed keys ``event_id, tenant_id,
  cylinder_id, action, actor, at, detail`` (safe structural created/status
  detail only; no secrets/raw input echo) and strict filters/pagination.
- All validation/secret/PII/not-found/conflict/state/limit/storage/clock/
  id-generator errors are fixed secret-free subclasses with status/code
  attributes and never echo raw inputs, labels, dates, ids, secrets or paths.
  No logging, network, email, provider, asset feed, deployment or external
  calls exist. Synthetic local fixtures only; **NOT YET READY FOR PILOTS**
  retained.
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

CYLINDERS_TABLE = 'pilot_gas_cylinders'
EVENTS_TABLE = 'pilot_gas_cylinder_events'
CYLINDER_ID_PREFIX = 'gcy_'
CYLINDER_ID_PATTERN = r'^gcy_[0-9a-f]{24}$'
STATUSES = ('in_service', 'quarantined', 'retired')
ACTIVE_STATUSES = ('in_service', 'quarantined')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('site', 'gas_type', 'status')
DUE_STATES = ('inactive', 'not_due', 'due_soon', 'due_today', 'overdue')
DEFAULT_WARNING_WINDOW_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_CYLINDERS_PER_TENANT = 2000
HARD_MAX_CYLINDERS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied gas cylinder labels and test-due dates only; not a real '
    'inspection, hydrostatic test, certification, safety or regulatory '
    'compliance record and not a live asset feed.'
)

_CYLINDER_ID_RE = re.compile(CYLINDER_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS {CYLINDERS_TABLE} (
    tenant_id TEXT NOT NULL,
    cylinder_id TEXT NOT NULL,
    cylinder_label TEXT NOT NULL,
    cylinder_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    gas_type_label TEXT NOT NULL,
    gas_type_key TEXT NOT NULL,
    location_label TEXT,
    location_key TEXT,
    test_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days >= 0 AND warning_window_days <= 3650),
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
    PRIMARY KEY(tenant_id, cylinder_id),
    CHECK(
        (status IN ('in_service','quarantined') AND retired_at IS NULL)
        OR (status = 'retired' AND retired_at IS NOT NULL)
    ),
    CHECK(status <> 'quarantined' OR quarantined_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_cylinders_tenant_created
    ON {CYLINDERS_TABLE}(tenant_id, created_at DESC, cylinder_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_cylinders_tenant_filters
    ON {CYLINDERS_TABLE}(
        tenant_id, status, site_key, gas_type_key, location_key,
        test_due_date);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    cylinder_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_gas_cylinder_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_cylinders_no_delete
    BEFORE DELETE ON {CYLINDERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot gas cylinder records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_cylinders_immutable
    BEFORE UPDATE ON {CYLINDERS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.cylinder_id IS NOT OLD.cylinder_id
      OR NEW.cylinder_label IS NOT OLD.cylinder_label
      OR NEW.cylinder_key IS NOT OLD.cylinder_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.gas_type_label IS NOT OLD.gas_type_label
      OR NEW.gas_type_key IS NOT OLD.gas_type_key
      OR NEW.location_label IS NOT OLD.location_label
      OR NEW.location_key IS NOT OLD.location_key
      OR NEW.test_due_date IS NOT OLD.test_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
      OR (NEW.status = 'quarantined' AND NEW.quarantined_at IS NULL)
      OR (NEW.status IN ('in_service','quarantined')
          AND NEW.retired_at IS NOT NULL)
      OR (NEW.status = 'retired' AND NEW.retired_at IS NULL)
    BEGIN SELECT RAISE(ABORT, 'pilot gas cylinder immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_cylinders_status_transition
    BEFORE UPDATE OF status ON {CYLINDERS_TABLE}
    WHEN NOT (
        (OLD.status = 'in_service'
         AND NEW.status IN ('quarantined','retired'))
        OR (OLD.status = 'quarantined'
            AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot gas cylinder invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_cylinder_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot gas cylinder events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_gas_cylinder_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot gas cylinder events are append-only'); END;
"""


class GasCylinderError(ValueError):
    """Fixed, secret-free gas cylinder registry error base."""

    status = 400
    code = 'gas_cylinder_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class GasCylinderValidationError(GasCylinderError):
    status = 422
    code = 'gas_cylinder_validation_error'


class GasCylinderSecretError(GasCylinderValidationError):
    code = 'gas_cylinder_secret_error'


class GasCylinderPIIError(GasCylinderValidationError):
    code = 'gas_cylinder_pii_error'


class GasCylinderNotFoundError(GasCylinderError):
    status = 404
    code = 'gas_cylinder_not_found'


class GasCylinderConflictError(GasCylinderError):
    status = 409
    code = 'gas_cylinder_conflict'


class GasCylinderStateError(GasCylinderError):
    status = 409
    code = 'gas_cylinder_state_error'


class GasCylinderLimitError(GasCylinderError):
    status = 409
    code = 'gas_cylinder_limit'


class GasCylinderStorageError(GasCylinderError):
    status = 503
    code = 'gas_cylinder_storage_unavailable'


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
        raise GasCylinderValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_label(value, field, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise GasCylinderValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise GasCylinderValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise GasCylinderValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise GasCylinderSecretError(
            field + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise GasCylinderPIIError(
            field + ' must not contain personal data')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise GasCylinderValidationError(field + ' is invalid')
    return cleaned, key


def _clean_optional_label(value, field):
    if value is None:
        return None, None
    return _clean_label(value, field)


def _clean_cylinder_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _CYLINDER_ID_RE.fullmatch(value) is None
    ):
        raise GasCylinderValidationError('cylinder_id is invalid')
    return value


def _clean_date(value, field):
    message = f'{field} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise GasCylinderValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise GasCylinderValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise GasCylinderValidationError(message) from None


def _clean_warning_window(value):
    if type(value) is not int or not 0 <= value <= MAX_WARNING_WINDOW_DAYS:
        raise GasCylinderValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise GasCylinderValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise GasCylinderValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise GasCylinderValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, field):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise GasCylinderValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise GasCylinderValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise GasCylinderValidationError(message) from None
        if not math.isfinite(number):
            raise GasCylinderValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise GasCylinderValidationError(message) from None
    else:
        raise GasCylinderValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GasCylinderValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise GasCylinderValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise GasCylinderValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise GasCylinderValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise GasCylinderValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise GasCylinderValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise GasCylinderValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_bool_filter(value, field):
    if type(value) is not bool:
        raise GasCylinderValidationError(field + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotGasCylinderRegistry:
    """Private SQLite-backed tenant gas cylinder registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_cylinders_per_tenant=DEFAULT_MAX_CYLINDERS_PER_TENANT):
        if now is not None and not callable(now):
            raise GasCylinderValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise GasCylinderValidationError('id_generator must be callable')
        if (
            type(max_cylinders_per_tenant) is not int
            or not 1 <= max_cylinders_per_tenant
            <= HARD_MAX_CYLINDERS_PER_TENANT
        ):
            raise GasCylinderValidationError(
                'max_cylinders_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CYLINDERS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_cylinders_per_tenant = max_cylinders_per_tenant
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
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable') from None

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
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable')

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
            raise GasCylinderValidationError(
                'Gas cylinder registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Gas cylinder registry clock')
        except GasCylinderValidationError:
            raise GasCylinderValidationError(
                'Gas cylinder registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = CYLINDER_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(CYLINDER_ID_PREFIX)
                except Exception:
                    raise GasCylinderValidationError(
                        'Gas cylinder id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _CYLINDER_ID_RE.fullmatch(candidate) is None
                ):
                    raise GasCylinderValidationError(
                        'Gas cylinder id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {CYLINDERS_TABLE}'
                    ' WHERE tenant_id=? AND cylinder_id=?',
                    (tenant_id, candidate),
                ).fetchone()
            except sqlite3.Error:
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            if existing is None:
                return candidate
        raise GasCylinderStorageError(
            'Could not allocate gas cylinder id')

    def _fetch_locked(self, tenant_id, cylinder_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {CYLINDERS_TABLE}'
                ' WHERE tenant_id=? AND cylinder_id=?',
                (tenant_id, cylinder_id),
            ).fetchone()
        except sqlite3.Error:
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable') from None

    @staticmethod
    def _public(row, moment):
        try:
            due_date = Date.fromisoformat(row['test_due_date'])
        except (TypeError, ValueError):
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable') from None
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
            'cylinder_id': row['cylinder_id'],
            'tenant_id': row['tenant_id'],
            'cylinder_label': row['cylinder_label'],
            'site_label': row['site_label'],
            'gas_type_label': row['gas_type_label'],
            'location_label': row['location_label'],
            'test_due_date': row['test_due_date'],
            'inspection_due_date': row['test_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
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
            'quarantined_at': row['quarantined_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'inspection_performed': False,
            'hydrostatic_test_performed': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_asset_feed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'cylinder_id': row['cylinder_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, cylinder_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,cylinder_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, cylinder_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise GasCylinderStorageError(
                'Gas cylinder registry storage unavailable') from None

    def create_cylinder(self, tenant_id, *, cylinder_label, site_label,
                        gas_type_label, test_due_date=None,
                        inspection_due_date=None, location_label=None,
                        warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
                        actor=None, at=None, cylinder_id=None, **extra):
        """Create one immutable caller-supplied own-tenant gas cylinder."""
        if extra:
            raise GasCylinderValidationError(
                'Unsupported fields are not accepted')
        if test_due_date is None and inspection_due_date is None:
            raise GasCylinderValidationError(
                'test_due_date must be a valid YYYY-MM-DD date')
        if test_due_date is not None and inspection_due_date is not None:
            raise GasCylinderValidationError(
                'Specify only one test_due_date or inspection_due_date')
        raw_due = (
            test_due_date if test_due_date is not None
            else inspection_due_date)
        tenant_id = _clean_tenant_id(tenant_id)
        cylinder_display, cylinder_key = _clean_label(
            cylinder_label, 'cylinder_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        type_display, type_key = _clean_label(
            gas_type_label, 'gas_type_label')
        location_display, location_key = _clean_optional_label(
            location_label, 'location_label')
        due_date = _clean_date(raw_due, 'test_due_date')
        due_iso = due_date.isoformat()
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = (
            None if cylinder_id is None else _clean_cylinder_id(cylinder_id))
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {CYLINDERS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_cylinders_per_tenant:
                    self._rollback_quietly()
                    raise GasCylinderLimitError(
                        'Gas cylinder limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {CYLINDERS_TABLE}'
                        ' WHERE tenant_id=? AND cylinder_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise GasCylinderConflictError(
                            'Gas cylinder already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {CYLINDERS_TABLE}('
                    'tenant_id, cylinder_id, cylinder_label, cylinder_key,'
                    ' site_label, site_key, gas_type_label, gas_type_key,'
                    ' location_label, location_key, test_due_date,'
                    ' warning_window_days, status, created_at, created_by,'
                    ' updated_at, updated_by, status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, cylinder_display,
                        cylinder_key, site_display, site_key, type_display,
                        type_key, location_display, location_key, due_iso,
                        warning_window, 'in_service', at_iso, actor, at_iso,
                        actor, at_iso, 1,
                    ),
                )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'cylinder_label': cylinder_display,
                        'site_label': site_display,
                        'gas_type_label': type_display,
                        'location_label': location_display,
                        'test_due_date': due_iso,
                        'inspection_due_date': due_iso,
                        'warning_window_days': warning_window,
                        'status': 'in_service',
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise GasCylinderStorageError(
                        'Gas cylinder registry storage unavailable')
                self._db.commit()
            except GasCylinderError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            return self._public(row, moment)

    def get_cylinder(self, tenant_id, cylinder_id, *, at=None):
        """Return one own-tenant public cylinder or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        cylinder_id = _clean_cylinder_id(cylinder_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, cylinder_id)
            return None if row is None else self._public(row, moment)

    get_record = get_cylinder

    def set_status(self, tenant_id, cylinder_id, status, *, actor=None,
                   at=None):
        """Apply one idempotent or legal gas cylinder status transition."""
        tenant_id = _clean_tenant_id(tenant_id)
        cylinder_id = _clean_cylinder_id(cylinder_id)
        status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, cylinder_id)
                if row is None:
                    self._rollback_quietly()
                    raise GasCylinderNotFoundError(
                        'Gas cylinder not found')
                current = row['status']
                if current == status:
                    self._rollback_quietly()
                    return self._public(row, moment)
                if current == 'retired':
                    self._rollback_quietly()
                    raise GasCylinderStateError(
                        'Retired gas cylinder cannot change status')
                if status not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise GasCylinderStateError(
                        'Invalid gas cylinder status transition from '
                        f'{current} to {status}')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    at_iso if status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    at_iso if status == 'retired' else row['retired_at'])
                self._db.execute(
                    f'UPDATE {CYLINDERS_TABLE} SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND cylinder_id=? AND status=?',
                    (status, revision, at_iso, actor, at_iso, quarantined_at,
                     retired_at, tenant_id, cylinder_id, current))
                self._append_event_locked(
                    tenant_id, cylinder_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, cylinder_id)
                if updated is None:
                    raise GasCylinderStorageError(
                        'Gas cylinder registry storage unavailable')
                self._db.commit()
            except GasCylinderError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            return self._public(updated, moment)

    update_status = set_status

    def quarantine_cylinder(self, tenant_id, cylinder_id, *, actor=None,
                            at=None):
        return self.set_status(
            tenant_id, cylinder_id, 'quarantined', actor=actor, at=at)

    def reinstate_cylinder(self, tenant_id, cylinder_id, *, actor=None,
                           at=None):
        return self.set_status(
            tenant_id, cylinder_id, 'in_service', actor=actor, at=at)

    return_to_service = reinstate_cylinder

    def retire_cylinder(self, tenant_id, cylinder_id, *, actor=None,
                        at=None):
        return self.set_status(
            tenant_id, cylinder_id, 'retired', actor=actor, at=at)

    def _query_filters(self, tenant_id, *, status, cylinder_label,
                       site_label, gas_type_label, location_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if cylinder_label is not None:
            _display, cylinder_key = _clean_label(
                cylinder_label, 'cylinder_label')
            clauses.append('cylinder_key=?')
            params.append(cylinder_key)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        if gas_type_label is not None:
            _display, type_key = _clean_label(
                gas_type_label, 'gas_type_label')
            clauses.append('gas_type_key=?')
            params.append(type_key)
        if location_label is not None:
            _display, location_key = _clean_label(
                location_label, 'location_label')
            clauses.append('location_key=?')
            params.append(location_key)
        return clauses, params

    def list_cylinders(self, tenant_id, *, status=None, cylinder_label=None,
                       site_label=None, gas_type_label=None,
                       location_label=None, due=None, overdue=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant cylinders deterministically with computed due flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, cylinder_label=cylinder_label,
            site_label=site_label, gas_type_label=gas_type_label,
            location_label=location_label)
        query = (
            f'SELECT * FROM {CYLINDERS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, cylinder_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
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

    list_records = list_cylinders

    def due_cylinders(self, tenant_id, *, include_overdue=True, status=None,
                      cylinder_label=None, site_label=None,
                      gas_type_label=None, location_label=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active own-tenant cylinders in warning window or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(
            include_overdue, 'include_overdue')
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, cylinder_label=cylinder_label,
            site_label=site_label, gas_type_label=gas_type_label,
            location_label=location_label)
        query = (
            f'SELECT * FROM {CYLINDERS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            selected = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])
            ]
            selected.sort(key=lambda item: (
                item['test_due_date'], item['cylinder_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_due_cylinders = due_cylinders
    test_due = due_cylinders

    def overdue_cylinders(self, tenant_id, *, status=None,
                          cylinder_label=None, site_label=None,
                          gas_type_label=None, location_label=None,
                          limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List active overdue own-tenant cylinders deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = self._query_filters(
            tenant_id, status=status, cylinder_label=cylinder_label,
            site_label=site_label, gas_type_label=gas_type_label,
            location_label=location_label)
        query = (
            f'SELECT * FROM {CYLINDERS_TABLE} WHERE '
            + ' AND '.join(clauses))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            instant_iso = _iso(moment)
            evaluated_date = moment.date().isoformat()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            selected = []
            for row in rows:
                item = self._public(row, moment)
                if item['is_overdue']:
                    selected.append(item)
            selected.sort(key=lambda item: (
                item['test_due_date'], item['cylinder_id']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': instant_iso,
                'evaluated_date': evaluated_date,
            }

    list_overdue_cylinders = overdue_cylinders

    def rollup_cylinders(self, tenant_id, *, group_by='site', status=None,
                         cylinder_label=None, site_label=None,
                         gas_type_label=None, location_label=None, due=None,
                         overdue=None, at=None):
        """Deterministically roll up own-tenant gas cylinder counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _clean_group_by(group_by)
        if status is not None:
            status = _clean_status_filter(status)
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        clauses, params = self._query_filters(
            tenant_id, status=status, cylinder_label=cylinder_label,
            site_label=site_label, gas_type_label=gas_type_label,
            location_label=location_label)
        query = (
            f'SELECT * FROM {CYLINDERS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, cylinder_id ASC')
        key_column = {
            'site': 'site_key',
            'gas_type': 'gas_type_key',
            'status': 'status',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'gas_type': 'gas_type_label',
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
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            groups = {}
            totals = {
                'cylinders': 0, 'in_service': 0, 'quarantined': 0,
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
                        'cylinder_count': 0,
                        'in_service_count': 0,
                        'quarantined_count': 0,
                        'retired_count': 0,
                        'in_warning_window_count': 0,
                        'due_count': 0,
                        'overdue_count': 0,
                    }
                    groups[key] = group
                group['cylinder_count'] += 1
                group[f"{item['status']}_count"] += 1
                totals['cylinders'] += 1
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
                'total_cylinders': totals['cylinders'],
                'in_service_count': totals['in_service'],
                'quarantined_count': totals['quarantined'],
                'retired_count': totals['retired'],
                'in_warning_window_count': totals['in_warning'],
                'due_count': totals['due'],
                'overdue_count': totals['overdue'],
            }

    def site_rollup(self, tenant_id, *, status=None, cylinder_label=None,
                    site_label=None, gas_type_label=None, location_label=None,
                    due=None, overdue=None, at=None):
        return self.rollup_cylinders(
            tenant_id, group_by='site', status=status,
            cylinder_label=cylinder_label, site_label=site_label,
            gas_type_label=gas_type_label, location_label=location_label,
            due=due, overdue=overdue, at=at)

    def gas_type_rollup(self, tenant_id, *, status=None,
                        cylinder_label=None, site_label=None,
                        gas_type_label=None, location_label=None, due=None,
                        overdue=None, at=None):
        return self.rollup_cylinders(
            tenant_id, group_by='gas_type', status=status,
            cylinder_label=cylinder_label, site_label=site_label,
            gas_type_label=gas_type_label, location_label=location_label,
            due=due, overdue=overdue, at=at)

    type_rollup = gas_type_rollup

    def status_rollup(self, tenant_id, *, status=None, cylinder_label=None,
                      site_label=None, gas_type_label=None,
                      location_label=None, due=None, overdue=None, at=None):
        return self.rollup_cylinders(
            tenant_id, group_by='status', status=status,
            cylinder_label=cylinder_label, site_label=site_label,
            gas_type_label=gas_type_label, location_label=location_label,
            due=due, overdue=overdue, at=at)

    def list_history(self, tenant_id, cylinder_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only gas cylinder events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if cylinder_id is not None:
            clauses.append('cylinder_id=?')
            params.append(_clean_cylinder_id(cylinder_id))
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
                raise GasCylinderStorageError(
                    'Gas cylinder registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    cylinder_history = list_history
    gas_cylinder_history = list_history


GasCylinderRegistry = PilotGasCylinderRegistry
PilotGasCylinderStore = PilotGasCylinderRegistry
GasCylinderStore = PilotGasCylinderRegistry

__all__ = [
    'CYLINDERS_TABLE',
    'EVENTS_TABLE',
    'CYLINDER_ID_PREFIX',
    'CYLINDER_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DUE_STATES',
    'DEFAULT_WARNING_WINDOW_DAYS',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_CYLINDERS_PER_TENANT',
    'HARD_MAX_CYLINDERS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'GasCylinderError',
    'GasCylinderValidationError',
    'GasCylinderSecretError',
    'GasCylinderPIIError',
    'GasCylinderNotFoundError',
    'GasCylinderConflictError',
    'GasCylinderStateError',
    'GasCylinderLimitError',
    'GasCylinderStorageError',
    'PilotGasCylinderRegistry',
    'GasCylinderRegistry',
    'PilotGasCylinderStore',
    'GasCylinderStore',
]

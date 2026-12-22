"""Tenant-scoped pilot conveyor registry backend (A433, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_generators.py`` (A429), ``pilot_respirators.py`` (A428),
  ``pilot_gas_detectors.py`` (A414), ``pilot_first_aid_kits.py`` (A415) and
  ``pilot_lifting_equipment.py`` (A405) store distinct asset registries with
  caller-supplied labels, inspection/calibration due dates, warning windows,
  in_service/quarantined-or-maintenance/retired lifecycles, due/overdue queries
  and rollups. None stores conveyor records with conveyor/site/belt labels,
  conveyor inspection due dates or site/belt/status conveyor rollups.
- ``pilot_ppe_issues.py`` (A416), ``pilot_inspections.py`` (A367),
  ``pilot_equipment_hire.py`` (A394), ``pilot_fuel_batches.py`` (A364),
  ``pilot_tank_registry.py`` (A365), ``pilot_vehicle_registry.py`` (A358),
  ``pilot_site_registry.py`` (A346), ``pilot_permits.py`` (A373),
  ``pilot_maintenance_jobs.py`` (A318) and ``pilot_maintenance_windows.py``
  (A340) cover other asset/inspection/job domains. Repo-wide grep found no
  conveyor registry capability and the suggested paths
  ``corridor_lifeline/pilot_conveyors.py`` and
  ``tests/test_pilot_conveyors.py`` were free on origin. A433 adds ONE new
  standalone backend module + NEW synthetic tests only, without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/styles/
  templates or any other lane's files. It composes the private SQLite 0600/
  0700 ``prepare_private_sqlite`` pattern, strict tenant isolation, bounded
  secret/PII-free labels, immutable-retained records/append-only audit
  triggers, aware UTC timestamps and fixed secret-free errors.

Honesty boundary (caller-supplied labels only; no real conveyor, inspection,
safety, compliance, certification or telemetry claim):
Every conveyor/site/belt label, inspection-due date, warning window, actor and
timestamp is caller-supplied synthetic input. This module stores label-only
operational metadata and deterministic calendar arithmetic only. It NEVER
claims a real conveyor, belt/mechanical inspection, certification, safety
approval, regulatory/legal compliance determination, device/SCADA/BMS
integration, telemetry/monitoring or an external call. No customer/contact/
email/phone/address/medical/fit-test/licence/certificate/serial/price/cost/
currency/free-text-note/secret columns exist. Public conveyor records carry
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``external_calls=0`` and all other honesty flags False
(``inspection_performed``, ``real_inspection_verified``,
``certification_claimed``, ``safety_compliance_claimed``,
``regulatory_compliance_claimed``, ``live_monitoring_feed``,
``telemetry_connected``). Synthetic temp SQLite/in-memory fixtures only.
**NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``RECORDS_TABLE='pilot_conveyors'``,
  ``EVENTS_TABLE='pilot_conveyor_events'``,
  ``CONVEYOR_ID_PREFIX='cnv_'``,
  ``CONVEYOR_ID_PATTERN=r'^cnv_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','maintenance','retired')``,
  ``ACTIVE_STATUSES=('in_service','maintenance')``,
  ``LEGAL_TRANSITIONS={'in_service':('maintenance','retired'),
  'maintenance':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_CONVEYORS_PER_TENANT=5000`` /
  ``HARD_MAX_CONVEYORS_PER_TENANT=20000``, label/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotConveyorRegistry(path, *, now=None, id_generator=None,
  max_conveyors_per_tenant=5000)`` (aliases ``ConveyorRegistry``,
  ``PilotConveyorStore``, ``ConveyorStore``) stores own-tenant records and
  append-only audit events in private SQLite tables ``pilot_conveyors`` and
  ``pilot_conveyor_events`` via ``prepare_private_sqlite`` (0600 file / 0700
  directory; ``:memory:``; context manager; idempotent close; invalid/empty/
  directory/symlink paths rejected safely; closed stores refuse work). Future
  coordinated wiring should pass the existing private ``pilot.sqlite3`` path
  so existing private backup/restore snapshots include both tables without
  adding a new database file. SQLite triggers reject DELETE and every UPDATE
  of records except legal status transitions preserving immutable identity/
  labels/due-date/window/created fields, revision +1 and nondecreasing
  updated/status-change timestamps with updated_at=status_changed_at; event
  rows reject UPDATE/DELETE (append-only immutable/retained).
- ``create_conveyor(tenant_id, *, conveyor_label, site_label, belt_label,
  inspection_due_date, warning_window_days=30, actor=None, at=None,
  conveyor_id=None, **extra)`` validates clean trimmed UTF-8/control-free
  secret/PII-free labels (max 160; email/phone/URL/secret patterns rejected;
  NFKC/whitespace/casefold keys for filters/rollups while preserving trimmed
  display), strict ``YYYY-MM-DD`` calendar ``inspection_due_date`` (``date``
  or strict string; no default invented), strict integer
  ``warning_window_days`` 0..3650 (default operational 30; no bool/float/
  string), bounded actor (default ``system``; secret/PII-like actor stored
  ``[REDACTED]``), injected/explicit aware ``at`` and optional explicit
  ``cnv_`` id. Extra fields rejected fixed ``Unsupported fields are not
  accepted``. Generates ``cnv_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry;
  explicit duplicate id in caller tenant raises
  ``ConveyorConflictError('Conveyor record already exists')`` no mutation;
  per-tenant total cap enforced transactionally
  (``ConveyorLimitError('Conveyor record limit reached for this tenant')``);
  same ids/labels/dates may exist independently across tenants. Atomically
  inserts one ``in_service`` record (revision 1) plus one ``created`` event;
  failures write neither record nor event. Public keys: ``conveyor_id``,
  ``tenant_id``, ``conveyor_label``, ``site_label``, ``belt_label``,
  ``inspection_due_date``, ``warning_window_days``, ``status``,
  ``is_in_service``, ``is_maintenance``, ``is_retired``, ``evaluated_at``,
  ``evaluated_date``, ``days_until_due``, ``is_in_warning_window``,
  ``is_due``, ``is_overdue``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``maintenance_at``, ``retired_at``, ``revision``, ``record_source``,
  ``labels_only=True``, ``inspection_performed=False``,
  ``real_inspection_verified=False``, ``certification_claimed=False``,
  ``safety_compliance_claimed=False``,
  ``regulatory_compliance_claimed=False``, ``live_monitoring_feed=False``,
  ``telemetry_connected=False`` and ``external_calls=0``.
- Pure ``evaluate_due_flags(status, inspection_due_date,
  warning_window_days, as_of_date)`` validates and returns deterministic
  ``days_until_due=(inspection_due_date-as_of_date).days``,
  ``is_active=status!='retired'``, ``is_overdue=active and days_until_due<0``
  (strict: due date itself not overdue), ``is_in_warning_window=active and
  0<=days_until_due<=warning_window_days`` (inclusive; zero means only due
  today) and ``is_due=active and days_until_due<=warning_window_days``
  (warning window or overdue). Retired records always report all three flags
  False while retaining deterministic signed ``days_until_due``. Every read/
  list/due/rollup evaluates at one explicit/injected aware UTC instant and
  reports ``evaluated_at``/``evaluated_date``.
- Lifecycle: initial status ``in_service``; legal transitions only
  ``in_service -> maintenance | retired`` and ``maintenance -> in_service |
  retired``; ``retired`` is terminal; same/illegal transitions raise fixed
  ``ConveyorStateError('Invalid conveyor status transition')`` no mutation.
  ``update_status(tenant_id, conveyor_id, status, *, actor=None, at=None,
  **extra)`` plus wrappers ``start_maintenance``, ``return_to_service`` and
  ``retire_conveyor`` require explicit/injected timestamp not before previous
  updated/status_changed time (fixed ``ConveyorStateError('Conveyor update
  time cannot precede the previous update')``), increment revision, update
  updated/status-changed and historical maintenance/retired milestones, and
  atomically append one ``status_changed`` event with ``from_status``/
  ``to_status``/``revision``. Missing/foreign ids raise generic
  ``ConveyorNotFoundError('Conveyor record not found')``.
- Queries/history: ``get_conveyor(tenant_id, conveyor_id, *, at=None)``
  returns own public record or ``None`` foreign/missing.
  ``list_conveyors(tenant_id, *, status=None, site_label=None,
  belt_label=None, conveyor_label=None, due=None, overdue=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','evaluated_at',
  'evaluated_date'}`` ordered ``created_at DESC, conveyor_id ASC`` with
  validated filters and strict bounded pagination. ``due_conveyors(tenant_id,
  *, include_overdue=True, site_label=None, belt_label=None, status=None,
  limit=200, offset=0, at=None)`` returns active warning-window plus optional
  overdue records ordered ``inspection_due_date ASC, conveyor_id ASC`` with
  ``include_overdue`` in envelope; ``overdue_conveyors`` wraps overdue filter.
- Deterministic rollups: ``rollups(tenant_id, *, at=None)`` (alias
  ``site_belt_status_rollups``) returns ``tenant_id``, ``evaluated_at``,
  ``evaluated_date``, ``total``, ``due``, ``overdue``,
  ``in_warning_window``, ``by_status`` (in_service/maintenance/retired),
  sorted ``by_site`` entries (group_key, site_label, total, in_service,
  maintenance, retired, due, overdue) and sorted ``by_belt`` entries
  (group_key, belt_label, same counts); wrappers ``site_rollup``,
  ``belt_rollup`` and ``status_rollup`` expose subsets.
- ``list_events(tenant_id, *, conveyor_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events ``{'items','count'}`` with fixed
  keys ``event_id``, ``tenant_id``, ``conveyor_id``, ``action``, ``actor``,
  ``at``, ``detail`` and strict filters/pagination; structural detail only.
- Strict tenant isolation: every read/write/query/rollup/event filters by own
  ``tenant_id``; same ids/labels/dates/statuses may exist independently across
  tenants; foreign/missing reads return ``None``/empty/generic not-found. All
  validation/secret/PII/conflict/notfound/state/limit/storage/clock/
  id-generator errors are fixed bounded secret-free messages with status/code
  attributes and never echo raw inputs, ids, labels, dates, secrets or paths.
  Injected clock accepts aware datetime/ISO-8601/finite epoch seconds
  normalized UTC microseconds; bad clocks fail closed. Imports only stdlib
  plus ``prepare_private_sqlite``. No network, conveyor controller/SCADA/BMS,
  sensor/telemetry, GPS, provider, email, monitoring, deployment or external
  call occurs. Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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

RECORDS_TABLE = 'pilot_conveyors'
EVENTS_TABLE = 'pilot_conveyor_events'
CONVEYOR_ID_PREFIX = 'cnv_'
CONVEYOR_ID_PATTERN = r'^cnv_[0-9a-f]{24}$'
STATUSES = ('in_service', 'maintenance', 'retired')
ACTIVE_STATUSES = ('in_service', 'maintenance')
LEGAL_TRANSITIONS = {
    'in_service': ('maintenance', 'retired'),
    'maintenance': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_CONVEYORS_PER_TENANT = 5000
HARD_MAX_CONVEYORS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied conveyor/site/belt labels and dates only; not '
    'a real conveyor inspection, service, certification, safety approval, '
    'telemetry/monitoring or regulatory compliance determination.'
)

_CONVEYOR_ID_RE = re.compile(CONVEYOR_ID_PATTERN)
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|'
    r'(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_conveyors (
    tenant_id TEXT NOT NULL,
    conveyor_id TEXT NOT NULL,
    conveyor_label TEXT NOT NULL,
    conveyor_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    belt_label TEXT NOT NULL,
    belt_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL CHECK(
        status IN ('in_service','maintenance','retired')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    maintenance_at TEXT,
    retired_at TEXT,
    PRIMARY KEY(tenant_id, conveyor_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_conveyors_tenant_created
    ON pilot_conveyors(tenant_id, created_at DESC, conveyor_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_conveyors_tenant_due
    ON pilot_conveyors(tenant_id, inspection_due_date ASC, conveyor_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_conveyors_tenant_site
    ON pilot_conveyors(tenant_id, site_key, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_conveyors_tenant_status
    ON pilot_conveyors(tenant_id, status, inspection_due_date ASC);
CREATE TABLE IF NOT EXISTS pilot_conveyor_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    conveyor_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_conveyor_events_tenant
    ON pilot_conveyor_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_conveyors_no_delete
    BEFORE DELETE ON pilot_conveyors
    BEGIN SELECT RAISE(ABORT, 'pilot conveyors are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_conveyors_lifecycle_only
    BEFORE UPDATE ON pilot_conveyors
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.conveyor_id = OLD.conveyor_id
        AND NEW.conveyor_label = OLD.conveyor_label
        AND NEW.conveyor_key = OLD.conveyor_key
        AND NEW.site_label = OLD.site_label
        AND NEW.site_key = OLD.site_key
        AND NEW.belt_label = OLD.belt_label
        AND NEW.belt_key = OLD.belt_key
        AND NEW.inspection_due_date = OLD.inspection_due_date
        AND NEW.warning_window_days = OLD.warning_window_days
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'in_service'
             AND NEW.status IN ('maintenance','retired'))
            OR
            (OLD.status = 'maintenance'
             AND NEW.status IN ('in_service','retired'))
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot conveyors only allow legal status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_conveyor_events_no_update
    BEFORE UPDATE ON pilot_conveyor_events
    BEGIN SELECT RAISE(ABORT, 'pilot conveyor events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_conveyor_events_no_delete
    BEFORE DELETE ON pilot_conveyor_events
    BEGIN SELECT RAISE(ABORT, 'pilot conveyor events are append-only'); END;
"""


class ConveyorError(ValueError):
    """Fixed, secret-free conveyor registry error base."""

    status = 400
    code = 'conveyor_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ConveyorValidationError(ConveyorError):
    status = 422
    code = 'conveyor_validation_error'


class ConveyorSecretError(ConveyorValidationError):
    code = 'conveyor_secret_error'


class ConveyorPIIError(ConveyorValidationError):
    status = 422
    code = 'conveyor_pii_error'


class ConveyorNotFoundError(ConveyorError):
    status = 404
    code = 'conveyor_not_found'


class ConveyorConflictError(ConveyorError):
    status = 409
    code = 'conveyor_conflict'


class ConveyorStateError(ConveyorError):
    status = 409
    code = 'conveyor_state_error'


class ConveyorLimitError(ConveyorError):
    status = 409
    code = 'conveyor_limit_error'


class ConveyorStorageError(ConveyorError):
    status = 503
    code = 'conveyor_storage_unavailable'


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
        or _PII_TEXT.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise ConveyorValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ConveyorSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise ConveyorPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ConveyorValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ConveyorValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ConveyorValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ConveyorValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise ConveyorSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise ConveyorPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise ConveyorValidationError(label + ' is invalid')
    return cleaned, key


def _clean_conveyor_id(conveyor_id):
    if (not isinstance(conveyor_id, str)
            or _CONVEYOR_ID_RE.fullmatch(conveyor_id) is None):
        raise ConveyorValidationError('conveyor_id is invalid')
    return conveyor_id


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ConveyorValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ConveyorValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_warning_window_days(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise ConveyorValidationError(
            'warning_window_days must be an integer from 0 to %d'
            % MAX_WARNING_WINDOW_DAYS)
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise ConveyorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise ConveyorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise ConveyorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format') from None


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ConveyorValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ConveyorValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ConveyorValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ConveyorValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ConveyorValidationError(
            'offset must be an integer from 0 to %d' % MAX_LIST_OFFSET)
    return limit, offset


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def evaluate_due_flags(status, inspection_due_date, warning_window_days,
                       as_of_date):
    """Pure deterministic due/overdue/calendar flags for caller values."""
    status = _validate_status(status)
    due = _clean_date(inspection_due_date, 'inspection_due_date')
    warning = _clean_warning_window_days(warning_window_days)
    today = _clean_date(as_of_date, 'as_of_date')
    days_until = (due - today).days
    active = status != 'retired'
    overdue = active and days_until < 0
    in_warning = active and 0 <= days_until <= warning
    due_flag = active and days_until <= warning
    return {
        'inspection_due_date': due.isoformat(),
        'warning_window_days': warning,
        'as_of_date': today.isoformat(),
        'is_active': active,
        'days_until_due': days_until,
        'is_in_warning_window': in_warning,
        'is_due': due_flag,
        'is_overdue': overdue,
    }


class PilotConveyorRegistry:
    """Private SQLite-backed tenant conveyor registry and audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_conveyors_per_tenant=(
                     DEFAULT_MAX_CONVEYORS_PER_TENANT)):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ConveyorValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ConveyorValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ConveyorValidationError('id_generator must be callable')
        if (type(max_conveyors_per_tenant) is not int
                or not 1 <= max_conveyors_per_tenant
                <= HARD_MAX_CONVEYORS_PER_TENANT):
            raise ConveyorValidationError(
                'max_conveyors_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_CONVEYORS_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_conveyors_per_tenant = max_conveyors_per_tenant
        self._memory = str(path) == ':memory:'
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
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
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
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_moment(self, at):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise ConveyorError(
                    'Conveyor clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ConveyorError(
                    'Conveyor clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise ConveyorValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_conveyor_id(self):
        if self._id_generator is None:
            return CONVEYOR_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(CONVEYOR_ID_PREFIX)
        except Exception:
            raise ConveyorError(
                'Conveyor id generator is invalid') from None
        if (not isinstance(value, str)
                or _CONVEYOR_ID_RE.fullmatch(value) is None):
            raise ConveyorError('Conveyor id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, conveyor_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND conveyor_id=?',
                (tenant_id, conveyor_id)).fetchone()
        except sqlite3.Error:
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, conveyor_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,conveyor_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, conveyor_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable') from None

    @staticmethod
    def _public_record(row, moment):
        status = row['status']
        if status not in STATUSES:
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable')
        flags = evaluate_due_flags(
            status, row['inspection_due_date'],
            int(row['warning_window_days']), moment.date())
        return {
            'conveyor_id': row['conveyor_id'],
            'tenant_id': row['tenant_id'],
            'conveyor_label': row['conveyor_label'],
            'site_label': row['site_label'],
            'belt_label': row['belt_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_window_days': int(row['warning_window_days']),
            'status': status,
            'is_in_service': status == 'in_service',
            'is_maintenance': status == 'maintenance',
            'is_retired': status == 'retired',
            'evaluated_at': _iso(moment),
            'evaluated_date': moment.date().isoformat(),
            'days_until_due': flags['days_until_due'],
            'is_in_warning_window': flags['is_in_warning_window'],
            'is_due': flags['is_due'],
            'is_overdue': flags['is_overdue'],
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
            'real_inspection_verified': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'telemetry_connected': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ConveyorStorageError(
                'Conveyor registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'conveyor_id': row['conveyor_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_conveyor(self, tenant_id, *, conveyor_label, site_label,
                        belt_label, inspection_due_date,
                        warning_window_days=DEFAULT_WARNING_DAYS,
                        actor=None, at=None, conveyor_id=None, **extra):
        """Create one own-tenant in_service conveyor record + created event."""
        if extra:
            raise ConveyorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        conveyor_label, conveyor_key = _clean_label(
            conveyor_label, 'conveyor_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        belt_label, belt_key = _clean_label(belt_label, 'belt_label')
        due_iso = _clean_date(
            inspection_due_date, 'inspection_due_date').isoformat()
        warning_window_days = _clean_warning_window_days(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = conveyor_id is not None
        if explicit_id:
            conveyor_id = _clean_conveyor_id(conveyor_id)
        detail = {
            'conveyor_label': conveyor_label,
            'site_label': site_label,
            'belt_label': belt_label,
            'inspection_due_date': due_iso,
            'warning_window_days': warning_window_days,
            'status': 'in_service',
            'revision': 1,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (conveyor_id if explicit_id
                             else self._new_conveyor_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if (int(count_row[0]) + 1
                            > self.max_conveyors_per_tenant):
                        raise ConveyorLimitError(
                            'Conveyor record limit reached for this tenant')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ConveyorConflictError(
                                'Conveyor record already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,conveyor_id,conveyor_label,conveyor_key,'
                        'site_label,site_key,belt_label,belt_key,'
                        'inspection_due_date,warning_window_days,status,'
                        'revision,created_by,created_at,updated_by,'
                        'updated_at,status_changed_at,maintenance_at,'
                        'retired_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,NULL,NULL)',
                        (tenant_id, candidate, conveyor_label, conveyor_key,
                         site_label, site_key, belt_label, belt_key, due_iso,
                         warning_window_days, 'in_service', actor, stamp,
                         actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise ConveyorStorageError(
                            'Conveyor registry storage unavailable')
                    return self._public_record(row, moment)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ConveyorConflictError(
                            'Conveyor record already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ConveyorStorageError(
                        'Conveyor registry storage unavailable') from None
                except ConveyorError:
                    self._rollback_quietly()
                    raise
            raise ConveyorStorageError('Could not allocate conveyor id')

    def get_conveyor(self, tenant_id, conveyor_id, *, at=None):
        """Return one own-tenant public conveyor or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        conveyor_id = _clean_conveyor_id(conveyor_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_locked(self._db, tenant_id, conveyor_id)
            return None if row is None else self._public_record(row, moment)

    def update_status(self, tenant_id, conveyor_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append audit event."""
        if extra:
            raise ConveyorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        conveyor_id = _clean_conveyor_id(conveyor_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, conveyor_id)
                if row is None:
                    raise ConveyorNotFoundError(
                        'Conveyor record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ConveyorStateError(
                        'Invalid conveyor status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise ConveyorStateError(
                        'Conveyor update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                maintenance_at = (
                    stamp if new_status == 'maintenance'
                    else row['maintenance_at'])
                retired_at = (
                    stamp if new_status == 'retired'
                    else row['retired_at'])
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' maintenance_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND conveyor_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp,
                     maintenance_at, retired_at, tenant_id, conveyor_id,
                     old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ConveyorStorageError(
                        'Conveyor registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, conveyor_id, 'status_changed',
                    actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, conveyor_id)
                self._db.commit()
                if updated is None:
                    raise ConveyorStorageError(
                        'Conveyor registry storage unavailable')
                return self._public_record(updated, moment)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConveyorStorageError(
                    'Conveyor registry storage unavailable') from None
            except ConveyorError:
                self._rollback_quietly()
                raise

    def start_maintenance(self, tenant_id, conveyor_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, conveyor_id, 'maintenance', actor=actor, at=at)

    def return_to_service(self, tenant_id, conveyor_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, conveyor_id, 'in_service', actor=actor, at=at)

    def retire_conveyor(self, tenant_id, conveyor_id, *, actor=None,
                        at=None):
        return self.update_status(
            tenant_id, conveyor_id, 'retired', actor=actor, at=at)

    def list_conveyors(self, tenant_id, *, status=None, site_label=None,
                       belt_label=None, conveyor_label=None, due=None,
                       overdue=None, limit=DEFAULT_LIST_LIMIT, offset=0,
                       at=None):
        """List own-tenant conveyors created-newest first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        belt_key = None
        if belt_label is not None:
            belt_key = _clean_label(belt_label, 'belt_label')[1]
        conveyor_key = None
        if conveyor_label is not None:
            conveyor_key = _clean_label(
                conveyor_label, 'conveyor_label')[1]
        if due is not None and type(due) is not bool:
            raise ConveyorValidationError('due must be a boolean')
        if overdue is not None and type(overdue) is not bool:
            raise ConveyorValidationError('overdue must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('site_key', site_key),
                ('belt_key', belt_key), ('conveyor_key', conveyor_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, conveyor_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ConveyorStorageError(
                    'Conveyor registry storage unavailable') from None
            cards = [self._public_record(row, moment) for row in rows]
            if due is not None:
                cards = [card for card in cards if card['is_due'] is due]
            if overdue is not None:
                cards = [card for card in cards
                         if card['is_overdue'] is overdue]
            page = cards[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def due_conveyors(self, tenant_id, *, include_overdue=True,
                      site_label=None, belt_label=None, status=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return own active warning-window and optional overdue conveyors."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(include_overdue) is not bool:
            raise ConveyorValidationError(
                'include_overdue must be a boolean')
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        belt_key = None
        if belt_label is not None:
            belt_key = _clean_label(belt_label, 'belt_label')[1]
        if status is not None:
            status = _validate_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        if belt_key is not None:
            clauses.append('belt_key=?')
            params.append(belt_key)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY inspection_due_date ASC, conveyor_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ConveyorStorageError(
                    'Conveyor registry storage unavailable') from None
            cards = [self._public_record(row, moment) for row in rows]
            cards = [card for card in cards
                     if card['is_due']
                     and (include_overdue or not card['is_overdue'])]
            page = cards[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
                'include_overdue': include_overdue,
            }

    def overdue_conveyors(self, tenant_id, *, site_label=None,
                          belt_label=None, limit=DEFAULT_LIST_LIMIT,
                          offset=0, at=None):
        return self.list_conveyors(
            tenant_id, overdue=True, site_label=site_label,
            belt_label=belt_label, limit=limit, offset=offset, at=at)

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic site/belt/status rollups at one instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE tenant_id=?'
                    ' ORDER BY site_key ASC, belt_key ASC, conveyor_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ConveyorStorageError(
                    'Conveyor registry storage unavailable') from None
            by_status = {name: 0 for name in STATUSES}
            by_site = {}
            by_belt = {}
            totals = {'total': 0, 'due': 0, 'overdue': 0, 'warning': 0}
            for row in rows:
                card = self._public_record(row, moment)
                status = card['status']
                by_status[status] += 1
                totals['total'] += 1
                if card['is_due']:
                    totals['due'] += 1
                if card['is_overdue']:
                    totals['overdue'] += 1
                if card['is_in_warning_window']:
                    totals['warning'] += 1
                for mapping, sort_key, label in (
                        (by_site, row['site_key'], row['site_label']),
                        (by_belt, row['belt_key'], row['belt_label'])):
                    entry = mapping.get(sort_key)
                    if entry is None:
                        entry = {
                            'group_key': sort_key,
                            'label': label,
                            'total': 0,
                            'in_service': 0,
                            'maintenance': 0,
                            'retired': 0,
                            'due': 0,
                            'overdue': 0,
                        }
                        mapping[sort_key] = entry
                    entry['total'] += 1
                    entry[status] += 1
                    if card['is_due']:
                        entry['due'] += 1
                    if card['is_overdue']:
                        entry['overdue'] += 1
            by_site_list = []
            for key in sorted(by_site):
                entry = by_site[key]
                by_site_list.append({
                    'group_key': entry['group_key'],
                    'site_label': entry['label'],
                    'total': entry['total'],
                    'in_service': entry['in_service'],
                    'maintenance': entry['maintenance'],
                    'retired': entry['retired'],
                    'due': entry['due'],
                    'overdue': entry['overdue'],
                })
            by_belt_list = []
            for key in sorted(by_belt):
                entry = by_belt[key]
                by_belt_list.append({
                    'group_key': entry['group_key'],
                    'belt_label': entry['label'],
                    'total': entry['total'],
                    'in_service': entry['in_service'],
                    'maintenance': entry['maintenance'],
                    'retired': entry['retired'],
                    'due': entry['due'],
                    'overdue': entry['overdue'],
                })
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
                'total': totals['total'],
                'due': totals['due'],
                'overdue': totals['overdue'],
                'in_warning_window': totals['warning'],
                'by_status': by_status,
                'by_site': by_site_list,
                'by_belt': by_belt_list,
            }

    def site_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_site': result['by_site'],
        }

    def belt_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_belt': result['by_belt'],
        }

    def status_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_status': result['by_status'],
        }

    site_belt_status_rollups = rollups

    def list_events(self, tenant_id, *, conveyor_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only conveyor audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if conveyor_id is not None:
            conveyor_id = _clean_conveyor_id(conveyor_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if conveyor_id is not None:
            clauses.append('conveyor_id=?')
            params.append(conveyor_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise ConveyorStorageError(
                    'Conveyor registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ConveyorRegistry = PilotConveyorRegistry
PilotConveyorStore = PilotConveyorRegistry
ConveyorStore = PilotConveyorRegistry

__all__ = [
    'ACTIVE_STATUSES',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_CONVEYORS_PER_TENANT',
    'DEFAULT_WARNING_DAYS',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_CONVEYORS_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_WINDOW_DAYS',
    'CONVEYOR_ID_PATTERN',
    'CONVEYOR_ID_PREFIX',
    'ConveyorConflictError',
    'ConveyorError',
    'ConveyorLimitError',
    'ConveyorNotFoundError',
    'ConveyorPIIError',
    'ConveyorRegistry',
    'ConveyorSecretError',
    'ConveyorStateError',
    'ConveyorStorageError',
    'ConveyorStore',
    'ConveyorValidationError',
    'PilotConveyorRegistry',
    'PilotConveyorStore',
    'RECORDS_TABLE',
    'RECORD_SOURCE',
    'REDACTED',
    'STATUSES',
    'evaluate_due_flags',
]

"""Tenant-scoped pilot generator registry backend (A429, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_gas_detectors.py`` (A414), ``pilot_first_aid_kits.py`` (A415),
  ``pilot_respirators.py`` (A428) and ``pilot_lifting_equipment.py`` (A405)
  store distinct asset registries with caller-supplied labels, inspection/
  calibration due dates, warning windows, in_service/quarantined/retired
  lifecycles, due/overdue queries and rollups. None stores generator/asset
  records with a capacity label, run-hours label history, or maintenance/
  retired generator lifecycle and site/capacity/status rollups.
- ``pilot_ppe_issues.py`` (A416), ``pilot_inspections.py`` (A367),
  ``pilot_equipment_hire.py`` (A394), ``pilot_fuel_batches.py`` (A364),
  ``pilot_tank_registry.py`` (A365), ``pilot_vehicle_registry.py`` (A358),
  ``pilot_site_registry.py`` (A346), ``pilot_permits.py`` (A373),
  ``pilot_maintenance_jobs.py`` (A318) and ``pilot_maintenance_windows.py``
  (A340) cover other equipment/inspection/job domains. Repo-wide grep found no
  pilot generator registry capability and the suggested paths
  ``corridor_lifeline/pilot_generators.py`` and
  ``tests/test_pilot_generators.py`` were free on origin. A429 adds ONE new
  standalone backend module + NEW synthetic tests only, without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/styles/
  templates or any other lane's files. It composes the established private
  SQLite 0600/0700 ``prepare_private_sqlite`` pattern, strict tenant
  isolation, bounded secret/PII-free labels, immutable-retained records with
  append-only triggers, aware UTC timestamps and fixed secret-free errors.

Honesty boundary (caller-supplied labels only; no real generator, service,
safety, compliance, certification or telemetry claim):
Every generator/site/capacity label, service-due date, warning window,
run-hours label, actor and timestamp is caller-supplied synthetic input. This
module stores label-only operational metadata and deterministic calendar
arithmetic only. It NEVER claims a real generator, real service/inspection,
fuel/energy/electrical generation, run-hours telemetry/metering, certification,
safety approval, regulatory/legal compliance determination, device/SCADA/BMS
integration, live monitoring or an external call. No customer/contact/email/
phone/address/medical/fit-test/licence/certificate/serial/price/cost/currency/
free-text-note/secret columns exist. Public generator records carry
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``external_calls=0`` and all other honesty flags False
(``service_performed``, ``real_service_verified``, ``certification_claimed``,
``safety_compliance_claimed``, ``regulatory_compliance_claimed``,
``live_monitoring_feed``, ``telemetry_connected``,
``run_hours_verified``). Run-hours history entries are caller-supplied opaque
labels only, not measured runtime or telemetry. Synthetic temp SQLite/
in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``RECORDS_TABLE='pilot_generators'``,
  ``RUN_HOURS_TABLE='pilot_generator_run_hours'``,
  ``EVENTS_TABLE='pilot_generator_events'``,
  ``GENERATOR_ID_PREFIX='gen_'``,
  ``GENERATOR_ID_PATTERN=r'^gen_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','maintenance','retired')``,
  ``ACTIVE_STATUSES=('in_service','maintenance')``,
  ``LEGAL_TRANSITIONS={'in_service':('maintenance','retired'),
  'maintenance':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed','run_hours_recorded')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_GENERATORS_PER_TENANT=5000`` /
  ``HARD_MAX_GENERATORS_PER_TENANT=20000``, label/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotGeneratorRegistry(path, *, now=None, id_generator=None,
  max_generators_per_tenant=5000)`` (aliases ``GeneratorRegistry``,
  ``PilotGeneratorStore``, ``GeneratorStore``) stores own-tenant generators,
  append-only run-hours label history and append-only audit events in private
  SQLite tables ``pilot_generators``, ``pilot_generator_run_hours`` and
  ``pilot_generator_events`` via ``prepare_private_sqlite`` (0600 file / 0700
  directory; ``:memory:``; context manager; idempotent close; invalid/empty/
  directory/symlink paths rejected safely; closed stores refuse work). Future
  coordinated wiring should pass the existing private ``pilot.sqlite3`` path
  so existing private backup/restore snapshots include all three tables
  without adding a new database file. SQLite triggers reject DELETE and every
  UPDATE of generator records except legal status transitions preserving
  immutable identity/labels/due-date/window/created fields, revision +1 and
  nondecreasing updated/status-change timestamps with
  updated_at=status_changed_at; run-hours and event rows reject UPDATE/DELETE
  (append-only immutable/retained).
- ``create_generator(tenant_id, *, generator_label, site_label,
  capacity_label, service_due_date, warning_window_days=30, actor=None,
  at=None, generator_id=None, **extra)`` validates clean trimmed UTF-8/
  control-free secret/PII-free labels (max 160; email/phone/URL/secret
  patterns rejected; NFKC/whitespace/casefold keys for filters/rollups while
  preserving trimmed display), strict ``YYYY-MM-DD`` calendar
  ``service_due_date`` (``date`` or strict string; no default invented),
  strict integer ``warning_window_days`` 0..3650 (default operational 30; no
  bool/float/string), bounded actor (default ``system``; secret/PII-like actor
  stored ``[REDACTED]``), injected/explicit aware ``at`` and optional explicit
  ``gen_`` id. Extra fields rejected fixed ``Unsupported fields are not
  accepted``. Generates ``gen_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry;
  explicit duplicate id in caller tenant raises
  ``GeneratorConflictError('Generator record already exists')`` no mutation;
  per-tenant total cap enforced transactionally
  (``GeneratorLimitError('Generator record limit reached for this tenant')``);
  same ids/labels/dates may exist independently across tenants. Atomically
  inserts one ``in_service`` record (revision 1) plus one ``created`` event;
  failures write neither record nor event. Public generator keys:
  ``generator_id``, ``tenant_id``, ``generator_label``, ``site_label``,
  ``capacity_label``, ``service_due_date``, ``warning_window_days``, ``status``,
  ``is_in_service``, ``is_maintenance``, ``is_retired``, ``evaluated_at``,
  ``evaluated_date``, ``days_until_due``, ``is_in_warning_window``, ``is_due``,
  ``is_overdue``, ``run_hours_count``, ``latest_run_hours_label``,
  ``created_at``, ``created_by``, ``updated_at``, ``updated_by``,
  ``status_changed_at``, ``maintenance_at``, ``retired_at``, ``revision``,
  ``record_source``, ``labels_only=True``, ``service_performed=False``,
  ``real_service_verified=False``, ``certification_claimed=False``,
  ``safety_compliance_claimed=False``,
  ``regulatory_compliance_claimed=False``, ``live_monitoring_feed=False``,
  ``telemetry_connected=False``, ``run_hours_verified=False`` and
  ``external_calls=0``.
- Pure ``evaluate_due_flags(status, service_due_date, warning_window_days,
  as_of_date)`` validates and returns deterministic
  ``days_until_due=(service_due_date-as_of_date).days``,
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
  ``GeneratorStateError('Invalid generator status transition')`` no mutation.
  ``update_status(tenant_id, generator_id, status, *, actor=None, at=None,
  **extra)`` plus wrappers ``start_maintenance``, ``return_to_service`` and
  ``retire_generator`` require explicit/injected timestamp not before previous
  updated/status_changed time (fixed ``GeneratorStateError('Generator update
  time cannot precede the previous update')``), increment revision, update
  updated/status-changed and historical maintenance/retired milestones, and
  atomically append one ``status_changed`` event with ``from_status``/
  ``to_status``/``revision``. Missing/foreign ids raise generic
  ``GeneratorNotFoundError('Generator record not found')``.
- Run-hours label history: ``record_run_hours(tenant_id, generator_id, *,
  run_hours_label, actor=None, at=None, **extra)`` validates own-tenant
  generator existence (generic not-found), bounded secret/PII-free opaque
  run-hours label (max 160; no numeric/units semantics or telemetry claim),
  actor/time; timestamp not before generator creation (fixed
  ``GeneratorStateError('Run hours time cannot precede generator creation')``);
  atomically appends one immutable run-hours row and one ``run_hours_recorded``
  audit event. Returns public entry keys ``run_hours_id``, ``tenant_id``,
  ``generator_id``, ``run_hours_label``, ``recorded_at``, ``recorded_by``,
  ``record_source``, ``labels_only=True``, ``run_hours_verified=False``,
  ``telemetry_connected=False``, ``external_calls=0``.
  ``list_run_hours(tenant_id, *, generator_id=None, limit=200, offset=0)``
  (alias ``run_hours_history``) returns own-tenant entries chronological
  ``run_hours_id ASC`` as ``{'items','count'}`` with optional validated
  generator filter and strict pagination; missing/foreign generators simply
  return empty history.
- Queries/history: ``get_generator(tenant_id, generator_id, *, at=None)``
  returns own public generator record or ``None`` foreign/missing.
  ``list_generators(tenant_id, *, status=None, site_label=None,
  capacity_label=None, generator_label=None, due=None, overdue=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','evaluated_at',
  'evaluated_date'}`` ordered ``created_at DESC, generator_id ASC`` with
  validated filters and strict bounded pagination. ``due_generators(tenant_id,
  *, include_overdue=True, site_label=None, capacity_label=None, status=None,
  limit=200, offset=0, at=None)`` returns active warning-window plus optional
  overdue records ordered ``service_due_date ASC, generator_id ASC`` with
  ``include_overdue`` in envelope; ``overdue_generators`` wraps overdue filter.
- Deterministic rollups: ``rollups(tenant_id, *, at=None)`` (alias
  ``site_capacity_status_rollups``) returns ``tenant_id``, ``evaluated_at``,
  ``evaluated_date``, ``total``, ``due``, ``overdue``,
  ``in_warning_window``, ``by_status`` (in_service/maintenance/retired),
  sorted ``by_site`` entries (group_key, site_label, total, in_service,
  maintenance, retired, due, overdue) and sorted ``by_capacity`` entries
  (group_key, capacity_label, same counts); wrappers ``site_rollup``,
  ``capacity_rollup`` and ``status_rollup`` expose subsets.
- ``list_events(tenant_id, *, generator_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events ``{'items','count'}`` with fixed keys
  ``event_id``, ``tenant_id``, ``generator_id``, ``action``, ``actor``,
  ``at``, ``detail`` and strict filters/pagination; structural detail only.
- Strict tenant isolation: every read/write/query/rollup/history/event filters
  by own ``tenant_id``; same ids/labels/dates/statuses may exist independently
  across tenants; foreign/missing reads return ``None``/empty/generic
  not-found. All validation/secret/PII/conflict/notfound/state/limit/storage/
  clock/id-generator errors are fixed bounded secret-free messages with
  status/code attributes and never echo raw inputs, ids, labels, dates,
  secrets or paths. Injected clock accepts aware datetime/ISO-8601/finite
  epoch seconds normalized UTC microseconds; bad clocks fail closed. Imports
  only stdlib plus ``prepare_private_sqlite``. No network, generator/tester/
  SCADA/BMS, telemetry/metering, GPS, provider, email, monitoring, deployment
  or external call occurs. Synthetic data only; **NOT YET READY FOR PILOTS**
  retained.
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

RECORDS_TABLE = 'pilot_generators'
RUN_HOURS_TABLE = 'pilot_generator_run_hours'
EVENTS_TABLE = 'pilot_generator_events'
GENERATOR_ID_PREFIX = 'gen_'
GENERATOR_ID_PATTERN = r'^gen_[0-9a-f]{24}$'
STATUSES = ('in_service', 'maintenance', 'retired')
ACTIVE_STATUSES = ('in_service', 'maintenance')
LEGAL_TRANSITIONS = {
    'in_service': ('maintenance', 'retired'),
    'maintenance': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed', 'run_hours_recorded')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_GENERATORS_PER_TENANT = 5000
HARD_MAX_GENERATORS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied generator labels, dates and run-hours labels '
    'only; not a real generator, service, inspection, certification, safety '
    'approval, telemetry/metering or regulatory compliance determination.'
)

_GENERATOR_ID_RE = re.compile(GENERATOR_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_generators (
    tenant_id TEXT NOT NULL,
    generator_id TEXT NOT NULL,
    generator_label TEXT NOT NULL,
    generator_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    capacity_label TEXT NOT NULL,
    capacity_key TEXT NOT NULL,
    service_due_date TEXT NOT NULL,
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
    PRIMARY KEY(tenant_id, generator_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_generators_tenant_created
    ON pilot_generators(tenant_id, created_at DESC, generator_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_generators_tenant_due
    ON pilot_generators(tenant_id, service_due_date ASC, generator_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_generators_tenant_site
    ON pilot_generators(tenant_id, site_key, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_generators_tenant_status
    ON pilot_generators(tenant_id, status, service_due_date ASC);
CREATE TABLE IF NOT EXISTS pilot_generator_run_hours (
    run_hours_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    generator_id TEXT NOT NULL,
    run_hours_label TEXT NOT NULL,
    run_hours_key TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_generator_run_hours_tenant
    ON pilot_generator_run_hours(tenant_id, generator_id, run_hours_id);
CREATE TABLE IF NOT EXISTS pilot_generator_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    generator_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','status_changed','run_hours_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_generator_events_tenant
    ON pilot_generator_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_generators_no_delete
    BEFORE DELETE ON pilot_generators
    BEGIN SELECT RAISE(ABORT, 'pilot generators are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_generators_lifecycle_only
    BEFORE UPDATE ON pilot_generators
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.generator_id = OLD.generator_id
        AND NEW.generator_label = OLD.generator_label
        AND NEW.generator_key = OLD.generator_key
        AND NEW.site_label = OLD.site_label
        AND NEW.site_key = OLD.site_key
        AND NEW.capacity_label = OLD.capacity_label
        AND NEW.capacity_key = OLD.capacity_key
        AND NEW.service_due_date = OLD.service_due_date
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
    BEGIN SELECT RAISE(ABORT, 'pilot generators only allow legal status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_generator_run_hours_no_update
    BEFORE UPDATE ON pilot_generator_run_hours
    BEGIN SELECT RAISE(ABORT, 'pilot generator run hours are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_generator_run_hours_no_delete
    BEFORE DELETE ON pilot_generator_run_hours
    BEGIN SELECT RAISE(ABORT, 'pilot generator run hours are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_generator_events_no_update
    BEFORE UPDATE ON pilot_generator_events
    BEGIN SELECT RAISE(ABORT, 'pilot generator events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_generator_events_no_delete
    BEFORE DELETE ON pilot_generator_events
    BEGIN SELECT RAISE(ABORT, 'pilot generator events are append-only'); END;
"""


class GeneratorError(ValueError):
    """Fixed, secret-free generator registry error base."""

    status = 400
    code = 'generator_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class GeneratorValidationError(GeneratorError):
    status = 422
    code = 'generator_validation_error'


class GeneratorSecretError(GeneratorValidationError):
    code = 'generator_secret_error'


class GeneratorPIIError(GeneratorValidationError):
    code = 'generator_pii_error'


class GeneratorNotFoundError(GeneratorError):
    status = 404
    code = 'generator_not_found'


class GeneratorConflictError(GeneratorError):
    status = 409
    code = 'generator_conflict'


class GeneratorStateError(GeneratorError):
    status = 409
    code = 'generator_state_error'


class GeneratorLimitError(GeneratorError):
    status = 409
    code = 'generator_limit_error'


class GeneratorStorageError(GeneratorError):
    status = 503
    code = 'generator_storage_unavailable'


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
        raise GeneratorValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise GeneratorSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise GeneratorPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise GeneratorValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise GeneratorValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise GeneratorValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise GeneratorValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise GeneratorSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise GeneratorPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise GeneratorValidationError(label + ' is invalid')
    return cleaned, key


def _clean_generator_id(generator_id):
    if (not isinstance(generator_id, str)
            or _GENERATOR_ID_RE.fullmatch(generator_id) is None):
        raise GeneratorValidationError('generator_id is invalid')
    return generator_id


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise GeneratorValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise GeneratorValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_warning_window_days(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise GeneratorValidationError(
            'warning_window_days must be an integer from 0 to %d'
            % MAX_WARNING_WINDOW_DAYS)
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise GeneratorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise GeneratorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise GeneratorValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format') from None


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise GeneratorValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise GeneratorValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise GeneratorValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise GeneratorValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise GeneratorValidationError(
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


def evaluate_due_flags(status, service_due_date, warning_window_days,
                       as_of_date):
    """Pure deterministic due/overdue/calendar flags for caller values."""
    status = _validate_status(status)
    due = _clean_date(service_due_date, 'service_due_date')
    warning = _clean_warning_window_days(warning_window_days)
    today = _clean_date(as_of_date, 'as_of_date')
    days_until = (due - today).days
    active = status != 'retired'
    overdue = active and days_until < 0
    in_warning = active and 0 <= days_until <= warning
    due_flag = active and days_until <= warning
    return {
        'service_due_date': due.isoformat(),
        'warning_window_days': warning,
        'as_of_date': today.isoformat(),
        'is_active': active,
        'days_until_due': days_until,
        'is_in_warning_window': in_warning,
        'is_due': due_flag,
        'is_overdue': overdue,
    }


_RECORD_SELECT = (
    'SELECT r.*,'
    ' (SELECT COUNT(*) FROM ' + RUN_HOURS_TABLE + ' h'
    '   WHERE h.tenant_id=r.tenant_id AND h.generator_id=r.generator_id)'
    '   AS run_hours_count,'
    ' (SELECT h.run_hours_label FROM ' + RUN_HOURS_TABLE + ' h'
    '   WHERE h.tenant_id=r.tenant_id AND h.generator_id=r.generator_id'
    '   ORDER BY h.run_hours_id DESC LIMIT 1) AS latest_run_hours_label'
    ' FROM ' + RECORDS_TABLE + ' r'
)


class PilotGeneratorRegistry:
    """Private SQLite-backed tenant generator registry and run-hours history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_generators_per_tenant=(
                     DEFAULT_MAX_GENERATORS_PER_TENANT)):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise GeneratorValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise GeneratorValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise GeneratorValidationError('id_generator must be callable')
        if (type(max_generators_per_tenant) is not int
                or not 1 <= max_generators_per_tenant
                <= HARD_MAX_GENERATORS_PER_TENANT):
            raise GeneratorValidationError(
                'max_generators_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_GENERATORS_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_generators_per_tenant = max_generators_per_tenant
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
            raise GeneratorStorageError(
                'Generator registry storage unavailable') from None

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
            raise GeneratorStorageError(
                'Generator registry storage unavailable')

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
                raise GeneratorError(
                    'Generator clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise GeneratorError(
                    'Generator clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise GeneratorValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_generator_id(self):
        if self._id_generator is None:
            return GENERATOR_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(GENERATOR_ID_PREFIX)
        except Exception:
            raise GeneratorError(
                'Generator id generator is invalid') from None
        if (not isinstance(value, str)
                or _GENERATOR_ID_RE.fullmatch(value) is None):
            raise GeneratorError('Generator id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, generator_id):
        try:
            return db.execute(
                _RECORD_SELECT +
                ' WHERE r.tenant_id=? AND r.generator_id=?',
                (tenant_id, generator_id)).fetchone()
        except sqlite3.Error:
            raise GeneratorStorageError(
                'Generator registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, generator_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,generator_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, generator_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise GeneratorStorageError(
                'Generator registry storage unavailable') from None

    @staticmethod
    def _public_record(row, moment):
        status = row['status']
        if status not in STATUSES:
            raise GeneratorStorageError(
                'Generator registry storage unavailable')
        flags = evaluate_due_flags(
            status, row['service_due_date'], int(row['warning_window_days']),
            moment.date())
        return {
            'generator_id': row['generator_id'],
            'tenant_id': row['tenant_id'],
            'generator_label': row['generator_label'],
            'site_label': row['site_label'],
            'capacity_label': row['capacity_label'],
            'service_due_date': row['service_due_date'],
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
            'run_hours_count': int(row['run_hours_count']),
            'latest_run_hours_label': row['latest_run_hours_label'],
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
            'service_performed': False,
            'real_service_verified': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'telemetry_connected': False,
            'run_hours_verified': False,
            'external_calls': 0,
        }

    @staticmethod
    def _run_hours_public(row):
        return {
            'run_hours_id': int(row['run_hours_id']),
            'tenant_id': row['tenant_id'],
            'generator_id': row['generator_id'],
            'run_hours_label': row['run_hours_label'],
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'run_hours_verified': False,
            'telemetry_connected': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise GeneratorStorageError(
                'Generator registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise GeneratorStorageError(
                'Generator registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'generator_id': row['generator_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_generator(self, tenant_id, *, generator_label, site_label,
                         capacity_label, service_due_date,
                         warning_window_days=DEFAULT_WARNING_DAYS, actor=None,
                         at=None, generator_id=None, **extra):
        """Create one own-tenant in_service generator record + created event."""
        if extra:
            raise GeneratorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        generator_label, generator_key = _clean_label(
            generator_label, 'generator_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        capacity_label, capacity_key = _clean_label(
            capacity_label, 'capacity_label')
        due_iso = _clean_date(
            service_due_date, 'service_due_date').isoformat()
        warning_window_days = _clean_warning_window_days(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = generator_id is not None
        if explicit_id:
            generator_id = _clean_generator_id(generator_id)
        detail = {
            'generator_label': generator_label,
            'site_label': site_label,
            'capacity_label': capacity_label,
            'service_due_date': due_iso,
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
                candidate = (generator_id if explicit_id
                             else self._new_generator_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if (int(count_row[0]) + 1
                            > self.max_generators_per_tenant):
                        raise GeneratorLimitError(
                            'Generator record limit reached for this tenant')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise GeneratorConflictError(
                                'Generator record already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,generator_id,generator_label,'
                        'generator_key,site_label,site_key,capacity_label,'
                        'capacity_key,service_due_date,warning_window_days,'
                        'status,revision,created_by,created_at,updated_by,'
                        'updated_at,status_changed_at,maintenance_at,'
                        'retired_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,NULL,NULL)',
                        (tenant_id, candidate, generator_label,
                         generator_key, site_label, site_key, capacity_label,
                         capacity_key, due_iso, warning_window_days,
                         'in_service', actor, stamp, actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise GeneratorStorageError(
                            'Generator registry storage unavailable')
                    return self._public_record(row, moment)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise GeneratorConflictError(
                            'Generator record already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise GeneratorStorageError(
                        'Generator registry storage unavailable') from None
                except GeneratorError:
                    self._rollback_quietly()
                    raise
            raise GeneratorStorageError('Could not allocate generator id')

    def get_generator(self, tenant_id, generator_id, *, at=None):
        """Return one own-tenant public generator or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        generator_id = _clean_generator_id(generator_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_locked(self._db, tenant_id, generator_id)
            return None if row is None else self._public_record(row, moment)

    def update_status(self, tenant_id, generator_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append audit event."""
        if extra:
            raise GeneratorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        generator_id = _clean_generator_id(generator_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, generator_id)
                if row is None:
                    raise GeneratorNotFoundError(
                        'Generator record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise GeneratorStateError(
                        'Invalid generator status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise GeneratorStateError(
                        'Generator update time cannot precede the '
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
                    ' WHERE tenant_id=? AND generator_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp,
                     maintenance_at, retired_at, tenant_id, generator_id,
                     old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise GeneratorStorageError(
                        'Generator registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, generator_id, 'status_changed',
                    actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, generator_id)
                self._db.commit()
                if updated is None:
                    raise GeneratorStorageError(
                        'Generator registry storage unavailable')
                return self._public_record(updated, moment)
            except sqlite3.Error:
                self._rollback_quietly()
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
            except GeneratorError:
                self._rollback_quietly()
                raise

    def start_maintenance(self, tenant_id, generator_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, generator_id, 'maintenance', actor=actor, at=at)

    def return_to_service(self, tenant_id, generator_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, generator_id, 'in_service', actor=actor, at=at)

    def retire_generator(self, tenant_id, generator_id, *, actor=None,
                         at=None):
        return self.update_status(
            tenant_id, generator_id, 'retired', actor=actor, at=at)

    def record_run_hours(self, tenant_id, generator_id, *, run_hours_label,
                         actor=None, at=None, **extra):
        """Append one caller-supplied run-hours label to an own generator."""
        if extra:
            raise GeneratorValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        generator_id = _clean_generator_id(generator_id)
        run_hours_label, run_hours_key = _clean_label(
            run_hours_label, 'run_hours_label')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, generator_id)
                if row is None:
                    raise GeneratorNotFoundError(
                        'Generator record not found')
                if stamp < row['created_at']:
                    raise GeneratorStateError(
                        'Run hours time cannot precede generator creation')
                cursor = self._db.execute(
                    'INSERT INTO ' + RUN_HOURS_TABLE +
                    '(tenant_id,generator_id,run_hours_label,run_hours_key,'
                    'recorded_at,recorded_by) VALUES(?,?,?,?,?,?)',
                    (tenant_id, generator_id, run_hours_label, run_hours_key,
                     stamp, actor))
                run_hours_id = int(cursor.lastrowid)
                self._append_event_locked(
                    self._db, tenant_id, generator_id, 'run_hours_recorded',
                    actor, stamp, {
                        'run_hours_id': run_hours_id,
                        'run_hours_label': run_hours_label,
                        'recorded_at': stamp,
                    })
                public_row = {
                    'run_hours_id': run_hours_id,
                    'tenant_id': tenant_id,
                    'generator_id': generator_id,
                    'run_hours_label': run_hours_label,
                    'recorded_at': stamp,
                    'recorded_by': actor,
                }
                self._db.commit()
                return self._run_hours_public(public_row)
            except sqlite3.Error:
                self._rollback_quietly()
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
            except GeneratorError:
                self._rollback_quietly()
                raise

    def list_run_hours(self, tenant_id, *, generator_id=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant caller-supplied run-hours labels."""
        tenant_id = _clean_tenant_id(tenant_id)
        if generator_id is not None:
            generator_id = _clean_generator_id(generator_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if generator_id is not None:
            clauses.append('generator_id=?')
            params.append(generator_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RUN_HOURS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY run_hours_id ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
            return {'items': [self._run_hours_public(row) for row in rows],
                    'count': len(rows)}

    run_hours_history = list_run_hours

    def list_generators(self, tenant_id, *, status=None, site_label=None,
                        capacity_label=None, generator_label=None, due=None,
                        overdue=None, limit=DEFAULT_LIST_LIMIT, offset=0,
                        at=None):
        """List own-tenant generators created-newest first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        capacity_key = None
        if capacity_label is not None:
            capacity_key = _clean_label(capacity_label, 'capacity_label')[1]
        generator_key = None
        if generator_label is not None:
            generator_key = _clean_label(
                generator_label, 'generator_label')[1]
        if due is not None and type(due) is not bool:
            raise GeneratorValidationError('due must be a boolean')
        if overdue is not None and type(overdue) is not bool:
            raise GeneratorValidationError('overdue must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['r.tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('site_key', site_key),
                ('capacity_key', capacity_key),
                ('generator_key', generator_key)):
            if value is not None:
                clauses.append('r.' + column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    _RECORD_SELECT + ' WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY r.created_at DESC, r.generator_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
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

    def due_generators(self, tenant_id, *, include_overdue=True,
                       site_label=None, capacity_label=None, status=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return own active warning-window and optional overdue generators."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(include_overdue) is not bool:
            raise GeneratorValidationError(
                'include_overdue must be a boolean')
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        capacity_key = None
        if capacity_label is not None:
            capacity_key = _clean_label(capacity_label, 'capacity_label')[1]
        if status is not None:
            status = _validate_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['r.tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('r.site_key=?')
            params.append(site_key)
        if capacity_key is not None:
            clauses.append('r.capacity_key=?')
            params.append(capacity_key)
        if status is not None:
            clauses.append('r.status=?')
            params.append(status)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    _RECORD_SELECT + ' WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY r.service_due_date ASC, r.generator_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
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

    def overdue_generators(self, tenant_id, *, site_label=None,
                           capacity_label=None, limit=DEFAULT_LIST_LIMIT,
                           offset=0, at=None):
        return self.list_generators(
            tenant_id, overdue=True, site_label=site_label,
            capacity_label=capacity_label, limit=limit, offset=offset, at=at)

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic site/capacity/status rollups at one instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    _RECORD_SELECT + ' WHERE r.tenant_id=?'
                    ' ORDER BY r.site_key ASC, r.capacity_key ASC,'
                    ' r.generator_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
            by_status = {name: 0 for name in STATUSES}
            by_site = {}
            by_capacity = {}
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
                        (by_capacity, row['capacity_key'],
                         row['capacity_label'])):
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
            by_capacity_list = []
            for key in sorted(by_capacity):
                entry = by_capacity[key]
                by_capacity_list.append({
                    'group_key': entry['group_key'],
                    'capacity_label': entry['label'],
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
                'by_capacity': by_capacity_list,
            }

    def site_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_site': result['by_site'],
        }

    def capacity_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_capacity': result['by_capacity'],
        }

    def status_rollup(self, tenant_id, *, at=None):
        result = self.rollups(tenant_id, at=at)
        return {
            'tenant_id': result['tenant_id'],
            'evaluated_at': result['evaluated_at'],
            'evaluated_date': result['evaluated_date'],
            'by_status': result['by_status'],
        }

    site_capacity_status_rollups = rollups

    def list_events(self, tenant_id, *, generator_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only generator audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if generator_id is not None:
            generator_id = _clean_generator_id(generator_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if generator_id is not None:
            clauses.append('generator_id=?')
            params.append(generator_id)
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
                raise GeneratorStorageError(
                    'Generator registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


GeneratorRegistry = PilotGeneratorRegistry
PilotGeneratorStore = PilotGeneratorRegistry
GeneratorStore = PilotGeneratorRegistry

__all__ = [
    'ACTIVE_STATUSES',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_GENERATORS_PER_TENANT',
    'DEFAULT_WARNING_DAYS',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'GENERATOR_ID_PATTERN',
    'GENERATOR_ID_PREFIX',
    'GeneratorConflictError',
    'GeneratorError',
    'GeneratorLimitError',
    'GeneratorNotFoundError',
    'GeneratorPIIError',
    'GeneratorRegistry',
    'GeneratorSecretError',
    'GeneratorStateError',
    'GeneratorStorageError',
    'GeneratorStore',
    'GeneratorValidationError',
    'HARD_MAX_GENERATORS_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_WINDOW_DAYS',
    'PilotGeneratorRegistry',
    'PilotGeneratorStore',
    'RECORDS_TABLE',
    'RECORD_SOURCE',
    'REDACTED',
    'RUN_HOURS_TABLE',
    'STATUSES',
    'evaluate_due_flags',
]

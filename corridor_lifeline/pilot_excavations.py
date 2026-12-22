"""Tenant-scoped pilot excavation registry backend (A407, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_inspections.py`` (A367) stores asset inspection records with
  pending/completed lifecycle, calendar due/completed dates, results,
  next-due arithmetic and overdue inspection queries. It has no excavation
  labels, site/depth/unit fields, planned/open/backfilled/closed excavation
  status, per-record warning window or excavation site/status rollups. This
  module does not import, call, duplicate or edit A367 date/overdue logic.
- ``pilot_permits.py`` (A373) stores label-only permit records with
  active/suspended/revoked lifecycle and expiry-due warning windows; it has no
  excavation depth/unit/status or site/status rollup capability.
  ``pilot_maintenance_jobs.py`` (A318) schedules jobs with interval/backoff/due
  claims, not excavation records; ``pilot_water_usage.py`` (A397) stores water
  readings with thresholds/rollups, not excavation metadata; ``pilot_tank_
  registry.py`` (A365), ``pilot_fatigue_records.py`` (A385) and ``pilot_
  fatigue_plans.py`` (A396) cover tanks, duty/rest periods and fatigue plans.
- Repo-wide grep found no existing excavation registry capability and the
  suggested paths ``corridor_lifeline/pilot_excavations.py`` and
  ``tests/test_pilot_excavations.py`` were free on origin. A407 adds ONE new
  standalone backend module + NEW synthetic tests only, without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/styles/
  templates or any other lane's files. It composes only the existing private
  SQLite 0600/0700 ``prepare_private_sqlite`` pattern, strict tenant isolation,
  bounded opaque labels, immutable-retained records/append-only audit triggers,
  aware UTC timestamps and fixed secret-free errors.

Honesty boundary (caller-supplied values only):
Every excavation/site label, depth value and unit label, status label,
inspection-due date, warning window and actor is caller-supplied synthetic
input. This module stores label-only operational metadata and deterministic
date arithmetic only: it NEVER claims a real excavation, real inspection,
certification, safety approval, regulatory compliance determination, verified
depth measurement or external monitoring. Unit labels are an allowlist only;
this module performs no unit conversion, physical measurement, geospatial/GPS,
telematics, provider, network or external call. No contacts, emails, phone
numbers, customer names, prices, costs, currencies, licence/certificate
numbers, free-text notes or secrets are accepted, stored or generated. Public
records carry explicit honesty flags: ``record_source=
'caller_supplied_synthetic'``, ``caller_supplied_only=True``,
``real_inspection_verified=False``, ``certification_claimed=False``,
``regulatory_compliance_claimed=False`` and ``external_calls=0``. Synthetic
temp SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``EXCAVATION_FORMAT='atlasiq-pilot-excavation'``,
  ``EXCAVATION_VERSION=1``, ``RECORDS_TABLE='pilot_excavations'``,
  ``EVENTS_TABLE='pilot_excavation_events'``,
  ``EXCAVATION_ID_PREFIX='exc_'``,
  ``EXCAVATION_ID_PATTERN=r'^exc_[0-9a-f]{24}$'``,
  ``EXCAVATION_STATUSES=('planned','open','backfilled','closed')``,
  ``LEGAL_TRANSITIONS={'planned':('open','closed'),'open':('backfilled',
  'closed'),'backfilled':('closed',),'closed':()}``,
  ``DEPTH_UNITS=('mm','cm','m','in','ft')``,
  ``EVENT_ACTIONS=('excavation_created','status_changed')``,
  ``ROLLUP_GROUP_BYS=('site','status','site_status')``,
  ``EXCAVATION_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_DAYS=30``, ``MIN_WARNING_DAYS=0``,
  ``MAX_WARNING_DAYS=3650``, ``MAX_DEPTH_VALUE=100000.0``,
  ``CALLER_SUPPLIED_ONLY_NOTICE=...`` and label/query bounds.
- ``PilotExcavationRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``ExcavationRegistry``/``PilotExcavationStore``/``ExcavationStore``) stores
  own-tenant excavation records and append-only audit events in private SQLite
  tables ``pilot_excavations`` and ``pilot_excavation_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``
  supported; context manager; idempotent close; invalid/empty/directory/
  symlink paths rejected safely; closed stores refuse work). Future coordinated
  wiring should pass the existing private ``pilot.sqlite3`` path so existing
  private backup/restore snapshots include both tables without adding a new
  database file. Schema has no contact/email/phone/customer/compliance/
  certification/licence/price/cost/currency/GPS/telematics/device/provider/
  tracking/free-text-note/secret/password/token columns. SQLite triggers reject
  DELETE and every UPDATE of records except legal status transitions
  preserving immutable identity/labels/depth/unit/due-date/warning-window
  fields, revision +1 and nondecreasing updated/status-change timestamps;
  event rows reject UPDATE/DELETE (append-only immutable/retained).
- ``create_excavation(tenant_id, *, excavation_label, site_label, depth_value,
  unit_label, status, inspection_due_date, warning_days=30, actor=None,
  at=None, excavation_id=None, **extra)`` validates opaque bounded secret/
  PII-free ASCII labels (excavation/site labels <=128 chars; rejects
  whitespace, @/email/URLs, free text, controls, non-strings, overlong and
  secret-like values fixed secret-free), finite positive ``depth_value`` in
  ``(0, 100000]`` (no unit conversion; numeric int/float only, bool/string/NaN/
  inf/out-of-range rejected), allowlisted lowercase ``unit_label`` in
  ``DEPTH_UNITS`` (case-normalized), ``status`` in ``EXCAVATION_STATUSES``,
  strict calendar ``inspection_due_date`` (``date`` or ``YYYY-MM-DD`` string;
  no default invented), strict integer ``warning_days`` 0..3650 (default
  operational 30; caller-supplied value stored), opaque actor default
  ``system``, injected/explicit aware ``at`` and optional explicit ``exc_`` id.
  Extra fields are rejected fixed ``Unsupported fields are not accepted``.
  Generates ``exc_``+24 lowercase hex ids via optional deterministic
  ``id_generator(prefix)`` with bounded collision retry; explicit duplicate id
  in the caller tenant raises ``ExcavationConflictError('Excavation record
  already exists')`` with no mutation; same ids/labels/fields may exist
  independently across tenants. Atomically inserts one record (revision 1)
  plus one ``excavation_created`` audit event; failures write neither record
  nor event. Public keys: ``excavation_id``, ``tenant_id``,
  ``excavation_label``, ``site_label``, ``depth_value``, ``unit_label``,
  ``status``, ``is_planned``, ``is_open``, ``is_backfilled``, ``is_closed``,
  ``inspection_due_date``, ``warning_days``, ``evaluated_at``,
  ``days_until_due``, ``days_overdue``, ``is_due_today``, ``is_due_soon``,
  ``is_overdue``, ``created_at``, ``created_by``, ``updated_at``,
  ``updated_by``, ``status_changed_at``, ``revision``, ``record_source``,
  ``caller_supplied_only=True``, ``real_inspection_verified=False``,
  ``certification_claimed=False``,
  ``regulatory_compliance_claimed=False`` and ``external_calls=0``.
- Pure ``evaluate_due_flags(status, inspection_due_date, warning_days,
  as_of_date)`` validates and returns deterministic ``days_until_due``,
  ``days_overdue``, ``is_due_today``, ``is_due_soon``, ``is_overdue`` and
  ``is_active`` for a caller-supplied UTC date: closed records never have
  due/overdue flags; non-closed records have ``is_overdue`` iff
  ``due_date < as_of_date`` (negative days_until_due), ``is_due_today`` iff
  equal, and ``is_due_soon`` iff ``0 <= days_until_due <= warning_days``
  (inclusive warning window; warning_days=0 means only due today). No clock,
  I/O or external lookup in the pure helper.
- Lifecycle: ``draft`` is not used; records start at caller-supplied allowlisted
  status. Only ``planned -> open``, ``planned -> closed``, ``open ->
  backfilled``, ``open -> closed``, ``backfilled -> closed`` are legal;
  ``closed`` is terminal; same/repeat/illegal transitions raise fixed
  ``ExcavationStateError('Invalid excavation status transition')`` with no
  mutation. ``update_status(tenant_id, excavation_id, status, *, actor=None,
  at=None, **extra)`` plus convenience ``open_excavation`` (alias
  ``start_excavation``), ``backfill_excavation`` and ``close_excavation``
  require the transition timestamp (explicit aware ``at`` or injected clock)
  not to precede the record's previous ``updated_at``/``status_changed_at``
  (fixed ``ExcavationStateError('Excavation update time cannot precede the
  previous update')``), increment revision, update updated/status-change
  metadata and atomically append one ``status_changed`` event with
  ``from_status``/``to_status``/``revision``. Missing/foreign ids raise generic
  ``ExcavationNotFoundError('Excavation record not found')``.
- ``get_excavation(tenant_id, excavation_id, *, at=None)`` returns one own
  public record evaluated at the explicit/injected instant or ``None`` for
  missing/foreign ids. ``list_excavations(tenant_id, *, status=None,
  site_label=None, excavation_label=None, unit_label=None, due_soon=None,
  overdue=None, limit=200, offset=0, at=None)`` returns ``{'items', 'count',
  'evaluated_at'}`` ordered ``inspection_due_date ASC, excavation_id ASC``
  with validated optional status/site/excavation/unit filters, strict-boolean
  due_soon/overdue filters and strict bounded pagination (limit 1..500, offset
  0..100000). ``due_excavations(tenant_id, *, include_overdue=True,
  site_label=None, status=None, limit=200, offset=0, at=None)`` returns own
  non-closed records with ``is_due_soon`` (and optionally ``is_overdue``) in
  the same deterministic order with ``evaluated_at`` and ``include_overdue``;
  ``overdue_excavations`` wraps the overdue filter.
- Deterministic rollups: ``rollup_excavations(tenant_id, *, group_by='site',
  site_label=None, status=None, at=None)`` supports ``group_by`` in
  ``ROLLUP_GROUP_BYS`` and returns an envelope with tenant_id/group_by/
  evaluated_at/excavation_count/active_count/closed_count/overdue_count/
  due_soon_count/status_counts/groups/group_count. Groups are deterministic:
  ``site`` by casefold site key (site_label + site_count=1 + counts +
  max_depth_by_unit), ``status`` in allowlist order (site_count + status
  counts), ``site_status`` by site key then status order; every group includes
  group_key, excavation_count, active_count, closed_count, overdue_count,
  due_soon_count, status_counts and max_depth_by_unit (max caller-supplied
  depth per unit label, no cross-unit sum/conversion). Convenience
  ``site_rollup``/``status_rollup``/``site_status_rollup`` delegate.
- ``list_events(tenant_id, *, excavation_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events ``{'items', 'count'}`` with fixed
  keys ``event_id``, ``tenant_id``, ``excavation_id``, ``action``, ``actor``,
  ``at``, ``detail`` and strict validated filters/pagination. Detail contains
  only structural record/transition summaries with no secrets/free text.
- Strict tenant isolation: every read/write/rollup/event/query filters by own
  ``tenant_id``; same ids/labels/depths/units/dates/statuses may exist
  independently across tenants; foreign/missing reads return None/empty/
  generic not-found. All validation/secret/conflict/notfound/state/storage/
  clock/id-generator errors are fixed bounded secret-free messages with
  status/code attributes and never echo raw inputs, ids, labels, secrets or
  paths. Injected clock accepts aware datetime/ISO-8601/finite epoch seconds
  normalized UTC microseconds; bad clocks fail closed. Imports only stdlib
  plus ``prepare_private_sqlite``. No network, GPS, telematics, dispatch,
  paging, email, notification, payment, provider, deployment or external call
  occurs. Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

EXCAVATION_FORMAT = 'atlasiq-pilot-excavation'
EXCAVATION_VERSION = 1
RECORDS_TABLE = 'pilot_excavations'
EVENTS_TABLE = 'pilot_excavation_events'
EXCAVATION_ID_PREFIX = 'exc_'
EXCAVATION_ID_BYTES = 12
EXCAVATION_ID_PATTERN = r'^exc_[0-9a-f]{24}$'
_EXCAVATION_ID_RE = re.compile(EXCAVATION_ID_PATTERN)
EXCAVATION_STATUSES = ('planned', 'open', 'backfilled', 'closed')
LEGAL_TRANSITIONS = {
    'planned': ('open', 'closed'),
    'open': ('backfilled', 'closed'),
    'backfilled': ('closed',),
    'closed': (),
}
DEPTH_UNITS = ('mm', 'cm', 'm', 'in', 'ft')
EVENT_ACTIONS = ('excavation_created', 'status_changed')
ROLLUP_GROUP_BYS = ('site', 'status', 'site_status')
EXCAVATION_SOURCE = 'caller_supplied_synthetic'
CALLER_SUPPLIED_ONLY_NOTICE = (
    'Synthetic caller-supplied excavation labels, depths, dates and windows '
    'only; not a real inspection, certification, safety approval or regulatory '
    'compliance determination.'
)
DEFAULT_WARNING_DAYS = 30
MIN_WARNING_DAYS = 0
MAX_WARNING_DAYS = 3650
MAX_DEPTH_VALUE = 100000.0
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5

_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]*$')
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

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    excavation_id TEXT NOT NULL,
    excavation_label TEXT NOT NULL,
    excavation_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    depth_value REAL NOT NULL CHECK(
        depth_value > 0.0 AND depth_value <= 100000.0),
    unit_label TEXT NOT NULL CHECK(
        unit_label IN ('mm','cm','m','in','ft')),
    status TEXT NOT NULL CHECK(
        status IN ('planned','open','backfilled','closed')),
    inspection_due_date TEXT NOT NULL,
    warning_days INTEGER NOT NULL CHECK(
        warning_days >= 0 AND warning_days <= 3650),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, excavation_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_excavations_tenant_due
    ON {RECORDS_TABLE}(tenant_id, inspection_due_date ASC, excavation_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_excavations_tenant_site
    ON {RECORDS_TABLE}(tenant_id, site_key, inspection_due_date ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_excavations_tenant_status
    ON {RECORDS_TABLE}(tenant_id, status, inspection_due_date ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    excavation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'excavation_created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_excavation_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_excavations_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot excavations are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_excavations_lifecycle_only
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.excavation_id = OLD.excavation_id
        AND NEW.excavation_label = OLD.excavation_label
        AND NEW.excavation_key = OLD.excavation_key
        AND NEW.site_label = OLD.site_label
        AND NEW.site_key = OLD.site_key
        AND NEW.depth_value = OLD.depth_value
        AND NEW.unit_label = OLD.unit_label
        AND NEW.inspection_due_date = OLD.inspection_due_date
        AND NEW.warning_days = OLD.warning_days
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'planned' AND NEW.status IN ('open','closed'))
            OR
            (OLD.status = 'open' AND NEW.status IN ('backfilled','closed'))
            OR
            (OLD.status = 'backfilled' AND NEW.status = 'closed')
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot excavations only allow legal status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_excavation_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot excavation events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_excavation_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot excavation events are append-only'); END;
"""


class ExcavationError(ValueError):
    """Fixed, secret-free excavation registry error base."""

    status = 400
    code = 'excavation_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ExcavationValidationError(ExcavationError):
    status = 422
    code = 'excavation_validation_error'


class ExcavationSecretError(ExcavationValidationError):
    code = 'excavation_secret_error'


class ExcavationNotFoundError(ExcavationError):
    status = 404
    code = 'excavation_not_found'


class ExcavationConflictError(ExcavationError):
    status = 409
    code = 'excavation_conflict'


class ExcavationStateError(ExcavationError):
    status = 409
    code = 'excavation_state_error'


class ExcavationStorageError(ExcavationError):
    status = 503
    code = 'excavation_storage_unavailable'


def _clean_label(value, label, max_length=MAX_LABEL_LENGTH):
    if (not isinstance(value, str) or not value
            or len(value) > max_length or not _LABEL_RE.fullmatch(value)):
        raise ExcavationValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise ExcavationSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_tenant_id(value):
    return _clean_label(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    if value is None:
        return 'system'
    return _clean_label(value, 'actor', MAX_ACTOR_LENGTH)


def _clean_excavation_id(value):
    if (not isinstance(value, str)
            or _EXCAVATION_ID_RE.fullmatch(value) is None):
        raise ExcavationValidationError('excavation_id is invalid')
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in EXCAVATION_STATUSES:
        raise ExcavationValidationError(
            'status must be one of: ' + ', '.join(EXCAVATION_STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ExcavationValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_unit_label(value):
    if (not isinstance(value, str) or not value
            or value != value.strip()):
        raise ExcavationValidationError(
            'unit_label must be one of: ' + ', '.join(DEPTH_UNITS))
    normalized = value.lower()
    if normalized not in DEPTH_UNITS:
        raise ExcavationValidationError(
            'unit_label must be one of: ' + ', '.join(DEPTH_UNITS))
    if _SECRET_TEXT.search(value):
        raise ExcavationSecretError(
            'unit_label must not contain secret-like values')
    return normalized


def _clean_depth_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExcavationValidationError(
            'depth_value must be a finite positive number in range')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ExcavationValidationError(
            'depth_value must be a finite positive number in range') from None
    if (not math.isfinite(number) or number <= 0.0
            or number > MAX_DEPTH_VALUE):
        raise ExcavationValidationError(
            'depth_value must be a finite positive number in range')
    return number


def _clean_warning_days(value):
    if (type(value) is not int
            or not MIN_WARNING_DAYS <= value <= MAX_WARNING_DAYS):
        raise ExcavationValidationError(
            'warning_days must be an integer from %d to %d'
            % (MIN_WARNING_DAYS, MAX_WARNING_DAYS))
    return value


def _clean_date(value, label='inspection_due_date'):
    if isinstance(value, datetime):
        raise ExcavationValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise ExcavationValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise ExcavationValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format') from None


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ExcavationValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ExcavationValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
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


def evaluate_due_flags(status, inspection_due_date, warning_days, as_of_date):
    """Pure deterministic due/overdue flags for caller-supplied values."""
    status = _validate_status(status)
    due = _clean_date(inspection_due_date, 'inspection_due_date')
    warning_days = _clean_warning_days(warning_days)
    today = _clean_date(as_of_date, 'as_of_date')
    days_until = (due - today).days
    active = status != 'closed'
    overdue = active and days_until < 0
    due_today = active and days_until == 0
    due_soon = active and 0 <= days_until <= warning_days
    return {
        'inspection_due_date': due.isoformat(),
        'warning_days': warning_days,
        'as_of_date': today.isoformat(),
        'is_active': active,
        'days_until_due': days_until,
        'days_overdue': max(0, -days_until) if overdue else 0,
        'is_due_today': due_today,
        'is_due_soon': due_soon,
        'is_overdue': overdue,
    }


class PilotExcavationRegistry:
    """Private SQLite-backed tenant excavation registry + due/rollup queries."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ExcavationValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ExcavationValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise ExcavationValidationError(
                'id_generator must be callable')
        self._id_generator = id_generator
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
            raise ExcavationStorageError(
                'Excavation registry storage unavailable') from None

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
            raise ExcavationStorageError(
                'Excavation registry storage unavailable')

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
                raise ExcavationError(
                    'Excavation clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ExcavationError(
                    'Excavation clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise ExcavationValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_excavation_id(self):
        if self._id_generator is None:
            return (EXCAVATION_ID_PREFIX
                    + secrets.token_hex(EXCAVATION_ID_BYTES))
        try:
            value = self._id_generator(EXCAVATION_ID_PREFIX)
        except Exception:
            raise ExcavationError(
                'Excavation id generator is invalid') from None
        if (not isinstance(value, str)
                or _EXCAVATION_ID_RE.fullmatch(value) is None):
            raise ExcavationError('Excavation id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, excavation_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND excavation_id=?',
                (tenant_id, excavation_id)).fetchone()
        except sqlite3.Error:
            raise ExcavationStorageError(
                'Excavation registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, excavation_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,excavation_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, excavation_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ExcavationStorageError(
                'Excavation registry storage unavailable') from None

    @staticmethod
    def _public_record(row, moment):
        status = row['status']
        if status not in EXCAVATION_STATUSES:
            raise ExcavationStorageError(
                'Excavation registry storage unavailable')
        flags = evaluate_due_flags(
            status, row['inspection_due_date'], int(row['warning_days']),
            moment.date())
        return {
            'excavation_id': row['excavation_id'],
            'tenant_id': row['tenant_id'],
            'excavation_label': row['excavation_label'],
            'site_label': row['site_label'],
            'depth_value': float(row['depth_value']),
            'unit_label': row['unit_label'],
            'status': status,
            'is_planned': status == 'planned',
            'is_open': status == 'open',
            'is_backfilled': status == 'backfilled',
            'is_closed': status == 'closed',
            'inspection_due_date': row['inspection_due_date'],
            'warning_days': int(row['warning_days']),
            'evaluated_at': _iso(moment),
            'days_until_due': flags['days_until_due'],
            'days_overdue': flags['days_overdue'],
            'is_due_today': flags['is_due_today'],
            'is_due_soon': flags['is_due_soon'],
            'is_overdue': flags['is_overdue'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'revision': int(row['revision']),
            'record_source': EXCAVATION_SOURCE,
            'caller_supplied_only': True,
            'real_inspection_verified': False,
            'certification_claimed': False,
            'regulatory_compliance_claimed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ExcavationStorageError(
                'Excavation registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ExcavationStorageError(
                'Excavation registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'excavation_id': row['excavation_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_excavation(self, tenant_id, *, excavation_label, site_label,
                          depth_value, unit_label, status,
                          inspection_due_date,
                          warning_days=DEFAULT_WARNING_DAYS, actor=None,
                          at=None, excavation_id=None, **extra):
        """Create one own-tenant excavation record plus created event."""
        if extra:
            raise ExcavationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        excavation_label = _clean_label(
            excavation_label, 'excavation_label')
        site_label = _clean_label(site_label, 'site_label')
        depth_value = _clean_depth_value(depth_value)
        unit_label = _clean_unit_label(unit_label)
        status = _validate_status(status)
        due_iso = _clean_date(
            inspection_due_date, 'inspection_due_date').isoformat()
        warning_days = _clean_warning_days(warning_days)
        actor = _clean_actor(actor)
        explicit_id = excavation_id is not None
        if explicit_id:
            excavation_id = _clean_excavation_id(excavation_id)
        excavation_key = excavation_label.casefold()
        site_key = site_label.casefold()
        detail = {
            'excavation_label': excavation_label,
            'site_label': site_label,
            'depth_value': depth_value,
            'unit_label': unit_label,
            'status': status,
            'inspection_due_date': due_iso,
            'warning_days': warning_days,
            'revision': 1,
            'record_source': EXCAVATION_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (excavation_id if explicit_id
                             else self._new_excavation_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ExcavationConflictError(
                                'Excavation record already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,excavation_id,excavation_label,'
                        'excavation_key,site_label,site_key,depth_value,'
                        'unit_label,status,inspection_due_date,warning_days,'
                        'created_at,created_by,updated_at,updated_by,'
                        'status_changed_at,revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)',
                        (tenant_id, candidate, excavation_label,
                         excavation_key, site_label, site_key, depth_value,
                         unit_label, status, due_iso, warning_days, stamp,
                         actor, stamp, actor, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'excavation_created',
                        actor, stamp, detail)
                    row = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise ExcavationStorageError(
                            'Excavation registry storage unavailable')
                    return self._public_record(row, moment)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ExcavationConflictError(
                            'Excavation record already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ExcavationStorageError(
                        'Excavation registry storage unavailable') from None
                except ExcavationError:
                    self._rollback_quietly()
                    raise
            raise ExcavationStorageError(
                'Could not allocate excavation id')

    def get_excavation(self, tenant_id, excavation_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        excavation_id = _clean_excavation_id(excavation_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_locked(self._db, tenant_id, excavation_id)
            return None if row is None else self._public_record(row, moment)

    def update_status(self, tenant_id, excavation_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal status transition and append a status event."""
        if extra:
            raise ExcavationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        excavation_id = _clean_excavation_id(excavation_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(
                    self._db, tenant_id, excavation_id)
                if row is None:
                    raise ExcavationNotFoundError(
                        'Excavation record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ExcavationStateError(
                        'Invalid excavation status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise ExcavationStateError(
                        'Excavation update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?'
                    ' WHERE tenant_id=? AND excavation_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, tenant_id,
                     excavation_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ExcavationStorageError(
                        'Excavation registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, excavation_id, 'status_changed',
                    actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, excavation_id)
                self._db.commit()
                if updated is None:
                    raise ExcavationStorageError(
                        'Excavation registry storage unavailable')
                return self._public_record(updated, moment)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ExcavationStorageError(
                    'Excavation registry storage unavailable') from None
            except ExcavationError:
                self._rollback_quietly()
                raise

    def open_excavation(self, tenant_id, excavation_id, *, actor=None,
                        at=None):
        return self.update_status(
            tenant_id, excavation_id, 'open', actor=actor, at=at)

    def backfill_excavation(self, tenant_id, excavation_id, *, actor=None,
                            at=None):
        return self.update_status(
            tenant_id, excavation_id, 'backfilled', actor=actor, at=at)

    def close_excavation(self, tenant_id, excavation_id, *, actor=None,
                         at=None):
        return self.update_status(
            tenant_id, excavation_id, 'closed', actor=actor, at=at)

    start_excavation = open_excavation
    backfill = backfill_excavation

    def list_excavations(self, tenant_id, *, status=None, site_label=None,
                         excavation_label=None, unit_label=None,
                         due_soon=None, overdue=None,
                         limit=DEFAULT_QUERY_LIMIT, offset=0, at=None):
        """List own-tenant excavation records due-date first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label').casefold()
        excavation_key = None
        if excavation_label is not None:
            excavation_key = _clean_label(
                excavation_label, 'excavation_label').casefold()
        unit = None
        if unit_label is not None:
            unit = _clean_unit_label(unit_label)
        if due_soon is not None and type(due_soon) is not bool:
            raise ExcavationValidationError('due_soon must be a boolean')
        if overdue is not None and type(overdue) is not bool:
            raise ExcavationValidationError('overdue must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('site_key', site_key),
                ('excavation_key', excavation_key), ('unit_label', unit)):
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
                    + ' ORDER BY inspection_due_date ASC, excavation_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ExcavationStorageError(
                    'Excavation registry storage unavailable') from None
            cards = [self._public_record(row, moment) for row in rows]
            if due_soon is not None:
                cards = [card for card in cards
                         if card['is_due_soon'] is due_soon]
            if overdue is not None:
                cards = [card for card in cards
                         if card['is_overdue'] is overdue]
            page = cards[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': _iso(moment)}

    def due_excavations(self, tenant_id, *, include_overdue=True,
                        site_label=None, status=None,
                        limit=DEFAULT_QUERY_LIMIT, offset=0, at=None):
        """Return own non-closed records due soon and optionally overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(include_overdue) is not bool:
            raise ExcavationValidationError(
                'include_overdue must be a boolean')
        if status is not None:
            status = _validate_status(status)
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label').casefold()
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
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
                    + ' ORDER BY inspection_due_date ASC, excavation_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ExcavationStorageError(
                    'Excavation registry storage unavailable') from None
            cards = [self._public_record(row, moment) for row in rows]
            cards = [card for card in cards
                     if card['is_due_soon']
                     or (include_overdue and card['is_overdue'])]
            page = cards[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': _iso(moment),
                    'include_overdue': include_overdue}

    def overdue_excavations(self, tenant_id, *, limit=DEFAULT_QUERY_LIMIT,
                            offset=0, at=None):
        return self.list_excavations(
            tenant_id, overdue=True, limit=limit, offset=offset, at=at)

    def rollup_excavations(self, tenant_id, *, group_by='site',
                           site_label=None, status=None, at=None):
        """Deterministically aggregate own-tenant records by site/status."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(group_by, str) or group_by not in ROLLUP_GROUP_BYS:
            raise ExcavationValidationError(
                'group_by must be one of: ' + ', '.join(ROLLUP_GROUP_BYS))
        site_key_filter = None
        if site_label is not None:
            site_key_filter = _clean_label(
                site_label, 'site_label').casefold()
        if status is not None:
            status = _validate_status(status)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key_filter is not None:
            clauses.append('site_key=?')
            params.append(site_key_filter)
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
                    + ' ORDER BY site_key ASC, inspection_due_date ASC,'
                    ' excavation_id ASC', params).fetchall()
            except sqlite3.Error:
                raise ExcavationStorageError(
                    'Excavation registry storage unavailable') from None
            groups = {}
            totals = {
                'count': 0, 'active': 0, 'closed': 0, 'overdue': 0,
                'due_soon': 0,
                'status_counts': {name: 0 for name in EXCAVATION_STATUSES},
            }
            status_order = {name: i for i, name in enumerate(
                EXCAVATION_STATUSES)}
            for row in rows:
                card = self._public_record(row, moment)
                row_status = card['status']
                status_key = status_order[row_status]
                if group_by == 'site':
                    key = row['site_key']
                    sort_key = (row['site_key'], 0)
                elif group_by == 'status':
                    key = row_status
                    sort_key = (status_key, '')
                else:
                    key = row['site_key'] + ':' + row_status
                    sort_key = (row['site_key'], status_key)
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'excavation_count': 0,
                        'active_count': 0,
                        'closed_count': 0,
                        'overdue_count': 0,
                        'due_soon_count': 0,
                        'status_counts': {
                            name: 0 for name in EXCAVATION_STATUSES},
                        'max_depth_by_unit': {},
                        'site_keys': set(),
                        'sort_key': sort_key,
                    }
                    if group_by in ('site', 'site_status'):
                        group['site_label'] = row['site_label']
                    if group_by in ('status', 'site_status'):
                        group['status'] = row_status
                    groups[key] = group
                group['site_keys'].add(row['site_key'])
                group['excavation_count'] += 1
                group['status_counts'][row_status] += 1
                if row_status == 'closed':
                    group['closed_count'] += 1
                    totals['closed'] += 1
                else:
                    group['active_count'] += 1
                    totals['active'] += 1
                if card['is_overdue']:
                    group['overdue_count'] += 1
                    totals['overdue'] += 1
                if card['is_due_soon']:
                    group['due_soon_count'] += 1
                    totals['due_soon'] += 1
                unit = card['unit_label']
                previous = group['max_depth_by_unit'].get(unit)
                if previous is None or card['depth_value'] > previous:
                    group['max_depth_by_unit'][unit] = card['depth_value']
                totals['count'] += 1
                totals['status_counts'][row_status] += 1
            public_groups = []
            for group in sorted(groups.values(),
                                key=lambda item: item['sort_key']):
                entry = {
                    'group_key': group['group_key'],
                    'excavation_count': group['excavation_count'],
                    'site_count': len(group['site_keys']),
                    'active_count': group['active_count'],
                    'closed_count': group['closed_count'],
                    'overdue_count': group['overdue_count'],
                    'due_soon_count': group['due_soon_count'],
                    'status_counts': dict(group['status_counts']),
                    'max_depth_by_unit': {
                        unit: group['max_depth_by_unit'][unit]
                        for unit in sorted(group['max_depth_by_unit'])
                    },
                }
                if 'site_label' in group:
                    entry['site_label'] = group['site_label']
                if 'status' in group:
                    entry['status'] = group['status']
                public_groups.append(entry)
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'evaluated_at': _iso(moment),
                'excavation_count': totals['count'],
                'active_count': totals['active'],
                'closed_count': totals['closed'],
                'overdue_count': totals['overdue'],
                'due_soon_count': totals['due_soon'],
                'status_counts': dict(totals['status_counts']),
                'groups': public_groups,
                'group_count': len(public_groups),
            }

    def site_rollup(self, tenant_id, *, site_label=None, status=None, at=None):
        return self.rollup_excavations(
            tenant_id, group_by='site', site_label=site_label,
            status=status, at=at)

    def status_rollup(self, tenant_id, *, site_label=None, status=None,
                      at=None):
        return self.rollup_excavations(
            tenant_id, group_by='status', site_label=site_label,
            status=status, at=at)

    def site_status_rollup(self, tenant_id, *, site_label=None, status=None,
                           at=None):
        return self.rollup_excavations(
            tenant_id, group_by='site_status', site_label=site_label,
            status=status, at=at)

    def list_events(self, tenant_id, *, excavation_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only excavation events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if excavation_id is not None:
            excavation_id = _clean_excavation_id(excavation_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if excavation_id is not None:
            clauses.append('excavation_id=?')
            params.append(excavation_id)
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
                raise ExcavationStorageError(
                    'Excavation registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ExcavationRegistry = PilotExcavationRegistry
PilotExcavationStore = PilotExcavationRegistry
ExcavationStore = PilotExcavationRegistry

__all__ = [
    'CALLER_SUPPLIED_ONLY_NOTICE',
    'DEFAULT_QUERY_LIMIT',
    'DEFAULT_WARNING_DAYS',
    'DEPTH_UNITS',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'EXCAVATION_FORMAT',
    'EXCAVATION_ID_BYTES',
    'EXCAVATION_ID_PATTERN',
    'EXCAVATION_ID_PREFIX',
    'EXCAVATION_SOURCE',
    'EXCAVATION_STATUSES',
    'EXCAVATION_VERSION',
    'ExcavationConflictError',
    'ExcavationError',
    'ExcavationNotFoundError',
    'ExcavationRegistry',
    'ExcavationSecretError',
    'ExcavationStateError',
    'ExcavationStorageError',
    'ExcavationStore',
    'ExcavationValidationError',
    'ID_ALLOCATION_ATTEMPTS',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_LENGTH',
    'MAX_DEPTH_VALUE',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_DAYS',
    'MIN_WARNING_DAYS',
    'PilotExcavationRegistry',
    'PilotExcavationStore',
    'RECORDS_TABLE',
    'ROLLUP_GROUP_BYS',
    'evaluate_due_flags',
]

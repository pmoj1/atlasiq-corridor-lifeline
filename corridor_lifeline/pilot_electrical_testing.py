"""Tenant-scoped pilot electrical test-and-tag registry backend (A415, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_energy_isolation.py`` (A413) stores energy isolation records with
  isolation/equipment/point/method labels and applied/verified/released/
  cancelled lifecycle; it has no electrical asset/equipment-type/site/test-
  type/tag labels, inspection-due dates, warning windows or due/overdue flags.
- ``pilot_rigging.py`` (A411) stores rigging asset/type/site labels, rated
  capacity/unit, inspection_due_date/warning_window_days, in_service/
  quarantined/retired lifecycle, due queries and site/type rollups. It has no
  electrical test-and-tag labels/dates or recorded/tested/tagged/closed
  lifecycle. Its patterns are composed here without importing, editing or
  duplicating its tables, capacity parsing or domain evaluation.
- ``pilot_lifting_equipment.py`` (A405), ``pilot_excavations.py`` (A407),
  ``pilot_hot_work_permits.py`` (A409), ``pilot_confined_spaces.py`` (A408),
  ``pilot_scaffolding.py`` (A406), ``pilot_cranes.py`` (A410),
  ``pilot_inspections.py`` (A367), ``pilot_energy_isolation.py`` (A413) and
  neighbouring pilot registries cover distinct asset/permit/isolation domains.
  Repo-wide grep found no electrical test-and-tag registry capability and the
  suggested paths ``corridor_lifeline/pilot_electrical_testing.py`` and
  ``tests/test_pilot_electrical_testing.py`` were free on origin. A415 adds ONE
  new standalone backend module + NEW synthetic tests only, without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/styles/
  templates or any other lane's files. It composes the established private
  SQLite 0600/0700 ``prepare_private_sqlite`` pattern, strict tenant isolation,
  bounded secret/PII-free labels, immutable-retained records with append-only
  audit triggers, aware UTC timestamps and fixed secret-free errors.

Honesty boundary (caller-supplied labels and dates only):
Every asset/equipment-type/site/test-type/tag label, inspection-due date,
warning window and actor is caller-supplied synthetic input. This module
stores label-only operational metadata and deterministic calendar arithmetic
only: it NEVER performs or schedules a real electrical test, insulation
resistance/earth continuity test, tag verification, certification, safety
approval, regulatory compliance determination, device/sensor integration,
live monitoring or external call. No real people/PII, contact channels,
customer names, certificate/serial numbers, prices, costs, currencies,
free-text notes or secrets are accepted, stored or generated. Public records
carry ``record_source='caller_supplied_synthetic'``,
``labels_only=True``, ``external_calls=0`` and all other honesty flags False
(``real_electrical_test_verified``, ``test_performed``, ``tag_verified``,
``certification_claimed``, ``safety_approval_claimed``,
``regulatory_compliance_claimed``, ``live_monitoring_feed``). Synthetic temp
SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``RECORDS_TABLE='pilot_electrical_testing_records'``,
  ``EVENTS_TABLE='pilot_electrical_testing_events'``,
  ``RECORD_ID_PREFIX='elt_'``, ``RECORD_ID_PATTERN=r'^elt_[0-9a-f]{24}$'``,
  ``STATUSES=('recorded','tested','tagged','closed')``,
  ``ACTIVE_STATUSES=('recorded','tested','tagged')``,
  ``LEGAL_TRANSITIONS={'recorded':('tested','closed'),'tested':('tagged',
  'closed'),'tagged':('closed',),'closed':()}``,
  ``TERMINAL_STATUSES=('closed',)``, ``EVENT_ACTIONS=('created',
  'status_changed')``,
  ``GROUP_BYS=('site','equipment_type','test_type','status')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_DAYS=3650``,
  ``DEFAULT_MAX_RECORDS_PER_TENANT=5000`` /
  ``HARD_MAX_RECORDS_PER_TENANT=10000``, label/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotElectricalTestingRegistry(path, *, now=None, id_generator=None,
  max_records_per_tenant=5000)`` (aliases ``ElectricalTestingRegistry``,
  ``PilotElectricalTestingStore``, ``ElectricalTestingStore``) stores
  own-tenant records and append-only audit events in private SQLite tables
  ``pilot_electrical_testing_records`` and
  ``pilot_electrical_testing_events`` via ``prepare_private_sqlite`` (0600
  file / 0700 directory; ``:memory:``; context manager; idempotent close;
  invalid/empty/directory/symlink paths rejected safely; closed stores refuse
  work). Future coordinated wiring should pass the existing private
  ``pilot.sqlite3`` path so existing private backup/restore snapshots include
  both tables without adding a new database file. Schema has no contact/email/
  phone/customer/compliance/certification/licence/price/cost/currency/GPS/
  telematics/device/provider/tracking/notes/description/free-text/secret/
  password/token columns. SQLite triggers reject DELETE and every UPDATE of
  records except legal lifecycle transitions preserving immutable identity/
  labels/due-date/warning-window/created fields, revision +1 and nondecreasing
  updated/status-change timestamps (updated_at=status_changed_at); event rows
  reject UPDATE/DELETE (append-only immutable/retained).
- ``create_record(tenant_id, *, asset_label, equipment_type_label, site_label,
  test_type_label, tag_label, inspection_due_date,
  warning_window_days=30, actor=None, at=None, record_id=None, **extra)``
  validates clean bounded trimmed UTF-8/control-free secret/PII-free labels
  (max 160 chars; email/phone/URL/secret patterns rejected; NFKC/whitespace/
  casefold keys for filters/rollups while preserving trimmed display),
  strict ``YYYY-MM-DD`` calendar ``inspection_due_date`` (``date`` or strict
  string; no default invented), strict integer ``warning_window_days`` 0..3650
  (default operational 30; no bool/float/string), bounded actor (default
  ``system``; secret/PII-like actor text stored ``[REDACTED]``), injected/
  explicit aware ``at`` and optional explicit ``elt_`` id. Extra fields are
  rejected fixed ``Unsupported fields are not accepted``. Generates
  ``elt_``+24 lowercase hex ids via optional deterministic
  ``id_generator(prefix)`` with bounded collision retry; explicit duplicate id
  in caller tenant raises ``ElectricalTestingConflictError('Electrical
  testing record already exists')`` no mutation; per-tenant total cap enforced
  transactionally (``ElectricalTestingLimitError('Electrical testing record
  limit reached for this tenant')``); same ids/labels/dates may exist
  independently across tenants. Atomically inserts one ``recorded`` record
  (revision 1) plus one ``created`` event; failures write neither record nor
  event. Public keys: ``record_id``, ``tenant_id``, ``asset_label``,
  ``equipment_type_label``, ``site_label``, ``test_type_label``, ``tag_label``,
  ``inspection_due_date``, ``warning_window_days``, ``status``,
  ``is_recorded``, ``is_tested``, ``is_tagged``, ``is_closed``,
  ``evaluated_at``, ``evaluated_date``, ``days_until_due``,
  ``is_in_warning_window``, ``is_due``, ``is_overdue``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``revision``, ``record_source``, ``labels_only=True``,
  ``real_electrical_test_verified=False``, ``test_performed=False``,
  ``tag_verified=False``, ``certification_claimed=False``,
  ``safety_approval_claimed=False``,
  ``regulatory_compliance_claimed=False``, ``live_monitoring_feed=False``
  and ``external_calls=0``.
- Pure ``evaluate_due_flags(status, inspection_due_date,
  warning_window_days, as_of_date)`` validates and returns deterministic
  ``days_until_due=(inspection_due_date-as_of_date).days``,
  ``is_active=status!='closed'``, ``is_overdue=active and days_until_due<0``
  (strict: due date itself not overdue), ``is_in_warning_window=active and
  0<=days_until_due<=warning_window_days`` (inclusive; zero means only due
  today) and ``is_due=active and days_until_due<=warning_window_days``
  (warning window or overdue). Closed records always report all three flags
  False while retaining deterministic signed ``days_until_due``. Every read/
  list/due/rollup evaluates at one explicit/injected aware UTC instant and
  reports ``evaluated_at``/``evaluated_date``.
- Lifecycle: initial status ``recorded``; legal transitions only ``recorded
  -> tested | closed``, ``tested -> tagged | closed``, ``tagged -> closed``;
  ``closed`` is terminal; same-status/repeat/illegal transitions raise fixed
  ``ElectricalTestingStateError('Invalid electrical testing record status
  transition')`` no mutation. ``update_status(tenant_id, record_id, status,
  *, actor=None, at=None, **extra)`` plus wrappers ``mark_tested``,
  ``mark_tagged`` and ``close_record`` require explicit/injected timestamp not
  before previous updated/status_changed time (fixed
  ``ElectricalTestingStateError('Electrical testing update time cannot
  precede the previous update')``), increment revision, update updated/
  status-changed metadata and atomically append one ``status_changed`` event
  with ``from_status``/``to_status``/``revision``. Missing/foreign ids raise
  generic ``ElectricalTestingNotFoundError('Electrical testing record not
  found')``.
- ``get_record(tenant_id, record_id, *, at=None)`` returns own public record
  evaluated at instant or ``None`` foreign/missing. ``list_records(tenant_id,
  *, status=None, site_label=None, equipment_type_label=None,
  test_type_label=None, tag_label=None, due=None, overdue=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','evaluated_at',
  'evaluated_date'}`` ordered ``created_at DESC, record_id ASC`` with
  validated status/label filters, strict-boolean due/overdue filters and
  strict bounded pagination (limit 1..500, offset 0..100000).
  ``due_records(tenant_id, *, include_overdue=True, site_label=None,
  equipment_type_label=None, status=None, limit=200, offset=0, at=None)``
  returns own non-closed records in the warning window plus (when
  ``include_overdue`` True) overdue records ordered ``inspection_due_date
  ASC, record_id ASC`` with ``include_overdue`` in the envelope;
  ``overdue_records`` wraps the overdue filter.
- Deterministic rollups: ``rollup_records(tenant_id, *, group_by='site',
  status=None, site_label=None, equipment_type_label=None,
  test_type_label=None, at=None)`` supports group_by in ``site``/
  ``equipment_type``/``test_type``/``status`` and returns envelope keys
  ``tenant_id``, ``group_by``, ``evaluated_at``, ``evaluated_date``,
  ``total_records``, ``due_count``, ``overdue_count``, ``due_soon_count``,
  ``status_counts`` (recorded/tested/tagged/closed), ``groups``,
  ``group_count``. Groups deterministically sorted by normalized key/status
  allowlist order and include ``group_key``, ``label``, ``record_count``,
  ``active_count``, ``recorded_count``, ``tested_count``, ``tagged_count``,
  ``closed_count``, ``due_count``, ``overdue_count``, ``due_soon_count``.
  Wrappers ``site_rollup``, ``equipment_type_rollup``, ``test_type_rollup``
  and ``status_rollup`` delegate; alias ``rollups``.
- ``list_events(tenant_id, *, record_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events ``{'items','count'}`` with fixed
  keys ``event_id``, ``tenant_id``, ``record_id``, ``action``, ``actor``,
  ``at``, ``detail`` and strict filters/pagination; structural detail only.
- Strict tenant isolation: every read/write/query/rollup/event filters by own
  ``tenant_id``; same ids/labels/dates/statuses may exist independently across
  tenants; foreign/missing reads return ``None``/empty/generic not-found. All
  validation/secret/PII/conflict/notfound/state/transition/limit/storage/
  clock/id-generator errors are fixed bounded secret-free messages with
  status/code attributes and never echo raw inputs, ids, labels, dates,
  secrets or paths. Injected clock accepts aware datetime/ISO-8601/finite
  epoch seconds normalized UTC microseconds; bad clocks fail closed. Imports
  only stdlib plus ``prepare_private_sqlite``. No network, electrical device/
  tester/tag/SCADA/BMS, GPS/telematics, provider, email, monitoring,
  deployment or external call occurs. Synthetic data only; **NOT YET READY
  FOR PILOTS** retained.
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

RECORDS_TABLE = 'pilot_electrical_testing_records'
EVENTS_TABLE = 'pilot_electrical_testing_events'
RECORD_ID_PREFIX = 'elt_'
RECORD_ID_PATTERN = r'^elt_[0-9a-f]{24}$'
STATUSES = ('recorded', 'tested', 'tagged', 'closed')
ACTIVE_STATUSES = ('recorded', 'tested', 'tagged')
LEGAL_TRANSITIONS = {
    'recorded': ('tested', 'closed'),
    'tested': ('tagged', 'closed'),
    'tagged': ('closed',),
    'closed': (),
}
TERMINAL_STATUSES = ('closed',)
EVENT_ACTIONS = ('created', 'status_changed')
GROUP_BYS = ('site', 'equipment_type', 'test_type', 'status')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_DAYS = 3650
DEFAULT_MAX_RECORDS_PER_TENANT = 5000
HARD_MAX_RECORDS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied electrical test-and-tag labels and dates only; '
    'not a real electrical test, certification, tag verification, safety '
    'approval or regulatory compliance determination.'
)

_RECORD_ID_RE = re.compile(RECORD_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_electrical_testing_records (
    tenant_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    asset_key TEXT NOT NULL,
    equipment_type_label TEXT NOT NULL,
    equipment_type_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    test_type_label TEXT NOT NULL,
    test_type_key TEXT NOT NULL,
    tag_label TEXT NOT NULL,
    tag_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL CHECK(
        status IN ('recorded','tested','tagged','closed')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, record_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_electrical_testing_tenant_created
    ON pilot_electrical_testing_records(tenant_id, created_at DESC, record_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_electrical_testing_tenant_due
    ON pilot_electrical_testing_records(tenant_id, inspection_due_date ASC, record_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_electrical_testing_tenant_site
    ON pilot_electrical_testing_records(tenant_id, site_key, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_electrical_testing_tenant_status
    ON pilot_electrical_testing_records(tenant_id, status, inspection_due_date ASC);
CREATE TABLE IF NOT EXISTS pilot_electrical_testing_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_electrical_testing_events_tenant
    ON pilot_electrical_testing_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_electrical_testing_no_delete
    BEFORE DELETE ON pilot_electrical_testing_records
    BEGIN SELECT RAISE(ABORT, 'pilot electrical testing records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_electrical_testing_lifecycle_only
    BEFORE UPDATE ON pilot_electrical_testing_records
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.record_id = OLD.record_id
        AND NEW.asset_label = OLD.asset_label
        AND NEW.asset_key = OLD.asset_key
        AND NEW.equipment_type_label = OLD.equipment_type_label
        AND NEW.equipment_type_key = OLD.equipment_type_key
        AND NEW.site_label = OLD.site_label
        AND NEW.site_key = OLD.site_key
        AND NEW.test_type_label = OLD.test_type_label
        AND NEW.test_type_key = OLD.test_type_key
        AND NEW.tag_label = OLD.tag_label
        AND NEW.tag_key = OLD.tag_key
        AND NEW.inspection_due_date = OLD.inspection_due_date
        AND NEW.warning_window_days = OLD.warning_window_days
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'recorded' AND NEW.status IN ('tested','closed'))
            OR
            (OLD.status = 'tested' AND NEW.status IN ('tagged','closed'))
            OR
            (OLD.status = 'tagged' AND NEW.status = 'closed')
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot electrical testing records only allow legal status transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_electrical_testing_events_no_update
    BEFORE UPDATE ON pilot_electrical_testing_events
    BEGIN SELECT RAISE(ABORT, 'pilot electrical testing events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_electrical_testing_events_no_delete
    BEFORE DELETE ON pilot_electrical_testing_events
    BEGIN SELECT RAISE(ABORT, 'pilot electrical testing events are append-only'); END;
"""


class ElectricalTestingError(ValueError):
    """Fixed, secret-free electrical testing registry error base."""

    status = 400
    code = 'electrical_testing_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ElectricalTestingValidationError(ElectricalTestingError):
    status = 422
    code = 'electrical_testing_validation_error'


class ElectricalTestingSecretError(ElectricalTestingValidationError):
    code = 'electrical_testing_secret_error'


class ElectricalTestingPIIError(ElectricalTestingValidationError):
    code = 'electrical_testing_pii_error'


class ElectricalTestingNotFoundError(ElectricalTestingError):
    status = 404
    code = 'electrical_testing_not_found'


class ElectricalTestingConflictError(ElectricalTestingError):
    status = 409
    code = 'electrical_testing_conflict'


class ElectricalTestingStateError(ElectricalTestingError):
    status = 409
    code = 'electrical_testing_state_error'


class ElectricalTestingLimitError(ElectricalTestingError):
    status = 409
    code = 'electrical_testing_limit_error'


class ElectricalTestingStorageError(ElectricalTestingError):
    status = 503
    code = 'electrical_testing_storage_unavailable'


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
        raise ElectricalTestingValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ElectricalTestingSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise ElectricalTestingPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ElectricalTestingValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ElectricalTestingValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ElectricalTestingValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ElectricalTestingValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise ElectricalTestingSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise ElectricalTestingPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise ElectricalTestingValidationError(label + ' is invalid')
    return cleaned, key


def _clean_record_id(record_id):
    if (not isinstance(record_id, str)
            or _RECORD_ID_RE.fullmatch(record_id) is None):
        raise ElectricalTestingValidationError('record_id is invalid')
    return record_id


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ElectricalTestingValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise ElectricalTestingValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ElectricalTestingValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_warning_window_days(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_DAYS):
        raise ElectricalTestingValidationError(
            'warning_window_days must be an integer from 0 to %d'
            % MAX_WARNING_DAYS)
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise ElectricalTestingValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise ElectricalTestingValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format')
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise ElectricalTestingValidationError(
            label + ' must be a valid UTC date in YYYY-MM-DD format') from None


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ElectricalTestingValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ElectricalTestingValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ElectricalTestingValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ElectricalTestingValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ElectricalTestingValidationError(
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


def _coerce_instant(value, message):
    try:
        return _parse_instant(value)
    except ValueError:
        raise ElectricalTestingValidationError(message) from None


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
    active = status != 'closed'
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


class PilotElectricalTestingRegistry:
    """Private SQLite-backed tenant electrical test-and-tag registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ElectricalTestingValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise ElectricalTestingValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ElectricalTestingValidationError(
                'id_generator must be callable')
        if (type(max_records_per_tenant) is not int
                or not 1 <= max_records_per_tenant
                <= HARD_MAX_RECORDS_PER_TENANT):
            raise ElectricalTestingValidationError(
                'max_records_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_RECORDS_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_records_per_tenant = max_records_per_tenant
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
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable') from None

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
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable')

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
                raise ElectricalTestingError(
                    'Electrical testing clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise ElectricalTestingError(
                    'Electrical testing clock is invalid') from None
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_record_id(self):
        if self._id_generator is None:
            return RECORD_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(RECORD_ID_PREFIX)
        except Exception:
            raise ElectricalTestingError(
                'Electrical testing id generator is invalid') from None
        if (not isinstance(value, str)
                or _RECORD_ID_RE.fullmatch(value) is None):
            raise ElectricalTestingError(
                'Electrical testing id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, record_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND record_id=?',
                (tenant_id, record_id)).fetchone()
        except sqlite3.Error:
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, record_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,record_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, record_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable') from None

    @staticmethod
    def _public_record(row, moment):
        status = row['status']
        if status not in STATUSES:
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable')
        flags = evaluate_due_flags(
            status, row['inspection_due_date'],
            int(row['warning_window_days']), moment.date())
        return {
            'record_id': row['record_id'],
            'tenant_id': row['tenant_id'],
            'asset_label': row['asset_label'],
            'equipment_type_label': row['equipment_type_label'],
            'site_label': row['site_label'],
            'test_type_label': row['test_type_label'],
            'tag_label': row['tag_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_window_days': int(row['warning_window_days']),
            'status': status,
            'is_recorded': status == 'recorded',
            'is_tested': status == 'tested',
            'is_tagged': status == 'tagged',
            'is_closed': status == 'closed',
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
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'real_electrical_test_verified': False,
            'test_performed': False,
            'tag_verified': False,
            'certification_claimed': False,
            'safety_approval_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_monitoring_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ElectricalTestingStorageError(
                'Electrical testing registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'record_id': row['record_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_record(self, tenant_id, *, asset_label, equipment_type_label,
                      site_label, test_type_label, tag_label,
                      inspection_due_date,
                      warning_window_days=DEFAULT_WARNING_DAYS, actor=None,
                      at=None, record_id=None, **extra):
        """Create one own-tenant recorded electrical test-and-tag record."""
        if extra:
            raise ElectricalTestingValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        asset_label, asset_key = _clean_label(asset_label, 'asset_label')
        equipment_type_label, equipment_key = _clean_label(
            equipment_type_label, 'equipment_type_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        test_type_label, test_type_key = _clean_label(
            test_type_label, 'test_type_label')
        tag_label, tag_key = _clean_label(tag_label, 'tag_label')
        due_iso = _clean_date(
            inspection_due_date, 'inspection_due_date').isoformat()
        warning_window_days = _clean_warning_window_days(warning_window_days)
        actor = _clean_actor(actor)
        explicit_id = record_id is not None
        if explicit_id:
            record_id = _clean_record_id(record_id)
        detail = {
            'asset_label': asset_label,
            'equipment_type_label': equipment_type_label,
            'site_label': site_label,
            'test_type_label': test_type_label,
            'tag_label': tag_label,
            'inspection_due_date': due_iso,
            'warning_window_days': warning_window_days,
            'status': 'recorded',
            'revision': 1,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (record_id if explicit_id
                             else self._new_record_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) + 1 > self.max_records_per_tenant:
                        raise ElectricalTestingLimitError(
                            'Electrical testing record limit reached for '
                            'this tenant')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise ElectricalTestingConflictError(
                                'Electrical testing record already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,record_id,asset_label,asset_key,'
                        'equipment_type_label,equipment_type_key,site_label,'
                        'site_key,test_type_label,test_type_key,tag_label,'
                        'tag_key,inspection_due_date,warning_window_days,'
                        'status,revision,created_by,created_at,updated_by,'
                        'updated_at,status_changed_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?)',
                        (tenant_id, candidate, asset_label, asset_key,
                         equipment_type_label, equipment_key, site_label,
                         site_key, test_type_label, test_type_key, tag_label,
                         tag_key, due_iso, warning_window_days, 'recorded',
                         actor, stamp, actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise ElectricalTestingStorageError(
                            'Electrical testing registry storage unavailable')
                    return self._public_record(row, moment)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise ElectricalTestingConflictError(
                            'Electrical testing record already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ElectricalTestingStorageError(
                        'Electrical testing registry storage unavailable') from None
                except ElectricalTestingError:
                    self._rollback_quietly()
                    raise
            raise ElectricalTestingStorageError(
                'Could not allocate electrical testing id')

    def get_record(self, tenant_id, record_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        record_id = _clean_record_id(record_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_locked(self._db, tenant_id, record_id)
            return None if row is None else self._public_record(row, moment)

    def update_status(self, tenant_id, record_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append an audit event."""
        if extra:
            raise ElectricalTestingValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        record_id = _clean_record_id(record_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, record_id)
                if row is None:
                    raise ElectricalTestingNotFoundError(
                        'Electrical testing record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise ElectricalTestingStateError(
                        'Invalid electrical testing record status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise ElectricalTestingStateError(
                        'Electrical testing update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?'
                    ' WHERE tenant_id=? AND record_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, tenant_id,
                     record_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise ElectricalTestingStorageError(
                        'Electrical testing registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, record_id, 'status_changed', actor,
                    stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(self._db, tenant_id, record_id)
                self._db.commit()
                if updated is None:
                    raise ElectricalTestingStorageError(
                        'Electrical testing registry storage unavailable')
                return self._public_record(updated, moment)
            except sqlite3.Error:
                self._rollback_quietly()
                raise ElectricalTestingStorageError(
                    'Electrical testing registry storage unavailable') from None
            except ElectricalTestingError:
                self._rollback_quietly()
                raise

    def mark_tested(self, tenant_id, record_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, record_id, 'tested', actor=actor, at=at)

    def mark_tagged(self, tenant_id, record_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, record_id, 'tagged', actor=actor, at=at)

    def close_record(self, tenant_id, record_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, record_id, 'closed', actor=actor, at=at)

    def list_records(self, tenant_id, *, status=None, site_label=None,
                     equipment_type_label=None, test_type_label=None,
                     tag_label=None, due=None, overdue=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant records created-newest first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        equipment_key = None
        if equipment_type_label is not None:
            equipment_key = _clean_label(
                equipment_type_label, 'equipment_type_label')[1]
        test_type_key = None
        if test_type_label is not None:
            test_type_key = _clean_label(
                test_type_label, 'test_type_label')[1]
        tag_key = None
        if tag_label is not None:
            tag_key = _clean_label(tag_label, 'tag_label')[1]
        if due is not None and type(due) is not bool:
            raise ElectricalTestingValidationError('due must be a boolean')
        if overdue is not None and type(overdue) is not bool:
            raise ElectricalTestingValidationError('overdue must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('site_key', site_key),
                ('equipment_type_key', equipment_key),
                ('test_type_key', test_type_key), ('tag_key', tag_key)):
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
                    + ' ORDER BY created_at DESC, record_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ElectricalTestingStorageError(
                    'Electrical testing registry storage unavailable') from None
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

    def due_records(self, tenant_id, *, include_overdue=True, site_label=None,
                    equipment_type_label=None, status=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return own non-closed records in warning window or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(include_overdue) is not bool:
            raise ElectricalTestingValidationError(
                'include_overdue must be a boolean')
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label')[1]
        equipment_key = None
        if equipment_type_label is not None:
            equipment_key = _clean_label(
                equipment_type_label, 'equipment_type_label')[1]
        if status is not None:
            status = _validate_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        if equipment_key is not None:
            clauses.append('equipment_type_key=?')
            params.append(equipment_key)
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
                    + ' ORDER BY inspection_due_date ASC, record_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ElectricalTestingStorageError(
                    'Electrical testing registry storage unavailable') from None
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

    def overdue_records(self, tenant_id, *, site_label=None,
                        equipment_type_label=None, limit=DEFAULT_LIST_LIMIT,
                        offset=0, at=None):
        return self.list_records(
            tenant_id, overdue=True, site_label=site_label,
            equipment_type_label=equipment_type_label, limit=limit,
            offset=offset, at=at)

    def rollup_records(self, tenant_id, *, group_by='site', status=None,
                       site_label=None, equipment_type_label=None,
                       test_type_label=None, at=None):
        """Deterministically aggregate own records by site/type/status."""
        tenant_id = _clean_tenant_id(tenant_id)
        group_by = _validate_group_by(group_by)
        if status is not None:
            status = _validate_status(status)
        site_key_filter = None
        if site_label is not None:
            site_key_filter = _clean_label(site_label, 'site_label')[1]
        equipment_key_filter = None
        if equipment_type_label is not None:
            equipment_key_filter = _clean_label(
                equipment_type_label, 'equipment_type_label')[1]
        test_type_key_filter = None
        if test_type_label is not None:
            test_type_key_filter = _clean_label(
                test_type_label, 'test_type_label')[1]
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status), ('site_key', site_key_filter),
                ('equipment_type_key', equipment_key_filter),
                ('test_type_key', test_type_key_filter)):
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
                    + ' ORDER BY site_key ASC, equipment_type_key ASC,'
                    ' test_type_key ASC, record_id ASC',
                    params).fetchall()
            except sqlite3.Error:
                raise ElectricalTestingStorageError(
                    'Electrical testing registry storage unavailable') from None
            status_order = {name: index for index, name in enumerate(STATUSES)}
            groups = {}
            totals = {
                'count': 0, 'due': 0, 'overdue': 0, 'due_soon': 0,
                'status_counts': {name: 0 for name in STATUSES},
            }
            for row in rows:
                card = self._public_record(row, moment)
                row_status = card['status']
                if group_by == 'site':
                    key = row['site_key']
                    label = row['site_label']
                    sort_key = (row['site_key'], 0)
                elif group_by == 'equipment_type':
                    key = row['equipment_type_key']
                    label = row['equipment_type_label']
                    sort_key = (row['equipment_type_key'], 0)
                elif group_by == 'test_type':
                    key = row['test_type_key']
                    label = row['test_type_label']
                    sort_key = (row['test_type_key'], 0)
                else:
                    key = row_status
                    label = row_status
                    sort_key = (status_order[row_status], '')
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': label,
                        'record_count': 0,
                        'active_count': 0,
                        'recorded_count': 0,
                        'tested_count': 0,
                        'tagged_count': 0,
                        'closed_count': 0,
                        'due_count': 0,
                        'overdue_count': 0,
                        'due_soon_count': 0,
                        'sort_key': sort_key,
                    }
                    groups[key] = group
                group['record_count'] += 1
                group[f'{row_status}_count'] += 1
                totals['status_counts'][row_status] += 1
                totals['count'] += 1
                if row_status == 'closed':
                    pass
                else:
                    group['active_count'] += 1
                if card['is_due']:
                    group['due_count'] += 1
                    totals['due'] += 1
                if card['is_overdue']:
                    group['overdue_count'] += 1
                    totals['overdue'] += 1
                if card['is_in_warning_window']:
                    group['due_soon_count'] += 1
                    totals['due_soon'] += 1
            public_groups = []
            for group in sorted(groups.values(),
                                key=lambda item: item['sort_key']):
                public_groups.append({
                    key_name: group[key_name] for key_name in (
                        'group_key', 'label', 'record_count', 'active_count',
                        'recorded_count', 'tested_count', 'tagged_count',
                        'closed_count', 'due_count', 'overdue_count',
                        'due_soon_count')
                })
            return {
                'tenant_id': tenant_id,
                'group_by': group_by,
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
                'total_records': totals['count'],
                'due_count': totals['due'],
                'overdue_count': totals['overdue'],
                'due_soon_count': totals['due_soon'],
                'status_counts': dict(totals['status_counts']),
                'groups': public_groups,
                'group_count': len(public_groups),
            }

    def site_rollup(self, tenant_id, *, status=None, site_label=None,
                    equipment_type_label=None, test_type_label=None, at=None):
        return self.rollup_records(
            tenant_id, group_by='site', status=status,
            site_label=site_label,
            equipment_type_label=equipment_type_label,
            test_type_label=test_type_label, at=at)

    def equipment_type_rollup(self, tenant_id, *, status=None, site_label=None,
                              equipment_type_label=None, test_type_label=None,
                              at=None):
        return self.rollup_records(
            tenant_id, group_by='equipment_type', status=status,
            site_label=site_label,
            equipment_type_label=equipment_type_label,
            test_type_label=test_type_label, at=at)

    def test_type_rollup(self, tenant_id, *, status=None, site_label=None,
                         equipment_type_label=None, test_type_label=None,
                         at=None):
        return self.rollup_records(
            tenant_id, group_by='test_type', status=status,
            site_label=site_label,
            equipment_type_label=equipment_type_label,
            test_type_label=test_type_label, at=at)

    def status_rollup(self, tenant_id, *, status=None, site_label=None,
                      equipment_type_label=None, test_type_label=None,
                      at=None):
        return self.rollup_records(
            tenant_id, group_by='status', status=status,
            site_label=site_label,
            equipment_type_label=equipment_type_label,
            test_type_label=test_type_label, at=at)

    rollups = rollup_records

    def list_events(self, tenant_id, *, record_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only testing audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if record_id is not None:
            record_id = _clean_record_id(record_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if record_id is not None:
            clauses.append('record_id=?')
            params.append(record_id)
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
                raise ElectricalTestingStorageError(
                    'Electrical testing registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ElectricalTestingRegistry = PilotElectricalTestingRegistry
PilotElectricalTestingStore = PilotElectricalTestingRegistry
ElectricalTestingStore = PilotElectricalTestingRegistry

__all__ = [
    'ACTIVE_STATUSES',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_RECORDS_PER_TENANT',
    'DEFAULT_WARNING_DAYS',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'ElectricalTestingConflictError',
    'ElectricalTestingError',
    'ElectricalTestingLimitError',
    'ElectricalTestingNotFoundError',
    'ElectricalTestingPIIError',
    'ElectricalTestingRegistry',
    'ElectricalTestingSecretError',
    'ElectricalTestingStateError',
    'ElectricalTestingStorageError',
    'ElectricalTestingStore',
    'ElectricalTestingValidationError',
    'GROUP_BYS',
    'HARD_MAX_RECORDS_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_DAYS',
    'PilotElectricalTestingRegistry',
    'PilotElectricalTestingStore',
    'RECORDS_TABLE',
    'RECORD_ID_PATTERN',
    'RECORD_ID_PREFIX',
    'RECORD_SOURCE',
    'REDACTED',
    'STATUSES',
    'TERMINAL_STATUSES',
    'evaluate_due_flags',
]

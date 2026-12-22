"""Tenant-scoped pilot scaffolding registry backend (A406, stdlib only).

Audit of related pilot registries before adding this module (2026-12-22):
- ``pilot_inspections.py`` (A367, ``PilotInspectionRegistry:463``) stores
  asset inspections with due/completed dates, pass/fail/conditional results,
  interval days and next-due calculation; it has no scaffolding records,
  structure/site/scaffold-type labels, erected/in_use/quarantined/dismantled
  status lifecycle, caller-supplied warning window days, due/overdue
  warnings or site/type/status rollups. This module neither imports nor
  duplicates A367 inspection scheduling/results and does not edit it.
- ``pilot_permits.py`` (A373, ``PilotPermitRegistry:476``) stores permit
  label/date metadata with active/suspended/expired/revoked lifecycle; it is
  not a scaffolding registry with inspection-due date labels, warning windows
  or site/type/status rollups.
- ``pilot_equipment_hire.py`` (A394, ``PilotEquipmentHireRegistry:...``)
  (A394 equipment-hire module) stores equipment/supplier labels, hire windows
  and booked/on_hire/returned/overdue/closed lifecycle; it has no scaffolding
  structure/site/type labels, inspection-due dates or due/overdue flags.
  ``pilot_maintenance_windows.py``/``pilot_maintenance_jobs.py`` store
  maintenance windows/jobs, ``pilot_incidents.py``/``pilot_incident_downtime.py``
  store incident/downtime records and ``pilot_fatigue_records.py``/
  ``pilot_fatigue_plans.py`` store duty-rest/fatigue-plan metadata; none is a
  scaffolding registry. Repo-wide grep found no scaffolding capability and
  the paths ``corridor_lifeline/pilot_scaffolding.py`` and
  ``tests/test_pilot_scaffolding.py`` were free on origin. A406 adds ONE new
  standalone stdlib module + NEW synthetic tests only; no existing file is
  edited, imported or duplicated.

Honesty boundary (caller-supplied labels/values only):
- Every structure/site/scaffold-type/status label is a bounded opaque
  caller-supplied synthetic label; no real people, personal data, contacts,
  customer/supplier names, emails, phone numbers, addresses, secrets, free
  text notes, prices or licence/certificate numbers are accepted or stored.
- ``inspection_due_date`` is a caller-supplied calendar date label and
  ``warning_window_days`` a caller-supplied integer scheduling window only.
  ``is_due_soon``/``is_overdue`` flags are deterministic date arithmetic
  against the injected clock or explicit ``at``; they are NOT a real
  inspection, certification, safety sign-off, legal/regulatory compliance or
  regulatory advice and no external inspection/certification/authority call
  occurs. Public records carry ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``real_inspection_verified=False``,
  ``certification_claimed=False``, ``compliance_or_regulatory_claim=False``
  and ``external_calls=0``.

Public contract (stdlib only; synthetic/local use):
- Constants: ``RECORDS_TABLE='pilot_scaffolding_records'``,
  ``EVENTS_TABLE='pilot_scaffolding_events'``,
  ``SCAFFOLD_ID_PREFIX='sca_'``,
  ``SCAFFOLD_ID_PATTERN=r'^sca_[0-9a-f]{24}$'``,
  ``SCAFFOLD_STATUSES=('erected','in_use','quarantined','dismantled')``,
  ``LEGAL_TRANSITIONS={'erected':('in_use','quarantined','dismantled'),
  'in_use':('quarantined','dismantled'),
  'quarantined':('in_use','dismantled'),'dismantled':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``DUE_STATES=('scheduled','due_soon','overdue','dismantled')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_WINDOW_DAYS=7``, ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_SCAFFOLDS_PER_TENANT=5000`` /
  ``HARD_MAX_SCAFFOLDS_PER_TENANT=20000``, label/length/list bounds.
- ``PilotScaffoldingRegistry(path, *, now=None, id_generator=None,
  max_scaffolds_per_tenant=5000)`` (aliases ``ScaffoldingRegistry``,
  ``PilotScaffoldingStore``, ``ScaffoldingStore``) persists tables
  ``pilot_scaffolding_records`` and append-only
  ``pilot_scaffolding_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future coordinated wiring so existing backup/restore snapshots cover
  both tables without adding a database file. Scaffold ids are generated
  ``sca_<24 lowercase hex>`` by default or via optional deterministic
  ``id_generator(prefix)`` with bounded collision retry; optional explicit
  ``scaffold_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, scaffold_id)`` and same ids/labels/dates may exist
  independently in another tenant.
- ``create_scaffold(tenant_id, *, structure_label, site_label,
  scaffold_type_label, inspection_due_date, warning_window_days=7,
  status='erected', actor=None, at=None, scaffold_id=None, **extra)``
  validates clean bounded tenant, non-empty bounded UTF-8/control-free/
  secret/PII-free ``structure_label``/``site_label``/``scaffold_type_label``
  (trimmed display labels with NFKC/whitespace/casefold filter keys), strict
  calendar ``inspection_due_date`` (``YYYY-MM-DD`` or ``date``; never a
  datetime or invented date), strict non-boolean integer
  ``warning_window_days`` 0..3650, ``status`` in ``SCAFFOLD_STATUSES``
  (also accepts ``in-use`` as alias for ``in_use``; no other aliases), bounded
  secret/PII-free actor (default ``system``), injected clock or explicit aware
  ``at`` normalized UTC microseconds, and bounded per-tenant count. Extra
  keyword fields (customer/contact/email/phone/price/certificate/licence/
  notes/etc.) are rejected with fixed secret-free
  ``'Unsupported fields are not accepted'``. Creates an immutable revision 1
  record with created/updated/status-change metadata and one ``created``
  event atomically; explicit duplicate same-tenant id raises
  ``ScaffoldingConflictError('Scaffolding record already exists')``;
  failures write neither record nor event.
- ``update_status(tenant_id, scaffold_id, status, *, actor=None, at=None,
  **extra)`` plus wrappers ``mark_in_use`` (aliases ``start_use``/``set_in_use``),
  ``mark_quarantined`` (alias ``quarantine_scaffold``) and ``mark_dismantled``
  (alias ``dismantle_scaffold``) validate target status/actor/time and apply
  ONLY legal own-tenant transitions: ``erected -> in_use|quarantined|
  dismantled``, ``in_use -> quarantined|dismantled``, ``quarantined ->
  in_use|dismantled``; ``dismantled`` is terminal and same/other transitions
  raise fixed ``ScaffoldingStateError('Invalid scaffolding status transition
  from ... to ...')`` with no mutation. Status-change time must be aware UTC
  and not precede stored ``status_changed_at`` (fixed state error otherwise).
  Legal transitions increment revision, update updated/status-change metadata
  and matching ``in_use_at``/``quarantined_at``/``dismantled_at`` (preserving
  earlier timestamps), and append one ``status_changed`` event atomically.
  Missing/foreign ids raise generic
  ``ScaffoldingNotFoundError('Scaffolding record not found')``.
- SQLite triggers retain record rows (block DELETE), protect immutable
  identity/labels/keys/type/site/due-date/warning-window/created fields,
  require revision to increase by exactly one and updated_at not to decrease,
  restrict status updates to legal transitions, and block event UPDATE/DELETE.
- Deterministic due arithmetic on every read: current UTC calendar date comes
  from explicit aware ``at`` or the injected clock; ``days_until_due =
  (inspection_due_date - today).days``; for non-``dismantled`` records
  ``is_overdue=True`` and ``due_state='overdue'`` iff ``days_until_due < 0``
  (due day itself is not overdue); otherwise ``is_due_soon=True`` and
  ``due_state='due_soon'`` iff ``0 <= days_until_due <= warning_window_days``
  (exact warning boundary inclusive, window 0 flags the due day only);
  otherwise ``due_state='scheduled'``. ``dismantled`` records always carry
  ``due_state='dismantled'`` and both flags False. ``is_overdue``/
  ``is_due_soon`` are mutually exclusive; public records include
  ``evaluated_at`` and ``days_until_due``.
- Read-only queries: ``get_scaffold(tenant_id, scaffold_id, *, at=None)``
  returns own-tenant public record or None foreign/missing.
  ``list_scaffolds(tenant_id, *, status=None, site_label=None,
  scaffold_type_label=None, structure_label=None, due_state=None, limit=200,
  offset=0, at=None)`` returns ``{'items','count','evaluated_at'}`` ordered
  ``created_at DESC, scaffold_id ASC`` with validated optional filters
  (including computed due_state), strict pagination limit 1..500 / offset
  0..100000, all evaluated at one resolved instant.
  ``due_scaffolds(tenant_id, *, limit=200, offset=0, at=None)`` returns
  ``{'items','count','evaluated_at','overdue_total','due_soon_total'}`` for
  own-tenant non-dismantled records with due/overdue flags ordered
  ``inspection_due_date ASC, scaffold_id ASC`` (totals computed before
  pagination). ``rollup(tenant_id, *, at=None)`` (alias ``summary``) returns
  deterministic ``tenant_id``, ``evaluated_at``, ``total``, ``status_counts``,
  ``due_soon_count``, ``overdue_count``, sorted ``by_site`` and ``by_type``
  mappings (each with ``scaffold_count``, all-status ``status_counts``,
  ``due_soon_count``, ``overdue_count``) and sorted ``by_status`` mapping.
- ``list_events(tenant_id, *, scaffold_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only audit events with fixed keys ``event_id``,
  ``tenant_id``, ``scaffold_id``, ``action``, ``actor``, ``at``, ``detail``
  (structural created snapshot or status transition summary only) and strict
  bounded pagination.
- Public record keys: ``scaffold_id``, ``tenant_id``, ``structure_label``,
  ``site_label``, ``scaffold_type_label``, ``inspection_due_date``,
  ``warning_window_days``, ``status``, ``is_erected``, ``is_in_use``,
  ``is_quarantined``, ``is_dismantled``, ``days_until_due``,
  ``is_due_soon``, ``is_overdue``, ``due_state``, ``evaluated_at``,
  ``revision``, ``created_by``, ``created_at``, ``updated_by``,
  ``updated_at``, ``status_changed_by``, ``status_changed_at``,
  ``in_use_at``, ``quarantined_at``, ``dismantled_at``, ``record_source``,
  ``caller_supplied_only``, ``real_inspection_verified``,
  ``certification_claimed``, ``compliance_or_regulatory_claim`` and
  ``external_calls``.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/dates may exist independently across tenants; foreign/
  missing reads return None/empty/generic not-found. All validation/secret/
  PII/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, secrets, contact data, dates or paths. No logging, network,
  email, webhook, provider, deployment, inspection/certification authority
  or external calls exist. Synthetic data only; **NOT YET READY FOR PILOTS**
  retained.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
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

RECORDS_TABLE = 'pilot_scaffolding_records'
EVENTS_TABLE = 'pilot_scaffolding_events'
SCAFFOLD_ID_PREFIX = 'sca_'
SCAFFOLD_ID_BYTES = 12
SCAFFOLD_ID_PATTERN = r'^sca_[0-9a-f]{24}$'
_SCAFFOLD_ID_RE = re.compile(SCAFFOLD_ID_PATTERN)
SCAFFOLD_STATUSES = ('erected', 'in_use', 'quarantined', 'dismantled')
LEGAL_TRANSITIONS = {
    'erected': ('in_use', 'quarantined', 'dismantled'),
    'in_use': ('quarantined', 'dismantled'),
    'quarantined': ('in_use', 'dismantled'),
    'dismantled': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
DUE_STATES = ('scheduled', 'due_soon', 'overdue', 'dismantled')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_WINDOW_DAYS = 7
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_SCAFFOLDS_PER_TENANT = 5000
HARD_MAX_SCAFFOLDS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|'
    r'authorization|credential|csrf|api[_-]?key|apikey|private[_-]?key|'
    r'access[_-]?key)\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:'
    r'atlasiq_pilot_session|atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)
_EMAIL_RE = re.compile(
    r'(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_PHONE_CANDIDATE_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:\+?\d[\d()\-. ]{6,}\d)(?![A-Za-z0-9])')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    scaffold_id TEXT NOT NULL,
    structure_label TEXT NOT NULL,
    structure_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    scaffold_type_label TEXT NOT NULL,
    type_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days BETWEEN 0 AND 3650),
    status TEXT NOT NULL CHECK(status IN (
        'erected','in_use','quarantined','dismantled')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    in_use_at TEXT,
    quarantined_at TEXT,
    dismantled_at TEXT,
    PRIMARY KEY(tenant_id, scaffold_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_scaffolding_tenant_created
    ON {RECORDS_TABLE}(tenant_id, created_at DESC, scaffold_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_scaffolding_tenant_due
    ON {RECORDS_TABLE}(tenant_id, inspection_due_date ASC, scaffold_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    scaffold_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_scaffolding_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_scaffolding_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot scaffolding records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_scaffolding_immutable
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.scaffold_id IS NOT OLD.scaffold_id
      OR NEW.structure_label IS NOT OLD.structure_label
      OR NEW.structure_key IS NOT OLD.structure_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.scaffold_type_label IS NOT OLD.scaffold_type_label
      OR NEW.type_key IS NOT OLD.type_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision IS NOT OLD.revision + 1
      OR NEW.updated_at < OLD.updated_at
      OR NEW.status_changed_at IS NULL
      OR NEW.status_changed_at < OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot scaffolding immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_scaffolding_status_transition
    BEFORE UPDATE OF status ON {RECORDS_TABLE}
    WHEN NOT (
        (OLD.status = 'erected'
            AND NEW.status IN ('in_use','quarantined','dismantled'))
        OR (OLD.status = 'in_use'
            AND NEW.status IN ('quarantined','dismantled'))
        OR (OLD.status = 'quarantined'
            AND NEW.status IN ('in_use','dismantled'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot scaffolding invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_scaffolding_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot scaffolding events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_scaffolding_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot scaffolding events are append-only'); END;
"""


class ScaffoldingError(ValueError):
    """Fixed, secret-free scaffolding registry error base."""

    status = 400
    code = 'scaffolding_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ScaffoldingValidationError(ScaffoldingError):
    status = 422
    code = 'scaffolding_validation_error'


class ScaffoldingSecretError(ScaffoldingValidationError):
    code = 'scaffolding_secret_error'


class ScaffoldingNotFoundError(ScaffoldingError):
    status = 404
    code = 'scaffolding_not_found'


class ScaffoldingConflictError(ScaffoldingError):
    status = 409
    code = 'scaffolding_conflict'


class ScaffoldingStateError(ScaffoldingError):
    status = 409
    code = 'scaffolding_state_error'


class ScaffoldingLimitError(ScaffoldingError):
    status = 409
    code = 'scaffolding_limit_reached'


class ScaffoldingStorageError(ScaffoldingError):
    status = 503
    code = 'scaffolding_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_pii(value):
    if _EMAIL_RE.search(value):
        return True
    for match in _PHONE_CANDIDATE_RE.finditer(value):
        if sum(char.isdigit() for char in match.group(0)) >= 9:
            return True
    return False


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise ScaffoldingValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ScaffoldingSecretError(
            'tenant_id must not contain secret-like values')
    if _contains_pii(tenant_id):
        raise ScaffoldingValidationError(
            'tenant_id must not contain personal or contact data')
    return tenant_id


def _clean_label(value, label):
    if not isinstance(value, str):
        raise ScaffoldingValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ScaffoldingValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ScaffoldingValidationError(label + ' is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise ScaffoldingValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise ScaffoldingSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise ScaffoldingValidationError(
            label + ' must not contain personal or contact data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_LABEL_CHARS:
        raise ScaffoldingValidationError(label + ' is invalid')
    return cleaned, key


def _clean_scaffold_id(value):
    if (not isinstance(value, str)
            or _SCAFFOLD_ID_RE.fullmatch(value) is None):
        raise ScaffoldingValidationError('scaffold_id is invalid')
    return value


def _clean_status(value):
    if not isinstance(value, str) or not value:
        raise ScaffoldingValidationError(
            'status must be one of: ' + ', '.join(SCAFFOLD_STATUSES))
    normalized = value.replace('-', '_') if value == 'in-use' else value
    if normalized not in SCAFFOLD_STATUSES:
        raise ScaffoldingValidationError(
            'status must be one of: ' + ', '.join(SCAFFOLD_STATUSES))
    if _SECRET_TEXT.search(normalized):
        raise ScaffoldingSecretError(
            'status must not contain secret-like values')
    return normalized


def _clean_due_date(value):
    message = 'inspection_due_date must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise ScaffoldingValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise ScaffoldingValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise ScaffoldingValidationError(message) from None
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise ScaffoldingValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ScaffoldingValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ScaffoldingValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ScaffoldingValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise ScaffoldingSecretError(
            'actor must not contain secret-like values')
    if _contains_pii(cleaned):
        raise ScaffoldingValidationError(
            'actor must not contain personal or contact data')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ScaffoldingValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ScaffoldingValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_due_state_filter(value):
    if not isinstance(value, str) or value not in DUE_STATES:
        raise ScaffoldingValidationError(
            'due_state must be one of: ' + ', '.join(DUE_STATES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ScaffoldingValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ScaffoldingValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ScaffoldingValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ScaffoldingValidationError(label) from None
    else:
        raise ScaffoldingValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ScaffoldingValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ScaffoldingValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def evaluate_scaffolding_due(inspection_due_date, warning_window_days,
                             *, status='erected', today):
    """Pure caller-supplied date/window arithmetic returning deterministic flags."""
    due_text = _clean_due_date(inspection_due_date)
    window = _clean_warning_window(warning_window_days)
    status = _clean_status(status)
    if isinstance(today, datetime):
        raise ScaffoldingValidationError(
            'today must be a valid YYYY-MM-DD date')
    today_text = _clean_due_date(today)
    due_date = date.fromisoformat(due_text)
    as_of = date.fromisoformat(today_text)
    days_until_due = (due_date - as_of).days
    if status == 'dismantled':
        return {
            'days_until_due': days_until_due,
            'is_due_soon': False,
            'is_overdue': False,
            'due_state': 'dismantled',
        }
    if days_until_due < 0:
        return {
            'days_until_due': days_until_due,
            'is_due_soon': False,
            'is_overdue': True,
            'due_state': 'overdue',
        }
    if days_until_due <= window:
        return {
            'days_until_due': days_until_due,
            'is_due_soon': True,
            'is_overdue': False,
            'due_state': 'due_soon',
        }
    return {
        'days_until_due': days_until_due,
        'is_due_soon': False,
        'is_overdue': False,
        'due_state': 'scheduled',
    }


class PilotScaffoldingRegistry:
    """Private SQLite-backed tenant scaffolding registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_scaffolds_per_tenant=DEFAULT_MAX_SCAFFOLDS_PER_TENANT):
        if now is not None and not callable(now):
            raise ScaffoldingValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ScaffoldingValidationError('id_generator must be callable')
        if (type(max_scaffolds_per_tenant) is not int
                or not 1 <= max_scaffolds_per_tenant
                <= HARD_MAX_SCAFFOLDS_PER_TENANT):
            raise ScaffoldingValidationError(
                'max_scaffolds_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SCAFFOLDS_PER_TENANT}')
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise ScaffoldingValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_scaffolds_per_tenant = max_scaffolds_per_tenant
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
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None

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
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable')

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
            raise ScaffoldingValidationError(
                'Scaffolding registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Scaffolding registry clock is invalid')
        except ScaffoldingValidationError:
            raise ScaffoldingValidationError(
                'Scaffolding registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    @staticmethod
    def _fetch_locked(db, tenant_id, scaffold_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND scaffold_id=?',
                (tenant_id, scaffold_id)).fetchone()
        except sqlite3.Error:
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None

    @staticmethod
    def _parse_stored_instant(value):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable')
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _parse_stored_date(value):
        try:
            if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
                raise ValueError
            return date.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None

    @classmethod
    def _public(cls, row, moment):
        status = row['status']
        if status not in SCAFFOLD_STATUSES:
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable')
        due_date = cls._parse_stored_date(row['inspection_due_date'])
        try:
            window = int(row['warning_window_days'])
        except (TypeError, ValueError):
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None
        if not 0 <= window <= MAX_WARNING_WINDOW_DAYS:
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable')
        due = evaluate_scaffolding_due(
            due_date.isoformat(), window, status=status,
            today=moment.date().isoformat())
        return {
            'scaffold_id': row['scaffold_id'],
            'tenant_id': row['tenant_id'],
            'structure_label': row['structure_label'],
            'site_label': row['site_label'],
            'scaffold_type_label': row['scaffold_type_label'],
            'inspection_due_date': due_date.isoformat(),
            'warning_window_days': window,
            'status': status,
            'is_erected': status == 'erected',
            'is_in_use': status == 'in_use',
            'is_quarantined': status == 'quarantined',
            'is_dismantled': status == 'dismantled',
            'days_until_due': due['days_until_due'],
            'is_due_soon': due['is_due_soon'],
            'is_overdue': due['is_overdue'],
            'due_state': due['due_state'],
            'evaluated_at': _iso(moment),
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'in_use_at': row['in_use_at'],
            'quarantined_at': row['quarantined_at'],
            'dismantled_at': row['dismantled_at'],
            'record_source': RECORD_SOURCE,
            'caller_supplied_only': True,
            'real_inspection_verified': False,
            'certification_claimed': False,
            'compliance_or_regulatory_claim': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'scaffold_id': row['scaffold_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _append_event_locked(db, tenant_id, scaffold_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,scaffold_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, scaffold_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise ScaffoldingStorageError(
                'Scaffolding registry storage unavailable') from None

    def _new_id(self):
        if self._id_generator is None:
            return SCAFFOLD_ID_PREFIX + secrets.token_hex(SCAFFOLD_ID_BYTES)
        try:
            candidate = self._id_generator(SCAFFOLD_ID_PREFIX)
        except Exception:
            raise ScaffoldingValidationError(
                'Scaffolding id generator is invalid') from None
        if (not isinstance(candidate, str)
                or _SCAFFOLD_ID_RE.fullmatch(candidate) is None):
            raise ScaffoldingValidationError(
                'Scaffolding id generator is invalid')
        return candidate

    def create_scaffold(self, tenant_id, *, structure_label, site_label,
                        scaffold_type_label, inspection_due_date,
                        warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
                        status='erected', actor=None, at=None,
                        scaffold_id=None, **extra):
        """Create one immutable own-tenant scaffolding record."""
        if extra:
            raise ScaffoldingValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        structure_label, structure_key = _clean_label(
            structure_label, 'structure_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        scaffold_type_label, type_key = _clean_label(
            scaffold_type_label, 'scaffold_type_label')
        due_date = _clean_due_date(inspection_due_date)
        warning_window_days = _clean_warning_window(warning_window_days)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        explicit_id = scaffold_id is not None
        if explicit_id:
            scaffold_id = _clean_scaffold_id(scaffold_id)
        detail = {
            'structure_label': structure_label,
            'site_label': site_label,
            'scaffold_type_label': scaffold_type_label,
            'inspection_due_date': due_date,
            'warning_window_days': warning_window_days,
            'status': status,
            'revision': 1,
        }
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = (scaffold_id if explicit_id else self._new_id())
                    try:
                        self._db.execute('BEGIN IMMEDIATE')
                        existing = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        if existing is not None:
                            self._db.rollback()
                            if explicit_id:
                                raise ScaffoldingConflictError(
                                    'Scaffolding record already exists')
                            continue
                        count = self._db.execute(
                            'SELECT COUNT(*) FROM ' + RECORDS_TABLE +
                            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                        if int(count) >= self.max_scaffolds_per_tenant:
                            self._db.rollback()
                            raise ScaffoldingLimitError(
                                'Scaffolding record limit reached')
                        in_use_at = (
                            at_iso if status == 'in_use' else None)
                        quarantined_at = (
                            at_iso if status == 'quarantined' else None)
                        dismantled_at = (
                            at_iso if status == 'dismantled' else None)
                        self._db.execute(
                            'INSERT INTO ' + RECORDS_TABLE +
                            '(tenant_id,scaffold_id,structure_label,'
                            'structure_key,site_label,site_key,'
                            'scaffold_type_label,type_key,'
                            'inspection_due_date,warning_window_days,status,'
                            'revision,created_by,created_at,updated_by,'
                            'updated_at,status_changed_by,status_changed_at,'
                            'in_use_at,quarantined_at,dismantled_at)'
                            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (tenant_id, candidate, structure_label,
                             structure_key, site_label, site_key,
                             scaffold_type_label, type_key, due_date,
                             warning_window_days, status, 1, actor, at_iso,
                             actor, at_iso, actor, at_iso, in_use_at,
                             quarantined_at, dismantled_at))
                        self._append_event_locked(
                            self._db, tenant_id, candidate, 'created', actor,
                            at_iso, detail)
                        row = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        self._db.commit()
                        return self._public(row, moment)
                    except sqlite3.IntegrityError:
                        self._rollback_quietly()
                        if explicit_id:
                            raise ScaffoldingConflictError(
                                'Scaffolding record already exists') from None
                        continue
                    except sqlite3.Error:
                        self._rollback_quietly()
                        raise ScaffoldingStorageError(
                            'Scaffolding registry storage unavailable'
                        ) from None
                    except ScaffoldingError:
                        self._rollback_quietly()
                        raise
                raise ScaffoldingStorageError(
                    'Could not allocate scaffolding id')
            except ScaffoldingError:
                self._rollback_quietly()
                raise

    def get_scaffold(self, tenant_id, scaffold_id, *, at=None):
        """Return own-tenant public scaffold metadata or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        scaffold_id = _clean_scaffold_id(scaffold_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                row = self._fetch_locked(self._db, tenant_id, scaffold_id)
                return None if row is None else self._public(row, moment)
            except ScaffoldingError:
                raise
            except sqlite3.Error:
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None

    def update_status(self, tenant_id, scaffold_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal status transition and append an audit event."""
        if extra:
            raise ScaffoldingValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        scaffold_id = _clean_scaffold_id(scaffold_id)
        new_status = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, scaffold_id)
                if row is None:
                    self._db.rollback()
                    raise ScaffoldingNotFoundError(
                        'Scaffolding record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    self._db.rollback()
                    raise ScaffoldingStateError(
                        'Invalid scaffolding status transition from '
                        f'{old_status} to {new_status}')
                previous = self._parse_stored_instant(row['status_changed_at'])
                if moment < previous:
                    self._db.rollback()
                    raise ScaffoldingStateError(
                        'Status change time cannot precede the previous '
                        'status timestamp')
                revision = int(row['revision']) + 1
                in_use_at = (
                    at_iso if new_status == 'in_use' else row['in_use_at'])
                quarantined_at = (
                    at_iso if new_status == 'quarantined'
                    else row['quarantined_at'])
                dismantled_at = (
                    at_iso if new_status == 'dismantled'
                    else row['dismantled_at'])
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    ' SET status=?, revision=?, updated_at=?, updated_by=?,'
                    ' status_changed_at=?, status_changed_by=?, in_use_at=?,'
                    ' quarantined_at=?, dismantled_at=?'
                    ' WHERE tenant_id=? AND scaffold_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso, actor,
                     in_use_at, quarantined_at, dismantled_at, tenant_id,
                     scaffold_id, old_status))
                if cursor.rowcount != 1:
                    raise ScaffoldingStorageError(
                        'Scaffolding registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, scaffold_id, 'status_changed', actor,
                    at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, scaffold_id)
                if updated is None:
                    raise ScaffoldingStorageError(
                        'Scaffolding registry storage unavailable')
                self._db.commit()
                return self._public(updated, moment)
            except ScaffoldingError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None

    def mark_in_use(self, tenant_id, scaffold_id, *, actor=None, at=None,
                    **extra):
        return self.update_status(
            tenant_id, scaffold_id, 'in_use', actor=actor, at=at, **extra)

    def mark_quarantined(self, tenant_id, scaffold_id, *, actor=None,
                         at=None, **extra):
        return self.update_status(
            tenant_id, scaffold_id, 'quarantined', actor=actor, at=at,
            **extra)

    def mark_dismantled(self, tenant_id, scaffold_id, *, actor=None,
                        at=None, **extra):
        return self.update_status(
            tenant_id, scaffold_id, 'dismantled', actor=actor, at=at,
            **extra)

    start_use = mark_in_use
    set_in_use = mark_in_use
    quarantine_scaffold = mark_quarantined
    dismantle_scaffold = mark_dismantled

    def list_scaffolds(self, tenant_id, *, status=None, site_label=None,
                       scaffold_type_label=None, structure_label=None,
                       due_state=None, limit=DEFAULT_LIST_LIMIT, offset=0,
                       at=None):
        """List own-tenant scaffold records newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        type_key = None
        if scaffold_type_label is not None:
            _display, type_key = _clean_label(
                scaffold_type_label, 'scaffold_type_label')
        structure_key = None
        if structure_label is not None:
            _display, structure_key = _clean_label(
                structure_label, 'structure_label')
        if due_state is not None:
            due_state = _clean_due_state_filter(due_state)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('site_key', site_key),
                ('type_key', type_key),
                ('structure_key', structure_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, scaffold_id ASC',
                    tuple(params)).fetchall()
            except ScaffoldingError:
                raise
            except sqlite3.Error:
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due_state is not None:
                items = [
                    item for item in items
                    if item['due_state'] == due_state]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
            }

    def due_scaffolds(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT,
                      offset=0, at=None):
        """Return own-tenant non-dismantled due/overdue scaffolds by due date."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE +
                    ' WHERE tenant_id=?'
                    ' ORDER BY inspection_due_date ASC, scaffold_id ASC',
                    (tenant_id,)).fetchall()
            except ScaffoldingError:
                raise
            except sqlite3.Error:
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            due_items = [
                item for item in items
                if item['due_state'] in ('overdue', 'due_soon')]
            overdue_total = sum(
                1 for item in due_items if item['is_overdue'])
            due_soon_total = sum(
                1 for item in due_items if item['is_due_soon'])
            page = due_items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'overdue_total': overdue_total,
                'due_soon_total': due_soon_total,
            }

    def rollup(self, tenant_id, *, at=None):
        """Return deterministic own-tenant site/type/status rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE +
                    ' WHERE tenant_id=?'
                    ' ORDER BY scaffold_id ASC', (tenant_id,)).fetchall()
            except ScaffoldingError:
                raise
            except sqlite3.Error:
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
        status_counts = {status: 0 for status in SCAFFOLD_STATUSES}
        by_site = {}
        by_type = {}
        due_soon_count = 0
        overdue_count = 0

        def ensure(map_, key):
            entry = map_.get(key)
            if entry is None:
                entry = {
                    'scaffold_count': 0,
                    'status_counts': {
                        status: 0 for status in SCAFFOLD_STATUSES},
                    'due_soon_count': 0,
                    'overdue_count': 0,
                }
                map_[key] = entry
            return entry

        for item in items:
            status_counts[item['status']] += 1
            if item['is_due_soon']:
                due_soon_count += 1
            if item['is_overdue']:
                overdue_count += 1
            for map_, key in ((by_site, item['site_label']),
                              (by_type, item['scaffold_type_label'])):
                entry = ensure(map_, key)
                entry['scaffold_count'] += 1
                entry['status_counts'][item['status']] += 1
                if item['is_due_soon']:
                    entry['due_soon_count'] += 1
                if item['is_overdue']:
                    entry['overdue_count'] += 1
        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'total': len(items),
            'status_counts': status_counts,
            'by_status': {status: status_counts[status]
                          for status in SCAFFOLD_STATUSES},
            'due_soon_count': due_soon_count,
            'overdue_count': overdue_count,
            'by_site': {key: by_site[key] for key in sorted(by_site)},
            'by_type': {key: by_type[key] for key in sorted(by_type)},
        }

    summary = rollup

    def list_events(self, tenant_id, *, scaffold_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only scaffold audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if scaffold_id is not None:
            scaffold_id = _clean_scaffold_id(scaffold_id)
        if action is not None:
            action = _clean_action_filter(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if scaffold_id is not None:
            clauses.append('scaffold_id=?')
            params.append(scaffold_id)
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
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise ScaffoldingStorageError(
                    'Scaffolding registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


ScaffoldingRegistry = PilotScaffoldingRegistry
PilotScaffoldingStore = PilotScaffoldingRegistry
ScaffoldingStore = PilotScaffoldingRegistry

__all__ = [
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_SCAFFOLDS_PER_TENANT',
    'DEFAULT_WARNING_WINDOW_DAYS',
    'DUE_STATES',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_SCAFFOLDS_PER_TENANT',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_WINDOW_DAYS',
    'RECORDS_TABLE',
    'RECORD_SOURCE',
    'REDACTED',
    'SCAFFOLD_ID_BYTES',
    'SCAFFOLD_ID_PATTERN',
    'SCAFFOLD_ID_PREFIX',
    'SCAFFOLD_STATUSES',
    'ScaffoldingConflictError',
    'ScaffoldingError',
    'ScaffoldingLimitError',
    'ScaffoldingNotFoundError',
    'ScaffoldingRegistry',
    'ScaffoldingSecretError',
    'ScaffoldingStateError',
    'ScaffoldingStorageError',
    'ScaffoldingStore',
    'ScaffoldingValidationError',
    'PilotScaffoldingRegistry',
    'PilotScaffoldingStore',
    'evaluate_scaffolding_due',
]

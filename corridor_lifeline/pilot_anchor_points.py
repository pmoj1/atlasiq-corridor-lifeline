"""Tenant-scoped pilot anchor point registry backend (A421, stdlib only).

Audit of related pilot registries before adding this module (2026-12-22):
- ``pilot_scaffolding.py`` (A406, ``PilotScaffoldingRegistry:593``) stores
  scaffolding structure/site/type labels with erected/in_use/quarantined/
  dismantled lifecycle and warning windows; it has no anchor point labels,
  anchor-type/location labels or in_service/quarantined/retired anchor point
  register. This module composes its private-SQLite/validation/due/rollup
  patterns but edits and duplicates no scaffolding capability.
- ``pilot_cranes.py`` (A410, ``PilotCraneRegistry:193``) and
  ``pilot_lifting_equipment.py`` (A405, ``PilotLiftingEquipmentRegistry:617``)
  store lifting/crane capacity and inspection-due metadata;
  ``pilot_inspections.py`` (A367, ``PilotInspectionRegistry:463``) stores
  generic asset inspections/results; ``pilot_rigging.py`` (A411) stores
  rigging equipment records; ``pilot_permits.py`` (A373,
  ``PilotPermitRegistry:476``) stores permit label/date metadata;
  ``pilot_equipment_hire.py`` (A394, ``PilotEquipmentHireRegistry:509``)
  stores equipment hire metadata. None is a tenant anchor point registry with
  anchor/type/site/location labels, caller-supplied inspection-due date and
  warning window days, in_service/quarantined/retired lifecycle, due query
  and site/type/status rollups.
- ``pilot_ppe_issues.py`` (A416, ``PilotPPEIssueRegistry:...``) stores PPE
  issuance; ``pilot_fire_equipment.py`` (A399) and
  ``pilot_vehicle_registry.py`` (A358) store other equipment classes.
  Repo-wide grep found no anchor point registry and the paths
  ``corridor_lifeline/pilot_anchor_points.py`` and
  ``tests/test_pilot_anchor_points.py`` were free on origin. A421 adds ONE
  new standalone stdlib module + NEW synthetic tests only; no existing file
  is edited, imported or duplicated.

Honesty boundary (caller-supplied labels/values only):
- Every anchor/type/site/location label is a bounded opaque caller-supplied
  synthetic label; no real people, personal data, contacts, customer/supplier
  names, emails, phone numbers, addresses, secrets, free-text notes, prices,
  certificates or licence numbers are accepted or stored.
- ``inspection_due_date`` and ``warning_window_days`` are caller-supplied
  calendar/interval metadata only. ``is_due_soon``/``is_due_today``/
  ``is_overdue`` flags are deterministic arithmetic against the injected
  clock or explicit aware ``at``; they are NOT a real inspection,
  certification, load test, safety sign-off, legal/regulatory compliance or
  regulatory advice and no external inspection/certification/authority call
  occurs. Public records carry ``record_source='caller_supplied_synthetic'``,
  ``caller_supplied_only=True``, ``real_inspection_verified=False``,
  ``certification_claimed=False``,
  ``compliance_or_regulatory_claim=False`` and ``external_calls=0``.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ANCHOR_POINTS_TABLE='pilot_anchor_points'``,
  ``EVENTS_TABLE='pilot_anchor_point_events'``,
  ``ANCHOR_POINT_ID_PREFIX='anp_'``,
  ``ANCHOR_POINT_ID_PATTERN=r'^anp_[0-9a-f]{24}$'``,
  ``ANCHOR_POINT_STATUSES=('in_service','quarantined','retired')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``DUE_STATES=('not_due','due_soon','due_today','overdue')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_WARNING_WINDOW_DAYS=30``, ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT=5000`` /
  ``HARD_MAX_ANCHOR_POINTS_PER_TENANT=20000``, label/length/list bounds.
- ``PilotAnchorPointRegistry(path, *, now=None, id_generator=None,
  max_anchor_points_per_tenant=5000)`` (aliases ``AnchorPointRegistry``,
  ``PilotAnchorPointStore``, ``AnchorPointStore``) persists tables
  ``pilot_anchor_points`` and append-only ``pilot_anchor_point_events`` in
  private SQLite via ``prepare_private_sqlite`` (0600 file / 0700 directory;
  ``:memory:``; context manager; idempotent close; invalid/empty/directory/
  symlink paths rejected before touching parents; closed stores refuse work).
  Callers may pass an isolated test path or the existing private
  ``pilot.sqlite3`` path for future coordinated wiring so existing backup/
  restore snapshots cover both tables without adding a database file. Anchor
  point ids are generated ``anp_<24 lowercase hex>`` by default or via
  optional deterministic ``id_generator(prefix)`` with bounded collision
  retry; optional explicit ``anchor_point_id`` must match the same pattern.
  Identity is scoped by ``(tenant_id, anchor_point_id)`` and same ids/labels
  may exist independently in another tenant. Schema has no customer/contact/
  email/phone/address/price/cost/currency/certificate/licence/secret or
  free-text-note columns.
- ``create_anchor_point(tenant_id, *, anchor_label, anchor_type_label,
  site_label, location_label=None, inspection_due_date,
  warning_window_days=30, status='in_service', actor=None, at=None,
  anchor_point_id=None, **extra)`` validates clean bounded tenant, non-empty
  bounded UTF-8/control-free secret/PII-free trimmed ``anchor_label``/
  ``anchor_type_label``/``site_label`` and optional ``location_label``
  (NFKC/whitespace/casefold filter keys), strict calendar
  ``inspection_due_date`` (``YYYY-MM-DD`` or ``date``; never a datetime or
  invented date), strict non-boolean integer ``warning_window_days``
  0..3650, ``status`` in ``ANCHOR_POINT_STATUSES``, bounded secret/PII-free
  actor (default ``system``), injected clock or explicit aware ``at``
  normalized UTC microseconds, optional ``anchor_point_id``, and bounded
  per-tenant count. Extra keyword fields (customer/contact/email/phone/
  certificate/licence/price/cost/currency/notes/etc.) are rejected with fixed
  secret-free ``'Unsupported fields are not accepted'``. Creates an immutable
  revision 1 record with created/updated/status-change metadata, matching
  initial quarantined/retired timestamp when applicable and one ``created``
  event atomically; explicit duplicate same-tenant id raises
  ``AnchorPointConflictError('Anchor point record already exists')``;
  failures write neither record nor event.
- ``update_status(tenant_id, anchor_point_id, status, *, actor=None,
  at=None, **extra)`` plus wrappers ``quarantine_anchor_point`` (alias
  ``quarantine``), ``reinstate_anchor_point`` (aliases
  ``return_to_service``/``reinstate``) and ``retire_anchor_point`` (alias
  ``retire``) validate target status/actor/time and apply ONLY legal
  own-tenant transitions: ``in_service -> quarantined|retired``,
  ``quarantined -> in_service|retired``; ``retired`` is terminal. Same/illegal
  transitions raise fixed ``AnchorPointStateError('Invalid anchor point status
  transition from ... to ...')`` with no mutation; status-change time must be
  aware UTC and not precede stored ``status_changed_at`` (fixed state error
  otherwise). Legal transitions increment revision, update updated/status-
  change metadata and matching ``quarantined_at``/``retired_at`` (earlier
  timestamps preserved), and append one ``status_changed`` event atomically.
  Missing/foreign ids raise generic
  ``AnchorPointNotFoundError('Anchor point record not found')``.
- Deterministic due arithmetic on every read: current UTC calendar date comes
  from explicit aware ``at`` or injected clock; ``days_until_due =
  (inspection_due_date - today).days``; ``is_overdue=True`` iff
  ``days_until_due < 0`` (due day itself is not overdue); otherwise
  ``is_due_today=True`` iff ``days_until_due == 0``; ``is_due_soon=True`` iff
  not overdue and ``0 <= days_until_due <= warning_window_days`` (exact
  warning boundary inclusive; window 0 flags due day only);
  ``is_due_or_overdue = is_overdue or is_due_soon``; ``due_state`` precedence
  ``overdue``, ``due_today``, ``due_soon``, ``not_due``. Exposed pure helper
  ``evaluate_anchor_point_due(inspection_due_date, warning_window_days, *,
  today)`` returns the same flags.
- Read-only queries: ``get_anchor_point(tenant_id, anchor_point_id, *,
  at=None)`` returns own-tenant public record or None foreign/missing.
  ``list_anchor_points(tenant_id, *, status=None, anchor_type_label=None,
  site_label=None, anchor_label=None, location_label=None, due=None,
  limit=200, offset=0, at=None)`` returns ``{'items','count','evaluated_at'}``
  ordered ``created_at DESC, anchor_point_id ASC`` with validated filters
  (``due`` strict boolean filters ``is_due_or_overdue``), strict pagination
  limit 1..500 / offset 0..100000, all evaluated at one instant.
  ``due_anchor_points(tenant_id, *, overdue_only=False,
  include_retired=False, site_label=None, anchor_type_label=None,
  limit=200, offset=0, at=None)`` (aliases ``list_due_anchor_points``/
  ``inspection_due``) lists non-retired due-soon/overdue records (retired
  excluded unless ``include_retired=True``; overdue-only when
  ``overdue_only=True``) ordered ``(days_until_due ASC,
  anchor_point_id ASC)``; ``list_overdue_anchor_points`` is a convenience
  wrapper. ``rollup_anchor_points(tenant_id, *, group_by='site', status=None,
  anchor_type_label=None, site_label=None, due=None, at=None)`` (aliases
  ``rollup``/``summary``) accepts group_by in ``('site','anchor_type',
  'status')`` and returns deterministic tenant/groups/totals counts:
  ``admin`` keys ``tenant_id``, ``evaluated_at``, ``group_by``, ``groups``
  (each ``group_key``, ``label``, ``anchor_point_count``,
  ``in_service_count``, ``quarantined_count``, ``retired_count``,
  ``due_soon_count``, ``due_today_count``, ``overdue_count``, ``due_count``),
  ``group_count``, ``total_anchor_points``, status counts,
  ``due_soon_count``, ``due_today_count``, ``overdue_count`` and
  ``due_count``. Wrappers ``site_rollup``, ``type_rollup`` and
  ``status_rollup`` delegate.
- SQLite triggers retain anchor point rows (block DELETE), protect immutable
  identity/labels/keys/due-date/warning-window/created fields, require
  revision to increase by exactly one and updated_at not to decrease,
  restrict status updates to legal transitions, and block event UPDATE/DELETE;
  no delete method exists.
- ``list_events(tenant_id, *, anchor_point_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns
  chronological own-tenant append-only audit events ``{'items','count'}`` with
  fixed keys ``event_id``, ``tenant_id``, ``anchor_point_id``, ``action``,
  ``actor``, ``at``, ``detail`` (structural created snapshot or status
  transition summary only) and strict bounded pagination.
- Public record keys: ``anchor_point_id``, ``tenant_id``, ``anchor_label``,
  ``anchor_type_label``, ``site_label``, ``location_label``,
  ``inspection_due_date``, ``warning_window_days``, ``status``,
  ``is_in_service``, ``is_quarantined``, ``is_retired``,
  ``days_until_due``, ``is_overdue``, ``is_due_today``, ``is_due_soon``,
  ``is_due_or_overdue``, ``due_state``, ``evaluated_at``, ``revision``,
  ``created_by``, ``created_at``, ``updated_by``, ``updated_at``,
  ``status_changed_by``, ``status_changed_at``, ``quarantined_at``,
  ``retired_at``, ``record_source``, ``caller_supplied_only``,
  ``real_inspection_verified``, ``certification_claimed``,
  ``compliance_or_regulatory_claim`` and ``external_calls``.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels may exist independently across tenants; foreign/missing
  reads return None/empty/generic not-found. All validation/secret/PII/not-
  found/conflict/state/limit/storage/clock/id-generator errors are fixed
  secret-free messages with status/code attributes and never echo raw inputs,
  labels, secrets, contact data or paths. No logging, network, email, webhook,
  provider, deployment, inspection/certification authority or external calls
  exist. Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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

ANCHOR_POINTS_TABLE = 'pilot_anchor_points'
EVENTS_TABLE = 'pilot_anchor_point_events'
ANCHOR_POINT_ID_PREFIX = 'anp_'
ANCHOR_POINT_ID_BYTES = 12
ANCHOR_POINT_ID_PATTERN = r'^anp_[0-9a-f]{24}$'
_ANCHOR_POINT_ID_RE = re.compile(ANCHOR_POINT_ID_PATTERN)
ANCHOR_POINT_STATUSES = ('in_service', 'quarantined', 'retired')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
DUE_STATES = ('not_due', 'due_soon', 'due_today', 'overdue')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_WARNING_WINDOW_DAYS = 30
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT = 5000
HARD_MAX_ANCHOR_POINTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_LOCATION_LABEL_CHARS = 160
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
CREATE TABLE IF NOT EXISTS {ANCHOR_POINTS_TABLE} (
    tenant_id TEXT NOT NULL,
    anchor_point_id TEXT NOT NULL,
    anchor_label TEXT NOT NULL,
    anchor_key TEXT NOT NULL,
    anchor_type_label TEXT NOT NULL,
    anchor_type_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    location_label TEXT,
    location_key TEXT,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL CHECK(
        warning_window_days BETWEEN 0 AND 3650),
    status TEXT NOT NULL CHECK(status IN (
        'in_service','quarantined','retired')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    quarantined_at TEXT,
    retired_at TEXT,
    PRIMARY KEY(tenant_id, anchor_point_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_anchor_points_tenant_created
    ON {ANCHOR_POINTS_TABLE}(tenant_id, created_at DESC, anchor_point_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_anchor_points_tenant_due
    ON {ANCHOR_POINTS_TABLE}(tenant_id, inspection_due_date ASC, anchor_point_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    anchor_point_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_anchor_point_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_anchor_points_no_delete
    BEFORE DELETE ON {ANCHOR_POINTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot anchor point records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_anchor_points_immutable
    BEFORE UPDATE ON {ANCHOR_POINTS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.anchor_point_id IS NOT OLD.anchor_point_id
      OR NEW.anchor_label IS NOT OLD.anchor_label
      OR NEW.anchor_key IS NOT OLD.anchor_key
      OR NEW.anchor_type_label IS NOT OLD.anchor_type_label
      OR NEW.anchor_type_key IS NOT OLD.anchor_type_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.location_label IS NOT OLD.location_label
      OR NEW.location_key IS NOT OLD.location_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision IS NOT OLD.revision + 1
      OR NEW.updated_at < OLD.updated_at
      OR NEW.status_changed_at < OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot anchor point immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_anchor_points_status_transition
    BEFORE UPDATE OF status ON {ANCHOR_POINTS_TABLE}
    WHEN NOT (
        (OLD.status = 'in_service'
            AND NEW.status IN ('quarantined','retired'))
        OR (OLD.status = 'quarantined'
            AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot anchor point invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_anchor_point_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot anchor point events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_anchor_point_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot anchor point events are append-only'); END;
"""


class AnchorPointError(ValueError):
    """Fixed, secret-free anchor point registry error base."""

    status = 400
    code = 'anchor_point_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class AnchorPointValidationError(AnchorPointError):
    status = 422
    code = 'anchor_point_validation_error'


class AnchorPointSecretError(AnchorPointValidationError):
    code = 'anchor_point_secret_error'


class AnchorPointPIIError(AnchorPointValidationError):
    code = 'anchor_point_pii_error'


class AnchorPointNotFoundError(AnchorPointError):
    status = 404
    code = 'anchor_point_not_found'


class AnchorPointConflictError(AnchorPointError):
    status = 409
    code = 'anchor_point_conflict'


class AnchorPointStateError(AnchorPointError):
    status = 409
    code = 'anchor_point_state_error'


class AnchorPointLimitError(AnchorPointError):
    status = 409
    code = 'anchor_point_limit_reached'


class AnchorPointStorageError(AnchorPointError):
    status = 503
    code = 'anchor_point_storage_unavailable'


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
        raise AnchorPointValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise AnchorPointSecretError(
            'tenant_id must not contain secret-like values')
    if _contains_pii(tenant_id):
        raise AnchorPointPIIError(
            'tenant_id must not contain personal or contact data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise AnchorPointValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise AnchorPointValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise AnchorPointValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise AnchorPointValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise AnchorPointSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise AnchorPointPIIError(
            label + ' must not contain personal or contact data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise AnchorPointValidationError(label + ' is invalid')
    return cleaned, key


def _clean_optional_label(value, label, max_chars=MAX_LABEL_CHARS):
    if value is None:
        return None, None
    return _clean_label(value, label, max_chars)


def _clean_anchor_point_id(value):
    if (not isinstance(value, str)
            or _ANCHOR_POINT_ID_RE.fullmatch(value) is None):
        raise AnchorPointValidationError('anchor_point_id is invalid')
    return value


def _clean_status(value):
    if not isinstance(value, str) or value not in ANCHOR_POINT_STATUSES:
        raise AnchorPointValidationError(
            'status must be one of: ' + ', '.join(ANCHOR_POINT_STATUSES))
    return value


def _clean_due_date(value):
    message = 'inspection_due_date must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise AnchorPointValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise AnchorPointValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise AnchorPointValidationError(message) from None
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise AnchorPointValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise AnchorPointValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise AnchorPointValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise AnchorPointValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise AnchorPointSecretError(
            'actor must not contain secret-like values')
    if _contains_pii(cleaned):
        raise AnchorPointPIIError(
            'actor must not contain personal or contact data')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise AnchorPointValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise AnchorPointValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise AnchorPointValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AnchorPointValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AnchorPointValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AnchorPointValidationError(label) from None
    else:
        raise AnchorPointValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AnchorPointValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AnchorPointValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def evaluate_anchor_point_due(inspection_due_date, warning_window_days, *,
                              today):
    """Pure caller-supplied due-date/warning arithmetic returning flags."""
    due_text = _clean_due_date(inspection_due_date)
    window = _clean_warning_window(warning_window_days)
    if isinstance(today, datetime):
        raise AnchorPointValidationError(
            'today must be a valid YYYY-MM-DD date')
    today_text = _clean_due_date(today)
    days_until_due = (
        date.fromisoformat(due_text) - date.fromisoformat(today_text)).days
    is_overdue = days_until_due < 0
    is_due_today = days_until_due == 0
    is_due_soon = (not is_overdue) and days_until_due <= window
    is_due_or_overdue = is_overdue or is_due_soon
    if is_overdue:
        due_state = 'overdue'
    elif is_due_today:
        due_state = 'due_today'
    elif is_due_soon:
        due_state = 'due_soon'
    else:
        due_state = 'not_due'
    return {
        'days_until_due': days_until_due,
        'is_overdue': is_overdue,
        'is_due_today': is_due_today,
        'is_due_soon': is_due_soon,
        'is_due_or_overdue': is_due_or_overdue,
        'due_state': due_state,
    }


class PilotAnchorPointRegistry:
    """Private SQLite-backed tenant anchor point registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_anchor_points_per_tenant=
                 DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT):
        if now is not None and not callable(now):
            raise AnchorPointValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise AnchorPointValidationError('id_generator must be callable')
        if (type(max_anchor_points_per_tenant) is not int
                or not 1 <= max_anchor_points_per_tenant
                <= HARD_MAX_ANCHOR_POINTS_PER_TENANT):
            raise AnchorPointValidationError(
                'max_anchor_points_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ANCHOR_POINTS_PER_TENANT}')
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise AnchorPointValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_anchor_points_per_tenant = max_anchor_points_per_tenant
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
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None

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
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable')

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
            raise AnchorPointValidationError(
                'Anchor point registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Anchor point registry clock is invalid')
        except AnchorPointValidationError:
            raise AnchorPointValidationError(
                'Anchor point registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    @staticmethod
    def _fetch_locked(db, tenant_id, anchor_point_id):
        try:
            return db.execute(
                'SELECT * FROM ' + ANCHOR_POINTS_TABLE +
                ' WHERE tenant_id=? AND anchor_point_id=?',
                (tenant_id, anchor_point_id)).fetchone()
        except sqlite3.Error:
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None

    @staticmethod
    def _parse_stored_instant(value):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable')
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _parse_stored_date(value):
        try:
            if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
                raise ValueError
            return date.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None

    @classmethod
    def _public(cls, row, moment):
        status = row['status']
        if status not in ANCHOR_POINT_STATUSES:
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable')
        due_date = cls._parse_stored_date(row['inspection_due_date'])
        try:
            window = int(row['warning_window_days'])
        except (TypeError, ValueError):
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None
        if not 0 <= window <= MAX_WARNING_WINDOW_DAYS:
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable')
        due = evaluate_anchor_point_due(
            due_date.isoformat(), window, today=moment.date().isoformat())
        return {
            'anchor_point_id': row['anchor_point_id'],
            'tenant_id': row['tenant_id'],
            'anchor_label': row['anchor_label'],
            'anchor_type_label': row['anchor_type_label'],
            'site_label': row['site_label'],
            'location_label': row['location_label'],
            'inspection_due_date': due_date.isoformat(),
            'warning_window_days': window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
            'is_retired': status == 'retired',
            'days_until_due': due['days_until_due'],
            'is_overdue': due['is_overdue'],
            'is_due_today': due['is_due_today'],
            'is_due_soon': due['is_due_soon'],
            'is_due_or_overdue': due['is_due_or_overdue'],
            'due_state': due['due_state'],
            'evaluated_at': _iso(moment),
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'quarantined_at': row['quarantined_at'],
            'retired_at': row['retired_at'],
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
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'anchor_point_id': row['anchor_point_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _append_event_locked(db, tenant_id, anchor_point_id, action, actor,
                             at, detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,anchor_point_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, anchor_point_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise AnchorPointStorageError(
                'Anchor point registry storage unavailable') from None

    def _new_id(self):
        if self._id_generator is None:
            return ANCHOR_POINT_ID_PREFIX + secrets.token_hex(
                ANCHOR_POINT_ID_BYTES)
        try:
            candidate = self._id_generator(ANCHOR_POINT_ID_PREFIX)
        except Exception:
            raise AnchorPointValidationError(
                'Anchor point id generator is invalid') from None
        if (not isinstance(candidate, str)
                or _ANCHOR_POINT_ID_RE.fullmatch(candidate) is None):
            raise AnchorPointValidationError(
                'Anchor point id generator is invalid')
        return candidate

    def create_anchor_point(self, tenant_id, *, anchor_label,
                            anchor_type_label, site_label,
                            location_label=None, inspection_due_date,
                            warning_window_days=DEFAULT_WARNING_WINDOW_DAYS,
                            status='in_service', actor=None, at=None,
                            anchor_point_id=None, **extra):
        """Create one immutable own-tenant anchor point record."""
        if extra:
            raise AnchorPointValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        anchor_label, anchor_key = _clean_label(anchor_label, 'anchor_label')
        anchor_type_label, anchor_type_key = _clean_label(
            anchor_type_label, 'anchor_type_label')
        site_label, site_key = _clean_label(site_label, 'site_label')
        location_label, location_key = _clean_optional_label(
            location_label, 'location_label', MAX_LOCATION_LABEL_CHARS)
        due_date = _clean_due_date(inspection_due_date)
        warning_window_days = _clean_warning_window(warning_window_days)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        explicit_id = anchor_point_id is not None
        if explicit_id:
            anchor_point_id = _clean_anchor_point_id(anchor_point_id)
        detail = {
            'anchor_label': anchor_label,
            'anchor_type_label': anchor_type_label,
            'site_label': site_label,
            'location_label': location_label,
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
                    candidate = (anchor_point_id if explicit_id
                                 else self._new_id())
                    try:
                        self._db.execute('BEGIN IMMEDIATE')
                        existing = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        if existing is not None:
                            self._db.rollback()
                            if explicit_id:
                                raise AnchorPointConflictError(
                                    'Anchor point record already exists')
                            continue
                        count = self._db.execute(
                            'SELECT COUNT(*) FROM ' + ANCHOR_POINTS_TABLE +
                            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                        if int(count) >= self.max_anchor_points_per_tenant:
                            self._db.rollback()
                            raise AnchorPointLimitError(
                                'Anchor point record limit reached')
                        quarantined_at = (
                            at_iso if status == 'quarantined' else None)
                        retired_at = (
                            at_iso if status == 'retired' else None)
                        self._db.execute(
                            'INSERT INTO ' + ANCHOR_POINTS_TABLE +
                            '(tenant_id,anchor_point_id,anchor_label,'
                            'anchor_key,anchor_type_label,anchor_type_key,'
                            'site_label,site_key,location_label,location_key,'
                            'inspection_due_date,warning_window_days,status,'
                            'revision,created_by,created_at,updated_by,'
                            'updated_at,status_changed_by,status_changed_at,'
                            'quarantined_at,retired_at)'
                            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                            '?,?,?)',
                            (tenant_id, candidate, anchor_label, anchor_key,
                             anchor_type_label, anchor_type_key, site_label,
                             site_key, location_label, location_key, due_date,
                             warning_window_days, status, 1, actor, at_iso,
                             actor, at_iso, actor, at_iso, quarantined_at,
                             retired_at))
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
                            raise AnchorPointConflictError(
                                'Anchor point record already exists'
                            ) from None
                        continue
                    except sqlite3.Error:
                        self._rollback_quietly()
                        raise AnchorPointStorageError(
                            'Anchor point registry storage unavailable'
                        ) from None
                    except AnchorPointError:
                        self._rollback_quietly()
                        raise
                raise AnchorPointStorageError(
                    'Could not allocate anchor point id')
            except AnchorPointError:
                self._rollback_quietly()
                raise

    def get_anchor_point(self, tenant_id, anchor_point_id, *, at=None):
        """Return own-tenant public record or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        anchor_point_id = _clean_anchor_point_id(anchor_point_id)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                row = self._fetch_locked(
                    self._db, tenant_id, anchor_point_id)
                return None if row is None else self._public(row, moment)
            except AnchorPointError:
                raise
            except sqlite3.Error:
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None

    def update_status(self, tenant_id, anchor_point_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal status transition and append an audit event."""
        if extra:
            raise AnchorPointValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        anchor_point_id = _clean_anchor_point_id(anchor_point_id)
        new_status = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, anchor_point_id)
                if row is None:
                    self._db.rollback()
                    raise AnchorPointNotFoundError(
                        'Anchor point record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    self._db.rollback()
                    raise AnchorPointStateError(
                        'Invalid anchor point status transition from '
                        f'{old_status} to {new_status}')
                previous = self._parse_stored_instant(row['status_changed_at'])
                if moment < previous:
                    self._db.rollback()
                    raise AnchorPointStateError(
                        'Status change time cannot precede the previous '
                        'status timestamp')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    at_iso if new_status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    at_iso if new_status == 'retired' else row['retired_at'])
                cursor = self._db.execute(
                    'UPDATE ' + ANCHOR_POINTS_TABLE +
                    ' SET status=?, revision=?, updated_at=?, updated_by=?,'
                    ' status_changed_at=?, status_changed_by=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND anchor_point_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso, actor,
                     quarantined_at, retired_at, tenant_id, anchor_point_id,
                     old_status))
                if cursor.rowcount != 1:
                    raise AnchorPointStorageError(
                        'Anchor point registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, anchor_point_id, 'status_changed',
                    actor, at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, anchor_point_id)
                if updated is None:
                    raise AnchorPointStorageError(
                        'Anchor point registry storage unavailable')
                self._db.commit()
                return self._public(updated, moment)
            except AnchorPointError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None

    def quarantine_anchor_point(self, tenant_id, anchor_point_id, *,
                                actor=None, at=None, **extra):
        return self.update_status(
            tenant_id, anchor_point_id, 'quarantined', actor=actor, at=at,
            **extra)

    def reinstate_anchor_point(self, tenant_id, anchor_point_id, *,
                               actor=None, at=None, **extra):
        return self.update_status(
            tenant_id, anchor_point_id, 'in_service', actor=actor, at=at,
            **extra)

    def retire_anchor_point(self, tenant_id, anchor_point_id, *, actor=None,
                            at=None, **extra):
        return self.update_status(
            tenant_id, anchor_point_id, 'retired', actor=actor, at=at,
            **extra)

    quarantine = quarantine_anchor_point
    reinstate = reinstate_anchor_point
    return_to_service = reinstate_anchor_point
    retire = retire_anchor_point

    def list_anchor_points(self, tenant_id, *, status=None,
                           anchor_type_label=None, site_label=None,
                           anchor_label=None, location_label=None, due=None,
                           limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant anchor points newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        if due is not None and type(due) is not bool:
            raise AnchorPointValidationError('due must be a boolean')
        type_key = None
        if anchor_type_label is not None:
            _display, type_key = _clean_label(
                anchor_type_label, 'anchor_type_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        anchor_key = None
        if anchor_label is not None:
            _display, anchor_key = _clean_label(anchor_label, 'anchor_label')
        location_key = None
        if location_label is not None:
            _display, location_key = _clean_label(
                location_label, 'location_label', MAX_LOCATION_LABEL_CHARS)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('anchor_type_key', type_key),
                ('site_key', site_key),
                ('anchor_key', anchor_key),
                ('location_key', location_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + ANCHOR_POINTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, anchor_point_id ASC',
                    tuple(params)).fetchall()
            except AnchorPointError:
                raise
            except sqlite3.Error:
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items
                         if item['is_due_or_overdue'] is due]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': _iso(moment)}

    def due_anchor_points(self, tenant_id, *, overdue_only=False,
                          include_retired=False, site_label=None,
                          anchor_type_label=None, limit=DEFAULT_LIST_LIMIT,
                          offset=0, at=None):
        """List due-soon/overdue own-tenant anchor points deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(overdue_only) is not bool:
            raise AnchorPointValidationError(
                'overdue_only must be a boolean')
        if type(include_retired) is not bool:
            raise AnchorPointValidationError(
                'include_retired must be a boolean')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        type_key = None
        if anchor_type_label is not None:
            _display, type_key = _clean_label(
                anchor_type_label, 'anchor_type_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        if type_key is not None:
            clauses.append('anchor_type_key=?')
            params.append(type_key)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + ANCHOR_POINTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses), tuple(params)).fetchall()
            except AnchorPointError:
                raise
            except sqlite3.Error:
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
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
                item['days_until_due'], item['anchor_point_id']))
            page = selected[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': _iso(moment)}

    list_due_anchor_points = due_anchor_points
    inspection_due = due_anchor_points

    def list_overdue_anchor_points(self, tenant_id, **kwargs):
        kwargs['overdue_only'] = True
        return self.due_anchor_points(tenant_id, **kwargs)

    def rollup_anchor_points(self, tenant_id, *, group_by='site', status=None,
                             anchor_type_label=None, site_label=None,
                             due=None, at=None):
        """Deterministically roll up own-tenant anchor point counts/flags."""
        tenant_id = _clean_tenant_id(tenant_id)
        if (not isinstance(group_by, str)
                or group_by not in ('site', 'anchor_type', 'status')):
            raise AnchorPointValidationError(
                'group_by must be one of: site, anchor_type, status')
        if status is not None:
            status = _clean_status(status)
        if due is not None and type(due) is not bool:
            raise AnchorPointValidationError('due must be a boolean')
        type_key = None
        if anchor_type_label is not None:
            _display, type_key = _clean_label(
                anchor_type_label, 'anchor_type_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('anchor_type_key', type_key),
                ('site_key', site_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        key_column = {
            'site': 'site_key',
            'anchor_type': 'anchor_type_key',
            'status': 'status',
        }[group_by]
        label_column = {
            'site': 'site_label',
            'anchor_type': 'anchor_type_label',
            'status': 'status',
        }[group_by]
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                rows = self._db.execute(
                    'SELECT * FROM ' + ANCHOR_POINTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at ASC, anchor_point_id ASC',
                    tuple(params)).fetchall()
            except AnchorPointError:
                raise
            except sqlite3.Error:
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None
            groups = {}
            totals = {
                'anchor_points': 0, 'in_service': 0, 'quarantined': 0,
                'retired': 0, 'due_soon': 0, 'due_today': 0, 'overdue': 0,
                'due': 0,
            }
            for row in rows:
                item = self._public(row, moment)
                if due is not None and item['is_due_or_overdue'] is not due:
                    continue
                key = row[key_column]
                label = row[label_column]
                group = groups.get(key)
                if group is None:
                    group = {
                        'group_key': key,
                        'label': label,
                        'anchor_point_count': 0,
                        'in_service_count': 0,
                        'quarantined_count': 0,
                        'retired_count': 0,
                        'due_soon_count': 0,
                        'due_today_count': 0,
                        'overdue_count': 0,
                        'due_count': 0,
                    }
                    groups[key] = group
                group['anchor_point_count'] += 1
                group[item['status'] + '_count'] += 1
                if item['is_due_soon']:
                    group['due_soon_count'] += 1
                if item['is_due_today']:
                    group['due_today_count'] += 1
                if item['is_overdue']:
                    group['overdue_count'] += 1
                if item['is_due_or_overdue']:
                    group['due_count'] += 1
                totals['anchor_points'] += 1
                totals[item['status']] += 1
                if item['is_due_soon']:
                    totals['due_soon'] += 1
                if item['is_due_today']:
                    totals['due_today'] += 1
                if item['is_overdue']:
                    totals['overdue'] += 1
                if item['is_due_or_overdue']:
                    totals['due'] += 1
            public_groups = [groups[key] for key in sorted(groups)]
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'group_by': group_by,
                'groups': public_groups,
                'group_count': len(public_groups),
                'total_anchor_points': totals['anchor_points'],
                'in_service_count': totals['in_service'],
                'quarantined_count': totals['quarantined'],
                'retired_count': totals['retired'],
                'due_soon_count': totals['due_soon'],
                'due_today_count': totals['due_today'],
                'overdue_count': totals['overdue'],
                'due_count': totals['due'],
            }

    rollup = rollup_anchor_points
    summary = rollup_anchor_points

    def site_rollup(self, tenant_id, *, status=None, anchor_type_label=None,
                    site_label=None, due=None, at=None):
        return self.rollup_anchor_points(
            tenant_id, group_by='site', status=status,
            anchor_type_label=anchor_type_label, site_label=site_label,
            due=due, at=at)

    def type_rollup(self, tenant_id, *, status=None, anchor_type_label=None,
                    site_label=None, due=None, at=None):
        return self.rollup_anchor_points(
            tenant_id, group_by='anchor_type', status=status,
            anchor_type_label=anchor_type_label, site_label=site_label,
            due=due, at=at)

    def status_rollup(self, tenant_id, *, status=None, anchor_type_label=None,
                      site_label=None, due=None, at=None):
        return self.rollup_anchor_points(
            tenant_id, group_by='status', status=status,
            anchor_type_label=anchor_type_label, site_label=site_label,
            due=due, at=at)

    def list_events(self, tenant_id, *, anchor_point_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only anchor point events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if anchor_point_id is not None:
            anchor_point_id = _clean_anchor_point_id(anchor_point_id)
        if action is not None:
            action = _clean_action_filter(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if anchor_point_id is not None:
            clauses.append('anchor_point_id=?')
            params.append(anchor_point_id)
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
                raise AnchorPointStorageError(
                    'Anchor point registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


AnchorPointRegistry = PilotAnchorPointRegistry
PilotAnchorPointStore = PilotAnchorPointRegistry
AnchorPointStore = PilotAnchorPointRegistry

__all__ = [
    'ANCHOR_POINTS_TABLE',
    'ANCHOR_POINT_ID_BYTES',
    'ANCHOR_POINT_ID_PATTERN',
    'ANCHOR_POINT_ID_PREFIX',
    'ANCHOR_POINT_STATUSES',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT',
    'DEFAULT_WARNING_WINDOW_DAYS',
    'DUE_STATES',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_ANCHOR_POINTS_PER_TENANT',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_LOCATION_LABEL_CHARS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_WARNING_WINDOW_DAYS',
    'RECORD_SOURCE',
    'REDACTED',
    'AnchorPointConflictError',
    'AnchorPointError',
    'AnchorPointLimitError',
    'AnchorPointNotFoundError',
    'AnchorPointPIIError',
    'AnchorPointRegistry',
    'AnchorPointSecretError',
    'AnchorPointStateError',
    'AnchorPointStorageError',
    'AnchorPointStore',
    'AnchorPointValidationError',
    'PilotAnchorPointRegistry',
    'PilotAnchorPointStore',
    'evaluate_anchor_point_due',
]

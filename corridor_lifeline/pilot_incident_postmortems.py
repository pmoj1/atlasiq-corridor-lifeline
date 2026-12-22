"""Tenant-scoped pilot incident postmortem registry backend (A461, stdlib only).

Audit of existing incident/operations code before this module (2026-12-22):
- ``pilot_incidents.py`` (A321) stores tenant incident records and an
  open/acknowledged/escalated/resolved escalation state machine with timers,
  descriptions/notes and state audit. It has no postmortem lifecycle
  (draft/in-review/published), caller-supplied timeline entries or action
  items (owner/due/done) and no overdue-action rollup. This module does not
  edit or duplicate incident response storage.
- ``pilot_incident_downtime.py`` (A376) stores incident downtime/escalation
  records; it has no postmortem narrative/timeline/action registry.
- ``pilot_support_tickets.py`` (A446) stores support-ticket lifecycles,
  comments and SLA due evaluation; it is not an incident postmortem registry.
  This module reuses the workspace's bounded-label/append-only-event/private-
  SQLite patterns without modifying that module.
- ``pilot_success_metrics.py`` (A451) computes tenant health metric snapshots
  from caller records; it is not an incident postmortem store.
- ``pilot_config_changes.py`` (A329) stores config-change approval/rollback
  proposals; no incident postmortem capability exists there.
- Repo-wide search found no ``pilot_incident_postmortems.py`` or incident
  postmortem registry/tests; both target paths were free on origin.

Honesty / metadata boundary:
- **Caller-supplied synthetic labels only.** ``incident_label``,
  ``severity_label``, timeline labels, action/owner labels and optional
  action labels are opaque bounded labels supplied by the caller. They are
  **not** real incident reports, real customer/employee names, real severity
  determinations, real postmortem findings, safety/legal conclusions or
  compliance records. Extra fields (for example email/phone/customer/
  contact/price/description/notes/certificate) are rejected with fixed
  secret-free errors; labels matching secret-like or PII/URL patterns are
  rejected; no PII columns exist in the schema.
- ``due_label`` is a strict caller-supplied calendar-date label
  (``YYYY-MM-DD`` or date object), used only for deterministic overdue
  comparison against the injected/aware-UTC evaluation instant's UTC date:
  an action is overdue iff ``done`` is false and ``due_date < evaluated_date``
  (due today is not overdue; done actions are never overdue).
  ``days_until_due = (due_date - evaluated_date).days`` is included per
  action. No timers/background threads/external calls exist; every read
  resolves one explicit/injected aware UTC instant.
- Every public record carries explicit honesty flags:
  ``record_source='caller_supplied_synthetic'``, ``caller_supplied_only=True``,
  ``real_incident_claimed=False``, ``real_customer_claimed=False``,
  ``pii_fields_stored=False``, ``external_calls=0`` and a fixed notice.
- No frontend/UI, server, OpenAPI, CLI, network, email, provider, deployment,
  secret, spending, signup or package-install action exists here.
  **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``POSTMORTEMS_TABLE='pilot_incident_postmortems'``,
  ``TIMELINE_TABLE='pilot_incident_postmortem_timeline'``,
  ``ACTIONS_TABLE='pilot_incident_postmortem_actions'``,
  ``EVENTS_TABLE='pilot_incident_postmortem_events'``,
  ``POSTMORTEM_ID_PREFIX='ipm_'``,
  ``POSTMORTEM_ID_PATTERN=r'^ipm_[0-9a-f]{24}$'``,
  ``STATUSES=('draft','in_review','published')``,
  ``LEGAL_TRANSITIONS={'draft':('in_review',),
  'in_review':('draft','published'),'published':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``, per-tenant caps (1000 default
  / 5000 hard), label/timeline/action/list bounds, ``REDACTED='[REDACTED]'``
  and ``POSTMORTEM_NOTICE``.
- ``PilotIncidentPostmortemRegistry(path, *, now=None, id_generator=None,
  max_postmortems_per_tenant=1000)`` (aliases ``IncidentPostmortemRegistry``,
  ``PilotIncidentPostmortemStore``, ``IncidentPostmortemStore``) persists
  main records, timeline entries, action items and append-only events in
  private SQLite tables via ``prepare_private_sqlite`` (0600 file/0700
  directory; ``:memory:``; context manager/idempotent close; invalid/empty/
  directory/symlink paths rejected before touching parents; closed stores
  refuse work). Callers may pass a private ``pilot.sqlite3`` path in a future
  wiring lane so backup snapshots include all four tables without another
  database file.
- ``create_postmortem(tenant_id, *, incident_label, severity_label,
  timeline_entries=None, action_items=None, actor=None, at=None,
  postmortem_id=None, **extra)`` rejects extra fields fixed
  ``'Unsupported fields are not accepted'``, validates tenant/actor/id/
  labels, optional timeline entries list (max 200; each item is a bounded
  label string or mapping with required ``entry_label`` and optional aware
  ``occurred_at``; unsupported mapping fields rejected) and optional action
  items list (max 200; each mapping allows only ``action_label`` optional,
  ``owner_label`` required bounded label, ``due_label`` required strict
  YYYY-MM-DD calendar date, ``done`` required strict boolean). Creates an
  immutable-metadata ``draft`` postmortem revision 1 with UTC created/
  updated/status-changed metadata, ``in_review_at=None``,
  ``published_at=None``, generated ``ipm_<24 hex>`` id (8-attempt collision
  retry) or validated explicit id (same-tenant duplicate conflict; same id
  allowed independently across tenants), per-tenant cap, timeline/action
  rows in order and one ``created`` event atomically; failures write none.
- Lifecycle: ``set_status(tenant_id, postmortem_id, status, *, actor=None,
  at=None)`` (alias ``update_status``) plus ``submit_for_review`` (to
  ``in_review``), ``return_to_draft`` (to ``draft``) and
  ``publish_postmortem`` (to ``published``) validate target/actor/time;
  same current status is idempotent no-op returning record without event/
  revision/stored-time churn; legal transitions bump revision, update UTC
  updated/status-changed metadata, set/update ``in_review_at`` on entering
  ``in_review`` and ``published_at`` on publish while preserving prior
  timestamps, and append one ``status_changed`` event atomically; invalid/
  published-terminal transitions raise fixed ``IncidentPostmortemStateError``
  (409); missing/foreign ids raise generic
  ``IncidentPostmortemNotFoundError('Incident postmortem not found')``.
  SQLite triggers reject postmortem DELETE/immutable metadata/no-op updates,
  timeline/action UPDATE/DELETE and event UPDATE/DELETE. Metadata/timeline/
  action rows are immutable after create; no action-edit API exists in this
  metadata snapshot.
- Reads: ``get_postmortem(tenant_id, postmortem_id, *, at=None)`` (alias
  ``get``) returns own-tenant public record or None; ``list_postmortems(
  tenant_id, *, status=None, incident_label=None, severity_label=None,
  limit=200, offset=0, at=None)`` (alias ``list``) returns
  ``{'items','count','evaluated_at','evaluated_date'}`` ordered
  ``created_at DESC, postmortem_id ASC`` with validated status/label filters
  and strict pagination; ``overdue_actions(tenant_id, *, status=None,
  incident_label=None, severity_label=None, owner_label=None, limit=200,
  offset=0, at=None)`` (alias ``list_overdue_actions``) returns own-tenant
  undone overdue action items ordered ``due_label ASC, postmortem_id ASC,
  action_index ASC`` with envelope; ``action_rollup(tenant_id, *, status=None,
  incident_label=None, severity_label=None, at=None)`` (aliases
  ``overdue_action_rollup``/``overdue_rollup``) deterministically rolls up
  postmortem_count/action_count/done_count/undone_count/overdue_count plus
  sorted by_owner and by_postmortem breakdowns from one resolved UTC instant.
- ``list_events(tenant_id, postmortem_id=None, *, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  append-only own-tenant events with fixed keys ``event_id/tenant_id/
  postmortem_id/action/actor/at/detail``.
- Strict tenant isolation applies to all reads/writes/rollups/events. All
  validation/not-found/conflict/state/limit/storage/clock/id-generator errors
  are fixed secret-free subclasses with ``status``/``code`` attributes and
  never echo raw inputs, labels, timeline text, secrets, PII or paths.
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

POSTMORTEMS_TABLE = 'pilot_incident_postmortems'
TIMELINE_TABLE = 'pilot_incident_postmortem_timeline'
ACTIONS_TABLE = 'pilot_incident_postmortem_actions'
EVENTS_TABLE = 'pilot_incident_postmortem_events'
POSTMORTEM_ID_PREFIX = 'ipm_'
POSTMORTEM_ID_PATTERN = r'^ipm_[0-9a-f]{24}$'
STATUSES = ('draft', 'in_review', 'published')
LEGAL_TRANSITIONS = {
    'draft': ('in_review',),
    'in_review': ('draft', 'published'),
    'published': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_POSTMORTEMS_PER_TENANT = 1000
HARD_MAX_POSTMORTEMS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_TIMELINE_ENTRIES = 200
MAX_ACTION_ITEMS = 200
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
POSTMORTEM_NOTICE = (
    'Caller-supplied synthetic incident postmortem labels, timeline entries '
    'and action items only; not a real incident, customer, safety, legal, '
    'regulatory or compliance record.'
)

_POSTMORTEM_ID_RE = re.compile(POSTMORTEM_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'client[_-]?secret|signing[_-]?key|encryption[_-]?key|session|csrf|otp|'
    r'bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE)-----'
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
CREATE TABLE IF NOT EXISTS {POSTMORTEMS_TABLE} (
    tenant_id TEXT NOT NULL,
    postmortem_id TEXT NOT NULL,
    incident_label TEXT NOT NULL,
    incident_key TEXT NOT NULL,
    severity_label TEXT NOT NULL,
    severity_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','in_review','published')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    in_review_at TEXT,
    published_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, postmortem_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortems_tenant_created
    ON {POSTMORTEMS_TABLE}(tenant_id, created_at DESC, postmortem_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortems_tenant_filters
    ON {POSTMORTEMS_TABLE}(
        tenant_id, status, incident_key, severity_key);
CREATE TABLE IF NOT EXISTS {TIMELINE_TABLE} (
    tenant_id TEXT NOT NULL,
    postmortem_id TEXT NOT NULL,
    entry_index INTEGER NOT NULL CHECK(entry_index >= 1),
    entry_label TEXT NOT NULL,
    occurred_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, postmortem_id, entry_index)
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortem_timeline_parent
    ON {TIMELINE_TABLE}(tenant_id, postmortem_id, entry_index);
CREATE TABLE IF NOT EXISTS {ACTIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    postmortem_id TEXT NOT NULL,
    action_index INTEGER NOT NULL CHECK(action_index >= 1),
    action_label TEXT,
    owner_label TEXT NOT NULL,
    owner_key TEXT NOT NULL,
    due_label TEXT NOT NULL,
    done INTEGER NOT NULL CHECK(done IN (0,1)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, postmortem_id, action_index)
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortem_actions_parent
    ON {ACTIONS_TABLE}(tenant_id, postmortem_id, action_index);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortem_actions_owner
    ON {ACTIONS_TABLE}(tenant_id, owner_key, due_label);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    postmortem_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_postmortem_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortems_no_delete
    BEFORE DELETE ON {POSTMORTEMS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortems are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortems_immutable
    BEFORE UPDATE ON {POSTMORTEMS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.postmortem_id IS NOT OLD.postmortem_id
      OR NEW.incident_label IS NOT OLD.incident_label
      OR NEW.incident_key IS NOT OLD.incident_key
      OR NEW.severity_label IS NOT OLD.severity_label
      OR NEW.severity_key IS NOT OLD.severity_key
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
      OR NEW.status IS OLD.status
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem metadata is protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_timeline_no_update
    BEFORE UPDATE ON {TIMELINE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem timeline is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_timeline_no_delete
    BEFORE DELETE ON {TIMELINE_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem timeline is retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_actions_no_update
    BEFORE UPDATE ON {ACTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem action items are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_actions_no_delete
    BEFORE DELETE ON {ACTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem action items are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_postmortem_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident postmortem events are append-only'); END;
"""


class IncidentPostmortemError(ValueError):
    """Fixed, secret-free incident postmortem error base."""

    status = 400
    code = 'incident_postmortem_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class IncidentPostmortemValidationError(IncidentPostmortemError):
    status = 422
    code = 'incident_postmortem_validation_error'


class IncidentPostmortemNotFoundError(IncidentPostmortemError):
    status = 404
    code = 'incident_postmortem_not_found'


class IncidentPostmortemConflictError(IncidentPostmortemError):
    status = 409
    code = 'incident_postmortem_conflict'


class IncidentPostmortemStateError(IncidentPostmortemError):
    status = 409
    code = 'incident_postmortem_state_error'


class IncidentPostmortemLimitError(IncidentPostmortemError):
    status = 409
    code = 'incident_postmortem_limit'


class IncidentPostmortemStorageError(IncidentPostmortemError):
    status = 503
    code = 'incident_postmortem_storage_unavailable'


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
        or not _valid_utf8(tenant_id)
        or _contains_secret(tenant_id)
        or _contains_pii(tenant_id)
    ):
        raise IncidentPostmortemValidationError(
            'A valid tenant_id is required')
    return tenant_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise IncidentPostmortemValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise IncidentPostmortemValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise IncidentPostmortemValidationError('actor is invalid')
    if _contains_secret(cleaned) or _contains_pii(cleaned):
        return REDACTED
    return cleaned


def _clean_postmortem_id(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or _POSTMORTEM_ID_RE.fullmatch(value) is None
    ):
        raise IncidentPostmortemValidationError('postmortem_id is invalid')
    return value


def _clean_label(value, field, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise IncidentPostmortemValidationError(field + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise IncidentPostmortemValidationError(field + ' is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise IncidentPostmortemValidationError(
            f'{field} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise IncidentPostmortemValidationError(
            'Labels must not contain secret-like values')
    if _contains_pii(cleaned):
        raise IncidentPostmortemValidationError(
            'Labels must not contain personal or URL-like values')
    key = _label_key(cleaned)
    if not key or len(key) > max_chars:
        raise IncidentPostmortemValidationError(field + ' is invalid')
    return cleaned, key


def _clean_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise IncidentPostmortemValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_bool_filter(value, field):
    if type(value) is not bool:
        raise IncidentPostmortemValidationError(field + ' must be a boolean')
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise IncidentPostmortemValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise IncidentPostmortemValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise IncidentPostmortemValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, field='at'):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise IncidentPostmortemValidationError(message)
        try:
            normalized = value.replace('Z', '+00:00').replace('z', '+00:00')
            parsed = datetime.fromisoformat(normalized)
        except (ValueError, TypeError, OverflowError):
            raise IncidentPostmortemValidationError(message) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise IncidentPostmortemValidationError(message) from None
        if not math.isfinite(number):
            raise IncidentPostmortemValidationError(message)
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise IncidentPostmortemValidationError(message) from None
    else:
        raise IncidentPostmortemValidationError(message)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise IncidentPostmortemValidationError(message)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise IncidentPostmortemValidationError(message) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(
        timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _clean_due_label(value):
    message = 'due_label must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise IncidentPostmortemValidationError(message)
    if isinstance(value, Date):
        return value
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise IncidentPostmortemValidationError(message)
    try:
        return Date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise IncidentPostmortemValidationError(message) from None


def _clean_timeline_entries(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise IncidentPostmortemValidationError(
            'timeline_entries must be a list')
    if len(value) > MAX_TIMELINE_ENTRIES:
        raise IncidentPostmortemValidationError(
            'timeline_entries must contain at most '
            f'{MAX_TIMELINE_ENTRIES} entries')
    cleaned = []
    for item in value:
        if isinstance(item, str):
            label, _key = _clean_label(item, 'timeline entry label')
            occurred_at = None
        elif isinstance(item, dict):
            if set(item) - {'entry_label', 'occurred_at'}:
                raise IncidentPostmortemValidationError(
                    'Unsupported timeline entry fields are not accepted')
            if 'entry_label' not in item:
                raise IncidentPostmortemValidationError(
                    'timeline entry entry_label is required')
            label, _key = _clean_label(
                item['entry_label'], 'timeline entry label')
            occurred_raw = item.get('occurred_at')
            occurred_at = (
                None if occurred_raw is None
                else _iso(_coerce_instant(
                    occurred_raw, 'timeline entry occurred_at'))
            )
        else:
            raise IncidentPostmortemValidationError(
                'timeline entries must be labels or mappings')
        cleaned.append((label, occurred_at))
    return cleaned


def _clean_action_items(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise IncidentPostmortemValidationError(
            'action_items must be a list')
    if len(value) > MAX_ACTION_ITEMS:
        raise IncidentPostmortemValidationError(
            'action_items must contain at most '
            f'{MAX_ACTION_ITEMS} items')
    cleaned = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise IncidentPostmortemValidationError(
                'action_items items must be mappings')
        if set(item) - {
            'action_label', 'owner_label', 'due_label', 'done',
        }:
            raise IncidentPostmortemValidationError(
                'Unsupported action item fields are not accepted')
        action_label_raw = item.get('action_label')
        action_label = (
            None if action_label_raw is None
            else _clean_label(action_label_raw, 'action_label')[0]
        )
        owner_label, owner_key = _clean_label(
            item.get('owner_label'), 'owner_label')
        due_label = _clean_due_label(item.get('due_label')).isoformat()
        done = item.get('done')
        if type(done) is not bool:
            raise IncidentPostmortemValidationError(
                'done must be a boolean')
        cleaned.append({
            'action_index': index,
            'action_label': action_label,
            'owner_label': owner_label,
            'owner_key': owner_key,
            'due_label': due_label,
            'done': done,
        })
    return cleaned


class PilotIncidentPostmortemRegistry:
    """Private SQLite-backed tenant incident postmortem registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_postmortems_per_tenant=DEFAULT_MAX_POSTMORTEMS_PER_TENANT):
        if now is not None and not callable(now):
            raise IncidentPostmortemValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise IncidentPostmortemValidationError(
                'id_generator must be callable')
        if (
            type(max_postmortems_per_tenant) is not int
            or not 1 <= max_postmortems_per_tenant
            <= HARD_MAX_POSTMORTEMS_PER_TENANT
        ):
            raise IncidentPostmortemValidationError(
                'max_postmortems_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_POSTMORTEMS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_postmortems_per_tenant = max_postmortems_per_tenant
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
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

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
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable')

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
            raise IncidentPostmortemValidationError(
                'Incident postmortem registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Incident postmortem registry clock')
        except IncidentPostmortemValidationError:
            raise IncidentPostmortemValidationError(
                'Incident postmortem registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = POSTMORTEM_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(POSTMORTEM_ID_PREFIX)
                except Exception:
                    raise IncidentPostmortemValidationError(
                        'Incident postmortem id generator is invalid') from None
                if (
                    not isinstance(candidate, str)
                    or _POSTMORTEM_ID_RE.fullmatch(candidate) is None
                ):
                    raise IncidentPostmortemValidationError(
                        'Incident postmortem id generator is invalid')
            try:
                existing = self._db.execute(
                    f'SELECT 1 FROM {POSTMORTEMS_TABLE}'
                    ' WHERE tenant_id=? AND postmortem_id=?',
                    (tenant_id, candidate)).fetchone()
            except sqlite3.Error:
                raise IncidentPostmortemStorageError(
                    'Incident postmortem registry storage unavailable') from None
            if existing is None:
                return candidate
        raise IncidentPostmortemStorageError(
            'Could not allocate incident postmortem id')

    def _fetch_locked(self, tenant_id, postmortem_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {POSTMORTEMS_TABLE}'
                ' WHERE tenant_id=? AND postmortem_id=?',
                (tenant_id, postmortem_id)).fetchone()
        except sqlite3.Error:
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

    def _timeline_rows_locked(self, tenant_id, postmortem_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {TIMELINE_TABLE}'
                ' WHERE tenant_id=? AND postmortem_id=?'
                ' ORDER BY entry_index ASC',
                (tenant_id, postmortem_id)).fetchall()
        except sqlite3.Error:
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

    def _action_rows_locked(self, tenant_id, postmortem_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ACTIONS_TABLE}'
                ' WHERE tenant_id=? AND postmortem_id=?'
                ' ORDER BY action_index ASC',
                (tenant_id, postmortem_id)).fetchall()
        except sqlite3.Error:
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

    @staticmethod
    def _action_public(row, evaluated_date):
        try:
            due = Date.fromisoformat(row['due_label'])
        except (TypeError, ValueError):
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None
        done = bool(row['done'])
        days_until_due = (due - evaluated_date).days
        return {
            'action_index': int(row['action_index']),
            'action_label': row['action_label'],
            'owner_label': row['owner_label'],
            'due_label': row['due_label'],
            'done': done,
            'days_until_due': days_until_due,
            'is_overdue': (not done) and days_until_due < 0,
        }

    @classmethod
    def _public(cls, row, timeline_rows, action_rows, moment):
        evaluated_date = moment.date()
        timeline = [{
            'entry_index': int(entry['entry_index']),
            'entry_label': entry['entry_label'],
            'occurred_at': entry['occurred_at'],
        } for entry in timeline_rows]
        actions = [
            cls._action_public(action, evaluated_date)
            for action in action_rows
        ]
        status = row['status']
        return {
            'postmortem_id': row['postmortem_id'],
            'tenant_id': row['tenant_id'],
            'incident_label': row['incident_label'],
            'severity_label': row['severity_label'],
            'status': status,
            'is_draft': status == 'draft',
            'is_in_review': status == 'in_review',
            'is_published': status == 'published',
            'timeline_entries': timeline,
            'timeline_entry_count': len(timeline),
            'action_items': actions,
            'action_item_count': len(actions),
            'done_action_count': sum(1 for action in actions if action['done']),
            'overdue_action_count': sum(
                1 for action in actions if action['is_overdue']),
            'evaluated_at': _iso(moment),
            'evaluated_date': evaluated_date.isoformat(),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'in_review_at': row['in_review_at'],
            'published_at': row['published_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'caller_supplied_only': True,
            'real_incident_claimed': False,
            'real_customer_claimed': False,
            'pii_fields_stored': False,
            'external_calls': 0,
            'notice': POSTMORTEM_NOTICE,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'postmortem_id': row['postmortem_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, postmortem_id, action, actor,
                             at, detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,postmortem_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, postmortem_id, action, actor, at,
                 _canonical_json(detail)),
            )
        except (TypeError, ValueError, sqlite3.Error):
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

    def create_postmortem(self, tenant_id, *, incident_label, severity_label,
                          timeline_entries=None, action_items=None,
                          actor=None, at=None, postmortem_id=None, **extra):
        if extra:
            raise IncidentPostmortemValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        incident_display, incident_key = _clean_label(
            incident_label, 'incident_label')
        severity_display, severity_key = _clean_label(
            severity_label, 'severity_label')
        timeline = _clean_timeline_entries(timeline_entries)
        actions = _clean_action_items(action_items)
        actor = _clean_actor(actor)
        explicit_id = (
            None if postmortem_id is None
            else _clean_postmortem_id(postmortem_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {POSTMORTEMS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_postmortems_per_tenant:
                    self._rollback_quietly()
                    raise IncidentPostmortemLimitError(
                        'Incident postmortem limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {POSTMORTEMS_TABLE}'
                        ' WHERE tenant_id=? AND postmortem_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise IncidentPostmortemConflictError(
                            'Incident postmortem already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {POSTMORTEMS_TABLE}('
                    'tenant_id, postmortem_id, incident_label, incident_key, '
                    'severity_label, severity_key, status, created_at, '
                    'created_by, updated_at, updated_by, status_changed_at, '
                    'in_review_at, published_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant_id, allocated_id, incident_display, incident_key,
                        severity_display, severity_key, 'draft', at_iso, actor,
                        at_iso, actor, at_iso, None, None, 1,
                    ),
                )
                for index, (entry_label, occurred_at) in enumerate(
                        timeline, start=1):
                    self._db.execute(
                        f'INSERT INTO {TIMELINE_TABLE}('
                        'tenant_id, postmortem_id, entry_index, entry_label, '
                        'occurred_at, created_at) VALUES(?,?,?,?,?,?)',
                        (
                            tenant_id, allocated_id, index, entry_label,
                            occurred_at, at_iso,
                        ),
                    )
                for action in actions:
                    self._db.execute(
                        f'INSERT INTO {ACTIONS_TABLE}('
                        'tenant_id, postmortem_id, action_index, action_label, '
                        'owner_label, owner_key, due_label, done, created_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?)',
                        (
                            tenant_id, allocated_id, action['action_index'],
                            action['action_label'], action['owner_label'],
                            action['owner_key'], action['due_label'],
                            1 if action['done'] else 0, at_iso,
                        ),
                    )
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso, {
                        'incident_label': incident_display,
                        'severity_label': severity_display,
                        'status': 'draft',
                        'timeline_entry_count': len(timeline),
                        'action_item_count': len(actions),
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                if row is None:
                    raise IncidentPostmortemStorageError(
                        'Incident postmortem registry storage unavailable')
                timeline_rows = self._timeline_rows_locked(
                    tenant_id, allocated_id)
                action_rows = self._action_rows_locked(
                    tenant_id, allocated_id)
                self._db.commit()
            except IncidentPostmortemError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise IncidentPostmortemStorageError(
                    'Incident postmortem registry storage unavailable') from None
            return self._public(row, timeline_rows, action_rows, moment)

    def set_status(self, tenant_id, postmortem_id, status, *, actor=None,
                   at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        postmortem_id = _clean_postmortem_id(postmortem_id)
        target = _clean_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            at_iso = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, postmortem_id)
                if row is None:
                    self._rollback_quietly()
                    raise IncidentPostmortemNotFoundError(
                        'Incident postmortem not found')
                current = row['status']
                if current == target:
                    timeline_rows = self._timeline_rows_locked(
                        tenant_id, postmortem_id)
                    action_rows = self._action_rows_locked(
                        tenant_id, postmortem_id)
                    self._rollback_quietly()
                    return self._public(
                        row, timeline_rows, action_rows, moment)
                if target not in LEGAL_TRANSITIONS[current]:
                    self._rollback_quietly()
                    raise IncidentPostmortemStateError(
                        'Invalid incident postmortem status transition')
                revision = int(row['revision']) + 1
                in_review_at = (
                    at_iso if target == 'in_review' else row['in_review_at'])
                published_at = (
                    at_iso if target == 'published' else row['published_at'])
                self._db.execute(
                    f'UPDATE {POSTMORTEMS_TABLE} SET status=?, revision=?, '
                    'updated_at=?, updated_by=?, status_changed_at=?, '
                    'in_review_at=?, published_at=? '
                    'WHERE tenant_id=? AND postmortem_id=? AND status=?',
                    (
                        target, revision, at_iso, actor, at_iso, in_review_at,
                        published_at, tenant_id, postmortem_id, current,
                    ),
                )
                self._append_event_locked(
                    tenant_id, postmortem_id, 'status_changed', actor, at_iso, {
                        'from_status': current,
                        'to_status': target,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, postmortem_id)
                if updated is None:
                    raise IncidentPostmortemStorageError(
                        'Incident postmortem registry storage unavailable')
                timeline_rows = self._timeline_rows_locked(
                    tenant_id, postmortem_id)
                action_rows = self._action_rows_locked(
                    tenant_id, postmortem_id)
                self._db.commit()
            except IncidentPostmortemError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise IncidentPostmortemStorageError(
                    'Incident postmortem registry storage unavailable') from None
            return self._public(updated, timeline_rows, action_rows, moment)

    update_status = set_status

    def submit_for_review(self, tenant_id, postmortem_id, *, actor=None,
                          at=None):
        return self.set_status(
            tenant_id, postmortem_id, 'in_review', actor=actor, at=at)

    def return_to_draft(self, tenant_id, postmortem_id, *, actor=None,
                        at=None):
        return self.set_status(
            tenant_id, postmortem_id, 'draft', actor=actor, at=at)

    def publish_postmortem(self, tenant_id, postmortem_id, *, actor=None,
                           at=None):
        return self.set_status(
            tenant_id, postmortem_id, 'published', actor=actor, at=at)

    def get_postmortem(self, tenant_id, postmortem_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        postmortem_id = _clean_postmortem_id(postmortem_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, postmortem_id)
            if row is None:
                return None
            return self._public(
                row,
                self._timeline_rows_locked(tenant_id, postmortem_id),
                self._action_rows_locked(tenant_id, postmortem_id),
                moment,
            )

    get = get_postmortem

    def _query_parts(self, tenant_id, status, incident_label,
                     severity_label):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(_clean_status(status))
        if incident_label is not None:
            _display, incident_key = _clean_label(
                incident_label, 'incident_label')
            clauses.append('incident_key=?')
            params.append(incident_key)
        if severity_label is not None:
            _display, severity_key = _clean_label(
                severity_label, 'severity_label')
            clauses.append('severity_key=?')
            params.append(severity_key)
        return clauses, params

    def list_postmortems(self, tenant_id, *, status=None, incident_label=None,
                         severity_label=None, limit=DEFAULT_LIST_LIMIT,
                         offset=0, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses, params = self._query_parts(
            tenant_id, status, incident_label, severity_label)
        limit, offset = _clean_limit_offset(limit, offset)
        query = (
            f'SELECT * FROM {POSTMORTEMS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, postmortem_id ASC'
            + ' LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    query, params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise IncidentPostmortemStorageError(
                    'Incident postmortem registry storage unavailable') from None
            items = []
            for row in rows:
                items.append(self._public(
                    row,
                    self._timeline_rows_locked(
                        tenant_id, row['postmortem_id']),
                    self._action_rows_locked(
                        tenant_id, row['postmortem_id']),
                    moment,
                ))
            return {
                'items': items,
                'count': len(items),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    list = list_postmortems

    def _matching_rows_locked(self, tenant_id, clauses, params):
        query = (
            f'SELECT * FROM {POSTMORTEMS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at ASC, postmortem_id ASC'
        )
        try:
            return self._db.execute(query, params).fetchall()
        except sqlite3.Error:
            raise IncidentPostmortemStorageError(
                'Incident postmortem registry storage unavailable') from None

    def overdue_actions(self, tenant_id, *, status=None, incident_label=None,
                        severity_label=None, owner_label=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses, params = self._query_parts(
            tenant_id, status, incident_label, severity_label)
        owner_filter = (
            None if owner_label is None
            else _clean_label(owner_label, 'owner_label')[1]
        )
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            evaluated_date = moment.date()
            rows = self._matching_rows_locked(tenant_id, clauses, params)
            selected = []
            for row in rows:
                for action in self._action_rows_locked(
                        tenant_id, row['postmortem_id']):
                    if owner_filter is not None and action['owner_key'] != owner_filter:
                        continue
                    public_action = self._action_public(action, evaluated_date)
                    if not public_action['is_overdue']:
                        continue
                    selected.append({
                        'postmortem_id': row['postmortem_id'],
                        'incident_label': row['incident_label'],
                        'severity_label': row['severity_label'],
                        'status': row['status'],
                        **public_action,
                    })
            selected.sort(key=lambda item: (
                item['due_label'], item['postmortem_id'],
                item['action_index']))
            page = selected[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': evaluated_date.isoformat(),
            }

    list_overdue_actions = overdue_actions

    def action_rollup(self, tenant_id, *, status=None, incident_label=None,
                      severity_label=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses, params = self._query_parts(
            tenant_id, status, incident_label, severity_label)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            evaluated_date = moment.date()
            rows = self._matching_rows_locked(tenant_id, clauses, params)
            totals = {
                'action_count': 0, 'done_count': 0, 'undone_count': 0,
                'overdue_count': 0,
            }
            by_owner = {}
            by_postmortem = []
            for row in rows:
                action_rows = self._action_rows_locked(
                    tenant_id, row['postmortem_id'])
                counts = {
                    'action_count': 0, 'done_count': 0, 'undone_count': 0,
                    'overdue_count': 0,
                }
                for action in action_rows:
                    public_action = self._action_public(action, evaluated_date)
                    is_done = public_action['done']
                    is_overdue = public_action['is_overdue']
                    counts['action_count'] += 1
                    totals['action_count'] += 1
                    if is_done:
                        counts['done_count'] += 1
                        totals['done_count'] += 1
                    else:
                        counts['undone_count'] += 1
                        totals['undone_count'] += 1
                    if is_overdue:
                        counts['overdue_count'] += 1
                        totals['overdue_count'] += 1
                    owner_key = action['owner_key']
                    owner = by_owner.get(owner_key)
                    if owner is None:
                        owner = {
                            'group_key': owner_key,
                            'label': action['owner_label'],
                            'action_count': 0, 'done_count': 0,
                            'undone_count': 0, 'overdue_count': 0,
                        }
                        by_owner[owner_key] = owner
                    owner['action_count'] += 1
                    if is_done:
                        owner['done_count'] += 1
                    else:
                        owner['undone_count'] += 1
                    if is_overdue:
                        owner['overdue_count'] += 1
                by_postmortem.append({
                    'postmortem_id': row['postmortem_id'],
                    'incident_label': row['incident_label'],
                    'status': row['status'],
                    **counts,
                })
            owners = [by_owner[key] for key in sorted(by_owner)]
            by_postmortem.sort(key=lambda item: item['postmortem_id'])
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'evaluated_date': evaluated_date.isoformat(),
                'postmortem_count': len(rows),
                **totals,
                'by_owner': owners,
                'by_postmortem': by_postmortem,
            }

    overdue_action_rollup = action_rollup
    overdue_rollup = action_rollup

    def list_events(self, tenant_id, postmortem_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if postmortem_id is not None:
            clauses.append('postmortem_id=?')
            params.append(_clean_postmortem_id(postmortem_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        )
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise IncidentPostmortemStorageError(
                    'Incident postmortem registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


IncidentPostmortemRegistry = PilotIncidentPostmortemRegistry
PilotIncidentPostmortemStore = PilotIncidentPostmortemRegistry
IncidentPostmortemStore = PilotIncidentPostmortemRegistry

__all__ = [
    'POSTMORTEMS_TABLE', 'TIMELINE_TABLE', 'ACTIONS_TABLE', 'EVENTS_TABLE',
    'POSTMORTEM_ID_PREFIX', 'POSTMORTEM_ID_PATTERN', 'STATUSES',
    'LEGAL_TRANSITIONS', 'EVENT_ACTIONS', 'RECORD_SOURCE',
    'DEFAULT_MAX_POSTMORTEMS_PER_TENANT',
    'HARD_MAX_POSTMORTEMS_PER_TENANT', 'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS', 'MAX_TIMELINE_ENTRIES', 'MAX_ACTION_ITEMS',
    'MAX_ACTOR_CHARS', 'DEFAULT_LIST_LIMIT', 'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET', 'ID_ALLOCATION_ATTEMPTS', 'REDACTED',
    'POSTMORTEM_NOTICE',
    'IncidentPostmortemError', 'IncidentPostmortemValidationError',
    'IncidentPostmortemNotFoundError', 'IncidentPostmortemConflictError',
    'IncidentPostmortemStateError', 'IncidentPostmortemLimitError',
    'IncidentPostmortemStorageError', 'PilotIncidentPostmortemRegistry',
    'IncidentPostmortemRegistry', 'PilotIncidentPostmortemStore',
    'IncidentPostmortemStore',
]

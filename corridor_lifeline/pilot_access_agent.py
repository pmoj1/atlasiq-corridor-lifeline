"""Tenant-scoped pilot access agent backend (A500, stdlib only).

Audit of existing backend modules before this module (2026-12-23):
- ``pilot_permits.py`` (A373) is a generic tenant-scoped permit/label registry
  (permit type label, site/vehicle/driver subject label, issued/expiry dates,
  active/suspended/expired/revoked lifecycle, expiry-due listing and append-only
  audit events). It is NOT a RAV (Restricted Access Vehicle) legality engine:
  it has no vehicle-combination x route x operating-conditions rule matrix, no
  deterministic rules evaluation, no alternate-route readiness aggregation, no
  weekly operating-conditions diff/invalidated-clearance flags and no permit
  pack draft generator. This module does not edit or duplicate that registry.
- ``pilot_route_registry.py`` (A360) stores tenant route records with
  caller-supplied origin/destination site labels, distance/transit estimates,
  alternate-route label and active/suspended/retired lifecycle. It has no
  legality rules, per-route readiness snapshots, readiness aggregation by
  site/corridor or draft permit-pack generation. It is not modified here.
- ``pilot_vehicle_registry.py`` (A358) stores tenant vehicle metadata
  (registration label, capacity, compartments, home site, active/maintenance/
  retired lifecycle) and single-date availability excluding caller-supplied
  maintenance windows. It has no vehicle-combination labels, RAV legality
  matrix, operating-conditions rules or access decisions. It is not modified.

Important honesty boundaries:
- Every rule, route-readiness record, operating-conditions snapshot, clearance
  and permit-pack draft is **caller-supplied synthetic/modelled metadata only**.
  Legality decisions are deterministic model outputs computed by the local
  rules engine from caller-supplied rules; they are NEVER real legal advice, a
  real road/authority approval, a verified RAV permit or evidence that any
  licence is held. Missing rules or missing data always produce ``unknown``
  (never an all-clear).
- The rules engine alone decides modelled legality. No LLM, model provider,
  network call or external authority is consulted anywhere in this module;
  public results carry ``llm_used=False``, ``external_calls=0`` and
  ``modelled_result=True``.
- Permit packs are DRAFTS only. They contain a lodge-ready checklist and draft
  document placeholders generated from caller-supplied labels. Nothing is
  lodged, submitted, emailed or transmitted; a human must review, complete and
  lodge manually (``lodged=False``, ``lodgement_status='not_lodged'``,
  ``human_lodges=True``, ``network_used=False``).
- No real customer names, permits, authorities, licence numbers, fees, prices,
  currency, contact details or secrets are accepted/stored/claimed. Synthetic
  tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: id prefixes ``ravrule_``/``rdy_``/``cond_``/``clr_``/``pack_``/
  ``pdoc_``, ``RULE_EFFECTS=('allow','conditional','deny')``,
  ``LEGALITY_DECISIONS=('legal','conditional','illegal','unknown')``,
  ``ROUTE_ROLES=('primary','alternate')``,
  ``ROUTE_STATUSES=('ready','degraded','closed','unknown')``,
  ``EFFECTIVE_READINESS=('ready','conditional','degraded','unknown','blocked')``
  and bounded per-tenant caps.
- ``PilotAccessAgent(path, *, now=None, id_generator=None)`` (aliases
  ``AccessAgent``, ``AccessAgentStore``) persists tenant-scoped private SQLite
  tables ``pilot_access_agent_rules``, ``pilot_access_agent_route_readiness``,
  ``pilot_access_agent_operating_conditions``, ``pilot_access_agent_clearances``,
  ``pilot_access_agent_permit_packs``, ``pilot_access_agent_pack_documents`` and
  append-only ``pilot_access_agent_events`` via ``prepare_private_sqlite``
  (0600 file / 0700 parent; ``:memory:``; context manager; idempotent close;
  closed stores refuse work). Future wiring should pass the existing private
  ``pilot.sqlite3`` so existing backup/restore snapshots cover these tables.
- RAV legality: ``create_rule`` (aliases ``create_legality_rule``/``add_rule``)
  stores caller-supplied rules with optional wildcard (``None`` or ``'*'``)
  vehicle-combination/route selectors, required condition subset and effect
  ``allow``/``conditional``/``deny`` plus optional required document labels.
  ``evaluate_legality`` (alias ``evaluate_rav_legality``) evaluates matching
  own-tenant rules deterministically: any matching deny -> ``illegal``; else
  any matching conditional -> ``conditional``; else any matching allow ->
  ``legal``; else ``unknown``. ``legality_matrix`` (alias
  ``build_legality_matrix``) evaluates all caller-supplied vehicle combinations
  x routes x condition sets deterministically and returns entries, nested
  matrix cells and summary counts. Pure helpers
  ``evaluate_legality_rules``/``build_legality_matrix_from_rules`` are exposed
  for rule lists without storage.
- Alternate-route readiness: ``record_route_readiness`` (aliases
  ``record_alternate_route``/``set_route_readiness``) stores immutable
  caller-supplied snapshots per site/corridor/route/role (``primary`` or
  ``alternate``, status ``ready``/``degraded``/``closed``/``unknown``).
  ``assess_alternate_routes`` (alias ``alternate_route_readiness``) returns
  latest readiness per route grouped per site/corridor, optionally combined
  with modelled legality for a caller-supplied vehicle combination/conditions.
  No data -> ``unknown``, never a ready all-clear.
- Weekly operating-conditions diff: ``record_operating_conditions`` stores one
  snapshot per tenant/week/scope (optional site/corridor/route scope keys,
  caller-supplied scalar condition mapping). ``diff_operating_conditions`` and
  ``weekly_operating_conditions_diff`` compute deterministic added/removed/
  changed keys between snapshots and flag directly matching own-tenant
  clearances whose dependent condition keys changed. ``create_clearance``
  registers caller-supplied condition dependency labels; no real clearance is
  verified.
- Permit pack DRAFT: ``generate_permit_pack_draft`` (aliases
  ``generate_draft_permit_pack``/``build_permit_pack_draft``) computes legality,
  alternate-route readiness and optional weekly diff, emits a deterministic
  lodge-ready checklist plus a synthetic draft cover-sheet placeholder and
  draft document placeholders from caller-supplied labels/matched-rule labels
  only, and builds a DRAFT text. It stores the pack
  and placeholders, performs no lodgement/email/network/LLM action, and always
  reports draft/not-lodged/human-lodges flags. ``get_permit_pack_draft`` and
  ``list_permit_pack_drafts`` return stored own-tenant drafts.
- Tenant isolation + audit: every query/mutation filters ``tenant_id``; same
  ids/labels may exist in another tenant; all mutations append a structural
  event row (SQLite triggers protect immutable records and append-only
  events). ``list_audit`` (aliases ``list_events``/``list_history``) returns
  own-tenant events with strict pagination. Validation/conflict/not-found/
  limit/storage errors are fixed secret-free messages that never echo raw
  inputs or paths.
"""

from __future__ import annotations

from collections.abc import Mapping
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
from .tenant_audit import sanitize_audit_detail

RULES_TABLE = 'pilot_access_agent_rules'
ROUTE_READINESS_TABLE = 'pilot_access_agent_route_readiness'
CONDITIONS_TABLE = 'pilot_access_agent_operating_conditions'
CLEARANCES_TABLE = 'pilot_access_agent_clearances'
PACKS_TABLE = 'pilot_access_agent_permit_packs'
PACK_DOCUMENTS_TABLE = 'pilot_access_agent_pack_documents'
EVENTS_TABLE = 'pilot_access_agent_events'

RULE_ID_PREFIX = 'ravrule_'
READINESS_ID_PREFIX = 'rdy_'
SNAPSHOT_ID_PREFIX = 'cond_'
CLEARANCE_ID_PREFIX = 'clr_'
PACK_ID_PREFIX = 'pack_'
DOCUMENT_ID_PREFIX = 'pdoc_'
RULE_ID_PATTERN = r'^ravrule_[0-9a-f]{24}$'
READINESS_ID_PATTERN = r'^rdy_[0-9a-f]{24}$'
SNAPSHOT_ID_PATTERN = r'^cond_[0-9a-f]{24}$'
CLEARANCE_ID_PATTERN = r'^clr_[0-9a-f]{24}$'
PACK_ID_PATTERN = r'^pack_[0-9a-f]{24}$'
DOCUMENT_ID_PATTERN = r'^pdoc_[0-9a-f]{24}$'

_RULE_ID_RE = re.compile(RULE_ID_PATTERN)
_READINESS_ID_RE = re.compile(READINESS_ID_PATTERN)
_SNAPSHOT_ID_RE = re.compile(SNAPSHOT_ID_PATTERN)
_CLEARANCE_ID_RE = re.compile(CLEARANCE_ID_PATTERN)
_PACK_ID_RE = re.compile(PACK_ID_PATTERN)
_DOCUMENT_ID_RE = re.compile(DOCUMENT_ID_PATTERN)

RULE_EFFECTS = ('allow', 'conditional', 'deny')
LEGALITY_DECISIONS = ('legal', 'conditional', 'illegal', 'unknown')
ROUTE_ROLES = ('primary', 'alternate')
ROUTE_STATUSES = ('ready', 'degraded', 'closed', 'unknown')
EFFECTIVE_READINESS = (
    'ready', 'conditional', 'degraded', 'unknown', 'blocked')
EVENT_ACTIONS = (
    'rule_created',
    'route_readiness_recorded',
    'operating_conditions_recorded',
    'clearance_created',
    'permit_pack_draft_generated',
)
CHECKLIST_STATUSES = (
    'complete',
    'action_required',
    'blocked',
    'needs_human_review',
    'human_action_required',
)

MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 80
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_CONDITION_KEY_CHARS = 96
MAX_CONDITION_VALUE_CHARS = 240
MAX_CONDITIONS = 64
MAX_REQUIRED_DOCUMENTS = 50
MAX_DEPENDENCY_KEYS = 64
MAX_MATRIX_COMBINATIONS = 100
MAX_MATRIX_ROUTES = 100
MAX_MATRIX_CONDITION_SETS = 50
MAX_CALLER_ROUTES = 500

DEFAULT_MAX_RULES_PER_TENANT = 2000
HARD_MAX_RULES_PER_TENANT = 5000
DEFAULT_MAX_ROUTE_READINESS_PER_TENANT = 5000
HARD_MAX_ROUTE_READINESS_PER_TENANT = 20000
DEFAULT_MAX_CONDITION_SNAPSHOTS_PER_TENANT = 5000
HARD_MAX_CONDITION_SNAPSHOTS_PER_TENANT = 20000
DEFAULT_MAX_CLEARANCES_PER_TENANT = 2000
HARD_MAX_CLEARANCES_PER_TENANT = 5000
DEFAULT_MAX_PACKS_PER_TENANT = 1000
HARD_MAX_PACKS_PER_TENANT = 5000
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

DRAFT_NOTICE = (
    'DRAFT ONLY - modelled synthetic permit pack generated from '
    'caller-supplied labels and rules; NOT lodged; human must review, '
    'complete and lodge manually; no network or external action; not '
    'legal advice and no real permit/authority/clearance is verified.'
)
MODELLED_ONLY_NOTICE = (
    'Modelled from caller-supplied rules and synthetic data only; no real '
    'authority, permit, licence or legal clearance is verified.'
)
LABEL_ONLY_NOTICE = (
    'Records are synthetic label-only operational metadata and are not '
    'evidence that any real permit, clearance, road access or authority '
    'approval is held or verified.'
)

_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RULES_TABLE} (
    tenant_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_label TEXT NOT NULL,
    vehicle_combination_label TEXT NOT NULL,
    vehicle_combination_key TEXT NOT NULL,
    route_label TEXT NOT NULL,
    route_key TEXT NOT NULL,
    conditions TEXT NOT NULL,
    effect TEXT NOT NULL CHECK(effect IN ('allow','conditional','deny')),
    required_documents TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, rule_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_rules_tenant
    ON {RULES_TABLE}(tenant_id, rule_id);

CREATE TABLE IF NOT EXISTS {ROUTE_READINESS_TABLE} (
    tenant_id TEXT NOT NULL,
    readiness_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    corridor_label TEXT NOT NULL,
    corridor_key TEXT NOT NULL,
    route_label TEXT NOT NULL,
    route_key TEXT NOT NULL,
    route_role TEXT NOT NULL CHECK(route_role IN ('primary','alternate')),
    status TEXT NOT NULL CHECK(status IN ('ready','degraded','closed','unknown')),
    conditions TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, readiness_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_readiness_tenant
    ON {ROUTE_READINESS_TABLE}(tenant_id, site_key, corridor_key, created_at);

CREATE TABLE IF NOT EXISTS {CONDITIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    week_start TEXT NOT NULL,
    site_label TEXT,
    site_key TEXT,
    corridor_label TEXT,
    corridor_key TEXT,
    route_label TEXT,
    route_key TEXT,
    conditions TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_conditions_tenant
    ON {CONDITIONS_TABLE}(tenant_id, week_start, snapshot_id);

CREATE TABLE IF NOT EXISTS {CLEARANCES_TABLE} (
    tenant_id TEXT NOT NULL,
    clearance_id TEXT NOT NULL,
    clearance_label TEXT NOT NULL,
    condition_keys TEXT,
    site_label TEXT,
    site_key TEXT,
    corridor_label TEXT,
    corridor_key TEXT,
    route_label TEXT,
    route_key TEXT,
    vehicle_combination_label TEXT,
    vehicle_combination_key TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, clearance_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_clearances_tenant
    ON {CLEARANCES_TABLE}(tenant_id, clearance_id);

CREATE TABLE IF NOT EXISTS {PACKS_TABLE} (
    tenant_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    corridor_label TEXT,
    route_label TEXT NOT NULL,
    vehicle_combination_label TEXT NOT NULL,
    conditions TEXT NOT NULL,
    week_start TEXT,
    legality_json TEXT NOT NULL,
    alternate_json TEXT NOT NULL,
    diff_json TEXT,
    checklist_json TEXT NOT NULL,
    pack_text TEXT NOT NULL,
    ready_for_human_lodgement INTEGER NOT NULL
        CHECK(ready_for_human_lodgement IN (0,1)),
    generated_by TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, pack_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_packs_tenant
    ON {PACKS_TABLE}(tenant_id, generated_at, pack_id);

CREATE TABLE IF NOT EXISTS {PACK_DOCUMENTS_TABLE} (
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    document_label TEXT NOT NULL,
    document_status TEXT NOT NULL
        CHECK(document_status IN ('draft_placeholder')),
    source TEXT NOT NULL CHECK(source IN (
        'generated_draft_cover_sheet',
        'caller_supplied_required_documents','caller_supplied_rule')),
    requires_human_completion INTEGER NOT NULL
        CHECK(requires_human_completion IN (1)),
    lodged INTEGER NOT NULL CHECK(lodged IN (0)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, document_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_pack_documents_tenant
    ON {PACK_DOCUMENTS_TABLE}(tenant_id, pack_id, document_id);

CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'rule_created','route_readiness_recorded',
        'operating_conditions_recorded','clearance_created',
        'permit_pack_draft_generated')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_access_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_rules_no_update
    BEFORE UPDATE ON {RULES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access rules are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_rules_no_delete
    BEFORE DELETE ON {RULES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access rules are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_readiness_no_update
    BEFORE UPDATE ON {ROUTE_READINESS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access readiness snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_readiness_no_delete
    BEFORE DELETE ON {ROUTE_READINESS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access readiness snapshots are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_conditions_no_update
    BEFORE UPDATE ON {CONDITIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access condition snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_conditions_no_delete
    BEFORE DELETE ON {CONDITIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access condition snapshots are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_clearances_no_update
    BEFORE UPDATE ON {CLEARANCES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access clearances are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_clearances_no_delete
    BEFORE DELETE ON {CLEARANCES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access clearances are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_packs_no_update
    BEFORE UPDATE ON {PACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access draft packs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_packs_no_delete
    BEFORE DELETE ON {PACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access draft packs are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_pack_docs_no_update
    BEFORE UPDATE ON {PACK_DOCUMENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access draft documents are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_pack_docs_no_delete
    BEFORE DELETE ON {PACK_DOCUMENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access draft documents are retained'); END;

CREATE TRIGGER IF NOT EXISTS trg_pilot_access_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_access_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot access events are append-only'); END;
"""


class AccessAgentError(ValueError):
    """Base fixed secret-free access agent error."""

    status = 400
    code = 'access_agent_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class AccessAgentValidationError(AccessAgentError):
    status = 400
    code = 'access_agent_validation_error'


class AccessAgentSecretError(AccessAgentValidationError):
    status = 400
    code = 'access_agent_secret_rejected'


class AccessAgentNotFoundError(AccessAgentError):
    status = 404
    code = 'access_agent_not_found'


class AccessAgentConflictError(AccessAgentError):
    status = 409
    code = 'access_agent_conflict'


class AccessAgentStateError(AccessAgentError):
    status = 409
    code = 'access_agent_state_error'


class AccessAgentLimitError(AccessAgentError):
    status = 409
    code = 'access_agent_limit_reached'


class AccessAgentStorageError(AccessAgentError):
    status = 503
    code = 'access_agent_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or not _valid_utf8(tenant_id)
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise AccessAgentValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise AccessAgentSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_id(value, pattern, regex, label, *, prefix=None, allow_none=True):
    if value is None and allow_none:
        return None
    if (not isinstance(value, str) or not value
            or len(value) > MAX_ID_LENGTH
            or value != value.strip()
            or not _valid_utf8(value)
            or _has_control(value)
            or regex.fullmatch(value) is None
            or (prefix is not None and not value.startswith(prefix))):
        raise AccessAgentValidationError(f'{label} is invalid')
    return value


def _clean_required_id(value, pattern, regex, label):
    cleaned = _clean_id(
        value, pattern, regex, label, allow_none=False)
    return cleaned


def _clean_label(value, label, *, allow_none=False, allow_wildcard=False):
    if value is None:
        if allow_none:
            return None, None
        if allow_wildcard:
            return '*', '*'
        raise AccessAgentValidationError(f'{label} is required')
    if not isinstance(value, str) or not _valid_utf8(value):
        raise AccessAgentValidationError(f'{label} is invalid')
    if allow_wildcard and value.strip() == '*':
        return '*', '*'
    if _has_control(value):
        raise AccessAgentValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise AccessAgentValidationError(f'{label} is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise AccessAgentValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise AccessAgentSecretError(
            f'{label} must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise AccessAgentValidationError(f'{label} is invalid')
    return cleaned, key


def _clean_optional_label(value, label):
    if value is None:
        return None, None
    return _clean_label(value, label, allow_none=True)


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise AccessAgentValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise AccessAgentValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_condition_key(key, label='Condition key'):
    if (not isinstance(key, str) or not _valid_utf8(key)
            or _has_control(key)):
        raise AccessAgentValidationError(f'{label} is invalid')
    cleaned = key.strip()
    if not cleaned or len(cleaned) > MAX_CONDITION_KEY_CHARS:
        raise AccessAgentValidationError(f'{label} is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise AccessAgentSecretError(
            f'{label} must not contain secret-like values')
    return cleaned


def _clean_condition_value(value, key):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value.bit_length() > 1024:
            raise AccessAgentValidationError(
                f'Condition value for {key} is invalid')
        return value
    if isinstance(value, float):
        try:
            if not math.isfinite(value):
                raise ValueError
        except (ValueError, OverflowError, TypeError):
            raise AccessAgentValidationError(
                f'Condition value for {key} is invalid') from None
        return value
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise AccessAgentValidationError(
                f'Condition value for {key} is invalid')
        cleaned = value.strip()
        if len(cleaned) > MAX_CONDITION_VALUE_CHARS:
            raise AccessAgentValidationError(
                f'Condition value for {key} is invalid')
        if _SECRET_TEXT.search(cleaned):
            raise AccessAgentSecretError(
                'Condition value must not contain secret-like values')
        return cleaned
    raise AccessAgentValidationError(
        f'Condition value for {key} is invalid')


def _clean_conditions(conditions, label='conditions', *, allow_none=True):
    if conditions is None:
        if allow_none:
            return {}
        raise AccessAgentValidationError(f'{label} is required')
    if not isinstance(conditions, Mapping):
        raise AccessAgentValidationError(f'{label} must be a mapping')
    cleaned = {}
    seen = {}
    try:
        items = list(conditions.items())
    except Exception:
        raise AccessAgentValidationError(f'{label} is invalid') from None
    if len(items) > MAX_CONDITIONS:
        raise AccessAgentValidationError(
            f'{label} must have at most {MAX_CONDITIONS} keys')
    for raw_key, raw_value in items:
        key = _clean_condition_key(raw_key)
        folded = key.casefold()
        if folded in seen:
            raise AccessAgentValidationError(
                f'{label} contains duplicate condition keys')
        seen[folded] = key
        cleaned[key] = _clean_condition_value(raw_value, key)
    return cleaned


def _condition_value_equal(left, right):
    try:
        return (json.dumps(left, sort_keys=True, separators=(',', ':'),
                           ensure_ascii=False, allow_nan=False)
                == json.dumps(right, sort_keys=True, separators=(',', ':'),
                              ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError):
        return False


def _conditions_to_json(conditions):
    try:
        return json.dumps(
            conditions, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        raise AccessAgentValidationError('Conditions are invalid') from None


def _conditions_from_json(raw):
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        raise AccessAgentStorageError(
            'Access agent storage unavailable') from None
    if not isinstance(parsed, dict):
        raise AccessAgentStorageError('Access agent storage unavailable')
    try:
        return _clean_conditions(parsed)
    except AccessAgentError:
        raise AccessAgentStorageError(
            'Access agent storage unavailable') from None


def _clean_required_documents(documents):
    if documents is None:
        return ()
    if isinstance(documents, (str, bytes)) or not isinstance(
            documents, (list, tuple)):
        raise AccessAgentValidationError(
            'required_documents must be a list or tuple of labels')
    if len(documents) > MAX_REQUIRED_DOCUMENTS:
        raise AccessAgentValidationError(
            'required_documents has too many entries')
    cleaned = []
    seen = set()
    for item in documents:
        display, key = _clean_label(item, 'Document label')
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(display)
    return tuple(cleaned)


def _clean_dependency_keys(keys):
    if keys is None:
        return None
    if isinstance(keys, (str, bytes)) or not isinstance(keys, (list, tuple)):
        raise AccessAgentValidationError(
            'condition_keys must be a list or tuple of keys')
    if len(keys) > MAX_DEPENDENCY_KEYS:
        raise AccessAgentValidationError('condition_keys has too many entries')
    cleaned = set()
    for item in keys:
        cleaned.add(_clean_condition_key(item))
    if not cleaned:
        return None
    return tuple(sorted(cleaned))


def _clean_effect(effect):
    if effect not in RULE_EFFECTS:
        raise AccessAgentValidationError(
            'effect must be one of: ' + ', '.join(RULE_EFFECTS))
    return effect


def _clean_route_role(role):
    if role not in ROUTE_ROLES:
        raise AccessAgentValidationError(
            'route_role must be one of: ' + ', '.join(ROUTE_ROLES))
    return role


def _clean_route_status(status):
    if status not in ROUTE_STATUSES:
        raise AccessAgentValidationError(
            'status must be one of: ' + ', '.join(ROUTE_STATUSES))
    return status


def _clean_week_start(value, label='week_start'):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise AccessAgentValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise AccessAgentValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise AccessAgentValidationError(message) from None
    return parsed.isoformat()


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise AccessAgentValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise AccessAgentValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AccessAgentValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AccessAgentValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AccessAgentValidationError(label) from None
    else:
        raise AccessAgentValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AccessAgentValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _public_rule(row):
    conditions = _conditions_from_json(row['conditions'])
    try:
        docs = json.loads(row['required_documents'])
    except (TypeError, ValueError):
        raise AccessAgentStorageError(
            'Access agent storage unavailable') from None
    if not isinstance(docs, list) or any(
            not isinstance(item, str) for item in docs):
        raise AccessAgentStorageError('Access agent storage unavailable')
    return {
        'tenant_id': row['tenant_id'],
        'rule_id': row['rule_id'],
        'rule_label': row['rule_label'],
        'vehicle_combination': row['vehicle_combination_label'],
        'vehicle_combination_key': row['vehicle_combination_key'],
        'route_label': row['route_label'],
        'route_key': row['route_key'],
        'conditions': conditions,
        'effect': row['effect'],
        'required_documents': list(docs),
        'condition_count': len(conditions),
        'required_document_count': len(docs),
        'vehicle_combination_wildcard': row['vehicle_combination_key'] == '*',
        'route_wildcard': row['route_key'] == '*',
        'created_by': row['created_by'],
        'created_at': row['created_at'],
        'caller_supplied_rule': True,
        'modelled': True,
        'synthetic_only': True,
        'record_source': 'caller_supplied_synthetic',
        'real_legal_rule_claimed': False,
        'llm_used': False,
        'external_calls': 0,
    }


def _rule_records_for_eval(rules):
    if isinstance(rules, (str, bytes)) or not isinstance(rules, (list, tuple)):
        raise AccessAgentValidationError(
            'rules must be a list or tuple of rule mappings')
    cleaned = []
    for item in rules:
        if not isinstance(item, Mapping):
            raise AccessAgentValidationError('Each rule must be a mapping')
        try:
            raw_vehicle = item.get('vehicle_combination', '*')
            raw_route = item.get('route_label', '*')
            raw_conditions = item.get('conditions', {})
            raw_effect = item.get('effect')
            raw_rule_id = item.get('rule_id', '')
            raw_rule_label = item.get('rule_label', '')
        except Exception:
            raise AccessAgentValidationError('Rule mapping is invalid') from None
        if raw_rule_id is None:
            raw_rule_id = ''
        if not isinstance(raw_rule_id, str):
            raw_rule_id = str(raw_rule_id)
        if raw_rule_label is None:
            raw_rule_label = ''
        if not isinstance(raw_rule_label, str):
            raw_rule_label = str(raw_rule_label)
        if len(raw_rule_id) > MAX_ID_LENGTH:
            raise AccessAgentValidationError('Rule id is invalid')
        if any(ord(c) < 32 or ord(c) == 127 for c in raw_rule_id):
            raise AccessAgentValidationError('Rule id is invalid')
        if len(raw_rule_label) > MAX_LABEL_CHARS:
            raw_rule_label = raw_rule_label[:MAX_LABEL_CHARS]
        if any(ord(c) < 32 or ord(c) == 127 for c in raw_rule_label):
            raise AccessAgentValidationError('Rule label is invalid')
        vehicle_display, vehicle_key = _clean_label(
            raw_vehicle, 'vehicle_combination', allow_wildcard=True)
        route_display, route_key = _clean_label(
            raw_route, 'route_label', allow_wildcard=True)
        conditions = _clean_conditions(raw_conditions)
        effect = _clean_effect(raw_effect)
        cleaned.append({
            'rule_id': raw_rule_id,
            'rule_label': raw_rule_label,
            'vehicle_combination': vehicle_display,
            'vehicle_combination_key': vehicle_key,
            'route_label': route_display,
            'route_key': route_key,
            'conditions': conditions,
            'effect': effect,
        })
    return cleaned


def _match_rule(rule, vehicle_key, route_key, conditions):
    if rule['vehicle_combination_key'] != '*':
        if rule['vehicle_combination_key'] != vehicle_key:
            return False
    if rule['route_key'] != '*':
        if rule['route_key'] != route_key:
            return False
    for key, expected in rule['conditions'].items():
        if key not in conditions:
            return False
        if not _condition_value_equal(conditions[key], expected):
            return False
    return True


def _evaluate_clean_rules(rules_clean, vehicle_combination, route_label,
                          conditions):
    vehicle_display, vehicle_key = _clean_label(
        vehicle_combination, 'vehicle_combination')
    route_display, route_key = _clean_label(route_label, 'route_label')
    conditions = _clean_conditions(conditions)
    matched = []
    for rule in rules_clean:
        if _match_rule(rule, vehicle_key, route_key, conditions):
            matched.append(rule)
    matched.sort(key=lambda item: (item['rule_id'], item['effect']))
    effects = {rule['effect'] for rule in matched}
    if 'deny' in effects:
        decision = 'illegal'
    elif 'conditional' in effects:
        decision = 'conditional'
    elif 'allow' in effects:
        decision = 'legal'
    else:
        decision = 'unknown'
    matched_public = [
        {
            'rule_id': rule['rule_id'],
            'rule_label': rule['rule_label'],
            'effect': rule['effect'],
            'vehicle_combination': rule['vehicle_combination'],
            'route_label': rule['route_label'],
            'conditions': rule['conditions'],
        }
        for rule in matched
    ]
    return {
        'vehicle_combination': vehicle_display,
        'route_label': route_display,
        'conditions': conditions,
        'decision': decision,
        'legal': decision == 'legal',
        'is_legal': decision == 'legal',
        'is_conditional': decision == 'conditional',
        'is_illegal': decision == 'illegal',
        'is_unknown': decision == 'unknown',
        'matched_rule_ids': [rule['rule_id'] for rule in matched],
        'matched_rule_labels': [rule['rule_label'] for rule in matched],
        'matched_rules': matched_public,
        'reasons': matched_public,
        'matched_rule_count': len(matched),
        'evaluated_rule_count': len(rules_clean),
        'decision_rule': (
            'any_deny_match' if decision == 'illegal'
            else 'any_conditional_match' if decision == 'conditional'
            else 'any_allow_match' if decision == 'legal'
            else 'no_matching_rule'),
        'engine': 'caller_supplied_rules_engine',
        'decision_source': 'caller_supplied_rules_only',
        'llm_used': False,
        'llm_decided': False,
        'modelled_result': True,
        'synthetic_only': True,
        'real_legal_advice': False,
        'real_authority_verified': False,
        'external_calls': 0,
    }


def evaluate_legality_rules(rules, *, vehicle_combination, route_label,
                            conditions=None):
    """Pure deterministic rules-engine evaluation of caller-supplied rules.

    Precedence when multiple rules match: any deny -> illegal; else any
    conditional -> conditional; else any allow -> legal; else unknown. No LLM
    and no network are used. Inputs are synthetic caller-supplied labels only.
    """
    rules_clean = _rule_records_for_eval(rules)
    return _evaluate_clean_rules(
        rules_clean, vehicle_combination, route_label, conditions)


def _normalize_matrix_conditions(conditions):
    if conditions is None:
        return [{}]
    if isinstance(conditions, Mapping):
        return [_clean_conditions(conditions)]
    if isinstance(conditions, (list, tuple)):
        if len(conditions) > MAX_MATRIX_CONDITION_SETS:
            raise AccessAgentValidationError(
                'Too many condition sets for legality matrix')
        normalized = []
        for item in conditions:
            if not isinstance(item, Mapping):
                raise AccessAgentValidationError(
                    'Each condition set must be a mapping')
            normalized.append(_clean_conditions(item))
        return normalized
    raise AccessAgentValidationError(
        'conditions must be a mapping or list of mappings')


def _normalize_matrix_labels(values, label, maximum):
    if isinstance(values, (str, bytes)) or not isinstance(
            values, (list, tuple)):
        raise AccessAgentValidationError(f'{label} must be a list or tuple')
    if not values or len(values) > maximum:
        raise AccessAgentValidationError(
            f'{label} must contain 1 to {maximum} entries')
    result = []
    seen = set()
    for item in values:
        display, key = _clean_label(item, label)
        if key in seen:
            continue
        seen.add(key)
        result.append((display, key))
    return result


def build_legality_matrix_from_rules(rules, *, vehicle_combinations, routes,
                                     conditions=None):
    """Build deterministic vehicle-combination x route x conditions matrix."""
    rules_clean = _rule_records_for_eval(rules)
    combos = _normalize_matrix_labels(
        vehicle_combinations, 'vehicle_combinations',
        MAX_MATRIX_COMBINATIONS)
    route_items = _normalize_matrix_labels(
        routes, 'routes', MAX_MATRIX_ROUTES)
    condition_sets = _normalize_matrix_conditions(conditions)
    entries = []
    matrix = {}
    summary = {decision: 0 for decision in LEGALITY_DECISIONS}
    for combo_display, combo_key in combos:
        combo_cells = {}
        for route_display, route_key in route_items:
            route_cells = []
            for index, condition_map in enumerate(condition_sets):
                result = _evaluate_clean_rules(
                    rules_clean, combo_display, route_display, condition_map)
                summary[result['decision']] += 1
                entry = {
                    'vehicle_combination': combo_display,
                    'route_label': route_display,
                    'condition_index': index,
                    'conditions': condition_map,
                    'decision': result['decision'],
                    'legal': result['legal'],
                    'is_legal': result['is_legal'],
                    'is_conditional': result['is_conditional'],
                    'is_illegal': result['is_illegal'],
                    'is_unknown': result['is_unknown'],
                    'matched_rule_ids': result['matched_rule_ids'],
                    'matched_rules': result['matched_rules'],
                    'reasons': result['reasons'],
                    'decision_rule': result['decision_rule'],
                    'evaluated_rule_count': result['evaluated_rule_count'],
                    'engine': result['engine'],
                    'decision_source': result['decision_source'],
                    'llm_used': False,
                    'llm_decided': False,
                    'modelled_result': True,
                    'synthetic_only': True,
                    'real_legal_advice': False,
                    'real_authority_verified': False,
                    'external_calls': 0,
                }
                entries.append(entry)
                route_cells.append(entry)
            combo_cells[route_display] = route_cells
        matrix[combo_display] = combo_cells
    return {
        'vehicle_combinations': [item[0] for item in combos],
        'routes': [item[0] for item in route_items],
        'condition_sets': condition_sets,
        'condition_set_count': len(condition_sets),
        'entries': entries,
        'matrix': matrix,
        'summary': {
            'total': len(entries),
            'legal': summary['legal'],
            'conditional': summary['conditional'],
            'illegal': summary['illegal'],
            'unknown': summary['unknown'],
        },
        'rule_count': len(rules_clean),
        'engine': 'caller_supplied_rules_engine',
        'decision_source': 'caller_supplied_rules_only',
        'llm_used': False,
        'llm_decided': False,
        'modelled_result': True,
        'synthetic_only': True,
        'real_legal_advice': False,
        'real_authority_verified': False,
        'external_calls': 0,
    }


def diff_condition_snapshots(previous, current, *, clearances=None,
                             vehicle_combination=None):
    # vehicle_combination is accepted for caller parity; scope filtering is
    # applied by the storage-backed agent methods.
    """Pure diff between two caller-supplied condition mappings.

    Optional clearances are mappings with ``clearance_id``/``clearance_label``,
    optional ``condition_keys`` (None/empty means all conditions) and optional
    scope labels matched against ``scope`` provided via clearance entries.
    """
    prev = _clean_conditions(previous)
    cur = _clean_conditions(current)
    added_keys = sorted(key for key in cur if key not in prev)
    removed_keys = sorted(key for key in prev if key not in cur)
    changed_keys = sorted(
        key for key in cur if key in prev
        and not _condition_value_equal(prev[key], cur[key]))
    changed = {
        key: {'previous': prev[key], 'current': cur[key]}
        for key in changed_keys
    }
    added = {key: cur[key] for key in added_keys}
    removed = {key: prev[key] for key in removed_keys}
    all_changed = sorted(set(added_keys) | set(removed_keys)
                         | set(changed_keys))
    all_changed_set = set(all_changed)
    invalidated = []
    if clearances is not None:
        if isinstance(clearances, (str, bytes)) or not isinstance(
                clearances, (list, tuple)):
            raise AccessAgentValidationError(
                'clearances must be a list or tuple of mappings')
        for item in clearances:
            if not isinstance(item, Mapping):
                raise AccessAgentValidationError(
                    'Each clearance must be a mapping')
            dependency = item.get('condition_keys')
            if dependency is not None:
                dependency = _clean_dependency_keys(dependency)
            if dependency is None:
                relevant = all_changed
            else:
                relevant = [key for key in dependency if key in all_changed_set]
            if relevant:
                invalidated.append({
                    'clearance_id': item.get('clearance_id'),
                    'clearance_label': item.get('clearance_label'),
                    'invalidated': True,
                    'reason': 'operating_conditions_changed',
                    'changed_keys': sorted(relevant),
                    'condition_keys': (
                        None if dependency is None else list(dependency)),
                    'depends_on_all_conditions': dependency is None,
                })
    return {
        'added': added,
        'removed': removed,
        'changed': changed,
        'added_keys': added_keys,
        'removed_keys': removed_keys,
        'changed_keys': changed_keys,
        'all_changed_keys': all_changed,
        'unchanged_count': sum(
            1 for key in cur if key in prev
            and _condition_value_equal(prev[key], cur[key])),
        'change_count': len(all_changed),
        'has_changes': bool(all_changed),
        'material_change': bool(all_changed),
        'invalidated_clearances': sorted(
            invalidated, key=lambda item: (
                str(item.get('clearance_id') or ''),
                str(item.get('clearance_label') or ''))),
        'modelled_diff': True,
        'synthetic_only': True,
        'external_calls': 0,
    }


class PilotAccessAgent:
    """Private SQLite-backed tenant-scoped modelled RAV access agent."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_rules_per_tenant=DEFAULT_MAX_RULES_PER_TENANT,
                 max_route_readiness_per_tenant=(
                     DEFAULT_MAX_ROUTE_READINESS_PER_TENANT),
                 max_condition_snapshots_per_tenant=(
                     DEFAULT_MAX_CONDITION_SNAPSHOTS_PER_TENANT),
                 max_clearances_per_tenant=(
                     DEFAULT_MAX_CLEARANCES_PER_TENANT),
                 max_packs_per_tenant=DEFAULT_MAX_PACKS_PER_TENANT):
        if (type(max_rules_per_tenant) is not int
                or not 1 <= max_rules_per_tenant
                <= HARD_MAX_RULES_PER_TENANT):
            raise AccessAgentValidationError(
                'max_rules_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RULES_PER_TENANT}')
        if (type(max_route_readiness_per_tenant) is not int
                or not 1 <= max_route_readiness_per_tenant
                <= HARD_MAX_ROUTE_READINESS_PER_TENANT):
            raise AccessAgentValidationError(
                'max_route_readiness_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ROUTE_READINESS_PER_TENANT}')
        if (type(max_condition_snapshots_per_tenant) is not int
                or not 1 <= max_condition_snapshots_per_tenant
                <= HARD_MAX_CONDITION_SNAPSHOTS_PER_TENANT):
            raise AccessAgentValidationError(
                'max_condition_snapshots_per_tenant must be an integer from '
                f'1 to {HARD_MAX_CONDITION_SNAPSHOTS_PER_TENANT}')
        if (type(max_clearances_per_tenant) is not int
                or not 1 <= max_clearances_per_tenant
                <= HARD_MAX_CLEARANCES_PER_TENANT):
            raise AccessAgentValidationError(
                'max_clearances_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CLEARANCES_PER_TENANT}')
        if (type(max_packs_per_tenant) is not int
                or not 1 <= max_packs_per_tenant
                <= HARD_MAX_PACKS_PER_TENANT):
            raise AccessAgentValidationError(
                'max_packs_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PACKS_PER_TENANT}')
        if now is not None and not callable(now):
            raise AccessAgentValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise AccessAgentValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_rules_per_tenant = max_rules_per_tenant
        self.max_route_readiness_per_tenant = max_route_readiness_per_tenant
        self.max_condition_snapshots_per_tenant = (
            max_condition_snapshots_per_tenant)
        self.max_clearances_per_tenant = max_clearances_per_tenant
        self.max_packs_per_tenant = max_packs_per_tenant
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
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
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
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None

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
            raise AccessAgentStorageError(
                'Access agent storage is closed')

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
            raise AccessAgentValidationError(
                'Access agent clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Access agent clock is invalid')
        except AccessAgentValidationError:
            raise AccessAgentValidationError(
                'Access agent clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_id_locked(self, tenant_id, prefix, regex, table, column,
                       label):
        for _attempt in range(_ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = prefix + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(prefix)
                except Exception:
                    raise AccessAgentValidationError(
                        f'{label} id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or regex.fullmatch(candidate) is None):
                    raise AccessAgentValidationError(
                        f'{label} id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {table} WHERE tenant_id=? AND {column}=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise AccessAgentStorageError(f'Could not allocate {label} id')

    def _append_event_locked(self, tenant_id, entity_type, entity_id, action,
                             actor, at, detail):
        try:
            detail = sanitize_audit_detail(detail)
            payload = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, entity_type, entity_id, action, actor, at, '
                'detail) VALUES(?,?,?,?,?,?,?)',
                (tenant_id, entity_type, entity_id, action, actor, at,
                 payload))
        except (TypeError, ValueError, sqlite3.Error):
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None

    def _count_for_tenant_locked(self, table, tenant_id):
        return int(self._db.execute(
            f'SELECT COUNT(*) AS n FROM {table} WHERE tenant_id=?',
            (tenant_id,)).fetchone()['n'])

    # ------------------------------------------------------------------
    # RAV legality rules and matrix
    # ------------------------------------------------------------------
    def create_rule(self, tenant_id, *, rule_label, vehicle_combination,
                    route_label, effect, conditions=None,
                    required_documents=(), actor=None, at=None,
                    rule_id=None):
        """Create one immutable caller-supplied modelled RAV rule."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        rule_label = _clean_label(rule_label, 'rule_label')[0]
        vehicle_display, vehicle_key = _clean_label(
            vehicle_combination, 'vehicle_combination', allow_wildcard=True)
        route_display, route_key = _clean_label(
            route_label, 'route_label', allow_wildcard=True)
        effect = _clean_effect(effect)
        conditions = _clean_conditions(conditions)
        conditions_json = _conditions_to_json(conditions)
        required_documents = _clean_required_documents(required_documents)
        documents_json = json.dumps(list(required_documents),
                                    ensure_ascii=False)
        if rule_id is not None:
            rule_id = _clean_id(
                rule_id, RULE_ID_PATTERN, _RULE_ID_RE, 'rule_id',
                prefix=RULE_ID_PREFIX, allow_none=False)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if (self._count_for_tenant_locked(RULES_TABLE, tenant_id)
                        >= self.max_rules_per_tenant):
                    raise AccessAgentLimitError(
                        'Rule limit reached for this tenant')
                if rule_id is None:
                    rule_id = self._new_id_locked(
                        tenant_id, RULE_ID_PREFIX, _RULE_ID_RE, RULES_TABLE,
                        'rule_id', 'Rule')
                else:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {RULES_TABLE}'
                        ' WHERE tenant_id=? AND rule_id=?',
                        (tenant_id, rule_id)).fetchone()
                    if existing is not None:
                        raise AccessAgentConflictError(
                            'Rule already exists')
                self._db.execute(
                    f'INSERT INTO {RULES_TABLE}'
                    '(tenant_id, rule_id, rule_label, '
                    'vehicle_combination_label, vehicle_combination_key, '
                    'route_label, route_key, conditions, effect, '
                    'required_documents, created_by, created_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, rule_id, rule_label, vehicle_display,
                     vehicle_key, route_display, route_key, conditions_json,
                     effect, documents_json, actor, stamp))
                self._append_event_locked(
                    tenant_id, 'rule', rule_id, 'rule_created', actor, stamp,
                    {
                        'rule_label': rule_label,
                        'vehicle_combination': vehicle_display,
                        'route_label': route_display,
                        'effect': effect,
                        'condition_count': len(conditions),
                        'required_document_count': len(required_documents),
                    })
                self._db.commit()
            except AccessAgentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {RULES_TABLE}'
                ' WHERE tenant_id=? AND rule_id=?',
                (tenant_id, rule_id)).fetchone()
            if row is None:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            return _public_rule(row)

    create_legality_rule = create_rule
    add_rule = create_rule

    def get_rule(self, tenant_id, rule_id):
        tenant_id = _clean_tenant_id(tenant_id)
        rule_id = _clean_required_id(
            rule_id, RULE_ID_PATTERN, _RULE_ID_RE, 'rule_id')
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {RULES_TABLE}'
                    ' WHERE tenant_id=? AND rule_id=?',
                    (tenant_id, rule_id)).fetchone()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            return None if row is None else _public_rule(row)

    def _all_rules_locked(self, tenant_id):
        try:
            rows = self._db.execute(
                f'SELECT * FROM {RULES_TABLE} WHERE tenant_id=?'
                ' ORDER BY rule_id ASC', (tenant_id,)).fetchall()
        except sqlite3.Error:
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None
        return rows

    def list_rules(self, tenant_id, *, vehicle_combination=None,
                   route_label=None, effect=None, limit=DEFAULT_LIST_LIMIT,
                   offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if vehicle_combination is not None:
            vehicle_key = _clean_label(
                vehicle_combination, 'vehicle_combination',
                allow_wildcard=True)[1]
        else:
            vehicle_key = None
        if route_label is not None:
            route_key = _clean_label(
                route_label, 'route_label', allow_wildcard=True)[1]
        else:
            route_key = None
        if effect is not None:
            effect = _clean_effect(effect)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            rows = self._all_rules_locked(tenant_id)
            items = [_public_rule(row) for row in rows]
            if vehicle_key is not None:
                items = [
                    item for item in items
                    if item['vehicle_combination_key'] in ('*', vehicle_key)
                ]
            if route_key is not None:
                items = [
                    item for item in items
                    if item['route_key'] in ('*', route_key)
                ]
            if effect is not None:
                items = [item for item in items if item['effect'] == effect]
            total = len(items)
            page = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'items': page,
                'count': len(page),
                'total': total,
                'limit': limit,
                'offset': offset,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    list_legality_rules = list_rules

    def evaluate_legality(self, tenant_id, *, vehicle_combination,
                          route_label, conditions=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        conditions = _clean_conditions(conditions)
        instant = self._resolve_instant(at)
        with self._lock:
            self._require_open()
            rows = self._all_rules_locked(tenant_id)
            public_rules = [_public_rule(row) for row in rows]
            result = _evaluate_clean_rules(
                _rule_records_for_eval(public_rules),
                vehicle_combination, route_label, conditions)
        result['tenant_id'] = tenant_id
        result['evaluated_at'] = _iso(instant)
        result['rule_count'] = len(public_rules)
        return result

    evaluate_rav_legality = evaluate_legality
    check_legality = evaluate_legality
    get_legality_rule = get_rule

    def legality_matrix(self, tenant_id, *, vehicle_combinations, routes,
                        conditions=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._resolve_instant(at)
        with self._lock:
            self._require_open()
            rows = self._all_rules_locked(tenant_id)
            public_rules = [_public_rule(row) for row in rows]
            result = build_legality_matrix_from_rules(
                public_rules, vehicle_combinations=vehicle_combinations,
                routes=routes, conditions=conditions)
        result['tenant_id'] = tenant_id
        result['evaluated_at'] = _iso(instant)
        return result

    build_legality_matrix = legality_matrix

    # ------------------------------------------------------------------
    # Alternate-route readiness
    # ------------------------------------------------------------------
    @staticmethod
    def _public_readiness(row):
        return {
            'tenant_id': row['tenant_id'],
            'readiness_id': row['readiness_id'],
            'site_label': row['site_label'],
            'site_key': row['site_key'],
            'corridor_label': row['corridor_label'],
            'corridor_key': row['corridor_key'],
            'route_label': row['route_label'],
            'route_key': row['route_key'],
            'route_role': row['route_role'],
            'status': row['status'],
            'is_primary': row['route_role'] == 'primary',
            'is_alternate': row['route_role'] == 'alternate',
            'conditions': _conditions_from_json(row['conditions']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'caller_supplied_status': True,
            'modelled': True,
            'synthetic_only': True,
            'real_road_status_verified': False,
            'external_calls': 0,
        }

    def record_route_readiness(self, tenant_id, *, site_label, corridor_label,
                               route_label, route_role='alternate',
                               status='unknown', conditions=None, actor=None,
                               at=None, readiness_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        site_display, site_key = _clean_label(site_label, 'site_label')
        corridor_display, corridor_key = _clean_label(
            corridor_label, 'corridor_label')
        route_display, route_key = _clean_label(route_label, 'route_label')
        route_role = _clean_route_role(route_role)
        status = _clean_route_status(status)
        conditions = _clean_conditions(conditions)
        conditions_json = _conditions_to_json(conditions)
        if readiness_id is not None:
            readiness_id = _clean_id(
                readiness_id, READINESS_ID_PATTERN, _READINESS_ID_RE,
                'readiness_id', prefix=READINESS_ID_PREFIX, allow_none=False)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if (self._count_for_tenant_locked(
                        ROUTE_READINESS_TABLE, tenant_id)
                        >= self.max_route_readiness_per_tenant):
                    raise AccessAgentLimitError(
                        'Route readiness limit reached for this tenant')
                if readiness_id is None:
                    readiness_id = self._new_id_locked(
                        tenant_id, READINESS_ID_PREFIX, _READINESS_ID_RE,
                        ROUTE_READINESS_TABLE, 'readiness_id', 'Readiness')
                else:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {ROUTE_READINESS_TABLE}'
                        ' WHERE tenant_id=? AND readiness_id=?',
                        (tenant_id, readiness_id)).fetchone()
                    if existing is not None:
                        raise AccessAgentConflictError(
                            'Route readiness snapshot already exists')
                self._db.execute(
                    f'INSERT INTO {ROUTE_READINESS_TABLE}'
                    '(tenant_id, readiness_id, site_label, site_key, '
                    'corridor_label, corridor_key, route_label, route_key, '
                    'route_role, status, conditions, created_by, created_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, readiness_id, site_display, site_key,
                     corridor_display, corridor_key, route_display, route_key,
                     route_role, status, conditions_json, actor, stamp))
                self._append_event_locked(
                    tenant_id, 'route_readiness', readiness_id,
                    'route_readiness_recorded', actor, stamp,
                    {
                        'site_label': site_display,
                        'corridor_label': corridor_display,
                        'route_label': route_display,
                        'route_role': route_role,
                        'status': status,
                    })
                self._db.commit()
            except AccessAgentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {ROUTE_READINESS_TABLE}'
                ' WHERE tenant_id=? AND readiness_id=?',
                (tenant_id, readiness_id)).fetchone()
            if row is None:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            return self._public_readiness(row)

    record_alternate_route = record_route_readiness
    set_route_readiness = record_route_readiness

    def list_route_readiness(self, tenant_id, *, site_label=None,
                             corridor_label=None, route_role=None,
                             limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        site_key = (
            _clean_label(site_label, 'site_label')[1]
            if site_label is not None else None)
        corridor_key = (
            _clean_label(corridor_label, 'corridor_label')[1]
            if corridor_label is not None else None)
        if route_role is not None:
            route_role = _clean_route_role(route_role)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ROUTE_READINESS_TABLE}'
                    ' WHERE tenant_id=?'
                    ' ORDER BY created_at ASC, readiness_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            items = [self._public_readiness(row) for row in rows]
            if site_key is not None:
                items = [item for item in items if item['site_key'] == site_key]
            if corridor_key is not None:
                items = [
                    item for item in items
                    if item['corridor_key'] == corridor_key]
            if route_role is not None:
                items = [
                    item for item in items
                    if item['route_role'] == route_role]
            total = len(items)
            page = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'items': page,
                'count': len(page),
                'total': total,
                'limit': limit,
                'offset': offset,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    @staticmethod
    def _effective_readiness(status, legality_decision):
        if status == 'closed':
            return 'blocked'
        if legality_decision == 'illegal':
            return 'blocked'
        if status == 'unknown':
            return 'unknown'
        if status == 'degraded':
            return 'degraded'
        if status == 'ready':
            if legality_decision is None or legality_decision == 'legal':
                return 'ready'
            if legality_decision == 'conditional':
                return 'conditional'
            return 'unknown'
        return 'unknown'

    def _assess_alternate_routes_locked(
            self, tenant_id, *, site_key=None, corridor_key=None,
            vehicle_combination=None, conditions=None, routes=None,
            instant=None):
        instant = self._resolve_instant(instant)
        conditions = _clean_conditions(conditions)
        vehicle_display = None
        vehicle_key = None
        if vehicle_combination is not None:
            vehicle_display, vehicle_key = _clean_label(
                vehicle_combination, 'vehicle_combination')
        record_items = []
        if routes is not None:
            if isinstance(routes, (str, bytes)) or not isinstance(
                    routes, (list, tuple)):
                raise AccessAgentValidationError(
                    'routes must be a list or tuple of mappings')
            if len(routes) > MAX_CALLER_ROUTES:
                raise AccessAgentValidationError('Too many caller routes')
            for entry in routes:
                if not isinstance(entry, Mapping):
                    raise AccessAgentValidationError(
                        'Each route must be a mapping')
                try:
                    site_raw = entry['site_label']
                    corridor_raw = entry['corridor_label']
                    route_raw = entry['route_label']
                    role_raw = entry.get('route_role', 'alternate')
                    status_raw = entry.get('status', 'unknown')
                except (KeyError, TypeError):
                    raise AccessAgentValidationError(
                        'Route mapping is incomplete') from None
                site_display, skey = _clean_label(site_raw, 'site_label')
                corridor_display, ckey = _clean_label(
                    corridor_raw, 'corridor_label')
                route_display, rkey = _clean_label(route_raw, 'route_label')
                role = _clean_route_role(role_raw)
                status = _clean_route_status(status_raw)
                record_items.append({
                    'readiness_id': None,
                    'site_label': site_display,
                    'site_key': skey,
                    'corridor_label': corridor_display,
                    'corridor_key': ckey,
                    'route_label': route_display,
                    'route_key': rkey,
                    'route_role': role,
                    'status': status,
                    'conditions': _clean_conditions(
                        entry.get('conditions')),
                    'created_at': _iso(instant),
                })
        else:
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {ROUTE_READINESS_TABLE}'
                    ' WHERE tenant_id=?'
                    ' ORDER BY created_at ASC, readiness_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            latest = {}
            for row in rows:
                key = (row['site_key'], row['corridor_key'], row['route_key'],
                       row['route_role'])
                latest[key] = {
                    'readiness_id': row['readiness_id'],
                    'site_label': row['site_label'],
                    'site_key': row['site_key'],
                    'corridor_label': row['corridor_label'],
                    'corridor_key': row['corridor_key'],
                    'route_label': row['route_label'],
                    'route_key': row['route_key'],
                    'route_role': row['route_role'],
                    'status': row['status'],
                    'conditions': _conditions_from_json(row['conditions']),
                    'created_at': row['created_at'],
                }
            record_items = list(latest.values())
        if site_key is not None:
            record_items = [
                item for item in record_items if item['site_key'] == site_key]
        if corridor_key is not None:
            record_items = [
                item for item in record_items
                if item['corridor_key'] == corridor_key]
        rule_rows = self._all_rules_locked(tenant_id)
        public_rules = [_public_rule(row) for row in rule_rows]
        rules_clean = None
        if vehicle_combination is not None:
            rules_clean = _rule_records_for_eval(public_rules)
        groups = {}
        for item in sorted(
                record_items,
                key=lambda entry: (
                    entry['site_key'], entry['corridor_key'],
                    entry['route_key'], entry['route_role'])):
            group_key = (item['site_key'], item['corridor_key'])
            group = groups.setdefault(group_key, {
                'site_label': item['site_label'],
                'site_key': item['site_key'],
                'corridor_label': item['corridor_label'],
                'corridor_key': item['corridor_key'],
                'routes': [],
            })
            legality = None
            legality_decision = None
            if vehicle_combination is not None:
                legality = _evaluate_clean_rules(
                    rules_clean, vehicle_display, item['route_label'],
                    conditions)
                legality_decision = legality['decision']
            effective = self._effective_readiness(
                item['status'], legality_decision)
            entry = {
                'readiness_id': item['readiness_id'],
                'site_label': item['site_label'],
                'corridor_label': item['corridor_label'],
                'route_label': item['route_label'],
                'route_role': item['route_role'],
                'is_primary': item['route_role'] == 'primary',
                'is_alternate': item['route_role'] == 'alternate',
                'recorded_status': item['status'],
                'effective_readiness': effective,
                'legality_evaluated': vehicle_combination is not None,
                'legality_decision': legality_decision,
                'legality': legality,
                'conditions': item['conditions'],
                'created_at': item['created_at'],
                'caller_supplied_status': True,
                'modelled': True,
                'synthetic_only': True,
                'real_road_status_verified': False,
                'external_calls': 0,
            }
            group['routes'].append(entry)
        group_list = []
        summary_counts = {state: 0 for state in EFFECTIVE_READINESS}
        summary_readiness = {
            'ready': 0, 'conditional': 0, 'degraded': 0,
            'unknown': 0, 'unavailable': 0,
        }
        for group_key in sorted(groups):
            group = groups[group_key]
            routes_out = group['routes']
            primary = [
                route for route in routes_out if route['is_primary']]
            alternates = [
                route for route in routes_out if route['is_alternate']]
            alt_effective = [
                route['effective_readiness'] for route in alternates]
            if not alternates:
                readiness = 'unknown'
            elif 'ready' in alt_effective:
                readiness = 'ready'
            elif 'conditional' in alt_effective:
                readiness = 'conditional'
            elif 'degraded' in alt_effective:
                readiness = 'degraded'
            elif 'unknown' in alt_effective:
                readiness = 'unknown'
            else:
                readiness = 'unavailable'
            for state in alt_effective:
                summary_counts[state] += 1
            summary_readiness[readiness] += 1
            group_public = {
                'tenant_id': tenant_id,
                'site_label': group['site_label'],
                'corridor_label': group['corridor_label'],
                'primary_routes': primary,
                'alternate_routes': alternates,
                'routes': routes_out,
                'alternate_recorded': bool(alternates),
                'primary_count': len(primary),
                'alternate_count': len(alternates),
                'ready_alternate_count': sum(
                    1 for state in alt_effective if state == 'ready'),
                'conditional_alternate_count': sum(
                    1 for state in alt_effective if state == 'conditional'),
                'blocked_alternate_count': sum(
                    1 for state in alt_effective if state == 'blocked'),
                'readiness': readiness,
                'alternate_usable': readiness in ('ready', 'conditional'),
                'has_usable_alternate': readiness in ('ready', 'conditional'),
                'modelled': True,
                'synthetic_only': True,
                'real_road_status_verified': False,
                'external_calls': 0,
            }
            group_list.append(group_public)
        overall = 'unknown'
        if group_list:
            states = [group['readiness'] for group in group_list]
            if 'ready' in states:
                overall = 'ready'
            elif 'conditional' in states:
                overall = 'conditional'
            elif 'degraded' in states:
                overall = 'degraded'
            elif 'unknown' in states:
                overall = 'unknown'
            else:
                overall = 'unavailable'
        return {
            'tenant_id': tenant_id,
            'generated_at': _iso(instant),
            'site_label': None if site_key is None else next(
                (item['site_label'] for item in record_items
                 if item['site_key'] == site_key), site_key),
            'corridor_label': None if corridor_key is None else next(
                (item['corridor_label'] for item in record_items
                 if item['corridor_key'] == corridor_key), corridor_key),
            'vehicle_combination': vehicle_display,
            'conditions': conditions,
            'groups': group_list,
            'sites': group_list,
            'items': group_list,
            'count': len(group_list),
            'route_count': len(record_items),
            'has_data': bool(record_items),
            'readiness': overall,
            'alternate_usable': overall in ('ready', 'conditional'),
            'effective_state_counts': summary_counts,
            'group_readiness_counts': summary_readiness,
            'modelled': True,
            'synthetic_only': True,
            'real_road_status_verified': False,
            'llm_used': False,
            'external_calls': 0,
        }

    def assess_alternate_routes(self, tenant_id, *, site_label=None,
                                corridor_label=None, vehicle_combination=None,
                                conditions=None, routes=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        site_key = (
            _clean_label(site_label, 'site_label')[1]
            if site_label is not None else None)
        corridor_key = (
            _clean_label(corridor_label, 'corridor_label')[1]
            if corridor_label is not None else None)
        with self._lock:
            self._require_open()
            return self._assess_alternate_routes_locked(
                tenant_id, site_key=site_key, corridor_key=corridor_key,
                vehicle_combination=vehicle_combination, conditions=conditions,
                routes=routes, instant=at)

    alternate_route_readiness = assess_alternate_routes
    route_readiness = assess_alternate_routes

    # ------------------------------------------------------------------
    # Weekly operating-conditions snapshots, diff and clearance flags
    # ------------------------------------------------------------------
    @staticmethod
    def _public_snapshot(row):
        conditions = _conditions_from_json(row['conditions'])
        return {
            'tenant_id': row['tenant_id'],
            'snapshot_id': row['snapshot_id'],
            'week_start': row['week_start'],
            'site_label': row['site_label'],
            'site_key': row['site_key'],
            'corridor_label': row['corridor_label'],
            'corridor_key': row['corridor_key'],
            'route_label': row['route_label'],
            'route_key': row['route_key'],
            'conditions': conditions,
            'condition_count': len(conditions),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'caller_supplied_conditions': True,
            'modelled': True,
            'synthetic_only': True,
            'real_operating_conditions_verified': False,
            'external_calls': 0,
        }

    @staticmethod
    def _scope_keys(site_label, corridor_label, route_label):
        site = _clean_optional_label(site_label, 'site_label')
        corridor = _clean_optional_label(corridor_label, 'corridor_label')
        route = _clean_optional_label(route_label, 'route_label')
        return site, corridor, route

    def record_operating_conditions(self, tenant_id, week_start, conditions,
                                    *, site_label=None, corridor_label=None,
                                    route_label=None, actor=None, at=None,
                                    snapshot_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        week = _clean_week_start(week_start)
        conditions = _clean_conditions(conditions, allow_none=False)
        conditions_json = _conditions_to_json(conditions)
        site, corridor, route = self._scope_keys(
            site_label, corridor_label, route_label)
        actor = _clean_actor(actor)
        if snapshot_id is not None:
            snapshot_id = _clean_id(
                snapshot_id, SNAPSHOT_ID_PATTERN, _SNAPSHOT_ID_RE,
                'snapshot_id', prefix=SNAPSHOT_ID_PREFIX, allow_none=False)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if (self._count_for_tenant_locked(
                        CONDITIONS_TABLE, tenant_id)
                        >= self.max_condition_snapshots_per_tenant):
                    raise AccessAgentLimitError(
                        'Operating conditions snapshot limit reached '
                        'for this tenant')
                if snapshot_id is None:
                    snapshot_id = self._new_id_locked(
                        tenant_id, SNAPSHOT_ID_PREFIX, _SNAPSHOT_ID_RE,
                        CONDITIONS_TABLE, 'snapshot_id', 'Snapshot')
                else:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {CONDITIONS_TABLE}'
                        ' WHERE tenant_id=? AND snapshot_id=?',
                        (tenant_id, snapshot_id)).fetchone()
                    if existing is not None:
                        raise AccessAgentConflictError(
                            'Operating conditions snapshot already exists')
                duplicate = self._find_snapshot_locked(
                    tenant_id, week, site[1], corridor[1], route[1])
                if duplicate is not None:
                    raise AccessAgentConflictError(
                        'Operating conditions already recorded for this '
                        'week and scope')
                self._db.execute(
                    f'INSERT INTO {CONDITIONS_TABLE}'
                    '(tenant_id, snapshot_id, week_start, site_label, '
                    'site_key, corridor_label, corridor_key, route_label, '
                    'route_key, conditions, created_by, created_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, snapshot_id, week,
                     site[0], site[1], corridor[0], corridor[1],
                     route[0], route[1], conditions_json, actor, stamp))
                self._append_event_locked(
                    tenant_id, 'operating_conditions', snapshot_id,
                    'operating_conditions_recorded', actor, stamp,
                    {
                        'week_start': week,
                        'site_label': site[0],
                        'corridor_label': corridor[0],
                        'route_label': route[0],
                        'condition_count': len(conditions),
                        'condition_keys': sorted(conditions.keys()),
                    })
                self._db.commit()
            except AccessAgentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {CONDITIONS_TABLE}'
                ' WHERE tenant_id=? AND snapshot_id=?',
                (tenant_id, snapshot_id)).fetchone()
            if row is None:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            return self._public_snapshot(row)

    snapshot_conditions = record_operating_conditions

    @staticmethod
    def _scope_match_sql(alias, site_key, corridor_key, route_key):
        clauses = []
        params = []
        for column, value in (
                ('site_key', site_key), ('corridor_key', corridor_key),
                ('route_key', route_key)):
            if value is None:
                clauses.append(f"{alias}.{column} IS NULL")
            else:
                clauses.append(f"{alias}.{column}=?")
                params.append(value)
        return ' AND '.join(clauses), params

    def _find_snapshot_locked(self, tenant_id, week, site_key, corridor_key,
                              route_key):
        clause, params = self._scope_match_sql(
            's', site_key, corridor_key, route_key)
        try:
            return self._db.execute(
                f'SELECT * FROM {CONDITIONS_TABLE} s'
                ' WHERE s.tenant_id=? AND s.week_start=? AND '
                + clause,
                (tenant_id, week, *params)).fetchone()
        except sqlite3.Error:
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None

    def list_operating_conditions(self, tenant_id, *, week_start=None,
                                  site_label=None, corridor_label=None,
                                  route_label=None, limit=DEFAULT_LIST_LIMIT,
                                  offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        week = (
            _clean_week_start(week_start) if week_start is not None else None)
        limit, offset = _clean_limit_offset(limit, offset)
        filter_site = (
            _clean_label(site_label, 'site_label')[1]
            if site_label is not None else None)
        filter_corridor = (
            _clean_label(corridor_label, 'corridor_label')[1]
            if corridor_label is not None else None)
        filter_route = (
            _clean_label(route_label, 'route_label')[1]
            if route_label is not None else None)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {CONDITIONS_TABLE}'
                    ' WHERE tenant_id=?'
                    ' ORDER BY week_start ASC, snapshot_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            items = [self._public_snapshot(row) for row in rows]
            if week is not None:
                items = [item for item in items if item['week_start'] == week]
            if filter_site is not None:
                items = [
                    item for item in items if item['site_key'] == filter_site]
            if filter_corridor is not None:
                items = [
                    item for item in items
                    if item['corridor_key'] == filter_corridor]
            if filter_route is not None:
                items = [
                    item for item in items if item['route_key'] == filter_route]
            total = len(items)
            page = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'items': page,
                'count': len(page),
                'total': total,
                'limit': limit,
                'offset': offset,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    @staticmethod
    def _public_clearance(row):
        dependency = None
        if row['condition_keys'] is not None:
            try:
                parsed = json.loads(row['condition_keys'])
            except (TypeError, ValueError):
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            if not isinstance(parsed, list) or any(
                    not isinstance(item, str) for item in parsed):
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            dependency = list(parsed)
        return {
            'tenant_id': row['tenant_id'],
            'clearance_id': row['clearance_id'],
            'clearance_label': row['clearance_label'],
            'condition_keys': dependency,
            'depends_on_all_conditions': dependency is None,
            'site_label': row['site_label'],
            'site_key': row['site_key'],
            'corridor_label': row['corridor_label'],
            'corridor_key': row['corridor_key'],
            'route_label': row['route_label'],
            'route_key': row['route_key'],
            'vehicle_combination': row['vehicle_combination_label'],
            'vehicle_combination_key': row['vehicle_combination_key'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'caller_supplied_clearance': True,
            'labels_only': True,
            'modelled': True,
            'synthetic_only': True,
            'real_clearance_verified': False,
            'external_calls': 0,
        }

    def create_clearance(self, tenant_id, *, clearance_label,
                         condition_keys=None, site_label=None,
                         corridor_label=None, route_label=None,
                         vehicle_combination=None, actor=None, at=None,
                         clearance_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        clearance_label = _clean_label(
            clearance_label, 'clearance_label')[0]
        dependency = _clean_dependency_keys(condition_keys)
        dependency_json = (
            None if dependency is None
            else json.dumps(list(dependency), ensure_ascii=False))
        site, corridor, route = self._scope_keys(
            site_label, corridor_label, route_label)
        vehicle = _clean_optional_label(vehicle_combination,
                                        'vehicle_combination')
        if vehicle[1] == '*':
            vehicle = (None, None)
        actor = _clean_actor(actor)
        if clearance_id is not None:
            clearance_id = _clean_id(
                clearance_id, CLEARANCE_ID_PATTERN, _CLEARANCE_ID_RE,
                'clearance_id', prefix=CLEARANCE_ID_PREFIX, allow_none=False)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if (self._count_for_tenant_locked(CLEARANCES_TABLE, tenant_id)
                        >= self.max_clearances_per_tenant):
                    raise AccessAgentLimitError(
                        'Clearance limit reached for this tenant')
                if clearance_id is None:
                    clearance_id = self._new_id_locked(
                        tenant_id, CLEARANCE_ID_PREFIX, _CLEARANCE_ID_RE,
                        CLEARANCES_TABLE, 'clearance_id', 'Clearance')
                else:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {CLEARANCES_TABLE}'
                        ' WHERE tenant_id=? AND clearance_id=?',
                        (tenant_id, clearance_id)).fetchone()
                    if existing is not None:
                        raise AccessAgentConflictError(
                            'Clearance already exists')
                self._db.execute(
                    f'INSERT INTO {CLEARANCES_TABLE}'
                    '(tenant_id, clearance_id, clearance_label, '
                    'condition_keys, site_label, site_key, corridor_label, '
                    'corridor_key, route_label, route_key, '
                    'vehicle_combination_label, vehicle_combination_key, '
                    'created_by, created_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, clearance_id, clearance_label,
                     dependency_json, site[0], site[1], corridor[0],
                     corridor[1], route[0], route[1], vehicle[0],
                     vehicle[1], actor, stamp))
                self._append_event_locked(
                    tenant_id, 'clearance', clearance_id, 'clearance_created',
                    actor, stamp,
                    {
                        'clearance_label': clearance_label,
                        'depends_on_all_conditions': dependency is None,
                        'dependency_key_count': (
                            0 if dependency is None else len(dependency)),
                        'site_label': site[0],
                        'corridor_label': corridor[0],
                        'route_label': route[0],
                        'vehicle_combination': vehicle[0],
                    })
                self._db.commit()
            except AccessAgentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {CLEARANCES_TABLE}'
                ' WHERE tenant_id=? AND clearance_id=?',
                (tenant_id, clearance_id)).fetchone()
            if row is None:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            return self._public_clearance(row)

    register_clearance = create_clearance
    record_clearance = create_clearance

    def list_clearances(self, tenant_id, *, site_label=None,
                        corridor_label=None, route_label=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        filter_site = (
            _clean_label(site_label, 'site_label')[1]
            if site_label is not None else None)
        filter_corridor = (
            _clean_label(corridor_label, 'corridor_label')[1]
            if corridor_label is not None else None)
        filter_route = (
            _clean_label(route_label, 'route_label')[1]
            if route_label is not None else None)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {CLEARANCES_TABLE} WHERE tenant_id=?'
                    ' ORDER BY clearance_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            items = [self._public_clearance(row) for row in rows]
            if filter_site is not None:
                items = [
                    item for item in items
                    if item['site_key'] in (None, filter_site)]
            if filter_corridor is not None:
                items = [
                    item for item in items
                    if item['corridor_key'] in (None, filter_corridor)]
            if filter_route is not None:
                items = [
                    item for item in items
                    if item['route_key'] in (None, filter_route)]
            total = len(items)
            page = items[offset:offset + limit]
            return {
                'tenant_id': tenant_id,
                'items': page,
                'count': len(page),
                'total': total,
                'limit': limit,
                'offset': offset,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    @staticmethod
    def _clearance_matches_scope(row, site_key, corridor_key, route_key,
                                 vehicle_key):
        for column, value in (
                ('site_key', site_key), ('corridor_key', corridor_key),
                ('route_key', route_key)):
            cval = row[column]
            if value is not None and cval is not None and cval != value:
                return False
        cvehicle = row['vehicle_combination_key']
        if cvehicle is not None:
            if vehicle_key is not None and cvehicle != vehicle_key:
                return False
        return True

    def _invalidated_clearance_records_locked(
            self, tenant_id, changed_keys, *, site_key, corridor_key,
            route_key, vehicle_key):
        try:
            rows = self._db.execute(
                f'SELECT * FROM {CLEARANCES_TABLE} WHERE tenant_id=?'
                ' ORDER BY clearance_id ASC', (tenant_id,)).fetchall()
        except sqlite3.Error:
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None
        changed_set = set(changed_keys)
        flags = []
        for row in rows:
            if not self._clearance_matches_scope(
                    row, site_key, corridor_key, route_key, vehicle_key):
                continue
            public = self._public_clearance(row)
            dependency = public['condition_keys']
            if dependency is None:
                relevant = sorted(changed_set)
            else:
                relevant = sorted(
                    key for key in dependency if key in changed_set)
            if not relevant:
                continue
            flags.append({
                'tenant_id': tenant_id,
                'clearance_id': public['clearance_id'],
                'clearance_label': public['clearance_label'],
                'invalidated': True,
                'reason': 'operating_conditions_changed',
                'changed_keys': relevant,
                'condition_keys': dependency,
                'depends_on_all_conditions': dependency is None,
                'site_label': public['site_label'],
                'corridor_label': public['corridor_label'],
                'route_label': public['route_label'],
                'vehicle_combination': public['vehicle_combination'],
                'modelled': True,
                'synthetic_only': True,
                'real_clearance_verified': False,
                'external_calls': 0,
            })
        return flags

    def diff_operating_conditions(
            self, tenant_id, *, previous_week_start, current_week_start,
            site_label=None, corridor_label=None, route_label=None,
            vehicle_combination=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        previous_week = _clean_week_start(
            previous_week_start, 'previous_week_start')
        current_week = _clean_week_start(
            current_week_start, 'current_week_start')
        if previous_week >= current_week:
            raise AccessAgentValidationError(
                'previous_week_start must be before current_week_start')
        site, corridor, route = self._scope_keys(
            site_label, corridor_label, route_label)
        vehicle_display = None
        vehicle_key = None
        if vehicle_combination is not None:
            vehicle_display, vehicle_key = _clean_label(
                vehicle_combination, 'vehicle_combination', allow_wildcard=True)
            if vehicle_key == '*':
                vehicle_display, vehicle_key = None, None
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            prev_row = self._find_snapshot_locked(
                tenant_id, previous_week, site[1], corridor[1], route[1])
            cur_row = self._find_snapshot_locked(
                tenant_id, current_week, site[1], corridor[1], route[1])
            if prev_row is None or cur_row is None:
                raise AccessAgentNotFoundError(
                    'Operating conditions snapshot not found')
            prev_conditions = _conditions_from_json(prev_row['conditions'])
            cur_conditions = _conditions_from_json(cur_row['conditions'])
            pure = diff_condition_snapshots(prev_conditions, cur_conditions)
            flags = self._invalidated_clearance_records_locked(
                tenant_id, pure['all_changed_keys'],
                site_key=site[1], corridor_key=corridor[1],
                route_key=route[1], vehicle_key=vehicle_key)
        return {
            'tenant_id': tenant_id,
            'previous_week_start': previous_week,
            'current_week_start': current_week,
            'previous_snapshot_id': prev_row['snapshot_id'],
            'current_snapshot_id': cur_row['snapshot_id'],
            'scope': {
                'site_label': site[0],
                'corridor_label': corridor[0],
                'route_label': route[0],
                'vehicle_combination': vehicle_display,
            },
            'added': pure['added'],
            'removed': pure['removed'],
            'changed': pure['changed'],
            'added_keys': pure['added_keys'],
            'removed_keys': pure['removed_keys'],
            'changed_keys': pure['changed_keys'],
            'all_changed_keys': pure['all_changed_keys'],
            'unchanged_count': pure['unchanged_count'],
            'change_count': pure['change_count'],
            'has_changes': pure['has_changes'],
            'material_change': pure['material_change'],
            'invalidated_clearances': flags,
            'invalidated_clearance_ids': [
                item['clearance_id'] for item in flags],
            'invalidated_clearance_labels': [
                item['clearance_label'] for item in flags],
            'invalidated_clearance_count': len(flags),
            'invalidated_clearance_flags': flags,
            'evaluated_at': stamp,
            'modelled_diff': True,
            'synthetic_only': True,
            'real_operating_conditions_verified': False,
            'llm_used': False,
            'external_calls': 0,
        }

    def weekly_operating_conditions_diff(
            self, tenant_id, *, week_start=None, previous_week_start=None,
            current_week_start=None, site_label=None, corridor_label=None,
            route_label=None, vehicle_combination=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if week_start is not None and current_week_start is not None:
            if _clean_week_start(week_start) != _clean_week_start(
                    current_week_start):
                raise AccessAgentValidationError(
                    'week_start and current_week_start must match')
        target = current_week_start if current_week_start is not None else (
            week_start)
        site, corridor, route = self._scope_keys(
            site_label, corridor_label, route_label)
        with self._lock:
            self._require_open()
            if target is None:
                clause, params = self._scope_match_sql(
                    's', site[1], corridor[1], route[1])
                try:
                    row = self._db.execute(
                        f'SELECT week_start FROM {CONDITIONS_TABLE} s'
                        ' WHERE s.tenant_id=? AND ' + clause
                        + ' ORDER BY s.week_start DESC, s.snapshot_id DESC'
                        ' LIMIT 1', (tenant_id, *params)).fetchone()
                except sqlite3.Error:
                    raise AccessAgentStorageError(
                        'Access agent storage unavailable') from None
                if row is None:
                    raise AccessAgentNotFoundError(
                        'Operating conditions snapshot not found')
                target = row['week_start']
            else:
                target = _clean_week_start(target)
            if previous_week_start is not None:
                previous = _clean_week_start(
                    previous_week_start, 'previous_week_start')
            else:
                clause, params = self._scope_match_sql(
                    's', site[1], corridor[1], route[1])
                try:
                    row = self._db.execute(
                        f'SELECT week_start FROM {CONDITIONS_TABLE} s'
                        ' WHERE s.tenant_id=? AND s.week_start<? AND ' + clause
                        + ' ORDER BY s.week_start DESC, s.snapshot_id DESC'
                        ' LIMIT 1', (tenant_id, target, *params)).fetchone()
                except sqlite3.Error:
                    raise AccessAgentStorageError(
                        'Access agent storage unavailable') from None
                if row is None:
                    raise AccessAgentNotFoundError(
                        'Previous operating conditions snapshot not found')
                previous = row['week_start']
        return self.diff_operating_conditions(
            tenant_id, previous_week_start=previous,
            current_week_start=target, site_label=site_label,
            corridor_label=corridor_label, route_label=route_label,
            vehicle_combination=vehicle_combination, at=at)

    operating_conditions_diff = diff_operating_conditions
    diff_weekly_conditions = diff_operating_conditions
    weekly_conditions_diff = diff_operating_conditions

    def invalidated_clearances(self, tenant_id, *, changed_keys, site_label=None,
                               corridor_label=None, route_label=None,
                               vehicle_combination=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if isinstance(changed_keys, (str, bytes)) or not isinstance(
                changed_keys, (list, tuple, set, frozenset)):
            raise AccessAgentValidationError(
                'changed_keys must be a list, tuple or set')
        cleaned_keys = sorted({_clean_condition_key(key)
                               for key in changed_keys})
        site, corridor, route = self._scope_keys(
            site_label, corridor_label, route_label)
        vehicle = _clean_optional_label(
            vehicle_combination, 'vehicle_combination')
        if vehicle[1] == '*':
            vehicle = (None, None)
        with self._lock:
            self._require_open()
            flags = self._invalidated_clearance_records_locked(
                tenant_id, cleaned_keys, site_key=site[1],
                corridor_key=corridor[1], route_key=route[1],
                vehicle_key=vehicle[1])
        return {
            'tenant_id': tenant_id,
            'changed_keys': cleaned_keys,
            'invalidated_clearances': flags,
            'invalidated_clearance_ids': [
                item['clearance_id'] for item in flags],
            'invalidated_clearance_labels': [
                item['clearance_label'] for item in flags],
            'invalidated_clearance_count': len(flags),
            'flags': flags,
            'modelled': True,
            'synthetic_only': True,
            'real_clearance_verified': False,
            'external_calls': 0,
        }

    clearance_flags = invalidated_clearances
    invalidated_clearance_flags = invalidated_clearances

    # ------------------------------------------------------------------
    # Permit pack DRAFT generator
    # ------------------------------------------------------------------
    @staticmethod
    def _document_public(row):
        return {
            'tenant_id': row['tenant_id'],
            'document_id': row['document_id'],
            'pack_id': row['pack_id'],
            'document_label': row['document_label'],
            'status': row['document_status'],
            'document_status': row['document_status'],
            'source': row['source'],
            'requires_human_completion': True,
            'lodged': False,
            'created_at': row['created_at'],
            'draft': True,
            'synthetic_only': True,
            'modelled': True,
            'external_calls': 0,
        }

    @staticmethod
    def _records_from_json(raw, label):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            raise AccessAgentStorageError(
                'Access agent storage unavailable') from None
        return parsed

    def get_permit_pack_draft(self, tenant_id, pack_id):
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_required_id(
            pack_id, PACK_ID_PATTERN, _PACK_ID_RE, 'pack_id')
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {PACKS_TABLE}'
                    ' WHERE tenant_id=? AND pack_id=?',
                    (tenant_id, pack_id)).fetchone()
                if row is None:
                    return None
                docs = self._db.execute(
                    f'SELECT * FROM {PACK_DOCUMENTS_TABLE}'
                    ' WHERE tenant_id=? AND pack_id=?'
                    ' ORDER BY document_id ASC',
                    (tenant_id, pack_id)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            return self._public_pack(row, docs)

    get_pack = get_permit_pack_draft

    def _public_pack(self, row, doc_rows):
        legality = self._records_from_json(row['legality_json'], 'legality')
        alternate = self._records_from_json(row['alternate_json'], 'alternate')
        checklist = self._records_from_json(row['checklist_json'], 'checklist')
        diff_data = (
            None if row['diff_json'] is None
            else self._records_from_json(row['diff_json'], 'diff'))
        documents = [self._document_public(doc) for doc in doc_rows]
        return {
            'tenant_id': row['tenant_id'],
            'pack_id': row['pack_id'],
            'status': 'draft',
            'document_status': 'draft',
            'lodgement_status': 'not_lodged',
            'lodged': False,
            'submitted': False,
            'lodgement_performed': False,
            'human_lodgement_required': True,
            'human_lodges': True,
            'site_label': row['site_label'],
            'corridor_label': row['corridor_label'],
            'route_label': row['route_label'],
            'vehicle_combination': row['vehicle_combination_label'],
            'conditions': _conditions_from_json(row['conditions']),
            'week_start': row['week_start'],
            'legality': legality,
            'legality_decision': legality.get('decision'),
            'alternate_route_readiness': alternate,
            'alternate_route_readiness_state': alternate.get('readiness'),
            'operating_conditions_diff': diff_data,
            'checklist': checklist,
            'documents': documents,
            'document_count': len(documents),
            'pack_text': row['pack_text'],
            'ready_for_human_lodgement': bool(
                row['ready_for_human_lodgement']),
            'generated_by': row['generated_by'],
            'generated_at': row['generated_at'],
            'draft_only': True,
            'modelled': True,
            'synthetic_only': True,
            'real_permit_claimed': False,
            'real_legal_advice_claimed': False,
            'llm_used': False,
            'network_used': False,
            'external_calls': 0,
            'labelled_only': True,
            'draft_notice': DRAFT_NOTICE,
            'label_only_notice': LABEL_ONLY_NOTICE,
        }

    def list_permit_pack_drafts(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT,
                                offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {PACKS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY generated_at ASC, pack_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            total = len(rows)
            page_rows = rows[offset:offset + limit]
            items = []
            for row in page_rows:
                docs = self._db.execute(
                    f'SELECT * FROM {PACK_DOCUMENTS_TABLE}'
                    ' WHERE tenant_id=? AND pack_id=?'
                    ' ORDER BY document_id ASC',
                    (tenant_id, row['pack_id'])).fetchall()
                items.append(self._public_pack(row, docs))
            return {
                'tenant_id': tenant_id,
                'items': items,
                'count': len(items),
                'total': total,
                'limit': limit,
                'offset': offset,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    list_packs = list_permit_pack_drafts

    def _build_checklist(self, legality, alternate, diff_data, documents,
                         week_start):
        item_rule = {
            'item_id': 'rules_engine_evaluated',
            'label': 'Caller-supplied legality rules evaluated',
            'status': (
                'complete' if legality.get('evaluated_rule_count', 0) > 0
                else 'needs_human_review'),
            'detail': (
                f"{legality.get('evaluated_rule_count', 0)} caller-supplied "
                'rule(s) evaluated; rules engine only; LLM not used'),
        }
        decision = legality.get('decision')
        if decision == 'legal':
            decision_status = 'complete'
        elif decision == 'conditional':
            decision_status = 'action_required'
        elif decision == 'illegal':
            decision_status = 'blocked'
        else:
            decision_status = 'needs_human_review'
        item_legality = {
            'item_id': 'rav_legality_decision',
            'label': 'Modelled RAV legality decision reviewed',
            'status': decision_status,
            'detail': (
                f'Modelled decision: {decision}; caller-supplied rules only; '
                'not legal advice and no authority verified'),
        }
        alt_state = alternate.get('readiness')
        if alt_state == 'ready':
            alt_status = 'complete'
        elif alt_state in ('conditional', 'degraded'):
            alt_status = 'action_required'
        elif alt_state == 'unavailable':
            alt_status = 'blocked'
        else:
            alt_status = 'needs_human_review'
        item_alt = {
            'item_id': 'alternate_route_readiness',
            'label': 'Alternate-route readiness reviewed',
            'status': alt_status,
            'detail': (
                f'Modelled alternate-route readiness: {alt_state}; '
                'caller-supplied synthetic statuses only'),
        }
        if diff_data is None:
            diff_status = 'needs_human_review'
            diff_detail = (
                'No usable weekly operating-conditions diff was available '
                f'(week_start={week_start!r}); human must check conditions')
        elif (diff_data.get('has_changes')
              or diff_data.get('invalidated_clearance_count', 0) > 0):
            diff_status = 'action_required'
            diff_detail = (
                f"{diff_data.get('change_count', 0)} condition change(s); "
                f"{diff_data.get('invalidated_clearance_count', 0)} "
                'clearance flag(s) invalidated')
        else:
            diff_status = 'complete'
            diff_detail = 'No operating-conditions changes in recorded weeks'
        item_conditions = {
            'item_id': 'operating_conditions_diff_reviewed',
            'label': 'Weekly operating-conditions changes reviewed',
            'status': diff_status,
            'detail': diff_detail,
        }
        if documents:
            doc_status = 'complete'
            doc_detail = (
                f'{len(documents)} draft document placeholder(s) prepared; '
                'human must complete each before lodgement')
        else:
            doc_status = 'needs_human_review'
            doc_detail = (
                'No caller-supplied document labels; human must add required '
                'documents before lodgement')
        item_docs = {
            'item_id': 'draft_documents_prepared',
            'label': 'Draft document placeholders prepared for human',
            'status': doc_status,
            'detail': doc_detail,
        }
        item_human = {
            'item_id': 'human_review_and_lodgement',
            'label': 'Human must review, complete and lodge the pack',
            'status': 'human_action_required',
            'detail': (
                'DRAFT only: no lodgement, submission, email or network call '
                'was performed; human lodges manually'),
        }
        return [
            item_rule, item_legality, item_alt, item_conditions,
            item_docs, item_human,
        ]

    def generate_permit_pack_draft(
            self, tenant_id, *, site_label, route_label, vehicle_combination,
            corridor_label=None, conditions=None, week_start=None,
            required_documents=None, actor=None, at=None, pack_id=None):
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(site_label, 'site_label')
        route_display, route_key = _clean_label(route_label, 'route_label')
        corridor = _clean_optional_label(corridor_label, 'corridor_label')
        vehicle_display, vehicle_key = _clean_label(
            vehicle_combination, 'vehicle_combination')
        conditions = _clean_conditions(conditions)
        conditions_json = _conditions_to_json(conditions)
        if week_start is not None:
            week_start = _clean_week_start(week_start)
        caller_docs = _clean_required_documents(required_documents)
        actor = _clean_actor(actor)
        if pack_id is not None:
            pack_id = _clean_id(
                pack_id, PACK_ID_PATTERN, _PACK_ID_RE, 'pack_id',
                prefix=PACK_ID_PREFIX, allow_none=False)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            rule_rows = self._all_rules_locked(tenant_id)
            public_rules = [_public_rule(row) for row in rule_rows]
            rules_clean = _rule_records_for_eval(public_rules)
            legality = _evaluate_clean_rules(
                rules_clean, vehicle_display, route_display, conditions)
            legality = dict(legality)
            legality['tenant_id'] = tenant_id
            legality['evaluated_at'] = stamp
            legality['rule_count'] = len(public_rules)
            alternate = self._assess_alternate_routes_locked(
                tenant_id, site_key=site_key,
                corridor_key=corridor[1],
                vehicle_combination=vehicle_display, conditions=conditions,
                routes=None, instant=instant)
            diff_data = None
            if week_start is not None:
                try:
                    diff_data = self.weekly_operating_conditions_diff(
                        tenant_id, week_start=week_start,
                        site_label=site_display,
                        corridor_label=corridor[0],
                        route_label=route_display,
                        vehicle_combination=vehicle_display, at=stamp)
                except AccessAgentNotFoundError:
                    if site_display is not None or corridor[0] is not None:
                        try:
                            diff_data = self.weekly_operating_conditions_diff(
                                tenant_id, week_start=week_start,
                                vehicle_combination=vehicle_display,
                                at=stamp)
                        except AccessAgentNotFoundError:
                            diff_data = None
                    else:
                        diff_data = None
            doc_specs = [(
                'Synthetic draft permit pack cover sheet',
                'generated_draft_cover_sheet',
            )]
            seen_docs = {'synthetic draft permit pack cover sheet'}
            for label in caller_docs:
                _, dkey = _clean_label(label, 'Document label')
                if dkey not in seen_docs:
                    seen_docs.add(dkey)
                    doc_specs.append(
                        (label, 'caller_supplied_required_documents'))
            matched_ids = set(legality.get('matched_rule_ids') or [])
            for rule in sorted(
                    public_rules, key=lambda item: item['rule_id']):
                if rule['rule_id'] not in matched_ids:
                    continue
                for label in rule.get('required_documents') or []:
                    display, dkey = _clean_label(label, 'Document label')
                    if dkey not in seen_docs:
                        seen_docs.add(dkey)
                        doc_specs.append((display, 'caller_supplied_rule'))
            checklist = self._build_checklist(
                legality, alternate, diff_data,
                [spec[0] for spec in doc_specs], week_start)
            ready = all(
                item['status'] in ('complete', 'human_action_required')
                for item in checklist)
            doc_placeholder = (
                [f'- {label} [DRAFT PLACEHOLDER - human must complete]'
                 for label, _source in doc_specs]
                if doc_specs else
                ['- No caller-supplied document labels; human must add '
                 'required documents'])
            lines = [
                'DRAFT ONLY - MODELLED SYNTHETIC ACCESS PERMIT PACK - '
                'NOT LODGED',
                '=' * 64,
                f'Tenant: {tenant_id}',
                f'Site: {site_display}',
                f'Corridor: {corridor[0] if corridor[0] is not None else "(none supplied)"}',
                f'Route: {route_display}',
                f'Vehicle combination: {vehicle_display}',
                f'Week start: {week_start if week_start is not None else "(none supplied)"}',
                f'Conditions: {conditions_json}',
                '',
                'MODELLED RAV LEGALITY (caller-supplied rules engine only; '
                'LLM not used; not legal advice):',
                f'- Decision: {legality["decision"]}',
                f'- Matched rules: {", ".join(legality["matched_rule_ids"]) or "(none)"}',
                '',
                'MODELLED ALTERNATE-ROUTE READINESS (caller-supplied '
                'synthetic statuses):',
                f'- Overall readiness: {alternate["readiness"]}',
                '',
                'CHECKLIST:',
            ]
            for item in checklist:
                lines.append(
                    f'- [{item["status"]}] {item["label"]} - {item["detail"]}')
            lines.extend([
                '',
                'DRAFT DOCUMENT PLACEHOLDERS (no real document is generated '
                'or lodged):',
            ])
            lines.extend(doc_placeholder)
            lines.extend([
                '',
                'HUMAN LODGEMENT REQUIRED: true. This draft was generated '
                'locally; no lodgement, submission, email or network call '
                'was made. A human must review, complete and lodge manually.',
                f'NOTICE: {DRAFT_NOTICE}',
            ])
            pack_text = '\n'.join(lines)
            legality_json = json.dumps(
                legality, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False)
            alternate_json = json.dumps(
                alternate, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False)
            diff_json = (
                None if diff_data is None else json.dumps(
                    diff_data, sort_keys=True, separators=(',', ':'),
                    ensure_ascii=False))
            checklist_json = json.dumps(
                checklist, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if (self._count_for_tenant_locked(PACKS_TABLE, tenant_id)
                        >= self.max_packs_per_tenant):
                    raise AccessAgentLimitError(
                        'Permit pack draft limit reached for this tenant')
                if pack_id is None:
                    pack_id = self._new_id_locked(
                        tenant_id, PACK_ID_PREFIX, _PACK_ID_RE, PACKS_TABLE,
                        'pack_id', 'Pack')
                else:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {PACKS_TABLE}'
                        ' WHERE tenant_id=? AND pack_id=?',
                        (tenant_id, pack_id)).fetchone()
                    if existing is not None:
                        raise AccessAgentConflictError(
                            'Permit pack draft already exists')
                self._db.execute(
                    f'INSERT INTO {PACKS_TABLE}'
                    '(tenant_id, pack_id, site_label, corridor_label, '
                    'route_label, vehicle_combination_label, conditions, '
                    'week_start, legality_json, alternate_json, diff_json, '
                    'checklist_json, pack_text, ready_for_human_lodgement, '
                    'generated_by, generated_at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, pack_id, site_display, corridor[0],
                     route_display, vehicle_display, conditions_json,
                     week_start, legality_json, alternate_json, diff_json,
                     checklist_json, pack_text, 1 if ready else 0, actor,
                     stamp))
                for label, source in doc_specs:
                    document_id = self._new_id_locked(
                        tenant_id, DOCUMENT_ID_PREFIX, _DOCUMENT_ID_RE,
                        PACK_DOCUMENTS_TABLE, 'document_id', 'Document')
                    self._db.execute(
                        f'INSERT INTO {PACK_DOCUMENTS_TABLE}'
                        '(tenant_id, document_id, pack_id, document_label, '
                        'document_status, source, requires_human_completion, '
                        'lodged, created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                        (tenant_id, document_id, pack_id, label,
                         'draft_placeholder', source, 1, 0, stamp))
                self._append_event_locked(
                    tenant_id, 'permit_pack', pack_id,
                    'permit_pack_draft_generated', actor, stamp,
                    {
                        'site_label': site_display,
                        'corridor_label': corridor[0],
                        'route_label': route_display,
                        'vehicle_combination': vehicle_display,
                        'legality_decision': legality['decision'],
                        'alternate_readiness': alternate['readiness'],
                        'document_count': len(doc_specs),
                        'lodged': False,
                        'lodgement_status': 'not_lodged',
                    })
                self._db.commit()
            except AccessAgentError:
                self._rollback_quietly()
                raise
            except (sqlite3.Error, TypeError, ValueError):
                self._rollback_quietly()
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {PACKS_TABLE}'
                ' WHERE tenant_id=? AND pack_id=?',
                (tenant_id, pack_id)).fetchone()
            if row is None:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable')
            docs = self._db.execute(
                f'SELECT * FROM {PACK_DOCUMENTS_TABLE}'
                ' WHERE tenant_id=? AND pack_id=?'
                ' ORDER BY document_id ASC',
                (tenant_id, pack_id)).fetchall()
            return self._public_pack(row, docs)

    generate_draft_permit_pack = generate_permit_pack_draft
    build_permit_pack_draft = generate_permit_pack_draft
    draft_permit_pack = generate_permit_pack_draft

    # ------------------------------------------------------------------
    # Audit / events
    # ------------------------------------------------------------------
    def list_audit(self, tenant_id, *, entity_type=None, entity_id=None,
                   action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if entity_type is not None and entity_type not in (
                'rule', 'route_readiness', 'operating_conditions',
                'clearance', 'permit_pack'):
            raise AccessAgentValidationError('entity_type is invalid')
        if entity_id is not None:
            if (not isinstance(entity_id, str) or not entity_id
                    or len(entity_id) > MAX_ID_LENGTH
                    or not _valid_utf8(entity_id)
                    or _has_control(entity_id)
                    or entity_id != entity_id.strip()):
                raise AccessAgentValidationError('entity_id is invalid')
        if action is not None and action not in EVENT_ACTIONS:
            raise AccessAgentValidationError('action is invalid')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if entity_type is not None:
            clauses.append('entity_type=?')
            params.append(entity_type)
        if entity_id is not None:
            clauses.append('entity_id=?')
            params.append(entity_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        with self._lock:
            self._require_open()
            try:
                total = int(self._db.execute(
                    f'SELECT COUNT(*) AS n FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses), tuple(params)).fetchone()['n'])
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    (*params, limit, offset)).fetchall()
            except sqlite3.Error:
                raise AccessAgentStorageError(
                    'Access agent storage unavailable') from None
            items = []
            for row in rows:
                try:
                    detail = json.loads(row['detail'])
                except (TypeError, ValueError):
                    raise AccessAgentStorageError(
                        'Access agent storage unavailable') from None
                if not isinstance(detail, dict):
                    raise AccessAgentStorageError(
                        'Access agent storage unavailable')
                items.append({
                    'event_id': int(row['event_id']),
                    'tenant_id': row['tenant_id'],
                    'entity_type': row['entity_type'],
                    'entity_id': row['entity_id'],
                    'action': row['action'],
                    'actor': row['actor'],
                    'at': row['at'],
                    'detail': detail,
                })
            return {
                'tenant_id': tenant_id,
                'items': items,
                'count': len(items),
                'total': total,
                'limit': limit,
                'offset': offset,
                'append_only': True,
                'modelled': True,
                'synthetic_only': True,
                'external_calls': 0,
            }

    list_events = list_audit
    list_history = list_audit
    audit_log = list_audit


# Public aliases matching sibling tenant registry naming conventions.
diff_conditions = diff_condition_snapshots
evaluate_rav_legality = evaluate_legality_rules
AccessAgent = PilotAccessAgent
AccessAgentStore = PilotAccessAgent
RAVLegalityEngine = PilotAccessAgent

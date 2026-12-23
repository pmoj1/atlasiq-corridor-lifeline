"""Tenant-scoped workflow permit pack + outcome log export (W2 + W4, stdlib only).

Backend-only lanes from the 24 Dec 2026 workflow-surface spec
(``workflow-surface-spec-permit-approval-chaser-2026-12-24.md``):

- W2 permit pack: versioned rule-pack table (jurisdiction, version, source
  label/URL, source-checked-at, verified-by, draft/verified/retired status;
  seeded unverified by default, never hard-coded WA rules/fees), permit-pack
  records wrapping a caller-supplied Access-agent (A500) draft shape,
  document checklist attach/missing/waive state, deterministic text and
  stdlib-PDF pack artefacts with content/PDF SHA-256 hashes, pack version
  history on regeneration, a lodgement-approval gate (``illegal`` always
  blocks; ``unknown`` blocks without a written approver override; missing
  required documents block), and human lodgement receipt / granted /
  refused / expired outcome recording. Unverified rules are visibly flagged
  ``UNVERIFIED - check before lodgement`` in text and PDF; they never
  silently pass. Nothing is lodged, sent or transmitted: a human lodges in
  the authority's own system and records the receipt back here.
- W4 outcome log export: one outcome per decision/case (executed,
  do-nothing and rejected dispositions are all closable), predicted
  (``modelled``) vs actual (``measured``) numeric values, savings kept
  strictly separate by basis and unit (no combined modelled+measured total
  is ever produced), CSV pilot-review export with separate modelled and
  measured total rows, and a per-case timeline CSV over the append-only
  pack/outcome events. Accepts the A501 decision-brief outcome shape via
  ``import_outcome``; it does not replace or edit that module.

Honesty boundaries: every rule, draft, receipt and outcome value is
caller-supplied synthetic/modelled metadata. No real legal advice, permit,
authority verification, fee, customer or savings claim is made or implied;
actuals are not independently verified. No network, email, LLM, sending,
deployment or external call exists here. NOT wired into ``mining_server.py``
or any frontend; no other module is edited. NOT YET READY FOR PILOTS.

Storage: private SQLite via ``prepare_private_sqlite`` (0600 file / 0700
parent; ``:memory:`` supported; context manager; idempotent close). Future
wiring may pass the existing private ``pilot.sqlite3`` so backup snapshots
cover these tables. Every query filters ``tenant_id``; foreign/missing ids
return ``None`` on reads and fixed not-found errors on writes. Errors are
fixed, secret-free messages that never echo raw inputs or paths.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping
from datetime import date, datetime, timezone
import hashlib
import io
import json
import math
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from urllib.parse import urlparse

from .tenant_auth import prepare_private_sqlite

RULE_PACKS_TABLE = 'pilot_workflow_rule_packs'
PACKS_TABLE = 'pilot_workflow_permit_packs'
DOCUMENTS_TABLE = 'pilot_workflow_pack_documents'
OUTCOMES_TABLE = 'pilot_workflow_outcomes'
SAVINGS_TABLE = 'pilot_workflow_savings'
EVENTS_TABLE = 'pilot_workflow_pack_events'

RULE_PACK_STATUSES = ('draft', 'verified', 'retired')
PACK_STATUSES = (
    'draft', 'approved_for_lodgement', 'lodged', 'granted', 'refused',
    'expired')
LEGALITY_DECISIONS = ('legal', 'conditional', 'illegal', 'unknown')
DOCUMENT_STATUSES = ('attached', 'missing', 'waived')
OUTCOME_DISPOSITIONS = ('executed', 'do_nothing', 'rejected')
SAVINGS_BASES = ('modelled', 'measured')
LODGEMENT_OUTCOMES = ('granted', 'refused', 'expired')
EVENT_ACTIONS = (
    'rule_pack_created', 'rule_pack_retired', 'permit_pack_created',
    'permit_pack_regenerated', 'checklist_document_updated',
    'permit_pack_approved_for_lodgement', 'permit_pack_lodged',
    'permit_pack_outcome_recorded', 'outcome_recorded',
)

RULE_PACK_ID_PREFIX = 'rpack_'
PACK_ID_PREFIX = 'wpack_'
DOCUMENT_ID_PREFIX = 'wdoc_'
OUTCOME_ID_PREFIX = 'wout_'
_ID_SUFFIX = r'[0-9a-f]{24}'
RULE_PACK_ID_PATTERN = rf'^rpack_{_ID_SUFFIX}$'
PACK_ID_PATTERN = rf'^wpack_{_ID_SUFFIX}$'
DOCUMENT_ID_PATTERN = rf'^wdoc_{_ID_SUFFIX}$'
OUTCOME_ID_PATTERN = rf'^wout_{_ID_SUFFIX}$'

DEFAULT_MAX_RULE_PACKS_PER_TENANT = 200
DEFAULT_MAX_PACKS_PER_TENANT = 1000
DEFAULT_MAX_OUTCOMES_PER_TENANT = 2000
HARD_MAX_PER_TENANT = 10000
MAX_RULES_PER_PACK = 200
MAX_DOCUMENTS_PER_PACK = 100
MAX_CONDITIONS = 64
MAX_OUTCOME_FIELDS = 16
MAX_LABEL_CHARS = 200
MAX_TEXT_CHARS = 2000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
MAX_AMOUNT = 1e15
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8

UNVERIFIED_FLAG = 'UNVERIFIED - check before lodgement'
DRAFT_STAMP = 'DRAFT - human to verify before lodgement'
PACK_NOTICE = (
    'Caller-supplied synthetic/modelled permit pack record. Not legal '
    'advice, not an authority approval and not lodged by AtlasIQ; a human '
    'must verify, lodge in the authority system and record the receipt.')
OUTCOME_NOTICE = (
    'Caller-supplied predicted (modelled) vs actual (measured) values; '
    'actual measurement is not independently verified and modelled and '
    'measured savings are kept strictly separate, never summed together.')

_EXTERNAL_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')
_FIELD_RE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')
_PII_TEXT = re.compile(
    r'(?i)(?:'
    r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}'
    r'|https?://|www\.'
    r'|\b\d{9,}\b'
    r'|\+\d[\d(). -]{7,}\d'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RULE_PACKS_TABLE} (
    tenant_id TEXT NOT NULL,
    rule_pack_id TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    jurisdiction_key TEXT NOT NULL,
    version_label TEXT NOT NULL,
    version_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','verified','retired')),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    retired_at TEXT,
    retired_by TEXT,
    PRIMARY KEY(tenant_id, rule_pack_id),
    UNIQUE(tenant_id, jurisdiction_key, version_key)
);
CREATE TABLE IF NOT EXISTS {PACKS_TABLE} (
    tenant_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    pack_group_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    supersedes_pack_id TEXT,
    case_id TEXT,
    rule_pack_id TEXT,
    access_draft_id TEXT,
    status TEXT NOT NULL CHECK(status IN (
        'draft','approved_for_lodgement','lodged','granted','refused',
        'expired')),
    legality_decision TEXT NOT NULL CHECK(legality_decision IN (
        'legal','conditional','illegal','unknown')),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    approval_override_reason TEXT,
    approved_payload_sha256 TEXT,
    lodged_at TEXT,
    lodged_by TEXT,
    authority_label TEXT,
    receipt_ref TEXT,
    outcome_at TEXT,
    outcome_by TEXT,
    granted_conditions TEXT,
    expires_at TEXT,
    refusal_reason TEXT,
    PRIMARY KEY(tenant_id, pack_id),
    UNIQUE(tenant_id, pack_group_id, version)
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_packs_tenant
    ON {PACKS_TABLE}(tenant_id, status, case_id, created_at);
CREATE TABLE IF NOT EXISTS {DOCUMENTS_TABLE} (
    tenant_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    label TEXT NOT NULL,
    label_key TEXT NOT NULL,
    required INTEGER NOT NULL CHECK(required IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('attached','missing','waived')),
    document_ref TEXT,
    expiry_date TEXT,
    waived_by TEXT,
    waive_reason TEXT,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, document_id),
    UNIQUE(tenant_id, pack_id, label_key)
);
CREATE TABLE IF NOT EXISTS {OUTCOMES_TABLE} (
    tenant_id TEXT NOT NULL,
    outcome_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    case_id TEXT,
    disposition TEXT NOT NULL CHECK(disposition IN (
        'executed','do_nothing','rejected')),
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, outcome_id),
    UNIQUE(tenant_id, decision_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_outcomes_tenant
    ON {OUTCOMES_TABLE}(tenant_id, disposition, recorded_at, case_id);
CREATE TABLE IF NOT EXISTS {SAVINGS_TABLE} (
    tenant_id TEXT NOT NULL,
    outcome_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(basis IN ('modelled','measured')),
    amount REAL NOT NULL,
    unit_label TEXT NOT NULL,
    PRIMARY KEY(tenant_id, outcome_id, basis)
);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    case_id TEXT,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_workflow_events_tenant
    ON {EVENTS_TABLE}(tenant_id, case_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_rule_packs_no_delete
    BEFORE DELETE ON {RULE_PACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow rule packs are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_rule_packs_immutable
    BEFORE UPDATE ON {RULE_PACKS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.rule_pack_id IS NOT OLD.rule_pack_id
      OR NEW.jurisdiction IS NOT OLD.jurisdiction
      OR NEW.version_label IS NOT OLD.version_label
      OR NEW.payload_json IS NOT OLD.payload_json
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NOT ((OLD.status IN ('draft','verified')
               AND NEW.status IN (OLD.status, 'retired'))
              OR (OLD.status='retired' AND NEW.status='retired'))
    BEGIN SELECT RAISE(ABORT, 'workflow rule pack is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_packs_no_delete
    BEFORE DELETE ON {PACKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow permit packs are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_packs_immutable
    BEFORE UPDATE ON {PACKS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.pack_id IS NOT OLD.pack_id
      OR NEW.pack_group_id IS NOT OLD.pack_group_id
      OR NEW.version IS NOT OLD.version
      OR NEW.payload_json IS NOT OLD.payload_json
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NOT (
        (OLD.status='draft'
         AND NEW.status IN ('draft','approved_for_lodgement'))
        OR (OLD.status='approved_for_lodgement'
            AND NEW.status IN ('approved_for_lodgement','lodged'))
        OR (OLD.status='lodged'
            AND NEW.status IN ('lodged','granted','refused','expired'))
        OR (OLD.status='granted' AND NEW.status IN ('granted','expired'))
        OR (OLD.status IN ('refused','expired') AND NEW.status=OLD.status))
    BEGIN SELECT RAISE(ABORT, 'workflow permit pack transition is illegal'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_outcomes_no_update
    BEFORE UPDATE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow outcomes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_outcomes_no_delete
    BEFORE DELETE ON {OUTCOMES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow outcomes are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_savings_no_update
    BEFORE UPDATE ON {SAVINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow savings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_savings_no_delete
    BEFORE DELETE ON {SAVINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow savings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_workflow_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'workflow events are append-only'); END;
"""


class WorkflowPackError(ValueError):
    status = 400
    code = 'workflow_pack_error'


class WorkflowPackValidationError(WorkflowPackError):
    status = 400
    code = 'workflow_pack_validation_error'


class WorkflowPackNotFoundError(WorkflowPackError):
    status = 404
    code = 'workflow_pack_not_found'


class WorkflowPackConflictError(WorkflowPackError):
    status = 409
    code = 'workflow_pack_conflict'


class WorkflowPackStateError(WorkflowPackError):
    status = 409
    code = 'workflow_pack_state_error'


class WorkflowPackLimitError(WorkflowPackError):
    status = 429
    code = 'workflow_pack_limit_error'


class WorkflowPackStorageError(WorkflowPackError):
    status = 500
    code = 'workflow_pack_storage_error'


# ---------------------------------------------------------------------------
# Validation helpers (fixed messages; raw input is never echoed)
# ---------------------------------------------------------------------------

def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False)


def _sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _clean_text(value, field, *, max_chars=MAX_LABEL_CHARS, required=True):
    if value is None:
        if required:
            raise WorkflowPackValidationError(f'{field} is required')
        return None
    if not isinstance(value, str):
        raise WorkflowPackValidationError(f'{field} is invalid')
    cleaned = unicodedata.normalize('NFKC', value).strip()
    cleaned = re.sub(r'\s+', ' ', cleaned)
    if not cleaned:
        if required:
            raise WorkflowPackValidationError(f'{field} is required')
        return None
    if len(cleaned) > max_chars or any(
            ord(c) < 32 or ord(c) == 127 for c in cleaned):
        raise WorkflowPackValidationError(f'{field} is invalid')
    if _SECRET_TEXT.search(cleaned) or _PII_TEXT.search(cleaned):
        raise WorkflowPackValidationError(f'{field} is invalid')
    return cleaned


def _clean_tenant_id(value):
    if not isinstance(value, str) or not _TENANT_RE.match(value.strip()):
        raise WorkflowPackValidationError('tenant_id is invalid')
    return value.strip()


def _clean_actor(value):
    return _clean_text(value, 'actor', max_chars=MAX_ACTOR_CHARS)


def _clean_external_id(value, field, *, required=False):
    if value is None:
        if required:
            raise WorkflowPackValidationError(f'{field} is required')
        return None
    if not isinstance(value, str) or not _EXTERNAL_ID_RE.match(value.strip()):
        raise WorkflowPackValidationError(f'{field} is invalid')
    return value.strip()


def _clean_own_id(value, pattern, field):
    if value is None:
        return None
    if not isinstance(value, str) or not re.match(pattern, value.strip()):
        raise WorkflowPackValidationError(f'{field} is invalid')
    return value.strip()


def _clean_choice(value, choices, field, *, default=None):
    if value is None:
        value = default
    if value not in choices:
        raise WorkflowPackValidationError(f'{field} is invalid')
    return value


def _coerce_instant(value, field):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            parsed = datetime.fromtimestamp(float(value), timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise WorkflowPackValidationError(f'{field} is invalid') from None
    elif isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(
                text[:-1] + '+00:00' if text.endswith(('Z', 'z')) else text)
        except ValueError:
            raise WorkflowPackValidationError(f'{field} is invalid') from None
    else:
        raise WorkflowPackValidationError(f'{field} is invalid')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WorkflowPackValidationError(f'{field} is invalid')
    return parsed.astimezone(timezone.utc)


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_date(value, field, *, required=False):
    if value is None:
        if required:
            raise WorkflowPackValidationError(f'{field} is required')
        return None
    if isinstance(value, datetime):
        return _iso(_coerce_instant(value, field))
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        text = value.strip()
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return _iso(_coerce_instant(text, field))
    raise WorkflowPackValidationError(f'{field} is invalid')


def _clean_number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WorkflowPackValidationError(f'{field} is invalid')
    number = float(value)
    if not math.isfinite(number) or abs(number) > MAX_AMOUNT:
        raise WorkflowPackValidationError(f'{field} is invalid')
    return round(number, 6)


def _clean_source_url(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > 500:
        raise WorkflowPackValidationError('source_url is invalid')
    text = value.strip()
    if _SECRET_TEXT.search(text):
        raise WorkflowPackValidationError('source_url is invalid')
    parsed = urlparse(text)
    if (parsed.scheme not in ('http', 'https') or not parsed.netloc
            or parsed.username or parsed.password):
        raise WorkflowPackValidationError('source_url is invalid')
    return text


def _clean_conditions(value):
    if value is None:
        return {}
    if not isinstance(value, Mapping) or len(value) > MAX_CONDITIONS:
        raise WorkflowPackValidationError('conditions is invalid')
    cleaned = {}
    for key in sorted(value, key=str):
        if not isinstance(key, str) or not _FIELD_RE.match(key):
            raise WorkflowPackValidationError('conditions is invalid')
        item = value[key]
        if isinstance(item, bool) or item is None:
            cleaned[key] = item
        elif isinstance(item, (int, float)):
            cleaned[key] = _clean_number(item, 'conditions')
        elif isinstance(item, str):
            cleaned[key] = _clean_text(item, 'conditions')
        else:
            raise WorkflowPackValidationError('conditions is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if (isinstance(limit, bool) or not isinstance(limit, int)
            or not 1 <= limit <= MAX_LIST_LIMIT):
        raise WorkflowPackValidationError('limit is invalid')
    if (isinstance(offset, bool) or not isinstance(offset, int)
            or not 0 <= offset <= MAX_LIST_OFFSET):
        raise WorkflowPackValidationError('offset is invalid')
    return limit, offset


def _reject_extra(extra):
    if extra:
        raise WorkflowPackValidationError(
            'Unsupported fields are not accepted')


def _label_key(label):
    return unicodedata.normalize('NFKC', label).casefold()


# ---------------------------------------------------------------------------
# Rule-pack / draft normalisation
# ---------------------------------------------------------------------------

def _normalize_rule(item, pack_defaults):
    if not isinstance(item, Mapping):
        raise WorkflowPackValidationError('Each rule must be a mapping')
    rule_ref = _clean_external_id(
        item.get('rule_ref') or item.get('rule_id'), 'rule_ref',
        required=True)
    source_label = _clean_text(
        item.get('source_label') or pack_defaults['source_label'],
        'source_label')
    source_checked_at = _clean_date(
        item.get('source_checked_at') or pack_defaults['source_checked_at'],
        'source_checked_at')
    verified_by = _clean_text(
        item.get('verified_by') or pack_defaults['verified_by'],
        'verified_by', required=False)
    docs = item.get('required_documents') or []
    if isinstance(docs, (str, bytes)) or not isinstance(docs, (list, tuple)):
        raise WorkflowPackValidationError('required_documents is invalid')
    return {
        'rule_ref': rule_ref,
        'rule_label': _clean_text(
            item.get('rule_label') or item.get('label') or rule_ref,
            'rule_label'),
        'effect': _clean_choice(
            item.get('effect'), ('allow', 'conditional', 'deny', 'unknown'),
            'effect', default='unknown'),
        'condition_label': _clean_text(
            item.get('condition_label'), 'condition_label', required=False),
        'required_documents': [
            _clean_text(doc, 'required_documents') for doc in docs],
        'source_label': source_label,
        'source_url': _clean_source_url(
            item.get('source_url') or pack_defaults['source_url']),
        'source_checked_at': source_checked_at,
        'verified_by': verified_by,
    }


def _rule_verified(rule, pack_status):
    return bool(pack_status == 'verified' and rule.get('verified_by')
                and rule.get('source_checked_at'))


def _normalize_documents(value):
    """Accept labels or mappings; return deduped checklist specs."""
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise WorkflowPackValidationError('required_documents is invalid')
    if len(value) > MAX_DOCUMENTS_PER_PACK:
        raise WorkflowPackValidationError('required_documents is invalid')
    specs, seen = [], set()
    for item in value:
        if isinstance(item, str):
            spec = {'label': _clean_text(item, 'document label'),
                    'required': True, 'status': 'missing',
                    'document_ref': None, 'expiry_date': None}
        elif isinstance(item, Mapping):
            label = _clean_text(
                item.get('label') or item.get('document_label'),
                'document label')
            status = _clean_choice(
                item.get('status'), DOCUMENT_STATUSES + ('draft_placeholder',),
                'document status', default='missing')
            if status == 'draft_placeholder':
                status = 'missing'
            required = item.get('required', True)
            if not isinstance(required, bool):
                raise WorkflowPackValidationError('document required is invalid')
            spec = {
                'label': label, 'required': required, 'status': status,
                'document_ref': _clean_text(
                    item.get('document_ref'), 'document_ref', required=False),
                'expiry_date': _clean_date(
                    item.get('expiry_date'), 'expiry_date'),
            }
            if status == 'attached' and not spec['document_ref']:
                raise WorkflowPackValidationError(
                    'Attached documents require a document_ref')
            if status == 'waived':
                raise WorkflowPackValidationError(
                    'Waived documents must be waived via the checklist update')
        else:
            raise WorkflowPackValidationError('required_documents is invalid')
        key = _label_key(spec['label'])
        if key not in seen:
            seen.add(key)
            specs.append(spec)
    return specs


def _normalize_numeric_map(value, field):
    if value is None:
        return {}
    if not isinstance(value, Mapping) or len(value) > MAX_OUTCOME_FIELDS:
        raise WorkflowPackValidationError(f'{field} is invalid')
    cleaned = {}
    for key in sorted(value, key=str):
        if key in ('basis', 'label'):
            continue
        if not isinstance(key, str) or not _FIELD_RE.match(key):
            raise WorkflowPackValidationError(f'{field} is invalid')
        cleaned[key] = _clean_number(value[key], field)
    return cleaned


def _normalize_savings(value):
    """Return {basis: {amount, unit_label}}; bases never merged."""
    if value is None:
        return {}
    entries = []
    if isinstance(value, Mapping):
        for basis in SAVINGS_BASES:
            if basis in value and value[basis] is not None:
                item = value[basis]
                if not isinstance(item, Mapping):
                    raise WorkflowPackValidationError('savings is invalid')
                entries.append((basis, item))
        if set(value) - set(SAVINGS_BASES):
            raise WorkflowPackValidationError('savings is invalid')
    elif isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, Mapping):
                raise WorkflowPackValidationError('savings is invalid')
            entries.append((_clean_choice(
                item.get('basis'), SAVINGS_BASES, 'savings basis'), item))
    else:
        raise WorkflowPackValidationError('savings is invalid')
    cleaned = {}
    for basis, item in entries:
        if basis in cleaned:
            raise WorkflowPackValidationError(
                'Duplicate savings basis is not accepted')
        cleaned[basis] = {
            'amount': _clean_number(item.get('amount'), 'savings amount'),
            'unit_label': _clean_text(
                item.get('unit_label') or item.get('unit') or 'AUD',
                'savings unit_label', max_chars=64),
        }
    return cleaned


# ---------------------------------------------------------------------------
# Deterministic pack rendering (text + stdlib PDF)
# ---------------------------------------------------------------------------

def _pack_stamp(pack):
    status = pack.get('status') or 'draft'
    if status == 'draft':
        return DRAFT_STAMP
    if pack.get('approved_by'):
        return (f"APPROVED FOR LODGEMENT by {pack['approved_by']} "
                f"at {pack.get('approved_at')}")
    return status.replace('_', ' ').upper()


def render_permit_pack_lines(pack):
    """Deterministic plain-text lines for a public permit-pack mapping."""
    if not isinstance(pack, Mapping):
        raise WorkflowPackValidationError('pack is invalid')
    get = lambda key, default='(none supplied)': (  # noqa: E731
        pack.get(key) if pack.get(key) not in (None, '') else default)
    lines = [
        'ATLASIQ PERMIT PACK - ' + _pack_stamp(pack),
        '=' * 64,
        f"Pack: {get('pack_id')}  Version: {get('version')}",
        f"Case: {get('case_id')}  Access draft: {get('access_draft_id')}",
        f"Tenant: {get('tenant_id')}",
        f"Site: {get('site_label')}",
        f"Corridor: {get('corridor_label')}",
        f"Route: {get('route_label')}",
        f"Vehicle combination: {get('vehicle_combination')}",
        f"Load: {get('load_label')}",
        f"Requested window: {get('requested_window_label')}",
        f"Generated: {get('generated_at')} by {get('generated_by')}",
        f"Status: {get('status')}",
        '',
        'LEGALITY SUMMARY (caller-supplied rules only; not legal advice):',
        f"- Decision: {get('legality_decision', 'unknown')}",
    ]
    conditions = pack.get('conditions') or {}
    if conditions:
        lines.append('- Conditions: ' + ', '.join(
            f'{key}={conditions[key]}' for key in sorted(conditions)))
    matched = pack.get('matched_rules') or []
    if matched:
        lines.append('- Matched rules:')
        for rule in matched:
            flag = '' if rule.get('verified') else f' [{UNVERIFIED_FLAG}]'
            lines.append(
                f"  * {rule.get('rule_ref')}: {rule.get('rule_label')} "
                f"(effect={rule.get('effect')}, "
                f"source={rule.get('source_label')}, "
                f"checked={rule.get('source_checked_at') or 'never'}, "
                f"verified_by={rule.get('verified_by') or 'none'}){flag}")
            if rule.get('condition_label'):
                lines.append(f"    Condition: {rule['condition_label']}")
    else:
        lines.append('- Matched rules: (none supplied)')
    rule_pack = pack.get('rule_pack')
    if rule_pack:
        lines.append(
            f"- Rule pack: {rule_pack.get('jurisdiction')} "
            f"{rule_pack.get('version_label')} "
            f"(status={rule_pack.get('status')}, "
            f"source={rule_pack.get('source_label')}, "
            f"checked={rule_pack.get('source_checked_at') or 'never'})")
    unverified = pack.get('unverified_rules') or []
    lines.extend(['', '+' + '-' * 62 + '+'])
    if unverified or not rule_pack:
        lines.append(f'| {UNVERIFIED_FLAG.upper()}')
        if not rule_pack:
            lines.append('| No rule pack is linked to this pack.')
        for ref in unverified:
            lines.append(f'| Rule {ref} is unverified.')
        lines.append('| A human must check every unverified item against')
        lines.append('| the current authority source before lodgement.')
    else:
        lines.append('| All matched rules carry a verified source record.')
        lines.append('| A human must still verify before lodgement.')
    lines.extend(['+' + '-' * 62 + '+', '', 'DOCUMENT CHECKLIST:'])
    documents = pack.get('documents') or []
    if documents:
        for doc in documents:
            required = 'required' if doc.get('required') else 'optional'
            extra = ''
            if doc.get('document_ref'):
                extra += f" ref={doc['document_ref']}"
            if doc.get('expiry_date'):
                extra += f" expiry={doc['expiry_date']}"
            if doc.get('status') == 'waived':
                extra += (f" waived_by={doc.get('waived_by')} "
                          f"reason={doc.get('waive_reason')}")
            lines.append(
                f"- [{doc.get('status')}] ({required}) "
                f"{doc.get('label')}{extra}")
    else:
        lines.append('- (no documents supplied - human must add required '
                     'documents before lodgement)')
    lines.extend(['', 'APPROVAL RECORD:'])
    if pack.get('approved_by'):
        lines.append(
            f"- Approved for lodgement by {pack['approved_by']} "
            f"at {pack.get('approved_at')}")
        lines.append(
            f"- Approved payload SHA-256: "
            f"{pack.get('approved_payload_sha256')}")
        if pack.get('approval_override_reason'):
            lines.append(
                f"- Unknown-legality override reason: "
                f"{pack['approval_override_reason']}")
    else:
        lines.append('- Not approved for lodgement.')
    lines.extend(['', 'LODGEMENT RECEIPT:'])
    if pack.get('receipt_ref'):
        lines.append(f"- Authority: {get('authority_label')}")
        lines.append(f"- Receipt reference: {pack['receipt_ref']}")
        lines.append(f"- Lodged: {pack.get('lodged_at')} "
                     f"by {pack.get('lodged_by')}")
        if pack.get('granted_conditions'):
            lines.append(
                f"- Granted conditions: {pack['granted_conditions']}")
        if pack.get('expires_at'):
            lines.append(f"- Expires: {pack['expires_at']}")
        if pack.get('refusal_reason'):
            lines.append(f"- Refusal reason: {pack['refusal_reason']}")
    else:
        lines.append('- Not lodged. A human lodges in the authority '
                     'system and records the receipt here.')
    lines.extend([
        '',
        f"Content SHA-256: {get('content_sha256')}",
        f'NOTICE: {PACK_NOTICE}',
        'Human lodgement required: true. AtlasIQ did not lodge, submit, '
        'email or transmit anything.',
    ])
    return lines


def render_permit_pack_text(pack):
    return '\n'.join(render_permit_pack_lines(pack)) + '\n'


def _pdf_escape(text):
    cleaned = text.encode('latin-1', 'replace').decode('latin-1')
    return (cleaned.replace('\\', '\\\\').replace('(', '\\(')
            .replace(')', '\\)'))


def _wrap_line(line, width=96):
    if len(line) <= width:
        return [line]
    wrapped, current = [], ''
    for word in line.split(' '):
        while len(word) > width:
            if current:
                wrapped.append(current)
                current = ''
            wrapped.append(word[:width])
            word = word[width:]
        candidate = f'{current} {word}'.strip()
        if len(candidate) > width and current:
            wrapped.append(current)
            current = word
        else:
            current = candidate
    if current:
        wrapped.append(current)
    return wrapped or ['']


def render_permit_pack_pdf(pack):
    """Deterministic stdlib PDF bytes (no timestamps/randomness of its own).

    Identical pack state renders byte-identical output, so the PDF SHA-256
    is a stable artefact hash. Every page is footered with pack id, version,
    generated-at and the draft/approved stamp.
    """
    lines = []
    for line in render_permit_pack_lines(pack):
        lines.extend(_wrap_line(line))
    per_page = 46
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)]
    if not pages:
        pages = [[]]
    footer = (
        f"{pack.get('pack_id')} v{pack.get('version')} | "
        f"generated {pack.get('generated_at')} | {_pack_stamp(pack)}")
    objects = []  # list of bytes, object numbers assigned in order

    def add(body):
        objects.append(body if isinstance(body, bytes)
                       else body.encode('latin-1', 'replace'))
        return len(objects)

    font_id = add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica '
                  '/Encoding /WinAnsiEncoding >>')
    page_ids = []
    content_ids = []
    for index, page_lines in enumerate(pages):
        stream_lines = ['BT /F1 10 Tf 42 752 Td 13 TL']
        for line in page_lines:
            stream_lines.append(f'({_pdf_escape(line)}) Tj T*')
        stream_lines.append('ET')
        stream_lines.append(
            f'BT /F1 7 Tf 42 30 Td ({_pdf_escape(footer)} | page '
            f'{index + 1} of {len(pages)}) Tj ET')
        stream = '\n'.join(stream_lines).encode('latin-1', 'replace')
        content_ids.append(add(
            b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n'
            + stream + b'\nendstream'))
        page_ids.append(None)  # filled after Pages object exists
    pages_id = len(objects) + len(pages) + 1
    for index in range(len(pages)):
        page_ids[index] = add(
            f'<< /Type /Page /Parent {pages_id} 0 R '
            f'/MediaBox [0 0 612 792] '
            f'/Contents {content_ids[index]} 0 R '
            f'/Resources << /Font << /F1 {font_id} 0 R >> >> >>')
    kids = ' '.join(f'{page_id} 0 R' for page_id in page_ids)
    actual_pages_id = add(
        f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>')
    assert actual_pages_id == pages_id
    catalog_id = add(f'<< /Type /Catalog /Pages {pages_id} 0 R >>')
    info_id = add(
        f'<< /Title ({_pdf_escape("AtlasIQ permit pack " + str(pack.get("pack_id")))}'
        f' v{pack.get("version")}) /Producer (AtlasIQ workflow pack) >>')
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f'{number} 0 obj\n'.encode())
        out.extend(body)
        out.extend(b'\nendobj\n')
    xref_at = len(out)
    out.extend(f'xref\n0 {len(objects) + 1}\n'.encode())
    out.extend(b'0000000000 65535 f \n')
    for offset in offsets:
        out.extend(f'{offset:010d} 00000 n \n'.encode())
    out.extend(
        f'trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R '
        f'/Info {info_id} 0 R >>\nstartxref\n{xref_at}\n%%EOF\n'.encode())
    return bytes(out)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class PilotWorkflowPackStore:
    """Private SQLite-backed tenant-scoped W2 permit pack + W4 outcome log."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_rule_packs_per_tenant=DEFAULT_MAX_RULE_PACKS_PER_TENANT,
                 max_packs_per_tenant=DEFAULT_MAX_PACKS_PER_TENANT,
                 max_outcomes_per_tenant=DEFAULT_MAX_OUTCOMES_PER_TENANT):
        for name, value in (
                ('max_rule_packs_per_tenant', max_rule_packs_per_tenant),
                ('max_packs_per_tenant', max_packs_per_tenant),
                ('max_outcomes_per_tenant', max_outcomes_per_tenant)):
            if (isinstance(value, bool) or not isinstance(value, int)
                    or not 1 <= value <= HARD_MAX_PER_TENANT):
                raise WorkflowPackValidationError(f'{name} is invalid')
        self.max_rule_packs_per_tenant = max_rule_packs_per_tenant
        self.max_packs_per_tenant = max_packs_per_tenant
        self.max_outcomes_per_tenant = max_outcomes_per_tenant
        self._now = now
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        try:
            resolved = prepare_private_sqlite(path)
            self._db = sqlite3.connect(
                str(resolved), check_same_thread=False, isolation_level=None)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.executescript(_SCHEMA)
        except WorkflowPackError:
            raise
        except Exception:
            raise WorkflowPackStorageError(
                'Workflow pack storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self._db.close()
                except Exception:
                    pass

    # -- internals ---------------------------------------------------------
    def _require_open(self):
        if self._closed:
            raise WorkflowPackStorageError('Workflow pack storage unavailable')

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(at, 'at')
        if self._now is not None:
            value = self._now() if callable(self._now) else self._now
            return _coerce_instant(value, 'at')
        return datetime.fromtimestamp(time.time(), timezone.utc)

    def _rollback_quietly(self):
        try:
            self._db.execute('ROLLBACK')
        except sqlite3.Error:
            pass

    def _new_id_locked(self, tenant_id, prefix, pattern, table, column):
        for _ in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is not None:
                candidate = self._id_generator(prefix)
            else:
                candidate = prefix + secrets.token_hex(12)
            if not isinstance(candidate, str) or not re.match(
                    pattern, candidate):
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable')
            exists = self._db.execute(
                f'SELECT 1 FROM {table} WHERE tenant_id=? AND {column}=?',
                (tenant_id, candidate)).fetchone()
            if exists is None:
                return candidate
        raise WorkflowPackConflictError('Identifier allocation conflict')

    def _count_locked(self, table, tenant_id):
        row = self._db.execute(
            f'SELECT COUNT(*) FROM {table} WHERE tenant_id=?',
            (tenant_id,)).fetchone()
        return int(row[0])

    def _append_event_locked(self, tenant_id, entity_type, entity_id,
                             case_id, action, actor, at_iso, detail):
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id,entity_type,entity_id,case_id,action,actor,at,detail)'
            ' VALUES(?,?,?,?,?,?,?,?)',
            (tenant_id, entity_type, entity_id, case_id, action, actor,
             at_iso, _canonical_json(detail)))

    @staticmethod
    def _payload(row):
        try:
            payload = json.loads(row['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise WorkflowPackStorageError(
                'Workflow pack storage unavailable') from None
        if not isinstance(payload, dict):
            raise WorkflowPackStorageError(
                'Workflow pack storage unavailable')
        return payload

    # -- W2: rule packs ----------------------------------------------------
    def create_rule_pack(self, tenant_id, *, jurisdiction, version_label,
                         source_label, rules, source_url=None,
                         source_checked_at=None, verified_by=None,
                         status='draft', actor, at=None, rule_pack_id=None,
                         **extra):
        """Create a versioned, source-cited rule pack (unverified by default).

        ``status='verified'`` requires ``verified_by`` and
        ``source_checked_at``; anything else stays a flagged draft. No WA
        rule, fee or authority fact is hard-coded here - rules are entirely
        caller-supplied and carry their own source fields.
        """
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        jurisdiction = _clean_text(jurisdiction, 'jurisdiction')
        version_label = _clean_text(version_label, 'version_label')
        status = _clean_choice(status, ('draft', 'verified'), 'status')
        defaults = {
            'source_label': _clean_text(source_label, 'source_label'),
            'source_url': _clean_source_url(source_url),
            'source_checked_at': _clean_date(
                source_checked_at, 'source_checked_at'),
            'verified_by': _clean_text(
                verified_by, 'verified_by', required=False),
        }
        if status == 'verified' and not (
                defaults['verified_by'] and defaults['source_checked_at']):
            raise WorkflowPackValidationError(
                'Verified rule packs require verified_by and '
                'source_checked_at')
        if isinstance(rules, (str, bytes)) or not isinstance(
                rules, (list, tuple)) or not rules \
                or len(rules) > MAX_RULES_PER_PACK:
            raise WorkflowPackValidationError('rules is invalid')
        cleaned_rules = [_normalize_rule(rule, defaults) for rule in rules]
        refs = [rule['rule_ref'] for rule in cleaned_rules]
        if len(set(refs)) != len(refs):
            raise WorkflowPackValidationError('rules is invalid')
        explicit_id = _clean_own_id(
            rule_pack_id, RULE_PACK_ID_PATTERN, 'rule_pack_id')
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._count_locked(RULE_PACKS_TABLE, tenant_id) \
                        >= self.max_rule_packs_per_tenant:
                    raise WorkflowPackLimitError(
                        'Rule pack limit reached for this tenant')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {RULE_PACKS_TABLE} WHERE tenant_id=? '
                    'AND jurisdiction_key=? AND version_key=?',
                    (tenant_id, _label_key(jurisdiction),
                     _label_key(version_label))).fetchone()
                if duplicate is not None:
                    raise WorkflowPackConflictError(
                        'Rule pack version already exists for this '
                        'jurisdiction')
                allocated = explicit_id or self._new_id_locked(
                    tenant_id, RULE_PACK_ID_PREFIX, RULE_PACK_ID_PATTERN,
                    RULE_PACKS_TABLE, 'rule_pack_id')
                if explicit_id and self._fetch_rule_pack_locked(
                        tenant_id, explicit_id) is not None:
                    raise WorkflowPackConflictError('Rule pack already exists')
                payload = {
                    'rule_pack_id': allocated, 'tenant_id': tenant_id,
                    'jurisdiction': jurisdiction,
                    'version_label': version_label, **defaults,
                    'rules': cleaned_rules, 'created_at': stamp,
                    'created_by': actor,
                }
                self._db.execute(
                    f'INSERT INTO {RULE_PACKS_TABLE}'
                    '(tenant_id,rule_pack_id,jurisdiction,jurisdiction_key,'
                    'version_label,version_key,status,payload_json,'
                    'created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated, jurisdiction,
                     _label_key(jurisdiction), version_label,
                     _label_key(version_label), status,
                     _canonical_json(payload), stamp, actor))
                self._append_event_locked(
                    tenant_id, 'rule_pack', allocated, None,
                    'rule_pack_created', actor, stamp,
                    {'jurisdiction': jurisdiction,
                     'version_label': version_label, 'status': status,
                     'rule_count': len(cleaned_rules)})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_rule_pack(
                self._fetch_rule_pack_locked(tenant_id, allocated))

    def _fetch_rule_pack_locked(self, tenant_id, rule_pack_id):
        return self._db.execute(
            f'SELECT * FROM {RULE_PACKS_TABLE} '
            'WHERE tenant_id=? AND rule_pack_id=?',
            (tenant_id, rule_pack_id)).fetchone()

    def _public_rule_pack(self, row):
        payload = self._payload(row)
        rules = []
        for rule in payload['rules']:
            verified = _rule_verified(rule, row['status'])
            rules.append({**rule, 'verified': verified,
                          'unverified': not verified,
                          'unverified_flag': (
                              None if verified else UNVERIFIED_FLAG)})
        return {
            **payload, 'status': row['status'], 'rules': rules,
            'rule_count': len(rules),
            'unverified_rule_refs': [
                rule['rule_ref'] for rule in rules if rule['unverified']],
            'all_rules_verified': all(rule['verified'] for rule in rules),
            'retired_at': row['retired_at'], 'retired_by': row['retired_by'],
            'caller_supplied_rules': True, 'synthetic_only': True,
            'real_legal_rule_claimed': False, 'external_calls': 0,
            'notice': PACK_NOTICE,
        }

    def get_rule_pack(self, tenant_id, rule_pack_id):
        tenant_id = _clean_tenant_id(tenant_id)
        rule_pack_id = _clean_own_id(
            rule_pack_id, RULE_PACK_ID_PATTERN, 'rule_pack_id')
        with self._lock:
            self._require_open()
            row = self._fetch_rule_pack_locked(tenant_id, rule_pack_id)
            return None if row is None else self._public_rule_pack(row)

    def list_rule_packs(self, tenant_id, *, jurisdiction=None, status=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = ['tenant_id=?'], [tenant_id]
        if jurisdiction is not None:
            clauses.append('jurisdiction_key=?')
            params.append(_label_key(_clean_text(jurisdiction, 'jurisdiction')))
        if status is not None:
            clauses.append('status=?')
            params.append(_clean_choice(status, RULE_PACK_STATUSES, 'status'))
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                f"SELECT * FROM {RULE_PACKS_TABLE} WHERE "
                f"{' AND '.join(clauses)} "
                'ORDER BY created_at ASC, rule_pack_id ASC',
                params).fetchall()
            items = [self._public_rule_pack(row)
                     for row in rows[offset:offset + limit]]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items), 'total': len(rows),
                    'limit': limit, 'offset': offset, 'external_calls': 0}

    def retire_rule_pack(self, tenant_id, rule_pack_id, *, actor, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        rule_pack_id = _clean_own_id(
            rule_pack_id, RULE_PACK_ID_PATTERN, 'rule_pack_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_rule_pack_locked(tenant_id, rule_pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Rule pack not found')
                if row['status'] == 'retired':
                    raise WorkflowPackStateError('Rule pack is already retired')
                self._db.execute(
                    f'UPDATE {RULE_PACKS_TABLE} SET status=?, retired_at=?, '
                    'retired_by=? WHERE tenant_id=? AND rule_pack_id=?',
                    ('retired', stamp, actor, tenant_id, rule_pack_id))
                self._append_event_locked(
                    tenant_id, 'rule_pack', rule_pack_id, None,
                    'rule_pack_retired', actor, stamp, {})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_rule_pack(
                self._fetch_rule_pack_locked(tenant_id, rule_pack_id))

    # -- W2: permit packs --------------------------------------------------
    def _pack_content(self, *, draft, overrides, rule_pack):
        """Normalise an A500-shaped draft mapping plus explicit overrides."""
        if draft is None:
            draft = {}
        if not isinstance(draft, Mapping):
            raise WorkflowPackValidationError('draft is invalid')
        legality = draft.get('legality') if isinstance(
            draft.get('legality'), Mapping) else {}
        pick = lambda key: (  # noqa: E731
            overrides.get(key) if overrides.get(key) is not None
            else draft.get(key))
        decision = overrides.get('legality_decision') or legality.get(
            'decision') or draft.get('legality_decision') or 'unknown'
        decision = _clean_choice(
            decision, LEGALITY_DECISIONS, 'legality_decision')
        matched_ids = overrides.get('matched_rule_refs')
        if matched_ids is None:
            matched_ids = legality.get('matched_rule_ids') or []
        if isinstance(matched_ids, (str, bytes)) or not isinstance(
                matched_ids, (list, tuple)) \
                or len(matched_ids) > MAX_RULES_PER_PACK:
            raise WorkflowPackValidationError('matched_rule_refs is invalid')
        matched_refs = [
            _clean_external_id(ref, 'matched_rule_refs', required=True)
            for ref in matched_ids]
        rules_by_ref = {}
        if rule_pack is not None:
            rules_by_ref = {rule['rule_ref']: rule
                            for rule in rule_pack['rules']}
        matched_rules = []
        for ref in matched_refs:
            rule = rules_by_ref.get(ref)
            if rule is None:
                matched_rules.append({
                    'rule_ref': ref, 'rule_label': ref, 'effect': 'unknown',
                    'condition_label': None, 'required_documents': [],
                    'source_label': '(no rule-pack source supplied)',
                    'source_url': None, 'source_checked_at': None,
                    'verified_by': None, 'verified': False,
                    'unverified': True, 'unverified_flag': UNVERIFIED_FLAG,
                })
            else:
                matched_rules.append(dict(rule))
        documents_value = overrides.get('required_documents')
        if documents_value is None:
            documents_value = draft.get('documents')
        documents = _normalize_documents(documents_value)
        # Rule-required documents join the checklist as missing items.
        seen = {_label_key(doc['label']) for doc in documents}
        for rule in matched_rules:
            for label in rule.get('required_documents') or []:
                if _label_key(label) not in seen:
                    seen.add(_label_key(label))
                    documents.append({
                        'label': label, 'required': True,
                        'status': 'missing', 'document_ref': None,
                        'expiry_date': None})
        if len(documents) > MAX_DOCUMENTS_PER_PACK:
            raise WorkflowPackValidationError('required_documents is invalid')
        content = {
            'site_label': _clean_text(pick('site_label'), 'site_label'),
            'corridor_label': _clean_text(
                pick('corridor_label'), 'corridor_label', required=False),
            'route_label': _clean_text(pick('route_label'), 'route_label'),
            'vehicle_combination': _clean_text(
                pick('vehicle_combination'), 'vehicle_combination'),
            'load_label': _clean_text(
                pick('load_label'), 'load_label', required=False),
            'requested_window_label': _clean_text(
                pick('requested_window_label'), 'requested_window_label',
                required=False),
            'conditions': _clean_conditions(
                overrides.get('conditions')
                if overrides.get('conditions') is not None
                else draft.get('conditions')),
            'legality_decision': decision,
            'matched_rules': matched_rules,
            'alternate_route_label': _clean_text(
                pick('alternate_route_label'), 'alternate_route_label',
                required=False),
        }
        return content, documents

    def _insert_pack_locked(self, tenant_id, *, content, documents, case_id,
                            rule_pack_id, access_draft_id, group_id, version,
                            supersedes_pack_id, actor, stamp, explicit_id,
                            action):
        if self._count_locked(PACKS_TABLE, tenant_id) \
                >= self.max_packs_per_tenant:
            raise WorkflowPackLimitError(
                'Permit pack limit reached for this tenant')
        pack_id = explicit_id or self._new_id_locked(
            tenant_id, PACK_ID_PREFIX, PACK_ID_PATTERN, PACKS_TABLE,
            'pack_id')
        if explicit_id and self._fetch_pack_locked(
                tenant_id, explicit_id) is not None:
            raise WorkflowPackConflictError('Permit pack already exists')
        payload = {
            **content, 'pack_id': pack_id, 'tenant_id': tenant_id,
            'pack_group_id': group_id or pack_id, 'version': version,
            'supersedes_pack_id': supersedes_pack_id, 'case_id': case_id,
            'rule_pack_id': rule_pack_id,
            'access_draft_id': access_draft_id,
            'generated_at': stamp, 'generated_by': actor,
        }
        self._db.execute(
            f'INSERT INTO {PACKS_TABLE}'
            '(tenant_id,pack_id,pack_group_id,version,supersedes_pack_id,'
            'case_id,rule_pack_id,access_draft_id,status,legality_decision,'
            'payload_json,created_at,created_by) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (tenant_id, pack_id, payload['pack_group_id'], version,
             supersedes_pack_id, case_id, rule_pack_id, access_draft_id,
             'draft', content['legality_decision'],
             _canonical_json(payload), stamp, actor))
        for spec in documents:
            document_id = self._new_id_locked(
                tenant_id, DOCUMENT_ID_PREFIX, DOCUMENT_ID_PATTERN,
                DOCUMENTS_TABLE, 'document_id')
            self._db.execute(
                f'INSERT INTO {DOCUMENTS_TABLE}'
                '(tenant_id,pack_id,document_id,label,label_key,required,'
                'status,document_ref,expiry_date,updated_at,updated_by) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (tenant_id, pack_id, document_id, spec['label'],
                 _label_key(spec['label']), 1 if spec['required'] else 0,
                 spec['status'], spec['document_ref'], spec['expiry_date'],
                 stamp, actor))
        self._append_event_locked(
            tenant_id, 'permit_pack', pack_id, case_id, action, actor, stamp,
            {'version': version, 'status': 'draft',
             'legality_decision': content['legality_decision'],
             'document_count': len(documents),
             'unverified_rule_refs': [
                 rule['rule_ref'] for rule in content['matched_rules']
                 if rule['unverified']],
             'lodged': False})
        return pack_id

    def create_permit_pack(self, tenant_id, *, draft=None, case_id=None,
                           rule_pack_id=None, access_draft_id=None,
                           site_label=None, corridor_label=None,
                           route_label=None, vehicle_combination=None,
                           load_label=None, requested_window_label=None,
                           alternate_route_label=None, conditions=None,
                           legality_decision=None, matched_rule_refs=None,
                           required_documents=None, actor, at=None,
                           pack_id=None, **extra):
        """Create permit-pack v1 from an A500-shaped draft and/or fields."""
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        case_id = _clean_external_id(case_id, 'case_id')
        rule_pack_id = _clean_own_id(
            rule_pack_id, RULE_PACK_ID_PATTERN, 'rule_pack_id')
        if access_draft_id is None and isinstance(draft, Mapping):
            access_draft_id = draft.get('pack_id')
        access_draft_id = _clean_external_id(
            access_draft_id, 'access_draft_id')
        explicit_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        overrides = {
            'site_label': site_label, 'corridor_label': corridor_label,
            'route_label': route_label,
            'vehicle_combination': vehicle_combination,
            'load_label': load_label,
            'requested_window_label': requested_window_label,
            'alternate_route_label': alternate_route_label,
            'conditions': conditions,
            'legality_decision': legality_decision,
            'matched_rule_refs': matched_rule_refs,
            'required_documents': required_documents,
        }
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            rule_pack = None
            if rule_pack_id is not None:
                row = self._fetch_rule_pack_locked(tenant_id, rule_pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Rule pack not found')
                if row['status'] == 'retired':
                    raise WorkflowPackStateError(
                        'Retired rule packs cannot seed new permit packs')
                rule_pack = self._public_rule_pack(row)
            content, documents = self._pack_content(
                draft=draft, overrides=overrides, rule_pack=rule_pack)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                allocated = self._insert_pack_locked(
                    tenant_id, content=content, documents=documents,
                    case_id=case_id, rule_pack_id=rule_pack_id,
                    access_draft_id=access_draft_id, group_id=None, version=1,
                    supersedes_pack_id=None, actor=actor, stamp=stamp,
                    explicit_id=explicit_id, action='permit_pack_created')
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, allocated))

    def regenerate_permit_pack(self, tenant_id, pack_id, *, draft=None,
                               required_documents=None,
                               legality_decision=None,
                               matched_rule_refs=None, actor, at=None,
                               **extra):
        """Create the next pack version; prior versions stay intact.

        Allowed from ``draft`` (correction) or ``refused`` (refusal returns
        the pack to draft as a new version). Approved/lodged/granted packs
        are never rewritten.
        """
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_pack_locked(tenant_id, pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Permit pack not found')
                if row['status'] not in ('draft', 'refused'):
                    raise WorkflowPackStateError(
                        'Only draft or refused permit packs can be '
                        'regenerated')
                payload = self._payload(row)
                latest = self._db.execute(
                    f'SELECT MAX(version) FROM {PACKS_TABLE} '
                    'WHERE tenant_id=? AND pack_group_id=?',
                    (tenant_id, row['pack_group_id'])).fetchone()
                if int(latest[0]) != int(row['version']):
                    raise WorkflowPackStateError(
                        'Only the latest permit pack version can be '
                        'regenerated')
                rule_pack = None
                if row['rule_pack_id'] is not None:
                    rule_row = self._fetch_rule_pack_locked(
                        tenant_id, row['rule_pack_id'])
                    if rule_row is not None:
                        rule_pack = self._public_rule_pack(rule_row)
                base_draft = {
                    'site_label': payload['site_label'],
                    'corridor_label': payload['corridor_label'],
                    'route_label': payload['route_label'],
                    'vehicle_combination': payload['vehicle_combination'],
                    'load_label': payload['load_label'],
                    'requested_window_label':
                        payload['requested_window_label'],
                    'alternate_route_label':
                        payload['alternate_route_label'],
                    'conditions': payload['conditions'],
                    'legality_decision': payload['legality_decision'],
                    'documents': [
                        {'label': doc['label'],
                         'required': doc['required']}
                        for doc in self._documents_locked(tenant_id, pack_id)],
                }
                if isinstance(draft, Mapping):
                    base_draft.update(draft)
                elif draft is not None:
                    raise WorkflowPackValidationError('draft is invalid')
                overrides = {
                    'required_documents': required_documents,
                    'legality_decision': legality_decision,
                    'matched_rule_refs': matched_rule_refs
                    if matched_rule_refs is not None else [
                        rule['rule_ref']
                        for rule in payload['matched_rules']],
                }
                content, documents = self._pack_content(
                    draft=base_draft, overrides=overrides,
                    rule_pack=rule_pack)
                allocated = self._insert_pack_locked(
                    tenant_id, content=content, documents=documents,
                    case_id=row['case_id'],
                    rule_pack_id=row['rule_pack_id'],
                    access_draft_id=row['access_draft_id'],
                    group_id=row['pack_group_id'],
                    version=int(row['version']) + 1,
                    supersedes_pack_id=pack_id, actor=actor, stamp=stamp,
                    explicit_id=None, action='permit_pack_regenerated')
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, allocated))

    def _fetch_pack_locked(self, tenant_id, pack_id):
        return self._db.execute(
            f'SELECT * FROM {PACKS_TABLE} WHERE tenant_id=? AND pack_id=?',
            (tenant_id, pack_id)).fetchone()

    def _documents_locked(self, tenant_id, pack_id):
        rows = self._db.execute(
            f'SELECT * FROM {DOCUMENTS_TABLE} '
            'WHERE tenant_id=? AND pack_id=? ORDER BY label_key ASC',
            (tenant_id, pack_id)).fetchall()
        return [{
            'document_id': row['document_id'], 'label': row['label'],
            'required': bool(row['required']), 'status': row['status'],
            'document_ref': row['document_ref'],
            'expiry_date': row['expiry_date'],
            'waived_by': row['waived_by'],
            'waive_reason': row['waive_reason'],
            'updated_at': row['updated_at'], 'updated_by': row['updated_by'],
        } for row in rows]

    def _public_pack(self, row, *, with_hashes=True):
        payload = self._payload(row)
        documents = self._documents_locked(row['tenant_id'], row['pack_id'])
        rule_pack = None
        if row['rule_pack_id'] is not None:
            rule_row = self._fetch_rule_pack_locked(
                row['tenant_id'], row['rule_pack_id'])
            if rule_row is not None:
                public = self._public_rule_pack(rule_row)
                rule_pack = {
                    key: public[key] for key in (
                        'rule_pack_id', 'jurisdiction', 'version_label',
                        'status', 'source_label', 'source_url',
                        'source_checked_at', 'verified_by')}
        unverified = [rule['rule_ref'] for rule in payload['matched_rules']
                      if rule['unverified']]
        missing = [doc['label'] for doc in documents
                   if doc['required'] and doc['status'] == 'missing']
        pack = {
            **payload, 'status': row['status'],
            'documents': documents, 'document_count': len(documents),
            'checklist': documents,
            'missing_required_documents': missing,
            'checklist_complete': not missing,
            'rule_pack': rule_pack,
            'unverified_rules': unverified,
            'has_unverified_rules': bool(unverified) or rule_pack is None,
            'unverified_flag': (
                UNVERIFIED_FLAG if unverified or rule_pack is None else None),
            'approved_at': row['approved_at'],
            'approved_by': row['approved_by'],
            'approval_override_reason': row['approval_override_reason'],
            'approved_payload_sha256': row['approved_payload_sha256'],
            'lodged_at': row['lodged_at'], 'lodged_by': row['lodged_by'],
            'authority_label': row['authority_label'],
            'receipt_ref': row['receipt_ref'],
            'outcome_at': row['outcome_at'], 'outcome_by': row['outcome_by'],
            'granted_conditions': row['granted_conditions'],
            'expires_at': row['expires_at'],
            'refusal_reason': row['refusal_reason'],
            'lodged': row['status'] in ('lodged', 'granted', 'refused',
                                         'expired'),
            'human_lodges': True, 'auto_lodgement': False,
            'modelled': True, 'synthetic_only': True,
            'real_permit_claimed': False, 'external_calls': 0,
            'notice': PACK_NOTICE,
        }
        content_basis = {
            'payload': payload,
            'documents': [{
                key: doc[key] for key in (
                    'label', 'required', 'status', 'document_ref',
                    'expiry_date', 'waived_by', 'waive_reason')}
                for doc in documents],
        }
        pack['content_sha256'] = _sha256_text(_canonical_json(content_basis))
        if with_hashes:
            pack['text_sha256'] = _sha256_text(render_permit_pack_text(pack))
            pack['pdf_sha256'] = hashlib.sha256(
                render_permit_pack_pdf(pack)).hexdigest()
        return pack

    def get_permit_pack(self, tenant_id, pack_id):
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        with self._lock:
            self._require_open()
            row = self._fetch_pack_locked(tenant_id, pack_id)
            return None if row is None else self._public_pack(row)

    def list_permit_packs(self, tenant_id, *, status=None, case_id=None,
                          limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = ['tenant_id=?'], [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(_clean_choice(status, PACK_STATUSES, 'status'))
        if case_id is not None:
            clauses.append('case_id=?')
            params.append(_clean_external_id(case_id, 'case_id'))
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                f"SELECT * FROM {PACKS_TABLE} WHERE {' AND '.join(clauses)} "
                'ORDER BY created_at ASC, pack_id ASC', params).fetchall()
            items = [self._public_pack(row, with_hashes=False)
                     for row in rows[offset:offset + limit]]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items), 'total': len(rows),
                    'limit': limit, 'offset': offset, 'external_calls': 0}

    def list_pack_versions(self, tenant_id, pack_id):
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        with self._lock:
            self._require_open()
            row = self._fetch_pack_locked(tenant_id, pack_id)
            if row is None:
                return None
            rows = self._db.execute(
                f'SELECT * FROM {PACKS_TABLE} WHERE tenant_id=? '
                'AND pack_group_id=? ORDER BY version ASC',
                (tenant_id, row['pack_group_id'])).fetchall()
            items = [self._public_pack(item, with_hashes=False)
                     for item in rows]
            return {'tenant_id': tenant_id,
                    'pack_group_id': row['pack_group_id'], 'items': items,
                    'count': len(items), 'external_calls': 0}

    def update_checklist_document(self, tenant_id, pack_id, *, document_id=None,
                                  label=None, status, document_ref=None,
                                  expiry_date=None, waive_reason=None,
                                  actor, at=None, **extra):
        """Attach / mark missing / waive one checklist document (draft only)."""
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        actor = _clean_actor(actor)
        status = _clean_choice(status, DOCUMENT_STATUSES, 'status')
        document_ref = _clean_text(
            document_ref, 'document_ref', required=False)
        expiry_date = _clean_date(expiry_date, 'expiry_date')
        waive_reason = _clean_text(
            waive_reason, 'waive_reason', max_chars=MAX_TEXT_CHARS,
            required=False)
        if status == 'attached' and not document_ref:
            raise WorkflowPackValidationError(
                'Attached documents require a document_ref')
        if status == 'waived' and not waive_reason:
            raise WorkflowPackValidationError(
                'Waived documents require a waive_reason')
        if document_id is not None:
            document_id = _clean_own_id(
                document_id, DOCUMENT_ID_PATTERN, 'document_id')
        elif label is not None:
            label = _clean_text(label, 'label')
        else:
            raise WorkflowPackValidationError(
                'document_id or label is required')
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_pack_locked(tenant_id, pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Permit pack not found')
                if row['status'] != 'draft':
                    raise WorkflowPackStateError(
                        'Checklist is frozen once a pack leaves draft; '
                        'regenerate a new version instead')
                if document_id is not None:
                    doc = self._db.execute(
                        f'SELECT * FROM {DOCUMENTS_TABLE} WHERE tenant_id=? '
                        'AND pack_id=? AND document_id=?',
                        (tenant_id, pack_id, document_id)).fetchone()
                else:
                    doc = self._db.execute(
                        f'SELECT * FROM {DOCUMENTS_TABLE} WHERE tenant_id=? '
                        'AND pack_id=? AND label_key=?',
                        (tenant_id, pack_id, _label_key(label))).fetchone()
                if doc is None:
                    raise WorkflowPackNotFoundError(
                        'Checklist document not found')
                self._db.execute(
                    f'UPDATE {DOCUMENTS_TABLE} SET status=?, document_ref=?, '
                    'expiry_date=?, waived_by=?, waive_reason=?, '
                    'updated_at=?, updated_by=? WHERE tenant_id=? '
                    'AND document_id=?',
                    (status,
                     document_ref if status == 'attached' else None,
                     expiry_date if status == 'attached' else None,
                     actor if status == 'waived' else None,
                     waive_reason if status == 'waived' else None,
                     stamp, actor, tenant_id, doc['document_id']))
                self._append_event_locked(
                    tenant_id, 'permit_pack', pack_id, row['case_id'],
                    'checklist_document_updated', actor, stamp,
                    {'document_id': doc['document_id'],
                     'label': doc['label'], 'status': status})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, pack_id))

    def approve_for_lodgement(self, tenant_id, pack_id, *, actor, at=None,
                              override_reason=None, **extra):
        """Lodgement gate: binds approval to the exact pack payload hash."""
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        actor = _clean_actor(actor)
        override_reason = _clean_text(
            override_reason, 'override_reason', max_chars=MAX_TEXT_CHARS,
            required=False)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_pack_locked(tenant_id, pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Permit pack not found')
                if row['status'] != 'draft':
                    raise WorkflowPackStateError(
                        'Only draft permit packs can be approved for '
                        'lodgement')
                if row['legality_decision'] == 'illegal':
                    raise WorkflowPackStateError(
                        'Illegal legality blocks lodgement approval')
                if row['legality_decision'] == 'unknown' \
                        and not override_reason:
                    raise WorkflowPackStateError(
                        'Unknown legality blocks lodgement approval '
                        'without a written override reason')
                pack = self._public_pack(row, with_hashes=False)
                if pack['missing_required_documents']:
                    raise WorkflowPackStateError(
                        'Missing required documents block lodgement '
                        'approval')
                self._db.execute(
                    f'UPDATE {PACKS_TABLE} SET status=?, approved_at=?, '
                    'approved_by=?, approval_override_reason=?, '
                    'approved_payload_sha256=? WHERE tenant_id=? '
                    'AND pack_id=? AND status=?',
                    ('approved_for_lodgement', stamp, actor,
                     override_reason, pack['content_sha256'], tenant_id,
                     pack_id, 'draft'))
                self._append_event_locked(
                    tenant_id, 'permit_pack', pack_id, row['case_id'],
                    'permit_pack_approved_for_lodgement', actor, stamp,
                    {'approved_payload_sha256': pack['content_sha256'],
                     'override': bool(override_reason),
                     'unverified_rule_refs': pack['unverified_rules']})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, pack_id))

    def record_lodgement(self, tenant_id, pack_id, *, authority_label,
                         receipt_ref, actor, at=None, **extra):
        """Record a human lodgement receipt; AtlasIQ lodges nothing itself."""
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        actor = _clean_actor(actor)
        authority_label = _clean_text(authority_label, 'authority_label')
        receipt_ref = _clean_external_id(
            receipt_ref, 'receipt_ref', required=True)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_pack_locked(tenant_id, pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Permit pack not found')
                if row['status'] != 'approved_for_lodgement':
                    raise WorkflowPackStateError(
                        'Lodgement can only be recorded after lodgement '
                        'approval')
                if stamp < row['approved_at']:
                    raise WorkflowPackValidationError(
                        'Lodgement time must not precede approval time')
                self._db.execute(
                    f'UPDATE {PACKS_TABLE} SET status=?, lodged_at=?, '
                    'lodged_by=?, authority_label=?, receipt_ref=? '
                    'WHERE tenant_id=? AND pack_id=?',
                    ('lodged', stamp, actor, authority_label, receipt_ref,
                     tenant_id, pack_id))
                self._append_event_locked(
                    tenant_id, 'permit_pack', pack_id, row['case_id'],
                    'permit_pack_lodged', actor, stamp,
                    {'authority_label': authority_label,
                     'receipt_ref': receipt_ref,
                     'human_lodged': True, 'auto_lodgement': False})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, pack_id))

    def record_lodgement_outcome(self, tenant_id, pack_id, *, outcome,
                                 granted_conditions=None, expires_at=None,
                                 refusal_reason=None, actor, at=None,
                                 **extra):
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        pack_id = _clean_own_id(pack_id, PACK_ID_PATTERN, 'pack_id')
        actor = _clean_actor(actor)
        outcome = _clean_choice(outcome, LODGEMENT_OUTCOMES, 'outcome')
        granted_conditions = _clean_text(
            granted_conditions, 'granted_conditions',
            max_chars=MAX_TEXT_CHARS, required=False)
        refusal_reason = _clean_text(
            refusal_reason, 'refusal_reason', max_chars=MAX_TEXT_CHARS,
            required=False)
        expires_at = _clean_date(expires_at, 'expires_at')
        if outcome == 'refused' and not refusal_reason:
            raise WorkflowPackValidationError(
                'Refused outcomes require a refusal_reason')
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_pack_locked(tenant_id, pack_id)
                if row is None:
                    raise WorkflowPackNotFoundError('Permit pack not found')
                allowed = (row['status'] == 'lodged'
                           or (row['status'] == 'granted'
                               and outcome == 'expired'))
                if not allowed:
                    raise WorkflowPackStateError(
                        'Lodgement outcome cannot be recorded from the '
                        'current pack status')
                if row['lodged_at'] and stamp < row['lodged_at']:
                    raise WorkflowPackValidationError(
                        'Outcome time must not precede lodgement time')
                self._db.execute(
                    f'UPDATE {PACKS_TABLE} SET status=?, outcome_at=?, '
                    'outcome_by=?, granted_conditions=?, expires_at=?, '
                    'refusal_reason=? WHERE tenant_id=? AND pack_id=?',
                    (outcome, stamp, actor,
                     granted_conditions if outcome == 'granted'
                     else row['granted_conditions'],
                     expires_at if outcome in ('granted', 'expired')
                     else row['expires_at'],
                     refusal_reason if outcome == 'refused' else None,
                     tenant_id, pack_id))
                self._append_event_locked(
                    tenant_id, 'permit_pack', pack_id, row['case_id'],
                    'permit_pack_outcome_recorded', actor, stamp,
                    {'outcome': outcome, 'receipt_ref': row['receipt_ref']})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return self._public_pack(
                self._fetch_pack_locked(tenant_id, pack_id))

    def pack_artifact(self, tenant_id, pack_id, *, format='pdf'):
        """Rendered artefact bytes + hash for the pack's current state."""
        if format not in ('pdf', 'text'):
            raise WorkflowPackValidationError('format is invalid')
        pack = self.get_permit_pack(tenant_id, pack_id)
        if pack is None:
            raise WorkflowPackNotFoundError('Permit pack not found')
        if format == 'pdf':
            content = render_permit_pack_pdf(pack)
            media_type = 'application/pdf'
            filename = f"{pack_id}-v{pack['version']}.pdf"
        else:
            content = render_permit_pack_text(pack).encode('utf-8')
            media_type = 'text/plain; charset=utf-8'
            filename = f"{pack_id}-v{pack['version']}.txt"
        return {
            'pack_id': pack_id, 'version': pack['version'],
            'status': pack['status'], 'format': format,
            'media_type': media_type, 'filename': filename,
            'content': content, 'byte_count': len(content),
            'sha256': hashlib.sha256(content).hexdigest(),
            'content_sha256': pack['content_sha256'],
            'approved_payload_sha256': pack['approved_payload_sha256'],
            'unverified_rules': pack['unverified_rules'],
            'human_lodges': True, 'auto_lodgement': False,
            'external_calls': 0, 'notice': PACK_NOTICE,
        }

    def render_pack_text(self, tenant_id, pack_id):
        return self.pack_artifact(
            tenant_id, pack_id, format='text')['content'].decode('utf-8')

    def render_pack_pdf(self, tenant_id, pack_id):
        return self.pack_artifact(tenant_id, pack_id, format='pdf')['content']

    # -- W4: outcome log + export ------------------------------------------
    def record_outcome(self, tenant_id, *, decision_id, case_id=None,
                       disposition='executed', predicted=None, actual=None,
                       savings=None, site_label=None, move_label=None,
                       actor, at=None, outcome_id=None, **extra):
        """Record one outcome per decision; modelled/measured stay separate."""
        _reject_extra(extra)
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        decision_id = _clean_external_id(
            decision_id, 'decision_id', required=True)
        case_id = _clean_external_id(case_id, 'case_id')
        disposition = _clean_choice(
            disposition, OUTCOME_DISPOSITIONS, 'disposition')
        predicted_norm = _normalize_numeric_map(predicted, 'predicted')
        actual_norm = _normalize_numeric_map(actual, 'actual')
        if disposition == 'executed' and not (predicted_norm and actual_norm):
            raise WorkflowPackValidationError(
                'Executed outcomes require predicted and actual values')
        savings_norm = _normalize_savings(savings)
        explicit_id = _clean_own_id(
            outcome_id, OUTCOME_ID_PATTERN, 'outcome_id')
        site_label = _clean_text(site_label, 'site_label', required=False)
        move_label = _clean_text(move_label, 'move_label', required=False)
        with self._lock:
            self._require_open()
            stamp = _iso(self._resolve_at(at))
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._count_locked(OUTCOMES_TABLE, tenant_id) \
                        >= self.max_outcomes_per_tenant:
                    raise WorkflowPackLimitError(
                        'Outcome limit reached for this tenant')
                existing = self._db.execute(
                    f'SELECT 1 FROM {OUTCOMES_TABLE} WHERE tenant_id=? '
                    'AND decision_id=?', (tenant_id, decision_id)).fetchone()
                if existing is not None:
                    raise WorkflowPackConflictError(
                        'Outcome already recorded for this decision')
                allocated = explicit_id or self._new_id_locked(
                    tenant_id, OUTCOME_ID_PREFIX, OUTCOME_ID_PATTERN,
                    OUTCOMES_TABLE, 'outcome_id')
                if explicit_id and self._db.execute(
                        f'SELECT 1 FROM {OUTCOMES_TABLE} WHERE tenant_id=? '
                        'AND outcome_id=?',
                        (tenant_id, explicit_id)).fetchone() is not None:
                    raise WorkflowPackConflictError('Outcome already exists')
                delta = {
                    key: round(actual_norm[key] - predicted_norm[key], 6)
                    for key in sorted(set(predicted_norm) & set(actual_norm))}
                payload = {
                    'outcome_id': allocated, 'tenant_id': tenant_id,
                    'decision_id': decision_id, 'case_id': case_id,
                    'disposition': disposition,
                    'site_label': site_label, 'move_label': move_label,
                    'predicted': {**predicted_norm, 'basis': 'modelled',
                                  'label': 'modelled'},
                    'actual': {**actual_norm, 'basis': 'measured',
                               'label': 'measured'},
                    'delta': delta,
                    'savings': {
                        basis: ({**savings_norm[basis], 'basis': basis}
                                if basis in savings_norm else None)
                        for basis in SAVINGS_BASES},
                    'savings_bases_recorded': [
                        basis for basis in SAVINGS_BASES
                        if basis in savings_norm],
                    'recorded_at': stamp, 'recorded_by': actor,
                    'record_source': 'caller_supplied_synthetic',
                    'predicted_label': 'modelled',
                    'actual_label': 'measured',
                    'modelled_and_measured_strictly_separated': True,
                    'measurement_verified': False,
                    'external_calls': 0, 'no_sending': True,
                    'notice': OUTCOME_NOTICE,
                }
                self._db.execute(
                    f'INSERT INTO {OUTCOMES_TABLE}'
                    '(tenant_id,outcome_id,decision_id,case_id,disposition,'
                    'payload_json,recorded_at,recorded_by) '
                    'VALUES(?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated, decision_id, case_id, disposition,
                     _canonical_json(payload), stamp, actor))
                for basis in SAVINGS_BASES:
                    if basis in savings_norm:
                        self._db.execute(
                            f'INSERT INTO {SAVINGS_TABLE}'
                            '(tenant_id,outcome_id,decision_id,basis,amount,'
                            'unit_label) VALUES(?,?,?,?,?,?)',
                            (tenant_id, allocated, decision_id, basis,
                             savings_norm[basis]['amount'],
                             savings_norm[basis]['unit_label']))
                self._append_event_locked(
                    tenant_id, 'outcome', allocated, case_id,
                    'outcome_recorded', actor, stamp,
                    {'decision_id': decision_id,
                     'disposition': disposition,
                     'savings_bases_recorded':
                         payload['savings_bases_recorded'],
                     'strictly_separated': True})
                self._db.commit()
            except WorkflowPackError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WorkflowPackStorageError(
                    'Workflow pack storage unavailable') from None
            return payload

    def import_outcome(self, tenant_id, outcome, *, savings_entries=None,
                       disposition='executed', case_id=None, actor, at=None):
        """Import an A501-shaped outcome mapping into the workflow log."""
        if not isinstance(outcome, Mapping):
            raise WorkflowPackValidationError('outcome is invalid')
        savings = {}
        if savings_entries is not None:
            if isinstance(savings_entries, (str, bytes)) or not isinstance(
                    savings_entries, (list, tuple)):
                raise WorkflowPackValidationError('savings_entries is invalid')
            for entry in savings_entries:
                if not isinstance(entry, Mapping):
                    raise WorkflowPackValidationError(
                        'savings_entries is invalid')
                basis = _clean_choice(
                    entry.get('basis'), SAVINGS_BASES, 'savings basis')
                if basis in savings:
                    raise WorkflowPackValidationError(
                        'Duplicate savings basis is not accepted')
                savings[basis] = {
                    'amount': entry.get('amount'),
                    'unit_label': entry.get('unit_label')}
        return self.record_outcome(
            tenant_id, decision_id=outcome.get('decision_id'),
            case_id=case_id or outcome.get('case_id'),
            disposition=disposition,
            predicted=outcome.get('predicted'), actual=outcome.get('actual'),
            savings=savings or None, actor=actor, at=at)

    def get_outcome(self, tenant_id, decision_id):
        tenant_id = _clean_tenant_id(tenant_id)
        decision_id = _clean_external_id(
            decision_id, 'decision_id', required=True)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                f'SELECT * FROM {OUTCOMES_TABLE} WHERE tenant_id=? '
                'AND decision_id=?', (tenant_id, decision_id)).fetchone()
            return None if row is None else self._payload(row)

    def _outcome_rows_locked(self, tenant_id, disposition, from_at, to_at,
                             case_id):
        clauses, params = ['tenant_id=?'], [tenant_id]
        if disposition is not None:
            clauses.append('disposition=?')
            params.append(_clean_choice(
                disposition, OUTCOME_DISPOSITIONS, 'disposition'))
        if case_id is not None:
            clauses.append('case_id=?')
            params.append(_clean_external_id(case_id, 'case_id'))
        if from_at is not None:
            clauses.append('recorded_at>=?')
            params.append(_iso(_coerce_instant(from_at, 'from_at')))
        if to_at is not None:
            clauses.append('recorded_at<=?')
            params.append(_iso(_coerce_instant(to_at, 'to_at')))
        return self._db.execute(
            f"SELECT * FROM {OUTCOMES_TABLE} WHERE {' AND '.join(clauses)} "
            'ORDER BY recorded_at ASC, decision_id ASC', params).fetchall()

    def list_outcomes(self, tenant_id, *, disposition=None, case_id=None,
                      from_at=None, to_at=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            rows = self._outcome_rows_locked(
                tenant_id, disposition, from_at, to_at, case_id)
            items = [self._payload(row) for row in rows[offset:offset + limit]]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items), 'total': len(rows),
                    'limit': limit, 'offset': offset, 'external_calls': 0}

    def outcome_summary(self, tenant_id, *, disposition=None, case_id=None,
                        from_at=None, to_at=None):
        """Per-basis/per-unit totals only; never a combined total."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._outcome_rows_locked(
                tenant_id, disposition, from_at, to_at, case_id)
            outcomes = [self._payload(row) for row in rows]
        totals = {basis: {} for basis in SAVINGS_BASES}
        counts = {basis: 0 for basis in SAVINGS_BASES}
        dispositions = {name: 0 for name in OUTCOME_DISPOSITIONS}
        for outcome in outcomes:
            dispositions[outcome['disposition']] += 1
            for basis in SAVINGS_BASES:
                saving = outcome['savings'].get(basis)
                if saving:
                    counts[basis] += 1
                    unit = saving['unit_label']
                    totals[basis][unit] = round(
                        totals[basis].get(unit, 0.0) + saving['amount'], 6)
        return {
            'tenant_id': tenant_id, 'outcome_count': len(outcomes),
            'dispositions': dispositions,
            'modelled': {
                'basis': 'modelled', 'entry_count': counts['modelled'],
                'totals_by_unit': [
                    {'unit_label': unit, 'amount': amount}
                    for unit, amount in sorted(totals['modelled'].items())]},
            'measured': {
                'basis': 'measured', 'entry_count': counts['measured'],
                'totals_by_unit': [
                    {'unit_label': unit, 'amount': amount}
                    for unit, amount in sorted(totals['measured'].items())]},
            'modelled_and_measured_strictly_separated': True,
            'combined_total_produced': False,
            'external_calls': 0, 'notice': OUTCOME_NOTICE,
        }

    def export_outcomes_csv(self, tenant_id, *, disposition=None,
                            case_id=None, from_at=None, to_at=None):
        """Pilot-review CSV; modelled and measured columns/totals separate."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._outcome_rows_locked(
                tenant_id, disposition, from_at, to_at, case_id)
            outcomes = [self._payload(row) for row in rows]
        summary = self.outcome_summary(
            tenant_id, disposition=disposition, case_id=case_id,
            from_at=from_at, to_at=to_at)
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator='\n')
        writer.writerow([
            'row_type', 'tenant_id', 'outcome_id', 'decision_id', 'case_id',
            'disposition', 'site_label', 'move_label', 'recorded_at',
            'recorded_by', 'predicted_basis', 'predicted_json',
            'actual_basis', 'actual_json', 'delta_json',
            'modelled_saving_amount', 'modelled_saving_unit',
            'measured_saving_amount', 'measured_saving_unit',
            'measurement_verified', 'notice'])
        for outcome in outcomes:
            modelled = outcome['savings'].get('modelled') or {}
            measured = outcome['savings'].get('measured') or {}
            writer.writerow([_csv_cell(value) for value in (
                'outcome', tenant_id, outcome['outcome_id'],
                outcome['decision_id'], outcome['case_id'] or '',
                outcome['disposition'], outcome['site_label'] or '',
                outcome['move_label'] or '', outcome['recorded_at'],
                outcome['recorded_by'], 'modelled',
                _canonical_json({
                    key: value for key, value
                    in outcome['predicted'].items()
                    if key not in ('basis', 'label')}),
                'measured',
                _canonical_json({
                    key: value for key, value
                    in outcome['actual'].items()
                    if key not in ('basis', 'label')}),
                _canonical_json(outcome['delta']),
                modelled.get('amount', ''), modelled.get('unit_label', ''),
                measured.get('amount', ''), measured.get('unit_label', ''),
                'false', OUTCOME_NOTICE)])
        for basis in SAVINGS_BASES:
            for total in summary[basis]['totals_by_unit']:
                row = [''] * 21
                row[0] = f'total_{basis}'
                row[1] = tenant_id
                amount_index = 15 if basis == 'modelled' else 17
                row[amount_index] = total['amount']
                row[amount_index + 1] = total['unit_label']
                row[19] = 'false'
                row[20] = (
                    f'{basis} savings total only; modelled and measured '
                    'are never summed together.')
                writer.writerow([_csv_cell(value) for value in row])
        return buffer.getvalue()

    # -- audit / timeline --------------------------------------------------
    def list_audit(self, tenant_id, *, entity_type=None, entity_id=None,
                   case_id=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses, params = ['tenant_id=?'], [tenant_id]
        if entity_type is not None:
            clauses.append('entity_type=?')
            params.append(_clean_choice(
                entity_type, ('rule_pack', 'permit_pack', 'outcome'),
                'entity_type'))
        if entity_id is not None:
            clauses.append('entity_id=?')
            params.append(_clean_external_id(entity_id, 'entity_id'))
        if case_id is not None:
            clauses.append('case_id=?')
            params.append(_clean_external_id(case_id, 'case_id'))
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                f"SELECT * FROM {EVENTS_TABLE} WHERE {' AND '.join(clauses)} "
                'ORDER BY event_id ASC', params).fetchall()
            items = [{
                'event_id': int(row['event_id']),
                'tenant_id': row['tenant_id'],
                'entity_type': row['entity_type'],
                'entity_id': row['entity_id'], 'case_id': row['case_id'],
                'action': row['action'], 'actor': row['actor'],
                'at': row['at'], 'detail': json.loads(row['detail']),
            } for row in rows[offset:offset + limit]]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items), 'total': len(rows),
                    'limit': limit, 'offset': offset, 'external_calls': 0}

    def export_timeline_csv(self, tenant_id, case_id):
        """Complete per-case pack/outcome timeline as CSV."""
        tenant_id = _clean_tenant_id(tenant_id)
        case_id = _clean_external_id(case_id, 'case_id', required=True)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=? '
                'AND case_id=? ORDER BY event_id ASC',
                (tenant_id, case_id)).fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator='\n')
        writer.writerow(['event_id', 'tenant_id', 'case_id', 'entity_type',
                         'entity_id', 'action', 'actor', 'at', 'detail_json'])
        for row in rows:
            writer.writerow([_csv_cell(value) for value in (
                int(row['event_id']), tenant_id, case_id,
                row['entity_type'], row['entity_id'], row['action'],
                row['actor'], row['at'], row['detail'])])
        return buffer.getvalue()


def _csv_cell(value):
    """Neutralise spreadsheet formula injection in exported cells."""
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t',
                                                 '\r'):
        return "'" + value
    return value


# Aliases matching sibling-module naming habits.
WorkflowPackStore = PilotWorkflowPackStore
PilotWorkflowPack = PilotWorkflowPackStore

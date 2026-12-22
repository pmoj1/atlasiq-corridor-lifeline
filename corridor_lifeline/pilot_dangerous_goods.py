"""Tenant-scoped pilot dangerous-goods declaration registry backend (A389).

Audit of neighbouring pilot registries before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores tenant consignment/load labels,
  cargo/carrier/vehicle labels, mass/volume decimals, due timestamps and a
  booked/in_transit/delivered/cancelled lifecycle; it has no dangerous-goods
  declaration metadata, caller-supplied UN number/class/packing-group fields,
  quantity/unit, packaging label or draft/declared/accepted/rejected/closed
  lifecycle. It is not duplicated or edited here.
- ``pilot_driver_registry.py`` (A363) and ``pilot_vehicle_registry.py``
  (A358) store driver/licence and vehicle/compartment metadata; neither stores
  dangerous-goods declarations or packaging/quantity fields.
- ``pilot_inspections.py`` (A367) stores asset inspection due/completed dates
  and pass/fail/conditional results; ``pilot_permits.py`` (A373) stores
  permit label/date metadata with active/suspended/revoked lifecycle; neither
  is a dangerous-goods declaration registry with UN number/class/packing-group
  caller-supplied fields or declaration decision/close lifecycle.
- ``pilot_shift_handovers.py`` (A382) stores operator shift handovers with
  summary/risks/fuel notes and draft/submitted/acknowledged lifecycle; it is
  not a dangerous-goods declaration store. It is composed only as a shared
  validation/private-SQLite/append-only event pattern reference.
- Repo-wide grep found no dangerous-goods/hazmat declaration capability and
  the paths ``corridor_lifeline/pilot_dangerous_goods.py`` and
  ``tests/test_pilot_dangerous_goods.py`` were free on origin. A389 adds ONE
  new standalone stdlib module + NEW synthetic tests only; no existing file
  is edited.

Honesty boundary: declarations are **caller-supplied synthetic metadata
only**. This module does not classify substances, look up or validate UN
numbers against any regulatory list, recommend packaging/packing groups,
provide regulatory/legal/safety advice, verify compliance or contact any
authority/feed. ``un_number`` is checked only for caller-supplied four-digit
format, ``un_class`` only for a bounded caller-supplied class-shaped token,
and ``packing_group`` only for the caller-supplied ``I``/``II``/``III`` token.
Every public record carries ``record_source='caller_supplied_synthetic'``,
``regulatory_advice_provided=False``, ``classification_invented=False``,
``regulatory_validation_performed=False`` and ``external_calls=0``. No real
customers, prices, costs, licences or contacts are accepted or invented.

Public contract (stdlib only; synthetic/local use):
- Constants: ``DECLARATIONS_TABLE='pilot_dangerous_goods_declarations'``,
  ``EVENTS_TABLE='pilot_dangerous_goods_events'``,
  ``DECLARATION_ID_PREFIX='dgd_'``,
  ``DECLARATION_ID_PATTERN=r'^dgd_[0-9a-f]{24}$'``,
  ``STATUSES=('draft','declared','accepted','rejected','closed')``,
  ``LEGAL_TRANSITIONS={'draft':('declared',),
  'declared':('accepted','rejected'),'accepted':('closed',),
  'rejected':('closed',),'closed':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``PACKING_GROUPS=('I','II','III')``,
  ``DECLARATION_SOURCE='caller_supplied_synthetic'``,
  ``MAX_QUANTITY=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_DECLARATIONS_PER_TENANT=5000`` /
  ``HARD_MAX_DECLARATIONS_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotDangerousGoodsRegistry(path, *, now=None, id_generator=None,
  max_declarations_per_tenant=5000)`` (aliases
  ``DangerousGoodsRegistry``/``PilotDangerousGoodsStore``/
  ``DangerousGoodsStore``) persists tables
  ``pilot_dangerous_goods_declarations`` and append-only
  ``pilot_dangerous_goods_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future coordinated wiring so existing backup/restore snapshots cover
  both tables without adding a database file. Declaration ids are generated
  ``dgd_<24 lowercase hex>`` by default or via optional deterministic
  ``id_generator(prefix)`` with bounded collision retry; optional explicit
  ``declaration_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, declaration_id)`` and the same ids/labels may exist
  independently in another tenant. Schema has no customer, contact, email,
  phone, address, price, cost, currency, licence, authority, regulatory
  determination, free-text note or external-feed columns.
- ``create_declaration(tenant_id, *, consignment_label, un_number, un_class,
  packing_group, quantity, unit, packaging_label, actor=None, at=None,
  declaration_id=None, **extra)`` validates clean bounded tenant, non-empty
  bounded UTF-8/control-free/secret/PII-free ``consignment_label`` and
  ``packaging_label`` (trimmed display; NFKC/whitespace/casefold key for
  filtering), caller-supplied ``un_number`` (optional ``UN`` prefix plus
  exactly four digits, canonical ``UN####``; format only), caller-supplied
  ``un_class`` (single digit 1-9 optionally dot plus one digit, e.g. ``9`` or
  ``2.1``; format only, never derived), caller-supplied ``packing_group``
  (``I``/``II``/``III``, case-normalized; never derived), strictly positive
  bounded plain decimal ``quantity`` (Decimal/int/finite float/plain string
  canonical plain string, <=``10**9``, <=6 fractional decimal places),
  caller-supplied bounded short ``unit`` label (no whitespace, <=16 chars),
  actor (default ``system``; secret-like text stored ``[REDACTED]``),
  injected clock or explicit aware ``at`` normalized UTC microseconds, and
  bounded per-tenant declaration count. Extra keyword fields (customer,
  contact, email, phone, price, cost, currency, licence, authority,
  regulatory advice/classification/etc.) are rejected with fixed secret-free
  ``'Unsupported fields are not accepted'``. Creates an immutable ``draft``
  revision 1 with ``created_by``/``created_at``, ``updated_by``/``updated_at``
  and initial ``status_changed_by``/``status_changed_at`` metadata, and one
  ``created`` event atomically; duplicate explicit id raises
  ``DangerousGoodsConflictError('Dangerous goods declaration already
  exists')``; failures write neither record nor event.
- ``update_status(tenant_id, declaration_id, status, *, actor=None, at=None,
  **extra)`` plus convenience wrappers ``declare_declaration`` (alias
  ``declare``), ``accept_declaration`` (alias ``accept``),
  ``reject_declaration`` (alias ``reject``) and ``close_declaration`` validate
  target status/actor/time and apply ONLY legal own-tenant
  transitions: ``draft -> declared``, ``declared -> accepted`` or
  ``declared -> rejected``, ``accepted -> closed`` or ``rejected -> closed``;
  ``closed`` is terminal and same-status/other transitions raise fixed
  ``DangerousGoodsStateError('Invalid dangerous goods declaration status
  transition from ... to ...')`` with no mutation. Status-change time must not
  precede the stored ``status_changed_at`` (fixed state error) and must be
  aware/normalized UTC microseconds. Legal transitions increment revision,
  update updated/status-change metadata and the matching declared/accepted/
  rejected/closed timestamp while preserving earlier timestamps, and append
  one ``status_changed`` event atomically. Missing/foreign ids raise generic
  ``DangerousGoodsNotFoundError('Dangerous goods declaration not found')``.
  SQLite triggers retain declaration rows (block DELETE), protect immutable
  identity/labels/UN/class/packing-group/quantity/unit/packaging/created
  fields, require revision to increase by exactly one and updated_at not to
  decrease, restrict status updates to legal transitions, and block event
  UPDATE/DELETE.
- ``get_declaration(tenant_id, declaration_id)`` returns own-tenant public
  declaration metadata or ``None`` for missing/foreign ids.
  ``list_declarations(tenant_id, *, status=None, consignment_label=None,
  un_number=None, un_class=None, packing_group=None, packaging_label=None,
  limit=200, offset=0)`` returns ``{'items','count'}`` ordered
  deterministically ``created_at DESC, declaration_id ASC`` with validated
  optional filters and strict bounded pagination (limit 1..500, offset
  0..100000). Public keys: ``declaration_id``, ``tenant_id``,
  ``consignment_label``, ``un_number``, ``un_class``, ``packing_group``,
  ``quantity``, ``unit``, ``packaging_label``, ``status``, ``is_draft``,
  ``is_declared``, ``is_accepted``, ``is_rejected``, ``is_closed``,
  ``revision``, ``created_by``, ``created_at``, ``updated_by``,
  ``updated_at``, ``status_changed_by``, ``status_changed_at``,
  ``declared_at``, ``accepted_at``, ``rejected_at``, ``closed_at``,
  ``record_source``, ``regulatory_advice_provided``,
  ``classification_invented``, ``regulatory_validation_performed`` and
  ``external_calls``.
- ``list_events(tenant_id, *, declaration_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only audit events with fixed keys ``event_id``,
  ``tenant_id``, ``declaration_id``, ``action``, ``actor``, ``at``,
  ``detail`` (structural snapshot/transition detail only) and strict bounded
  pagination.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/UN/class values may exist independently across tenants;
  foreign/missing reads return None/empty/generic not-found. All validation/
  secret/PII/notfound/conflict/state/limit/storage/clock/id-generator errors
  are fixed secret-free messages with status/code attributes and never echo
  raw inputs, labels, ids, secrets, contact data or paths. Injected clock
  accepts aware datetime/ISO-8601/epoch seconds normalized UTC microseconds;
  naive/non-finite/raising clocks fail closed. No logging, network, email,
  webhook, authority enquiry, provider, deployment or external calls exist.
  Synthetic data only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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

DECLARATIONS_TABLE = 'pilot_dangerous_goods_declarations'
EVENTS_TABLE = 'pilot_dangerous_goods_events'
DECLARATION_ID_PREFIX = 'dgd_'
DECLARATION_ID_BYTES = 12
DECLARATION_ID_PATTERN = r'^dgd_[0-9a-f]{24}$'
_DECLARATION_ID_RE = re.compile(DECLARATION_ID_PATTERN)
STATUSES = ('draft', 'declared', 'accepted', 'rejected', 'closed')
LEGAL_TRANSITIONS = {
    'draft': ('declared',),
    'declared': ('accepted', 'rejected'),
    'accepted': ('closed',),
    'rejected': ('closed',),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
PACKING_GROUPS = ('I', 'II', 'III')
DECLARATION_SOURCE = 'caller_supplied_synthetic'
MAX_QUANTITY = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_DECLARATIONS_PER_TENANT = 5000
HARD_MAX_DECLARATIONS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_UNIT_CHARS = 16
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_UN_CLASS_RE = re.compile(r'^[1-9](?:\.[0-9])?$')
_UNIT_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.:/-]{0,15}$')
_UN_NUMBER_DIGITS_RE = re.compile(r'^[0-9]{4}$')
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
CREATE TABLE IF NOT EXISTS {DECLARATIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    declaration_id TEXT NOT NULL,
    consignment_label TEXT NOT NULL,
    consignment_key TEXT NOT NULL,
    un_number TEXT NOT NULL,
    un_class TEXT NOT NULL,
    packing_group TEXT NOT NULL CHECK(packing_group IN ('I','II','III')),
    quantity TEXT NOT NULL,
    unit TEXT NOT NULL,
    packaging_label TEXT NOT NULL,
    packaging_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'draft','declared','accepted','rejected','closed')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    declared_at TEXT,
    accepted_at TEXT,
    rejected_at TEXT,
    closed_at TEXT,
    PRIMARY KEY(tenant_id, declaration_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_dg_declarations_tenant_created
    ON {DECLARATIONS_TABLE}(tenant_id, created_at DESC, declaration_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_dg_declarations_tenant_status
    ON {DECLARATIONS_TABLE}(tenant_id, status, created_at DESC, declaration_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    declaration_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_dg_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_dg_declarations_no_delete
    BEFORE DELETE ON {DECLARATIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dangerous goods declarations are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dg_declarations_immutable
    BEFORE UPDATE ON {DECLARATIONS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.declaration_id IS NOT OLD.declaration_id
      OR NEW.consignment_label IS NOT OLD.consignment_label
      OR NEW.consignment_key IS NOT OLD.consignment_key
      OR NEW.un_number IS NOT OLD.un_number
      OR NEW.un_class IS NOT OLD.un_class
      OR NEW.packing_group IS NOT OLD.packing_group
      OR NEW.quantity IS NOT OLD.quantity
      OR NEW.unit IS NOT OLD.unit
      OR NEW.packaging_label IS NOT OLD.packaging_label
      OR NEW.packaging_key IS NOT OLD.packaging_key
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision != OLD.revision + 1
      OR NEW.updated_at < OLD.updated_at
      OR NEW.status_changed_at IS NULL
      OR NEW.status_changed_at < OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot dangerous goods declaration immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dg_declarations_status_transition
    BEFORE UPDATE OF status ON {DECLARATIONS_TABLE}
    WHEN NOT (
        (OLD.status = 'draft' AND NEW.status = 'declared')
        OR (OLD.status = 'declared'
            AND NEW.status IN ('accepted','rejected'))
        OR (OLD.status IN ('accepted','rejected') AND NEW.status = 'closed')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot dangerous goods declaration invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dg_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dangerous goods declaration events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_dg_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot dangerous goods declaration events are append-only'); END;
"""


class DangerousGoodsError(ValueError):
    """Fixed, secret-free dangerous-goods declaration error base."""

    status = 400
    code = 'dangerous_goods_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class DangerousGoodsValidationError(DangerousGoodsError):
    status = 422
    code = 'dangerous_goods_validation_error'


class DangerousGoodsSecretError(DangerousGoodsValidationError):
    code = 'dangerous_goods_secret_error'


class DangerousGoodsNotFoundError(DangerousGoodsError):
    status = 404
    code = 'dangerous_goods_not_found'


class DangerousGoodsConflictError(DangerousGoodsError):
    status = 409
    code = 'dangerous_goods_conflict'


class DangerousGoodsStateError(DangerousGoodsError):
    status = 409
    code = 'dangerous_goods_state_error'


class DangerousGoodsLimitError(DangerousGoodsError):
    status = 409
    code = 'dangerous_goods_limit_reached'


class DangerousGoodsStorageError(DangerousGoodsError):
    status = 503
    code = 'dangerous_goods_storage_unavailable'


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
        raise DangerousGoodsValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise DangerousGoodsSecretError(
            'tenant_id must not contain secret-like values')
    if _contains_pii(tenant_id):
        raise DangerousGoodsValidationError(
            'tenant_id must not contain personal or contact data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise DangerousGoodsValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise DangerousGoodsValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise DangerousGoodsValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise DangerousGoodsValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise DangerousGoodsSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise DangerousGoodsValidationError(
            label + ' must not contain personal or contact data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise DangerousGoodsValidationError(label + ' is invalid')
    return cleaned, key


def _clean_declaration_id(value):
    if (not isinstance(value, str)
            or _DECLARATION_ID_RE.fullmatch(value) is None):
        raise DangerousGoodsValidationError('declaration_id is invalid')
    return value


def _clean_un_number(value):
    if not isinstance(value, str):
        raise DangerousGoodsValidationError('un_number is invalid')
    if not value or value != value.strip() or len(value) > 6:
        raise DangerousGoodsValidationError('un_number is invalid')
    if _SECRET_TEXT.search(value):
        raise DangerousGoodsSecretError(
            'un_number must not contain secret-like values')
    raw = value.upper()
    digits = raw[2:] if raw.startswith('UN') else raw
    if _UN_NUMBER_DIGITS_RE.fullmatch(digits) is None:
        raise DangerousGoodsValidationError(
            'un_number must be four digits with optional UN prefix')
    return 'UN' + digits


def _clean_un_class(value):
    if (not isinstance(value, str)
            or _UN_CLASS_RE.fullmatch(value) is None):
        raise DangerousGoodsValidationError('un_class is invalid')
    if _SECRET_TEXT.search(value):
        raise DangerousGoodsSecretError(
            'un_class must not contain secret-like values')
    return value


def _clean_packing_group(value):
    if (not isinstance(value, str) or not value
            or value != value.strip() or len(value) > 3):
        raise DangerousGoodsValidationError(
            'packing_group must be one of: ' + ', '.join(PACKING_GROUPS))
    normalized = value.upper()
    if normalized not in PACKING_GROUPS:
        raise DangerousGoodsValidationError(
            'packing_group must be one of: ' + ', '.join(PACKING_GROUPS))
    if _SECRET_TEXT.search(normalized):
        raise DangerousGoodsSecretError(
            'packing_group must not contain secret-like values')
    return normalized


def _clean_unit(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_UNIT_CHARS
            or _UNIT_RE.fullmatch(value) is None):
        raise DangerousGoodsValidationError('unit is invalid')
    if _SECRET_TEXT.search(value):
        raise DangerousGoodsSecretError(
            'unit must not contain secret-like values')
    if _contains_pii(value):
        raise DangerousGoodsValidationError(
            'unit must not contain personal or contact data')
    return value


def _canonical_decimal(value, label, max_value):
    if isinstance(value, bool) or value is None:
        raise DangerousGoodsValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise DangerousGoodsValidationError(
                label + ' must be a finite bounded decimal')
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise DangerousGoodsValidationError(
                label + ' must be a finite bounded decimal') from None
    elif isinstance(value, str):
        if (not value or value != value.strip() or len(value) > 80
                or _DECIMAL_RE.fullmatch(value) is None):
            raise DangerousGoodsValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise DangerousGoodsValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise DangerousGoodsValidationError(
            label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise DangerousGoodsValidationError(
            label + ' must be a finite bounded decimal')
    if parsed <= 0:
        raise DangerousGoodsValidationError(
            label + ' must be a positive bounded decimal')
    if parsed > max_value:
        raise DangerousGoodsValidationError(
            label + ' exceeds the configured bound')
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    if '.' in text and len(text.split('.', 1)[1]) > MAX_DECIMAL_PLACES:
        raise DangerousGoodsValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    if Decimal(text) <= 0:
        raise DangerousGoodsValidationError(
            label + ' must be a positive bounded decimal')
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise DangerousGoodsValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise DangerousGoodsValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DangerousGoodsValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    if _contains_pii(cleaned):
        raise DangerousGoodsValidationError(
            'actor must not contain personal or contact data')
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise DangerousGoodsValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DangerousGoodsValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DangerousGoodsValidationError(label) from None
    else:
        raise DangerousGoodsValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DangerousGoodsValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DangerousGoodsValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DangerousGoodsValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DangerousGoodsValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise DangerousGoodsValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise DangerousGoodsValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotDangerousGoodsRegistry:
    """Private SQLite-backed tenant dangerous-goods declaration registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_declarations_per_tenant=
                 DEFAULT_MAX_DECLARATIONS_PER_TENANT):
        if now is not None and not callable(now):
            raise DangerousGoodsValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise DangerousGoodsValidationError(
                'id_generator must be callable')
        if (type(max_declarations_per_tenant) is not int
                or not 1 <= max_declarations_per_tenant
                <= HARD_MAX_DECLARATIONS_PER_TENANT):
            raise DangerousGoodsValidationError(
                'max_declarations_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_DECLARATIONS_PER_TENANT}')
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise DangerousGoodsValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_declarations_per_tenant = max_declarations_per_tenant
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
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable') from None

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
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable')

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
            raise DangerousGoodsValidationError(
                'Dangerous goods registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Dangerous goods registry clock is invalid')
        except DangerousGoodsValidationError:
            raise DangerousGoodsValidationError(
                'Dangerous goods registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    @staticmethod
    def _fetch_locked(db, tenant_id, declaration_id):
        try:
            return db.execute(
                'SELECT * FROM ' + DECLARATIONS_TABLE +
                ' WHERE tenant_id=? AND declaration_id=?',
                (tenant_id, declaration_id)).fetchone()
        except sqlite3.Error:
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable') from None

    @staticmethod
    def _parse_stored_instant(value):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable') from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable')
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _public(row):
        status = row['status']
        if status not in STATUSES:
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable')
        return {
            'declaration_id': row['declaration_id'],
            'tenant_id': row['tenant_id'],
            'consignment_label': row['consignment_label'],
            'un_number': row['un_number'],
            'un_class': row['un_class'],
            'packing_group': row['packing_group'],
            'quantity': row['quantity'],
            'unit': row['unit'],
            'packaging_label': row['packaging_label'],
            'status': status,
            'is_draft': status == 'draft',
            'is_declared': status == 'declared',
            'is_accepted': status == 'accepted',
            'is_rejected': status == 'rejected',
            'is_closed': status == 'closed',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'declared_at': row['declared_at'],
            'accepted_at': row['accepted_at'],
            'rejected_at': row['rejected_at'],
            'closed_at': row['closed_at'],
            'record_source': DECLARATION_SOURCE,
            'regulatory_advice_provided': False,
            'classification_invented': False,
            'regulatory_validation_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'declaration_id': row['declaration_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _append_event_locked(db, tenant_id, declaration_id, action, actor,
                             at, detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,declaration_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, declaration_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise DangerousGoodsStorageError(
                'Dangerous goods registry storage unavailable') from None

    def _new_id(self):
        if self._id_generator is None:
            return DECLARATION_ID_PREFIX + secrets.token_hex(
                DECLARATION_ID_BYTES)
        try:
            candidate = self._id_generator(DECLARATION_ID_PREFIX)
        except Exception:
            raise DangerousGoodsValidationError(
                'Dangerous goods declaration id generator is invalid') from None
        if (not isinstance(candidate, str)
                or _DECLARATION_ID_RE.fullmatch(candidate) is None):
            raise DangerousGoodsValidationError(
                'Dangerous goods declaration id generator is invalid')
        return candidate

    def create_declaration(self, tenant_id, *, consignment_label, un_number,
                           un_class, packing_group, quantity, unit,
                           packaging_label, actor=None, at=None,
                           declaration_id=None, **extra):
        """Create one immutable own-tenant draft dangerous-goods declaration."""
        if extra:
            raise DangerousGoodsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        consignment_label, consignment_key = _clean_label(
            consignment_label, 'consignment_label')
        un_number = _clean_un_number(un_number)
        un_class = _clean_un_class(un_class)
        packing_group = _clean_packing_group(packing_group)
        quantity = _canonical_decimal(quantity, 'quantity', MAX_QUANTITY)
        unit = _clean_unit(unit)
        packaging_label, packaging_key = _clean_label(
            packaging_label, 'packaging_label')
        actor = _clean_actor(actor)
        explicit_id = declaration_id is not None
        if explicit_id:
            declaration_id = _clean_declaration_id(declaration_id)
        detail = {
            'consignment_label': consignment_label,
            'un_number': un_number,
            'un_class': un_class,
            'packing_group': packing_group,
            'quantity': quantity,
            'unit': unit,
            'packaging_label': packaging_label,
            'status': 'draft',
            'revision': 1,
        }
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = (declaration_id if explicit_id
                                 else self._new_id())
                    try:
                        self._db.execute('BEGIN IMMEDIATE')
                        existing = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        if existing is not None:
                            self._db.rollback()
                            if explicit_id:
                                raise DangerousGoodsConflictError(
                                    'Dangerous goods declaration already '
                                    'exists')
                            continue
                        count = self._db.execute(
                            'SELECT COUNT(*) FROM ' + DECLARATIONS_TABLE +
                            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                        if int(count) >= self.max_declarations_per_tenant:
                            self._db.rollback()
                            raise DangerousGoodsLimitError(
                                'Dangerous goods declaration limit reached')
                        self._db.execute(
                            'INSERT INTO ' + DECLARATIONS_TABLE +
                            '(tenant_id,declaration_id,consignment_label,'
                            'consignment_key,un_number,un_class,packing_group,'
                            'quantity,unit,packaging_label,packaging_key,'
                            'status,revision,created_by,created_at,updated_by,'
                            'updated_at,status_changed_by,status_changed_at,'
                            'declared_at,accepted_at,rejected_at,closed_at)'
                            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                            'NULL,NULL,NULL,NULL)',
                            (tenant_id, candidate, consignment_label,
                             consignment_key, un_number, un_class,
                             packing_group, quantity, unit, packaging_label,
                             packaging_key, 'draft', 1, actor, at_iso, actor,
                             at_iso, actor, at_iso))
                        self._append_event_locked(
                            self._db, tenant_id, candidate, 'created', actor,
                            at_iso, detail)
                        row = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        self._db.commit()
                        return self._public(row)
                    except sqlite3.IntegrityError:
                        self._rollback_quietly()
                        if explicit_id:
                            raise DangerousGoodsConflictError(
                                'Dangerous goods declaration already '
                                'exists') from None
                        continue
                    except sqlite3.Error:
                        self._rollback_quietly()
                        raise DangerousGoodsStorageError(
                            'Dangerous goods registry storage unavailable'
                        ) from None
                    except DangerousGoodsError:
                        self._rollback_quietly()
                        raise
                raise DangerousGoodsStorageError(
                    'Could not allocate dangerous goods declaration id')
            except DangerousGoodsError:
                self._rollback_quietly()
                raise

    def get_declaration(self, tenant_id, declaration_id):
        """Return own-tenant public declaration metadata or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        declaration_id = _clean_declaration_id(declaration_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, declaration_id)
            return None if row is None else self._public(row)

    def update_status(self, tenant_id, declaration_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append an audit event."""
        if extra:
            raise DangerousGoodsValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        declaration_id = _clean_declaration_id(declaration_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(
                    self._db, tenant_id, declaration_id)
                if row is None:
                    self._db.rollback()
                    raise DangerousGoodsNotFoundError(
                        'Dangerous goods declaration not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    self._db.rollback()
                    raise DangerousGoodsStateError(
                        'Invalid dangerous goods declaration status '
                        f'transition from {old_status} to {new_status}')
                previous = self._parse_stored_instant(row['status_changed_at'])
                if moment < previous:
                    self._db.rollback()
                    raise DangerousGoodsStateError(
                        'Status change time cannot precede the previous '
                        'status timestamp')
                revision = int(row['revision']) + 1
                declared_at = (
                    at_iso if new_status == 'declared'
                    else row['declared_at'])
                accepted_at = (
                    at_iso if new_status == 'accepted'
                    else row['accepted_at'])
                rejected_at = (
                    at_iso if new_status == 'rejected'
                    else row['rejected_at'])
                closed_at = (
                    at_iso if new_status == 'closed'
                    else row['closed_at'])
                cursor = self._db.execute(
                    'UPDATE ' + DECLARATIONS_TABLE +
                    ' SET status=?, revision=?, updated_at=?, updated_by=?,'
                    ' status_changed_at=?, status_changed_by=?, declared_at=?,'
                    ' accepted_at=?, rejected_at=?, closed_at=?'
                    ' WHERE tenant_id=? AND declaration_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso, actor,
                     declared_at, accepted_at, rejected_at, closed_at,
                     tenant_id, declaration_id, old_status))
                if cursor.rowcount != 1:
                    raise DangerousGoodsStorageError(
                        'Dangerous goods registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, declaration_id, 'status_changed',
                    actor, at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, declaration_id)
                if updated is None:
                    raise DangerousGoodsStorageError(
                        'Dangerous goods registry storage unavailable')
                self._db.commit()
                return self._public(updated)
            except DangerousGoodsError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DangerousGoodsStorageError(
                    'Dangerous goods registry storage unavailable') from None

    def declare_declaration(self, tenant_id, declaration_id, *, actor=None,
                            at=None, **extra):
        return self.update_status(
            tenant_id, declaration_id, 'declared', actor=actor, at=at,
            **extra)

    def accept_declaration(self, tenant_id, declaration_id, *, actor=None,
                           at=None, **extra):
        return self.update_status(
            tenant_id, declaration_id, 'accepted', actor=actor, at=at,
            **extra)

    def reject_declaration(self, tenant_id, declaration_id, *, actor=None,
                           at=None, **extra):
        return self.update_status(
            tenant_id, declaration_id, 'rejected', actor=actor, at=at,
            **extra)

    def close_declaration(self, tenant_id, declaration_id, *, actor=None,
                          at=None, **extra):
        return self.update_status(
            tenant_id, declaration_id, 'closed', actor=actor, at=at,
            **extra)

    declare = declare_declaration
    accept = accept_declaration
    reject = reject_declaration

    def list_declarations(self, tenant_id, *, status=None,
                          consignment_label=None, un_number=None,
                          un_class=None, packing_group=None,
                          packaging_label=None, limit=DEFAULT_LIST_LIMIT,
                          offset=0):
        """List own-tenant declarations newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        consignment_key = None
        if consignment_label is not None:
            _display, consignment_key = _clean_label(
                consignment_label, 'consignment_label')
        if un_number is not None:
            un_number = _clean_un_number(un_number)
        if un_class is not None:
            un_class = _clean_un_class(un_class)
        if packing_group is not None:
            packing_group = _clean_packing_group(packing_group)
        packaging_key = None
        if packaging_label is not None:
            _display, packaging_key = _clean_label(
                packaging_label, 'packaging_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('consignment_key', consignment_key),
                ('un_number', un_number),
                ('un_class', un_class),
                ('packing_group', packing_group),
                ('packaging_key', packaging_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + DECLARATIONS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, declaration_id ASC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise DangerousGoodsStorageError(
                    'Dangerous goods registry storage unavailable') from None
            return {'items': [self._public(row) for row in rows],
                    'count': len(rows)}

    def list_events(self, tenant_id, *, declaration_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only declaration audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if declaration_id is not None:
            declaration_id = _clean_declaration_id(declaration_id)
        if action is not None:
            action = _clean_action_filter(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if declaration_id is not None:
            clauses.append('declaration_id=?')
            params.append(declaration_id)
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
                raise DangerousGoodsStorageError(
                    'Dangerous goods registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


DangerousGoodsRegistry = PilotDangerousGoodsRegistry
PilotDangerousGoodsStore = PilotDangerousGoodsRegistry
DangerousGoodsStore = PilotDangerousGoodsRegistry

__all__ = [
    'DECLARATIONS_TABLE',
    'DECLARATION_ID_BYTES',
    'DECLARATION_ID_PATTERN',
    'DECLARATION_ID_PREFIX',
    'DECLARATION_SOURCE',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_DECLARATIONS_PER_TENANT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_DECLARATIONS_PER_TENANT',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_DECIMAL_PLACES',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_QUANTITY',
    'MAX_TENANT_ID_LENGTH',
    'MAX_UNIT_CHARS',
    'PACKING_GROUPS',
    'PilotDangerousGoodsRegistry',
    'REDACTED',
    'STATUSES',
    'DangerousGoodsConflictError',
    'DangerousGoodsError',
    'DangerousGoodsLimitError',
    'DangerousGoodsNotFoundError',
    'DangerousGoodsRegistry',
    'DangerousGoodsSecretError',
    'DangerousGoodsStateError',
    'DangerousGoodsStorageError',
    'DangerousGoodsStore',
    'DangerousGoodsValidationError',
    'PilotDangerousGoodsStore',
]

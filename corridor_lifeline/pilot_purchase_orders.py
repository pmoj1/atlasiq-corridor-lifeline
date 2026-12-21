"""Tenant-scoped pilot fuel purchase-order registry backend (A359, stdlib only).

Audit of existing supplier/contract/delivery/fuel code before this module
(2026-12-21):
- ``pilot_supplier_registry.py`` (A351) stores tenant-scoped fuel supplier
  directory records (name, service-area allowlist, contact role labels only,
  daily capacity, active/suspended lifecycle, history). It has no purchase
  orders, ordered/received litres, approval/receipt lifecycle, requested
  delivery dates, per-tenant create/receipt idempotency or overdue detection.
- ``pilot_contracts.py`` (A354) stores contract term/renewal/draft-active-
  terminated metadata and document-reference labels; it has no order quantities,
  delivery dates, partial receipts or purchase-order lifecycle. Supplier and
  contract labels on purchase orders are safe caller-supplied labels only, not
  duplicated registries or unchecked cross-store foreign keys.
- ``pilot_delivery_confirmations.py`` (A347) records one-off delivery
  expectation/confirmation/variance/timing rows; ``pilot_delivery_windows.py``
  (A352) schedules recurring site delivery windows; ``fuel_ingestion.py`` /
  ``pilot_options.py`` handle reading-level delivery fields and runway. None
  records purchase orders, ordered/received litre balances, approvals or partial
  receipt over-delivery protection.
- ``pilot_usage_metering.py`` (A307), ``pilot_billing_ledger.py`` (A355),
  ``pilot_legal_holds.py``, ``pilot_data.py`` and other tenant registries cover
  other domains. Repo-wide audit found no pilot purchase-order registry or
  receipt-balance capability. This module therefore adds ONE standalone backend
  module + tests without editing ``mining_server.py``, ``scripts/atlasiq`` or
  any other lane's files and with no prices, costs, currencies, customers or
  commercial commitments.

Public contract (stdlib only; synthetic/local use):
- Constants: ``ORDER_ID_PREFIX='po_'``, ``RECEIPT_ID_PREFIX='rcp_'``,
  ``ORDER_STATUSES=('draft','approved','partially_received','received',
  'cancelled')``, ``EVENT_ACTIONS=('created','approved','receipt_recorded',
  'cancelled')``, ``DEFAULT_MAX_ORDERS_PER_TENANT=1000``,
  ``HARD_MAX_ORDERS_PER_TENANT=10000``, ``MAX_LITRES=1_000_000_000``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``.
- ``PilotPurchaseOrderStore(path, *, now=None, id_generator=None,
  max_orders_per_tenant=1000)`` (aliases ``PurchaseOrderRegistry``,
  ``PurchaseOrderStore``) persists records in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path for
  future wiring so existing backup sets include all three tables without a new
  database file. Optional ``id_generator(prefix)`` produces deterministic
  ``po_``/``rcp_`` ids with bounded collision retry; ids are scoped by
  ``(tenant_id, order_id)`` / ``(tenant_id, receipt_id)`` so the same id may
  exist independently in another tenant.
- Tables: ``pilot_purchase_orders`` stores tenant/order id, safe bounded
  ``supplier_label`` and ``contract_label`` (labels only; no supplier/contract
  registry duplication or contact details), positive integer
  ``litres_ordered``, non-negative integer ``litres_received <= litres_ordered``,
  requested delivery date (canonical ``YYYY-MM-DD``), lifecycle status,
  optional per-tenant order-create ``idempotency_key`` (partial unique index),
  monotonic revision and UTC created/updated/approved/cancelled metadata.
  ``pilot_purchase_order_receipts`` is an append-only receipt ledger with
  tenant/receipt/order ids, positive integer ``litres_received``, actor,
  timestamp, optional per-tenant receipt ``idempotency_key`` (partial unique
  index) and resulting order status; UPDATE/DELETE triggers abort.
  ``pilot_purchase_order_events`` is an append-only chronological audit table
  (UPDATE/DELETE triggers abort) with tenant/order/action/actor/at and safe
  structural JSON detail. SQLite triggers reject order DELETE, protect
  immutable order identity/create fields and revision decreases, reject
  received-litre decreases, and allow only valid lifecycle status transitions.
  Schema contains no price, cost, currency, customer, contact, email, phone,
  address, secret, token, password or free-text note columns.
- ``create_order(tenant_id, *, supplier_label, contract_label, litres_ordered,
  requested_delivery_date, idempotency_key=None, actor=None, at=None)``
  validates clean bounded tenant, non-empty trimmed UTF-8/control-free/
  secret-free supplier and contract labels, strict positive integer ordered
  litres up to ``MAX_LITRES`` (never bool/float/string), valid calendar
  requested delivery date (``date`` or strict ``YYYY-MM-DD``), optional bounded
  safe ``idempotency_key``, actor (default ``system``; secret-like text stored
  ``[REDACTED]``), and injected clock or explicit aware ``at``. It creates a
  ``draft`` order with zero received litres at revision 1, checks order-create
  idempotency and bounded per-tenant order count atomically, and appends a
  ``created`` audit event; validation/limit/conflict failures write nothing.
  Replaying the same tenant ``idempotency_key`` with identical immutable create
  fields returns the existing order's current public record with no new order,
  event or mutation; reusing it with any different payload raises generic
  ``PurchaseOrderConflictError('Idempotency key already used for a different
  order request')``. Keys are tenant-scoped (same key in another tenant is
  independent). Extra keyword fields (price/cost/customer/contact etc.) are
  rejected with a fixed secret-free error.
- ``approve_order(tenant_id, order_id, *, actor=None, at=None)`` transitions an
  own-tenant ``draft`` order to ``approved``, increments revision, records
  approved metadata and appends an ``approved`` event. ``cancel_order(...,
  reason=None)`` cancels only own-tenant ``draft``/``approved`` orders before
  any receipt, increments revision, records cancelled metadata/reason and
  appends a ``cancelled`` event; already-cancelled, received or partially
  received orders raise clear fixed ``PurchaseOrderStateError`` messages and
  never mutate. ``record_receipt(tenant_id, order_id, litres_received, *,
  actor=None, at=None, idempotency_key=None)`` accepts a strict positive
  integer receipt only for an own-tenant ``approved``/``partially_received``
  order, atomically appends a receipt row, increments ``litres_received`` and
  revision, sets status ``partially_received`` while below ordered litres or
  ``received`` at exact equality, and appends a ``receipt_recorded`` event.
  A receipt that would exceed ordered litres raises
  ``PurchaseOrderReceiptExceededError('Receipt would exceed ordered litres')``
  with no partial write/receipt/event; draft/cancelled/received orders raise
  clear state errors. Repeat receipt with the same tenant idempotency key,
  order and litres returns the current order record with no duplicate receipt,
  balance change or event; reusing the key for another order/litre amount
  conflicts generically. Create and receipt idempotency keys are per-tenant
  per-operation scopes (documented; same key string may be used once for a
  create and once for a receipt).
- Reads use the injected clock or explicit aware ``at``: ``get_order(tenant_id,
  order_id, *, at=None)`` returns own-tenant public metadata or ``None`` for
  missing/foreign ids; ``list_orders(tenant_id, *, status=None,
  supplier_label=None, contract_label=None, overdue=None, limit=200,
  offset=0, at=None)`` returns own-tenant records sorted deterministically by
  requested delivery date then order id with validated filters and strict
  pagination. Public order fields are tenant/order ids, supplier/contract
  labels, ordered/received/remaining integer litres, requested delivery date,
  status, revision, idempotency key, created/updated/approved/cancelled
  metadata, computed ``is_overdue``/``overdue_days``/``evaluated_at`` and
  ``external_calls=0``. ``is_overdue`` is true only for
  ``approved``/``partially_received`` orders with remaining litres when the
  current UTC date is strictly after the requested delivery date; exact
  requested date is not overdue, and draft/received/cancelled orders are never
  overdue. No background mutation occurs; overdue is computed on each read.
- ``list_receipts(tenant_id, order_id=None, *, limit=200, offset=0)`` returns
  own-tenant append-only receipt rows chronologically; ``list_history``/
  ``list_audit(tenant_id, order_id=None, *, action=None, limit=200, offset=0)``
  return own-tenant chronological audit rows with optional order/action filters
  and strict pagination. ``list_receipts`` for a missing/foreign order id
  returns empty; mutations for missing/foreign orders raise generic
  ``PurchaseOrderNotFoundError('Purchase order not found')`` without mutation.
- All validation/secret/conflict/state/receipt-exceeded/notfound/limit/storage
  errors are fixed secret-free messages with status/code attributes and never
  echo raw inputs, labels, ids, keys, reasons or paths. No network, email,
  supplier/buyer contact, procurement sending, payment, provider, deployment,
  background-thread or external action occurs; amounts are integer litres
  only, with no price/cost/currency/customer fields or invented commitments.
  Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

from .tenant_auth import prepare_private_sqlite

ORDERS_TABLE = 'pilot_purchase_orders'
RECEIPTS_TABLE = 'pilot_purchase_order_receipts'
EVENTS_TABLE = 'pilot_purchase_order_events'
ORDER_ID_PREFIX = 'po_'
RECEIPT_ID_PREFIX = 'rcp_'
ORDER_ID_PATTERN = r'^po_[0-9a-f]{24}$'
RECEIPT_ID_PATTERN = r'^rcp_[0-9a-f]{24}$'
_ORDER_ID_RE = re.compile(ORDER_ID_PATTERN)
_RECEIPT_ID_RE = re.compile(RECEIPT_ID_PATTERN)
ORDER_STATUSES = (
    'draft', 'approved', 'partially_received', 'received', 'cancelled',
)
EVENT_ACTIONS = ('created', 'approved', 'receipt_recorded', 'cancelled')
DEFAULT_MAX_ORDERS_PER_TENANT = 1000
HARD_MAX_ORDERS_PER_TENANT = 10000
MAX_LITRES = 1_000_000_000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 120
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_IDEMPOTENCY_KEY_CHARS = 128
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_IDEMPOTENCY_KEY_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ORDERS_TABLE} (
    tenant_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    contract_label TEXT NOT NULL,
    litres_ordered INTEGER NOT NULL CHECK(litres_ordered >= 1),
    litres_received INTEGER NOT NULL CHECK(litres_received >= 0),
    requested_delivery_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'draft','approved','partially_received','received','cancelled')),
    idempotency_key TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_by TEXT,
    approved_at TEXT,
    cancelled_by TEXT,
    cancelled_at TEXT,
    PRIMARY KEY(tenant_id, order_id),
    CHECK(litres_received <= litres_ordered)
);
CREATE INDEX IF NOT EXISTS idx_pilot_purchase_orders_tenant_date
    ON {ORDERS_TABLE}(tenant_id, requested_delivery_date, order_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_purchase_orders_tenant_idem
    ON {ORDERS_TABLE}(tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS {RECEIPTS_TABLE} (
    tenant_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    litres_received INTEGER NOT NULL CHECK(litres_received >= 1),
    received_by TEXT NOT NULL,
    received_at TEXT NOT NULL,
    idempotency_key TEXT,
    order_status_after TEXT NOT NULL CHECK(order_status_after IN (
        'partially_received','received')),
    PRIMARY KEY(tenant_id, receipt_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_purchase_order_receipts_tenant_order
    ON {RECEIPTS_TABLE}(tenant_id, order_id, received_at, receipt_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_purchase_order_receipts_tenant_idem
    ON {RECEIPTS_TABLE}(tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','approved','receipt_recorded','cancelled')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_purchase_order_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_orders_no_delete
    BEFORE DELETE ON {ORDERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_orders_immutable
    BEFORE UPDATE ON {ORDERS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.order_id IS NOT OLD.order_id
      OR NEW.supplier_label IS NOT OLD.supplier_label
      OR NEW.contract_label IS NOT OLD.contract_label
      OR NEW.litres_ordered IS NOT OLD.litres_ordered
      OR NEW.requested_delivery_date IS NOT OLD.requested_delivery_date
      OR NEW.idempotency_key IS NOT OLD.idempotency_key
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_orders_received_monotone
    BEFORE UPDATE ON {ORDERS_TABLE}
    WHEN NEW.litres_received < OLD.litres_received
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order received litres cannot decrease'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_orders_transition
    BEFORE UPDATE OF status ON {ORDERS_TABLE}
    WHEN NOT (
        (OLD.status = 'draft' AND NEW.status IN ('draft','approved','cancelled'))
        OR (OLD.status = 'approved' AND NEW.status IN (
            'approved','partially_received','received','cancelled'))
        OR (OLD.status = 'partially_received' AND NEW.status IN (
            'partially_received','received'))
        OR (OLD.status = 'received' AND NEW.status = 'received')
        OR (OLD.status = 'cancelled' AND NEW.status = 'cancelled')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_order_receipts_no_update
    BEFORE UPDATE ON {RECEIPTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order receipts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_order_receipts_no_delete
    BEFORE DELETE ON {RECEIPTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order receipts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_order_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_purchase_order_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot purchase order events are append-only'); END;
"""


class PurchaseOrderError(ValueError):
    """Fixed, secret-free purchase-order error base."""

    status = 400
    code = 'purchase_order_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PurchaseOrderValidationError(PurchaseOrderError):
    status = 422
    code = 'purchase_order_validation_error'


class PurchaseOrderSecretError(PurchaseOrderValidationError):
    code = 'purchase_order_secret_error'


class PurchaseOrderNotFoundError(PurchaseOrderError):
    status = 404
    code = 'purchase_order_not_found'


class PurchaseOrderConflictError(PurchaseOrderError):
    status = 409
    code = 'purchase_order_conflict'


class PurchaseOrderStateError(PurchaseOrderError):
    status = 409
    code = 'purchase_order_state_error'


class PurchaseOrderReceiptExceededError(PurchaseOrderStateError):
    code = 'purchase_order_receipt_exceeded'


class PurchaseOrderLimitError(PurchaseOrderError):
    status = 409
    code = 'purchase_order_limit_reached'


class PurchaseOrderStorageError(PurchaseOrderError):
    status = 503
    code = 'purchase_order_storage_unavailable'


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
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise PurchaseOrderValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_order_id(order_id):
    if (not isinstance(order_id, str) or not order_id
            or len(order_id) > MAX_ID_LENGTH
            or order_id != order_id.strip()
            or _has_control(order_id)
            or _ORDER_ID_RE.fullmatch(order_id) is None):
        raise PurchaseOrderValidationError('Purchase order id is invalid')
    return order_id


def _clean_label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise PurchaseOrderValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise PurchaseOrderValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise PurchaseOrderValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise PurchaseOrderSecretError(
            f'{label} must not contain secret-like values')
    return cleaned


def _clean_positive_litres(value, label):
    message = (f'{label} must be a positive integer from 1 to '
               f'{MAX_LITRES}')
    if type(value) is not int or not 1 <= value <= MAX_LITRES:
        raise PurchaseOrderValidationError(message)
    return value


def _clean_idempotency_key(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not value
            or len(value) > MAX_IDEMPOTENCY_KEY_CHARS
            or _IDEMPOTENCY_KEY_RE.fullmatch(value) is None):
        raise PurchaseOrderValidationError('idempotency_key is invalid')
    if _SECRET_TEXT.search(value):
        raise PurchaseOrderSecretError(
            'idempotency_key must not contain secret-like values')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise PurchaseOrderValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise PurchaseOrderValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise PurchaseOrderValidationError('Reason is invalid')
    if _has_control(reason):
        raise PurchaseOrderValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise PurchaseOrderValidationError('Reason is invalid')
    return cleaned


def _clean_delivery_date(value):
    if isinstance(value, datetime):
        raise PurchaseOrderValidationError(
            'requested_delivery_date must be a valid YYYY-MM-DD date')
    if isinstance(value, date):
        return value.isoformat()
    if (not isinstance(value, str) or _DATE_RE.fullmatch(value) is None):
        raise PurchaseOrderValidationError(
            'requested_delivery_date must be a valid YYYY-MM-DD date')
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise PurchaseOrderValidationError(
            'requested_delivery_date must be a valid YYYY-MM-DD date') from None
    return parsed.isoformat()


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise PurchaseOrderValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise PurchaseOrderValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_overdue_filter(value):
    if value is not None and type(value) is not bool:
        raise PurchaseOrderValidationError('overdue must be a boolean')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise PurchaseOrderValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise PurchaseOrderValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise PurchaseOrderValidationError(label) from None
    else:
        raise PurchaseOrderValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PurchaseOrderValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotPurchaseOrderStore:
    """Private SQLite-backed tenant-scoped fuel purchase-order registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_orders_per_tenant=DEFAULT_MAX_ORDERS_PER_TENANT):
        if (type(max_orders_per_tenant) is not int
                or not 1 <= max_orders_per_tenant
                <= HARD_MAX_ORDERS_PER_TENANT):
            raise PurchaseOrderValidationError(
                'max_orders_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ORDERS_PER_TENANT}')
        if now is not None and not callable(now):
            raise PurchaseOrderValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise PurchaseOrderValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_orders_per_tenant = max_orders_per_tenant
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
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable') from None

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
            raise PurchaseOrderStorageError(
                'Purchase order storage is closed')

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
            raise PurchaseOrderValidationError(
                'Purchase order clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Purchase order clock is invalid')
        except PurchaseOrderValidationError:
            raise PurchaseOrderValidationError(
                'Purchase order clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_id_locked(self, tenant_id, *, prefix, pattern, table, column,
                       error_message):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = prefix + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(prefix)
                except Exception:
                    raise PurchaseOrderValidationError(
                        'Purchase order id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or pattern.fullmatch(candidate) is None):
                    raise PurchaseOrderValidationError(
                        'Purchase order id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {table}'
                f' WHERE tenant_id=? AND {column}=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise PurchaseOrderStorageError(error_message)

    @staticmethod
    def _overdue_fields(status, litres_ordered, litres_received,
                        requested_delivery_date, instant):
        try:
            requested = date.fromisoformat(requested_delivery_date)
        except (TypeError, ValueError):
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable') from None
        today = instant.date()
        is_overdue = (
            status in ('approved', 'partially_received')
            and litres_received < litres_ordered
            and today > requested)
        overdue_days = (today - requested).days if is_overdue else 0
        return is_overdue, overdue_days

    def _public_order(self, row, instant):
        litres_ordered = int(row['litres_ordered'])
        litres_received = int(row['litres_received'])
        is_overdue, overdue_days = self._overdue_fields(
            row['status'], litres_ordered, litres_received,
            row['requested_delivery_date'], instant)
        return {
            'tenant_id': row['tenant_id'],
            'order_id': row['order_id'],
            'supplier_label': row['supplier_label'],
            'contract_label': row['contract_label'],
            'litres_ordered': litres_ordered,
            'litres_received': litres_received,
            'remaining_litres': litres_ordered - litres_received,
            'requested_delivery_date': row['requested_delivery_date'],
            'status': row['status'],
            'is_overdue': is_overdue,
            'overdue_days': overdue_days,
            'evaluated_at': _iso(instant),
            'revision': int(row['revision']),
            'idempotency_key': row['idempotency_key'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'approved_by': row['approved_by'],
            'approved_at': row['approved_at'],
            'cancelled_by': row['cancelled_by'],
            'cancelled_at': row['cancelled_at'],
            'external_calls': 0,
        }

    @staticmethod
    def _public_receipt(row):
        return {
            'tenant_id': row['tenant_id'],
            'receipt_id': row['receipt_id'],
            'order_id': row['order_id'],
            'litres_received': int(row['litres_received']),
            'received_by': row['received_by'],
            'received_at': row['received_at'],
            'idempotency_key': row['idempotency_key'],
            'order_status_after': row['order_status_after'],
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable') from None
        if not isinstance(detail, dict):
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'order_id': row['order_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_order_locked(self, tenant_id, order_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {ORDERS_TABLE}'
                ' WHERE tenant_id=? AND order_id=?',
                (tenant_id, order_id)).fetchone()
        except sqlite3.Error:
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable') from None

    def _append_history_locked(self, tenant_id, order_id, action, actor, at,
                               detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError):
            raise PurchaseOrderStorageError(
                'Purchase order storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, order_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, order_id, action, actor, at, encoded))

    def create_order(self, tenant_id, *, supplier_label, contract_label,
                     litres_ordered, requested_delivery_date,
                     idempotency_key=None, actor=None, at=None, **extra):
        """Create one draft own-tenant fuel purchase order (idempotent by key)."""
        if extra:
            raise PurchaseOrderValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        supplier_label = _clean_label(supplier_label, 'Supplier label')
        contract_label = _clean_label(contract_label, 'Contract label')
        litres_ordered = _clean_positive_litres(
            litres_ordered, 'litres_ordered')
        requested_delivery_date = _clean_delivery_date(
            requested_delivery_date)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                if idempotency_key is not None:
                    existing = self._db.execute(
                        f'SELECT * FROM {ORDERS_TABLE}'
                        ' WHERE tenant_id=? AND idempotency_key=?',
                        (tenant_id, idempotency_key)).fetchone()
                    if existing is not None:
                        same_request = (
                            existing['supplier_label'] == supplier_label
                            and existing['contract_label'] == contract_label
                            and int(existing['litres_ordered'])
                            == litres_ordered
                            and existing['requested_delivery_date']
                            == requested_delivery_date)
                        self._rollback_quietly()
                        if not same_request:
                            raise PurchaseOrderConflictError(
                                'Idempotency key already used for a '
                                'different order request')
                        return self._public_order(existing, instant)
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {ORDERS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_orders_per_tenant:
                    self._rollback_quietly()
                    raise PurchaseOrderLimitError(
                        'Purchase order limit reached for this tenant')
                order_id = self._new_id_locked(
                    tenant_id, prefix=ORDER_ID_PREFIX, pattern=_ORDER_ID_RE,
                    table=ORDERS_TABLE, column='order_id',
                    error_message='Could not allocate purchase order id')
                self._db.execute(
                    f'INSERT INTO {ORDERS_TABLE}'
                    '(tenant_id, order_id, supplier_label, contract_label,'
                    ' litres_ordered, litres_received, requested_delivery_date,'
                    ' status, idempotency_key, revision, created_by, created_at,'
                    ' updated_by, updated_at, approved_by, approved_at,'
                    ' cancelled_by, cancelled_at)'
                    " VALUES(?,?,?,?,?,0,?,'draft',?,1,?,?,?,?,NULL,NULL,NULL,NULL)",
                    (tenant_id, order_id, supplier_label, contract_label,
                     litres_ordered, requested_delivery_date, idempotency_key,
                     actor, at_iso, actor, at_iso))
                self._append_history_locked(
                    tenant_id, order_id, 'created', actor, at_iso, {
                        'supplier_label': supplier_label,
                        'contract_label': contract_label,
                        'litres_ordered': litres_ordered,
                        'requested_delivery_date': requested_delivery_date,
                        'status': 'draft',
                        'revision': 1,
                        'idempotency_key': idempotency_key,
                    })
                self._db.commit()
                row = self._fetch_order_locked(tenant_id, order_id)
                if row is None:
                    raise PurchaseOrderStorageError(
                        'Purchase order storage unavailable')
                return self._public_order(row, instant)
            except PurchaseOrderError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise PurchaseOrderConflictError(
                    'Idempotency key already used for a different order '
                    'request') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None

    def get_order(self, tenant_id, order_id, *, at=None):
        """Return own-tenant order metadata evaluated at clock/at or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        order_id = _clean_order_id(order_id)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            row = self._fetch_order_locked(tenant_id, order_id)
            return None if row is None else self._public_order(row, instant)

    def list_orders(self, tenant_id, *, status=None, supplier_label=None,
                    contract_label=None, overdue=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant orders deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in ORDER_STATUSES:
            raise PurchaseOrderValidationError(
                'status must be one of: ' + ', '.join(ORDER_STATUSES))
        if supplier_label is not None:
            supplier_label = _clean_label(supplier_label, 'Supplier label')
        if contract_label is not None:
            contract_label = _clean_label(contract_label, 'Contract label')
        overdue = _clean_overdue_filter(overdue)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(at)
            try:
                if status is None:
                    rows = self._db.execute(
                        f'SELECT * FROM {ORDERS_TABLE} WHERE tenant_id=?'
                        ' ORDER BY requested_delivery_date ASC, order_id ASC',
                        (tenant_id,)).fetchall()
                else:
                    rows = self._db.execute(
                        f'SELECT * FROM {ORDERS_TABLE}'
                        ' WHERE tenant_id=? AND status=?'
                        ' ORDER BY requested_delivery_date ASC, order_id ASC',
                        (tenant_id, status)).fetchall()
            except sqlite3.Error:
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None
            records = [self._public_order(row, instant) for row in rows]
            if supplier_label is not None:
                records = [item for item in records
                           if item['supplier_label'] == supplier_label]
            if contract_label is not None:
                records = [item for item in records
                           if item['contract_label'] == contract_label]
            if overdue is not None:
                records = [item for item in records
                           if item['is_overdue'] is overdue]
            return records[offset:offset + limit]

    def approve_order(self, tenant_id, order_id, *, actor=None, at=None,
                      **extra):
        """Approve one draft own-tenant purchase order."""
        if extra:
            raise PurchaseOrderValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        order_id = _clean_order_id(order_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_order_locked(tenant_id, order_id)
                if row is None:
                    self._rollback_quietly()
                    raise PurchaseOrderNotFoundError(
                        'Purchase order not found')
                if row['status'] != 'draft':
                    self._rollback_quietly()
                    if row['status'] == 'approved':
                        raise PurchaseOrderStateError(
                            'Order is already approved')
                    raise PurchaseOrderStateError(
                        'Only draft orders can be approved')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {ORDERS_TABLE} SET status=?, revision=?,'
                    ' updated_by=?, updated_at=?, approved_by=?, approved_at=?'
                    ' WHERE tenant_id=? AND order_id=?',
                    ('approved', revision, actor, at_iso, actor, at_iso,
                     tenant_id, order_id))
                self._append_history_locked(
                    tenant_id, order_id, 'approved', actor, at_iso, {
                        'from_status': 'draft',
                        'to_status': 'approved',
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_order_locked(tenant_id, order_id)
                if updated is None:
                    raise PurchaseOrderStorageError(
                        'Purchase order storage unavailable')
                return self._public_order(updated, instant)
            except PurchaseOrderError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None

    def cancel_order(self, tenant_id, order_id, *, actor=None, reason=None,
                     at=None, **extra):
        """Cancel one unreceived own-tenant draft/approved order."""
        if extra:
            raise PurchaseOrderValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        order_id = _clean_order_id(order_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_order_locked(tenant_id, order_id)
                if row is None:
                    self._rollback_quietly()
                    raise PurchaseOrderNotFoundError(
                        'Purchase order not found')
                status = row['status']
                if status not in ('draft', 'approved'):
                    self._rollback_quietly()
                    if status == 'cancelled':
                        raise PurchaseOrderStateError(
                            'Order is already cancelled')
                    if status == 'received':
                        raise PurchaseOrderStateError(
                            'Received order cannot be cancelled')
                    raise PurchaseOrderStateError(
                        'Partially received order cannot be cancelled')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {ORDERS_TABLE} SET status=?, revision=?,'
                    ' updated_by=?, updated_at=?, cancelled_by=?,'
                    ' cancelled_at=? WHERE tenant_id=? AND order_id=?',
                    ('cancelled', revision, actor, at_iso, actor, at_iso,
                     tenant_id, order_id))
                self._append_history_locked(
                    tenant_id, order_id, 'cancelled', actor, at_iso, {
                        'from_status': status,
                        'to_status': 'cancelled',
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_order_locked(tenant_id, order_id)
                if updated is None:
                    raise PurchaseOrderStorageError(
                        'Purchase order storage unavailable')
                return self._public_order(updated, instant)
            except PurchaseOrderError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None

    def record_receipt(self, tenant_id, order_id, litres_received, *,
                       actor=None, at=None, idempotency_key=None, **extra):
        """Record one positive own-tenant receipt not exceeding ordered litres."""
        if extra:
            raise PurchaseOrderValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        order_id = _clean_order_id(order_id)
        litres_received = _clean_positive_litres(
            litres_received, 'litres_received')
        actor = _clean_actor(actor)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                self._db.execute('BEGIN IMMEDIATE')
                if idempotency_key is not None:
                    existing_receipt = self._db.execute(
                        f'SELECT * FROM {RECEIPTS_TABLE}'
                        ' WHERE tenant_id=? AND idempotency_key=?',
                        (tenant_id, idempotency_key)).fetchone()
                    if existing_receipt is not None:
                        same_receipt = (
                            existing_receipt['order_id'] == order_id
                            and int(existing_receipt['litres_received'])
                            == litres_received)
                        if not same_receipt:
                            self._rollback_quietly()
                            raise PurchaseOrderConflictError(
                                'Idempotency key already used for a '
                                'different receipt request')
                        existing_order = self._fetch_order_locked(
                            tenant_id, order_id)
                        self._rollback_quietly()
                        if existing_order is None:
                            raise PurchaseOrderStorageError(
                                'Purchase order storage unavailable')
                        return self._public_order(existing_order, instant)
                row = self._fetch_order_locked(tenant_id, order_id)
                if row is None:
                    self._rollback_quietly()
                    raise PurchaseOrderNotFoundError(
                        'Purchase order not found')
                status = row['status']
                if status == 'draft':
                    self._rollback_quietly()
                    raise PurchaseOrderStateError(
                        'Order must be approved before receipts')
                if status == 'cancelled':
                    self._rollback_quietly()
                    raise PurchaseOrderStateError(
                        'Cancelled order cannot receive receipts')
                if status == 'received':
                    self._rollback_quietly()
                    raise PurchaseOrderStateError(
                        'Order is already fully received')
                if status not in ('approved', 'partially_received'):
                    self._rollback_quietly()
                    raise PurchaseOrderStateError(
                        'Order cannot receive receipts in its current status')
                ordered = int(row['litres_ordered'])
                previous_received = int(row['litres_received'])
                new_received = previous_received + litres_received
                if new_received > ordered:
                    self._rollback_quietly()
                    raise PurchaseOrderReceiptExceededError(
                        'Receipt would exceed ordered litres')
                new_status = (
                    'received' if new_received == ordered
                    else 'partially_received')
                receipt_id = self._new_id_locked(
                    tenant_id, prefix=RECEIPT_ID_PREFIX,
                    pattern=_RECEIPT_ID_RE, table=RECEIPTS_TABLE,
                    column='receipt_id',
                    error_message='Could not allocate receipt id')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'INSERT INTO {RECEIPTS_TABLE}'
                    '(tenant_id, receipt_id, order_id, litres_received,'
                    ' received_by, received_at, idempotency_key,'
                    ' order_status_after) VALUES(?,?,?,?,?,?,?,?)',
                    (tenant_id, receipt_id, order_id, litres_received,
                     actor, at_iso, idempotency_key, new_status))
                self._db.execute(
                    f'UPDATE {ORDERS_TABLE} SET litres_received=?, status=?,'
                    ' revision=?, updated_by=?, updated_at=?'
                    ' WHERE tenant_id=? AND order_id=?',
                    (new_received, new_status, revision, actor, at_iso,
                     tenant_id, order_id))
                self._append_history_locked(
                    tenant_id, order_id, 'receipt_recorded', actor, at_iso, {
                        'receipt_id': receipt_id,
                        'litres_received': litres_received,
                        'previous_litres_received': previous_received,
                        'total_litres_received': new_received,
                        'litres_ordered': ordered,
                        'previous_status': status,
                        'new_status': new_status,
                        'idempotency_key': idempotency_key,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_order_locked(tenant_id, order_id)
                if updated is None:
                    raise PurchaseOrderStorageError(
                        'Purchase order storage unavailable')
                return self._public_order(updated, instant)
            except PurchaseOrderError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise PurchaseOrderConflictError(
                    'Idempotency key already used for a different receipt '
                    'request') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None

    def list_receipts(self, tenant_id, order_id=None, *,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only receipt rows chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if order_id is not None:
            order_id = _clean_order_id(order_id)
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {RECEIPTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if order_id is not None:
            query += ' AND order_id=?'
            params.append(order_id)
        query += (
            ' ORDER BY received_at ASC, receipt_id ASC LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None
            return [self._public_receipt(row) for row in rows]

    def list_history(self, tenant_id, order_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only purchase-order history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if order_id is not None:
            order_id = _clean_order_id(order_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise PurchaseOrderValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if order_id is not None:
            query += ' AND order_id=?'
            params.append(order_id)
        if action is not None:
            query += ' AND action=?'
            params.append(action)
        query += ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise PurchaseOrderStorageError(
                    'Purchase order storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, order_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant audit rows)."""
        return self.list_history(
            tenant_id, order_id, action=action, limit=limit, offset=offset)


PurchaseOrderRegistry = PilotPurchaseOrderStore
PurchaseOrderStore = PilotPurchaseOrderStore

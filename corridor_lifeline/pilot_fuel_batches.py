"""Tenant-scoped pilot fuel batch/lot registry backend (A364, stdlib only).

Audit of existing fuel/supplier/stocktake/purchase-order/quality code before
this module (2026-12-21):
- ``pilot_supplier_registry.py`` (A351) stores tenant supplier directory
  records (name, service-area allowlist, contact role labels only, daily
  capacity, active/suspended lifecycle). It has no fuel batch/lot records,
  grade allowlist, received-date batches, quality status transitions or
  per-batch remaining-litre drawdown. Supplier labels here are safe opaque
  labels only, not duplicated supplier records or unchecked foreign keys.
- ``pilot_purchase_orders.py`` (A359) stores order labels, ordered/received
  litres, requested delivery dates, approval/receipt lifecycle, overdue
  detection and order-level idempotency; it records receipts against an order
  total and has no individual fuel lots, grades, quality disposition, batch
  remaining-litre inventory or drawdown ledger. This module does not duplicate
  purchase orders or auto-create them from purchase-order receipts.
- ``pilot_stocktake.py`` (A361) reconciles a site's recorded vs physical
  litres with submit/approve/reject variance lifecycle; it does not store fuel
  batches, grades, quality transitions or per-batch remaining quantities.
  ``pilot_delivery_confirmations.py`` (A347), ``pilot_delivery_windows.py``
  (A352), ``pilot_fuel_thresholds.py`` (A345), ``pilot_fuel_forecast.py``
  (A353), ``pilot_billing_ledger.py`` (A355), ``pilot_data_quality.py`` and
  ``fuel_ingestion.py``/``pilot_data.py`` cover other operational domains.
- No existing tenant fuel batch/lot registry or per-batch remaining-litre
  drawdown/quality-state capability was found, so this standalone module +
  tests add ONE new module without editing ``mining_server.py``,
  ``scripts/atlasiq`` or any other lane's files. No real suppliers, customers,
  prices, costs, currencies, certifications or commercial commitments are
  invented.

Public contract (stdlib only; synthetic/local use):
- Constants: ``BATCH_ID_PREFIX='bat_'``,
  ``QUALITY_STATUSES=('pending','passed','failed','quarantined')``,
  ``EVENT_ACTIONS=('created','quality_changed','drawn_down')``,
  ``EXAMPLE_FUEL_GRADE_ALLOWLIST=('example-grade-alpha',
  'example-grade-beta','example-grade-gamma')``,
  ``DEFAULT_MAX_BATCHES_PER_TENANT=500`` and
  ``HARD_MAX_BATCHES_PER_TENANT=1000``.
- ``PilotFuelBatchStore(path, *, allowed_fuel_grades=None, allowlist_label=None,
  now=None, id_generator=None, max_batches_per_tenant=500)`` (aliases
  ``FuelBatchRegistry``, ``PilotFuelBatchRegistry``) persists tables
  ``pilot_fuel_batches`` and append-only ``pilot_fuel_batch_events`` in private
  SQLite via ``prepare_private_sqlite`` (0600 file / 0700 directory;
  ``:memory:``; context manager; idempotent close; invalid/empty/directory/
  symlink paths rejected before touching parents; closed stores refuse work).
  Callers may pass an isolated test path or the existing private
  ``pilot.sqlite3`` path for future wiring so existing backup sets include both
  tables without a new database file. Batch ids are generated
  ``bat_<24 lowercase hex>`` by default or via optional
  ``id_generator(prefix)`` with bounded collision retry; identity is scoped by
  ``(tenant_id, batch_id)`` and the same id/label may exist independently in
  another tenant. Schema has no price, cost, currency, customer, contact,
  email, phone, address, secret, token, password or free-text-note columns.
- Fuel-grade allowlist: configurable normalized lowercase identifiers
  (``^[a-z][a-z0-9_-]{0,63}$``), non-empty, unique and bounded. When omitted,
  the store uses clearly labelled synthetic example-only labels
  ``EXAMPLE_FUEL_GRADE_ALLOWLIST`` and every public record carries
  ``fuel_grade_allowlist_example_only``, label and notice metadata so no real
  fuel-quality standard, certification, supplier commitment or customer
  specification is invented. Custom allowlists require a valid
  ``allowlist_label`` (cannot claim the reserved example-only label) and carry
  a caller-configured notice. Malformed or non-allowlisted fuel grades raise
  fixed secret-free errors.
- ``create_batch(tenant_id, *, batch_label, fuel_grade, supplier_label,
  received_litres, received_date, actor=None, at=None)`` validates clean
  bounded tenant, non-empty bounded UTF-8/control-free/secret-free batch label
  (per-tenant uniqueness using NFKC/whitespace/casefold keying while preserving
  trimmed display label), allowlisted fuel grade, bounded safe opaque supplier
  label, strict positive integer received litres up to ``MAX_LITRES`` (never
  bool/float/string), valid calendar received date (``date`` or strict
  ``YYYY-MM-DD``), actor (default ``system``; secret-like actor text stored
  ``[REDACTED]``), and injected clock or explicit aware ``at``. It creates a
  batch with ``quality_status='pending'``, ``remaining_litres == received_litres``
  (positive integer), revision 1 and UTC timestamps, enforces the bounded
  per-tenant batch count, and appends a ``created`` audit event atomically;
  duplicate/limit/validation failures write neither batch nor event. Extra
  keyword fields (price/cost/customer/contact etc.) are rejected with a fixed
  secret-free error.
- Quality status lifecycle (illegal transitions raise clear
  ``FuelBatchTransitionError`` messages and never mutate):
    * ``transition_quality(tenant_id, batch_id, quality_status, *, actor=None,
      reason=None, at=None)`` plus convenience ``pass_batch``,
      ``fail_batch`` and ``quarantine_batch`` validate the target allowlisted
      status and perform only: ``pending`` -> ``passed`` / ``failed`` /
      ``quarantined``; ``passed`` -> ``quarantined``; ``failed`` ->
      ``quarantined``; ``quarantined`` -> ``passed`` / ``failed``. Transitions
      to the same status raise an explicit already-status transition error;
      all other moves (e.g. passed->failed, failed->passed, any->pending) raise
      generic ``Invalid batch quality transition from <old> to <new>`` errors.
      Legal transitions increment revision, record quality_changed_by/at and
      updated_by/at, and append a ``quality_changed`` event with from/to status,
      optional bounded secret-free reason and revision. ``pending`` is only an
      initial state; it can never be re-entered.
- ``drawdown_batch(tenant_id, batch_id, litres, *, actor=None, reason=None,
  at=None)`` (alias ``drawdown``) accepts a strict positive integer drawdown
  only for own-tenant ``passed`` batches; pending/failed/quarantined batches
  raise clear ``FuelBatchStateError`` messages and never mutate.
  ``remaining_litres`` is decremented atomically and can never go below zero:
  a drawdown above remaining litres raises
  ``FuelBatchDrawdownExceededError('Drawdown exceeds remaining litres')`` with
  no partial update or event. Equal-to-remaining drawdown leaves
  ``remaining_litres=0`` and keeps ``quality_status='passed'`` (public
  ``is_depleted=True``); further drawdown exceeds remaining litres. Legal
  drawdown increments revision, records last_drawn_by/at and updated_by/at, and
  appends a ``drawn_down`` event with litres/previous-remaining/new-remaining/
  received/quality/reason/revision detail. No fuel movement, delivery,
  purchase-order receipt, stocktake or external action is performed.
- Reads: ``get_batch(tenant_id, batch_id)`` returns own-tenant public metadata
  or ``None`` for missing/foreign ids; ``list_batches(tenant_id, *,
  fuel_grade=None, quality_status=None, supplier_label=None, limit=200,
  offset=0)`` returns own-tenant batches sorted deterministically by received
  date then batch id with validated filters and strict bounded pagination.
  Public batch keys include tenant/batch ids, batch label, fuel grade, supplier
  label, integer received/remaining/drawn litres, received date, quality
  status, revision, created/updated/quality-change/last-drawdown metadata,
  allowlist honesty metadata, ``is_depleted`` and ``external_calls=0``.
- History: ``list_history``/``list_audit(tenant_id, batch_id=None, *,
  action=None, limit=200, offset=0)`` return own-tenant chronological
  append-only rows with optional batch/action filters and strict pagination.
  SQLite triggers reject batch DELETE, protect immutable identity/create fields
  and revision decreases, reject any remaining-litre increase, and allow only
  the legal quality-status transitions above; event rows reject UPDATE/DELETE.
  Missing/foreign mutations raise generic
  ``FuelBatchNotFoundError('Fuel batch not found')`` and never mutate.
- All validation/grade/secret/conflict/transition/drawdown-exceeded/notfound/
  limit/storage errors are fixed secret-free messages with status/code
  attributes and never echo raw inputs, labels, ids, reasons or paths. No
  network, email, supplier/buyer contact, sending, payment, provider,
  deployment, background-thread or external call occurs. Litre values are
  integer counts only with no price/cost/currency/customer fields or invented
  commitments. Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

BATCHES_TABLE = 'pilot_fuel_batches'
EVENTS_TABLE = 'pilot_fuel_batch_events'
BATCH_ID_PREFIX = 'bat_'
BATCH_ID_PATTERN = r'^bat_[0-9a-f]{24}$'
_BATCH_ID_RE = re.compile(BATCH_ID_PATTERN)
QUALITY_STATUSES = ('pending', 'passed', 'failed', 'quarantined')
QUALITY_TRANSITIONS = {
    'pending': ('passed', 'failed', 'quarantined'),
    'passed': ('quarantined',),
    'failed': ('quarantined',),
    'quarantined': ('passed', 'failed'),
}
EVENT_ACTIONS = ('created', 'quality_changed', 'drawn_down')
EXAMPLE_FUEL_GRADE_ALLOWLIST = (
    'example-grade-alpha',
    'example-grade-beta',
    'example-grade-gamma',
)
EXAMPLE_ALLOWLIST_LABEL = 'example-only-not-a-fuel-certification'
EXAMPLE_ALLOWLIST_NOTICE = (
    'Synthetic example fuel-grade labels only; not real fuel-quality '
    'standards, certifications, or supplier commitments.'
)
CUSTOM_ALLOWLIST_NOTICE = (
    'Caller-configured grade allowlist; verify real fuel-grade and quality '
    'requirements separately.'
)
DEFAULT_MAX_BATCHES_PER_TENANT = 500
HARD_MAX_BATCHES_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 120
MAX_GRADE_LENGTH = 64
MAX_ALLOWLIST_SIZE = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LITRES = 1_000_000_000
MAX_ALLOWLIST_LABEL_CHARS = 100
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_GRADE_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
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
CREATE TABLE IF NOT EXISTS {BATCHES_TABLE} (
    tenant_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    batch_label TEXT NOT NULL,
    batch_label_key TEXT NOT NULL,
    fuel_grade TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    received_litres INTEGER NOT NULL CHECK(received_litres >= 1),
    remaining_litres INTEGER NOT NULL CHECK(remaining_litres >= 0),
    received_date TEXT NOT NULL,
    quality_status TEXT NOT NULL CHECK(quality_status IN (
        'pending','passed','failed','quarantined')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    quality_changed_by TEXT,
    quality_changed_at TEXT,
    last_drawn_by TEXT,
    last_drawn_at TEXT,
    PRIMARY KEY(tenant_id, batch_id),
    UNIQUE(tenant_id, batch_label_key),
    CHECK(remaining_litres <= received_litres)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_batches_tenant_date
    ON {BATCHES_TABLE}(tenant_id, received_date, batch_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','quality_changed','drawn_down')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_batch_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batches_no_delete
    BEFORE DELETE ON {BATCHES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batches_immutable
    BEFORE UPDATE ON {BATCHES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.batch_id IS NOT OLD.batch_id
      OR NEW.batch_label IS NOT OLD.batch_label
      OR NEW.batch_label_key IS NOT OLD.batch_label_key
      OR NEW.fuel_grade IS NOT OLD.fuel_grade
      OR NEW.supplier_label IS NOT OLD.supplier_label
      OR NEW.received_litres IS NOT OLD.received_litres
      OR NEW.received_date IS NOT OLD.received_date
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batches_remaining_monotone
    BEFORE UPDATE ON {BATCHES_TABLE}
    WHEN NEW.remaining_litres > OLD.remaining_litres
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch remaining litres cannot increase'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batches_quality_transition
    BEFORE UPDATE OF quality_status ON {BATCHES_TABLE}
    WHEN NOT (
        (OLD.quality_status = 'pending' AND NEW.quality_status IN (
            'passed','failed','quarantined'))
        OR (OLD.quality_status = 'passed' AND NEW.quality_status = 'quarantined')
        OR (OLD.quality_status = 'failed' AND NEW.quality_status = 'quarantined')
        OR (OLD.quality_status = 'quarantined' AND NEW.quality_status IN (
            'passed','failed'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch invalid quality transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batch_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_batch_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel batch events are append-only'); END;
"""


class FuelBatchError(ValueError):
    """Fixed, secret-free fuel-batch error base."""

    status = 400
    code = 'fuel_batch_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FuelBatchValidationError(FuelBatchError):
    status = 422
    code = 'fuel_batch_validation_error'


class FuelBatchSecretError(FuelBatchValidationError):
    code = 'fuel_batch_secret_error'


class FuelBatchGradeNotAllowedError(FuelBatchValidationError):
    code = 'fuel_batch_grade_not_allowed'


class FuelBatchNotFoundError(FuelBatchError):
    status = 404
    code = 'fuel_batch_not_found'


class FuelBatchConflictError(FuelBatchError):
    status = 409
    code = 'fuel_batch_conflict'


class FuelBatchStateError(FuelBatchError):
    status = 409
    code = 'fuel_batch_state_error'


class FuelBatchTransitionError(FuelBatchStateError):
    code = 'fuel_batch_transition_error'


class FuelBatchDrawdownExceededError(FuelBatchStateError):
    code = 'fuel_batch_drawdown_exceeded'


class FuelBatchLimitError(FuelBatchError):
    status = 409
    code = 'fuel_batch_limit_reached'


class FuelBatchStorageError(FuelBatchError):
    status = 503
    code = 'fuel_batch_storage_unavailable'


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
        raise FuelBatchValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_batch_id(batch_id):
    if (not isinstance(batch_id, str) or not batch_id
            or len(batch_id) > MAX_ID_LENGTH
            or batch_id != batch_id.strip()
            or _has_control(batch_id)
            or _BATCH_ID_RE.fullmatch(batch_id) is None):
        raise FuelBatchValidationError('Fuel batch id is invalid')
    return batch_id


def _clean_batch_label(value):
    if not isinstance(value, str) or not value.strip():
        raise FuelBatchValidationError('Batch label is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelBatchValidationError('Batch label is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise FuelBatchValidationError(
            f'Batch label must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise FuelBatchSecretError(
            'Batch label must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise FuelBatchValidationError('Batch label is required')
    return cleaned, key


def _normalise_grade(grade):
    if not isinstance(grade, str):
        raise FuelBatchValidationError('Fuel grade is malformed')
    if not _valid_utf8(grade) or _has_control(grade):
        raise FuelBatchValidationError('Fuel grade is malformed')
    cleaned = grade.strip().lower()
    if (not cleaned or len(cleaned) > MAX_GRADE_LENGTH
            or _GRADE_RE.fullmatch(cleaned) is None):
        raise FuelBatchValidationError('Fuel grade is malformed')
    return cleaned


def _clean_allowlist(allowed_fuel_grades):
    if isinstance(allowed_fuel_grades, (str, bytes, bytearray, Mapping)):
        raise FuelBatchValidationError(
            'allowed_fuel_grades must be a non-empty list of fuel grades')
    try:
        values = list(allowed_fuel_grades)
    except TypeError:
        raise FuelBatchValidationError(
            'allowed_fuel_grades must be a non-empty list of fuel grades'
        ) from None
    if not values:
        raise FuelBatchValidationError(
            'allowed_fuel_grades must not be empty')
    if len(values) > MAX_ALLOWLIST_SIZE:
        raise FuelBatchValidationError(
            'allowed_fuel_grades must contain at most '
            f'{MAX_ALLOWLIST_SIZE} fuel grades')
    cleaned = []
    seen = set()
    for value in values:
        grade = _normalise_grade(value)
        if grade in seen:
            raise FuelBatchValidationError(
                'allowed_fuel_grades must be unique')
        seen.add(grade)
        cleaned.append(grade)
    return tuple(sorted(cleaned))


def _clean_allowlist_label(label, default):
    if label is None:
        return default
    if (not isinstance(label, str) or not label.strip()
            or not _valid_utf8(label)):
        raise FuelBatchValidationError('Allowlist label is invalid')
    cleaned = label.strip()
    if (len(cleaned) > MAX_ALLOWLIST_LABEL_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise FuelBatchValidationError('Allowlist label is invalid')
    return cleaned


def _clean_supplier_label(value):
    if not isinstance(value, str) or not value.strip():
        raise FuelBatchValidationError('Supplier label is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelBatchValidationError('Supplier label is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise FuelBatchValidationError(
            f'Supplier label must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise FuelBatchSecretError(
            'Supplier label must not contain secret-like values')
    return cleaned


def _clean_positive_litres(value, label):
    message = (f'{label} must be a positive integer from 1 to '
               f'{MAX_LITRES}')
    if type(value) is not int or not 1 <= value <= MAX_LITRES:
        raise FuelBatchValidationError(message)
    return value


def _clean_received_date(value):
    if isinstance(value, datetime):
        raise FuelBatchValidationError(
            'received_date must be a valid YYYY-MM-DD date')
    if isinstance(value, date):
        return value.isoformat()
    if (not isinstance(value, str) or _DATE_RE.fullmatch(value) is None):
        raise FuelBatchValidationError(
            'received_date must be a valid YYYY-MM-DD date')
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise FuelBatchValidationError(
            'received_date must be a valid YYYY-MM-DD date') from None
    return parsed.isoformat()


def _clean_quality_status(value):
    if value not in QUALITY_STATUSES:
        raise FuelBatchValidationError(
            'quality_status must be one of: ' + ', '.join(QUALITY_STATUSES))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise FuelBatchValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise FuelBatchValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise FuelBatchValidationError('Reason is invalid')
    if _has_control(reason):
        raise FuelBatchValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise FuelBatchValidationError('Reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FuelBatchValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FuelBatchValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise FuelBatchValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise FuelBatchValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FuelBatchValidationError(label) from None
    else:
        raise FuelBatchValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FuelBatchValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotFuelBatchStore:
    """Private SQLite-backed tenant-scoped fuel batch/lot registry."""

    def __init__(self, path, *, allowed_fuel_grades=None, allowlist_label=None,
                 now=None, id_generator=None,
                 max_batches_per_tenant=DEFAULT_MAX_BATCHES_PER_TENANT):
        if (type(max_batches_per_tenant) is not int
                or not 1 <= max_batches_per_tenant
                <= HARD_MAX_BATCHES_PER_TENANT):
            raise FuelBatchValidationError(
                'max_batches_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_BATCHES_PER_TENANT}')
        if now is not None and not callable(now):
            raise FuelBatchValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FuelBatchValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_batches_per_tenant = max_batches_per_tenant
        if allowed_fuel_grades is None:
            self._allowed_fuel_grades = _clean_allowlist(
                EXAMPLE_FUEL_GRADE_ALLOWLIST)
        else:
            self._allowed_fuel_grades = _clean_allowlist(
                allowed_fuel_grades)
        self.allowlist_is_example = (
            self._allowed_fuel_grades
            == tuple(sorted(EXAMPLE_FUEL_GRADE_ALLOWLIST)))
        if self.allowlist_is_example:
            if allowlist_label is not None:
                _clean_allowlist_label(allowlist_label, 'caller-configured')
            self.allowlist_label = EXAMPLE_ALLOWLIST_LABEL
            self.allowlist_notice = EXAMPLE_ALLOWLIST_NOTICE
        else:
            self.allowlist_label = _clean_allowlist_label(
                allowlist_label, 'caller-configured')
            if self.allowlist_label == EXAMPLE_ALLOWLIST_LABEL:
                raise FuelBatchValidationError('Allowlist label is invalid')
            self.allowlist_notice = CUSTOM_ALLOWLIST_NOTICE
        self._allowed_set = frozenset(self._allowed_fuel_grades)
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
            raise FuelBatchStorageError(
                'Fuel batch storage unavailable') from None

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
            raise FuelBatchStorageError('Fuel batch storage is closed')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    @property
    def allowed_fuel_grades(self):
        """Configured fuel-grade allowlist (sorted canonical tuple copy)."""
        return tuple(self._allowed_fuel_grades)

    def validate_fuel_grade(self, fuel_grade):
        """Validate grade syntax and configured allowlist membership."""
        cleaned = _normalise_grade(fuel_grade)
        if cleaned not in self._allowed_set:
            raise FuelBatchGradeNotAllowedError(
                'Fuel grade is not in the configured allowlist')
        return cleaned

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise FuelBatchValidationError(
                'Fuel batch clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Fuel batch clock is invalid')
        except FuelBatchValidationError:
            raise FuelBatchValidationError(
                'Fuel batch clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = BATCH_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(BATCH_ID_PREFIX)
                except Exception:
                    raise FuelBatchValidationError(
                        'Fuel batch id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _BATCH_ID_RE.fullmatch(candidate) is None):
                    raise FuelBatchValidationError(
                        'Fuel batch id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {BATCHES_TABLE}'
                ' WHERE tenant_id=? AND batch_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise FuelBatchStorageError('Could not allocate fuel batch id')

    @staticmethod
    def _public_batch(row):
        received = int(row['received_litres'])
        remaining = int(row['remaining_litres'])
        status = row['quality_status']
        return {
            'tenant_id': row['tenant_id'],
            'batch_id': row['batch_id'],
            'batch_label': row['batch_label'],
            'fuel_grade': row['fuel_grade'],
            'supplier_label': row['supplier_label'],
            'received_litres': received,
            'remaining_litres': remaining,
            'drawn_litres': received - remaining,
            'received_date': row['received_date'],
            'quality_status': status,
            'is_pending': status == 'pending',
            'is_passed': status == 'passed',
            'is_failed': status == 'failed',
            'is_quarantined': status == 'quarantined',
            'is_depleted': remaining == 0,
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'quality_changed_by': row['quality_changed_by'],
            'quality_changed_at': row['quality_changed_at'],
            'last_drawn_by': row['last_drawn_by'],
            'last_drawn_at': row['last_drawn_at'],
            'fuel_grade_allowlist_example_only': None,
            'fuel_grade_allowlist_label': None,
            'fuel_grade_allowlist_notice': None,
            'external_calls': 0,
        }

    def _with_allowlist(self, record):
        record['fuel_grade_allowlist_example_only'] = self.allowlist_is_example
        record['fuel_grade_allowlist_label'] = self.allowlist_label
        record['fuel_grade_allowlist_notice'] = self.allowlist_notice
        return record

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FuelBatchStorageError(
                'Fuel batch storage unavailable') from None
        if not isinstance(detail, dict):
            raise FuelBatchStorageError(
                'Fuel batch storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'batch_id': row['batch_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_batch_locked(self, tenant_id, batch_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {BATCHES_TABLE}'
                ' WHERE tenant_id=? AND batch_id=?',
                (tenant_id, batch_id)).fetchone()
        except sqlite3.Error:
            raise FuelBatchStorageError(
                'Fuel batch storage unavailable') from None

    def _append_history_locked(self, tenant_id, batch_id, action, actor, at,
                               detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError):
            raise FuelBatchStorageError(
                'Fuel batch storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, batch_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, batch_id, action, actor, at, encoded))

    def create_batch(self, tenant_id, *, batch_label, fuel_grade,
                     supplier_label, received_litres, received_date,
                     actor=None, at=None, **extra):
        """Create one pending own-tenant fuel batch with full remaining litres."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        batch_label, batch_label_key = _clean_batch_label(batch_label)
        fuel_grade = self.validate_fuel_grade(fuel_grade)
        supplier_label = _clean_supplier_label(supplier_label)
        received_litres = _clean_positive_litres(
            received_litres, 'received_litres')
        received_date = _clean_received_date(received_date)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {BATCHES_TABLE}'
                    ' WHERE tenant_id=? AND batch_label_key=?',
                    (tenant_id, batch_label_key)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise FuelBatchConflictError(
                        'Batch label already exists in this tenant')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {BATCHES_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_batches_per_tenant:
                    self._rollback_quietly()
                    raise FuelBatchLimitError(
                        'Fuel batch limit reached for this tenant')
                batch_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {BATCHES_TABLE}'
                    '(tenant_id, batch_id, batch_label, batch_label_key,'
                    ' fuel_grade, supplier_label, received_litres,'
                    ' remaining_litres, received_date, quality_status,'
                    ' revision, created_by, created_at, updated_by, updated_at,'
                    ' quality_changed_by, quality_changed_at, last_drawn_by,'
                    ' last_drawn_at)'
                    " VALUES(?,?,?,?,?,?,?,?,?,'pending',1,?,?,?,?,"
                    'NULL,NULL,NULL,NULL)',
                    (tenant_id, batch_id, batch_label, batch_label_key,
                     fuel_grade, supplier_label, received_litres,
                     received_litres, received_date, actor, at_iso, actor,
                     at_iso))
                self._append_history_locked(
                    tenant_id, batch_id, 'created', actor, at_iso, {
                        'batch_label': batch_label,
                        'fuel_grade': fuel_grade,
                        'supplier_label': supplier_label,
                        'received_litres': received_litres,
                        'remaining_litres': received_litres,
                        'received_date': received_date,
                        'quality_status': 'pending',
                        'revision': 1,
                    })
                self._db.commit()
                row = self._fetch_batch_locked(tenant_id, batch_id)
                if row is None:
                    raise FuelBatchStorageError(
                        'Fuel batch storage unavailable')
                return self._with_allowlist(self._public_batch(row))
            except FuelBatchError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise FuelBatchConflictError(
                    'Batch label already exists in this tenant') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBatchStorageError(
                    'Fuel batch storage unavailable') from None

    def get_batch(self, tenant_id, batch_id):
        """Return own-tenant fuel batch metadata or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        batch_id = _clean_batch_id(batch_id)
        with self._lock:
            self._require_open()
            row = self._fetch_batch_locked(tenant_id, batch_id)
            return (None if row is None
                    else self._with_allowlist(self._public_batch(row)))

    def list_batches(self, tenant_id, *, fuel_grade=None, quality_status=None,
                     supplier_label=None, limit=DEFAULT_LIST_LIMIT,
                     offset=0):
        """List own-tenant batches deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if fuel_grade is not None:
            fuel_grade = self.validate_fuel_grade(fuel_grade)
        if quality_status is not None:
            quality_status = _clean_quality_status(quality_status)
        if supplier_label is not None:
            supplier_label = _clean_supplier_label(supplier_label)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if quality_status is None:
                    rows = self._db.execute(
                        f'SELECT * FROM {BATCHES_TABLE} WHERE tenant_id=?'
                        ' ORDER BY received_date ASC, batch_id ASC',
                        (tenant_id,)).fetchall()
                else:
                    rows = self._db.execute(
                        f'SELECT * FROM {BATCHES_TABLE}'
                        ' WHERE tenant_id=? AND quality_status=?'
                        ' ORDER BY received_date ASC, batch_id ASC',
                        (tenant_id, quality_status)).fetchall()
            except sqlite3.Error:
                raise FuelBatchStorageError(
                    'Fuel batch storage unavailable') from None
            records = [self._with_allowlist(self._public_batch(row))
                       for row in rows]
            if fuel_grade is not None:
                records = [item for item in records
                           if item['fuel_grade'] == fuel_grade]
            if supplier_label is not None:
                records = [item for item in records
                           if item['supplier_label'] == supplier_label]
            return records[offset:offset + limit]

    def transition_quality(self, tenant_id, batch_id, quality_status, *,
                           actor=None, reason=None, at=None, **extra):
        """Apply one legal quality transition with audit history."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        batch_id = _clean_batch_id(batch_id)
        quality_status = _clean_quality_status(quality_status)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_batch_locked(tenant_id, batch_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelBatchNotFoundError('Fuel batch not found')
                old_status = row['quality_status']
                if quality_status == old_status:
                    self._rollback_quietly()
                    raise FuelBatchTransitionError(
                        f'Batch quality is already {old_status}')
                if quality_status not in QUALITY_TRANSITIONS[old_status]:
                    self._rollback_quietly()
                    raise FuelBatchTransitionError(
                        'Invalid batch quality transition from '
                        f'{old_status} to {quality_status}')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {BATCHES_TABLE} SET quality_status=?,'
                    ' revision=?, updated_by=?, updated_at=?,'
                    ' quality_changed_by=?, quality_changed_at=?'
                    ' WHERE tenant_id=? AND batch_id=?',
                    (quality_status, revision, actor, at_iso, actor, at_iso,
                     tenant_id, batch_id))
                self._append_history_locked(
                    tenant_id, batch_id, 'quality_changed', actor, at_iso, {
                        'from_status': old_status,
                        'to_status': quality_status,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_batch_locked(tenant_id, batch_id)
                if updated is None:
                    raise FuelBatchStorageError(
                        'Fuel batch storage unavailable')
                return self._with_allowlist(self._public_batch(updated))
            except FuelBatchError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBatchStorageError(
                    'Fuel batch storage unavailable') from None

    def pass_batch(self, tenant_id, batch_id, *, actor=None, reason=None,
                   at=None, **extra):
        """Transition own-tenant batch quality to passed where legal."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        return self.transition_quality(
            tenant_id, batch_id, 'passed', actor=actor, reason=reason, at=at)

    def fail_batch(self, tenant_id, batch_id, *, actor=None, reason=None,
                   at=None, **extra):
        """Transition own-tenant batch quality to failed where legal."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        return self.transition_quality(
            tenant_id, batch_id, 'failed', actor=actor, reason=reason, at=at)

    def quarantine_batch(self, tenant_id, batch_id, *, actor=None, reason=None,
                         at=None, **extra):
        """Transition own-tenant batch quality to quarantined where legal."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        return self.transition_quality(
            tenant_id, batch_id, 'quarantined', actor=actor, reason=reason,
            at=at)

    def drawdown_batch(self, tenant_id, batch_id, litres, *, actor=None,
                       reason=None, at=None, **extra):
        """Draw down positive litres from a passed batch, never below zero."""
        if extra:
            raise FuelBatchValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        batch_id = _clean_batch_id(batch_id)
        litres = _clean_positive_litres(litres, 'litres')
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_batch_locked(tenant_id, batch_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelBatchNotFoundError('Fuel batch not found')
                status = row['quality_status']
                if status != 'passed':
                    self._rollback_quietly()
                    if status == 'pending':
                        raise FuelBatchStateError(
                            'Batch quality must be passed before drawdown')
                    if status == 'failed':
                        raise FuelBatchStateError(
                            'Failed batch cannot be drawn down')
                    raise FuelBatchStateError(
                        'Quarantined batch cannot be drawn down')
                received = int(row['received_litres'])
                previous_remaining = int(row['remaining_litres'])
                if litres > previous_remaining:
                    self._rollback_quietly()
                    raise FuelBatchDrawdownExceededError(
                        'Drawdown exceeds remaining litres')
                new_remaining = previous_remaining - litres
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {BATCHES_TABLE} SET remaining_litres=?,'
                    ' revision=?, updated_by=?, updated_at=?,'
                    ' last_drawn_by=?, last_drawn_at=?'
                    ' WHERE tenant_id=? AND batch_id=?',
                    (new_remaining, revision, actor, at_iso, actor, at_iso,
                     tenant_id, batch_id))
                self._append_history_locked(
                    tenant_id, batch_id, 'drawn_down', actor, at_iso, {
                        'litres_drawn': litres,
                        'previous_remaining_litres': previous_remaining,
                        'remaining_litres': new_remaining,
                        'received_litres': received,
                        'quality_status': 'passed',
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_batch_locked(tenant_id, batch_id)
                if updated is None:
                    raise FuelBatchStorageError(
                        'Fuel batch storage unavailable')
                return self._with_allowlist(self._public_batch(updated))
            except FuelBatchError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelBatchStorageError(
                    'Fuel batch storage unavailable') from None

    drawdown = drawdown_batch

    def list_history(self, tenant_id, batch_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only fuel-batch history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if batch_id is not None:
            batch_id = _clean_batch_id(batch_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise FuelBatchValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if batch_id is not None:
            query += ' AND batch_id=?'
            params.append(batch_id)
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
                raise FuelBatchStorageError(
                    'Fuel batch storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, batch_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant audit rows)."""
        return self.list_history(
            tenant_id, batch_id, action=action, limit=limit, offset=offset)


FuelBatchRegistry = PilotFuelBatchStore
PilotFuelBatchRegistry = PilotFuelBatchStore

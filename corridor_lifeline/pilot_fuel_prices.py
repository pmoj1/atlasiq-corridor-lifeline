"""Tenant-scoped pilot fuel price registry backend (A372, stdlib only).

Audit of existing billing/invoice/supplier/fuel code before adding this
module (2026-12-21):
- ``pilot_billing_ledger.py`` (A355) stores append-only own-tenant usage
  charge/reversal entries with caller-supplied integer minor-unit amounts and
  a currency allowlist; it computes/multiplies/invents no price or rate and
  has no site/supplier/grade fuel price record, effective interval,
  overlap/supersede rule or price-as-at lookup.
- ``pilot_invoices.py`` (A357) maintains invoice drafts from caller-supplied
  ``period_totals`` snapshots and never recomputes/prices charges; it has no
  per-litre price records or effective windows.
- ``pilot_supplier_registry.py`` (A351) stores supplier directory records
  (name, service-area allowlist, contact role labels only, daily capacity,
  active/suspended lifecycle) and explicitly has no pricing or per-litre
  price/rate capability.
- ``pilot_fuel_batches.py`` (A364), ``pilot_fuel_forecast.py`` (A353),
  ``pilot_fuel_thresholds.py`` (A345), ``pilot_purchase_orders.py`` (A359),
  ``fuel_ingestion.py``/``pilot_options.py``/``pilot_data.py`` cover batches,
  forecast, thresholds, orders, readings and runway arithmetic; none stores
  site/supplier/grade fuel prices, effective intervals, overlap/supersede
  rules or price-as-at lookup. Repo-wide grep found no fuel price registry or
  price lookup capability.
No existing capability was found to extend or duplicate, so A372 adds ONE new
standalone stdlib module + NEW synthetic tests without editing
``mining_server.py``, ``scripts/atlasiq``, OpenAPI or any other lane's files.

Public contract (stdlib only; synthetic/local use):
- Constants: ``PRICE_ID_PREFIX='fpr_'``,
  ``PRICE_ID_PATTERN=r'^fpr_[0-9a-f]{24}$'``,
  ``PRICE_STATUSES=('active','superseded')``,
  ``EVENT_ACTIONS=('created','superseded')``,
  ``EXAMPLE_FUEL_GRADE_ALLOWLIST=('example-grade-alpha',
  'example-grade-beta','example-grade-gamma')``, example-only allowlist
  labels/notices, ``PRICE_SOURCE='caller_supplied_synthetic'``, bounded
  ``DEFAULT_MAX_PRICES_PER_TENANT=1000`` /
  ``HARD_MAX_PRICES_PER_TENANT=5000``, ``MAX_PRICE_MINOR_PER_LITRE=10**9``,
  list bounds and length limits.
- ``PilotFuelPriceRegistry(path, *, allowed_fuel_grades=None,
  allowlist_label=None, now=None, id_generator=None,
  max_prices_per_tenant=1000)`` (aliases ``PilotFuelPriceStore``,
  ``FuelPriceRegistry``, ``FuelPriceStore``) stores own-tenant price records
  and append-only history in private SQLite tables ``pilot_fuel_prices`` and
  ``pilot_fuel_price_events`` via ``prepare_private_sqlite`` (0600 file / 0700
  directory; ``:memory:``; context manager; idempotent close; invalid/empty/
  directory/symlink paths rejected before touching parents; closed stores
  refuse work). Callers may pass an isolated test path or the existing private
  ``pilot.sqlite3`` path for future coordinated wiring so existing backup/
  restore snapshots include both tables without adding a database file.
  Schema has no customer names, contact details, market feed URLs, external
  price source, currency, tax, discount, invoice, secret, token or password
  columns; caller-supplied synthetic prices only — no market prices are
  fetched, generated, inferred, multiplied or converted.
- Fuel-grade allowlist: configurable normalized lowercase identifiers
  (``^[a-z][a-z0-9_-]{0,63}$``), non-empty, unique and bounded (max 64). When
  omitted, clearly labelled synthetic example-only labels
  ``EXAMPLE_FUEL_GRADE_ALLOWLIST`` are used and every public record/event
  carries allowlist example-only metadata so no real fuel standard or customer
  specification is invented. Custom allowlists use a valid
  ``allowlist_label`` (default ``'caller-configured'``; cannot claim the
  reserved example-only label) and a caller-configured notice.
- ``create_price(tenant_id, *, site_label, supplier_label, fuel_grade,
  price_minor_per_litre, effective_from, effective_to, supersede=False,
  actor=None, at=None, reason=None)`` validates clean bounded tenant/site/
  supplier labels (trimmed UTF-8/control-free/secret-free, normalized
  NFKC/whitespace/casefold keys for matching), allowlisted fuel grade, strict
  integer ``price_minor_per_litre`` 0..``MAX_PRICE_MINOR_PER_LITRE`` (never
  float/bool/string; caller-supplied minor units only, no decimal/FX/price
  computation), timezone-aware ``effective_from``/``effective_to`` (aware
  datetime, ISO-8601 or finite epoch seconds normalized UTC microseconds;
  strict ``effective_to > effective_from``, half-open interval
  ``[effective_from, effective_to)``), strict boolean ``supersede``, bounded
  actor (default ``'system'``; secret-like actor text stored ``[REDACTED]``),
  optional bounded secret-free reason and injected clock or explicit aware
  ``at``. Extra keyword fields (market_price/currency/customer/contact/etc.)
  are rejected with fixed secret-free errors. Each record gets a generated or
  injector-supplied ``fpr_<24hex>`` id, status ``active``, revision 1,
  ``supersedes=[]``, UTC timestamps and a ``created`` history event.
  Per-tenant total record cap (including superseded records) is enforced
  transactionally; duplicate/conflict/limit/validation failures write neither
  price nor event.
- Overlap/supersede rules: records are scoped by exact tenant plus normalized
  ``(site_label, supplier_label, fuel_grade)`` keys. Active intervals in the
  same scope must not overlap: ``new_from < old_to AND old_from < new_to``;
  touching boundaries (``old_to == new_from``) and different scopes are
  allowed. Without ``supersede=True`` an overlapping create raises
  ``FuelPriceOverlapError`` status 409 with no mutation. With
  ``supersede=True`` (or via ``supersede_price``) all active overlapping
  records for that scope are atomically marked ``status='superseded'``,
  revision incremented, ``superseded_by=<new price_id>``, ``superseded_at``
  and actor recorded, and each gets a ``superseded`` history event; the new
  active record lists replaced ids in sorted ``supersedes``. Superseded records
  are retained/readable/history-preserving, are excluded from active overlap
  checks and price-as-at lookup, and are never revived/edited/deleted. Full-
  record supersede semantics: the whole superseded record is inactive for
  lookup, even for times not covered by the replacement interval.
- ``supersede_price(tenant_id, price_id, *, price_minor_per_litre=_UNSET,
  effective_from=_UNSET, effective_to=_UNSET, actor=None, at=None,
  reason=None)`` creates a replacement for one own-tenant active target using
  the same site/supplier/grade labels; omitted replacement price/interval
  default to the target's existing values. It atomically marks the target
  (and any other active same-scope records overlapping the replacement
  interval) superseded and returns the new public record. Missing/foreign
  targets raise generic ``FuelPriceNotFoundError``; already-superseded targets
  raise ``FuelPriceStateError('Fuel price is already superseded')``; failures
  roll back with no writes/events.
- ``get_price(tenant_id, price_id)`` returns one own-tenant public record or
  ``None`` for missing/foreign ids. Public record keys: ``tenant_id``,
  ``price_id``, ``site_label``, ``supplier_label``, ``fuel_grade``,
  ``price_minor_per_litre``, ``effective_from``, ``effective_to``, ``status``,
  ``is_active``, ``is_superseded``, ``revision``, ``supersedes``,
  ``superseded_by``, ``superseded_at``, ``superseded_by_actor``,
  ``created_by``, ``created_at``, allowlist honesty metadata, ``price_source``
  (``'caller_supplied_synthetic'``), ``market_data_fetched=False`` and
  ``external_calls=0``.
- ``list_prices(tenant_id, *, site_label=None, supplier_label=None,
  fuel_grade=None, status=None, limit=200, offset=0)`` returns own-tenant
  records newest-effective-first (``effective_from DESC, price_id ASC``) with
  validated optional filters and strict bounded pagination.
- ``price_as_at(tenant_id, *, site_label, supplier_label, fuel_grade, at=None)``
  (aliases ``lookup_price_as_at``/``get_price_as_at``) returns the own-tenant
  active record for the exact normalized labels/grade whose half-open interval
  contains the explicit/injected instant (start inclusive, end exclusive), or
  ``None`` when no active price matches; superseded records are excluded.
- ``list_history``/``list_audit(tenant_id, *, price_id=None, action=None,
  limit=200, offset=0)`` return chronological own-tenant append-only events
  with fixed structural JSON detail (no raw secrets/inputs). SQLite triggers
  reject record DELETE, protect immutable identity/price/interval/create
  fields and revision decreases, enforce active->superseded only, reject
  updates to superseded records and reject event UPDATE/DELETE. All
  validation/secret/overlap/state/notfound/limit/storage errors are fixed
  secret-free messages with status/code attributes and never echo raw inputs,
  labels, ids, reasons or paths. No network, email, supplier/buyer contact,
  sending, payment, provider, deployment, background-thread or external call
  occurs; synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

PRICES_TABLE = 'pilot_fuel_prices'
EVENTS_TABLE = 'pilot_fuel_price_events'
PRICE_ID_PREFIX = 'fpr_'
PRICE_ID_PATTERN = r'^fpr_[0-9a-f]{24}$'
PRICE_STATUSES = ('active', 'superseded')
EVENT_ACTIONS = ('created', 'superseded')
EXAMPLE_FUEL_GRADE_ALLOWLIST = (
    'example-grade-alpha',
    'example-grade-beta',
    'example-grade-gamma',
)
EXAMPLE_ALLOWLIST_LABEL = 'example-only-not-a-customer-commitment'
EXAMPLE_ALLOWLIST_NOTICE = (
    'Synthetic example fuel-grade labels only; not real fuel standards, '
    'market prices, supplier quotes or customer commitments.'
)
CUSTOM_ALLOWLIST_NOTICE = (
    'Caller-configured synthetic fuel-grade allowlist; not a real fuel '
    'standard or market price source.'
)
PRICE_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_PRICES_PER_TENANT = 1000
HARD_MAX_PRICES_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_LABEL_CHARS = 160
MAX_SUPPLIER_LABEL_CHARS = 160
MAX_FUEL_GRADE_CHARS = 64
MAX_ALLOWLIST_LABEL_CHARS = 100
MAX_ALLOWLIST_ENTRIES = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_PRICE_MINOR_PER_LITRE = 1_000_000_000
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_UNSET = object()

_GRADE_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
_PRICE_ID_RE = re.compile(PRICE_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_fuel_prices (
    tenant_id TEXT NOT NULL,
    price_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    supplier_key TEXT NOT NULL,
    fuel_grade TEXT NOT NULL,
    grade_key TEXT NOT NULL,
    price_minor_per_litre INTEGER NOT NULL CHECK(price_minor_per_litre >= 0),
    effective_from TEXT NOT NULL,
    effective_to TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','superseded')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    supersedes_json TEXT NOT NULL DEFAULT '[]',
    superseded_by TEXT,
    superseded_at TEXT,
    superseded_by_actor TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, price_id),
    CHECK(effective_to > effective_from)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_prices_scope
    ON pilot_fuel_prices(tenant_id, site_key, supplier_key, grade_key,
                         status, effective_from);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_prices_tenant_time
    ON pilot_fuel_prices(tenant_id, effective_from DESC, price_id);
CREATE TABLE IF NOT EXISTS pilot_fuel_price_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    price_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    fuel_grade TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','superseded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_price_events_tenant
    ON pilot_fuel_price_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_prices_no_delete
    BEFORE DELETE ON pilot_fuel_prices
    BEGIN SELECT RAISE(ABORT, 'pilot fuel prices are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_prices_immutable
    BEFORE UPDATE ON pilot_fuel_prices
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.price_id IS NOT OLD.price_id
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.supplier_label IS NOT OLD.supplier_label
      OR NEW.supplier_key IS NOT OLD.supplier_key
      OR NEW.fuel_grade IS NOT OLD.fuel_grade
      OR NEW.grade_key IS NOT OLD.grade_key
      OR NEW.price_minor_per_litre IS NOT OLD.price_minor_per_litre
      OR NEW.effective_from IS NOT OLD.effective_from
      OR NEW.effective_to IS NOT OLD.effective_to
      OR NEW.supersedes_json IS NOT OLD.supersedes_json
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot fuel price immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_prices_status_transition
    BEFORE UPDATE OF status ON pilot_fuel_prices
    WHEN NOT (OLD.status = 'active' AND NEW.status = 'superseded')
    BEGIN SELECT RAISE(ABORT, 'pilot fuel price invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_prices_superseded_final
    BEFORE UPDATE ON pilot_fuel_prices
    WHEN OLD.status = 'superseded'
    BEGIN SELECT RAISE(ABORT, 'superseded pilot fuel prices are final'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_price_events_no_delete
    BEFORE DELETE ON pilot_fuel_price_events
    BEGIN SELECT RAISE(ABORT, 'pilot fuel price events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_price_events_no_update
    BEFORE UPDATE ON pilot_fuel_price_events
    BEGIN SELECT RAISE(ABORT, 'pilot fuel price events are append-only'); END;
"""


class FuelPriceError(ValueError):
    """Fixed, secret-free fuel price registry error base."""

    status = 400
    code = 'fuel_price_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FuelPriceValidationError(FuelPriceError):
    status = 422
    code = 'fuel_price_validation_error'


class FuelPriceSecretError(FuelPriceValidationError):
    code = 'fuel_price_secret_error'


class FuelPriceOverlapError(FuelPriceError):
    status = 409
    code = 'fuel_price_overlap'


class FuelPriceStateError(FuelPriceError):
    status = 409
    code = 'fuel_price_state_error'


class FuelPriceNotFoundError(FuelPriceError):
    status = 404
    code = 'fuel_price_not_found'


class FuelPriceLimitError(FuelPriceError):
    status = 409
    code = 'fuel_price_limit_reached'


class FuelPriceStorageError(FuelPriceError):
    status = 503
    code = 'fuel_price_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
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
        raise FuelPriceValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise FuelPriceSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars):
    if not isinstance(value, str):
        raise FuelPriceValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelPriceValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise FuelPriceValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise FuelPriceValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise FuelPriceSecretError(
            label + ' must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise FuelPriceValidationError(label + ' is invalid')
    return cleaned, key


def _clean_price_id(price_id):
    if (not isinstance(price_id, str)
            or _PRICE_ID_RE.fullmatch(price_id) is None):
        raise FuelPriceValidationError('price_id is invalid')
    if _SECRET_TEXT.search(price_id):
        raise FuelPriceSecretError('price_id must not contain secret values')
    return price_id


def _normalise_grade(value):
    if not isinstance(value, str):
        raise FuelPriceValidationError('fuel_grade is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelPriceValidationError('fuel_grade is invalid')
    cleaned = value.strip().lower()
    if _SECRET_TEXT.search(cleaned):
        raise FuelPriceSecretError(
            'fuel_grade must not contain secret-like values')
    if (
        not cleaned
        or len(cleaned) > MAX_FUEL_GRADE_CHARS
        or _GRADE_RE.fullmatch(cleaned) is None
    ):
        raise FuelPriceValidationError('fuel_grade is invalid')
    return cleaned


def _normalise_allowlist(allowed_fuel_grades):
    if allowed_fuel_grades is None:
        values = list(EXAMPLE_FUEL_GRADE_ALLOWLIST)
    else:
        if (isinstance(allowed_fuel_grades, (str, bytes))
                or not hasattr(allowed_fuel_grades, '__iter__')):
            raise FuelPriceValidationError(
                'allowed_fuel_grades must be an iterable of fuel-grade labels')
        values = list(allowed_fuel_grades)
    if not values:
        raise FuelPriceValidationError(
            'allowed_fuel_grades must not be empty')
    if len(values) > MAX_ALLOWLIST_ENTRIES:
        raise FuelPriceValidationError(
            f'allowed_fuel_grades must contain at most {MAX_ALLOWLIST_ENTRIES} entries')
    cleaned = []
    for item in values:
        try:
            grade = _normalise_grade(item)
        except FuelPriceError as exc:
            if isinstance(exc, FuelPriceSecretError):
                raise
            raise FuelPriceValidationError(
                'allowed_fuel_grades contains an invalid label') from None
        if grade in cleaned:
            raise FuelPriceValidationError(
                'allowed_fuel_grades must not contain duplicate labels')
        cleaned.append(grade)
    return tuple(sorted(cleaned))


def _clean_allowlist_label(value):
    if value is None:
        return 'caller-configured'
    if not isinstance(value, str):
        raise FuelPriceValidationError('allowlist_label is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise FuelPriceValidationError('allowlist_label is invalid')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_ALLOWLIST_LABEL_CHARS:
        raise FuelPriceValidationError('allowlist_label is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise FuelPriceSecretError(
            'allowlist_label must not contain secret-like values')
    if cleaned == EXAMPLE_ALLOWLIST_LABEL:
        raise FuelPriceValidationError('allowlist_label is invalid')
    return cleaned


def _clean_price(value):
    if type(value) is not int:
        raise FuelPriceValidationError(
            'price_minor_per_litre must be an integer from 0 to %d'
            % MAX_PRICE_MINOR_PER_LITRE)
    if not 0 <= value <= MAX_PRICE_MINOR_PER_LITRE:
        raise FuelPriceValidationError(
            'price_minor_per_litre must be an integer from 0 to %d'
            % MAX_PRICE_MINOR_PER_LITRE)
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FuelPriceValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise FuelPriceValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise FuelPriceValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise FuelPriceValidationError('reason is invalid')
    if not _valid_utf8(reason) or _has_control(reason):
        raise FuelPriceValidationError('reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS:
        raise FuelPriceValidationError(
            f'reason must be at most {MAX_REASON_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise FuelPriceSecretError(
            'reason must not contain secret-like values')
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise FuelPriceValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise FuelPriceValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise FuelPriceValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise FuelPriceValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FuelPriceValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise FuelPriceValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FuelPriceValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FuelPriceValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _validate_effective_interval(effective_from, effective_to):
    start = _coerce_instant(
        effective_from, 'effective_from must be a timezone-aware timestamp')
    end = _coerce_instant(
        effective_to, 'effective_to must be a timezone-aware timestamp')
    if end <= start:
        raise FuelPriceValidationError(
            'effective_to must be after effective_from')
    return _iso(start), _iso(end)


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FuelPriceValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FuelPriceValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in PRICE_STATUSES:
        raise FuelPriceValidationError(
            'status must be one of: ' + ', '.join(PRICE_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise FuelPriceValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotFuelPriceRegistry:
    """Private SQLite-backed tenant-scoped fuel price registry + history."""

    def __init__(self, path, *, allowed_fuel_grades=None, allowlist_label=None,
                 now=None, id_generator=None,
                 max_prices_per_tenant=DEFAULT_MAX_PRICES_PER_TENANT):
        if now is not None and not callable(now):
            raise FuelPriceValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FuelPriceValidationError('id_generator must be callable')
        if (type(max_prices_per_tenant) is not int
                or not 1 <= max_prices_per_tenant
                <= HARD_MAX_PRICES_PER_TENANT):
            raise FuelPriceValidationError(
                'max_prices_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PRICES_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_prices_per_tenant = max_prices_per_tenant
        self._allowed_grades = _normalise_allowlist(allowed_fuel_grades)
        self.allowlist_is_example = (
            self._allowed_grades
            == tuple(sorted(EXAMPLE_FUEL_GRADE_ALLOWLIST)))
        if self.allowlist_is_example:
            self.allowlist_label = EXAMPLE_ALLOWLIST_LABEL
            self.allowlist_notice = EXAMPLE_ALLOWLIST_NOTICE
        else:
            self.allowlist_label = _clean_allowlist_label(allowlist_label)
            self.allowlist_notice = CUSTOM_ALLOWLIST_NOTICE
        self._allowed_set = frozenset(self._allowed_grades)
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
            if not self._memory:
                os.chmod(self.path, 0o600)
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
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None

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

    @property
    def allowed_fuel_grades(self):
        """Configured fuel-grade allowlist (sorted canonical tuple copy)."""
        return tuple(self._allowed_grades)

    def validate_fuel_grade(self, fuel_grade):
        """Validate fuel-grade syntax and configured allowlist membership."""
        cleaned = _normalise_grade(fuel_grade)
        if cleaned not in self._allowed_set:
            raise FuelPriceValidationError(
                'Fuel grade is not in the configured allowlist')
        return cleaned

    def _require_open(self):
        if self._closed or self._db is None:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable')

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
            raise FuelPriceValidationError(
                'Fuel price registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Fuel price registry clock is invalid')
        except FuelPriceValidationError:
            raise FuelPriceValidationError(
                'Fuel price registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_price_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PRICE_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PRICE_ID_PREFIX)
                except Exception:
                    raise FuelPriceValidationError(
                        'Fuel price id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _PRICE_ID_RE.fullmatch(candidate) is None):
                    raise FuelPriceValidationError(
                        'Fuel price id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_fuel_prices'
                ' WHERE tenant_id=? AND price_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise FuelPriceStorageError('Could not allocate fuel price id')

    def _fetch_price_locked(self, tenant_id, price_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_fuel_prices'
                ' WHERE tenant_id=? AND price_id=?',
                (tenant_id, price_id)).fetchone()
        except sqlite3.Error:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None

    @staticmethod
    def _json_list(raw):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None
        if (not isinstance(value, list)
                or not all(isinstance(item, str) for item in value)):
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable')
        return value

    def _public_price(self, row):
        supersedes = self._json_list(row['supersedes_json'])
        return {
            'tenant_id': row['tenant_id'],
            'price_id': row['price_id'],
            'site_label': row['site_label'],
            'supplier_label': row['supplier_label'],
            'fuel_grade': row['fuel_grade'],
            'price_minor_per_litre': int(row['price_minor_per_litre']),
            'effective_from': row['effective_from'],
            'effective_to': row['effective_to'],
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_superseded': row['status'] == 'superseded',
            'revision': int(row['revision']),
            'supersedes': supersedes,
            'superseded_by': row['superseded_by'],
            'superseded_at': row['superseded_at'],
            'superseded_by_actor': row['superseded_by_actor'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'fuel_grade_allowlist_example_only': self.allowlist_is_example,
            'fuel_grade_allowlist_label': self.allowlist_label,
            'fuel_grade_allowlist_notice': self.allowlist_notice,
            'price_source': PRICE_SOURCE,
            'market_data_fetched': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'price_id': row['price_id'],
            'site_label': row['site_label'],
            'supplier_label': row['supplier_label'],
            'fuel_grade': row['fuel_grade'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, price_id, site_label,
                             supplier_label, fuel_grade, action, actor, at,
                             detail):
        try:
            encoded = _canonical_json(detail)
            self._db.execute(
                'INSERT INTO pilot_fuel_price_events('
                'tenant_id, price_id, site_label, supplier_label, fuel_grade,'
                ' action, actor, at, detail) VALUES(?,?,?,?,?,?,?,?,?)',
                (tenant_id, price_id, site_label, supplier_label, fuel_grade,
                 action, actor, at, encoded))
        except (TypeError, ValueError, sqlite3.Error):
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None

    def _find_overlapping_active_locked(self, tenant_id, site_key,
                                        supplier_key, grade_key, start_iso,
                                        end_iso):
        try:
            rows = self._db.execute(
                'SELECT * FROM pilot_fuel_prices'
                ' WHERE tenant_id=? AND site_key=? AND supplier_key=?'
                ' AND grade_key=? AND status=?'
                ' AND effective_from < ? AND effective_to > ?'
                ' ORDER BY effective_from ASC, price_id ASC',
                (tenant_id, site_key, supplier_key, grade_key, 'active',
                 end_iso, start_iso)).fetchall()
        except sqlite3.Error:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None
        return list(rows)

    def _insert_price_locked(self, tenant_id, site_label, site_key,
                             supplier_label, supplier_key, fuel_grade, price,
                             start_iso, end_iso, actor, stamp, *,
                             supersede, target_price_id, reason):
        target_row = None
        if target_price_id is not None:
            target_row = self._fetch_price_locked(tenant_id, target_price_id)
            if target_row is None:
                raise FuelPriceNotFoundError('Fuel price not found')
            if target_row['status'] != 'active':
                raise FuelPriceStateError('Fuel price is already superseded')
        overlapping = self._find_overlapping_active_locked(
            tenant_id, site_key, supplier_key, fuel_grade, start_iso, end_iso)
        if target_row is not None:
            if target_row['price_id'] not in {
                    row['price_id'] for row in overlapping}:
                overlapping.insert(0, target_row)
        elif overlapping and not supersede:
            raise FuelPriceOverlapError(
                'Fuel price effective interval overlaps an existing price '
                'for this scope')
        replaced_rows = overlapping if supersede else []
        superseded_ids = sorted(row['price_id'] for row in replaced_rows)
        try:
            count_row = self._db.execute(
                'SELECT COUNT(*) FROM pilot_fuel_prices'
                ' WHERE tenant_id=?', (tenant_id,)).fetchone()
        except sqlite3.Error:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None
        if int(count_row[0]) + 1 > self.max_prices_per_tenant:
            raise FuelPriceLimitError(
                'Fuel price record limit reached for this tenant')
        new_id = self._new_price_id_locked(tenant_id)
        created_detail = {
            'price_minor_per_litre': price,
            'effective_from': start_iso,
            'effective_to': end_iso,
            'status': 'active',
            'revision': 1,
            'supersedes': superseded_ids,
            'price_source': PRICE_SOURCE,
            'market_data_fetched': False,
            'external_calls': 0,
        }
        if reason is not None:
            created_detail['reason'] = reason
        for row in replaced_rows:
            old_id = row['price_id']
            new_revision = int(row['revision']) + 1
            superseded_detail = {
                'superseded_by': new_id,
                'previous_status': 'active',
                'new_status': 'superseded',
                'revision': new_revision,
            }
            if reason is not None:
                superseded_detail['reason'] = reason
            self._db.execute(
                'UPDATE pilot_fuel_prices SET status=?, revision=?,'
                ' superseded_by=?, superseded_at=?, superseded_by_actor=?'
                ' WHERE tenant_id=? AND price_id=? AND status=?',
                ('superseded', new_revision, new_id, stamp, actor,
                 tenant_id, old_id, 'active'))
            self._append_event_locked(
                tenant_id, old_id, row['site_label'], row['supplier_label'],
                row['fuel_grade'], 'superseded', actor, stamp,
                superseded_detail)
        supersedes_json = json.dumps(superseded_ids, separators=(',', ':'))
        try:
            self._db.execute(
                'INSERT INTO pilot_fuel_prices('
                'tenant_id, price_id, site_label, site_key, supplier_label,'
                ' supplier_key, fuel_grade, grade_key, price_minor_per_litre,'
                ' effective_from, effective_to, status, revision,'
                ' supersedes_json, superseded_by, superseded_at,'
                ' superseded_by_actor, created_by, created_at)'
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,'active',1,?,NULL,NULL,NULL,?,?)",
                (tenant_id, new_id, site_label, site_key, supplier_label,
                 supplier_key, fuel_grade, fuel_grade, price, start_iso,
                 end_iso, supersedes_json, actor, stamp))
        except sqlite3.Error:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable') from None
        self._append_event_locked(
            tenant_id, new_id, site_label, supplier_label, fuel_grade,
            'created', actor, stamp, created_detail)
        row = self._fetch_price_locked(tenant_id, new_id)
        if row is None:
            raise FuelPriceStorageError(
                'Fuel price registry storage unavailable')
        return self._public_price(row)

    def create_price(self, tenant_id, *, site_label, supplier_label,
                     fuel_grade, price_minor_per_litre, effective_from,
                     effective_to, supersede=False, actor=None, at=None,
                     reason=None, **extra):
        """Create one caller-supplied synthetic own-tenant fuel price."""
        if extra:
            raise FuelPriceValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(
            site_label, 'site_label', MAX_SITE_LABEL_CHARS)
        supplier_display, supplier_key = _clean_label(
            supplier_label, 'supplier_label', MAX_SUPPLIER_LABEL_CHARS)
        grade = self.validate_fuel_grade(fuel_grade)
        price = _clean_price(price_minor_per_litre)
        start_iso, end_iso = _validate_effective_interval(
            effective_from, effective_to)
        if type(supersede) is not bool:
            raise FuelPriceValidationError('supersede must be a boolean')
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                result = self._insert_price_locked(
                    tenant_id, site_display, site_key, supplier_display,
                    supplier_key, grade, price, start_iso, end_iso, actor,
                    stamp, supersede=supersede, target_price_id=None,
                    reason=reason)
                self._db.commit()
            except FuelPriceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelPriceStorageError(
                    'Fuel price registry storage unavailable') from None
            return result

    def supersede_price(self, tenant_id, price_id, *,
                        price_minor_per_litre=_UNSET,
                        effective_from=_UNSET, effective_to=_UNSET,
                        actor=None, at=None, reason=None, **extra):
        """Create a replacement price and atomically supersede its target."""
        if extra:
            raise FuelPriceValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        price_id = _clean_price_id(price_id)
        if price_minor_per_litre is not _UNSET:
            price_minor_per_litre = _clean_price(price_minor_per_litre)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                target = self._fetch_price_locked(tenant_id, price_id)
                if target is None:
                    raise FuelPriceNotFoundError('Fuel price not found')
                if target['status'] != 'active':
                    raise FuelPriceStateError(
                        'Fuel price is already superseded')
                price = (
                    int(target['price_minor_per_litre'])
                    if price_minor_per_litre is _UNSET
                    else price_minor_per_litre)
                raw_start = (
                    target['effective_from'] if effective_from is _UNSET
                    else effective_from)
                raw_end = (
                    target['effective_to'] if effective_to is _UNSET
                    else effective_to)
                start_iso, end_iso = _validate_effective_interval(
                    raw_start, raw_end)
                result = self._insert_price_locked(
                    tenant_id, target['site_label'], target['site_key'],
                    target['supplier_label'], target['supplier_key'],
                    target['fuel_grade'], price, start_iso, end_iso, actor,
                    stamp, supersede=True, target_price_id=price_id,
                    reason=reason)
                self._db.commit()
            except FuelPriceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelPriceStorageError(
                    'Fuel price registry storage unavailable') from None
            return result

    def get_price(self, tenant_id, price_id):
        """Return one own-tenant public price record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        price_id = _clean_price_id(price_id)
        with self._lock:
            self._require_open()
            row = self._fetch_price_locked(tenant_id, price_id)
        return None if row is None else self._public_price(row)

    def list_prices(self, tenant_id, *, site_label=None, supplier_label=None,
                    fuel_grade=None, status=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """List own-tenant prices deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_label is not None:
            _display, site_key = _clean_label(
                site_label, 'site_label', MAX_SITE_LABEL_CHARS)
            clauses.append('site_key=?')
            params.append(site_key)
        if supplier_label is not None:
            _display, supplier_key = _clean_label(
                supplier_label, 'supplier_label', MAX_SUPPLIER_LABEL_CHARS)
            clauses.append('supplier_key=?')
            params.append(supplier_key)
        if fuel_grade is not None:
            grade = self.validate_fuel_grade(fuel_grade)
            clauses.append('grade_key=?')
            params.append(grade)
        if status is not None:
            status = _clean_status_filter(status)
            clauses.append('status=?')
            params.append(status)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_fuel_prices WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY effective_from DESC, price_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelPriceStorageError(
                    'Fuel price registry storage unavailable') from None
            return [self._public_price(row) for row in rows]

    def price_as_at(self, tenant_id, *, site_label, supplier_label,
                    fuel_grade, at=None):
        """Return the active own-tenant price covering instant ``at`` or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        _site_display, site_key = _clean_label(
            site_label, 'site_label', MAX_SITE_LABEL_CHARS)
        _supplier_display, supplier_key = _clean_label(
            supplier_label, 'supplier_label', MAX_SUPPLIER_LABEL_CHARS)
        grade = self.validate_fuel_grade(fuel_grade)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                row = self._db.execute(
                    'SELECT * FROM pilot_fuel_prices'
                    ' WHERE tenant_id=? AND site_key=? AND supplier_key=?'
                    ' AND grade_key=? AND status=?'
                    ' AND effective_from <= ? AND effective_to > ?'
                    ' ORDER BY effective_from DESC, price_id ASC LIMIT 1',
                    (tenant_id, site_key, supplier_key, grade, 'active',
                     stamp, stamp)).fetchone()
            except sqlite3.Error:
                raise FuelPriceStorageError(
                    'Fuel price registry storage unavailable') from None
            return None if row is None else self._public_price(row)

    lookup_price_as_at = price_as_at
    get_price_as_at = price_as_at

    def list_history(self, tenant_id, *, price_id=None, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only price history events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if price_id is not None:
            price_id = _clean_price_id(price_id)
            clauses.append('price_id=?')
            params.append(price_id)
        if action is not None:
            action = _clean_action_filter(action)
            clauses.append('action=?')
            params.append(action)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_fuel_price_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelPriceStorageError(
                    'Fuel price registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history


PilotFuelPriceStore = PilotFuelPriceRegistry
FuelPriceRegistry = PilotFuelPriceRegistry
FuelPriceStore = PilotFuelPriceRegistry

__all__ = [
    'PRICES_TABLE',
    'EVENTS_TABLE',
    'PRICE_ID_PREFIX',
    'PRICE_ID_PATTERN',
    'PRICE_STATUSES',
    'EVENT_ACTIONS',
    'EXAMPLE_FUEL_GRADE_ALLOWLIST',
    'EXAMPLE_ALLOWLIST_LABEL',
    'EXAMPLE_ALLOWLIST_NOTICE',
    'CUSTOM_ALLOWLIST_NOTICE',
    'PRICE_SOURCE',
    'DEFAULT_MAX_PRICES_PER_TENANT',
    'HARD_MAX_PRICES_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_SITE_LABEL_CHARS',
    'MAX_SUPPLIER_LABEL_CHARS',
    'MAX_FUEL_GRADE_CHARS',
    'MAX_ALLOWLIST_LABEL_CHARS',
    'MAX_ALLOWLIST_ENTRIES',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'MAX_PRICE_MINOR_PER_LITRE',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'FuelPriceError',
    'FuelPriceValidationError',
    'FuelPriceSecretError',
    'FuelPriceOverlapError',
    'FuelPriceStateError',
    'FuelPriceNotFoundError',
    'FuelPriceLimitError',
    'FuelPriceStorageError',
    'PilotFuelPriceRegistry',
    'PilotFuelPriceStore',
    'FuelPriceRegistry',
    'FuelPriceStore',
]

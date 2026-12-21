"""Tenant-scoped pilot currency and exchange-rate registry backend (A379).

Audit of existing fuel-price/billing-ledger/invoice code before adding this
module (2026-12-21):
- ``pilot_fuel_prices.py`` (A372) stores caller-supplied integer minor-unit
  per-litre fuel prices with site/supplier/grade labels, effective-from/to
  overrides and overlap/supersede rules; it has no currency codes, exchange
  rates, decimal conversion or latest-rate-as-of-timestamp lookup.
- ``pilot_billing_ledger.py`` (A355) stores append-only usage charge/reversal
  entries with caller-supplied integer minor-unit amounts and a fixed
  currency allowlist; it explicitly computes no price/rate/FX conversion or
  cross-currency arithmetic, keeps currencies separate and has no exchange-rate
  records or conversion math.
- ``pilot_invoices.py`` (A357) copies a single currency's caller-supplied
  period totals into immutable invoice drafts and never accepts/stores a
  price, rate, tax, discount, FX or conversion field.
- Supplier, contracts, purchase orders, cost centres, fuel cards, fuel prices,
  fuel batches/forecast/thresholds/orders and readings/runway modules cover
  other domains and contain no currency exchange-rate registry or conversion
  capability. Repo-wide grep found no exchange-rate/currency-conversion module;
  no existing capability was found to extend or duplicate, so A379 adds ONE
  new standalone stdlib module + NEW synthetic tests without editing
  ``mining_server.py``, ``scripts/atlasiq``, OpenAPI or any other lane's files.

Public contract (stdlib only; synthetic/local use):
- Constants: ``RATE_ID_PREFIX='fxr_'``,
  ``RATE_ID_PATTERN=r'^fxr_[0-9a-f]{24}$'``,
  ``EVENT_ACTIONS=('rate_recorded',)``,
  ``DEFAULT_SOURCE_LABEL='caller-supplied-synthetic'``,
  ``RATE_SOURCE='caller_supplied_synthetic'``, ``MAX_RATE=10**9``,
  ``MAX_AMOUNT=10**15``, ``MAX_DECIMAL_PLACES=12``,
  ``CONVERSION_DECIMAL_PLACES=6``, ``CONVERSION_ROUNDING='ROUND_HALF_UP'``,
  bounded ``DEFAULT_MAX_RATES_PER_TENANT=5000`` /
  ``HARD_MAX_RATES_PER_TENANT=20000``, list bounds and length limits.
- ``PilotCurrencyRateRegistry(path, *, now=None, id_generator=None,
  max_rates_per_tenant=5000)`` (aliases ``PilotCurrencyRateStore``,
  ``CurrencyRateRegistry``, ``CurrencyRateStore``) stores immutable own-tenant
  rate records and append-only audit events in private SQLite tables
  ``pilot_currency_rates`` and ``pilot_currency_rate_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink/blocker
  paths rejected before touching parents; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future coordinated wiring so existing backup/restore snapshots include
  both tables without adding a database file. Schema has no customer names,
  contact details, live feed URL, provider credentials, secrets, tokens or
  passwords; caller-supplied synthetic rates only — no live FX feed, real
  market rate, external provider or network call exists or is claimed.
- Currency code validation: base/quote labels must be exactly three uppercase
  ASCII letters (``A-Z``) and must differ; lowercase, digits, spaces, symbols,
  non-strings and same-currency pairs are rejected with fixed secret-free
  errors. Codes are opaque caller-supplied synthetic three-letter labels, not
  assertions about real currencies or legal/tax status.
- Decimal validation: rate accepts Decimal, int, float (finite, converted via
  its decimal string), or plain decimal string with digits and optional
  fractional part; bool/None/NaN/Infinity/signs/exponents/other objects are
  rejected. Rate must be strictly positive and at most ``MAX_RATE`` with at
  most 12 fractional decimal places after canonical trailing-zero removal;
  public ``rate`` is a canonical plain-decimal string (no scientific notation).
  Amount inputs for conversion accept the same forms, zero or positive, up to
  ``MAX_AMOUNT`` and at most 12 fractional decimal places. No pricing/rate/
  FX/interest/tax computation beyond multiplying the caller-supplied amount
  by the caller-supplied stored rate and rounding to six decimal places using
  exact Decimal arithmetic with ``ROUND_HALF_UP`` in a high-precision local
  context.
- ``record_rate(tenant_id, base_currency, quote_currency, rate, *,
  effective_at=None, source_label=None, actor=None, at=None)`` validates clean
  bounded tenant, uppercase 3-letter base/quote codes (distinct), bounded
  positive decimal rate, optional source label (default
  ``'caller-supplied-synthetic'``; trimmed UTF-8/control-free/secret-free
  bounded label), bounded actor (default ``'system'``; secret-like actor text
  stored ``[REDACTED]``), optional timezone-aware ``effective_at`` (aware
  datetime, ISO-8601 or finite epoch seconds normalized UTC microseconds;
  defaults to the operation instant) and injected clock/explicit aware ``at``
  for ``recorded_at``/event timestamp. Extra keyword fields (live_rate/fx_feed/
  provider/api_key/currency_name/customer/etc.) are rejected with fixed
  secret-free errors. Creates an immutable generated/injector ``fxr_<24hex>``
  record with public keys ``tenant_id``, ``rate_id``, ``base_currency``,
  ``quote_currency``, ``rate``, ``effective_at``, ``source_label``,
  ``recorded_at``, ``recorded_by``, ``rate_source='caller_supplied_synthetic'``,
  ``live_fx_feed=False`` and ``external_calls=0``, plus one ``rate_recorded``
  append-only history event; per-tenant total record cap enforced transactionally;
  all failures write neither record nor event.
- ``get_rate(tenant_id, rate_id)`` returns one own-tenant public record or
  ``None`` for missing/foreign ids. ``list_rates(tenant_id, *,
  base_currency=None, quote_currency=None, limit=200, offset=0)`` returns
  own-tenant records ordered newest-effective/insertion first
  (``effective_at DESC, rowid DESC``) with validated optional currency filters
  and strict bounded pagination.
- ``latest_rate(tenant_id, *, base_currency, quote_currency, at=None)`` returns
  the latest own-tenant record for the exact direct pair with
  ``effective_at <= as_of`` (where ``as_of`` is explicit aware ``at`` or the
  injected clock instant), tie-broken by latest insertion order; returns
  ``None`` when no matching effective record exists. Repeated effective
  timestamps are allowed and deterministically resolved by insertion order;
  reverse pairs/triangulation are not inferred. Codes must be distinct.
- ``convert_amount(amount, rate)`` is a pure deterministic helper returning a
  canonical six-decimal string using exact Decimal multiplication and
  ``ROUND_HALF_UP``; invalid amount/rate values raise the same fixed
  secret-free validation errors.
- ``convert(tenant_id, *, amount, from_currency, to_currency, at=None)``
  evaluates conversion at the explicit/injected instant. Same-currency
  conversion is identity rate 1 without requiring a stored rate (amount is
  still rounded to six decimals with ``ROUND_HALF_UP``). Cross-currency
  conversion requires a direct stored rate for ``(from_currency, to_currency)``
  effective at or before the evaluation instant and returns deterministic
  keys: ``tenant_id``, ``from_currency``, ``to_currency``, ``amount`` (canonical
  input), ``rate`` (canonical stored rate or ``'1'``), ``converted_amount``
  (six-decimal string), ``rate_id``, ``effective_at``, ``source_label``,
  ``evaluated_at``, ``decimal_places=6``, ``rounding='ROUND_HALF_UP'``,
  ``rate_source='caller_supplied_synthetic'``, ``live_fx_feed=False``,
  ``external_calls=0``. Missing effective direct rate raises generic
  ``CurrencyRateNotFoundError('Exchange rate not found for currency pair')``
  status 404 without echoing inputs; reverse pair/triangulation is not
  performed.
- ``list_history(tenant_id, *, rate_id=None, base_currency=None,
  quote_currency=None, action=None, limit=200, offset=0)`` (aliases
  ``list_audit``/``rate_history``/``list_rate_history``) returns chronological
  own-tenant append-only events with fixed structural keys ``event_id``,
  ``tenant_id``, ``rate_id``, ``base_currency``, ``quote_currency``, ``rate``,
  ``effective_at``, ``source_label``, ``action``, ``actor``, ``at``,
  ``rate_source``, ``live_fx_feed=False`` and ``external_calls=0``. SQLite
  triggers abort UPDATE/DELETE on both rates and events, so records cannot be
  edited/deleted; corrections are new append-only records with later
  effective/insertion ordering. Every read/write filters by own ``tenant_id``;
  same ids/pairs/effective timestamps may exist independently across tenants;
  foreign/missing ids return ``None``/empty/not-found generically.
- All validation/secret/notfound/limit/storage errors are fixed secret-free
  messages with status/code attributes and never echo raw inputs, currency
  labels, rates, source labels, ids, paths or secret-like values. No network,
  email, supplier/buyer contact, sending, payment, provider, deployment,
  background-thread or external call occurs; synthetic tests only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

RATES_TABLE = 'pilot_currency_rates'
EVENTS_TABLE = 'pilot_currency_rate_events'
RATE_ID_PREFIX = 'fxr_'
RATE_ID_PATTERN = r'^fxr_[0-9a-f]{24}$'
EVENT_ACTIONS = ('rate_recorded',)
DEFAULT_SOURCE_LABEL = 'caller-supplied-synthetic'
RATE_SOURCE = 'caller_supplied_synthetic'
CURRENCY_CODE_LENGTH = 3
MAX_RATE = Decimal('1000000000')
MAX_AMOUNT = Decimal('1000000000000000')
MAX_DECIMAL_PLACES = 12
CONVERSION_DECIMAL_PLACES = 6
CONVERSION_ROUNDING = 'ROUND_HALF_UP'
DEFAULT_MAX_RATES_PER_TENANT = 5000
HARD_MAX_RATES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_SOURCE_LABEL_CHARS = 120
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_RATE_ID_RE = re.compile(RATE_ID_PATTERN)
_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_CURRENCY_RE = re.compile(r'^[A-Z]{3}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_QUANTUM = Decimal('0.000001')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_currency_rates (
    tenant_id TEXT NOT NULL,
    rate_id TEXT NOT NULL,
    base_currency TEXT NOT NULL,
    quote_currency TEXT NOT NULL,
    rate TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    source_label TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, rate_id),
    CHECK(base_currency <> quote_currency),
    CHECK(length(base_currency) = 3),
    CHECK(length(quote_currency) = 3)
);
CREATE INDEX IF NOT EXISTS idx_pilot_currency_rates_pair_time
    ON pilot_currency_rates(tenant_id, base_currency, quote_currency,
                            effective_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_currency_rates_tenant_time
    ON pilot_currency_rates(tenant_id, effective_at DESC);
CREATE TABLE IF NOT EXISTS pilot_currency_rate_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    rate_id TEXT NOT NULL,
    base_currency TEXT NOT NULL,
    quote_currency TEXT NOT NULL,
    rate TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    source_label TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('rate_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_currency_rate_events_tenant
    ON pilot_currency_rate_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_currency_rates_no_update
    BEFORE UPDATE ON pilot_currency_rates
    BEGIN SELECT RAISE(ABORT, 'pilot currency rates are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_currency_rates_no_delete
    BEFORE DELETE ON pilot_currency_rates
    BEGIN SELECT RAISE(ABORT, 'pilot currency rates are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_currency_rate_events_no_update
    BEFORE UPDATE ON pilot_currency_rate_events
    BEGIN SELECT RAISE(ABORT, 'pilot currency rate events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_currency_rate_events_no_delete
    BEFORE DELETE ON pilot_currency_rate_events
    BEGIN SELECT RAISE(ABORT, 'pilot currency rate events are append-only'); END;
"""


class CurrencyRateError(ValueError):
    """Fixed, secret-free currency rate registry error base."""

    status = 400
    code = 'currency_rate_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class CurrencyRateValidationError(CurrencyRateError):
    status = 422
    code = 'currency_rate_validation_error'


class CurrencyRateSecretError(CurrencyRateValidationError):
    code = 'currency_rate_secret_error'


class CurrencyRateNotFoundError(CurrencyRateError):
    status = 404
    code = 'currency_rate_not_found'


class CurrencyRateLimitError(CurrencyRateError):
    status = 409
    code = 'currency_rate_limit_reached'


class CurrencyRateStorageError(CurrencyRateError):
    status = 503
    code = 'currency_rate_storage_unavailable'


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
        raise CurrencyRateValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise CurrencyRateSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_currency_code(value, label='currency_code'):
    if not isinstance(value, str) or _CURRENCY_RE.fullmatch(value) is None:
        raise CurrencyRateValidationError(
            label + ' must be a 3-letter uppercase ASCII code')
    return value


def _clean_rate_id(rate_id):
    if (not isinstance(rate_id, str)
            or _RATE_ID_RE.fullmatch(rate_id) is None):
        raise CurrencyRateValidationError('rate_id is invalid')
    return rate_id


def _canonical_decimal(value, label, *, positive, max_value):
    if isinstance(value, bool) or value is None:
        raise CurrencyRateValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise CurrencyRateValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if not value or value != value.strip() or len(value) > 80:
            raise CurrencyRateValidationError(
                label + ' must be a plain bounded decimal string')
        if _DECIMAL_RE.fullmatch(value) is None:
            raise CurrencyRateValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise CurrencyRateValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise CurrencyRateValidationError(
            label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise CurrencyRateValidationError(
            label + ' must be a finite bounded decimal')
    if positive:
        if parsed <= 0:
            raise CurrencyRateValidationError(
                label + ' must be a positive bounded decimal')
    elif parsed < 0:
        raise CurrencyRateValidationError(
            label + ' must be a zero-or-more bounded decimal')
    if parsed > max_value:
        raise CurrencyRateValidationError(
            label + ' exceeds the configured bound')
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    if '.' in text and len(text.split('.', 1)[1]) > MAX_DECIMAL_PLACES:
        raise CurrencyRateValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _canonical_rate(value, label='rate'):
    return _canonical_decimal(value, label, positive=True, max_value=MAX_RATE)


def _canonical_amount(value, label='amount'):
    return _canonical_decimal(
        value, label, positive=False, max_value=MAX_AMOUNT)


def _convert_decimals(amount, rate):
    with localcontext() as context:
        context.prec = 80
        raw = amount * rate
        converted = raw.quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    text = format(converted, 'f')
    if text.startswith('-0') and converted == 0:
        text = text[1:]
    return text


def convert_amount(amount, rate):
    """Return canonical six-decimal conversion string using ROUND_HALF_UP."""
    amount_text = _canonical_amount(amount, 'amount')
    rate_text = _canonical_rate(rate, 'rate')
    return _convert_decimals(Decimal(amount_text), Decimal(rate_text))


def _clean_source_label(value):
    if value is None:
        return DEFAULT_SOURCE_LABEL
    if not isinstance(value, str):
        raise CurrencyRateValidationError('source_label is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise CurrencyRateValidationError('source_label is invalid')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_SOURCE_LABEL_CHARS:
        raise CurrencyRateValidationError('source_label is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise CurrencyRateSecretError(
            'source_label must not contain secret-like values')
    return cleaned


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise CurrencyRateValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise CurrencyRateValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise CurrencyRateValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise CurrencyRateValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise CurrencyRateValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise CurrencyRateValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise CurrencyRateValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise CurrencyRateValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise CurrencyRateValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CurrencyRateValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise CurrencyRateValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise CurrencyRateValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise CurrencyRateValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise CurrencyRateValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


class PilotCurrencyRateRegistry:
    """Private SQLite-backed tenant-scoped exchange-rate registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_rates_per_tenant=DEFAULT_MAX_RATES_PER_TENANT):
        if now is not None and not callable(now):
            raise CurrencyRateValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise CurrencyRateValidationError('id_generator must be callable')
        if (type(max_rates_per_tenant) is not int
                or not 1 <= max_rates_per_tenant
                <= HARD_MAX_RATES_PER_TENANT):
            raise CurrencyRateValidationError(
                'max_rates_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RATES_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_rates_per_tenant = max_rates_per_tenant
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
            raise CurrencyRateStorageError(
                'Currency rate registry storage unavailable') from None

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

    def validate_currency_code(self, code):
        """Validate and return a three-letter uppercase ASCII currency code."""
        return _clean_currency_code(code)

    def _require_open(self):
        if self._closed or self._db is None:
            raise CurrencyRateStorageError(
                'Currency rate registry storage unavailable')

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
            raise CurrencyRateValidationError(
                'Currency rate registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Currency rate registry clock is invalid')
        except CurrencyRateValidationError:
            raise CurrencyRateValidationError(
                'Currency rate registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_rate_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = RATE_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(RATE_ID_PREFIX)
                except Exception:
                    raise CurrencyRateValidationError(
                        'Currency rate id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _RATE_ID_RE.fullmatch(candidate) is None):
                    raise CurrencyRateValidationError(
                        'Currency rate id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_currency_rates'
                ' WHERE tenant_id=? AND rate_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise CurrencyRateStorageError('Could not allocate currency rate id')

    def _fetch_rate_locked(self, tenant_id, rate_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_currency_rates'
                ' WHERE tenant_id=? AND rate_id=?',
                (tenant_id, rate_id)).fetchone()
        except sqlite3.Error:
            raise CurrencyRateStorageError(
                'Currency rate registry storage unavailable') from None

    def _latest_rate_locked(self, tenant_id, base_currency, quote_currency,
                            stamp):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_currency_rates'
                ' WHERE tenant_id=? AND base_currency=? AND quote_currency=?'
                ' AND effective_at <= ?'
                ' ORDER BY effective_at DESC, rowid DESC LIMIT 1',
                (tenant_id, base_currency, quote_currency, stamp)).fetchone()
        except sqlite3.Error:
            raise CurrencyRateStorageError(
                'Currency rate registry storage unavailable') from None

    @staticmethod
    def _public_rate(row):
        return {
            'tenant_id': row['tenant_id'],
            'rate_id': row['rate_id'],
            'base_currency': row['base_currency'],
            'quote_currency': row['quote_currency'],
            'rate': row['rate'],
            'effective_at': row['effective_at'],
            'source_label': row['source_label'],
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
            'rate_source': RATE_SOURCE,
            'live_fx_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'rate_id': row['rate_id'],
            'base_currency': row['base_currency'],
            'quote_currency': row['quote_currency'],
            'rate': row['rate'],
            'effective_at': row['effective_at'],
            'source_label': row['source_label'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'rate_source': RATE_SOURCE,
            'live_fx_feed': False,
            'external_calls': 0,
        }

    def record_rate(self, tenant_id, base_currency, quote_currency, rate, *,
                    effective_at=None, source_label=None, actor=None,
                    at=None, **extra):
        """Append one caller-supplied synthetic own-tenant exchange-rate record."""
        if extra:
            raise CurrencyRateValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        base = _clean_currency_code(base_currency, 'base_currency')
        quote = _clean_currency_code(quote_currency, 'quote_currency')
        if base == quote:
            raise CurrencyRateValidationError(
                'base_currency and quote_currency must differ')
        rate_text = _canonical_rate(rate)
        source_label = _clean_source_label(source_label)
        actor = _clean_actor(actor)
        explicit_effective = (
            None if effective_at is None
            else _coerce_instant(
                effective_at, 'effective_at must be a timezone-aware timestamp'))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            recorded_at = _iso(moment)
            effective = moment if explicit_effective is None else explicit_effective
            effective_iso = _iso(effective)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_currency_rates'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_rates_per_tenant:
                    raise CurrencyRateLimitError(
                        'Currency rate record limit reached for this tenant')
                rate_id = self._new_rate_id_locked(tenant_id)
                self._db.execute(
                    'INSERT INTO pilot_currency_rates('
                    'tenant_id, rate_id, base_currency, quote_currency, rate,'
                    ' effective_at, source_label, recorded_at, recorded_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?)',
                    (tenant_id, rate_id, base, quote, rate_text,
                     effective_iso, source_label, recorded_at, actor))
                self._db.execute(
                    'INSERT INTO pilot_currency_rate_events('
                    'tenant_id, rate_id, base_currency, quote_currency, rate,'
                    ' effective_at, source_label, action, actor, at)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, rate_id, base, quote, rate_text,
                     effective_iso, source_label, 'rate_recorded', actor,
                     recorded_at))
                row = self._fetch_rate_locked(tenant_id, rate_id)
                self._db.commit()
            except CurrencyRateError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise CurrencyRateStorageError(
                    'Currency rate registry storage unavailable') from None
            if row is None:
                raise CurrencyRateStorageError(
                    'Currency rate registry storage unavailable')
            return self._public_rate(row)

    def get_rate(self, tenant_id, rate_id):
        """Return one own-tenant public rate record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        rate_id = _clean_rate_id(rate_id)
        with self._lock:
            self._require_open()
            row = self._fetch_rate_locked(tenant_id, rate_id)
        return None if row is None else self._public_rate(row)

    def list_rates(self, tenant_id, *, base_currency=None, quote_currency=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant rates newest-effective/insertion first."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if base_currency is not None:
            clauses.append('base_currency=?')
            params.append(_clean_currency_code(base_currency, 'base_currency'))
        if quote_currency is not None:
            clauses.append('quote_currency=?')
            params.append(_clean_currency_code(quote_currency, 'quote_currency'))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_currency_rates WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY effective_at DESC, rowid DESC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise CurrencyRateStorageError(
                    'Currency rate registry storage unavailable') from None
            return [self._public_rate(row) for row in rows]

    def latest_rate(self, tenant_id, *, base_currency, quote_currency, at=None):
        """Return latest own-tenant direct-pair rate effective as of instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        base = _clean_currency_code(base_currency, 'base_currency')
        quote = _clean_currency_code(quote_currency, 'quote_currency')
        if base == quote:
            raise CurrencyRateValidationError(
                'base_currency and quote_currency must differ')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            row = self._latest_rate_locked(tenant_id, base, quote, stamp)
            return None if row is None else self._public_rate(row)

    def convert(self, tenant_id, *, amount, from_currency, to_currency,
                at=None):
        """Convert caller-supplied amount using latest direct effective rate."""
        tenant_id = _clean_tenant_id(tenant_id)
        amount_text = _canonical_amount(amount)
        source_code = _clean_currency_code(from_currency, 'from_currency')
        target_code = _clean_currency_code(to_currency, 'to_currency')
        amount_decimal = Decimal(amount_text)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            if source_code == target_code:
                rate_text = '1'
                converted_text = _convert_decimals(
                    amount_decimal, Decimal(1))
                rate_id = None
                effective_at = None
                source_label = None
            else:
                row = self._latest_rate_locked(
                    tenant_id, source_code, target_code, stamp)
                if row is None:
                    raise CurrencyRateNotFoundError(
                        'Exchange rate not found for currency pair')
                rate_text = row['rate']
                rate_decimal = Decimal(rate_text)
                converted_text = _convert_decimals(
                    amount_decimal, rate_decimal)
                rate_id = row['rate_id']
                effective_at = row['effective_at']
                source_label = row['source_label']
            return {
                'tenant_id': tenant_id,
                'from_currency': source_code,
                'to_currency': target_code,
                'amount': amount_text,
                'rate': rate_text,
                'converted_amount': converted_text,
                'rate_id': rate_id,
                'effective_at': effective_at,
                'source_label': source_label,
                'evaluated_at': stamp,
                'decimal_places': CONVERSION_DECIMAL_PLACES,
                'rounding': CONVERSION_ROUNDING,
                'rate_source': RATE_SOURCE,
                'live_fx_feed': False,
                'external_calls': 0,
            }

    def list_history(self, tenant_id, *, rate_id=None, base_currency=None,
                     quote_currency=None, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only rate history events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if rate_id is not None:
            clauses.append('rate_id=?')
            params.append(_clean_rate_id(rate_id))
        if base_currency is not None:
            clauses.append('base_currency=?')
            params.append(_clean_currency_code(base_currency, 'base_currency'))
        if quote_currency is not None:
            clauses.append('quote_currency=?')
            params.append(_clean_currency_code(quote_currency, 'quote_currency'))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_currency_rate_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise CurrencyRateStorageError(
                    'Currency rate registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    rate_history = list_history
    list_rate_history = list_history


PilotCurrencyRateStore = PilotCurrencyRateRegistry
CurrencyRateRegistry = PilotCurrencyRateRegistry
CurrencyRateStore = PilotCurrencyRateRegistry

__all__ = [
    'RATES_TABLE',
    'EVENTS_TABLE',
    'RATE_ID_PREFIX',
    'RATE_ID_PATTERN',
    'EVENT_ACTIONS',
    'DEFAULT_SOURCE_LABEL',
    'RATE_SOURCE',
    'CURRENCY_CODE_LENGTH',
    'MAX_RATE',
    'MAX_AMOUNT',
    'MAX_DECIMAL_PLACES',
    'CONVERSION_DECIMAL_PLACES',
    'CONVERSION_ROUNDING',
    'DEFAULT_MAX_RATES_PER_TENANT',
    'HARD_MAX_RATES_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_SOURCE_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CurrencyRateError',
    'CurrencyRateValidationError',
    'CurrencyRateSecretError',
    'CurrencyRateNotFoundError',
    'CurrencyRateLimitError',
    'CurrencyRateStorageError',
    'convert_amount',
    'PilotCurrencyRateRegistry',
    'PilotCurrencyRateStore',
    'CurrencyRateRegistry',
    'CurrencyRateStore',
]

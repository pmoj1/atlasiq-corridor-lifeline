"""Tenant-scoped append-only pilot billing ledger backend (A355).

Audit of existing usage/quota code before adding this module (2026-12-21):
- ``pilot_usage_metering.py`` (A307) stores tenant-scoped synthetic usage
  events/counters for ``api_calls``/``documents``/``exports`` and evaluates
  operational quota states; it deliberately records unit counts only and makes
  no pricing, currency, billing or commercial-value claims. Its metric allowlist,
  quantity bound and ``period_bucket`` UTC calendar bucketing are reused here
  rather than duplicated; this module never writes usage events or quota state.
- ``pilot_quota_policy.py`` stores tenant quota limit policies and usage checks;
  it has no charge/minor-unit ledger, idempotency-key replay, reversals,
  currency allowlist or period amount totals.
- ``pilot_usage_alerts.py`` plans threshold alerts; ``pilot_error_budget.py``
  tracks availability sample budgets; none is a billing ledger.
No existing tenant usage-charge ledger capability was found, so A355 adds ONE
new standalone module/tests without editing any existing file.

Public contract:
- ``PilotBillingLedger(path, *, now=None, max_entries_per_tenant=100000)``
  (aliases ``PilotBillingLedgerStore``/``BillingLedger``) stores append-only
  own-tenant ledger entries in private SQLite table
  ``pilot_billing_ledger_entries`` (0600 file/0700 directory via
  ``prepare_private_sqlite``; ``:memory:``; context manager; idempotent close).
  Callers may choose an isolated test path or the existing private
  ``pilot.sqlite3`` path for future coordinated wiring so existing backup/
  restore snapshots include the table without adding a database file. SQLite
  triggers abort UPDATE/DELETE on ledger entries; corrections are separate
  reversal entries, never edits. Every read/write filters by caller-supplied
  ``tenant_id``; same idempotency keys/entry ids may exist independently across
  tenants and foreign/missing ids return ``None`` or generic not-found.
- ``record_charge(tenant_id, idempotency_key, metric, quantity, amount_minor,
  currency_code, *, occurred_at=None)`` records one synthetic usage charge
  entry derived from supplied usage quantity/metadata: ``metric`` must be in
  ``pilot_usage_metering.USAGE_METRICS`` (``api_calls``/``documents``/
  ``exports``), ``quantity`` an integer 1..``MAX_QUANTITY``, ``amount_minor``
  an integer 0..``MAX_AMOUNT_MINOR`` supplied by the caller in minor currency
  units (no price/rate is computed, multiplied, inferred or invented by this
  module), and ``currency_code`` must be in the explicit allowlist
  ``CURRENCY_CODES`` (``AUD``/``USD``/``NZD``/``GBP``/``EUR``). ``occurred_at``
  (timezone-aware datetime/ISO-8601/epoch seconds) defaults to the injected
  store clock; ``recorded_at`` uses the injected clock; explicit ``occurred_at``
  still normalizes UTC microseconds deterministically. ``idempotency_key`` is
  scoped per tenant: exact replay (same charge fields, and same occurred_at
  only when explicitly supplied) returns the original entry with
  ``recorded:false``/``idempotent_replay:true`` and writes nothing; reusing a
  key for different fields/type/target raises ``BillingLedgerConflict`` with
  no mutation. Generated ``bil_...`` entry ids or safe explicit ids are never
  reused; per-tenant entry cap is enforced transactionally.
- ``reverse_charge(tenant_id, target_entry_id, idempotency_key, *,
  occurred_at=None)`` records an immutable reversal entry for one own-tenant
  charge (not a reversal-of-reversal), copying metric/currency and negating the
  original quantity/amount_minor exactly with ``reversal_of=<charge entry_id>``;
  a charge can be reversed at most once (partial/double reversal refused with
  generic conflict); reversal occurred_at defaults to injected clock and must
  not precede the original entry occurred_at; idempotent replay by
  idempotency_key returns the original reversal with ``recorded:false``/
  ``idempotent_replay:true``; unknown/foreign target gives generic
  ``BillingLedgerNotFound`` without cross-tenant lookup. No FX conversion or
  cross-currency arithmetic occurs.
- ``get_entry``/``get_by_idempotency_key``/``list_entries(tenant_id, *,
  period=None, at=None, currency_code=None, metric=None, limit=100, offset=0)``
  are tenant-scoped and deterministic (chronological ``occurred_at``/rowid
  order). Period filters reuse ``pilot_usage_metering.period_bucket`` for UTC
  calendar ``day``/``month`` bounds at the explicit/injected instant; strict
  pagination bounds apply.
- ``period_totals(tenant_id, *, period='month', at=None, currency_code=None)``
  returns deterministic own-tenant period totals using the same
  ``period_bucket``: per present currency (or one zeroed entry when a currency
  filter has no entries), charge/reversal/net integer minor amounts, charge/
  reversal/net usage quantities, charge/reversal/entry counts and a ``by_metric``
  breakdown. Currencies are never summed together; no pricing/currency
  conversion or rate inference exists.
- All validation errors are static, bounded and secret-free (clean tenant/
  entry/idempotency identifiers, timestamp/number/currency/metric checks,
  clock failures) and never echo raw secret-like values. No network, email,
  payment processing, provider, deployment or external call is performed;
  synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_usage_metering import (
    DEFAULT_PERIOD, MAX_QUANTITY, SUPPORTED_PERIODS, USAGE_METRICS,
    period_bucket,
)
from .tenant_auth import prepare_private_sqlite

BILLING_LEDGER_FORMAT = 'atlasiq-pilot-billing-ledger'
BILLING_LEDGER_VERSION = 1
BILLING_TOTALS_FORMAT = 'atlasiq-pilot-billing-period-totals'
BILLING_TOTALS_VERSION = 1
ENTRY_TYPES = ('charge', 'reversal')
CURRENCY_CODES = ('AUD', 'USD', 'NZD', 'GBP', 'EUR')
MAX_TENANT_ID_LENGTH = 200
MAX_IDEMPOTENCY_KEY_LENGTH = 200
MAX_ENTRY_ID_LENGTH = 200
MAX_AMOUNT_MINOR = 10 ** 12
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_ENTRIES_PER_TENANT = 100000
_BILLING_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_billing_ledger_entries (
    tenant_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    entry_type TEXT NOT NULL CHECK(entry_type IN ('charge','reversal')),
    idempotency_key TEXT NOT NULL,
    metric TEXT NOT NULL CHECK(metric IN ('api_calls','documents','exports')),
    quantity INTEGER NOT NULL,
    amount_minor INTEGER NOT NULL,
    currency_code TEXT NOT NULL CHECK(currency_code IN ('AUD','USD','NZD','GBP','EUR')),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    reversal_of TEXT,
    PRIMARY KEY(tenant_id, entry_id),
    UNIQUE(tenant_id, idempotency_key),
    CHECK(
        (entry_type='charge' AND quantity > 0 AND amount_minor >= 0
         AND reversal_of IS NULL)
        OR
        (entry_type='reversal' AND quantity < 0 AND amount_minor <= 0
         AND reversal_of IS NOT NULL)
    ),
    FOREIGN KEY(tenant_id, reversal_of)
        REFERENCES pilot_billing_ledger_entries(tenant_id, entry_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_billing_entries_tenant_time
    ON pilot_billing_ledger_entries(tenant_id, occurred_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_billing_entries_one_reversal
    ON pilot_billing_ledger_entries(tenant_id, reversal_of)
    WHERE reversal_of IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS trg_pilot_billing_entries_no_update
    BEFORE UPDATE ON pilot_billing_ledger_entries
    BEGIN SELECT RAISE(ABORT, 'pilot billing ledger entries are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_billing_entries_no_delete
    BEFORE DELETE ON pilot_billing_ledger_entries
    BEGIN SELECT RAISE(ABORT, 'pilot billing ledger entries are append-only'); END;
"""


class BillingLedgerError(ValueError):
    """Base safe error for billing ledger operations."""


class BillingLedgerValidationError(BillingLedgerError):
    """Invalid tenant/entry/key/metric/quantity/amount/currency/time/clock."""


class BillingLedgerConflict(BillingLedgerError):
    """Idempotency key/entry conflict or duplicate/invalid reversal."""


class BillingLedgerNotFound(BillingLedgerError):
    """Own-tenant charge/entry was not found."""


class BillingLedgerQuotaExceeded(BillingLedgerError):
    """Tenant ledger entry cap would be exceeded."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise BillingLedgerValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise BillingLedgerValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise BillingLedgerValidationError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_billing_id(value, label):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_ENTRY_ID_LENGTH
            or _BILLING_ID_RE.fullmatch(value) is None):
        raise BillingLedgerValidationError(f'{label} is invalid')
    return value


def _clean_idempotency_key(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_IDEMPOTENCY_KEY_LENGTH
            or _BILLING_ID_RE.fullmatch(value) is None):
        raise BillingLedgerValidationError('idempotency_key is invalid')
    return value


def _validate_metric(metric):
    if not isinstance(metric, str) or metric not in USAGE_METRICS:
        raise BillingLedgerValidationError(
            'metric must be one of: ' + ', '.join(USAGE_METRICS))
    return metric


def _validate_quantity(quantity):
    if (type(quantity) is not int or quantity < 1
            or quantity > MAX_QUANTITY):
        raise BillingLedgerValidationError(
            f'quantity must be an integer from 1 to {MAX_QUANTITY}')
    return quantity


def _validate_amount_minor(amount_minor):
    if (type(amount_minor) is not int or amount_minor < 0
            or amount_minor > MAX_AMOUNT_MINOR):
        raise BillingLedgerValidationError(
            f'amount_minor must be an integer from 0 to {MAX_AMOUNT_MINOR}')
    return amount_minor


def _validate_currency(currency_code):
    if (not isinstance(currency_code, str)
            or currency_code not in CURRENCY_CODES):
        raise BillingLedgerValidationError(
            'currency_code must be one of: ' + ', '.join(CURRENCY_CODES))
    return currency_code


def _validate_period(period):
    if not isinstance(period, str) or period not in SUPPORTED_PERIODS:
        raise BillingLedgerValidationError(
            'period must be one of: ' + ', '.join(SUPPORTED_PERIODS))
    return period


def _validate_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise BillingLedgerValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise BillingLedgerValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise BillingLedgerValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise BillingLedgerValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise BillingLedgerValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise BillingLedgerValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise BillingLedgerValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _entry_public(row):
    return {
        'entry_id': row['entry_id'],
        'tenant_id': row['tenant_id'],
        'entry_type': row['entry_type'],
        'idempotency_key': row['idempotency_key'],
        'metric': row['metric'],
        'quantity': int(row['quantity']),
        'amount_minor': int(row['amount_minor']),
        'currency_code': row['currency_code'],
        'occurred_at': row['occurred_at'],
        'recorded_at': row['recorded_at'],
        'reversal_of': row['reversal_of'],
    }


class PilotBillingLedger:
    """SQLite-backed tenant-scoped append-only usage-charge ledger."""

    def __init__(self, path, *, now=None,
                 max_entries_per_tenant=DEFAULT_MAX_ENTRIES_PER_TENANT):
        if now is not None and not callable(now):
            raise BillingLedgerValidationError('now must be callable')
        if (type(max_entries_per_tenant) is not int
                or max_entries_per_tenant < 1):
            raise BillingLedgerValidationError(
                'max_entries_per_tenant must be a positive integer')
        self._now = time.time if now is None else now
        self.max_entries_per_tenant = max_entries_per_tenant
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA busy_timeout=5000')
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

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
            self._db.close()

    def _require_open(self):
        if self._closed:
            raise BillingLedgerError('Billing ledger is closed')

    def _clock_now(self):
        try:
            value = self._now()
        except Exception:
            raise BillingLedgerError('Billing ledger clock is invalid') from None
        try:
            return _coerce_instant(value, 'clock')
        except BillingLedgerValidationError:
            raise BillingLedgerError('Billing ledger clock is invalid') from None

    def _resolve_at(self, at, label='at'):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, label)

    @staticmethod
    def _fetch_by_entry_id_locked(db, tenant_id, entry_id):
        return db.execute(
            'SELECT * FROM pilot_billing_ledger_entries'
            ' WHERE tenant_id=? AND entry_id=?',
            (tenant_id, entry_id)).fetchone()

    @staticmethod
    def _fetch_by_key_locked(db, tenant_id, idempotency_key):
        return db.execute(
            'SELECT * FROM pilot_billing_ledger_entries'
            ' WHERE tenant_id=? AND idempotency_key=?',
            (tenant_id, idempotency_key)).fetchone()

    def record_charge(self, tenant_id, idempotency_key, metric, quantity,
                      amount_minor, currency_code, *, occurred_at=None,
                      entry_id=None):
        """Record one idempotent own-tenant usage charge ledger entry.

        ``amount_minor`` is caller-supplied integer minor currency units; this
        method computes/multiplies/invents no price or rate.
        """
        tenant_id = _clean_tenant_id(tenant_id)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        metric = _validate_metric(metric)
        quantity = _validate_quantity(quantity)
        amount_minor = _validate_amount_minor(amount_minor)
        currency_code = _validate_currency(currency_code)
        explicit_occurred = (None if occurred_at is None
                             else _coerce_instant(
                                 occurred_at,
                                 'occurred_at must be a timezone-aware timestamp'))
        if entry_id is None:
            entry_id = 'bil_' + secrets.token_hex(12)
        else:
            entry_id = _clean_billing_id(entry_id, 'entry_id')
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_by_key_locked(
                    self._db, tenant_id, idempotency_key)
                if existing is not None:
                    if (existing['entry_type'] != 'charge'
                            or existing['metric'] != metric
                            or int(existing['quantity']) != quantity
                            or int(existing['amount_minor']) != amount_minor
                            or existing['currency_code'] != currency_code
                            or (explicit_occurred is not None
                                and existing['occurred_at']
                                != _iso(explicit_occurred))):
                        self._db.rollback()
                        raise BillingLedgerConflict(
                            'Idempotency key conflicts with existing entry')
                    self._db.rollback()
                    return {
                        **_entry_public(existing), 'recorded': False,
                        'idempotent_replay': True,
                    }
                if (self._fetch_by_entry_id_locked(
                        self._db, tenant_id, entry_id) is not None):
                    self._db.rollback()
                    raise BillingLedgerConflict('Entry id already exists')
                now = self._clock_now()
                occurred = explicit_occurred if explicit_occurred is not None else now
                recorded = now
                count = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_billing_ledger_entries'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count + 1 > self.max_entries_per_tenant:
                    self._db.rollback()
                    raise BillingLedgerQuotaExceeded(
                        'Tenant billing ledger quota reached; nothing recorded')
                self._db.execute(
                    'INSERT INTO pilot_billing_ledger_entries'
                    '(tenant_id, entry_id, entry_type, idempotency_key, metric,'
                    ' quantity, amount_minor, currency_code, occurred_at,'
                    ' recorded_at, reversal_of) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                    (tenant_id, entry_id, 'charge', idempotency_key, metric,
                     quantity, amount_minor, currency_code, _iso(occurred),
                     _iso(recorded)))
                row = self._fetch_by_entry_id_locked(
                    self._db, tenant_id, entry_id)
                self._db.commit()
            except (BillingLedgerConflict, BillingLedgerQuotaExceeded):
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {**_entry_public(row), 'recorded': True,
                'idempotent_replay': False}

    charge_usage = record_charge

    def reverse_charge(self, tenant_id, target_entry_id, idempotency_key, *,
                       occurred_at=None, entry_id=None):
        """Record one immutable reversal entry for one own-tenant charge."""
        tenant_id = _clean_tenant_id(tenant_id)
        target_entry_id = _clean_billing_id(
            target_entry_id, 'target_entry_id')
        idempotency_key = _clean_idempotency_key(idempotency_key)
        explicit_occurred = (None if occurred_at is None
                             else _coerce_instant(
                                 occurred_at,
                                 'occurred_at must be a timezone-aware timestamp'))
        if entry_id is None:
            entry_id = 'bil_' + secrets.token_hex(12)
        else:
            entry_id = _clean_billing_id(entry_id, 'entry_id')
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_by_key_locked(
                    self._db, tenant_id, idempotency_key)
                if existing is not None:
                    if (existing['entry_type'] != 'reversal'
                            or existing['reversal_of'] != target_entry_id
                            or (explicit_occurred is not None
                                and existing['occurred_at']
                                != _iso(explicit_occurred))):
                        self._db.rollback()
                        raise BillingLedgerConflict(
                            'Idempotency key conflicts with existing entry')
                    self._db.rollback()
                    return {
                        **_entry_public(existing), 'recorded': False,
                        'idempotent_replay': True,
                    }
                target = self._fetch_by_entry_id_locked(
                    self._db, tenant_id, target_entry_id)
                if target is None:
                    self._db.rollback()
                    raise BillingLedgerNotFound('Charge entry not found')
                if target['entry_type'] != 'charge':
                    self._db.rollback()
                    raise BillingLedgerValidationError(
                        'Only charge entries can be reversed')
                already_reversed = self._db.execute(
                    'SELECT 1 FROM pilot_billing_ledger_entries'
                    ' WHERE tenant_id=? AND reversal_of=?',
                    (tenant_id, target_entry_id)).fetchone()
                if already_reversed is not None:
                    self._db.rollback()
                    raise BillingLedgerConflict('Charge already reversed')
                if (self._fetch_by_entry_id_locked(
                        self._db, tenant_id, entry_id) is not None):
                    self._db.rollback()
                    raise BillingLedgerConflict('Entry id already exists')
                now = self._clock_now()
                occurred = explicit_occurred if explicit_occurred is not None else now
                original_occurred = _coerce_instant(
                    target['occurred_at'], 'stored occurred_at')
                if occurred < original_occurred:
                    self._db.rollback()
                    raise BillingLedgerValidationError(
                        'reversal occurred_at must not be before original entry occurred_at')
                count = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_billing_ledger_entries'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count + 1 > self.max_entries_per_tenant:
                    self._db.rollback()
                    raise BillingLedgerQuotaExceeded(
                        'Tenant billing ledger quota reached; nothing recorded')
                self._db.execute(
                    'INSERT INTO pilot_billing_ledger_entries'
                    '(tenant_id, entry_id, entry_type, idempotency_key, metric,'
                    ' quantity, amount_minor, currency_code, occurred_at,'
                    ' recorded_at, reversal_of) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, entry_id, 'reversal', idempotency_key,
                     target['metric'], -int(target['quantity']),
                     -int(target['amount_minor']), target['currency_code'],
                     _iso(occurred), _iso(now), target_entry_id))
                row = self._fetch_by_entry_id_locked(
                    self._db, tenant_id, entry_id)
                self._db.commit()
            except (BillingLedgerConflict, BillingLedgerNotFound,
                    BillingLedgerQuotaExceeded,
                    BillingLedgerValidationError):
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {**_entry_public(row), 'recorded': True,
                'idempotent_replay': False}

    def get_entry(self, tenant_id, entry_id):
        tenant_id = _clean_tenant_id(tenant_id)
        entry_id = _clean_billing_id(entry_id, 'entry_id')
        with self._lock:
            self._require_open()
            row = self._fetch_by_entry_id_locked(self._db, tenant_id, entry_id)
        return _entry_public(row) if row is not None else None

    def get_by_idempotency_key(self, tenant_id, idempotency_key):
        tenant_id = _clean_tenant_id(tenant_id)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        with self._lock:
            self._require_open()
            row = self._fetch_by_key_locked(self._db, tenant_id, idempotency_key)
        return _entry_public(row) if row is not None else None

    def list_entries(self, tenant_id, *, period=None, at=None,
                     currency_code=None, metric=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if currency_code is not None:
            currency_code = _validate_currency(currency_code)
        if metric is not None:
            metric = _validate_metric(metric)
        limit, offset = _validate_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if period is not None:
            period = _validate_period(period)
            moment = self._resolve_at(at)
            try:
                bucket = period_bucket(moment, period)
            except Exception:
                raise BillingLedgerValidationError(
                    'period bucket is invalid') from None
            clauses.append('occurred_at>=?')
            clauses.append('occurred_at<?')
            params.extend([bucket['start'], bucket['end']])
        if currency_code is not None:
            clauses.append('currency_code=?')
            params.append(currency_code)
        if metric is not None:
            clauses.append('metric=?')
            params.append(metric)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_billing_ledger_entries WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY occurred_at ASC, rowid ASC LIMIT ? OFFSET ?',
                params).fetchall()
        return [_entry_public(row) for row in rows]

    entries_for_period = list_entries

    def period_totals(self, tenant_id, *, period=DEFAULT_PERIOD, at=None,
                      currency_code=None):
        """Return own-tenant UTC period totals grouped by currency separately."""
        tenant_id = _clean_tenant_id(tenant_id)
        period = _validate_period(period)
        if currency_code is not None:
            currency_code = _validate_currency(currency_code)
        moment = self._resolve_at(at)
        try:
            bucket = period_bucket(moment, period)
        except Exception:
            raise BillingLedgerValidationError(
                'period bucket is invalid') from None
        clauses = ['tenant_id=?', 'occurred_at>=?', 'occurred_at<?']
        params = [tenant_id, bucket['start'], bucket['end']]
        if currency_code is not None:
            clauses.append('currency_code=?')
            params.append(currency_code)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_billing_ledger_entries WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY occurred_at ASC, rowid ASC', params).fetchall()
        currencies = {}
        for row in rows:
            code = row['currency_code']
            summary = currencies.get(code)
            if summary is None:
                summary = {
                    'charge_amount_minor': 0,
                    'reversal_amount_minor': 0,
                    'net_amount_minor': 0,
                    'charge_quantity': 0,
                    'reversal_quantity': 0,
                    'net_quantity': 0,
                    'charge_entry_count': 0,
                    'reversal_entry_count': 0,
                    'entry_count': 0,
                    'by_metric': {
                        metric: {
                            'charge_amount_minor': 0,
                            'reversal_amount_minor': 0,
                            'net_amount_minor': 0,
                            'charge_quantity': 0,
                            'reversal_quantity': 0,
                            'net_quantity': 0,
                            'entry_count': 0,
                        } for metric in USAGE_METRICS
                    },
                }
                currencies[code] = summary
            quantity = int(row['quantity'])
            amount = int(row['amount_minor'])
            metric_summary = summary['by_metric'][row['metric']]
            if row['entry_type'] == 'charge':
                summary['charge_amount_minor'] += amount
                summary['charge_quantity'] += quantity
                summary['charge_entry_count'] += 1
                metric_summary['charge_amount_minor'] += amount
                metric_summary['charge_quantity'] += quantity
            else:
                summary['reversal_amount_minor'] += amount
                summary['reversal_quantity'] += quantity
                summary['reversal_entry_count'] += 1
                metric_summary['reversal_amount_minor'] += amount
                metric_summary['reversal_quantity'] += quantity
            summary['net_amount_minor'] += amount
            summary['net_quantity'] += quantity
            summary['entry_count'] += 1
            metric_summary['net_amount_minor'] += amount
            metric_summary['net_quantity'] += quantity
            metric_summary['entry_count'] += 1
        if currency_code is not None and currency_code not in currencies:
            currencies[currency_code] = {
                'charge_amount_minor': 0,
                'reversal_amount_minor': 0,
                'net_amount_minor': 0,
                'charge_quantity': 0,
                'reversal_quantity': 0,
                'net_quantity': 0,
                'charge_entry_count': 0,
                'reversal_entry_count': 0,
                'entry_count': 0,
                'by_metric': {
                    metric: {
                        'charge_amount_minor': 0,
                        'reversal_amount_minor': 0,
                        'net_amount_minor': 0,
                        'charge_quantity': 0,
                        'reversal_quantity': 0,
                        'net_quantity': 0,
                        'entry_count': 0,
                    } for metric in USAGE_METRICS
                },
            }
        return {
            'format': BILLING_TOTALS_FORMAT,
            'version': BILLING_TOTALS_VERSION,
            'tenant_id': tenant_id,
            'period': period,
            'period_key': bucket['key'],
            'period_start': bucket['start'],
            'period_end': bucket['end'],
            'evaluated_at': _iso(moment),
            'currency_filter': currency_code,
            'currencies': {code: currencies[code] for code in sorted(currencies)},
            'currency_count': len(currencies),
        }


PilotBillingLedgerStore = PilotBillingLedger
BillingLedger = PilotBillingLedger

__all__ = [
    'BILLING_LEDGER_FORMAT',
    'BILLING_LEDGER_VERSION',
    'BILLING_TOTALS_FORMAT',
    'BILLING_TOTALS_VERSION',
    'ENTRY_TYPES',
    'CURRENCY_CODES',
    'MAX_TENANT_ID_LENGTH',
    'MAX_IDEMPOTENCY_KEY_LENGTH',
    'MAX_ENTRY_ID_LENGTH',
    'MAX_AMOUNT_MINOR',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_MAX_ENTRIES_PER_TENANT',
    'BillingLedgerError',
    'BillingLedgerValidationError',
    'BillingLedgerConflict',
    'BillingLedgerNotFound',
    'BillingLedgerQuotaExceeded',
    'PilotBillingLedger',
    'PilotBillingLedgerStore',
    'BillingLedger',
]

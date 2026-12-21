"""Tenant-scoped pilot invoice draft registry backend (A357).

Audit of existing billing/contract code before adding this module (2026-12-21):
- ``pilot_billing_ledger.py`` (A355) stores tenant-scoped append-only usage
  charge/reversal entries and returns UTC period totals grouped by currency
  (``period_totals``). It has no invoice draft, lifecycle state, due-date/
  overdue detection, per-period idempotent invoice creation or invoice audit
  history. This module composes that ledger by importing its format/version
  and currency allowlist constants and validating caller-supplied
  ``period_totals`` snapshots against A307 ``period_bucket`` UTC day/month
  semantics; it never writes ledger entries or recomputes/prices charges.
- ``pilot_contracts.py`` (A354) stores contract terms/renewal records and has
  no invoice drafts, amounts or due/overdue lifecycle. Its private SQLite
  registry and append-only audit-event patterns are followed without importing
  or editing it.
- Repo-wide grep found no existing invoice module or invoice capability. A357
  therefore adds ONE new standalone module + NEW tests only; no existing file
  is edited.

Public contract:
- ``PilotInvoiceRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``InvoiceRegistry``/``PilotInvoiceStore``) stores tenant-scoped invoice
  drafts in private SQLite tables ``pilot_invoice_drafts`` and
  ``pilot_invoice_events`` (0600 file / 0700 directory via
  ``prepare_private_sqlite``; ``:memory:`` supported; context manager;
  idempotent close). Wiring should pass the existing private
  ``pilot.sqlite3`` path so existing backup/restore snapshots cover the tables.
- ``create_draft(tenant_id, period_totals, *, due_date, actor,
  currency_code=None)`` accepts a caller-supplied A355 ledger
  ``period_totals`` mapping (exact format/version/tenant/period/bucket/
  currency/summary/by_metric shape validated; no arithmetic is invented and
  amounts are copied as integer minor units). When totals contain multiple
  currencies the caller may pass an allowlisted ``currency_code`` to select one
  currency's totals; otherwise totals must contain exactly one currency. Each
  invoice draft snapshots one currency and never sums across currencies. No
  price, rate, tax, discount, FX or conversion field is accepted or stored.
  ``due_date`` is a strict ``YYYY-MM-DD`` UTC calendar date; the public
  ``due_at`` field is the exclusive UTC boundary (next day 00:00 UTC) at which
  an issued invoice becomes overdue. Idempotent draft creation is unique per
  tenant + ``period_key``: an exact replay of invoice snapshot fields and due
  date returns the existing draft with ``created: false``/
  ``idempotent_replay: true`` and writes no event; reusing the period key with
  different snapshot fields or due date raises ``InvoiceConflictError`` with no
  mutation. Generated ``inv_`` + 24 hex ids (optional deterministic
  ``id_generator``) or the same id/period key may exist independently per
  tenant.
- ``issue_invoice(tenant_id, invoice_id, *, actor)`` transitions draft->issued
  setting ``issued_at``/``issued_by`` and appending ``invoice_issued``.
  ``pay_invoice``/``mark_paid`` transitions issued->paid setting
  ``paid_at``/``paid_by`` and appending ``invoice_paid``. ``void_invoice``
  transitions draft/issued->void setting ``voided_at``/``voided_by`` and
  appending ``invoice_voided``. No payment is processed; paid/void are
  registry state only. Any illegal transition raises ``InvoiceStateError`` with
  a fixed secret-free message and no mutation; paid is terminal and void is
  terminal. Missing/foreign invoice ids raise generic ``InvoiceNotFoundError``.
- ``get_invoice`` (alias ``get_draft``), ``list_invoices`` (alias
  ``list_drafts``) and ``list_events`` are tenant-scoped and deterministic.
  Stored invoice rows are immutable: SQLite triggers abort DELETE and any
  UPDATE except the three lifecycle transitions while all snapshot fields stay
  identical; events are append-only with no-update/no-delete triggers. Public
  ``is_overdue`` is computed on every read from the injected clock: True only
  when ``status == 'issued'`` and ``now >= due_at``; draft, paid and void
  invoices are never overdue. ``list_invoices`` supports computed status,
  strict-boolean ``overdue``, allowlisted ``currency_code`` filters and bounded
  pagination.
- All validation/state/conflict/storage/clock errors are fixed bounded
  secret-free messages that never echo raw tenant/invoice/actor/date/payload/
  clock values. Only stdlib plus existing A355/A307 constants and
  ``prepare_private_sqlite`` are imported. No payment processing, charging,
  email, network, provider, deployment or external call occurs; synthetic
  tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date, datetime, time as datetime_time, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_billing_ledger import (
    BILLING_TOTALS_FORMAT, BILLING_TOTALS_VERSION, CURRENCY_CODES,
)
from .pilot_usage_metering import (
    SUPPORTED_PERIODS, USAGE_METRICS, period_bucket,
)
from .tenant_auth import prepare_private_sqlite

INVOICES_TABLE = 'pilot_invoice_drafts'
EVENTS_TABLE = 'pilot_invoice_events'
INVOICE_FORMAT = 'atlasiq-pilot-invoice-draft'
INVOICE_VERSION = 1
INVOICE_ID_PREFIX = 'inv_'
INVOICE_ID_BYTES = 12
INVOICE_ID_PATTERN = r'^inv_[0-9a-f]{24}$'
_INVOICE_ID_RE = re.compile(INVOICE_ID_PATTERN)
INVOICE_STATUSES = ('draft', 'issued', 'paid', 'void')
EVENT_ACTIONS = (
    'invoice_created', 'invoice_issued', 'invoice_paid', 'invoice_voided',
)
ALLOWED_TRANSITIONS = {
    'draft': ('issued', 'void'),
    'issued': ('paid', 'void'),
    'paid': (),
    'void': (),
}
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
MAX_TOTAL_MINOR = 10 ** 18
MIN_TOTAL_MINOR = -(10 ** 18)
MAX_COUNT = 10 ** 18
_DUE_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_LEDGER_TOTAL_KEYS = frozenset({
    'format', 'version', 'tenant_id', 'period', 'period_key',
    'period_start', 'period_end', 'evaluated_at', 'currency_filter',
    'currencies', 'currency_count',
})
_SUMMARY_KEYS = frozenset({
    'charge_amount_minor', 'reversal_amount_minor', 'net_amount_minor',
    'charge_quantity', 'reversal_quantity', 'net_quantity',
    'charge_entry_count', 'reversal_entry_count', 'entry_count',
    'by_metric',
})
_METRIC_KEYS = frozenset({
    'charge_amount_minor', 'reversal_amount_minor', 'net_amount_minor',
    'charge_quantity', 'reversal_quantity', 'net_quantity', 'entry_count',
})
_TRANSITION_MESSAGES = {
    ('issued', 'issued'): 'Invoice is already issued',
    ('paid', 'issued'): 'Paid invoices cannot be issued',
    ('void', 'issued'): 'Void invoices cannot be issued',
    ('draft', 'paid'): 'Invoice must be issued before it can be paid',
    ('paid', 'paid'): 'Invoice is already paid',
    ('void', 'paid'): 'Void invoices cannot be paid',
    ('paid', 'void'): 'Paid invoices cannot be voided',
    ('void', 'void'): 'Invoice is already void',
}

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {INVOICES_TABLE} (
    tenant_id TEXT NOT NULL,
    invoice_id TEXT NOT NULL,
    raw_state TEXT NOT NULL CHECK(raw_state IN ('draft','issued','paid','void')),
    period TEXT NOT NULL CHECK(period IN ('day','month')),
    period_key TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    currency_code TEXT NOT NULL CHECK(currency_code IN ('AUD','USD','NZD','GBP','EUR')),
    charge_amount_minor INTEGER NOT NULL,
    reversal_amount_minor INTEGER NOT NULL,
    net_amount_minor INTEGER NOT NULL,
    charge_quantity INTEGER NOT NULL,
    reversal_quantity INTEGER NOT NULL,
    net_quantity INTEGER NOT NULL,
    charge_entry_count INTEGER NOT NULL,
    reversal_entry_count INTEGER NOT NULL,
    entry_count INTEGER NOT NULL,
    by_metric TEXT NOT NULL,
    ledger_format TEXT NOT NULL,
    ledger_version INTEGER NOT NULL,
    ledger_evaluated_at TEXT NOT NULL,
    due_date TEXT NOT NULL,
    due_boundary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    issued_at TEXT,
    issued_by TEXT,
    paid_at TEXT,
    paid_by TEXT,
    voided_at TEXT,
    voided_by TEXT,
    PRIMARY KEY(tenant_id, invoice_id),
    UNIQUE(tenant_id, period_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_invoice_drafts_tenant
    ON {INVOICES_TABLE}(tenant_id, created_at DESC, invoice_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    invoice_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'invoice_created', 'invoice_issued', 'invoice_paid', 'invoice_voided')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_invoice_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_invoice_drafts_no_delete
    BEFORE DELETE ON {INVOICES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot invoice drafts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invoice_drafts_lifecycle_only
    BEFORE UPDATE ON {INVOICES_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.invoice_id = OLD.invoice_id
        AND NEW.period = OLD.period
        AND NEW.period_key = OLD.period_key
        AND NEW.period_start = OLD.period_start
        AND NEW.period_end = OLD.period_end
        AND NEW.currency_code = OLD.currency_code
        AND NEW.charge_amount_minor = OLD.charge_amount_minor
        AND NEW.reversal_amount_minor = OLD.reversal_amount_minor
        AND NEW.net_amount_minor = OLD.net_amount_minor
        AND NEW.charge_quantity = OLD.charge_quantity
        AND NEW.reversal_quantity = OLD.reversal_quantity
        AND NEW.net_quantity = OLD.net_quantity
        AND NEW.charge_entry_count = OLD.charge_entry_count
        AND NEW.reversal_entry_count = OLD.reversal_entry_count
        AND NEW.entry_count = OLD.entry_count
        AND NEW.by_metric = OLD.by_metric
        AND NEW.ledger_format = OLD.ledger_format
        AND NEW.ledger_version = OLD.ledger_version
        AND NEW.ledger_evaluated_at = OLD.ledger_evaluated_at
        AND NEW.due_date = OLD.due_date
        AND NEW.due_boundary = OLD.due_boundary
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND (
            (OLD.raw_state = 'draft' AND NEW.raw_state = 'issued'
             AND NEW.issued_at IS NOT NULL AND NEW.issued_by IS NOT NULL
             AND NEW.paid_at IS NULL AND NEW.paid_by IS NULL
             AND NEW.voided_at IS NULL AND NEW.voided_by IS NULL)
            OR
            (OLD.raw_state = 'issued' AND NEW.raw_state = 'paid'
             AND NEW.issued_at IS OLD.issued_at
             AND NEW.issued_by IS OLD.issued_by
             AND NEW.paid_at IS NOT NULL AND NEW.paid_by IS NOT NULL
             AND NEW.voided_at IS NULL AND NEW.voided_by IS NULL)
            OR
            ((OLD.raw_state = 'draft' OR OLD.raw_state = 'issued')
             AND NEW.raw_state = 'void'
             AND NEW.issued_at IS OLD.issued_at
             AND NEW.issued_by IS OLD.issued_by
             AND NEW.paid_at IS OLD.paid_at
             AND NEW.paid_by IS OLD.paid_by
             AND NEW.voided_at IS NOT NULL AND NEW.voided_by IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot invoice snapshots are immutable except lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invoice_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot invoice events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_invoice_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot invoice events are append-only'); END;
"""


class InvoiceError(ValueError):
    """Safe base error for pilot invoice registry operations."""


class InvoiceValidationError(InvoiceError):
    """Invalid identifier/period/totals/due-date/query input (no raw echo)."""


class InvoiceNotFoundError(InvoiceError):
    """Generic own-tenant invoice-not-found error (foreign and missing alike)."""


class InvoiceStateError(InvoiceError):
    """Requested invoice lifecycle transition is not allowed."""


class InvoiceConflictError(InvoiceError):
    """Invoice period key already exists with a different snapshot/due date."""


class InvoiceStorageError(InvoiceError):
    """Private invoice storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise InvoiceValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise InvoiceValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    return _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, 'actor', MAX_ACTOR_LENGTH)


def _clean_invoice_id(value):
    if (not isinstance(value, str) or len(value) > 200
            or not _INVOICE_ID_RE.fullmatch(value)):
        raise InvoiceValidationError('invoice_id is invalid')
    return value


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in INVOICE_STATUSES:
        raise InvoiceValidationError(
            'status must be one of: ' + ', '.join(INVOICE_STATUSES))
    return value


def _clean_currency(value, label):
    if not isinstance(value, str) or value not in CURRENCY_CODES:
        raise InvoiceValidationError(
            label + ' must be one of: ' + ', '.join(CURRENCY_CODES))
    return value


def _clean_overdue_filter(value):
    if type(value) is not bool:
        raise InvoiceValidationError('overdue must be a boolean')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise InvoiceValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise InvoiceValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
    return limit, offset


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _coerce_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise InvoiceValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_due_date(value):
    if (not isinstance(value, str) or not _DUE_DATE_RE.fullmatch(value)):
        raise InvoiceValidationError('due_date must be a YYYY-MM-DD date')
    try:
        parsed = date.fromisoformat(value)
        boundary = datetime.combine(
            parsed + timedelta(days=1), datetime_time.min, timezone.utc)
    except (ValueError, TypeError, OverflowError):
        raise InvoiceValidationError(
            'due_date must be a YYYY-MM-DD date') from None
    return parsed.isoformat(), _iso(boundary)


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _bounded_int(value, low, high, message):
    if type(value) is not int or value < low or value > high:
        raise InvoiceValidationError(message)
    return value


def _validate_metric_summary(raw):
    if not isinstance(raw, dict) or set(raw) != _METRIC_KEYS:
        raise InvoiceValidationError(
            'period_totals metric summary has an invalid shape')
    charge_amount = _bounded_int(
        raw['charge_amount_minor'], 0, MAX_TOTAL_MINOR,
        'period_totals metric summary is invalid')
    reversal_amount = _bounded_int(
        raw['reversal_amount_minor'], MIN_TOTAL_MINOR, 0,
        'period_totals metric summary is invalid')
    net_amount = _bounded_int(
        raw['net_amount_minor'], MIN_TOTAL_MINOR, MAX_TOTAL_MINOR,
        'period_totals metric summary is invalid')
    charge_quantity = _bounded_int(
        raw['charge_quantity'], 0, MAX_COUNT,
        'period_totals metric summary is invalid')
    reversal_quantity = _bounded_int(
        raw['reversal_quantity'], -MAX_COUNT, 0,
        'period_totals metric summary is invalid')
    net_quantity = _bounded_int(
        raw['net_quantity'], -MAX_COUNT, MAX_COUNT,
        'period_totals metric summary is invalid')
    entry_count = _bounded_int(
        raw['entry_count'], 0, MAX_COUNT,
        'period_totals metric summary is invalid')
    if (charge_amount + reversal_amount != net_amount
            or charge_quantity + reversal_quantity != net_quantity):
        raise InvoiceValidationError(
            'period_totals metric summary totals are inconsistent')
    return {
        'charge_amount_minor': charge_amount,
        'reversal_amount_minor': reversal_amount,
        'net_amount_minor': net_amount,
        'charge_quantity': charge_quantity,
        'reversal_quantity': reversal_quantity,
        'net_quantity': net_quantity,
        'entry_count': entry_count,
    }


def _validate_currency_summary(raw):
    if not isinstance(raw, dict) or set(raw) != _SUMMARY_KEYS:
        raise InvoiceValidationError(
            'period_totals currency summary has an invalid shape')
    charge_amount = _bounded_int(
        raw['charge_amount_minor'], 0, MAX_TOTAL_MINOR,
        'period_totals currency summary is invalid')
    reversal_amount = _bounded_int(
        raw['reversal_amount_minor'], MIN_TOTAL_MINOR, 0,
        'period_totals currency summary is invalid')
    net_amount = _bounded_int(
        raw['net_amount_minor'], MIN_TOTAL_MINOR, MAX_TOTAL_MINOR,
        'period_totals currency summary is invalid')
    charge_quantity = _bounded_int(
        raw['charge_quantity'], 0, MAX_COUNT,
        'period_totals currency summary is invalid')
    reversal_quantity = _bounded_int(
        raw['reversal_quantity'], -MAX_COUNT, 0,
        'period_totals currency summary is invalid')
    net_quantity = _bounded_int(
        raw['net_quantity'], -MAX_COUNT, MAX_COUNT,
        'period_totals currency summary is invalid')
    charge_entries = _bounded_int(
        raw['charge_entry_count'], 0, MAX_COUNT,
        'period_totals currency summary is invalid')
    reversal_entries = _bounded_int(
        raw['reversal_entry_count'], 0, MAX_COUNT,
        'period_totals currency summary is invalid')
    entry_count = _bounded_int(
        raw['entry_count'], 0, MAX_COUNT,
        'period_totals currency summary is invalid')
    if (charge_amount + reversal_amount != net_amount
            or charge_quantity + reversal_quantity != net_quantity
            or charge_entries + reversal_entries != entry_count):
        raise InvoiceValidationError(
            'period_totals currency summary totals are inconsistent')
    metrics = raw['by_metric']
    if not isinstance(metrics, dict) or set(metrics) != set(USAGE_METRICS):
        raise InvoiceValidationError(
            'period_totals metric breakdown has an invalid shape')
    normalized_metrics = {}
    for metric in USAGE_METRICS:
        normalized_metrics[metric] = _validate_metric_summary(metrics[metric])
    for key in ('charge_amount_minor', 'reversal_amount_minor',
                'net_amount_minor', 'charge_quantity', 'reversal_quantity',
                'net_quantity', 'entry_count'):
        if sum(item[key] for item in normalized_metrics.values()) != raw[key]:
            raise InvoiceValidationError(
                'period_totals metric breakdown totals are inconsistent')
    return {
        'charge_amount_minor': charge_amount,
        'reversal_amount_minor': reversal_amount,
        'net_amount_minor': net_amount,
        'charge_quantity': charge_quantity,
        'reversal_quantity': reversal_quantity,
        'net_quantity': net_quantity,
        'charge_entry_count': charge_entries,
        'reversal_entry_count': reversal_entries,
        'entry_count': entry_count,
        'by_metric': normalized_metrics,
    }


def _normalize_ledger_totals(period_totals, tenant_id, currency_code=None):
    if not isinstance(period_totals, dict):
        raise InvoiceValidationError('period_totals must be an object')
    if set(period_totals) != _LEDGER_TOTAL_KEYS:
        raise InvoiceValidationError('period_totals has an invalid shape')
    if period_totals['format'] != BILLING_TOTALS_FORMAT:
        raise InvoiceValidationError('period_totals format is invalid')
    version = period_totals['version']
    if type(version) is not int or version != BILLING_TOTALS_VERSION:
        raise InvoiceValidationError('period_totals version is invalid')
    if period_totals['tenant_id'] != tenant_id:
        raise InvoiceValidationError(
            'period_totals tenant does not match tenant_id')
    period = period_totals['period']
    if not isinstance(period, str) or period not in SUPPORTED_PERIODS:
        raise InvoiceValidationError(
            'period_totals period must be one of: '
            + ', '.join(SUPPORTED_PERIODS))
    period_key = period_totals['period_key']
    if not isinstance(period_key, str) or not period_key:
        raise InvoiceValidationError('period_totals period_key is invalid')
    raw_start = period_totals['period_start']
    raw_end = period_totals['period_end']
    try:
        start = _parse_instant(raw_start)
        end = _parse_instant(raw_end)
        bucket = period_bucket(start, period)
    except Exception:
        raise InvoiceValidationError(
            'period_totals period bounds are invalid') from None
    if (bucket['key'] != period_key or bucket['start'] != raw_start
            or bucket['end'] != raw_end or end <= start):
        raise InvoiceValidationError(
            'period_totals period bounds are invalid')
    try:
        evaluated = _iso(_parse_instant(period_totals['evaluated_at']))
    except Exception:
        raise InvoiceValidationError(
            'period_totals evaluated_at is invalid') from None
    currencies = period_totals['currencies']
    if not isinstance(currencies, dict):
        raise InvoiceValidationError(
            'period_totals currencies must be an object')
    if not currencies:
        raise InvoiceValidationError(
            'period_totals must contain at least one currency entry')
    currency_count = period_totals['currency_count']
    if type(currency_count) is not int or currency_count != len(currencies):
        raise InvoiceValidationError(
            'period_totals currency_count is invalid')
    validated = {}
    for code, summary in currencies.items():
        if not isinstance(code, str) or code not in CURRENCY_CODES:
            raise InvoiceValidationError(
                'period_totals currencies must use allowlisted codes: '
                + ', '.join(CURRENCY_CODES))
        validated[code] = _validate_currency_summary(summary)
    currency_filter = period_totals['currency_filter']
    if currency_filter is not None:
        if (not isinstance(currency_filter, str)
                or currency_filter not in CURRENCY_CODES):
            raise InvoiceValidationError(
                'period_totals currency_filter is invalid')
    if currency_code is not None:
        currency_code = _clean_currency(currency_code, 'currency_code')
        if currency_code not in validated:
            raise InvoiceValidationError(
                'currency_code is not present in period_totals')
        selected = currency_code
    else:
        if len(validated) != 1:
            raise InvoiceValidationError(
                'period_totals must contain exactly one currency; '
                'pass currency_code to select one')
        selected = next(iter(validated))
    if currency_filter is not None and currency_filter != selected:
        raise InvoiceValidationError(
            'period_totals currency_filter does not match selected currency')
    return {
        'period': period,
        'period_key': period_key,
        'period_start': bucket['start'],
        'period_end': bucket['end'],
        'currency_code': selected,
        'summary': validated[selected],
        'ledger_format': BILLING_TOTALS_FORMAT,
        'ledger_version': version,
        'ledger_evaluated_at': evaluated,
    }


def _checked_status(value):
    if value not in INVOICE_STATUSES:
        raise InvoiceStorageError('Invoice storage unavailable')
    return value


class PilotInvoiceRegistry:
    """Private SQLite-backed tenant-scoped pilot invoice draft registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise InvoiceValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise InvoiceValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise InvoiceValidationError('id_generator must be callable')
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise InvoiceStorageError(
                'Invoice storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise InvoiceStorageError('Invoice storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_iso(self):
        try:
            value = self._now()
        except Exception:
            raise InvoiceError('Invoice clock is invalid') from None
        try:
            return _iso(_parse_instant(value))
        except ValueError:
            raise InvoiceError('Invoice clock is invalid') from None

    def _new_invoice_id(self):
        if self._id_generator is None:
            return INVOICE_ID_PREFIX + secrets.token_hex(INVOICE_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise InvoiceError('Invoice id generator is invalid') from None
        if (not isinstance(value, str)
                or not _INVOICE_ID_RE.fullmatch(value)):
            raise InvoiceError('Invoice id generator is invalid')
        return value

    @staticmethod
    def _decode_by_metric(raw):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            raise InvoiceStorageError(
                'Invoice storage unavailable') from None
        if not isinstance(data, dict) or set(data) != set(USAGE_METRICS):
            raise InvoiceStorageError('Invoice storage unavailable')
        normalized = {}
        for metric in USAGE_METRICS:
            try:
                normalized[metric] = _validate_metric_summary(data[metric])
            except InvoiceValidationError:
                raise InvoiceStorageError(
                    'Invoice storage unavailable') from None
        return normalized

    @classmethod
    def _public_invoice(cls, row, now_iso):
        status = _checked_status(row['raw_state'])
        by_metric = cls._decode_by_metric(row['by_metric'])
        return {
            'invoice_id': row['invoice_id'],
            'tenant_id': row['tenant_id'],
            'status': status,
            'is_overdue': (
                status == 'issued' and now_iso >= row['due_boundary']),
            'period': row['period'],
            'period_key': row['period_key'],
            'period_start': row['period_start'],
            'period_end': row['period_end'],
            'currency_code': row['currency_code'],
            'charge_amount_minor': int(row['charge_amount_minor']),
            'reversal_amount_minor': int(row['reversal_amount_minor']),
            'net_amount_minor': int(row['net_amount_minor']),
            'charge_quantity': int(row['charge_quantity']),
            'reversal_quantity': int(row['reversal_quantity']),
            'net_quantity': int(row['net_quantity']),
            'charge_entry_count': int(row['charge_entry_count']),
            'reversal_entry_count': int(row['reversal_entry_count']),
            'entry_count': int(row['entry_count']),
            'by_metric': by_metric,
            'ledger_format': row['ledger_format'],
            'ledger_version': int(row['ledger_version']),
            'ledger_evaluated_at': row['ledger_evaluated_at'],
            'due_date': row['due_date'],
            'due_at': row['due_boundary'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'issued_at': row['issued_at'],
            'issued_by': row['issued_by'],
            'paid_at': row['paid_at'],
            'paid_by': row['paid_by'],
            'voided_at': row['voided_at'],
            'voided_by': row['voided_by'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise InvoiceStorageError(
                'Invoice storage unavailable') from None
        if not isinstance(detail, dict):
            raise InvoiceStorageError('Invoice storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'invoice_id': row['invoice_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _fetch_invoice_locked(db, tenant_id, invoice_id):
        try:
            return db.execute(
                'SELECT * FROM ' + INVOICES_TABLE +
                ' WHERE tenant_id=? AND invoice_id=?',
                (tenant_id, invoice_id)).fetchone()
        except sqlite3.Error:
            raise InvoiceStorageError('Invoice storage unavailable') from None

    @staticmethod
    def _fetch_by_period_locked(db, tenant_id, period_key):
        try:
            return db.execute(
                'SELECT * FROM ' + INVOICES_TABLE +
                ' WHERE tenant_id=? AND period_key=?',
                (tenant_id, period_key)).fetchone()
        except sqlite3.Error:
            raise InvoiceStorageError('Invoice storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, invoice_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,invoice_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, invoice_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise InvoiceStorageError('Invoice storage unavailable') from None

    @staticmethod
    def _snapshot_matches(row, normalized, summary, by_metric_json,
                          due_date, due_boundary):
        return (
            row['period'] == normalized['period']
            and row['period_key'] == normalized['period_key']
            and row['period_start'] == normalized['period_start']
            and row['period_end'] == normalized['period_end']
            and row['currency_code'] == normalized['currency_code']
            and int(row['charge_amount_minor'])
            == summary['charge_amount_minor']
            and int(row['reversal_amount_minor'])
            == summary['reversal_amount_minor']
            and int(row['net_amount_minor']) == summary['net_amount_minor']
            and int(row['charge_quantity']) == summary['charge_quantity']
            and int(row['reversal_quantity'])
            == summary['reversal_quantity']
            and int(row['net_quantity']) == summary['net_quantity']
            and int(row['charge_entry_count'])
            == summary['charge_entry_count']
            and int(row['reversal_entry_count'])
            == summary['reversal_entry_count']
            and int(row['entry_count']) == summary['entry_count']
            and row['by_metric'] == by_metric_json
            and row['ledger_format'] == normalized['ledger_format']
            and int(row['ledger_version']) == normalized['ledger_version']
            and row['due_date'] == due_date
            and row['due_boundary'] == due_boundary
        )

    def create_draft(self, tenant_id, period_totals, *, due_date, actor,
                     currency_code=None):
        """Create one idempotent own-tenant invoice draft for a ledger period."""
        tenant_id = _clean_tenant_id(tenant_id)
        actor = _clean_actor(actor)
        normalized = _normalize_ledger_totals(
            period_totals, tenant_id, currency_code=currency_code)
        due_date, due_boundary = _clean_due_date(due_date)
        summary = normalized['summary']
        by_metric_json = _canonical_json(summary['by_metric'])
        created_detail = {
            'period': normalized['period'],
            'period_key': normalized['period_key'],
            'currency_code': normalized['currency_code'],
            'charge_amount_minor': summary['charge_amount_minor'],
            'reversal_amount_minor': summary['reversal_amount_minor'],
            'net_amount_minor': summary['net_amount_minor'],
            'entry_count': summary['entry_count'],
            'due_date': due_date,
            'due_at': due_boundary,
        }
        with self._lock:
            self._require_open()
            now_iso = self._now_iso()
            for _attempt in range(5):
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_by_period_locked(
                        self._db, tenant_id, normalized['period_key'])
                    if existing is not None:
                        if not self._snapshot_matches(
                                existing, normalized, summary,
                                by_metric_json, due_date, due_boundary):
                            self._db.rollback()
                            raise InvoiceConflictError(
                                'An invoice draft already exists for this period')
                        self._db.rollback()
                        return {
                            **self._public_invoice(existing, now_iso),
                            'created': False,
                            'idempotent_replay': True,
                        }
                    invoice_id = self._new_invoice_id()
                    if self._fetch_invoice_locked(
                            self._db, tenant_id, invoice_id) is not None:
                        self._db.rollback()
                        continue
                    self._db.execute(
                        'INSERT INTO ' + INVOICES_TABLE +
                        '(tenant_id,invoice_id,raw_state,period,period_key,'
                        'period_start,period_end,currency_code,'
                        'charge_amount_minor,reversal_amount_minor,'
                        'net_amount_minor,charge_quantity,reversal_quantity,'
                        'net_quantity,charge_entry_count,reversal_entry_count,'
                        'entry_count,by_metric,ledger_format,ledger_version,'
                        'ledger_evaluated_at,due_date,due_boundary,created_at,'
                        'created_by,issued_at,issued_by,paid_at,paid_by,'
                        'voided_at,voided_by)'
                        ' VALUES(?,?,\'draft\',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                        '?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL,NULL)',
                        (tenant_id, invoice_id, normalized['period'],
                         normalized['period_key'],
                         normalized['period_start'],
                         normalized['period_end'],
                         normalized['currency_code'],
                         summary['charge_amount_minor'],
                         summary['reversal_amount_minor'],
                         summary['net_amount_minor'],
                         summary['charge_quantity'],
                         summary['reversal_quantity'],
                         summary['net_quantity'],
                         summary['charge_entry_count'],
                         summary['reversal_entry_count'],
                         summary['entry_count'], by_metric_json,
                         normalized['ledger_format'],
                         normalized['ledger_version'],
                         normalized['ledger_evaluated_at'], due_date,
                         due_boundary, now_iso, actor))
                    self._append_event_locked(
                        self._db, tenant_id, invoice_id, 'invoice_created',
                        actor, now_iso, created_detail)
                    row = self._fetch_invoice_locked(
                        self._db, tenant_id, invoice_id)
                    self._db.commit()
                    return {
                        **self._public_invoice(row, now_iso),
                        'created': True,
                        'idempotent_replay': False,
                    }
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise InvoiceStorageError(
                        'Invoice storage unavailable') from None
                except InvoiceError:
                    self._rollback_quietly()
                    raise
            raise InvoiceStorageError('Could not allocate invoice id')

    def get_invoice(self, tenant_id, invoice_id):
        """Return own-tenant public invoice metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        invoice_id = _clean_invoice_id(invoice_id)
        with self._lock:
            self._require_open()
            row = self._fetch_invoice_locked(
                self._db, tenant_id, invoice_id)
            now_iso = self._now_iso()
            return None if row is None else self._public_invoice(row, now_iso)

    get_draft = get_invoice

    def list_invoices(self, tenant_id, *, status=None, overdue=None,
                      currency_code=None, limit=DEFAULT_QUERY_LIMIT,
                      offset=0):
        """List own-tenant invoices newest-first with computed filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if overdue is not None:
            overdue = _clean_overdue_filter(overdue)
        if currency_code is not None:
            currency_code = _clean_currency(currency_code, 'currency_code')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now_iso = self._now_iso()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + INVOICES_TABLE +
                    ' WHERE tenant_id=? ORDER BY created_at DESC,'
                    ' invoice_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise InvoiceStorageError(
                    'Invoice storage unavailable') from None
            items = [self._public_invoice(row, now_iso) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            if currency_code is not None:
                items = [item for item in items
                         if item['currency_code'] == currency_code]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    list_drafts = list_invoices

    def _apply_transition(self, tenant_id, invoice_id, actor,
                          target_status, action):
        tenant_id = _clean_tenant_id(tenant_id)
        invoice_id = _clean_invoice_id(invoice_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now_iso = self._now_iso()
            updated = None
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_invoice_locked(
                    self._db, tenant_id, invoice_id)
                if row is None:
                    self._db.rollback()
                    raise InvoiceNotFoundError('Invoice not found')
                current = _checked_status(row['raw_state'])
                if target_status not in ALLOWED_TRANSITIONS[current]:
                    self._db.rollback()
                    raise InvoiceStateError(
                        _TRANSITION_MESSAGES.get(
                            (current, target_status),
                            'Invoice transition is not allowed'))
                if target_status == 'issued':
                    cursor = self._db.execute(
                        'UPDATE ' + INVOICES_TABLE +
                        " SET raw_state='issued', issued_at=?, issued_by=?"
                        ' WHERE tenant_id=? AND invoice_id=?'
                        " AND raw_state='draft'",
                        (now_iso, actor, tenant_id, invoice_id))
                    detail = {
                        'previous_status': current,
                        'due_date': row['due_date'],
                        'due_at': row['due_boundary'],
                    }
                elif target_status == 'paid':
                    cursor = self._db.execute(
                        'UPDATE ' + INVOICES_TABLE +
                        " SET raw_state='paid', paid_at=?, paid_by=?"
                        ' WHERE tenant_id=? AND invoice_id=?'
                        " AND raw_state='issued'",
                        (now_iso, actor, tenant_id, invoice_id))
                    detail = {'previous_status': current}
                else:
                    cursor = self._db.execute(
                        'UPDATE ' + INVOICES_TABLE +
                        " SET raw_state='void', voided_at=?, voided_by=?"
                        ' WHERE tenant_id=? AND invoice_id=?'
                        ' AND raw_state=?',
                        (now_iso, actor, tenant_id, invoice_id, current))
                    detail = {'previous_status': current}
                if cursor.rowcount != 1:
                    raise InvoiceStorageError('Invoice storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, invoice_id, action, actor, now_iso,
                    detail)
                updated = self._fetch_invoice_locked(
                    self._db, tenant_id, invoice_id)
                if updated is None:
                    raise InvoiceStorageError('Invoice storage unavailable')
                self._db.commit()
            except InvoiceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise InvoiceStorageError(
                    'Invoice storage unavailable') from None
            return self._public_invoice(updated, now_iso)

    def issue_invoice(self, tenant_id, invoice_id, *, actor):
        """Issue one own-tenant draft invoice (draft -> issued)."""
        return self._apply_transition(
            tenant_id, invoice_id, actor, 'issued', 'invoice_issued')

    issue_draft = issue_invoice

    def pay_invoice(self, tenant_id, invoice_id, *, actor):
        """Mark one own-tenant issued invoice paid (issued -> paid)."""
        return self._apply_transition(
            tenant_id, invoice_id, actor, 'paid', 'invoice_paid')

    mark_paid = pay_invoice
    mark_invoice_paid = pay_invoice

    def void_invoice(self, tenant_id, invoice_id, *, actor):
        """Void one own-tenant draft/issued invoice (draft/issued -> void)."""
        return self._apply_transition(
            tenant_id, invoice_id, actor, 'void', 'invoice_voided')

    void_draft = void_invoice

    def list_events(self, tenant_id, *, invoice_id=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only invoice audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if invoice_id is not None:
            invoice_id = _clean_invoice_id(invoice_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if invoice_id is None:
                    rows = self._db.execute(
                        'SELECT * FROM ' + EVENTS_TABLE +
                        ' WHERE tenant_id=? ORDER BY event_id ASC'
                        ' LIMIT ? OFFSET ?',
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        'SELECT * FROM ' + EVENTS_TABLE +
                        ' WHERE tenant_id=? AND invoice_id=?'
                        ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                        (tenant_id, invoice_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise InvoiceStorageError(
                    'Invoice storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


InvoiceRegistry = PilotInvoiceRegistry
PilotInvoiceStore = PilotInvoiceRegistry

__all__ = [
    'ALLOWED_TRANSITIONS',
    'BILLING_TOTALS_FORMAT',
    'BILLING_TOTALS_VERSION',
    'CURRENCY_CODES',
    'DEFAULT_QUERY_LIMIT',
    'EVENT_ACTIONS',
    'EVENTS_TABLE',
    'INVOICES_TABLE',
    'INVOICE_FORMAT',
    'INVOICE_ID_BYTES',
    'INVOICE_ID_PATTERN',
    'INVOICE_ID_PREFIX',
    'INVOICE_STATUSES',
    'INVOICE_VERSION',
    'InvoiceConflictError',
    'InvoiceError',
    'InvoiceNotFoundError',
    'InvoiceRegistry',
    'InvoiceStateError',
    'InvoiceStorageError',
    'InvoiceValidationError',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'PilotInvoiceRegistry',
    'PilotInvoiceStore',
]

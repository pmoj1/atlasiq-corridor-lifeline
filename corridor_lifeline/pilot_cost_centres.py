"""Tenant-scoped pilot cost-centre budget registry backend (A366).

Audit of existing billing/invoice/quota code before adding this module
(2026-12-21):
- ``pilot_billing_ledger.py`` (A355) stores tenant-scoped append-only usage
  charge/reversal entries and per-currency ``period_totals`` snapshots; it has
  no cost-centre records, site labels, monthly caps, spend postings,
  cap-utilisation/over-cap status or cost-centre audit history. This module
  imports its ``CURRENCY_CODES`` allowlist and minor-unit bound rather than
  duplicating them, and never writes ledger entries.
- ``pilot_invoices.py`` (A357) stores tenant invoice drafts built from
  caller-supplied A355 ledger period totals with due/overdue lifecycle; it has
  no cost centres, monthly budget caps, spend postings or utilisation/over-cap
  evaluation. It is untouched and not duplicated.
- ``pilot_quota_policy.py`` (A337) stores per-tenant resource unit-count quota
  limit/window policies and policy history; it explicitly has no currency,
  pricing, cost, monetary cap or spend-posting capability.
  ``pilot_usage_metering.py`` (A307) records usage counts and evaluates unit
  quotas; ``pilot_usage_alerts.py`` plans unit threshold alerts;
  ``pilot_error_budget.py`` evaluates availability error budgets. None is a
  monetary cost-centre budget registry.
Repo-wide grep found no existing cost-centre/budget module. A366 therefore
adds ONE new standalone module + NEW tests only; no existing file is edited.

Public contract:
- Constants: ``COST_CENTRE_FORMAT='atlasiq-pilot-cost-centre'``,
  ``COST_CENTRE_VERSION=1``, ``BUDGET_PERIOD='month'``,
  ``CURRENCY_CODES`` (re-exported A355 allowlist ``AUD/USD/NZD/GBP/EUR``),
  ``MAX_MONTHLY_CAP_MINOR``/``MAX_SPEND_POSTING_MINOR`` (A355
  ``MAX_AMOUNT_MINOR`` = 10**12), ``EVENT_ACTIONS=('cost_centre_created',
  'spend_posted')``, ``BUDGET_RESULTS=('within_cap','at_cap','over_cap')``.
- ``PilotCostCentreRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``CostCentreRegistry``/``CostCentreStore``) stores own-tenant records in
  private SQLite tables (0600 file / 0700 directory via
  ``prepare_private_sqlite``; ``:memory:`` supported; context manager;
  idempotent close; wiring should pass the existing private ``pilot.sqlite3``
  path so backup/restore snapshots cover it):
  - ``pilot_cost_centres``: composite key ``(tenant_id, cost_centre_id)``,
    unique ``(tenant_id, label_key)``, caller label/site label, allowlisted
    currency, caller-supplied integer monthly cap in minor units, created
    timestamp/actor. Cost-centre records are immutable after creation (SQLite
    triggers reject UPDATE and DELETE; no edit/delete API).
  - ``pilot_cost_centre_postings``: append-only spend postings with
    composite key ``(tenant_id, posting_id)``, unique
    ``(tenant_id, cost_centre_id, idempotency_key)``, explicit monthly
    ``period_key``/UTC bounds, currency snapshot, non-negative integer
    ``amount_minor`` in minor units, recorded timestamp/actor. SQLite triggers
    reject UPDATE and DELETE; no edit/delete API.
  - ``pilot_cost_centre_events``: append-only chronological audit history
    (SQLite no-update/no-delete triggers) for ``cost_centre_created`` and
    ``spend_posted`` with tenant/cost-centre/action/actor/at and safe
    structural JSON detail. No secret/contact/email/phone/payment-card/
    bank/price/tax/discount/rate fields or free-text notes exist.
- ``create_cost_centre(tenant_id, *, label, site_label, currency_code,
  monthly_cap_minor, actor)`` validates clean bounded identifiers/labels,
  exact allowlisted uppercase currency code, caller-supplied positive integer
  ``monthly_cap_minor`` (1..``MAX_MONTHLY_CAP_MINOR``; no default or price is
  invented), and actor. Labels are identifier labels only (no spaces/secret
  values); uniqueness is per tenant on casefolded label key, preserving the
  caller display label. Generates ``cc_`` + 24 hex ids (optional deterministic
  ``id_generator(prefix)``; 5-attempt collision retry) and appends a
  ``cost_centre_created`` event atomically. Same label in another tenant is
  independent. ``get_cost_centre(tenant_id, cost_centre_id)`` returns the
  public own-tenant record or ``None`` for missing/foreign ids;
  ``list_cost_centres(tenant_id, *, site_label=None, currency_code=None,
  limit=200, offset=0)`` returns own-tenant records ordered
  ``label_key ASC, cost_centre_id ASC`` with validated optional filters and
  bounded pagination.
- ``post_spend(tenant_id, cost_centre_id, *, idempotency_key, period_key,
  amount_minor, actor)`` (alias ``record_spend``) records one immutable
  caller-supplied spend posting for an own-tenant cost centre and monthly
  period. ``period_key`` is strict ``YYYY-MM`` and its UTC month bounds are
  derived through A307 ``period_bucket(..., 'month')``; no ledger/usage rows
  are read or written. ``amount_minor`` is a caller-supplied integer minor-unit
  amount 0..``MAX_SPEND_POSTING_MINOR`` (zero allowed; no pricing, tax, FX,
  conversion or multiplication is inferred). Currency always matches the cost
  centre's allowlisted currency. Idempotency is scoped per tenant + cost
  centre + ``idempotency_key``: exact replay of period/amount returns the
  original posting with ``posted:false``/``idempotent_replay:true`` and writes
  no event; reusing a key for another period or amount raises
  ``CostCentreConflictError`` with no mutation. Postings are never rejected
  for exceeding the cap — they are recorded and over-cap status is reported on
  reads. Missing/foreign cost-centre ids raise generic
  ``CostCentreNotFoundError('Cost centre not found')`` without cross-tenant
  lookup. ``get_posting(tenant_id, posting_id)`` returns a public posting or
  ``None`` (foreign/missing); ``list_postings(tenant_id, cost_centre_id=None,
  *, period_key=None, limit=200, offset=0)`` returns own-tenant postings in
  chronological ``posted_at ASC, posting_id ASC`` order with optional filters
  and bounded pagination.
- Pure deterministic ``evaluate_cap_utilisation(monthly_cap_minor,
  spent_minor)`` validates a positive integer cap and non-negative integer
  spend and returns ``monthly_cap_minor``, ``spent_minor``,
  ``remaining_minor=max(cap-spent,0)``, ``over_cap_minor=max(spent-cap,0)``,
  ``is_over_cap=spent>cap``, ``is_at_cap=spent==cap``,
  ``within_cap=spent<=cap``, ``utilisation_basis_points=floor(spent*10000/
  cap)`` and ``utilisation_percent=utilisation_basis_points/100``. At-cap is
  100% and not over-cap; over-cap is strictly above the cap and reports the
  exact excess. No I/O or policy lookup.
- ``budget_status(tenant_id, cost_centre_id, *, period_key=None, at=None)``
  returns the own-tenant cost-centre identity, monthly period bounds, cap,
  posting count, total posted spend in minor units, and all pure utilisation/
  over-cap fields plus ``evaluated_at``. If ``period_key`` is omitted the UTC
  month is derived from explicit ``at`` or the injected clock; explicit
  ``period_key`` validates the same A307 month bucket. Missing/foreign ids
  raise generic not-found. ``list_budget_statuses(tenant_id, *,
  period_key=None, at=None, over_cap=None, limit=200, offset=0)`` returns
  deterministic own-tenant statuses ordered by label key/id with optional
  strict-boolean over-cap filter and bounded pagination.
- ``list_events(tenant_id, *, cost_centre_id=None, action=None, limit=200,
  offset=0)`` (alias ``list_history``) returns own-tenant chronological
  append-only audit events with optional cost-centre/action filters and bounded
  pagination; event keys are ``event_id``, ``tenant_id``, ``cost_centre_id``,
  ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every record/posting/status/event query and write
  filters by tenant_id; same labels, ids and idempotency keys may exist
  independently in other tenants; foreign/missing reads return None/empty or
  generic not-found; all validation/conflict/notfound/storage/clock/id-generator
  errors are fixed bounded secret-free messages that never echo raw inputs.
  Injected clock accepts timezone-aware datetime/ISO-8601/epoch seconds
  normalized to UTC microseconds; invalid clocks fail closed. Only stdlib plus
  existing A355 currency/amount constants, A307 ``period_bucket`` and
  ``prepare_private_sqlite`` are imported. No actual charging/payment/network/
  email/provider/deployment calls; synthetic tests only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .pilot_billing_ledger import CURRENCY_CODES, MAX_AMOUNT_MINOR
from .pilot_usage_metering import period_bucket
from .tenant_auth import prepare_private_sqlite

COST_CENTRE_FORMAT = 'atlasiq-pilot-cost-centre'
COST_CENTRE_VERSION = 1
BUDGET_PERIOD = 'month'
COST_CENTRES_TABLE = 'pilot_cost_centres'
POSTINGS_TABLE = 'pilot_cost_centre_postings'
EVENTS_TABLE = 'pilot_cost_centre_events'
COST_CENTRE_ID_PREFIX = 'cc_'
POSTING_ID_PREFIX = 'csp_'
COST_CENTRE_ID_PATTERN = r'^cc_[0-9a-f]{24}$'
POSTING_ID_PATTERN = r'^csp_[0-9a-f]{24}$'
_COST_CENTRE_ID_RE = re.compile(COST_CENTRE_ID_PATTERN)
_POSTING_ID_RE = re.compile(POSTING_ID_PATTERN)
COST_CENTRE_LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
SITE_LABEL_PATTERN = COST_CENTRE_LABEL_PATTERN
_LABEL_RE = re.compile(COST_CENTRE_LABEL_PATTERN)
IDEMPOTENCY_KEY_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$'
_IDEMPOTENCY_KEY_RE = re.compile(IDEMPOTENCY_KEY_PATTERN)
_PERIOD_KEY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}$')
EVENT_ACTIONS = ('cost_centre_created', 'spend_posted')
BUDGET_RESULTS = ('within_cap', 'at_cap', 'over_cap')
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_IDEMPOTENCY_KEY_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_MONTHLY_CAP_MINOR = MAX_AMOUNT_MINOR
MAX_SPEND_POSTING_MINOR = MAX_AMOUNT_MINOR
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {COST_CENTRES_TABLE} (
    tenant_id TEXT NOT NULL,
    cost_centre_id TEXT NOT NULL,
    label TEXT NOT NULL,
    label_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    currency_code TEXT NOT NULL CHECK(currency_code IN ('AUD','USD','NZD','GBP','EUR')),
    monthly_cap_minor INTEGER NOT NULL CHECK(monthly_cap_minor > 0),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, cost_centre_id),
    UNIQUE(tenant_id, label_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_cost_centres_tenant
    ON {COST_CENTRES_TABLE}(tenant_id, label_key, cost_centre_id);
CREATE TABLE IF NOT EXISTS {POSTINGS_TABLE} (
    tenant_id TEXT NOT NULL,
    posting_id TEXT NOT NULL,
    cost_centre_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    period_key TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    currency_code TEXT NOT NULL CHECK(currency_code IN ('AUD','USD','NZD','GBP','EUR')),
    amount_minor INTEGER NOT NULL CHECK(amount_minor >= 0),
    posted_at TEXT NOT NULL,
    posted_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, posting_id),
    UNIQUE(tenant_id, cost_centre_id, idempotency_key),
    FOREIGN KEY(tenant_id, cost_centre_id)
        REFERENCES {COST_CENTRES_TABLE}(tenant_id, cost_centre_id),
    CHECK(period_end > period_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_cost_centre_postings_tenant
    ON {POSTINGS_TABLE}(tenant_id, cost_centre_id, period_key,
                        posted_at, posting_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    cost_centre_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'cost_centre_created', 'spend_posted')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_cost_centre_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centres_no_update
    BEFORE UPDATE ON {COST_CENTRES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centres_no_delete
    BEFORE DELETE ON {COST_CENTRES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centre_postings_no_update
    BEFORE UPDATE ON {POSTINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre postings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centre_postings_no_delete
    BEFORE DELETE ON {POSTINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre postings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centre_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_cost_centre_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot cost centre events are append-only'); END;
"""


class CostCentreError(ValueError):
    """Safe base error for pilot cost-centre budget registry operations."""


class CostCentreValidationError(CostCentreError):
    """Invalid identifier/label/currency/cap/period/amount/query input."""


class CostCentreNotFoundError(CostCentreError):
    """Generic own-tenant cost-centre-not-found error (foreign/missing alike)."""


class CostCentreConflictError(CostCentreError):
    """Duplicate tenant label or conflicting spend idempotency key."""


class CostCentreStorageError(CostCentreError):
    """Private cost-centre storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise CostCentreValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise CostCentreValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    value = _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)
    if _SECRET_TEXT.search(value):
        raise CostCentreValidationError(
            'tenant_id must not contain secret-like values')
    return value


def _clean_actor(value):
    value = _clean_text(value, 'actor', MAX_ACTOR_LENGTH)
    if _SECRET_TEXT.search(value):
        raise CostCentreValidationError(
            'actor must not contain secret-like values')
    return value


def _clean_label(value, label):
    if (not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH
            or not _LABEL_RE.fullmatch(value)):
        raise CostCentreValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise CostCentreValidationError(
            label + ' must not contain secret-like values')
    return value


def _clean_site_label(value):
    return _clean_label(value, 'site_label')


def _clean_cost_centre_id(value):
    if (not isinstance(value, str)
            or not _COST_CENTRE_ID_RE.fullmatch(value)):
        raise CostCentreValidationError('cost_centre_id is invalid')
    return value


def _clean_posting_id(value):
    if (not isinstance(value, str)
            or not _POSTING_ID_RE.fullmatch(value)):
        raise CostCentreValidationError('posting_id is invalid')
    return value


def _clean_idempotency_key(value):
    if (not isinstance(value, str)
            or not _IDEMPOTENCY_KEY_RE.fullmatch(value)):
        raise CostCentreValidationError('idempotency_key is invalid')
    if _SECRET_TEXT.search(value):
        raise CostCentreValidationError(
            'idempotency_key must not contain secret-like values')
    return value


def _clean_currency(value):
    if not isinstance(value, str) or value not in CURRENCY_CODES:
        raise CostCentreValidationError(
            'currency_code must be one of: ' + ', '.join(CURRENCY_CODES))
    return value


def _clean_cap(value):
    if type(value) is not int or not 1 <= value <= MAX_MONTHLY_CAP_MINOR:
        raise CostCentreValidationError(
            'monthly_cap_minor must be an integer from 1 to %d'
            % MAX_MONTHLY_CAP_MINOR)
    return value


def _clean_posting_amount(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_SPEND_POSTING_MINOR):
        raise CostCentreValidationError(
            'amount_minor must be an integer from 0 to %d'
            % MAX_SPEND_POSTING_MINOR)
    return value


def _clean_spent(value):
    if type(value) is not int or value < 0:
        raise CostCentreValidationError(
            'spent_minor must be a non-negative integer')
    return value


def _clean_bool(value, label):
    if type(value) is not bool:
        raise CostCentreValidationError(label + ' must be a boolean')
    return value


def _clean_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise CostCentreValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise CostCentreValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise CostCentreValidationError(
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
        raise CostCentreValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _month_bucket(period_key):
    if (not isinstance(period_key, str)
            or not _PERIOD_KEY_RE.fullmatch(period_key)):
        raise CostCentreValidationError('period_key must be YYYY-MM')
    year = int(period_key[:4])
    month = int(period_key[5:7])
    if year < 1 or not 1 <= month <= 12:
        raise CostCentreValidationError('period_key must be YYYY-MM')
    try:
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        bucket = period_bucket(start, BUDGET_PERIOD)
    except Exception:
        raise CostCentreValidationError(
            'period_key must be YYYY-MM') from None
    if (bucket['key'] != period_key
            or bucket['period'] != BUDGET_PERIOD):
        raise CostCentreValidationError('period_key must be YYYY-MM')
    return bucket['key'], bucket['start'], bucket['end']


def evaluate_cap_utilisation(monthly_cap_minor, spent_minor):
    """Pure deterministic monthly cap utilisation/over-cap evaluation."""
    cap = _clean_cap(monthly_cap_minor)
    spent = _clean_spent(spent_minor)
    basis_points = (spent * 10000) // cap
    if spent > cap:
        result = 'over_cap'
    elif spent == cap:
        result = 'at_cap'
    else:
        result = 'within_cap'
    return {
        'monthly_cap_minor': cap,
        'spent_minor': spent,
        'remaining_minor': max(cap - spent, 0),
        'over_cap_minor': max(spent - cap, 0),
        'is_over_cap': spent > cap,
        'is_at_cap': spent == cap,
        'within_cap': spent <= cap,
        'result': result,
        'utilisation_basis_points': basis_points,
        'utilisation_percent': basis_points / 100.0,
    }


class PilotCostCentreRegistry:
    """Private SQLite-backed tenant-scoped cost-centre budget registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise CostCentreValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise CostCentreValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise CostCentreValidationError('id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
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
            self._db.execute('PRAGMA foreign_keys=ON')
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
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise CostCentreStorageError('Cost centre storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_iso(self):
        try:
            value = self._now()
        except Exception:
            raise CostCentreError('Cost centre clock is invalid') from None
        try:
            return _iso(_parse_instant(value))
        except ValueError:
            raise CostCentreError('Cost centre clock is invalid') from None

    def _resolve_moment(self, at):
        if at is None:
            return self._now_iso()
        try:
            return _iso(_parse_instant(at))
        except ValueError:
            raise CostCentreValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_id(self, prefix):
        if self._id_generator is None:
            return prefix + secrets.token_hex(12)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise CostCentreError(
                'Cost centre id generator is invalid') from None
        pattern = (_COST_CENTRE_ID_RE if prefix == COST_CENTRE_ID_PREFIX
                   else _POSTING_ID_RE)
        if (not isinstance(value, str)
                or not pattern.fullmatch(value)):
            raise CostCentreError('Cost centre id generator is invalid')
        return value

    @staticmethod
    def _fetch_centre_locked(db, tenant_id, cost_centre_id):
        try:
            return db.execute(
                'SELECT * FROM ' + COST_CENTRES_TABLE +
                ' WHERE tenant_id=? AND cost_centre_id=?',
                (tenant_id, cost_centre_id)).fetchone()
        except sqlite3.Error:
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

    @staticmethod
    def _fetch_centre_by_label_locked(db, tenant_id, label_key):
        try:
            return db.execute(
                'SELECT * FROM ' + COST_CENTRES_TABLE +
                ' WHERE tenant_id=? AND label_key=?',
                (tenant_id, label_key)).fetchone()
        except sqlite3.Error:
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

    @staticmethod
    def _fetch_posting_locked(db, tenant_id, posting_id):
        try:
            return db.execute(
                'SELECT * FROM ' + POSTINGS_TABLE +
                ' WHERE tenant_id=? AND posting_id=?',
                (tenant_id, posting_id)).fetchone()
        except sqlite3.Error:
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

    @staticmethod
    def _fetch_posting_by_key_locked(db, tenant_id, cost_centre_id,
                                     idempotency_key):
        try:
            return db.execute(
                'SELECT * FROM ' + POSTINGS_TABLE +
                ' WHERE tenant_id=? AND cost_centre_id=?'
                ' AND idempotency_key=?',
                (tenant_id, cost_centre_id, idempotency_key)).fetchone()
        except sqlite3.Error:
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, cost_centre_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,cost_centre_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, cost_centre_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None

    @staticmethod
    def _public_cost_centre(row):
        return {
            'cost_centre_id': row['cost_centre_id'],
            'tenant_id': row['tenant_id'],
            'label': row['label'],
            'site_label': row['site_label'],
            'currency_code': row['currency_code'],
            'monthly_cap_minor': int(row['monthly_cap_minor']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }

    @staticmethod
    def _public_posting(row):
        return {
            'posting_id': row['posting_id'],
            'tenant_id': row['tenant_id'],
            'cost_centre_id': row['cost_centre_id'],
            'idempotency_key': row['idempotency_key'],
            'period_key': row['period_key'],
            'period_start': row['period_start'],
            'period_end': row['period_end'],
            'currency_code': row['currency_code'],
            'amount_minor': int(row['amount_minor']),
            'posted_at': row['posted_at'],
            'posted_by': row['posted_by'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise CostCentreStorageError(
                'Cost centre storage unavailable') from None
        if not isinstance(detail, dict):
            raise CostCentreStorageError(
                'Cost centre storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'cost_centre_id': row['cost_centre_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @classmethod
    def _build_budget_status(cls, centre_row, bucket_key, bucket_start,
                             bucket_end, posting_count, spent_minor,
                             evaluated_at):
        cap = int(centre_row['monthly_cap_minor'])
        evaluation = evaluate_cap_utilisation(cap, int(spent_minor))
        return {
            'tenant_id': centre_row['tenant_id'],
            'cost_centre_id': centre_row['cost_centre_id'],
            'label': centre_row['label'],
            'site_label': centre_row['site_label'],
            'currency_code': centre_row['currency_code'],
            'monthly_cap_minor': cap,
            'period': BUDGET_PERIOD,
            'period_key': bucket_key,
            'period_start': bucket_start,
            'period_end': bucket_end,
            'posting_count': int(posting_count),
            'spent_minor': evaluation['spent_minor'],
            'remaining_minor': evaluation['remaining_minor'],
            'over_cap_minor': evaluation['over_cap_minor'],
            'is_over_cap': evaluation['is_over_cap'],
            'is_at_cap': evaluation['is_at_cap'],
            'within_cap': evaluation['within_cap'],
            'result': evaluation['result'],
            'utilisation_basis_points': evaluation['utilisation_basis_points'],
            'utilisation_percent': evaluation['utilisation_percent'],
            'evaluated_at': evaluated_at,
        }

    def create_cost_centre(self, tenant_id, *, label, site_label,
                           currency_code, monthly_cap_minor, actor):
        """Create one immutable own-tenant cost centre with caller-supplied cap."""
        tenant_id = _clean_tenant_id(tenant_id)
        label = _clean_label(label, 'label')
        site_label = _clean_site_label(site_label)
        currency_code = _clean_currency(currency_code)
        monthly_cap_minor = _clean_cap(monthly_cap_minor)
        actor = _clean_actor(actor)
        label_key = label.casefold()
        detail = {
            'label': label,
            'site_label': site_label,
            'currency_code': currency_code,
            'monthly_cap_minor': monthly_cap_minor,
        }
        with self._lock:
            self._require_open()
            now_iso = self._now_iso()
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_centre_by_label_locked(
                        self._db, tenant_id, label_key)
                    if existing is not None:
                        self._db.rollback()
                        raise CostCentreConflictError(
                            'A cost centre with this label already exists')
                    cost_centre_id = self._new_id(COST_CENTRE_ID_PREFIX)
                    if self._fetch_centre_locked(
                            self._db, tenant_id, cost_centre_id) is not None:
                        self._db.rollback()
                        continue
                    self._db.execute(
                        'INSERT INTO ' + COST_CENTRES_TABLE +
                        '(tenant_id,cost_centre_id,label,label_key,site_label,'
                        'currency_code,monthly_cap_minor,created_at,created_by)'
                        ' VALUES(?,?,?,?,?,?,?,?,?)',
                        (tenant_id, cost_centre_id, label, label_key,
                         site_label, currency_code, monthly_cap_minor,
                         now_iso, actor))
                    self._append_event_locked(
                        self._db, tenant_id, cost_centre_id,
                        'cost_centre_created', actor, now_iso, detail)
                    row = self._fetch_centre_locked(
                        self._db, tenant_id, cost_centre_id)
                    self._db.commit()
                    return self._public_cost_centre(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise CostCentreStorageError(
                        'Cost centre storage unavailable') from None
                except CostCentreError:
                    self._rollback_quietly()
                    raise
            raise CostCentreStorageError('Could not allocate cost centre id')

    def get_cost_centre(self, tenant_id, cost_centre_id):
        """Return own-tenant public cost centre or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        cost_centre_id = _clean_cost_centre_id(cost_centre_id)
        with self._lock:
            self._require_open()
            row = self._fetch_centre_locked(
                self._db, tenant_id, cost_centre_id)
            return None if row is None else self._public_cost_centre(row)

    def list_cost_centres(self, tenant_id, *, site_label=None,
                          currency_code=None, limit=DEFAULT_QUERY_LIMIT,
                          offset=0):
        """List own-tenant cost centres ordered by label key then id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_label is not None:
            site_label = _clean_site_label(site_label)
        if currency_code is not None:
            currency_code = _clean_currency(currency_code)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if site_label is None and currency_code is None:
                    rows = self._db.execute(
                        'SELECT * FROM ' + COST_CENTRES_TABLE +
                        ' WHERE tenant_id=? ORDER BY label_key ASC,'
                        ' cost_centre_id ASC', (tenant_id,)).fetchall()
                elif currency_code is None:
                    rows = self._db.execute(
                        'SELECT * FROM ' + COST_CENTRES_TABLE +
                        ' WHERE tenant_id=? AND site_label=?'
                        ' ORDER BY label_key ASC, cost_centre_id ASC',
                        (tenant_id, site_label)).fetchall()
                elif site_label is None:
                    rows = self._db.execute(
                        'SELECT * FROM ' + COST_CENTRES_TABLE +
                        ' WHERE tenant_id=? AND currency_code=?'
                        ' ORDER BY label_key ASC, cost_centre_id ASC',
                        (tenant_id, currency_code)).fetchall()
                else:
                    rows = self._db.execute(
                        'SELECT * FROM ' + COST_CENTRES_TABLE +
                        ' WHERE tenant_id=? AND site_label=?'
                        ' AND currency_code=?'
                        ' ORDER BY label_key ASC, cost_centre_id ASC',
                        (tenant_id, site_label, currency_code)).fetchall()
            except sqlite3.Error:
                raise CostCentreStorageError(
                    'Cost centre storage unavailable') from None
            items = [self._public_cost_centre(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def post_spend(self, tenant_id, cost_centre_id, *, idempotency_key,
                   period_key, amount_minor, actor):
        """Post one idempotent caller-supplied spend amount to a monthly period."""
        tenant_id = _clean_tenant_id(tenant_id)
        cost_centre_id = _clean_cost_centre_id(cost_centre_id)
        idempotency_key = _clean_idempotency_key(idempotency_key)
        period_key, period_start, period_end = _month_bucket(period_key)
        amount_minor = _clean_posting_amount(amount_minor)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now_iso = self._now_iso()
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    centre = self._fetch_centre_locked(
                        self._db, tenant_id, cost_centre_id)
                    if centre is None:
                        self._db.rollback()
                        raise CostCentreNotFoundError(
                            'Cost centre not found')
                    existing = self._fetch_posting_by_key_locked(
                        self._db, tenant_id, cost_centre_id, idempotency_key)
                    if existing is not None:
                        if (existing['period_key'] != period_key
                                or existing['period_start'] != period_start
                                or existing['period_end'] != period_end
                                or int(existing['amount_minor']) != amount_minor
                                or existing['currency_code']
                                != centre['currency_code']):
                            self._db.rollback()
                            raise CostCentreConflictError(
                                'Idempotency key conflicts with existing spend posting')
                        self._db.rollback()
                        return {
                            **self._public_posting(existing),
                            'posted': False,
                            'idempotent_replay': True,
                        }
                    posting_id = self._new_id(POSTING_ID_PREFIX)
                    if self._fetch_posting_locked(
                            self._db, tenant_id, posting_id) is not None:
                        self._db.rollback()
                        continue
                    self._db.execute(
                        'INSERT INTO ' + POSTINGS_TABLE +
                        '(tenant_id,posting_id,cost_centre_id,idempotency_key,'
                        'period_key,period_start,period_end,currency_code,'
                        'amount_minor,posted_at,posted_by)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, posting_id, cost_centre_id,
                         idempotency_key, period_key, period_start,
                         period_end, centre['currency_code'], amount_minor,
                         now_iso, actor))
                    detail = {
                        'posting_id': posting_id,
                        'idempotency_key': idempotency_key,
                        'period_key': period_key,
                        'period_start': period_start,
                        'period_end': period_end,
                        'currency_code': centre['currency_code'],
                        'amount_minor': amount_minor,
                    }
                    self._append_event_locked(
                        self._db, tenant_id, cost_centre_id, 'spend_posted',
                        actor, now_iso, detail)
                    row = self._fetch_posting_locked(
                        self._db, tenant_id, posting_id)
                    self._db.commit()
                    return {
                        **self._public_posting(row),
                        'posted': True,
                        'idempotent_replay': False,
                    }
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise CostCentreStorageError(
                        'Cost centre storage unavailable') from None
                except CostCentreError:
                    self._rollback_quietly()
                    raise
            raise CostCentreStorageError('Could not allocate spend posting id')

    record_spend = post_spend

    def get_posting(self, tenant_id, posting_id):
        """Return one own-tenant public posting or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        posting_id = _clean_posting_id(posting_id)
        with self._lock:
            self._require_open()
            row = self._fetch_posting_locked(
                self._db, tenant_id, posting_id)
            return None if row is None else self._public_posting(row)

    def list_postings(self, tenant_id, cost_centre_id=None, *,
                      period_key=None, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant postings chronologically with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if cost_centre_id is not None:
            cost_centre_id = _clean_cost_centre_id(cost_centre_id)
        if period_key is not None:
            period_key = _month_bucket(period_key)[0]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if cost_centre_id is not None:
            clauses.append('cost_centre_id=?')
            params.append(cost_centre_id)
        if period_key is not None:
            clauses.append('period_key=?')
            params.append(period_key)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + POSTINGS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY posted_at ASC, posting_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise CostCentreStorageError(
                    'Cost centre storage unavailable') from None
            return {'items': [self._public_posting(row) for row in rows],
                    'count': len(rows)}

    def budget_status(self, tenant_id, cost_centre_id, *, period_key=None,
                      at=None):
        """Return own-tenant monthly cap/spend/utilisation/over-cap status."""
        tenant_id = _clean_tenant_id(tenant_id)
        cost_centre_id = _clean_cost_centre_id(cost_centre_id)
        explicit_bucket = (None if period_key is None
                           else _month_bucket(period_key))
        with self._lock:
            self._require_open()
            moment_iso = self._resolve_moment(at)
            if explicit_bucket is None:
                try:
                    moment = _parse_instant(moment_iso)
                    bucket = period_bucket(moment, BUDGET_PERIOD)
                except Exception:
                    raise CostCentreValidationError(
                        'period bucket is invalid') from None
                bucket_key = bucket['key']
                bucket_start = bucket['start']
                bucket_end = bucket['end']
            else:
                bucket_key, bucket_start, bucket_end = explicit_bucket
            centre = self._fetch_centre_locked(
                self._db, tenant_id, cost_centre_id)
            if centre is None:
                raise CostCentreNotFoundError('Cost centre not found')
            try:
                totals = self._db.execute(
                    'SELECT COUNT(*) AS posting_count,'
                    ' COALESCE(SUM(amount_minor), 0) AS spent_minor'
                    ' FROM ' + POSTINGS_TABLE +
                    ' WHERE tenant_id=? AND cost_centre_id=? AND period_key=?',
                    (tenant_id, cost_centre_id, bucket_key)).fetchone()
            except sqlite3.Error:
                raise CostCentreStorageError(
                    'Cost centre storage unavailable') from None
            return self._build_budget_status(
                centre, bucket_key, bucket_start, bucket_end,
                int(totals['posting_count']), int(totals['spent_minor']),
                moment_iso)

    def list_budget_statuses(self, tenant_id, *, period_key=None, at=None,
                             over_cap=None, limit=DEFAULT_QUERY_LIMIT,
                             offset=0):
        """List own-tenant budget statuses ordered by label key/id."""
        tenant_id = _clean_tenant_id(tenant_id)
        explicit_bucket = (None if period_key is None
                           else _month_bucket(period_key))
        if over_cap is not None:
            over_cap = _clean_bool(over_cap, 'over_cap')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment_iso = self._resolve_moment(at)
            if explicit_bucket is None:
                try:
                    moment = _parse_instant(moment_iso)
                    bucket = period_bucket(moment, BUDGET_PERIOD)
                except Exception:
                    raise CostCentreValidationError(
                        'period bucket is invalid') from None
                bucket_key = bucket['key']
                bucket_start = bucket['start']
                bucket_end = bucket['end']
            else:
                bucket_key, bucket_start, bucket_end = explicit_bucket
            try:
                centres = self._db.execute(
                    'SELECT * FROM ' + COST_CENTRES_TABLE +
                    ' WHERE tenant_id=? ORDER BY label_key ASC,'
                    ' cost_centre_id ASC', (tenant_id,)).fetchall()
                sums = self._db.execute(
                    'SELECT cost_centre_id, COUNT(*) AS posting_count,'
                    ' COALESCE(SUM(amount_minor), 0) AS spent_minor'
                    ' FROM ' + POSTINGS_TABLE +
                    ' WHERE tenant_id=? AND period_key=?'
                    ' GROUP BY cost_centre_id',
                    (tenant_id, bucket_key)).fetchall()
            except sqlite3.Error:
                raise CostCentreStorageError(
                    'Cost centre storage unavailable') from None
            totals_by_centre = {
                row['cost_centre_id']: (int(row['posting_count']),
                                        int(row['spent_minor']))
                for row in sums
            }
            items = []
            for centre in centres:
                count, spent = totals_by_centre.get(
                    centre['cost_centre_id'], (0, 0))
                status = self._build_budget_status(
                    centre, bucket_key, bucket_start, bucket_end, count,
                    spent, moment_iso)
                if over_cap is not None and status['is_over_cap'] is not over_cap:
                    continue
                items.append(status)
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_events(self, tenant_id, *, cost_centre_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only cost-centre audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if cost_centre_id is not None:
            cost_centre_id = _clean_cost_centre_id(cost_centre_id)
        if action is not None:
            action = _clean_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if cost_centre_id is not None:
            clauses.append('cost_centre_id=?')
            params.append(cost_centre_id)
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
                    params).fetchall()
            except sqlite3.Error:
                raise CostCentreStorageError(
                    'Cost centre storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events


CostCentreRegistry = PilotCostCentreRegistry
CostCentreStore = PilotCostCentreRegistry

__all__ = [
    'BUDGET_PERIOD',
    'BUDGET_RESULTS',
    'COST_CENTRES_TABLE',
    'COST_CENTRE_FORMAT',
    'COST_CENTRE_ID_PATTERN',
    'COST_CENTRE_ID_PREFIX',
    'COST_CENTRE_LABEL_PATTERN',
    'COST_CENTRE_VERSION',
    'CURRENCY_CODES',
    'CostCentreConflictError',
    'CostCentreError',
    'CostCentreNotFoundError',
    'CostCentreRegistry',
    'CostCentreStorageError',
    'CostCentreStore',
    'CostCentreValidationError',
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'IDEMPOTENCY_KEY_PATTERN',
    'MAX_ACTOR_LENGTH',
    'MAX_IDEMPOTENCY_KEY_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_MONTHLY_CAP_MINOR',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_SPEND_POSTING_MINOR',
    'MAX_TENANT_ID_LENGTH',
    'POSTINGS_TABLE',
    'POSTING_ID_PATTERN',
    'POSTING_ID_PREFIX',
    'PilotCostCentreRegistry',
    'SITE_LABEL_PATTERN',
    'evaluate_cap_utilisation',
]

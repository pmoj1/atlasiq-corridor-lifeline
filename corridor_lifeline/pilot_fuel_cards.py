"""Tenant-scoped pilot fuel-card registry backend (A370, stdlib only).

Audit of existing driver/vehicle/cost-centre/fuel code before this module
(2026-12-21):
- ``pilot_driver_registry.py`` (A363) stores tenant-scoped synthetic driver/
  operator labels, licence labels/classes/expiry dates, active/suspended/
  inactive lifecycle and driver audit events; it has no fuel-card records,
  card-label-only assignment links, monthly litre caps or usage postings.
- ``pilot_vehicle_registry.py`` (A358) stores tenant-scoped tanker/vehicle
  registration labels, capacity litres, compartments, home-site labels,
  active/maintenance/retired lifecycle and vehicle audit events; it has no
  fuel cards, card assignments, cap utilisation or usage postings.
- No cost-centre registry module exists in ``corridor_lifeline`` at audit time
  (A366 cost-centre budget lane is separately claimed, not present here), and
  grep found no existing fuel-card/PAN/card-utilisation capability; existing
  billing/invoice/purchase-order/stocktake/tank modules cover different
  domains (no card-label-only records, no monthly cap usage-postings ledger or
  card block/unblock/cancel lifecycle). No existing capability was duplicated
  or edited.
- This new standalone module stores synthetic operational card labels only:
  **never a real card number, primary account number (PAN), expiry, CVV, PIN,
  bank/account number, customer name, price, currency, secret or free-text
  note.** Card/driver/vehicle label validation additionally rejects
  secret-like text and payment-card-like 12+ digit/separated digit sequences
  with fixed non-echoing errors; API signatures accept only ``card_label`` and
  reject unknown/PAN/card-number keyword arguments, public records carry
  explicit ``card_label_only=True``, ``pan_stored=False`` and
  ``card_number_stored=False`` flags, and no PAN/card-number column or
  free-text secret field exists. No email, network/provider, deployment,
  bank/card-network enquiry, sending or external calls occur.

Public contract:
- ``PilotFuelCardRegistry(path, *, now=None, id_generator=None)`` (alias
  ``PilotFuelCardStore``) uses private SQLite tables ``pilot_fuel_cards``,
  append-only ``pilot_fuel_card_usage_postings`` and append-only
  ``pilot_fuel_card_history`` via ``prepare_private_sqlite`` (0600 file,
  ``:memory:`` supported, context manager/idempotent close; injectable clock
  plus explicit ``at`` overrides). Card ids are generated
  ``fcd_<24 lowercase hex>`` and posting ids ``fcu_<24 lowercase hex>`` by
  default or via injectable ``id_generator(prefix)`` with same-tenant
  collision retry; records are unique per ``(tenant_id, card_id)`` and
  ``(tenant_id, posting_id)`` and the same ids may exist independently under
  another tenant.
- ``create_card(tenant_id, card_label, *, assigned_driver_label,
  assigned_vehicle_label, monthly_cap_litres, actor, at=None)`` requires a
  clean tenant; bounded trimmed valid-UTF8 control-free/secret-free label-only
  ``card_label`` (no PAN/card-number-like digit sequence, normalized NFKC/
  whitespace/casefold key unique per tenant while preserving display label);
  bounded clean assigned driver/vehicle labels (both label-only, not foreign
  keys to driver/vehicle registries); finite positive caller-supplied
  ``monthly_cap_litres``; and bounded secret-free actor. It creates one
  ``active`` card revision 1 with UTC metadata, lifecycle actor/timestamp
  fields, honesty flags (``card_label_only=True``, ``pan_stored=False``,
  ``card_number_stored=False``, ``fuel_movement_performed=False``,
  ``external_calls=0``) and a ``created`` history event atomically.
- ``update_card(tenant_id, card_id, *, actor, card_label=_UNSET,
  assigned_driver_label=_UNSET, assigned_vehicle_label=_UNSET,
  monthly_cap_litres=_UNSET, reason=None, at=None)`` partially updates label/
  driver/vehicle/cap metadata on an own-tenant non-cancelled card (active or
  blocked): at least one actual field must change, label uniqueness excludes
  the card itself, revision increments, updater/timestamp changes and an
  ``updated`` event records before/after snapshots, exact changes, optional
  bounded reason and revision. Cancelled cards are terminal and immutable.
- Lifecycle methods: ``block_card`` transitions own-tenant active -> blocked
  (repeat raises conflict, cancelled raises state error), ``unblock_card``
  transitions blocked -> active (repeat conflict, cancelled state error) and
  ``cancel_card`` transitions active or blocked -> cancelled (repeat conflict;
  cancelled terminal). Each validates actor/optional bounded reason, records
  lifecycle actor/UTC metadata, increments revision and appends a before/after/
  reason/revision history event atomically. There is no delete method; SQLite
  triggers reject card/postings/history deletes, invalid card updates,
  cancelled-row updates, illegal lifecycle transitions and postings/history
  UPDATE/DELETE.
- ``compute_cap_utilisation(monthly_cap_litres, used_litres)`` is a pure
  deterministic helper returning monthly cap, used litres, remaining litres
  (never below 0), over-cap litres (positive only when used > cap),
  utilisation percent (may exceed 100), exact-boundary ``within_cap``
  (``used <= cap``) and ``over_cap``; litress/percent are rounded to 6 decimal
  places with ``-0.0`` normalized to ``0.0``.
- ``add_usage_posting(tenant_id, card_id, *, litres, actor, posted_at=None,
  at=None)`` records caller-supplied synthetic usage posting litres (finite
  positive) only for an own-tenant ``active`` card: blocked/cancelled cards
  reject postings with fixed state errors. ``posted_at`` defaults to the
  injected clock/explicit ``at`` and may be an explicit timezone-aware
  timestamp for synthetic calendar posting dates; ``recorded_at``/actor are
  recorded UTC metadata; posting ids are generated ``fcu_<24 lowercase hex>``;
  the posting's UTC calendar month ``YYYY-MM`` is stored/returned, the posting
  is inserted into append-only ``pilot_fuel_card_usage_postings`` and a
  ``usage_posted`` history event containing the posting snapshot is appended
  atomically. Blocked/cancelled/missing/foreign cards never get postings.
- ``get_usage_posting`` returns one own-tenant posting or None;
  ``list_usage_postings(tenant_id, *, card_id=None, month=None, limit=200,
  offset=0)`` lists own-tenant postings chronological by ``posted_at,
  posting_id`` with optional validated card/month filters and clamped
  pagination. ``card_utilisation(tenant_id, card_id, *, month=None,
  at=None)`` returns None for foreign/missing cards or a deterministic monthly
  report for one own-tenant card: ``month`` defaults to the UTC calendar month
  of the injected clock/explicit ``at`` or accepts explicit ``YYYY-MM``;
  ``month_start``/``month_end`` are UTC ISO half-open bounds; used litres sum
  exact Decimal posting litres in that UTC month; report includes monthly cap,
  used/remaining/over-cap litres, utilisation percent, exact-boundary
  ``within_cap``/``over_cap``, posting count, card label/status/assignments,
  ``checked_at``, honesty flags and ``external_calls=0``. A lower cap after
  postings can report over-cap without altering past postings.
  ``list_utilisation(tenant_id, *, month=None, status=None, limit=200,
  offset=0, at=None)`` returns per-card reports for own-tenant cards ordered
  ``card_label_key, card_id`` with optional status filter/clamped pagination.
- ``get_card`` returns public record with chronological immutable
  ``audit_events`` or None (foreign/missing alike); ``list_cards(tenant_id, *,
  status=None, assigned_driver_label=None, assigned_vehicle_label=None,
  limit=200, offset=0)`` supports validated status/driver/vehicle filters with
  deterministic ``card_label_key, card_id`` ordering and clamped pagination;
  ``list_history``/``list_audit`` return chronological own-tenant events with
  optional card/action filters and ``get_history`` returns one own-tenant event
  or None. All public values are strict JSON safe; fixed secret-free
  validation/not-found/conflict/state/storage error subclasses carry status/
  code and never echo raw inputs, labels, PAN-like text, secrets or paths. No
  logging, network, email/webhook, deployment, cloud, provider or external
  calls exist. Synthetic local SQLite fixtures only. **NOT YET READY FOR
  PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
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

CARDS_TABLE = 'pilot_fuel_cards'
POSTINGS_TABLE = 'pilot_fuel_card_usage_postings'
HISTORY_TABLE = 'pilot_fuel_card_history'
CARD_STATUSES = ('active', 'blocked', 'cancelled')
EVENT_ACTIONS = (
    'created', 'updated', 'blocked', 'unblocked', 'cancelled', 'usage_posted',
)
CARD_ID_PREFIX = 'fcd_'
POSTING_ID_PREFIX = 'fcu_'
CARD_ID_PATTERN = r'^fcd_[0-9a-f]{24}$'
POSTING_ID_PATTERN = r'^fcu_[0-9a-f]{24}$'
_CARD_ID_RE = re.compile(CARD_ID_PATTERN)
_POSTING_ID_RE = re.compile(POSTING_ID_PATTERN)
MAX_TENANT_ID_LENGTH = 200
MAX_CARD_LABEL_CHARS = 120
MAX_ASSIGNMENT_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LITRES = 1_000_000_000_000.0
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_MONTH_RE = re.compile(r'^(?:19|20|21)[0-9]{2}-(?:0[1-9]|1[0-2])$')
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_PAN_LIKE_RE = re.compile(r'(?:[0-9][ -]?){11,}[0-9]')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {CARDS_TABLE} (
    tenant_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    card_label TEXT NOT NULL,
    card_label_key TEXT NOT NULL,
    assigned_driver_label TEXT NOT NULL,
    assigned_driver_key TEXT NOT NULL,
    assigned_vehicle_label TEXT NOT NULL,
    assigned_vehicle_key TEXT NOT NULL,
    monthly_cap_litres REAL NOT NULL CHECK(monthly_cap_litres > 0),
    status TEXT NOT NULL CHECK(status IN ('active','blocked','cancelled')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    blocked_by TEXT,
    blocked_at REAL,
    unblocked_by TEXT,
    unblocked_at REAL,
    cancelled_by TEXT,
    cancelled_at REAL,
    PRIMARY KEY(tenant_id, card_id),
    UNIQUE(tenant_id, card_label_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_cards_tenant
    ON {CARDS_TABLE}(tenant_id, card_label_key, card_id);
CREATE TABLE IF NOT EXISTS {POSTINGS_TABLE} (
    tenant_id TEXT NOT NULL,
    posting_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    litres REAL NOT NULL CHECK(litres > 0),
    posted_at REAL NOT NULL,
    posted_month TEXT NOT NULL CHECK(length(posted_month) = 7),
    recorded_at REAL NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, posting_id),
    FOREIGN KEY(tenant_id, card_id)
        REFERENCES {CARDS_TABLE}(tenant_id, card_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_card_postings_card_month
    ON {POSTINGS_TABLE}(tenant_id, card_id, posted_month, posted_at, posting_id);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','updated','blocked','unblocked','cancelled','usage_posted')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, card_id)
        REFERENCES {CARDS_TABLE}(tenant_id, card_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_card_history_card
    ON {HISTORY_TABLE}(tenant_id, card_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_cards_no_delete
    BEFORE DELETE ON {CARDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_cards_immutable
    BEFORE UPDATE ON {CARDS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.card_id IS NOT OLD.card_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
      OR OLD.status = 'cancelled'
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_cards_transition
    BEFORE UPDATE OF status ON {CARDS_TABLE}
    WHEN NOT ((OLD.status = 'active' AND NEW.status IN ('blocked','cancelled'))
              OR (OLD.status = 'blocked' AND NEW.status IN ('active','cancelled')))
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_card_postings_no_update
    BEFORE UPDATE ON {POSTINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card usage postings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_card_postings_no_delete
    BEFORE DELETE ON {POSTINGS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card usage postings are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_card_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_card_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fuel card history is append-only'); END;
"""

_UNSET = object()


class FuelCardError(ValueError):
    """Fixed, secret-free fuel-card error base."""

    status = 400
    code = 'fuel_card_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FuelCardValidationError(FuelCardError):
    status = 422
    code = 'fuel_card_validation_error'


class FuelCardNotFoundError(FuelCardError):
    status = 404
    code = 'fuel_card_not_found'


class FuelCardConflictError(FuelCardError):
    status = 409
    code = 'fuel_card_conflict'


class FuelCardStateError(FuelCardError):
    status = 409
    code = 'fuel_card_state_error'


class FuelCardStorageError(FuelCardError):
    status = 503
    code = 'fuel_card_storage_unavailable'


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
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise FuelCardValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_card_id(card_id):
    if (
        not isinstance(card_id, str)
        or not card_id
        or len(card_id) > 64
        or card_id != card_id.strip()
        or not _valid_utf8(card_id)
        or _has_control(card_id)
        or _CARD_ID_RE.fullmatch(card_id) is None
    ):
        raise FuelCardValidationError('Fuel card id is invalid')
    return card_id


def _clean_posting_id(posting_id):
    if (
        not isinstance(posting_id, str)
        or not posting_id
        or len(posting_id) > 64
        or posting_id != posting_id.strip()
        or not _valid_utf8(posting_id)
        or _has_control(posting_id)
        or _POSTING_ID_RE.fullmatch(posting_id) is None
    ):
        raise FuelCardValidationError('Usage posting id is invalid')
    return posting_id


def _clean_label(value, field, max_chars):
    if not isinstance(value, str) or not value.strip() or not _valid_utf8(value):
        raise FuelCardValidationError(f'{field} is required')
    if _has_control(value):
        raise FuelCardValidationError(f'{field} is invalid')
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > max_chars
        or _SECRET_TEXT.search(cleaned)
        or _PAN_LIKE_RE.search(cleaned)
    ):
        raise FuelCardValidationError(f'{field} is invalid')
    key = ' '.join(unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise FuelCardValidationError(f'{field} is required')
    return cleaned, key


def _clean_actor(actor):
    if not isinstance(actor, str) or not actor.strip() or not _valid_utf8(actor):
        raise FuelCardValidationError('Actor is required')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise FuelCardValidationError('Actor is invalid')
    return cleaned


def _clean_optional_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise FuelCardValidationError('Reason is invalid')
    if _has_control(reason):
        raise FuelCardValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise FuelCardValidationError('Reason is invalid')
    return cleaned


def _clean_litres(value, label, *, positive):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FuelCardValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise FuelCardValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number') from None
    if not math.isfinite(number):
        raise FuelCardValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    if (positive and number <= 0) or number < 0 or number > MAX_LITRES:
        raise FuelCardValidationError(f'{label} is out of range')
    return number


def _clean_cap(value):
    return _clean_litres(value, 'monthly_cap_litres', positive=True)


def _clean_posting_litres(value):
    return _clean_litres(value, 'litres', positive=True)


def _clean_used_litres(value):
    return _clean_litres(value, 'used_litres', positive=False)


def _rounded_six(value):
    result = round(float(value), 6)
    if result == 0:
        return 0.0
    return result


def _utilisation_from_decimals(cap_d, used_d):
    remaining_d = cap_d - used_d
    if remaining_d < 0:
        remaining_d = Decimal(0)
    over_d = used_d - cap_d
    if over_d < 0:
        over_d = Decimal(0)
    utilisation_d = (used_d / cap_d) * Decimal('100')
    try:
        used_value = float(used_d)
        remaining_value = float(remaining_d)
        over_value = float(over_d)
        utilisation_value = float(utilisation_d)
    except (OverflowError, InvalidOperation, ValueError):
        raise FuelCardValidationError(
            'Fuel card utilisation is out of range') from None
    values = (used_value, remaining_value, over_value, utilisation_value)
    if not all(math.isfinite(item) for item in values):
        raise FuelCardValidationError('Fuel card utilisation is out of range')
    return {
        'used_litres': _rounded_six(used_value),
        'remaining_litres': _rounded_six(remaining_value),
        'over_cap_litres': _rounded_six(over_value),
        'utilisation_percent': _rounded_six(utilisation_value),
        'within_cap': used_d <= cap_d,
        'over_cap': used_d > cap_d,
    }


def compute_cap_utilisation(monthly_cap_litres, used_litres):
    """Deterministically compute monthly cap utilisation from used litres."""
    cap = _clean_cap(monthly_cap_litres)
    used = _clean_used_litres(used_litres)
    values = _utilisation_from_decimals(Decimal(str(cap)), Decimal(str(used)))
    return {
        'monthly_cap_litres': cap,
        'used_litres': values['used_litres'],
        'remaining_litres': values['remaining_litres'],
        'over_cap_litres': values['over_cap_litres'],
        'utilisation_percent': values['utilisation_percent'],
        'within_cap': values['within_cap'],
        'over_cap': values['over_cap'],
    }


def _clean_month(month):
    if not isinstance(month, str) or _MONTH_RE.fullmatch(month) is None:
        raise FuelCardValidationError('month must be YYYY-MM')
    return month


def _month_key(instant):
    return f'{instant.year:04d}-{instant.month:02d}'


def _month_bounds(month):
    year, month_number = int(month[:4]), int(month[5:7])
    start = datetime(year, month_number, 1, tzinfo=timezone.utc)
    if month_number == 12:
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(year, month_number + 1, 1, tzinfo=timezone.utc)
    return start, end


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise FuelCardValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise FuelCardValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise FuelCardValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise FuelCardValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FuelCardValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise FuelCardValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise FuelCardValidationError(message)
        try:
            if _DATE_RE.fullmatch(cleaned):
                parsed_date = date.fromisoformat(cleaned)
                return datetime(
                    parsed_date.year, parsed_date.month, parsed_date.day,
                    tzinfo=timezone.utc)
            if 'T' not in cleaned:
                raise ValueError
            parsed = datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise FuelCardValidationError(message) from None
    raise FuelCardValidationError(message)


def _iso_epoch(value):
    if value is None:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()


def _clamp_limit(limit):
    try:
        return max(1, min(int(limit), MAX_LIST_LIMIT))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_LIST_LIMIT


def _clamp_offset(offset):
    try:
        return max(0, min(int(offset), MAX_OFFSET))
    except (TypeError, ValueError, OverflowError):
        return 0


class PilotFuelCardRegistry:
    """Tenant-scoped label-only fuel cards, usage postings and cap reports."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise FuelCardValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FuelCardValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if getattr(self, '_db', None) is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            raise FuelCardStorageError(
                'Fuel card storage unavailable') from None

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
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def _require_open_locked(self):
        if self._closed:
            raise FuelCardStorageError('Fuel card storage unavailable')

    def _timestamp(self, at=None):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise FuelCardValidationError(
                    'Fuel card registry clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(value, 'Fuel card registry date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self, prefix, regex, error_message):
        if self._id_generator is None:
            return prefix + secrets.token_hex(12)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise FuelCardValidationError(error_message) from None
        if not isinstance(value, str) or regex.fullmatch(value) is None:
            raise FuelCardValidationError(error_message)
        return value

    def _new_card_id(self):
        return self._new_id(
            CARD_ID_PREFIX, _CARD_ID_RE, 'Fuel card id generator is invalid')

    def _new_posting_id(self):
        return self._new_id(
            POSTING_ID_PREFIX, _POSTING_ID_RE,
            'Usage posting id generator is invalid')

    @staticmethod
    def _snapshot_from_row(row):
        return {
            'card_id': row['card_id'],
            'tenant_id': row['tenant_id'],
            'card_label': row['card_label'],
            'assigned_driver_label': row['assigned_driver_label'],
            'assigned_vehicle_label': row['assigned_vehicle_label'],
            'monthly_cap_litres': float(row['monthly_cap_litres']),
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_blocked': row['status'] == 'blocked',
            'is_cancelled': row['status'] == 'cancelled',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': _iso_epoch(row['created_at']),
            'updated_by': row['updated_by'],
            'updated_at': _iso_epoch(row['updated_at']),
            'blocked_by': row['blocked_by'],
            'blocked_at': _iso_epoch(row['blocked_at']),
            'unblocked_by': row['unblocked_by'],
            'unblocked_at': _iso_epoch(row['unblocked_at']),
            'cancelled_by': row['cancelled_by'],
            'cancelled_at': _iso_epoch(row['cancelled_at']),
            'card_label_only': True,
            'pan_stored': False,
            'card_number_stored': False,
            'fuel_movement_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _posting_public(row):
        return {
            'posting_id': row['posting_id'],
            'tenant_id': row['tenant_id'],
            'card_id': row['card_id'],
            'litres': float(row['litres']),
            'posted_at': _iso_epoch(row['posted_at']),
            'posted_month': row['posted_month'],
            'recorded_at': _iso_epoch(row['recorded_at']),
            'recorded_by': row['recorded_by'],
            'fuel_movement_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'card_id': row['card_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': _iso_epoch(row['at']),
            'detail': json.loads(row['detail']),
        }

    def _fetch_card_locked(self, tenant_id, card_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {CARDS_TABLE}'
                ' WHERE tenant_id=? AND card_id=?',
                (tenant_id, card_id)).fetchone()
        except sqlite3.Error:
            raise FuelCardStorageError('Fuel card storage unavailable') from None

    def _fetch_posting_locked(self, tenant_id, posting_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {POSTINGS_TABLE}'
                ' WHERE tenant_id=? AND posting_id=?',
                (tenant_id, posting_id)).fetchone()
        except sqlite3.Error:
            raise FuelCardStorageError('Fuel card storage unavailable') from None

    def _fetch_events_locked(self, tenant_id, card_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {HISTORY_TABLE}'
                ' WHERE tenant_id=? AND card_id=? ORDER BY event_id ASC',
                (tenant_id, card_id)).fetchall()
        except sqlite3.Error:
            raise FuelCardStorageError('Fuel card storage unavailable') from None

    def _fresh_snapshot_locked(self, tenant_id, card_id):
        row = self._fetch_card_locked(tenant_id, card_id)
        if row is None:
            raise FuelCardStorageError('Fuel card storage unavailable')
        return self._snapshot_from_row(row)

    def _load_card_locked(self, tenant_id, card_id):
        row = self._fetch_card_locked(tenant_id, card_id)
        if row is None:
            return None
        events = self._fetch_events_locked(tenant_id, card_id)
        record = self._snapshot_from_row(row)
        record['audit_events'] = [self._event_public(e) for e in events]
        return record

    def _record_from_row_locked(self, tenant_id, row):
        events = self._fetch_events_locked(tenant_id, row['card_id'])
        record = self._snapshot_from_row(row)
        record['audit_events'] = [self._event_public(e) for e in events]
        return record

    def _append_history_locked(self, tenant_id, card_id, action, actor, at,
                               detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {HISTORY_TABLE}'
                '(tenant_id,card_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, card_id, action, actor, at, payload))
        except sqlite3.Error:
            raise FuelCardStorageError('Fuel card storage unavailable') from None

    def create_card(self, tenant_id, card_label, *, assigned_driver_label,
                    assigned_vehicle_label, monthly_cap_litres, actor, at=None):
        """Create one own-tenant label-only active fuel card (never a PAN)."""
        tenant_id = _clean_tenant_id(tenant_id)
        card_label, card_key = _clean_label(
            card_label, 'card_label', MAX_CARD_LABEL_CHARS)
        driver_label, driver_key = _clean_label(
            assigned_driver_label, 'assigned_driver_label',
            MAX_ASSIGNMENT_LABEL_CHARS)
        vehicle_label, vehicle_key = _clean_label(
            assigned_vehicle_label, 'assigned_vehicle_label',
            MAX_ASSIGNMENT_LABEL_CHARS)
        cap = _clean_cap(monthly_cap_litres)
        actor = _clean_actor(actor)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                card_id = self._new_card_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {CARDS_TABLE}'
                        ' WHERE tenant_id=? AND card_id=?',
                        (tenant_id, card_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {CARDS_TABLE}'
                        ' WHERE tenant_id=? AND card_label_key=?',
                        (tenant_id, card_key)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise FuelCardConflictError(
                            'Fuel card label already exists for this tenant')
                    self._db.execute(
                        f'INSERT INTO {CARDS_TABLE}'
                        '(tenant_id,card_id,card_label,card_label_key,'
                        ' assigned_driver_label,assigned_driver_key,'
                        ' assigned_vehicle_label,assigned_vehicle_key,'
                        ' monthly_cap_litres,status,revision,created_by,'
                        ' created_at,updated_by,updated_at,blocked_by,'
                        ' blocked_at,unblocked_by,unblocked_at,cancelled_by,'
                        ' cancelled_at)'
                        " VALUES(?,?,?,?,?,?,?,?,?,'active',1,?,?,?,?,"
                        'NULL,NULL,NULL,NULL,NULL,NULL)',
                        (tenant_id, card_id, card_label, card_key,
                         driver_label, driver_key, vehicle_label,
                         vehicle_key, cap, actor, current, actor, current))
                    snapshot = self._fresh_snapshot_locked(tenant_id, card_id)
                    self._append_history_locked(
                        tenant_id, card_id, 'created', actor, current,
                        {'after': snapshot})
                    self._db.commit()
                except FuelCardError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError as exc:
                    self._rollback_quietly()
                    if 'card_label_key' in str(exc) or 'UNIQUE' in str(exc):
                        raise FuelCardConflictError(
                            'Fuel card label already exists for this tenant') from None
                    raise FuelCardStorageError(
                        'Fuel card storage unavailable') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FuelCardStorageError(
                        'Fuel card storage unavailable') from None
                return self._load_card_locked(tenant_id, card_id)
        raise FuelCardStorageError('Could not allocate fuel card id')

    def update_card(self, tenant_id, card_id, *, actor, card_label=_UNSET,
                    assigned_driver_label=_UNSET,
                    assigned_vehicle_label=_UNSET,
                    monthly_cap_litres=_UNSET, reason=None, at=None):
        """Partially update a non-cancelled own-tenant card's metadata."""
        tenant_id = _clean_tenant_id(tenant_id)
        card_id = _clean_card_id(card_id)
        actor = _clean_actor(actor)
        reason = _clean_optional_reason(reason)
        provided = {
            'card_label': card_label,
            'assigned_driver_label': assigned_driver_label,
            'assigned_vehicle_label': assigned_vehicle_label,
            'monthly_cap_litres': monthly_cap_litres,
        }
        if all(value is _UNSET for value in provided.values()):
            raise FuelCardValidationError(
                'Fuel card update must change at least one field')
        new_card_label = new_card_key = None
        if card_label is not _UNSET:
            new_card_label, new_card_key = _clean_label(
                card_label, 'card_label', MAX_CARD_LABEL_CHARS)
        new_driver_label = new_driver_key = None
        if assigned_driver_label is not _UNSET:
            new_driver_label, new_driver_key = _clean_label(
                assigned_driver_label, 'assigned_driver_label',
                MAX_ASSIGNMENT_LABEL_CHARS)
        new_vehicle_label = new_vehicle_key = None
        if assigned_vehicle_label is not _UNSET:
            new_vehicle_label, new_vehicle_key = _clean_label(
                assigned_vehicle_label, 'assigned_vehicle_label',
                MAX_ASSIGNMENT_LABEL_CHARS)
        new_cap = (None if monthly_cap_litres is _UNSET
                   else _clean_cap(monthly_cap_litres))
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_card_locked(tenant_id, card_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelCardNotFoundError('Fuel card not found')
                if row['status'] == 'cancelled':
                    self._rollback_quietly()
                    raise FuelCardStateError(
                        'Cancelled fuel card cannot be updated')
                before = self._snapshot_from_row(row)
                final_card_label = (
                    before['card_label'] if card_label is _UNSET
                    else new_card_label)
                final_card_key = (
                    row['card_label_key'] if card_label is _UNSET
                    else new_card_key)
                final_driver_label = (
                    before['assigned_driver_label']
                    if assigned_driver_label is _UNSET else new_driver_label)
                final_driver_key = (
                    row['assigned_driver_key']
                    if assigned_driver_label is _UNSET else new_driver_key)
                final_vehicle_label = (
                    before['assigned_vehicle_label']
                    if assigned_vehicle_label is _UNSET else new_vehicle_label)
                final_vehicle_key = (
                    row['assigned_vehicle_key']
                    if assigned_vehicle_label is _UNSET else new_vehicle_key)
                final_cap = (
                    before['monthly_cap_litres']
                    if monthly_cap_litres is _UNSET else new_cap)
                changes = {}
                for field, old_value, new_value in (
                    ('card_label', before['card_label'], final_card_label),
                    ('assigned_driver_label', before['assigned_driver_label'],
                     final_driver_label),
                    ('assigned_vehicle_label',
                     before['assigned_vehicle_label'], final_vehicle_label),
                    ('monthly_cap_litres', before['monthly_cap_litres'],
                     final_cap),
                ):
                    if old_value != new_value:
                        changes[field] = {'from': old_value, 'to': new_value}
                if not changes:
                    self._rollback_quietly()
                    raise FuelCardValidationError(
                        'Fuel card update must change at least one field')
                if final_card_key != row['card_label_key']:
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {CARDS_TABLE}'
                        ' WHERE tenant_id=? AND card_label_key=?'
                        ' AND card_id<>?',
                        (tenant_id, final_card_key, card_id)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise FuelCardConflictError(
                            'Fuel card label already exists for this tenant')
                revision = before['revision'] + 1
                self._db.execute(
                    f'UPDATE {CARDS_TABLE} SET card_label=?, card_label_key=?,'
                    ' assigned_driver_label=?, assigned_driver_key=?,'
                    ' assigned_vehicle_label=?, assigned_vehicle_key=?,'
                    ' monthly_cap_litres=?, revision=?, updated_by=?,'
                    ' updated_at=? WHERE tenant_id=? AND card_id=?',
                    (final_card_label, final_card_key, final_driver_label,
                     final_driver_key, final_vehicle_label,
                     final_vehicle_key, final_cap, revision, actor, current,
                     tenant_id, card_id))
                after = self._fresh_snapshot_locked(tenant_id, card_id)
                self._append_history_locked(
                    tenant_id, card_id, 'updated', actor, current, {
                        'before': before,
                        'after': after,
                        'changes': changes,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except FuelCardError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError as exc:
                self._rollback_quietly()
                if 'card_label_key' in str(exc) or 'UNIQUE' in str(exc):
                    raise FuelCardConflictError(
                        'Fuel card label already exists for this tenant') from None
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
            return self._load_card_locked(tenant_id, card_id)

    def _transition_card(self, tenant_id, card_id, *, actor, reason, at,
                         action):
        tenant_id = _clean_tenant_id(tenant_id)
        card_id = _clean_card_id(card_id)
        actor = _clean_actor(actor)
        reason = _clean_optional_reason(reason)
        current = self._timestamp(at).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_card_locked(tenant_id, card_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelCardNotFoundError('Fuel card not found')
                status = row['status']
                revision = int(row['revision']) + 1
                if action == 'blocked':
                    if status == 'blocked':
                        self._rollback_quietly()
                        raise FuelCardConflictError(
                            'Fuel card is already blocked')
                    if status == 'cancelled':
                        self._rollback_quietly()
                        raise FuelCardStateError(
                            'Cancelled fuel card cannot be blocked')
                    new_status = 'blocked'
                    self._db.execute(
                        f'UPDATE {CARDS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, blocked_by=?,'
                        ' blocked_at=? WHERE tenant_id=? AND card_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, card_id))
                elif action == 'unblocked':
                    if status == 'active':
                        self._rollback_quietly()
                        raise FuelCardConflictError(
                            'Fuel card is already active')
                    if status == 'cancelled':
                        self._rollback_quietly()
                        raise FuelCardStateError(
                            'Cancelled fuel card cannot be unblocked')
                    new_status = 'active'
                    self._db.execute(
                        f'UPDATE {CARDS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, unblocked_by=?,'
                        ' unblocked_at=? WHERE tenant_id=? AND card_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, card_id))
                else:  # cancelled
                    if status == 'cancelled':
                        self._rollback_quietly()
                        raise FuelCardConflictError(
                            'Fuel card is already cancelled')
                    new_status = 'cancelled'
                    self._db.execute(
                        f'UPDATE {CARDS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, cancelled_by=?,'
                        ' cancelled_at=? WHERE tenant_id=? AND card_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, card_id))
                before = self._snapshot_from_row(row)
                after = self._fresh_snapshot_locked(tenant_id, card_id)
                self._append_history_locked(
                    tenant_id, card_id, action, actor, current, {
                        'before': before,
                        'after': after,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except FuelCardError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
            return self._load_card_locked(tenant_id, card_id)

    def block_card(self, tenant_id, card_id, *, actor, reason=None, at=None):
        """Transition one active own-tenant card to blocked."""
        return self._transition_card(
            tenant_id, card_id, actor=actor, reason=reason, at=at,
            action='blocked')

    def unblock_card(self, tenant_id, card_id, *, actor, reason=None, at=None):
        """Transition one blocked own-tenant card back to active."""
        return self._transition_card(
            tenant_id, card_id, actor=actor, reason=reason, at=at,
            action='unblocked')

    def cancel_card(self, tenant_id, card_id, *, actor, reason=None, at=None):
        """Transition one active/blocked own-tenant card to cancelled."""
        return self._transition_card(
            tenant_id, card_id, actor=actor, reason=reason, at=at,
            action='cancelled')

    def add_usage_posting(self, tenant_id, card_id, *, litres, actor,
                          posted_at=None, at=None):
        """Append one caller-supplied usage posting for an active card."""
        tenant_id = _clean_tenant_id(tenant_id)
        card_id = _clean_card_id(card_id)
        litres = _clean_posting_litres(litres)
        actor = _clean_actor(actor)
        recorded_dt = self._timestamp(at)
        posted_dt = (recorded_dt if posted_at is None
                     else _coerce_datetime(
                         posted_at, 'Fuel card registry date/clock is invalid'))
        posted_month = _month_key(posted_dt)
        recorded_ts = recorded_dt.timestamp()
        posted_ts = posted_dt.timestamp()
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                posting_id = self._new_posting_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    card = self._fetch_card_locked(tenant_id, card_id)
                    if card is None:
                        self._rollback_quietly()
                        raise FuelCardNotFoundError('Fuel card not found')
                    if card['status'] == 'blocked':
                        self._rollback_quietly()
                        raise FuelCardStateError(
                            'Blocked fuel card cannot accept usage postings')
                    if card['status'] == 'cancelled':
                        self._rollback_quietly()
                        raise FuelCardStateError(
                            'Cancelled fuel card cannot accept usage postings')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {POSTINGS_TABLE}'
                        ' WHERE tenant_id=? AND posting_id=?',
                        (tenant_id, posting_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    self._db.execute(
                        f'INSERT INTO {POSTINGS_TABLE}'
                        '(tenant_id,posting_id,card_id,litres,posted_at,'
                        ' posted_month,recorded_at,recorded_by)'
                        ' VALUES(?,?,?,?,?,?,?,?)',
                        (tenant_id, posting_id, card_id, litres, posted_ts,
                         posted_month, recorded_ts, actor))
                    posting_row = self._fetch_posting_locked(
                        tenant_id, posting_id)
                    if posting_row is None:
                        raise FuelCardStorageError(
                            'Fuel card storage unavailable')
                    posting = self._posting_public(posting_row)
                    self._append_history_locked(
                        tenant_id, card_id, 'usage_posted', actor,
                        recorded_ts, {'posting': posting})
                    self._db.commit()
                except FuelCardError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    raise FuelCardStorageError(
                        'Fuel card storage unavailable') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FuelCardStorageError(
                        'Fuel card storage unavailable') from None
                return posting
        raise FuelCardStorageError('Could not allocate usage posting id')

    def get_card(self, tenant_id, card_id):
        """Return one own-tenant public card record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        card_id = _clean_card_id(card_id)
        with self._lock:
            self._require_open_locked()
            return self._load_card_locked(tenant_id, card_id)

    def list_cards(self, tenant_id, *, status=None, assigned_driver_label=None,
                   assigned_vehicle_label=None, limit=DEFAULT_LIST_LIMIT,
                   offset=0):
        """List own-tenant cards deterministically with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in CARD_STATUSES:
            raise FuelCardValidationError(
                'status must be one of: ' + ', '.join(CARD_STATUSES))
        driver_key = None
        if assigned_driver_label is not None:
            _cleaned, driver_key = _clean_label(
                assigned_driver_label, 'assigned_driver_label',
                MAX_ASSIGNMENT_LABEL_CHARS)
        vehicle_key = None
        if assigned_vehicle_label is not None:
            _cleaned, vehicle_key = _clean_label(
                assigned_vehicle_label, 'assigned_vehicle_label',
                MAX_ASSIGNMENT_LABEL_CHARS)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if driver_key is not None:
            clauses.append('assigned_driver_key=?')
            params.append(driver_key)
        if vehicle_key is not None:
            clauses.append('assigned_vehicle_key=?')
            params.append(vehicle_key)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {CARDS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY card_label_key ASC, card_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                return [
                    self._record_from_row_locked(tenant_id, row) for row in rows
                ]
            except FuelCardError:
                raise
            except sqlite3.Error:
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None

    def get_usage_posting(self, tenant_id, posting_id):
        """Return one own-tenant usage posting or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        posting_id = _clean_posting_id(posting_id)
        with self._lock:
            self._require_open_locked()
            row = self._fetch_posting_locked(tenant_id, posting_id)
        return self._posting_public(row) if row is not None else None

    def list_usage_postings(self, tenant_id, *, card_id=None, month=None,
                            limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant usage postings chronological with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if card_id is not None:
            card_id = _clean_card_id(card_id)
        if month is not None:
            month = _clean_month(month)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if card_id is not None:
            clauses.append('card_id=?')
            params.append(card_id)
        if month is not None:
            clauses.append('posted_month=?')
            params.append(month)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {POSTINGS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY posted_at ASC, posting_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
        return [self._posting_public(row) for row in rows]

    def _utilisation_report_locked(self, card_row, month, checked_dt):
        try:
            posting_rows = self._db.execute(
                f'SELECT litres FROM {POSTINGS_TABLE}'
                ' WHERE tenant_id=? AND card_id=? AND posted_month=?',
                (card_row['tenant_id'], card_row['card_id'],
                 month)).fetchall()
        except sqlite3.Error:
            raise FuelCardStorageError('Fuel card storage unavailable') from None
        used_d = Decimal(0)
        for posting_row in posting_rows:
            used_d += Decimal(str(float(posting_row['litres'])))
        cap = float(card_row['monthly_cap_litres'])
        cap_d = Decimal(str(cap))
        values = _utilisation_from_decimals(cap_d, used_d)
        month_start, month_end = _month_bounds(month)
        return {
            'tenant_id': card_row['tenant_id'],
            'card_id': card_row['card_id'],
            'card_label': card_row['card_label'],
            'assigned_driver_label': card_row['assigned_driver_label'],
            'assigned_vehicle_label': card_row['assigned_vehicle_label'],
            'status': card_row['status'],
            'month': month,
            'month_start': month_start.isoformat(),
            'month_end': month_end.isoformat(),
            'monthly_cap_litres': cap,
            'used_litres': values['used_litres'],
            'remaining_litres': values['remaining_litres'],
            'over_cap_litres': values['over_cap_litres'],
            'utilisation_percent': values['utilisation_percent'],
            'within_cap': values['within_cap'],
            'over_cap': values['over_cap'],
            'posting_count': len(posting_rows),
            'checked_at': checked_dt.isoformat(),
            'card_label_only': True,
            'pan_stored': False,
            'card_number_stored': False,
            'fuel_movement_performed': False,
            'external_calls': 0,
        }

    def card_utilisation(self, tenant_id, card_id, *, month=None, at=None):
        """Return deterministic monthly cap utilisation for one own card."""
        tenant_id = _clean_tenant_id(tenant_id)
        card_id = _clean_card_id(card_id)
        checked_dt = self._timestamp(at)
        selected_month = (
            _month_key(checked_dt) if month is None else _clean_month(month))
        with self._lock:
            self._require_open_locked()
            row = self._fetch_card_locked(tenant_id, card_id)
            if row is None:
                return None
            return self._utilisation_report_locked(
                row, selected_month, checked_dt)

    def list_utilisation(self, tenant_id, *, month=None, status=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return per-card utilisation reports for own-tenant cards."""
        tenant_id = _clean_tenant_id(tenant_id)
        checked_dt = self._timestamp(at)
        selected_month = (
            _month_key(checked_dt) if month is None else _clean_month(month))
        if status is not None and status not in CARD_STATUSES:
            raise FuelCardValidationError(
                'status must be one of: ' + ', '.join(CARD_STATUSES))
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {CARDS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY card_label_key ASC, card_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                return [
                    self._utilisation_report_locked(
                        row, selected_month, checked_dt)
                    for row in rows
                ]
            except FuelCardError:
                raise
            except sqlite3.Error:
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None

    def list_history(self, tenant_id, *, card_id=None, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if card_id is not None:
            card_id = _clean_card_id(card_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise FuelCardValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if card_id is not None:
            clauses.append('card_id=?')
            params.append(card_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {HISTORY_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
        return [self._event_public(row) for row in rows]

    def list_audit(self, tenant_id, *, card_id=None, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history."""
        return self.list_history(
            tenant_id, card_id=card_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, event_id):
        """Return one own-tenant history event or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(event_id) is not int or event_id <= 0:
            raise FuelCardValidationError('History event id is invalid')
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {HISTORY_TABLE}'
                    ' WHERE tenant_id=? AND event_id=?',
                    (tenant_id, event_id)).fetchone()
            except sqlite3.Error:
                raise FuelCardStorageError(
                    'Fuel card storage unavailable') from None
        return self._event_public(row) if row is not None else None


PilotFuelCardStore = PilotFuelCardRegistry

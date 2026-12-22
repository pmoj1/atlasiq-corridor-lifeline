"""Tenant-scoped pilot equipment hire registry backend (A394, stdlib only).

Audit of related pilot registries before adding this module (2026-12-22):
- ``pilot_vehicle_registry.py`` (A358) stores tanker/vehicle registration,
  capacity, compartments, home-site labels and active/maintenance/retired
  lifecycle; it has no equipment hire records, supplier labels, hire windows,
  booked/on_hire/returned/overdue/closed lifecycle or caller-supplied rate in
  integer minor units.
- ``pilot_fuel_cards.py`` (A370) stores card labels, assignments, monthly
  litre caps and usage postings; it has no equipment hire records, supplier
  labels, hire window/rate metadata or hire lifecycle.
- ``pilot_contracts.py`` (A354) stores contract names, term dates, renewal
  notice days and draft/active/terminated lifecycle; ``pilot_invoices.py``
  (A357) snapshots invoice drafts from ledger totals and due/overdue dates;
  ``pilot_billing_ledger.py`` (A355) stores usage charge entries in integer
  minor units and currency allowlist. None stores tenant equipment hire
  records (equipment/supplier labels, hire window, rate integer minor units,
  booked->on_hire->returned/overdue/closed lifecycle).
- ``pilot_supplier_registry.py`` (A351) stores fuel supplier metadata and
  service areas; ``pilot_permits.py`` (A373) / ``pilot_inspections.py`` (A367)
  store permit/inspection metadata. ``pilot_fatigue_records.py`` (A385) /
  ``pilot_fatigue_plans.py`` (A396) store duty-rest and fatigue plan metadata;
  none is an equipment hire registry. Repo-wide grep found no equipment hire
  capability and the paths ``corridor_lifeline/pilot_equipment_hire.py`` and
  ``tests/test_pilot_equipment_hire.py`` were free on origin. A394 adds ONE
  new standalone stdlib module + NEW synthetic tests only; no existing file
  is edited or duplicated.

Honesty boundary (caller-supplied labels/rate only):
- Every equipment/supplier label is a bounded opaque synthetic label, never
  a real person, supplier contact, customer, email, phone, address, licence,
  secret or free-text note.
- ``rate_minor`` is a caller-supplied non-negative integer in minor currency
  units only. This module never fetches, scrapes, infers, invents, multiplies,
  discounts, taxes, converts or totals prices/rates, and ``currency_code`` is
  an optional caller-supplied allowlisted code only. Public records carry
  ``record_source='caller_supplied_synthetic'``,
  ``rate_source='caller_supplied_integer_minor_units'``,
  ``price_fetched=False``, ``rate_calculated=False``,
  ``currency_conversion_performed=False`` and ``external_calls=0``.

Public contract (stdlib only; synthetic/local use):
- Constants: ``HIRES_TABLE='pilot_equipment_hire_records'``,
  ``EVENTS_TABLE='pilot_equipment_hire_events'``,
  ``HIRE_ID_PREFIX='eqh_'``,
  ``HIRE_ID_PATTERN=r'^eqh_[0-9a-f]{24}$'``,
  ``HIRE_STATUSES=('booked','on_hire','returned','overdue','closed')``,
  ``LEGAL_TRANSITIONS={'booked':('on_hire',),
  'on_hire':('returned','overdue'),'returned':('closed',),
  'overdue':('returned','closed'),'closed':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``HIRE_SOURCE='caller_supplied_synthetic'``,
  ``RATE_SOURCE='caller_supplied_integer_minor_units'``,
  ``CURRENCY_CODES=('AUD','USD','NZD','GBP','EUR')``,
  ``MAX_RATE_MINOR=1000000000000``, ``DEFAULT_MAX_HIRES_PER_TENANT=5000`` /
  ``HARD_MAX_HIRES_PER_TENANT=20000``, label/length/list bounds.
- ``PilotEquipmentHireRegistry(path, *, now=None, id_generator=None,
  max_hires_per_tenant=5000)`` (aliases ``EquipmentHireRegistry``,
  ``PilotEquipmentHireStore``, ``EquipmentHireStore``) persists tables
  ``pilot_equipment_hire_records`` and append-only
  ``pilot_equipment_hire_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future coordinated wiring so existing backup/restore snapshots cover
  both tables without adding a database file. Hire ids are generated
  ``eqh_<24 lowercase hex>`` by default or via optional deterministic
  ``id_generator(prefix)`` with bounded collision retry; optional explicit
  ``hire_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, hire_id)`` and same ids/labels/rates may exist independently
  in another tenant. Schema has no customer, contact, email, phone, address,
  licence, price/total/discount/tax/FX, secret or free-text-note columns.
- ``create_hire(tenant_id, *, equipment_label, supplier_label, hire_start,
  hire_end, rate_minor, currency_code=None, actor=None, at=None,
  hire_id=None, **extra)`` validates clean bounded tenant, non-empty bounded
  UTF-8/control-free/secret/PII-free trimmed labels with NFKC/whitespace/
  casefold filter keys, aware UTC hire window (``hire_end > hire_start``),
  strict non-boolean integer ``rate_minor`` 0..``MAX_RATE_MINOR``, optional
  allowlisted ``currency_code`` (case-normalized uppercase), bounded secret/
  PII-free actor (default ``system``), injected clock or explicit aware ``at``
  normalized UTC microseconds, and bounded per-tenant hire count. Extra
  fields (customer/contact/email/phone/price/total/tax/notes/etc.) are
  rejected with fixed secret-free ``'Unsupported fields are not accepted'``.
  Creates an immutable ``booked`` revision 1 with created/updated/status-
  changed metadata and one ``created`` event atomically; explicit duplicate
  same-tenant id raises ``EquipmentHireConflictError('Equipment hire record
  already exists')``; failures write neither record nor event.
- ``update_status(tenant_id, hire_id, status, *, actor=None, at=None,
  **extra)`` plus wrappers ``start_hire``/``mark_on_hire``/``on_hire``,
  ``mark_returned``/``return_equipment``, ``mark_overdue`` and
  ``close_hire`` apply ONLY legal own-tenant transitions:
  ``booked -> on_hire``, ``on_hire -> returned|overdue``, ``returned ->
  closed`` and ``overdue -> returned|closed``; ``closed`` is terminal.
  Same/illegal transitions raise fixed
  ``EquipmentHireStateError('Invalid equipment hire status transition from
  ... to ...')`` with no mutation. Status-change time must be aware UTC and
  not precede stored ``status_changed_at`` (fixed state error otherwise).
  Legal transitions increment revision, update updated/status-change metadata
  and matching ``on_hire_at``/``overdue_at``/``returned_at``/``closed_at``
  (earlier timestamps preserved), and append one ``status_changed`` event
  atomically. Missing/foreign ids raise generic
  ``EquipmentHireNotFoundError('Equipment hire record not found')``.
- SQLite triggers retain hire rows (block DELETE), protect immutable
  identity/labels/hire-window/rate/currency/created fields, require revision
  to increase by exactly one and updated_at not to decrease, restrict status
  updates to legal transitions, and block event UPDATE/DELETE.
- ``get_hire(tenant_id, hire_id)`` returns own-tenant public metadata or
  ``None`` for missing/foreign ids. ``list_hires(tenant_id, *, status=None,
  equipment_label=None, supplier_label=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` ordered ``created_at DESC, hire_id ASC`` with
  validated optional filters and strict bounded pagination (limit 1..500,
  offset 0..100000). Public keys: ``hire_id``, ``tenant_id``,
  ``equipment_label``, ``supplier_label``, ``hire_start``, ``hire_end``,
  ``rate_minor``, ``currency_code``, ``status``, ``is_booked``,
  ``is_on_hire``, ``is_returned``, ``is_overdue``, ``is_closed``,
  ``revision``, ``created_by``, ``created_at``, ``updated_by``,
  ``updated_at``, ``status_changed_by``, ``status_changed_at``,
  ``on_hire_at``, ``overdue_at``, ``returned_at``, ``closed_at``,
  ``record_source``, ``rate_source``, ``price_fetched``,
  ``rate_calculated``, ``currency_conversion_performed`` and
  ``external_calls``.
- ``list_events(tenant_id, *, hire_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  own-tenant append-only audit events with fixed keys ``event_id``,
  ``tenant_id``, ``hire_id``, ``action``, ``actor``, ``at``, ``detail``
  (structural created snapshot or status transition summary only) and strict
  bounded pagination.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/rates may exist independently across tenants; foreign/
  missing reads return None/empty/generic not-found. All validation/secret/
  PII/not-found/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, secrets, contact data or paths. No logging, network, email,
  webhook, provider, deployment, price lookup or external calls exist.
  Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

HIRES_TABLE = 'pilot_equipment_hire_records'
EVENTS_TABLE = 'pilot_equipment_hire_events'
HIRE_ID_PREFIX = 'eqh_'
HIRE_ID_BYTES = 12
HIRE_ID_PATTERN = r'^eqh_[0-9a-f]{24}$'
_HIRE_ID_RE = re.compile(HIRE_ID_PATTERN)
HIRE_STATUSES = ('booked', 'on_hire', 'returned', 'overdue', 'closed')
LEGAL_TRANSITIONS = {
    'booked': ('on_hire',),
    'on_hire': ('returned', 'overdue'),
    'returned': ('closed',),
    'overdue': ('returned', 'closed'),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
HIRE_SOURCE = 'caller_supplied_synthetic'
RATE_SOURCE = 'caller_supplied_integer_minor_units'
CURRENCY_CODES = ('AUD', 'USD', 'NZD', 'GBP', 'EUR')
MAX_RATE_MINOR = 1000000000000
DEFAULT_MAX_HIRES_PER_TENANT = 5000
HARD_MAX_HIRES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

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
CREATE TABLE IF NOT EXISTS {HIRES_TABLE} (
    tenant_id TEXT NOT NULL,
    hire_id TEXT NOT NULL,
    equipment_label TEXT NOT NULL,
    equipment_key TEXT NOT NULL,
    supplier_label TEXT NOT NULL,
    supplier_key TEXT NOT NULL,
    hire_start TEXT NOT NULL,
    hire_end TEXT NOT NULL,
    rate_minor INTEGER NOT NULL CHECK(rate_minor >= 0),
    currency_code TEXT,
    status TEXT NOT NULL CHECK(status IN (
        'booked','on_hire','returned','overdue','closed')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    on_hire_at TEXT,
    overdue_at TEXT,
    returned_at TEXT,
    closed_at TEXT,
    PRIMARY KEY(tenant_id, hire_id),
    CHECK(hire_end > hire_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_equipment_hire_tenant_created
    ON {HIRES_TABLE}(tenant_id, created_at DESC, hire_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_equipment_hire_tenant_status
    ON {HIRES_TABLE}(tenant_id, status, created_at DESC, hire_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    hire_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_equipment_hire_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_equipment_hire_no_delete
    BEFORE DELETE ON {HIRES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot equipment hire records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_equipment_hire_immutable
    BEFORE UPDATE ON {HIRES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.hire_id IS NOT OLD.hire_id
      OR NEW.equipment_label IS NOT OLD.equipment_label
      OR NEW.equipment_key IS NOT OLD.equipment_key
      OR NEW.supplier_label IS NOT OLD.supplier_label
      OR NEW.supplier_key IS NOT OLD.supplier_key
      OR NEW.hire_start IS NOT OLD.hire_start
      OR NEW.hire_end IS NOT OLD.hire_end
      OR NEW.rate_minor IS NOT OLD.rate_minor
      OR NEW.currency_code IS NOT OLD.currency_code
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision IS NOT OLD.revision + 1
      OR NEW.updated_at < OLD.updated_at
      OR NEW.status_changed_at IS NULL
      OR NEW.status_changed_at < OLD.created_at
    BEGIN SELECT RAISE(ABORT, 'pilot equipment hire immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_equipment_hire_status_transition
    BEFORE UPDATE OF status ON {HIRES_TABLE}
    WHEN NOT (
        (OLD.status = 'booked' AND NEW.status = 'on_hire')
        OR (OLD.status = 'on_hire'
            AND NEW.status IN ('returned','overdue'))
        OR (OLD.status = 'returned' AND NEW.status = 'closed')
        OR (OLD.status = 'overdue'
            AND NEW.status IN ('returned','closed'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot equipment hire invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_equipment_hire_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot equipment hire events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_equipment_hire_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot equipment hire events are append-only'); END;
"""


class EquipmentHireError(ValueError):
    """Fixed, secret-free equipment hire registry error base."""

    status = 400
    code = 'equipment_hire_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class EquipmentHireValidationError(EquipmentHireError):
    status = 422
    code = 'equipment_hire_validation_error'


class EquipmentHireSecretError(EquipmentHireValidationError):
    code = 'equipment_hire_secret_error'


class EquipmentHireNotFoundError(EquipmentHireError):
    status = 404
    code = 'equipment_hire_not_found'


class EquipmentHireConflictError(EquipmentHireError):
    status = 409
    code = 'equipment_hire_conflict'


class EquipmentHireStateError(EquipmentHireError):
    status = 409
    code = 'equipment_hire_state_error'


class EquipmentHireLimitError(EquipmentHireError):
    status = 409
    code = 'equipment_hire_limit_reached'


class EquipmentHireStorageError(EquipmentHireError):
    status = 503
    code = 'equipment_hire_storage_unavailable'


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
        raise EquipmentHireValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise EquipmentHireSecretError(
            'tenant_id must not contain secret-like values')
    if _contains_pii(tenant_id):
        raise EquipmentHireValidationError(
            'tenant_id must not contain personal or contact data')
    return tenant_id


def _clean_label(value, label):
    if not isinstance(value, str):
        raise EquipmentHireValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise EquipmentHireValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise EquipmentHireValidationError(label + ' is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise EquipmentHireValidationError(
            f'{label} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise EquipmentHireSecretError(
            label + ' must not contain secret-like values')
    if _contains_pii(cleaned):
        raise EquipmentHireValidationError(
            label + ' must not contain personal or contact data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_LABEL_CHARS:
        raise EquipmentHireValidationError(label + ' is invalid')
    return cleaned, key


def _clean_hire_id(hire_id):
    if (not isinstance(hire_id, str)
            or _HIRE_ID_RE.fullmatch(hire_id) is None):
        raise EquipmentHireValidationError('hire_id is invalid')
    return hire_id


def _clean_rate_minor(value):
    if (type(value) is not int or value < 0
            or value > MAX_RATE_MINOR):
        raise EquipmentHireValidationError(
            'rate_minor must be an integer from 0 to '
            f'{MAX_RATE_MINOR}')
    return value


def _clean_currency_code(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not value
            or value != value.strip() or len(value) > 3):
        raise EquipmentHireValidationError(
            'currency_code must be one of: ' + ', '.join(CURRENCY_CODES))
    normalized = value.upper()
    if normalized not in CURRENCY_CODES:
        raise EquipmentHireValidationError(
            'currency_code must be one of: ' + ', '.join(CURRENCY_CODES))
    if _SECRET_TEXT.search(normalized):
        raise EquipmentHireSecretError(
            'currency_code must not contain secret-like values')
    return normalized


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise EquipmentHireValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise EquipmentHireValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise EquipmentHireValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise EquipmentHireSecretError(
            'actor must not contain secret-like values')
    if _contains_pii(cleaned):
        raise EquipmentHireValidationError(
            'actor must not contain personal or contact data')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise EquipmentHireValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise EquipmentHireValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in HIRE_STATUSES:
        raise EquipmentHireValidationError(
            'status must be one of: ' + ', '.join(HIRE_STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise EquipmentHireValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise EquipmentHireValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise EquipmentHireValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise EquipmentHireValidationError(label) from None
    else:
        raise EquipmentHireValidationError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EquipmentHireValidationError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise EquipmentHireValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotEquipmentHireRegistry:
    """Private SQLite-backed tenant equipment hire registry + audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_hires_per_tenant=DEFAULT_MAX_HIRES_PER_TENANT):
        if now is not None and not callable(now):
            raise EquipmentHireValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise EquipmentHireValidationError('id_generator must be callable')
        if (type(max_hires_per_tenant) is not int
                or not 1 <= max_hires_per_tenant
                <= HARD_MAX_HIRES_PER_TENANT):
            raise EquipmentHireValidationError(
                'max_hires_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_HIRES_PER_TENANT}')
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise EquipmentHireValidationError('path is invalid') from None
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_hires_per_tenant = max_hires_per_tenant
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
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable') from None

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
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable')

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
            raise EquipmentHireValidationError(
                'Equipment hire registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Equipment hire registry clock is invalid')
        except EquipmentHireValidationError:
            raise EquipmentHireValidationError(
                'Equipment hire registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    @staticmethod
    def _fetch_locked(db, tenant_id, hire_id):
        try:
            return db.execute(
                'SELECT * FROM ' + HIRES_TABLE +
                ' WHERE tenant_id=? AND hire_id=?',
                (tenant_id, hire_id)).fetchone()
        except sqlite3.Error:
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable') from None

    @staticmethod
    def _parse_stored_instant(value):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError, OverflowError):
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable') from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable')
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _public(row):
        status = row['status']
        if status not in HIRE_STATUSES:
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable')
        return {
            'hire_id': row['hire_id'],
            'tenant_id': row['tenant_id'],
            'equipment_label': row['equipment_label'],
            'supplier_label': row['supplier_label'],
            'hire_start': row['hire_start'],
            'hire_end': row['hire_end'],
            'rate_minor': int(row['rate_minor']),
            'currency_code': row['currency_code'],
            'status': status,
            'is_booked': status == 'booked',
            'is_on_hire': status == 'on_hire',
            'is_returned': status == 'returned',
            'is_overdue': status == 'overdue',
            'is_closed': status == 'closed',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'on_hire_at': row['on_hire_at'],
            'overdue_at': row['overdue_at'],
            'returned_at': row['returned_at'],
            'closed_at': row['closed_at'],
            'record_source': HIRE_SOURCE,
            'rate_source': RATE_SOURCE,
            'price_fetched': False,
            'rate_calculated': False,
            'currency_conversion_performed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'hire_id': row['hire_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    @staticmethod
    def _append_event_locked(db, tenant_id, hire_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,hire_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, hire_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise EquipmentHireStorageError(
                'Equipment hire registry storage unavailable') from None

    def _new_id(self):
        if self._id_generator is None:
            return HIRE_ID_PREFIX + secrets.token_hex(HIRE_ID_BYTES)
        try:
            candidate = self._id_generator(HIRE_ID_PREFIX)
        except Exception:
            raise EquipmentHireValidationError(
                'Equipment hire id generator is invalid') from None
        if (not isinstance(candidate, str)
                or _HIRE_ID_RE.fullmatch(candidate) is None):
            raise EquipmentHireValidationError(
                'Equipment hire id generator is invalid')
        return candidate

    def create_hire(self, tenant_id, *, equipment_label, supplier_label,
                    hire_start, hire_end, rate_minor, currency_code=None,
                    actor=None, at=None, hire_id=None, **extra):
        """Create one immutable own-tenant booked equipment hire record."""
        if extra:
            raise EquipmentHireValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        equipment_label, equipment_key = _clean_label(
            equipment_label, 'equipment_label')
        supplier_label, supplier_key = _clean_label(
            supplier_label, 'supplier_label')
        start = _coerce_instant(
            hire_start, 'hire_start must be a timezone-aware timestamp')
        end = _coerce_instant(
            hire_end, 'hire_end must be a timezone-aware timestamp')
        if end <= start:
            raise EquipmentHireValidationError(
                'hire_end must be after hire_start')
        rate_minor = _clean_rate_minor(rate_minor)
        currency_code = _clean_currency_code(currency_code)
        actor = _clean_actor(actor)
        explicit_id = hire_id is not None
        if explicit_id:
            hire_id = _clean_hire_id(hire_id)
        start_iso = _iso(start)
        end_iso = _iso(end)
        detail = {
            'equipment_label': equipment_label,
            'supplier_label': supplier_label,
            'hire_start': start_iso,
            'hire_end': end_iso,
            'rate_minor': rate_minor,
            'currency_code': currency_code,
            'status': 'booked',
            'revision': 1,
        }
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                    candidate = (hire_id if explicit_id else self._new_id())
                    try:
                        self._db.execute('BEGIN IMMEDIATE')
                        existing = self._fetch_locked(
                            self._db, tenant_id, candidate)
                        if existing is not None:
                            self._db.rollback()
                            if explicit_id:
                                raise EquipmentHireConflictError(
                                    'Equipment hire record already exists')
                            continue
                        count = self._db.execute(
                            'SELECT COUNT(*) FROM ' + HIRES_TABLE +
                            ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                        if int(count) >= self.max_hires_per_tenant:
                            self._db.rollback()
                            raise EquipmentHireLimitError(
                                'Equipment hire record limit reached')
                        self._db.execute(
                            'INSERT INTO ' + HIRES_TABLE +
                            '(tenant_id,hire_id,equipment_label,'
                            'equipment_key,supplier_label,supplier_key,'
                            'hire_start,hire_end,rate_minor,currency_code,'
                            'status,revision,created_by,created_at,'
                            'updated_by,updated_at,status_changed_by,'
                            'status_changed_at,on_hire_at,overdue_at,'
                            'returned_at,closed_at)'
                            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                            'NULL,NULL,NULL,NULL)',
                            (tenant_id, candidate, equipment_label,
                             equipment_key, supplier_label, supplier_key,
                             start_iso, end_iso, rate_minor, currency_code,
                             'booked', 1, actor, at_iso, actor, at_iso,
                             actor, at_iso))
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
                            raise EquipmentHireConflictError(
                                'Equipment hire record already exists'
                            ) from None
                        continue
                    except sqlite3.Error:
                        self._rollback_quietly()
                        raise EquipmentHireStorageError(
                            'Equipment hire registry storage unavailable'
                        ) from None
                    except EquipmentHireError:
                        self._rollback_quietly()
                        raise
                raise EquipmentHireStorageError(
                    'Could not allocate equipment hire id')
            except EquipmentHireError:
                self._rollback_quietly()
                raise

    def get_hire(self, tenant_id, hire_id):
        """Return own-tenant public hire metadata or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        hire_id = _clean_hire_id(hire_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, hire_id)
            return None if row is None else self._public(row)

    def update_status(self, tenant_id, hire_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append an audit event."""
        if extra:
            raise EquipmentHireValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        hire_id = _clean_hire_id(hire_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                moment = self._resolve_at(at)
                at_iso = _iso(moment)
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, hire_id)
                if row is None:
                    self._db.rollback()
                    raise EquipmentHireNotFoundError(
                        'Equipment hire record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    self._db.rollback()
                    raise EquipmentHireStateError(
                        'Invalid equipment hire status transition '
                        f'from {old_status} to {new_status}')
                previous = self._parse_stored_instant(row['status_changed_at'])
                if moment < previous:
                    self._db.rollback()
                    raise EquipmentHireStateError(
                        'Status change time cannot precede the previous '
                        'status timestamp')
                revision = int(row['revision']) + 1
                on_hire_at = (
                    at_iso if new_status == 'on_hire' else row['on_hire_at'])
                overdue_at = (
                    at_iso if new_status == 'overdue' else row['overdue_at'])
                returned_at = (
                    at_iso if new_status == 'returned'
                    else row['returned_at'])
                closed_at = (
                    at_iso if new_status == 'closed' else row['closed_at'])
                cursor = self._db.execute(
                    'UPDATE ' + HIRES_TABLE +
                    ' SET status=?, revision=?, updated_at=?, updated_by=?,'
                    ' status_changed_at=?, status_changed_by=?, on_hire_at=?,'
                    ' overdue_at=?, returned_at=?, closed_at=?'
                    ' WHERE tenant_id=? AND hire_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso, actor,
                     on_hire_at, overdue_at, returned_at, closed_at,
                     tenant_id, hire_id, old_status))
                if cursor.rowcount != 1:
                    raise EquipmentHireStorageError(
                        'Equipment hire registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, hire_id, 'status_changed', actor,
                    at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(self._db, tenant_id, hire_id)
                if updated is None:
                    raise EquipmentHireStorageError(
                        'Equipment hire registry storage unavailable')
                self._db.commit()
                return self._public(updated)
            except EquipmentHireError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EquipmentHireStorageError(
                    'Equipment hire registry storage unavailable') from None

    def start_hire(self, tenant_id, hire_id, *, actor=None, at=None,
                   **extra):
        return self.update_status(
            tenant_id, hire_id, 'on_hire', actor=actor, at=at, **extra)

    def mark_overdue(self, tenant_id, hire_id, *, actor=None, at=None,
                     **extra):
        return self.update_status(
            tenant_id, hire_id, 'overdue', actor=actor, at=at, **extra)

    def mark_returned(self, tenant_id, hire_id, *, actor=None, at=None,
                      **extra):
        return self.update_status(
            tenant_id, hire_id, 'returned', actor=actor, at=at, **extra)

    def close_hire(self, tenant_id, hire_id, *, actor=None, at=None,
                   **extra):
        return self.update_status(
            tenant_id, hire_id, 'closed', actor=actor, at=at, **extra)

    mark_on_hire = start_hire
    on_hire = start_hire
    return_equipment = mark_returned

    def list_hires(self, tenant_id, *, status=None, equipment_label=None,
                   supplier_label=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant equipment hires newest-created first."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        equipment_key = None
        if equipment_label is not None:
            _display, equipment_key = _clean_label(
                equipment_label, 'equipment_label')
        supplier_key = None
        if supplier_label is not None:
            _display, supplier_key = _clean_label(
                supplier_label, 'supplier_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('equipment_key', equipment_key),
                ('supplier_key', supplier_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + HIRES_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, hire_id ASC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise EquipmentHireStorageError(
                    'Equipment hire registry storage unavailable') from None
            return {'items': [self._public(row) for row in rows],
                    'count': len(rows)}

    def list_events(self, tenant_id, *, hire_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only hire audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if hire_id is not None:
            hire_id = _clean_hire_id(hire_id)
        if action is not None:
            action = _clean_action_filter(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if hire_id is not None:
            clauses.append('hire_id=?')
            params.append(hire_id)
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
                raise EquipmentHireStorageError(
                    'Equipment hire registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


EquipmentHireRegistry = PilotEquipmentHireRegistry
PilotEquipmentHireStore = PilotEquipmentHireRegistry
EquipmentHireStore = PilotEquipmentHireRegistry

__all__ = [
    'CURRENCY_CODES',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_HIRES_PER_TENANT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'HARD_MAX_HIRES_PER_TENANT',
    'HIRES_TABLE',
    'HIRE_ID_BYTES',
    'HIRE_ID_PATTERN',
    'HIRE_ID_PREFIX',
    'HIRE_SOURCE',
    'HIRE_STATUSES',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_RATE_MINOR',
    'MAX_TENANT_ID_LENGTH',
    'RATE_SOURCE',
    'REDACTED',
    'EquipmentHireConflictError',
    'EquipmentHireError',
    'EquipmentHireLimitError',
    'EquipmentHireNotFoundError',
    'EquipmentHireRegistry',
    'EquipmentHireSecretError',
    'EquipmentHireStateError',
    'EquipmentHireStorageError',
    'EquipmentHireStore',
    'EquipmentHireValidationError',
    'PilotEquipmentHireRegistry',
    'PilotEquipmentHireStore',
]

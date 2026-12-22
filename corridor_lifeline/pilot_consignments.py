"""Tenant-scoped pilot consignment and load registry backend (A384, stdlib only).

Audit of delivery-confirmations/delivery-windows/route/vehicle code before
adding this module (2026-12-22):
- ``pilot_delivery_confirmations.py`` (A347) stores one-off expected vs
  confirmed delivery litres, variance/timing state and idempotent
  confirmation records; it has no consignment/load identities, origin/
  destination/cargo/vehicle labels, mass/volume fields or booked/in-transit/
  delivered/cancelled lifecycle.
- ``pilot_delivery_windows.py`` (A352) stores recurring tenant/site weekly
  delivery schedules with local timezone/blackout/next-window rules; it is a
  scheduling registry, not a consignment/load record or status/overdue tracker.
- ``pilot_route_registry.py`` (A360) stores tenant-scoped route metadata
  (origin/destination site labels, caller distance/transit fields,
  active/suspended/retired lifecycle); it has no consignment labels, cargo/
  carrier/vehicle labels, mass/volume fields or booking/in-transit/delivered/
  cancelled status lifecycle.
- ``pilot_vehicle_registry.py`` (A358) stores tanker/vehicle metadata
  (registration, capacity, compartments, home site, active/maintenance/
  retired lifecycle); it has no consignments, loads, origins/destinations,
  cargo, carriers or delivery status lifecycle.
- Supplier/contracts/purchase orders/fuel cards/route registries/site
  registry/readings/runway modules cover other domains and contain no
  consignment and load registry; repo-wide grep found no consignment/load
  capability and the suggested paths were absent. No existing capability was
  found to extend or duplicate, so A384 adds ONE new standalone stdlib module +
  NEW synthetic tests without editing ``mining_server.py``, ``scripts/atlasiq``,
  OpenAPI or any other lane's files.

Public contract (stdlib only; synthetic/local use; labels and caller-supplied
values only — never real freight tracking, live feeds, routing or external
calls):
- Constants: ``CONSIGNMENT_ID_PREFIX='cgn_'``,
  ``CONSIGNMENT_ID_PATTERN=r'^cgn_[0-9a-f]{24}$'``,
  ``STATUSES=('booked','in_transit','delivered','cancelled')``,
  ``LEGAL_TRANSITIONS={'booked':('in_transit','cancelled'),
  'in_transit':('delivered','cancelled'),'delivered':(),'cancelled':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``CONSIGNMENT_SOURCE='caller_supplied_synthetic'``,
  ``MAX_MASS_KG=MAX_VOLUME_LITRES=10**9``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_CONSIGNMENTS_PER_TENANT=5000`` /
  ``HARD_MAX_CONSIGNMENTS_PER_TENANT=20000``, label/length/list bounds.
- ``PilotConsignmentRegistry(path, *, now=None, id_generator=None,
  max_consignments_per_tenant=5000)`` (aliases
  ``PilotConsignmentStore``/``ConsignmentRegistry``/``ConsignmentStore``)
  stores own-tenant records and append-only audit events in private SQLite
  tables ``pilot_consignments`` and ``pilot_consignment_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink/blocker
  paths rejected before touching parents; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3``
  path for future coordinated wiring so existing backup/restore snapshots
  include both tables without adding a database file. Schema has no customer/
  contact/email/phone/price/cost/currency/recipient/message/free-text-note/
  live-tracking-feed columns; all labels are caller-supplied synthetic opaque
  values and no real freight tracking, route calculation, telematics, GPS,
  provider or network call occurs.
- ``create_consignment(tenant_id, *, consignment_label,
  origin_site_label, destination_site_label, cargo_label, mass_kg,
  volume_litres, carrier_label, vehicle_label, due_at, actor=None, at=None,
  consignment_id=None)`` validates clean bounded secret-free consignment/
  origin/destination/cargo labels (trimmed display, NFKC/whitespace/casefold
  matching keys; origin and destination must differ), strict uppercase/
  caller-supplied opaque carrier/vehicle labels (``^[A-Za-z0-9]
  [A-Za-z0-9_.:-]{0,63}$``), bounded non-negative plain decimals ``mass_kg``
  and ``volume_litres`` (Decimal/int/finite float/plain string canonical plain
  string, <=``10**9``, <=6 fractional decimal places; not both zero), required
  timezone-aware ``due_at`` (aware datetime/ISO-8601/finite epoch seconds
  normalized UTC microseconds), bounded actor (default ``system``;
  secret-like actor text stored ``[REDACTED]``) and injected clock/explicit
  aware ``at`` for created/updated/status timestamps. Extra keyword fields
  (price/customer/contact/tracking/etc.) are rejected with fixed secret-free
  errors. Creates an immutable booked consignment (generated ``cgn_<24hex>``
  id via optional deterministic ``id_generator(prefix)`` or validated optional
  ``consignment_id``; per-tenant total cap enforced transactionally) with
  revision 1 and one ``created`` event atomically; duplicate explicit id or
  same tenant conflict rejects with no mutation; failures write neither record
  nor event. Public keys: ``consignment_id``, ``tenant_id``,
  ``consignment_label``, ``origin_site_label``, ``destination_site_label``,
  ``cargo_label``, ``mass_kg``, ``volume_litres``, ``status``, ``is_booked``,
  ``is_in_transit``, ``is_delivered``, ``is_cancelled``, ``is_overdue``,
  ``carrier_label``, ``vehicle_label``, ``due_at``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``delivered_at``, ``cancelled_at``, ``revision``, ``record_source``,
  ``live_tracking_feed=False`` and ``external_calls=0``.
- Status lifecycle: only legal transitions are allowed:
  ``booked -> in_transit``, ``booked -> cancelled``, ``in_transit ->
  delivered``, ``in_transit -> cancelled``; delivered/cancelled are terminal;
  same-status or any other transition raises ``ConsignmentStateError`` with
  fixed secret-free message and no mutation. ``update_status(tenant_id,
  consignment_id, status, *, actor=None, at=None)`` plus convenience wrappers
  ``mark_in_transit``, ``mark_delivered``, ``cancel_consignment`` validate
  target status/actor/time, increment revision, update updated/status-change
  metadata and delivered/cancelled timestamp, and append one ``status_changed``
  event atomically. Missing/foreign ids raise generic
  ``ConsignmentNotFoundError('Consignment not found')``. SQLite triggers reject
  DELETE and every UPDATE except legal legal status transitions preserving all
  immutable identity/labels/mass/volume/carrier/vehicle/due/created fields and
  increasing revision by exactly one; event rows reject UPDATE/DELETE.
- Deterministic computed queries: ``get_consignment(tenant_id,
  consignment_id, *, at=None)`` returns public record or None foreign/missing
  with ``is_overdue = status in ('booked','in_transit') and evaluated_at >
  due_at`` (strict boundary; delivered/cancelled never overdue).
  ``list_consignments(tenant_id, *, status=None, overdue=None,
  origin_site_label=None, destination_site_label=None, cargo_label=None,
  carrier_label=None, vehicle_label=None, limit=200, offset=0, at=None)``
  returns ``{'items','count','evaluated_at'}`` ordered
  ``created_at DESC, consignment_id ASC`` with validated optional status/boolean
  overdue/label filters and strict bounded pagination; all items evaluated at
  one explicit/injected instant. ``overdue_consignments(tenant_id, *, at=None,
  limit=200, offset=0)`` returns the same envelope filtered to active overdue
  records. ``status_summary(tenant_id, *, at=None)`` returns deterministic
  ``{'tenant_id','evaluated_at','total','booked','in_transit','delivered',
  'cancelled','overdue'}`` counts computed at one instant.
- Audit history: ``list_events(tenant_id, *, consignment_id=None, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``) returns
  chronological own-tenant append-only events with fixed keys ``event_id``,
  ``tenant_id``, ``consignment_id``, ``action``, ``actor``, ``at``, ``detail``
  (structural created/status transition summary only, no secrets/raw input
  echo) and strict bounded pagination/filters.
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/statuses may exist independently across tenants; foreign/
  missing reads return None/empty/not-found generically. All validation/
  secret/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs/labels/ids/paths. No network, email, buyer/supplier contact, telematics,
  GPS, live tracking feed, paging, provider, deployment or external call
  occurs; synthetic data only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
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

CONSIGNMENTS_TABLE = 'pilot_consignments'
EVENTS_TABLE = 'pilot_consignment_events'
CONSIGNMENT_ID_PREFIX = 'cgn_'
CONSIGNMENT_ID_PATTERN = r'^cgn_[0-9a-f]{24}$'
STATUSES = ('booked', 'in_transit', 'delivered', 'cancelled')
LEGAL_TRANSITIONS = {
    'booked': ('in_transit', 'cancelled'),
    'in_transit': ('delivered', 'cancelled'),
    'delivered': (),
    'cancelled': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
CONSIGNMENT_SOURCE = 'caller_supplied_synthetic'
MAX_MASS_KG = Decimal('1000000000')
MAX_VOLUME_LITRES = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_CONSIGNMENTS_PER_TENANT = 5000
HARD_MAX_CONSIGNMENTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_OPAQUE_LABEL_CHARS = 64
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_CONSIGNMENT_ID_RE = re.compile(CONSIGNMENT_ID_PATTERN)
_OPAQUE_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_consignments (
    tenant_id TEXT NOT NULL,
    consignment_id TEXT NOT NULL,
    consignment_label TEXT NOT NULL,
    origin_site_label TEXT NOT NULL,
    origin_site_key TEXT NOT NULL,
    destination_site_label TEXT NOT NULL,
    destination_site_key TEXT NOT NULL,
    cargo_label TEXT NOT NULL,
    mass_kg TEXT NOT NULL,
    volume_litres TEXT NOT NULL,
    carrier_label TEXT NOT NULL,
    vehicle_label TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('booked','in_transit','delivered','cancelled')),
    due_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    delivered_at TEXT,
    cancelled_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, consignment_id),
    CHECK(origin_site_key <> destination_site_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_consignments_tenant_created
    ON pilot_consignments(tenant_id, created_at DESC, consignment_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_consignments_tenant_status_due
    ON pilot_consignments(tenant_id, status, due_at);
CREATE TABLE IF NOT EXISTS pilot_consignment_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    consignment_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_consignment_events_tenant
    ON pilot_consignment_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_consignments_no_delete
    BEFORE DELETE ON pilot_consignments
    BEGIN SELECT RAISE(ABORT, 'pilot consignments are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consignments_immutable
    BEFORE UPDATE ON pilot_consignments
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.consignment_id IS NOT OLD.consignment_id
      OR NEW.consignment_label IS NOT OLD.consignment_label
      OR NEW.origin_site_label IS NOT OLD.origin_site_label
      OR NEW.origin_site_key IS NOT OLD.origin_site_key
      OR NEW.destination_site_label IS NOT OLD.destination_site_label
      OR NEW.destination_site_key IS NOT OLD.destination_site_key
      OR NEW.cargo_label IS NOT OLD.cargo_label
      OR NEW.mass_kg IS NOT OLD.mass_kg
      OR NEW.volume_litres IS NOT OLD.volume_litres
      OR NEW.carrier_label IS NOT OLD.carrier_label
      OR NEW.vehicle_label IS NOT OLD.vehicle_label
      OR NEW.due_at IS NOT OLD.due_at
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot consignment immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consignments_status_transition
    BEFORE UPDATE OF status ON pilot_consignments
    WHEN NOT (
        (OLD.status = 'booked' AND NEW.status IN ('in_transit','cancelled'))
        OR (OLD.status = 'in_transit' AND NEW.status IN ('delivered','cancelled'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot consignment invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consignment_events_no_update
    BEFORE UPDATE ON pilot_consignment_events
    BEGIN SELECT RAISE(ABORT, 'pilot consignment events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consignment_events_no_delete
    BEFORE DELETE ON pilot_consignment_events
    BEGIN SELECT RAISE(ABORT, 'pilot consignment events are append-only'); END;
"""


class ConsignmentError(ValueError):
    """Fixed, secret-free consignment registry error base."""

    status = 400
    code = 'consignment_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ConsignmentValidationError(ConsignmentError):
    status = 422
    code = 'consignment_validation_error'


class ConsignmentSecretError(ConsignmentValidationError):
    code = 'consignment_secret_error'


class ConsignmentNotFoundError(ConsignmentError):
    status = 404
    code = 'consignment_not_found'


class ConsignmentConflictError(ConsignmentError):
    status = 409
    code = 'consignment_conflict'


class ConsignmentStateError(ConsignmentError):
    status = 409
    code = 'consignment_state_error'


class ConsignmentLimitError(ConsignmentError):
    status = 409
    code = 'consignment_limit_reached'


class ConsignmentStorageError(ConsignmentError):
    status = 503
    code = 'consignment_storage_unavailable'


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
        raise ConsignmentValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise ConsignmentSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ConsignmentValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ConsignmentValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ConsignmentValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ConsignmentValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise ConsignmentSecretError(
            label + ' must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise ConsignmentValidationError(label + ' is invalid')
    return cleaned, key


def _clean_opaque_label(value, label):
    if not isinstance(value, str) or _OPAQUE_LABEL_RE.fullmatch(value) is None:
        raise ConsignmentValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise ConsignmentSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_consignment_id(value):
    if (not isinstance(value, str)
            or _CONSIGNMENT_ID_RE.fullmatch(value) is None):
        raise ConsignmentValidationError('consignment_id is invalid')
    return value


def _canonical_decimal(value, label, max_value, *, positive=False):
    if isinstance(value, bool) or value is None:
        raise ConsignmentValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ConsignmentValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if not value or value != value.strip() or len(value) > 80:
            raise ConsignmentValidationError(
                label + ' must be a plain bounded decimal string')
        if _DECIMAL_RE.fullmatch(value) is None:
            raise ConsignmentValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise ConsignmentValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise ConsignmentValidationError(
            label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise ConsignmentValidationError(
            label + ' must be a finite bounded decimal')
    if positive and parsed <= 0:
        raise ConsignmentValidationError(
            label + ' must be a positive bounded decimal')
    if not positive and parsed < 0:
        raise ConsignmentValidationError(
            label + ' must be a zero-or-more bounded decimal')
    if parsed > max_value:
        raise ConsignmentValidationError(
            label + ' exceeds the configured bound')
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    if '.' in text and len(text.split('.', 1)[1]) > MAX_DECIMAL_PLACES:
        raise ConsignmentValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ConsignmentValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ConsignmentValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ConsignmentValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ConsignmentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ConsignmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ConsignmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise ConsignmentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ConsignmentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise ConsignmentValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ConsignmentValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ConsignmentValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ConsignmentValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ConsignmentValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ConsignmentValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ConsignmentValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotConsignmentRegistry:
    """Private SQLite-backed tenant consignment/load registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_consignments_per_tenant=DEFAULT_MAX_CONSIGNMENTS_PER_TENANT):
        if now is not None and not callable(now):
            raise ConsignmentValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ConsignmentValidationError('id_generator must be callable')
        if (type(max_consignments_per_tenant) is not int
                or not 1 <= max_consignments_per_tenant
                <= HARD_MAX_CONSIGNMENTS_PER_TENANT):
            raise ConsignmentValidationError(
                'max_consignments_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_CONSIGNMENTS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_consignments_per_tenant = max_consignments_per_tenant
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
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable') from None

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
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable')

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
            raise ConsignmentValidationError(
                'Consignment registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Consignment registry clock is invalid')
        except ConsignmentValidationError:
            raise ConsignmentValidationError(
                'Consignment registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = CONSIGNMENT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(CONSIGNMENT_ID_PREFIX)
                except Exception:
                    raise ConsignmentValidationError(
                        'Consignment id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _CONSIGNMENT_ID_RE.fullmatch(candidate) is None):
                    raise ConsignmentValidationError(
                        'Consignment id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_consignments'
                ' WHERE tenant_id=? AND consignment_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise ConsignmentStorageError('Could not allocate consignment id')

    def _fetch_locked(self, tenant_id, consignment_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_consignments'
                ' WHERE tenant_id=? AND consignment_id=?',
                (tenant_id, consignment_id)).fetchone()
        except sqlite3.Error:
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable') from None

    @staticmethod
    def _public(row, evaluated_at):
        status = row['status']
        overdue = (
            status in ('booked', 'in_transit')
            and evaluated_at > row['due_at'])
        return {
            'consignment_id': row['consignment_id'],
            'tenant_id': row['tenant_id'],
            'consignment_label': row['consignment_label'],
            'origin_site_label': row['origin_site_label'],
            'destination_site_label': row['destination_site_label'],
            'cargo_label': row['cargo_label'],
            'mass_kg': row['mass_kg'],
            'volume_litres': row['volume_litres'],
            'status': status,
            'is_booked': status == 'booked',
            'is_in_transit': status == 'in_transit',
            'is_delivered': status == 'delivered',
            'is_cancelled': status == 'cancelled',
            'is_overdue': overdue,
            'carrier_label': row['carrier_label'],
            'vehicle_label': row['vehicle_label'],
            'due_at': row['due_at'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'delivered_at': row['delivered_at'],
            'cancelled_at': row['cancelled_at'],
            'revision': int(row['revision']),
            'record_source': CONSIGNMENT_SOURCE,
            'live_tracking_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'consignment_id': row['consignment_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, consignment_id, action, actor,
                             at, detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_consignment_events('
                'tenant_id, consignment_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, consignment_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ConsignmentStorageError(
                'Consignment registry storage unavailable') from None

    def create_consignment(
            self, tenant_id, *, consignment_label, origin_site_label,
            destination_site_label, cargo_label, mass_kg, volume_litres,
            carrier_label, vehicle_label, due_at, actor=None, at=None,
            consignment_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant consignment."""
        if extra:
            raise ConsignmentValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        consignment_label, _ckey = _clean_label(
            consignment_label, 'consignment_label')
        origin_display, origin_key = _clean_label(
            origin_site_label, 'origin_site_label')
        destination_display, destination_key = _clean_label(
            destination_site_label, 'destination_site_label')
        if origin_key == destination_key:
            raise ConsignmentValidationError(
                'origin_site_label and destination_site_label must differ')
        cargo_label, _cargo_key = _clean_label(cargo_label, 'cargo_label')
        mass_text = _canonical_decimal(mass_kg, 'mass_kg', MAX_MASS_KG)
        volume_text = _canonical_decimal(
            volume_litres, 'volume_litres', MAX_VOLUME_LITRES)
        if mass_text == '0' and volume_text == '0':
            raise ConsignmentValidationError(
                'mass_kg and volume_litres must not both be zero')
        carrier = _clean_opaque_label(carrier_label, 'carrier_label')
        vehicle = _clean_opaque_label(vehicle_label, 'vehicle_label')
        due_moment = _coerce_instant(
            due_at, 'due_at must be a timezone-aware timestamp')
        due_iso = _iso(due_moment)
        actor = _clean_actor(actor)
        if consignment_id is not None:
            consignment_id = _clean_consignment_id(consignment_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_consignments'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_consignments_per_tenant:
                    raise ConsignmentLimitError(
                        'Consignment record limit reached for this tenant')
                if consignment_id is None:
                    cid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, consignment_id) is not None:
                        raise ConsignmentConflictError(
                            'Consignment id already exists')
                    cid = consignment_id
                self._db.execute(
                    'INSERT INTO pilot_consignments('
                    'tenant_id, consignment_id, consignment_label,'
                    ' origin_site_label, origin_site_key, destination_site_label,'
                    ' destination_site_key, cargo_label, mass_kg, volume_litres,'
                    ' carrier_label, vehicle_label, status, due_at, created_at,'
                    ' created_by, updated_at, updated_by, status_changed_at,'
                    ' delivered_at, cancelled_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'booked',?,?,?,?,?,?,NULL,NULL,1)",
                    (tenant_id, cid, consignment_label, origin_display,
                     origin_key, destination_display, destination_key,
                     cargo_label, mass_text, volume_text, carrier, vehicle,
                     due_iso, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, cid, 'created', actor, stamp, {
                        'consignment_label': consignment_label,
                        'origin_site_label': origin_display,
                        'destination_site_label': destination_display,
                        'cargo_label': cargo_label,
                        'mass_kg': mass_text,
                        'volume_litres': volume_text,
                        'carrier_label': carrier,
                        'vehicle_label': vehicle,
                        'due_at': due_iso,
                        'status': 'booked',
                        'revision': 1,
                        'record_source': CONSIGNMENT_SOURCE,
                        'live_tracking_feed': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, cid)
                self._db.commit()
            except ConsignmentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable') from None
            if row is None:
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable')
            return self._public(row, stamp)

    def get_consignment(self, tenant_id, consignment_id, *, at=None):
        """Return one own-tenant public consignment or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        consignment_id = _clean_consignment_id(consignment_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            row = self._fetch_locked(tenant_id, consignment_id)
            return None if row is None else self._public(row, stamp)

    def update_status(self, tenant_id, consignment_id, status, *,
                      actor=None, at=None):
        """Apply one legal lifecycle transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        consignment_id = _clean_consignment_id(consignment_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, consignment_id)
                if row is None:
                    raise ConsignmentNotFoundError('Consignment not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise ConsignmentStateError(
                        'Invalid consignment status transition')
                revision = int(row['revision']) + 1
                delivered_at = (
                    stamp if new_status == 'delivered'
                    else row['delivered_at'])
                cancelled_at = (
                    stamp if new_status == 'cancelled'
                    else row['cancelled_at'])
                self._db.execute(
                    'UPDATE pilot_consignments SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' delivered_at=?, cancelled_at=?'
                    ' WHERE tenant_id=? AND consignment_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp, delivered_at,
                     cancelled_at, tenant_id, consignment_id, old_status))
                self._append_event_locked(
                    tenant_id, consignment_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, consignment_id)
                self._db.commit()
            except ConsignmentError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable') from None
            if row is None:
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable')
            return self._public(row, stamp)

    def mark_in_transit(self, tenant_id, consignment_id, *, actor=None,
                        at=None):
        return self.update_status(
            tenant_id, consignment_id, 'in_transit', actor=actor, at=at)

    def mark_delivered(self, tenant_id, consignment_id, *, actor=None,
                       at=None):
        return self.update_status(
            tenant_id, consignment_id, 'delivered', actor=actor, at=at)

    def cancel_consignment(self, tenant_id, consignment_id, *, actor=None,
                           at=None):
        return self.update_status(
            tenant_id, consignment_id, 'cancelled', actor=actor, at=at)

    def list_consignments(
            self, tenant_id, *, status=None, overdue=None,
            origin_site_label=None, destination_site_label=None,
            cargo_label=None, carrier_label=None, vehicle_label=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant consignments deterministically with computed overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if overdue is not None and type(overdue) is not bool:
            raise ConsignmentValidationError('overdue must be a boolean')
        origin_key = None
        if origin_site_label is not None:
            _display, origin_key = _clean_label(
                origin_site_label, 'origin_site_label')
        destination_key = None
        if destination_site_label is not None:
            _display, destination_key = _clean_label(
                destination_site_label, 'destination_site_label')
        cargo_display = None
        if cargo_label is not None:
            cargo_display, _key = _clean_label(cargo_label, 'cargo_label')
        carrier = None
        if carrier_label is not None:
            carrier = _clean_opaque_label(carrier_label, 'carrier_label')
        vehicle = None
        if vehicle_label is not None:
            vehicle = _clean_opaque_label(vehicle_label, 'vehicle_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if origin_key is not None:
            clauses.append('origin_site_key=?')
            params.append(origin_key)
        if destination_key is not None:
            clauses.append('destination_site_key=?')
            params.append(destination_key)
        if cargo_display is not None:
            clauses.append('cargo_label=?')
            params.append(cargo_display)
        if carrier is not None:
            clauses.append('carrier_label=?')
            params.append(carrier)
        if vehicle is not None:
            clauses.append('vehicle_label=?')
            params.append(vehicle)
        query = (
            'SELECT * FROM pilot_consignments WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, consignment_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable') from None
            items = [self._public(row, stamp) for row in rows]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page),
                    'evaluated_at': stamp}

    def overdue_consignments(self, tenant_id, *, at=None,
                             limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return active own-tenant consignments past due at the instant."""
        return self.list_consignments(
            tenant_id, overdue=True, at=at, limit=limit, offset=offset)

    def status_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant status/overdue counts at instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_consignments WHERE tenant_id=?'
                    ' ORDER BY created_at DESC, consignment_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable') from None
            items = [self._public(row, stamp) for row in rows]
            counts = {name: 0 for name in STATUSES}
            overdue_count = 0
            for item in items:
                counts[item['status']] += 1
                if item['is_overdue']:
                    overdue_count += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': stamp,
                'total': len(items),
                'booked': counts['booked'],
                'in_transit': counts['in_transit'],
                'delivered': counts['delivered'],
                'cancelled': counts['cancelled'],
                'overdue': overdue_count,
            }

    def list_events(self, tenant_id, *, consignment_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only consignment history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if consignment_id is not None:
            clauses.append('consignment_id=?')
            params.append(_clean_consignment_id(consignment_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_consignment_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ConsignmentStorageError(
                    'Consignment registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events
    consignment_history = list_events


PilotConsignmentStore = PilotConsignmentRegistry
ConsignmentRegistry = PilotConsignmentRegistry
ConsignmentStore = PilotConsignmentRegistry

__all__ = [
    'CONSIGNMENTS_TABLE',
    'EVENTS_TABLE',
    'CONSIGNMENT_ID_PREFIX',
    'CONSIGNMENT_ID_PATTERN',
    'STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'CONSIGNMENT_SOURCE',
    'MAX_MASS_KG',
    'MAX_VOLUME_LITRES',
    'MAX_DECIMAL_PLACES',
    'DEFAULT_MAX_CONSIGNMENTS_PER_TENANT',
    'HARD_MAX_CONSIGNMENTS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_OPAQUE_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'ConsignmentError',
    'ConsignmentValidationError',
    'ConsignmentSecretError',
    'ConsignmentNotFoundError',
    'ConsignmentConflictError',
    'ConsignmentStateError',
    'ConsignmentLimitError',
    'ConsignmentStorageError',
    'PilotConsignmentRegistry',
    'PilotConsignmentStore',
    'ConsignmentRegistry',
    'ConsignmentStore',
]

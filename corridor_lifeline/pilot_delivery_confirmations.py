"""Tenant/site-scoped pilot delivery confirmation registry backend (A347, stdlib only).

Audit of existing delivery/runway code before this module (2026-12-21):
- ``fuel_ingestion.py`` defines the existing confirmed-delivery rule: delivery
  fields (``next_delivery_at``, ``next_delivery_l``, ``delivery_confirmed``) are
  part of one reading snapshot; ``runway`` counts a delivery only when the
  confirmed flag is truthy (``yes``/``true``/``1``/``confirmed``); unconfirmed
  deliveries are reported but never counted; a confirmed delivery extends
  runway only when projected stock at arrival is still strictly above reserve
  and the quantity is capped by tank capacity; delivery before ``measured_at``
  is invalid/unknown; delivery at ``measured_at`` is counted once; a delivery
  after the reserve breach does not restore the baseline breach.
- ``pilot_options.py`` applies the same single-reading confirmed-delivery rule
  to bring-forward/combined options (unconfirmed results explicitly
  conditional; capacity cap; no supplier/price/lead-time/feasibility claims).
- ``pilot_data.py`` stores the delivery fields inside each reading snapshot
  (manual or CSV import). Exact CSV duplicate identity includes normalized
  delivery fields, so exact CSV re-import skips the duplicate. Manual repeats
  create separate history rows but runway uses the latest snapshot once.
- ``mining.py`` mirrors the explicit-delivery rule for continuity: only
  ``confirmed=True`` entries replenish inventory, legacy timing fields are
  treated as one confirmed assumed arrival, and ``ignored_unconfirmed_deliveries``
  counts skipped unconfirmed entries. A planning confirmation is not supplier
  verification.
- There is no separate tenant/site delivery schedule registry, no expected vs
  confirmed litres record, no tolerance-based variance flag, no scheduled-window
  late/missed evaluation and no idempotent confirmation record/audit table.
  ``pilot_webhook_delivery.py`` is unrelated outbound webhooks; the A168 proofs
  only test reading-snapshot idempotency. Because no general capability existed,
  A347 adds ONE standalone stdlib module + tests without editing
  ``fuel_ingestion.py``, ``pilot_options.py``, ``pilot_data.py``, ``mining.py``,
  ``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Consistency with the confirmed-delivery rule:
- Scheduled expectations are always ``pending`` and never count as confirmed.
  Only an explicit ``confirm_delivery`` call moves one ``(tenant_id,
  delivery_id)`` record to ``confirmed`` and records the caller's explicit
  ``confirmed_litres`` (never derived from expected litres).
- One delivery record has at most one confirmation; repeating the same
  confirmation is an idempotent no-op with no duplicated audit row, so a
  confirmed delivery cannot be double-counted. Different confirmation payloads
  or conflicting idempotency keys are rejected without mutation.
- The registered ``confirmed_litres``/timing is operator-supplied synthetic/
  confirmed state, not independent supplier verification or physical sensor
  proof. This module does not alter runway/options arithmetic or auto-inject
  records into readings; future wiring must keep the existing rule that only
  confirmed deliveries are counted and unconfirmed expectations are never
  silently treated as confirmed.

Public contract:
- ``PilotDeliveryConfirmationStore(path, *, now=None)`` stores records in a
  private SQLite file via ``prepare_private_sqlite`` (0600 file / 0700 dir;
  ``:memory:`` supported) so callers can pass the existing ``pilot.sqlite3``
  path. Every operation requires a clean ``tenant_id`` and filters by it;
  missing and foreign records are indistinguishable.
- ``schedule_delivery(tenant_id, *, site_id, scheduled_window_start,
  scheduled_window_end, expected_litres, tolerance_litres=0.0, delivery_id=None,
  actor=None, at=None)`` validates bounded identifiers, timezone-aware window
  timestamps with ``scheduled_window_start <= scheduled_window_end``, positive
  finite expected litres, zero-or-more finite tolerance/confirmed litres (max
  ``MAX_LITRES``), bounded secret-free actor and optional own-tenant unique
  explicit ``delivery_id`` (or generated ``dlv_<16hex>``), records a pending
  expectation at the injected clock/explicit ``at`` and appends one fixed
  ``expected_delivery_scheduled`` audit row; returns ``{'delivery','audit'}``.
  Duplicate own-tenant ``delivery_id`` raises ``DeliveryConflict``; the same id
  in another tenant is independent.
- ``confirm_delivery(tenant_id, delivery_id, *, confirmed_litres, actor=None,
  at=None, idempotency_key=None)`` resolves a pending own-tenant record at the
  injected clock/explicit ``at``, records one confirmation with explicit
  confirmed litres/by/timestamp/idempotency key, computes signed variance
  ``confirmed_litres - expected_litres`` rounded to 6 decimal places (``0.0``
  normalised) and ``variance_flag = abs(variance_litres) > tolerance_litres``
  (exactly at tolerance is within tolerance), computes timing state against the
  inclusive scheduled window using the confirmation timestamp, appends one
  fixed ``delivery_confirmed`` audit row and returns ``{'delivery','audit',
  'changed': True}``. Repeating on an already-confirmed record with the same
  confirmed litres and no explicit key or the matching stored key returns the
  stored record unchanged with ``audit=None, changed=False`` and no new audit
  (idempotent; confirmed timestamp is not changed). Different confirmed litres
  on an already-confirmed record raises ``DeliveryStateError``; a different
  explicit confirmation key raises ``DeliveryConflict``; reusing a non-null
  idempotency key on another delivery of the same tenant raises
  ``DeliveryConflict``; missing/foreign delivery raises generic
  ``DeliveryNotFound('Delivery not found')``; all failures roll back with no
  mutation/audit.
- Timing detection is read-only against the injected clock or explicit
  ``at``: pending before ``scheduled_window_start`` -> ``timing_state='scheduled'``,
  pending inside inclusive ``[start, end]`` -> ``'awaiting_confirmation'``,
  pending after ``scheduled_window_end`` -> ``'missed'`` with
  ``missed_flag=True``; confirmed before start -> ``'early'``, confirmed inside
  inclusive window -> ``'on_time'``, confirmed after end -> ``'late'`` with
  ``late_flag=True``. Pending records always have ``late_flag=False``; confirmed
  records always have ``missed_flag=False``. Evaluation never mutates records,
  adds audit rows, sends reminders or performs external actions.
- ``get_delivery(tenant_id, delivery_id, *, at=None)`` returns the public
  own-tenant record evaluated at the clock/``at`` or ``None`` for
  missing/foreign. ``list_deliveries(tenant_id, *, site_id=None, status=None,
  limit=100, offset=0, at=None)`` is own-tenant, ordered by
  ``scheduled_window_start DESC, delivery_id ASC`` with clamped bounded
  pagination and optional own-site/status (``pending``/``confirmed``) filters;
  every returned record is evaluated at the same instant. Public delivery
  fields are ``delivery_id, tenant_id, site_id, scheduled_window_start,
  scheduled_window_end, expected_litres, tolerance_litres, status,
  confirmed_litres, confirmed_at, confirmed_by, confirmation_key,
  variance_litres, variance_flag, timing_state, late_flag, missed_flag,
  created_at, created_by``.
- ``list_audit(tenant_id, *, delivery_id=None, limit=200, offset=0)`` returns
  own-tenant newest-first fixed audit rows (``id, at, tenant_id, delivery_id,
  site_id, actor, action, scheduled_window_start, scheduled_window_end,
  expected_litres, tolerance_litres, confirmed_litres, confirmed_at,
  confirmation_key, variance_litres, variance_flag, timing_state``); SQLite
  triggers abort UPDATE/DELETE on the audit table. No free-text notes/secrets
  are stored. Errors are fixed secret-free messages that never echo bad input;
  timestamps are UTC microsecond ISO strings. Synthetic tests/temp SQLite/
  in-memory only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

DELIVERY_STATUSES = ('pending', 'confirmed')
TIMING_STATES = (
    'scheduled', 'awaiting_confirmation', 'missed', 'early', 'on_time',
    'late',
)
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_ID_LENGTH = 128
MAX_DELIVERY_ID_LENGTH = 128
MAX_CONFIRMATION_KEY_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_LITRES = 1_000_000_000_000.0
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
_IDENTIFIER_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_delivery_confirmations (
    tenant_id TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    scheduled_window_start TEXT NOT NULL,
    scheduled_window_end TEXT NOT NULL,
    expected_litres REAL NOT NULL,
    tolerance_litres REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','confirmed')),
    confirmed_litres REAL,
    confirmed_at TEXT,
    confirmed_by TEXT,
    confirmation_key TEXT,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, delivery_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_deliveries_tenant_site_window
    ON pilot_delivery_confirmations(tenant_id, site_id, scheduled_window_start);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_deliveries_tenant_confirmation_key
    ON pilot_delivery_confirmations(tenant_id, confirmation_key)
    WHERE confirmation_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS pilot_delivery_confirmation_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    scheduled_window_start TEXT NOT NULL,
    scheduled_window_end TEXT NOT NULL,
    expected_litres REAL NOT NULL,
    tolerance_litres REAL NOT NULL,
    confirmed_litres REAL,
    confirmed_at TEXT,
    confirmation_key TEXT,
    variance_litres REAL,
    variance_flag INTEGER,
    timing_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_delivery_confirmation_audit_tenant
    ON pilot_delivery_confirmation_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_delivery_confirmation_audit_no_update
    BEFORE UPDATE ON pilot_delivery_confirmation_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_delivery_confirmation_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_delivery_confirmation_audit_no_delete
    BEFORE DELETE ON pilot_delivery_confirmation_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_delivery_confirmation_audit is append-only'); END;
"""


class DeliveryConfirmationError(ValueError):
    """Base safe error for tenant delivery-confirmation operations."""

    status = 400
    code = 'delivery_confirmation_error'


class DeliveryValidationError(DeliveryConfirmationError):
    """Invalid input/query/clock value (never echoes secret values)."""

    status = 422
    code = 'delivery_validation_error'


class DeliveryNotFound(DeliveryConfirmationError):
    """Own-tenant delivery record not found (missing/foreign indistinguishable)."""

    status = 404
    code = 'delivery_not_found'


class DeliveryConflict(DeliveryConfirmationError):
    """Delivery id/confirmation key conflict for this tenant."""

    status = 409
    code = 'delivery_conflict'


class DeliveryStateError(DeliveryConfirmationError):
    """Requested delivery state transition/change is not allowed."""

    status = 409
    code = 'delivery_state_error'


class DeliveryStorageError(DeliveryConfirmationError):
    """Private SQLite delivery-confirmation storage is unavailable."""

    status = 503
    code = 'delivery_storage_unavailable'


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise DeliveryValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise DeliveryValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise DeliveryValidationError('tenant_id must not contain secret values')
    return tenant_id


def _clean_site_id(site_id):
    if not isinstance(site_id, str):
        raise DeliveryValidationError('site_id is invalid')
    cleaned = site_id.strip()
    if (not cleaned or len(cleaned) > MAX_SITE_ID_LENGTH
            or cleaned[0] in "=+-@'"
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise DeliveryValidationError('site_id is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise DeliveryValidationError('site_id must not contain secret values')
    return cleaned


def _clean_delivery_id(delivery_id, *, allow_none=False):
    if delivery_id is None and allow_none:
        return None
    if (not isinstance(delivery_id, str) or not delivery_id
            or len(delivery_id) > MAX_DELIVERY_ID_LENGTH
            or not _IDENTIFIER_RE.match(delivery_id)
            or _SECRET_TEXT.search(delivery_id)):
        raise DeliveryValidationError('delivery_id is invalid')
    return delivery_id


def _clean_confirmation_key(key):
    if key is None:
        return None
    if (not isinstance(key, str) or not key
            or len(key) > MAX_CONFIRMATION_KEY_LENGTH
            or not _IDENTIFIER_RE.match(key)
            or _SECRET_TEXT.search(key)):
        raise DeliveryValidationError('idempotency_key is invalid')
    return key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise DeliveryValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise DeliveryValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise DeliveryValidationError('actor must not contain secret values')
    return cleaned


def _clean_litres(value, label, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DeliveryValidationError(f'{label} must be a finite number')
    try:
        if isinstance(value, int) and value.bit_length() > 1024:
            raise OverflowError
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        raise DeliveryValidationError(f'{label} must be a finite number') from None
    if not math.isfinite(number):
        raise DeliveryValidationError(f'{label} must be a finite number')
    if (positive and number <= 0) or number < 0 or number > MAX_LITRES:
        raise DeliveryValidationError(f'{label} is out of range')
    return number


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise DeliveryValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DeliveryValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DeliveryValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise DeliveryValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DeliveryValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise DeliveryValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DeliveryValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DeliveryValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clamp_limit(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_offset(value, maximum):
    try:
        return max(0, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return 0


def _timing_state(status, confirmed_at, window_start, window_end, instant_iso):
    if status == 'confirmed':
        if confirmed_at < window_start:
            return 'early', False, False
        if confirmed_at <= window_end:
            return 'on_time', False, False
        return 'late', True, False
    if instant_iso < window_start:
        return 'scheduled', False, False
    if instant_iso <= window_end:
        return 'awaiting_confirmation', False, False
    return 'missed', False, True


def _variance(confirmed_litres, expected_litres, tolerance_litres):
    variance = round(confirmed_litres - expected_litres, 6)
    if variance == 0:
        variance = 0.0
    return variance, abs(variance) > tolerance_litres


class PilotDeliveryConfirmationStore:
    """Private SQLite-backed tenant/site delivery confirmation registry."""

    def __init__(self, path, *, now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise DeliveryStorageError(
                'Delivery confirmation storage unavailable') from None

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
            raise DeliveryStorageError(
                'Delivery confirmation storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Delivery confirmation clock')
        except Exception:
            raise DeliveryValidationError(
                'Delivery confirmation clock is invalid') from None

    def _resolve_at(self, value, label='at'):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _delivery_dict(row, instant_iso):
        state, late_flag, missed_flag = _timing_state(
            row['status'], row['confirmed_at'], row['scheduled_window_start'],
            row['scheduled_window_end'], instant_iso)
        if row['status'] == 'confirmed':
            variance, variance_flag = _variance(
                row['confirmed_litres'], row['expected_litres'],
                row['tolerance_litres'])
        else:
            variance, variance_flag = None, None
        return {
            'delivery_id': row['delivery_id'],
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'scheduled_window_start': row['scheduled_window_start'],
            'scheduled_window_end': row['scheduled_window_end'],
            'expected_litres': row['expected_litres'],
            'tolerance_litres': row['tolerance_litres'],
            'status': row['status'],
            'confirmed_litres': row['confirmed_litres'],
            'confirmed_at': row['confirmed_at'],
            'confirmed_by': row['confirmed_by'],
            'confirmation_key': row['confirmation_key'],
            'variance_litres': variance,
            'variance_flag': variance_flag,
            'timing_state': state,
            'late_flag': late_flag,
            'missed_flag': missed_flag,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }

    @staticmethod
    def _audit_dict(row):
        raw_flag = row['variance_flag']
        return {
            'id': row['id'],
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'delivery_id': row['delivery_id'],
            'site_id': row['site_id'],
            'actor': row['actor'],
            'action': row['action'],
            'scheduled_window_start': row['scheduled_window_start'],
            'scheduled_window_end': row['scheduled_window_end'],
            'expected_litres': row['expected_litres'],
            'tolerance_litres': row['tolerance_litres'],
            'confirmed_litres': row['confirmed_litres'],
            'confirmed_at': row['confirmed_at'],
            'confirmation_key': row['confirmation_key'],
            'variance_litres': row['variance_litres'],
            'variance_flag': None if raw_flag is None else bool(raw_flag),
            'timing_state': row['timing_state'],
        }

    def _append_audit_locked(self, at, tenant_id, delivery_id, site_id, actor,
                             action, window_start, window_end, expected_litres,
                             tolerance_litres, confirmed_litres=None,
                             confirmed_at=None, confirmation_key=None,
                             variance_litres=None, variance_flag=None,
                             timing_state='scheduled'):
        flag_value = None if variance_flag is None else int(bool(variance_flag))
        cursor = self._db.execute(
            'INSERT INTO pilot_delivery_confirmation_audit('
            'at, tenant_id, delivery_id, site_id, actor, action,'
            ' scheduled_window_start, scheduled_window_end, expected_litres,'
            ' tolerance_litres, confirmed_litres, confirmed_at,'
            ' confirmation_key, variance_litres, variance_flag, timing_state)'
            ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (at, tenant_id, delivery_id, site_id, actor, action, window_start,
             window_end, expected_litres, tolerance_litres, confirmed_litres,
             confirmed_at, confirmation_key, variance_litres, flag_value,
             timing_state))
        row = self._db.execute(
            'SELECT id, at, tenant_id, delivery_id, site_id, actor, action,'
            ' scheduled_window_start, scheduled_window_end, expected_litres,'
            ' tolerance_litres, confirmed_litres, confirmed_at,'
            ' confirmation_key, variance_litres, variance_flag, timing_state'
            ' FROM pilot_delivery_confirmation_audit WHERE id=?',
            (cursor.lastrowid,)).fetchone()
        return self._audit_dict(row)

    def _fetch_delivery_locked(self, tenant_id, delivery_id):
        return self._db.execute(
            'SELECT * FROM pilot_delivery_confirmations'
            ' WHERE tenant_id=? AND delivery_id=?',
            (tenant_id, delivery_id)).fetchone()

    def schedule_delivery(self, tenant_id, *, site_id, scheduled_window_start,
                          scheduled_window_end, expected_litres,
                          tolerance_litres=0.0, delivery_id=None, actor=None,
                          at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        window_start = _iso(_coerce_instant(
            scheduled_window_start, 'scheduled_window_start'))
        window_end = _iso(_coerce_instant(
            scheduled_window_end, 'scheduled_window_end'))
        if window_end < window_start:
            raise DeliveryValidationError(
                'scheduled_window_end must be at or after scheduled_window_start')
        expected_litres = _clean_litres(
            expected_litres, 'expected_litres', positive=True)
        if tolerance_litres is None:
            tolerance_litres = 0.0
        tolerance_litres = _clean_litres(
            tolerance_litres, 'tolerance_litres')
        actor = _clean_actor(actor)
        delivery_id = _clean_delivery_id(delivery_id, allow_none=True)
        if delivery_id is None:
            delivery_id = 'dlv_' + secrets.token_hex(8)
        with self._lock:
            self._require_open()
            created = self._resolve_at(at, 'at')
            stamp = _iso(created)
            timing_state = _timing_state(
                'pending', None, window_start, window_end, stamp)[0]
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._fetch_delivery_locked(tenant_id, delivery_id) is not None:
                    self._rollback_quietly()
                    raise DeliveryConflict('Delivery already exists')
                self._db.execute(
                    'INSERT INTO pilot_delivery_confirmations('
                    'tenant_id, delivery_id, site_id, scheduled_window_start,'
                    ' scheduled_window_end, expected_litres, tolerance_litres,'
                    ' status, confirmed_litres, confirmed_at, confirmed_by,'
                    ' confirmation_key, created_at, created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,?,?)',
                    (tenant_id, delivery_id, site_id, window_start, window_end,
                     expected_litres, tolerance_litres, 'pending', stamp,
                     actor))
                audit = self._append_audit_locked(
                    stamp, tenant_id, delivery_id, site_id, actor,
                    'expected_delivery_scheduled', window_start, window_end,
                    expected_litres, tolerance_litres,
                    timing_state=timing_state)
                row = self._fetch_delivery_locked(tenant_id, delivery_id)
                self._db.commit()
            except DeliveryConflict:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise DeliveryConflict('Delivery already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeliveryStorageError(
                    'Delivery confirmation storage unavailable') from None
            return {'delivery': self._delivery_dict(row, stamp),
                    'audit': audit}

    def confirm_delivery(self, tenant_id, delivery_id, *, confirmed_litres,
                         actor=None, at=None, idempotency_key=None):
        tenant_id = _clean_tenant_id(tenant_id)
        delivery_id = _clean_delivery_id(delivery_id)
        confirmed_litres = _clean_litres(
            confirmed_litres, 'confirmed_litres')
        actor = _clean_actor(actor)
        idempotency_key = _clean_confirmation_key(idempotency_key)
        with self._lock:
            self._require_open()
            confirmed = self._resolve_at(at, 'at')
            stamp = _iso(confirmed)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_delivery_locked(tenant_id, delivery_id)
                if row is None:
                    self._rollback_quietly()
                    raise DeliveryNotFound('Delivery not found')
                if row['status'] == 'confirmed':
                    if (idempotency_key is not None
                            and row['confirmation_key'] != idempotency_key):
                        self._rollback_quietly()
                        raise DeliveryConflict(
                            'Delivery is already confirmed with a different '
                            'confirmation key')
                    if float(row['confirmed_litres']) != confirmed_litres:
                        self._rollback_quietly()
                        raise DeliveryStateError(
                            'Delivery is already confirmed with different litres')
                    self._rollback_quietly()
                    return {'delivery': self._delivery_dict(row, stamp),
                            'audit': None, 'changed': False}
                if idempotency_key is not None:
                    used = self._db.execute(
                        'SELECT delivery_id FROM pilot_delivery_confirmations'
                        ' WHERE tenant_id=? AND confirmation_key=?'
                        ' AND delivery_id<>?',
                        (tenant_id, idempotency_key, delivery_id)).fetchone()
                    if used is not None:
                        self._rollback_quietly()
                        raise DeliveryConflict('Confirmation key already used')
                variance, variance_flag = _variance(
                    confirmed_litres, row['expected_litres'],
                    row['tolerance_litres'])
                timing_state = _timing_state(
                    'confirmed', stamp, row['scheduled_window_start'],
                    row['scheduled_window_end'], stamp)[0]
                self._db.execute(
                    'UPDATE pilot_delivery_confirmations SET status=?,'
                    ' confirmed_litres=?, confirmed_at=?, confirmed_by=?,'
                    ' confirmation_key=?'
                    ' WHERE tenant_id=? AND delivery_id=? AND status=?',
                    ('confirmed', confirmed_litres, stamp, actor,
                     idempotency_key, tenant_id, delivery_id, 'pending'))
                audit = self._append_audit_locked(
                    stamp, tenant_id, delivery_id, row['site_id'], actor,
                    'delivery_confirmed', row['scheduled_window_start'],
                    row['scheduled_window_end'], row['expected_litres'],
                    row['tolerance_litres'], confirmed_litres, stamp,
                    idempotency_key, variance, variance_flag, timing_state)
                updated = self._fetch_delivery_locked(tenant_id, delivery_id)
                self._db.commit()
            except (DeliveryNotFound, DeliveryConflict, DeliveryStateError):
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise DeliveryConflict('Confirmation key already used') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise DeliveryStorageError(
                    'Delivery confirmation storage unavailable') from None
            return {'delivery': self._delivery_dict(updated, stamp),
                    'audit': audit, 'changed': True}

    def get_delivery(self, tenant_id, delivery_id, *, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        delivery_id = _clean_delivery_id(delivery_id)
        with self._lock:
            self._require_open()
            instant = _iso(self._resolve_at(at, 'at'))
            try:
                row = self._fetch_delivery_locked(tenant_id, delivery_id)
            except sqlite3.Error:
                raise DeliveryStorageError(
                    'Delivery confirmation storage unavailable') from None
            return self._delivery_dict(row, instant) if row is not None else None

    def list_deliveries(self, tenant_id, *, site_id=None, status=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if site_id is not None:
            site_id = _clean_site_id(site_id)
        if status is not None:
            if status not in DELIVERY_STATUSES:
                raise DeliveryValidationError(
                    'status must be one of: ' + ', '.join(DELIVERY_STATUSES))
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset, MAX_LIST_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_id is not None:
            clauses.append('site_id=?')
            params.append(site_id)
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            instant = _iso(self._resolve_at(at, 'at'))
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_delivery_confirmations WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY scheduled_window_start DESC, delivery_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise DeliveryStorageError(
                    'Delivery confirmation storage unavailable') from None
            return [self._delivery_dict(row, instant) for row in rows]

    def list_audit(self, tenant_id, *, delivery_id=None,
                   limit=DEFAULT_AUDIT_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if delivery_id is not None:
            delivery_id = _clean_delivery_id(delivery_id)
        limit = _clamp_limit(limit, DEFAULT_AUDIT_LIMIT, MAX_AUDIT_LIMIT)
        offset = _clamp_offset(offset, MAX_AUDIT_OFFSET)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if delivery_id is not None:
            clauses.append('delivery_id=?')
            params.append(delivery_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT id, at, tenant_id, delivery_id, site_id, actor,'
                    ' action, scheduled_window_start, scheduled_window_end,'
                    ' expected_litres, tolerance_litres, confirmed_litres,'
                    ' confirmed_at, confirmation_key, variance_litres,'
                    ' variance_flag, timing_state'
                    ' FROM pilot_delivery_confirmation_audit WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY id DESC LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise DeliveryStorageError(
                    'Delivery confirmation storage unavailable') from None
            return [self._audit_dict(row) for row in rows]


__all__ = [
    'DELIVERY_STATUSES',
    'TIMING_STATES',
    'MAX_TENANT_ID_LENGTH',
    'MAX_SITE_ID_LENGTH',
    'MAX_DELIVERY_ID_LENGTH',
    'MAX_CONFIRMATION_KEY_LENGTH',
    'MAX_ACTOR_LENGTH',
    'MAX_LITRES',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'DEFAULT_AUDIT_LIMIT',
    'MAX_AUDIT_LIMIT',
    'MAX_AUDIT_OFFSET',
    'DeliveryConfirmationError',
    'DeliveryValidationError',
    'DeliveryNotFound',
    'DeliveryConflict',
    'DeliveryStateError',
    'DeliveryStorageError',
    'PilotDeliveryConfirmationStore',
]

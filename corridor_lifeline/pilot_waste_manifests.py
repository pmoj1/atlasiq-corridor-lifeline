"""Tenant-scoped pilot waste manifest registry backend (A395, stdlib only).

Audit of related existing pilot modules before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores tenant consignment/load records with
  origin/destination/cargo/carrier/vehicle labels, mass/volume fields and a
  booked/in-transit/delivered/cancelled lifecycle; it has no waste category
  label, quantity/unit pair, transporter label, draft/dispatched/received/
  closed lifecycle or manifest audit history.
- ``pilot_load_restraint.py`` (A390) stores load-restraint inspection records
  with vehicle/load/restraint-method/checker labels, pass/fail/rectified
  lifecycle and re-inspection linkage; it has no waste manifests, quantity/
  unit fields, transporter labels or draft/dispatched/received/closed flow.
- ``pilot_weighbridge_tickets.py`` (A386) stores weighbridge ticket gross/
  tare/net mass and verification/dispute/void lifecycle; it has no waste
  category labels, generic quantity/unit values, transporter labels or waste
  manifest lifecycle. ``pilot_inspections.py`` (A367) stores generic asset
  inspections with due/completed dates and results, not waste manifests.
- ``pilot_chain_of_responsibility.py`` (A391) stores party responsibility
  statement labels and acknowledgement lifecycle; ``pilot_journey_plans.py``
  (A388) stores journey plan schedules/labels/rest-stop entries; neither is a
  waste manifest registry. ``pilot_vehicle_registry.py`` (A358),
  ``pilot_driver_registry.py`` (A363), ``pilot_permits.py`` (A373),
  ``pilot_shift_handovers.py`` (A382), ``pilot_incidents.py`` (A321),
  ``pilot_event_outbox.py`` (A306) and ``pilot_document_metadata``/export
  ``manifest.json`` code cover vehicles, drivers, permits, handovers,
  incidents, outbox delivery and backup/export manifests respectively; none
  stores tenant waste manifest records. Repo-wide grep found no waste or
  waste-manifest registry capability and the suggested paths
  ``corridor_lifeline/pilot_waste_manifests.py`` and
  ``tests/test_pilot_waste_manifests.py`` were absent. No existing capability
  was found to extend or duplicate, so A395 adds ONE new standalone stdlib
  module + NEW synthetic tests without editing ``mining_server.py``,
  ``scripts/atlasiq``, OpenAPI or any other lane's files.

Honesty boundary (labels and caller-supplied values only; no regulatory
advice or classification claims): records are synthetic caller-supplied
operational labels and values only. ``waste_category_label`` is an opaque
caller-supplied display label — this module does not classify waste, does not
validate waste codes, does not provide regulatory/legal/safety advice, does
not determine disposal/treatment routes, does not claim compliance or
certification, does not track real waste shipments and makes no external
call. Every public record carries ``labels_only=True``, ``regulatory_advice=
False``, ``regulatory_classification_claim=False``, ``waste_tracking_feed=
False``, ``record_source='caller_supplied_synthetic'`` and ``external_calls=0``.
No customer, contact, email, phone, address, licence, price, cost, currency,
free-text or secret fields exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``MANIFEST_ID_PREFIX='wmf_'``,
  ``MANIFEST_ID_PATTERN=r'^wmf_[0-9a-f]{24}$'``,
  ``STATUSES=('draft','dispatched','received','closed')``,
  ``LEGAL_TRANSITIONS={'draft':('dispatched',),
  'dispatched':('received',),'received':('closed',),'closed':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``UNITS=('kg','tonne','litre','m3','item')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``MAX_QUANTITY=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_MANIFESTS_PER_TENANT=5000`` /
  ``HARD_MAX_MANIFESTS_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotWasteManifestRegistry(path, *, now=None, id_generator=None,
  max_manifests_per_tenant=5000)`` (aliases ``PilotWasteManifestStore``,
  ``WasteManifestRegistry``, ``WasteManifestStore``) stores own-tenant records
  and append-only audit events in private SQLite tables
  ``pilot_waste_manifests`` and ``pilot_waste_manifest_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink/blocker
  paths rejected before touching parents; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3``
  path for future coordinated wiring so existing backup/restore snapshots
  include both tables without adding a database file.
- ``create_manifest(tenant_id, *, waste_category_label, quantity, unit,
  transporter_label, actor=None, at=None, manifest_id=None)`` validates clean
  bounded UTF-8/control-free labels (trimmed display max 160 chars; NFKC/
  whitespace/casefold matching keys; secret-like, email, phone and URL
  patterns rejected) for ``waste_category_label`` and ``transporter_label``,
  strict positive bounded plain decimal ``quantity`` (Decimal/int/finite
  float/plain string canonicalized to plain string <=1,000,000,000 with <=6
  fractional places), allowlisted generic unit identifier in
  ``UNITS`` (no conversion or regulatory code is inferred), bounded actor
  (default ``system``; secret/PII-like actor text stored ``[REDACTED]``),
  injected clock or explicit aware ``at`` and optional validated explicit
  ``manifest_id``. Extra keyword fields (price/cost/currency/customer/
  contact/email/phone/licence/regulator/classification/advice/tracking/etc.)
  are rejected with fixed secret-free errors. Creates an immutable draft
  record with generated ``wmf_<24hex>`` id (optional deterministic
  ``id_generator(prefix)`` or validated optional explicit id; per-tenant total
  cap enforced transactionally; duplicate explicit id conflict no mutation),
  revision 1 and one ``created`` event atomically. Failures write neither
  record nor event. Public keys: ``manifest_id``, ``tenant_id``,
  ``waste_category_label``, ``quantity``, ``unit``, ``transporter_label``,
  ``status``, ``is_draft``, ``is_dispatched``, ``is_received``, ``is_closed``,
  ``created_at``, ``created_by``, ``updated_at``, ``updated_by``,
  ``status_changed_at``, ``dispatched_at``, ``received_at``, ``closed_at``,
  ``revision``, ``record_source``, ``labels_only``, ``regulatory_advice``,
  ``regulatory_classification_claim``, ``waste_tracking_feed`` and
  ``external_calls``.
- Lifecycle: initial ``draft``; only legal linear transitions ``draft ->
  dispatched``, ``dispatched -> received`` and ``received -> closed`` are
  allowed; closed is terminal. ``update_status(tenant_id, manifest_id,
  status, *, actor=None, at=None)`` plus convenience wrappers
  ``dispatch_manifest``, ``receive_manifest`` and ``close_manifest`` validate
  target status/actor/time, increment revision, update updated/status-change/
  dispatched/received/closed metadata and append one ``status_changed`` event
  atomically. Same-status or any other transition raises
  ``WasteManifestStateError('Invalid waste manifest status transition')``
  status 409 with no mutation; missing/foreign ids raise generic
  ``WasteManifestNotFoundError('Waste manifest not found')`` status 404.
  SQLite triggers reject DELETE and every UPDATE except legal linear status
  transitions preserving all identity/labels/quantity/unit/transporter/created
  fields and incrementing revision by exactly one; event rows reject UPDATE/
  DELETE.
- Deterministic queries/history: ``get_manifest(tenant_id, manifest_id)``
  returns public record or None foreign/missing. ``list_manifests(tenant_id,
  *, status=None, waste_category_label=None, unit=None, transporter_label=None,
  limit=200, offset=0)`` returns ``{'items','count'}`` ordered ``created_at
  DESC, manifest_id ASC`` with validated optional status/label/unit filters
  and strict bounded pagination. ``status_summary(tenant_id)`` returns
  deterministic ``{'tenant_id','total','draft','dispatched','received',
  'closed'}`` counts. ``list_events(tenant_id, *, manifest_id=None,
  action=None, limit=200, offset=0)`` (aliases ``list_history``/
  ``list_audit``) returns chronological own-tenant append-only audit events
  with fixed keys ``event_id``, ``tenant_id``, ``manifest_id``, ``action``,
  ``actor``, ``at``, ``detail`` (structural created/transition summary only,
  no raw input echo).
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/statuses may exist independently across tenants; foreign/
  missing reads return None/empty/not-found generically. All validation/
  sensitive/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free status/code messages and never echo raw inputs/labels/ids/
  paths. No network, email, buyer/supplier/regulator contact, GPS/telematics,
  regulatory advice/classification, live feed, provider, deployment or
  external call occurs; synthetic data only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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

MANIFESTS_TABLE = 'pilot_waste_manifests'
EVENTS_TABLE = 'pilot_waste_manifest_events'
MANIFEST_ID_PREFIX = 'wmf_'
MANIFEST_ID_PATTERN = r'^wmf_[0-9a-f]{24}$'
STATUSES = ('draft', 'dispatched', 'received', 'closed')
LEGAL_TRANSITIONS = {
    'draft': ('dispatched',),
    'dispatched': ('received',),
    'received': ('closed',),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
UNITS = ('kg', 'tonne', 'litre', 'm3', 'item')
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_QUANTITY = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_MANIFESTS_PER_TENANT = 5000
HARD_MAX_MANIFESTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_MANIFEST_ID_RE = re.compile(MANIFEST_ID_PATTERN)
_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_waste_manifests (
    tenant_id TEXT NOT NULL,
    manifest_id TEXT NOT NULL,
    waste_category_label TEXT NOT NULL,
    waste_category_key TEXT NOT NULL,
    quantity TEXT NOT NULL,
    unit TEXT NOT NULL CHECK(unit IN ('kg','tonne','litre','m3','item')),
    transporter_label TEXT NOT NULL,
    transporter_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','dispatched','received','closed')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    dispatched_at TEXT,
    received_at TEXT,
    closed_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, manifest_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_waste_manifests_tenant_created
    ON pilot_waste_manifests(tenant_id, created_at DESC, manifest_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_waste_manifests_tenant_status
    ON pilot_waste_manifests(tenant_id, status);
CREATE TABLE IF NOT EXISTS pilot_waste_manifest_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    manifest_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_waste_manifest_events_tenant
    ON pilot_waste_manifest_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_waste_manifests_no_delete
    BEFORE DELETE ON pilot_waste_manifests
    BEGIN SELECT RAISE(ABORT, 'pilot waste manifests are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_waste_manifests_immutable
    BEFORE UPDATE ON pilot_waste_manifests
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.manifest_id IS NOT OLD.manifest_id
      OR NEW.waste_category_label IS NOT OLD.waste_category_label
      OR NEW.waste_category_key IS NOT OLD.waste_category_key
      OR NEW.quantity IS NOT OLD.quantity
      OR NEW.unit IS NOT OLD.unit
      OR NEW.transporter_label IS NOT OLD.transporter_label
      OR NEW.transporter_key IS NOT OLD.transporter_key
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.status IS OLD.status
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot waste manifest immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_waste_manifests_status_transition
    BEFORE UPDATE OF status ON pilot_waste_manifests
    WHEN NOT (
        (OLD.status = 'draft' AND NEW.status = 'dispatched')
        OR (OLD.status = 'dispatched' AND NEW.status = 'received')
        OR (OLD.status = 'received' AND NEW.status = 'closed')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot waste manifest invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_waste_manifest_events_no_update
    BEFORE UPDATE ON pilot_waste_manifest_events
    BEGIN SELECT RAISE(ABORT, 'pilot waste manifest events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_waste_manifest_events_no_delete
    BEFORE DELETE ON pilot_waste_manifest_events
    BEGIN SELECT RAISE(ABORT, 'pilot waste manifest events are append-only'); END;
"""


class WasteManifestError(ValueError):
    """Fixed, secret-free waste manifest registry error base."""

    status = 400
    code = 'waste_manifest_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class WasteManifestValidationError(WasteManifestError):
    status = 422
    code = 'waste_manifest_validation_error'


class WasteManifestSensitiveError(WasteManifestValidationError):
    code = 'waste_manifest_sensitive_error'


class WasteManifestNotFoundError(WasteManifestError):
    status = 404
    code = 'waste_manifest_not_found'


class WasteManifestConflictError(WasteManifestError):
    status = 409
    code = 'waste_manifest_conflict'


class WasteManifestStateError(WasteManifestError):
    status = 409
    code = 'waste_manifest_state_error'


class WasteManifestLimitError(WasteManifestError):
    status = 409
    code = 'waste_manifest_limit_reached'


class WasteManifestStorageError(WasteManifestError):
    status = 503
    code = 'waste_manifest_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(
        _SECRET_TEXT.search(value)
        or _EMAIL_RE.search(value)
        or _PHONE_RE.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise WasteManifestValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise WasteManifestSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise WasteManifestValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise WasteManifestValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise WasteManifestValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise WasteManifestValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise WasteManifestSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise WasteManifestValidationError(label + ' is invalid')
    return cleaned, key


def _clean_manifest_id(value):
    if (not isinstance(value, str)
            or _MANIFEST_ID_RE.fullmatch(value) is None):
        raise WasteManifestValidationError('manifest_id is invalid')
    return value


def _clean_unit(value):
    if not isinstance(value, str) or value not in UNITS:
        raise WasteManifestValidationError(
            'unit must be one of: ' + ', '.join(UNITS))
    return value


def _canonical_quantity(value):
    if isinstance(value, bool) or value is None:
        raise WasteManifestValidationError(
            'quantity must be a positive bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise WasteManifestValidationError(
                'quantity must be a finite positive bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        if not value or value != value.strip() or len(value) > 80:
            raise WasteManifestValidationError(
                'quantity must be a plain positive bounded decimal string')
        if _DECIMAL_RE.fullmatch(value) is None:
            raise WasteManifestValidationError(
                'quantity must be a plain positive bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise WasteManifestValidationError(
                'quantity must be a plain positive bounded decimal string'
            ) from None
    else:
        raise WasteManifestValidationError(
            'quantity must be a positive bounded decimal')
    if not parsed.is_finite():
        raise WasteManifestValidationError(
            'quantity must be a finite positive bounded decimal')
    if parsed <= 0:
        raise WasteManifestValidationError(
            'quantity must be a positive bounded decimal')
    if parsed > MAX_QUANTITY:
        raise WasteManifestValidationError(
            'quantity exceeds the configured bound')
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    if '.' in text and len(text.split('.', 1)[1]) > MAX_DECIMAL_PLACES:
        raise WasteManifestValidationError(
            'quantity has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise WasteManifestValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise WasteManifestValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise WasteManifestValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise WasteManifestValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise WasteManifestValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise WasteManifestValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise WasteManifestValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise WasteManifestValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise WasteManifestValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WasteManifestValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise WasteManifestValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise WasteManifestValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise WasteManifestValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise WasteManifestValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise WasteManifestValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotWasteManifestRegistry:
    """Private SQLite-backed tenant waste manifest registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_manifests_per_tenant=(
                     DEFAULT_MAX_MANIFESTS_PER_TENANT)):
        if now is not None and not callable(now):
            raise WasteManifestValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise WasteManifestValidationError('id_generator must be callable')
        if (type(max_manifests_per_tenant) is not int
                or not 1 <= max_manifests_per_tenant
                <= HARD_MAX_MANIFESTS_PER_TENANT):
            raise WasteManifestValidationError(
                'max_manifests_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_MANIFESTS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_manifests_per_tenant = max_manifests_per_tenant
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
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable') from None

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
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable')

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
            raise WasteManifestValidationError(
                'Waste manifest registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Waste manifest registry clock is invalid')
        except WasteManifestValidationError:
            raise WasteManifestValidationError(
                'Waste manifest registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = MANIFEST_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(MANIFEST_ID_PREFIX)
                except Exception:
                    raise WasteManifestValidationError(
                        'Waste manifest id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _MANIFEST_ID_RE.fullmatch(candidate) is None):
                    raise WasteManifestValidationError(
                        'Waste manifest id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_waste_manifests'
                ' WHERE tenant_id=? AND manifest_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise WasteManifestStorageError(
            'Could not allocate waste manifest id')

    def _fetch_locked(self, tenant_id, manifest_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_waste_manifests'
                ' WHERE tenant_id=? AND manifest_id=?',
                (tenant_id, manifest_id)).fetchone()
        except sqlite3.Error:
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable') from None

    @staticmethod
    def _public(row):
        status = row['status']
        return {
            'manifest_id': row['manifest_id'],
            'tenant_id': row['tenant_id'],
            'waste_category_label': row['waste_category_label'],
            'quantity': row['quantity'],
            'unit': row['unit'],
            'transporter_label': row['transporter_label'],
            'status': status,
            'is_draft': status == 'draft',
            'is_dispatched': status == 'dispatched',
            'is_received': status == 'received',
            'is_closed': status == 'closed',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'dispatched_at': row['dispatched_at'],
            'received_at': row['received_at'],
            'closed_at': row['closed_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'regulatory_advice': False,
            'regulatory_classification_claim': False,
            'waste_tracking_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'manifest_id': row['manifest_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, manifest_id, action, actor,
                             at, detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_waste_manifest_events('
                'tenant_id, manifest_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, manifest_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise WasteManifestStorageError(
                'Waste manifest registry storage unavailable') from None

    def create_manifest(
            self, tenant_id, *, waste_category_label, quantity, unit,
            transporter_label, actor=None, at=None, manifest_id=None,
            **extra):
        """Create one caller-supplied synthetic draft waste manifest."""
        if extra:
            raise WasteManifestValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        category_display, category_key = _clean_label(
            waste_category_label, 'waste_category_label')
        quantity_text = _canonical_quantity(quantity)
        unit = _clean_unit(unit)
        transporter_display, transporter_key = _clean_label(
            transporter_label, 'transporter_label')
        actor = _clean_actor(actor)
        if manifest_id is not None:
            manifest_id = _clean_manifest_id(manifest_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_waste_manifests'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_manifests_per_tenant:
                    raise WasteManifestLimitError(
                        'Waste manifest limit reached for this tenant')
                if manifest_id is None:
                    mid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, manifest_id) is not None:
                        raise WasteManifestConflictError(
                            'Waste manifest id already exists')
                    mid = manifest_id
                self._db.execute(
                    'INSERT INTO pilot_waste_manifests('
                    'tenant_id, manifest_id, waste_category_label,'
                    ' waste_category_key, quantity, unit, transporter_label,'
                    ' transporter_key, status, created_at, created_by,'
                    ' updated_at, updated_by, status_changed_at,'
                    ' dispatched_at, received_at, closed_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,NULL,NULL,NULL,1)",
                    (tenant_id, mid, category_display, category_key,
                     quantity_text, unit, transporter_display,
                     transporter_key, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, mid, 'created', actor, stamp, {
                        'waste_category_label': category_display,
                        'quantity': quantity_text,
                        'unit': unit,
                        'transporter_label': transporter_display,
                        'status': 'draft',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'regulatory_advice': False,
                        'regulatory_classification_claim': False,
                        'waste_tracking_feed': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, mid)
                self._db.commit()
            except WasteManifestError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable') from None
            if row is None:
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable')
            return self._public(row)

    def get_manifest(self, tenant_id, manifest_id):
        """Return one own-tenant public manifest or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        manifest_id = _clean_manifest_id(manifest_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, manifest_id)
            return None if row is None else self._public(row)

    def update_status(self, tenant_id, manifest_id, status, *,
                      actor=None, at=None):
        """Apply one legal linear lifecycle transition and append an event."""
        tenant_id = _clean_tenant_id(tenant_id)
        manifest_id = _clean_manifest_id(manifest_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, manifest_id)
                if row is None:
                    raise WasteManifestNotFoundError(
                        'Waste manifest not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise WasteManifestStateError(
                        'Invalid waste manifest status transition')
                revision = int(row['revision']) + 1
                dispatched_at = (
                    stamp if new_status == 'dispatched'
                    else row['dispatched_at'])
                received_at = (
                    stamp if new_status == 'received'
                    else row['received_at'])
                closed_at = (
                    stamp if new_status == 'closed'
                    else row['closed_at'])
                self._db.execute(
                    'UPDATE pilot_waste_manifests SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' dispatched_at=?, received_at=?, closed_at=?'
                    ' WHERE tenant_id=? AND manifest_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp, dispatched_at,
                     received_at, closed_at, tenant_id, manifest_id,
                     old_status))
                self._append_event_locked(
                    tenant_id, manifest_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, manifest_id)
                self._db.commit()
            except WasteManifestError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable') from None
            if row is None:
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable')
            return self._public(row)

    def dispatch_manifest(self, tenant_id, manifest_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, manifest_id, 'dispatched', actor=actor, at=at)

    def receive_manifest(self, tenant_id, manifest_id, *, actor=None,
                         at=None):
        return self.update_status(
            tenant_id, manifest_id, 'received', actor=actor, at=at)

    def close_manifest(self, tenant_id, manifest_id, *, actor=None,
                       at=None):
        return self.update_status(
            tenant_id, manifest_id, 'closed', actor=actor, at=at)

    def list_manifests(
            self, tenant_id, *, status=None, waste_category_label=None,
            unit=None, transporter_label=None, limit=DEFAULT_LIST_LIMIT,
            offset=0):
        """List own-tenant waste manifests deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        category_key = None
        if waste_category_label is not None:
            _display, category_key = _clean_label(
                waste_category_label, 'waste_category_label')
        if unit is not None:
            unit = _clean_unit(unit)
        transporter_key = None
        if transporter_label is not None:
            _display, transporter_key = _clean_label(
                transporter_label, 'transporter_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if category_key is not None:
            clauses.append('waste_category_key=?')
            params.append(category_key)
        if unit is not None:
            clauses.append('unit=?')
            params.append(unit)
        if transporter_key is not None:
            clauses.append('transporter_key=?')
            params.append(transporter_key)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_waste_manifests WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, manifest_id ASC'
            ' LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def status_summary(self, tenant_id):
        """Return deterministic own-tenant lifecycle counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT status, COUNT(*) FROM pilot_waste_manifests'
                    ' WHERE tenant_id=? GROUP BY status', (tenant_id,)
                ).fetchall()
            except sqlite3.Error:
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable') from None
            counts = {name: 0 for name in STATUSES}
            for row in rows:
                if row[0] in counts:
                    counts[row[0]] = int(row[1])
            return {
                'tenant_id': tenant_id,
                'total': sum(counts.values()),
                'draft': counts['draft'],
                'dispatched': counts['dispatched'],
                'received': counts['received'],
                'closed': counts['closed'],
            }

    def list_events(self, tenant_id, *, manifest_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only manifest history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if manifest_id is not None:
            clauses.append('manifest_id=?')
            params.append(_clean_manifest_id(manifest_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_waste_manifest_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise WasteManifestStorageError(
                    'Waste manifest registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotWasteManifestStore = PilotWasteManifestRegistry
WasteManifestRegistry = PilotWasteManifestRegistry
WasteManifestStore = PilotWasteManifestRegistry

__all__ = [
    'MANIFESTS_TABLE',
    'EVENTS_TABLE',
    'MANIFEST_ID_PREFIX',
    'MANIFEST_ID_PATTERN',
    'STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'UNITS',
    'RECORD_SOURCE',
    'MAX_QUANTITY',
    'MAX_DECIMAL_PLACES',
    'DEFAULT_MAX_MANIFESTS_PER_TENANT',
    'HARD_MAX_MANIFESTS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'WasteManifestError',
    'WasteManifestValidationError',
    'WasteManifestSensitiveError',
    'WasteManifestNotFoundError',
    'WasteManifestConflictError',
    'WasteManifestStateError',
    'WasteManifestLimitError',
    'WasteManifestStorageError',
    'PilotWasteManifestRegistry',
    'PilotWasteManifestStore',
    'WasteManifestRegistry',
    'WasteManifestStore',
]

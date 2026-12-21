"""Tenant-scoped pilot fuel supplier registry backend (A351, stdlib only).

Audit of existing tenant/site/fuel/delivery/contact code before this module
(2026-12-21):
- ``pilot_site_registry.py`` (A346) stores tenant-scoped *site* metadata
  (name, single region, IANA timezone, storage tank capacity, reserve floor,
  active/decommissioned lifecycle, append-only events). It is a site inventory,
  not a fuel supplier directory with supplier names, service-area coverage
  lists, role-label-only contact metadata, daily delivery capacity or
  active/suspended lifecycle.
- ``pilot_delivery_confirmations.py`` (A347) stores tenant/site scheduled
  delivery expectations and explicit confirmed-litre/variance/timing records;
  ``fuel_ingestion.py`` and ``pilot_options.py`` compute single-reading runway
  and options with a confirmed-delivery rule. None stores supplier identities,
  service areas, contact role labels or supplier capacity/lifecycle.
- ``pilot_data_residency.py`` (A334) is a tenant data-residency policy
  registry; ``pilot_data.py`` derives implicit site ids from readings;
  ``mining_domain.py``/``mining_monitor.py`` contain fixed fictional demo
  supplier placeholders ("Fictional coastal fuel supplier") with no tenant
  scoping, registry, capacity, contact roles or lifecycle; ``mining_claims.py``
  is claim-wording classification only.
- ``pilot_tenant_provisioning.py`` (A296), ``pilot_onboarding_progress.py``
  (A332), ``pilot_access_reviews.py`` (A348), ``pilot_sla_policy.py`` (A349),
  ``pilot_fuel_thresholds.py`` (A345) and unrelated delivery/webhook/outbox
  modules cover other domains. No tenant-scoped fuel supplier registry
  capability was found, so this module adds ONE standalone backend module +
  tests without editing ``mining_server.py``, ``scripts/atlasiq`` or any other
  lane's files.

Public contract (stdlib only; synthetic/local use):
- Constants: ``SUPPLIER_ID_PREFIX='sup_'``,
  ``LIFECYCLE_STATES=('active','suspended')``,
  ``EVENT_ACTIONS=('created','updated','suspended','reactivated')``,
  ``EXAMPLE_SERVICE_AREA_ALLOWLIST=('example-region-alpha',
  'example-region-beta','example-region-gamma')``,
  ``CONTACT_ROLE_LABELS=('operations','dispatch','logistics','emergency',
  'scheduling','management','billing','other')``,
  ``DEFAULT_MAX_SUPPLIERS_PER_TENANT=500``,
  ``HARD_MAX_SUPPLIERS_PER_TENANT=1000``.
- ``PilotSupplierRegistry(path, *, allowed_service_areas=None,
  allowlist_label=None, now=None, id_generator=None,
  max_suppliers_per_tenant=500)`` (aliases ``SupplierRegistry``,
  ``FuelSupplierRegistry``) persists tables
  ``pilot_supplier_registry_suppliers`` and append-only
  ``pilot_supplier_registry_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path for
  future wiring so existing backup sets include both tables without a new
  database file. Supplier ids are generated ``sup_<24 lowercase hex>`` by
  default or via optional ``id_generator(prefix)``; identity is scoped by
  ``(tenant_id, supplier_id)`` and the same id/name may exist independently in
  another tenant. No credential, contact-detail, email, phone, address,
  pricing or free-text note columns exist.
- Service-area allowlist: configurable normalized lowercase identifiers
  (``^[a-z][a-z0-9_-]{0,63}$``), unique, non-empty and bounded. When omitted,
  the store uses clearly labelled synthetic example-only labels
  ``EXAMPLE_SERVICE_AREA_ALLOWLIST``; every public record carries
  ``service_area_allowlist_example_only``, label and notice metadata so no
  real geography, coverage commitment or legal conclusion is invented. Custom
  allowlists require a valid ``allowlist_label`` (cannot claim example-only)
  and carry a caller-configured notice. Malformed or non-allowlisted service
  areas raise fixed secret-free errors.
- Contact roles: each supplier stores a non-empty unique sorted subset of the
  fixed ``CONTACT_ROLE_LABELS`` allowlist (``operations``, ``dispatch``,
  ``logistics``, ``emergency``, ``scheduling``, ``management``, ``billing``,
  ``other``). These are *role labels only*: callers cannot store contact names,
  email addresses, phone numbers, postal addresses or free-form contact text;
  unknown/extra keyword fields (including email/phone/contact fields) and
  non-role values are rejected with fixed secret-free errors, and public
  records carry ``contact_details_stored=False``. Synthetic tests only; no
  real supplier details, buyer/supplier contact or sending occurs.
- ``create_supplier(tenant_id, *, name, service_areas, contact_roles,
  capacity_litres_per_day, actor=None, at=None)`` validates clean bounded
  tenant, a non-empty bounded UTF-8/control-free/secret-free supplier name
  (uniqueness per tenant uses NFKC/whitespace/casefold keying while preserving
  the trimmed display name), non-empty unique allowlisted sorted service
  areas, non-empty unique allowlisted sorted contact roles, finite positive
  ``capacity_litres_per_day`` (bounded numeric policy input only; no price,
  cost, lead-time or availability commitment), and actor (default ``system``;
  secret-like actor text stored ``[REDACTED]``). Creates an ``active``
  supplier at UTC revision 1 using the injected clock or explicit aware ``at``,
  enforces per-tenant supplier count bound (configurable 1..1000), checks
  duplicate tenant name/id atomically, and appends a ``created`` audit event;
  conflict/limit/validation failures write neither supplier nor event.
- ``update_supplier(tenant_id, supplier_id, *, actor=None, name=_UNSET,
  service_areas=_UNSET, contact_roles=_UNSET,
  capacity_litres_per_day=_UNSET, reason=None, at=None)`` performs a partial
  metadata update on an own-tenant supplier (active or suspended), requires at
  least one actual changed field, enforces tenant name uniqueness excluding the
  supplier itself, increments revision, records updated_by/at, and appends an
  ``updated`` event with safe from/to changes, optional bounded secret-free
  reason and revision. No-op/exact-same input raises a fixed validation error
  and mutates nothing.
- ``suspend_supplier(tenant_id, supplier_id, *, actor=None, reason=None,
  at=None)`` transitions own-tenant ``active`` -> ``suspended`` (repeat raises
  ``SupplierStateError('Supplier is already suspended')``), increments
  revision and appends a ``suspended`` event. ``reactivate_supplier(...)``
  transitions ``suspended`` -> ``active`` (repeat raises
  ``SupplierStateError('Supplier is already active')``), increments revision
  and appends a ``reactivated`` event. Missing/foreign supplier ids raise the
  same generic ``SupplierNotFoundError('Supplier not found')`` and never
  mutate. Records are retained (no delete method); SQLite triggers reject
  supplier DELETE, immutable identity/created_at/revision-decrease updates,
  illegal lifecycle transitions and any UPDATE/DELETE of append-only events.
- Reads are tenant-filtered: ``get_supplier(tenant_id, supplier_id)`` returns
  the public own-tenant record or ``None`` for missing/foreign ids;
  ``list_suppliers(tenant_id, *, status=None, service_area=None, limit=200,
  offset=0)`` returns own-tenant records sorted deterministically by name key
  then supplier id with optional validated lifecycle/service-area filters and
  strict bounded pagination. ``list_history``/``list_audit(tenant_id,
  supplier_id=None, *, action=None, limit=200, offset=0)`` return own-tenant
  append-only audit rows chronologically with optional supplier/action
  filters and strict pagination. Public supplier fields include tenant/
  supplier ids, name, service areas, contact role labels, capacity, status and
  is_active/is_suspended booleans, revision, created/updated/suspended/
  reactivated metadata, allowlist honesty metadata,
  ``contact_details_stored=False`` and ``external_calls=0``. All values are
  strict JSON safe; validation/secret/scope/conflict/state/limit/notfound/
  storage errors are fixed secret-free messages with status/code attributes
  and never echo raw invalid inputs, secrets, contact strings or paths.
- No network, email, phone/SMS, webhook, provider, buyer contact, deployment,
  background-thread or external action occurs. Capacity/allowlist inputs are
  configurable synthetic policy metadata only; no pricing, customer
  commitment, supplier availability guarantee or invented supplier details are
  stored. Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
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

SUPPLIERS_TABLE = 'pilot_supplier_registry_suppliers'
EVENTS_TABLE = 'pilot_supplier_registry_events'
SUPPLIER_ID_PREFIX = 'sup_'
SUPPLIER_ID_PATTERN = r'^sup_[0-9a-f]{24}$'
_SUPPLIER_ID_RE = re.compile(SUPPLIER_ID_PATTERN)
LIFECYCLE_STATES = ('active', 'suspended')
EVENT_ACTIONS = ('created', 'updated', 'suspended', 'reactivated')
CONTACT_ROLE_LABELS = (
    'operations', 'dispatch', 'logistics', 'emergency', 'scheduling',
    'management', 'billing', 'other',
)
EXAMPLE_SERVICE_AREA_ALLOWLIST = (
    'example-region-alpha',
    'example-region-beta',
    'example-region-gamma',
)
EXAMPLE_ALLOWLIST_LABEL = 'example-only-not-a-customer-commitment'
EXAMPLE_ALLOWLIST_NOTICE = (
    'Synthetic example service-area labels only; not real regions, customer '
    'commitments, or coverage guarantees.'
)
CUSTOM_ALLOWLIST_NOTICE = (
    'Caller-configured allowlist; verify real service-area coverage separately.'
)
DEFAULT_MAX_SUPPLIERS_PER_TENANT = 500
HARD_MAX_SUPPLIERS_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_SUPPLIER_ID_LENGTH = 64
MAX_NAME_CHARS = 160
MAX_SERVICE_AREA_LENGTH = 64
MAX_ALLOWLIST_SIZE = 64
MAX_SERVICE_AREAS = 32
MAX_CONTACT_ROLES = len(CONTACT_ROLE_LABELS)
MAX_ALLOWLIST_LABEL_CHARS = 100
MAX_CAPACITY_LITRES_PER_DAY = 1_000_000_000_000.0
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
_SERVICE_AREA_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
_CONTACT_ROLE_SET = frozenset(CONTACT_ROLE_LABELS)
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SUPPLIERS_TABLE} (
    tenant_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    service_areas TEXT NOT NULL,
    contact_roles TEXT NOT NULL,
    capacity_litres_per_day REAL NOT NULL CHECK(capacity_litres_per_day > 0),
    status TEXT NOT NULL CHECK(status IN ('active','suspended')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    suspended_by TEXT,
    suspended_at TEXT,
    reactivated_by TEXT,
    reactivated_at TEXT,
    PRIMARY KEY(tenant_id, supplier_id),
    UNIQUE(tenant_id, name_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_registry_tenant
    ON {SUPPLIERS_TABLE}(tenant_id, name_key, supplier_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','updated','suspended','reactivated')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_supplier_registry_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_registry_suppliers_no_delete
    BEFORE DELETE ON {SUPPLIERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier registry records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_registry_suppliers_immutable
    BEFORE UPDATE ON {SUPPLIERS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.supplier_id IS NOT OLD.supplier_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot supplier registry immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_registry_suppliers_transition
    BEFORE UPDATE OF status ON {SUPPLIERS_TABLE}
    WHEN NOT ((OLD.status = 'active' AND NEW.status = 'suspended')
              OR (OLD.status = 'suspended' AND NEW.status = 'active'))
    BEGIN SELECT RAISE(ABORT, 'pilot supplier registry invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_registry_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier registry events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_supplier_registry_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot supplier registry events are append-only'); END;
"""

_UNSET = object()


class SupplierRegistryError(ValueError):
    """Fixed, secret-free supplier-registry error base."""

    status = 400
    code = 'supplier_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SupplierValidationError(SupplierRegistryError):
    status = 422
    code = 'supplier_validation_error'


class SupplierSecretError(SupplierValidationError):
    code = 'supplier_secret_error'


class SupplierServiceAreaNotAllowedError(SupplierValidationError):
    code = 'supplier_service_area_not_allowed'


class SupplierNotFoundError(SupplierRegistryError):
    status = 404
    code = 'supplier_not_found'


class SupplierConflictError(SupplierRegistryError):
    status = 409
    code = 'supplier_conflict'


class SupplierStateError(SupplierRegistryError):
    status = 409
    code = 'supplier_state_error'


class SupplierLimitError(SupplierRegistryError):
    status = 409
    code = 'supplier_limit_reached'


class SupplierStorageError(SupplierRegistryError):
    status = 503
    code = 'supplier_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise SupplierValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_supplier_id(supplier_id):
    if (not isinstance(supplier_id, str) or not supplier_id
            or len(supplier_id) > MAX_SUPPLIER_ID_LENGTH
            or supplier_id != supplier_id.strip()
            or _has_control(supplier_id)
            or _SUPPLIER_ID_RE.fullmatch(supplier_id) is None):
        raise SupplierValidationError('Supplier id is invalid')
    return supplier_id


def _clean_name(name):
    if not isinstance(name, str) or not name.strip():
        raise SupplierValidationError('Supplier name is required')
    if not _valid_utf8(name) or _has_control(name):
        raise SupplierValidationError('Supplier name is invalid')
    cleaned = name.strip()
    if not cleaned or len(cleaned) > MAX_NAME_CHARS:
        raise SupplierValidationError(
            f'Supplier name must be at most {MAX_NAME_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise SupplierSecretError(
            'Supplier name must not contain secret-like values')
    name_key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not name_key:
        raise SupplierValidationError('Supplier name is required')
    return cleaned, name_key


def _normalise_service_area(service_area):
    if not isinstance(service_area, str):
        raise SupplierValidationError('Service area is malformed')
    if not _valid_utf8(service_area) or _has_control(service_area):
        raise SupplierValidationError('Service area is malformed')
    cleaned = service_area.strip().lower()
    if (not cleaned or len(cleaned) > MAX_SERVICE_AREA_LENGTH
            or _SERVICE_AREA_RE.fullmatch(cleaned) is None):
        raise SupplierValidationError('Service area is malformed')
    return cleaned


def _clean_allowlist(allowed_service_areas):
    if isinstance(allowed_service_areas,
                  (str, bytes, bytearray, Mapping)):
        raise SupplierValidationError(
            'allowed_service_areas must be a non-empty list of service areas')
    try:
        values = list(allowed_service_areas)
    except TypeError:
        raise SupplierValidationError(
            'allowed_service_areas must be a non-empty list of service areas'
        ) from None
    if not values:
        raise SupplierValidationError(
            'allowed_service_areas must not be empty')
    if len(values) > MAX_ALLOWLIST_SIZE:
        raise SupplierValidationError(
            'allowed_service_areas must contain at most '
            f'{MAX_ALLOWLIST_SIZE} service areas')
    cleaned = []
    seen = set()
    for value in values:
        area = _normalise_service_area(value)
        if area in seen:
            raise SupplierValidationError(
                'allowed_service_areas must be unique')
        seen.add(area)
        cleaned.append(area)
    return tuple(sorted(cleaned))


def _clean_allowlist_label(label, default):
    if label is None:
        return default
    if (not isinstance(label, str) or not label.strip()
            or not _valid_utf8(label)):
        raise SupplierValidationError('Allowlist label is invalid')
    cleaned = label.strip()
    if (len(cleaned) > MAX_ALLOWLIST_LABEL_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise SupplierValidationError('Allowlist label is invalid')
    return cleaned


def _clean_service_areas(service_areas, allowed_set):
    if isinstance(service_areas, (str, bytes, bytearray, Mapping)):
        raise SupplierValidationError(
            'service_areas must be a non-empty list of service areas')
    try:
        values = list(service_areas)
    except TypeError:
        raise SupplierValidationError(
            'service_areas must be a non-empty list of service areas') from None
    if not values:
        raise SupplierValidationError('service_areas must not be empty')
    if len(values) > MAX_SERVICE_AREAS:
        raise SupplierValidationError(
            f'service_areas must contain at most {MAX_SERVICE_AREAS} areas')
    cleaned = []
    seen = set()
    for value in values:
        area = _normalise_service_area(value)
        if area not in allowed_set:
            raise SupplierServiceAreaNotAllowedError(
                'Service area is not in the configured allowlist')
        if area in seen:
            raise SupplierValidationError('service_areas must be unique')
        seen.add(area)
        cleaned.append(area)
    return tuple(sorted(cleaned))


def _clean_contact_roles(contact_roles):
    if isinstance(contact_roles, (str, bytes, bytearray, Mapping)):
        raise SupplierValidationError(
            'contact_roles must be a non-empty list of role labels')
    try:
        values = list(contact_roles)
    except TypeError:
        raise SupplierValidationError(
            'contact_roles must be a non-empty list of role labels') from None
    if not values:
        raise SupplierValidationError('contact_roles must not be empty')
    if len(values) > MAX_CONTACT_ROLES:
        raise SupplierValidationError(
            f'contact_roles must contain at most {MAX_CONTACT_ROLES} labels')
    cleaned = []
    seen = set()
    for value in values:
        if not isinstance(value, str) or _has_control(value):
            raise SupplierValidationError(
                'Contact role is not in the configured allowlist')
        role = value.strip().lower()
        if role not in _CONTACT_ROLE_SET:
            raise SupplierValidationError(
                'Contact role is not in the configured allowlist')
        if role in seen:
            raise SupplierValidationError('contact_roles must be unique')
        seen.add(role)
        cleaned.append(role)
    return tuple(sorted(cleaned))


def _finite_capacity(value):
    message = 'capacity_litres_per_day must be a positive finite number'
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SupplierValidationError(message)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SupplierValidationError(message) from None
    if (not math.isfinite(number) or number <= 0
            or number > MAX_CAPACITY_LITRES_PER_DAY):
        raise SupplierValidationError(message)
    return number


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SupplierValidationError('Actor is invalid')
    if not _valid_utf8(actor):
        raise SupplierValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise SupplierValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise SupplierValidationError('Reason is invalid')
    if not _valid_utf8(reason) or _has_control(reason):
        raise SupplierValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise SupplierValidationError('Reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SupplierValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SupplierValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SupplierValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SupplierValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SupplierValidationError(label) from None
    else:
        raise SupplierValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SupplierValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _json_number(value):
    number = float(value)
    if number == 0:
        return 0
    if number.is_integer():
        return int(number)
    return number


class PilotSupplierRegistry:
    """Private SQLite-backed tenant-scoped fuel supplier registry + history."""

    def __init__(self, path, *, allowed_service_areas=None,
                 allowlist_label=None, now=None, id_generator=None,
                 max_suppliers_per_tenant=DEFAULT_MAX_SUPPLIERS_PER_TENANT):
        if (type(max_suppliers_per_tenant) is not int
                or not 1 <= max_suppliers_per_tenant
                <= HARD_MAX_SUPPLIERS_PER_TENANT):
            raise SupplierValidationError(
                'max_suppliers_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SUPPLIERS_PER_TENANT}')
        if now is not None and not callable(now):
            raise SupplierValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SupplierValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_suppliers_per_tenant = max_suppliers_per_tenant
        if allowed_service_areas is None:
            self._allowed_service_areas = _clean_allowlist(
                EXAMPLE_SERVICE_AREA_ALLOWLIST)
        else:
            self._allowed_service_areas = _clean_allowlist(
                allowed_service_areas)
        self.allowlist_is_example = (
            self._allowed_service_areas
            == tuple(sorted(EXAMPLE_SERVICE_AREA_ALLOWLIST)))
        if self.allowlist_is_example:
            if allowlist_label is not None:
                _clean_allowlist_label(allowlist_label, 'caller-configured')
            self.allowlist_label = EXAMPLE_ALLOWLIST_LABEL
            self.allowlist_notice = EXAMPLE_ALLOWLIST_NOTICE
        else:
            self.allowlist_label = _clean_allowlist_label(
                allowlist_label, 'caller-configured')
            if self.allowlist_label == EXAMPLE_ALLOWLIST_LABEL:
                raise SupplierValidationError('Allowlist label is invalid')
            self.allowlist_notice = CUSTOM_ALLOWLIST_NOTICE
        self._allowed_set = frozenset(self._allowed_service_areas)
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise SupplierStorageError(
                'Supplier registry storage unavailable') from None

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
            raise SupplierStorageError('Supplier registry storage is closed')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    @property
    def allowed_service_areas(self):
        """Configured service-area allowlist (sorted canonical tuple copy)."""
        return tuple(self._allowed_service_areas)

    @property
    def contact_role_labels(self):
        """Fixed role-label allowlist (no contact details are supported)."""
        return tuple(CONTACT_ROLE_LABELS)

    def validate_service_area(self, service_area):
        """Validate service-area syntax and configured allowlist membership."""
        cleaned = _normalise_service_area(service_area)
        if cleaned not in self._allowed_set:
            raise SupplierServiceAreaNotAllowedError(
                'Service area is not in the configured allowlist')
        return cleaned

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise SupplierValidationError(
                'Supplier registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Supplier registry clock is invalid')
        except SupplierValidationError:
            raise SupplierValidationError(
                'Supplier registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = SUPPLIER_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(SUPPLIER_ID_PREFIX)
                except Exception:
                    raise SupplierValidationError(
                        'Supplier id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _SUPPLIER_ID_RE.fullmatch(candidate) is None):
                    raise SupplierValidationError(
                        'Supplier id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {SUPPLIERS_TABLE}'
                ' WHERE tenant_id=? AND supplier_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise SupplierStorageError('Could not allocate supplier id')

    @staticmethod
    def _json_list(raw):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            raise SupplierStorageError(
                'Supplier registry storage unavailable') from None
        if (not isinstance(value, list)
                or not all(isinstance(item, str) for item in value)):
            raise SupplierStorageError(
                'Supplier registry storage unavailable')
        return value

    def _public_supplier(self, row):
        service_areas = self._json_list(row['service_areas'])
        contact_roles = self._json_list(row['contact_roles'])
        return {
            'tenant_id': row['tenant_id'],
            'supplier_id': row['supplier_id'],
            'name': row['name'],
            'service_areas': service_areas,
            'contact_roles': contact_roles,
            'capacity_litres_per_day': _json_number(
                row['capacity_litres_per_day']),
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_suspended': row['status'] == 'suspended',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'suspended_by': row['suspended_by'],
            'suspended_at': row['suspended_at'],
            'reactivated_by': row['reactivated_by'],
            'reactivated_at': row['reactivated_at'],
            'service_area_allowlist_example_only': self.allowlist_is_example,
            'service_area_allowlist_label': self.allowlist_label,
            'service_area_allowlist_notice': self.allowlist_notice,
            'contact_details_stored': False,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SupplierStorageError(
                'Supplier registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise SupplierStorageError(
                'Supplier registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'supplier_id': row['supplier_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_supplier_locked(self, tenant_id, supplier_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {SUPPLIERS_TABLE}'
                ' WHERE tenant_id=? AND supplier_id=?',
                (tenant_id, supplier_id)).fetchone()
        except sqlite3.Error:
            raise SupplierStorageError(
                'Supplier registry storage unavailable') from None

    def _append_history_locked(self, tenant_id, supplier_id, action, actor,
                               at, detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError):
            raise SupplierStorageError(
                'Supplier registry storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {EVENTS_TABLE}'
            '(tenant_id, supplier_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, supplier_id, action, actor, at, encoded))

    def create_supplier(self, tenant_id, *, name, service_areas,
                        contact_roles, capacity_litres_per_day,
                        actor=None, at=None, **extra):
        """Create one active own-tenant fuel supplier record."""
        if extra:
            raise SupplierValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        name, name_key = _clean_name(name)
        service_areas = _clean_service_areas(
            service_areas, self._allowed_set)
        contact_roles = _clean_contact_roles(contact_roles)
        capacity = _finite_capacity(capacity_litres_per_day)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                duplicate_name = self._db.execute(
                    f'SELECT 1 FROM {SUPPLIERS_TABLE}'
                    ' WHERE tenant_id=? AND name_key=?',
                    (tenant_id, name_key)).fetchone()
                if duplicate_name is not None:
                    self._rollback_quietly()
                    raise SupplierConflictError(
                        'Supplier name already exists in this tenant')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {SUPPLIERS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_suppliers_per_tenant:
                    self._rollback_quietly()
                    raise SupplierLimitError(
                        'Supplier limit reached for this tenant')
                supplier_id = self._new_id_locked(tenant_id)
                service_areas_json = json.dumps(
                    list(service_areas), separators=(',', ':'),
                    ensure_ascii=False)
                contact_roles_json = json.dumps(
                    list(contact_roles), separators=(',', ':'),
                    ensure_ascii=False)
                self._db.execute(
                    f'INSERT INTO {SUPPLIERS_TABLE}'
                    '(tenant_id, supplier_id, name, name_key, service_areas,'
                    ' contact_roles, capacity_litres_per_day, status, revision,'
                    ' created_by, created_at, updated_by, updated_at,'
                    ' suspended_by, suspended_at, reactivated_by,'
                    ' reactivated_at)'
                    " VALUES(?,?,?,?,?,?,?,'active',1,?,?,?,?,NULL,NULL,NULL,NULL)",
                    (tenant_id, supplier_id, name, name_key,
                     service_areas_json, contact_roles_json, capacity,
                     actor, at_iso, actor, at_iso))
                self._append_history_locked(
                    tenant_id, supplier_id, 'created', actor, at_iso, {
                        'name': name,
                        'service_areas': list(service_areas),
                        'contact_roles': list(contact_roles),
                        'capacity_litres_per_day': _json_number(capacity),
                        'status': 'active',
                        'revision': 1,
                        'contact_details_stored': False,
                    })
                self._db.commit()
                row = self._fetch_supplier_locked(tenant_id, supplier_id)
                if row is None:
                    raise SupplierStorageError(
                        'Supplier registry storage unavailable')
                return self._public_supplier(row)
            except SupplierRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise SupplierConflictError(
                    'Supplier name already exists in this tenant') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierStorageError(
                    'Supplier registry storage unavailable') from None

    def get_supplier(self, tenant_id, supplier_id):
        """Return own-tenant supplier metadata or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        supplier_id = _clean_supplier_id(supplier_id)
        with self._lock:
            self._require_open()
            row = self._fetch_supplier_locked(tenant_id, supplier_id)
            return None if row is None else self._public_supplier(row)

    def list_suppliers(self, tenant_id, *, status=None, service_area=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant suppliers deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in LIFECYCLE_STATES:
            raise SupplierValidationError(
                'status must be one of: ' + ', '.join(LIFECYCLE_STATES))
        if service_area is not None:
            service_area = self.validate_service_area(service_area)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if status is None:
                    rows = self._db.execute(
                        f'SELECT * FROM {SUPPLIERS_TABLE} WHERE tenant_id=?'
                        ' ORDER BY name_key ASC, supplier_id ASC',
                        (tenant_id,)).fetchall()
                else:
                    rows = self._db.execute(
                        f'SELECT * FROM {SUPPLIERS_TABLE}'
                        ' WHERE tenant_id=? AND status=?'
                        ' ORDER BY name_key ASC, supplier_id ASC',
                        (tenant_id, status)).fetchall()
            except sqlite3.Error:
                raise SupplierStorageError(
                    'Supplier registry storage unavailable') from None
            records = [self._public_supplier(row) for row in rows]
            if service_area is not None:
                records = [
                    record for record in records
                    if service_area in record['service_areas']
                ]
            return records[offset:offset + limit]

    def update_supplier(self, tenant_id, supplier_id, *, actor=None,
                        name=_UNSET, service_areas=_UNSET,
                        contact_roles=_UNSET, capacity_litres_per_day=_UNSET,
                        reason=None, at=None, **extra):
        """Partially update metadata for one own-tenant supplier."""
        if extra:
            raise SupplierValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        supplier_id = _clean_supplier_id(supplier_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        supplied = (name, service_areas, contact_roles, capacity_litres_per_day)
        if all(value is _UNSET for value in supplied):
            raise SupplierValidationError(
                'Supplier update must change at least one field')
        new_name = new_name_key = None
        if name is not _UNSET:
            new_name, new_name_key = _clean_name(name)
        new_service_areas = None
        if service_areas is not _UNSET:
            new_service_areas = _clean_service_areas(
                service_areas, self._allowed_set)
        new_contact_roles = None
        if contact_roles is not _UNSET:
            new_contact_roles = _clean_contact_roles(contact_roles)
        new_capacity = None
        if capacity_litres_per_day is not _UNSET:
            new_capacity = _finite_capacity(capacity_litres_per_day)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_supplier_locked(tenant_id, supplier_id)
                if row is None:
                    self._rollback_quietly()
                    raise SupplierNotFoundError('Supplier not found')
                old_name_key = row['name_key']
                old_service_areas = self._json_list(row['service_areas'])
                old_contact_roles = self._json_list(row['contact_roles'])
                old_capacity = float(row['capacity_litres_per_day'])
                final_name = row['name'] if name is _UNSET else new_name
                final_name_key = (
                    old_name_key if name is _UNSET else new_name_key)
                final_service_areas = (
                    tuple(old_service_areas) if service_areas is _UNSET
                    else new_service_areas)
                final_contact_roles = (
                    tuple(old_contact_roles) if contact_roles is _UNSET
                    else new_contact_roles)
                final_capacity = (
                    old_capacity if capacity_litres_per_day is _UNSET
                    else new_capacity)
                changes = {}
                if final_name != row['name']:
                    changes['name'] = {
                        'from': row['name'], 'to': final_name}
                if list(final_service_areas) != old_service_areas:
                    changes['service_areas'] = {
                        'from': old_service_areas,
                        'to': list(final_service_areas),
                    }
                if list(final_contact_roles) != old_contact_roles:
                    changes['contact_roles'] = {
                        'from': old_contact_roles,
                        'to': list(final_contact_roles),
                    }
                if final_capacity != old_capacity:
                    changes['capacity_litres_per_day'] = {
                        'from': _json_number(old_capacity),
                        'to': _json_number(final_capacity),
                    }
                if not changes:
                    self._rollback_quietly()
                    raise SupplierValidationError(
                        'Supplier update must change at least one field')
                if final_name_key != old_name_key:
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {SUPPLIERS_TABLE}'
                        ' WHERE tenant_id=? AND name_key=?'
                        ' AND supplier_id<>?',
                        (tenant_id, final_name_key, supplier_id)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise SupplierConflictError(
                            'Supplier name already exists in this tenant')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {SUPPLIERS_TABLE} SET name=?, name_key=?,'
                    ' service_areas=?, contact_roles=?,'
                    ' capacity_litres_per_day=?, revision=?, updated_by=?,'
                    ' updated_at=? WHERE tenant_id=? AND supplier_id=?',
                    (final_name, final_name_key,
                     json.dumps(list(final_service_areas),
                                separators=(',', ':'), ensure_ascii=False),
                     json.dumps(list(final_contact_roles),
                                separators=(',', ':'), ensure_ascii=False),
                     final_capacity, revision, actor, at_iso,
                     tenant_id, supplier_id))
                self._append_history_locked(
                    tenant_id, supplier_id, 'updated', actor, at_iso, {
                        'changes': changes,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_supplier_locked(
                    tenant_id, supplier_id)
                if updated is None:
                    raise SupplierStorageError(
                        'Supplier registry storage unavailable')
                return self._public_supplier(updated)
            except SupplierRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise SupplierConflictError(
                    'Supplier name already exists in this tenant') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierStorageError(
                    'Supplier registry storage unavailable') from None

    def _transition_supplier(self, tenant_id, supplier_id, *,
                             expected_status, new_status, action, actor,
                             reason, at):
        tenant_id = _clean_tenant_id(tenant_id)
        supplier_id = _clean_supplier_id(supplier_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_supplier_locked(tenant_id, supplier_id)
                if row is None:
                    self._rollback_quietly()
                    raise SupplierNotFoundError('Supplier not found')
                if row['status'] != expected_status:
                    self._rollback_quietly()
                    if expected_status == 'active':
                        raise SupplierStateError(
                            'Supplier is already suspended')
                    raise SupplierStateError('Supplier is already active')
                revision = int(row['revision']) + 1
                if new_status == 'suspended':
                    self._db.execute(
                        f'UPDATE {SUPPLIERS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, suspended_by=?,'
                        ' suspended_at=?'
                        ' WHERE tenant_id=? AND supplier_id=?',
                        (new_status, revision, actor, at_iso, actor, at_iso,
                         tenant_id, supplier_id))
                else:
                    self._db.execute(
                        f'UPDATE {SUPPLIERS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, reactivated_by=?,'
                        ' reactivated_at=?'
                        ' WHERE tenant_id=? AND supplier_id=?',
                        (new_status, revision, actor, at_iso, actor, at_iso,
                         tenant_id, supplier_id))
                self._append_history_locked(
                    tenant_id, supplier_id, action, actor, at_iso, {
                        'from_status': expected_status,
                        'to_status': new_status,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
                updated = self._fetch_supplier_locked(
                    tenant_id, supplier_id)
                if updated is None:
                    raise SupplierStorageError(
                        'Supplier registry storage unavailable')
                return self._public_supplier(updated)
            except SupplierRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SupplierStorageError(
                    'Supplier registry storage unavailable') from None

    def suspend_supplier(self, tenant_id, supplier_id, *, actor=None,
                         reason=None, at=None, **extra):
        """Suspend one active own-tenant supplier (retained, audited)."""
        if extra:
            raise SupplierValidationError(
                'Unsupported fields are not accepted')
        return self._transition_supplier(
            tenant_id, supplier_id, expected_status='active',
            new_status='suspended', action='suspended', actor=actor,
            reason=reason, at=at)

    def reactivate_supplier(self, tenant_id, supplier_id, *, actor=None,
                            reason=None, at=None, **extra):
        """Reactivate one suspended own-tenant supplier (audited)."""
        if extra:
            raise SupplierValidationError(
                'Unsupported fields are not accepted')
        return self._transition_supplier(
            tenant_id, supplier_id, expected_status='suspended',
            new_status='active', action='reactivated', actor=actor,
            reason=reason, at=at)

    def list_history(self, tenant_id, supplier_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only supplier history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if supplier_id is not None:
            supplier_id = _clean_supplier_id(supplier_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise SupplierValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if supplier_id is not None:
            query += ' AND supplier_id=?'
            params.append(supplier_id)
        if action is not None:
            query += ' AND action=?'
            params.append(action)
        query += ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise SupplierStorageError(
                    'Supplier registry storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, supplier_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant audit rows)."""
        return self.list_history(
            tenant_id, supplier_id, action=action, limit=limit, offset=offset)


SupplierRegistry = PilotSupplierRegistry
FuelSupplierRegistry = PilotSupplierRegistry

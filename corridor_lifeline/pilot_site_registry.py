"""Tenant-scoped pilot site registry backend (A346, stdlib only).

Audit of existing tenant/site code before this module (2026-12-21):
- ``pilot_data.py`` ``PilotStore.list_sites:487`` derives an implicit site list
  from grouped ``pilot_readings`` rows (site_id, reading_count, latest
  timestamps); it stores no site name/region/timezone/capacity/reserve-floor/
  lifecycle registry record. Tests A91/A172 explicitly prove pilot has no site
  create/update/rename/archive API, and ``fuel_ingestion.validate_reading``
  validates only reading-level ``site_id`` values.
- ``pilot_tenant_provisioning.py`` (A296) creates tenants plus first admin and
  access state in ``auth.sqlite3``; it has no site records or metadata.
- ``pilot_data_residency.py`` (A334) stores a tenant data-residency policy and
  validates storage-region policies/compliance. It is a policy/compliance
  registry, not a site inventory with names, timezones, litre capacities,
  reserve floors or active/decommissioned lifecycle; this module does not edit
  or duplicate residency policy management.
- ``pilot_maintenance_windows.py`` schedules maintenance windows, and
  ``pilot_notification_prefs.py``/``pilot_report_digest.py`` validate IANA
  timezone labels for notifications/digests; none stores site records.
  ``pilot_import_validation.py`` is dry-run CSV validation only, and demo
  ``pilot.py``/``weather.py`` site lists are not pilot tenant data. No existing
  site registry capability was found, so this standalone module fills the gap
  without editing any existing file.

Contract summary:
- ``PilotSiteRegistry(path, *, allowed_regions=None, allowlist_label=None,
  now=None, id_generator=None)`` stores tables ``pilot_site_registry_sites``
  and append-only ``pilot_site_registry_events`` in a private SQLite file (0600
  via ``prepare_private_sqlite``; ``:memory:`` supported; context manager and
  idempotent close; injectable clock plus explicit ``now`` overrides).
  Site ids are generated ``site_<24 lowercase hex>`` by default or via an
  injectable ``id_generator(prefix)``; records are unique per tenant and the
  same site id may exist independently in another tenant. Names are unique per
  tenant using normalized whitespace/NFKC/casefold keying while preserving the
  trimmed display name.
- Site-region allowlists are configurable and normalized lowercase identifiers;
  when omitted they default to the synthetic example-only labels
  ``EXAMPLE_REGION_ALLOWLIST`` and every public record carries explicit
  example-only/caller-configured allowlist label and notice metadata so no real
  legal/hosting/customer region commitment is invented. Custom allowlists must
  be non-empty, unique, bounded and syntactically valid; malformed/unknown
  regions raise fixed secret-free errors.
- ``create_site(tenant_id, *, name, region, timezone, storage_capacity_litres,
  reserve_floor_litres, actor, now=None)`` requires a clean tenant id, valid
  non-empty bounded control-free/secret-free name, allowlisted region, valid
  IANA timezone label via ``zoneinfo.ZoneInfo`` (no default is invented),
  finite positive storage capacity litres, finite zero-or-more reserve floor
  litres strictly below capacity, and bounded secret-free actor. It creates an
  ``active`` site with UTC created/updated timestamps, revision 1 and a
  ``created`` audit event atomically.
- ``update_site(tenant_id, site_id, *, actor, name=_UNSET, region=_UNSET,
  timezone=_UNSET, storage_capacity_litres=_UNSET,
  reserve_floor_litres=_UNSET, reason=None, now=None)`` performs a partial
  metadata update on an own-tenant ``active`` site: at least one field must
  change, capacity/reserve are cross-checked after applying supplied values,
  name uniqueness is checked excluding the site itself, revision increments,
  updated metadata/timestamp changes, and an ``updated`` event records safe
  from/to changes plus optional bounded reason. Decommissioned sites must be
  reactivated before metadata updates.
- ``decommission_site(tenant_id, site_id, *, actor, reason=None, now=None)``
  transitions own-tenant ``active`` -> ``decommissioned`` (repeat raises a
  conflict), increments revision, records decommission metadata and appends a
  ``decommissioned`` event. ``reactivate_site(...)`` transitions own-tenant
  ``decommissioned`` -> ``active`` (repeat raises a conflict), increments
  revision, records reactivation metadata and appends a ``reactivated`` event.
  Records are retained: there is no delete method and SQLite triggers reject
  site DELETE, immutable-field/revision/illegal-state updates and any
  UPDATE/DELETE of event rows.
- Reads are tenant-filtered: ``get_site`` returns the public record including
  chronological immutable ``audit_events`` or None (foreign/missing alike);
  ``list_sites`` filters by status/region with deterministic newest-first
  ordering and bounded clamped limit/offset; ``list_events``/``list_history``
  return chronological own-tenant audit records. Public records expose tenant/
  site/name/region/timezone/litre values, lifecycle booleans, revision,
  created/updated/decommission/reactivation metadata, allowlist honesty
  metadata, ``external_calls=0`` and audit events. All values are strict JSON
  safe; validation/storage errors are fixed secret-free subclasses with
  status/code and never echo input values, secrets or paths. No logging,
  network, email/webhook, deployment, cloud, provider or external calls occur.

Synthetic/local SQLite fixtures only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .tenant_auth import prepare_private_sqlite

SITES_TABLE = 'pilot_site_registry_sites'
EVENTS_TABLE = 'pilot_site_registry_events'
EXAMPLE_REGION_ALLOWLIST = (
    'example-region-alpha',
    'example-region-beta',
    'example-region-gamma',
)
EXAMPLE_ALLOWLIST_LABEL = 'example-only-not-a-customer-commitment'
EXAMPLE_ALLOWLIST_NOTICE = (
    'Synthetic example region labels only; not real regions, customer '
    'commitments, or legal advice.'
)
CUSTOM_ALLOWLIST_NOTICE = (
    'Caller-configured allowlist; verify real regional commitments separately.'
)
LIFECYCLE_STATES = ('active', 'decommissioned')
EVENT_ACTIONS = ('created', 'updated', 'decommissioned', 'reactivated')
SITE_ID_PREFIX = 'site_'
SITE_ID_PATTERN = r'^site_[0-9a-f]{24}$'
_SITE_ID_RE = re.compile(SITE_ID_PATTERN)
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_CHARS = 160
MAX_REGION_LENGTH = 64
MAX_ALLOWLIST_SIZE = 64
MAX_TIMEZONE_CHARS = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LABEL_CHARS = 100
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_REGION_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
_DATE_ONLY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {SITES_TABLE} (
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    region TEXT NOT NULL,
    timezone TEXT NOT NULL,
    storage_capacity_litres REAL NOT NULL CHECK(storage_capacity_litres > 0),
    reserve_floor_litres REAL NOT NULL CHECK(reserve_floor_litres >= 0),
    status TEXT NOT NULL CHECK(status IN ('active','decommissioned')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL,
    decommissioned_by TEXT,
    decommissioned_at REAL,
    reactivated_by TEXT,
    reactivated_at REAL,
    PRIMARY KEY(tenant_id, site_id),
    UNIQUE(tenant_id, name_key),
    CHECK(reserve_floor_litres < storage_capacity_litres)
);
CREATE INDEX IF NOT EXISTS idx_pilot_site_registry_sites_tenant
    ON {SITES_TABLE}(tenant_id, created_at DESC, site_id DESC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','updated','decommissioned','reactivated')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, site_id)
        REFERENCES {SITES_TABLE}(tenant_id, site_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_site_registry_events_site
    ON {EVENTS_TABLE}(tenant_id, site_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_registry_sites_no_delete
    BEFORE DELETE ON {SITES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot site registry records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_registry_sites_immutable
    BEFORE UPDATE ON {SITES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.site_id IS NOT OLD.site_id
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot site registry immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_registry_sites_transition
    BEFORE UPDATE OF status ON {SITES_TABLE}
    WHEN NOT ((OLD.status = 'active' AND NEW.status = 'decommissioned')
              OR (OLD.status = 'decommissioned' AND NEW.status = 'active'))
    BEGIN SELECT RAISE(ABORT, 'pilot site registry invalid lifecycle transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_registry_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot site registry events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_site_registry_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot site registry events are append-only'); END;
"""

_UNSET = object()


class SiteRegistryError(ValueError):
    """Fixed, secret-free site-registry error base."""

    status = 400
    code = 'site_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SiteValidationError(SiteRegistryError):
    status = 422
    code = 'site_registry_validation_error'


class SiteRegionNotAllowedError(SiteValidationError):
    code = 'site_region_not_allowed'


class SiteNotFoundError(SiteRegistryError):
    status = 404
    code = 'site_not_found'


class SiteConflictError(SiteRegistryError):
    status = 409
    code = 'site_conflict'


class SiteStateError(SiteRegistryError):
    status = 409
    code = 'site_state_error'


class SiteStorageError(SiteRegistryError):
    status = 503
    code = 'site_storage_unavailable'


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
        raise SiteValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_site_id(site_id):
    if (
        not isinstance(site_id, str)
        or not site_id
        or len(site_id) > 64
        or site_id != site_id.strip()
        or _has_control(site_id)
        or _SITE_ID_RE.fullmatch(site_id) is None
    ):
        raise SiteValidationError('Site id is invalid')
    return site_id


def _clean_name(name):
    if not isinstance(name, str) or not name.strip():
        raise SiteValidationError('Site name is required')
    if not _valid_utf8(name) or _has_control(name):
        raise SiteValidationError('Site name is invalid')
    cleaned = name.strip()
    if not cleaned or len(cleaned) > MAX_NAME_CHARS:
        raise SiteValidationError(
            f'Site name must be at most {MAX_NAME_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise SiteValidationError('Site name is invalid')
    name_key = ' '.join(unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not name_key:
        raise SiteValidationError('Site name is required')
    return cleaned, name_key


def _normalise_region(region):
    if not isinstance(region, str):
        raise SiteValidationError('Region must be text')
    if not _valid_utf8(region) or _has_control(region):
        raise SiteValidationError('Region is malformed')
    cleaned = region.strip().lower()
    if (
        not cleaned
        or len(cleaned) > MAX_REGION_LENGTH
        or _REGION_RE.fullmatch(cleaned) is None
    ):
        raise SiteValidationError('Region is malformed')
    return cleaned


def _clean_timezone(timezone_label):
    if not isinstance(timezone_label, str):
        raise SiteValidationError('timezone must be a valid IANA timezone label')
    if not _valid_utf8(timezone_label) or _has_control(timezone_label):
        raise SiteValidationError('timezone must be a valid IANA timezone label')
    cleaned = timezone_label.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_TIMEZONE_CHARS
        or any(char.isspace() for char in cleaned)
    ):
        raise SiteValidationError('timezone must be a valid IANA timezone label')
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise SiteValidationError(
            'timezone must be a valid IANA timezone label') from None
    return cleaned


def _finite_litres(value, label, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SiteValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SiteValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number') from None
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        raise SiteValidationError(
            f'{label} must be a {"positive" if positive else "zero-or-more"} finite number')
    return number


def _clean_litres_pair(storage_capacity_litres, reserve_floor_litres):
    capacity = _finite_litres(
        storage_capacity_litres, 'storage_capacity_litres', positive=True)
    reserve = _finite_litres(
        reserve_floor_litres, 'reserve_floor_litres', positive=False)
    if reserve >= capacity:
        raise SiteValidationError(
            'reserve_floor_litres must be less than storage_capacity_litres')
    return capacity, reserve


def _clean_actor(actor):
    if not isinstance(actor, str) or not actor.strip():
        raise SiteValidationError('Actor is required')
    if not _valid_utf8(actor):
        raise SiteValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise SiteValidationError('Actor is invalid')
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise SiteValidationError('Reason must be text')
    if not _valid_utf8(reason) or _has_control(reason):
        raise SiteValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise SiteValidationError('Reason is invalid')
    return cleaned


def _clean_label(label, default):
    if label is None:
        return default
    if not isinstance(label, str) or not label.strip() or not _valid_utf8(label):
        raise SiteValidationError('Allowlist label is invalid')
    cleaned = label.strip()
    if (len(cleaned) > MAX_LABEL_CHARS or _has_control(cleaned)
            or _SECRET_TEXT.search(cleaned)):
        raise SiteValidationError('Allowlist label is invalid')
    return cleaned


def _clean_allowlist(allowed_regions):
    if isinstance(allowed_regions, (str, bytes, bytearray, Mapping)):
        raise SiteValidationError(
            'allowed_regions must be a non-empty list of regions')
    try:
        values = list(allowed_regions)
    except TypeError:
        raise SiteValidationError(
            'allowed_regions must be a non-empty list of regions') from None
    if not values:
        raise SiteValidationError('allowed_regions must not be empty')
    if len(values) > MAX_ALLOWLIST_SIZE:
        raise SiteValidationError(
            f'allowed_regions must contain at most {MAX_ALLOWLIST_SIZE} regions')
    cleaned = []
    seen = set()
    for value in values:
        region = _normalise_region(value)
        if region in seen:
            raise SiteValidationError('allowed_regions must be unique')
        seen.add(region)
        cleaned.append(region)
    return tuple(sorted(cleaned))


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise SiteValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise SiteValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise SiteValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise SiteValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SiteValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise SiteValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise SiteValidationError(message)
        try:
            if _DATE_ONLY_RE.fullmatch(cleaned):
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
            raise SiteValidationError(message) from None
    raise SiteValidationError(message)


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


def _event_public(row):
    return {
        'event_id': int(row['event_id']),
        'tenant_id': row['tenant_id'],
        'site_id': row['site_id'],
        'action': row['action'],
        'actor': row['actor'],
        'at': _iso_epoch(row['at']),
        'detail': json.loads(row['detail']),
    }


class PilotSiteRegistry:
    """Tenant-scoped site metadata/lifecycle registry + append-only history."""

    def __init__(self, path, *, allowed_regions=None, allowlist_label=None,
                 now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if now is not None and not callable(now):
            raise SiteValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise SiteValidationError('id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        if allowed_regions is None:
            self._allowed_regions = _clean_allowlist(EXAMPLE_REGION_ALLOWLIST)
        else:
            self._allowed_regions = _clean_allowlist(allowed_regions)
        self.allowlist_is_example = (
            self._allowed_regions == tuple(sorted(EXAMPLE_REGION_ALLOWLIST)))
        if self.allowlist_is_example:
            self.allowlist_label = EXAMPLE_ALLOWLIST_LABEL
            self.allowlist_notice = EXAMPLE_ALLOWLIST_NOTICE
        else:
            self.allowlist_label = _clean_label(
                allowlist_label, 'caller-configured')
            if self.allowlist_label == EXAMPLE_ALLOWLIST_LABEL:
                raise SiteValidationError('Allowlist label is invalid')
            self.allowlist_notice = CUSTOM_ALLOWLIST_NOTICE
        self._allowed_set = frozenset(self._allowed_regions)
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
            raise SiteStorageError('Site registry storage unavailable') from None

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

    @property
    def allowed_regions(self):
        """Configured site-region allowlist (sorted canonical tuple copy)."""
        return tuple(self._allowed_regions)

    def _require_open_locked(self):
        if self._closed:
            raise SiteStorageError('Site registry storage unavailable')

    def _timestamp(self, now=None):
        if now is None:
            try:
                value = self._now()
            except Exception:
                raise SiteValidationError('Site registry clock is invalid') from None
        else:
            value = now
        return _coerce_datetime(value, 'Site registry date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self):
        if self._id_generator is None:
            return SITE_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(SITE_ID_PREFIX)
        except Exception:
            raise SiteValidationError('Site id generator is invalid') from None
        if not isinstance(value, str) or _SITE_ID_RE.fullmatch(value) is None:
            raise SiteValidationError('Site id generator is invalid')
        return value

    def validate_region(self, region):
        """Validate region syntax + configured allowlist membership."""
        cleaned = _normalise_region(region)
        if cleaned not in self._allowed_set:
            raise SiteRegionNotAllowedError(
                'Region is not in the configured allowlist')
        return cleaned

    def _fetch_site_locked(self, tenant_id, site_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {SITES_TABLE}'
                ' WHERE tenant_id=? AND site_id=?', (tenant_id, site_id)).fetchone()
        except sqlite3.Error:
            raise SiteStorageError('Site registry storage unavailable') from None

    def _fetch_events_locked(self, tenant_id, site_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {EVENTS_TABLE}'
                ' WHERE tenant_id=? AND site_id=? ORDER BY event_id ASC',
                (tenant_id, site_id)).fetchall()
        except sqlite3.Error:
            raise SiteStorageError('Site registry storage unavailable') from None

    def _append_event_locked(self, tenant_id, site_id, action, actor, at,
                             detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,site_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, site_id, action, actor, at, payload))
        except sqlite3.Error:
            self._raise_storage_error()

    @staticmethod
    def _raise_storage_error():
        raise SiteStorageError('Site registry storage unavailable') from None

    def _record_public_locked(self, row, event_rows):
        return {
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'name': row['name'],
            'region': row['region'],
            'timezone': row['timezone'],
            'storage_capacity_litres': float(row['storage_capacity_litres']),
            'reserve_floor_litres': float(row['reserve_floor_litres']),
            'status': row['status'],
            'is_active': row['status'] == 'active',
            'is_decommissioned': row['status'] == 'decommissioned',
            'revision': int(row['revision']),
            'created_by': row['created_by'],
            'created_at': _iso_epoch(row['created_at']),
            'updated_by': row['updated_by'],
            'updated_at': _iso_epoch(row['updated_at']),
            'decommissioned_by': row['decommissioned_by'],
            'decommissioned_at': _iso_epoch(row['decommissioned_at']),
            'reactivated_by': row['reactivated_by'],
            'reactivated_at': _iso_epoch(row['reactivated_at']),
            'region_allowlist_example_only': self.allowlist_is_example,
            'region_allowlist_label': self.allowlist_label,
            'region_allowlist_notice': self.allowlist_notice,
            'external_calls': 0,
            'audit_events': [_event_public(event) for event in event_rows],
        }

    def _load_record_locked(self, tenant_id, site_id):
        row = self._fetch_site_locked(tenant_id, site_id)
        if row is None:
            return None
        events = self._fetch_events_locked(tenant_id, site_id)
        return self._record_public_locked(row, events)

    def create_site(self, tenant_id, *, name, region, timezone,
                    storage_capacity_litres, reserve_floor_litres,
                    actor, now=None):
        """Create one active own-tenant site and append its created event."""
        tenant_id = _clean_tenant_id(tenant_id)
        name, name_key = _clean_name(name)
        region = self.validate_region(region)
        timezone_label = _clean_timezone(timezone)
        capacity, reserve = _clean_litres_pair(
            storage_capacity_litres, reserve_floor_litres)
        actor = _clean_actor(actor)
        current = self._timestamp(now).timestamp()
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                site_id = self._new_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing_name = self._db.execute(
                        f'SELECT 1 FROM {SITES_TABLE}'
                        ' WHERE tenant_id=? AND name_key=?',
                        (tenant_id, name_key)).fetchone()
                    if existing_name is not None:
                        self._rollback_quietly()
                        raise SiteConflictError(
                            'Site name already exists in this tenant')
                    existing_id = self._db.execute(
                        f'SELECT 1 FROM {SITES_TABLE}'
                        ' WHERE tenant_id=? AND site_id=?',
                        (tenant_id, site_id)).fetchone()
                    if existing_id is not None:
                        self._rollback_quietly()
                        continue
                    self._db.execute(
                        f'INSERT INTO {SITES_TABLE}'
                        '(tenant_id,site_id,name,name_key,region,timezone,'
                        ' storage_capacity_litres,reserve_floor_litres,status,'
                        ' revision,created_by,created_at,updated_by,updated_at,'
                        ' decommissioned_by,decommissioned_at,reactivated_by,'
                        ' reactivated_at)'
                        " VALUES(?,?,?,?,?,?,?,?,'active',1,?,?,?,?,NULL,NULL,NULL,NULL)",
                        (tenant_id, site_id, name, name_key, region,
                         timezone_label, capacity, reserve, actor, current,
                         actor, current))
                    self._append_event_locked(
                        tenant_id, site_id, 'created', actor, current, {
                            'name': name,
                            'region': region,
                            'timezone': timezone_label,
                            'storage_capacity_litres': capacity,
                            'reserve_floor_litres': reserve,
                            'status': 'active',
                            'revision': 1,
                        })
                    self._db.commit()
                except SiteRegistryError:
                    self._rollback_quietly()
                    raise
                except sqlite3.IntegrityError as exc:
                    self._rollback_quietly()
                    if 'name_key' in str(exc):
                        raise SiteConflictError(
                            'Site name already exists in this tenant') from None
                    raise SiteStorageError(
                        'Site registry storage unavailable') from None
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise SiteStorageError(
                        'Site registry storage unavailable') from None
                return self._load_record_locked(tenant_id, site_id)
        raise SiteStorageError('Could not allocate site id')

    def update_site(self, tenant_id, site_id, *, actor, name=_UNSET,
                    region=_UNSET, timezone=_UNSET,
                    storage_capacity_litres=_UNSET,
                    reserve_floor_litres=_UNSET, reason=None, now=None):
        """Partially update metadata for one active own-tenant site."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        supplied = {
            'name': name, 'region': region, 'timezone': timezone,
            'storage_capacity_litres': storage_capacity_litres,
            'reserve_floor_litres': reserve_floor_litres,
        }
        if all(value is _UNSET for value in supplied.values()):
            raise SiteValidationError(
                'Site update must change at least one field')
        new_name = new_name_key = None
        if name is not _UNSET:
            new_name, new_name_key = _clean_name(name)
        new_region = None
        if region is not _UNSET:
            new_region = self.validate_region(region)
        new_timezone = None
        if timezone is not _UNSET:
            new_timezone = _clean_timezone(timezone)
        new_capacity_input = None
        if storage_capacity_litres is not _UNSET:
            new_capacity_input = _finite_litres(
                storage_capacity_litres, 'storage_capacity_litres',
                positive=True)
        new_reserve_input = None
        if reserve_floor_litres is not _UNSET:
            new_reserve_input = _finite_litres(
                reserve_floor_litres, 'reserve_floor_litres',
                positive=False)
        current = self._timestamp(now).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_site_locked(tenant_id, site_id)
                if row is None:
                    self._rollback_quietly()
                    raise SiteNotFoundError('Site not found')
                if row['status'] != 'active':
                    self._rollback_quietly()
                    raise SiteStateError(
                        'Decommissioned sites must be reactivated before update')
                final_name = row['name'] if name is _UNSET else new_name
                final_name_key = row['name_key'] if name is _UNSET else new_name_key
                final_region = row['region'] if region is _UNSET else new_region
                final_timezone = (
                    row['timezone'] if timezone is _UNSET else new_timezone)
                final_capacity = (
                    float(row['storage_capacity_litres'])
                    if storage_capacity_litres is _UNSET else new_capacity_input)
                final_reserve = (
                    float(row['reserve_floor_litres'])
                    if reserve_floor_litres is _UNSET else new_reserve_input)
                if final_reserve >= final_capacity:
                    self._rollback_quietly()
                    raise SiteValidationError(
                        'reserve_floor_litres must be less than storage_capacity_litres')
                changes = {}
                if final_name != row['name']:
                    changes['name'] = {'from': row['name'], 'to': final_name}
                if final_region != row['region']:
                    changes['region'] = {
                        'from': row['region'], 'to': final_region}
                if final_timezone != row['timezone']:
                    changes['timezone'] = {
                        'from': row['timezone'], 'to': final_timezone}
                if final_capacity != float(row['storage_capacity_litres']):
                    changes['storage_capacity_litres'] = {
                        'from': float(row['storage_capacity_litres']),
                        'to': final_capacity,
                    }
                if final_reserve != float(row['reserve_floor_litres']):
                    changes['reserve_floor_litres'] = {
                        'from': float(row['reserve_floor_litres']),
                        'to': final_reserve,
                    }
                if not changes:
                    self._rollback_quietly()
                    raise SiteValidationError(
                        'Site update must change at least one field')
                if final_name_key != row['name_key']:
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {SITES_TABLE}'
                        ' WHERE tenant_id=? AND name_key=? AND site_id<>?',
                        (tenant_id, final_name_key, site_id)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise SiteConflictError(
                            'Site name already exists in this tenant')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {SITES_TABLE} SET name=?, name_key=?, region=?,'
                    ' timezone=?, storage_capacity_litres=?,'
                    ' reserve_floor_litres=?, revision=?, updated_by=?,'
                    ' updated_at=? WHERE tenant_id=? AND site_id=?',
                    (final_name, final_name_key, final_region, final_timezone,
                     final_capacity, final_reserve, revision, actor, current,
                     tenant_id, site_id))
                self._append_event_locked(
                    tenant_id, site_id, 'updated', actor, current, {
                        'changes': changes,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except SiteRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError as exc:
                self._rollback_quietly()
                if 'name_key' in str(exc):
                    raise SiteConflictError(
                        'Site name already exists in this tenant') from None
                raise SiteStorageError(
                    'Site registry storage unavailable') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteStorageError(
                    'Site registry storage unavailable') from None
            return self._load_record_locked(tenant_id, site_id)

    def _transition_site(self, tenant_id, site_id, *, expected_status,
                         new_status, action, actor, reason, now):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        current = self._timestamp(now).timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_site_locked(tenant_id, site_id)
                if row is None:
                    self._rollback_quietly()
                    raise SiteNotFoundError('Site not found')
                if row['status'] != expected_status:
                    self._rollback_quietly()
                    if expected_status == 'active':
                        raise SiteConflictError('Site is already decommissioned')
                    raise SiteConflictError('Site is already active')
                revision = int(row['revision']) + 1
                if new_status == 'decommissioned':
                    self._db.execute(
                        f'UPDATE {SITES_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, decommissioned_by=?,'
                        ' decommissioned_at=? WHERE tenant_id=? AND site_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, site_id))
                else:
                    self._db.execute(
                        f'UPDATE {SITES_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, reactivated_by=?,'
                        ' reactivated_at=? WHERE tenant_id=? AND site_id=?',
                        (new_status, revision, actor, current, actor, current,
                         tenant_id, site_id))
                self._append_event_locked(
                    tenant_id, site_id, action, actor, current, {
                        'from_status': expected_status,
                        'to_status': new_status,
                        'reason': reason,
                        'revision': revision,
                    })
                self._db.commit()
            except SiteRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SiteStorageError(
                    'Site registry storage unavailable') from None
            return self._load_record_locked(tenant_id, site_id)

    def decommission_site(self, tenant_id, site_id, *, actor, reason=None,
                          now=None):
        """Transition one active own-tenant site to decommissioned (retained)."""
        return self._transition_site(
            tenant_id, site_id, expected_status='active',
            new_status='decommissioned', action='decommissioned', actor=actor,
            reason=reason, now=now)

    def reactivate_site(self, tenant_id, site_id, *, actor, reason=None,
                        now=None):
        """Transition one decommissioned own-tenant site back to active."""
        return self._transition_site(
            tenant_id, site_id, expected_status='decommissioned',
            new_status='active', action='reactivated', actor=actor,
            reason=reason, now=now)

    def get_site(self, tenant_id, site_id):
        """Return one own-tenant public site record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        with self._lock:
            self._require_open_locked()
            return self._load_record_locked(tenant_id, site_id)

    def list_sites(self, tenant_id, *, status=None, region=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant sites with optional status/region filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in LIFECYCLE_STATES:
            raise SiteValidationError('Invalid site lifecycle status')
        if region is not None:
            region = self.validate_region(region)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if region is not None:
            clauses.append('region=?')
            params.append(region)
        query = (
            f'SELECT * FROM {SITES_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, site_id DESC LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                return [
                    self._record_public_locked(
                        row, self._fetch_events_locked(tenant_id, row['site_id']))
                    for row in rows
                ]
            except SiteRegistryError:
                raise
            except sqlite3.Error:
                raise SiteStorageError(
                    'Site registry storage unavailable') from None

    def list_events(self, tenant_id, *, site_id=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """Return chronological own-tenant append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_id is not None:
            site_id = _clean_site_id(site_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if site_id is not None:
            clauses.append('site_id=?')
            params.append(site_id)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise SiteStorageError(
                    'Site registry storage unavailable') from None
        return [_event_public(row) for row in rows]

    def list_history(self, tenant_id, *, site_id=None, limit=DEFAULT_LIST_LIMIT,
                     offset=0):
        """Alias for list_events (chronological site audit-ready history)."""
        return self.list_events(
            tenant_id, site_id=site_id, limit=limit, offset=offset)

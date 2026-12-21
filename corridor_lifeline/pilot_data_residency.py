"""Tenant-scoped pilot data-residency policy registry backend (A334, stdlib only).

Audit of existing code before this module (2026-12-21):
- No data-residency policy/region allowlist, tenant residency setting,
  compliance check or policy change history module exists in
  ``corridor_lifeline``.
- Founder documentation explicitly leaves residency open and uncommitted:
  ``docs/operations-runbook.md:395-396`` says storage region is chosen
  consistent with disclosed pilot commitments while hosting/backup residency
  remains an open commercial gate; ``docs/pilot-readiness-gate-onboarding-checklist.md``
  G12/J5 lists retention/deletion/offboarding/processors/residency as NOT
  RESOLVED; ``docs/pilot-claims-register.md`` C14 blocks unconditional
  residency/confidentiality promises. This module therefore ships only a
  configurable policy-registry/validation/compliance-check backend with
  clearly labelled **synthetic example-only** allowlist values by default —
  it invents no customer commitment, hosting region, legal conclusion or
  real provider guarantee. Callers configuring a real allowlist remain
  responsible for founder/legal approval.
- This new standalone private-SQLite module adds:
  ``PilotDataResidencyRegistry(path, allowed_regions=..., now=...)`` with
  ``pilot_data_residency_policies`` and append-only
  ``pilot_data_residency_history``. No existing store, HTTP route, CLI,
  deployment or frontend file is edited; no external calls are made.

Contract summary:
- ``EXAMPLE_REGION_ALLOWLIST`` contains only synthetic example labels
  (``example-region-alpha/beta/gamma``) and every policy/compliance result
  labels whether the registry allowlist is example-only or caller-configured
  via ``allowlist_example_only``/``allowlist_label``/``allowlist_notice``.
  Custom allowlists are configurable, non-empty, unique, bounded and normalized
  lowercase region identifiers; malformed values and duplicate entries raise
  fixed secret-free validation errors.
- A clean authenticated ``tenant_id`` is required on every operation and every
  query/history/update filters by it. Missing tenant policy and another tenant's
  policy are indistinguishable; tenant policies and change histories are
  strictly isolated; same tenant ids/regions can exist independently per
  tenant. ``set_policy`` validates every allowed region against the configured
  global allowlist, enforces non-empty unique subset, optional
  ``primary_region`` member of the subset, bounded secret-free actor/reason,
  and stores monotonically increasing ``policy_version`` (1, 2, ...), UTC
  timestamps from the injected clock or explicit ``now``. Every create/update
  appends an immutable chronological history row (SQLite triggers reject
  UPDATE/DELETE of history).
- ``validate_region(region)`` validates syntax and membership in the
  configured allowlist, returning the canonical region or raising a clear
  secret-free ``ResidencyRegionNotAllowedError``.
  ``check_compliance``/``check_storage_region`` return a deterministic strict-
  JSON compliance result for a proposed storage region: false with stable
  reasons ``policy_not_configured``, ``region_not_in_configured_allowlist`` or
  ``region_not_allowed_by_tenant_policy``, or true with ``reason=None`` when
  the region is in the tenant's configured policy; results include tenant id,
  policy version, allowed regions, primary region, policy metadata,
  ``checked_at`` UTC ISO from injected clock, allowlist example/custom labels,
  ``external_calls=0`` and no secret values. Malformed region/tenant/actor/
  clock inputs raise fixed static errors never echoing input values.
- ``get_policy``/``list``-style reads: ``get_policy(tenant_id)`` returns one
  tenant policy or None; ``policy_history(tenant_id, limit=..., offset=...)``
  returns deterministic chronological change history with clamped limits.
  No actual storage provisioning, data movement, provider call, legal advice
  or hosting commitment is performed. Synthetic local SQLite fixtures only.

``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

POLICIES_TABLE = 'pilot_data_residency_policies'
HISTORY_TABLE = 'pilot_data_residency_history'
EXAMPLE_REGION_ALLOWLIST = (
    'example-region-alpha',
    'example-region-beta',
    'example-region-gamma',
)
EXAMPLE_ALLOWLIST_LABEL = 'example-only-not-a-customer-commitment'
EXAMPLE_ALLOWLIST_NOTICE = (
    'Synthetic example region labels only; not real hosting regions, '
    'customer commitments, or legal advice.'
)
CUSTOM_ALLOWLIST_NOTICE = (
    'Caller-configured allowlist; verify real hosting and legal commitments separately.'
)
CHANGE_TYPES = ('created', 'updated')
MAX_TENANT_ID_LENGTH = 200
MAX_REGION_LENGTH = 64
MAX_ALLOWLIST_SIZE = 64
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
MAX_LIST_LIMIT = 500
DEFAULT_LIST_LIMIT = 200
MAX_OFFSET = 100_000

_REGION_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
_DATE_ONLY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|private[_-]?key)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$[0-9a-f]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {POLICIES_TABLE} (
    tenant_id TEXT PRIMARY KEY,
    allowed_regions TEXT NOT NULL,
    primary_region TEXT,
    policy_version INTEGER NOT NULL CHECK(policy_version >= 1),
    changed_by TEXT NOT NULL,
    change_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    policy_version INTEGER NOT NULL CHECK(policy_version >= 1),
    allowed_regions TEXT NOT NULL,
    primary_region TEXT,
    changed_by TEXT NOT NULL,
    change_reason TEXT,
    changed_at REAL NOT NULL,
    change_type TEXT NOT NULL CHECK(change_type IN ('created','updated')),
    FOREIGN KEY(tenant_id) REFERENCES {POLICIES_TABLE}(tenant_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_residency_history_tenant
    ON {HISTORY_TABLE}(tenant_id, history_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_residency_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot residency history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_residency_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot residency history is append-only'); END;
"""


class ResidencyError(ValueError):
    """Fixed, secret-free data-residency error base."""

    status = 400
    code = 'data_residency_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ResidencyValidationError(ResidencyError):
    status = 422
    code = 'data_residency_validation_error'


class ResidencyRegionNotAllowedError(ResidencyValidationError):
    code = 'region_not_allowed'


class ResidencyStorageError(ResidencyError):
    status = 503
    code = 'data_residency_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise ResidencyValidationError('A valid tenant_id is required')
    return tenant_id


def _normalise_region(region):
    if not isinstance(region, str):
        raise ResidencyValidationError('Region must be text')
    if _has_control(region):
        raise ResidencyValidationError('Region is malformed')
    cleaned = region.strip().lower()
    if (
        not cleaned
        or len(cleaned) > MAX_REGION_LENGTH
        or _REGION_RE.fullmatch(cleaned) is None
    ):
        raise ResidencyValidationError('Region is malformed')
    return cleaned


def _clean_actor(actor):
    if not isinstance(actor, str) or not actor.strip():
        raise ResidencyValidationError('Actor is required')
    cleaned = actor.strip()
    if len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise ResidencyValidationError('Actor is invalid')
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise ResidencyValidationError('Reason must be text')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise ResidencyValidationError('Reason is invalid')
    if len(cleaned) > MAX_REASON_CHARS:
        raise ResidencyValidationError('Reason is too long')
    return cleaned


def _clean_label(label, default):
    if label is None:
        return default
    if not isinstance(label, str) or not label.strip():
        raise ResidencyValidationError('Allowlist label is invalid')
    cleaned = label.strip()
    if len(cleaned) > 100 or _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise ResidencyValidationError('Allowlist label is invalid')
    return cleaned


def _clean_allowlist(allowed_regions):
    if isinstance(allowed_regions, (str, bytes, bytearray, Mapping)):
        raise ResidencyValidationError('allowed_regions must be a non-empty list of regions')
    try:
        values = list(allowed_regions)
    except TypeError:
        raise ResidencyValidationError(
            'allowed_regions must be a non-empty list of regions') from None
    if not values:
        raise ResidencyValidationError('allowed_regions must not be empty')
    if len(values) > MAX_ALLOWLIST_SIZE:
        raise ResidencyValidationError(
            f'allowed_regions must contain at most {MAX_ALLOWLIST_SIZE} regions')
    cleaned = []
    seen = set()
    for value in values:
        region = _normalise_region(value)
        if region in seen:
            raise ResidencyValidationError('allowed_regions must be unique')
        seen.add(region)
        cleaned.append(region)
    return tuple(sorted(cleaned))


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise ResidencyValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ResidencyValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise ResidencyValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise ResidencyValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ResidencyValidationError(message) from None
    if isinstance(value, str):
        if _has_control(value):
            raise ResidencyValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise ResidencyValidationError(message)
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
            raise ResidencyValidationError(message) from None
    raise ResidencyValidationError(message)


def _iso(dt):
    return None if dt is None else dt.astimezone(timezone.utc).isoformat()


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


def _policy_public(row, registry):
    return {
        'tenant_id': row['tenant_id'],
        'allowed_regions': json.loads(row['allowed_regions']),
        'primary_region': row['primary_region'],
        'policy_version': int(row['policy_version']),
        'changed_by': row['changed_by'],
        'change_reason': row['change_reason'],
        'created_at': _iso_epoch(row['created_at']),
        'updated_at': _iso_epoch(row['updated_at']),
        'allowlist_example_only': registry.allowlist_is_example,
        'allowlist_label': registry.allowlist_label,
        'allowlist_notice': registry.allowlist_notice,
    }


def _history_public(row):
    return {
        'history_id': int(row['history_id']),
        'tenant_id': row['tenant_id'],
        'policy_version': int(row['policy_version']),
        'allowed_regions': json.loads(row['allowed_regions']),
        'primary_region': row['primary_region'],
        'changed_by': row['changed_by'],
        'change_reason': row['change_reason'],
        'changed_at': _iso_epoch(row['changed_at']),
        'change_type': row['change_type'],
    }


class PilotDataResidencyRegistry:
    """Tenant-scoped data-residency policy registry + compliance checker."""

    def __init__(self, path, *, allowed_regions=None, allowlist_label=None,
                 now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ResidencyValidationError('now must be callable')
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
                raise ResidencyValidationError('Allowlist label is invalid')
            self.allowlist_notice = CUSTOM_ALLOWLIST_NOTICE
        self._allowed_set = frozenset(self._allowed_regions)
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                str(path) if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, sqlite3.Error):
            raise ResidencyStorageError(
                'Data residency storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    @property
    def allowed_regions(self):
        """Configured global allowlist (copy tuple, sorted canonical values)."""
        return tuple(self._allowed_regions)

    def _require_open_locked(self):
        if self._closed:
            raise ResidencyStorageError('Data residency storage unavailable')

    def _timestamp(self, now=None):
        if now is None:
            try:
                value = self._now()
            except Exception:
                raise ResidencyValidationError(
                    'Data residency clock is invalid') from None
        else:
            value = now
        return _coerce_datetime(value, 'Data residency date/clock is invalid')

    def validate_region(self, region):
        """Validate syntax + configured allowlist membership; return canonical id."""
        cleaned = _normalise_region(region)
        if cleaned not in self._allowed_set:
            raise ResidencyRegionNotAllowedError(
                'Region is not in the configured allowlist')
        return cleaned

    def set_policy(self, tenant_id, *, allowed_regions, actor,
                   primary_region=None, reason=None, now=None):
        """Create/update one tenant residency policy and append change history."""
        tenant_id = _clean_tenant_id(tenant_id)
        if isinstance(allowed_regions, (str, bytes, bytearray, Mapping)):
            raise ResidencyValidationError(
                'allowed_regions must be a non-empty list of regions')
        try:
            values = list(allowed_regions)
        except TypeError:
            raise ResidencyValidationError(
                'allowed_regions must be a non-empty list of regions') from None
        if not values:
            raise ResidencyValidationError('At least one allowed region is required')
        seen = set()
        canonical_regions = []
        for value in values:
            region = self.validate_region(value)
            if region in seen:
                raise ResidencyValidationError(
                    'Tenant allowed_regions must be unique')
            seen.add(region)
            canonical_regions.append(region)
        canonical_regions.sort()
        primary = None
        if primary_region is not None:
            primary = self.validate_region(primary_region)
            if primary not in seen:
                raise ResidencyValidationError(
                    'primary_region must be one of the tenant allowed_regions')
        actor = _clean_actor(actor)
        reason = _clean_reason(reason)
        current_dt = self._timestamp(now)
        current = current_dt.timestamp()
        regions_json = json.dumps(canonical_regions, separators=(',', ':'))
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchone()
                if existing is None:
                    version = 1
                    change_type = 'created'
                    created_at = current
                else:
                    version = int(existing['policy_version']) + 1
                    change_type = 'updated'
                    created_at = float(existing['created_at'])
                if existing is None:
                    self._db.execute(
                        f'INSERT INTO {POLICIES_TABLE}'
                        '(tenant_id,allowed_regions,primary_region,policy_version,'
                        ' changed_by,change_reason,created_at,updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?)',
                        (tenant_id, regions_json, primary, version, actor,
                         reason, created_at, current))
                else:
                    self._db.execute(
                        f'UPDATE {POLICIES_TABLE} SET allowed_regions=?,'
                        ' primary_region=?, policy_version=?, changed_by=?,'
                        ' change_reason=?, updated_at=? WHERE tenant_id=?',
                        (regions_json, primary, version, actor, reason,
                         current, tenant_id))
                self._db.execute(
                    f'INSERT INTO {HISTORY_TABLE}'
                    '(tenant_id,policy_version,allowed_regions,primary_region,'
                    ' changed_by,change_reason,changed_at,change_type)'
                    ' VALUES(?,?,?,?,?,?,?,?)',
                    (tenant_id, version, regions_json, primary, actor, reason,
                     current, change_type))
                self._db.commit()
            except ResidencyError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ResidencyStorageError(
                    'Data residency storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                (tenant_id,)).fetchone()
        return _policy_public(row, self)

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def get_policy(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchone()
            except sqlite3.Error:
                raise ResidencyStorageError(
                    'Data residency storage unavailable') from None
        return _policy_public(row, self) if row is not None else None

    def policy_history(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {HISTORY_TABLE} WHERE tenant_id=?'
                    ' ORDER BY history_id ASC LIMIT ? OFFSET ?',
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ResidencyStorageError(
                    'Data residency storage unavailable') from None
        return [_history_public(row) for row in rows]

    def check_compliance(self, tenant_id, *, proposed_region, now=None):
        """Return deterministic compliance result for a proposed storage region."""
        tenant_id = _clean_tenant_id(tenant_id)
        proposed = _normalise_region(proposed_region)
        checked_dt = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {POLICIES_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchone()
            except sqlite3.Error:
                raise ResidencyStorageError(
                    'Data residency storage unavailable') from None
        base = {
            'tenant_id': tenant_id,
            'proposed_region': proposed,
            'checked_at': _iso(checked_dt),
            'allowlist_example_only': self.allowlist_is_example,
            'allowlist_label': self.allowlist_label,
            'allowlist_notice': self.allowlist_notice,
            'policy_configured': row is not None,
            'policy_version': int(row['policy_version']) if row is not None else None,
            'allowed_regions': (json.loads(row['allowed_regions'])
                                if row is not None else []),
            'primary_region': row['primary_region'] if row is not None else None,
            'policy_changed_by': row['changed_by'] if row is not None else None,
            'policy_updated_at': (_iso_epoch(row['updated_at'])
                                  if row is not None else None),
            'external_calls': 0,
        }
        if row is None:
            base.update(compliant=False, reason='policy_not_configured')
            return base
        if proposed not in self._allowed_set:
            base.update(compliant=False,
                        reason='region_not_in_configured_allowlist')
            return base
        if proposed not in base['allowed_regions']:
            base.update(compliant=False,
                        reason='region_not_allowed_by_tenant_policy')
            return base
        base.update(compliant=True, reason=None)
        return base

    def check_storage_region(self, tenant_id, *, proposed_region, now=None):
        """Alias for check_compliance on a proposed storage region."""
        return self.check_compliance(
            tenant_id, proposed_region=proposed_region, now=now)

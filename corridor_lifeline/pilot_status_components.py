"""Tenant-scoped pilot status component registry backend (A460, stdlib only).

Audit of related existing modules before adding this module (2026-12-22):
- ``pilot_availability.py`` (A325) evaluates pure synthetic uptime/incident
  window availability reports and error-budget arithmetic from caller-supplied
  windows. It has no tenant status-component registry, component labels,
  operational/degraded/outage/maintenance status-change history, current-status
  derivation or append-only component audit events. This module composes A325
  ``evaluate_availability`` unchanged for uptime-window rollups instead of
  reimplementing interval subtraction/availability maths, and never edits A325.
- ``pilot_integration_health.py`` (A333) stores named integration endpoints and
  health-check results with derived unknown/ok/degraded/stale/down statuses; it
  is endpoint health, not a service status component registry with
  operational/degraded/outage/maintenance labels, status-change history,
  current-status and uptime-window rollups.
- ``pilot_sla_policy.py`` (A349) / ``pilot_service_*`` do not define a status
  component registry; ``pilot_status_components.py`` and
  ``tests/test_pilot_status_components.py`` were verified free on origin
  before coding. No existing files are edited.

Backend data only: this module stores/returns registry metadata and
deterministic synthetic rollups. It serves no public status page, makes no real
uptime/availability/service-level claim and sends no notification/email
(``public_status_page=False``, ``real_uptime_claim=False``,
``notification_sent=False``, ``email_sent=False``, ``external_calls=0``;
``record_source='caller_supplied_synthetic'``). All labels, statuses and status
changes are caller-supplied synthetic data; **NOT YET READY FOR PILOTS**
retained.

Public contract:
- Constants: ``COMPONENTS_TABLE='pilot_status_components'``,
  ``CHANGES_TABLE='pilot_status_component_changes'``,
  ``EVENTS_TABLE='pilot_status_component_events'``,
  ``COMPONENT_ID_PREFIX='cmp_'``,
  ``COMPONENT_ID_PATTERN=r'^cmp_[0-9a-f]{24}$'``,
  ``CHANGE_ID_PREFIX='chg_'``,
  ``CHANGE_ID_PATTERN=r'^chg_[0-9a-f]{24}$'``,
  ``COMPONENT_STATUSES=('operational','degraded','outage','maintenance')``,
  ``EVENT_ACTIONS=('component_registered','status_changed')``,
  ``DEFAULT_MAX_COMPONENTS_PER_TENANT=200``,
  ``HARD_MAX_COMPONENTS_PER_TENANT=1000``,
  ``DEFAULT_MAX_CHANGES_PER_COMPONENT=2000``,
  ``HARD_MAX_CHANGES_PER_COMPONENT=10000``,
  ``DEFAULT_MAX_EVENTS_PER_TENANT=20000``,
  ``HARD_MAX_EVENTS_PER_TENANT=100000``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``,
  ``MAX_LIST_OFFSET=100000``, ``REDACTED='[REDACTED]'``.
- ``PilotStatusComponentRegistry(path, *, now=None, id_generator=None,
  max_components_per_tenant=200, max_changes_per_component=2000,
  max_events_per_tenant=20000)`` (aliases ``PilotStatusComponentStore``,
  ``StatusComponentRegistry``, ``StatusComponentStore``) stores immutable
  component registrations, append-only status-change history and append-only
  audit events in private SQLite via ``prepare_private_sqlite`` (0600 file /
  0700 directory, ``:memory:``, context manager, idempotent close; invalid/
  empty/directory/symlink paths rejected before touching parents; closed stores
  refuse all operations). Coordinated wiring may pass the existing private
  ``pilot.sqlite3`` path so backup snapshots include the three tables without
  another DB file. SQLite triggers reject component UPDATE/DELETE, change
  UPDATE/DELETE and event UPDATE/DELETE. No secret, credential, email, contact,
  customer, price or currency columns exist.
- ``register_component(tenant_id, *, component_label,
  initial_status='operational', changed_at=None, actor=None, at=None,
  component_id=None, **extra)``: validates clean bounded tenant, secret/PII/
  URL-free bounded component label (trimmed display + NFKC/whitespace/casefold
  key; max 120 chars; unique per tenant, same label independently allowed in
  another tenant), allowlisted status label, bounded redacted actor (default
  ``system``; secret/PII/URL-like actor stored ``'[REDACTED]'``), optional
  ``cmp_<24hex>`` id, explicit aware ``at`` or injected clock and timezone-aware
  ``changed_at`` (default recording instant; must not be after recording
  instant). Extra keyword fields raise fixed ``'Unsupported fields are not
  accepted'``. Atomically inside ``BEGIN IMMEDIATE`` checks per-tenant
  component/event caps, duplicate label/id (409 ``'Status component already
  exists'``), inserts immutable component + sequence-1 initial status change
  (``previous_status=None``) + one ``component_registered`` audit event, and
  returns public component metadata. Caps raise fixed 409 messages; no partial
  rows/events remain on any error.
- ``record_status_change(tenant_id, component_id, status, *, changed_at=None,
  actor=None, at=None, change_id=None, **extra)`` (alias ``change_status``):
  validates clean tenant/component/allowlisted status/actor/optional
  ``chg_<24hex>`` id/explicit or injected recording instant and timezone-aware
  ``changed_at`` (default recording instant); must not be after recording
  instant and must be strictly after the component's latest change (fixed
  ``'changed_at must be after the latest change'``), keeping append-only history
  strictly chronological. Missing/foreign component raises fixed 404
  ``'Status component not found'``; duplicate explicit change id raises fixed
  409 ``'Status change already exists'``; per-component change cap and
  per-tenant event cap are enforced transactionally. Appends one status-change
  row (monotonic ``sequence``, ``previous_status``, ``status``, ``changed_at``,
  ``recorded_at``, ``recorded_by``) + one ``status_changed`` audit event and
  returns public change metadata (keys ``change_id``, ``tenant_id``,
  ``component_id``, ``sequence``, ``status``, ``previous_status``,
  ``changed_at``, ``recorded_at``, ``recorded_by``, ``record_source``,
  ``public_status_page=False``, ``real_uptime_claim=False``,
  ``notification_sent=False``, ``email_sent=False``, ``external_calls=0``).
- Reads at explicit aware UTC ``at`` or injected clock instant (evaluated
  instant normalized UTC):
  * ``get_component(tenant_id, component_id, *, at=None)`` returns own-tenant
    public metadata or ``None`` for missing/foreign ids. Public keys:
    ``component_id``, ``tenant_id``, ``component_label``, ``current_status``
    (latest change with ``changed_at <= at``, or ``None`` if at precedes first
    recorded change), ``current_since`` (ISO changed_at of that change or
    ``None``), ``is_operational``/``is_degraded``/``is_outage``/
    ``is_maintenance``, ``status_change_count`` (all recorded changes),
    ``visible_change_count`` (changes effective at ``at``), ``registered_at``,
    ``registered_by``, ``evaluated_at``, ``record_source``,
    ``public_status_page=False``, ``real_uptime_claim=False``,
    ``notification_sent=False``, ``email_sent=False``, ``external_calls=0``.
  * ``list_components(tenant_id, *, status=None, limit=200, offset=0,
    at=None)`` returns ``{'items','count','evaluated_at'}`` ordered
    ``component_key``/``component_id`` ascending with validated computed-status
    filter and strict bounded pagination.
  * ``status_summary(tenant_id, *, at=None)`` returns own-tenant computed
    current-status counts ``{'tenant_id','evaluated_at','total','operational',
    'degraded','outage','maintenance','unclassified'}``.
  * ``list_changes(tenant_id, component_id, *, limit=200, offset=0)`` (aliases
    ``list_status_changes``, ``status_history``) returns chronological own-
    tenant status-change records (empty for missing/foreign component);
    ``get_change(tenant_id, change_id)`` returns one own change or ``None``.
    ``list_events(tenant_id, *, component_id=None, action=None, limit=200,
    offset=0)`` (aliases ``list_audit``, ``event_history``) returns
    chronological append-only audit event rows with keys ``event_id``,
    ``tenant_id``, ``component_id``, ``action``, ``actor``, ``at``, ``detail``
    (structural status/timestamp/sequence only; no secrets/labels), flags and
    ``record_source``. All queries are own-tenant filtered; foreign/missing ids
    are indistinguishable.
- Uptime-window rollups compose A325 ``pilot_availability.evaluate_availability``
  (unchanged) over the component's caller-supplied status-change history:
  * ``uptime_window(tenant_id, component_id, *, period_start, period_end=None,
    at=None)`` (alias ``component_uptime_window``) validates period bounds
    (injected clock or explicit aware ``at`` is evaluation instant; omitted
    ``period_end`` equals evaluation instant; ``period_end > period_start`` and
    ``period_end <= evaluation instant``); missing/foreign component raises 404.
    Builds non-overlapping status segments by clipping each change's interval
    ``[changed_at, next_changed_at)`` to ``[period_start, period_end)``; time
    before the first change is ``unclassified``. Passes known status segments
    as ``uptime_windows`` and non-operational segments
    (degraded/outage/maintenance) as ``incident_windows`` to A325
    ``evaluate_availability`` (``now=evaluated_at``), so only synthetic
    ``operational`` time counts as uptime; no real uptime claim is made.
    Returns fixed keys ``tenant_id``, ``component_id``, ``component_label``,
    ``period_start``, ``period_end``, ``evaluated_at``,
    ``period_microseconds``, ``known_microseconds``,
    ``unclassified_microseconds``, ``uptime_microseconds``,
    ``downtime_microseconds``, ``uptime_percent``, ``uptime_ratio``,
    ``status_microseconds`` (operational/degraded/outage/maintenance/
    unclassified integer microseconds), ``status_segments`` (chronological
    clipped status segments with start/end/status/duration_microseconds),
    ``availability_basis`` (``'synthetic_status_history_operational_is_uptime'``),
    ``availability_report`` (embedded A325 report), ``composition``,
    ``record_source``, ``public_status_page=False``,
    ``real_uptime_claim=False``, ``notification_sent=False``,
    ``email_sent=False``, ``external_calls=0``.
  * ``uptime_rollup(tenant_id, *, period_start, period_end=None, at=None)``
    (alias ``tenant_uptime_rollup``) computes the same per-component rollup for
    every own-tenant component (bounded; sorted by component_id) and returns
    ``{'tenant_id','period_start','period_end','evaluated_at',
    'component_count','items','aggregate_period_microseconds',
    'aggregate_uptime_microseconds','aggregate_downtime_microseconds',
    'aggregate_uptime_percent','aggregate_uptime_ratio',
    'aggregate_status_microseconds', ...synthetic flags}``; with no components
    percentages/ratios are ``None`` and aggregate microseconds are 0.
- All validation/scope/clock/generator/storage/composition errors are fixed
  secret-free non-echoing errors with status/code attributes. No network,
  provider, deployment, package install, public status page, notification,
  email, mail transport or external action occurs; synthetic tests only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .pilot_availability import AvailabilityError, evaluate_availability
from .tenant_auth import prepare_private_sqlite

COMPONENTS_TABLE = 'pilot_status_components'
CHANGES_TABLE = 'pilot_status_component_changes'
EVENTS_TABLE = 'pilot_status_component_events'
COMPONENT_ID_PREFIX = 'cmp_'
COMPONENT_ID_PATTERN = r'^cmp_[0-9a-f]{24}$'
CHANGE_ID_PREFIX = 'chg_'
CHANGE_ID_PATTERN = r'^chg_[0-9a-f]{24}$'
COMPONENT_STATUSES = ('operational', 'degraded', 'outage', 'maintenance')
EVENT_ACTIONS = ('component_registered', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_COMPONENTS_PER_TENANT = 200
HARD_MAX_COMPONENTS_PER_TENANT = 1000
DEFAULT_MAX_CHANGES_PER_COMPONENT = 2000
HARD_MAX_CHANGES_PER_COMPONENT = 10000
DEFAULT_MAX_EVENTS_PER_TENANT = 20000
HARD_MAX_EVENTS_PER_TENANT = 100000
MAX_TENANT_ID_LENGTH = 200
MAX_COMPONENT_LABEL_CHARS = 120
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
AVAILABILITY_BASIS = 'synthetic_status_history_operational_is_uptime'
COMPOSITION = (
    'pilot_availability.evaluate_availability over caller-supplied status '
    'history windows; operational is uptime, non-operational statuses are '
    'incident/downtime; synthetic deterministic report only'
)
STATUS_KEY_ORDER = COMPONENT_STATUSES + ('unclassified',)

_COMPONENT_ID_RE = re.compile(COMPONENT_ID_PATTERN)
_CHANGE_ID_RE = re.compile(CHANGE_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)'
    r'(?:atlasiq_pilot_session|atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_status_components (
    tenant_id TEXT NOT NULL,
    component_id TEXT NOT NULL,
    component_label TEXT NOT NULL,
    component_key TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    registered_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, component_id),
    UNIQUE(tenant_id, component_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_status_components_tenant_label
    ON pilot_status_components(tenant_id, component_key, component_id);
CREATE TABLE IF NOT EXISTS pilot_status_component_changes (
    tenant_id TEXT NOT NULL,
    component_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence >= 1),
    change_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'operational','degraded','outage','maintenance')),
    previous_status TEXT CHECK(previous_status IS NULL OR previous_status IN (
        'operational','degraded','outage','maintenance')),
    changed_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, change_id),
    UNIQUE(tenant_id, component_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_pilot_status_component_changes_timeline
    ON pilot_status_component_changes(
        tenant_id, component_id, sequence, changed_at);
CREATE TABLE IF NOT EXISTS pilot_status_component_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    component_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'component_registered','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_status_component_events_tenant
    ON pilot_status_component_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_components_no_update
    BEFORE UPDATE ON pilot_status_components
    BEGIN SELECT RAISE(ABORT, 'pilot status components are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_components_no_delete
    BEFORE DELETE ON pilot_status_components
    BEGIN SELECT RAISE(ABORT, 'pilot status components are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_component_changes_no_update
    BEFORE UPDATE ON pilot_status_component_changes
    BEGIN SELECT RAISE(ABORT, 'pilot status component history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_component_changes_no_delete
    BEFORE DELETE ON pilot_status_component_changes
    BEGIN SELECT RAISE(ABORT, 'pilot status component history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_component_events_no_update
    BEFORE UPDATE ON pilot_status_component_events
    BEGIN SELECT RAISE(ABORT, 'pilot status component events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_status_component_events_no_delete
    BEFORE DELETE ON pilot_status_component_events
    BEGIN SELECT RAISE(ABORT, 'pilot status component events are append-only'); END;
"""


class StatusComponentError(ValueError):
    """Fixed, secret-free status component error base."""

    status = 400
    code = 'status_component_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class StatusComponentValidationError(StatusComponentError):
    status = 422
    code = 'status_component_validation_error'


class StatusComponentNotFoundError(StatusComponentError):
    status = 404
    code = 'status_component_not_found'


class StatusComponentConflictError(StatusComponentError):
    status = 409
    code = 'status_component_conflict'


class StatusComponentLimitError(StatusComponentError):
    status = 409
    code = 'status_component_limit_reached'


class StatusComponentStorageError(StatusComponentError):
    status = 503
    code = 'status_component_storage_unavailable'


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
        raise StatusComponentValidationError(
            'A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise StatusComponentValidationError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_component_label(value):
    if not isinstance(value, str):
        raise StatusComponentValidationError(
            'component_label must be a string')
    if not _valid_utf8(value) or _has_control(value):
        raise StatusComponentValidationError('component_label is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise StatusComponentValidationError(
            'component_label must not be empty')
    if len(cleaned) > MAX_COMPONENT_LABEL_CHARS:
        raise StatusComponentValidationError(
            'component_label must be at most '
            f'{MAX_COMPONENT_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise StatusComponentValidationError(
            'component_label must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > MAX_COMPONENT_LABEL_CHARS:
        raise StatusComponentValidationError('component_label is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise StatusComponentValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise StatusComponentValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise StatusComponentValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_status(value):
    if not isinstance(value, str) or value not in COMPONENT_STATUSES:
        raise StatusComponentValidationError(
            'status must be one of: ' + ', '.join(COMPONENT_STATUSES))
    return value


def _clean_component_id(value):
    if (not isinstance(value, str)
            or _COMPONENT_ID_RE.fullmatch(value) is None):
        raise StatusComponentValidationError('component_id is invalid')
    return value


def _clean_change_id(value):
    if (not isinstance(value, str)
            or _CHANGE_ID_RE.fullmatch(value) is None):
        raise StatusComponentValidationError('change_id is invalid')
    return value


def _clean_filter(value, allowlist, label):
    if not isinstance(value, str) or value not in allowlist:
        raise StatusComponentValidationError(
            label + ' must be one of: ' + ', '.join(allowlist))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise StatusComponentValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise StatusComponentValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise StatusComponentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise StatusComponentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise StatusComponentValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise StatusComponentValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise StatusComponentValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise StatusComponentValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise StatusComponentValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise StatusComponentValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _from_iso(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise StatusComponentStorageError(
            'Status component registry storage unavailable') from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise StatusComponentStorageError(
            'Status component registry storage unavailable')
    return parsed.astimezone(timezone.utc)


def _delta_us(start, end):
    delta = end - start
    if delta.total_seconds() < 0:
        return 0
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


def _synthetic_flags():
    return {
        'record_source': RECORD_SOURCE,
        'public_status_page': False,
        'real_uptime_claim': False,
        'notification_sent': False,
        'email_sent': False,
        'external_calls': 0,
    }


class PilotStatusComponentRegistry:
    """Private SQLite tenant status component registry and change ledger."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_components_per_tenant=DEFAULT_MAX_COMPONENTS_PER_TENANT,
                 max_changes_per_component=DEFAULT_MAX_CHANGES_PER_COMPONENT,
                 max_events_per_tenant=DEFAULT_MAX_EVENTS_PER_TENANT):
        if now is not None and not callable(now):
            raise StatusComponentValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise StatusComponentValidationError(
                'id_generator must be callable')
        for value, label, upper in (
                (max_components_per_tenant,
                 'max_components_per_tenant', HARD_MAX_COMPONENTS_PER_TENANT),
                (max_changes_per_component,
                 'max_changes_per_component', HARD_MAX_CHANGES_PER_COMPONENT),
                (max_events_per_tenant,
                 'max_events_per_tenant', HARD_MAX_EVENTS_PER_TENANT)):
            if type(value) is not int or not 1 <= value <= upper:
                raise StatusComponentValidationError(
                    f'{label} must be an integer from 1 to {upper}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_components_per_tenant = max_components_per_tenant
        self.max_changes_per_component = max_changes_per_component
        self.max_events_per_tenant = max_events_per_tenant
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
            raise StatusComponentStorageError(
                'Status component registry storage unavailable') from None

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
            raise StatusComponentStorageError(
                'Status component registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise StatusComponentValidationError(
                'Status component registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Status component registry clock')
        except StatusComponentValidationError:
            raise StatusComponentValidationError(
                'Status component registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id, prefix, label):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = prefix + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(prefix)
                except Exception:
                    raise StatusComponentValidationError(
                        f'{label} generator is invalid') from None
                pattern = (
                    _COMPONENT_ID_RE if prefix == COMPONENT_ID_PREFIX
                    else _CHANGE_ID_RE)
                if (not isinstance(candidate, str)
                        or pattern.fullmatch(candidate) is None):
                    raise StatusComponentValidationError(
                        f'{label} generator is invalid')
            if prefix == COMPONENT_ID_PREFIX:
                existing = self._db.execute(
                    f'SELECT 1 FROM {COMPONENTS_TABLE}'
                    ' WHERE tenant_id=? AND component_id=?',
                    (tenant_id, candidate)).fetchone()
            else:
                existing = self._db.execute(
                    f'SELECT 1 FROM {CHANGES_TABLE}'
                    ' WHERE tenant_id=? AND change_id=?',
                    (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise StatusComponentStorageError(
            f'Could not allocate {label}')

    def _component_public(self, row, changes, instant):
        visible = []
        for change in changes:
            changed = _from_iso(change['changed_at'])
            if changed <= instant:
                visible.append((changed, change))
        if visible:
            current_since, latest = max(visible, key=lambda item: (
                item[0], int(item[1]['sequence'])))
            current_status = latest['status']
            current_since_iso = latest['changed_at']
        else:
            current_since = None
            current_status = None
            current_since_iso = None
        result = {
            'component_id': row['component_id'],
            'tenant_id': row['tenant_id'],
            'component_label': row['component_label'],
            'current_status': current_status,
            'current_since': current_since_iso,
            'is_operational': current_status == 'operational',
            'is_degraded': current_status == 'degraded',
            'is_outage': current_status == 'outage',
            'is_maintenance': current_status == 'maintenance',
            'status_change_count': len(changes),
            'visible_change_count': len(visible),
            'registered_at': row['registered_at'],
            'registered_by': row['registered_by'],
            'evaluated_at': _iso(instant),
        }
        result.update(_synthetic_flags())
        return result

    @staticmethod
    def _change_public(row):
        return {
            'change_id': row['change_id'],
            'tenant_id': row['tenant_id'],
            'component_id': row['component_id'],
            'sequence': int(row['sequence']),
            'status': row['status'],
            'previous_status': row['previous_status'],
            'changed_at': row['changed_at'],
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
            **_synthetic_flags(),
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise StatusComponentStorageError(
                'Status component registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise StatusComponentStorageError(
                'Status component registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'component_id': row['component_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
            **_synthetic_flags(),
        }

    def _fetch_component_row_locked(self, tenant_id, component_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {COMPONENTS_TABLE}'
                ' WHERE tenant_id=? AND component_id=?',
                (tenant_id, component_id)).fetchone()
        except sqlite3.Error:
            raise StatusComponentStorageError(
                'Status component registry storage unavailable') from None

    def _fetch_changes_locked(self, tenant_id, component_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {CHANGES_TABLE}'
                ' WHERE tenant_id=? AND component_id=?'
                ' ORDER BY sequence ASC',
                (tenant_id, component_id)).fetchall()
        except sqlite3.Error:
            raise StatusComponentStorageError(
                'Status component registry storage unavailable') from None

    def _count_events_locked(self, tenant_id):
        try:
            row = self._db.execute(
                f'SELECT COUNT(*) FROM {EVENTS_TABLE}'
                ' WHERE tenant_id=?', (tenant_id,)).fetchone()
        except sqlite3.Error:
            raise StatusComponentStorageError(
                'Status component registry storage unavailable') from None
        return int(row[0])

    def register_component(self, tenant_id, *, component_label,
                           initial_status='operational', changed_at=None,
                           actor=None, at=None, component_id=None, **extra):
        """Register one immutable component with initial status change/event."""
        if extra:
            raise StatusComponentValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        label_display, label_key = _clean_component_label(component_label)
        status = _clean_status(initial_status)
        actor = _clean_actor(actor)
        explicit_id = (
            None if component_id is None
            else _clean_component_id(component_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            changed = (
                moment if changed_at is None
                else _coerce_instant(changed_at, 'changed_at'))
            if changed > moment:
                raise StatusComponentValidationError(
                    'changed_at must not be after the current time')
            moment_iso = _iso(moment)
            changed_iso = _iso(changed)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {COMPONENTS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_components_per_tenant:
                    self._rollback_quietly()
                    raise StatusComponentLimitError(
                        'Status component limit reached for this tenant')
                if self._count_events_locked(
                        tenant_id) >= self.max_events_per_tenant:
                    self._rollback_quietly()
                    raise StatusComponentLimitError(
                        'Status component event limit reached for this tenant')
                duplicate_label = self._db.execute(
                    f'SELECT 1 FROM {COMPONENTS_TABLE}'
                    ' WHERE tenant_id=? AND component_key=?',
                    (tenant_id, label_key)).fetchone()
                if duplicate_label is not None:
                    self._rollback_quietly()
                    raise StatusComponentConflictError(
                        'Status component already exists')
                if explicit_id is not None:
                    if self._fetch_component_row_locked(
                            tenant_id, explicit_id) is not None:
                        self._rollback_quietly()
                        raise StatusComponentConflictError(
                            'Status component already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(
                        tenant_id, COMPONENT_ID_PREFIX,
                        'status component id')
                initial_change_id = self._new_id_locked(
                    tenant_id, CHANGE_ID_PREFIX, 'status change id')
                self._db.execute(
                    f'INSERT INTO {COMPONENTS_TABLE}('
                    ' tenant_id, component_id, component_label,'
                    ' component_key, registered_at, registered_by)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, allocated_id, label_display, label_key,
                     moment_iso, actor))
                self._db.execute(
                    f'INSERT INTO {CHANGES_TABLE}('
                    ' tenant_id, component_id, sequence, change_id, status,'
                    ' previous_status, changed_at, recorded_at, recorded_by)'
                    ' VALUES(?,?,1,?,?,NULL,?,?,?)',
                    (tenant_id, allocated_id, initial_change_id, status,
                     changed_iso, moment_iso, actor))
                detail = {
                    'initial_status': status,
                    'changed_at': changed_iso,
                    'sequence': 1,
                }
                self._db.execute(
                    f'INSERT INTO {EVENTS_TABLE}('
                    ' tenant_id, component_id, action, actor, at, detail)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, allocated_id, 'component_registered',
                     actor, moment_iso, _canonical_json(detail)))
                component_row = self._fetch_component_row_locked(
                    tenant_id, allocated_id)
                changes = self._fetch_changes_locked(
                    tenant_id, allocated_id)
                self._db.commit()
            except StatusComponentError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise StatusComponentConflictError(
                    'Status component already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            if component_row is None:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable')
            return self._component_public(component_row, changes, moment)

    def record_status_change(self, tenant_id, component_id, status, *,
                             changed_at=None, actor=None, at=None,
                             change_id=None, **extra):
        """Append one caller-supplied chronological status change + event."""
        if extra:
            raise StatusComponentValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        component_id = _clean_component_id(component_id)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        explicit_id = (
            None if change_id is None else _clean_change_id(change_id))
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            changed = (
                moment if changed_at is None
                else _coerce_instant(changed_at, 'changed_at'))
            if changed > moment:
                raise StatusComponentValidationError(
                    'changed_at must not be after the current time')
            moment_iso = _iso(moment)
            changed_iso = _iso(changed)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                component_row = self._fetch_component_row_locked(
                    tenant_id, component_id)
                if component_row is None:
                    self._rollback_quietly()
                    raise StatusComponentNotFoundError(
                        'Status component not found')
                latest = self._db.execute(
                    f'SELECT * FROM {CHANGES_TABLE}'
                    ' WHERE tenant_id=? AND component_id=?'
                    ' ORDER BY sequence DESC LIMIT 1',
                    (tenant_id, component_id)).fetchone()
                if latest is None:
                    self._rollback_quietly()
                    raise StatusComponentStorageError(
                        'Status component registry storage unavailable')
                latest_changed = _from_iso(latest['changed_at'])
                if changed <= latest_changed:
                    self._rollback_quietly()
                    raise StatusComponentValidationError(
                        'changed_at must be after the latest change')
                next_sequence = int(latest['sequence']) + 1
                if next_sequence > self.max_changes_per_component:
                    self._rollback_quietly()
                    raise StatusComponentLimitError(
                        'Status change limit reached for this component')
                if self._count_events_locked(
                        tenant_id) >= self.max_events_per_tenant:
                    self._rollback_quietly()
                    raise StatusComponentLimitError(
                        'Status component event limit reached for this tenant')
                if explicit_id is not None:
                    duplicate = self._db.execute(
                        f'SELECT 1 FROM {CHANGES_TABLE}'
                        ' WHERE tenant_id=? AND change_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if duplicate is not None:
                        self._rollback_quietly()
                        raise StatusComponentConflictError(
                            'Status change already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(
                        tenant_id, CHANGE_ID_PREFIX, 'status change id')
                previous_status = latest['status']
                self._db.execute(
                    f'INSERT INTO {CHANGES_TABLE}('
                    ' tenant_id, component_id, sequence, change_id, status,'
                    ' previous_status, changed_at, recorded_at, recorded_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?)',
                    (tenant_id, component_id, next_sequence, allocated_id,
                     status, previous_status, changed_iso, moment_iso, actor))
                detail = {
                    'previous_status': previous_status,
                    'new_status': status,
                    'changed_at': changed_iso,
                    'sequence': next_sequence,
                }
                self._db.execute(
                    f'INSERT INTO {EVENTS_TABLE}('
                    ' tenant_id, component_id, action, actor, at, detail)'
                    ' VALUES(?,?,?,?,?,?)',
                    (tenant_id, component_id, 'status_changed', actor,
                     moment_iso, _canonical_json(detail)))
                inserted = self._db.execute(
                    f'SELECT * FROM {CHANGES_TABLE}'
                    ' WHERE tenant_id=? AND change_id=?',
                    (tenant_id, allocated_id)).fetchone()
                self._db.commit()
            except StatusComponentError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise StatusComponentConflictError(
                    'Status change already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            if inserted is None:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable')
            return self._change_public(inserted)

    change_status = record_status_change

    def get_component(self, tenant_id, component_id, *, at=None):
        """Return own-tenant component public metadata or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        component_id = _clean_component_id(component_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_component_row_locked(tenant_id, component_id)
            if row is None:
                return None
            changes = self._fetch_changes_locked(tenant_id, component_id)
            return self._component_public(row, changes, moment)

    def list_components(self, tenant_id, *, status=None,
                        limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant components with computed current-status filter."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {COMPONENTS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY component_key ASC, component_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            items = []
            for row in rows:
                changes = self._fetch_changes_locked(
                    tenant_id, row['component_id'])
                public = self._component_public(row, changes, moment)
                if status is None or public['current_status'] == status:
                    items.append(public)
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
            }

    def status_summary(self, tenant_id, *, at=None):
        """Return own-tenant computed current-status counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {COMPONENTS_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            counts = {key: 0 for key in STATUS_KEY_ORDER}
            for row in rows:
                changes = self._fetch_changes_locked(
                    tenant_id, row['component_id'])
                public = self._component_public(row, changes, moment)
                key = public['current_status'] or 'unclassified'
                counts[key] += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'total': len(rows),
                'operational': counts['operational'],
                'degraded': counts['degraded'],
                'outage': counts['outage'],
                'maintenance': counts['maintenance'],
                'unclassified': counts['unclassified'],
            }

    def list_changes(self, tenant_id, component_id, *,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant status-change history."""
        tenant_id = _clean_tenant_id(tenant_id)
        component_id = _clean_component_id(component_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {CHANGES_TABLE}'
                    ' WHERE tenant_id=? AND component_id=?'
                    ' ORDER BY sequence ASC LIMIT ? OFFSET ?',
                    (tenant_id, component_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            return [self._change_public(row) for row in rows]

    list_status_changes = list_changes
    status_history = list_changes

    def get_change(self, tenant_id, change_id):
        """Return one own-tenant status-change record or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        change_id = _clean_change_id(change_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {CHANGES_TABLE}'
                    ' WHERE tenant_id=? AND change_id=?',
                    (tenant_id, change_id)).fetchone()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            return None if row is None else self._change_public(row)

    def list_events(self, tenant_id, *, component_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if component_id is not None:
            clauses.append('component_id=?')
            params.append(_clean_component_id(component_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_filter(action, EVENT_ACTIONS, 'action'))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            return [self._event_public(row) for row in rows]

    list_audit = list_events
    event_history = list_events

    def _uptime_window_locked(self, tenant_id, component_row, moment,
                              period_start, period_end):
        component_id = component_row['component_id']
        changes = self._fetch_changes_locked(tenant_id, component_id)
        period_us = _delta_us(period_start, period_end)
        if period_us <= 0:
            raise StatusComponentValidationError(
                'period_end must be after period_start')
        segments = []
        for index, change in enumerate(changes):
            changed = _from_iso(change['changed_at'])
            next_changed = (
                _from_iso(changes[index + 1]['changed_at'])
                if index + 1 < len(changes) else period_end)
            start = max(changed, period_start)
            end = min(next_changed, period_end)
            if start < end:
                segments.append({
                    'status': change['status'],
                    'start': start,
                    'end': end,
                    'duration_microseconds': _delta_us(start, end),
                })
        segments.sort(key=lambda item: (item['start'], item['end']))
        status_microseconds = {key: 0 for key in STATUS_KEY_ORDER}
        for segment in segments:
            status_microseconds[segment['status']] += (
                segment['duration_microseconds'])
        known_us = sum(segment['duration_microseconds']
                       for segment in segments)
        unclassified_us = period_us - known_us
        if unclassified_us < 0:
            raise StatusComponentStorageError(
                'Status component registry storage unavailable')
        status_microseconds['unclassified'] = unclassified_us
        known_windows = [
            (segment['start'], segment['end']) for segment in segments]
        non_operational_windows = [
            (segment['start'], segment['end'])
            for segment in segments
            if segment['status'] != 'operational']
        try:
            report = evaluate_availability(
                tenant_id, period_start=period_start, period_end=period_end,
                uptime_windows=known_windows,
                incident_windows=non_operational_windows,
                target_percent=None, now=moment)
        except AvailabilityError:
            raise StatusComponentValidationError(
                'Status component uptime computation failed') from None
        if ('uptime_microseconds' not in report
                or 'availability_percent' not in report
                or 'availability_ratio' not in report):
            raise StatusComponentStorageError(
                'Status component registry storage unavailable')
        result = {
            'tenant_id': tenant_id,
            'component_id': component_id,
            'component_label': component_row['component_label'],
            'period_start': _iso(period_start),
            'period_end': _iso(period_end),
            'evaluated_at': _iso(moment),
            'period_microseconds': int(report['period_microseconds']),
            'known_microseconds': known_us,
            'unclassified_microseconds': unclassified_us,
            'uptime_microseconds': int(report['uptime_microseconds']),
            'downtime_microseconds': int(report['downtime_microseconds']),
            'uptime_percent': report['availability_percent'],
            'uptime_ratio': report['availability_ratio'],
            'status_microseconds': status_microseconds,
            'status_segments': [
                {
                    'status': segment['status'],
                    'start': _iso(segment['start']),
                    'end': _iso(segment['end']),
                    'duration_microseconds':
                        segment['duration_microseconds'],
                }
                for segment in segments
            ],
            'availability_basis': AVAILABILITY_BASIS,
            'availability_report': report,
            'composition': COMPOSITION,
        }
        result.update(_synthetic_flags())
        return result

    def _resolve_period(self, period_start, period_end, moment):
        start = _coerce_instant(period_start, 'period_start')
        end = (
            moment if period_end is None
            else _coerce_instant(period_end, 'period_end'))
        if end <= start:
            raise StatusComponentValidationError(
                'period_end must be after period_start')
        if end > moment:
            raise StatusComponentValidationError(
                'period_end must not be after the evaluation time')
        return start, end

    def uptime_window(self, tenant_id, component_id, *, period_start,
                      period_end=None, at=None):
        """Deterministic synthetic uptime rollup composed from A325."""
        tenant_id = _clean_tenant_id(tenant_id)
        component_id = _clean_component_id(component_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            start, end = self._resolve_period(
                period_start, period_end, moment)
            row = self._fetch_component_row_locked(tenant_id, component_id)
            if row is None:
                raise StatusComponentNotFoundError(
                    'Status component not found')
            return self._uptime_window_locked(
                tenant_id, row, moment, start, end)

    component_uptime_window = uptime_window

    def uptime_rollup(self, tenant_id, *, period_start, period_end=None,
                      at=None):
        """Tenant-wide deterministic uptime-window rollup over components."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            start, end = self._resolve_period(
                period_start, period_end, moment)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {COMPONENTS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY component_id ASC', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise StatusComponentStorageError(
                    'Status component registry storage unavailable') from None
            items = [
                self._uptime_window_locked(
                    tenant_id, row, moment, start, end)
                for row in rows
            ]
            aggregate_status = {key: 0 for key in STATUS_KEY_ORDER}
            for item in items:
                for key in STATUS_KEY_ORDER:
                    aggregate_status[key] += item['status_microseconds'][key]
            aggregate_period = sum(
                item['period_microseconds'] for item in items)
            aggregate_uptime = sum(
                item['uptime_microseconds'] for item in items)
            aggregate_downtime = sum(
                item['downtime_microseconds'] for item in items)
            if aggregate_period > 0:
                aggregate_percent = (
                    aggregate_uptime * 100.0 / aggregate_period)
                aggregate_ratio = aggregate_uptime / aggregate_period
            else:
                aggregate_percent = None
                aggregate_ratio = None
            result = {
                'tenant_id': tenant_id,
                'period_start': _iso(start),
                'period_end': _iso(end),
                'evaluated_at': _iso(moment),
                'component_count': len(items),
                'items': items,
                'aggregate_period_microseconds': aggregate_period,
                'aggregate_uptime_microseconds': aggregate_uptime,
                'aggregate_downtime_microseconds': aggregate_downtime,
                'aggregate_uptime_percent': aggregate_percent,
                'aggregate_uptime_ratio': aggregate_ratio,
                'aggregate_status_microseconds': aggregate_status,
                'availability_basis': AVAILABILITY_BASIS,
                'composition': COMPOSITION,
            }
            result.update(_synthetic_flags())
            return result

    tenant_uptime_rollup = uptime_rollup


PilotStatusComponentStore = PilotStatusComponentRegistry
StatusComponentRegistry = PilotStatusComponentRegistry
StatusComponentStore = PilotStatusComponentRegistry

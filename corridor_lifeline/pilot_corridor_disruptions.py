"""Tenant-scoped pilot corridor disruption registry backend (A374, stdlib only).

Audit of existing route/incident/availability code before this module (2026-12-21):
- ``pilot_route_registry.py`` (A360) stores tenant-scoped fuel-delivery route
  records (origin/destination site labels, distance/transit, alternate route
  label, active/suspended/retired lifecycle, append-only events). It has no
  corridor disruption records, disruption type labels, reported/effective/
  cleared times, reported/confirmed/cleared/cancelled lifecycle, severity/
  source labels, active-as-at query or route-filtered disruption listing; this
  module does not duplicate or FK-couple to route records.
- ``pilot_incidents.py`` (A321) stores tenant incidents with states open/
  acknowledged/escalated/resolved, acknowledgement/escalation timers,
  title/description/notes and fixed incident severity levels. It is an
  incident escalation workflow, not a corridor/route disruption timeline with
  caller-supplied type/severity/source labels, effective/cleared times,
  reported/confirmed/cleared/cancelled lifecycle or active-as-at listing; no
  timer/escalation/incident table logic is duplicated.
- ``pilot_availability.py`` (A325) computes window-based availability reports
  from synthetic uptime/incident windows; it holds no disruption records,
  lifecycle transitions, labels, active-as-at query or audit history.
- ``mapped_route.py``/``road_watch.py``/``road_monitor.py``/``weather.py`` and
  the legacy demo closure score are shared demonstration geometry/provider/
  forecast/closures surfaces outside tenant scope. ``pilot_import_validation.py``
  validates optional corridor CSV fields in dry-run only (no tenant registry,
  lifecycle, active-as-at or history) and ``pilot_import_mappings.py`` stores
  CSV mapping templates. This module imports none of them, makes NO network or
  live road/weather/provider call, and accepts caller-supplied labels only.
  Existing tests (A173) confirm pilot runway/options have no closure input/
  status/forecast; this module is a standalone synthetic/caller-supplied
  registry and does not modify runway/options or claim a real closure exists.
- No existing tenant-scoped corridor disruption registry capability was found,
  so A374 adds ONE standalone stdlib module + tests without editing
  ``mining_server.py``, ``scripts/atlasiq``, route/incident/availability/
  weather/road modules, frontend/UI/styles/templates or other lane files.

Honesty boundary (caller-supplied labels only):
- Every label stored here (corridor/route label, disruption type label such as
  "closure"/"flood"/"fire", severity label, source label) is caller-supplied
  operator/synthetic text only. The module never fetches live road/weather/
  provider data, never validates a real road or closure, and never asserts that
  a real closure/disruption exists. ``disruption_type_label`` is an arbitrary
  bounded label, not a verified fact; public records carry
  ``caller_supplied_labels_only=True`` and ``external_calls=0``. Source label is
  a bounded text label only (not a URL fetch/contact channel). Synthetic temp
  SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- ``PilotCorridorDisruptionRegistry(path, *, now=None, id_generator=None)``
  (aliases ``PilotCorridorDisruptionRegistryStore``/
  ``CorridorDisruptionRegistry``/``DisruptionRegistry``) persists private
  SQLite tables ``pilot_corridor_disruptions`` and append-only
  ``pilot_corridor_disruption_events`` via ``prepare_private_sqlite`` (0600
  file / 0700 directory; ``:memory:``; context manager; idempotent close;
  closed/invalid storage raises fixed 503 error) so callers may pass the
  existing private ``pilot.sqlite3`` path for future wiring without a new DB
  file. Disruption ids default ``disr_<24 lowercase hex>`` or optional callable
  ``id_generator(prefix)``; identity is scoped by ``(tenant_id,
  disruption_id)`` and same ids/labels may exist independently in another
  tenant. No coordinates, customer identities, contact/email, pricing, live
  feed payloads, attachments or free-text note columns exist.
- Record fields: ``tenant_id``, ``disruption_id``, caller-supplied
  ``corridor_route_label`` (trimmed display label preserving case/Unicode;
  NFKC + collapsed-whitespace + casefold filter key; valid UTF-8, control-free,
  nonempty <=160 chars, secret-like rejected), caller-supplied
  ``disruption_type_label`` (same bounded label/key rules; examples
  closure/flood/fire are merely caller labels, not an allowlist or fact),
  ``severity_label`` and ``source_label`` (same bounded secret-free label
  rules/filter labels only), lifecycle ``status`` in ``LIFECYCLE_STATUSES=
  ('reported','confirmed','cleared','cancelled')``, ``reported_at``/
  ``reported_by`` (aware timestamp defaulting to injected clock/explicit
  ``at``; future reported time relative to current instant rejected),
  optional ``effective_at`` (aware timestamp; may be past for retrospective or
  future for planned effect), ``confirmed_at``/``confirmed_by``,
  ``cleared_at``/``cleared_by``, ``cancelled_at``/``cancelled_by``, revision,
  ``updated_at``/``updated_by``, computed ``is_reported``/``is_confirmed``/
  ``is_cleared``/``is_cancelled``/``is_active_as_of`` and fixed honesty fields
  ``caller_supplied_labels_only=True`` / ``external_calls=0``.
- Active-as-of semantics are deterministic read-only temporal evaluation at an
  explicit aware ``as_of`` timestamp or the injected clock (never wall-clock
  hidden state): ``cancelled`` records are never active; for ``reported``/
  ``confirmed``/``cleared`` records the active start is ``max(reported_at,
  effective_at)`` when ``effective_at`` is supplied or ``reported_at`` when it
  is null; a ``reported``/``confirmed`` record is active when ``as_of >=
  active_start``; a ``cleared`` record is active for the half-open window
  ``active_start <= as_of < cleared_at`` (historically active before its
  cleared time, inactive at/after cleared time); before active start it is
  inactive. Exact active start is inclusive, exact cleared time is exclusive.
- ``create_disruption(tenant_id, *, corridor_route_label,
  disruption_type_label, severity_label, source_label, reported_at=None,
  effective_at=None, actor=None, at=None)`` validates clean bounded inputs
  (actor defaults ``system``), rejects unsupported extra fields, resolves the
  current instant from injected clock/explicit aware ``at``, defaults
  ``reported_at`` to that instant or validates an explicit reported time not
  after the current instant, records status ``reported`` revision 1 with
  ``reported_at``/``reported_by`` and optional ``effective_at``, appends one
  fixed ``reported`` event with safe label/time snapshot detail and returns
  public record. Multiple disruptions on the same corridor/route/type are
  allowed (no uniqueness requirement; each has its own id/history).
- Lifecycle transitions are atomic own-tenant operations; each validates actor
  (default system), increments revision, updates ``updated_at``/``updated_by``
  and lifecycle by/timestamp fields, appends exactly one fixed event with
  ``status``/timestamp/revision detail and returns public record evaluated at
  the transition instant. ``confirm_disruption(tenant_id, disruption_id, *,
  actor=None, at=None)`` moves ``reported -> confirmed`` (already confirmed
  raises ``DisruptionStateError('Disruption is already confirmed')``; cleared
  raises ``'Cleared disruption cannot be confirmed'``; cancelled raises
  ``'Cancelled disruption cannot be confirmed'``). ``clear_disruption(tenant_id,
  disruption_id, *, cleared_at=None, actor=None, at=None)`` moves ``reported``/
  ``confirmed -> cleared`` (already cleared raises fixed state error; cancelled
  raises fixed state error); ``cleared_at`` defaults to current transition
  instant or may be explicit aware timestamp not after current instant and not
  before reported/effective time (fixed errors otherwise); confirmed metadata
  is preserved if cleared from confirmed. ``cancel_disruption(tenant_id,
  disruption_id, *, actor=None, at=None)`` moves ``reported``/``confirmed ->
  cancelled`` (already cancelled/cleared fixed state errors). Cleared and
  cancelled are retained terminal states: further transitions raise fixed state
  errors; there is no delete/reopen/arbitrary metadata update API. Missing/
  foreign ids raise generic ``DisruptionNotFoundError('Disruption not found')``
  with no mutation/events; all errors roll back with no writes.
- Read-only queries: ``get_disruption(tenant_id, disruption_id, *, as_of=None)``
  returns public own-tenant record evaluated at clock/``as_of`` or ``None`` for
  missing/foreign. ``list_disruptions(tenant_id, *, status=None,
  corridor_route_label=None, disruption_type_label=None, active=None,
  as_of=None, limit=200, offset=0)`` returns own-tenant records ordered newest
  first (``reported_at DESC, disruption_id DESC``) with validated optional
  lifecycle status, normalized corridor/route or disruption-type label filters,
  strict boolean ``active`` as-of filter, strict bounded pagination 1..500 /
  offset 0..100000 and all rows evaluated at one resolved instant.
  ``active_as_of(tenant_id, as_of=None, *, corridor_route_label=None,
  limit=200, offset=0)`` returns own-tenant records active at ``as_of`` (or
  injected clock when omitted) with optional normalized corridor/route label
  filter and deterministic ordering/pagination. None of these queries writes,
  audits or fetches anything.
- ``list_history(tenant_id, disruption_id=None, *, action=None, limit=200,
  offset=0)`` and aliases ``list_events``/``list_audit``/``get_history`` return
  chronological own-tenant append-only events (``event_id, tenant_id,
  disruption_id, action, actor, at, detail``) with optional disruption/action
  filters (actions ``reported/confirmed/cleared/cancelled``) and strict bounded
  pagination. SQLite triggers reject disruption DELETE, any UPDATE except valid
  lifecycle transitions preserving immutable labels/times/identity/revision
  monotonicity, and any UPDATE/DELETE of event rows.
- Injected clock accepts aware datetime/ISO/epoch or explicit aware ``as_of``/
  ``reported_at``/``effective_at``/``cleared_at``/``at``; naive/non-finite/
  raising clocks/generators fail safely. Validation/not-found/state/storage
  errors are fixed secret-free messages with status/code and never echo raw
  inputs, secrets or paths. No network, email, phone, webhook, provider,
  deployment, background thread or external action exists; no live road/
  weather data is fetched and no real closure is claimed.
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

DISRUPTIONS_TABLE = 'pilot_corridor_disruptions'
EVENTS_TABLE = 'pilot_corridor_disruption_events'
DISRUPTION_ID_PREFIX = 'disr_'
DISRUPTION_ID_PATTERN = r'^disr_[0-9a-f]{24}$'
_DISRUPTION_ID_RE = re.compile(DISRUPTION_ID_PATTERN)
LIFECYCLE_STATUSES = ('reported', 'confirmed', 'cleared', 'cancelled')
EVENT_ACTIONS = ('reported', 'confirmed', 'cleared', 'cancelled')
MAX_TENANT_ID_LENGTH = 200
MAX_DISRUPTION_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_ID_ALLOCATION_ATTEMPTS = 5
CALLER_LABELS_ONLY_NOTICE = (
    'Caller-supplied labels only; this registry does not fetch live road or '
    'weather data and does not assert that a real closure or disruption exists.'
)

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {DISRUPTIONS_TABLE} (
    tenant_id TEXT NOT NULL,
    disruption_id TEXT NOT NULL,
    corridor_route_label TEXT NOT NULL,
    corridor_route_key TEXT NOT NULL,
    disruption_type_label TEXT NOT NULL,
    disruption_type_key TEXT NOT NULL,
    severity_label TEXT NOT NULL,
    source_label TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('reported','confirmed','cleared','cancelled')),
    reported_at TEXT NOT NULL,
    reported_by TEXT NOT NULL,
    effective_at TEXT,
    confirmed_at TEXT,
    confirmed_by TEXT,
    cleared_at TEXT,
    cleared_by TEXT,
    cancelled_at TEXT,
    cancelled_by TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, disruption_id),
    CHECK(
        (status = 'reported' AND confirmed_at IS NULL AND confirmed_by IS NULL
         AND cleared_at IS NULL AND cleared_by IS NULL
         AND cancelled_at IS NULL AND cancelled_by IS NULL)
        OR
        (status = 'confirmed' AND confirmed_at IS NOT NULL
         AND confirmed_by IS NOT NULL AND cleared_at IS NULL
         AND cleared_by IS NULL AND cancelled_at IS NULL
         AND cancelled_by IS NULL)
        OR
        (status = 'cleared' AND cleared_at IS NOT NULL
         AND cleared_by IS NOT NULL AND cancelled_at IS NULL
         AND cancelled_by IS NULL)
        OR
        (status = 'cancelled' AND cancelled_at IS NOT NULL
         AND cancelled_by IS NOT NULL AND cleared_at IS NULL
         AND cleared_by IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_pilot_corridor_disruptions_tenant_reported
    ON {DISRUPTIONS_TABLE}(tenant_id, reported_at DESC, disruption_id DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_corridor_disruptions_tenant_route
    ON {DISRUPTIONS_TABLE}(tenant_id, corridor_route_key, disruption_type_key,
                            status);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    disruption_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('reported','confirmed','cleared','cancelled')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, disruption_id)
        REFERENCES {DISRUPTIONS_TABLE}(tenant_id, disruption_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_corridor_disruption_events_disruption
    ON {EVENTS_TABLE}(tenant_id, disruption_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_corridor_disruptions_no_delete
    BEFORE DELETE ON {DISRUPTIONS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot corridor disruption records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_corridor_disruptions_update_guard
    BEFORE UPDATE ON {DISRUPTIONS_TABLE}
    WHEN NOT (
        OLD.status IN ('reported','confirmed')
        AND NEW.status IN ('confirmed','cleared','cancelled')
        AND NEW.status <> OLD.status
        AND NEW.tenant_id IS OLD.tenant_id
        AND NEW.disruption_id IS OLD.disruption_id
        AND NEW.corridor_route_label IS OLD.corridor_route_label
        AND NEW.corridor_route_key IS OLD.corridor_route_key
        AND NEW.disruption_type_label IS OLD.disruption_type_label
        AND NEW.disruption_type_key IS OLD.disruption_type_key
        AND NEW.severity_label IS OLD.severity_label
        AND NEW.source_label IS OLD.source_label
        AND NEW.reported_at IS OLD.reported_at
        AND NEW.reported_by IS OLD.reported_by
        AND NEW.effective_at IS OLD.effective_at
        AND NEW.revision = OLD.revision + 1
    )
    BEGIN SELECT RAISE(ABORT, 'pilot corridor disruption records are retained and only valid lifecycle transitions are allowed'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_corridor_disruption_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot corridor disruption events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_corridor_disruption_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot corridor disruption events are append-only'); END;
"""


class DisruptionRegistryError(ValueError):
    """Fixed, secret-free corridor disruption registry error base."""

    status = 400
    code = 'disruption_registry_error'


class DisruptionValidationError(DisruptionRegistryError):
    """Invalid input/query/clock/id-generator value (never echoes input)."""

    status = 422
    code = 'disruption_validation_error'


class DisruptionNotFoundError(DisruptionRegistryError):
    """Own-tenant disruption id not found (foreign/missing indistinguishable)."""

    status = 404
    code = 'disruption_not_found'


class DisruptionStateError(DisruptionRegistryError):
    """Requested disruption lifecycle transition is not allowed."""

    status = 409
    code = 'disruption_state_error'


class DisruptionStorageError(DisruptionRegistryError):
    """Private disruption registry SQLite storage unavailable/closed."""

    status = 503
    code = 'disruption_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise DisruptionValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise DisruptionValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise DisruptionValidationError(
            'tenant_id must not contain secret values')
    return tenant_id


def _clean_disruption_id(disruption_id):
    if (not isinstance(disruption_id, str) or not disruption_id
            or len(disruption_id) > MAX_DISRUPTION_ID_LENGTH
            or disruption_id != disruption_id.strip()
            or _has_control(disruption_id)
            or _DISRUPTION_ID_RE.fullmatch(disruption_id) is None):
        raise DisruptionValidationError('disruption_id is invalid')
    return disruption_id


def _clean_label(value, role):
    if value is None:
        raise DisruptionValidationError(f'{role} is required')
    if not isinstance(value, str):
        raise DisruptionValidationError(f'{role} is invalid')
    if not value:
        raise DisruptionValidationError(f'{role} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise DisruptionValidationError(f'{role} is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise DisruptionValidationError(f'{role} is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise DisruptionValidationError(
            f'{role} must be at most {MAX_LABEL_CHARS} characters')
    if _SECRET_TEXT.search(cleaned):
        raise DisruptionValidationError(
            f'{role} must not contain secret values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise DisruptionValidationError(f'{role} is invalid')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise DisruptionValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise DisruptionValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise DisruptionValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise DisruptionValidationError(
            'actor must not contain secret values')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DisruptionValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise DisruptionValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise DisruptionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DisruptionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise DisruptionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise DisruptionValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise DisruptionValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise DisruptionValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DisruptionValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DisruptionValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _is_active_as_of(row, as_of_iso):
    if row['status'] == 'cancelled':
        return False
    reported = row['reported_at']
    effective = row['effective_at'] or reported
    active_start = max(reported, effective)
    if row['status'] == 'cleared':
        return active_start <= as_of_iso < row['cleared_at']
    return active_start <= as_of_iso


class PilotCorridorDisruptionRegistry:
    """Caller-supplied tenant corridor disruption records + append-only history."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError('id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                self.path.chmod(0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise DisruptionStorageError(
                'Disruption registry storage unavailable') from None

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
            raise DisruptionStorageError(
                'Disruption registry storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Disruption registry clock')
        except Exception:
            raise DisruptionValidationError(
                'Disruption registry clock is invalid') from None

    def _resolve_instant(self, value, label):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id_locked(self, tenant_id):
        for _attempt in range(_ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = DISRUPTION_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(DISRUPTION_ID_PREFIX)
                except Exception:
                    raise DisruptionValidationError(
                        'Disruption id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _DISRUPTION_ID_RE.fullmatch(candidate) is None):
                    raise DisruptionValidationError(
                        'Disruption id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {DISRUPTIONS_TABLE}'
                ' WHERE tenant_id=? AND disruption_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise DisruptionStorageError('Could not allocate disruption id')

    def _fetch_disruption_locked(self, tenant_id, disruption_id):
        return self._db.execute(
            f'SELECT * FROM {DISRUPTIONS_TABLE}'
            ' WHERE tenant_id=? AND disruption_id=?',
            (tenant_id, disruption_id)).fetchone()

    @staticmethod
    def _public_disruption(row, as_of_iso):
        return {
            'tenant_id': row['tenant_id'],
            'disruption_id': row['disruption_id'],
            'corridor_route_label': row['corridor_route_label'],
            'disruption_type_label': row['disruption_type_label'],
            'severity_label': row['severity_label'],
            'source_label': row['source_label'],
            'status': row['status'],
            'is_reported': row['status'] == 'reported',
            'is_confirmed': row['status'] == 'confirmed',
            'is_cleared': row['status'] == 'cleared',
            'is_cancelled': row['status'] == 'cancelled',
            'is_active_as_of': _is_active_as_of(row, as_of_iso),
            'reported_at': row['reported_at'],
            'reported_by': row['reported_by'],
            'effective_at': row['effective_at'],
            'confirmed_at': row['confirmed_at'],
            'confirmed_by': row['confirmed_by'],
            'cleared_at': row['cleared_at'],
            'cleared_by': row['cleared_by'],
            'cancelled_at': row['cancelled_at'],
            'cancelled_by': row['cancelled_by'],
            'revision': int(row['revision']),
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'caller_supplied_labels_only': True,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise DisruptionStorageError(
                'Disruption registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise DisruptionStorageError(
                'Disruption registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'disruption_id': row['disruption_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, disruption_id, action, actor,
                             at, detail):
        try:
            payload = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, disruption_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, disruption_id, action, actor, at, payload))
        except (TypeError, ValueError, sqlite3.Error):
            raise DisruptionStorageError(
                'Disruption registry storage unavailable') from None

    def create_disruption(self, tenant_id, *, corridor_route_label,
                          disruption_type_label, severity_label, source_label,
                          reported_at=None, effective_at=None, actor=None,
                          at=None, **extra):
        """Create one caller-labelled reported own-tenant disruption."""
        if extra:
            raise DisruptionValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        route_clean, route_key = _clean_label(
            corridor_route_label, 'Corridor/route label')
        type_clean, type_key = _clean_label(
            disruption_type_label, 'Disruption type label')
        severity_clean, _severity_key = _clean_label(
            severity_label, 'Severity label')
        source_clean, _source_key = _clean_label(
            source_label, 'Source label')
        effective_iso = None
        if effective_at is not None:
            effective_iso = _iso(_coerce_instant(effective_at, 'effective_at'))
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            if reported_at is None:
                reported_iso = stamp
            else:
                reported_dt = _coerce_instant(reported_at, 'reported_at')
                if reported_dt > now:
                    raise DisruptionValidationError(
                        'reported_at cannot be after the current time')
                reported_iso = _iso(reported_dt)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                disruption_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {DISRUPTIONS_TABLE}('
                    'tenant_id, disruption_id, corridor_route_label,'
                    ' corridor_route_key, disruption_type_label,'
                    ' disruption_type_key, severity_label, source_label,'
                    ' status, reported_at, reported_by, effective_at,'
                    ' confirmed_at, confirmed_by, cleared_at, cleared_by,'
                    ' cancelled_at, cancelled_by, revision, updated_at,'
                    ' updated_by)'
                    " VALUES(?,?,?,?,?,?,?,?,'reported',?,?,?,NULL,NULL,"
                    'NULL,NULL,NULL,NULL,1,?,?)',
                    (tenant_id, disruption_id, route_clean, route_key,
                     type_clean, type_key, severity_clean, source_clean,
                     reported_iso, actor, effective_iso, stamp, actor))
                self._append_event_locked(
                    tenant_id, disruption_id, 'reported', actor, stamp, {
                        'corridor_route_label': route_clean,
                        'disruption_type_label': type_clean,
                        'severity_label': severity_clean,
                        'source_label': source_clean,
                        'reported_at': reported_iso,
                        'effective_at': effective_iso,
                        'status': 'reported',
                        'revision': 1,
                    })
                row = self._fetch_disruption_locked(tenant_id, disruption_id)
                self._db.commit()
            except DisruptionRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            return self._public_disruption(row, stamp)

    def _transition_disruption(self, tenant_id, disruption_id, *, action,
                               actor, at, **extra):
        if extra:
            raise DisruptionValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        disruption_id = _clean_disruption_id(disruption_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_disruption_locked(tenant_id, disruption_id)
                if row is None:
                    self._rollback_quietly()
                    raise DisruptionNotFoundError('Disruption not found')
                current = row['status']
                revision = int(row['revision']) + 1
                if action == 'confirmed':
                    if current == 'confirmed':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Disruption is already confirmed')
                    if current == 'cleared':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Cleared disruption cannot be confirmed')
                    if current == 'cancelled':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Cancelled disruption cannot be confirmed')
                    if current != 'reported':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Invalid disruption lifecycle transition')
                    self._db.execute(
                        f'UPDATE {DISRUPTIONS_TABLE} SET status=?,'
                        ' confirmed_at=?, confirmed_by=?, updated_at=?,'
                        ' updated_by=?, revision=?'
                        ' WHERE tenant_id=? AND disruption_id=?',
                        ('confirmed', stamp, actor, stamp, actor, revision,
                         tenant_id, disruption_id))
                    detail = {'confirmed_at': stamp, 'status': 'confirmed',
                              'revision': revision}
                elif action == 'cancelled':
                    if current == 'cancelled':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Disruption is already cancelled')
                    if current == 'cleared':
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Cleared disruption cannot be cancelled')
                    if current not in ('reported', 'confirmed'):
                        self._rollback_quietly()
                        raise DisruptionStateError(
                            'Invalid disruption lifecycle transition')
                    self._db.execute(
                        f'UPDATE {DISRUPTIONS_TABLE} SET status=?,'
                        ' cancelled_at=?, cancelled_by=?, updated_at=?,'
                        ' updated_by=?, revision=?'
                        ' WHERE tenant_id=? AND disruption_id=?',
                        ('cancelled', stamp, actor, stamp, actor, revision,
                         tenant_id, disruption_id))
                    detail = {'cancelled_at': stamp, 'status': 'cancelled',
                              'revision': revision}
                else:
                    raise DisruptionStateError(
                        'Invalid disruption lifecycle transition')
                self._append_event_locked(
                    tenant_id, disruption_id, action, actor, stamp, detail)
                updated = self._fetch_disruption_locked(
                    tenant_id, disruption_id)
                self._db.commit()
            except DisruptionRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            return self._public_disruption(updated, stamp)

    def confirm_disruption(self, tenant_id, disruption_id, *, actor=None,
                           at=None, **extra):
        """Transition one reported own-tenant disruption to confirmed."""
        return self._transition_disruption(
            tenant_id, disruption_id, action='confirmed', actor=actor, at=at,
            **extra)

    def cancel_disruption(self, tenant_id, disruption_id, *, actor=None,
                          at=None, **extra):
        """Transition one reported/confirmed disruption to cancelled terminal."""
        return self._transition_disruption(
            tenant_id, disruption_id, action='cancelled', actor=actor, at=at,
            **extra)

    def clear_disruption(self, tenant_id, disruption_id, *, cleared_at=None,
                         actor=None, at=None, **extra):
        """Transition one reported/confirmed disruption to cleared terminal."""
        if extra:
            raise DisruptionValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        disruption_id = _clean_disruption_id(disruption_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            if cleared_at is None:
                cleared_iso = stamp
            else:
                cleared_dt = _coerce_instant(cleared_at, 'cleared_at')
                if cleared_dt > now:
                    raise DisruptionValidationError(
                        'cleared_at cannot be after the current time')
                cleared_iso = _iso(cleared_dt)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_disruption_locked(tenant_id, disruption_id)
                if row is None:
                    self._rollback_quietly()
                    raise DisruptionNotFoundError('Disruption not found')
                current = row['status']
                if current == 'cleared':
                    self._rollback_quietly()
                    raise DisruptionStateError(
                        'Disruption is already cleared')
                if current == 'cancelled':
                    self._rollback_quietly()
                    raise DisruptionStateError(
                        'Cancelled disruption cannot be cleared')
                if current not in ('reported', 'confirmed'):
                    self._rollback_quietly()
                    raise DisruptionStateError(
                        'Invalid disruption lifecycle transition')
                if (cleared_iso < row['reported_at']
                        or (row['effective_at'] is not None
                            and cleared_iso < row['effective_at'])):
                    self._rollback_quietly()
                    raise DisruptionValidationError(
                        'cleared_at cannot be before reported/effective time')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET status=?, cleared_at=?,'
                    ' cleared_by=?, updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND disruption_id=?',
                    ('cleared', cleared_iso, actor, stamp, actor, revision,
                     tenant_id, disruption_id))
                self._append_event_locked(
                    tenant_id, disruption_id, 'cleared', actor, stamp, {
                        'cleared_at': cleared_iso,
                        'status': 'cleared',
                        'revision': revision,
                    })
                updated = self._fetch_disruption_locked(
                    tenant_id, disruption_id)
                self._db.commit()
            except DisruptionRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            return self._public_disruption(updated, stamp)

    def get_disruption(self, tenant_id, disruption_id, *, as_of=None):
        """Return own-tenant public record evaluated at as_of/clock or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        disruption_id = _clean_disruption_id(disruption_id)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(as_of, 'as_of')
            try:
                row = self._fetch_disruption_locked(tenant_id, disruption_id)
            except sqlite3.Error:
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            return (None if row is None
                    else self._public_disruption(row, _iso(instant)))

    def list_disruptions(self, tenant_id, *, status=None,
                         corridor_route_label=None,
                         disruption_type_label=None, active=None, as_of=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant disruptions newest-first with as-of/route filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None and status not in LIFECYCLE_STATUSES:
            raise DisruptionValidationError(
                'status must be one of: ' + ', '.join(LIFECYCLE_STATUSES))
        route_key = None
        if corridor_route_label is not None:
            route_key = _clean_label(
                corridor_route_label, 'Corridor/route label')[1]
        type_key = None
        if disruption_type_label is not None:
            type_key = _clean_label(
                disruption_type_label, 'Disruption type label')[1]
        if active is not None and not isinstance(active, bool):
            raise DisruptionValidationError('active must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if route_key is not None:
            clauses.append('corridor_route_key=?')
            params.append(route_key)
        if type_key is not None:
            clauses.append('disruption_type_key=?')
            params.append(type_key)
        with self._lock:
            self._require_open()
            instant = self._resolve_instant(as_of, 'as_of')
            as_of_iso = _iso(instant)
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {DISRUPTIONS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY reported_at DESC, disruption_id DESC',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            records = [
                self._public_disruption(row, as_of_iso) for row in rows
            ]
        if active is not None:
            records = [
                record for record in records
                if record['is_active_as_of'] is active
            ]
        return records[offset:offset + limit]

    def active_as_of(self, tenant_id, as_of=None, *, corridor_route_label=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own active-at-as_of disruptions, optional route filter."""
        return self.list_disruptions(
            tenant_id, corridor_route_label=corridor_route_label, active=True,
            as_of=as_of, limit=limit, offset=offset)

    def list_history(self, tenant_id, disruption_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only disruption events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if disruption_id is not None:
            disruption_id = _clean_disruption_id(disruption_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise DisruptionValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if disruption_id is not None:
            clauses.append('disruption_id=?')
            params.append(disruption_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise DisruptionStorageError(
                    'Disruption registry storage unavailable') from None
            return [self._event_public(row) for row in rows]

    def list_events(self, tenant_id, disruption_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (chronological disruption events)."""
        return self.list_history(
            tenant_id, disruption_id=disruption_id, action=action,
            limit=limit, offset=offset)

    def list_audit(self, tenant_id, disruption_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for list_history (own-tenant audit-ready history)."""
        return self.list_history(
            tenant_id, disruption_id=disruption_id, action=action,
            limit=limit, offset=offset)

    def get_history(self, tenant_id, disruption_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological history for one own-tenant disruption id."""
        return self.list_history(
            tenant_id, disruption_id=disruption_id, action=action,
            limit=limit, offset=offset)


# Aliases for explicit store/registry naming.
PilotCorridorDisruptionRegistryStore = PilotCorridorDisruptionRegistry
CorridorDisruptionRegistry = PilotCorridorDisruptionRegistry
DisruptionRegistry = PilotCorridorDisruptionRegistry

__all__ = [
    'DISRUPTIONS_TABLE',
    'EVENTS_TABLE',
    'DISRUPTION_ID_PREFIX',
    'DISRUPTION_ID_PATTERN',
    'LIFECYCLE_STATUSES',
    'EVENT_ACTIONS',
    'MAX_TENANT_ID_LENGTH',
    'MAX_DISRUPTION_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'CALLER_LABELS_ONLY_NOTICE',
    'DisruptionRegistryError',
    'DisruptionValidationError',
    'DisruptionNotFoundError',
    'DisruptionStateError',
    'DisruptionStorageError',
    'PilotCorridorDisruptionRegistry',
    'PilotCorridorDisruptionRegistryStore',
    'CorridorDisruptionRegistry',
    'DisruptionRegistry',
]

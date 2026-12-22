"""Tenant-scoped pilot journey management plan registry backend (A388, stdlib only).

Audit of neighbouring pilot registries before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores consignment/load records with
  consignment/cargo labels, mass/volume, carrier/vehicle labels, due/overdue
  tracking and booked/in_transit/delivered/cancelled status; it has no journey
  plan origin/destination/route/driver labels, planned departure/arrival
  windows, rest-stop plan entries or draft/approved/in_progress/completed/
  cancelled lifecycle. This module does not duplicate consignment storage or
  overdue tracking and does not edit A384.
- ``pilot_shift_handovers.py`` (A382) stores shift handover summaries/open
  risks/fuel notes with submitted/acknowledged operator acknowledgement; it is
  not a journey plan schedule, route/driver/vehicle plan or rest-stop plan.
  This module follows its private-SQLite/immutable-record/append-only-trigger
  pattern without editing or duplicating A382.
- ``pilot_shift_roster.py`` (A371) stores roster shifts with driver/site/role
  labels, absolute start/end instants, overlap rejection and hours; it has no
  journey origin/destination/route, planned departure/arrival windows,
  rest-stop plan entries or plan approval/execution lifecycle.
- ``pilot_driver_registry.py`` (A363) and ``pilot_vehicle_registry.py``
  (A358) store driver/vehicle metadata and opaque labels; they contain no
  journey plans. ``pilot_route_registry.py`` (A360) stores route metadata
  (labels/distances only) without plans, windows, driver/vehicle assignment or
  rest stops. ``pilot_inspections.py`` (A367) and ``pilot_permits.py`` (A373)
  store asset/date inspection and label-only permit records, not journey
  plans. Repo-wide grep found no existing journey management plan capability
  and the paths ``corridor_lifeline/pilot_journey_plans.py`` and
  ``tests/test_pilot_journey_plans.py`` were free on origin. A388 therefore
  adds ONE new standalone backend module + NEW synthetic tests only, without
  editing ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/
  styles/templates or any other lane's files.

Honesty boundary (caller-supplied synthetic labels/times only):
Every site/route/driver/vehicle/rest-stop label, planned departure/arrival
window, rest-stop time and actor is caller-supplied synthetic input. This
module stores label-only operational plan metadata and status history only; it
NEVER claims live GPS/telematics, dispatch, route/navigation calculation,
journey approval by a real authority, real journey execution, rest-stop
compliance, driver/vehicle assignment verification or real-world safety. No
contacts, emails, phone numbers, customer names, prices, costs, currency, free
text, live-tracking feeds, provider calls or external actions are accepted,
stored or generated. Public records explicitly carry
``caller_supplied_only=True``, ``live_gps_feed=False``,
``real_journey_verified=False`` and ``external_calls=0``; synthetic tests only.
**NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``JOURNEY_PLAN_FORMAT='atlasiq-pilot-journey-plan'``,
  ``JOURNEY_PLAN_VERSION=1``, ``RECORDS_TABLE='pilot_journey_plans'``,
  ``EVENTS_TABLE='pilot_journey_plan_events'``,
  ``JOURNEY_PLAN_ID_PREFIX='jpl_'``,
  ``JOURNEY_PLAN_ID_PATTERN=r'^jpl_[0-9a-f]{24}$'``,
  ``JOURNEY_PLAN_STATUSES=('draft','approved','in_progress','completed',
  'cancelled')``, ``LEGAL_TRANSITIONS={'draft':('approved','cancelled'),
  'approved':('in_progress','cancelled'),'in_progress':('completed',
  'cancelled'),'completed':(),'cancelled':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``JOURNEY_PLAN_SOURCE='caller_supplied_synthetic'``,
  ``CALLER_SUPPLIED_ONLY_NOTICE=...``, label/window/rest-stop/query bounds
  (``MAX_LABEL_LENGTH=128``, ``MAX_REST_STOPS=20``, list limit 1..500,
  offset 0..100000).
- ``PilotJourneyPlanRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``JourneyPlanRegistry``/``PilotJourneyPlanStore``/``JourneyPlanStore``)
  stores own-tenant plans and append-only audit events in private SQLite
  tables ``pilot_journey_plans`` and ``pilot_journey_plan_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink storage
  paths rejected safely; closed stores refuse work). Future coordinated wiring
  should pass the existing private ``pilot.sqlite3`` path so existing private
  backup/restore snapshots include both tables without adding a database file.
  Schema has no contact/email/phone/customer/price/cost/currency/notes/
  description/free-text/GPS/telematics/provider/tracking columns.
- ``create_plan(tenant_id, *, origin_site_label, destination_site_label,
  route_label, driver_label, vehicle_label, departure_window_start,
  departure_window_end, arrival_window_start, arrival_window_end,
  rest_stop_plan=None, actor=None, at=None, journey_plan_id=None, **extra)``
  (alias ``create_journey_plan``) validates opaque bounded secret/PII-free
  labels (clean ASCII identifier labels; origin and destination must differ
  case-insensitively), timezone-aware departure/arrival windows normalized to
  UTC microseconds with ``departure_end > departure_start``,
  ``arrival_end > arrival_start`` and ``arrival_start >= departure_end``,
  optional list/tuple of at most 20 rest-stop entries each an exact-key dict
  ``{'location_label', 'planned_arrival_at', 'planned_departure_at'}`` with
  opaque label, aware UTC timestamps, departure after arrival, entries
  chronological/non-overlapping and within ``[departure_start,
  arrival_end]``, bounded actor (default ``system``), injected/explicit aware
  ``at`` and optional explicit ``jpl_`` id. Extra fields are rejected fixed
  ``Unsupported fields are not accepted``. Generates ``jpl_``+24 lowercase hex
  ids via optional deterministic ``id_generator(prefix)`` with bounded
  collision retry; explicit duplicate id in the caller tenant raises
  ``JourneyPlanConflictError('Journey plan already exists')``; same ids/labels
  may exist independently across tenants. Atomically inserts one ``draft``
  plan (revision 1) plus one ``created`` audit event; failures write neither
  record nor event. Public keys: ``journey_plan_id``, ``tenant_id``,
  ``origin_site_label``, ``destination_site_label``, ``route_label``,
  ``driver_label``, ``vehicle_label``, ``departure_window_start``,
  ``departure_window_end``, ``arrival_window_start``, ``arrival_window_end``,
  ``rest_stop_plan``, ``rest_stop_count``, ``status``, ``is_draft``,
  ``is_approved``, ``is_in_progress``, ``is_completed``, ``is_cancelled``,
  ``created_at``, ``created_by``, ``updated_at``, ``updated_by``,
  ``status_changed_at``, ``approved_at``, ``started_at``, ``completed_at``,
  ``cancelled_at``, ``revision``, ``record_source``,
  ``caller_supplied_only=True``, ``live_gps_feed=False``,
  ``real_journey_verified=False`` and ``external_calls=0``.
- Lifecycle: only ``draft -> approved``, ``draft -> cancelled``,
  ``approved -> in_progress``, ``approved -> cancelled``, ``in_progress ->
  completed`` and ``in_progress -> cancelled`` are legal; ``completed`` and
  ``cancelled`` are terminal; same-status/repeat/invalid transitions raise
  fixed ``JourneyPlanStateError('Invalid journey plan status transition')``
  with no mutation. ``update_status(tenant_id, journey_plan_id, status, *,
  actor=None, at=None, **extra)`` plus convenience ``approve_plan``,
  ``start_plan``, ``complete_plan``, ``cancel_plan`` (aliases ``approve``,
  ``start``, ``complete``, ``cancel``) require the transition timestamp
  (explicit aware ``at`` or injected clock) not to precede the record's
  previous ``updated_at``/``status_changed_at`` (fixed
  ``JourneyPlanStateError('Journey plan update time cannot precede the
  previous update')``), increment revision, update updated/status-change
  metadata and the relevant milestone (``approved_at``/``started_at``/
  ``completed_at``/``cancelled_at``), and atomically append one
  ``status_changed`` event with ``from_status``/``to_status``/``revision``.
  Missing/foreign ids raise generic
  ``JourneyPlanNotFoundError('Journey plan not found')``. SQLite triggers
  reject DELETE and every UPDATE except these legal lifecycle transitions
  preserving all immutable identity/plan fields, requiring revision +1 and
  nondecreasing before/after timestamps; event rows reject UPDATE/DELETE.
- ``get_plan(tenant_id, journey_plan_id)`` returns own public record or
  ``None`` for missing/foreign ids. ``list_plans(tenant_id, *, status=None,
  origin_site_label=None, destination_site_label=None, route_label=None,
  driver_label=None, vehicle_label=None, limit=200, offset=0)`` returns
  ``{'items', 'count'}`` ordered ``created_at DESC, journey_plan_id ASC``
  with validated optional status/label filters and strict bounded pagination.
- ``list_events(tenant_id, *, journey_plan_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns own-tenant
  chronological append-only audit events ``{'items', 'count'}`` with fixed
  keys ``event_id``, ``tenant_id``, ``journey_plan_id``, ``action``,
  ``actor``, ``at``, ``detail`` and strict validated filters/pagination.
  Detail contains only structural plan/transition summary (labels, windows,
  rest-stop count, status, revision, source) with no secrets/free text.
- Strict tenant isolation: every record/event read, mutation and list filters
  by own ``tenant_id``; same ids/labels/windows/statuses may exist
  independently across tenants; foreign/missing reads return None/empty/
  generic not-found. All validation/secret/conflict/notfound/state/storage/
  clock/id-generator errors are fixed bounded secret-free messages with
  status/code attributes and never echo raw inputs, ids, labels, timestamps,
  secrets or paths. Injected clock accepts aware datetime/ISO-8601/finite
  epoch seconds normalized UTC microseconds; bad clocks fail closed. Imports
  only stdlib plus ``prepare_private_sqlite``. No network, GPS, telematics,
  dispatch, paging, email, notification, payment, provider, deployment or
  external call occurs. Synthetic data only; **NOT YET READY FOR PILOTS**
  retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

JOURNEY_PLAN_FORMAT = 'atlasiq-pilot-journey-plan'
JOURNEY_PLAN_VERSION = 1
RECORDS_TABLE = 'pilot_journey_plans'
EVENTS_TABLE = 'pilot_journey_plan_events'
JOURNEY_PLAN_ID_PREFIX = 'jpl_'
JOURNEY_PLAN_ID_BYTES = 12
JOURNEY_PLAN_ID_PATTERN = r'^jpl_[0-9a-f]{24}$'
_JOURNEY_PLAN_ID_RE = re.compile(JOURNEY_PLAN_ID_PATTERN)
JOURNEY_PLAN_STATUSES = (
    'draft', 'approved', 'in_progress', 'completed', 'cancelled')
LEGAL_TRANSITIONS = {
    'draft': ('approved', 'cancelled'),
    'approved': ('in_progress', 'cancelled'),
    'in_progress': ('completed', 'cancelled'),
    'completed': (),
    'cancelled': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
JOURNEY_PLAN_SOURCE = 'caller_supplied_synthetic'
CALLER_SUPPLIED_ONLY_NOTICE = (
    'Synthetic caller-supplied journey plan labels and times only; not live '
    'GPS, telematics, dispatch, route calculation or proof of real journey '
    'execution.'
)
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_REST_STOPS = 20
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8

_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]*$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|'
    r'(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    journey_plan_id TEXT NOT NULL,
    origin_site_label TEXT NOT NULL,
    origin_site_key TEXT NOT NULL,
    destination_site_label TEXT NOT NULL,
    destination_site_key TEXT NOT NULL,
    route_label TEXT NOT NULL,
    driver_label TEXT NOT NULL,
    vehicle_label TEXT NOT NULL,
    departure_window_start TEXT NOT NULL,
    departure_window_end TEXT NOT NULL,
    arrival_window_start TEXT NOT NULL,
    arrival_window_end TEXT NOT NULL,
    rest_stop_plan TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'draft','approved','in_progress','completed','cancelled')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    approved_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, journey_plan_id),
    CHECK(origin_site_key <> destination_site_key),
    CHECK(departure_window_end > departure_window_start),
    CHECK(arrival_window_start >= departure_window_end),
    CHECK(arrival_window_end > arrival_window_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_journey_plans_tenant_created
    ON {RECORDS_TABLE}(tenant_id, created_at DESC, journey_plan_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_journey_plans_tenant_status
    ON {RECORDS_TABLE}(tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_journey_plans_tenant_driver
    ON {RECORDS_TABLE}(tenant_id, driver_label, created_at DESC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    journey_plan_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_journey_plan_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_journey_plans_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot journey plans are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_journey_plans_lifecycle_only
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.journey_plan_id = OLD.journey_plan_id
        AND NEW.origin_site_label = OLD.origin_site_label
        AND NEW.origin_site_key = OLD.origin_site_key
        AND NEW.destination_site_label = OLD.destination_site_label
        AND NEW.destination_site_key = OLD.destination_site_key
        AND NEW.route_label = OLD.route_label
        AND NEW.driver_label = OLD.driver_label
        AND NEW.vehicle_label = OLD.vehicle_label
        AND NEW.departure_window_start = OLD.departure_window_start
        AND NEW.departure_window_end = OLD.departure_window_end
        AND NEW.arrival_window_start = OLD.arrival_window_start
        AND NEW.arrival_window_end = OLD.arrival_window_end
        AND NEW.rest_stop_plan = OLD.rest_stop_plan
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'draft' AND NEW.status = 'approved'
             AND NEW.approved_at IS NOT NULL
             AND NEW.started_at IS NULL
             AND NEW.completed_at IS NULL
             AND NEW.cancelled_at IS NULL)
            OR
            (OLD.status = 'draft' AND NEW.status = 'cancelled'
             AND NEW.approved_at IS NULL
             AND NEW.started_at IS NULL
             AND NEW.completed_at IS NULL
             AND NEW.cancelled_at IS NOT NULL)
            OR
            (OLD.status = 'approved' AND NEW.status = 'in_progress'
             AND NEW.approved_at IS OLD.approved_at
             AND NEW.approved_at IS NOT NULL
             AND NEW.started_at IS NOT NULL
             AND NEW.completed_at IS NULL
             AND NEW.cancelled_at IS NULL)
            OR
            (OLD.status = 'approved' AND NEW.status = 'cancelled'
             AND NEW.approved_at IS OLD.approved_at
             AND NEW.approved_at IS NOT NULL
             AND NEW.started_at IS NULL
             AND NEW.completed_at IS NULL
             AND NEW.cancelled_at IS NOT NULL)
            OR
            (OLD.status = 'in_progress' AND NEW.status = 'completed'
             AND NEW.approved_at IS OLD.approved_at
             AND NEW.approved_at IS NOT NULL
             AND NEW.started_at IS OLD.started_at
             AND NEW.started_at IS NOT NULL
             AND NEW.completed_at IS NOT NULL
             AND NEW.cancelled_at IS NULL)
            OR
            (OLD.status = 'in_progress' AND NEW.status = 'cancelled'
             AND NEW.approved_at IS OLD.approved_at
             AND NEW.approved_at IS NOT NULL
             AND NEW.started_at IS OLD.started_at
             AND NEW.started_at IS NOT NULL
             AND NEW.completed_at IS NULL
             AND NEW.cancelled_at IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot journey plans only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_journey_plan_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot journey plan events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_journey_plan_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot journey plan events are append-only'); END;
"""


class JourneyPlanError(ValueError):
    """Fixed, secret-free journey plan registry error base."""

    status = 400
    code = 'journey_plan_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class JourneyPlanValidationError(JourneyPlanError):
    status = 422
    code = 'journey_plan_validation_error'


class JourneyPlanSecretError(JourneyPlanValidationError):
    code = 'journey_plan_secret_error'


class JourneyPlanNotFoundError(JourneyPlanError):
    status = 404
    code = 'journey_plan_not_found'


class JourneyPlanConflictError(JourneyPlanError):
    status = 409
    code = 'journey_plan_conflict'


class JourneyPlanStateError(JourneyPlanError):
    status = 409
    code = 'journey_plan_state_error'


class JourneyPlanStorageError(JourneyPlanError):
    status = 503
    code = 'journey_plan_storage_unavailable'


def _clean_label(value, label, max_length=MAX_LABEL_LENGTH):
    if (not isinstance(value, str) or not value
            or len(value) > max_length or not _LABEL_RE.fullmatch(value)):
        raise JourneyPlanValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise JourneyPlanSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_tenant_id(value):
    return _clean_label(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    if value is None:
        return 'system'
    return _clean_label(value, 'actor', MAX_ACTOR_LENGTH)


def _clean_journey_plan_id(value):
    if (not isinstance(value, str)
            or _JOURNEY_PLAN_ID_RE.fullmatch(value) is None):
        raise JourneyPlanValidationError('journey_plan_id is invalid')
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in JOURNEY_PLAN_STATUSES:
        raise JourneyPlanValidationError(
            'status must be one of: ' + ', '.join(JOURNEY_PLAN_STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise JourneyPlanValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise JourneyPlanValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise JourneyPlanValidationError(
            'offset must be an integer from 0 to %d' % MAX_QUERY_OFFSET)
    return limit, offset


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _coerce_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise JourneyPlanValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _label_key(value):
    return value.casefold()


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _clean_rest_stops(value, departure_start, arrival_end):
    if value is None:
        return []
    if (isinstance(value, (str, bytes, bytearray, dict, set, frozenset))
            or not isinstance(value, (list, tuple))):
        raise JourneyPlanValidationError(
            'rest_stop_plan must be a list or tuple')
    if len(value) > MAX_REST_STOPS:
        raise JourneyPlanValidationError(
            'rest_stop_plan must contain at most %d entries' % MAX_REST_STOPS)
    required = {
        'location_label', 'planned_arrival_at', 'planned_departure_at',
    }
    cleaned = []
    previous_end = None
    for entry in value:
        if type(entry) is not dict or set(entry) != required:
            raise JourneyPlanValidationError(
                'rest_stop_plan entries are invalid')
        location_label = _clean_label(
            entry['location_label'], 'rest_stop location_label')
        try:
            arrival = _parse_instant(entry['planned_arrival_at'])
            departure = _parse_instant(entry['planned_departure_at'])
        except ValueError:
            raise JourneyPlanValidationError(
                'rest_stop_plan entries are invalid') from None
        if departure <= arrival:
            raise JourneyPlanValidationError(
                'rest_stop_plan planned_departure_at must be after '
                'planned_arrival_at')
        if arrival < departure_start or departure > arrival_end:
            raise JourneyPlanValidationError(
                'rest_stop_plan entries must fall within the journey windows')
        if previous_end is not None and arrival < previous_end:
            raise JourneyPlanValidationError(
                'rest_stop_plan entries must be chronological')
        previous_end = departure
        cleaned.append({
            'location_label': location_label,
            'planned_arrival_at': _iso(arrival),
            'planned_departure_at': _iso(departure),
        })
    return cleaned


class PilotJourneyPlanRegistry:
    """Private SQLite-backed tenant-scoped journey management plan registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise JourneyPlanValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise JourneyPlanValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise JourneyPlanValidationError(
                'id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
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
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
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
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None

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
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_moment(self, at):
        if at is None:
            try:
                value = self._now()
            except Exception:
                raise JourneyPlanError(
                    'Journey plan clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise JourneyPlanError(
                    'Journey plan clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise JourneyPlanValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_plan_id(self):
        if self._id_generator is None:
            return (JOURNEY_PLAN_ID_PREFIX
                    + secrets.token_hex(JOURNEY_PLAN_ID_BYTES))
        try:
            value = self._id_generator(JOURNEY_PLAN_ID_PREFIX)
        except Exception:
            raise JourneyPlanError(
                'Journey plan id generator is invalid') from None
        if (not isinstance(value, str)
                or _JOURNEY_PLAN_ID_RE.fullmatch(value) is None):
            raise JourneyPlanError('Journey plan id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, journey_plan_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND journey_plan_id=?',
                (tenant_id, journey_plan_id)).fetchone()
        except sqlite3.Error:
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, journey_plan_id, action, actor,
                             at, detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,journey_plan_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, journey_plan_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None

    @staticmethod
    def _parse_stored(value):
        try:
            return _parse_instant(value)
        except (ValueError, TypeError):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None

    @staticmethod
    def _public_record(row):
        status = row['status']
        if status not in JOURNEY_PLAN_STATUSES:
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable')
        try:
            rest_stops = json.loads(row['rest_stop_plan'])
        except (TypeError, ValueError):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None
        required = {
            'location_label', 'planned_arrival_at', 'planned_departure_at',
        }
        if not isinstance(rest_stops, list):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable')
        normalized_stops = []
        for entry in rest_stops:
            if (type(entry) is not dict or set(entry) != required
                    or any(not isinstance(entry[key], str)
                           for key in required)):
                raise JourneyPlanStorageError(
                    'Journey plan registry storage unavailable')
            normalized_stops.append({
                'location_label': entry['location_label'],
                'planned_arrival_at': entry['planned_arrival_at'],
                'planned_departure_at': entry['planned_departure_at'],
            })
        return {
            'journey_plan_id': row['journey_plan_id'],
            'tenant_id': row['tenant_id'],
            'origin_site_label': row['origin_site_label'],
            'destination_site_label': row['destination_site_label'],
            'route_label': row['route_label'],
            'driver_label': row['driver_label'],
            'vehicle_label': row['vehicle_label'],
            'departure_window_start': row['departure_window_start'],
            'departure_window_end': row['departure_window_end'],
            'arrival_window_start': row['arrival_window_start'],
            'arrival_window_end': row['arrival_window_end'],
            'rest_stop_plan': normalized_stops,
            'rest_stop_count': len(normalized_stops),
            'status': status,
            'is_draft': status == 'draft',
            'is_approved': status == 'approved',
            'is_in_progress': status == 'in_progress',
            'is_completed': status == 'completed',
            'is_cancelled': status == 'cancelled',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'approved_at': row['approved_at'],
            'started_at': row['started_at'],
            'completed_at': row['completed_at'],
            'cancelled_at': row['cancelled_at'],
            'revision': int(row['revision']),
            'record_source': JOURNEY_PLAN_SOURCE,
            'caller_supplied_only': True,
            'live_gps_feed': False,
            'real_journey_verified': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise JourneyPlanStorageError(
                'Journey plan registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'journey_plan_id': row['journey_plan_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_plan(self, tenant_id, *, origin_site_label,
                    destination_site_label, route_label, driver_label,
                    vehicle_label, departure_window_start,
                    departure_window_end, arrival_window_start,
                    arrival_window_end, rest_stop_plan=None, actor=None,
                    at=None, journey_plan_id=None, **extra):
        """Create one own-tenant draft journey plan plus created audit event."""
        if extra:
            raise JourneyPlanValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        origin = _clean_label(origin_site_label, 'origin_site_label')
        destination = _clean_label(
            destination_site_label, 'destination_site_label')
        origin_key = _label_key(origin)
        destination_key = _label_key(destination)
        if origin_key == destination_key:
            raise JourneyPlanValidationError(
                'origin_site_label and destination_site_label must differ')
        route = _clean_label(route_label, 'route_label')
        driver = _clean_label(driver_label, 'driver_label')
        vehicle = _clean_label(vehicle_label, 'vehicle_label')
        dep_start = _coerce_instant(
            departure_window_start,
            'departure_window_start must be a timezone-aware timestamp')
        dep_end = _coerce_instant(
            departure_window_end,
            'departure_window_end must be a timezone-aware timestamp')
        arr_start = _coerce_instant(
            arrival_window_start,
            'arrival_window_start must be a timezone-aware timestamp')
        arr_end = _coerce_instant(
            arrival_window_end,
            'arrival_window_end must be a timezone-aware timestamp')
        if dep_end <= dep_start:
            raise JourneyPlanValidationError(
                'departure_window_end must be after departure_window_start')
        if arr_end <= arr_start:
            raise JourneyPlanValidationError(
                'arrival_window_end must be after arrival_window_start')
        if arr_start < dep_end:
            raise JourneyPlanValidationError(
                'arrival_window_start must not be before '
                'departure_window_end')
        rest_stops = _clean_rest_stops(
            rest_stop_plan, dep_start, arr_end)
        actor = _clean_actor(actor)
        explicit_id = journey_plan_id is not None
        if explicit_id:
            journey_plan_id = _clean_journey_plan_id(journey_plan_id)
        dep_start_iso = _iso(dep_start)
        dep_end_iso = _iso(dep_end)
        arr_start_iso = _iso(arr_start)
        arr_end_iso = _iso(arr_end)
        rest_json = _canonical_json(rest_stops)
        detail = {
            'origin_site_label': origin,
            'destination_site_label': destination,
            'route_label': route,
            'driver_label': driver,
            'vehicle_label': vehicle,
            'departure_window_start': dep_start_iso,
            'departure_window_end': dep_end_iso,
            'arrival_window_start': arr_start_iso,
            'arrival_window_end': arr_end_iso,
            'rest_stop_count': len(rest_stops),
            'status': 'draft',
            'revision': 1,
            'record_source': JOURNEY_PLAN_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (journey_plan_id if explicit_id
                             else self._new_plan_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise JourneyPlanConflictError(
                                'Journey plan already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,journey_plan_id,origin_site_label,'
                        'origin_site_key,destination_site_label,'
                        'destination_site_key,route_label,driver_label,'
                        'vehicle_label,departure_window_start,'
                        'departure_window_end,arrival_window_start,'
                        'arrival_window_end,rest_stop_plan,status,'
                        'created_at,created_by,updated_at,updated_by,'
                        'status_changed_at,approved_at,started_at,'
                        'completed_at,cancelled_at,revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                        'NULL,NULL,NULL,NULL,1)',
                        (tenant_id, candidate, origin, origin_key,
                         destination, destination_key, route, driver,
                         vehicle, dep_start_iso, dep_end_iso, arr_start_iso,
                         arr_end_iso, rest_json, 'draft', stamp, actor,
                         stamp, actor, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise JourneyPlanStorageError(
                            'Journey plan registry storage unavailable')
                    return self._public_record(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise JourneyPlanConflictError(
                            'Journey plan already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise JourneyPlanStorageError(
                        'Journey plan registry storage unavailable') from None
                except JourneyPlanError:
                    self._rollback_quietly()
                    raise
            raise JourneyPlanStorageError(
                'Could not allocate journey plan id')

    create_journey_plan = create_plan

    def get_plan(self, tenant_id, journey_plan_id):
        """Return one own-tenant public plan or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        journey_plan_id = _clean_journey_plan_id(journey_plan_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, journey_plan_id)
            return None if row is None else self._public_record(row)

    get_journey_plan = get_plan

    def list_plans(self, tenant_id, *, status=None, origin_site_label=None,
                   destination_site_label=None, route_label=None,
                   driver_label=None, vehicle_label=None,
                   limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant journey plans newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        origin_key = None
        if origin_site_label is not None:
            origin_key = _label_key(
                _clean_label(origin_site_label, 'origin_site_label'))
        destination_key = None
        if destination_site_label is not None:
            destination_key = _label_key(
                _clean_label(destination_site_label, 'destination_site_label'))
        route = None
        if route_label is not None:
            route = _clean_label(route_label, 'route_label')
        driver = None
        if driver_label is not None:
            driver = _clean_label(driver_label, 'driver_label')
        vehicle = None
        if vehicle_label is not None:
            vehicle = _clean_label(vehicle_label, 'vehicle_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('origin_site_key', origin_key),
                ('destination_site_key', destination_key),
                ('route_label', route),
                ('driver_label', driver),
                ('vehicle_label', vehicle)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, journey_plan_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise JourneyPlanStorageError(
                    'Journey plan registry storage unavailable') from None
            return {'items': [self._public_record(row) for row in rows],
                    'count': len(rows)}

    list_journey_plans = list_plans

    def update_status(self, tenant_id, journey_plan_id, status, *,
                      actor=None, at=None, **extra):
        """Apply one legal lifecycle transition and append an audit event."""
        if extra:
            raise JourneyPlanValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        journey_plan_id = _clean_journey_plan_id(journey_plan_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(
                    self._db, tenant_id, journey_plan_id)
                if row is None:
                    raise JourneyPlanNotFoundError(
                        'Journey plan not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise JourneyPlanStateError(
                        'Invalid journey plan status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise JourneyPlanStateError(
                        'Journey plan update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                approved_at = (
                    stamp if new_status == 'approved'
                    else row['approved_at'])
                started_at = (
                    stamp if new_status == 'in_progress'
                    else row['started_at'])
                completed_at = (
                    stamp if new_status == 'completed'
                    else row['completed_at'])
                cancelled_at = (
                    stamp if new_status == 'cancelled'
                    else row['cancelled_at'])
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' approved_at=?, started_at=?, completed_at=?,'
                    ' cancelled_at=? WHERE tenant_id=? AND journey_plan_id=?'
                    ' AND status=? AND revision=?',
                    (new_status, revision, stamp, actor, stamp, approved_at,
                     started_at, completed_at, cancelled_at, tenant_id,
                     journey_plan_id, old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise JourneyPlanStorageError(
                        'Journey plan registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, journey_plan_id, 'status_changed',
                    actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(
                    self._db, tenant_id, journey_plan_id)
                self._db.commit()
                if updated is None:
                    raise JourneyPlanStorageError(
                        'Journey plan registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise JourneyPlanStorageError(
                    'Journey plan registry storage unavailable') from None
            except JourneyPlanError:
                self._rollback_quietly()
                raise

    def approve_plan(self, tenant_id, journey_plan_id, *, actor=None,
                     at=None):
        return self.update_status(
            tenant_id, journey_plan_id, 'approved', actor=actor, at=at)

    def start_plan(self, tenant_id, journey_plan_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, journey_plan_id, 'in_progress', actor=actor, at=at)

    def complete_plan(self, tenant_id, journey_plan_id, *, actor=None,
                      at=None):
        return self.update_status(
            tenant_id, journey_plan_id, 'completed', actor=actor, at=at)

    def cancel_plan(self, tenant_id, journey_plan_id, *, actor=None,
                    at=None):
        return self.update_status(
            tenant_id, journey_plan_id, 'cancelled', actor=actor, at=at)

    approve = approve_plan
    start = start_plan
    complete = complete_plan
    cancel = cancel_plan

    def list_events(self, tenant_id, *, journey_plan_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only journey plan events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if journey_plan_id is not None:
            journey_plan_id = _clean_journey_plan_id(journey_plan_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if journey_plan_id is not None:
            clauses.append('journey_plan_id=?')
            params.append(journey_plan_id)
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
                    params).fetchall()
            except sqlite3.Error:
                raise JourneyPlanStorageError(
                    'Journey plan registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


JourneyPlanRegistry = PilotJourneyPlanRegistry
PilotJourneyPlanStore = PilotJourneyPlanRegistry
JourneyPlanStore = PilotJourneyPlanRegistry

__all__ = [
    'CALLER_SUPPLIED_ONLY_NOTICE',
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'ID_ALLOCATION_ATTEMPTS',
    'JOURNEY_PLAN_FORMAT',
    'JOURNEY_PLAN_ID_BYTES',
    'JOURNEY_PLAN_ID_PATTERN',
    'JOURNEY_PLAN_ID_PREFIX',
    'JOURNEY_PLAN_SOURCE',
    'JOURNEY_PLAN_STATUSES',
    'JOURNEY_PLAN_VERSION',
    'JourneyPlanConflictError',
    'JourneyPlanError',
    'JourneyPlanNotFoundError',
    'JourneyPlanRegistry',
    'JourneyPlanSecretError',
    'JourneyPlanStateError',
    'JourneyPlanStorageError',
    'JourneyPlanStore',
    'JourneyPlanValidationError',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_REST_STOPS',
    'MAX_TENANT_ID_LENGTH',
    'PilotJourneyPlanRegistry',
    'PilotJourneyPlanStore',
    'RECORDS_TABLE',
]

"""Tenant-scoped pilot incident and downtime registry backend (A376).

Audit of existing incident/disruption/alert/inspection/maintenance code before
adding this module (2026-12-21):
- ``pilot_incidents.py`` (A321) is the existing tenant incident escalation
  registry/state machine. It stores free-text title/description/notes and
  states ``open``/``acknowledged``/``escalated``/``resolved`` with
  acknowledgement/escalation timers; it has no site/asset/category labels,
  ``closed`` lifecycle state, opened/closed timestamp-driven downtime minutes,
  root-cause/action labels, open-incident summaries or downtime-by-site
  summaries. This module imports only its ``SEVERITIES`` allowlist so severity
  labels are composed rather than duplicated; it uses distinct table/class/id
  names and never edits or shares writes with the A321 escalation store.
- ``pilot_availability.py`` (A325) computes synthetic uptime/incident-window
  availability and error-budget reports from caller-supplied time windows; it
  stores no incident records, site/asset/category/root-cause/action labels or
  incident lifecycle. No availability-window code is duplicated here.
- ``pilot_sla_policy.py`` (A349) evaluates caller-supplied incident response
  timestamps against SLA bands; it is not an incident/downtime record registry.
- ``pilot_inspections.py`` (A367), ``pilot_maintenance_jobs.py`` (A318),
  ``pilot_maintenance_windows.py`` (A340), ``pilot_usage_alerts.py`` (A320),
  ``pilot_error_budget.py`` (A328) and ``alerts.py`` cover asset inspections,
  job scheduling, maintenance windows, usage alerts, availability budgets and
  draft email copy respectively — none is a site/asset incident downtime
  registry with open/downtime summaries.
Repo-wide grep found no existing site/asset incident downtime registry; the
suggested paths ``pilot_incidents.py``/``test_pilot_incidents.py`` are already
A321's files and were not overwritten. A376 adds ONE new distinct standalone
module + NEW tests only; no existing file is edited.

Public contract (labels only; synthetic/local use):
- Constants: ``INCIDENT_FORMAT='atlasiq-pilot-incident-downtime'``,
  ``INCIDENT_VERSION=1``, ``SEVERITIES`` (re-exported A321 allowlist
  ``low/medium/high/critical``), ``INCIDENT_STATUSES=('open','acknowledged',
  'resolved','closed')``, ``OPEN_INCIDENT_STATUSES=('open','acknowledged',
  'resolved')``, ``EVENT_ACTIONS=('incident_created','incident_acknowledged',
  'incident_resolved','incident_closed')``.
- ``PilotIncidentDowntimeRegistry(path, *, now=None, id_generator=None)``
  (aliases ``IncidentDowntimeRegistry``/``IncidentDowntimeStore``) stores
  own-tenant records in private SQLite tables (0600 file / 0700 directory via
  ``prepare_private_sqlite``; ``:memory:`` supported; context manager;
  idempotent close; wiring should pass the existing private ``pilot.sqlite3``
  path so backup/restore snapshots cover it without adding a database file):
  - ``pilot_incident_downtime_records``: composite key ``(tenant_id,
    incident_id)``, bounded label-only ``site_label``/``asset_label``/
    ``category_label``, allowlisted A321 ``severity``, lifecycle ``status`` in
    ``open``/``acknowledged``/``resolved``/``closed``, UTC microsecond ISO
    timestamps ``opened_at``/``acknowledged_at``/``resolved_at``/``closed_at``,
    optional label-only ``root_cause_label``/``action_label``, and
    ``created_by``/``updated_by``/``updated_at`` metadata. There are no title,
    description, note, customer, contact, compliance, pricing, cost or
    free-text columns. SQLite triggers reject DELETE and any UPDATE except the
    legal lifecycle transitions while immutable identity/labels/opened_at stay
    unchanged.
  - ``pilot_incident_downtime_events``: append-only chronological audit history
    (SQLite no-update/no-delete triggers) for ``incident_created``,
    ``incident_acknowledged``, ``incident_resolved`` and ``incident_closed``
    with tenant/incident/action/actor/at and safe structural JSON detail
    (labels/severity or from/to status only).
- ``create_incident(tenant_id, *, site_label, asset_label, category_label,
  severity='medium', opened_at=None, root_cause_label=None, action_label=None,
  actor=None, incident_id=None)`` validates bounded secret-free labels,
  allowlisted severity, optional root-cause/action labels, actor (default
  ``system``) and optional aware ``opened_at`` (default injected clock);
  generates ``ind_`` + 24 hex ids (optional deterministic
  ``id_generator(prefix)`` with 5-attempt collision retry) and appends an
  ``incident_created`` event atomically. Initial status is ``open``;
  ``acknowledged_at``/``resolved_at``/``closed_at`` are ``None``. Duplicate
  explicit incident id in the same tenant raises ``IncidentDowntimeConflictError
  ('Incident already exists')``; same ids/labels are independent across tenants.
  ``get_incident(tenant_id, incident_id, *, at=None)`` returns the own-tenant
  public record or ``None`` (foreign/missing) computed at explicit ``at`` or
  the injected clock; ``list_incidents(tenant_id, *, site_label=None,
  asset_label=None, category_label=None, severity=None, status=None,
  limit=200, offset=0, at=None)`` returns own-tenant records ordered
  ``opened_at DESC, incident_id ASC`` with validated optional filters and
  strict bounded pagination (``{'items': [...], 'count': n}``).
- Lifecycle methods (each validates tenant/incident/actor, uses explicit aware
  ``at`` or injected clock, keeps all timestamps nondecreasing and appends one
  audit event atomically; missing/foreign ids raise generic
  ``IncidentDowntimeNotFoundError('Incident not found')``; illegal states raise
  fixed-message ``IncidentDowntimeStateError`` with no mutation):
  * ``acknowledge_incident(tenant_id, incident_id, *, actor=None, at=None)``
    moves ``open`` -> ``acknowledged`` setting ``acknowledged_at``; already
    acknowledged raises ``'Incident is already acknowledged'``, resolved/closed
    raise ``'Resolved incidents cannot be acknowledged'``/``'Closed incidents
    cannot be acknowledged'``; time before ``opened_at`` raises ``'Acknowledgement
    time cannot precede opened_at'``.
  * ``resolve_incident(tenant_id, incident_id, *, root_cause_label=None,
    action_label=None, actor=None, at=None)`` moves ``open``/``acknowledged``
    -> ``resolved`` setting ``resolved_at`` and storing caller-supplied root-
    cause/action labels (or preserving existing/None — never inventing labels);
    already resolved/closed raise ``'Incident is already resolved'``/``'Closed
    incidents cannot be resolved'``; time before opened/acknowledged raises
    ``'Resolution time cannot precede opened_at'``/``'Resolution time cannot
    precede acknowledged_at'``.
  * ``close_incident(tenant_id, incident_id, *, actor=None, at=None)`` moves
    ``resolved`` -> ``closed`` setting ``closed_at``; open/acknowledged raise
    ``'Incident must be resolved before it can be closed'``; closed raises
    ``'Incident is already closed'``; time before resolved raises ``'Close
    time cannot precede resolved_at'``. Closed is terminal (no reopen/delete).
- Downtime calculation: pure ``compute_downtime_minutes(opened_at, end_at)``
  validates aware timestamps, rejects end before opened, and returns floor
  whole minutes. Public incident records expose computed integer
  ``downtime_minutes``: closed uses ``closed_at - opened_at``, resolved uses
  ``resolved_at - opened_at``, and open/acknowledged uses explicit read ``at``
  or injected clock minus ``opened_at`` (clamped to 0 if the reference instant
  precedes opening). No duration is stored or guessed; every read computes it
  from timestamps.
- Summaries: ``open_incident_summary(tenant_id, *, at=None)`` returns counts
  for own-tenant non-closed incidents (``OPEN_INCIDENT_STATUSES`` = open,
  acknowledged, resolved) with ``open_incident_count``, ``status_counts``
  (open/acknowledged/resolved), ``severity_counts`` (all A321 severities) and
  sorted ``site_counts`` mapping each site with open incidents to
  ``incident_count``/``status_counts``/``severity_counts``;
  ``downtime_by_site_summary(tenant_id, *, at=None)`` returns all own-tenant
  incidents' computed downtime rolled up by sorted site label with
  ``total_incident_count``/``total_downtime_minutes`` and per-site
  ``incident_count``/``open_incident_count``/``status_counts`` (all four
  statuses)/``downtime_minutes``/``downtime_minutes_by_status`` (all four
  statuses). Both summaries are read-only, tenant-scoped and evaluate at
  explicit ``at`` or the injected clock.
- ``list_events(tenant_id, *, incident_id=None, action=None, limit=200,
  offset=0)`` (alias ``list_history``) returns own-tenant chronological
  append-only audit events with optional validated incident/action filters and
  strict bounded pagination; event keys are ``event_id``, ``tenant_id``,
  ``incident_id``, ``action``, ``actor``, ``at``, ``detail``.
- Strict tenant isolation: every record/event/read/transition/summary filters
  by tenant_id; same ids/labels can exist independently across tenants; foreign
  or missing reads return ``None``/empty/generic not-found; all validation/
  conflict/state/notfound/storage/clock/id-generator errors are fixed bounded
  secret-free messages that never echo raw inputs. Injected clock accepts
  aware datetime/ISO-8601/epoch seconds normalized to UTC microseconds; bad
  clocks fail closed. Only stdlib plus existing A321 ``SEVERITIES`` and
  ``prepare_private_sqlite`` are imported. No real incidents, customers or
  compliance claims are made; no network/email/payment/provider/deployment
  action occurs. Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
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

from .pilot_incidents import SEVERITIES
from .tenant_auth import prepare_private_sqlite

INCIDENT_FORMAT = 'atlasiq-pilot-incident-downtime'
INCIDENT_VERSION = 1
RECORDS_TABLE = 'pilot_incident_downtime_records'
EVENTS_TABLE = 'pilot_incident_downtime_events'
INCIDENT_ID_PREFIX = 'ind_'
INCIDENT_ID_BYTES = 12
INCIDENT_ID_PATTERN = r'^ind_[0-9a-f]{24}$'
_INCIDENT_ID_RE = re.compile(INCIDENT_ID_PATTERN)
INCIDENT_STATUSES = ('open', 'acknowledged', 'resolved', 'closed')
OPEN_INCIDENT_STATUSES = ('open', 'acknowledged', 'resolved')
EVENT_ACTIONS = (
    'incident_created', 'incident_acknowledged', 'incident_resolved',
    'incident_closed',
)
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_LABEL_LENGTH = 128
LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
_LABEL_RE = re.compile(LABEL_PATTERN)
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5
SECONDS_PER_MINUTE = 60
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    asset_label TEXT NOT NULL,
    category_label TEXT NOT NULL,
    severity TEXT NOT NULL CHECK(severity IN ('low','medium','high','critical')),
    status TEXT NOT NULL CHECK(status IN ('open','acknowledged','resolved','closed')),
    opened_at TEXT NOT NULL,
    acknowledged_at TEXT,
    resolved_at TEXT,
    closed_at TEXT,
    root_cause_label TEXT,
    action_label TEXT,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, incident_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_downtime_records_tenant
    ON {RECORDS_TABLE}(tenant_id, opened_at DESC, incident_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'incident_created', 'incident_acknowledged', 'incident_resolved',
        'incident_closed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_downtime_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_downtime_records_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident downtime records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_downtime_records_lifecycle_only
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.incident_id = OLD.incident_id
        AND NEW.site_label = OLD.site_label
        AND NEW.asset_label = OLD.asset_label
        AND NEW.category_label = OLD.category_label
        AND NEW.severity = OLD.severity
        AND NEW.opened_at = OLD.opened_at
        AND NEW.created_by = OLD.created_by
        AND (
            (OLD.status = 'open' AND NEW.status = 'acknowledged'
             AND NEW.acknowledged_at IS NOT NULL
             AND NEW.acknowledged_at >= OLD.opened_at
             AND NEW.resolved_at IS OLD.resolved_at
             AND NEW.closed_at IS OLD.closed_at
             AND NEW.root_cause_label IS OLD.root_cause_label
             AND NEW.action_label IS OLD.action_label)
            OR
            (OLD.status IN ('open','acknowledged') AND NEW.status = 'resolved'
             AND NEW.resolved_at IS NOT NULL
             AND NEW.resolved_at >= OLD.opened_at
             AND (OLD.acknowledged_at IS NULL
                  OR NEW.resolved_at >= OLD.acknowledged_at)
             AND NEW.acknowledged_at IS OLD.acknowledged_at
             AND NEW.closed_at IS OLD.closed_at)
            OR
            (OLD.status = 'resolved' AND NEW.status = 'closed'
             AND NEW.closed_at IS NOT NULL
             AND NEW.closed_at >= OLD.resolved_at
             AND NEW.acknowledged_at IS OLD.acknowledged_at
             AND NEW.resolved_at IS OLD.resolved_at
             AND NEW.root_cause_label IS OLD.root_cause_label
             AND NEW.action_label IS OLD.action_label)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot incident downtime records only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_downtime_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident downtime events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_downtime_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot incident downtime events are append-only'); END;
"""


class IncidentDowntimeError(ValueError):
    """Safe base error for incident/downtime registry operations."""


class IncidentDowntimeValidationError(IncidentDowntimeError):
    """Invalid identifier/label/severity/status/time/query input."""


class IncidentDowntimeNotFoundError(IncidentDowntimeError):
    """Generic own-tenant incident-not-found error (foreign/missing alike)."""


class IncidentDowntimeConflictError(IncidentDowntimeError):
    """Duplicate incident id in the caller tenant."""


class IncidentDowntimeStateError(IncidentDowntimeError):
    """Requested incident lifecycle transition/time is not allowed."""


class IncidentDowntimeStorageError(IncidentDowntimeError):
    """Private incident/downtime storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise IncidentDowntimeValidationError(label + ' is invalid')
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise IncidentDowntimeValidationError(label + ' is invalid')
    return value


def _clean_tenant_id(value):
    value = _clean_text(value, 'tenant_id', MAX_TENANT_ID_LENGTH)
    if _SECRET_TEXT.search(value):
        raise IncidentDowntimeValidationError(
            'tenant_id must not contain secret-like values')
    return value


def _clean_actor(value):
    if value is None:
        return 'system'
    value = _clean_text(value, 'actor', MAX_ACTOR_LENGTH)
    if _SECRET_TEXT.search(value):
        raise IncidentDowntimeValidationError(
            'actor must not contain secret-like values')
    return value


def _clean_incident_id(value):
    if (not isinstance(value, str)
            or not _INCIDENT_ID_RE.fullmatch(value)):
        raise IncidentDowntimeValidationError('incident_id is invalid')
    return value


def _clean_label(value, label, *, allow_none=False):
    if value is None and allow_none:
        return None
    if (not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH
            or not _LABEL_RE.fullmatch(value)):
        raise IncidentDowntimeValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise IncidentDowntimeValidationError(
            label + ' must not contain secret-like values')
    return value


def _validate_severity(value):
    if not isinstance(value, str) or value not in SEVERITIES:
        raise IncidentDowntimeValidationError(
            'severity must be one of: ' + ', '.join(SEVERITIES))
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in INCIDENT_STATUSES:
        raise IncidentDowntimeValidationError(
            'status must be one of: ' + ', '.join(INCIDENT_STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise IncidentDowntimeValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise IncidentDowntimeValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise IncidentDowntimeValidationError(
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
        raise IncidentDowntimeValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _minutes_between(opened, ended):
    if ended <= opened:
        return 0
    delta = ended - opened
    return delta.days * 1440 + delta.seconds // SECONDS_PER_MINUTE


def compute_downtime_minutes(opened_at, end_at):
    """Pure deterministic whole-minute downtime floor from aware timestamps."""
    opened = _coerce_instant(
        opened_at, 'opened_at must be a timezone-aware timestamp')
    ended = _coerce_instant(
        end_at, 'end_at must be a timezone-aware timestamp')
    if ended < opened:
        raise IncidentDowntimeValidationError(
            'end_at must not precede opened_at')
    return _minutes_between(opened, ended)


class PilotIncidentDowntimeRegistry:
    """Private SQLite-backed tenant-scoped incident/downtime label registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise IncidentDowntimeValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise IncidentDowntimeValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise IncidentDowntimeValidationError(
                'id_generator must be callable')
        self._id_generator = id_generator
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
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
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable') from None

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
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable')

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
                raise IncidentDowntimeError(
                    'Incident clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise IncidentDowntimeError(
                    'Incident clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise IncidentDowntimeValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_incident_id(self):
        if self._id_generator is None:
            return INCIDENT_ID_PREFIX + secrets.token_hex(INCIDENT_ID_BYTES)
        try:
            value = self._id_generator(INCIDENT_ID_PREFIX)
        except Exception:
            raise IncidentDowntimeError(
                'Incident id generator is invalid') from None
        if (not isinstance(value, str)
                or not _INCIDENT_ID_RE.fullmatch(value)):
            raise IncidentDowntimeError(
                'Incident id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, incident_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND incident_id=?',
                (tenant_id, incident_id)).fetchone()
        except sqlite3.Error:
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, incident_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,incident_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, incident_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable') from None

    @staticmethod
    def _parse_stored(value):
        try:
            return _parse_instant(value)
        except (ValueError, TypeError):
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable') from None

    @classmethod
    def _public_incident(cls, row, moment):
        status = row['status']
        if status not in INCIDENT_STATUSES:
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable')
        opened = cls._parse_stored(row['opened_at'])
        if status == 'closed':
            if row['closed_at'] is None:
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable')
            minutes = _minutes_between(
                opened, cls._parse_stored(row['closed_at']))
        elif status == 'resolved':
            if row['resolved_at'] is None:
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable')
            minutes = _minutes_between(
                opened, cls._parse_stored(row['resolved_at']))
        else:
            minutes = _minutes_between(opened, moment)
        return {
            'incident_id': row['incident_id'],
            'tenant_id': row['tenant_id'],
            'site_label': row['site_label'],
            'asset_label': row['asset_label'],
            'category_label': row['category_label'],
            'severity': row['severity'],
            'status': status,
            'opened_at': row['opened_at'],
            'acknowledged_at': row['acknowledged_at'],
            'resolved_at': row['resolved_at'],
            'closed_at': row['closed_at'],
            'root_cause_label': row['root_cause_label'],
            'action_label': row['action_label'],
            'downtime_minutes': minutes,
            'created_by': row['created_by'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable') from None
        if not isinstance(detail, dict):
            raise IncidentDowntimeStorageError(
                'Incident downtime storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'incident_id': row['incident_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_incident(self, tenant_id, *, site_label, asset_label,
                        category_label, severity='medium', opened_at=None,
                        root_cause_label=None, action_label=None, actor=None,
                        incident_id=None):
        """Create one open own-tenant label-only incident record."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_label = _clean_label(site_label, 'site_label')
        asset_label = _clean_label(asset_label, 'asset_label')
        category_label = _clean_label(category_label, 'category_label')
        severity = _validate_severity(severity)
        root_cause_label = _clean_label(
            root_cause_label, 'root_cause_label', allow_none=True)
        action_label = _clean_label(
            action_label, 'action_label', allow_none=True)
        actor = _clean_actor(actor)
        explicit_id = incident_id is not None
        if explicit_id:
            incident_id = _clean_incident_id(incident_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(None)
            opened_instant = (
                moment if opened_at is None
                else _coerce_instant(
                    opened_at, 'opened_at must be a timezone-aware timestamp'))
            opened_iso = _iso(opened_instant)
            moment_iso = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (incident_id if explicit_id
                             else self._new_incident_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise IncidentDowntimeConflictError(
                                'Incident already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,incident_id,site_label,asset_label,'
                        'category_label,severity,status,opened_at,'
                        'acknowledged_at,resolved_at,closed_at,'
                        'root_cause_label,action_label,created_by,updated_by,'
                        'updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,?,?,?,?,?)',
                        (tenant_id, candidate, site_label, asset_label,
                         category_label, severity, 'open', opened_iso,
                         root_cause_label, action_label, actor, actor,
                         opened_iso))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'incident_created',
                        actor, opened_iso, {
                            'site_label': site_label,
                            'asset_label': asset_label,
                            'category_label': category_label,
                            'severity': severity,
                        })
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    return self._public_incident(row, moment)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise IncidentDowntimeConflictError(
                            'Incident already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise IncidentDowntimeStorageError(
                        'Incident downtime storage unavailable') from None
                except IncidentDowntimeError:
                    self._rollback_quietly()
                    raise
            raise IncidentDowntimeStorageError(
                'Could not allocate incident id')

    def get_incident(self, tenant_id, incident_id, *, at=None):
        """Return own-tenant incident record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            row = self._fetch_locked(self._db, tenant_id, incident_id)
            return None if row is None else self._public_incident(row, moment)

    def list_incidents(self, tenant_id, *, site_label=None, asset_label=None,
                       category_label=None, severity=None, status=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0, at=None):
        """List own-tenant incidents newest-opening first with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_label is not None:
            site_label = _clean_label(site_label, 'site_label')
        if asset_label is not None:
            asset_label = _clean_label(asset_label, 'asset_label')
        if category_label is not None:
            category_label = _clean_label(category_label, 'category_label')
        if severity is not None:
            severity = _validate_severity(severity)
        if status is not None:
            status = _validate_status(status)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('site_label', site_label),
                ('asset_label', asset_label),
                ('category_label', category_label),
                ('severity', severity),
                ('status', status)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY opened_at DESC, incident_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            return {'items': [self._public_incident(row, moment)
                              for row in rows],
                    'count': len(rows)}

    def acknowledge_incident(self, tenant_id, incident_id, *, actor=None,
                             at=None):
        """Move one own-tenant open incident to acknowledged status."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, incident_id)
                if row is None:
                    self._db.rollback()
                    raise IncidentDowntimeNotFoundError(
                        'Incident not found')
                status = row['status']
                if status == 'acknowledged':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident is already acknowledged')
                if status == 'resolved':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Resolved incidents cannot be acknowledged')
                if status == 'closed':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Closed incidents cannot be acknowledged')
                if status != 'open':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident cannot be acknowledged from this status')
                opened = self._parse_stored(row['opened_at'])
                if moment < opened:
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Acknowledgement time cannot precede opened_at')
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='acknowledged', acknowledged_at=?,"
                    ' updated_by=?, updated_at=?'
                    " WHERE tenant_id=? AND incident_id=? AND status='open'",
                    (stamp, actor, stamp, tenant_id, incident_id))
                if cursor.rowcount != 1:
                    raise IncidentDowntimeStorageError(
                        'Incident downtime storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, incident_id,
                    'incident_acknowledged', actor, stamp, {
                        'from_status': 'open',
                        'to_status': 'acknowledged',
                    })
                updated = self._fetch_locked(self._db, tenant_id, incident_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            except IncidentDowntimeError:
                self._rollback_quietly()
                raise
            return self._public_incident(updated, moment)

    def resolve_incident(self, tenant_id, incident_id, *,
                         root_cause_label=None, action_label=None, actor=None,
                         at=None):
        """Move one own-tenant open/acknowledged incident to resolved."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        root_cause_label = _clean_label(
            root_cause_label, 'root_cause_label', allow_none=True)
        action_label = _clean_label(
            action_label, 'action_label', allow_none=True)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, incident_id)
                if row is None:
                    self._db.rollback()
                    raise IncidentDowntimeNotFoundError(
                        'Incident not found')
                status = row['status']
                if status == 'resolved':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident is already resolved')
                if status == 'closed':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Closed incidents cannot be resolved')
                if status not in ('open', 'acknowledged'):
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident cannot be resolved from this status')
                opened = self._parse_stored(row['opened_at'])
                if moment < opened:
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Resolution time cannot precede opened_at')
                if (status == 'acknowledged'
                        and row['acknowledged_at'] is not None
                        and moment < self._parse_stored(
                            row['acknowledged_at'])):
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Resolution time cannot precede acknowledged_at')
                new_root = (row['root_cause_label']
                            if root_cause_label is None
                            else root_cause_label)
                new_action = (row['action_label']
                              if action_label is None else action_label)
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='resolved', resolved_at=?,"
                    ' root_cause_label=?, action_label=?, updated_by=?,'
                    ' updated_at=? WHERE tenant_id=? AND incident_id=?'
                    ' AND status=?',
                    (stamp, new_root, new_action, actor, stamp, tenant_id,
                     incident_id, status))
                if cursor.rowcount != 1:
                    raise IncidentDowntimeStorageError(
                        'Incident downtime storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, incident_id, 'incident_resolved',
                    actor, stamp, {
                        'from_status': status,
                        'to_status': 'resolved',
                        'root_cause_label': new_root,
                        'action_label': new_action,
                    })
                updated = self._fetch_locked(self._db, tenant_id, incident_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            except IncidentDowntimeError:
                self._rollback_quietly()
                raise
            return self._public_incident(updated, moment)

    def close_incident(self, tenant_id, incident_id, *, actor=None, at=None):
        """Move one own-tenant resolved incident to terminal closed status."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, incident_id)
                if row is None:
                    self._db.rollback()
                    raise IncidentDowntimeNotFoundError(
                        'Incident not found')
                status = row['status']
                if status == 'closed':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident is already closed')
                if status != 'resolved':
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Incident must be resolved before it can be closed')
                resolved = self._parse_stored(row['resolved_at'])
                if moment < resolved:
                    self._db.rollback()
                    raise IncidentDowntimeStateError(
                        'Close time cannot precede resolved_at')
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='closed', closed_at=?, updated_by=?,"
                    ' updated_at=? WHERE tenant_id=? AND incident_id=?'
                    " AND status='resolved'",
                    (stamp, actor, stamp, tenant_id, incident_id))
                if cursor.rowcount != 1:
                    raise IncidentDowntimeStorageError(
                        'Incident downtime storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, incident_id, 'incident_closed',
                    actor, stamp, {
                        'from_status': 'resolved',
                        'to_status': 'closed',
                    })
                updated = self._fetch_locked(self._db, tenant_id, incident_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            except IncidentDowntimeError:
                self._rollback_quietly()
                raise
            return self._public_incident(updated, moment)

    acknowledge = acknowledge_incident
    resolve = resolve_incident

    def open_incident_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant non-closed incident counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE +
                    " WHERE tenant_id=? AND status IN"
                    " ('open','acknowledged','resolved')"
                    ' ORDER BY opened_at ASC, incident_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            status_counts = {status: 0 for status in OPEN_INCIDENT_STATUSES}
            severity_counts = {severity: 0 for severity in SEVERITIES}
            site_totals = {}
            for row in rows:
                status = row['status']
                severity = row['severity']
                site = row['site_label']
                status_counts[status] += 1
                severity_counts[severity] += 1
                entry = site_totals.get(site)
                if entry is None:
                    entry = {
                        'incident_count': 0,
                        'status_counts': {
                            item: 0 for item in OPEN_INCIDENT_STATUSES},
                        'severity_counts': {
                            item: 0 for item in SEVERITIES},
                    }
                    site_totals[site] = entry
                entry['incident_count'] += 1
                entry['status_counts'][status] += 1
                entry['severity_counts'][severity] += 1
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'open_statuses': list(OPEN_INCIDENT_STATUSES),
                'open_incident_count': len(rows),
                'status_counts': status_counts,
                'severity_counts': severity_counts,
                'site_counts': {
                    site: site_totals[site] for site in sorted(site_totals)
                },
            }

    def downtime_by_site_summary(self, tenant_id, *, at=None):
        """Return deterministic own-tenant downtime minutes rolled up by site."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + RECORDS_TABLE +
                    ' WHERE tenant_id=?'
                    ' ORDER BY opened_at ASC, incident_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            totals_by_site = {}
            for row in rows:
                record = self._public_incident(row, moment)
                site = record['site_label']
                status = record['status']
                entry = totals_by_site.get(site)
                if entry is None:
                    entry = {
                        'incident_count': 0,
                        'open_incident_count': 0,
                        'status_counts': {
                            item: 0 for item in INCIDENT_STATUSES},
                        'downtime_minutes': 0,
                        'downtime_minutes_by_status': {
                            item: 0 for item in INCIDENT_STATUSES},
                    }
                    totals_by_site[site] = entry
                entry['incident_count'] += 1
                if status in OPEN_INCIDENT_STATUSES:
                    entry['open_incident_count'] += 1
                entry['status_counts'][status] += 1
                entry['downtime_minutes'] += record['downtime_minutes']
                entry['downtime_minutes_by_status'][status] += (
                    record['downtime_minutes'])
            sites = {
                site: totals_by_site[site] for site in sorted(totals_by_site)
            }
            return {
                'tenant_id': tenant_id,
                'evaluated_at': _iso(moment),
                'total_incident_count': len(rows),
                'total_downtime_minutes': sum(
                    entry['downtime_minutes'] for entry in sites.values()),
                'sites': sites,
            }

    def list_events(self, tenant_id, *, incident_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only incident audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if incident_id is not None:
            incident_id = _clean_incident_id(incident_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if incident_id is not None:
            clauses.append('incident_id=?')
            params.append(incident_id)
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
                raise IncidentDowntimeStorageError(
                    'Incident downtime storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events


IncidentDowntimeRegistry = PilotIncidentDowntimeRegistry
IncidentDowntimeStore = PilotIncidentDowntimeRegistry

__all__ = [
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'INCIDENT_FORMAT',
    'INCIDENT_ID_BYTES',
    'INCIDENT_ID_PATTERN',
    'INCIDENT_ID_PREFIX',
    'INCIDENT_STATUSES',
    'INCIDENT_VERSION',
    'IncidentDowntimeConflictError',
    'IncidentDowntimeError',
    'IncidentDowntimeNotFoundError',
    'IncidentDowntimeRegistry',
    'IncidentDowntimeStateError',
    'IncidentDowntimeStorageError',
    'IncidentDowntimeStore',
    'IncidentDowntimeValidationError',
    'LABEL_PATTERN',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'OPEN_INCIDENT_STATUSES',
    'PilotIncidentDowntimeRegistry',
    'RECORDS_TABLE',
    'SEVERITIES',
    'compute_downtime_minutes',
]

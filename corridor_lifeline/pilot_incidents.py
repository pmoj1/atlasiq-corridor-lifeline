"""Tenant-scoped pilot incident registry and escalation state machine (A321).

Audit of existing incident/alert/escalation code before this module
(2026-12-21):
- ``mining_domain.Domain.transition`` (``corridor_lifeline/mining_domain.py:73-
  95``) stores one fictional single-tenant demonstration incident
  (``TENANT`` fixed UUID, ``mining.sqlite3`` demo ledger) with states
  open/acknowledged/investigating/review/resolved and actor/reason transitions.
  It is explicitly a fictional demonstration, not tenant authorization, has no
  severity levels or timers, no resolution notes and no pilot tenant scoping.
- ``mining_intelligence.incident``/route ``/api/v1/incidents/*`` and
  ``/api/mining/incidents/{id}/transition`` are shared-token demo surfaces
  over that fixed demo network, not per-tenant pilot incident storage.
- ``pilot.py`` has a task state tuple new/acknowledged/resolved for demo
  roadmap tasks; it is not an incident registry or escalation workflow.
- ``pilot_usage_alerts.py`` (A320) computes usage-threshold alert transitions
  (warning/critical/cooldown) but holds no incident registry, severity
  definitions, acknowledgement/escalation timers or resolution notes.
- ``tenant_audit.py`` and the auth/pilot audit tables are append-only event
  logs, not an incident state store; ``alerts.py`` drafts demo e-mail copy and
  is not an incident backend.

No existing pilot tenant-scoped incident/escalation capability was found, so
this module adds ONE new standalone stdlib-only backend module and tests
without editing ``mining_server.py``, ``pilot_data.py``, ``mining_domain.py``,
``scripts/atlasiq`` or any other lane's files.

Public contract:
- ``SEVERITIES = ('low', 'medium', 'high', 'critical')`` with deterministic
  acknowledgement/escalation timer tables (``ACK_TIMEOUT_SECONDS`` and
  ``ESCALATION_DELAY_SECONDS``).
- ``PilotIncidentStore(path, *, now=None)`` stores incidents + append-only
  audit rows in private SQLite using ``prepare_private_sqlite`` (0600 file /
  0700 dir; ``:memory:`` supported); callers may pass the existing private
  ``pilot.sqlite3`` path for future wiring so existing backup sets include the
  two tables without adding a database file. Every query is scoped by the
  caller-supplied ``tenant_id``; no cross-tenant lookup/mutation/audit rows
  exist, and foreign vs missing incident ids are indistinguishable.
- Incident registry: ``create_incident(tenant_id, title, severity='medium', *,
  description='', incident_id=None, actor=None, created_at=None)`` validates
  clean tenant/id/actor, bounded title/description, allowlisted severity and
  optional caller-supplied deterministic ``created_at``; initial state is
  ``open``, timers relate deterministically to ``created_at``/``severity``.
  ``get_incident`` and paginated ``list_incidents(severity=..., state=...)``
  return own-tenant records only (foreign/missing reads return ``None``/empty).
- State machine: states ``open``, ``acknowledged``, ``escalated``, ``resolved``.
  ``acknowledge`` moves open/escalated -> acknowledged (idempotent on already
  acknowledged); ``escalate`` moves open/acknowledged -> escalated (idempotent
  on already escalated); ``resolve`` requires a non-empty bounded
  ``resolution_note`` and moves any non-resolved incident -> resolved (terminal
  state; repeat resolve/ack/escalate after resolution is refused). Unknown
  transitions raise ``IncidentStateError``.
- Deterministic timers: ``acknowledgement_due_at = created_at +
  ACK_TIMEOUT_SECONDS[severity]``; while ``open`` the escalation due time is the
  acknowledgement deadline (missed acknowledgement), while ``acknowledged`` the
  escalation due time is ``acknowledged_at + ESCALATION_DELAY_SECONDS[severity]``
  (resolution-overdue escalation). ``evaluate_incident(tenant_id, incident_id,
  *, at=None)`` is read-only and computes due/overdue/next action deterministically
  from the supplied clock/time; ``apply_due_escalations(tenant_id, *, at=None)``
  atomically applies due escalations for that tenant only (no background
  threads, no wall-clock timers, no external calls). ``at=None`` uses the
  injectable store clock.
- Append-only change audit: ``list_audit(tenant_id, incident_id=None, limit=...,
  offset=...)`` returns only own-tenant rows with bounded metadata
  (``id, at, tenant_id, incident_id, actor, action, from_state, to_state``) in
  newest-first order. Audit rows never contain titles, descriptions, notes,
  reasons or arbitrary detail; actor text matching secret-like assignment
  patterns is redacted. SQLite triggers abort UPDATE/DELETE on the audit table.
  Resolution/acknowledgement/escalation notes/reasons live only on the incident
  record and are bounded/control-character validated.
- No network, email, provider, deployment, package-install or external action
  is performed by this module; no pricing/commercial claims are made. Synthetic
  tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

SEVERITIES = ('low', 'medium', 'high', 'critical')
INCIDENT_STATES = ('open', 'acknowledged', 'escalated', 'resolved')
ACK_TIMEOUT_SECONDS = {
    'low': 4 * 3600,
    'medium': 2 * 3600,
    'high': 30 * 60,
    'critical': 5 * 60,
}
ESCALATION_DELAY_SECONDS = {
    'low': 24 * 3600,
    'medium': 8 * 3600,
    'high': 2 * 3600,
    'critical': 30 * 60,
}
MAX_TENANT_ID_LENGTH = 200
MAX_INCIDENT_ID_LENGTH = 128
MAX_ACTOR_LENGTH = 254
MAX_TITLE_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 4000
MAX_NOTE_LENGTH = 4000
MAX_ACK_NOTE_LENGTH = 2000
MAX_REASON_LENGTH = 1000
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_AUDIT_LIMIT = 200
MAX_AUDIT_LIMIT = 500
MAX_AUDIT_OFFSET = 100000
REDACTED = '[REDACTED]'
_INCIDENT_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_ACTOR = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_incidents (
    tenant_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    severity TEXT NOT NULL CHECK(severity IN ('low','medium','high','critical')),
    state TEXT NOT NULL CHECK(state IN ('open','acknowledged','escalated','resolved')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    acknowledged_at TEXT,
    acknowledged_by TEXT,
    acknowledgement_note TEXT,
    escalated_at TEXT,
    escalated_by TEXT,
    escalation_count INTEGER NOT NULL DEFAULT 0 CHECK(escalation_count >= 0),
    escalation_reason TEXT,
    resolved_at TEXT,
    resolved_by TEXT,
    resolution_note TEXT,
    PRIMARY KEY(tenant_id, incident_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_incidents_tenant_created
    ON pilot_incidents(tenant_id, created_at, incident_id);
CREATE INDEX IF NOT EXISTS idx_pilot_incidents_tenant_state
    ON pilot_incidents(tenant_id, state, severity);
CREATE TABLE IF NOT EXISTS pilot_incident_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_incident_audit_tenant
    ON pilot_incident_audit(tenant_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_audit_no_update
    BEFORE UPDATE ON pilot_incident_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_incident_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_incident_audit_no_delete
    BEFORE DELETE ON pilot_incident_audit
    BEGIN SELECT RAISE(ABORT, 'pilot_incident_audit is append-only'); END;
"""


class IncidentError(ValueError):
    """Safe base error for incident operations."""


class IncidentValidationError(IncidentError):
    """Invalid incident input/query."""


class IncidentNotFound(IncidentError):
    """Own-tenant incident was not found (missing/foreign indistinguishable)."""


class IncidentConflict(IncidentError):
    """Incident id already exists in the caller tenant."""


class IncidentStateError(IncidentError):
    """Requested incident state transition is not allowed."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise IncidentValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise IncidentValidationError('tenant_id is invalid')
    return tenant_id


def _clean_incident_id(incident_id):
    if not isinstance(incident_id, str) or not incident_id:
        raise IncidentValidationError('incident_id is invalid')
    if (len(incident_id) > MAX_INCIDENT_ID_LENGTH
            or _INCIDENT_ID.fullmatch(incident_id) is None):
        raise IncidentValidationError('incident_id is invalid')
    return incident_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise IncidentValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise IncidentValidationError('actor is invalid')
    if _SECRET_ACTOR.search(cleaned):
        return REDACTED
    return cleaned


def _clean_text(value, label, max_length, *, allow_empty=False, multiline=False):
    if not isinstance(value, str):
        raise IncidentValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise IncidentValidationError(f'{label} is required')
    if len(cleaned) > max_length:
        raise IncidentValidationError(
            f'{label} must be {max_length} characters or fewer')
    for char in cleaned:
        code = ord(char)
        if code == 127 or (code < 32 and not (
                multiline and char in '\n\r\t')):
            raise IncidentValidationError(
                f'{label} contains unsupported control characters')
    return cleaned


def _validate_severity(severity):
    if not isinstance(severity, str) or severity not in SEVERITIES:
        raise IncidentValidationError(
            'severity must be one of: ' + ', '.join(SEVERITIES))
    return severity


def _validate_state(state):
    if not isinstance(state, str) or state not in INCIDENT_STATES:
        raise IncidentValidationError(
            'state must be one of: ' + ', '.join(INCIDENT_STATES))
    return state


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise IncidentValidationError(label) from None
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise IncidentValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise IncidentValidationError(label) from None
    else:
        raise IncidentValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise IncidentValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotIncidentStore:
    """SQLite-backed tenant-scoped incident registry and escalation engine."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise IncidentValidationError('now must be callable')
        self._now = time.time if now is None else now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA busy_timeout=5000')
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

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
            self._db.close()

    def _require_open(self):
        if self._closed:
            raise IncidentError('Incident store is closed')

    def _clock_now(self):
        try:
            return _coerce_instant(self._now(), 'clock')
        except IncidentValidationError:
            raise IncidentError('Incident clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    @staticmethod
    def _parse_stored(value):
        return _coerce_instant(value, 'Stored timestamp is invalid')

    @classmethod
    def _acknowledgement_due(cls, created_at, severity):
        return cls._parse_stored(created_at) + timedelta(
            seconds=ACK_TIMEOUT_SECONDS[severity])

    @classmethod
    def _escalation_due(cls, row):
        state = row['state']
        if state == 'open':
            return cls._acknowledgement_due(row['created_at'], row['severity'])
        if state == 'acknowledged' and row['acknowledged_at'] is not None:
            return cls._parse_stored(row['acknowledged_at']) + timedelta(
                seconds=ESCALATION_DELAY_SECONDS[row['severity']])
        return None

    def _incident_dict(self, row):
        created_at = row['created_at']
        ack_due = self._acknowledgement_due(created_at, row['severity'])
        esc_due = self._escalation_due(row)
        return {
            'id': row['incident_id'],
            'tenant_id': row['tenant_id'],
            'title': row['title'],
            'description': row['description'],
            'severity': row['severity'],
            'state': row['state'],
            'created_at': created_at,
            'updated_at': row['updated_at'],
            'created_by': row['created_by'],
            'updated_by': row['updated_by'],
            'acknowledgement_due_at': _iso(ack_due),
            'acknowledged_at': row['acknowledged_at'],
            'acknowledged_by': row['acknowledged_by'],
            'acknowledgement_note': row['acknowledgement_note'],
            'escalation_due_at': None if esc_due is None else _iso(esc_due),
            'escalated_at': row['escalated_at'],
            'escalated_by': row['escalated_by'],
            'escalation_count': int(row['escalation_count']),
            'escalation_reason': row['escalation_reason'],
            'resolved_at': row['resolved_at'],
            'resolved_by': row['resolved_by'],
            'resolution_note': row['resolution_note'],
        }

    @staticmethod
    def _audit_dict(row):
        return {
            'id': int(row['id']),
            'at': row['at'],
            'tenant_id': row['tenant_id'],
            'incident_id': row['incident_id'],
            'actor': row['actor'],
            'action': row['action'],
            'from_state': row['from_state'],
            'to_state': row['to_state'],
        }

    def _append_audit_locked(self, at, tenant_id, incident_id, actor,
                             action, from_state, to_state):
        cursor = self._db.execute(
            'INSERT INTO pilot_incident_audit'
            '(at, tenant_id, incident_id, actor, action, from_state, to_state)'
            ' VALUES(?,?,?,?,?,?,?)',
            (at, tenant_id, incident_id, actor, action, from_state, to_state))
        row = self._db.execute(
            'SELECT id, at, tenant_id, incident_id, actor, action,'
            ' from_state, to_state FROM pilot_incident_audit WHERE id=?',
            (cursor.lastrowid,)).fetchone()
        return self._audit_dict(row)

    def _fetch_locked(self, tenant_id, incident_id):
        return self._db.execute(
            'SELECT * FROM pilot_incidents WHERE tenant_id=? AND incident_id=?',
            (tenant_id, incident_id)).fetchone()

    def _require_incident_locked(self, tenant_id, incident_id):
        row = self._fetch_locked(tenant_id, incident_id)
        if row is None:
            raise IncidentNotFound('Incident not found')
        return row

    def create_incident(self, tenant_id, title, severity='medium', *,
                        description='', incident_id=None, actor=None,
                        created_at=None):
        """Create one open own-tenant incident with deterministic timers."""
        tenant_id = _clean_tenant_id(tenant_id)
        title = _clean_text(title, 'title', MAX_TITLE_LENGTH)
        severity = _validate_severity(severity)
        description = _clean_text(
            description, 'description', MAX_DESCRIPTION_LENGTH,
            allow_empty=True, multiline=True)
        if incident_id is None:
            incident_id = 'inc_' + secrets.token_hex(12)
        else:
            incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        if created_at is None:
            instant = self._clock_now()
        else:
            instant = _coerce_instant(
                created_at, 'created_at must be a timezone-aware timestamp')
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if self._fetch_locked(tenant_id, incident_id) is not None:
                    self._db.rollback()
                    raise IncidentConflict('Incident already exists')
                self._db.execute(
                    'INSERT INTO pilot_incidents'
                    '(tenant_id, incident_id, title, description, severity,'
                    ' state, created_at, updated_at, created_by, updated_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, incident_id, title, description, severity,
                     'open', stamp, stamp, actor, actor))
                audit = self._append_audit_locked(
                    stamp, tenant_id, incident_id, actor,
                    'incident_created', None, 'open')
                row = self._fetch_locked(tenant_id, incident_id)
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        incident = self._incident_dict(row)
        incident['audit'] = audit
        return incident

    def get_incident(self, tenant_id, incident_id):
        """Return one own-tenant incident, or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, incident_id)
        return self._incident_dict(row) if row is not None else None

    def list_incidents(self, tenant_id, *, severity=None, state=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant incidents newest-first with optional filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if severity is not None:
            severity = _validate_severity(severity)
        if state is not None:
            state = _validate_state(state)
        try:
            limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        except (TypeError, ValueError, OverflowError):
            limit = DEFAULT_LIST_LIMIT
        try:
            offset = max(0, min(int(offset), MAX_LIST_OFFSET))
        except (TypeError, ValueError, OverflowError):
            offset = 0
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if severity is not None:
            clauses.append('severity=?')
            params.append(severity)
        if state is not None:
            clauses.append('state=?')
            params.append(state)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_incidents WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            rows = self._db.execute(query, params).fetchall()
        return [self._incident_dict(row) for row in rows]

    def evaluate_incident(self, tenant_id, incident_id, *, at=None):
        """Read-only deterministic timer evaluation for one own-tenant incident."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        instant = self._resolve_at(at)
        stamp = _iso(instant)
        with self._lock:
            self._require_open()
            row = self._require_incident_locked(tenant_id, incident_id)
        state = row['state']
        ack_due = self._acknowledgement_due(row['created_at'], row['severity'])
        esc_due = self._escalation_due(row)
        ack_overdue = state == 'open' and instant >= ack_due
        escalation_due = (
            state in ('open', 'acknowledged') and esc_due is not None
            and instant >= esc_due)
        if escalation_due:
            reason = ('acknowledgement_overdue' if state == 'open'
                      else 'escalation_timer')
        else:
            reason = None
        if escalation_due:
            next_action = 'escalate'
        elif state == 'open':
            next_action = 'acknowledge'
        elif state in ('acknowledged', 'escalated'):
            next_action = 'resolve'
        else:
            next_action = None
        return {
            'tenant_id': tenant_id,
            'incident_id': incident_id,
            'severity': row['severity'],
            'state': state,
            'at': stamp,
            'acknowledgement_due_at': _iso(ack_due),
            'acknowledgement_overdue': ack_overdue,
            'escalation_due_at': None if esc_due is None else _iso(esc_due),
            'escalation_due': escalation_due,
            'escalation_reason_if_due': reason,
            'next_action': next_action,
        }

    def acknowledge(self, tenant_id, incident_id, actor=None, *, note=None,
                    at=None):
        """Acknowledge an open/escalated incident; idempotent when acked."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        if note is not None:
            note = _clean_text(
                note, 'note', MAX_ACK_NOTE_LENGTH, allow_empty=True,
                multiline=True) or None
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._require_incident_locked(tenant_id, incident_id)
                if row['state'] == 'resolved':
                    self._db.rollback()
                    raise IncidentStateError(
                        'Resolved incidents cannot be acknowledged')
                if row['state'] == 'acknowledged':
                    self._db.rollback()
                    incident = self._incident_dict(row)
                    return {
                        'incident': incident, 'audit': None, 'changed': False,
                    }
                previous = row['state']
                self._db.execute(
                    'UPDATE pilot_incidents SET state=?, acknowledged_at=?,'
                    ' acknowledged_by=?, acknowledgement_note=?, updated_at=?,'
                    ' updated_by=? WHERE tenant_id=? AND incident_id=?',
                    ('acknowledged', stamp, actor, note, stamp, actor,
                     tenant_id, incident_id))
                audit = self._append_audit_locked(
                    stamp, tenant_id, incident_id, actor,
                    'incident_acknowledged', previous, 'acknowledged')
                row = self._fetch_locked(tenant_id, incident_id)
                self._db.commit()
            except IncidentStateError:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'incident': self._incident_dict(row),
            'audit': audit,
            'changed': True,
        }

    def escalate(self, tenant_id, incident_id, actor=None, *, reason=None,
                 at=None):
        """Manually escalate an open/acknowledged incident (idempotent)."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        if reason is None:
            reason = 'manual'
        else:
            reason = _clean_text(
                reason, 'reason', MAX_REASON_LENGTH, allow_empty=False,
                multiline=True)
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._require_incident_locked(tenant_id, incident_id)
                if row['state'] == 'resolved':
                    self._db.rollback()
                    raise IncidentStateError(
                        'Resolved incidents cannot be escalated')
                if row['state'] == 'escalated':
                    self._db.rollback()
                    return {
                        'incident': self._incident_dict(row),
                        'audit': None,
                        'changed': False,
                    }
                previous = row['state']
                self._db.execute(
                    'UPDATE pilot_incidents SET state=?, escalated_at=?,'
                    ' escalated_by=?, escalation_count=escalation_count+1,'
                    ' escalation_reason=?, updated_at=?, updated_by=?'
                    ' WHERE tenant_id=? AND incident_id=?',
                    ('escalated', stamp, actor, reason, stamp, actor,
                     tenant_id, incident_id))
                audit = self._append_audit_locked(
                    stamp, tenant_id, incident_id, actor,
                    'incident_escalated', previous, 'escalated')
                row = self._fetch_locked(tenant_id, incident_id)
                self._db.commit()
            except IncidentStateError:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'incident': self._incident_dict(row),
            'audit': audit,
            'changed': True,
        }

    def resolve(self, tenant_id, incident_id, actor=None, resolution_note=None,
                *, at=None):
        """Resolve a non-resolved incident; requires a bounded resolution note."""
        tenant_id = _clean_tenant_id(tenant_id)
        incident_id = _clean_incident_id(incident_id)
        actor = _clean_actor(actor)
        resolution_note = _clean_text(
            resolution_note, 'resolution_note', MAX_NOTE_LENGTH,
            allow_empty=False, multiline=True)
        stamp = _iso(self._resolve_at(at))
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._require_incident_locked(tenant_id, incident_id)
                if row['state'] == 'resolved':
                    self._db.rollback()
                    raise IncidentStateError('Incident is already resolved')
                previous = row['state']
                self._db.execute(
                    'UPDATE pilot_incidents SET state=?, resolved_at=?,'
                    ' resolved_by=?, resolution_note=?, updated_at=?,'
                    ' updated_by=? WHERE tenant_id=? AND incident_id=?',
                    ('resolved', stamp, actor, resolution_note, stamp, actor,
                     tenant_id, incident_id))
                audit = self._append_audit_locked(
                    stamp, tenant_id, incident_id, actor,
                    'incident_resolved', previous, 'resolved')
                row = self._fetch_locked(tenant_id, incident_id)
                self._db.commit()
            except IncidentStateError:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'incident': self._incident_dict(row),
            'audit': audit,
            'changed': True,
        }

    def apply_due_escalations(self, tenant_id, *, at=None):
        """Apply deterministic timer escalations for one tenant atomically."""
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._resolve_at(at)
        stamp = _iso(instant)
        escalated = []
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                rows = self._db.execute(
                    "SELECT * FROM pilot_incidents WHERE tenant_id=?"
                    " AND state IN ('open','acknowledged')"
                    " ORDER BY created_at ASC, incident_id ASC",
                    (tenant_id,)).fetchall()
                for row in rows:
                    state = row['state']
                    if state == 'open':
                        due = self._acknowledgement_due(
                            row['created_at'], row['severity'])
                        reason = 'acknowledgement_overdue'
                    else:
                        if row['acknowledged_at'] is None:
                            continue
                        due = self._parse_stored(row['acknowledged_at']) + timedelta(
                            seconds=ESCALATION_DELAY_SECONDS[row['severity']])
                        reason = 'escalation_timer'
                    if instant < due:
                        continue
                    self._db.execute(
                        "UPDATE pilot_incidents SET state='escalated',"
                        ' escalated_at=?, escalated_by=?,'
                        ' escalation_count=escalation_count+1,'
                        ' escalation_reason=?, updated_at=?, updated_by=?'
                        ' WHERE tenant_id=? AND incident_id=?',
                        (stamp, 'system', reason, stamp, 'system',
                         tenant_id, row['incident_id']))
                    audit = self._append_audit_locked(
                        stamp, tenant_id, row['incident_id'], 'system',
                        'incident_escalated', state, 'escalated')
                    updated = self._fetch_locked(tenant_id, row['incident_id'])
                    escalated.append({
                        'incident': self._incident_dict(updated),
                        'audit': audit,
                        'reason': reason,
                    })
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'tenant_id': tenant_id,
            'at': stamp,
            'checked': len(rows),
            'escalated': escalated,
        }

    def list_audit(self, tenant_id, *, incident_id=None, limit=DEFAULT_AUDIT_LIMIT,
                   offset=0):
        """Return own-tenant append-only audit rows newest-first (no free text)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if incident_id is not None:
            incident_id = _clean_incident_id(incident_id)
        try:
            limit = max(1, min(int(limit), MAX_AUDIT_LIMIT))
        except (TypeError, ValueError, OverflowError):
            limit = DEFAULT_AUDIT_LIMIT
        try:
            offset = max(0, min(int(offset), MAX_AUDIT_OFFSET))
        except (TypeError, ValueError, OverflowError):
            offset = 0
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if incident_id is not None:
            clauses.append('incident_id=?')
            params.append(incident_id)
        params.extend([limit, offset])
        query = (
            'SELECT id, at, tenant_id, incident_id, actor, action, from_state,'
            ' to_state FROM pilot_incident_audit WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY id DESC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            rows = self._db.execute(query, params).fetchall()
        return [self._audit_dict(row) for row in rows]


PilotIncidents = PilotIncidentStore
